"""Read-only Foxy subscriber. The worker receives files only, no ROS graph."""
import json
import math
import os
from pathlib import Path
import select
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from zipfile import ZipFile

import numpy as np
import rclpy
from geometry_msgs.msg import PoseStamped
from sensor_msgs.msg import PointCloud2
from rclpy.qos import qos_profile_sensor_data

HOME = Path.home() / "as2_platform"
TOOLS = HOME / "lyrical-rtab"
sys.path.insert(0, str(TOOLS))
sys.path.append(str(HOME / "navigation-current"))
from as2 import HEIGHT
from nav_localization import matching_map, registration_min_z, planar, xya
from lio_registration import Locator


def stamp(msg):
    if msg.header.frame_id != "odom":
        raise ValueError("原厂位姿和点云必须在 odom 系")
    t = msg.header.stamp
    return t.sec * 10**9 + t.nanosec


def capture(folder, seconds):
    poses, scans = [], []

    def pose(msg):
        p, q = msg.pose.position, msg.pose.orientation
        yaw = math.atan2(2*(q.w*q.z + q.x*q.y), 1-2*(q.y*q.y + q.z*q.z))
        poses.append((stamp(msg), p.x, p.y, p.z, yaw))

    def cloud(msg):
        if msg.is_bigendian or [(f.name, f.offset, f.datatype) for f in msg.fields[:3]] != [
                ("x", 0, 7), ("y", 4, 7), ("z", 8, 7)]:
            raise ValueError("原厂点云格式不匹配")
        xyz = np.ndarray((msg.height, msg.width, 3), "<f4", buffer=msg.data,
                         strides=(msg.row_step, msg.point_step, 4)).reshape(-1, 3)
        path = folder / ("%d.raw" % stamp(msg))
        xyz[np.isfinite(xyz).all(axis=1)].tofile(path)
        scans.append((stamp(msg), path))

    rclpy.init(args=[])
    node = rclpy.create_node("as2_survey_reader")
    try:
        node.create_subscription(PoseStamped, "/utlidar/robot_pose", pose, qos_profile_sensor_data)
        node.create_subscription(PointCloud2, "/utlidar/cloud_deskewed", cloud, qos_profile_sensor_data)
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if select.select([sys.stdin], [], [], 0)[0]:
                raise ValueError("采集连接已断开")
            rclpy.spin_once(node, timeout_sec=.1)
    finally:
        node.destroy_node()
        rclpy.shutdown()
    return poses, scans


def paired(poses, scans):
    if not poses or not scans:
        raise ValueError("未收到原厂点云或位姿")
    mount = json.loads((HOME/"config/navigation-frames.json").read_bytes())["transform"]
    stamps = np.array([p[0] for p in poses])
    if np.any(np.diff(stamps) <= 0):
        raise ValueError("原厂位姿时间不连续")
    values = np.array([p[1:] for p in poses])
    values[:, 3] = np.unwrap(values[:, 3])
    for ts, path in scans:
        i = np.searchsorted(stamps, ts)
        if not 0 < i < len(stamps):
            continue
        weight = (ts - stamps[i-1]) / (stamps[i] - stamps[i-1])
        x, y, z, yaw = values[i-1] + weight * (values[i] - values[i-1])
        # Deskewed XYZ are already in odom. Only translate to the lidar origin
        # and undo yaw, never apply the raw JT128 axis conversion again.
        sensor = planar(x, y, yaw) @ planar(*mount[:2], 0)
        sensor[2, 3] = z
        xyz = np.fromfile(path, "<f4").reshape(-1, 3)
        local = (xyz - sensor[:3, 3]) @ sensor[:3, :3]
        yield ts, sensor, local.astype("<f4")


