"""Link-local AS2 geometry in the deskewed cloud frame. No shadow removal."""
from collections import deque
import ctypes
import json
from itertools import islice
import math
import socket
import struct
import subprocess
import xml.etree.ElementTree as ET

import numpy as np


MOTORS = tuple(f'{leg}_{part}_joint' for leg in ('FR', 'FL', 'RR', 'RL')
               for part in ('hip', 'thigh', 'calf'))


def rotation(rpy):
    cr, cp, cy = map(math.cos, rpy)
    sr, sp, sy = map(math.sin, rpy)
    return np.array([[cy*cp, cy*sp*sr-sy*cr, cy*sp*cr+sy*sr],
                     [sy*cp, sy*sp*sr+cy*cr, sy*sp*cr-cy*sr], [-sp, cp*sr, cp*cr]])


def vector(element, key):
    return np.array([float(v) for v in element.attrib[key].split()])


def origin(element):
    pose = element.find('origin')
    matrix = np.eye(4)
    matrix[:3, :3] = rotation(vector(pose, 'rpy'))
    matrix[:3, 3] = vector(pose, 'xyz')
    return matrix


class Model:
    def __init__(self, path, mount):
        self.mount = mount
        robot = ET.parse(path)
        self.chain = []
        self.limits = np.zeros((12, 2))
        for joint in robot.findall('joint'):
            if joint.get('type') == 'floating':
                continue
            index = axis = None
            if joint.get('type') != 'fixed':
                index = MOTORS.index(joint.get('name'))
                axis = vector(joint.find('axis'), 'xyz')
                if not (np.array_equal(axis, [1, 0, 0]) or np.array_equal(axis, [0, 1, 0])):
                    raise ValueError('Unexpected AS2 joint axis')
                limit = joint.find('limit')
                self.limits[index] = float(limit.get('lower')), float(limit.get('upper'))
            self.chain.append((joint.find('parent').get('link'), joint.find('child').get('link'),
                               origin(joint), index, axis))
        self.shapes = []
        for link in robot.findall('link'):
            for collision in link.findall('collision'):
                shape = collision.find('geometry')[0]
                kind = shape.tag
                if kind == 'box':
                    size = vector(shape, 'size') / 2
                elif kind == 'sphere':
                    size = float(shape.get('radius'))
                elif kind == 'cylinder':
                    size = float(shape.get('radius')), float(shape.get('length')) / 2
                else:
                    raise ValueError('Unsupported AS2 collision geometry')
                self.shapes.append((link.get('name'), origin(collision), kind, size))
        if len(self.shapes) != 31 or np.any(self.limits[:, 0] >= self.limits[:, 1]):
            raise ValueError('Incomplete AS2 collision model')

    def load_mesh(self, path, calibration=None):
        if __package__:
            from onboard.mapping.localization.nav_sensors import rigid
        else:
            from nav_sensors import rigid
        calibration = calibration or path.with_name('base_link_from_factory_body.json')
        self.mount = rigid(json.loads(calibration.read_bytes()))
        with np.load(path, allow_pickle=False) as data:
            self.pitch = float(data['pitch'])
            self.grids = {}
            for name in self.poses(self.limits.mean(axis=1)):
                grid, start = data[name], data[name + '_origin']
                if (grid.ndim != 3 or grid.dtype != np.bool_ or not grid.any()
                        or start.shape != (3,) or not np.isfinite(start).all()):
                    raise ValueError('Invalid mesh for ' + name)
                self.grids[name] = grid, start
            if self.pitch != .002 or len(self.grids) != 17:
                raise ValueError('Unexpected AS2 mesh resolution or link count')

    def mesh_mask(self, points, frames, counts):
        own = np.zeros(len(points), dtype=bool)
        for name, (grid, start) in self.grids.items():
            pose = frames[name]
            local = (points - pose[:3, 3]) @ pose[:3, :3]
            indices = np.rint((local - start) / self.pitch).astype(np.int32)
            inside = ((indices >= 0) & (indices < grid.shape)).all(axis=1)
            candidates = np.flatnonzero(inside & ~own)
            hits = candidates[grid[tuple(indices[candidates].T)]]
            own[hits] = True
            if counts is not None and hits.size:
                counts[name] = counts.get(name, 0) + len(hits)
        return own

    def poses(self, q):
        frames = {'base_link': np.eye(4)}
        for parent, child, offset, index, axis in self.chain:
            pose = frames[parent] @ offset
            if index is not None:
                pose[:3, :3] = pose[:3, :3] @ rotation(axis * q[index])
            frames[child] = pose
        return frames

    def load_native(self, library):
        fn = ctypes.CDLL(str(library)).as2_contains
        matrix = np.ctypeslib.ndpointer(np.float64, ndim=2, flags='C_CONTIGUOUS')
        fn.argtypes = [matrix, ctypes.c_size_t, matrix, ctypes.c_size_t,
                       np.ctypeslib.ndpointer(np.uint8, ndim=1, flags='C_CONTIGUOUS')]
        fn.restype = ctypes.c_int
        self.native = fn

    def native_mask(self, points, frames):
        rows = np.zeros((len(self.shapes), 17))
        for row, (name, offset, kind, size) in zip(rows, self.shapes):
            if kind == 'sphere':
                row[:2] = 1, size
            elif kind == 'cylinder':
                row[:3] = 2, size[0], 2*size[1]
            else:
                row[0], row[1:4] = 3, 2*size
            row[4] = 0. if name == 'base_link' else .01
            row[5:] = (frames[name] @ offset)[:3].ravel()
        result = np.zeros(len(points), dtype=np.uint8)
        if self.native(np.ascontiguousarray(points, dtype=np.float64), len(points), rows, len(rows), result):
            raise ValueError('Invalid robot_self_filter shape')
        return result.view(bool)

    def filter(self, cloud, q, counts=None):
        frames = self.poses(q)
        ix = slice(None)
        if hasattr(self, 'grids'):
            # Bound the articulated meshes in sensor coordinates, including
            # the half-sample margin of nearest-neighbour grid lookup.
            sensor = np.linalg.inv(self.mount)
            lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
            for name, (grid, start) in self.grids.items():
                t = sensor @ frames[name]
                size = np.array(grid.shape) * self.pitch
                center = t[:3, 3] + t[:3, :3] @ (start + (size - self.pitch)/2)
                extent = np.abs(t[:3, :3]) @ (size/2)
                lo, hi = np.minimum(lo, center - extent), np.maximum(hi, center + extent)
            x, y, z = cloud.T
            ix = np.flatnonzero((x >= lo[0]) & (x <= hi[0]) & (y >= lo[1]) &
                                (y <= hi[1]) & (z >= lo[2]) & (z <= hi[2]))
            if not ix.size:
                return cloud
        points = cloud[ix] @ self.mount[:3, :3].T + self.mount[:3, 3]
        if hasattr(self, 'grids'):
            own = self.mesh_mask(points, frames, counts)
        elif counts is None and hasattr(self, 'native'):
            own = self.native_mask(points, frames)
        else:
            own = self.reference_mask(points, frames, counts)
        if not own.any():
            return cloud
        if not hasattr(self, 'grids'):
            return cloud[~own]
        keep = np.ones(len(cloud), dtype=bool)
        keep[ix[own]] = False
        return cloud[keep]

    def reference_mask(self, points, frames, counts):
        own = np.zeros(len(points), dtype=bool)
        for name, offset, kind, size in self.shapes:
            transform = frames[name] @ offset
            local = (points - transform[:3, 3]) @ transform[:3, :3]
            # No expansion of the head or torso into the sensor aperture.
            pad = 0. if name == 'base_link' else .01
            before = own.sum() if counts is not None else 0
            if kind == 'box':
                own |= (np.abs(local) <= size + pad).all(axis=1)
            elif kind == 'sphere':
                own |= np.einsum('ij,ij->i', local, local) <= (size + pad)**2
            else:
                x, y, z = local.T
                own |= (x*x + y*y <= (size[0] + pad)**2) & (np.abs(z) <= size[1] + pad)
            if counts is not None and own.sum() > before:
                counts[name] = counts.get(name, 0) + int(own.sum()-before)
        return own


