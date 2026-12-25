"""Pin, verify and exercise the AS2 model. Network access only with --fetch."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "workstation"))
from simulation.scenes.assets import fetch, verify


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", action="store_true", help="download missing pinned model assets")
    args = parser.parse_args()
    try:
        if args.fetch:
            fetch()
        verify()
        from simulation.runtime.physics import check
        print(json.dumps(check(), ensure_ascii=False, allow_nan=False))
    except (OSError, ValueError, ImportError, RuntimeError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
