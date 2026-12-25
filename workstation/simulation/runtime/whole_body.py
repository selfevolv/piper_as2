"""Body-frame planar twist + six arm rates, projected from Mink's full MJCF QP."""

from time import perf_counter

import mink
import mujoco as mj
import numpy as np
import qpsolvers

PERIOD = 0.02
SPEED = np.array([0.32, 0.24, 0.52, 1.0, 1.0, 1.0, 1.3, 1.3, 1.5])
ACCEL = np.array([0.65, 0.6, 1.0, 3.0, 3.0, 3.0, 4.0, 4.0, 5.0])
ARM = [f"joint{i}" for i in range(1, 7)]
FINGERS = ["left_finger", "right_finger"]
LINKS = ["piper_base_link", *[f"link{i}" for i in range(1, 7)], *FINGERS]


def dexterity(j):
    """Yoshikawa volume and gradient of regularized log volume for a serial 6R arm."""
    v, w = j[:3].T, j[3:].T
    # H[k,:,i] = partial J_i / partial q_k in world coordinates.
    i, k = np.indices((6, 6))
    linear = np.cross(w[np.minimum(i, k)], v[np.maximum(i, k)])
    angular = np.cross(w[:, None, :], w[None, :, :]) * (i < k)[..., None]
    h = np.concatenate((linear, angular), axis=2)
    dual = np.linalg.solve(j @ j.T + 1e-4 * np.eye(6), j)
    return abs(np.linalg.det(j)), np.einsum("kij,ji->k", h, dual)


def collision_pairs(model):
    groups = {name: [] for name in LINKS}
    chassis, obstacles = [], []
    for idx, b in enumerate(model.geom_bodyid):
        if not (model.geom_contype[idx] or model.geom_conaffinity[idx]):
            continue
        name = model.body(b).name
        if name == "gripper_base":
            name = "link6"
        if name in groups:
            groups[name].append(idx)
        elif name != "payload" and model.geom(idx).name != "floor":
            (chassis if model.body_rootid[b] == model.body("base_link").id else obstacles).append(idx)
    arm = sum(groups.values(), [])
    # The block may touch the jaws, but not the wrist, arm or vehicle.
    rigid = chassis + sum([groups[name] for name in LINKS[:-2]], [])
    pairs = [
        (arm, chassis),
        (arm + chassis, obstacles),
        (arm, [model.geom("floor").id]),
        (rigid, [model.geom("block").id]),
    ]
    for n, name in enumerate(LINKS[:7]):
        pairs.append((groups[name], sum([groups[s] for s in LINKS[n + 2 :]], [])))
    return [(a, b) for a, b in pairs if a and b]


class ClearanceLimit(mink.CollisionAvoidanceLimit):
    """Recover closest separation from Mink's monotone velocity damper."""

    def compute_qp_inequalities(self, configuration, dt):
        rows = super().compute_qp_inequalities(configuration, dt)
        h = rows.h
        self.distance = self.collision_detection_distance
        if h is not None and np.isfinite(h).any():
            self.distance = self.minimum_distance_from_collisions + float(np.min(h)) / self.gain
            if np.min(h) <= 0:
                # At the safety boundary the velocity damper saturates at zero.
                self.distance = min(
                    mj.mj_geomDistance(
                        self.model,
                        configuration.data,
                        *self.geom_id_pairs[i],
                        self.minimum_distance_from_collisions,
                        None,
                    )
                    for i in np.flatnonzero(h <= 0)
                )
        return rows


