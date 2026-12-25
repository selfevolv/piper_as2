"""Passive navigation telemetry. No publishers or command clients."""
from datetime import datetime, timezone
import json
import math
import os
import secrets
import socket
import struct
import time
import weakref


# The Foxy publisher and the Lyrical bridge share the onboard monotonic clock.
# Use a separate, nonblocking Linux abstract socket so a slow observer cannot
# delay StopMove, consume a control reply or leave a socket file after restart.
MOVE = struct.Struct('!dddd')


def publication_observer():
    address = os.environ.get('AS2_NAV_DIAGNOSTICS')
    if not address:
        return None
    channel = None
    try:
        channel = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        channel.setblocking(False)
        channel.connect('\0' + address)
    except OSError:
        if channel is not None:
            channel.close()
        return None

    def record(values):
        try:
            channel.send(MOVE.pack(time.monotonic(), values['x'], values['y'], values['z']))
        except (OSError, KeyError, TypeError, struct.error):
            pass  # Telemetry is best effort, never retry a command.
    weakref.finalize(record, channel.close)
    return record


class MotionDiagnostics:
    def __init__(self):
        self.channel = None
        self.reset()

    def reset(self):
        self.running = False
        self.last = None
        self.reset_segment()

    def reset_segment(self):
        self.start = time.monotonic()
        self.samples = {}
        self.drive = None

    def close(self):
        if self.channel is not None:
            self.channel.close()
            self.channel = None
            os.environ.pop('AS2_NAV_DIAGNOSTICS', None)

    def attach(self, node):
        from geometry_msgs.msg import TwistStamped
        from rclpy.qos import qos_profile_sensor_data
        from std_msgs.msg import String
        for key, topic in [('nav', '/cmd_vel_nav'), ('smooth', '/cmd_vel')]:
            def receive(msg, stage=key):
                t = msg.twist
                self.velocity(stage, time.monotonic(), t.linear.x, t.linear.y, t.angular.z)
            node.create_subscription(TwistStamped, topic, receive, qos_profile_sensor_data)
        node.create_subscription(String, '/as2_nav/drive_state', self.authorization, 10)
        channel = None
        try:
            address = 'as2-nav-' + secrets.token_hex(16)
            channel = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            channel.bind('\0' + address)
            channel.setblocking(False)
            self.channel = channel
            os.environ['AS2_NAV_DIAGNOSTICS'] = address
        except OSError as exc:
            if channel is not None:
                channel.close()
            node.get_logger().warning(f'Move publication telemetry unavailable: {exc}')

    def velocity(self, stage, stamp, x, y, yaw):
        if stamp < self.start or not all(map(math.isfinite, (stamp, x, y, yaw))):
            return
        old = self.samples.get(stage, {})
        self.samples[stage] = dict(stamp=stamp, v=[x, y, yaw], count=old.get('count', 0)+1,
                                   nonzero=old.get('nonzero', 0)+int(any((x, y, yaw))))

    def authorization(self, msg):
        try:
            body = json.loads(msg.data)
        except ValueError:
            return
        if isinstance(body, dict) and isinstance(body.get('enabled'), bool):
            self.drive = dict(stamp=time.monotonic(), enabled=body['enabled'],
                              processId=body.get('processId'), stopResponse=body.get('stopResponse'),
                              stopToken=body.get('stopToken'),
                              owner=body.get('taskid'), error=str(body.get('error') or '')[:160])

    def snapshot(self, phase, task, map_id, stop_token=None):
        # Sending the next station within one patrol also enters starting.
        active = phase in ('starting', 'running')
        if active and not self.running:
            self.reset_segment()
            self.running = True
        if self.channel is not None:
            for _ in range(64):
                try:
                    packet = self.channel.recv(MOVE.size + 1)
                except OSError:
                    break
                if len(packet) == MOVE.size:
                    self.velocity('published', *MOVE.unpack(packet))
        now = time.monotonic()

        def sample(value):
            if not value:
                return None
            result = value.copy()
            result['age'] = round(max(0., now-result.pop('stamp')), 3)
            return result

        motion = {k: sample(self.samples.get(k)) for k in ('nav', 'smooth', 'published')}
        drive = sample(self.drive)
        if drive:
            owner = drive.pop('owner')
            token = drive.pop('stopToken', None)
            drive['stopMatched'] = bool(stop_token and token == stop_token)
            if not drive['stopMatched']:
                drive['stopResponse'] = None
            drive['matched'] = bool(task and drive['enabled'] and task == owner)
        motion['drive'] = drive
        if self.running and not active:
            self.running = False
            self.last = dict(motion, phase=phase, mapId=map_id,
                             completedAt=datetime.now(timezone.utc).isoformat(timespec='seconds'))
        return dict(motion=motion, lastMotion=self.last)


