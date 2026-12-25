"""Gravity-aligned scan-to-map registration, independent of ROS and the simulator."""
from math import atan2, cos, hypot, pi, sin

import numpy as np

try:
    from cv2 import flann_Index
except ImportError:  # The minimal MuJoCo test environment only includes NumPy.
    flann_Index = None


def _thin(xyz, floor):
    p = np.asarray(xyz, dtype=np.float32)
    if p.ndim != 2 or p.shape[1] != 3:
        raise ValueError("expected Nx3 points")
    p = p[np.isfinite(p).all(axis=1) & (p[:, 2] > floor)]
    _, keep = np.unique(np.floor(p / .07), axis=0, return_index=True)
    return np.ascontiguousarray(p[keep])


def _rotation(a):
    return np.array([[cos(a), sin(a)], [-sin(a), cos(a)]], dtype=np.float32)


def distinct(a, b, distance=.45, radians=.16):
    return hypot(a[0]-b[0], a[1]-b[1]) > distance or cos(a[2]-b[2]) < cos(radians)


class Locator:
    """Estimate map_T_scan in metres/radians. Both inputs use the same z datum."""

    def __init__(self, map_xyz, *, min_z=-.16):
        self.min_z = min_z
        self.score = self.alternative = self.alternative_pose = None
        self.points = _thin(map_xyz, min_z)
        # FLANN KDTreeSingle (4) is deterministic. Random forests changed
        # marginal global rankings depending on previous trials in a batch.
        self.index = (flann_Index(self.points, dict(algorithm=4, leaf_max_size=12))
                      if flann_Index and len(self.points) >= 30 else None)

    def _nearest(self, query):
        if self.index is not None:
            idx, d2 = self.index.knnSearch(query, 1, params=dict(checks=-1))
            return self.points[idx[:, 0]], d2[:, 0]
        # Bound temporary memory for the dependency-free offline tests.
        idx = []
        for part in np.array_split(query, 1 + len(query)*len(self.points)//500000):
            d = ((part[:, None] - self.points)**2).sum(axis=2)
            idx.extend(d.argmin(axis=1))
        target = self.points[idx]
        return target, ((query-target)**2).sum(axis=1)

    def _seeds(self, scan):
        # Linear correlation in x/y with three height bands. Pad by the full
        # scan diameter so even partial matches at map boundaries cannot wrap.
        cell = .24
        # Quantize both operands on the same lattice. A fractional shift of
        # the map alone biases the correlation along repeated tunnel walls.
        origin = np.floor(self.points[:, :2].min(axis=0)/cell)*cell
        radius = int(np.ceil(np.linalg.norm(scan[:, :2], axis=1).max()/cell))+1
        span = np.ceil((self.points[:, :2].max(axis=0)-origin)/cell) + 2*radius + 1
        if span.max() > 1024 or span.prod() > 200000:
            return
        shape = tuple(span.astype(int))
        grid = np.zeros((3, *shape), np.float32)
        xy = np.rint((self.points[:, :2]-origin)/cell).astype(int)
        grid[np.digitize(self.points[:, 2], [-.08, .25]), xy[:, 0], xy[:, 1]] = 1
        reference = np.fft.rfft2(grid)
        bands = np.digitize(scan[:, 2], [-.08, .25])
        peaks = []
        for yaw in np.arange(-pi, pi, pi/36):
            grid.fill(0)
            xy = np.rint((scan[:, :2] @ _rotation(yaw))/cell).astype(int)
            grid[bands, xy[:, 0], xy[:, 1]] = 1
            spectrum = (reference * np.fft.rfft2(grid).conj()).sum(axis=0)
            score = np.fft.irfft2(spectrum, s=shape, axes=(0, 1))/grid.sum()
            for _ in range(3):
                i, j = np.unravel_index(score.argmax(), shape)
                offset = (np.array([i, j])+radius) % shape-radius
                peaks.append((float(score[i, j]), (*map(float, origin + cell*offset), float(yaw))))
                window = np.arange(-2, 3)
                score[np.ix_((i+window)%shape[0], (j+window)%shape[1])] = -1
        selected = []
        for _, pose in sorted(peaks, reverse=True):
            if all(distinct(pose, other) for other in selected):
                selected.append(pose)
                yield pose
                if len(selected) == 12:
                    break

    def _align(self, scan, seed):
        x, y, yaw = seed
        query = scan.copy()
        for step in range(25):
            query[:, :2] = scan[:, :2] @ _rotation(yaw) + (x, y)
            target, d2 = self._nearest(query)
            keep = d2 < (.42 if step < 6 else .22)**2
            if np.count_nonzero(keep) < 3:
                return None
            a, b = scan[keep, :2], target[keep, :2]
            ca, cb = a.mean(axis=0), b.mean(axis=0)
            h = (a-ca).T @ (b-cb)
            angle = atan2(h[0, 1]-h[1, 0], h[0, 0]+h[1, 1])
            tx, ty = map(float, cb - ca @ _rotation(angle))
            if not distinct((tx, ty, angle), (x, y, yaw), .001, .0005):
                break
            x, y, yaw = tx, ty, angle
        else:
            query[:, :2] = scan[:, :2] @ _rotation(yaw) + (x, y)
            _, d2 = self._nearest(query)
        return float(np.maximum(0, 1-d2/.16**2).mean()), (x, y, yaw)

    def locate(self, scan_xyz, prior=None, *, dense=False, recovery=None):
        """During recovery, require a fresh global fit in the same odometry hypothesis."""
        self.score = self.alternative = self.alternative_pose = None
        scan = _thin(scan_xyz, self.min_z)
        if min(len(scan), len(self.points)) < 3:
            return None
        limit = 2400 if dense and prior is None else 480
        if len(scan) > limit:
            scan = scan[np.linspace(0, len(scan)-1, limit, dtype=int)]
        if prior is not None and (len(prior) != 3 or not np.isfinite(prior).all()):
            return None
        seeds = self._seeds(scan) if prior is None else [prior]
        fits = (self._align(scan, seed) for seed in seeds)
        ranked = sorted((fit for fit in fits if fit is not None), reverse=True)
        if not ranked:
            return None
        if recovery is not None:
            # Use continuous odometry only to disambiguate independently
            # converged matches, never as a replacement for a scan match.
            if prior is not None or len(recovery) != 3 or not np.isfinite(recovery).all():
                return None
            selected = next((fit for fit in ranked if not distinct(fit[1], recovery)), None)
            if selected is None:
                return None
            self.score, pose = selected
        else:
            self.score, pose = ranked[0]
        # Multiple seeds may converge to the same physical location.
        self.alternative, self.alternative_pose = next(
            ((score, candidate) for score, candidate in ranked if distinct(candidate, pose)),
            (None, None))
        return pose
