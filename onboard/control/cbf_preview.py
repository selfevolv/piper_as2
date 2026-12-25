"""Read-only CBF diagnostics. No motion publisher, goal client or drive authority."""
import json
import re
import time

import numpy as np
from cbf import filter_velocity, scan_points


PROBES = {"forward": (.2, 0., 0.), "back": (-.2, 0., 0.),
          "left": (0., .2, 0.), "right": (0., -.2, 0.),
          "ccw": (0., 0., .5), "cw": (0., 0., -.5)}


def evaluate(scan, preview):
    points = scan_points(scan, frame="base_footprint")
    if not len(points) or len(points) > 180:
        raise ValueError("unexpected scan size")
    stamp = scan.header.stamp
    data = dict(stamp=stamp.sec*10**9 + stamp.nanosec,
                xy=np.round(points*10000).astype(int).tolist())
    if preview:
        data["manual"] = {key: filter_velocity(v, points) for key, v in PROBES.items()}
    return data


def main():
    import rclpy
    from rclpy.qos import qos_profile_sensor_data
    from sensor_msgs.msg import LaserScan
    from std_msgs.msg import String

    rclpy.init()
    node = rclpy.create_node("as2_cbf_preview")
    reports = node.create_publisher(String, "/uslam/server_log", 5)
    latest = None
    last = 0.
    waiting = {}

    def observe(scan):
        nonlocal latest
        # The deskew adapter timestamps the scan at Orin receipt. Account
        # for TF and projection latency before measuring time in this cache.
        t = scan.header.stamp
        delay = (time.time_ns() - (t.sec*10**9 + t.nanosec))*1e-9
        latest = scan, time.monotonic() - max(0., delay)
        now = time.monotonic()
        for key, start in waiting.items():
            if now-start <= .3:
                reply(key, False, now-start)
        waiting.clear()

    def query(msg):
        nonlocal last
        now = time.monotonic()
        if now-last < .04 or len(msg.data) > 64:
            return
        try:
            text = json.loads(msg.data) if msg.data.startswith('"') else msg.data
            match = re.fullmatch(r"as2cbf/(scan|next|preview)/([0-9a-f]{32})", text)
        except (ValueError, TypeError):
            return
        if not match:
            return
        last = now
        if match[1] == "next":
            # Never block the executor that delivers the requested scan.
            for key in list(waiting):
                if now-waiting[key] > .3:
                    del waiting[key]
            waiting[match[2]] = now
            return
        reply(match[2], match[1] == "preview", 0.)

    def reply(key, preview, waited):
        try:
            if latest is None or time.monotonic()-latest[1] > 1.:
                raise ValueError("scan unavailable")
            result = evaluate(latest[0], preview)
            result["age"] = time.monotonic()-latest[1]
            result["waited"] = waited
        except (ValueError, ArithmeticError, np.linalg.LinAlgError) as exc:
            result = {"error": str(exc)}
        reports.publish(String(data="AS2CBF "+json.dumps(dict(id=key, **result),
                                                        separators=(",", ":"), allow_nan=False)))

    node.create_subscription(LaserScan, "/scan", observe, qos_profile_sensor_data)
    node.create_subscription(String, "/uslam/client_command", query, qos_profile_sensor_data)
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
