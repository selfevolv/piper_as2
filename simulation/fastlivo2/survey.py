"""Read synchronized FAST-LIVO2 output and optionally build an isolated AS2 map."""
import argparse
import json
from pathlib import Path
import struct
import sys

import numpy as np


def pairs(result):
    """A pose without a completed sweep has no payload in body.f32."""
    if not (result / "complete").is_file():
        raise ValueError("FAST-LIVO2 did not complete")
    last = -1
    has_scan = False
    with (result / "poses.txt").open() as poses, (result / "body.f32").open("rb") as scans:
        for line in poses:
            stamp, *pose, count = line.split()
            stamp, count = int(stamp), int(count)
            pose = list(map(float, pose))
            if stamp <= last or len(pose) != 7 or not np.isfinite(pose).all() or count < 0:
                raise ValueError("Invalid FAST-LIVO2 pose or point count")
            last = stamp
            if not count:
                yield [stamp, *pose], None
                continue
            points = np.fromfile(scans, dtype="<f4", count=count * 3)
            if points.size != count * 3 or not np.isfinite(points).all():
                raise ValueError("Invalid FAST-LIVO2 body scan")
            has_scan = True
            yield [stamp, *pose], points.reshape(count, 3)
        if not has_scan or scans.read(1):
            raise ValueError("Unpaired FAST-LIVO2 data")


def synchronized(stream, size):
    """Read post-VIO states and the corresponding unannotated BGR exposures."""
    w, h = size
    last = 0
    has_scan = False
    while True:
        data = stream.read(8)
        if len(data) != 8:
            raise ValueError("FAST-LIVO2 stream interrupted")
        stamp, = struct.unpack("<Q", data)
        if not stamp:
            if not has_scan:
                raise ValueError("Empty FAST-LIVO2 stream")
            return
        header = stream.read(60)
        if len(header) != 60:
            raise ValueError("Incomplete FAST-LIVO2 pose")
        *pose, count = struct.unpack("<7dI", header)
        if stamp <= last or not np.isfinite(pose).all() or count > 1_000_000:
            raise ValueError("Invalid FAST-LIVO2 pose or scan size")
        last = stamp
        if not count:
            yield [stamp, *pose], None, None
            continue
        xyz = stream.read(count * 12)
        bgr = stream.read(w * h * 3)
        if len(xyz) != count * 12 or len(bgr) != w * h * 3:
            raise ValueError("Incomplete synchronized scan or image")
        points = np.frombuffer(xyz, "<f4").reshape(-1, 3)
        if not np.isfinite(points).all():
            raise ValueError("Non-finite FAST-LIVO2 point")
        has_scan = True
        yield [stamp, *pose], points, np.frombuffer(bgr, "u1").reshape(h, w, 3)


class SynchronizedCamera:
    # Exposure and pose are already on the same clock. No second nearest-frame match.
    clock = None
    max_skew = 0

    def __init__(self, source):
        from visual_survey import calibration
        self.doc = source["calibration"]
        self.offset = source["offset_ns"]
        self.mount, (u, v) = calibration(self.doc)
        w, h = self.doc["size"]
        self.valid = (u >= 0) & (u <= w-1) & (v >= 0) & (v <= h-1)
        self.times, self.matches, self.counts = [], [], []

    def write(self, stream, root, ns, scan, view):
        from visual_survey import write_projection
        tilt, image = view
        write_projection(stream, root, scan, image, tilt @ self.mount[:3], self.doc, self.valid)
        self.matches.append((ns, ns-self.offset, 0))
        self.counts.append(len(scan))


def build(folder, output, stream=None):
    root = Path(__file__).resolve().parents[2]
    sys.path.extend(str(root / part) for part in ("onboard/mapping/fastlio",
                    "onboard/mapping/localization", "shared", "workstation/mapping/grid"))
    from registered_survey import RegisteredSurvey

    source = json.loads((folder / "source.json").read_bytes())
    camera = SynchronizedCamera(source) if stream is not None else None
    output.mkdir()
    survey = RegisteredSurvey(camera=camera)
    rows = []
    try:
        observations = (synchronized(stream, camera.doc["size"]) if camera else
                        ((row, points, None) for row, points in pairs(folder / "result")))
        for row, points, image in observations:
            if camera:
                camera.times.append(row[0] - camera.offset)
            if points is None:
                survey.collect_pose(row)
            else:
                survey.collect_pair(row, points, image=image)
            rows.append(row)
        poses = survey.finish(output, rows, None)
        meta = dict(algorithm="FAST-LIVO2 + RTAB-Map", job=source["recording"],
                    source=source, alignment=survey.alignment, cleanup=survey.graph.cleanup,
                    poses=poses, odom=len(poses), last_xyz=poses[-1][1:4])
        meta["rtabGrid"] = survey.native_grid
        if camera:
            meta.update(algorithm="FAST-LIVO2 + RTAB-Map (VisIcp)",
                        visual=dict(calibration=camera.doc, clock=source["clock"],
                                    stats=survey.graph.mem.stats))
        (output / "poses.json").write_text(json.dumps(meta, allow_nan=False))
    finally:
        survey.graph.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--map", type=Path)
    parser.add_argument("--stream", type=Path, help="Synchronized FAST-LIVO2 FIFO or stream file")
    args = parser.parse_args()
    if args.stream:
        if not args.map:
            parser.error("--stream requires --map")
        with args.stream.open("rb") as stream:
            build(args.folder, args.map, stream)
    elif args.map:
        build(args.folder, args.map)
    else:
        print(sum(points is not None for _, points in pairs(args.folder / "result")), "pose/cloud pairs")
