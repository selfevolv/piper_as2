"""Bounded on-board benchmarks. Explicit read-only topic lists."""
import argparse
import base64
import hashlib
from collections import Counter
from contextlib import closing, contextmanager, nullcontext, suppress
import struct
import json
import os
from pathlib import Path
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
import uuid

HERE = Path(__file__).resolve().parent
TOPICS = ['/utlidar/cloud_livox_mid360', '/utlidar/imu_livox_mid360']
PREVIEW_CODEC = 'pcl-octree'


BODY = {'/lf/lowstate': 'unitree_hg/msg/LowState',
        '/lf/sportmodestate': 'unitree_go/msg/SportModeState'}
OPTIONAL = {'/tf': 'tf2_msgs/msg/TFMessage', '/tf_static': 'tf2_msgs/msg/TFMessage',
            '/joint_states': 'sensor_msgs/msg/JointState'}


@contextmanager
def ros_node(name):
    import rclpy
    rclpy.init()
    try:
        node = rclpy.create_node(name, enable_rosout=False, start_parameter_services=False)
        try:
            yield node
        finally:
            node.destroy_node()
    finally:
        if rclpy.ok():
            rclpy.shutdown()


def stamp_ns(raw):
    sec, ns = struct.unpack_from('<iI', raw, 4)
    if sec < 0 or ns >= 10**9:
        raise ValueError('unexpected CDR clock')
    return sec * 10**9 + ns


def observe(seen, name, stamp, now, size):
    row = seen.setdefault(name, dict(start=stamp, first=now, last=stamp, end=now,
                                    count=0, max_gap_ms=0, max_arrival_gap_ms=0,
                                    nonincreasing=0, payload_bytes=0, first_plus_one_s=None))
    row['nonincreasing'] += int(row['count'] > 0 and stamp <= row['last'])
    row['max_gap_ms'] = max(row['max_gap_ms'], (stamp-row['last'])/1e6)
    row['max_arrival_gap_ms'] = max(row['max_arrival_gap_ms'], (now-row['end'])/1e6)
    row['payload_bytes'] += size
    row.update(count=row['count']+1, last=stamp, end=now)
    if row['first_plus_one_s'] is None and now-row['first']-(stamp-row['start']) >= 10**9:
        row['first_plus_one_s'] = (now-row['first'])/1e9


def finish_stream(row):
    wall = (row['end']-row['first'])/1e9
    sensor = (row['last']-row['start'])/1e9
    valid = wall > 0 and sensor > 0 and not row['nonincreasing']
    row['arrival_hz'] = round((row['count']-1)/wall, 2) if wall > 0 else None
    row['device_hz'] = round((row['count']-1)/sensor, 2) if valid else None
    row['elapsed_difference_s'] = round(wall-sensor, 6) if valid else None
    if not valid:
        row['first_plus_one_s'] = None


def sample(group):
    with open('/proc/meminfo') as f:
        mem = {k.rstrip(':'): int(v.split()[0]) for k, v in (line.split(None, 1) for line in f)}
    with open('/proc/stat') as f:
        ticks = list(map(int, f.readline().split()[1:9]))
    with open('/proc/net/snmp') as f:
        udp = [line.split() for line in f if line.startswith('Udp:')]
    with open('/proc/vmstat') as f:
        swap = dict(line.split() for line in f if line.startswith(('pswp', 'oom_kill')))
    record = dict(t=time.monotonic(), avail=mem['MemAvailable'], cache=mem['Cached'],
                  swap=mem['SwapTotal']-mem['SwapFree'], total=mem['MemTotal'],
                  cpu=sum(ticks), idle=ticks[3]+ticks[4], rss=0, pss=0, lio_pss=0, proc=0,
                  rx_errors=int(udp[1][udp[0].index('RcvbufErrors')]),
                  **{k:int(v) for k,v in swap.items()})
    if group:
        for p in Path('/proc').glob('[0-9]*'):
            try:
                row = (p/'stat').read_text().rsplit(')', 1)[1].split()
                if int(row[2]) != group:
                    continue
                record['proc'] += int(row[11])+int(row[12])
                lio = (p/'comm').read_text().strip() == 'fastlio_mapping'
                for line in (p/'smaps_rollup').read_text().splitlines():
                    if line.startswith(('Pss:', 'Rss:')):
                        key, kb, _ = line.split()
                        record[key[:-1].lower()] += int(kb)
                        if lio and key=='Pss:':
                            record['lio_pss'] += int(kb)
            except (OSError, IndexError):
                continue
    return record


def summarize(rows):
    first, last = rows[0], rows[-1]
    def diff(k):
        return last.get(k,0)-first.get(k,0)
    def mib(k, op):
        return round(op(r[k] for r in rows)/1024, 1)
    return dict(seconds=round(diff('t'),2), samples=len(rows),
                total_mib=mib('total',max), min_available_mib=mib('avail',min),
                end_available_mib=round(last['avail']/1024,1), lio_pss_mib=mib('lio_pss',max),
                peak_pss_mib=mib('pss',max), peak_rss_mib=mib('rss',max),
                peak_swap_mib=mib('swap',max), cache_delta_mib=round(diff('cache')/1024,1),
                swap_in_pages=diff('pswpin'), swap_out_pages=diff('pswpout'),
                oom=diff('oom_kill'), udp_buffer_errors=diff('rx_errors'),
                cpu_pct=round(100*(1-diff('idle')/max(1,diff('cpu'))),1),
                process_cpu_cores=round(max(r['proc'] for r in rows)/os.sysconf('SC_CLK_TCK')/diff('t'),3))


