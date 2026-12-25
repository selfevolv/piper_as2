"""Split an existing local recording or verify a previously segmented copy."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "workstation"))
from data.capture.segments import split, verify

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("--output", type=Path, help="New directory. Omit to verify existing segments.")
    p.add_argument("--mib", type=int, default=64)
    p.add_argument("--seconds", type=float, default=30)
    args = p.parse_args()
    result = (split(args.folder, args.output, args.mib*2**20, round(args.seconds*1e9))
              if args.output else verify(args.folder))
    print(json.dumps(result))
