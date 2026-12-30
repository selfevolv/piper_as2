"""Verify RTAB-Map trajectory times against the original recording."""
from itertools import islice
from rosbags.rosbag2 import Reader, ReaderError
import re

import numpy as np

from data.quality.bag_quality import header_time, timestamps
from data.library.resource_store import find
from data.library.bags import BAG, bag_files
from communication.dds.schema import CLOUD, ROBOT, decode, ros_name


def segments(rows):
    """Use the sensor clock, never join separate bursts by arrival time."""
    groups = []
    for row in rows:
        if not groups or not 0 < row[1] - groups[-1][-1][1] <= .55:
            groups.append([])
        groups[-1].append(row)
    return max(groups, key=len, default=[])


def scan_end(header, times):
    # JT128 may keep device uptime in the points after the header is retimed.
    # The header anchors the first return in the trajectory clock.
    duration = float(times.flat[-1]) - float(times.flat[0])
    if not np.isfinite(duration) or duration < 0:
        raise ValueError("点云帧内时间异常")
    sec, ns = header
    return sec + ns / 1e9 + duration


def bag_scans(name):
    # Stream the chosen segment. Unlike browser playback this does not cache the bag in RAM.
    if not isinstance(name, str) or not re.fullmatch(BAG, name):
        raise ValueError("请选择本地录包")
    folder = find("recordings", name)
    bag_files(folder)  # Reject missing or redirected shards before opening the reader.
    try:
        with Reader(folder) as bag:
            def channels(topic):
                return [c for c in bag.connections if c.topic == topic[2:]
                        and c.msgtype == ros_name(ROBOT[topic]) and c.ext.serialization_format == "cdr"]

            clouds = channels(CLOUD)
            if not clouds:
                raise ValueError("此录包没有雷达点云")
            rows = []
            for i, (_, arrival, raw) in enumerate(bag.messages(connections=clouds)):
                sec, ns = header_time(raw)
                rows.append((i, sec + ns / 1e9, arrival))
            part = segments(rows)
            if len(part) < 3:
                raise ValueError("缺少连续点云，至少需要 3 帧")
            scans = islice(bag.messages(connections=clouds), part[0][0], part[-1][0]+1)
            for _, _, raw in scans:
                cloud = decode(ROBOT[CLOUD], raw)
                # FAST-LIO stamps odometry at the final JT128 return, not the scan header.
                stamp = scan_end(header_time(raw), timestamps(cloud))
                yield stamp, len(rows)
    except ReaderError as exc:
        raise ValueError("无法读取 ROS 2 录包") from exc
