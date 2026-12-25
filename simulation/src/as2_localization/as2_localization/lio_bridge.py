"""FAST-LIO2 ROS interface. Only timed scans and IMU samples enter the estimator."""
import base64
import json
import os
from math import atan2, cos, sin
from pathlib import Path
import time

import numpy as np
import rclpy
from rclpy.time import Time
from rclpy.qos import QoSProfile, DurabilityPolicy
from geometry_msgs.msg import TransformStamped
from nav_msgs.msg import OccupancyGrid, Odometry
from sensor_msgs.msg import PointCloud2, Imu, PointField

from shared.as2 import HEIGHT
from .lidar3d import gravity_frame
from .geometry import Odometry as Difference, planar, project, transform
from shared.lio_map import Survey, load_cloud, RESOLUTION, revision, scan_time_ns
from shared.lio_registration import Locator, distinct
from .messages import cloud_xyz
from .tracking import experimental
from .localization_config import fastlio_settings, filter_mode

ROOT = Path(__file__).resolve().parents[4]
BINARY = ROOT/".cache/ros-lab/lyrical/fastlio/fastlio_mapping"


def configure_lio(programs, config):
    if not BINARY.is_file():
        raise RuntimeError("Build the pinned ROS node with simulation/build/build-fastlio.sh first")
    config["laser_mapping"] = fastlio_settings()
    programs.insert(0, (str(BINARY.parent), BINARY.name))


def stamp(seconds):
    return Time(nanoseconds=round(seconds*1e9)).to_msg()


def xya(flat):
    return (float(flat[0, 3]), float(flat[1, 3]), atan2(flat[1, 0], flat[0, 0]))


