"""AS2 height-led local traversability and independently confirmed global blockages."""
from collections import deque
import subprocess
from threading import Thread

import numpy as np


def level_rotation(pose):
    r = pose[:3, :3]
    a = np.arctan2(r[1, 0], r[0, 0])
    c, s = np.cos(a), np.sin(a)
    return np.array([[c, s, 0], [-s, c, 0], [0, 0, 1]]) @ r


def envelope(model, frames, base):
    """Vertical extent of the articulated model and underside of the rigid body."""
    top, belly = -np.inf, np.inf
    for link, offset, kind, size in model.shapes:
        t = base @ frames[link] @ offset
        z = t[2, :3]
        if kind == 'sphere':
            radius = size
        elif kind == 'box':
            radius = np.abs(z) @ size
        else:
            radius = np.hypot(*z[:2])*size[0] + abs(z[2])*size[1]
        top = max(top, t[2, 3] + radius)
        if link == "base_link":
            belly = min(belly, t[2, 3] - radius)
    for name, (grid, start) in model.grids.items():
        t = base @ frames[name]
        center = start + (np.array(grid.shape)-1)*model.pitch/2
        radius = np.abs(t[2, :3]) @ (np.array(grid.shape)*model.pitch/2)
        middle = t[2, 3] + t[2, :3] @ center
        top = max(top, middle + radius)
        if name == "base_link":
            belly = min(belly, middle - radius)
    if not np.isfinite(top):
        raise ValueError('Missing articulated geometry')
    return top, belly


def self_voxels(local, rotation, model, frames, half):
    # Model grids use 2 mm samples. A 5 cm occupied voxel can straddle a limb
    # even if its center is outside. Test its interior at center, faces, edges
    # and corners, preselecting only cells intersecting each link's bounds.
    samples = (np.indices((3, 3, 3)).reshape(3, -1).T - 1) * (half - model.pitch/2)
    own = np.zeros(len(local), bool)
    links = []
    for name, (grid, start) in model.grids.items():
        link = frames[name]
        axes = rotation @ link[:3, :3]
        radius = half*np.abs(axes).sum(axis=0)
        # Cull in base_link axes before transforming the few possible matches.
        half_size = (np.array(grid.shape)-1)*(.5*model.pitch)
        middle = link[:3, 3] + link[:3, :3] @ (start + half_size)
        extent = np.abs(link[:3, :3]) @ (half_size + radius)
        links.append((middle, extent, link, axes, grid, start))
    if not links:
        return own
    # Reject distant cells once for the whole articulated body. Compare
    # differences as below so a rounded boundary cannot exclude a link hit.
    centers = np.stack([row[0] for row in links])
    radii = np.max([row[1] for row in links], axis=0)
    low, high = centers.min(axis=0), centers.max(axis=0)
    nearby = np.ones(len(local), bool)
    for i in range(3):
        nearby &= (local[:, i] - low[i] >= -radii[i]) & (local[:, i] - high[i] <= radii[i])
    candidates = np.flatnonzero(nearby)
    if not candidates.size:
        return own
    coords = local[candidates].T
    for middle, extent, link, axes, grid, start in links:
        valid = ~own[candidates]
        for i in range(3):
            valid &= np.abs(coords[i] - middle[i]) <= extent[i]
        idx = candidates[valid]
        if not len(idx):
            continue
        center = (local[idx] - link[:3, 3]) @ link[:3, :3] - start
        points = center[:, None, :] + samples @ axes
        ijk = np.rint(points/model.pitch).astype(int)
        x, y, z = np.moveaxis(ijk, -1, 0)
        rows, cols = np.nonzero((x >= 0) & (x < grid.shape[0]) & (y >= 0) &
                                (y < grid.shape[1]) & (z >= 0) & (z < grid.shape[2]))
        inside = grid[tuple(ijk[rows, cols].T)]
        own[idx[rows[inside]]] = True
    return own


