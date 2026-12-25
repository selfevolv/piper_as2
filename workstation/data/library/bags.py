"""Local bag catalog and read-only SQLite access. No ROS or DDS runtime required."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import os
import re
import sqlite3

from runtime.config.runtime_config import DEFAULT_RECORDINGS

BAG = r"(?:as2-\d{8}T\d{6}-\d{6}Z|record-[0-9a-f]{12}|rosbag2_[\w.-]+)"


def recording_id(started=None):
    return (started or datetime.now(timezone.utc)).strftime("as2-%Y%m%dT%H%M%S-%fZ")


def manifest(folder):
    from ruamel.yaml import YAML
    from ruamel.yaml.error import YAMLError
    meta = folder / "metadata.yaml"
    if folder.is_symlink() or not meta.is_file() or meta.is_symlink() or meta.stat().st_size > 4 * 1024**2:
        raise ValueError("录包元数据路径或大小异常")
    try:
        data = YAML(typ="safe").load(meta.read_bytes()) or {}
        doc = data.get("rosbag2_bagfile_information", data)
        parts = {p.name: p for p in folder.glob("*.db3") if p.is_file() and not p.is_symlink()}
        names = doc.get("relative_file_paths", sorted(parts))
        if (not parts or not isinstance(names, list) or len(names) != len(parts)
                or set(names) != parts.keys() or doc.get("storage_identifier", "sqlite3") != "sqlite3"):
            raise ValueError("录包分片不完整或存储格式不支持")
        return doc, [parts[name] for name in names]
    except (YAMLError, AttributeError, TypeError) as exc:
        raise ValueError("录包元数据无效") from exc


def bag_files(folder):
    return manifest(folder)[1]


def transfer_receipt(folder, paths=None):
    """Match an onboard receipt to its metadata. Full shard checks are separate."""
    try:
        receipt = folder / "transfer.json"
        if receipt.is_symlink() or not receipt.is_file() or receipt.stat().st_size > 4 * 1024**2:
            return None, None
        doc = json.loads(receipt.read_bytes())
        job, files = doc["remote"], doc["sha256"]
        paths = paths or bag_files(folder)
        if (re.fullmatch(r"record-[a-f0-9]{12}", job)
                and isinstance(files, dict) and set(files) == {"metadata.yaml", *(p.name for p in paths)}
                and all(re.fullmatch(job + r"_[0-9]+\.db3", p.name) for p in paths)
                and all(re.fullmatch("[0-9a-f]{64}", sha) for sha in files.values())
                and files["metadata.yaml"] == hashlib.sha256((folder / "metadata.yaml").read_bytes()).hexdigest()):
            return job, files
    except (OSError, TypeError, ValueError, KeyError):
        pass
    return None, None


def bag_info(folder, parsed=None):
    doc, paths = parsed or manifest(folder)
    try:
        return dict(seconds=int(doc["duration"]["nanoseconds"]) / 1e9,
                    count=int(doc["message_count"]), topics=len(doc.get("topics_with_message_count", [])),
                    format="rosbag2", created=int(doc.get("starting_time", {}).get(
                        "nanoseconds_since_epoch", paths[0].stat().st_mtime_ns)) // 1000000)
    except (KeyError, AttributeError, TypeError, OverflowError) as exc:
        raise ValueError("录包缺少时间或消息统计") from exc


def data_root(default):
    configured = os.environ.get("AS2_RECORDINGS")
    return Path(configured).resolve() if configured else default


DATA = data_root(DEFAULT_RECORDINGS)


def valid_dataset(name):
    return isinstance(name, str) and re.fullmatch(BAG, name) is not None


def recording_paths(name, directory, *, mapping=False):
    if not valid_dataset(name):
        raise ValueError("请选择本地录包" if mapping else "无效的录包名称")
    folder = directory / name
    if folder.resolve() != directory.resolve()/name:
        raise ValueError("录包路径无效")
    return tuple(bag_files(folder))


@contextmanager
def open_recording(path, *, immutable=True):
    mode = "?mode=ro&immutable=1" if immutable else "?mode=ro"
    with closing(sqlite3.connect(path.resolve().as_uri() + mode, uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        yield db


def validate_bag(stage):
    doc, files = manifest(stage)
    if "relative_file_paths" not in doc:
        raise ValueError("录包缺少分片清单")
    bag_info(stage, (doc, files))
    for f in files:
        with open_recording(f) as db:
            if db.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
                raise ValueError("录包损坏")
            for table in ("topics", "messages"):
                if db.execute(
                    "SELECT type FROM sqlite_master WHERE name=?", (table,)
                ).fetchone() != ("table",):
                    raise ValueError("录包缺少消息表")
            db.execute(
                "SELECT m.timestamp,m.id,t.name,t.type,t.serialization_format,length(m.data) FROM messages m JOIN topics t ON t.id=m.topic_id LIMIT 1"
            ).fetchone()
    return files


def messages(db, topics, *, insertion_order=False):
    """Replay in arrival order. Audits use insertion order to detect clock reversals."""
    names = tuple(topics)
    placeholders = ",".join("?" for _ in names)
    order = "m.id" if insertion_order else "m.timestamp, m.id"
    return db.execute(f"""SELECT t.name, t.type, t.serialization_format, m.timestamp, m.data
                          FROM messages m JOIN topics t ON t.id=m.topic_id
                          WHERE t.name IN ({placeholders}) ORDER BY {order}""", names)


def catalog(root, limit):
    recordings = []
    for folder in root.glob("*"):
        if not valid_dataset(folder.name) or folder.resolve() != root.resolve()/folder.name:
            continue
        try:
            info = bag_info(folder)
            recordings.append(dict(name=folder.name, seconds=info["seconds"], count=info["count"], created=info["created"]))
        except (OSError, ValueError):
            continue
    recordings.sort(key=lambda item: (item["created"], item["name"]), reverse=True)
    return recordings[:limit]
