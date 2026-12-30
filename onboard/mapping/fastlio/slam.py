"""AS2 mapping via the existing uSLAM string bridge. No motion or arbitrary file RPC."""
import base64
import fcntl
import hashlib
from io import BytesIO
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
import struct
import sqlite3
import subprocess
import sys
import time
import tempfile

import profile_as2
import visual_survey

MAPS = Path('maps')
LATEST = MAPS / 'as2-latest.json'
# Same fragment size as storage_wire on the shared uSLAM topics. A transfer
# can span any number of request windows. Existing archives keep their block.
BLOCK = 8192
WINDOW = 6
LIMIT = 120
LIVO = bool(os.environ.get('AS2_LIVO_ROOT'))
FRONTEND = 'FAST-LIVO2' if LIVO else 'FAST-LIO2'


def stream_hosts():
    # Linux SIOCGIFADDR. No DNS, network probes or subprocesses on the ROS executor.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        for _, name in socket.if_nameindex():
            if name == 'lo':
                continue
            with suppress(OSError):
                result = fcntl.ioctl(sock, 0x8915, struct.pack('256s', name.encode()))
                yield socket.inet_ntoa(result[20:24])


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
            save(state, dict(phase='processing', algorithm=FRONTEND))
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
                raise RuntimeError('相机录制提前结束')
            if child.poll() is not None:
                raise RuntimeError(f'rosbag2 exited early ({child.returncode})')
            if shutil.disk_usage(folder.parent).free < 3 * 1024**3:
                raise RuntimeError('low disk space')
            seconds = int(time.monotonic() - started)
            if stop.exists() or (duration and seconds >= duration) or (not LIVO and seconds >= LIMIT):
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
            if LIVO and build:
                status["rgb"] = True
                status["cameraFrames"] = session.frames()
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
            if LIVO and build:
                import livo_session
                camera = livo_session.recording(folder)
                clean = False
            else:
                camera = visual_survey.recording(folder)
            pipeline = live_mapper(folder, state, clean) if build else profile_as2.preview_worker(folder)
            with pipeline as mapper, camera as session:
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
            if LIVO:
                import livo_session
                registered = livo_session.run(folder, scans)
            else:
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
    if LIVO:
        survey.graph.algorithm = 'FAST-LIVO2 + RTAB-Map (VisIcp)'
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
        self.snapshots = {}
        self.preview_stamp = None
        self.reading = None
        self.last = None
        if LIVO:
            from nav_calibration import load
            mount, _ = load()
            self.level = mount[3:] if mount else None
            self.addresses = []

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
        if LIVO:
            state['rgbMapping'] = True
            state['level'] = self.level
            state['manualStop'] = True
            # Wired transfers use these addresses. Wireless transfers use
            # the paired browser-session SSH relay and ignore the host list.
            if force:
                with suppress(OSError):
                    self.addresses = list(stream_hosts())
            state['rgbHosts'] = self.addresses
            job = state.get('job')
            if job and re.fullmatch('record-[a-f0-9]{12}', job):
                try:
                    folder = MAPS / (job+'.rgb')
                    seq, stamp, points = (folder / 'head').read_text().split()
                    if min(int(seq), int(stamp), int(points)) < 1 or int(points) < int(seq):
                        raise ValueError('invalid RGB manifest')
                    state.update(rgb=True, rgbFrames=int(seq), rgbTime=str(int(stamp)),
                                 rgbPoints=int(points), rgbComplete=(folder / 'complete').is_file())
                    if state['phase'] == 'recording':
                        state['rgbAge'] = round((time.time_ns()-int(stamp))/1e9, 3)
                except FileNotFoundError:
                    pass
                except (OSError, ValueError):
                    state['rgbError'] = '机载真彩帧清单读取失败'
        if state['phase'] == 'recording' and not state.get('error'):
            state['algorithm'] = FRONTEND + ' · 实时建图' if state.get('build') else '实时预览'
            if state.get('cleanPreview'):
                failed = (Path('logs') / (self.job + '.preview-error')).exists()
                state['cleanup'] = '流式清理异常，请检查机载日志' if failed else '流式 DUFOMap + SOR'
            item = None if state.get('rgb') else profile_as2.snapshot(self.job)
            if item:
                digest, data = item
                self.snapshots[digest] = data
                if len(self.snapshots)>4:
                    del self.snapshots[next(iter(self.snapshots))]
                meta = profile_as2.preview_meta(self.job, digest, data)
                state['preview'] = dict(size=len(data), block=BLOCK, **meta)
        else:
            self.snapshots.clear()
            self.reading = None
        if state.get('job') and state['phase'] in ('recorded', 'ready', 'failed'):
            folder = Path('recordings') / state['job']
            with suppress(OSError):
                if (folder/'metadata.yaml').is_file():
                    state['rawBytes'] = sum(p.stat().st_size for p in folder.iterdir() if p.is_file())
        if force or self.last != state:
            self.last = state
            self.send('AS2MAP ' + json.dumps(dict(state, nonce=self.nonce, limit=LIMIT, captureOptions=True, liveMapping=True, cleanupOptions=not LIVO), separators=(',', ':')))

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
            self.reading = None
            self.snapshots.clear()
            self.job = 'record-' + secrets.token_hex(6)
            save(self.marker, dict(job=self.job))
            with open('logs/' + self.job + '.out', 'xb') as log:
                self.proc = subprocess.Popen([sys.executable, '-Bu', __file__, 'capture', self.job, str(duration), start[2] or '1', '0' if start[2]=='0' else start[3] or '1'],
                                             stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            self.started = time.monotonic()
            self.report(True)
        elif cmd == 'as2map/stop/' + self.nonce and self.job and self.proc and self.proc.poll() is None:
            Path('logs/' + self.job + '.stop').touch()
        elif match := re.fullmatch('as2map/read/([a-f0-9]{64})/([0-9]+)', cmd):
            self.read_window(match[1], int(match[2]))

    def read_window(self, digest, first):
        # Reply immediately. The next request acknowledges progress and
        # provides backpressure without a timer or an unbounded send queue.
        if self.job:
            if digest in self.snapshots:
                self.reading = digest, self.snapshots[digest]
            if not self.reading or self.reading[0] != digest:
                return
            # Pin the requested version across windows, even when newer
            # snapshots rotate out of the notification cache.
            data = self.reading[1]
            if first * BLOCK < len(data):
                self.send_window(BytesIO(data), digest, first, BLOCK)
        elif self.latest:
            for name, meta in (('fastlio.pcd' if self.latest.get('native') else 'map.pcd', self.latest),
                               ('poses.json', self.latest.get('trajectory'))):
                if meta and digest == meta['sha'] and first * meta['block'] < meta['size']:
                    with (Path(self.latest['output']) / name).open('rb') as stream:
                        self.send_window(stream, digest, first, meta['block'])
                    break

    def send_window(self, stream, digest, first, block):
        stream.seek(first * block)
        for index in range(first, first + WINDOW):
            chunk = stream.read(block)
            if not chunk:
                break
            self.send(f'AS2PCD {digest} {index} ' + base64.b64encode(chunk).decode('ascii'))

    def tick(self):
        if (not LIVO and self.job and self.proc and self.proc.poll() is None
                and time.monotonic()-self.started > LIMIT+240):
            os.killpg(self.proc.pid, signal.SIGKILL)
        # The encoder replaces the file atomically. Only open and hash it on
        # change here, leaving the normal one-second status timer intact.
        if self.job and self.last and self.last.get('phase') == 'recording':
            try:
                manifest = (MAPS / (self.job+'.rgb') / 'head' if self.last.get('rgb')
                            else Path('logs') / (self.job+'.oct'))
                stamp = self.job, manifest.stat().st_mtime_ns
            except OSError:
                pass  # First snapshot pending. Never delay outgoing blocks.
            else:
                if stamp != self.preview_stamp:
                    self.preview_stamp = stamp
                    self.report()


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
        # Only detect local manifest changes here. No data is paced by this timer.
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
