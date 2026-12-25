"""Rebuild a leveled offline map and localize post-stop scans without integrating odometry drift."""

import os

os.environ["OPENBLAS_NUM_THREADS"] = "1"
import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys

import numpy as np
from scipy.spatial import cKDTree
from rosbags.rosbag2 import Reader

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "workstation"))
from mapping.registration.lio import CLOUD_TOPIC, messages, scan_layout, timestamps
from perception.lidar.cloud import cloud_xyz
from mapping.registration.local_map import encode_map, level_basis, read_reference_map, transform, pcl, register


def voxel(points, size):
    # The recorded experiment used a common grid origin across all scans.
    return pcl().voxel(points, size)


def floor_frame(points):
    """Fit a single lab floor below the sensor in the gravity-aligned input."""
    b = points[(points[:, 2] < -0.24) & (points[:, 2] > -0.48)]
    x = np.column_stack((b[:, :2], np.ones(len(b))))
    coeff = np.array([0, 0, -0.35])
    for _ in range(8):
        keep = abs(x @ coeff - b[:, 2]) < 0.055
        if keep.sum() < 200 or np.linalg.matrix_rank(x[keep]) < 3:
            raise ValueError("insufficient floor observations")
        coeff = np.linalg.lstsq(x[keep], b[keep, 2], rcond=None)[0]
    if np.linalg.norm(coeff[:2]) > 0.12 or keep.mean() < 0.55:
        raise ValueError("ambiguous floor")
    z = np.array([-coeff[0], -coeff[1], 1.0])
    frame = np.eye(4)
    frame[:3, :3] = level_basis(z / np.linalg.norm(z))
    frame[2, 3] = -coeff[2] * frame[2, 2]
    return frame


def fuse(scans, size):
    # Each scan has one vote per voxel regardless of return density.
    chunks = [voxel(p, size) for p in scans]
    points = np.vstack(chunks)
    _, ids, votes = np.unique(
        np.floor(points / size), axis=0, return_inverse=True, return_counts=True
    )
    means = np.column_stack([np.bincount(ids.ravel(), weights=x) / votes for x in points.T])
    return means[votes >= 2]


def multiscale(scans):
    fine = fuse(scans, 0.035)
    coarse = fuse(scans, 0.05)
    return np.vstack([fine, coarse[cKDTree(fine).query(coarse)[0] > 0.035]])


def validation(scans, size):
    train = [p for i, p in enumerate(scans) if i % 5 != 2]
    test = np.vstack(scans[2::5])
    level = floor_frame(np.vstack(train)) if size < 0.05 else np.eye(4)
    model = multiscale([transform(p, level) for p in train]) if size < 0.05 else fuse(train, size)
    d = cKDTree(model).query(transform(test, level))[0]
    return dict(
        voxel_m=size,
        points=len(model),
        held_out=len(scans[2::5]),
        median_mm=float(np.median(d) * 1000),
        p90_mm=float(np.percentile(d, 90) * 1000),
        within_5cm=float(np.mean(d < 0.05)),
    )


def load_walk(source, baseline):
    meta = json.loads((baseline / "trajectory.json").read_text())
    basis = np.array(meta["basis_from_camera_init"])
    scans, poses, stamps = [], [], []
    for row in meta["poses"]:
        stamp = row["stamp_ns"]
        p = np.load(source / f"{stamp}.npy", allow_pickle=False) @ basis.T
        pose = np.array(row["map_T_sensor"])
        d = np.linalg.norm(p - pose[:3, 3], axis=1)
        scans.append(p[(d > 0.5) & (d < 15)])
        stamps.append(stamp)
        poses.append(pose)
    return scans, np.array(poses), np.array(stamps)


def localize_tail(bag, model, seed, after, coarse):
    imu, results, failed, retries = [], [], [], []
    with Reader(bag) as reader:
        for topic, _, _, msg in messages(reader):
            stamp = msg.header.stamp.sec * 10**9 + msg.header.stamp.nanosec
            if topic != CLOUD_TOPIC:
                g, a = msg.angular_velocity, msg.linear_acceleration
                imu.append((stamp, g.x, g.y, g.z, a.x, a.y, a.z))
                continue
            scan_layout(msg)
            end = round(float(timestamps(msg).max()) * 1e9)
            if end <= after + 1000:
                continue
            p = cloud_xyz(msg, 12000)
            p = voxel(p[np.linalg.norm(p, axis=1) > 0.5], 0.06)
            try:
                pose, error, overlap = register(p, model, seed, iterations=90)
                results.append((end, pose, error, overlap))
            except ValueError as exc:
                retries.append(end)
                try:
                    init, _, _ = register(p, coarse, seed, iterations=90)
                    pose, error, overlap = register(p, model, init, iterations=90)
                    results.append((end, pose, error, overlap))
                except ValueError as retry_error:
                    if not results:
                        failed.append([end, str(exc), str(retry_error)])
                        continue
                    try:
                        # Re-estimate against current measurements, never copy the previous pose.
                        pose, error, overlap = register(p, model, results[-1][1], iterations=90)
                        results.append((end, pose, error, overlap))
                    except ValueError as final_error:
                        failed.append([end, str(exc), str(retry_error), str(final_error)])
    a = np.array(imu)
    if (
        len(a) < 100
        or not np.isfinite(a).all()
        or np.any(np.diff(a[:, 0]) <= 0)
        or np.diff(a[:, 0]).max() > 20e6
    ):
        raise ValueError("invalid IMU timeline")
    # Use angular velocity and acceleration to verify rest independently of map matching.
    windows = []
    for t in np.arange(after, a[-1, 0] - 1e9, 1e9):
        w = a[(a[:, 0] >= t) & (a[:, 0] < t + 1e9)]
        if len(w) < 180:
            raise ValueError("short IMU window")
        windows.append((np.linalg.norm(w[:, 1:4], axis=1).mean(), np.linalg.norm(w[:, 4:].std(0))))
    if not windows or np.max(windows, axis=0)[0] > 0.04 or np.max(windows, axis=0)[1] > 0.5:
        raise ValueError("tail is not consistently stationary")
    if not results or len(failed) > 0.05 * (len(results) + len(failed)):
        raise ValueError("poor stationary localization")
    return results, failed, retries, np.max(windows, axis=0).tolist()


