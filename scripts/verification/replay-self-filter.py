"""Read-only scan comparison. Use .venvs/dds310 for SQLite rosbag2 input."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sqlite3
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT/'workstation')]
from onboard.perception.lidar.nav_perception import filter_echoes, load_echo_mask, navigation_scan
from onboard.perception.body.nav_self_filter import JointHistory, Model
from onboard.mapping.localization.nav_sensors import rigid


def bag_frames(db, history, footprint, snapshot):
    from perception.lidar.cloud import point_fields
    from communication.dds.schema import ROS, hg
    topics = {name: (i, kind) for i, name, kind in db.execute('SELECT id,name,type FROM topics')}
    name = '/cloud_registered_body' if '/cloud_registered_body' in topics else '/utlidar/cloud_livox_mid360'
    cloud, kind = topics[name]
    deskewed = name == '/cloud_registered_body'
    sql = 'SELECT timestamp,data FROM messages WHERE topic_id=? ORDER BY timestamp,id'
    if snapshot is None:
        if '/lf/lowstate' not in topics or topics['/lf/lowstate'][1] != 'unitree_hg/msg/LowState':
            raise ValueError('No HG /lf/lowstate. A static comparison requires --snapshot.')
        joints = iter(db.execute(sql, (topics['/lf/lowstate'][0],)))
    for received, raw in db.execute(sql, (cloud,)):
        msg = ROS.deserialize_cdr(raw, kind)
        expected = ('body',) if deskewed else ('hesai_lidar', 'utlidar_lidar')
        if msg.header.frame_id.lstrip('/') not in expected:
            raise ValueError('Unexpected point cloud coordinate frame')
        # Native raw lidar stamps may be in a different epoch from the bag.
        t = msg.header.stamp
        stamp = t.sec*10**9+t.nanosec if deskewed else received
        if snapshot is None:
            while not history.samples or history.samples[-1][0] < stamp:
                row = next(joints, None)
                if row is None:
                    break
                state = hg.LowState_.deserialize(row[1])
                history.add(row[0], [m.q for m in state.motor_state[:12]])
        fields = point_fields(msg)
        points = np.column_stack([fields[k].ravel() for k in 'xyz'])
        yield stamp, points, footprint, 'deskewed_header' if deskewed else 'raw_receipt'


def archived_frames(data, history, snapshot):
    # Stored body clouds and base_footprint<-body transforms keyed by stamp in ns.
    if snapshot is None:
        joints = iter(zip(data['joint_ns'], data['joint_q'], strict=True))
    for stamp in sorted(int(k[1:]) for k in data if k.startswith('b') and k[1:].isdigit()):
        if snapshot is None:
            while not history.samples or history.samples[-1][0] < stamp:
                row = next(joints, None)
                if row is None:
                    break
                history.add(int(row[0]), row[1])
        yield stamp, data[f'b{stamp}'], rigid(data[f't{stamp}']), 'deskewed_header'


def compare(frames, history, mask, snapshot):
    stats = Counter(frames=0, active=0, removed=0, changed_bins=0, emptied_bins=0)
    links = Counter()
    if snapshot is not None:
        history.add(0, snapshot)
        if not history.samples:
            raise ValueError('Invalid joint snapshot')
    for stamp, points, footprint, clock in frames:
        stats['frames'] += 1
        points = points[np.isfinite(points).all(axis=1)]
        baseline = filter_echoes(points, mask)
        stats['fixed_removed'] += len(points)-len(baseline)
        stats['baseline_points'] += len(baseline)
        if snapshot is None:
            filtered, status = history.filter(baseline, stamp, links)
            stats['active'] += int(status['active'])
        else:
            filtered = history.model.filter(baseline, snapshot, links)
        stats['removed'] += len(baseline)-len(filtered)
        if len(baseline) != len(filtered):
            before = navigation_scan(baseline, footprint)['ranges']
            after = navigation_scan(filtered, footprint)['ranges']
            stats['changed_bins'] += int(np.count_nonzero(before != after))
            stats['emptied_bins'] += int(np.count_nonzero(np.isfinite(before) & np.isinf(after)))
    if not stats['frames']:
        raise ValueError('No point clouds')
    if snapshot is not None:
        del stats['active']
    return dict(mode='snapshot' if snapshot is not None else 'interpolated',
                clock=clock, links=links, **stats)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('record', type=Path)
    p.add_argument('release', type=Path)
    p.add_argument('--snapshot', type=float, nargs=12)
    p.add_argument('--footprint', type=float, nargs=7, help='Fixed projection transform for DB3 only')
    args = p.parse_args()
    root = args.release
    mount = rigid(json.loads((root/'base_link_from_jt128.json').read_bytes()))
    history = JointHistory(Model(root/'as2.urdf', mount))
    mask = load_echo_mask(root)
    if args.record.suffix == '.npz':
        with np.load(args.record, allow_pickle=False) as data:
            result = compare(archived_frames(data, history, args.snapshot), history, mask, args.snapshot)
    else:
        if not args.footprint:
            p.error('DB3 requires --footprint xyz xyzw for scan projection')
        with sqlite3.connect(args.record.resolve().as_uri()+'?mode=ro', uri=True) as db:
            frames = bag_frames(db, history, rigid(args.footprint), args.snapshot)
            result = compare(frames, history, mask, args.snapshot)
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
