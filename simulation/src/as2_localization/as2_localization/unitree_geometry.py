"""Bare AS2 Unitree simulation. See docs/navigation/navigation-bench.md for FK coverage."""
import json
import os

from shared.as2 import LENGTH, WIDTH, PADDING, RADIUS, STOP_RADIUS


def enabled():
    return os.getenv("AS2_SIM_BASE") == "unitree" and os.getenv("AS2_SIM_FOOTPRINT") == "unitree"


def footprint(margin=PADDING):
    # Maxima over all collision links and visual meshes, rounded outward to mm.
    # This simulation has no arm. Do not use for a mounted PiPER or payload.
    front, rear, side = .469 + margin, .476 + margin, .306 + margin
    return [[front, side], [-rear, side], [-rear, -side], [front, -side]]


def stop_polygon():
    return footprint(PADDING + (STOP_RADIUS - RADIUS))


def configure(params):
    for key in ("global_costmap", "local_costmap"):
        layer = params[key][key]["ros__parameters"]
        layer.pop("robot_radius", None)
        # Use the same executable envelope as the independent stop monitor.
        layer.update(footprint=json.dumps(stop_polygon()), footprint_padding=0.)
    mppi = params["controller_server"]["ros__parameters"]["FollowPath"]
    for plugin in ("CostCritic", "TrajectoryValidator"):
        mppi.setdefault(plugin, {})["consider_footprint"] = True
    stop = params["collision_monitor"]["ros__parameters"]["CheckBase"]
    stop.pop("radius", None)
    stop.update(type="polygon", points=json.dumps(stop_polygon()))


def capsule_enabled():
    from . import sim_terrain
    return bool(enabled() and sim_terrain.adapter() and os.getenv("AS2_SIM_MONITOR") == "standing-capsule")


def standing_box():
    """Nominal standing body only. Does not cover the gait or payload."""
    x, y = LENGTH/2, WIDTH/2
    return [[x, y], [-x, y], [-x, -y], [x, -y]]
