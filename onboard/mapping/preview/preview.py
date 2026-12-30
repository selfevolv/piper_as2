"""Low-priority lio_session. Publish independent PCL octrees of the registered map."""
from collections import deque
from contextlib import closing
import ctypes
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

import numpy as np
from profile_as2 import TOPICS, isolate_replay, preview_count, ros_node, sample, stamp_ns


def batches(folder):
    index = cursor = 0
    while True:
        path = folder / f'{folder.name}_{index}.db3'
        if path.exists():
            try:
                with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=0)) as db:
                    rows = db.execute('SELECT m.id,t.name,t.type,m.data FROM messages m JOIN topics t '
                                      'ON m.topic_id=t.id WHERE m.id>? ORDER BY m.id LIMIT 32', (cursor,)).fetchall()
                if rows:
                    cursor = rows[-1][0]
                    yield rows
                    continue
                if (folder / f'{folder.name}_{index+1}.db3').exists():
                    index += 1
                    cursor = 0
                    continue
            except sqlite3.OperationalError as exc:
                if not any(x in str(exc) for x in ('locked','busy','no such table')):
                    raise
        yield []


@lru_cache(maxsize=1)
def compressor():
    fn = ctypes.CDLL(str(Path(__file__).with_name('libpreview.so'))).encode_preview
    fn.argtypes = (np.ctypeslib.ndpointer(dtype='<f4', ndim=2, flags='C_CONTIGUOUS'),
                   ctypes.c_int, ctypes.c_double, ctypes.c_void_p, ctypes.c_int)
    fn.restype = ctypes.c_int
    return fn


def compress(xyz, voxel):
    # Match octreeFrame's decoded allocation bounds, independent of wire size.
    if len(xyz) > 1024**2:
        return None
    # libpreview returns zero for a short destination. Grow the buffer, not
    # the voxel width. The same ABI is used by previously built encoders.
    capacity = 1140 + xyz.nbytes
    while True:
        out = ctypes.create_string_buffer(capacity)
        size = compressor()(xyz, len(xyz), voxel, out, capacity)
        if size:
            break
        capacity *= 2
    data = out[:size]
    if size < 0 or preview_count(data) != len(xyz):
        raise ValueError('invalid PCL preview')
    if int.from_bytes(data[100:108], 'little') > 1024**2:
        return None
    return data


class Snapshot:
    streaming = False

    def __init__(self, path):
        self.path = path
        self.next = 0
        self.pending = []
        self.xyz = np.empty((0,3), dtype='<f4')
        self.voxel = .06
        self.poses = deque(maxlen=2048)
        self.waiting = None

    def odometry(self, msg):
        if msg.header.frame_id != 'camera_init' or msg.child_frame_id != 'body':
            return
        stamp = msg.header.stamp
        t = stamp.sec * 10**9 + stamp.nanosec
        p = msg.pose.pose.position
        xyz = (p.x, p.y, p.z)
        if not np.isfinite(xyz).all() or (self.poses and t <= self.poses[-1][0]):
            return
        self.poses.append((t, xyz))
        if self.waiting and self.waiting[0] == t:
            self.publish(*self.waiting)

    def publish(self, stamp, data):
        self.waiting = None
        # At most one point per second across the 120 s capture, plus the
        # exact pose of the last registered scan. Never extrapolate a pose.
        trace = deque(maxlen=128)
        if stamp is not None:
            next_sample = 0
            for t, xyz in self.poses:
                if t == stamp:
                    trace.append(xyz)
                    break
                if t >= next_sample:
                    trace.append(xyz)
                    next_sample = t + 10**9
            else:
                trace.clear()
        # Preserve the native PCL byte stream. A reader racing either rename
        # can omit the track, but cannot attach it to a different snapshot.
        track = self.path.with_suffix('.track')
        if trace or track.exists():
            tmp = track.with_suffix('.track.tmp')
            tmp.write_bytes(hashlib.sha256(data).digest() + np.asarray(trace, dtype='<f4').tobytes())
            tmp.replace(track)
        temp = self.path.with_suffix('.oct.tmp')
        temp.write_bytes(data)
        temp.replace(self.path)

    def encode(self, merged):
        # The origin is fixed. Doubling cell width always merges whole cells,
        # including at negative coordinates. Never resample a subset of the map.
        extent = np.abs(merged).max()
        while extent >= 32768*self.voxel:
            self.voxel *= 2
        cells = np.floor(merged.astype(np.float64)/self.voxel).astype('<i2')
        while True:
            # Treat an XYZ index as one record instead of sorting three columns.
            cells = np.unique(cells.view('V6')).view('<i2').reshape(-1,3)
            centers = ((cells + .5)*self.voxel).astype('<f4')
            data = compress(centers, self.voxel)
            if data:
                break
            cells //= 2
            self.voxel *= 2
        self.xyz = centers
        return data

    def receive(self, msg):
        # The two DDS callbacks may arrive in either order. Wait for at most
        # one scan, then show the cloud even if odometry was dropped.
        if self.waiting:
            self.publish(*self.waiting)
        now = time.monotonic()
        if msg.is_bigendian or not msg.width or not msg.height:
            return
        fields = {f.name:f for f in msg.fields}
        axes = []
        for axis in 'xyz':
            f = fields[axis]
            if f.datatype != 7 or f.count != 1 or f.offset + 4 > msg.point_step:
                raise ValueError('unsupported registered cloud')
            axes.append(np.ndarray((msg.height,msg.width), '<f4', msg.data, f.offset,
                                   (msg.row_step,msg.point_step)).ravel())
        points = np.column_stack(axes)
        points = points[np.all(np.isfinite(points), axis=1)]
        if not len(points):
            return
        self.pending.append(points)
        if now < self.next and len(self.pending)<16:
            return
        merged = np.vstack([self.xyz, *self.pending])
        self.pending.clear()
        data = self.encode(merged)
        header = getattr(msg, 'header', None)
        stamp = None
        if header and header.frame_id == 'camera_init':
            stamp = header.stamp.sec * 10**9 + header.stamp.nanosec
        if stamp is not None and (not self.poses or self.poses[-1][0] < stamp):
            self.waiting = stamp, data
        else:
            self.publish(stamp, data)
        self.next = now + 1.5