def sealed_parts(folder, index):
    # rosbag2 rotates sequentially. Never advertise the active SQLite writer.
    while (folder / f'{folder.name}_{index+1}.db3').is_file():
        part = folder / f'{folder.name}_{index}.db3'
        if not part.is_file():
            break
        print(json.dumps(dict(sealed=part.name, size=part.stat().st_size)), flush=True)
        index += 1
    return index


@contextmanager
def preview_worker(folder):
    path = Path('logs') / (folder.name+'.oct')
    proc = None
    try:
        with path.with_suffix('.preview.log').open('xb') as log:
            proc = subprocess.Popen([sys.executable,'-B',HERE/'preview.py',folder],
                                    stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    except OSError as exc:
        print('preview unavailable:', exc, file=sys.stderr)
    try:
        yield
    finally:
        if proc:
            with suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
            # The Python reader may exit before its FAST-LIO child.
            with suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            for file in (path, path.with_suffix('.oct.tmp'), path.with_suffix('.track'), path.with_suffix('.track.tmp')):
                with suppress(OSError):
                    file.unlink()


def preview_count(data):
    # PCL frame tag, uint32 frame id, I-frame / voxel grid / colour flags, uint64 leaves.
    # 108-byte header, 257 uint32 frequencies and at least 4 bytes of range data.
    if (len(data) >= 1140 and data.startswith(b'<PCL-OCT-COMPRESSED>')
            and data[24:27] == b'\x01\x01\x00'):
        return struct.unpack_from('<Q', data, 27)[0]
    return 0


def snapshot(job):
    try:
        data = (Path('logs') / (job+'.oct')).read_bytes()
    except OSError:
        return None
    if preview_count(data):
        return hashlib.sha256(data).hexdigest(), data


def preview_meta(job, digest, data):
    meta = dict(sha=digest, encoding=PREVIEW_CODEC, points=preview_count(data))
    # Float32 XYZ keeps the AS2MAP manifest under the 4096-byte bridge limit.
    with suppress(OSError):
        with (Path('logs') / (job+'.track')).open('rb') as f:
            sha, track = f.read(32), f.read(128*12+1)
        if sha.hex() == digest and track and len(track)%12 == 0:
            meta['track'] = base64.b64encode(track).decode()
    return meta


def profile(mode, seconds, label, command, split=False):
    published = 0
    sent = None
    stream = mode=='record' and os.environ.get('AS2_SPLIT_RECORD')=='1'
    output = Path('logs') / label
    rows = [sample(None)]
    if rows[0]['avail'] < 2*1024**2:
        raise RuntimeError('less than 2 GiB available')
    preview = preview_worker(Path('recordings') / label) if stream else nullcontext()
    with output.with_suffix('.log').open('x') as log, preview:
        child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                 start_new_session=True) if command else None
        try:
            while time.monotonic()-rows[0]['t'] < seconds:
                time.sleep(.5)
                if child and child.poll() is not None:
                    raise RuntimeError('process ended early, inspect '+str(log.name))
                rows.append(sample(child.pid if child else None))
                if split:
                    published = sealed_parts(Path('recordings') / label, published)
                if stream and (item := snapshot(label)):
                    meta = preview_meta(label, *item)
                    if meta != sent:
                        sent = meta
                        with suppress(BrokenPipeError):
                            print(json.dumps(dict(preview=base64.b64encode(item[1]).decode(), **meta)), flush=True)
                if rows[-1]['avail'] < 1536*1024 or shutil.disk_usage('.').free < 3*1024**3:
                    raise RuntimeError('resource limit reached')
        finally:
            if child and child.poll() is None:
                os.killpg(child.pid, signal.SIGINT)
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait()
                    raise
            report = dict(mode=mode, label=label, **summarize(rows)) if len(rows)>1 else {}
            output.with_suffix('.json').write_text(json.dumps(dict(report=report, samples=rows)))
            print(json.dumps(report), flush=True)
    # Foxy ros2bag returns the caught signal number. Only accept it after a
    # scheduled stop; early exits fail above, and the DB is checked below.
    if child and child.returncode not in (0, -signal.SIGINT) and not (mode in ('record', 'body') and child.returncode in (2,130)):
        raise RuntimeError('exit %d, check %s'%(child.returncode,log.name))
    if mode in ('imu', 'cloud', 'pair', 'paced', 'paced-body'):
        expected = {'imu', 'cloud'} if mode in ('pair', 'paced', 'paced-body') else {mode}
        for line in reversed(Path(log.name).read_text().splitlines()):
            if not line.startswith('{'):
                continue
            keys = set(json.loads(line))
            required = expected | set(BODY) if mode == 'paced-body' else expected
            if required <= keys <= (required | set(OPTIONAL) if mode == 'paced-body' else required):
                print(line, flush=True)
                break
        else:
            raise RuntimeError('missing stream statistics')


