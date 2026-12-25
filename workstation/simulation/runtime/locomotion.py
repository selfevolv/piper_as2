"""Level-floor quadruped torque control. No root actuation."""

import numpy as np
import mujoco as mj
from math import cos, sin, atan2

SIDE = np.array([-1, 1, -1, 1])
HIP = np.array([[0.2119, -0.06], [0.2119, 0.06], [-0.2119, -0.06], [-0.2119, 0.06]])
ORDER = (0, 3, 1, 2)
T = 0.126


def rot(a):
    return np.array([[cos(a), sin(a)], [-sin(a), cos(a)]])


def solve(x, y, z):
    # Same offset-hip, two-link geometry as renderers/gait.js.
    h = np.sqrt(np.maximum(0.008, y * y + z * z - 0.1054**2))
    knee = -np.arccos(
        np.clip((x * x + h * h - 0.212**2 - 0.21344**2) / (2 * 0.212 * 0.21344), -0.99, 0.999)
    )
    return np.stack(
        [
            np.arctan2(y, -z) - np.arctan2(SIDE * 0.1054, h),
            np.arctan2(-x, h) - np.arctan2(0.21344 * np.sin(knee), 0.212 + 0.21344 * np.cos(knee)),
            knee,
        ],
        axis=1,
    ).ravel()


class Gait:
    def __init__(self, m, d):
        self.m = m
        joints = m.actuator_trnid[:12, 0]
        self.q = m.jnt_qposadr[joints]
        self.v = m.jnt_dofadr[joints]
        self.feet = [
            next(
                i
                for i in range(m.ngeom)
                if m.geom_bodyid[i] == m.jnt_bodyid[j]
                and m.geom_type[i] == mj.mjtGeom.mjGEOM_SPHERE
                and abs(m.geom_size[i, 0] - 0.028) < 1e-6
            )
            for j in joints[2::3]
        ]
        self.floor = m.geom("floor").id
        self.nominal = d.geom_xpos[self.feet, :2].copy()
        self.anchor = self.nominal.copy()
        self.xy = d.qpos[:2].copy()
        self.heading = 0.0
        self.label = "站立"
        self.until = 0.0
        self.seq = 0
        self.speed = np.zeros(3)
        self.target = d.qpos[self.q].copy()
        self.dt = m.opt.timestep

    def contacts(self, d):
        support = {int(i) for c in d.contact if self.floor in c.geom for i in c.geom}
        return [i in support for i in self.feet]

    def step(self, d, command, loaded=False):
        dt = self.dt
        R = d.body("base_link").xmat.reshape(3, 3)
        yaw = atan2(R[1, 0], R[0, 0])
        self.speed += np.clip(command - self.speed, -1.5 * dt, 1.5 * dt)
        v = self.speed[:2] @ rot(yaw)
        w = self.speed[2]
        self.xy += dt * v
        self.heading += dt * w
        if d.time >= self.until:
            if self.until:
                self.anchor[self.foot] = self.goal
                self.until = 0.0
            if (
                np.linalg.norm(self.speed * [1, 1, 0.3]) > 0.026
                or np.max(
                    np.linalg.norm((self.anchor - self.xy) @ rot(-self.heading) - self.nominal, axis=1)
                )
                > 0.085
            ):
                self.lift = 0.025 if loaded else 0.041
                self.foot = i = ORDER[self.seq % 4]
                self.seq += 1
                self.until = d.time + T
                self.goal = self.xy + v * 2.5 * T + self.nominal[i] @ rot(self.heading + w * 2.5 * T)
        self.label = "行走" if self.until else "站立"
        feet = self.anchor.copy()
        # Shorten the high side on tilt, with angular-rate damping.
        correction = self.nominal @ (0.85 * R[2, :2] + 0.018 * np.array([-d.qvel[4], d.qvel[3]]))
        z = np.full(4, -0.324)
        if self.until:
            phase = 1 - (self.until - d.time) / T
            feet[self.foot] += (self.goal - feet[self.foot]) * (0.5 - 0.5 * cos(np.pi * phase))
            z[self.foot] += self.lift * sin(np.pi * phase) ** 2
        xy = (feet - self.xy) @ rot(-self.heading) - HIP
        target = solve(*xy.T, z)
        rate = (target - self.target) / dt
        self.target = target
        adjusted = solve(*xy.T, z + np.clip(correction, -0.012, 0.012))
        d.ctrl[:12] = np.clip(
            650 * (adjusted - d.qpos[self.q]) + 10 * (rate - d.qvel[self.v]),
            *self.m.actuator_ctrlrange[:12].T,
        )