# Keep unknown separate from clear. Quantize inflation only in the display copy.
_PALETTE = bytes([0] + [1]*49 + [2]*50 + [3] + [4]*155)


def encode_grid(grid):
    import base64
    import zlib
    w, h = grid.info.width, grid.info.height
    if not (0 < w <= 512 and 0 < h <= 512 and len(grid.data) == w*h):
        return None
    packed = zlib.compress(bytes(grid.data).translate(_PALETTE))
    return base64.b64encode(packed).decode('ascii')


def planar_pose(pose):
    p, q = pose.position, pose.orientation
    return p.x, p.y, math.atan2(2*(q.w*q.z+q.x*q.y), 1-2*(q.y*q.y+q.z*q.z))


def project_xy(transform, x, y):
    tx, ty, angle = transform
    c, s = math.cos(angle), math.sin(angle)
    return [round(tx+c*x-s*y, 4), round(ty+s*x+c*y, 4)]


def xyz_packet(points):
    """First XYZ and successive deltas, little-endian signed centimetres."""
    import numpy as np
    xyz = np.rint(points * 100)
    if not ((xyz >= -32768) & (xyz <= 32767)).all():
        raise ValueError("invalid display coordinates")
    xyz = xyz.astype('<i2')
    xyz[1:] -= xyz[:-1]
    return xyz.tobytes()


def display_cloud(points):
    """Retain one finite measured XYZ return per 5 cm voxel, without a point quota."""
    import numpy as np
    xyz = points[np.isfinite(points).all(axis=1)]
    if not len(xyz):
        return None
    bins = np.floor(xyz*20).astype(np.int64)
    if np.any(np.abs(bins) > 6553):
        raise ValueError("cloud outside display range")
    key = (bins[:, 0]*16384 + bins[:, 1])*16384 + bins[:, 2]
    _, indices = np.unique(key, return_index=True)
    return xyz_packet(xyz[indices])


def cloud_layer(msg, now):
    from sensor_msgs_py.point_cloud2 import read_points_numpy
    stamp = msg.header.stamp
    age = (now - stamp.sec*10**9 - stamp.nanosec)/1e9
    if msg.header.frame_id == 'base_footprint' and 0 <= age < 2:
        packet = display_cloud(read_points_numpy(msg, field_names=['x', 'y', 'z']))
        if packet:
            # Little-endian uint16 age in ms, then signed XYZ deltas in cm.
            return round(age*1000).to_bytes(2, 'little') + packet


def scan_layers(view, grids, attempts, now, goal, transform, read_xyz, cylinders=None):
    """Project odom samples using the same current base_footprint for every stage."""
    import numpy as np
    tx, ty, tz, yaw = transform
    c, s = math.cos(yaw), math.sin(yaw)
    rotation = np.array([[c, s, 0], [-s, c, 0], [0, 0, 1]])

    def packet(points):
        import base64
        return base64.b64encode(xyz_packet(points @ rotation + [tx, ty, tz])).decode('ascii')

    def age(msg, start=None):
        stamp = msg.header.stamp
        if msg.header.frame_id != 'odom' or (start and (stamp.sec, stamp.nanosec) < start):
            return None
        dt = (now - stamp.sec*10**9 - stamp.nanosec)/1e9
        return round(dt, 3) if 0 <= dt < 2 else None

    if cylinders is not None and (dt := age(cylinders)) is not None:
        channels = {ch.name: ch.values for ch in cylinders.channels}
        if (len(cylinders.points) == 2 and
                all(len(channels.get(k, ())) == 2 for k in ('hit', 'radius', 'up', 'down'))):
            xyz = np.array([(p.x, p.y, p.z) for p in cylinders.points])
            probes = xyz @ rotation + [tx, ty, tz]
            radius, up, down = (float(channels[k][0]) for k in ('radius', 'up', 'down'))
            if (np.isfinite(probes).all() and 0 < radius < 10 and 0 <= up < 10 and 0 <= down < 10
                    and all(v in (-1, 0, 1) for v in channels['hit'])):
                view['cylinders'] = dict(age=dt, probes=probes.round(5).tolist(),
                                         hits=list(map(int, channels['hit'])), radius=radius, up=up, down=down)
    for name, grid in grids.items():
        dt = age(grid)
        if dt is not None and grid.width:
            view[name] = dict(age=dt, data=packet(read_xyz(grid)))
    if not goal:
        return
    trials = []
    for msg in attempts:
        dt = age(msg, goal)
        if dt is None or len(msg.channels) != 1 or msg.channels[0].name != 'stage':
            continue
        stages = np.asarray(msg.channels[0].values)
        if len(stages) != len(msg.points) or not len(stages):
            continue
        xyz = np.array([(p.x, p.y, p.z) for p in msg.points])
        stages_out = {str(i): packet(xyz[stages == i]) for i in range(12) if (stages == i).any()}
        trials.append(dict(age=dt, stages=stages_out))
    if trials:
        view['attempts'] = trials