def isolate_replay():
    # Foxy injects a conflicting legacy selector with ROS_LOCALHOST_ONLY=1.
    # Restrict DDS to loopback explicitly instead, using only 127.0.0.1 discovery.
    os.environ.update(ROS_DOMAIN_ID='74', ROS_LOCALHOST_ONLY='0',
                      CYCLONEDDS_URI='<CycloneDDS><Domain><General><Interfaces><NetworkInterface name="lo"/></Interfaces><AllowMulticast>false</AllowMulticast></General><Discovery><ParticipantIndex>auto</ParticipantIndex><Peers><Peer Address="127.0.0.1"/></Peers></Discovery></Domain></CycloneDDS>')


def record_command(bag, body=False, split=False):
    extra = [*BODY, *OPTIONAL] if body else []
    rotation = ['--max-bag-size', str(32 * 1024**2)] if split else []
    return ['ros2', 'bag', 'record', '-s', 'sqlite3', *rotation, '--qos-profile-overrides-path', HERE / 'sensors.yaml',
            '-o', bag, *TOPICS, *extra]


def verify_bag(bag, body=False, split=False):
    import yaml
    meta = yaml.safe_load((bag/'metadata.yaml').read_text())['rosbag2_bagfile_information']
    counts = {v['topic_metadata']['name']:v['message_count'] for v in meta['topics_with_message_count']}
    required = set(TOPICS) | (set(BODY) if body else set())
    allowed = required | (set(OPTIONAL) if body else set())
    if not required <= set(counts) <= allowed or any(counts[t] < 2 for t in required):
        raise RuntimeError('incomplete recording')
    expected = dict(zip(TOPICS, ('sensor_msgs/msg/PointCloud2', 'sensor_msgs/msg/Imu')))
    expected.update(BODY)
    expected.update(OPTIONAL)
    for row in meta['topics_with_message_count']:
        topic = row['topic_metadata']
        if topic['type'] != expected[topic['name']] or topic['serialization_format'] != 'cdr':
            raise RuntimeError('unexpected recording type for ' + topic['name'])
    files = {p.name:p for p in bag.glob('*.db3')}
    names = meta['relative_file_paths']
    if (meta['storage_identifier'] != 'sqlite3' or not files or len(names) != len(files)
            or set(names) != files.keys() or (not split and len(files) != 1)):
        raise RuntimeError('unexpected bag storage or split recording')
    actual = Counter()
    for name in names:
        file = files[name]
        with closing(sqlite3.connect(file.resolve().as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
            if db.execute('PRAGMA quick_check').fetchone() != ('ok',):
                raise RuntimeError('invalid recording')
            query = 'SELECT t.name,count(m.id) FROM topics t LEFT JOIN messages m ON t.id=m.topic_id GROUP BY t.name'
            actual.update(dict(db.execute(query)))
    if dict(actual) != counts or sum(counts.values()) != meta['message_count']:
        raise RuntimeError('recording metadata mismatch')
    return files[names[0]], counts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=['idle','paced','paced-body','body','imu','cloud','pair','record','lio-idle'])
    parser.add_argument('seconds', type=int)
    args = parser.parse_args()
    mode = args.mode
    if not 5 <= args.seconds <= 120:
        parser.error('duration outside mode limits')
    label = mode+'-'+uuid.uuid4().hex[:12]
    split = mode == 'record' and os.environ.get('AS2_SPLIT_RECORD') == '1'
    if split:
        help_text = subprocess.check_output(['ros2','bag','record','--help'], text=True)
        split = '--max-bag-size' in help_text
    command = None
    if mode in ('pair','imu','cloud'):
        command = [sys.executable, '-B', HERE/'receive.py',mode]
    if mode in ('record', 'body', 'paced', 'paced-body'):
        if shutil.disk_usage('.').free < 3*1024**3 + args.seconds*40*1024**2:
            raise RuntimeError('insufficient free space for recording')
        bag = Path('recordings')/label
        if mode in ('paced', 'paced-body'):
            python = Path.home() / 'as2_platform/bag-venv/bin/python'
            command = [python if python.is_file() else sys.executable, '-B', HERE/'paced.py', bag,
                       'body' if mode == 'paced-body' else 'paced']
        else:
            command = record_command(bag, body=mode == 'body', split=split)
    if mode == 'lio-idle':
        isolate_replay()
        command = ['ros2_ws/install/fast_lio/lib/fast_lio/fastlio_mapping','--ros-args',
                   '--params-file',str(HERE/'fastlio.yaml')]
    profile(mode, args.seconds, label, command, split)
    if mode in ('record', 'body', 'paced', 'paced-body'):
        _, counts = verify_bag(bag, body=mode in ('body', 'paced-body'), split=split)
        print(json.dumps(dict(path=str(bag),counts=counts)))


if __name__ == '__main__':
    main()
