"""Convert a Z-up triangle surface into a connected, height-aware planar operating layer."""

import math

import numpy as np
from numba import njit
from scipy import ndimage

# Planar AS2 envelope. Vertical faces and overhangs below this clearance block travel.
CLEARANCE = 0.56
ROUGHNESS = 0.085
MAX_GRADE = 0.5


@njit(cache=True)
def raster(vertices, faces, solid, layers, floor, blocked, res, obstacles):
    """Scan-convert triangle centres. Also trace edges of steep and vertical faces."""
    h, w = floor.shape
    for index, face in enumerate(faces):
        a, b, c = vertices[face[0]], vertices[face[1]], vertices[face[2]]
        ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
        nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        steep = (nx * nx + ny * ny) > (0.95 * res * nz) ** 2
        if (steep or solid[index]) and not obstacles:
            continue
        if steep:
            # A wall can project to a line with zero XY pixel centres.
            for k in range(3):
                p, q = vertices[face[k]], vertices[face[(k + 1) % 3]]
                n = max(1, math.ceil(2 * max(abs(p[0] - q[0]), abs(p[1] - q[1]), abs(p[2] - q[2]) / res)))
                for i in range(n + 1):
                    t = i / n
                    x = int(p[0] + (q[0] - p[0]) * t)
                    y = int(p[1] + (q[1] - p[1]) * t)
                    if 0 <= x < w and 0 <= y < h:
                        dz = p[2] + (q[2] - p[2]) * t - floor[y, x]
                        if ROUGHNESS < dz < CLEARANCE:
                            blocked[y, x] = True
        if abs(nz) < 1e-10:
            continue
        for y in range(max(0, int(min(a[1], b[1], c[1]))), min(h, int(max(a[1], b[1], c[1])) + 1)):
            dy = y + 0.5 - a[1]
            for x in range(max(0, int(min(a[0], b[0], c[0]))), min(w, int(max(a[0], b[0], c[0])) + 1)):
                dx = x + 0.5 - a[0]
                u, v = (dx * vy - dy * vx) / nz, (dy * ux - dx * uy) / nz
                if u < -1e-7 or v < -1e-7 or u + v > 1.0000001:
                    continue
                z = a[2] + u * uz + v * vz
                if obstacles:
                    # Closed rock pieces may have a bottom cap coincident with the floor.
                    if (-0.02 if solid[index] else ROUGHNESS) < z - floor[y, x] < CLEARANCE:
                        blocked[y, x] = True
                else:
                    for j in range(layers.shape[2]):
                        if np.isnan(layers[y, x, j]):
                            layers[y, x, j] = z
                            break
                        if abs(layers[y, x, j] - z) < 0.01:
                            break


@njit(cache=True)
def connected_floor(layers, floor, cx, cy, res):
    """Select the continuous deck reached from the actual spawn, not the lowest rock."""
    h, w = floor.shape
    todo = np.empty(w * h, np.int32)
    todo[0] = cy * w + cx
    head, tail = 0, 1
    while head < tail:
        i = todo[head]
        head += 1
        y, x = i // w, i % w
        for dx, dy in ((0, 1), (1, 0), (0, -1), (-1, 0)):
            p, q = x + dx, y + dy
            if p < 0 or q < 0 or p >= w or q >= h or not np.isnan(floor[q, p]):
                continue
            diff = max(0.045, res * 0.75)
            for z in layers[q, p]:
                if np.isnan(z):
                    break
                delta = abs(z - floor[y, x])
                # Tile seams can contain two overlapping ground skins. Follow
                # the upper one within the step limit, never a lower shell.
                if delta < diff and (np.isnan(floor[q, p]) or z > floor[q, p]):
                    floor[q, p] = z
            if np.isfinite(floor[q, p]):
                todo[tail] = q * w + p
                tail += 1


