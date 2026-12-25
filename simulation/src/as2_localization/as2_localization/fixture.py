"""Room surfaces for a synthetic scanner. Only the measurement generator sees true poses."""
from math import atan2, pi
import mujoco as mj
import numpy as np
from .arena import beams, boxes, ranges
from .geometry import planar, project, Odometry
from .registration import fixture, estimate

DEFAULT = dict(height=(.1, 1.2), distance=(.08, 15.), self_box=(-.3, -.2, .3, .2), bins=360)
ROOM = [(-4., -3., 4., 3.), (1.1, -.6, 1.6, 1.6), (-2.4, .9, -.8, 1.3)]


def series(offset=(0., 0.), *, bins=360):
    model = mj.MjModel.from_xml_string(f'<mujoco><worldbody>{boxes(ROOM)}</worldbody></mujoco>')
    data = mj.MjData(model)
    mj.mj_forward(model, data)
    angles = np.arange(360)*pi/180
    base = planar(*offset, 0.)
    scans, reference = fixture()
    odom = Odometry(np.eye(4))
    mount = np.eye(4)
    mount[2, 3] = .4  # synthetic scanner only
    # Only the range sensor sees the true pose. Odometry uses independent noisy landmarks.
    for i, (pose, truth) in enumerate(zip(estimate(scans), reference)):
        sensor = base @ truth @ mount
        rays = beams(angles + atan2(sensor[1, 0], sensor[0, 0]))
        hits = ranges(model, data, sensor[:3, 3], rays)
        xyz = (rays @ sensor[:3, :3]) * hits[:, None]
        flat, body, velocity = odom.observe(10**9+i*100_000_000, pose)
        scan = project(xyz, body @ mount, **dict(DEFAULT, bins=bins))
        yield flat, velocity, scan
