"""Passive factory-to-SCAN timing on Orin. Record metadata only, never point data."""
import argparse
from bisect import bisect_left
import json
import math
from pathlib import Path
import subprocess
import sys
import time


def ns(stamp):
    return stamp.sec * 10**9 + stamp.nanosec


def observe(side, seconds, output):
    import rclpy
    from rclpy.qos import qos_profile_sensor_data as qos
    from sensor_msgs.msg import PointCloud2

    rows = {}
    rclpy.init()
    node = rclpy.create_node('scan_latency_' + side, enable_rosout=False, start_parameter_services=False)

    def listen(topic, kind, key):
        def receive(msg):
            received = time.time_ns()
            header = msg if key in ('height', 'fused') else msg.header
            source = ns(msg.time_ref) if key == 'ref' else None
            rows.setdefault(key, []).append((ns(header.stamp), received, source))
        node.create_subscription(kind, topic, receive, qos)

    if side == 'vendor':
        from geometry_msgs.msg import PoseStamped
        from unitree_go.msg import SportModeState
        listen('/utlidar/cloud_deskewed', PointCloud2, 'vendor')
        listen('/utlidar/robot_pose', PoseStamped, 'pose')
        listen('/odommodestate', SportModeState, 'height')
    else:
        from nav_msgs.msg import Odometry
        from sensor_msgs.msg import LaserScan, TimeReference
        from std_msgs.msg import Header
        from tf2_msgs.msg import TFMessage

        def transforms(msg):
            received = time.time_ns()
            for tf in msg.transforms:
                if tf.child_frame_id in ('body', 'base_footprint'):
                    rows.setdefault(tf.child_frame_id, []).append(
                        (ns(tf.header.stamp), received, tf.header.frame_id))
        node.create_subscription(TFMessage, '/tf', transforms, qos)
        listen('/as2_nav/deskew_time', TimeReference, 'ref')
        listen('/as2_nav/deskew_pose', Odometry, 'deskew_pose')
        listen('/as2_nav/deskew_body', PointCloud2, 'body_cloud')
        listen('/scan', LaserScan, 'scan')
        listen('/as2_scan/sensor_pose', Odometry, 'sensor')
        listen('/as2_scan/cloud', PointCloud2, 'cloud')
        listen('/as2_scan/fused', Header, 'fused')
    end = time.monotonic() + seconds
    try:
        while time.monotonic() < end:
            rclpy.spin_once(node, timeout_sec=.1)
    finally:
        node.destroy_node()
        rclpy.shutdown()
        output.write_text(json.dumps(rows))


def stages(rows):
    # Source stamps and Orin stamps are different clocks. Only deskew_time
    # establishes their correspondence. Retain the first observed delivery.
    rx = {}
    for topic, samples in rows.items():
        rx[topic] = {}
        for stamp, received, _ in samples:
            rx[topic].setdefault(stamp, received)
    poses = sorted(rx['pose'].keys() & rx['height'].keys())
    transforms = [sorted(rx.get(key, {})) for key in ('body', 'base_footprint')]
    for stamp, _, source in rows['ref']:
        if not poses or not poses[0] <= source <= poses[-1] or source not in rx['vendor']:
            continue
        if any(stamp not in rx[k] for k in ('deskew_pose', 'body_cloud', 'scan', 'cloud')):
            continue
        upper = poses[bisect_left(poses, source)]
        vendor = rx['vendor'][source]
        ready = max(vendor, rx['pose'][upper], rx['height'][upper])
        paired = max(rx[k][stamp] for k in ('ref', 'deskew_pose', 'body_cloud'))
        scan, cloud = rx['scan'][stamp], rx['cloud'][stamp]
        sample = dict(source_to_vendor=vendor-stamp, pose_wait=ready-vendor,
                      bridge=paired-ready, perception=scan-paired, scan_to_cloud=cloud-scan,
                      vendor_to_cloud=cloud-vendor, source_to_cloud=cloud-stamp)
        # Estimate TF availability at the observer. Cross-topic delivery order
        # may differ from the perception process, so keep signed residuals.
        if all(times and times[0] <= stamp <= times[-1] for times in transforms):
            tf_ready = max(rx[key][times[bisect_left(times, stamp)]]
                           for key, times in zip(('body', 'base_footprint'), transforms))
            sample.update(tf_wait=max(0, tf_ready-paired), after_tf=scan-max(tf_ready, paired))
        if stamp in rx.get('fused', {}):
            sample.update(cloud_to_fused=rx['fused'][stamp]-cloud,
                          source_to_fused=rx['fused'][stamp]-stamp)
        if stamp in rx.get('sensor', {}):
            sample.update(scan_to_sensor=rx['sensor'][stamp]-scan,
                          sensor_to_cloud=cloud-rx['sensor'][stamp])
        yield sample


