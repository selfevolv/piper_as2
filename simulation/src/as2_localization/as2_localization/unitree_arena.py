"""Headless AS2 bench. Only runs inside a loopback-only Linux network namespace."""
import math
import os
from pathlib import Path
import socket
import sys
import subprocess
import tempfile
from types import SimpleNamespace
import xml.etree.ElementTree as ET

import mujoco as mj
import numpy as np

from .arena import Arena, BINS, DT, WALLS, boxes
from .lidar3d import Lidar3D

ROOT = Path(__file__).resolve().parents[4]
DEPS = Path(os.getenv("AS2_UNITREE_PREFIX", "/tmp/as2-unitree-cpp"))


# Effective motor parameters, capture-7cbe9jYH. Only for paired simulation trials.
CANDIDATE = {
    "armature": [
        0.02668011466632286,
        0.02190303351585337,
        0.04191312691567362
    ],
    "damping": [
        0.06542759596327549,
        0.06542759596327549,
        0.16356898990818872
    ],
    "frictionloss": [
        0.876134601672997,
        0.876134601672997,
        1.752269203345994
    ]
}
AXES = ("hip", "thigh", "calf")


def scene(terrain, start=None):
    source = DEPS / "unitree_robots/as2"
    robot = ET.parse(source / "as2.xml").getroot()
    robot.find("compiler").set("meshdir", str(source / "meshes"))
    world = robot.find("worldbody")
    if os.getenv("AS2_DYNAMICS", "factory") == "candidate":
        for leg in ("FR", "FL", "RR", "RL"):
            for i, axis in enumerate(AXES):
                joint = world.find(f".//joint[@name='{leg}_{axis}_joint']")
                for attr, values in CANDIDATE.items():
                    joint.set(attr, str(values[i]))
    if start is not None:
        x, y, yaw = start
        base = world.find("body[@name='base_link']")
        base.set("pos", f"{x} {y} .39")
        base.set("quat", f"{math.cos(yaw/2)} 0 0 {math.sin(yaw/2)}")
    ET.SubElement(world, "geom", type="plane", size="0 0 0.05", name="floor", group="5")
    for geom in ET.fromstring("<walls>" + boxes(terrain.boxes if terrain else WALLS) + "</walls>"):
        if hasattr(terrain, "wall_height"):
            for field in ("pos", "size"):
                values = geom.get(field).split()
                values[2] = str(terrain.wall_height / 2)
                geom.set(field, " ".join(values))
        geom.set("group", "5")
        world.append(geom)
    for i, vertices in enumerate(getattr(terrain, "decks", ())):
        name = f"support_deck_{i}"
        ET.SubElement(robot.find("asset"), "mesh", name=name,
                      vertex=" ".join(str(value) for point in vertices for value in point))
        ET.SubElement(world, "geom", type="mesh", name=name, mesh=name, group="5")
    for i, (center, half_size, pitch) in enumerate(getattr(terrain, "supports", ())):
        ET.SubElement(world, "geom", type="box", name=f"support_{i}", group="5",
                      pos=" ".join(map(str, center)), size=" ".join(map(str, half_size)),
                      quat=f"{math.cos(pitch/2)} 0 {math.sin(pitch/2)} 0")
    crate = ET.SubElement(world, "body", name="crate", mocap="true", pos="4000 4000 .5")
    ET.SubElement(crate, "geom", type="box", size=".34 .34 .5", group="5")
    ET.SubElement(robot.find("sensor"), "velocimeter", name="body_velocity", site="imu")
    # MuJoCo friction-only postprocessing for static contact creep.
    ET.SubElement(robot, "option", timestep=".001", noslip_iterations="2")
    return ET.tostring(robot, encoding="unicode")


