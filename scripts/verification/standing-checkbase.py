"""Package fixed JT128 echoes without overriding the frozen Nav2 monitor."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from onboard.perception.lidar.nav_perception import ECHO_RADIUS_M, ECHO_SHAPE, echo_cells


def calibration(clouds):
    # This AS2 has identity LiDAR -> FAST-LIO body extrinsics. Never learn from
    # a single pose, or a stationary nearby obstacle could become a blind spot.
    # Same closed 3-cell ball as the dense dilation. Only visit occupied cells.
    offsets = np.indices((7, 7, 7)).reshape(3, -1).T - 3
    ball = offsets[(offsets**2).sum(axis=1) <= 9]
    fixed = np.ones(ECHO_SHAPE, dtype=bool)
    seen = set()
    for points in clouds:
        near = points[np.linalg.norm(points, axis=1) < ECHO_RADIUS_M]
        cells = np.zeros_like(fixed)
        cells[echo_cells(near)] = True
        seen.add(hashlib.sha256(cells).digest())
        # Radius 82.5 cells in an 86-cell half-grid leaves room for every offset.
        x, y, z = cells.nonzero()
        for dx, dy, dz in ball:
            cells[x + dx, y + dy, z + dz] = True
        fixed &= cells
    if len(seen) < 4 or not fixed.any():
        raise ValueError('Need four distinct JT128 reference segments with recurring echoes')
    return fixed


def prepare(reference, output, inputs):
    root = ROOT / 'onboard/navigation/config'
    files = json.loads(inputs.read_text(encoding='utf8')) if inputs else {}
    files['nav_perception.py'] = str(ROOT / 'onboard/perception/lidar/nav_perception.py')
    with np.load(reference, allow_pickle=False) as data:
        mask = calibration(data[key] for key in data.files)
    output.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(output / 'fixed_echoes.npz', mask=mask)
    raw = (root / 'navigation.yaml').read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    (output / 'navigation.yaml').write_bytes(raw)
    (output / 'navigation.yaml.sha256').write_bytes((digest + '  navigation.yaml\n').encode())
    meta = json.loads((root / 'configuration.json').read_bytes())
    meta['navigation_sha256'] = digest
    meta['adapters'].append('JT128 fixed echo mask on scan only')
    meta['reference_sha256'] = hashlib.sha256(reference.read_bytes()).hexdigest()
    (output / 'configuration.json').write_bytes(json.dumps(meta, indent=2).encode())
    for name in ('navigation.yaml', 'navigation.yaml.sha256', 'configuration.json', 'fixed_echoes.npz'):
        files[name] = str((output / name).resolve())
    (output / 'inputs.json').write_text(json.dumps(files, indent=2), encoding='utf8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('reference', type=Path, help='NPZ with one raw XYZ array in metres per independent scene')
    parser.add_argument('output', type=Path)
    parser.add_argument('--inputs', type=Path)
    args = parser.parse_args()
    prepare(args.reference, args.output, args.inputs)
