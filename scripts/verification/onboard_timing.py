"""Compare elapsed bag and device time in one completed onboard ROS 2 SQLite file."""
import argparse
import json
from pathlib import Path
import sqlite3
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "workstation"))
from data.quality.bag_quality import CLOUD_TOPIC, IMU_TOPIC, timing_rows

# Match the input limits in onboard/mapping/fastlio/lio_session.py.
STREAMS = {
    CLOUD_TOPIC: ("PointCloud2", 150_000_000),
    IMU_TOPIC: ("Imu", 20_000_000),
}


def summarize(rows, gap_limit):
    if len(rows) < 2:
        raise ValueError("need at least two samples per stream")
    arrival, device = np.asarray(rows, dtype=np.int64).T
    received, steps = np.diff(arrival), np.diff(device)
    gaps = np.count_nonzero(steps > gap_limit)
    reversals = np.count_nonzero(steps <= 0)
    receive_reversals = np.count_nonzero(received < 0)
    elapsed, span = (int(last)-int(first) for first, last in zip(rows[0], rows[-1]))
    valid = not (reversals or receive_reversals) and elapsed > 0
    if valid:
        excess = received - steps
        worst = excess.argmax()
        lag = (arrival-arrival[0]) - (device-device[0])
        late = np.flatnonzero(lag >= 10**9)
        first_second = float(arrival[late[0]] - arrival[0])/1e9 if late.size else None
    return dict(samples=len(rows), bag_s=elapsed/1e9, device_s=span/1e9,
                device_gaps=gaps, device_nonincreasing=reversals, bag_backwards=receive_reversals,
                elapsed_difference_s=(elapsed-span)/1e9 if valid else None,
                first_plus_one_s_at_bag_s=first_second if valid else None,
                largest_step_excess_ms=float(excess[worst])/1e6 if valid else None,
                largest_step_at_bag_s=float(arrival[worst+1]-arrival[0])/1e9 if valid else None)


def analyze(path):
    streams = {name: [] for name in STREAMS}
    for name, received, stamp in timing_rows([path], little_endian_only=True):
        streams[name].append((received, stamp))
    return {name: summarize(rows, STREAMS[name][1]) for name, rows in streams.items()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    try:
        print(json.dumps(analyze(parser.parse_args().file), indent=2))
    except (sqlite3.Error, ValueError, OSError) as error:
        parser.error(str(error))
