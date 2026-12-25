"""AS2 mapping via the existing uSLAM string bridge. No motion or arbitrary file RPC."""
import base64
import fcntl
import hashlib
import json
import os
from collections import Counter
from contextlib import closing, suppress, contextmanager
from pathlib import Path
import re
import secrets
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import time
import tempfile

import profile_as2
import visual_survey

MAPS = Path('maps')
LATEST = MAPS / 'as2-latest.json'
BLOCK = 6144
WINDOW = 6
LIMIT = 120


def save(path, obj):
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(obj))
    tmp.replace(path)


def point_map(result):
    path = Path(result['output']) / 'fastlio.pcd'
    digest = hashlib.sha256()
    points = 0
    with path.open('rb') as stream:
        for line in stream:
            digest.update(line)
            if line.startswith(b'POINTS '):
                points = int(line.split()[1])
            if line.startswith(b'DATA '):
                break
        if points <= 0 or stream.tell() == path.stat().st_size:
            raise ValueError('empty FAST-LIO map')
        for chunk in iter(lambda: stream.read(1024*1024), b''):
            digest.update(chunk)
    sha = digest.hexdigest()
    poses = path.with_name('poses.json')
    data = json.loads(poses.read_bytes())
    if len(data['poses']) != result['odom'] or not data['poses']:
        raise ValueError('incomplete FAST-LIO trajectory')
    save(poses, dict(data, pcd_sha256=sha))
    trajectory = dict(size=poses.stat().st_size, points=result['odom'], block=BLOCK,
                      sha=hashlib.sha256(poses.read_bytes()).hexdigest())
    return dict(output=result['output'], native=True, points=points, scans=result['scans'],
                odom=result['odom'], size=path.stat().st_size, sha=sha, block=BLOCK,
                trajectory=trajectory)


@contextmanager
def live_mapper(folder, state, clean):
    # The child owns the loopback ROS domain. Keep the recorder on the robot domain.
    try:
        proc = subprocess.Popen([sys.executable, '-Bu', __file__, 'live', folder.name, str(int(clean))],
                                stdin=subprocess.PIPE)
    except OSError as exc:
        yield None
        raise RuntimeError(f'无法启动实时建图：{exc}') from exc
    try:
        yield proc
        if proc.poll() is None:
            save(state, dict(phase='processing', algorithm='FAST-LIO2'))
            with suppress(BrokenPipeError):
                proc.stdin.write(b'1')
                proc.stdin.close()
            if proc.wait() == 0:
                return
        error = state.with_suffix('.live-error')
        detail = json.loads(error.read_text())['error'] if error.exists() else '请检查任务日志'
        raise RuntimeError('实时建图失败：' + detail)
    finally:
        with suppress(BrokenPipeError):
            proc.stdin.close()
        if proc.poll() is None:
            proc.wait()
        for ext in ('.live-error', '.preview-error', '.oct', '.oct.tmp', '.track', '.track.tmp'):
            with suppress(FileNotFoundError):
                state.with_suffix(ext).unlink()


