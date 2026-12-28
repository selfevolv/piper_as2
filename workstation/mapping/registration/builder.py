"""Raw scan evidence and grid votes for verified onboard maps."""
from itertools import islice
from rosbags.rosbag2 import Reader, ReaderError
import re

import numpy as np

from mapping.grid.grid import classify, counts
from data.quality.bag_quality import header_time, timestamps
from perception.lidar.cloud import cloud_values
from mapping.registration.local_map import pcl, level_basis
from data.library.resource_store import find
from data.library.bags import BAG, bag_files
from communication.dds.schema import CLOUD, LASER_IMU, ROBOT, decode, ros_name


def segments(rows):
    """Use the sensor clock, never join separate bursts by arrival time."""
    groups = []
    for row in rows:
        if not groups or not 0 < row[1] - groups[-1][-1][1] <= .55:
            groups.append([])
        groups[-1].append(row)
    return max(groups, key=len, default=[])


def scan_end(header, times):
    # JT128 may keep device uptime in the points after the header is retimed.
    # The header anchors the first return in the trajectory clock.
    duration = float(times.flat[-1]) - float(times.flat[0])
    if not np.isfinite(duration) or duration < 0:
        raise ValueError("点云帧内时间异常")
    sec, ns = header
    return sec + ns / 1e9 + duration


def bag_scans(name):
    # Stream the chosen segment. Unlike browser playback this does not cache the bag in RAM.
    if not isinstance(name, str) or not re.fullmatch(BAG, name):
        raise ValueError("请选择本地录包")
    folder = find("recordings", name)
    bag_files(folder)  # Reject missing or redirected shards before opening the reader.
    try:
        with Reader(folder) as bag:
            def channels(topic):
                return [c for c in bag.connections if c.topic == topic[2:]
                        and c.msgtype == ros_name(ROBOT[topic]) and c.ext.serialization_format == "cdr"]

            clouds, imu = channels(CLOUD), channels(LASER_IMU)
            if not clouds:
                raise ValueError("此录包没有雷达点云")
            rows = []
            for i, (_, arrival, raw) in enumerate(bag.messages(connections=clouds)):
                sec, ns = header_time(raw)
                rows.append((i, sec + ns / 1e9, arrival))
            part = segments(rows)
            if len(part) < 3:
                raise ValueError("缺少连续点云，至少需要 3 帧")
            start = part[0][2]
            samples = []
            if imu:
                window = bag.messages(connections=imu, start=start-250000000, stop=start+250000001)
                for _, _, raw in islice(window, 100):
                    a = decode(ROBOT[LASER_IMU], raw).linear_acceleration
                    samples.append([a.x, a.y, a.z])
            gravity = np.median(samples, axis=0) if samples else None
            scans = islice(bag.messages(connections=clouds), part[0][0], part[-1][0]+1)
            for _, _, raw in scans:
                cloud = decode(ROBOT[CLOUD], raw)
                # FAST-LIO stamps odometry at the final JT128 return, not the scan header.
                stamp = scan_end(header_time(raw), timestamps(cloud))
                yield stamp, cloud_values(cloud, 120000), gravity, len(rows)
    except ReaderError as exc:
        raise ValueError("无法读取 ROS 2 录包") from exc


def level(points, gravity):
    # The AS2 LiDAR in the reference recordings has +Y approximately up. Verify the floor even when an IMU is present.
    up = np.array(gravity if gravity is not None else [0., 0., 0.], dtype=float)
    if up.shape != (3,) or not 7 < np.linalg.norm(up) < 12:
        up = np.array([0., 1., 0.])
    up = up / np.linalg.norm(up)
    heights = points @ up
    candidates = points[(heights > -.75) & (heights < -.11)]
    if len(candidates) < 100:
        raise ValueError("未检测到足够的地面点")
    engine = pcl()
    try:
        plane = engine.floor(candidates, up)
    except ValueError as exc:
        raise ValueError("地面估计不稳定，请检查雷达和 IMU") from exc
    if plane[:3] @ up < 0:
        plane = -plane
    normal, z = plane[:3], -plane[3]
    if normal @ up < .97 or not -.78 < z < -.09:
        raise ValueError("地面估计不稳定，请检查雷达和 IMU")
    pose = np.eye(4)
    pose[:3, :3] = level_basis(normal)
    pose[2, 3] = -z
    return pose


class GridBuilder:
    # Independent votes per scan. Never label unobserved space as free.
    size = 896

    def __init__(self, resolution):
        if resolution not in (.05, .1):
            raise ValueError("请选择 5 或 10 厘米分辨率")
        self.resolution = resolution
        self.counts = np.zeros((3, self.size, self.size), dtype=np.uint32)
        self.xyz = np.empty((0, 3), dtype=np.float32)
        self.poses = []

    def indices(self, world):
        x, y = (np.floor(world[:, :2] / self.resolution).astype(int) + self.size // 2).T
        if min(x.min(), y.min()) < 2 or max(x.max(), y.max()) >= self.size - 2:
            raise ValueError("达到局部地图范围")
        return x, y

    def grid(self):
        mask = self.counts.any(axis=0)
        y, x = np.where(mask)
        if not len(x):
            raise ValueError("没有可用的地面或障碍物")
        a, b = x.min()-2, y.min()-2
        pixels = classify(*self.counts[:, b:y.max()+3, a:x.max()+3])
        origin = [(int(i)-self.size//2)*self.resolution for i in (a, b)]
        return dict(width=pixels.shape[1], height=pixels.shape[0], origin=origin,
                    resolution=self.resolution, pixels=pixels.ravel().tolist(),
                    cells=counts(pixels))
