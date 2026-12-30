"""Merge ground-frame RTAB-Map observations into a new, independently savable survey."""
import json
import math

import numpy as np

from mapping.grid.grid import FREE, OCCUPIED, UNKNOWN, counts
from mapping.grid.grid_io import read_map
from mapping.registration.local_map import read_reference_map


def merge_survey(folder, xyz, poses, kind, radius=None, *, raster):
    """Each xyz frame and its sensor pose already share the parent's map frame."""
    if kind not in ("extend", "patch") or len(xyz) != len(poses) or not poses:
        raise ValueError("需要逐帧配对的点云和轨迹")
    patch = kind == "patch"
    if patch and (not isinstance(radius, (int, float)) or not math.isfinite(radius) or radius <= 0):
        raise ValueError("补扫半径无效")
    base = read_map(folder, max_cells=16 * 1024**2)
    metadata = json.loads((folder / "registration.json").read_bytes())
    height = metadata.get("lidarHeight")
    if metadata.get("heightFrame") != "ground" or not isinstance(height, (float, int)) or not math.isfinite(height):
        raise ValueError("原地图缺少地面参考和雷达高度")
    reference = read_reference_map(folder)
    resolution = base["resolution"]
    origin = np.array(base["origin"])
    size = np.array([base["width"], base["height"]])
    center = np.asarray(poses[0]["map_T_sensor"])[:2, 3]

    def indices(points):
        return np.floor((points[:, :2] - origin) / resolution).astype(np.int64)

    def region(points):
        cells = indices(points)
        inside = ((cells >= 0) & (cells < size)).all(axis=1)
        # Respect the requested circle independently for PCD points and cell centers.
        return (inside & (np.linalg.norm(points[:, :2] - center, axis=1) <= radius)
                & (np.linalg.norm(origin + (cells + .5) * resolution - center, axis=1) <= radius))

    frames = []
    low, high = np.zeros(2, dtype=int), size.copy()
    for cloud, row in zip(xyz, poses):
        pose = np.asarray(row["map_T_sensor"], dtype=float)
        points = np.asarray(cloud, dtype=np.float32)
        if (pose.shape != (4, 4) or not np.isfinite(pose).all() or points.ndim != 2
                or points.shape[1] != 3 or not np.isfinite(points).all()):
            raise ValueError("点云或位姿格式错误")
        position = pose[:3, 3]
        distance = np.linalg.norm(points - position, axis=1)
        points = points[(distance > .27) & (distance < 12)]
        if patch:
            points = points[region(points)]
        if len(points):
            cells = indices(points)
            low = np.minimum(low, cells.min(axis=0))
            high = np.maximum(high, cells.max(axis=0) + 1)
            frames.append(points)

    width, height_cells = map(int, high - low)
    if width * height_cells > 16 * 1024**2:
        raise ValueError("续建结果超过栅格容量")
    # Sample native RTAB cells at the parent grid's world-space cell centres.
    # Respect parent coordinates, even for historical 10 cm maps.
    gx, gy, rows, cols = np.frombuffer(raster, "<f8", count=4)
    if (not np.isfinite([gx, gy, rows, cols]).all() or rows < 1 or cols < 1
            or int(rows) != rows or int(cols) != cols or rows*cols != len(raster)-32):
        raise ValueError("RTAB-Map 补扫栅格尺寸错误")
    native = np.frombuffer(raster, "i1", offset=32).reshape(int(rows), int(cols))
    if not np.isin(native, [-1, 0, 100]).all():
        raise ValueError("RTAB-Map 补扫栅格值无效")
    xs = origin[0] + (np.arange(low[0], high[0])+.5)*resolution
    ys = origin[1] + (np.arange(low[1], high[1])+.5)*resolution
    ix = np.floor((xs-gx)/.05).astype(int)
    iy = np.floor((ys-gy)/.05).astype(int)
    valid_x, valid_y = (ix >= 0) & (ix < cols), (iy >= 0) & (iy < rows)
    cells = native[np.ix_(iy[valid_y], ix[valid_x])]
    observed = np.full((height_cells, width), UNKNOWN, dtype=np.uint8)
    observed[np.ix_(valid_y, valid_x)] = np.select([cells == 0, cells == 100], [FREE, OCCUPIED], UNKNOWN)
    if patch:
        observed[(xs-center[0])**2 + (ys[:, None]-center[1])**2 > radius**2] = UNKNOWN
    pixels = np.full_like(observed, UNKNOWN)
    x, y = -low
    pixels[y:y+size[1], x:x+size[0]] = np.reshape(base["pixels"], size[::-1])
    changed = observed != UNKNOWN
    if not patch:
        changed &= pixels == UNKNOWN
    if not changed.any():
        raise ValueError("补扫范围内没有足够观测" if patch else "没有新观测覆盖未知区域")

    # Remove old obstacle returns only where RTAB-Map cleared a column.
    # Retain upper structure, ground and all points outside the patch.
    if patch:
        ids = np.flatnonzero(region(reference) & (reference[:, 2] >= .10) & (reference[:, 2] <= 1.20))
        i, j = indices(reference[ids]).T
        reference = np.delete(reference, ids[observed[j, i] == FREE], axis=0)
    pixels[changed] = observed[changed]
    additions = []
    for points in frames:
        i, j = (indices(points) - low).T
        additions.append(points[changed[j, i]])
    added = np.concatenate(additions) if additions else np.empty((0, 3), dtype=np.float32)
    # Keep an actual return per voxel; averaging may move samples across the crop.
    def voxels(points):
        return np.floor((points - [*origin, 0]) / resolution).astype(np.int32)

    # Preserve existing density without accumulating duplicate returns on revisits.
    keys = np.vstack((voxels(reference), voxels(added)))
    _, first = np.unique(keys, axis=0, return_index=True)
    cloud = np.vstack((reference, added[first[first >= len(reference)] - len(reference)]))
    grid = dict(width=width, height=height_cells, resolution=resolution,
                origin=(origin + low * resolution).tolist(), pixels=pixels.ravel().tolist(), cells=counts(pixels))
    registration = dict(heightFrame="ground", lidarHeight=height, parentVersion=base["version"],
                        parent=folder.name, kind=kind, observedCells=int(changed.sum()))
    if patch:
        registration.update(center=center.tolist(), radius=radius)
    return grid, cloud, poses, registration