def stream_preview(path, fd, translation):
    """Read committed body scans without changing the final mapper's file offset."""
    import select
    from scipy.spatial.transform import Rotation
    from static_cloud import StreamingMap

    os.nice(10)
    model = StreamingMap()
    snapshot = Snapshot(path)
    # Poll unbuffered pose lines so a final pending scan can be published
    # on the timer even if the LiDAR pauses before the next pose arrives.
    pipe = sys.stdin.buffer.raw
    with open('/proc/self/fd/' + str(fd), 'rb') as scans:
        while True:
            delay = max(0., snapshot.next - time.monotonic()) if model.pending else None
            if delay is None or (delay and select.select([pipe], [], [], delay)[0]):
                line = pipe.readline()
                if not line:
                    break
                stamp, x, y, z, *quat = json.loads(line)
                points = np.load(scans, allow_pickle=False)
                rotation = Rotation.from_quat(quat)
                origin = rotation.apply(translation) + [x, y, z]
                xyz = (rotation.apply(points) + [x, y, z]).astype('<f4')
                model.add(xyz, origin)
                snapshot.poses.append((stamp, (x, y, z)))
                continue
            static = model.snapshot()
            if len(static):
                # Independent replacement, never union with the last transmission.
                snapshot.publish(stamp, snapshot.encode(static))
            snapshot.next = time.monotonic() + 1.5


def run(folder):
    isolate_replay()
    os.nice(10)
    if sample(None)["avail"] < 2*1024**2:
        return
    from lio_session import BIN, PARAMS, PointCloud2, Imu, Odometry, rclpy
    from rclpy.qos import qos_profile_sensor_data
    with ros_node('as2_record_preview') as node:
        pubs = {TOPICS[0]:node.create_publisher(PointCloud2,'/lidar_points',5),
                TOPICS[1]:node.create_publisher(Imu,'/lidar_imu',256)}
        snapshot = Snapshot(Path('logs') / (folder.name+'.oct'))
        node.create_subscription(Odometry,'/Odometry',snapshot.odometry,qos_profile_sensor_data)
        node.create_subscription(PointCloud2,'/cloud_registered',snapshot.receive,qos_profile_sensor_data)
        proc = subprocess.Popen([BIN,'--ros-args','--params-file',PARAMS,
                                 '-p','publish.scan_publish_en:=true','-p','pcd_save.pcd_save_en:=false'],
                                env=dict(os.environ,AS2_REPLAY_ONLY='1'))
        try:
            origin = None
            parent = os.getppid()
            check_memory = 0
            for rows in batches(folder):
                if proc.poll() is not None or os.getppid() != parent or parent == 1:
                    break
                if time.monotonic() >= check_memory:
                    if sample(None)["avail"] < 2*1024**2:
                        break
                    check_memory = time.monotonic()+.5
                if not rows:
                    rclpy.spin_once(node,timeout_sec=.04)
                    continue
                if origin is None:
                    until = time.monotonic()+8
                    while not all(node.count_subscribers(t) for t in ('/lidar_points','/lidar_imu')):
                        if proc.poll() is not None or time.monotonic()>until:
                            raise RuntimeError('preview unavailable')
                        rclpy.spin_once(node,timeout_sec=.05)
                    origin = stamp_ns(rows[0][3])
                    start = time.monotonic()
                for _, topic, kind, raw in rows:
                    expected = 'sensor_msgs/msg/'+('Imu' if topic==TOPICS[1] else 'PointCloud2')
                    if raw[:2] != b'\x00\x01' or topic not in pubs or kind != expected:
                        raise ValueError('unexpected preview topic')
                    target = start + (stamp_ns(raw)-origin)*1e-9
                    if target-time.monotonic()>1:
                        raise ValueError('preview clock gap')
                    while target > time.monotonic():
                        rclpy.spin_once(node,timeout_sec=max(0.,target-time.monotonic()))
                    pubs[topic].publish(raw)
                rclpy.spin_once(node,timeout_sec=0.)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


if __name__ == '__main__':
    if sys.argv[1] == '--stream':
        stream_preview(Path(sys.argv[2]), int(sys.argv[3]), json.loads(sys.argv[4]))
    else:
        run(Path(sys.argv[1]))
