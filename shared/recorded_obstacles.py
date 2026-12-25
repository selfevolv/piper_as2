"""CMU observation sources for the isolated recorded-cloud Nav2 comparison."""
import numpy as np


def endpoints(relative, heights, yaw, bins, near, far, ground_range, ground, obstacle):
    """Return hit and clearing-only endpoints in the level sensor frame.

    relative is sensor-relative XYZ with map axes. A missing return contributes
    no ray. A ground return behind a nearer obstacle cannot clear that obstacle.
    """
    radius = np.linalg.norm(relative, axis=1)
    valid = (radius > near) & (radius < far) & np.isfinite(heights)
    xy = relative[:, :2]
    bearing = np.arctan2(xy[:, 1], xy[:, 0])-yaw
    sector = np.rint((bearing+np.pi)*bins/(2*np.pi)).astype(int) % bins
    distances = np.hypot(*xy.T)
    hits = np.flatnonzero(valid & (heights >= obstacle[0]) & (heights <= obstacle[1]))
    order = hits[np.argsort(distances[hits])]
    nearest = order[np.unique(sector[order], return_index=True)[1]]
    limits = np.full(bins, np.inf)
    limits[sector[nearest]] = distances[nearest]
    floor = valid & (radius < ground_range) & (heights >= ground[0]) & (heights < ground[1])
    floor &= distances < limits[sector]
    c, s = np.cos(yaw), np.sin(yaw)
    rotation = np.array([[c, -s], [s, c]])
    return xy[nearest] @ rotation, xy[floor] @ rotation


def configure(params):
    """Keep Nav2's existing range limits and the separate safety scan."""
    for key in ("global_costmap", "local_costmap"):
        layer = params[key][key]["ros__parameters"]["obstacle_layer"]
        layer["scan"].update(data_type="PointCloud2", topic="/measured_hits")
        layer.update(observation_sources="scan ground",
                     ground=dict(layer["scan"], topic="/measured_ground", marking=False, clearing=True))
