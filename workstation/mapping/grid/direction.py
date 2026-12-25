"""Estimate a map-frame correction from orthogonal indoor boundaries."""
import math

import numpy as np


def estimate_rotation(grid):
    import cv2

    # Grid rows increase toward map +Y. Keep this convention even though
    # OpenCV normally treats the first row as the top of an image.
    pixels = np.asarray(grid["pixels"], dtype=np.uint8).reshape(grid["height"], grid["width"])
    if min(pixels.shape) < 2 or not np.any(pixels == 0):
        return None
    # Advanced LSD rejects statistically insignificant lines. Do not use
    # free/unknown boundaries (the edge of a scan is not a wall).
    edges = cv2.compare(pixels, 0, cv2.CMP_EQ)
    lines = cv2.createLineSegmentDetector(cv2.LSD_REFINE_ADV).detect(edges)[0]
    if lines is None:
        return None
    segments = lines.reshape(-1, 4).astype(float)
    dx, dy = (segments[:, 2:] - segments[:, :2]).T
    # Fourfold circular mean identifies parallel and perpendicular walls.
    # Weight by squared length to favour long baselines over clutter.
    weights = dx*dx + dy*dy
    vector = np.sum(weights * np.exp(4j * np.arctan2(dy, dx)))
    # With unrelated orientations the expected squared magnitude equals
    # sum(w²). Require positive net agreement between distinct segments.
    if abs(vector)**2 <= weights @ weights or len(weights) < 2:
        return None
    return round(float(-np.angle(vector, deg=True) / 4), 2)


def rotation_degrees(value, grid):
    if value == "auto":
        return estimate_rotation(grid) or 0.0
    if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 180:
        raise ValueError("旋转角度应为 -180° 到 180°")
    return float(value)
