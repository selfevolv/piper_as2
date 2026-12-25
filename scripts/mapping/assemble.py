"""Export the native FAST-LIO map and its trajectory to the offline viewer."""
import argparse
import json
import sys
from pathlib import Path

from lio_export import export, trajectory

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "onboard/mapping/localization"))
from pcd import xyz as read_xyz


def assemble(source, output, up=None):
    data = json.loads((source/'poses.json').read_text())
    basis, poses = trajectory(data, up)
    model = read_xyz(source/'fastlio.pcd') @ basis.T
    export(output, basis, poses, model, up=up, scans=data["scans"], source_poses=len(data["poses"]))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument('--up',nargs=3,type=float)
    args = parser.parse_args()
    assemble(args.source,args.output,args.up)