def interpolate(samples, stamp):
    # Compare in one domain: factory source time or legacy local time.
    for (right, b), (left, a) in zip(reversed(samples), islice(reversed(samples), 1, None)):
        if left <= stamp <= right and 0 < right - left <= 80_000_000:
            return a + (b-a)*((stamp-left)/(right-left)), (right-left)/1e6
    return None, None


class JointHistory:
    def __init__(self, model):
        self.model = model
        self.samples = deque(maxlen=32)

    def add(self, ns, values):
        q = np.asarray(values)
        low, high = self.model.limits.T
        if q.shape != low.shape or not ((low <= q) & (q <= high)).all():
            self.samples.clear()
            return
        if self.samples and ns <= self.samples[-1][0]:
            self.samples.clear()
        self.samples.append((ns, q))

    def filter(self, points, stamp, counts=None):
        q, span = interpolate(self.samples, stamp)
        if q is None:
            return points, dict(active=False, removed=0, reason='no_bracket')
        result = self.model.filter(points, q, counts)
        return result, dict(active=True, span_ms=round(span, 2), removed=len(points)-len(result))


class JointFilter(JointHistory):
    def __init__(self, directory, mount, *, factory=False):
        super().__init__(Model(directory / 'as2.urdf', mount))
        geometry = directory / 'as2_mesh.npz'
        if factory and geometry.exists():
            self.model.load_mesh(geometry)
        elif (directory / 'libas2_contains.so').exists():
            self.model.load_native(directory / 'libas2_contains.so')
        # Full-rate LowState needs more than 32 samples during deskew and CMU.
        self.samples = deque(maxlen=1024)
        self.sock, peer = socket.socketpair(type=socket.SOCK_DGRAM)
        self.sock.setblocking(False)
        with peer:
            self.reader = subprocess.Popen(['/bin/bash', str(directory / 'navigation_frontend.sh'),
                                            'joints', str(peer.fileno())], pass_fds=(peer.fileno(),))

    def drain(self):
        while True:
            try:
                raw = self.sock.recv(128)
            except BlockingIOError:
                break
            ns, *values = struct.unpack('<Q12f', raw)
            self.add(ns, values)

    def filter(self, points, stamp):
        self.drain()
        if self.reader.poll() is not None:
            return points, dict(active=False, removed=0, reason='reader_exited')
        return super().filter(points, stamp)

    def close(self):
        self.sock.close()
        if self.reader.poll() is None:
            self.reader.terminate()
            self.reader.wait(timeout=3)


if __name__ == '__main__':
    from pathlib import Path
    from nav_sensors import rigid
    root = Path(__file__).resolve().parent
    mount = rigid(json.loads((root/'base_link_from_jt128.json').read_bytes()))
    model = Model(root/'as2.urdf', mount)
    if (root/'as2_mesh.npz').exists():
        model.load_mesh(root/'as2_mesh.npz')
    model.filter(np.zeros((1, 3)), model.limits.mean(axis=1))
