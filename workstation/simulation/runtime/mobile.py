"""MuJoCo walking or planar AS2 transport, actuated PiPER and free grasp object."""

import xml.etree.ElementTree as ET
import mujoco as mj
import numpy as np

from perception.state.robot_state import JOINTS
from simulation.runtime.physics import load_model
from simulation.scenes.piper_model import attach, HOME
from simulation.runtime.whole_body import WholeBodyController, PERIOD, ARM, LINKS, SPEED, ACCEL

STANCE = [0, 0.75, -1.5] * 4
PICK = (0.67, 0, 0.49)
PLACE = (0.67, 0.41, 0.49)


def scene(xml, extra, pick, place, width, walking):
    root = ET.fromstring(attach(xml))
    base = root.find(".//body[@name='base_link']")
    if not walking:
        base.remove(base.find("joint"))
    base.set("pos", "0 0 .35")
    for name, axis in [] if walking else zip(("x", "y", "yaw"), ("1 0 0", "0 1 0", "0 0 1")):
        ET.SubElement(base, "joint", name=name, axis=axis, type="hinge" if name == "yaw" else "slide")
        ET.SubElement(
            root.find("actuator"),
            "velocity",
            joint=name,
            name=name,
            kv="150" if name == "yaw" else "1400",
            forcerange="-90 90",
        )
    for sensor in ("accelerometer", "gyro", "velocimeter"):
        root.find("sensor").insert(0, ET.Element(sensor, site="imu"))
    world = root.find("worldbody")
    world.extend(ET.fromstring(f"<extra>{extra}</extra>"))
    for name, (x, y, z) in zip(("pickup", "destination"), (pick, place)):
        ET.SubElement(
            world,
            "geom",
            type="box",
            name=name,
            pos=f"{x} {y} {z - 0.055}",
            size=".13 .13 .025",
            rgba=".46 .34 .24 1",
        )
    payload = ET.SubElement(world, "body", name="payload", pos=" ".join(map(str, pick)))
    ET.SubElement(payload, "freejoint")
    ET.SubElement(
        payload,
        "geom",
        type="box",
        name="block",
        size=f".018 {width / 2} .03",
        mass=".055",
        friction="1.1 .004 .0001",
        solref=".006 1",
        rgba=".94 .45 .12 1",
    )
    ET.SubElement(
        root, "option", integrator="implicitfast", cone="elliptic", impratio="10", timestep=".002"
    )
    return ET.tostring(root, encoding="unicode")


def quaternion(matrix):
    out = np.empty(4)
    mj.mju_mat2Quat(out, matrix)
    return out


