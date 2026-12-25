"""ROS bridge and linked occupancy grid export for FAST-LIO2 missions."""
import base64
import json
import math
import numpy as np
import yaml
from rclpy.action import ActionClient
from rclpy.node import Node
from rclpy.qos import QoSProfile, DurabilityPolicy, qos_profile_sensor_data
from geometry_msgs.msg import TransformStamped
from nav_msgs.msg import Odometry, OccupancyGrid
from nav2_msgs.action import ComputePathToPose
from rosgraph_msgs.msg import Clock
from sensor_msgs.msg import LaserScan
from tf2_ros import TransformBroadcaster, StaticTransformBroadcaster

from .messages import planar_messages, laser_message
from shared.lio_map import FREE_THRESHOLD, PCD, TAG, revision


def compatible_map(work, version, expected=None):
    try:
        previous = json.loads((work / "survey.json").read_text())
        return (previous.get("algorithm") == "FAST-LIO2" and (work/PCD).is_file()
                and (work/"room.yaml").read_text().startswith(TAG)
                and previous["scene"] == version and previous["id"] == revision(work)
                and (expected is None or previous["id"] == expected))
    except (KeyError, TypeError, ValueError, OSError):
        return False


def publish_result(work, name, data):
    tmp = work / (name+".tmp")
    tmp.write_text(json.dumps(data, allow_nan=False))
    tmp.replace(work / name)


def save_map(work, msg, *, cloud_sha):
    info = msg.info
    raster = np.array(msg.data).reshape(info.height, info.width)[::-1]
    cells = np.where(raster >= 65, 0, np.where((raster >= 0) & (raster <= 25), 254, 205))
    if not (np.count_nonzero(cells == 0) > 10 and np.count_nonzero(cells == 254) > 100):
        raise ValueError("empty or insufficient occupancy grid")
    name = "room.pgm"
    header = f"P5\n{info.width} {info.height}\n255\n".encode()
    (work/name).write_bytes(header+cells.astype(np.uint8).tobytes())
    p = info.origin.position
    q = info.origin.orientation
    meta = dict(image=name, resolution=info.resolution, origin=[p.x, p.y, 2*math.atan2(q.z, q.w)],
                negate=0, occupied_thresh=.65, free_thresh=FREE_THRESHOLD, mode="trinary")
    header = TAG+cloud_sha+"\n"
    (work/"room.yaml").write_text(header+yaml.safe_dump(meta), encoding="utf8")
    publish_result(work, "grid.json", dict(id=revision(work), source="FAST-LIO2", simulation=True,
                   origin=meta["origin"], resolution=info.resolution, width=info.width, height=info.height,
                   pixels=base64.b64encode(cells.astype(np.uint8).tobytes()).decode("ascii")))
    return dict(width=info.width, height=info.height, occupied=int((cells==0).sum()))


class Trial(Node):
    def __init__(self, mode):
        super().__init__("offline_adapter")
        self.goal = None
        self.mode = mode
        self.mapping = mode == "mapping"
        self.clock_pub = self.create_publisher(Clock, "/clock", 10)
        self.scan_pub = self.create_publisher(LaserScan, "/scan", qos_profile_sensor_data)
        self.odom_pub = self.create_publisher(Odometry, "/odom", 10)
        self.tf = TransformBroadcaster(self)
        self.static = StaticTransformBroadcaster(self)
        projected = TransformStamped()
        projected.header.frame_id = "base_footprint"
        projected.child_frame_id = "virtual_scan"
        projected.transform.rotation.w = 1.
        self.static.sendTransform(projected)
        self.grid = self.pose = self.sent = self.result = None
        self.map_count = 0
        self.pose_count = 0
        if mode != "unmapped":
            qos = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
            self.create_subscription(OccupancyGrid, "/map", self.map_update, qos)
        if mode == "localization":
            self.planner = ActionClient(self, ComputePathToPose, "/compute_path_to_pose")

    def map_update(self, msg):
        self.grid = msg
        self.map_count += 1

    def publish(self, frame, stamp):
        pose, speed, scan = frame
        t, msg = planar_messages(stamp, pose, speed)
        self.tf.sendTransform(t)
        if msg is not None:
            self.odom_pub.publish(msg)
        # FAST-LIO already deskewed this scan at the pose timestamp.
        # Publish after TF and odometry without holding it for another tick.
        self.scan_pub.publish(laser_message(stamp, scan, .1))

    def path(self, stamp):
        if self.sent is None:
            req = ComputePathToPose.Goal()
            req.planner_id = "GridBased"
            req.goal.header.frame_id = "map"
            req.goal.header.stamp = stamp
            req.goal.pose.position.x, req.goal.pose.position.y, yaw = map(float, self.goal)
            req.goal.pose.orientation.w = math.cos(yaw/2)
            req.goal.pose.orientation.z = math.sin(yaw/2)
            self.sent = self.planner.send_goal_async(req)
        elif self.sent.done() and not self.result:
            handle = self.sent.result()
            if not handle.accepted:
                raise ValueError("规划请求被拒绝")
            self.result = handle.get_result_async()
        if self.result and self.result.done():
            response = self.result.result()
            path = response.result.path
            xy = [[p.pose.position.x, p.pose.position.y] for p in path.poses]
            if response.status != 4 or response.result.error_code or path.header.frame_id != "map" or not xy:
                raise ValueError("没有可通行路径，请另选目标")
            return path, xy
