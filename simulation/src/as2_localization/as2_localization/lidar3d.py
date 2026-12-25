"""Rolling, time-ordered LiDAR and IMU for the planar Arena or a moving free base."""
from types import SimpleNamespace

import mujoco as mj
import numpy as np

from .arena_scene import scene
from shared.as2 import HEIGHT
from shared.scan_projection import gravity_frame as gravity_frame

POINT = np.dtype([(name, '<f4') for name in ('x', 'y', 'z', 'intensity')]
                 + [('ring', '<u2'), ('timestamp', '<f8')])
MAX_RANGE = 15.


class _RayWindow:
    """Exact broad phase for the large immutable wall set, independent of dynamics."""
    MARGIN = 8.

    def __init__(self, walls):
        self.walls = np.asarray(walls, dtype=float)
        self.rebuild(0., 0.)

    def rebuild(self, x, y):
        # Keep any box touching the scan disk, expanded by one travel margin.
        # Long walls can be in range even when their center is far outside.
        self.center = x, y
        delta = np.maximum(self.walls[:, :2] - self.center, self.center - self.walls[:, 2:])
        distance = np.linalg.norm(np.maximum(delta, 0.), axis=1)
        keep = np.flatnonzero(distance <= MAX_RANGE + self.MARGIN + 1e-6)
        nearby = SimpleNamespace(boxes=self.walls[keep].tolist())
        self.model = mj.MjModel.from_xml_string(scene(nearby))
        self.data = mj.MjData(self.model)
        self.base = self.model.body('base').id
        # Only world boxes and the crate are visible. Index -1 denotes a miss.
        self.ids = np.append(keep, [len(self.walls), -1])
        mj.mj_forward(self.model, self.data)

    def at(self, origin, source):
        dx, dy = origin[0]-self.center[0], origin[1]-self.center[1]
        if dx*dx + dy*dy > self.MARGIN**2:
            self.rebuild(origin[0], origin[1])
        # Arena.obstacle only translates the upright mocap crate in XY.
        crate, current = self.data.mocap_pos[0], source.mocap_pos[0]
        if crate[0] != current[0] or crate[1] != current[1]:
            crate[:] = current
            mj.mj_forward(self.model, self.data)
        return self.model, self.data, self.base


