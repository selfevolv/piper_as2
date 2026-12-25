"""Run a real Lyrical Mission and a single AS2 + PiPER MuJoCo plant.

Use run-offline.sh check-manipulation A|B|C [--walking] [--map /path/to/arena].
The pick and place poses are known simulation targets. Ground truth is used
for contact / release assessment, never as the Nav2 pose estimate.
"""

import argparse
from itertools import product
import json
import math
from pathlib import Path
import shutil
import time
import xml.etree.ElementTree as ET

import numpy as np
from geometry_msgs.msg import TransformStamped
from rclpy.time import Time
from scipy.spatial.transform import Rotation
from tf2_ros import Buffer, TransformListener

from as2_localization.arena import DT
from shared.as2 import HEIGHT
from as2_localization.arena_scene import WALLS, boxes
from as2_localization.lidar3d import Lidar3D
from as2_localization.mission import Mission, compatible_map, SCENE, ZERO
from as2_localization.runtime import isolated_ros, services
from as2_localization.tracking import configure
from simulation.runtime.mobile import Mobile
from simulation.runtime.whole_body import SPEED, ACCEL
from simulation.scenes.piper_model import CACHE, MOUNT, TCP
from simulation.runtime.manipulation import Coordinator, MissionNavigation

WORK = Path("manipulation").resolve()
PICK = (0.55, 0.80, 0.46)
PLACE = (0.55, 1.65, 0.46)


# Reserve the whole arm + cargo sweep during both Nav2 legs. The check
# below stops the task if any physical bounding box leaves that disk.
NAV_RADIUS = 0.65


def configure_transport(programs, params):
    configure(programs, params)
    for name in ("local_costmap", "global_costmap"):
        params[name][name]["ros__parameters"]["robot_radius"] = NAV_RADIUS
    params["collision_monitor"]["ros__parameters"]["CheckBase"]["radius"] = NAV_RADIUS + 0.07


def configure_walking(programs, params):
    configure_transport(programs, params)
    # Keep the arm facing the work surface on lateral transfers. Forward-only
    # tracking preferences lead to a pair of unnecessary turns with the load.
    path = params["controller_server"]["ros__parameters"]["FollowPath"]
    path["critics"] = [
        key for key in path["critics"] if key not in ("PathAngleCritic", "PreferForwardCritic")
    ]
    speed = np.minimum(SPEED[:3], [0.16, 0.16, 0.35])
    vx, vy, wz = speed.tolist()
    ax, ay, az = ACCEL[:3].tolist()
    path.update(
        vx_max=vx,
        vx_min=-vx,
        vy_max=vy,
        wz_max=wz,
        ax_max=ax,
        ax_min=-ax,
        ay_max=ay,
        ay_min=-ay,
        az_max=az,
        GoalAngleCritic=dict(threshold_to_consider=1.5),
    )
    params["velocity_smoother"]["ros__parameters"].update(
        max_velocity=speed.tolist(),
        min_velocity=(-speed).tolist(),
        max_accel=ACCEL[:3].tolist(),
        max_decel=(-ACCEL[:3]).tolist(),
    )


