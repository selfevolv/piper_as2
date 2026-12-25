"""One isolated FAST-LIO run, fed from the recorder's committed sensor messages."""
from collections import deque
from contextlib import closing, contextmanager
import json
import os
import subprocess
from pathlib import Path
import sqlite3
import select
import sys
import time

import numpy as np

import profile_as2
import preview
from preview import Snapshot, batches
import lio_session


class BodyScans:
    """Keep deskewed scans on disk until the camera calibration is final."""
    def __init__(self, stream):
        self.stream = stream
        self.stamps = []

    def collect(self, stamp, value):
        self.stamps.append(stamp)
        np.save(self.stream, value, allow_pickle=False)

    def transfer(self, poses, survey):
        if not poses or self.stamps != [row[0] for row in poses]:
            raise ValueError('Incomplete live FAST-LIO cloud/pose pairs')
        self.stream.seek(0)
        for row in poses:
            survey.collect(row[0], 0, row)
            survey.collect(row[0], 1, np.load(self.stream, allow_pickle=False))


class LiveInput:
    def __init__(self, folder):
        self.folder = folder
        self.latest = None
        self.streams = {topic: [] for topic in profile_as2.TOPICS}
        self.pending = deque()
        self.sent = []
        self.last = None

    def push(self, row, pubs):
        _, topic, _, raw = row
        cloud, imu = profile_as2.TOPICS
        if topic not in self.streams:
            raise ValueError('Unexpected live topic')
        lio_session.validate(self.streams, *row)
        if topic == cloud:
            # Keep only the newest raw cloud in RAM if the IMU falls behind.
            self.pending.append(self.streams[cloud][-1])
            self.latest = raw
        else:
            pubs[imu].publish(raw)
        # Wait for IMU data beyond the end of each scan.
        times = self.streams[imu]
        while self.pending and times and self.pending[0][3] < times[-1][0]:
            row = self.pending.popleft()
            if lio_session.imu_covers(row, times):
                start, _, idx, _ = row
                scan = self.latest
                if self.pending:
                    path, = self.folder.glob('*.db3')
                    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True)) as db:
                        scan, = db.execute('SELECT data FROM messages WHERE id=?', (idx,)).fetchone()
                pubs[cloud].publish(scan)
                self.last = start
                self.sent.append(idx)

    def complete(self, counts):
        if any(len(rows) != counts[t] for t, rows in self.streams.items()):
            raise ValueError('Live sensor counts differ from closed bag')
        clouds = lio_session.covered(self.streams)
        if self.sent != [row[2] for row in clouds]:
            raise ValueError('Incomplete live FAST-LIO input')


class StreamPreview:
    """Only matched pose records travel through the pipe. Scans stay on disk."""
    streaming = True

    def __init__(self, path, scans):
        self.path = path
        self.scans = scans
        self.sent = 0
        self.proc = None

    def start(self):
        import yaml
        mapping = yaml.safe_load(Path(lio_session.PARAMS).read_text())['/**']['ros__parameters']['mapping']
        if mapping['extrinsic_est_en']:
            raise ValueError('Streaming requires fixed LiDAR extrinsics')
        fd = self.scans.stream.fileno()
        env = {k:v for k,v in os.environ.items() if k not in
               ('LD_LIBRARY_PATH','PYTHONPATH','PYTHONHOME','CONDA_PREFIX')}
        script = Path(preview.__file__)
        env['PYTHONPATH'] = os.pathsep.join([str(Path(os.environ['AS2_STATIC_SCRIPT']).parent),
                                            str(Path(profile_as2.__file__).parent)])
        self.proc = subprocess.Popen([os.environ['AS2_STATIC_PYTHON'], '-B', str(script),
            '--stream', str(self.path), str(fd), json.dumps(mapping['extrinsic_T'])],
            env=env, pass_fds=(fd,), stdin=subprocess.PIPE)
        os.set_blocking(self.proc.stdin.fileno(), False)

    def report_error(self, exc):
        print('Streaming preview:', exc, file=sys.stderr)
        self.path.with_suffix('.preview-error').write_text(str(exc)[:120])
        if self.proc is not None:
            self.proc.stdin.close()

    def update(self, poses):
        if self.proc is None or self.proc.stdin.closed:
            return
        try:
            while self.sent < min(len(poses), len(self.scans.stamps)):
                row = poses[self.sent]
                if row[0] != self.scans.stamps[self.sent]:
                    raise ValueError('FAST-LIO preview timestamp mismatch')
                self.scans.stream.flush()
                # One JSON pose is smaller than PIPE_BUF. EAGAIN leaves the
                # index unchanged and the next callback retries in order.
                os.write(self.proc.stdin.fileno(), (json.dumps(row)+'\n').encode())
                self.sent += 1
        except BlockingIOError:
            pass
        except (OSError, ValueError) as exc:
            self.report_error(exc)

    def close(self):
        if self.proc is not None:
            self.proc.stdin.close()
            self.proc.wait()
            self.proc = None


@contextmanager
def preview_for(folder, scans, clean):
    path = Path('logs') / (folder.name + '.oct')
    if not clean:
        yield Snapshot(path)
        return
    worker = StreamPreview(path, scans)
    try:
        try:
            worker.start()
        except Exception as exc:
            worker.report_error(exc)
        yield worker
    finally:
        worker.close()


def run(folder, scans, clean=True):
    source = LiveInput(folder)

    def feed(pubs, proc):
        closed = False
        batches_iter = batches(folder)
        while True:
            if proc.poll() is not None:
                raise RuntimeError('FAST-LIO exited during mapping')
            if not closed and select.select([sys.stdin], [], [], 0)[0]:
                # The parent signals only after the recorder and camera have closed.
                if sys.stdin.buffer.read(1) != b'1':
                    raise SystemExit('Capture interrupted')
                closed = True
            rows = next(batches_iter)
            for row in rows:
                source.push(row, pubs)
                lio_session.rclpy.spin_once(node, timeout_sec=0.)
            if not rows:
                if closed:
                    break
                lio_session.rclpy.spin_once(node, timeout_sec=.04)
        # Check counts after FAST-LIO has drained, outside the DDS callback loop.
        if source.last is None:
            raise ValueError('No IMU-covered live scans')
        # Do not save a prefix when the mapper is still catching up.
        until = time.monotonic() + 30
        while not scans.stamps or scans.stamps[-1] < source.last:
            if proc.poll() is not None or time.monotonic() > until:
                raise RuntimeError('FAST-LIO did not register the final scan')
            lio_session.rclpy.spin_once(node, timeout_sec=.05)
        return len(source.sent)

    with profile_as2.ros_node('as2_live_mapping') as node, preview_for(folder, scans, clean) as snapshot:
        result = lio_session.run_lio(node, feed, folder.name, scans, snapshot)
    _, expected = profile_as2.verify_bag(folder)
    source.complete(expected)
    return result