def summarize(folder):
    # Importing NumPy can start a BLAS thread pool on the Orin and stall
    # concurrent navigation even when the probe only computes percentiles.
    from statistics import median, quantiles
    rows = {k: v for name in ('v', 'n') for k, v in json.loads((folder/name).read_text()).items()}
    print('Observed:', {k: len(v) for k, v in rows.items()})
    missing = {'pose', 'height', 'vendor', 'ref', 'deskew_pose', 'body_cloud', 'scan', 'cloud'} - rows.keys()
    if missing:
        raise SystemExit('Missing streams: ' + ', '.join(sorted(missing)))
    samples = list(stages(rows))
    if not samples:
        raise SystemExit('No matching factory and SCAN frames')
    print('Milliseconds             count     mean      p50      p95')
    for key in dict.fromkeys(k for sample in samples for k in sample):
        x = [s[key]/1e6 for s in samples if key in s]
        p95 = quantiles(x, n=20, method='inclusive')[-1] if len(x) > 1 else x[0]
        print(f'{key:24} {len(x):5} {sum(x)/len(x):8.2f} {median(x):8.2f} {p95:8.2f}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--seconds', type=float, help='Collect a new trace, otherwise analyze existing files')
    parser.add_argument('--side', choices=['vendor', 'nav'], help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.seconds is not None and (not math.isfinite(args.seconds) or args.seconds <= 0):
        parser.error('--seconds must be finite and positive')
    if args.side and args.seconds is None:
        parser.error('--side requires --seconds')
    if args.side:
        observe(args.side, args.seconds, args.folder / args.side[0])
        sys.exit()
    if args.seconds is not None:
        args.folder.mkdir()
        release = Path.home() / 'as2_platform/navigation-current'
        # Foxy and Lyrical must run in separate processes and DDS domains.
        vendor = """source /opt/ros/foxy/setup.bash
source ~/cyclonedds_ws/install/local_setup.bash
source ~/unitree_ros2/cyclonedds_ws/install/local_setup.bash
export ROS_DOMAIN_ID=0 RMW_IMPLEMENTATION=rmw_cyclonedds_cpp OPENBLAS_NUM_THREADS=1
export CYCLONEDDS_URI='<CycloneDDS><Domain><General><Interfaces><NetworkInterface address="192.168.123.18"/></Interfaces><AllowMulticast>spdp</AllowMulticast></General></Domain></CycloneDDS>'
exec /usr/bin/python3 -B "$@" """
        private = 'source ./lyrical-env.sh; exec python -B "$@"'
        cmd = [str(Path(__file__).resolve()), str(args.folder.resolve()), '--seconds', str(args.seconds), '--side']
        with subprocess.Popen(['bash', '-ec', vendor, 'probe', *cmd, 'vendor'], cwd=release) as proc:
            subprocess.run(['bash', '-ec', private, 'probe', *cmd, 'nav'], cwd=release, check=True)
            if proc.wait():
                raise SystemExit('Factory probe failed')
    summarize(args.folder)