class UnitreeArena(Arena):
    """The C++ worker owns physics, SDK2, ray casting and IMU sampling."""

    def __init__(self, terrain=None, start=None):
        if "1" not in (os.getenv("AS2_NAV_BENCH"), os.getenv("AS2_UNITREE_WEB")) or {n for _, n in socket.if_nameindex()} != {"lo"}:
            raise RuntimeError("Unitree bench requires an isolated loopback network namespace")
        sys.path.insert(0, str(DEPS / "python"))
        from .as2_walk import Walk

        self.policy = w = Walk(ROOT / ".cache/as2-offline-policy/walk.zip")
        xml = scene(terrain, start)
        self.model = m = mj.MjModel.from_xml_string(xml)
        if os.getenv("AS2_DYNAMICS") == "candidate":
            for j in m.actuator_trnid[:, 0]:
                i = AXES.index(m.joint(j).name.split("_")[1])
                for attr, values in CANDIDATE.items():
                    if getattr(m, "dof_"+attr)[m.jnt_dofadr[j]] != values[i]:
                        raise ValueError(f"{m.joint(j).name}: {attr}")
        self.observed = mj.MjData(m)
        self.terrain = terrain
        self.raw_joint = m.jnt_qposadr[m.actuator_trnid[:, 0]]
        self.raw_vel = m.jnt_dofadr[m.actuator_trnid[:, 0]]
        w.reset(m)
        if w.stride != 20 or w.physics_dt != .001:
            raise ValueError("Expected AS2 50 Hz policy / 1 kHz dynamics")
        self.odom = np.zeros(3)
        self.contacts = self.travel = self.packets = 0
        self.truth, self.applied = [], []
        self.crate = None
        self.d = SimpleNamespace(time=0., qpos=np.zeros(3), qvel=np.zeros(3),
                                 sensordata=np.zeros(9), ncon=0)
        self.target = np.empty(38)
        self.target[:12] = np.tile([0., .75, -1.5], 4)
        self.target[12:24] = 180.
        self.target[24:36] = 5.
        self.obstacle(None)
        self.enable_lidar3d()
        with tempfile.NamedTemporaryFile(suffix=".xml") as f:
            f.write(xml.encode())
            f.flush()
            # SDK2 bundles its own libddsc. Do not load ROS middleware in the worker.
            env = {k: v for k, v in os.environ.items() if k not in ("CYCLONEDDS_URI", "LD_LIBRARY_PATH")}
            env["AS2_NAV_BENCH"] = "1"  # local SDK2 worker only, ROS stays in its own domain
            self.worker = subprocess.Popen([DEPS / "unitree-as2", f.name], env=env, stdin=subprocess.PIPE,
                                           stdout=subprocess.PIPE)
            try:
                self.worker.stdin.write(self.lidar3d.directions.tobytes())
                self.worker.stdin.flush()
                for i in range(100):
                    self.exchange(None if i < 50 else np.zeros(3))
                self.receive(False)
            except BaseException:
                self.close()
                raise

    def read(self, n):
        data = self.worker.stdout.read(n*8)
        if len(data) != n*8:
            raise RuntimeError(f"Unitree simulation interrupted ({self.worker.poll()})")
        return np.frombuffer(data, dtype="<f8")

    def exchange(self, command):
        obs = self.read(31)
        self.joints = obs[:12].tolist()
        if command is not None:
            view, w = self.observed, self.policy
            view.qpos[self.raw_joint] = obs[:12]
            view.qvel[self.raw_vel] = obs[12:24]
            view.sensor("imu_quat").data[:] = obs[24:28]
            view.sensor("imu_gyro").data[:] = obs[28:31]
            w.control(view, command)
            w.tick += w.stride - 1
            for section, source in zip(self.target[:36].reshape(3, 12), (w.target, w.kp, w.kd)):
                section[w.motor] = source
        self.worker.stdin.write(self.target.tobytes())
        self.worker.stdin.flush()
        self.packets += 1

    def close(self):
        self.worker.stdin.close()
        self.worker.stdout.close()
        self.worker.wait(timeout=5)

    def obstacle(self, point):
        self.crate = point
        self.target[36:] = point if point is not None else 4000.

    def enable_lidar3d(self):
        # Nominal standing height from the leveled LiDAR floor returns;
        # the free joint starts higher before the suspension settles.
        self.lidar3d = Lidar3D(self.model, DT, chassis="base_link", mount=.342,
                               offset=np.zeros(3), sample_dt=.005)
        return self.lidar3d

    def receive(self, scan):
        d = self.d
        score = self.read(5)
        d.qpos[:] = score[:3]
        d.ncon = int(score[3])
        self.contacts += d.ncon
        d.time = (score[4] - 2000) / 1000
        s = self.read(21*9).reshape(21, 9)
        d.sensordata[:] = s[-1]
        d.qvel[:] = s[-1, [0, 1, 5]]
        if not scan:
            return
        self.travel += float(.005 * np.linalg.norm(s[1:, :2], axis=1).sum())
        lidar = self.lidar3d
        lidar.imu[:, 0] = np.round(d.time + .005*np.arange(-20, 1), 9)
        lidar.imu[:, 1:] = s[:, 3:]
        if lidar.body_velocity is not None:
            lidar.body_velocity[:] = s[:-1, :2]
        lidar.points["timestamp"] = np.repeat(lidar.imu[:-1, 0], lidar.batch)[:, None]
        lidar.depth[:] = self.read(lidar.depth.size).reshape(lidar.depth.shape)
        samples = self.read(20*22).reshape(20, 22)
        if os.getenv("AS2_NAV_BENCH") == "1":
            self.truth.append(samples)
        lidar._emit(lidar.depth)

    def scan(self):
        # Before SLAM starts only the sensor-driven local preview needs odometry.
        from .geometry import project
        points = self.lidar3d.scan
        xyz = np.column_stack([points[k] for k in ("x", "y", "z")])
        mount = np.eye(4)
        mount[2, 3] = self.lidar3d.mount
        vx, vy, wz = self.d.qvel
        self.odom[2] += wz*DT
        c, s = math.cos(self.odom[2]), math.sin(self.odom[2])
        self.odom[:2] += np.array([vx*c-vy*s, vy*c+vx*s])*DT
        return np.minimum(project(xyz, mount, height=(.065, .62), distance=(.08, 15.),
                                  self_box=(-.04, -.04, .04, .04), bins=BINS)["ranges"], 15.)

    def step(self, command):
        if os.getenv("AS2_NAV_BENCH") == "1":
            self.applied.append(tuple(command))
        for _ in range(5):
            self.exchange(np.asarray(command))
        self.receive(True)
