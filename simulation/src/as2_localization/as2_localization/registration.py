"""Small 2D point-to-point ICP for isolated regression, not the FAST-LIO backend."""
from math import atan2, pi
import numpy as np
from .geometry import planar


def match(current, previous, max_distance=.12, iterations=25):
    """Return previous_T_current without using labels, point order, or reference poses."""
    points, target = (np.asarray(x, dtype=float) for x in (current, previous))
    for cloud in (points, target):
        if (cloud.ndim != 2 or cloud.shape[1] != 2 or not 12 <= len(cloud) <= 1500
                or not np.isfinite(cloud).all() or np.linalg.matrix_rank(cloud-cloud.mean(0)) < 2):
            raise ValueError("need finite, non-collinear downsampled scans")
    result = np.eye(4)
    for _ in range(iterations):
        dist2 = np.sum((points[:, None, :]-target[None, :, :])**2, axis=2)
        j = dist2.argmin(axis=1)
        good = dist2[np.arange(len(points)), j] < max_distance**2
        if good.mean() < .7 or len(np.unique(j[good])) < .6*len(points):
            raise ValueError("insufficient correspondences")
        a, b = points[good], target[j[good]]
        ca, cb = a.mean(axis=0), b.mean(axis=0)
        u, _, vt = np.linalg.svd((a-ca).T @ (b-cb))
        if np.linalg.det(vt.T @ u.T) < 0:
            vt[-1] *= -1
        r = vt.T @ u.T
        offset = cb - r @ ca
        yaw = atan2(r[1, 0], r[0, 0])
        points = points @ r.T + offset
        result = planar(*offset, yaw) @ result
        if abs(yaw) + np.linalg.norm(offset) < 1e-8:
            rmse = np.sqrt(np.mean(np.sum((points[good]-b)**2, axis=1)))
            if rmse > max_distance / 4:
                raise ValueError("large residual")
            return result
    raise ValueError("registration did not converge")


def estimate(scans):
    if len(scans) < 2:
        raise ValueError("need multiple scans")
    poses = [np.eye(4)]
    for last, current in zip(scans, scans[1:]):
        poses.append(poses[-1] @ match(current, last))
    return np.array(poses)


def fixture(seed=71):
    rng = np.random.default_rng(seed)
    landmarks = rng.uniform(-3, 3, (120, 2))
    scans, reference = [], []
    for t in np.linspace(0, 2*pi, 41):
        pose = planar(.15*np.sin(t), .15*(1-np.cos(t)), .1*np.sin(t))
        reference.append(pose)
        points = (landmarks - pose[:2, 3]) @ pose[:2, :2]
        scans.append(rng.permutation(points+rng.normal(0, .001, points.shape)))
    return scans, np.array(reference)


def benchmark():
    scans, reference = fixture()
    poses = estimate(scans)
    error = np.linalg.norm(poses[:, :2, 3]-reference[:, :2, 3], axis=1)
    return dict(source="synthetic_landmarks", algorithm="2d_icp", frames=len(scans),
                rmse_m=float(np.sqrt(np.mean(error**2))), closure_m=float(error[-1]),
                closure_yaw_rad=float(atan2(poses[-1, 1, 0], poses[-1, 0, 0])))


if __name__ == "__main__":
    import json
    print(json.dumps(benchmark()))
