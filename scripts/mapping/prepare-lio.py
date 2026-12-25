"""Read-only LIO input diagnostics, optional local CDR export. No ROS graph."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "workstation"))
from mapping.registration.lio import prepare

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--jt128-optical-csv", type=Path,
                        help="apply once to uncorrected native JT128 XYZ using the device angle CSV")
    parser.add_argument("--trim-edges", action="store_true",
                        help="allow only boundary scans without full IMU coverage to be removed")
    args = parser.parse_args()
    try:
        print(json.dumps(prepare(args.folder, args.output, trim_edges=args.trim_edges,
                                 jt128_optical_csv=args.jt128_optical_csv)))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
