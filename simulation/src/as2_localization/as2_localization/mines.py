"""Immutable local terrain for an isolated planar MuJoCo mission. No importer dependencies."""

import hashlib
import json
import math
from pathlib import Path
import re

import numpy as np

BUILT = Path(__file__).resolve().parents[4] / ".cache/sim-scenes/built"


class Terrain:
    def __init__(self, key, version=None, root=BUILT):
        if not re.fullmatch("[a-z0-9][a-z0-9-]{0,63}", key):
            raise ValueError("Invalid scene id")
        folder = root / key
        metadata = json.loads((folder / "scene.json").read_text("utf8"))
        self.version = metadata.pop("version")
        digest = hashlib.sha256(json.dumps(metadata, sort_keys=True, allow_nan=False).encode()).hexdigest()
        if metadata["id"] != key or digest != self.version or (version and self.version != version):
            raise ValueError("Scene revision mismatch")
        self.key = key
        self.survey = metadata["survey"]
        x, y, yaw = metadata["goal"]
        self.goal = [x, y, math.radians(yaw)]
        grid = metadata["terrain"]
        self.xy = np.array((grid["x"], grid["y"]))
        self.res = grid["res"]

        def load(name):
            raw = (folder / name).read_bytes()
            if hashlib.sha256(raw).hexdigest() != metadata["hashes"][name]:
                raise ValueError(f"Corrupt scene file {name}")
            return np.frombuffer(raw, dtype="<f4")

        self.floor = load("height.bin").reshape(grid["h"], grid["w"])
        self.boxes = load("walls.bin").reshape(metadata["boxes"], 4).tolist()
        self.surface((0.0, 0.0))

    def patch(self, point, radius):
        ix, iy = np.floor((point - self.xy) / self.res).astype(int)
        if not (radius <= iy < self.floor.shape[0] - radius and radius <= ix < self.floor.shape[1] - radius):
            raise ValueError("Outside terrain")
        return self.floor[iy - radius : iy + radius + 1, ix - radius : ix + radius + 1], (ix, iy)

    def fits(self, point, half_width):
        patch, _ = self.patch(point, math.ceil(half_width / self.res))
        return np.isfinite(patch).all()

    def surface(self, point):
        # Fit a tangent plane over a chassis-sized window to avoid triangle seam jitter.
        radius = max(1, round(0.16 / self.res))
        patch, ij = self.patch(point, radius)
        if not np.isfinite(patch[radius, radius]):
            raise ValueError("Base left the connected floor")
        j, i = np.nonzero(np.isfinite(patch))
        xy = (np.column_stack((i, j)) + ij + 0.5 - radius) * self.res + self.xy - point
        a, b, z = np.linalg.lstsq(np.column_stack((xy, np.ones(len(i)))), patch[j, i], rcond=None)[0]
        return float(z), [float(a), float(b)]
