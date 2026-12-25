"""Read-only patrol history. The ROS reader and mapping runtime use separate ABIs."""
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import threading
import time

HEADER = struct.Struct('<q3dI')


class HistoryReader:
    """The bridge reads disposable history snapshots without owning the writer."""

    def __init__(self, path):
        self.path = path
        self.session = path.parent.name
        self.sender = None
        self.closed = False

    def close(self):
        self.closed = True

    def describe(self, view):
        view['odomSession'] = self.session
        try:
            view['accumulation'] = f'{self.session}:{self.path.stat().st_mtime_ns}'
        except FileNotFoundError:
            pass

    def request(self, key, session, send, view_packets):
        if (session != self.session or not isinstance(key, str) or len(key) != 32
                or any(c not in '0123456789abcdef' for c in key)
                or (self.sender and self.sender.is_alive())):
            return

        def transmit():
            try:
                with self.path.open('rb') as stream:
                    stamp = os.fstat(stream.fileno()).st_mtime_ns
                    raw = stream.read()
                # Sample time uses the same ROS wall clock as the odometry bridge.
                payload = struct.pack('<d', (time.time_ns()-stamp)/1e9) + raw
                for packet in view_packets(key, payload):
                    if self.closed:
                        return
                    send(packet)
                    time.sleep(.002)
            except FileNotFoundError:
                pass

        self.sender = threading.Thread(target=transmit, daemon=True)
        self.sender.start()


class Accumulation:
    """One disposable history per odometry process, outside navigation health checks."""

    def __init__(self, directory, release, python, env):
        from lifecycle_process import Processes
        self.processes = Processes(directory, groups=True)
        self.folder = tempfile.TemporaryDirectory(prefix='as2-history-')
        self.path = Path(self.folder.name)/'snapshot'
        self.error = ''
        try:
            self.processes.start('nav_accumulated', python+[str(release/'nav_accumulated.py'), str(self.path)], env)
        except OSError as exc:
            self.error = str(exc)

    def close(self):
        self.processes.close()
        self.folder.cleanup()


def collect(path):
    import rclpy
    from message_filters import Subscriber, TimeSynchronizer
    from nav_msgs.msg import Odometry
    from rclpy.qos import qos_profile_sensor_data
    from sensor_msgs.msg import PointCloud2
    from sensor_msgs_py.point_cloud2 import read_points_numpy

    mapping = (Path(__file__).resolve().parent.parent/'mapping/current').resolve(strict=True)
    env = {k:v for k,v in os.environ.items() if k not in ('LD_LIBRARY_PATH','LD_PRELOAD','CONDA_PREFIX')}
    env.update(PYTHONPATH=str(mapping), OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1')
    rclpy.init()
    node = rclpy.create_node('as2_patrol_history', enable_rosout=False, start_parameter_services=False)
    with subprocess.Popen([mapping/'runtime/bin/python', '-Bu', __file__, path, '--map'],
                          env=env, stdin=subprocess.PIPE) as worker:
        def paired(cloud, pose):
            if cloud.header.frame_id != 'odom' or pose.header.frame_id != 'odom':
                raise ValueError('SCAN history requires odom points and ray origins')
            stamp = cloud.header.stamp
            p = pose.pose.pose.position
            xyz = read_points_numpy(cloud, field_names=['x','y','z']).reshape(-1,3)
            worker.stdin.write(HEADER.pack(stamp.sec*10**9+stamp.nanosec, p.x, p.y, p.z, len(xyz)))
            worker.stdin.write(xyz.astype('<f4', copy=False).tobytes())
            worker.stdin.flush()

        sources = [Subscriber(node, cls, '/as2_scan/'+topic, qos_profile=qos_profile_sensor_data)
                   for cls, topic in [(PointCloud2, 'cloud'), (Odometry, 'sensor_pose')]]
        sync = TimeSynchronizer(sources, qos_profile_sensor_data.depth)
        sync.registerCallback(paired)
        try:
            while rclpy.ok() and worker.poll() is None:
                rclpy.spin_once(node, timeout_sec=.5)
        finally:
            worker.stdin.close()
            node.destroy_node()
            rclpy.try_shutdown()


def integrate(stream, path, model):
    import numpy as np
    if __package__:
        from .nav_diagnostics import xyz_packet
    else:
        from nav_diagnostics import xyz_packet
    pending = path.with_suffix('.tmp')
    next_display = 0
    while header := stream.read(HEADER.size):
        stamp, x, y, z, count = HEADER.unpack(header)
        points = np.frombuffer(stream.read(count*12), '<f4').reshape(count, 3)
        model.add(points, (x,y,z))
        if time.monotonic() < next_display or not model.pending:
            continue
        centers = model.snapshot()
        if len(centers):
            # Half-cell aligned reference preserves all 5 cm centers at cm precision.
            origin = np.floor((centers.min(0)+centers.max(0))*10)*.05+.025
            pending.write_bytes(struct.pack('<3d', *origin)+xyz_packet(centers-origin))
            os.utime(pending, ns=(stamp, stamp))
            pending.replace(path)
        else:
            path.unlink(missing_ok=True)
        # Let integrations catch up between expensive full-history classifications.
        next_display = time.monotonic()+.5


if __name__ == '__main__':
    try:
        if sys.argv[2:] == ['--map']:
            from static_cloud import StreamingMap
            integrate(sys.stdin.buffer, Path(sys.argv[1]), StreamingMap())
        else:
            os.nice(10)
            collect(sys.argv[1])
    except KeyboardInterrupt:
        pass
