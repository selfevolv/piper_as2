"""Project verified native FAST-LIO output. Raw scans supply evidence, never a second pose."""
import json

import numpy as np

from mapping.registration.builder import GridBuilder, level
from mapping.grid.grid import vote
from mapping.registration.local_map import level_basis, open_map, transform


def sidecar(folder, key, job):
    path = folder / (key + ".poses.json")
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 4 * 1024**2:
        raise ValueError("缺少同次 FAST-LIO 轨迹，仅保留原始点云")
    doc = json.loads(path.read_bytes())
    if not isinstance(doc, dict) or doc.get("job") != job:
        return None
    if doc.get("pcd_sha256") != key[4:]:
        raise ValueError("FAST-LIO 轨迹与点云摘要不符")
    return doc


class FastLioBuilder(GridBuilder):
    onboard_rotation = None

    def load(self, folder, key, job):
        from pypcd4 import PointCloud
        from scipy.spatial.transform import Rotation

        doc = sidecar(folder, key, job) or {}
        alignment = doc.get("alignment") or {}
        if not isinstance(alignment, dict):
            raise ValueError("机载地图转正信息无效")
        self.onboard_rotation = alignment.get("rotationDegrees")
        if self.onboard_rotation is not None:
            basis = np.asarray(alignment.get("levelFromCameraInit"), dtype=float)
            if (type(self.onboard_rotation) not in (int, float) or not -45 <= self.onboard_rotation <= 45
                    or basis.shape != (3, 3) or not np.isfinite(basis).all()
                    or not np.allclose(basis.T @ basis, np.eye(3)) or np.linalg.det(basis) <= 0):
                raise ValueError("机载地图转正坐标系无效")
            self.onboard_basis = basis
        self.pipeline = " → ".join(str(doc[k]) for k in ("algorithm", "cleanup") if doc.get(k))
        rows = doc.get("poses")
        if (not isinstance(rows, list) or doc.get("odom") != len(rows)
                or not 3 <= len(rows) <= 12000):
            raise ValueError("同次 FAST-LIO 轨迹缺失或不完整")
        values = np.asarray(rows, dtype=float)
        if (values.shape != (len(rows), 8) or not np.isfinite(values).all()
                or not all(type(row[0]) is int and row[0] > 0 for row in rows)
                or not np.allclose(np.linalg.norm(values[:, 4:], axis=1), 1., atol=.001)):
            raise ValueError("FAST-LIO 轨迹格式错误")
        self.stamps = np.asarray([row[0] for row in rows], dtype=np.int64)
        if np.any(np.diff(self.stamps) <= 0):
            raise ValueError("FAST-LIO 轨迹时间不连续")
        self.native = np.tile(np.eye(4), (len(rows), 1, 1))
        self.native[:, :3, :3] = Rotation.from_quat(values[:, 4:]).as_matrix()
        self.native[:, :3, 3] = values[:, 1:4]
        with open_map(folder, key) as stream:
            cloud = PointCloud.from_fileobj(stream)
            self.source = cloud.numpy(["x", "y", "z"])
            if len(self.source) != cloud.points or not np.isfinite(self.source).all():
                raise ValueError("FAST-LIO 点云格式错误")

    def start(self, gravity):
        from scipy.spatial import cKDTree

        if gravity is None or not 7 < np.linalg.norm(gravity) < 12:
            raise ValueError("缺少可靠的初始 IMU 重力方向")
        local = self.source[np.linalg.norm(self.source, axis=1) < 4.]
        self.frame = level(local, gravity)
        if self.onboard_rotation is not None:
            # Uploaded geometry already contains the yaw correction. Refine
            # the floor normal without resetting X to the raw LiDAR axis.
            normal = self.onboard_basis @ self.frame[2, :3]
            self.frame[:3, :3] = level_basis(normal) @ self.onboard_basis
        self.xyz = transform(self.source, self.frame).astype("<f4")
        del self.source
        self.tree = cKDTree(self.xyz)
        self.registration = dict(heightFrame="ground", lidarHeight=float(self.frame[2, 3]),
                                 map_T_camera_init=self.frame.tolist(), child="body")

    def add(self, stamp, xyz, gravity):
        i = len(self.poses)
        if i == len(self.stamps):
            return
        delta = round(stamp * 1e9) - int(self.stamps[i])
        if delta < -1_000_000:
            return  # IMU warm-up and scans without an odometry output.
        if delta > 1_000_000:
            raise ValueError("FAST-LIO 轨迹与录包扫描结束时间不符")
        if not i:
            self.start(gravity)
        pose = self.frame @ self.native[i]
        # A native PCD no longer carries scan IDs. Recover per-scan support for its
        # actual points, so one dense return never counts as three observations.
        points = xyz[:, :3]
        distance = np.linalg.norm(points, axis=1)
        world = transform(points[(distance > .27) & (distance < 12)], pose)
        _, ids = self.tree.query(world, distance_upper_bound=.075)
        hits = self.xyz[ids[ids < len(self.xyz)]]
        if not len(hits):
            raise ValueError("录包扫描与 FAST-LIO 地图没有重合")
        vote(self.counts, hits, pose[:2, 3], *self.indices(hits))
        self.poses.append(dict(stamp_ns=int(self.stamps[i]), map_T_sensor=pose.tolist()))
