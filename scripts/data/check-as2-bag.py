"""Offline integrity and timing check. Never republishes bag data."""

import sys, json, hashlib, argparse
from collections import Counter
from pathlib import Path
from rosbags.rosbag2 import Reader

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "workstation"))
from data.library.bags import open_recording
from communication.dds.schema import ROS
from data.quality.bag_quality import Timeline


def check(folder):
    for path in folder.glob("*.db3"):
        with open_recording(path, immutable=False) as db:
            if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise ValueError("SQLite integrity failure")
    counts = Counter()
    timing = Timeline()
    stamps = {}
    digest = hashlib.sha256()
    with Reader(folder) as bag:
        for c, arrival, raw in bag.messages():
            obj = ROS.deserialize_cdr(raw, c.msgtype)
            if hasattr(obj, "point_step") and len(obj.data) != obj.row_step * obj.height:
                raise ValueError("Invalid PointCloud2 payload")
            digest.update(raw)
            timing.add(c.topic, arrival, obj)
            counts[c.topic] += 1
            if hasattr(obj, "header"):
                s = obj.header.stamp
                stamp = [s.sec, s.nanosec, arrival, obj.header.frame_id]
                stamps.setdefault(c.topic, {"first": stamp})["last"] = stamp
        if not counts or sum(counts.values()) != bag.message_count:
            raise ValueError("Empty or inconsistent bag")
    return dict(counts=counts, stamps=stamps, cdr_sha256=digest.hexdigest(),
                integrity="ok", quality=timing.report())


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    print(json.dumps(check(p.parse_args().folder), ensure_ascii=False))