def fuse(bits, volume, origin, pose):
    """Reindex odom voxel centers using the cloud's interpolated factory pose."""
    index = np.flatnonzero(volume)
    world = (np.column_stack((index & 127, (index >> 7) & 127, index >> 14)) + .5)*.05 + origin
    body = (world - pose[:3, 3]) @ pose[:3, :3]
    cells = np.floor((body + [3.2, 3.2, .60])/.05).astype(np.int32)
    x, y, z = cells.T
    valid = (x >= 0) & (x < 128) & (y >= 0) & (y < 128) & (z >= 0) & (z < 24)
    indices = cells[valid]
    # Retain the actual 3D center. Quantizing twice can lift a floor return
    # into a collision layer. Keep collision cells without a voxel counterpart.
    extra = bits.copy()
    extra[tuple(indices.T[::-1])] = 0
    return extra, body[valid], indices


def verify_volume(surface, layers, volume, origin, raw, mount, model, q):
    extra, points, indices = fuse(layers, volume, origin, raw)
    grid, stats = project(surface, extra, level_rotation(raw), mount, model, q,
                          (points, indices, raw[:3, :3]))
    stats.update(collision=int(layers.sum()), volume=int(volume.sum()),
                 collisionOnly=int(extra.sum()), volumeInGrid=len(points))
    return grid, stats


def surface_cost(height, resolution):
    """Steepest measured uphill grade, as a fraction of a right angle.

    Charge the higher surface, not its flat neighbour. Missing heights
    never participate in a difference. No fabricated ground in blind spots.
    """
    rise = np.zeros_like(height)
    for axis in (0, 1):
        a, b = [slice(None)]*2, [slice(None)]*2
        a[axis], b[axis] = slice(None, -1), slice(1, None)
        a, b = tuple(a), tuple(b)
        delta = height[b] - height[a]
        np.fmax(rise[b], delta, out=rise[b])
        np.fmax(rise[a], -delta, out=rise[a])
    return np.rint(99 * np.arctan2(rise, resolution) / (np.pi/2)).astype(np.int8)


def blockage_grid(valid, u, v, hit, supported, height, depth, half, x, y, z, pitch, belly):
    """Only promote solid, height-confirmed vertical faces to global obstacles.

    A disjoint voxel or a partial column remains lethal locally. Never mark
    global free space from terrain, even where the height map is clear.
    """
    shape = height.shape
    ceiling = height[y, x]
    floor = np.full(shape, -1, np.int32)
    np.maximum.at(floor, (y[supported], x[supported]), z[supported])
    in_column = valid & (z > floor[y, x]) & (floor[y, x] >= 0)
    # Each occupied bit appears exactly once. A run has no holes iff its
    # occupied count equals the distance in layers from the floor.
    count = np.zeros(shape, np.int32)
    np.add.at(count, (y[in_column], x[in_column]), 1)
    peak = np.full(shape, -1, np.int32)
    np.maximum.at(peak, (y[in_column], x[in_column]), z[in_column])
    solid = (peak - floor == count) & (floor >= 0)
    confirmed = in_column & hit & solid[y, x] & (np.abs(ceiling-depth) <= half + pitch/2)
    out = np.full(shape, -1, np.int8)
    # Global routing: a continuous face reaching the rigid torso blocks the
    # route. Shorter solid steps carry graded cost, never clearance permission.
    # The local full footprint still treats BOTH as lethal.
    upper = depth[confirmed] + half
    penalty = np.full(len(upper), 100, np.int8)
    if belly > 0:
        low = upper < belly
        penalty[low] = np.ceil(99 * upper[low] / belly).astype(np.int8)
    np.maximum.at(out, (v[confirmed], u[confirmed]), penalty)
    return out


