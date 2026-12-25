"""Native ROS 2 message conversion only. No ROS graph, devices or default calibration."""
import math
import numpy as np
from geometry_msgs.msg import TransformStamped
from nav_msgs.msg import Odometry
from sensor_msgs.msg import LaserScan, PointField
from sensor_msgs_py.point_cloud2 import dtype_from_fields

from .geometry import Odometry as Difference, transform, project, rigid


def cloud_xyz(msg):
    """Decode organized or padded PointCloud2 without treating padding as points."""
    if min(msg.height, msg.width) <= 0 or msg.row_step < msg.width * msg.point_step:
        raise ValueError("invalid point dimensions")
    if len(msg.data) != msg.row_step * msg.height:
        raise ValueError("invalid point storage")
    fields = [f for f in msg.fields if f.name in ("x", "y", "z")]
    if len(fields) != 3 or {f.name for f in fields} != set("xyz") or any(
            f.datatype != PointField.FLOAT32 or f.count != 1 for f in fields):
        raise ValueError("expected one float32 per axis")
    a, b, c = sorted(f.offset for f in fields)
    if min(b-a, c-b, msg.point_step-c) < 4:
        raise ValueError("invalid xyz offsets")
    dtype = dtype_from_fields(fields, point_step=msg.point_step)
    points = np.ndarray((msg.height, msg.width), dtype.newbyteorder(">" if msg.is_bigendian else "<"),
                        buffer=msg.data, strides=(msg.row_step, msg.point_step))
    return np.stack([points[name] for name in "xyz"], axis=-1).reshape((-1, 3))


def planar_messages(stamp, pose, speed):
    tf = TransformStamped()
    tf.header.stamp = stamp
    tf.header.frame_id, tf.child_frame_id = "odom", "base_footprint"
    yaw = math.atan2(pose[1, 0], pose[0, 0])
    p = tf.transform.translation
    p.x, p.y = float(pose[0, 3]), float(pose[1, 3])
    q = tf.transform.rotation
    q.z, q.w = math.sin(yaw/2), math.cos(yaw/2)
    if speed is None:
        return tf, None
    odom = Odometry(header=tf.header, child_frame_id=tf.child_frame_id)
    odom.pose.pose.position.x, odom.pose.pose.position.y = p.x, p.y
    odom.pose.pose.orientation = q
    v = odom.twist.twist
    v.linear.x, v.linear.y, v.angular.z = map(float, speed)
    return tf, odom


def laser_message(stamp, scan, period):
    laser = LaserScan()
    laser.header.frame_id = "virtual_scan"
    laser.header.stamp = stamp
    if not math.isfinite(period) or not 0 < period <= 1:
        raise ValueError("invalid scan period")
    laser.scan_time = float(period)
    for key, val in scan.items():
        setattr(laser, key, val.tolist() if key == "ranges" else float(val))
    return laser


class LioAdapter:
    """For co-timed LIO pose and motion-compensated cloud in the specified sensor frame."""
    def __init__(self, body_to_base, base_to_lidar, lidar_frame, options, period):
        self.diff = Difference(body_to_base)
        self.mount = rigid(base_to_lidar).copy()
        if not lidar_frame:
            raise ValueError("missing lidar frame")
        self.frame, self.options, self.period = lidar_frame, dict(options), period

    def convert(self, lio, cloud):
        if (lio.header.frame_id, lio.child_frame_id, cloud.header.frame_id) != (
                "camera_init", "body", self.frame):
            raise ValueError("frame mismatch")
        stamp = lio.header.stamp
        if stamp != cloud.header.stamp:
            raise ValueError("synchronize first, no implicit interpolation")
        p, q = lio.pose.pose.position, lio.pose.pose.orientation
        pose = transform([p.x, p.y, p.z], [q.x, q.y, q.z, q.w])
        xyz = cloud_xyz(cloud)
        flat, body, speed = self.diff.observe(stamp.sec*10**9+stamp.nanosec, pose)
        scan = project(xyz, body @ self.mount, **self.options)
        return (*planar_messages(stamp, flat, speed), laser_message(stamp, scan, self.period))
