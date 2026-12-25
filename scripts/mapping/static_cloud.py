# /// script
# requires-python = ">=3.11,<3.12"
# dependencies = ["dufomap==1.1.1", "numpy==1.26.4", "scipy==1.15.3"]
# ///
"""Export a static 5 cm visualization from registered scans, preserving the input.

uv run scripts/mapping/static_cloud.py SOURCE OUTPUT.pcd
SOURCE is an RTAB-Map export (xyz.bin + rays.txt), an AS2T replay or a poses.json + registered NPY directory as in
assemble-lio.py. Output coordinates remain in the original registered frame.
"""

import argparse
import json
import struct
from pathlib import Path

import numpy as np
from dufomap import dufomap
from scipy.spatial import cKDTree

STEP = 0.05
# Hesai FAST-LIO config/jt128.yaml preprocess.blind, in metres.
# Close returns in the AS2 odometry stream block DUFOMap free-space rays.
JT128_BLIND = 0.5


def visible_returns(xyz, origin):
    delta = xyz - np.asarray(origin, dtype=np.float64)
    return np.einsum("ij,ij->i", delta, delta) >= JT128_BLIND**2


def rtab_frames(source):
    index = source/"rays.txt"
    if not index.is_file():
        raise ValueError("Missing ray origins. Rebuild the RTAB-Map worker.")
    with (source/"xyz.bin").open("rb") as stream:
        previous = 0
        for row in index.read_text().splitlines():
            key, count, x, y, z, yaw = row.split()
            n = int(count)
            if int(key)<=previous or not 30<=n<=1000000:
                raise ValueError("Invalid RTAB ray index")
            previous = int(key)
            yield np.fromfile(stream,"<f4",count=3*n).reshape(n,3), [float(x),float(y),float(z)]
        if stream.read(1):
            raise ValueError("Trailing RTAB cloud data")


def frames(source):
    if (source/"xyz.bin").is_file():
        yield from rtab_frames(source)
        return
    if source.is_dir():
        data = json.loads((source / "poses.json").read_bytes())
        stamps = set(data["registered"])
        for stamp, x, y, z, *_ in data["poses"]:
            if stamp in stamps:
                yield np.load(source / f"{int(stamp)}.npy", allow_pickle=False), [x, y, z]
        return

    with source.open("rb") as stream:
        magic, count = struct.unpack("<4sI", stream.read(8))
        if magic != b"AS2T":
            raise ValueError("Expected AS2T registered frames with ray origins")
        for _ in range(count):
            n, *origin = struct.unpack("<I3d", stream.read(28))
            xyz = np.fromfile(stream, dtype="<f4", count=3*n).reshape(n, 3)
            # Previous dynamic labels must not affect the new segmentation.
            if len(stream.read(n)) != n:
                raise ValueError("Truncated frame mask")
            yield xyz, origin
        if stream.read(1):
            raise ValueError("Trailing AS2T data")


def scans(source):
    for points, origin in frames(source):
        xyz = np.ascontiguousarray(points, dtype=np.float32)
        if (xyz.ndim != 2 or xyz.shape[1] != 3 or not len(xyz)
                or not np.isfinite(xyz).all() or not np.isfinite(origin).all()):
            raise ValueError("Invalid registered frame or origin")
        # Points already share the map frame. Only the ray origin is needed.
        yield xyz, [*origin, 1., 0., 0., 0.]


def sor_mask(centers):
    # SOR on equal-volume cells, excluding self.
    distances = cKDTree(centers).query(centers, k=21)[0][:, 1:].mean(axis=1)
    return distances <= distances.mean() + 2.5 * distances.std()


