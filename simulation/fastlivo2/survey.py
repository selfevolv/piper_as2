"""Read synchronized FAST-LIVO2 output and optionally build an isolated AS2 map."""
import argparse
import json
from pathlib import Path
import sys

import numpy as np


def pairs(result):
    if not (result / "complete").is_file():
        raise ValueError("FAST-LIVO2 did not complete")
    last = -1
    with (result / "poses.txt").open() as poses, (result / "body.f32").open("rb") as scans:
        for line in poses:
            stamp, *pose, count = line.split()
            stamp, count = int(stamp), int(count)
            pose = list(map(float, pose))
            if stamp <= last or len(pose) != 7 or not np.isfinite(pose).all() or count <= 0:
                raise ValueError("Invalid FAST-LIVO2 pose or point count")
            points = np.fromfile(scans, dtype="<f4", count=count * 3)
            if points.size != count * 3 or not np.isfinite(points).all():
                raise ValueError("Invalid FAST-LIVO2 body scan")
            yield [stamp, *pose], points.reshape(count, 3)
            last = stamp
        if last < 0 or scans.read(1):
            raise ValueError("Unpaired FAST-LIVO2 data")


def build(folder, output):
    root = Path(__file__).resolve().parents[2]
    sys.path.extend(str(root / part) for part in ("onboard/mapping/fastlio",
                    "onboard/mapping/localization", "shared", "workstation/mapping/grid"))
    from registered_survey import RegisteredSurvey

    source = json.loads((folder / "source.json").read_bytes())
    output.mkdir()
    survey = RegisteredSurvey()
    rows = []
    try:
        for row, points in pairs(folder / "result"):
            survey.collect(row[0], 0, row)
            survey.collect(row[0], 1, points)
            rows.append(row)
        poses = survey.finish(output, rows, None)
        meta = dict(algorithm="FAST-LIVO2 + RTAB-Map", job=source["recording"],
                    source=source, alignment=survey.alignment, cleanup=survey.graph.cleanup,
                    poses=poses, odom=len(poses), last_xyz=poses[-1][1:4])
        (output / "poses.json").write_text(json.dumps(meta, allow_nan=False))
    finally:
        survey.graph.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--map", type=Path)
    args = parser.parse_args()
    if args.map:
        build(args.folder, args.map)
    else:
        print(sum(1 for _ in pairs(args.folder / "result")), "pose/cloud pairs")
