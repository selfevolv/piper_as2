"""Fetch original mine assets and compile replaceable local MuJoCo navigation scenes."""

import argparse
import hashlib
import importlib
import json
import math
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
STORE = ROOT / ".cache/sim-scenes"
PACKAGES = STORE / "packages"
sys.path[:0] = [str(PACKAGES), str(ROOT / "scripts/simulation")]
SOURCES = ("minexplore", "persephone", "niosh")


def build(adapter, raw, key):
    import numpy as np
    from mines.terrain import height_grid, rectangles, example

    start = time.perf_counter()
    mesh, origin, forward = adapter.geometry(raw, key)
    yaw = math.atan2(forward[1], forward[0])
    c, s = math.cos(yaw), math.sin(yaw)
    mesh.apply_translation(-np.asarray(origin, dtype=float))
    mesh.apply_transform([[c, s, 0, 0], [-s, c, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])
    if not np.isfinite(mesh.vertices).all():
        raise ValueError("Non-finite mesh coordinates")
    print(key, len(mesh.faces), "triangles", mesh.bounds.round(2).tolist(), flush=True)
    floor, terrain = height_grid(mesh)
    boxes = rectangles(floor, terrain)
    route = example(floor, terrain)
    directory = STORE / "built" / key
    directory.mkdir(parents=True, exist_ok=True)
    height = floor.astype("<f4", copy=False).tobytes()
    walls = boxes.astype("<f4", copy=False).tobytes()
    world = mesh.export(file_type="glb", include_normals=False)
    files = {"world.glb": world, "height.bin": height, "walls.bin": walls}
    checks = {name: hashlib.sha256(buf).hexdigest() for name, buf in files.items()}
    meta = dict(
        id=key,
        name=adapter.SCENES[key],
        terrain=terrain,
        bounds=mesh.bounds[:, :2].ravel().tolist(),
        origin=list(map(float, origin)),
        yaw=yaw,
        hashes=checks,
        triangles=len(mesh.faces),
        boxes=len(boxes),
        area=round(float(np.isfinite(floor).sum()) * terrain["res"] ** 2, 2),
        **route,
    )
    meta["version"] = hashlib.sha256(json.dumps(meta, sort_keys=True, allow_nan=False).encode()).hexdigest()
    files["scene.json"] = json.dumps(meta, indent=2, ensure_ascii=False, allow_nan=False).encode()
    for name, buf in files.items():
        tmp = directory / (name + ".tmp")
        tmp.write_bytes(buf)
        tmp.replace(directory / name)
    print(
        f"{key}: {meta['area']} m² connected, {len(boxes)} boxes, {terrain['res']} m/cell, "
        f"goal={route['goal']}, {time.perf_counter() - start:.2f} s",
        flush=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("datasets", nargs="*", help="minexplore, persephone, niosh or individual scene ids")
    phase = parser.add_mutually_exclusive_group()
    phase.add_argument(
        "--offline", action="store_true", help="recompile installed originals without any network access"
    )
    phase.add_argument("--fetch-only", action="store_true", help="fetch originals without compiling")
    args = parser.parse_args()
    selected = set(args.datasets or SOURCES)
    for source in SOURCES:
        if not any(key == source or key.startswith(source + "-") for key in selected):
            continue
        adapter = importlib.import_module("mines." + source)
        raw = STORE / "raw" / source
        keys = [key for key in adapter.SCENES if key in selected or source in selected]
        if keys and not args.offline:
            adapter.fetch(raw)
        if not args.fetch_only:
            for key in keys:
                build(adapter, raw, key)
        selected.difference_update(keys + [source])
    if selected:
        parser.error(f"Unknown scene id: {sorted(selected)}")


if __name__ == "__main__":
    main()
