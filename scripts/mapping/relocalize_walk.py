"""Cold start from stationary raw scans. No prior map pose or odometry seed."""
import os
os.environ["OPENBLAS_NUM_THREADS"] = "1"
import argparse
import json
from pathlib import Path

import numpy as np
from scipy.ndimage import gaussian_filter, maximum_filter
from scipy.optimize import minimize
from scipy.signal import fftconvolve
from scipy.spatial import cKDTree
from refine_walk import Reader, messages, timestamps, scan_layout, CLOUD_TOPIC, cloud_xyz, voxel, register
from mapping.grid.grid_io import read_map
from mapping.registration.local_map import level_basis, read_reference_map


def level_scan(points, accel):
    rotation = level_basis(accel / np.linalg.norm(accel), min_horizontal=.5)
    p = points @ rotation.T
    floor = p[(p[:, 2] > -.55) & (p[:, 2] < -.25), 2]
    if len(floor) < 80 or np.std(floor) > .065:
        raise ValueError("no floor")
    height = -np.median(floor)
    p[:, 2] += height
    return rotation, height, p


def layers(p, radius, step=.1):
    # Horizontal correlation in fifteen height bands, excluding flat floor and ceiling.
    p = p[(p[:, 2] > .1) & (p[:, 2] < 3.1)]
    a = np.zeros((15, 2*radius+1, 2*radius+1), dtype=np.float32)
    ij = np.rint(p[:, :2]/step).astype(int)
    if not len(p) or np.max(np.abs(ij)) > radius:
        raise ValueError("invalid scan extent")
    a[(p[:, 2]*5-.5).astype(int), ij[:, 0]+radius, ij[:, 1]+radius] = 1
    return a


def hypotheses(model, points):
    radius = 60
    ref = gaussian_filter(layers(model, radius), (0, .6, .6))
    peaks = []
    for deg in range(0, 360, 3):
        c, s = np.cos(np.radians(deg)), np.sin(np.radians(deg))
        rot = np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])
        obs = layers(points @ rot.T, radius)
        scores = fftconvolve(ref, obs[:, ::-1, ::-1], mode="same", axes=(1, 2)).sum(0)/obs.sum()
        for i, j in np.argwhere((scores == maximum_filter(scores, 7)) & (scores > .65*scores.max())):
            peaks.append((float(scores[i, j]), deg, (i-radius)*.1, (j-radius)*.1, rot))
    unique = []
    for item in sorted(peaks, key=lambda v: -v[0]):
        score, deg, x, y, rot = item
        if all(np.hypot(x-u, y-v) > .35 or abs((deg-a+180)%360-180) > 20
               for _, a, u, v, _ in unique):
            unique.append(item)
        if len(unique) == 2:
            break
    if len(unique) < 2 or unique[1][0] >= .97*unique[0][0]:
        raise ValueError("ambiguous global match")
    return unique


def cold_seed(model, tree, scan, accel):
    rotation, height, leveled = level_scan(scan, accel)
    first, second = hypotheses(model, leveled)
    _, deg, x, y, _ = first
    # Refine on vertical structure only. Ground and ceiling dominate ordinary ICP.
    feature = leveled[(leveled[:, 2] > .10) & (leveled[:, 2] < 3.1)]
    if len(feature) < 100:
        raise ValueError("insufficient vertical structure")

    def yaw_matrix(a):
        c, s = np.cos(a), np.sin(a)
        return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]])

    def loss(v):
        q = feature @ yaw_matrix(v[2]).T + [v[0], v[1], 0]
        dist = tree.query(q, distance_upper_bound=.18)[0]
        return np.minimum(dist, .18).mean()

    fit = minimize(loss, [x, y, np.radians(deg)], method="Powell",
                   bounds=[(x-.35, x+.35), (y-.35, y+.35), np.radians([deg-10, deg+10])])
    if not fit.success or fit.fun > .05:
        raise ValueError("poor vertical fit")
    x, y, theta = fit.x
    rot = yaw_matrix(theta)
    pose = np.eye(4)
    pose[:3, :3] = rot @ rotation
    pose[:3, 3] = [x, y, height]
    return pose, first, second


def solve(model, tree, scan, accel):
    pose, first, second = cold_seed(model, tree, scan, accel)
    score, deg = first[:2]
    pose, rmse, overlap = register(scan, model, pose, iterations=100)
    if overlap < .90 or rmse > .035:
        raise ValueError("weak match")
    # Probe local ambiguity without looking at the previous trajectory.
    alternatives = []
    for axis in (0, 1):
        for offset in (-.15, .15):
            initial = pose.copy()
            initial[axis, 3] += offset
            try:
                other, error, support = register(scan, model, initial, iterations=100)
            except ValueError:
                continue
            if support >= .90 and error <= .035:
                alternatives.append(float(np.linalg.norm(other[:2, 3]-pose[:2, 3])))
    return dict(restart_shift_m=max(alternatives, default=None), restarts=len(alternatives),
                xy=pose[:2, 3].tolist(), yaw=float(np.arctan2(pose[1, 0], pose[0, 0])),
                rmse=rmse, overlap=overlap, seed=[first[2], first[3], deg], runner_ratio=second[0]/score)