class Lidar3D:
    def __init__(self, model, period, columns=360, rings=128, *, walls=None,
                 chassis="base", groups=None, mount=HEIGHT/2, offset=None, sample_dt=None):
        self.dt = sample_dt or model.opt.timestep
        self.mount = mount
        self.groups = groups
        self.steps = round(period / self.dt)
        if (not isinstance(columns, int) or columns <= 0 or columns % self.steps
                or not isinstance(rings, int) or not 2 <= rings <= 128):
            raise ValueError(f"expected multiples of {self.steps} columns and 2..128 rings")
        self.base = model.body(chassis).id
        crate = mj.mj_name2id(model, mj.mjtObj.mjOBJ_BODY, "crate")
        self.crate = model.body_geomadr[crate] if crate >= 0 else None
        self.window = _RayWindow(walls) if walls is not None and len(walls) > 1000 else None
        self.batch = columns // self.steps
        az = np.arange(columns) * (2*np.pi / columns) - np.pi
        self.axes = np.column_stack((np.cos(az), np.sin(az), np.zeros(columns)))
        el = np.deg2rad(np.linspace(-25., 15., rings))
        self.cos = np.cos(el)
        self.sin = np.sin(el)
        self.tan = np.tan(el)
        self.floor = np.full(rings, np.inf)
        np.divide(-self.mount, self.sin, out=self.floor, where=self.sin < 0)
        self.dist = np.empty(columns)
        self.hits = np.empty(columns, dtype=np.int32)
        self.overflow = []
        self.imu = np.empty((self.steps + 1, 7))
        self.points = np.empty((columns, rings), dtype=POINT)
        self.points['intensity'] = 1.
        self.points['ring'] = np.arange(rings)
        self.scan = np.empty(0, dtype=POINT)
        self.body_velocity = None
        self.offset = offset
        if offset is not None:
            # Tilt and heave invalidate horizontal slicing. Trace every beam.
            self.directions = self.axes[:, None, :] * self.cos[None, :, None]
            self.directions[:, :, 2] = self.sin
            self.depth = np.empty((columns, rings))
            self.indices = np.empty(self.batch * rings, np.int32)

    def _imu(self, data, i):
        self.imu[i, 1:] = data.sensordata[3:9]
        if self.offset is not None:
            # Both the IMU site and free joint are at the base origin.
            w = data.sensordata[3:6]
            self.imu[i, 4:] += (np.cross(data.qacc[3:6], self.offset)
                                + np.cross(w, np.cross(w, self.offset)))

    def sample(self, model, data, i):
        """Call just after mj_step. Sensor and geom transforms still refer to t_i."""
        if i == 0:
            self.overflow.clear()
        self._imu(data, i)
        if self.body_velocity is not None and i in (0, self.steps//2):
            self.body_velocity[i] = data.sensordata[:2]
        start = i*self.batch
        rows = slice(start, start+self.batch)
        origin = data.xpos[self.base].copy()
        if self.offset is not None:
            rotation = data.xmat[self.base].reshape(3, 3)
            origin += rotation @ self.offset
            directions = self.directions[rows].reshape(-1, 3) @ rotation.T
            mj.mj_multiRay(model, data, origin, directions.ravel(), self.groups, True,
                           self.base, self.indices, self.depth[rows].ravel(), None,
                           len(self.indices), MAX_RANGE)
            return
        origin[2] = self.mount
        rays = self.axes[rows] @ data.xmat[self.base].reshape(3, 3).T
        hits, dist = self.hits[rows], self.dist[rows]
        ray_model, ray_data, exclude = model, data, self.base
        if self.window is not None:
            ray_model, ray_data, exclude = self.window.at(origin, data)
        mj.mj_multiRay(ray_model, ray_data, origin, rays.ravel(), self.groups, True, exclude,
                       hits, dist, None, self.batch, MAX_RANGE)
        if self.window is not None:
            hits[:] = self.window.ids[hits]
        # All walls have equal height. A beam clearing the shorter crate
        # can still see a wall behind it, so trace those beams individually.
        if self.crate is not None and self.crate in hits:
            top = data.geom_xpos[self.crate, 2] + model.geom_size[self.crate, 2]
            j, k = np.nonzero((hits[:, None] == self.crate) &
                              (origin[2] + dist[:, None]*self.tan > top))
            if len(j):
                directions = rays[j] * self.cos[k, None]
                directions[:, 2] = self.sin[k]
                depth = np.empty(len(j))
                mj.mj_multiRay(ray_model, ray_data, origin, directions.ravel(), self.groups, True,
                               exclude, np.empty(len(j), np.int32), depth, None,
                               len(j), MAX_RANGE)
                self.overflow.append((start+j, k, depth))

    def finish(self, model, data):
        """After mj_forward, close the IMU interval and emit only local hits."""
        self._imu(data, -1)
        self.imu[:, 0] = np.round(data.time + (np.arange(self.steps+1)-self.steps)*self.dt, 9)
        self.points['timestamp'] = np.repeat(self.imu[:-1, 0], self.batch)[:, None]
        if self.offset is not None:
            self._emit(self.depth)
            return
        top = data.geom_xpos[self.hits, 2] + model.geom_size[self.hits, 2]
        z = self.mount + self.dist[:, None]*self.tan
        wall = (self.hits[:, None] >= 0) & (z >= 0) & (z <= top[:, None])
        depth = np.where(wall, self.dist[:, None]/self.cos, np.inf)
        for j, k, ranges in self.overflow:
            depth[j, k] = ranges
        np.minimum(depth, self.floor, out=depth)
        self._emit(depth)

    def _emit(self, depth):
        valid = (depth >= .08) & (depth <= MAX_RANGE)
        depth[~valid] = 0.
        planar = depth*self.cos
        self.points['x'] = planar*self.axes[:, :1]
        self.points['y'] = planar*self.axes[:, 1:2]
        self.points['z'] = depth*self.sin
        self.scan = self.points[valid]