class Mobile:
    def __init__(self, worldbody_extra="", pick=PICK, place=PLACE, width=0.036, walking=False):
        self.walking = walking
        self.model = m = load_model(
            transform=lambda xml: scene(xml, worldbody_extra, pick, place, width, walking)
        )
        self.data = mj.MjData(m)
        self.dt = m.opt.timestep
        self.legs = np.array([m.joint(j).qposadr[0] for j in JOINTS])
        self.drives = np.array([m.actuator(j).id for j in ARM + ["joint7", "joint8"]])
        self.rest = np.array(place)
        self.reset()

    def reset(self):
        m, d = self.model, self.data
        mj.mj_resetData(m, d)
        d.qpos[self.legs] = STANCE
        for idx, value in zip(self.drives, [*HOME, 0.035, 0.035]):
            d.qpos[m.jnt_qposadr[m.actuator_trnid[idx, 0]]] = d.ctrl[idx] = value
        mj.mj_forward(m, d)
        from simulation.runtime.locomotion import Gait

        self.gait = Gait(m, d) if self.walking else None
        self.ik = WholeBodyController(m, d.qpos)
        self.disturbance = np.zeros(3)
        self.overruns = self.consecutive = 0
        self.frame = 0
        self.mode = "IDLE"
        self.target = self.ee.copy()
        self.quat = quaternion(d.site("end_effector").xmat)
        self.locked = True
        self.down = self.quat.copy()
        self.place = self.rest.copy()
        self.opening = 0.07
        self.error = ""
        self.task = None
        self.deadline = 0.0

    @property
    def ee(self):
        return self.data.site("end_effector").xpos

    @property
    def obj(self):
        return self.data.body("payload").xpos

    def grip(self):
        block = self.model.geom("block").id
        touched = {
            self.model.geom(int(g)).name
            for c in self.data.contact
            if block in c.geom
            for g in c.geom
            if g != block
        }
        return all(side + "_pad" in touched for side in ("left", "right"))

    def drive(self, velocity):
        if not np.isfinite(velocity).all() or np.shape(velocity) != (3,):
            raise ValueError("导航速度无效")
        if self.mode not in ("NAVIGATION", "IDLE"):
            raise RuntimeError("控制权占用")
        self.mode = "NAVIGATION"
        self.nav = np.clip(velocity, -SPEED[:3], SPEED[:3])
        self.deadline = self.data.time + 0.15

    def command(self, msg):
        mode = msg.get("mode", self.mode)
        if mode not in ("ARM_ONLY", "WHOLE_BODY", "AUTO", "IDLE", "MANUAL", "EMERGENCY_STOP"):
            raise ValueError("不支持此模式")
        target = np.asarray(msg.get("target", self.obj if mode == "AUTO" else self.target), float)
        quat = np.asarray(msg.get("quat", self.quat), float)
        place = np.asarray(msg.get("place", self.place), float)
        if not 0.99 < np.linalg.norm(quat) < 1.01 or not np.isfinite([target, place]).all():
            raise ValueError("目标位姿无效")
        if self.mode == "EMERGENCY_STOP" and mode != "EMERGENCY_STOP":
            raise ValueError("急停后请重置仿真")
        if mode == "MANUAL":
            velocity = np.asarray(msg.get("velocity"), float)
            if velocity.shape != (3,) or not np.all(np.abs(velocity) <= SPEED[:3]):
                raise ValueError("手动速度无效")
        if self.task:
            self.task.cancel()
        self.task = None
        self.error = ""
        self.locked = "quat" in msg or mode == "AUTO"
        self.mode = mode
        self.target = target.copy()
        self.place = place.copy()
        self.quat = quat / np.linalg.norm(quat)
        self.opening = msg.get("gripper", self.opening)
        self.deadline = self.data.time + 30
        if mode == "MANUAL":
            self.nav = velocity
            self.deadline = self.data.time + 0.15
        if mode in ("IDLE", "EMERGENCY_STOP", "MANUAL"):
            self.data.ctrl[self.drives[:6]] = self.data.qpos[self.ik.pos]
            self.opening = float(self.data.ctrl[self.drives[6]] * 2)
        if mode == "AUTO":
            from simulation.runtime.manipulation import Coordinator

            self.task = Coordinator()
            self.task.start(target, place, self.data.time)
            self.quat = self.down.copy()

    def control(self):
        d = self.data
        ik = self.ik
        if self.walking and (
            d.body("base_link").xmat[8] < np.cos(np.deg2rad(15)) or not 0.24 < d.qpos[2] < 0.42
        ):
            raise RuntimeError("机身超出平地步态包络，已停止移动")
        fixed = self.mode == "ARM_ONLY"
        if self.mode == "AUTO":
            # Include yaw in the handoff test. A floating joint stores linear
            # velocity in world axes and angular velocity in body axes.
            speed = np.linalg.norm(d.qvel[:3])
            if self.walking:
                speed = np.hypot(speed, 0.3 * d.body("base_link").xmat[6:] @ d.qvel[3:6])
            out = self.task.tick(d.time, self.ee, self.grip(), self.obj, speed)
            fixed = out.mode == "ARM_ONLY" or out.base is not None
            if out.mode in ("IDLE", "EMERGENCY_STOP") and self.task.phase not in ("done", "idle"):
                ik.u.fill(0)
                return
            if out.mode == "NAVIGATION":
                step = ACCEL[:3] * PERIOD
                vel = np.clip(out.base, -SPEED[:3], SPEED[:3])
                ik.u[:3] += np.clip(vel - ik.u[:3], -step, step)
                ik.u[3:] = 0
                return
            if out.opening is not None:
                self.opening = out.opening
            if out.target is not None:
                self.target = np.array(out.target)
            if self.task.phase in ("done", "failed", "idle"):
                self.mode = "RECOVERY" if self.task.phase == "failed" else "IDLE"
                self.error = self.task.error
        if self.mode in ("MANUAL", "NAVIGATION") and d.time >= self.deadline:
            self.mode = "IDLE"
        if self.mode in ("MANUAL", "NAVIGATION"):
            step = ACCEL[:3] * PERIOD
            ik.u[:3] += np.clip(self.nav - ik.u[:3], -step, step)
            ik.u[3:] = 0
        elif self.mode in ("IDLE", "RECOVERY", "EMERGENCY_STOP"):
            ik.u.fill(0)
        else:
            if self.target[2] > 1.4 or self.target[2] < 0:
                raise RuntimeError("目标超出垂直工作空间")
            if self.mode != "AUTO" and d.time >= self.deadline:
                angle = 2 * np.arccos(
                    np.clip(abs(quaternion(d.site("end_effector").xmat) @ self.quat), 0, 1)
                )
                if np.linalg.norm(self.target - self.ee) > 0.015 or (self.locked and angle > 0.06):
                    raise RuntimeError("末端目标超时")
                self.mode = "IDLE"
                ik.u.fill(0)
                return
            u = ik.solve(d, self.target, self.quat if self.locked else None, fixed, self.grip())
            # Integrate position references with bounded following error.
            ref = d.ctrl[self.drives[:6]] + PERIOD * u[3:]
            d.ctrl[self.drives[:6]] = np.clip(ref, d.qpos[ik.pos] - 0.055, d.qpos[ik.pos] + 0.055)

    def stabilize(self):
        d, ik = self.data, self.ik
        jac = np.empty((3, self.model.nv))
        mj.mj_jacSite(self.model, d, jac, None, d.site("end_effector").id)
        # Subtract intended planar motion from the free base's contribution at the TCP.
        twist = d.qvel[:6] - ik.projection(d)[:6, :3] @ ik.u[:3]
        residual = jac[:, :6] @ twist
        self.disturbance += self.dt * (residual - 5 * self.disturbance)
        error = -self.disturbance - 0.038 * residual
        error[2] = self.task.high - self.ee[2] - 0.035 * residual[2]
        arm = jac[:, ik.arm]
        delta = arm.T @ np.linalg.solve(arm @ arm.T + 0.004 * np.eye(3), error)
        q = d.qpos[ik.pos]
        ref = d.ctrl[self.drives[:6]]
        adjusted = np.clip(ref + np.clip(delta, -0.04, 0.04), q - 0.055, q + 0.055)
        adjusted = np.clip(adjusted, ik.ranges[:, 0] + 0.003, ik.ranges[:, 1] - 0.003)
        d.ctrl[self.drives[:6]] = adjusted
        return ref

    def step(self, count=1):
        d = self.data
        for _ in range(count):
            if self.frame % round(PERIOD / self.dt) == 0:
                try:
                    self.control()
                    self.consecutive = 0
                except TimeoutError as exc:
                    # Discard late commands and brake now. A single scheduler stall
                    # may recover only by solving afresh on the next state.
                    self.overruns += 1
                    self.consecutive += 1
                    self.ik.u.fill(0)
                    d.ctrl[self.drives[:6]] = d.qpos[self.ik.pos]
                    if self.consecutive >= 2:
                        self.error = str(exc)
                        self.mode = "RECOVERY"
                except (RuntimeError, ValueError, np.linalg.LinAlgError) as exc:
                    self.error = str(exc)
                    self.mode = "RECOVERY"
                    self.ik.u.fill(0)
                    d.ctrl[self.drives[:6]] = d.qpos[self.ik.pos]
            # Ramp jaw references to avoid impacting the block at actuator saturation.
            fingers = self.drives[6:]
            if self.mode not in ("RECOVERY", "EMERGENCY_STOP"):
                d.ctrl[fingers] += np.clip(
                    self.opening / 2 - d.ctrl[fingers], -0.06 * self.dt, 0.06 * self.dt
                )
            nominal = None
            if self.walking:
                carrying = self.mode == "AUTO" and self.task.phase in ("transport", "nav_place")
                if carrying and not self.consecutive:
                    nominal = self.stabilize()
                else:
                    self.disturbance.fill(0)
                self.gait.step(d, self.ik.u[:3], carrying)
            else:
                d.ctrl[-3:] = d.body("base_link").xmat.reshape(3, 3) @ self.ik.u[:3]
                d.ctrl[:12] = 400 * (STANCE - d.qpos[self.legs]) - 9 * d.qvel[self.legs]
            mj.mj_step(self.model, d)
            if nominal is not None:
                # The faster disturbance response must not accumulate in the IK integrator.
                d.ctrl[self.drives[:6]] = nominal
            self.frame += 1
        if np.any(d.warning.number) or not np.isfinite(d.qpos).all():
            raise RuntimeError("物理解算异常")
        mj.mj_forward(self.model, d)

    def observe(self):
        d, m, ik = self.data, self.model, self.ik
        base = d.body("base_link")
        bodies = {n: np.r_[d.body(n).xpos, d.body(n).xquat].tolist() for n in LINKS + ["gripper_base"]}
        geoms = []
        for i, t in enumerate(m.geom_type):
            kind = mj.mjtGeom(t).name[7:].lower()
            if kind in ("box", "capsule", "sphere", "cylinder") and m.geom_contype[i]:
                geoms.append(
                    dict(
                        type=kind,
                        name=m.geom(i).name,
                        size=m.geom_size[i].tolist(),
                        pos=d.geom_xpos[i].tolist(),
                        quat=quaternion(d.geom_xmat[i]).tolist(),
                    )
                )
        jac = np.empty((6, m.nv))
        mj.mj_jacSite(m, d, jac[:3], jac[3:], d.site("end_effector").id)
        root_dofs = 6 if self.walking else 3
        base_speed = np.linalg.norm(jac[:3, :root_dofs] @ d.qvel[:root_dofs])
        arm_speed = np.linalg.norm(jac[:3, ik.arm] @ d.qvel[ik.arm])
        clearance = min(
            mj.mj_geomDistance(m, d, a, b, 0.28, None) for a, b in ik.collision.geom_id_pairs
        )
        info = dict(
            gait=self.gait.label if self.walking else "平面",
            contacts=self.gait.contacts(d) if self.walking else [],
            base_speed=base_speed,
            arm_speed=arm_speed,
            mode=self.mode,
            phase=self.task.phase if self.task else "",
            error=self.error,
            ee=self.ee.tolist(),
            quat=quaternion(d.site("end_effector").xmat).tolist(),
            target=self.target.tolist(),
            target_quat=self.quat.tolist(),
            place=self.place.tolist(),
            object=self.obj.tolist(),
            links=[bodies[n][:3] for n in LINKS],
            bodies=bodies,
            geoms=geoms,
            joints=d.qpos[ik.pos].tolist(),
            ranges=ik.ranges.tolist(),
            command=ik.u[:3].tolist(),
            overruns=self.overruns,
            qp_ms=ik.ms,
            manipulability=abs(np.linalg.det(jac[:, ik.arm])),
            clearance=clearance,
            gripper=float(d.joint("joint7").qpos[0] + d.joint("joint8").qpos[0]),
        )
        return dict(
            frame=self.frame,
            time=d.time,
            step=self.dt,
            source="mujoco",
            valid=True,
            experiment="whole_body",
            position_m=base.xpos.tolist(),
            quaternion_wxyz=base.xquat.tolist(),
            joints_rad=dict(zip(JOINTS, d.qpos[self.legs].tolist())),
            contacts=d.ncon,
            piper=info,
        )