class FastLio:
    def __init__(self, node):
        self.node = node
        self.diff = Difference(np.eye(4))
        self.mount = node.plant.lidar3d.mount
        self.leveling = np.eye(4)
        self.acceleration = np.zeros(3)
        self.pairs = {}
        self.last = 0
        self.samples = 0
        self.marks = ()
        self.iteration = 0
        self.odom = (0., 0., 0.)
        self.hint = self.continuity = self.source = None
        self.correction = self.recovery = None
        self.retrying = False
        self.matched = 0
        self.matches = 0
        self.global_fit = self.alternate_tf = None
        self.memory = self.filter = None
        if not node.mapping and (mode := filter_mode()) != "off":
            from .local_filter import LocalFilter
            self.filter = LocalFilter(node, mode)
            if self.filter.vel is not None:
                sensor = node.plant.lidar3d
                sensor.body_velocity = np.zeros((sensor.steps, 2))
        memory_root = os.getenv("AS2_MEMORY_DIR") if experimental() else None
        if memory_root and not node.mapping:
            from shared.memory import Memory
            self.memory = Memory(Path(memory_root)/revision(node.work), replay_transform=planar)
        self.sam = experimental() and node.mapping and os.getenv("AS2_NAV_BENCH") == "1" and os.getenv("AS2_SAM_SURVEY") == "1"
        self.rtab = (node.mapping and not self.sam and not getattr(node, "teach", None)
                     and (os.getenv("AS2_UNITREE_WEB") == "1" or
                          (experimental() and os.getenv("AS2_RTAB_SURVEY") == "1")))
        if self.sam:
            from .sam_survey import SamSurvey
            self.map = SamSurvey(self.mount)
        elif self.rtab:
            from shared.rtab_survey import RtabSurvey
            self.map = RtabSurvey(self.mount, node.work if getattr(node, "extending", False) else None)
        else:
            self.map = Survey() if node.mapping else None
        self.locator = None
        if not node.mapping:
            points = load_cloud(node.work)
            meta = json.loads((node.work/"survey.json").read_text())
            # Legacy planar maps store Z relative to the old sensor origin.
            self.map_height = meta.get("lidarHeight", HEIGHT/2)
            # Older teaching exports bundled route.json without a height tag.
            self.relative_height = meta.get("heightFrame") == "lio_origin" or (
                "heightFrame" not in meta and not meta.get("backend") and (node.work/"route.json").is_file())
            if len(points) != meta["points"]:
                raise ValueError("Cloud point count mismatch")
            self.locator = Locator(points, min_z=HEIGHT/2 - .16 - self.map_height)
        if node.mapping:
            self.grid_pub = node.create_publisher(OccupancyGrid, "/map",
                QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL))
        self.cloud_pub = node.create_publisher(PointCloud2, "/lidar_points", 5)
        self.imu_pub = node.create_publisher(Imu, "/lidar_imu", 256)
        node.create_subscription(Odometry, "/Odometry", lambda m: self.collect(0, m), 20)
        node.create_subscription(PointCloud2, "/cloud_registered_body", lambda m: self.collect(1, m), 20)

    def collect(self, slot, msg):
        key = Time.from_msg(msg.header.stamp).nanoseconds
        if key > self.last:
            self.pairs.setdefault(key, [None, None])[slot] = (msg, time.monotonic())
        if len(self.pairs) > 8:
            self.pairs.pop(min(self.pairs))

    def send(self, sensor):
        if not self.cloud_pub.get_subscription_count() or not self.imu_pub.get_subscription_count():
            return False
        for i, (t, wx, wy, wz, ax, ay, az) in enumerate(sensor.imu):
            if i == 0 and self.samples:
                continue
            imu = Imu()
            imu.header.stamp, imu.header.frame_id = stamp(1.+t), "hesai_lidar"
            imu.orientation_covariance[0] = -1.
            imu.angular_velocity.x, imu.angular_velocity.y, imu.angular_velocity.z = map(float, (wx, wy, wz))
            imu.linear_acceleration.x, imu.linear_acceleration.y, imu.linear_acceleration.z = map(float, (ax, ay, az))
            self.imu_pub.publish(imu)
            if i % 4 == 3:
                time.sleep(.0003)
        scan = sensor.scan.copy()
        scan["timestamp"] += 1.
        msg = PointCloud2()
        msg.header.frame_id = "hesai_lidar"
        msg.header.stamp = stamp(float(scan["timestamp"][0]))
        msg.width, msg.height = len(scan), 1
        msg.point_step, msg.row_step = scan.itemsize, scan.nbytes
        types = dict(ring=PointField.UINT16, timestamp=PointField.FLOAT64)
        msg.fields = [PointField(name=name, offset=scan.dtype.fields[name][1],
                                 datatype=types.get(name, PointField.FLOAT32), count=1)
                      for name in scan.dtype.names]
        msg.data = scan.tobytes()
        msg.is_dense = True
        self.cloud_pub.publish(msg)
        self.samples += 1
        return True

    def tick(self, sensor, now, bins):
        begin = time.monotonic()
        if not self.send(sensor):
            if self.last:
                raise RuntimeError("FAST-LIO subscriptions lost")
            return
        if not self.last and sensor.offset is not None:
            # FAST-LIO estimates gravity in the startup IMU frame. The free
            # chassis is stationary here but not necessarily horizontal.
            self.acceleration += sensor.imu[:-1, 4:].mean(axis=0)
            self.leveling = gravity_frame(self.acceleration)
        sent = time.monotonic()
        # Bound the wait; do not silently substitute simulated plant odometry.
        deadline = time.monotonic() + (.45 if self.last else .05)
        cutoff = Time.from_msg(now).nanoseconds-100_000_000
        while True:
            fresh = [k for k, pair in self.pairs.items() if k > cutoff and all(pair)]
            if fresh:
                break
            if time.monotonic() >= deadline:
                if self.last or self.samples > 20:
                    raise RuntimeError(f"FAST-LIO missing pair after {self.samples} scans at {cutoff}, "
                                       f"last={self.last}, pending={[(k,list(map(bool,v))) for k,v in self.pairs.items()]}")
                return
            rclpy.spin_once(self.node, timeout_sec=.003)
        received = time.monotonic()
        self.last = max(fresh)
        (odom, odom_at), (cloud, cloud_at) = self.pairs[self.last]
        self.pair_ms = tuple(round((t-sent)*1000, 4) for t in (odom_at, cloud_at))
        self.pairs.clear()
        self.raw_ns = self.last
        self.last = scan_time_ns(self.raw_ns, sensor.scan["timestamp"][-1])
        if (odom.header.frame_id, odom.child_frame_id, cloud.header.frame_id) != ("camera_init", "body", "body"):
            raise ValueError("Unexpected FAST-LIO frames")
        p, q = odom.pose.pose.position, odom.pose.pose.orientation
        pose = transform([p.x, p.y, p.z], [q.x, q.y, q.z, q.w])
        if self.filter:
            # Registration observes the measured sensor pose. Only the Nav2
            # footprint consumes the EKF result, as in nav_localization.report.
            measured, tilt, flat, speed = self.filter.update(
                self.last, pose, self.leveling, odom.pose.covariance, sensor)
        else:
            flat, tilt, speed = self.diff.observe(self.last, self.leveling @ pose)
            measured = flat
        self.odom = xya(flat)
        xyz = cloud_xyz(cloud)
        if not len(xyz) or not np.isfinite(xyz).all():
            raise ValueError("Invalid deskewed cloud")
        level = xyz @ tilt[:3, :3].T
        self.twist = speed
        self.sensor_pose = measured @ tilt
        self.body_cloud = xyz
        sensor_z = 0.
        if getattr(self.node, "teach", None):
            self.node.teach.observe(self.last, self.sensor_pose)
            sensor_z = self.sensor_pose[2, 3]
            # Keep full height in the registered cloud. The two-dimensional
            # projection is only for the existing Nav2 fallback.
            level[:, 2] += sensor_z
        converted = time.monotonic()
        self.iteration += 1
        if self.map is not None:
            if (self.map.add(self.raw_ns, self.odom, level) if (self.rtab or self.sam) else
                    self.map.add(self.odom, level.astype(np.float32), self.mount, sensor_z=sensor_z)):
                self.publish_grid(now)
            self.correction = (0., 0., 0.)
        else:
            level[:, 2] += self.mount - self.map_height
            if self.relative_height:
                level[:, 2] += self.sensor_pose[2, 3]
            self.register(level, measured)
            if self.filter and self.filter.last is None:
                # Registration can succeed before the first filtered TF is available.
                return None
            if self.memory and self.matched == self.iteration and self.correction is not None:
                self.memory.offer(self.raw_ns, self.odom, xya(planar(*self.correction) @ flat), level)
        if os.getenv("AS2_UNITREE_WEB") == "1" and self.correction is not None and self.iteration % 3 == 0:
            # Display only. Render the deskewed cloud in the same frame as the path.
            world = planar(*self.correction) @ measured
            preview = level[::4] @ world[:3, :3].T + world[:3, 3]
            preview[:, 2] += self.mount if self.node.mapping else self.map_height
            # Preserve sub-cell positions and multiplicity for display centroids.
            self.node.dirty["previewXYZ"] = dict(seq=self.iteration,
                data=base64.b64encode(preview.astype("<f4").tobytes()).decode())
        registered = time.monotonic()
        tilt[2, 3] = self.mount
        scan = project(xyz, tilt, height=(.065, .62), distance=(.08, 15.),
                       self_box=(-.04, -.04, .04, .04), bins=bins)
        self.marks = (begin, sent, received, converted, registered, time.monotonic())
        return flat, speed, scan

    def register(self, xyz, flat):
        # Normally match every fifth scan. After a rejection use each new
        # observation until recovery, without extending the loss deadline.
        interval_start = self.iteration - self.iteration % 5
        if self.correction is not None and self.matched >= interval_start:
            return
        if self.correction is None and (self.iteration-1) % 15:
            return
        prior = xya(planar(*self.correction) @ flat) if self.correction is not None else self.hint
        if self.continuity is not None:
            prior = self.continuity
        predicted = None
        if prior is None and self.recovery is not None:
            predicted = xya(planar(*self.recovery) @ flat)
        match = self.locator.locate(xyz, prior, dense=prior is None, recovery=predicted)
        self.retrying = match is None
        if prior is None:
            self.global_fit = None if match is None else dict(
                best=max(self.locator.score, self.locator.alternative or 0.),
                alternative=self.locator.alternative)
            self.alternate_tf = None
            if self.global_fit and self.locator.alternative_pose is not None:
                self.alternate_tf = xya(planar(*self.locator.alternative_pose) @ np.linalg.inv(flat))
                self.global_fit["id"] = self.iteration
            if self.global_fit and predicted is not None:
                self.global_fit["recovered"] = self.locator.score
        if not self.matches and match is not None:
            self.source = "continuity" if self.continuity is not None else "manual" if self.hint is not None else "global"
            self.continuity = None
        if match is None:
            if self.correction is not None and self.iteration-self.matched > 20:
                self.node.pose = None
                self.recovery, self.correction = self.correction, None
            return
        self.recovery = None
        self.correction = xya(planar(*match) @ np.linalg.inv(flat))
        self.hint = None
        self.matches += 1
        self.matched = self.iteration
        self.node.pose = match
        self.node.pose_count += 1

    def registration(self):
        result = dict(score=self.locator.score, search=self.global_fit)
        if self.global_fit and self.alternate_tf is not None:
            alternate = xya(planar(*self.alternate_tf) @ planar(*self.odom))
            if distinct(self.node.position(), alternate):
                result["alternatePose"] = alternate
            else:
                # Tracking has converged onto the other basin. The old
                # search scores remain historical, not two live poses.
                self.alternate_tf = None
        return result

    def initialize(self, child):
        if self.filter:
            self.filter.start()
        # No Nav2 lifecycle transitions until map -> odom has a defensible owner.
        deadline = time.monotonic()+15.
        while self.correction is None or (self.filter and self.filter.last is None):
            if child.poll() is not None:
                raise RuntimeError("FAST-LIO exited during registration")
            if time.monotonic() > deadline or self.iteration > 31:
                raise RuntimeError("No point cloud registration result")
            self.node.advance((0., 0., 0.))
            rclpy.spin_once(self.node, timeout_sec=.015)

    def publish_tf(self, now):
        t = TransformStamped()
        t.header.stamp = now
        t.header.frame_id, t.child_frame_id = "map", "odom"
        x, y, a = self.correction
        t.transform.translation.x, t.transform.translation.y = x, y
        t.transform.rotation.z, t.transform.rotation.w = sin(.5*a), cos(.5*a)
        self.node.tf.sendTransform(t)
        self.node.tf_pose = self.correction

    def publish_grid(self, now):
        msg = OccupancyGrid()
        msg.header.frame_id, msg.header.stamp = "map", now
        msg.info.resolution = RESOLUTION
        pixels = self.map.pixels()
        msg.info.height, msg.info.width = pixels.shape
        p = msg.info.origin.position
        p.x, p.y = map(float, self.map.origin*RESOLUTION)
        msg.info.origin.orientation.w = 1.
        msg.data.frombytes(pixels.tobytes())
        self.grid_pub.publish(msg)
        return msg
