"""Read-only body-state and transform inventory for AS2 ROS 2 SQLite bags."""
import argparse
import json
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/"workstation"))
from data.library.bags import open_recording, messages
from communication.dds.schema import ROBOT, decode, ros_name
from data.capture.body_record import BODY_TOPICS


def inspect(path):
    topics = {t[2:]: ROBOT[t] for t in BODY_TOPICS | {"rt/tf", "rt/tf_static", "rt/joint_states"}}
    summary = {}
    edges = set()
    with open_recording(path, immutable=False) as db:
        for name, kind, fmt, arrival, raw in messages(db, topics, insertion_order=True):
            if fmt != "cdr" or kind != ros_name(topics[name]):
                raise ValueError("unexpected type for "+name)
            msg = decode(topics[name], raw)
            row = summary.setdefault(name, dict(samples=0, first_ns=arrival, last_ns=arrival,
                                                arrival_reversals=0, max_gap_ms=0))
            row["samples"] += 1
            row["arrival_reversals"] += arrival < row["last_ns"]
            row["max_gap_ms"] = max(row["max_gap_ms"], (arrival-row["last_ns"])/1e6)
            row["last_ns"] = arrival
            if name.endswith("/lowstate"):
                prev = row.get("last_tick")
                step = (msg.tick-prev) % 2**32 if prev is not None else 1
                row["tick_discontinuities"] = row.get("tick_discontinuities",0)+int(not 0 < step < 2**31)
                row["last_tick"] = msg.tick
                row["motor_slots"] = len(msg.motor_state)
                values = [v for motor in msg.motor_state for v in (motor.q, motor.dq)]
            elif name.endswith("/sportmodestate"):
                stamp = msg.stamp.sec*10**9+msg.stamp.nanosec
                invalid = stamp <= 0 or msg.stamp.nanosec >= 10**9
                row["invalid_stamps"] = row.get("invalid_stamps",0)+int(invalid)
                row["nonincreasing_stamps"] = row.get("nonincreasing_stamps",0)+int(
                    "last_stamp" in row and stamp <= row["last_stamp"])
                row["last_stamp"] = stamp
                row["nonzero_force_samples"] = row.get("nonzero_force_samples",0)+int(any(msg.foot_force))
                values = [*msg.position, *msg.velocity, *msg.foot_position_body, *msg.foot_speed_body]
            elif name == "/joint_states":
                row["joints"] = len(msg.name)
                continue
            else:
                for tf in msg.transforms:
                    edges.add((name,tf.header.frame_id,tf.child_frame_id))
                continue
            imu = msg.imu_state
            values.extend([*imu.accelerometer, *imu.gyroscope, *imu.quaternion])
            valid = all(map(math.isfinite, values)) and .9 <= sum(x*x for x in imu.quaternion) <= 1.1
            row["invalid_state"] = row.get("invalid_state",0)+int(not valid)
    for row in summary.values():
        dt = row["last_ns"]-row["first_ns"]
        row["arrival_hz"] = (row["samples"]-1)*1e9/dt if dt > 0 else None
    missing = [key for key in ("lowstate", "sportmodestate")
               if not any(t.endswith("/"+key) for t in summary)]
    return dict(streams=summary, missing=missing, transforms=sorted(edges), clock_alignment_verified=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("db3", type=Path)
    print(json.dumps(inspect(parser.parse_args().db3), indent=2))
