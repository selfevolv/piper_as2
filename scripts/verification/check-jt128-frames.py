"""Read-only JT128 startup and ground audit. No ROS graph or robot connection."""
import argparse
import json
from pathlib import Path
import sqlite3
import sys

import numpy as np
from rosbags.typesys import Stores, get_typestore

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT/'workstation')]
from onboard.mapping.localization.nav_reference import Reference, gravity_frame, quaternion
from onboard.mapping.localization.nav_sensors import rigid, yaw
from perception.lidar.cloud import point_fields


def angle(a, b):
    return float(np.degrees(np.arctan2(np.linalg.norm(np.cross(a, b)), a @ b)))


def samples(db, ros, kind, limit, start):
    topics = db.execute('SELECT id FROM topics WHERE type=?', ('sensor_msgs/msg/'+kind,)).fetchall()
    if len(topics) != 1:
        raise ValueError('Expected one '+kind+' topic')
    sql = 'SELECT data FROM messages WHERE topic_id=? AND timestamp>=? ORDER BY id LIMIT ?'
    for raw, in db.execute(sql, (topics[0][0], start, limit)):
        m = ros.deserialize_cdr(raw, 'sensor_msgs/msg/'+kind)
        if m.header.frame_id != 'hesai_lidar':
            raise ValueError('Expected raw hesai_lidar frame')
        yield m


def floor(points, axis, height):
    # Fit only nearby ground, with symmetric trimming about the current plane.
    radius = np.linalg.norm(points, axis=1)
    points = points[(radius > .55) & (radius < 3.)]
    for width in (.15, .08, .05, .04):
        subset = points[np.abs(points @ axis + height) < width]
        if len(subset) < 3 or np.linalg.matrix_rank(subset - subset.mean(0)) < 2:
            raise ValueError('Insufficient floor support')
        values, vectors = np.linalg.eigh(np.cov(subset.T))
        normal = vectors[:, 0]
        axis = normal if normal @ axis > 0 else -normal
        height = -float(subset.mean(0) @ axis)
    return axis, height, len(subset), float(np.sqrt(max(0., values[0])))


def window(rows):
    ref = Reference()
    for stamp, a, w in rows:
        ref.imu(a, w, stamp)
    q = ref.quality()
    frame = ref.freeze()
    if frame is None:
        raise ValueError('Undefined gravity reference')
    return frame[2, :3], q


def audit(db, mount, offset=0.):
    ros = get_typestore(Stores.ROS2_HUMBLE)
    start = db.execute('SELECT min(timestamp) FROM messages').fetchone()[0] + round(offset*1e9)
    data = []
    for m in samples(db, ros, 'Imu', 400, start):
        a, w, t = m.linear_acceleration, m.angular_velocity, m.header.stamp
        data.append((t.sec+t.nanosec*1e-9, np.array([a.x,a.y,a.z]), [w.x,w.y,w.z]))
    if len(data) != 400:
        raise ValueError('Need 400 IMU samples')
    up, quality = window(data[:100])
    held, checks = zip(*(window(data[i:i+100]) for i in (100, 200, 300)))
    independent = np.mean(held, axis=0)
    result = dict(start=quality, validation=list(checks),
                  first20_vs_later_deg=angle(window(data[:20])[0], independent),
                  first100_vs_later_deg=angle(up, independent))
    dt = np.diff([t for t, _, _ in data])
    result['continuous'] = bool(np.all((dt > 0) & (dt < .01)))
    if not result['continuous'] or not quality['quiet'] or not all(q['quiet'] for q in checks):
        return result
    transform = rigid(mount)
    planes = []
    for m in samples(db, ros, 'PointCloud2', 20, start):
        t = m.header.stamp
        if not data[0][0] <= t.sec+t.nanosec*1e-9 <= data[-1][0]:
            continue
        fields = point_fields(m)
        xyz = np.column_stack([fields[k].ravel()[::4] for k in 'xyz'])
        planes.append(floor(xyz, up, mount[2]))
    if len(planes) < 4:
        raise ValueError('Need overlapping scans')
    train, test = planes[::2], planes[1::2]
    normal = np.median([v for v, *_ in train], axis=0)
    normal /= np.linalg.norm(normal)
    h = float(np.median([p[1] for p in train]))
    # Preserve measured planar x/y and yaw. Effective sensor-to-floor pose only.
    heading = yaw(transform)
    rot = rigid([0,0,0,0,0,np.sin(heading/2),np.cos(heading/2)]) @ gravity_frame(normal)
    def residual(axis, z):
        return dict(tilt_deg=float(np.median([angle(axis,p[0]) for p in test])),
                    height_mm=float(np.median([abs(z-p[1])*1000 for p in test])))
    result.update(scans=len(planes), ground_points_min=min(p[2] for p in planes),
                  plane_rms_mm=float(np.median([p[3] for p in planes])*1000),
                  gravity_to_floor_deg=angle(up, normal), configured=residual(transform[2,:3],mount[2]),
                  fitted=residual(normal,h), effective_floor_pose=[*mount[:2],h,*quaternion(rot)])
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bag', type=Path)
    parser.add_argument('--offset', type=float, default=0., help='seconds from bag start')
    parser.add_argument('--mount', type=float, nargs=7, required=True, help='x y z qx qy qz qw')
    args = parser.parse_args()
    with sqlite3.connect(args.bag.resolve().as_uri()+'?mode=ro&immutable=1', uri=True) as db:
        print(json.dumps(audit(db, args.mount, args.offset), indent=2, allow_nan=False))