def run(bag, source, baseline, output):
    output.mkdir()
    scans, poses, stamps = load_walk(source, baseline)
    quality = dict(before=validation(scans, 0.05), after=validation(scans, 0.035))
    print(quality, flush=True)
    level = floor_frame(np.vstack(scans))
    poses = level @ poses
    scans = [transform(p, level) for p in scans]
    model = multiscale(scans)
    if quality["after"]["p90_mm"] > quality["before"]["p90_mm"]:
        raise ValueError("held-out reconstruction degraded")
    reference = json.loads((baseline / "trajectory.json").read_text())
    coarse = transform(read_reference_map(baseline, reference), level)
    tail, failed, retries, rest = localize_tail(bag, model, poses[-1], stamps[-1], coarse)
    old = np.array(json.loads((source / "poses.json").read_text())["poses"])
    # FAST-LIO poses use camera_init. Convert before measuring motion in the floor frame.
    basis = np.array(
        json.loads((baseline / "trajectory.json").read_text())["basis_from_camera_init"]
    )
    old_xyz = transform(old[:, 1:4] @ basis.T, level)
    xyz = np.array([p[:3, 3] for _, p, _, _ in tail])
    accepted = np.array([t for t, _, _, _ in tail])
    # Scan-end conversion through floating-point seconds differs by a few ns.
    deltas = abs(accepted[:, None] - old[:, 0])
    indices = deltas.argmin(axis=1)
    old_xyz = old_xyz[indices]
    if np.max(deltas.min(axis=1)) > 1000 or np.any(np.diff(indices) <= 0):
        raise ValueError("recording and replay timestamps do not match")
    quality.update(
        static_scans=len(tail),
        rejected=failed,
        retries=retries,
        max_imu_window=rest,
        raw_extent_m=np.ptp(old_xyz, axis=0).tolist(),
        corrected_extent_m=np.ptp(xyz, axis=0).tolist(),
        raw_radius_m=float(np.linalg.norm(old_xyz - old_xyz[0], axis=1).max()),
        corrected_radius_m=float(np.linalg.norm(xyz - xyz[0], axis=1).max()),
        median_static_rmse_m=float(np.median([r[2] for r in tail])),
    )
    print(quality, flush=True)
    if quality["corrected_radius_m"] > 0.10:
        raise ValueError("unstable stationary pose")
    with (output / "drift.csv").open("x", newline="") as f:
        w = csv.writer(f)
        w.writerow(["stamp_ns", "old_x", "old_y", "old_z", "x", "y", "z", "rmse_m", "overlap"])
        for old_p, (t, p, e, o) in zip(old_xyz, tail):
            w.writerow([t, *old_p, *p[:3, 3], e, o])
    rows = [
        dict(stamp_ns=int(t), map_T_sensor=p.tolist(), stage="map", rmse_m=None, overlap=None)
        for t, p in zip(stamps, poses)
    ]
    rows += [
        dict(stamp_ns=t, map_T_sensor=p.tolist(), stage="localize", rmse_m=e, overlap=o)
        for t, p, e, o in tail
    ]
    raw = encode_map(model)
    meta = dict(
        method="fast_lio_icp",
        frame="floor",
        floor_from_level=level.tolist(),
        calibrated=False,
        map_scans=len(scans),
        localized=len(tail),
        poses=rows,
        map_points=len(model),
        map_sha256=hashlib.sha256(raw).hexdigest(),
    )
    (output / "map.ply").write_bytes(raw)
    (output / "trajectory.json").write_text(json.dumps(meta, allow_nan=False))
    (output / "quality.json").write_text(json.dumps(quality, indent=2))
    np.savez(
        output / "observations.npz",
        points=np.vstack(scans).astype("<f4"),
        counts=[len(p) for p in scans],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("bag", "source", "baseline", "output"):
        parser.add_argument(name, type=Path)
    run(**vars(parser.parse_args()))
