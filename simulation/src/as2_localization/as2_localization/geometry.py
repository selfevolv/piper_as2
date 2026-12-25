"""Right-handed transforms. T_parent_child maps child coordinates into parent."""
from math import atan2, cos, sin
import numpy as np
import mujoco as mj

from shared.scan_projection import project as project, rigid, vector


def transform(xyz, xyzw):
    q = vector(xyzw, 4)
    if abs(q @ q - 1) > 1e-4:
        raise ValueError("quaternion not normalized")
    rotation = np.empty(9)
    mj.mju_quat2Mat(rotation, np.roll(q, 1) / np.linalg.norm(q))
    m = np.eye(4)
    m[:3, :3] = rotation.reshape(3, 3)
    m[:3, 3] = vector(xyz, 3)
    return m


def planar(x, y, yaw):
    return transform((x, y, 0), (0, 0, sin(yaw/2), cos(yaw/2)))


def footprint(odom_base):
    m = rigid(odom_base)
    if np.hypot(m[1, 0], m[0, 0]) < 1e-6:
        raise ValueError("unobservable yaw")
    yaw = atan2(m[1, 0], m[0, 0])
    flat = planar(m[0, 3], m[1, 3], yaw)
    return flat, np.linalg.inv(flat) @ m


class Odometry:
    """Estimate planar twist from successive corrected poses, never substitute zero."""
    def __init__(self, sensor_base, max_dt=.25):
        self.mount = rigid(sensor_base).copy()
        if not 0 < max_dt <= 1:
            raise ValueError("invalid max_dt")
        self.max_dt = max_dt
        self.previous = None

    def observe(self, stamp_ns, odom_sensor):
        if not isinstance(stamp_ns, int) or stamp_ns <= 0:
            raise ValueError("invalid device time")
        flat, body = footprint(rigid(odom_sensor) @ self.mount)
        twist = None
        if self.previous:
            stamp, pose = self.previous
            dt = (stamp_ns-stamp) / 1e9
            if dt <= 0:
                raise ValueError("old device time")
            if dt <= self.max_dt:
                delta = np.linalg.inv(flat) @ pose
                twist = -np.array([delta[0, 3], delta[1, 3], atan2(delta[1, 0], delta[0, 0])]) / dt
        self.previous = stamp_ns, flat
        return flat, body, twist
