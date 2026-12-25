"""ROS transport for SCAN on the private navigation domain. No drive publisher."""
import os
from pathlib import Path
import signal
import subprocess
import tempfile

import numpy as np
import yaml

from nav_scan import profile


def environment(root):
    # Use the bridge's private Lyrical domain without inheriting preload hooks.
    domain = int(os.environ['ROS_DOMAIN_ID'])
    if domain <= 0:
        raise ValueError('Private ROS domain required')
    prefix = Path(os.environ['AS2_NAV_PREFIX'])
    return dict(PATH=f'{prefix}/bin:/usr/bin:/bin', HOME=os.environ['HOME'], ROS_DOMAIN_ID=str(domain),
                AMENT_PREFIX_PATH=str(prefix), LD_LIBRARY_PATH=f'{root}:{prefix}/lib',
                RMW_IMPLEMENTATION='rmw_cyclonedds_cpp', OPENBLAS_NUM_THREADS='1',
                CYCLONEDDS_URI=os.environ['CYCLONEDDS_URI'])


def commands(root, config):
    """Use the same Lyrical binaries for standalone and supervised SCAN."""
    cfg = profile(root)
    yaml.safe_dump(cfg, config)
    config.flush()
    for topic in cfg:
        name = topic.split('/')[-1]
        args = [str(root/name), '--ros-args', '--params-file', config.name,
                '-r', '__ns:=/as2_scan']
        yield name, args, environment(root)


class Scan:
    def __init__(self, node, buffer):
        from rclpy.qos import qos_profile_sensor_data
        from nav_msgs.msg import Odometry
        from sensor_msgs.msg import PointCloud2
        self.buffer = buffer
        self.latest = self.published_stamp = None
        self.body = node.create_publisher(Odometry, '/as2_scan/body_pose', 1)
        self.sensor = node.create_publisher(Odometry, '/as2_scan/sensor_pose', 1)
        self.cloud = node.create_publisher(PointCloud2, '/as2_scan/cloud', 1)
        node.create_subscription(Odometry, '/odom', self.odom, qos_profile_sensor_data)
        self.children = {}
        self.config = None
        # With supervision the bridge owns the binaries. Keep the ROS adapter
        # subscribed across restarts; it never publishes a goal or velocity.
        if os.environ.get('AS2_SCAN_SUPERVISED') == '1':
            return
        root = Path(__file__).resolve().parent
        self.config = tempfile.NamedTemporaryFile(mode='w', suffix='.yaml')
        try:
            for name, args, env in commands(root, self.config):
                self.children[name] = subprocess.Popen(args, env=env, cwd=root)
        except Exception:
            self.close()
            raise

    def odom(self, msg):
        if (msg.header.frame_id, msg.child_frame_id) != ('odom', 'base_footprint'):
            return
        msg.child_frame_id = 'base_link'
        msg.pose.pose.position.z = .4
        v, q = msg.twist.twist.linear, msg.pose.pose.orientation
        c, s = 1-2*(q.y*q.y+q.z*q.z), 2*(q.w*q.z+q.x*q.y)
        v.x, v.y = c*v.x-s*v.y, s*v.x+c*v.y
        self.body.publish(msg)

    def pump(self):
        from nav_msgs.msg import Odometry
        from rclpy.time import Time
        from sensor_msgs_py.point_cloud2 import create_cloud_xyz32
        from nav_sensors import rigid
        for name, child in self.children.items():
            code = child.poll()
            if code is not None:
                raise RuntimeError(f'{name} pid={child.pid} exited ({code})')
        if self.latest is None:
            return
        stamp, xyz = self.latest
        when = Time.from_msg(stamp)
        if not all(self.buffer.can_transform('odom', f, when) for f in ('base_footprint', 'body')):
            return
        base = self.buffer.lookup_transform('odom', 'base_footprint', when).transform
        t, q = base.translation, base.rotation
        m = rigid([t.x,t.y,t.z,q.x,q.y,q.z,q.w])
        sensor = self.buffer.lookup_transform('odom', 'body', when).transform
        msg = Odometry()
        msg.header.stamp, msg.header.frame_id, msg.child_frame_id = stamp, 'odom', 'body'
        p = msg.pose.pose.position
        p.x, p.y, p.z = sensor.translation.x, sensor.translation.y, sensor.translation.z
        msg.pose.pose.orientation = sensor.rotation
        points = np.empty(xyz.shape, dtype=np.float32)
        np.add(xyz @ m[:3,:3].T, m[:3,3], out=points)
        self.sensor.publish(msg)
        self.cloud.publish(create_cloud_xyz32(msg.header, points))
        self.published_stamp = stamp.sec*10**9 + stamp.nanosec
        self.latest = None

    def close(self):
        for p in self.children.values():
            if p.poll() is None:
                p.send_signal(signal.SIGINT)
        for p in self.children.values():
            try:
                p.wait(timeout=3)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
        if self.config:
            self.config.close()