def build(folder, reference, metadata, poses, scans):
    env = dict(os.environ, LD_LIBRARY_PATH="", AS2_RTAB_NATIVE_GRID="1", AS2_RTAB_SESSION_GRID="1")
    frames = []
    last = None
    for ts, sensor, points in paired(poses, scans):
        p = xya(sensor)
        if len(frames) >= 3 and math.dist(last[:2], p[:2]) < .08 and abs(
                math.remainder(last[2]-p[2], 2*math.pi)) < .12:
            continue
        if not frames:
            fit = subprocess.run([TOOLS/"floor-fit"], env=env, input=points.tobytes(), stdout=subprocess.PIPE)
            if fit.returncode:
                continue
            height = float(fit.stdout)
            ground = sensor[2, 3] - height
            locator = Locator(matching_map(reference, metadata), min_z=registration_min_z(metadata, HEIGHT))
            match = locator.locate(points + [0, 0, height - metadata["lidarHeight"]],
                                   prior=metadata["prior"], dense=True)
            if match is None:
                raise ValueError("原厂点云未能匹配底图")
            anchor = planar(*match) @ np.linalg.inv(planar(*p))
        points[:, 2] += sensor[2, 3] - ground
        path = folder / ("%d.xyz" % ts)
        points.tofile(path)
        frames.append((ts, xya(anchor @ sensor), path, sensor[2, 3] - ground))
        last = p
    if len(frames) < 3:
        raise ValueError("同步点云或地面观测不足")
    db, log = folder/"memory.db", folder/"session.txt"
    previous = db.exists()
    with subprocess.Popen([HOME/"mapping/current/worker", db, log, folder, str(frames[0][3])], env=env,
                          stdin=subprocess.PIPE, stdout=sys.stderr) as proc:
        for ts, pose, path, h in frames:
            proc.stdin.write(struct.pack("<5d", ts/1e9, *pose, path.stat().st_size//12))
            local = np.fromfile(path, "<f4").reshape(-1, 3)
            local[:, 2] -= h
            proc.stdin.write(local.tobytes())
        proc.stdin.close()
        if proc.wait():
            raise ValueError("RTAB-Map 建图失败")
    lines = log.read_text().splitlines()
    joined = any(line.startswith("join ") for line in lines)
    ids = [line.split()[1] for line in lines if line.startswith("frame ")]
    optimized = {str(int(row[0])): planar(row[2], row[3], row[5])
                 for row in np.loadtxt(folder/"rays.txt", ndmin=2)}
    if lines[-1] != "closed" or len(ids) != len(frames) or (previous and not joined):
        raise ValueError("RTAB-Map 未完成会话关联")
    meta = dict(score=locator.score, alternative=locator.alternative, joined=joined,
                received=len(scans), frames=[])
    with ZipFile(folder/"result.zip", "w") as out:
        out.write(db, "memory.db")
        out.write(log, "session.txt")
        out.write(folder/"grid.bin", "grid.bin")
        for key, (ts, _, path, h) in zip(ids, frames):
            pose = optimized[key].copy()
            pose[2, 3] = h
            meta["frames"].append(dict(stamp_ns=ts, map_T_sensor=pose.tolist()))
            out.write(path, path.name)
        out.writestr("result.json", json.dumps(meta, allow_nan=False))
    with (folder/"result.zip").open("rb") as src:
        shutil.copyfileobj(src, sys.stdout.buffer)


def main():
    seconds = int(sys.argv[1])
    if not 5 <= seconds <= 120:
        raise ValueError("采集时长无效")
    with tempfile.TemporaryDirectory(dir=HOME) as tmp:
        folder = Path(tmp)
        size, db_size, h, seeded = struct.unpack("<QQd?", sys.stdin.buffer.read(25))
        prior = struct.unpack("<3d", sys.stdin.buffer.read(24)) if seeded else None
        reference = np.frombuffer(sys.stdin.buffer.read(size), "<f4").reshape(-1, 3)
        if db_size:
            with (folder/"memory.db").open("xb") as dst:
                dst.write(sys.stdin.buffer.read(db_size))
        build(folder, reference, dict(heightFrame="ground", lidarHeight=h, prior=prior), *capture(folder, seconds))


if __name__ == "__main__":
    main()