def display_fan(markers, transform):
    """Encode Nav2 LINE_STRIPs with native cost/collision colors, millimetre XY."""
    import base64
    tx, ty, angle = transform
    c, s = math.cos(angle), math.sin(angle)
    data = bytearray()
    first = markers[0].header
    for m in markers:
        if (m.ns != 'Candidate Trajectories' or m.type != 4 or m.action != 0 or
                m.header != first or not 2 <= len(m.points) <= 24):
            continue
        rgb = [round(255*v) for v in (m.color.r, m.color.g, m.color.b)]
        data.extend((*rgb, len(m.points)))
        for p in m.points:
            data.extend(struct.pack('<hh', round(1000*(tx+c*p.x-s*p.y)),
                                    round(1000*(ty+s*p.x+c*p.y))))
    return base64.b64encode(data).decode('ascii') if data else None


class LocalView:
    """Read-only display of the costmap and MPPI output in the current map frame."""

    def __init__(self, node, buffer, on_cloud):
        from nav_msgs.msg import OccupancyGrid, Trajectory
        from rclpy.qos import qos_profile_sensor_data
        self.node, self.buffer = node, buffer
        from visualization_msgs.msg import MarkerArray
        from pathlib import Path
        self.scan = Path(__file__).with_name('libas2_scan.so').is_file()
        from sensor_msgs.msg import PointCloud2
        self.candidates = None
        self.grid = self.trajectory = None
        node.create_subscription(PointCloud2, '/as2_nav/display_cloud',
                                 on_cloud, qos_profile_sensor_data)
        node.create_subscription(MarkerArray, '/controller_server/candidate_trajectories',
                                 lambda m: setattr(self, 'candidates', m), qos_profile_sensor_data)
        node.create_subscription(OccupancyGrid, '/local_costmap/costmap',
                                 lambda m: setattr(self, 'grid', m), qos_profile_sensor_data)
        if self.scan:
            from collections import deque
            from sensor_msgs.msg import PointCloud
            from nav_msgs.msg import Path as Route
            self.voxels = {}
            self.attempts = deque(maxlen=6)
            self.cylinders = None
            node.create_subscription(PointCloud, '/as2_scan/cylinders',
                                     lambda m: setattr(self, 'cylinders', m), qos_profile_sensor_data)
            node.create_subscription(PointCloud, '/as2_scan/attempts', self.attempts.append,
                                     qos_profile_sensor_data)
            for key, topic in [('occupied', 'occupancy'), ('inflated', 'occupancy_inflate')]:
                node.create_subscription(PointCloud2, '/as2_scan/grid_map/'+topic,
                                         lambda m, name=key: self.voxels.__setitem__(name, m),
                                         qos_profile_sensor_data)
            node.create_subscription(Route, '/as2_scan/spline',
                                     lambda m: setattr(self, 'trajectory', m), qos_profile_sensor_data)
        else:
            node.create_subscription(Trajectory, '/controller_server/optimal_trajectory',
                                     lambda m: setattr(self, 'trajectory', m), qos_profile_sensor_data)

    def reset(self):
        self.grid = self.trajectory = self.candidates = None
        if self.scan:
            self.cylinders = None
            self.voxels.clear()
            self.attempts.clear()

    def project(self, frame):
        from rclpy.time import Time
        if frame == 'map':
            return (0., 0., 0.)
        # Both odom layers use the latest localization correction, like the live robot marker.
        stamped = self.buffer.lookup_transform('map', frame, Time())
        t = stamped.transform
        q = t.rotation
        return (t.translation.x, t.translation.y,
                math.atan2(2*(q.w*q.z+q.x*q.y), 1-2*(q.y*q.y+q.z*q.z)))

    def snapshot(self, goal):
        scan = getattr(self, "scan", False)
        view = {"planner": "SCAN"} if scan else {}
        now = self.node.get_clock().now().nanoseconds
        odom_z = None
        if scan and hasattr(self, 'voxels'):
            try:
                from rclpy.time import Time
                from sensor_msgs_py.point_cloud2 import read_points_numpy
                tf = self.buffer.lookup_transform('base_footprint', 'odom', Time()).transform
                t, q = tf.translation, tf.rotation
                odom_z = t.z
                yaw = math.atan2(2*(q.w*q.z+q.x*q.y), 1-2*(q.y*q.y+q.z*q.z))
                view['odomToBase'] = [t.x, t.y, t.z, yaw]
                scan_layers(view, self.voxels, self.attempts, now, goal, (t.x, t.y, t.z, yaw),
                            lambda msg: read_points_numpy(msg, field_names=['x','y','z']), self.cylinders)
            except Exception as exc:
                self.node.get_logger().warning(f'SCAN display: {exc}', throttle_duration_sec=10.)
        for name, msg in [('grid', self.grid), ('trajectory', self.trajectory)]:
            if msg is None:
                continue
            try:
                stamp = msg.header.stamp
                age = (now - stamp.sec*10**9 - stamp.nanosec)/1e9
                if not 0 <= age < 2 or not msg.header.frame_id:
                    continue
                if name == 'trajectory' and (not goal or (stamp.sec, stamp.nanosec) < goal):
                    continue
                tf = self.project(msg.header.frame_id)
                if name == 'grid':
                    info = msg.info
                    x, y, yaw = planar_pose(info.origin)
                    cells = encode_grid(msg)
                    if not cells:
                        continue
                    layer = dict(origin=project_xy(tf, x, y), yaw=yaw+tf[2], res=info.resolution,
                                 w=info.width, h=info.height, cells=cells)
                else:
                    if scan:
                        if len(msg.poses) < 2:
                            continue
                        step = math.ceil((len(msg.poses)-1)/127)
                        points = list(msg.poses[:-1:step]) + [msg.poses[-1]]
                    else:
                        if not 2 <= len(msg.points) <= 128:
                            continue
                        points = msg.points
                    layer = dict(points=[project_xy(tf, p.pose.position.x, p.pose.position.y)
                                         for p in points])
                    if scan and odom_z is not None and msg.header.frame_id == 'odom':
                        layer['heights'] = [round(p.pose.position.z + odom_z, 4) for p in points]
                layer['age'] = round(age, 3)
                json.dumps(layer, allow_nan=False)
                view[name] = layer
            except Exception as exc:
                # A missing TF or malformed display packet must never block task feedback.
                self.node.get_logger().warning(f'Local display {name}: {exc}', throttle_duration_sec=10.)
        fan = getattr(self, 'candidates', None)
        if goal and fan is not None and fan.markers:
            try:
                from rclpy.time import Time
                header = fan.markers[0].header
                stamp = header.stamp
                age = (now - stamp.sec*10**9 - stamp.nanosec)/1e9
                if 0 <= age < 2 and (stamp.sec, stamp.nanosec) >= goal:
                    tf = self.buffer.lookup_transform('base_footprint', header.frame_id,
                                                      Time.from_msg(stamp)).transform
                    q = tf.rotation
                    yaw = math.atan2(2*(q.w*q.z+q.x*q.y), 1-2*(q.y*q.y+q.z*q.z))
                    packet = display_fan(fan.markers, (tf.translation.x, tf.translation.y, yaw))
                    if packet:
                        view['fan'] = dict(age=round(age, 3), data=packet)
            except Exception as exc:
                self.node.get_logger().warning(f'Local display fan: {exc}', throttle_duration_sec=10.)
        return view