def collision_volume(model, frames, base, obstacles):
    """AS31 body primitives and level-frame JT128 voxel centers, little-endian."""
    if len(model.shapes) != 31:
        raise ValueError('Expected AS2 URDF collision set')
    parts = np.zeros((31, 15), dtype='<f4')
    for row, (link, offset, kind, size) in zip(parts, model.shapes):
        row[:12] = (base @ frames[link] @ offset)[:3].ravel()
        if kind == 'sphere':
            row[12] = size
        elif kind == 'box':
            row[12:] = size
        elif kind == 'cylinder':
            row[[12, 14]] = size
        else:
            raise ValueError('Unexpected AS2 collision geometry')
    if not np.isfinite(parts).all() or not np.isfinite(obstacles).all():
        raise ValueError('Nonfinite AS2 collision scene')
    return parts.tobytes() + obstacles.astype('<f4').tobytes()


def project(surface, bits, tilt, mount, model, joints, voxels=None, *, resolution=.05,
            split_layers=False, with_volume=False):
    if split_layers and voxels is not None:
        raise ValueError('Full volume is verification-only')
    frames = model.poses(joints)
    sensor = mount.copy()
    sensor[:3, :3] = tilt @ mount[:3, :3]
    base = sensor @ np.linalg.inv(model.mount)
    top, belly = envelope(model, frames, base)
    if split_layers and not np.isfinite(belly):
        raise ValueError('Missing base_link geometry')
    index = np.flatnonzero(bits.view(bool) if bits.dtype == np.uint8 else bits)
    x, y, z = index & 127, (index >> 7) & 127, index >> 14
    # This JT128 profile is centered on the body origin in all three axes.
    # Derive physical extents from the validated packet, including Z pitch.
    cell_half = resolution / 2
    center = np.asarray(bits.shape[::-1]) / 2
    body = (np.column_stack((x, y, z)) + .5 - center)*resolution
    split = len(body)
    if voxels is not None:
        points, indices, rotation = voxels
        body = np.vstack((body, points))
        x, y = np.concatenate((x, indices[:, 0])), np.concatenate((y, indices[:, 1]))
    xyz = body @ tilt.T
    xyz[:, 2] += mount[2, 3]
    local = (xyz - base[:3, 3]) @ base[:3, :3]
    axes = tilt.T @ base[:3, :3]
    own = self_voxels(local[:split], axes, model, frames, cell_half)
    if voxels is not None:
        own = np.concatenate((own, self_voxels(local[split:], rotation @ axes,
                                                model, frames, cell_half)))

    # Both maps quantize surfaces. A voxel and the standing plane can
    # represent the same ground when their vertical intervals overlap.
    # Do not use the lowest neighbour (often below the actual floor).
    yy, xx = np.ogrid[:surface.shape[0], :surface.shape[1]]
    yy, xx = (yy + .5 - center[0])*resolution, (xx + .5 - center[0])*resolution
    h = xx*tilt[2, 0] + yy*tilt[2, 1] + surface*tilt[2, 2] + mount[2, 3]
    half = cell_half * np.abs(tilt[2]).sum()
    # Round-off only: HeightMap stores float32; spatial uncertainty comes
    # from the projected voxel dimensions, not a configurable height gate.
    eps = np.spacing(np.float32(abs(mount[2, 3])))
    depth = xyz[:, 2]
    ground = (~own & (np.abs(depth) <= half + cell_half))
    # HeightMap can resolve the surface within a collision voxel. Accept
    # it only if its own interval meets the plane and the voxel overlaps.
    refined = (~own & (np.abs(h[y, x]) <= cell_half + eps)
               & (np.abs(depth - h[y, x]) < half + cell_half - eps))
    support = np.full(surface.shape, -np.inf)
    np.maximum.at(support, (y[ground], x[ground]), depth[ground])
    # Legs may occlude a floor cell. Use the interval of adjacent
    # ground surfaces too, but never bridge across a missing layer.
    padded = np.pad(support, 1, constant_values=-np.inf)
    # Project each touching neighbour independently instead of applying
    # the diagonal allowance to every column, including the center.
    rows, cols = surface.shape
    upper = np.full_like(support, -np.inf)
    shifted = np.empty_like(support)
    for i in range(3):
        for j in range(3):
            shift = resolution*((i-1)*tilt[2, 1] + (j-1)*tilt[2, 0])
            np.subtract(padded[i:i+rows, j:j+cols], shift, out=shifted)
            np.maximum(upper, shifted, out=upper)
    level = upper[y, x]
    ground |= refined
    measured = np.isfinite(h[y, x])
    # An occupied layer touching the ground voxel has no resolved gap.
    # Preserve uncertainty, not a free ray. A separated layer, a taller
    # column, or a return without ground support still marks an obstacle.
    elevated = ~ground & (depth > 0) & (depth - half <= top)
    uncertain = elevated & measured & (depth - half <= level + half + eps)
    hit = elevated & ~uncertain
    clear = ground & measured & (np.abs(depth - h[y, x]) <= half + cell_half)
    u, v = np.floor(xyz[:, :2].T/resolution + center[0]).astype(int)
    valid = ~own & (u >= 0) & (u < 128) & (v >= 0) & (v < 128)
    # HeightMap is the source of graded terrain. A voxel must witness the
    # surface before assigning traversable cost. Unsupported volumes, gaps
    # and overhangs are not converted to free space by a low height reading.
    grid = np.full(surface.shape, -1, np.int8)
    witnessed = valid & clear
    surface_z = np.full(surface.shape, np.nan)
    surface_z[y[witnessed], x[witnessed]] = h[y[witnessed], x[witnessed]]
    costs = surface_cost(surface_z, resolution)
    np.maximum.at(grid, (v[witnessed], u[witnessed]), costs[y[witnessed], x[witnessed]])
    for select, value in ((uncertain, -1), (hit, 100)):
        keep = valid & select
        grid[v[keep], u[keep]] = value
    stats = dict(selfVoxels=int(own.sum()), clearance=float(top),
                 graded=int(((grid > 0) & (grid < 100)).sum()),
                 ambiguousVoxels=int((valid & uncertain).sum()),
                 validHeights=int(np.isfinite(surface).sum()), collision=int(bits.sum()),
                 lethal=int((grid == 100).sum()), free=int((grid == 0).sum()))
    if split_layers:
        blockers = blockage_grid(valid, u, v, hit, valid & ground, h,
                                 depth, half, x, y, z, resolution, belly)
        stats.update(globalBlockers=int((blockers == 100).sum()), belly=float(belly),
                     globalGraded=int(((blockers > 0) & (blockers < 100)).sum()))
        if with_volume:
            return grid, blockers, stats, collision_volume(model, frames, base, xyz[valid & hit])
        return grid, blockers, stats
    return grid, stats


