"""Reconstruct a historical walk from registered NPY frames in camera_init."""
import argparse
import json
from pathlib import Path

import numpy as np

from lio_export import export, trajectory


def assemble(source, output, up=None, until_ns=None):
    data = json.loads((source / "poses.json").read_bytes())
    frames = set(data["registered"])
    matched = [row for row in data["poses"] if row[0] in frames
               and (until_ns is None or row[0] <= until_ns)]
    if len(matched) < 10:
        raise ValueError("insufficient matched output")
    basis, poses = trajectory({"poses": matched}, up)

    # Match the historical baseline: one first return per cell and scan.
    # Registered scans are already in camera_init. Only apply gravity alignment.
    cells = {}
    for row in poses:
        stamp = int(row["stamp_ns"])
        points = np.load(source / f"{stamp}.npy", allow_pickle=False)
        if points.ndim != 2 or points.shape[1] != 3 or not np.isfinite(points).all():
            raise ValueError("invalid points")
        points = points @ basis.T
        position = np.asarray(row["map_T_sensor"])[:3, 3]
        points = points[np.linalg.norm(points - position, axis=1) < 20]
        keys, ids = np.unique(np.floor(points / .05).astype(np.int32), axis=0, return_index=True)
        for key, point in zip(map(tuple, keys), points[ids]):
            if key in cells:
                cells[key][0] += point
                cells[key][1] += 1
            else:
                cells[key] = [point.copy(), 1]
    model = np.asarray([total / n for total, n in cells.values() if n >= 2], dtype="<f4")
    if not len(model):
        raise ValueError("no repeated voxels")
    export(output, basis, poses, model, up=up, scans=len(poses),
           source_poses=len(data["poses"]), until_ns=until_ns)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--up", nargs=3, type=float)
    parser.add_argument("--until-ns", type=int, help="last trusted device time, inclusive")
    assemble(**vars(parser.parse_args()))
