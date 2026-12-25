"""Compare the same registered frames against two private GridMap executables."""
import os
from pathlib import Path
import struct
import subprocess
import sys

import numpy as np


def scenes():
    origin = np.array([.3, 0., .4])
    x, y = np.mgrid[-4:4:.042, -4:4:.042]
    floor = np.c_[x.ravel(), y.ravel(), np.zeros(x.size)]
    a, b = np.mgrid[-.31:.31:.008, .15:.72:.008]
    wall = np.c_[np.full(a.size, 1.025), a.ravel(), b.ravel()]
    background = origin + 3 * (wall - origin)

    def frame(points, offset=0., ground=floor):
        xyz = np.vstack((ground, points)).astype('<f4')
        return struct.pack('<I3d', len(xyz), *(origin + [0,offset,0])) + xyz.tobytes()

    # Same 80-cell central window as the original disappearing-wall replay.
    near, far = frame(wall), frame(background)
    yield 'removed', near, far
    # Control for the original synthetic floor extending behind the wall.
    # Remove floor rays blocked at the obstacle plane, and below-floor echoes.
    def visible_floor(half_width):
        t = (1.025-origin[0]) / (floor[:,0]-origin[0])
        blocked = ((t > 0) & (t < 1) & (abs(t*floor[:,1]) < half_width)
                   & (origin[2]*(1-t) >= .15))
        return floor[~blocked]

    above = background[:,2] >= 0
    solid = frame(wall, ground=visible_floor(.31))
    yield 'removed_visible', solid, frame(background[above])
    yield 'solid', solid, solid
    strip = abs(wall[:, 1]) < .025
    sparse = np.vstack((wall[strip][::5], background[~strip & above]))
    ground = visible_floor(.025)
    pole = frame(sparse, ground=ground)
    yield 'pole', pole, pole
    yield 'pole_origin_bias', pole, frame(sparse, .05, ground)


def replay(binary, params, initial, follow, mode):
    env = os.environ.copy()
    env.pop('SCAN_REPLAY_FULL', None)
    if mode == 'full':
        env['SCAN_REPLAY_FULL'] = '1'
    result = subprocess.run([binary, '--ros-args', '--params-file', params],
                            input=initial*12 + follow*20, stdout=subprocess.PIPE, check=True, env=env)
    rows = np.array([line.split()[1:] for line in result.stdout.splitlines()
                     if line.startswith(b'frame ')], dtype=float)
    if rows.shape != (32, 3):
        raise ValueError('Incomplete replay')
    return rows


if __name__ == '__main__':
    root, params = sys.argv[1:]
    for name, initial, follow in scenes():
        for mode in ('stock', 'full'):
            rows = replay(Path(root)/'replay', params, initial, follow, mode)
            if mode == 'stock':
                warmup = rows[:12,:2]
            elif not np.array_equal(warmup, rows[:12,:2]):
                raise ValueError('Initial maps disagree in probe window')
            after = rows[12:]
            clear = np.flatnonzero(after[:, 0] == 0)
            median, p95 = np.percentile(after[:, 2], [50,95])
            print(f'{name} {mode} occupied={rows[11,0]:.0f}->{after[-1,0]:.0f} '
                  f'first_empty={clear[0]+1 if len(clear) else "-"} '
                  f'collision={rows[11,1]:.0f}->{after[-1,1]:.0f} '
                  f'fusion_ms median={median:.2f} p95={p95:.2f}')
