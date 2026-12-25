"""Shared NumPy geometry for ROS simulation and the standalone onboard release."""
from math import pi
import numpy as np


def vector(value, size):
    v = np.asarray(value, dtype=float)
    if v.shape != (size,) or not np.isfinite(v).all():
        raise ValueError(f"expected {size} finite numbers")
    return v


def rigid(m):
    m = np.asarray(m, dtype=float)
    if (m.shape != (4, 4) or not np.isfinite(m).all()
            or not np.allclose(m[3], [0, 0, 0, 1])
            or not np.allclose(m[:3, :3].T @ m[:3, :3], np.eye(3))
            or not np.isclose(np.linalg.det(m[:3, :3]), 1)):
        raise ValueError("invalid rigid transform")
    return m


def project(xyz, footprint_lidar, *, height, distance, self_box, bins=720):
    """Nearest obstacle per angular bin after tilt and translation compensation."""
    return project_with_cloud(xyz, footprint_lidar, height=height, distance=distance,
                              self_box=self_box, bins=bins)[0]


def project_with_cloud(xyz, footprint_lidar, *, height, distance, self_box, bins=720):
    """Return the scan and the full finite footprint cloud before scan clipping."""
    low, high = vector(height, 2)
    near, far = vector(distance, 2)
    xmin, ymin, xmax, ymax = vector(self_box, 4)
    if not (low < high and 0 < near < far and xmin < xmax and ymin < ymax
            and type(bins) is int and 4 <= bins <= 8192):
        raise ValueError("invalid scan settings")
    m = rigid(footprint_lidar)
    xyz = np.asarray(xyz, dtype=float)
    if xyz.ndim != 2 or xyz.shape[1] != 3:
        raise ValueError("expected Nx3 cloud")
    finite = np.isfinite(xyz)
    if not finite.all():
        xyz = xyz[finite.all(axis=1)]
    cloud = xyz @ m[:3, :3].T + m[:3, 3]
    x, y, z = cloud.T
    own = (x >= xmin) & (x <= xmax) & (y >= ymin) & (y <= ymax)
    selected = ~own & (z >= low) & (z <= high)
    x, y = x[selected], y[selected]
    r = np.hypot(x, y)
    valid = (r >= near) & (r <= far)
    inc = 2*pi / bins
    indices = np.rint((np.arctan2(y[valid], x[valid]) + pi)/inc).astype(int) % bins
    ranges = np.full(bins, np.inf, dtype=np.float32)
    np.minimum.at(ranges, indices, r[valid])
    return dict(angle_min=-pi, angle_max=pi-inc, angle_increment=inc,
                range_min=near, range_max=far, ranges=ranges), cloud


def gravity_frame(acceleration):
    """Level camera_init with stationary accelerometer samples, preserving zero heading."""
    up = acceleration / np.linalg.norm(acceleration)
    left = np.cross(up, [1., 0., 0.])
    left /= np.linalg.norm(left)
    frame = np.eye(4)
    frame[:3, :3] = [np.cross(left, up), left, up]
    return frame