class RobotFrames:
    """Publish only the subtree below the Mission-owned base_footprint."""

    def __init__(self, node):
        self.buffer = Buffer()
        self.listener = TransformListener(self.buffer, node)
        self.node = node
        self.frames = {}
        self.stats = dict(samples=0, max_translation_m=0.0, max_rotation_rad=0.0)
        model = node.plant.model
        static = []
        for child in ("base_link", "camera_link", "lidar_link"):
            if child == "base_link" and node.plant.walking:
                continue
            parent = "base_footprint" if child == "base_link" else "base_link"
            body = model.body(child)
            static.append(
                self.message(parent, child, body.pos, Rotation.from_quat(np.roll(body.quat, -1)))
            )
        aliases = {
            "dummy_link": "base_link",
            "base_link": "piper_base_link",
            "link7": "left_finger",
            "link8": "right_finger",
        }
        for j in ET.parse(CACHE / "piper_description.urdf").findall("joint"):
            parent, child = [x.get("link") for x in (j.find("parent"), j.find("child"))]
            parent, child = aliases.get(parent, parent), aliases.get(child, child)
            origin = j.find("origin")
            xyz = np.fromstring(MOUNT if child == "piper_base_link" else origin.get("xyz"), sep=" ")
            r = Rotation.from_euler("xyz", np.fromstring(origin.get("rpy"), sep=" "))
            if j.get("type") == "fixed":
                static.append(self.message(parent, child, xyz, r))
            else:
                axis = np.fromstring(j.find("axis").get("xyz"), sep=" ")
                self.frames[child] = (parent, j.get("name"), xyz, r, axis, j.get("type"))
        static.append(
            self.message(
                "gripper_base", "end_effector", np.fromstring(TCP, sep=" "), Rotation.identity()
            )
        )
        self.children = list(self.frames) + [t.child_frame_id for t in static]
        if node.plant.walking:
            self.children.append("base_link")
            static.append(
                self.message("base_link", "hesai_lidar", node.plant.lidar3d.offset, Rotation.identity())
            )
        node.static.sendTransform(static)

    @staticmethod
    def message(parent, child, xyz, r):
        t = TransformStamped()
        t.header.frame_id, t.child_frame_id = parent, child
        p, q = t.transform.translation, t.transform.rotation
        p.x, p.y, p.z = map(float, xyz)
        q.x, q.y, q.z, q.w = map(float, r.as_quat())
        return t

    def sample(self, data):
        # Same physics instant as the final beam, before advancing one more step.
        self.at = Time(nanoseconds=round((1 + data.time) * 1e9))
        dynamic = []
        base = data.body("base_link").xmat.reshape(3, 3)
        yaw = math.atan2(base[1, 0], base[0, 0])
        inverse = Rotation.from_euler("z", -yaw).as_matrix()
        if self.node.plant.walking:
            t = self.message(
                "base_footprint",
                "base_link",
                (0.0, 0.0, data.qpos[2]),
                Rotation.from_matrix(inverse @ base),
            )
            t.header.stamp = self.at.to_msg()
            dynamic.append(t)
        for child, (parent, name, xyz, r, axis, kind) in self.frames.items():
            q = float(data.joint(name).qpos[0]) * (-1 if name == "joint8" else 1)
            if kind == "prismatic":
                xyz = xyz + r.apply(q * axis)
            else:
                r = r * Rotation.from_rotvec(q * axis)
            t = self.message(parent, child, xyz, r)
            t.header.stamp = self.at.to_msg()
            dynamic.append(t)
        self.node.tf.sendTransform(dynamic)
        self.expected = {}
        origin = np.r_[data.qpos[:2], 0.0]
        for child in self.children:
            link = data.site(child) if child == "end_effector" else data.body(child)
            self.expected[child] = (inverse @ (link.xpos - origin), inverse @ link.xmat.reshape(3, 3))

    def verify(self):
        for child, (xyz, r) in self.expected.items():
            tf = self.buffer.lookup_transform("base_footprint", child, self.at).transform
            p, q = tf.translation, tf.rotation
            delta = math.dist(xyz, (p.x, p.y, p.z))
            err = (Rotation.from_quat([q.x, q.y, q.z, q.w]).inv() * Rotation.from_matrix(r)).magnitude()
            if max(delta, err) > 1e-7:
                raise RuntimeError(f"tf2 mismatch at {child}: {delta} m, {err} rad")
            self.stats["max_translation_m"] = max(self.stats["max_translation_m"], delta)
            self.stats["max_rotation_rad"] = max(self.stats["max_rotation_rad"], float(err))
        self.buffer.lookup_transform("map", "end_effector", self.at)
        self.stats["samples"] += 1


class DockNavigation(MissionNavigation):
    """Back out along the approach corridor before giving control back to Nav2."""

    def __init__(self, node):
        super().__init__(node)
        self.dock = self.pending = None

    def start(self, goal):
        if self.node.plant.sim.task.phase == "nav_place":
            self.pending = goal
            self.begin = self.node.plant.d.time
        else:
            self.dock = goal
            super().start(goal)

    def sample(self):
        if self.pending is None:
            return super().sample()
        if not self.node.has_localization() or self.node.plant.d.time - self.begin > 12:
            raise RuntimeError("Failed to clear the pickup station")
        x, y, yaw = self.node.position()
        delta = np.subtract(self.dock[:2], (x, y))
        distance = np.linalg.norm(delta)
        if distance < 0.012:
            if self.node.stationary():
                super().start(self.pending)
                self.pending = None
            return False, ZERO
        dx, dy = delta
        a = math.atan2(dy, dx) - yaw
        rays = self.node.rays
        angles = np.arange(len(rays)) * (2 * np.pi / len(rays)) - np.pi
        if np.any((np.cos(angles - a) > 0.5) & (rays < NAV_RADIUS + 0.04)):
            raise RuntimeError("Obstacle behind the pickup station")
        speed = min(0.10, max(0.04, distance))
        return False, (speed * math.cos(a), speed * math.sin(a), 0.0)


class WalkingMission(Mission):
    def update(self):
        super().update()
        # Joint rates include moving feet and fingers. Judge braking by chassis twist.
        if self.phase == "braking" and self.stationary():
            self.phase = "arrived"