class StreamingMap:
    """Integrate each scan once. Reclassify historical cells at display time."""
    def __init__(self):
        self.model = dufomap(STEP, .05, 1, num_threads=1)
        self.pending = []
        self.centers = np.empty((0, 3), dtype="<f4")

    def add(self, xyz, origin):
        xyz = xyz[visible_returns(xyz, origin)]
        if not len(xyz):
            return
        self.pose = [*origin, 1., 0., 0., 0.]
        self.model.run(xyz, self.pose, cloud_transform=False)
        self.pending.append(xyz)

    def snapshot(self):
        self.model.oncePropagateCluster(if_propagate=True, if_cluster=False)
        points = np.vstack([self.centers, *self.pending])
        self.pending.clear()
        cells = np.floor(points.astype(np.float64) / STEP).astype("<i4")
        cells = np.unique(cells.view("V12")).view("<i4").reshape(-1, 3)
        # Keep candidates even when temporarily classified as dynamic or noise.
        self.centers = ((cells + .5) * STEP).astype("<f4")
        labels = self.model.segment(self.centers, self.pose, cloud_transform=False)
        static = self.centers[labels.reshape(-1) != 1]
        return static[sor_mask(static)] if len(static) > 20 else static


def static_cloud(source):
    model = dufomap(STEP, .05, 1, num_threads=1)
    count = 0
    for xyz, pose in scans(source):
        xyz = xyz[visible_returns(xyz, pose[:3])]
        if not len(xyz):
            continue
        model.run(xyz, pose, cloud_transform=False)
        count += 1
    if not count:
        raise ValueError("No registered scans")
    model.oncePropagateCluster(if_propagate=True, if_cluster=False)

    cells = set()
    # Packed BGR + valid flag follows the exact keyframe and point order of xyz.bin.
    color_file = source/"colors.bin"
    colors = None
    if color_file.is_file():
        if color_file.stat().st_size*3 != (source/"xyz.bin").stat().st_size:
            raise ValueError("RTAB scan and camera return counts differ")
        colors = np.memmap(color_file, dtype="<u4", mode="r")
    offset = 0
    observed = {}
    dynamic = 0
    for xyz, pose in scans(source):
        visible = visible_returns(xyz, pose[:3])
        if colors is not None:
            packed = colors[offset:offset+len(xyz)][visible]
            offset += len(xyz)
        xyz = xyz[visible]
        if not len(xyz):
            continue
        mask = model.segment(xyz, pose, cloud_transform=False).reshape(-1) == 1
        dynamic += int(mask.sum())
        indices = np.floor(xyz[~mask].astype(np.float64) / STEP).astype(np.int64)
        cells.update(map(tuple, indices))
        if colors is not None:
            packed = packed[~mask]
            valid = packed >> 24 != 0
            observed.update(zip(map(tuple, indices[valid]), packed[valid] & 0xffffff))
    if len(cells) <= 20:
        raise ValueError("Insufficient static cells for 20-neighbor SOR")
    ordered = sorted(cells)
    centers = ((np.asarray(ordered) + .5) * STEP).astype("<f4")
    keep = sor_mask(centers)
    print(f"{count} frames, {dynamic} dynamic returns, {len(cells)} cells, {keep.sum()} retained")
    if colors is not None:
        # Unobserved parts of the laser field remain in the map, in neutral grey.
        if not any(k in observed for k, retain in zip(ordered, keep) if retain):
            raise ValueError("No static laser returns with camera color")
        rgb = np.fromiter((observed.get(k, 0x808080) for k in ordered), dtype="<u4")
        rgb[keep].tofile(source/"static.rgb")
    return centers[keep]


def export(source, output):
    points = static_cloud(source)
    with output.open("xb") as f:
        f.write(("VERSION 0.7\nFIELDS x y z\nSIZE 4 4 4\nTYPE F F F\nCOUNT 1 1 1\n"
                 f"WIDTH {len(points)}\nHEIGHT 1\nVIEWPOINT 0 0 0 1 0 0 0\n"
                 f"POINTS {len(points)}\nDATA binary\n").encode("ascii"))
        points.tofile(f)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    export(**vars(parser.parse_args()))