def height_grid(mesh, resolution=None):
    lo, hi = mesh.bounds[:, :2]
    # Limit the dense working set for the long copper mine, preserving the full survey.
    res = resolution or max(0.05, math.ceil(100 * math.sqrt(np.prod(hi - lo) / 14_000_000)) / 100)
    if not 0 < res <= 0.25 or max(abs(lo).max(), abs(hi).max()) > 3000:
        raise ValueError(f"Check mesh units or bounds before building {mesh.bounds}")
    origin = np.floor(lo / res) * res - 2.5 * res
    w, h = np.ceil((hi - origin) / res).astype(int) + 3
    cx, cy = np.floor(-origin / res).astype(int)
    vertices = np.array(mesh.vertices, dtype=float)
    vertices[:, :2] = (vertices[:, :2] - origin) / res
    faces = np.asarray(mesh.faces)
    solid = mesh.face_attributes.get("solid", np.zeros(len(faces), bool))
    layers = np.full((h, w, 6), np.nan, np.float32)
    floor = np.full((h, w), np.nan, np.float32)
    blocked = np.zeros((h, w), bool)
    raster(vertices, faces, solid, layers, floor, blocked, res, False)
    seed = layers[cy, cx]
    if not np.any(np.abs(seed) < 0.3):
        raise ValueError(f"Spawn is not on the surface: {seed}")
    floor[cy, cx] = seed[np.nanargmin(abs(seed))]
    connected_floor(layers, floor, cx, cy, res)
    del layers
    raster(vertices, faces, solid, np.empty((0, 0, 0), np.float32), floor, blocked, res, True)
    # Reject sustained steep grades at chassis scale, tolerating small surface noise.
    r = max(1, round(0.2 / res))
    for axis in (0, 1):
        dz = np.roll(floor, r, axis) - np.roll(floor, -r, axis)
        blocked |= np.abs(dz) > 2 * r * res * MAX_GRADE
    free = np.isfinite(floor) & ~blocked
    if not free[cy, cx]:
        raise ValueError("Obstruction or excessive slope at spawn")
    seed = np.zeros_like(free)
    seed[cy, cx] = True
    valid = ndimage.binary_propagation(seed, mask=free)
    floor[~valid] = np.nan
    return floor, dict(x=float(origin[0]), y=float(origin[1]), res=res, w=int(w), h=int(h))


def rectangles(floor, grid):
    """Run-length merge the one-cell closed boundary, including diagonal corners."""
    free = np.isfinite(floor)
    edge = ndimage.binary_dilation(free, structure=np.ones((3, 3), bool)) & ~free
    res, x0, y0 = grid["res"], grid["x"], grid["y"]
    boxes, previous = [], {}
    for j, row in enumerate(edge):
        current = {}
        ends = np.flatnonzero(np.diff(row, prepend=False, append=False))
        for a, b in ends.reshape(-1, 2):
            if (a, b) in previous:
                box = previous[a, b]
                box[3] = y0 + (j + 1) * res
            else:
                box = [x0 + a * res, y0 + j * res, x0 + b * res, y0 + (j + 1) * res]
                boxes.append(box)
            current[a, b] = box
        previous = current
    return np.round(boxes, 5)


def example(floor, grid):
    """Choose a short unobstructed out-and-back survey with sufficient turning space."""
    res = grid["res"]
    cx, cy = (int(-grid[k] / res) for k in ("x", "y"))
    n = math.ceil(13 / res)
    x0, y0 = max(0, cx - n), max(0, cy - n)
    local = floor[y0 : cy + n + 1, x0 : cx + n + 1]
    space = ndimage.distance_transform_edt(np.isfinite(local)) * res
    if space[cy - y0, cx - x0] < 0.65:
        raise ValueError(f"Insufficient clearance at spawn: {space[cy - y0, cx - x0]:.3f} m")
    a = np.linspace(-math.pi, math.pi, 361)
    d = np.arange(0.0, 10.0, res)
    rays = np.stack((np.cos(a), np.sin(a)), axis=1)
    xy = np.rint(rays[:, None, :] * d[None, :, None] / res).astype(int) + (cx - x0, cy - y0)
    x, y = xy.transpose(2, 0, 1)
    ok = (x >= 0) & (x < space.shape[1]) & (y >= 0) & (y < space.shape[0])
    clearance = np.zeros_like(x, dtype=float)
    clearance[ok] = space[y[ok], x[ok]]
    allowed = np.logical_and.accumulate(clearance >= 0.78, axis=1)
    ranges = allowed.sum(axis=1) * res
    score = (
        np.minimum(ranges, 8.0) + np.minimum(clearance * allowed, 1.6).mean(axis=1) * 0.6 + 0.45 * rays[:, 0]
    )
    j = score.argmax()
    length = min(6.0, ranges[j] - 0.4)
    if length < 2.0:
        raise ValueError(f"Select a clearer entrance, only {length:.2f} m available")

    def point(distance):
        return (rays[j] * distance).round(3).tolist()

    return dict(
        survey=[point(min(8.0, length + 1.0)), [0.0, 0.0]],
        goal=[*point(length), round(math.degrees(a[j]), 2)],
        patrol=[point(length * 0.48), point(length)],
    )
