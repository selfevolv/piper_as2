"""Local AS2 recording preview. No DDS participant, publisher or device access."""

from contextlib import ExitStack
import hashlib
from heapq import merge
from itertools import groupby
import struct
from threading import Lock
from uuid import uuid4

import numpy as np

from runtime.config.runtime_config import DEFAULT_RECORDINGS
from data.library.resource_store import roots, find
from data.library.bags import DATA, open_recording, recording_paths, valid_dataset
from data.capture.collector import preview
from perception.lidar.cloud import cloud_values
from data.quality.quality import Metric
from data.quality.bag_quality import Timeline
from communication.dds.schema import CLOUD, LASER_IMU, ROBOT, decode, ros_name

MAX_SCAN = 8 * 1024**2
EAGER_LIMIT = 64 * 1024**2
_lock = Lock()


def paths_for(name):
    if not valid_dataset(name):
        raise ValueError("无效的录包名称")
    directory = find("recordings", name).parent if DATA == DEFAULT_RECORDINGS else DATA
    return recording_paths(name, directory)


def scan_rows(db, limit=-1):
    """Small scan index shared by map selection and thumbnails. Read just the CDR time prefix."""
    return db.execute("""
        SELECT m.timestamp, m.id, length(m.data), substr(m.data,1,12)
        FROM messages m JOIN topics t ON t.id=m.topic_id
        WHERE t.name=? AND t.type=? AND t.serialization_format='cdr' ORDER BY m.timestamp,m.id LIMIT ?
    """, (CLOUD[2:], ros_name(ROBOT[CLOUD]), limit))


def preview_cloud(name):
    """Read only the first scan without evicting a loaded replay."""
    for path in paths_for(name):
        with open_recording(path) as db:
            first = scan_rows(db, limit=1).fetchone()
            if first and 0 < first[2] <= MAX_SCAN:
                return cloud_values(decode(ROBOT[CLOUD], read_raw(db, {"id":first[1]}, MAX_SCAN)), 8000).tobytes()
    return b""


TOPICS = (CLOUD, LASER_IMU)
ENTRY = np.dtype([("time", "<i8"), ("part", "<i4"), ("id", "<i8"), ("size", "<i8")])


def signature(paths):
    return tuple((p, p.stat().st_size, p.stat().st_mtime_ns) for p in paths)


def index_for(name):
    paths = paths_for(name)
    sig = signature(paths)
    folder = roots()[0] / "indexes"
    folder.mkdir(exist_ok=True, parents=True)
    ref = hashlib.sha256(repr((sig, ENTRY.descr)).encode()).hexdigest()
    paths_idx = [folder / (ref + str(i) + ".idx") for i in range(2)]
    with _lock:
        if not all(
            f.exists() and f.stat().st_size % ENTRY.itemsize == 0 for f in paths_idx
        ):
            with ExitStack() as stack:
                cursors = [
                    stack.enter_context(open_recording(path)) for path in paths
                ]
                for topic, target in zip(TOPICS, paths_idx):
                    tmp = target.with_suffix("." + uuid4().hex)
                    query = """SELECT timestamp,?,id,length(data) FROM messages WHERE topic_id IN
                        (SELECT id FROM topics WHERE serialization_format='cdr' AND name=? AND type=?)
                        ORDER BY timestamp,id"""
                    try:
                        streams = [
                            db.execute(query, (i, topic[2:], ros_name(ROBOT[topic])))
                            for i, db in enumerate(cursors)
                        ]
                        with tmp.open("xb") as f:
                            pack = struct.Struct("<qiqq").pack
                            for entry in merge(*streams):
                                f.write(pack(*entry))
                        tmp.replace(target)
                    finally:
                        tmp.unlink(missing_ok=True)
    tracks = {
        t: np.memmap(p, dtype=ENTRY, mode="r")
        for t, p in zip(TOPICS, paths_idx)
        if p.stat().st_size
    }
    if not tracks:
        raise ValueError("录包中没有可预览的雷达点云或 IMU")
    return paths, tracks


def read_raw(db, row, limit=32 * 1024**2):
    result = db.execute(
        "SELECT data FROM messages WHERE id=? AND length(data)<=?",
        (int(row["id"]), limit),
    ).fetchone()
    if not result:
        raise ValueError("单帧过大或索引已失效")
    return result[0]