def run(bag, folder):
    grid = read_map(folder)
    meta = json.loads((folder/"trajectory.json").read_bytes())
    model = read_reference_map(folder, meta)
    tree = cKDTree(model)
    cutoff = meta["poses"][meta["map_scans"]-1]["stamp_ns"]
    scans, imu = [], []
    with Reader(bag) as reader:
        for topic, _, _, msg in messages(reader):
            if topic != CLOUD_TOPIC:
                stamp = msg.header.stamp.sec*10**9+msg.header.stamp.nanosec
                a, g = msg.linear_acceleration, msg.angular_velocity
                if stamp > cutoff:
                    imu.append([stamp, a.x, a.y, a.z, g.x, g.y, g.z])
                continue
            scan_layout(msg)
            end = round(float(timestamps(msg).max())*1e9)
            if end > cutoff+1000:
                scans.append((end, msg))
    imu = np.asarray(imu)
    matches, failures = [], []
    if (len(imu) < 100 or not np.isfinite(imu).all() or np.any(np.diff(imu[:, 0]) <= 0)
            or np.max(np.diff(imu[:, 0])) > 2e7):
        raise ValueError("invalid IMU timeline")
    if len(scans) < 12:
        raise ValueError("short tail")
    for idx in np.linspace(0, len(scans)-1, 12, dtype=int):
        t, _ = scans[idx]
        batch = scans[max(idx-5, 0):idx+6]
        window = imu[(imu[:, 0] >= batch[0][0]-3e8) & (imu[:, 0] <= batch[-1][0])]
        try:
            if (len(window) < 85 or not np.isfinite(window).all()
                    or np.linalg.norm(window[:, 1:4].std(0)) > .5
                    or np.linalg.norm(window[:, 4:], axis=1).mean() > .04):
                raise ValueError("unstable IMU")
            p = np.vstack([cloud_xyz(m, 50000) for _, m in batch])
            scan = voxel(p[np.linalg.norm(p, axis=1) > .5], .06)
            match = solve(model, tree, scan, window[:, 1:4].mean(0))
            matches.append(dict(stamp_ns=str(t), **match))
            print(idx, match, flush=True)
        except ValueError as exc:
            failures.append([str(t), str(exc)])
            print(idx, exc, flush=True)
    if len(matches) < 9:
        raise ValueError("insufficient agreement")
    xy = np.array([m["xy"] for m in matches])
    center = np.median(xy, axis=0)
    yaw = np.array([m["yaw"] for m in matches])
    heading = np.angle(np.exp(1j*yaw).mean())
    spread = np.linalg.norm(xy-center, axis=1).max()
    angle = abs(np.angle(np.exp(1j*(yaw-heading)))).max()
    if spread > .08 or angle > np.radians(4):
        raise ValueError("inconsistent matches")
    # Only compare after all cold starts. Never seed the search with logged poses.
    prior = np.median([np.asarray(row["map_T_sensor"])[:2, 3] for row in meta["poses"]
                       if row["stage"] == "localize"], axis=0)
    result = dict(prior=prior.tolist(), grid=grid["version"], reference=meta["map_sha256"], xy=center.tolist(),
                  yaw=heading, radius=spread, angle=angle, matches=matches, failures=failures,
                  rmse=np.median([m["rmse"] for m in matches]), offline_only=True)
    result["disagreement_m"] = float(np.linalg.norm(center-prior))
    # Diagnostic flags only. One grid cell is the review threshold, not an accuracy claim.
    ix, iy = np.floor((center-grid["origin"])/grid["resolution"]).astype(int)
    result["blocks"] = ["missing_base_extrinsic"]
    if not (0 <= ix < grid["width"] and 0 <= iy < grid["height"]
            and grid["pixels"][iy*grid["width"]+ix] == 254):
        result["blocks"].append("nonfree_sensor_projection")
    if result["disagreement_m"] > grid["resolution"]:
        result["blocks"].append("trajectory_disagreement")
    if any(m["restart_shift_m"] is None or m["restart_shift_m"] > grid["resolution"] for m in matches):
        result["blocks"].append("unstable_local_registration")
    result["confirmed"] = False
    target = folder/"relocalization.json"
    target.with_suffix(".tmp").write_text(json.dumps(result, allow_nan=False, indent=2))
    target.with_suffix(".tmp").replace(target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("bag", type=Path)
    parser.add_argument("folder", type=Path)
    run(**vars(parser.parse_args()))
