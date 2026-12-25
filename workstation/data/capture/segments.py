"""Lossless local rosbag2 splitting with verification across segment boundaries."""
from contextlib import ExitStack
import hashlib
import json
import shutil
import struct
from rosbags.rosbag2 import Reader, Writer

from data.quality.bag_quality import Timeline, CLOUD_TOPIC, IMU_TOPIC
from communication.dds.schema import ROS
from data.library.resource_store import RESERVE


def fingerprint(h, c, t, raw):
    h.update(json.dumps([c.topic, c.msgtype], separators=(",", ":")).encode())
    h.update(struct.pack("<qQ", t, len(raw)))
    h.update(raw)


def verify(folder, manifest=None):
    if manifest is None:
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
    if not manifest["parts"]:
        raise ValueError("empty capture")
    timing = Timeline()
    previous = None
    whole = hashlib.sha256()
    for i, part in enumerate(manifest["parts"]):
        name = f"part-{i:05d}"
        path = folder / name
        if part["name"] != name or path.resolve().parent != folder.resolve():
            raise ValueError("invalid segment")
        count = size = 0
        h = hashlib.sha256()
        with Reader(path) as reader:
            for c, t, raw in reader.messages():
                if previous is not None and t < previous:
                    raise ValueError("recording clock regressed")
                if not count and t != part["first_ns"]:
                    raise ValueError("incorrect boundary")
                previous = t
                count += 1
                size += len(raw)
                fingerprint(h, c, t, raw)
                fingerprint(whole, c, t, raw)
                if c.topic in (CLOUD_TOPIC, IMU_TOPIC):
                    timing.add(c.topic, t, ROS.deserialize_cdr(raw, c.msgtype))
        if (not count or count != part["count"] or previous != part["last_ns"]
                or size != part["cdr_bytes"] or h.hexdigest() != part["sha256"]):
            raise ValueError("segment mismatch: " + name)
    if whole.hexdigest() != manifest["sha256"]:
        raise ValueError("reassembly mismatch")
    q = timing.report()
    return dict(integrity="ok", segments=len(manifest["parts"]), continuous=q["continuous"],
                covered=q["covered"], cloud=q["cloud"]["count"], imu=q["imu"]["count"],
                cloud_device=q["cloud"]["device"], imu_device=q["imu"]["device"])


def split(source, dest, max_bytes, duration_ns):
    if source.resolve() == dest.resolve() or source.resolve() in dest.resolve().parents:
        raise ValueError("output must be separate from original")
    if min(max_bytes, duration_ns) <= 0:
        raise ValueError("positive segment limits required")
    parts = []
    total = hashlib.sha256()
    with Reader(source) as bag, ExitStack() as active:
        dest.mkdir(parents=True, exist_ok=False)
        current = None
        for c, t, raw in bag.messages():
            if len(raw) > max_bytes or c.ext.serialization_format != "cdr":
                raise ValueError("oversized or non-CDR message")
            if (current is None or t - current["first_ns"] >= duration_ns
                    or current["cdr_bytes"] + len(raw) > max_bytes):
                active.close()
                if shutil.disk_usage(dest).free < RESERVE + 2*max_bytes:
                    raise ValueError("insufficient space, keep 1 GiB reserve")
                current = dict(name=f"part-{len(parts):05d}", first_ns=t, count=0, cdr_bytes=0)
                parts.append(current)
                writer = active.enter_context(Writer(dest / current["name"], version=8))
                channels, digest = {}, hashlib.sha256()
            if c.id not in channels:
                channels[c.id] = writer.add_connection(
                    c.topic, c.msgtype, msgdef=c.msgdef.data, rihs01=c.digest,
                    offered_qos_profiles=c.ext.offered_qos_profiles)
            writer.write(channels[c.id], t, raw)
            fingerprint(digest, c, t, raw)
            fingerprint(total, c, t, raw)
            current.update(last_ns=t, count=current["count"]+1, sha256=digest.hexdigest(),
                           cdr_bytes=current["cdr_bytes"] + len(raw))
        if sum(p["count"] for p in parts) != bag.message_count:
            raise ValueError("incomplete source")
    manifest = dict(schema=1, parts=parts, sha256=total.hexdigest())
    manifest["summary"] = verify(dest, manifest)
    with (dest / "manifest.json").open("x", encoding="utf8") as f:
        json.dump(manifest, f, indent=2)
    return manifest["summary"]
