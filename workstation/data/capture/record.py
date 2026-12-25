"""Explicit local rosbag2 output for standard CDR topics, bounded size and I/O queue."""

from datetime import datetime, timezone
import queue
import shutil
import threading
import time

from rosbags.rosbag2 import Writer
from ruamel.yaml import YAML

from runtime.config.runtime_config import DEFAULT_RECORDINGS
from data.library.resource_store import folders, RESERVE

from communication.dds.schema import root, ROS, ROBOT, ros_name
from data.capture.adapters import RECORDABLE
from data.capture.body_record import BODY_TOPICS, body_store
from data.library.bags import DATA, recording_id, valid_dataset


def capacity(free):
    # Leave space for the OS and for SQLite journaling and indexes.
    return min(1024**3, max(0, (free - RESERVE) // 2))


class Recorder:
    def __init__(self):
        self.worker = None
        self.detail = {"recording": False}
        self.jobs = queue.Queue(1024)
        self.pending = 0
        self.lock = threading.Lock()

    def start(self, topics, *, source=None):
        if not topics or not set(topics) <= RECORDABLE:
            raise ValueError("请选择可录制的 ROS 2 话题")
        if self.worker and self.worker.is_alive():
            raise ValueError("请等上一段录制结束")
        self.directory = (
            folders("recordings")[0] if DATA == DEFAULT_RECORDINGS else DATA
        )
        self.directory.mkdir(exist_ok=True, parents=True)
        limit = capacity(shutil.disk_usage(self.directory).free)
        if limit < 8 * 1024**2:
            raise ValueError("磁盘空间不足，至少保留 1 GiB")
        started = datetime.now(timezone.utc)
        now = recording_id(started)
        self.topics = set(topics)
        self.jobs = queue.Queue(1024)
        self.pending = 0
        self.started = time.perf_counter()
        self.detail = dict(
            recording=True,
            dataset=now,
            started_at=started.isoformat(),
            topics=sorted(topics),
            bytes=0,
            limit=limit,
            parts=1,
            counts={},
            written=0,
            dropped=0,
            error="",
        )
        self.worker = threading.Thread(
            target=self._write, args=(self.directory / now, source), daemon=False
        )
        self.worker.start()

    def push(self, topic, raw, info):
        if not self.detail["recording"] or topic not in self.topics:
            return
        with self.lock:
            if self.detail["recording"]:
                try:
                    if self.pending + len(raw) > 64 * 1024**2:
                        raise queue.Full
                    self.jobs.put_nowait(
                        (topic, info if isinstance(info, int) else time.time_ns(), raw)
                    )
                    self.pending += len(raw)
                except queue.Full:
                    self.detail["dropped"] += 1

    def stop(self):
        with self.lock:
            self.detail["recording"] = False
        if self.worker:
            self.worker.join(timeout=8)

    def _write(self, path, source):
        try:
            path.mkdir()
            writer = None
            used = 0
            parts = []

            def close_part():
                if not writer:
                    return
                writer.close()
                meta = YAML(typ="safe").load(stage / "metadata.yaml")[
                    "rosbag2_bagfile_information"
                ]
                target = meta["relative_file_paths"][0]
                (stage / target).rename(path / target)
                (stage / "metadata.yaml").unlink()
                stage.rmdir()
                parts.append(meta)

            while self.detail["recording"] or not self.jobs.empty():
                try:
                    t, stamp, raw = self.jobs.get(timeout=0.2)
                    with self.lock:
                        self.pending -= len(raw)
                except queue.Empty:
                    continue
                if self.detail["written"] % 20 == 0 and shutil.disk_usage(
                    path
                ).free < RESERVE + len(raw):
                    self.detail["error"] = "磁盘剩余空间不足"
                    self.detail["dropped"] += 1 + self.jobs.qsize()
                    break
                if writer is None or used + len(raw) > self.detail["limit"]:
                    close_part()
                    stage = path / ("part-%06d" % len(parts))
                    writer = Writer(stage, version=8)
                    writer.open()
                    channels = {}
                    used = 0
                    self.detail["parts"] = len(parts) + 1
                if t not in channels:
                    store = body_store() if t in BODY_TOPICS else ROS
                    channels[t] = writer.add_connection(
                        t[2:], ros_name(ROBOT[t]), typestore=store
                    )
                writer.write(channels[t], stamp, raw)
                counts = self.detail["counts"]
                counts[t] = counts.get(t, 0) + 1
                used += len(raw)
                self.detail["written"] += 1
                self.detail["bytes"] += len(raw)
            close_part()
            if parts:
                meta = parts[0].copy()
                if source in ("wired", "wifi", "bridge"):
                    meta["custom_data"] = dict(as2_origin="real", as2_source=source)
                meta["files"] = [f for part in parts for f in part["files"]]
                meta["relative_file_paths"] = [f["path"] for f in meta["files"]]
                meta["message_count"] = self.detail["written"]
                meta["duration"] = dict(
                    nanoseconds=max(
                        f["starting_time"]["nanoseconds_since_epoch"]
                        + f["duration"]["nanoseconds"]
                        for f in meta["files"]
                    )
                    - meta["starting_time"]["nanoseconds_since_epoch"]
                )
                topics = {}
                for part in parts:
                    for row in part["topics_with_message_count"]:
                        name = row["topic_metadata"]["name"]
                        if name not in topics:
                            topics[name] = dict(row, message_count=0)
                        topics[name]["message_count"] += row["message_count"]
                meta["topics_with_message_count"] = list(topics.values())
                YAML().dump(
                    {"rosbag2_bagfile_information": meta}, path / "manifest.tmp"
                )
                (path / "manifest.tmp").rename(path / "metadata.yaml")
            else:
                path.rmdir()
        except Exception as exc:
            self.detail["error"] = type(exc).__name__
        finally:
            self.detail["recording"] = False
            self.detail["finished_at"] = datetime.now(timezone.utc).isoformat()
            self.detail["seconds"] = round(time.perf_counter() - self.started, 2)

    def status(self):
        result = dict(
            self.detail,
            datasets=sorted(
                [
                    p.name
                    for p in getattr(self, "directory", DATA).glob("*")
                    if valid_dataset(p.name) and (p / "metadata.yaml").is_file()
                ],
                reverse=True,
            )[:20],
        )
        if result["recording"]:
            result["seconds"] = round(time.perf_counter() - self.started, 1)
        result["free"] = shutil.disk_usage(getattr(self, "directory", root)).free
        if "dataset" in result:
            result["disk_bytes"] = sum(
                p.stat().st_size
                for p in (self.directory / result["dataset"]).rglob("*.db3")
                if p.is_file()
            )
        return result
