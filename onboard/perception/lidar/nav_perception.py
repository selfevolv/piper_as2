"""Measured AS2 terrain and independent manual scan projection."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import json
import math
import os
from pathlib import Path
import subprocess
from threading import Thread
import numpy as np


ECHO_RADIUS_M = .165
ECHO_CENTER = 86
ECHO_SHAPE = (2 * ECHO_CENTER + 1,) * 3


def echo_cells(near):
    """Both calibration and runtime use the same 2 mm JT128 body grid."""
    return tuple((np.rint(near * 500).astype(int) + ECHO_CENTER).T)


def load_echo_mask(directory):
    path = Path(directory) / 'fixed_echoes.npz'
    if not path.exists():
        return None
    with np.load(path, allow_pickle=False) as data:
        mask = data['mask']
    if mask.dtype != np.bool_ or mask.shape != ECHO_SHAPE:
        raise ValueError('Invalid JT128 fixed echo calibration')
    return mask


def filter_echoes(points, mask):
    """Mask only calibrated 2 mm cells in FAST-LIO body coordinates, before TF."""
    if mask is None:
        return points
    near = np.flatnonzero(np.einsum('ij,ij->i', points, points) < ECHO_RADIUS_M**2)
    keep = np.ones(len(points), dtype=bool)
    keep[near] = ~mask[echo_cells(points[near])]
    return points[keep]


class Terrain:
    def __init__(self, binary):
        self.child = subprocess.Popen([binary], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.frames = 0

    def compute(self, cloud, pose, bins=180):
        from recorded_obstacles import endpoints
        relative = cloud @ pose[:3, :3].T
        p = np.asarray(pose[:3, 3], dtype='<f8')
        frame = len(cloud).to_bytes(4, 'little') + p.tobytes() + (relative+p).astype('<f4').tobytes()
        self.child.stdin.write(frame)
        self.child.stdin.flush()
        height = np.frombuffer(self.child.stdout.read(4*len(cloud)), '<f4')
        if len(height) != len(cloud):
            raise RuntimeError('CMU stream ended before the measured scan')
        self.frames += 1
        yaw = np.arctan2(pose[1, 0], pose[0, 0])
        return endpoints(relative, height, yaw, bins, .08, 10., 6., (-.03, .065), (.065, .62))

    def close(self):
        self.child.terminate()
        self.child.wait()
        self.child.stdin.close()
        self.child.stdout.close()


def navigation_scan(points, transform):
    return scan_and_cloud(points, transform)[0]


def scan_and_cloud(points, transform):
    if __package__:
        from shared.scan_projection import project_with_cloud
    else:
        from scan_projection import project_with_cloud
    return project_with_cloud(points, transform, height=(.065, .62), distance=(.08, 15.),
                              self_box=(-.04, -.04, .04, .04), bins=180)


class FactoryReader:
    def __init__(self, directory):
        self.latest = deque(maxlen=5)
        self.child = subprocess.Popen(['/bin/bash', str(directory/'navigation_frontend.sh'), 'deskew'],
                                      stdout=subprocess.PIPE)
        self.thread = Thread(target=self.read, daemon=True)
        self.thread.start()

    def read(self):
        from nav_deskew import HEADER
        stream = self.child.stdout
        while True:
            data = stream.read(HEADER.size)
            if len(data) != HEADER.size:
                return
            received, factory, count = HEADER.unpack(data)
            raw = stream.read(count*12)
            if len(raw) != count*12:
                return
            self.latest.append((received, factory, np.frombuffer(raw, '<f4').reshape(-1, 3)))

    def close(self):
        if self.child.poll() is None:
            self.child.terminate()
        self.child.wait()
        self.thread.join()
        self.child.stdout.close()


def serve():
    import rclpy
    from rclpy.time import Time
    from rclpy.clock import ClockType
    from rclpy.executors import ExternalShutdownException
    from rclpy.qos import qos_profile_sensor_data
    from message_filters import Subscriber, TimeSynchronizer
    from nav_msgs.msg import Odometry
    from sensor_msgs.msg import PointCloud2, LaserScan, TimeReference
    from sensor_msgs_py.point_cloud2 import read_points_numpy, create_cloud_xyz32
    from std_msgs.msg import Header, String, UInt8MultiArray
    import struct
    from array import array
    from geometry_msgs.msg import TransformStamped
    from tf2_ros import Buffer, TransformListener, TransformBroadcaster
    from nav_sensors import rigid, yaw
    from nav_deskew import factory_mode
    factory = factory_mode()
    directory = Path(__file__).resolve().parent
    echo_mask = load_echo_mask(directory)
    joint_filter = None
    joint_status = {}
    mount_file = directory / 'base_link_from_jt128.json'
    if mount_file.exists():
        from nav_self_filter import JointFilter
        joint_filter = JointFilter(directory, rigid(json.loads(mount_file.read_bytes())), factory=factory)
    native = factory and (directory/'libas2_layer.so').is_file()
    if native:
        from nav_terrain import Maps, level_rotation, project
        from nav_self_filter import interpolate
        from nav_map_stream import ROUNDING_NS
        from nav_msgs.msg import OccupancyGrid
        if joint_filter is None or not hasattr(joint_filter.model, 'grids'):
            raise RuntimeError('AS2 terrain requires calibrated link meshes')
        mount = rigid(json.loads(os.environ['AS2_NAV_BASE_FROM_BODY']))
        terrain = Maps(directory)
        attitudes = deque(maxlen=5)
    else:
        terrain = Terrain(os.environ['AS2_NAV_CMU'])
    map_stats = {}
    map_error = ''
    rclpy.init()
    node = rclpy.create_node('as2_nav_terrain' if native else 'as2_nav_cmu')
    buffer = Buffer()
    class ScanListener(TransformListener):
        def callback(self, data):
            super().callback(data)
            # Retry in the executor, outside TF ingestion. The existing
            # exact-time and joint checks still decide when a scan is ready.
            if scans and any(t.child_frame_id in ('base_footprint', 'body') for t in data.transforms):
                scan_ready.trigger()

    tf = TransformBroadcaster(node)
    if native:
        display_pub = node.create_publisher(PointCloud2, '/as2_nav/display_cloud', qos_profile_sensor_data)
        scene_pub = node.create_publisher(UInt8MultiArray, '/as2_nav/collision_scene', 1)
        grid_pub = node.create_publisher(OccupancyGrid, '/as2_nav/terrain', 1)
        blockers_pub = node.create_publisher(OccupancyGrid, '/as2_nav/blockers', 1)
    else:
        hits = node.create_publisher(PointCloud2, '/measured_hits', 5)
        floor = node.create_publisher(PointCloud2, '/measured_ground', 5)
    scan_depth = 5
    scan = node.create_publisher(LaserScan, '/scan', scan_depth)
    status = node.create_publisher(String, '/as2_nav/perception', 5)
    pool = ThreadPoolExecutor(1)
    pending = None
    scans = deque(maxlen=scan_depth)
    error = ''

    parent = 'lidar_odom' if factory else 'camera_init'
    odom_topic = '/as2_nav/deskew_pose' if factory else '/Odometry'
    cloud_topic = '/as2_nav/deskew_body' if factory else '/cloud_registered_body'

    def nanoseconds(stamp):
        return stamp.sec*10**9 + stamp.nanosec

    def pair(odom, cloud, reference=None):
        nonlocal pending, error
        if pending is not None:
            return
        if (odom.header.frame_id.lstrip('/'), odom.child_frame_id.lstrip('/'), cloud.header.frame_id.lstrip('/')) != (parent, 'body', 'body'):
            error = 'Unexpected measured navigation frames'
            return
        p, q = odom.pose.pose.position, odom.pose.pose.orientation
        pose = rigid([p.x, p.y, p.z, q.x, q.y, q.z, q.w])
        points = read_points_numpy(cloud, field_names=('x', 'y', 'z'), skip_nans=False)
        if not len(points) or not np.isfinite(points).all():
            error = 'Invalid measured deskewed cloud'
            return
        stamp = cloud.header.stamp
        source_ns = nanoseconds(reference.time_ref if factory else stamp)
        if native:
            scans.append((stamp, points, source_ns))
            scan_ready.trigger()
            return

        # Only the legacy terrain worker needs this pose. Native scans
        # use the timestamped body transform in process_scans.
        try:
            level = buffer.lookup_transform('lidar_odom', parent, Time()).transform
            t, r = level.translation, level.rotation
            pose = rigid([t.x, t.y, t.z, r.x, r.y, r.z, r.w]) @ pose
        except Exception as exc:
            error = 'Waiting for measured gravity reference: ' + str(exc)
            return

        def compute():
            return stamp, pose, points, terrain.compute(points, pose), source_ns

        pending = pool.submit(compute)

    source = os.environ.get('AS2_OBSTACLE_SOURCE', 'utlidar')
    reader = None
    factory_stamp = None
    waiting = deque(maxlen=scan_depth)
    if source == 'utlidar' and not factory:
        from nav_deskew import body_points
        mount = rigid(json.loads(os.environ['AS2_NAV_BASE_FROM_BODY']))
        reader = FactoryReader(directory)
    elif source == 'fastlio' or factory:
        subscriptions = [Subscriber(node, Odometry, odom_topic, qos_profile=qos_profile_sensor_data),
                         Subscriber(node, PointCloud2, cloud_topic, qos_profile=qos_profile_sensor_data)]
        if factory:
            subscriptions.append(Subscriber(node, TimeReference, '/as2_nav/deskew_time',
                                            qos_profile=qos_profile_sensor_data))
        synchronizer = TimeSynchronizer(subscriptions, 20)
        synchronizer.registerCallback(pair)
        if native:
            def attitude(msg, reference):
                if (msg.header.frame_id, msg.child_frame_id) != ('lidar_odom', 'body'):
                    return
                t = msg.header.stamp
                p, q = msg.pose.pose.position, msg.pose.pose.orientation
                raw = rigid([p.x, p.y, p.z, q.x, q.y, q.z, q.w])
                raw[:3, :3] = raw[:3, :3] @ mount[:3, :3].T
                attitudes.append((nanoseconds(reference.time_ref), nanoseconds(t), raw))

            # Terrain does not depend on receiving the large PointCloud2 payload.
            attitude_sync = TimeSynchronizer([subscriptions[0], subscriptions[2]], 20)
            attitude_sync.registerCallback(attitude)
    else:
        raise ValueError('Unknown AS2_OBSTACLE_SOURCE')

    def lookup(target, when):
        tf_msg = buffer.lookup_transform(target, 'body', when).transform
        p, q = tf_msg.translation, tf_msg.rotation
        return rigid([p.x, p.y, p.z, q.x, q.y, q.z, q.w])

    def receive_factory():
        nonlocal pending, error, factory_stamp
        if not reader.thread.is_alive():
            error = 'Factory deskew reader exited'
            return
        while reader.latest:
            waiting.append(reader.latest.popleft())
        if pending is not None or not waiting:
            return
        # A newer scan may already have TF after a startup delay. Never replay
        # an old backlog as fresh collision observations.
        for received, factory, level in reversed(waiting):
            when = Time(nanoseconds=received, clock_type=ClockType.ROS_TIME)
            if (buffer.can_transform('base_footprint', 'body', when)
                    and buffer.can_transform('lidar_odom', 'body', when)):
                break
        else:
            if len(waiting) == waiting.maxlen:
                error = 'Waiting for navigation TF at factory scan receipt'
            return
        while waiting.popleft()[0] != received:
            pass
        try:
            footprint = lookup('base_footprint', when)
            pose = lookup('lidar_odom', when)
        except Exception as exc:
            error = 'Waiting for navigation TF: ' + str(exc)
            return
        points = body_points(level, footprint, mount)
        if not len(points) or not np.isfinite(points).all():
            error = 'Invalid factory deskewed cloud'
            return
        factory_stamp = factory
        stamp = when.to_msg()
        scans.append((stamp, points, received))
        pending = pool.submit(lambda: (stamp, pose, points, terrain.compute(points, pose), received))

    map_work = None

    def publish_map():
        nonlocal map_error, map_stats, map_work
        if not terrain.thread.is_alive():
            raise RuntimeError('Unitree map reader exited')
        if map_work is not None:
            future, ns, span, resolution, local_ns = map_work
            if not future.done():
                return
            grid, blockers, map_stats, volume = future.result()
            map_work = None
            msg = OccupancyGrid()
            msg.header = Header(stamp=Time(nanoseconds=local_ns).to_msg(), frame_id='base_footprint')
            msg.info.resolution = resolution
            msg.info.height = msg.info.width = 128
            msg.info.origin.position.x = msg.info.origin.position.y = -3.2  # Exact validated JT128 origin
            msg.info.origin.orientation.w = 1.
            msg.data = array('b', grid.tobytes())
            grid_pub.publish(msg)
            scene = UInt8MultiArray()
            scene.data = array('B', struct.pack('<4sq', b'AS31', local_ns) +
                               grid.tobytes() + volume)
            scene_pub.publish(scene)
            msg.data = array('b', blockers.tobytes())
            blockers_pub.publish(msg)
            terrain.frames += 1
            map_stats.update(sourceStamp=ns, jointSpanMs=span)
            map_error = ''
        # Under load, match the newest common source stamp. Never drain a
        # queue of old terrain into the controller as if it were current.
        while terrain.latest and attitudes:
            while len(terrain.latest) > 1 and terrain.latest[1][0] <= attitudes[-1][0] + ROUNDING_NS:
                terrain.latest.popleft()
            ns, surface, layers, resolution = terrain.latest[0]
            stamp, local_ns, raw = attitudes[0]
            delta = ns - stamp
            if abs(delta) > ROUNDING_NS:
                (terrain.latest if delta < 0 else attitudes).popleft()
                map_error = 'Waiting for simultaneous Unitree maps and attitude'
                continue
            q, span = interpolate(joint_filter.samples, ns)
            if q is None:
                map_error = 'Waiting for joints bracketing Unitree maps'
                if not joint_filter.samples or joint_filter.samples[-1][0] < ns:
                    return
                terrain.latest.popleft()
                continue
            terrain.latest.popleft()
            attitudes.popleft()
            # Same ray origin as odom -> lidar_odom -> body at the cloud stamp.
            current_mount = mount.copy()
            current_mount[2, 3] += raw[2, 3]
            future = pool.submit(project, surface, layers, level_rotation(raw),
                                 current_mount, joint_filter.model, q, resolution=resolution, split_layers=True, with_volume=True)
            map_work = future, ns, span, resolution, local_ns
            return

    def update():
        nonlocal pending, error
        if joint_filter is not None:
            joint_filter.drain()
        if native:
            publish_map()
        if pending is not None and pending.done():
            future, pending = pending, None
            try:
                stamp, pose, points, pair, source_ns = future.result()
                t = TransformStamped()
                t.header.stamp = stamp
                t.header.frame_id, t.child_frame_id = 'lidar_odom', 'virtual_scan'
                t.transform.translation.x, t.transform.translation.y, t.transform.translation.z = map(float, pose[:3, 3])
                a = yaw(pose)
                t.transform.rotation.z, t.transform.rotation.w = math.sin(a/2), math.cos(a/2)
                tf.sendTransform(t)
                for pub, xy in zip((hits, floor), pair):
                    xyz = np.zeros((len(xy), 3), dtype=np.float32)
                    xyz[:, :2] = xy
                    pub.publish(create_cloud_xyz32(Header(stamp=stamp, frame_id='virtual_scan'), xyz))
                if reader is None:
                    scans.append((stamp, points, source_ns))
            except Exception as exc:
                error = str(exc)
        if reader is not None:
            receive_factory()
        process_scans()
        status.publish(String(data=json.dumps(dict(processId=os.getpid(), frames=terrain.frames, error=map_error or error, joints=joint_status,
                                                  terrain=map_stats, scanStamp=planner.published_stamp if planner else None,
                                                  source=source, odometry='robot_pose' if factory else 'fastlio',
                                                  factoryStamp=factory_stamp))))

    def process_scans():
        nonlocal error, joint_status, factory_stamp
        submitted = False
        # The EKF can publish TF after the corresponding cloud. Never project
        # using a different timestamp or block the executor that receives TF.
        while scans:
            stamp, points, source_ns = scans[0]
            if not buffer.can_transform('base_footprint', 'body', Time.from_msg(stamp)):
                if not buffer.can_transform('base_footprint', 'body', Time.from_msg(scans[-1][0])):
                    if len(scans) == scans.maxlen:
                        error = 'Waiting for base_footprint to body TF at scan time'
                    break
                scans.popleft()
                continue
            scans.popleft()
            try:
                calibrated = lookup('base_footprint', Time.from_msg(stamp))
                filtered = filter_echoes(points, echo_mask)
                scan_ns = stamp.sec*10**9 + stamp.nanosec
                if factory:
                    factory_stamp = source_ns
                if joint_filter is not None:
                    filtered, joint_status = joint_filter.filter(filtered, source_ns)
                    joint_status['stamp'] = scan_ns
                values, xyz = scan_and_cloud(filtered, calibrated)
                msg = LaserScan()
                msg.header = Header(stamp=stamp, frame_id='base_footprint')
                for name, value in values.items():
                    setattr(msg, name, value.tolist() if isinstance(value, np.ndarray) else float(value))
                scan.publish(msg)
                error = ''
                if native and joint_status.get('active') and (planner or display_pub.get_subscription_count()):
                    try:
                        if planner:
                            planner.latest = stamp, xyz
                            submitted = True
                        if display_pub.get_subscription_count():
                            display_pub.publish(create_cloud_xyz32(msg.header, xyz.astype(np.float32)))
                    except Exception as exc:
                        node.get_logger().warning(f'Display cloud: {exc}', throttle_duration_sec=10.)
            except Exception as exc:
                error = str(exc)
        if submitted:
            planner.pump()

    def on_scan_ready():
        # Run outside the synchronizer lock. If joints are still arriving,
        # leave this batch for the regular update instead of filtering early.
        if scans:
            joint_filter.drain()
            if joint_filter.samples and joint_filter.samples[-1][0] >= scans[-1][2]:
                process_scans()

    planner = None
    if native:
        scan_ready = node.create_guard_condition(on_scan_ready)
    _listener = (ScanListener if native else TransformListener)(buffer, node)
    if native and (directory/'libas2_scan.so').is_file():
        from nav_scan_transport import Scan
        planner = Scan(node, buffer)
        node.create_timer(.02, planner.pump)
    _timer = node.create_timer(.02, update)
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        if planner:
            planner.close()
        if reader is not None:
            reader.close()
        if joint_filter is not None:
            joint_filter.close()
        terrain.close()
        pool.shutdown(wait=True, cancel_futures=True)
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    serve()
