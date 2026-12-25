"""Read bounded traces from local archives. Time zero is the first record, never wall time."""

from collections import Counter
import json
import math
import re
import sqlite3
import zlib

from data.library.resource_store import find
from simulation.evaluation.recordings import localized_map, sim_db
from data.library.bags import manifest, open_recording
from communication.dds.schema import CLOUD, LASER_IMU, ROBOT, decode, ros_name


LIMIT = 1500
TOPICS = (
    "rt/uslam/localization/odom", "rt/odom", "rt/uslam/frontend/odom",
    "rt/lio_sam_ros2/mapping/odometry", "rt/utlidar/robot_pose",
    "rt/lf/sportmodestate", "rt/sportmodestate", LASER_IMU, "rt/imu", CLOUD,
)


def finite(v):
    return type(v) in (int, float) and -1e12 < v < 1e12


def speed(x, y):
    return math.hypot(x, y) if finite(x) and finite(y) else None


def map_id(value):
    return value if isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) else None


def simulation(folder):
    with sim_db(folder) as db:
        db.execute("BEGIN")
        info = json.loads(db.execute("SELECT doc FROM info").fetchone()[0])
        total, start, end = db.execute("SELECT COUNT(*),MIN(ms),MAX(ms) FROM frames").fetchone()
        if not total:
            raise ValueError("仿真记录为空")
        rows = db.execute(
            "SELECT ms,raw FROM frames WHERE (n-1)%?=0 OR n=? ORDER BY n",
            (math.ceil(total/LIMIT), total),
        )
        points = []
        digest = map_id(info.get("mapId")) if info["mode"] != "mujoco" else None
        for ms, raw in rows:
            f = json.loads(zlib.decompress(raw))
            if digest and localized_map(f) != digest:
                raise ValueError("仿真地图标识与帧不一致")
            motion = f.get("motion")
            motion = motion if isinstance(motion, dict) else {}
            # MuJoCo's speed field is a playback multiplier, not ground speed.
            velocity = f.get("speed") if info["mode"] != "mujoco" else None
            yaw_rate = f.get("yaw_rate", motion.get("w"))
            points.append(dict(
                ms=ms-start, pose=f["pose" if digest else "truth"],
                speed=velocity if finite(velocity) else speed(motion.get("vx"), motion.get("vy")),
                wz=yaw_rate if finite(yaw_rate) else None,
            ))
            if info["mode"] == "mujoco":
                xyz = f.get("position_m")
                if isinstance(xyz, list) and len(xyz) == 3 and finite(xyz[2]):
                    points[-1]["height"] = xyz[2]
                if finite(f.get("contacts")):
                    points[-1]["contacts"] = f["contacts"]
            acceleration = f.get("acceleration")
            if isinstance(acceleration, list) and len(acceleration) == 3 and all(map(finite, acceleration)):
                points[-1].update(zip(("ax", "ay", "az"), acceleration))
    return dict(samples=points, duration=end-start, total=total, mapId=digest,
                frameId="map" if digest else None, topic="pose" if digest else "truth")


def motion(topic, msg):
    if topic.endswith("/sportmodestate"):
        return dict(pose=[*msg.position[:2], msg.imu_state.rpy[2]],
                    speed=speed(*msg.velocity[:2]), wz=msg.yaw_speed)
    if topic in (LASER_IMU, "rt/imu"):
        a = msg.linear_acceleration
        return dict(ax=a.x, ay=a.y, az=a.z, wz=msg.angular_velocity.z)
    pose = msg.pose
    result = dict(frame=msg.header.frame_id)
    if hasattr(msg, "twist"):
        pose, twist = pose.pose, msg.twist.twist
        result.update(speed=speed(twist.linear.x, twist.linear.y), wz=twist.angular.z)
    q = pose.orientation
    norm = q.x*q.x + q.y*q.y + q.z*q.z + q.w*q.w
    yaw = math.atan2(2*(q.w*q.z + q.x*q.y), norm - 2*(q.y*q.y + q.z*q.z)) if norm else None
    result["pose"] = [pose.position.x, pose.position.y, yaw]
    return result


def recording(folder):
    doc, paths = manifest(folder)
    counts, starts, ends = Counter(), [], []
    for path in paths:
        with open_recording(path) as db:
            for name, kind, fmt, n, first, last in db.execute("""
                    SELECT t.name,t.type,t.serialization_format,COUNT(*),MIN(m.timestamp),MAX(m.timestamp)
                    FROM messages m JOIN topics t ON t.id=m.topic_id GROUP BY m.topic_id"""):
                starts.append(first)
                ends.append(last)
                counts[name, kind, fmt] += n
    if not counts:
        raise ValueError("录包为空")
    # A single native channel per trace. Never integrate IMU to invent a trajectory.
    channels = [(t[2:], ros_name(ROBOT[t]), "cdr") for t in TOPICS]
    selected = next((key for key in channels if counts[key]), counts.most_common(1)[0][0])
    topic, total = "rt" + selected[0], counts[selected]
    stride, start, end = math.ceil(total/LIMIT), min(starts), max(ends)
    samples, frames = [], set()
    at = 0
    for path in paths:
        with open_recording(path) as db:
            rows = db.execute("""
                SELECT m.id,m.timestamp,length(m.data) FROM messages m JOIN topics t ON t.id=m.topic_id
                WHERE t.name=? AND t.type=? AND t.serialization_format=? ORDER BY m.timestamp,m.id""", selected)
            for index, stamp, length in rows:
                at += 1
                if (at-1) % stride and at != total:
                    continue
                data = {}
                if selected in channels and topic != CLOUD and length <= 65536:
                    raw = db.execute("SELECT data FROM messages WHERE id=?", (index,)).fetchone()[0]
                    try:
                        data = motion(topic, decode(ROBOT[topic], raw))
                    except Exception:
                        # Malformed samples still have a recorded timestamp and size.
                        pass
                frames.add(data.pop("frame", None))
                if "pose" in data:
                    data["pose"] = [v if finite(v) else None for v in data["pose"]]
                    if None in data["pose"][:2]:
                        del data["pose"]
                samples.append(dict(ms=(stamp-start)/1e6, size=length, **{
                    k: v for k, v in data.items() if k == "pose" or finite(v)
                }))
    samples.sort(key=lambda row: row["ms"])
    custom = doc.get("custom_data")
    frame = frames.pop() if len(frames) == 1 else None
    if frames:
        # A single polyline would join measurements in unrelated frames.
        for point in samples:
            point.pop("pose", None)
    digest = None
    if stride == 1 and frame == "map" and isinstance(custom, dict) and custom.get("as2_map_frame") == frame:
        digest = map_id(custom.get("as2_map_sha256"))
    return dict(samples=samples, duration=(end-start)/1e6, total=total,
                mapId=digest, frameId=frame, topic=selected[0])


def compare_run(key):
    try:
        if key.startswith("sim-"):
            return simulation(find("simulations", key))
        return recording(find("recordings", key))
    except (sqlite3.Error, zlib.error) as exc:
        raise ValueError("记录损坏") from exc