def record(folder, state, duration=0, build=True, clean=True, session=None, mapper=None):
    counts = Counter()
    cursor = 0
    started = time.monotonic()
    stop = state.with_suffix('.stop')
    child = subprocess.Popen(profile_as2.record_command(folder), stdin=subprocess.DEVNULL)
    try:
        while True:
            if session and session.camera.done():
                session.camera.result()
            if child.poll() is not None:
                raise RuntimeError(f'rosbag2 exited early ({child.returncode})')
            if shutil.disk_usage(folder.parent).free < 3 * 1024**3:
                raise RuntimeError('low disk space')
            seconds = int(time.monotonic() - started)
            if seconds >= (duration or LIMIT) or stop.exists():
                break
            # Count only newly committed rows. Never subscribe to the sensors twice.
            file = next(folder.glob('*.db3'), None)
            if file:
                try:
                    with closing(sqlite3.connect(file.resolve().as_uri()+'?mode=ro', uri=True, timeout=0)) as db:
                        rows = db.execute('SELECT m.id,t.name FROM messages m JOIN topics t ON t.id=m.topic_id '
                                          'WHERE m.id>? ORDER BY m.id', (cursor,)).fetchall()
                    for cursor, topic in rows:
                        counts[topic] += 1
                except sqlite3.OperationalError as exc:
                    # Retry transient startup/lock errors from the same ID next tick.
                    if not any(reason in str(exc) for reason in ('locked', 'no such table', 'busy')):
                        raise
            cloud, imu = profile_as2.TOPICS
            status = dict(phase='recording', duration=duration, build=build, cleanPreview=build and clean, seconds=seconds,
                          frames=counts[cloud], imu=counts[imu])
            if build and (mapper is None or mapper.poll() is not None):
                status['error'] = '实时建图失败，原始数据仍在录制'
            if session and session.clock:
                status["cameraClock"] = session.clock
            save(state, status)
            time.sleep(1)
    finally:
        if child.poll() is None:
            child.send_signal(signal.SIGINT)
            try:
                child.wait(timeout=15)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
                raise RuntimeError('rosbag2 did not finish closing the bag')
    if child.returncode not in (0, 2, 130, -signal.SIGINT):
        raise RuntimeError(f'rosbag2 failed ({child.returncode})')
    return seconds


