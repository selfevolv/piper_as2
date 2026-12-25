"""Offline optical-centre correction for untransformed, uncorrected JT128 scans."""
import csv
import hashlib
import re

import numpy as np

from perception.lidar.cloud import point_fields


def read_angles(path):
    data = path.read_bytes()
    rows = list(csv.reader(data.decode("utf-8-sig").splitlines()))
    if rows and rows[-1] and re.fullmatch(r"[0-9a-fA-F]{64}", rows[-1][0]):
        rows.pop()  # Hesai's optional checksum row
    if len(rows) != 129 or rows[0] != ["Channel", "Elevation", "Azimuth"]:
        raise ValueError("expected a JT128 calibration CSV with 128 channels")
    angles = np.empty(128)
    for i, (channel, elevation, azimuth) in enumerate(rows[1:]):
        el, az = float(elevation), float(azimuth)
        if int(channel) != i + 1 or not np.isfinite([el, az]).all():
            raise ValueError("invalid JT128 channel or angle")
        # atan2 observes the opposite bearing for negative horizontal projection.
        angles[i] = np.deg2rad(az) + (np.pi if np.cos(np.deg2rad(el)) < 0 else 0)
    return angles, hashlib.sha256(data).hexdigest()


def correct_cloud(msg, angles):
    """Modify only XYZ on a private copy of the validated AS2 message payload."""
    msg.data = msg.data.copy()
    fields = point_fields(msg)
    x, y, z, ring = (fields[key] for key in ("x", "y", "z", "ring"))
    distance = np.sqrt(x*x + y*y + z*z)
    # Hesai SDK Udp1_4Parser::FastXYZ. Motor angle is clockwise from +Y.
    use = np.isfinite(distance) & (distance > np.float32(0.09))
    if np.any(use & (x == 0) & (y == 0)):
        raise ValueError("JT128 motor angle undefined on rotation axis")
    theta = np.arctan2(x[use].astype(float), y[use]) - angles[ring[use]]
    c, s = np.cos(theta), np.sin(theta)
    ox, oy, oz = -0.00760, 0.01367, 0.01274
    x[use] += ox*c + oy*s
    y[use] += oy*c - ox*s
    z[use] += oz
    return int(theta.size)