class WholeBodyController:
    def __init__(self, m, home):
        self.m = m
        self.q = mink.Configuration(m)
        self.arm = np.array([m.joint(j).dofadr[0] for j in ARM])
        self.pos = np.array([m.joint(j).qposadr[0] for j in ARM])
        self.ranges = np.array([m.joint(j).range for j in ARM])
        self.frame = mink.FrameTask("end_effector", "site", 1.0, 0.22, gain=0.07)
        weights = np.zeros(m.nv)
        weights[self.arm] = 0.026
        self.posture = mink.PostureTask(m, weights, gain=0.008)
        self.posture.set_target(home.copy())
        self.collision = ClearanceLimit(
            m,
            collision_pairs(m),
            gain=0.03,
            minimum_distance_from_collisions=0.004,
            collision_detection_distance=0.28,
        )
        self.limits = [
            # Reserve tracking margin before solving so base motion can compensate.
            mink.ConfigurationLimit(
                m, gain=0.035,
                min_distance_from_limits=0.006 if m.jnt_type[0] == mj.mjtJoint.mjJNT_FREE else 0.0,
            ),
            mink.VelocityLimit(m, dict(zip(ARM, SPEED[3:]))),
            self.collision,
        ]
        self.u = np.zeros(9)
        self.ms = self.manipulability = 0.0
        self.clearance = 0.1

    def projection(self, d):
        p = np.zeros((self.m.nv, 9))
        R = d.body("base_link").xmat.reshape(3, 3)
        if self.m.jnt_type[0] == mj.mjtJoint.mjJNT_FREE:
            yaw = np.arctan2(R[1, 0], R[0, 0])
            c, s = np.cos(yaw), np.sin(yaw)
            p[:2, :2] = [[c, -s], [s, c]]
            p[3:6, 2] = R[2]
        else:
            p[:3, :3] = R
        p[self.arm, 3:] = np.eye(6)
        return p

    def solve(self, d, target, quat, fixed=False, loaded=False):
        start = perf_counter()
        if not np.isfinite(d.qpos).all() or not np.isfinite(d.qvel).all():
            raise ValueError("状态反馈无效")
        self.q.update(d.qpos)
        mj.mj_fwdPosition(self.m, self.q.data)
        p = self.projection(d)
        jac = np.empty((6, self.m.nv))
        site = d.site("end_effector")
        mj.mj_jacSite(self.m, d, jac[:3], jac[3:], site.id)
        self.manipulability, gradient = dexterity(jac[:, self.arm])
        self.frame.set_orientation_cost(0.22 if quat is not None else 0.0)
        if quat is None:
            quat = np.empty(4)
            mj.mju_mat2Quat(quat, site.xmat)
        delta = target - site.xpos
        waypoint = site.xpos + delta * min(
            1.0, (0.035 if loaded else 0.075) / max(np.linalg.norm(delta), 1e-9)
        )
        self.frame.set_target(mink.SE3.from_rotation_and_translation(mink.SO3(quat), waypoint))
        qp = mink.build_ik(self.q, [self.frame, self.posture], PERIOD, limits=self.limits)
        # Eliminate the quadratic task slack analytically (FrameTask residual).
        dist = np.linalg.norm(target - site.xpos)
        reach = np.linalg.norm((target - d.body("piper_base_link").xpos)[:2])
        q = d.qpos[self.pos]
        margin = np.minimum(q - self.ranges[:, 0], self.ranges[:, 1] - q)
        risk = np.max(np.exp(-np.maximum(margin, 0) / 0.12))
        singular = 0.001 / (self.manipulability + 0.001)
        demand = 1 / (1 + np.exp(np.clip((0.55 - reach) * 30, -50, 50)))
        weight = 0.012 + 1.5 * (1 - demand) ** 3 * (1 - risk) ** 2 * (1 - singular) ** 2
        weight += 0.07 * np.exp(-dist / 0.04)
        reg = np.r_[weight, weight, weight * 0.5 + 0.09, 0.001 + 0.009 * np.exp(-margin / 0.15)]
        smooth = 0.003
        H = p.T @ qp.P @ p + np.diag(reg + smooth)
        c = p.T @ qp.q / PERIOD - smooth * self.u
        c[3:] -= 0.00004 * np.clip(gradient, -4, 4)
        G = qp.G @ p
        active = np.isfinite(qp.h) & np.any(G != 0, axis=1)
        bounds = qp.h[active] / PERIOD
        G = G[active]
        cap = SPEED.copy()
        cap[:3] *= (0.15 + 0.85 * np.tanh(dist / 0.17)) * (0.55 if loaded else 1.0)
        step = ACCEL * PERIOD
        lo = np.maximum(self.u - step, np.minimum(-cap, self.u + step))
        hi = np.minimum(self.u + step, np.maximum(cap, self.u - step))
        if fixed:
            lo[:3] = hi[:3] = 0.0
        u = qpsolvers.solve_qp(H, c, G, bounds, lb=lo, ub=hi, solver="daqp")
        if (
            u is None
            or not np.isfinite(u).all()
            or np.any(G @ u > bounds + 1e-5)
            or np.any(u < lo - 1e-5)
            or np.any(u > hi + 1e-5)
        ):
            raise RuntimeError("速度或安全距离约束不可行")
        self.clearance = self.collision.distance
        self.ms = (perf_counter() - start) * 1000
        if self.ms > PERIOD * 1000:
            raise TimeoutError("QP 控制周期超时")
        self.u = u
        return u
