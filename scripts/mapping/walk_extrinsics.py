"""Offline metrology. No TF publication or inference of a base frame from gravity."""
import argparse
import json
from pathlib import Path

import numpy as np


def points(values, minimum):
    p = np.asarray(values, dtype=float)
    if p.ndim != 2 or p.shape[1] != 3 or len(p) < minimum or not np.isfinite(p).all():
        raise ValueError("missing or invalid 3D measurements")
    spread = np.linalg.svd(p-p.mean(0), compute_uv=False)
    if spread[1] < .05 or spread[1] < .05*spread[0]:
        raise ValueError("poor target geometry")
    return p


def calibrate(data, tolerance):
    """Corresponding surveyed target centres, in metres. Return base_T_lidar."""
    if (not np.isfinite(tolerance) or tolerance <= 0 or data["units"] != "m"
            or data["parent"] != "base_link" or data["child"] != "hesai_lidar"):
        raise ValueError("check frames, units and tolerance")
    train, check = data["fit"], data["holdout"]
    ids = [row["id"] for row in train+check]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate target")
    a, b = [points([row[k] for row in train], 4) for k in ("lidar", "base")]
    u, _, vt = np.linalg.svd((a-a.mean(0)).T @ (b-b.mean(0)))
    rot = vt.T @ np.diag([1., 1., np.linalg.det(vt.T @ u.T)]) @ u.T
    matrix = np.eye(4)
    matrix[:3, :3] = rot
    matrix[:3, 3] = b.mean(0)-rot @ a.mean(0)
    result = dict(base_T_lidar=matrix.tolist(), offline_only=True, tolerance_m=tolerance,
                  parent=data["parent"], child=data["child"], units="m")
    for key, rows in (("fit", train), ("holdout", check)):
        x, y = [points([row[k] for row in rows], 3) for k in ("lidar", "base")]
        if key == "holdout" and np.min(np.linalg.norm(x[:, None]-a, axis=2)) < 1e-5:
            raise ValueError("reused fit measurement")
        errors = np.linalg.norm(x @ rot.T + matrix[:3, 3]-y, axis=1)
        if not np.isfinite(errors).all() or errors.max() > tolerance:
            raise ValueError(key+" exceeded tolerance")
        result[key] = dict(rms_m=float(np.sqrt(np.mean(errors**2))), max_m=float(errors.max()))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("targets", type=Path)
    parser.add_argument("--tolerance-m", type=float, required=True)
    args = parser.parse_args()
    print(json.dumps(calibrate(json.loads(args.targets.read_bytes()), args.tolerance_m), indent=2))
