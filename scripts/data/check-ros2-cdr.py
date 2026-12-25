"""Offline native ROS 2 checks. Read local SQLite files without starting a DDS graph."""
import argparse
import json
from pathlib import Path
import struct
import sys
import unittest

import numpy as np
from nav_msgs.msg import Odometry
from rclpy.serialization import deserialize_message, serialize_message
from sensor_msgs.msg import Imu, PointCloud2, PointField
from as2_localization.messages import cloud_xyz, LioAdapter
from as2_localization.fixture import DEFAULT

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / "workstation"))
from data.library.bags import open_recording, messages
from data.quality.bag_quality import Timeline, CLOUD_TOPIC, IMU_TOPIC


def check(folder):
    timeline = Timeline()
    points = finite = 0
    paths = list(folder.glob("*.db3"))
    if len(paths) != 1:
        raise ValueError("choose a completed single-file SQLite rosbag")
    with open_recording(paths[0]) as db:
        rows = messages(db, (CLOUD_TOPIC, IMU_TOPIC))
        for topic, kind, fmt, at, raw in rows:
            cls = PointCloud2 if topic == CLOUD_TOPIC else Imu
            if fmt != "cdr" or kind != "sensor_msgs/msg/"+cls.__name__:
                raise ValueError("ROS type mismatch")
            msg = deserialize_message(raw, cls)
            timeline.add(topic, at, msg)
            if cls is PointCloud2:
                xyz = cloud_xyz(msg)
                points += len(xyz)
                finite += int(np.isfinite(xyz).all(axis=1).sum())
    report = timeline.report()
    if not points or not report["imu"]["count"]:
        raise ValueError("missing LiDAR pair")
    return dict(cloud=report["cloud"]["count"], imu=report["imu"]["count"],
                points=points, finite=finite, covered=report["covered"],
                continuous=report["continuous"], gap_ms=report["cloud"]["device"]["max_gap_ms"])


class NativeTests(unittest.TestCase):
    def setUp(self):
        msg = PointCloud2(width=1, height=2, point_step=12, row_step=16, is_bigendian=True)
        msg.fields = [PointField(name=name, offset=i*4, datatype=7, count=1)
                      for i, name in enumerate("xyz")]
        msg.data = struct.pack(">fff4xfff4x", 1, 0, 0, 2, 0, 0)
        msg.header.frame_id = "test_cloud"
        self.cloud = deserialize_message(serialize_message(msg), PointCloud2)
        self.pose = Odometry(child_frame_id="body")
        self.pose.header.frame_id = "camera_init"
        self.pose.pose.pose.orientation.w = 1.
        mount = np.eye(4)
        mount[2, 3] = .4
        self.adapter = LioAdapter(np.eye(4), mount, "test_cloud", DEFAULT, .1)

    def pair(self, ns):
        for m in (self.pose, self.cloud):
            m.header.stamp.sec = 1
            m.header.stamp.nanosec = ns
        return self.adapter.convert(self.pose, self.cloud)

    def test_ros_messages_and_velocity(self):
        tf, odom, scan = self.pair(0)
        self.assertIsNone(odom)
        self.assertEqual(tf.child_frame_id, "base_footprint")
        self.assertEqual(scan.header.frame_id, "virtual_scan")
        self.assertEqual(scan.ranges[180], 1.)
        self.pose.pose.pose.position.x = .1
        tf, odom, scan = self.pair(100_000_000)
        result = deserialize_message(serialize_message(odom), Odometry)
        self.assertAlmostEqual(result.twist.twist.linear.x, 1.)
        self.assertEqual(tf.header.stamp, scan.header.stamp)
        self.assertIsNone(self.pair(500_000_000)[1])
        with self.assertRaises(ValueError):
            self.pair(400_000_000)

    def test_mismatched_frame_stamp_and_fields(self):
        self.cloud.header.stamp.sec = 1
        with self.assertRaises(ValueError):
            self.adapter.convert(self.pose, self.cloud)
        self.pose.child_frame_id = "wrong"
        with self.assertRaises(ValueError):
            self.pair(0)
        self.cloud.fields[1].offset = 2
        with self.assertRaises(ValueError):
            cloud_xyz(self.cloud)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folders", nargs="*", type=Path)
    args = parser.parse_args()
    tests = unittest.defaultTestLoader.loadTestsFromTestCase(NativeTests)
    if not unittest.TextTestRunner().run(tests).wasSuccessful():
        raise SystemExit(1)
    for folder in args.folders:
        print(json.dumps(check(folder)))