class Maps:
    def __init__(self, directory, *, verify_volume=False):
        self.verify_volume = verify_volume
        self.frames = 0
        self.latest = deque(maxlen=5)
        args = ['/bin/bash', str(directory/'navigation_frontend.sh'), 'maps']
        if verify_volume:
            args.append('--verify-volume')
        self.child = subprocess.Popen(args, stdout=subprocess.PIPE)
        self.thread = Thread(target=self.read, daemon=True)
        self.thread.start()

    def read(self):
        from nav_map_stream import HEADER, VERIFY_HEADER
        header = VERIFY_HEADER if self.verify_volume else HEADER
        size = header.size + 128*128*7 + (77824 if self.verify_volume else 0)
        while True:
            data = self.child.stdout.read(size)
            if len(data) != size:
                return
            ns, resolution, *origin = header.unpack_from(data)
            h = np.frombuffer(data, '<f4', 16384, header.size).reshape(128, 128)
            packed = np.frombuffer(data, np.uint8, offset=header.size+h.nbytes)
            layers = np.unpackbits(packed[:49152]).reshape(24, 128, 128)
            if self.verify_volume:
                volume = np.unpackbits(packed[49152:]).reshape(38, 128, 128)
                self.latest.append((ns, h, layers, volume, origin))
            else:
                self.latest.append((ns, h, layers, resolution))

    def close(self):
        self.child.terminate()
        self.child.wait()
        self.thread.join()
        self.child.stdout.close()

