"""Convert a recorded offline episode into a non-pickled NumPy training sample."""
import argparse
import json
from pathlib import Path
import sys
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "workstation"))
from simulation.evaluation.episodes import training_arrays

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    data = training_arrays(json.loads(args.input.read_text(encoding="utf8")))
    with args.output.open("xb") as output:
        np.savez_compressed(output, **data)
    print(len(data["time_s"]), "offline samples")