class ManipulationPlant:
    def __init__(self, walking=False):
        self.walking = walking
        self.frames = None
        self.sim = Mobile(worldbody_extra=boxes(WALLS), pick=PICK, place=PLACE, walking=walking)
        self.d, self.model = self.sim.data, self.sim.model
        self.contacts = self.travel = self.yaw = self.lateral = self.arm_motion = 0
        self.times = []
        self.margin = self.clearance = None
        self.grasped = False
        # Reserve a ray group for the robot. Physical contacts remain unchanged.
        root = self.model.body("base_link").id
        self.model.geom_group[self.model.body_rootid[self.model.geom_bodyid] == root] = 5
        self.wall_ids = {
            i
            for i in range(self.model.ngeom)
            if self.model.geom_bodyid[i] == 0 and not self.model.geom(i).name
        }

        self.robot = np.flatnonzero(
            (self.model.geom_group == 5) & ((self.model.geom_contype | self.model.geom_conaffinity) != 0)
        )
        aabb = self.model.geom_aabb
        self.corners = aabb[:, None, :3] + aabb[:, None, 3:] * np.array(list(product((-1, 1), repeat=3)))
        self.peak_radius = 0.0
        if walking:
            # Motor order FR FL RR RL -> recorder order FL FR RL RR.
            self.order = [1, 0, 3, 2]
            self.feet = [self.sim.gait.feet[i] for i in self.order]
            self.sim.step(round(1 / self.sim.dt))
            self.heading = self.orientation()[2]

    def orientation(self):
        return Rotation.from_quat(np.roll(self.d.qpos[3:7], -1)).as_euler("xyz")

    def pose(self):
        if not self.walking:
            return dict(base=self.d.qpos[:3].tolist())
        rpy = self.orientation().tolist()
        hits = self.sim.gait.contacts(self.d)
        support = [hits[i] for i in self.order]
        gaps = self.d.geom_xpos[self.feet, 2] - self.model.geom_size[self.feet, 0]
        return dict(
            base=[*self.d.qpos[:2], rpy[2]],
            rpy=rpy,
            height=self.d.qpos[2],
            support=sum(support),
            foot_contact=support,
            foot_clearance_m=np.maximum(gaps, 0).tolist(),
        )

    def check_sweep(self, carrying):
        ids = np.append(self.robot, self.model.geom("block").id) if carrying else self.robot
        offset = self.d.geom_xpos[ids, :2] - self.d.qpos[:2]
        rotation = self.d.geom_xmat[ids].reshape(-1, 3, 3)[:, :2]
        corners = offset[:, None] + self.corners[ids] @ rotation.transpose(0, 2, 1)
        self.peak_radius = max(self.peak_radius, float(np.linalg.norm(corners, axis=2).max()))
        if self.peak_radius > NAV_RADIUS:
            raise RuntimeError("Robot or payload outside the Nav2 sweep")

    def enable_lidar3d(self):
        self.lidar3d = Lidar3D(
            self.model,
            DT,
            columns=400,
            offset=np.array([0.0, 0.0, HEIGHT / 2 - 0.349]) if self.walking else None,
            chassis="base_link",
            groups=np.array([1, 1, 1, 1, 1, 0], np.uint8),
        )

    def step(self, drive):
        if any(drive):
            raise RuntimeError("Only the task coordinator can issue base commands")
        period = self.sim.dt
        for i in range(self.lidar3d.steps):
            if i % 10 == 0 and self.sim.task and self.sim.task.phase.startswith("nav_"):
                self.check_sweep(self.sim.task.phase == "nav_place")
            self.lidar3d.sample(self.model, self.d, i)
            if self.frames and i == self.lidar3d.steps - 1:
                self.frames.sample(self.d)
            previous = self.sim.ik.ms
            self.sim.step()
            ik = self.sim.ik
            if previous != ik.ms:
                self.times.append(ik.ms)
                self.clearance = min(
                    self.clearance if self.clearance is not None else 0.10, ik.clearance
                )
            q = self.d.qpos[ik.pos]
            margin = float(min(min(q - ik.ranges[:, 0]), min(ik.ranges[:, 1] - q)))
            self.margin = margin if self.margin is None else min(self.margin, margin)
            if self.walking:
                r = self.d.body("base_link").xmat
                heading = math.atan2(r[3], r[0])
                self.yaw += abs(math.remainder(heading - self.heading, 2 * math.pi))
                self.heading = heading
                vx, vy = self.d.qvel[:2]
                self.lateral += period * abs(vy * math.cos(heading) - vx * math.sin(heading))
                self.travel += period * math.hypot(vx, vy)
            else:
                self.yaw += abs(self.d.qvel[2]) * period
                self.lateral += abs(self.d.sensordata[1]) * period
                self.travel += period * math.hypot(*self.d.sensordata[:2])
            self.arm_motion += abs(self.d.qvel[ik.arm]).sum() * period
            if self.sim.task and self.sim.task.phase == "nav_place":
                self.grasped = True
            if self.sim.error:
                raise RuntimeError(self.sim.error)
            self.contacts += sum(bool(self.wall_ids.intersection(c.geom)) for c in self.d.contact)
            if self.contacts:
                raise RuntimeError("墙体接触")
        self.lidar3d.finish(self.model, self.d)