# Releases are flat and immutable. Expose this process's plugin to pluginlib
# without installing into the shared ROS distribution.
_plugin = None


def configure_layer(config):
    import os
    from pathlib import Path
    from tempfile import TemporaryDirectory
    global _plugin
    if _plugin is None:
        tmp = TemporaryDirectory(prefix='as2-costmap-')
        root = Path(tmp.name)
        index = root/'share/ament_index/resource_index'
        for kind, content in [('packages', ''), ('nav2_costmap_2d__pluginlib__plugin', 'layer.xml'),
                              ('nav2_mppi_controller__pluginlib__plugin', 'volume.xml')]:
            folder = index/kind
            folder.mkdir(parents=True)
            (folder/'as2_terrain').write_text(content)
        (root/'lib').mkdir()
        (root/'lib/libas2_layer.so').symlink_to(Path(__file__).with_name('libas2_layer.so').resolve())
        (root/'package.xml').write_text('<package><name>as2_terrain</name></package>')
        (root/'layer.xml').write_text('<library path="as2_layer"><class type="as2::TerrainLayer" '
                                      'base_class_type="nav2_costmap_2d::Layer"/>'
                                      '<class type="as2::BlockageLayer" '
                                      'base_class_type="nav2_costmap_2d::Layer"/></library>')
        (root/'volume.xml').write_text(
            '<library path="as2_layer">'
            '<class type="mppi::critics::AS2VolumeCritic" base_class_type="mppi::critics::CriticFunction"/>'
            '<class type="as2::VolumeValidator" base_class_type="mppi::OptimalTrajectoryValidator"/>'
            '</library>')
        scan = Path(__file__).with_name('libas2_scan.so')
        if scan.is_file():
            folder = index/'nav2_core__pluginlib__plugin'
            folder.mkdir()
            (folder/'as2_terrain').write_text('scan.xml')
            (root/'lib'/scan.name).symlink_to(scan.resolve())
            rotation = scan.with_name('libnav2_regulated_pure_pursuit_controller.so')
            if rotation.is_file():
                (root/'lib'/rotation.name).symlink_to(rotation.resolve())
            (root/'scan.xml').write_text('<library path="as2_scan"><class type="as2::ScanController" '
                                         'base_class_type="nav2_core::Controller"/></library>')
        os.environ['AMENT_PREFIX_PATH'] = tmp.name + os.pathsep + os.environ['AMENT_PREFIX_PATH']
        _plugin = tmp
    # Only decimate visualization markers. Keep the optimizer batch and horizon.
    controller = config['controller_server']['ros__parameters']['FollowPath']
    if 'AS2VolumeCritic' not in controller['critics']:
        controller['critics'].append('AS2VolumeCritic')
    controller['TrajectoryValidator']['plugin'] = 'as2::VolumeValidator'
    controller.update(visualize=True, TrajectoryVisualizer={
        'trajectory_step': (controller['batch_size'] + 31)//32,
        'time_step': (controller['time_steps'] + 7)//8})
    if Path(__file__).with_name('libas2_scan.so').is_file():
        from nav_scan import configure_nav2
        configure_nav2(config, Path(__file__).parent)
    for name in ('local_costmap', 'global_costmap'):
        params = config[name][name]['ros__parameters']
        plugin = 'as2::BlockageLayer' if name == 'global_costmap' else 'as2::TerrainLayer'
        params['obstacle_layer'] = {'plugin': plugin}
