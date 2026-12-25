"""Offline continuity checks for the AS2 LiDAR pair. No transport or replay publisher."""
from bisect import bisect_left, bisect_right
from collections import Counter
import struct
import numpy as np
from data.library.bags import open_recording
from perception.lidar.cloud import field_values

CLOUD_TOPIC = "/utlidar/cloud_livox_mid360"
IMU_TOPIC = "/utlidar/imu_livox_mid360"
# Screening limits for these samples, independent of the live dashboard's alarm policy.
LIMIT_MS = {"cloud": 250, "imu": 20}


def header_time(raw):
    """Read only the ROS Header stamp, without decoding the point payload."""
    if len(raw) < 12 or raw[:2] not in (b"\0\1", b"\0\0"):
        raise ValueError("不支持的点云消息编码")
    sec, ns = struct.unpack_from("<iI" if raw[1] else ">iI", raw, 4)
    if sec < 0 or ns >= 10**9:
        raise ValueError("点云时间戳无效")
    return sec, ns


def timing_rows(paths, *, little_endian_only=False):
    """Keep insertion order across shards so clock reversals remain visible."""
    sql = """SELECT t.name,t.type,t.serialization_format,m.timestamp,substr(m.data,1,12)
             FROM messages m JOIN topics t ON m.topic_id=t.id
             WHERE t.name IN (?,?) ORDER BY m.id"""
    types = {CLOUD_TOPIC: "sensor_msgs/msg/PointCloud2", IMU_TOPIC: "sensor_msgs/msg/Imu"}
    for path in paths:
        with open_recording(path, immutable=False) as db:
            for name, kind, fmt, arrival, raw in db.execute(sql, tuple(types)):
                if kind != types[name] or fmt != "cdr" or not isinstance(raw, bytes):
                    raise ValueError(f"{name}: invalid type or CDR header")
                if not isinstance(arrival, int) or (little_endian_only and raw[:2] != b"\0\1"):
                    raise ValueError(f"{name}: invalid timestamp or encoding")
                sec, ns = header_time(raw)
                yield name, arrival, sec*10**9 + ns


def timestamps(msg):
    fields = [f for f in msg.fields if f.name == "timestamp"]
    if len(fields) != 1:
        raise ValueError("timestamp_missing_or_ambiguous")
    f = fields[0]
    if f.datatype != 8 or f.count != 1 or not 0 <= f.offset <= msg.point_step - 8:
        raise ValueError("timestamp_layout")
    if not msg.height or not msg.width or msg.row_step < msg.width * msg.point_step:
        raise ValueError("empty_or_short_row")
    if len(msg.data) != msg.height * msg.row_step:
        raise ValueError("invalid_cloud_length")
    values = field_values(msg, f)
    if not np.isfinite(values).all() or np.max(np.abs(values)) > 1e10:
        raise ValueError("timestamp_invalid_seconds")
    return values


def intervals(rows, key, limit):
    gaps = []
    counts = Counter()
    previous = None
    for row in rows:
        stamp = row[key]
        gap = None
        if stamp is not None and previous is not None:
            gap = (stamp - previous) / 1e6
            gaps.append(gap)
            reason = ("backwards" if gap < 0 else "duplicate" if gap == 0 else
                      "gap" if gap > limit else None)
            if reason:
                counts[reason] += 1
                row["issues"].append(key[:-3] + "_" + reason)
        row[key[:-3] + "_delta_ms"] = gap
        previous = stamp
    return dict(max_gap_ms=max(gaps, default=None), backwards=counts["backwards"],
                duplicates=counts["duplicate"], gaps=counts["gap"])


class Timeline:
    def __init__(self):
        self.rows = {"cloud": [], "imu": []}

    def add(self, topic, arrival, msg):
        kind = {CLOUD_TOPIC: "cloud", IMU_TOPIC: "imu"}.get(topic)
        if not kind:
            return
        rows = self.rows[kind]
        s = msg.header.stamp
        stamp = int(s.sec) * 10**9 + int(s.nanosec)
        issues = []
        if stamp <= 0 or not 0 <= s.nanosec < 10**9:
            issues.append("invalid_header")
            stamp = None
        row = dict(index=len(rows)+1, arrival_ns=int(arrival), device_ns=stamp, issues=issues)
        rows.append(row)
        if kind == "cloud":
            try:
                t = timestamps(msg)
                lo, hi = round(float(t.min()) * 1e9), round(float(t.max()) * 1e9)
                row["point_range_ns"] = [lo, hi]
                if stamp is None or abs(lo - stamp) > 250_000_000 or hi - lo > 250_000_000:
                    issues.append("point_clock_mismatch")
                if lo >= hi:
                    issues.append("point_time_flat")
            except ValueError as exc:
                issues.append(str(exc))

    def report(self):
        report = {}
        for kind, frames in self.rows.items():
            rows = [dict(r, issues=r["issues"].copy()) for r in frames]
            report[kind] = dict(count=len(rows), limit_ms=LIMIT_MS[kind],
                                device=intervals(rows, "device_ns", LIMIT_MS[kind]),
                                arrival=intervals(rows, "arrival_ns", LIMIT_MS[kind]), frames=rows)
        imu = sorted(r["device_ns"] for r in self.rows["imu"] if r["device_ns"] is not None)
        imu_gaps = np.diff(imu)
        covered = 0
        for row in report["cloud"]["frames"]:
            row["imu_covered"] = False
            if row.get("point_range_ns") and not any(
                    x.startswith(("point_", "invalid_header")) for x in row["issues"]):
                lo, hi = row["point_range_ns"]
                a, b = bisect_right(imu, lo)-1, bisect_left(imu, hi)
                row["imu_inside"] = bisect_right(imu, hi) - bisect_left(imu, lo)
                if a < 0 or b >= len(imu):
                    row["issues"].append("imu_unbracketed")
                else:
                    gap = float(imu_gaps[a:b].max(initial=0)) / 1e6
                    row["imu_max_delta_ms"] = gap
                    if gap > LIMIT_MS["imu"]:
                        row["issues"].append("imu_internal_gap")
                    else:
                        row["imu_covered"] = True
                        covered += 1
        report["covered"] = covered
        report["issues"] = [dict(stream=k, index=r["index"], reasons=r["issues"])
                            for k in self.rows for r in report[k]["frames"] if r["issues"]]
        report["sufficient"] = min(len(rows) for rows in self.rows.values()) >= 2
        report["continuous"] = report["sufficient"] and not any(
            reason for i in report["issues"] for reason in i["reasons"]
            if not reason.startswith("arrival_"))
        return report


def recording_timing(parts):
    """Stream timing summary shared by verified sync and map derivation."""
    streams = {CLOUD_TOPIC:"cloud", IMU_TOPIC:"imu"}
    report = {}
    for topic, arrival, stamp in timing_rows(parts):
        kind = streams[topic]
        stats = report.setdefault(kind,dict(first=stamp,arrival=arrival,count=0,gaps=0,max_ms=0))
        if stats["count"]:
            delta = (stamp - stats["last"])/1e6
            stats["gaps"] += int(not 0 < delta <= LIMIT_MS[kind])
            stats["max_ms"] = max(stats["max_ms"], round(delta,2))
        stats["last"] = stamp
        stats["count"] += 1
        stats["lag_ms"] = round(((arrival-stats["arrival"])-(stamp-stats["first"]))/1e6,2)
    if len(report) != 2 or any(s["count"] < 2 for s in report.values()):
        raise ValueError("缺少有效点云或 IMU 数据")
    return report
