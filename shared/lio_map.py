"""Build linked PCD + Nav2 layers from registered observations only."""
import hashlib
from math import cos, sin

import numpy as np

RESOLUTION = .05
# Native maps encode unknown cells as 205. Their occupancy of 50/255 must
# remain above Nav2's free threshold even when loading a historical map.
FREE_THRESHOLD = .196
PCD = "fastlio.pcd"
TAG = "# fastlio.pcd sha256="
HEADER = ("VERSION 0.7\nFIELDS x y z\nSIZE 4 4 4\nTYPE F F F\nCOUNT 1 1 1\nWIDTH {n}\n"
          "HEIGHT 1\nVIEWPOINT 0 0 0 1 0 0 0\nPOINTS {n}\nDATA binary\n")


def revision(work):
    return hashlib.sha256((work/"room.yaml").read_bytes()+(work/"room.pgm").read_bytes()).hexdigest()


class SurveyHandoff:
    """Process-local proof of an uninterrupted stationary map reload."""

    def __init__(self, plant, scene, digest, estimate):
        self.plant, self.at = plant, plant.d.time
        self.scene, self.digest = scene, digest
        self.estimate = tuple(estimate)

    def consume(self, plant, scene, digest, stationary):
        same = (self.plant is plant and self.at == plant.d.time and stationary
                and self.scene == scene and self.digest == digest)
        self.plant = None
        return self.estimate if same else None


def scan_time_ns(raw_ns, last_sample_s):
    """Undo at most 2 ns of double-to-ROS truncation at a known simulation sample.

    Never relabel an earlier return or the next IMU tick as this scan's end.
    """
    measured = 1_000_000_000 + round(float(last_sample_s)*1_000_000_000)
    return measured if abs(raw_ns-measured) <= 2 else raw_ns


def save_cloud(work, xyz, colors=None):
    points = np.asarray(xyz, dtype="<f4")
    if points.ndim != 2 or points.shape[1] != 3 or not np.isfinite(points).all() or len(points) < 100:
        raise ValueError("Insufficient registered points")
    header = HEADER
    if colors is not None:
        if colors.shape != (len(points),):
            raise ValueError("Static colors and points differ")
        header = ("VERSION 0.7\nFIELDS x y z rgb\nSIZE 4 4 4 4\nTYPE F F F F\nCOUNT 1 1 1 1\n"
                  "WIDTH {n}\nHEIGHT 1\nVIEWPOINT 0 0 0 1 0 0 0\nPOINTS {n}\nDATA binary\n")
        points = np.column_stack((points, colors.astype("<u4").view("<f4")))
    raw = header.format(n=len(points)).encode()+points.tobytes()
    (work/PCD).write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def load_cloud(work):
    config = (work/"room.yaml").read_text()
    path = work/PCD
    if path.is_symlink() or path.stat().st_size > 128*1024**2:
        raise ValueError("Invalid cloud artifact")
    raw = path.read_bytes()
    if not config.startswith(TAG+hashlib.sha256(raw).hexdigest()+"\n"):
        raise ValueError("Cloud map fingerprint mismatch")
    head, sep, body = raw.partition(b"DATA binary\n")
    if head+sep != HEADER.format(n=len(body)//12).encode() or len(body) < 1200:
        raise ValueError("Unsupported PCD layout")
    xyz = np.frombuffer(body, "<f4").reshape(-1, 3)
    if not np.isfinite(xyz).all():
        raise ValueError("Nonfinite PCD")
    return xyz


def transform_points(xyz, pose):
    x, y, a = pose
    out = xyz.copy()
    out[:, :2] = xyz[:, :2] @ np.array([[cos(a), sin(a)], [-sin(a), cos(a)]]) + (x, y)
    return out


class Survey:
    """Voxelize registered keyframes and trace observed free space at grid resolution."""
    def __init__(self):
        self.cells = np.zeros((256, 256), np.int16)
        self.origin = np.array([-128, -128])
        self.frames = []
        self.last = None
        self.traces = [[]]

    def add(self, pose, body, height, *, sensor_z=0.):
        if self.last is not None:
            dx, dy, da = np.subtract(pose, self.last)
            if np.hypot(dx, dy) < .08 and abs(da) < .12:
                return False
        self.last = tuple(pose)
        self.traces[0].append(list(map(float, pose[:2])))
        self.frames.append(transform_points(body, pose))
        # Use actual endpoints, not bin centres, to avoid lateral range quantization.
        # The PCD includes the change in sensor elevation since teaching
        # began. Apply the 2D obstacle band relative to this scan's sensor.
        local_z = body[:, 2] - sensor_z
        points = body[(local_z > .065-height) & (local_z < .62-height)]
        if not len(points):
            return False
        angles = np.round(np.arctan2(points[:, 1], points[:, 0])*360/np.pi).astype(int)
        order = np.argsort(np.linalg.norm(points[:, :2], axis=1))
        _, ix = np.unique(angles[order], return_index=True)
        end = transform_points(points[order[ix]], pose)[:, :2]/RESOLUTION
        start = np.array(pose[:2])/RESOLUTION
        delta = end-start
        steps = np.ceil(np.linalg.norm(delta, axis=1)*1.5).astype(int)
        ticks = np.arange(steps.max())
        ray, k = np.where(ticks < steps[:, None]-1)
        free = np.floor(start + delta[ray]*(k/steps[ray])[:, None]).astype(int)
        hit = np.floor(end).astype(int)
        points = np.vstack((free, hit))
        before = np.maximum(0, self.origin-points.min(axis=0)+8)
        after = np.maximum(0, points.max(axis=0)-self.origin+9-self.cells.shape[::-1])
        if np.any(before) or np.any(after):
            padding = np.ceil(np.array([before, after]).T[::-1]/128).astype(int)*128
            self.cells = np.pad(self.cells, padding)
            self.origin -= padding[::-1, 0]
        for samples, weight in ((free, -1), (hit, 4)):
            x, y = (samples-self.origin).T
            self.cells[y, x] = np.clip(self.cells[y, x]+weight, -8, 12)
        return True

    def pixels(self):
        return np.where(self.cells > 0, 100, np.where(self.cells < 0, 0, -1)).astype(np.int8)

    def cloud(self):
        points = np.vstack(self.frames)
        keys = np.floor(points/.065).astype("<i4").view("V12").ravel()
        return points[np.unique(keys, return_index=True)[1]]
