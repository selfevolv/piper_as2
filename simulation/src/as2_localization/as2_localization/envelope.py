"""Candidate planar footprint from sampled visualization poses, not a certified gait."""
import json
import os
from math import isfinite

from shared.as2 import LENGTH, WIDTH, PADDING, STOP_RADIUS, RADIUS, HEIGHT


def sampled_footprint(margin=0.):
    """Union of the nominal body and the measured sweep, rounded outward to mm.

    Regenerate the measured extrema with scripts/mapping/walk-footprint.py.
    Coordinates are metres in base_footprint, counterclockwise from front left.
    """
    if not isfinite(margin) or margin < 0:
        raise ValueError("Invalid footprint padding")
    front = max(LENGTH/2, .338) + margin
    rear = max(LENGTH/2, .436) + margin
    half = max(WIDTH/2, .276) + margin
    return [[front, half], [-rear, half], [-rear, -half], [front, -half]]


def polygon_sim():
    return os.getenv("AS2_SIM_FOOTPRINT") == "polygon" and os.getenv("AS2_SIM_BASE", "planar") == "planar"


def sweep_box():
    (front, half), (back, _) = sampled_footprint()[:2]
    return (f'<geom name="sweep" type="box" pos="{(front+back)/2} 0 0" '
            f'size="{(front-back)/2} {half} {HEIGHT/2}" mass="0"/>')


def configure_polygon(params):
    """Apply the sampled planar envelope once per layer, without Nav2's extra padding."""
    for name in ("global_costmap", "local_costmap"):
        layer = params[name][name]["ros__parameters"]
        layer.pop("robot_radius", None)
        layer.update(footprint=json.dumps(sampled_footprint(PADDING)), footprint_padding=0.)
    controller = params["controller_server"]["ros__parameters"]["FollowPath"]
    for key in ("CostCritic", "TrajectoryValidator"):
        controller.setdefault(key, {})["consider_footprint"] = True
    stop = params["collision_monitor"]["ros__parameters"]["CheckBase"]
    stop.pop("radius", None)
    stop.update(type="polygon", points=json.dumps(sampled_footprint(PADDING + (STOP_RADIUS-RADIUS))))
