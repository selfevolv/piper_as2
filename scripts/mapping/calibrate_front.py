"""Fit a fisheye model to the actual 720p stream. Output is an intrinsic report only."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

import cv2
import numpy as np


def images(path):
    if path.suffix == ".sqlite":
        with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
            for pts, jpeg in db.execute("SELECT pts_ns, jpeg FROM frames ORDER BY pts_ns"):
                yield str(pts), cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
    else:
        yield str(path), cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)


def fit(paths, cols, rows):
    board = np.zeros((1, cols*rows, 3), np.float64)
    board[0,:,:2] = np.mgrid[:cols,:rows].T.reshape(-1,2)
    names, corners = [], []
    for path in paths:
        for name, image in images(path):
            if image is None or image.shape != (720,1280):
                raise ValueError(f"Expected a 1280x720 image at {name}")
            ok, xy = cv2.findChessboardCornersSB(image, (cols,rows))
            if ok:
                names.append(name)
                corners.append(xy.astype(np.float64).reshape(1,-1,2))
    if len(corners) < 2:
        raise ValueError("Need multiple checkerboard views with different tilts")
    flags_api = cv2.fisheye if hasattr(cv2.fisheye, "CALIB_FIX_SKEW") else cv2
    flags = (flags_api.CALIB_RECOMPUTE_EXTRINSIC | flags_api.CALIB_CHECK_COND
             | flags_api.CALIB_FIX_SKEW)
    rms, k, d, rotations, translations = cv2.fisheye.calibrate(
        [board]*len(corners), corners, (1280,720), None, None, flags=flags)
    errors = []
    for name, xy, r, t in zip(names, corners, rotations, translations):
        uv, _ = cv2.fisheye.projectPoints(board, r, t, k, d)
        residuals = np.linalg.norm(uv.reshape(-1,2) - xy.reshape(-1,2), axis=1)
        errors.append(dict(view=name, rms_px=float(np.sqrt(np.mean(residuals**2))),
                           max_px=float(residuals.max())))
    return dict(size=[1280,720], model="fisheye",
                intrinsics=[k[0,0], k[1,1], k[0,2], k[1,2]],
                distortion=d.ravel().tolist(), rms_px=rms, views=errors)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cols", type=int, help="inner corners across")
    parser.add_argument("rows", type=int, help="inner corners down")
    parser.add_argument("images", type=Path, nargs="+", help="raw images or *.camera.sqlite")
    args = parser.parse_args()
    print(json.dumps(fit(args.images, args.cols, args.rows), indent=2, allow_nan=False))