def check(node, children, variant):
    plant = node.plant
    sim = plant.sim
    plant.frames = RobotFrames(node)
    nav = DockNavigation(node) if plant.walking else MissionNavigation(node)
    task = Coordinator(nav, fixed=variant != "C")
    history = []
    start = None
    deadline = time.monotonic() + 150
    failure = ""
    try:
        while task.phase != "done":
            if time.monotonic() > deadline or any(p.poll() is not None for p in children):
                raise RuntimeError("Nav2 timed out or a service exited")
            if node.phase == "ready" and sim.task is None:
                sim.task, sim.mode = task, "AUTO"
                start = plant.d.time
                if plant.walking:
                    # Staging poses for this fixture: behind the pickup table,
                    # then in the opening between the two table corners. The
                    # aisle opposite the destination is too tight to brake in.
                    goals = [
                        (PICK[0] - 0.89, PICK[1], 0.0),
                        (PLACE[0] - 0.83, (PICK[1] + PLACE[1]) / 2, 0.0),
                    ]
                else:
                    goals = [(x - 0.49, y, 0.0) for x, y, _ in (PICK, PLACE)]
                task.start(PICK, PLACE, start, None if variant == "A" else goals)
            if sim.task and not node.has_localization():
                raise RuntimeError("Lost localization")
            node.advance(ZERO)
            node.spin_to(time.monotonic() + 0.04)
            node.update()
            if sim.task:
                plant.frames.verify()
            frame = dict(
                t=plant.d.time,
                phase=task.phase,
                nav=node.phase,
                pose=node.position(),
                **plant.pose(),
                tcp=sim.ee.tolist(),
                object=sim.obj.tolist(),
                target=sim.target.tolist(),
                grip=sim.grip(),
                u=sim.ik.u.tolist(),
                qp_ms=sim.ik.ms,
                q=plant.d.qpos[sim.ik.pos].tolist(),
                qpos=plant.d.qpos.tolist(),
                manipulability=sim.ik.manipulability,
                clearance=sim.ik.clearance,
            )
            if not history or (frame["phase"], frame["nav"]) != (
                history[-1]["phase"],
                history[-1]["nav"],
            ):
                print(json.dumps(frame))
            history.append(frame)
    except Exception as exc:
        failure = str(exc)
        raise
    finally:
        result = dict(
            tf=plant.frames.stats,
            variant=variant,
            walking=plant.walking,
            success=task.phase == "done" and not failure,
            failure=failure,
            travel=plant.travel,
            contacts=plant.contacts,
            elapsed=plant.d.time,
            nav_radius_m=NAV_RADIUS,
            peak_nav_sweep_m=plant.peak_radius,
            task_s=None if start is None else plant.d.time - start,
            place_error=math.dist(sim.obj, PLACE),
            phase=task.phase,
            grasped=plant.grasped,
            dropped=failure == "物体脱落",
            min_clearance_m=plant.clearance,
            min_margin_rad=plant.margin,
            arm_motion_rad=plant.arm_motion,
            yaw_rad=plant.yaw,
            lateral_m=plant.lateral,
            timeout_rate=sim.overruns / max(1, len(plant.times)),
            qp_count=len(plant.times),
            qp_mean_ms=np.mean(plant.times) if plant.times else None,
            qp_p95_ms=np.percentile(plant.times, 95) if plant.times else None,
            qp_p99_ms=np.percentile(plant.times, 99) if plant.times else None,
        )
        print(json.dumps(result))
        (WORK / f"{variant}.json").write_text(json.dumps(dict(result=result, history=history)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("variant", choices=["A", "B", "C"])
    parser.add_argument("--walking", action="store_true")
    parser.add_argument("--map", type=Path, default=Path("arena"))
    args = parser.parse_args()
    if not compatible_map(args.map, SCENE):
        raise RuntimeError("Provide an arena FAST-LIO2 map from mission --demo --rebuild")
    if args.walking:
        WORK = WORK / "walking"
    WORK.mkdir(parents=True, exist_ok=True)
    for file in ("fastlio.pcd", "room.pgm", "room.yaml", "survey.json"):
        shutil.copyfile(args.map / file, WORK / file)
    with isolated_ros():
        mission_type = WalkingMission if args.walking else Mission
        mission = mission_type("localization", WORK, plant=ManipulationPlant(args.walking))
        with services(
            mission, WORK, configure_walking if args.walking else configure_transport
        ) as processes:
            check(mission, processes, args.variant)