def indexed_messages(paths, topic, rows):
    """Read consecutive runs from one shard at a time, in index order."""
    for part, group in groupby(rows, key=lambda row: int(row["part"])):
        with open_recording(paths[part]) as db:
            for row in group:
                raw = read_raw(db, row)
                yield int(row["time"]), len(raw), decode(ROBOT[topic], raw)


def cloud_frame(name, number):
    paths, tracks = index_for(name)
    if not 1 <= number <= len(tracks.get(CLOUD, ())):
        raise ValueError("点云帧不存在")
    row = tracks[CLOUD][number - 1]
    with open_recording(paths[int(row["part"])]) as db:
        msg = decode(ROBOT[CLOUD], read_raw(db, row))
        return cloud_values(msg, max(1, msg.width * msg.height), True)


class ScanIndex:
    """Legacy whole-bag consumers seek into the same disk index as paged playback."""
    def __init__(self, paths, rows):
        self.paths, self.rows = paths, rows

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, index):
        row = self.rows[index]
        with open_recording(self.paths[int(row["part"])]) as db:
            msg = decode(ROBOT[CLOUD], read_raw(db, row, MAX_SCAN))
            return preview(CLOUD, msg)[1]


def recording(name, at=None, include_clouds=True):
    paths, tracks = index_for(name)
    start = min(int(v[0]["time"]) for v in tracks.values())
    end = max(int(v[-1]["time"]) for v in tracks.values())
    duration = (end - start) / 1e6
    if at is None:
        lazy = len(paths) > 1 or paths[0].stat().st_size > EAGER_LIMIT
        return _window(paths, tracks, start, duration, 0, duration, include_clouds, lazy=lazy)
    at = min(duration, max(0, at))
    # Keep a short overlap for IMU coverage, stepping and interval checks.
    begin = max(0, at - 750) if duration > 6000 else 0
    finish = min(duration, at + 4250) if duration > 6000 else duration
    return _window(tuple(paths), tracks, start, duration, begin, finish, include_clouds)


def _window(paths, tracks, start, duration, begin, finish, include_clouds, *, lazy=False):
    streams, clouds = [], []
    timing = Timeline()
    prev = nxt = None
    for topic, entries in tracks.items():
        times = entries["time"]
        lo = max(0, int(times.searchsorted(start + round(begin * 1e6))) - 1)
        hi = min(
            len(times),
            int(times.searchsorted(start + round(finish * 1e6), side="right")) + 1,
        )
        if lazy and topic == CLOUD:
            if len(entries) > 50000 or np.any(entries["size"] > MAX_SCAN):
                raise ValueError("超出点云预览上限")
            clouds = ScanIndex(paths, entries)
            events = [[(int(row["time"]) - start) / 1e6, int(row["size"]), {}] for row in entries]
            streams.append(dict(topic=topic, type=ros_name(ROBOT[topic]), events=events))
            continue
        if lazy:
            entries = entries[::max(1, (len(entries) + 7999) // 8000)]
            hi = len(entries)
        if hi - lo > (20000 if duration == finish and not begin else 8192):
            raise ValueError("该时间段消息密度过高")
        if not streams:
            prev = (int(times[lo - 1]) - start) / 1e6 if lo else None
            nxt = (int(times[hi]) - start) / 1e6 if hi < len(times) else None
        events, metric = [], Metric()
        for stamp, size, msg in indexed_messages(paths, topic, entries[lo:hi]):
            timing.add(topic[2:], stamp, msg)
            sample, points = preview(topic, msg)
            metric.add(size, stamp / 1e9)
            metric.sample(topic, sample)
            events.append([(stamp - start) / 1e6, size, sample])
            if topic == CLOUD and include_clouds:
                clouds.append(points)
        stream = dict(
            topic=topic,
            type=ros_name(ROBOT[topic]),
            events=events,
            total=len(times),
            offset=lo,
        )
        stats = metric.report(stamp / 1e9, live=False)
        for k in (
            "frame",
            "mean_hz",
            "mean_mbps",
            "mean_interval_ms",
            "p95_ms",
            "p99_ms",
            "max_gap_ms",
            "backwards",
            "duplicates",
            "gaps_over_2500ms",
            "errors",
        ):
            stream[k] = stats[k]
        streams.append(stream)
    return dict(
        name=paths[0].parent.name,
        start=start / 1e6,
        duration=duration,
        streams=streams,
        **(dict(indexed=True, imuCount=len(tracks.get(LASER_IMU, ()))) if lazy else dict(quality=timing.report())),
        partial=begin > 0 or finish < duration,
        begin=begin,
        end=finish,
        prev=prev,
        next=nxt,
    ), clouds
