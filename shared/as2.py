"""Unitree As2 EDU standing dimensions (m), battery-inclusive mass (kg) and speed (m/s).

Source: https://www.unitree.com/cn/As2/ (As2 EDU column). No payload.
"""
from math import hypot

LENGTH, WIDTH, HEIGHT = .720, .378, .457
MASS = 20.
SPEED_MAX = 3.7
BODY_RADIUS = hypot(LENGTH, WIDTH) / 2

# Indoor simulation settings. These are not SportClient SpeedLevel or hardware limits.
# Conservative projection of sampled links and feet, rounded outwards (docs/architecture/as2-envelope.md).
SWEEP_RADIUS = .467
PADDING = .08
RADIUS = BODY_RADIUS + PADDING
STOP_RADIUS = RADIUS + .07
CRUISE = min(.5, SPEED_MAX)
SIDESTEP = .25
TURN = 1.4

# Existing Smac endpoint search radius, separate from station acceptance.
SMAC_TOLERANCE = .12

# Inspection acceptance in the localized map frame (m, rad).
GOAL_XY = .032
GOAL_YAW = .12