def worker(job, duration=0, build=True, clean=True):
    folder = Path('recordings') / job
    state = Path('logs') / (job + '.json')
    try:
        with open('logs/acquire.lock', 'a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            pipeline = live_mapper(folder, state, clean) if build else profile_as2.preview_worker(folder)
            with pipeline as mapper, visual_survey.recording(folder) as session:
                elapsed = record(folder, state, duration, build, clean=clean, session=session, mapper=mapper)
                if session and session.clock:
                    save(state, dict(phase="processing", cameraClock=session.clock, seconds=elapsed))
            if not build:
                _, counts = profile_as2.verify_bag(folder)
                cloud, imu = profile_as2.TOPICS
                save(state, dict(phase='recorded', job=job, duration=duration, build=False, seconds=elapsed,
                                 frames=counts[cloud], imu=counts[imu]))
                return
    except Exception as e:
        save(state, dict(phase='failed', error=str(e)[:120]))
        raise


def process(job, clean):
    try:
        profile_as2.isolate_replay()
        import live_mapping
        folder = Path('recordings') / job
        with tempfile.TemporaryFile(dir=MAPS) as stream:
            scans = live_mapping.BodyScans(stream)
            registered = live_mapping.run(folder, scans, clean)
            finish_job(job, registered, scans)
    except Exception as e:
        save(Path('logs') / (job + '.live-error'), dict(error=str(e)[:120]))
        raise


def finish_job(job, registered, scans):
    import lio_session
    from registered_survey import RegisteredSurvey
    camera = Path('recordings') / (job + '.camera.sqlite')
    source = visual_survey.Camera(camera) if camera.exists() else None
    survey = RegisteredSurvey(source)
    timing = dict(cameraClock=source.clock) if source and source.clock else {}
    def progress(cleanup=None):
        save(Path('logs')/(job+'.json'), dict(phase='processing',
             algorithm=survey.graph.algorithm, cleanup=cleanup, **timing))
    try:
        progress()
        scans.transfer(registered[1], survey)
        result = lio_session.finish(*registered, job, survey, progress)
    finally:
        survey.graph.close()
    meta = dict(point_map(result), job=job, algorithm=result['algorithm'], cleanup=result['cleanup'], **timing)
    save(LATEST, meta)
    save(Path('logs') / (job + '.json'), dict(phase='ready', **meta))


class Adapter:
    def __init__(self, send):
        self.send = send
        self.proc = None
        self.marker = LATEST.with_name('as2-job.json')
        self.job = json.loads(self.marker.read_text())['job'] if self.marker.exists() else None
        if self.job and not re.fullmatch('record-[a-f0-9]{12}', self.job):
            raise ValueError('invalid task marker')
        self.nonce = secrets.token_hex(8)
        self.latest = json.loads(LATEST.read_text()) if LATEST.exists() else None
        self.block = None
        self.snapshots = {}
        self.preview_stamp = None
        self.sending = None
        self.end = 0
        self.last = None

    def state(self):
        if not self.job:
            return dict(phase='ready', **self.latest) if self.latest else dict(phase='idle')
        path = Path('logs') / (self.job + '.json')
        status = json.loads(path.read_text()) if path.exists() else dict(phase='starting')
        if self.proc and self.proc.poll() is None:
            return dict(status, job=self.job)
        if status['phase'] == 'recorded':
            return status
        if status['phase'] == 'ready':
            self.latest = json.loads(LATEST.read_text())
            if self.latest.get('job') == self.job:
                self.job = None
                return status
        if status['phase'] != 'failed':
            status = dict(phase='failed', error='机载任务中断，原始数据保留，请检查机载日志')
            save(path, status)
        return dict(status, job=self.job)

    def report(self, force=False):
        state = self.state()
        if state['phase'] == 'recording' and not state.get('error'):
            state['algorithm'] = 'FAST-LIO2 · 实时建图' if state.get('build') else '实时预览'
            if state.get('cleanPreview'):
                failed = (Path('logs') / (self.job + '.preview-error')).exists()
                state['cleanup'] = '流式清理异常，请检查机载日志' if failed else '流式 DUFOMap + SOR'
            item = profile_as2.snapshot(self.job)
            if item:
                digest, data = item
                self.snapshots[digest] = data
                if len(self.snapshots)>4:
                    del self.snapshots[next(iter(self.snapshots))]
                state['preview'] = dict(size=len(data), block=BLOCK,
                                        **profile_as2.preview_meta(self.job, digest, data))
        else:
            self.snapshots.clear()
            self.sending = None
        if state.get('job') and state['phase'] in ('recorded', 'ready', 'failed'):
            folder = Path('recordings') / state['job']
            with suppress(OSError):
                if (folder/'metadata.yaml').is_file():
                    state['rawBytes'] = sum(p.stat().st_size for p in folder.iterdir() if p.is_file())
        if force or self.last != state:
            self.last = state
            self.send('AS2MAP ' + json.dumps(dict(state, nonce=self.nonce, limit=LIMIT, captureOptions=True, liveMapping=True, cleanupOptions=True), separators=(',', ':')))

    def command(self, cmd):
        if len(cmd) > 150:
            return
        # AS2 WebRTC serializes a string again inside std_msgs/String.
        if cmd.startswith('"'):
            try:
                cmd = json.loads(cmd)
            except ValueError:
                return
            if not isinstance(cmd, str):
                return
        if cmd in ('mapping/get_status', 'as2map/status'):
            self.report(True)
            return
        start = re.fullmatch(r'as2map/start/' + self.nonce + r'(?:/([0-9]+)/([01])(?:/([01]))?)?', cmd)
        if start and (not self.proc or self.proc.poll() is not None):
            duration = int(start[1] or 0)
            if duration > LIMIT:
                return
            self.nonce = secrets.token_hex(8)
            self.block = None
            self.job = 'record-' + secrets.token_hex(6)
            save(self.marker, dict(job=self.job))
            with open('logs/' + self.job + '.out', 'xb') as log:
                self.proc = subprocess.Popen([sys.executable, '-Bu', __file__, 'capture', self.job, str(duration), start[2] or '1', '0' if start[2]=='0' else start[3] or '1'],
                                             stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            self.started = time.monotonic()
            self.report(True)
        elif cmd == 'as2map/stop/' + self.nonce and self.job and self.proc and self.proc.poll() is None:
            Path('logs/' + self.job + '.stop').touch()
        elif self.job:
            match = re.fullmatch('as2map/read/([a-f0-9]{64})/([0-5])', cmd)
            if match and match[1] in self.snapshots:
                self.sending = match[1], self.snapshots[match[1]], int(match[2])
        elif self.latest and not self.job:
            m = re.fullmatch('as2map/read/([a-f0-9]{64})/([0-9]+)', cmd)
            if not m:
                return
            # Only the current capture's two fixed files are addressable.
            for name, meta in (('fastlio.pcd' if self.latest.get('native') else 'map.pcd', self.latest),
                               ('poses.json', self.latest.get('trajectory'))):
                if meta and m[1] == meta['sha'] and int(m[2])*BLOCK < meta['size']:
                    self.block = name, meta, int(m[2])
                    self.end = int(m[2]) + WINDOW
                    break

    def tick(self):
        if self.job and self.proc and self.proc.poll() is None and time.monotonic()-self.started > LIMIT+240:
            os.killpg(self.proc.pid, signal.SIGKILL)
        # The encoder replaces the file atomically. Only open and hash it on
        # change here, leaving the normal one-second status timer intact.
        if self.job and self.last and self.last.get('phase') == 'recording':
            try:
                stamp = self.job, (Path('logs') / (self.job + '.oct')).stat().st_mtime_ns
            except OSError:
                pass  # First snapshot pending. Never delay outgoing blocks.
            else:
                if stamp != self.preview_stamp:
                    self.preview_stamp = stamp
                    self.report()
        if self.sending:
            digest, data, i = self.sending
            chunk = data[i*BLOCK:(i+1)*BLOCK]
            if chunk:
                self.send(f'AS2PCD {digest} {i} ' + base64.b64encode(chunk).decode())
            self.sending = (digest,data,i+1) if (i+1)*BLOCK<len(data) else None
            return
        if self.block is None:
            return
        filename, meta, i = self.block
        with (Path(self.latest['output']) / filename).open('rb') as f:
            f.seek(i*BLOCK)
            data = f.read(BLOCK)
        self.send('AS2PCD ' + meta['sha'] + ' ' + str(i) + ' ' + base64.b64encode(data).decode())
        self.block = (filename, meta, i+1) if i+1 < self.end and (i+1)*BLOCK < meta['size'] else None


def notify(address, message):
    if address.startswith('@'):
        address = '\0' + address[1:]
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
        sock.sendto(message, address)


def serve():
    import rclpy
    from rclpy.qos import qos_profile_sensor_data
    from std_msgs.msg import String
    with profile_as2.ros_node('as2_map_adapter') as node:
        pub = node.create_publisher(String, '/uslam/server_log', 10)
        adapter = Adapter(lambda s: pub.publish(String(data=s)))
        node.create_subscription(String, '/uslam/client_command',
                                 lambda m: adapter.command(m.data), qos_profile_sensor_data)
        node.create_timer(.045, adapter.tick)
        node.create_timer(1., adapter.report)
        address = os.environ.pop('NOTIFY_SOCKET', None)
        if address:
            node.create_timer(5., lambda: notify(address, b'WATCHDOG=1'))
            notify(address, b'READY=1')
        rclpy.spin(node)


if __name__ == '__main__':
    if len(sys.argv) == 1:
        serve()
    elif (len(sys.argv) == 6 and sys.argv[1] == 'capture' and re.fullmatch('record-[a-f0-9]{12}', sys.argv[2])
          and sys.argv[3].isdigit() and int(sys.argv[3]) <= LIMIT and all(v in ('0','1') for v in sys.argv[4:])):
        worker(sys.argv[2], int(sys.argv[3]), sys.argv[4] == '1', sys.argv[5] == '1')
    elif len(sys.argv) == 4 and sys.argv[3] in ('0','1') and sys.argv[1] == 'live' and re.fullmatch('record-[a-f0-9]{12}', sys.argv[2]):
        process(sys.argv[2], sys.argv[3] == '1')
    else:
        raise SystemExit('invalid capture command')
