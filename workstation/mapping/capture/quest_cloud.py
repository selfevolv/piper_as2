"""AS2 Quest preview. Project read-only odometry samples with OpenCV on the PC."""
import base64
import json
from pathlib import Path

import cv2
import numpy as np

PROFILE = Path(__file__).resolve().parents[3] / "onboard/mapping/fastlio/as2-front-720p.json"
_CAMERA = json.loads(PROFILE.read_bytes())
WIDTH, HEIGHT = 320, 180
_NO_PIXEL = 65535
_fx, _fy, _cx, _cy = _CAMERA["intrinsics"]
_K = np.diag([WIDTH / _CAMERA["size"][0], HEIGHT / _CAMERA["size"][1], 1.]) @ np.array(
    [[_fx, 0, _cx], [0, _fy, _cy], [0, 0, 1.]])
_D = np.asarray(_CAMERA["distortion"], dtype=float)
_ZERO = np.zeros(3)
# Nominal housing and optical axes from fastlio/visual_survey.initial_camera.
# Factory odometry gives a yaw-only footprint. Estimate camera height using
# the configured lidar height and the nominal vertical separation.
_R = cv2.Rodrigues(np.array([0., 0., np.pi]))[0] @ cv2.Rodrigues(
    np.array([0., np.deg2rad(84), 0.]))[0] @ np.array([[0, 1, 0], [1, 0, 0], [0, 0, -1]])


def pixels(xyz, height):
    """One image index per point, excluding rear, out-of-view and occluded points."""
    result = np.full(len(xyz), _NO_PIXEL, dtype='<u2')
    if not isinstance(height, (float, int)) or not 0 < height < 2:
        return result
    optical = (xyz - [.260949879, .058425665, height + .083565534 - .078862547]) @ _R
    idx = np.flatnonzero(optical[:, 2] > .12)
    if not len(idx):
        return result
    uv, _ = cv2.fisheye.projectPoints(optical[idx, None, :], _ZERO, _ZERO, _K, _D)
    u, v = np.floor(uv[:, 0]).astype(int).T
    visible = (u >= 0) & (u < WIDTH) & (v >= 0) & (v < HEIGHT)
    idx, u, v = idx[visible], u[visible], v[visible]
    # Nearest surface within each 4x4 tile, allowing 12 cm of depth variation.
    tile = (v // 4) * (WIDTH // 4) + u // 4
    depth = optical[idx, 2]
    nearest = np.full(WIDTH * HEIGHT // 16, np.inf)
    np.minimum.at(nearest, tile, depth)
    keep = depth <= nearest[tile] + .12
    result[idx[keep]] = v[keep] * WIDTH + u[keep]
    return result


def project_preview(line):
    packet = json.loads(line)
    pose = packet.get("pose")
    source = packet.pop("data")
    height = packet.pop("height", None)
    packet["projected"] = ""
    if not source or not packet.get("calibrated") or not pose or len(pose) != 4 or not np.isfinite(pose).all():
        return packet
    points = np.frombuffer(base64.b64decode(source, validate=True), dtype="<f4").reshape(-1, 3)
    co, si = np.cos(pose[3]), np.sin(pose[3])
    xyz = (points - pose[:3]) @ np.array([[co, -si, 0], [si, co, 0], [0, 0, 1]])
    x, y, z = xyz.T
    body = (abs(x) < .44) & (abs(y) < .23) & (z < .85)
    xyz = xyz[(abs(x) < 18) & (abs(y) < 14) & (z > -.9) & (z < 5) & ~body]
    if not len(xyz):
        return packet
    # Occlusion must be resolved before decimation. Browser receives only
    # local XYZ millimetres and a pixel index. RGB stays in the driving tab.
    uv = pixels(xyz, height)
    idx = np.linspace(0, len(xyz)-1, min(1500, len(xyz)), dtype=int)
    packed = np.empty((len(idx), 4), dtype="<i2")
    packed[:, :3] = np.rint(xyz[idx] * 1000)
    packed[:, 3] = uv[idx].view("<i2")
    packet["projected"] = base64.b64encode(packed.tobytes()).decode("ascii")
    return packet
