"""Planar inertial base, range scans and IMU. No articulated gait or actuator transport."""
from math import atan2, cos, sin, pi, hypot
import mujoco as mj
import numpy as np

from .arena_scene import STEP, WALLS as WALLS, boxes as boxes, scene
from shared.as2 import CRUISE, TURN

SURVEY = [(0., -2.), (5., -2.), (5., 2.), (0., 2.), (0., 0.)]
BINS = 180
DT = .1


def beams(angles):
    return np.column_stack((np.cos(angles), np.sin(angles), np.zeros_like(angles)))


def ranges(model, data, origin, directions, exclude=-1):
    n = len(directions)
    distances = np.empty(n)
    mj.mj_multiRay(model, data, origin, directions.ravel(), None, True, exclude,
                   np.empty(n, np.int32), distances, None, n, 15.)
    return distances


class Arena:
    def __init__(self, terrain=None):
        self.terrain = terrain
        self.model = mj.MjModel.from_xml_string(scene(terrain))
        self.d = mj.MjData(self.model)
        self.base = self.model.body("base").id
        self.odom = np.zeros(3)
        self.travel = 0.
        self.contacts = 0
        self.crate = None
        self.lidar3d = None
        self.angles = np.arange(BINS)*2*pi/BINS - pi
        mj.mj_forward(self.model, self.d)

    def enable_lidar3d(self, columns=360, rings=128):
        from .lidar3d import Lidar3D
        walls = self.terrain.boxes if self.terrain is not None else None
        self.lidar3d = Lidar3D(self.model, DT, columns, rings, walls=walls)
        return self.lidar3d

    def obstacle(self, point):
        if point is not None:
            inside = (self.terrain.fits(point,.34) if self.terrain else
                      -2.6 < point[0] < 6.6 and -2.6 < point[1] < 2.6)
            if not inside or hypot(*(point-self.d.qpos[:2])) < 1.1:
                raise ValueError("obstacle too close or outside room")
        self.crate = point
        self.d.mocap_pos[0, :2] = point if point is not None else (4000. if self.terrain else 20.)
        mj.mj_forward(self.model, self.d)

    def scan(self):
        directions = beams(self.angles + self.d.qpos[2])
        distances = ranges(self.model, self.d, self.d.xpos[self.base], directions, self.base)
        distances[(distances < .08) | (distances > 15.)] = 15.
        return distances

    def step(self, command):
        vx, vy, omega = command
        if not np.isfinite(command).all() or hypot(vx, vy)>1.2 or abs(omega)>2.5:
            raise ValueError("invalid simulated twist")
        d = self.d
        if self.terrain and (vx or vy):
            _, (gx,gy) = self.terrain.surface(d.qpos[:2])
            a = d.qpos[2]
            dz = gx*(cos(a)*vx-sin(a)*vy) + gy*(sin(a)*vx+cos(a)*vy)
            scale = hypot(vx,vy)/hypot(vx,vy,dz)
            vx,vy = vx*scale,vy*scale
        for i in range(round(DT/STEP)):
            a = d.qpos[2]
            d.ctrl[:] = [cos(a)*vx-sin(a)*vy, sin(a)*vx+cos(a)*vy, omega]
            mj.mj_step(self.model, d)
            if self.lidar3d is not None:
                self.lidar3d.sample(self.model, d, i)
            # mj_step leaves sensors at the start of the step. The first
            # reading was consumed by the preceding tick's mj_forward.
            if i:
                self.integrate_sensors()
            self.contacts += int(d.ncon > 0)
        mj.mj_forward(self.model, d)
        self.integrate_sensors()
        if self.lidar3d is not None:
            self.lidar3d.finish(self.model, d)

    def integrate_sensors(self):
        # implicitfast integrates position with end-of-step velocity. The
        # velocimeter axes also correspond to the end-of-step heading.
        u, v, _, _, _, w = self.d.sensordata[:6]
        self.odom[2] += w*STEP
        h = self.odom[2]
        self.odom[0] += (cos(h)*u-sin(h)*v)*STEP
        self.odom[1] += (sin(h)*u+cos(h)*v)*STEP
        self.travel += hypot(u, v)*STEP

    def survey(self, waypoints, pose=None):
        x, y, yaw = self.odom if pose is None else pose
        while waypoints:
            dx, dy = waypoints[0][0]-x, waypoints[0][1]-y
            distance = hypot(dx, dy)
            if distance > .065:
                angle = atan2(dy, dx)-yaw
                error = atan2(sin(angle), cos(angle))
                speed = min(CRUISE, distance*3.) if abs(error) < .35 else 0.
                return speed, 0., max(-TURN, min(TURN, 3.*error))
            waypoints.pop(0)
        return 0., 0., 0.
