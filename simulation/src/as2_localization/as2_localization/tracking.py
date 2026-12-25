"""Nav2 configuration for the isolated planar MuJoCo plant."""
import hashlib
import importlib.util
import json
from copy import deepcopy
import os
from pathlib import Path

from shared.as2 import GOAL_XY, GOAL_YAW, RADIUS, CRUISE, SIDESTEP, SMAC_TOLERANCE, STOP_RADIUS, TURN


NAVIGATION = Path(__file__).resolve().parents[4] / "onboard/navigation"
ONBOARD = NAVIGATION / "config"


def experimental():
    profile = os.getenv("AS2_NAV_PROFILE", "onboard")
    if profile not in ("onboard", "experimental"):
        raise ValueError("AS2_NAV_PROFILE must be onboard or experimental")
    return profile == "experimental"


def onboard_settings(map_yaml):
    """Use the release loader directly, without installing ROS or simulation code onboard."""
    spec = importlib.util.spec_from_file_location("as2_nav_launch", NAVIGATION / "stack/nav_launch.py")
    launch = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launch)
    source = ONBOARD / "navigation.yaml"
    provenance = json.loads((ONBOARD / "configuration.json").read_text(encoding="utf8"))
    if hashlib.sha256(source.read_bytes()).hexdigest() != provenance["navigation_sha256"]:
        raise ValueError("navigation.yaml does not match configuration.json")
    config = launch.normalize(launch.verified_parameters(source), map_yaml.parent, source,
                              [os.environ["CONDA_PREFIX"]])
    for name in (*launch.MANAGED, "lifecycle_manager"):
        config[name]["ros__parameters"]["use_sim_time"] = True
    for name in ("global_costmap", "local_costmap"):
        config[name][name]["ros__parameters"]["use_sim_time"] = True
    config["map_server"]["ros__parameters"]["yaml_filename"] = str(map_yaml.resolve())
    for name in ("navigate.xml", "navigate-free.xml"):
        if not (ONBOARD / name).is_file():
            raise FileNotFoundError(ONBOARD / name)
    programs = list(launch.NODES)
    remap_commands(programs)
    return programs, config


def configure(programs, params, *, diagnostics=None):
    if "planner_server" not in params:
        return
    if not experimental():
        if diagnostics is not None:
            diagnostics.update(parameter_summary(params))
        return
    programs.insert(-1, ("nav2_controller", "controller_server"))
    params["lifecycle_manager"]["ros__parameters"]["node_names"].append("controller_server")
    params["controller_server"] = {"ros__parameters":dict(
        use_sim_time=True, controller_frequency=10., failure_tolerance=.5,
        min_x_velocity_threshold=.001, min_y_velocity_threshold=.001,
        min_theta_velocity_threshold=.001,
        controller_plugins=["FollowPath"], goal_checker_plugins=["goal_checker"],
        progress_checker=dict(plugin="nav2_controller::SimpleProgressChecker",
                              required_movement_radius=.16, movement_time_allowance=12.),
        goal_checker=dict(plugin="nav2_controller::SimpleGoalChecker", xy_goal_tolerance=GOAL_XY,
                          yaw_goal_tolerance=GOAL_YAW, stateful=False),
        progress_checker_plugins=["progress_checker"])}
    obstacle = dict(plugin="nav2_costmap_2d::ObstacleLayer", enabled=True,
                    observation_sources="scan", scan=dict(
                        topic="/scan", data_type="LaserScan", clearing=True, marking=True,
                        obstacle_max_range=10., raytrace_max_range=12., min_obstacle_height=-.1))
    common = dict(robot_radius=RADIUS, transform_tolerance=.55, update_frequency=8.,
                  publish_frequency=3., always_send_full_costmap=True,
                  obstacle_layer=obstacle,
                  inflation_layer=dict(plugin="nav2_costmap_2d::InflationLayer",
                                       inflation_radius=.86, cost_scaling_factor=4.))
    params["global_costmap"]["global_costmap"]["ros__parameters"].update(
        plugins=["static_layer", "obstacle_layer", "inflation_layer"], **common)
    local = dict(use_sim_time=True, global_frame="odom", robot_base_frame="base_footprint",
                 resolution=.05, rolling_window=True, width=5, height=5,
                 plugins=["obstacle_layer", "inflation_layer"], **deepcopy(common))
    params["local_costmap"] = {"local_costmap":{"ros__parameters":local}}
    configure_lyrical(programs, params)
    from .envelope import polygon_sim, configure_polygon
    if polygon_sim():
        configure_polygon(params)
    if diagnostics is not None:
        diagnostics.update(parameter_summary(params))


def configure_lyrical(programs, params):
    share = Path(os.environ["CONDA_PREFIX"]) / "share"
    lattice = share / "nav2_smac_planner/sample_primitives/5cm_resolution/0.5m_turning_radius/omni/output.json"
    metadata = json.loads(lattice.read_text())["lattice_metadata"]
    resolution = params["global_costmap"]["global_costmap"]["ros__parameters"]["resolution"]
    if metadata["motion_model"] != "omni" or metadata["grid_resolution"] != resolution:
        raise ValueError("Omni lattice and global costmap resolution must match")
    # Only Smac consumes the lattice. MPPI needs finer near-wall costs than
    # the global grid can represent (see docs/navigation/navigation-bench.md).
    params["local_costmap"]["local_costmap"]["ros__parameters"]["resolution"] = .02
    planner = params["planner_server"]["ros__parameters"]
    planner["GridBased"] = dict(
        plugin="nav2_smac_planner::SmacPlannerLattice", allow_unknown=False,
        tolerance=SMAC_TOLERANCE, lattice_filepath=str(lattice))
    planner["planner_plugins"].append("FreeHeading")
    planner["FreeHeading"] = dict(planner["GridBased"], goal_heading_mode="ALL_DIRECTION")
    max_speed = [CRUISE, SIDESTEP, TURN]
    min_speed = [-.35, -SIDESTEP, -TURN]
    accel = [1.5, 1.5, 2.5]
    decel = [-value for value in accel]
    params["controller_server"]["ros__parameters"]["FollowPath"] = dict(
        plugin="nav2_mppi_controller::MPPIController", motion_model="omni",
        omni=dict(plugin="mppi::OmniMotionModel"), model_dt=.1, time_steps=24, batch_size=2000,
        publish_optimal_trajectory=True,
        vx_max=max_speed[0], vx_min=min_speed[0], vy_max=max_speed[1], wz_max=max_speed[2],
        transform_tolerance=.5, ax_max=accel[0], ax_min=decel[0],
        ay_max=accel[1], ay_min=decel[1], az_max=accel[2],
        GoalCritic=dict(cost_weight=10.),
        critics=["ConstraintCritic", "CostCritic", "GoalCritic", "GoalAngleCritic",
                 "PathAlignCritic", "PathFollowCritic", "PathAngleCritic", "PreferForwardCritic"])

    if os.getenv("AS2_SIM_BASE") == "unitree":
        # More weight on terminal position for a
        # chassis with delayed, nonlinear low-speed response.
        params["controller_server"]["ros__parameters"]["FollowPath"].update(
            GoalCritic=dict(cost_weight=20.))

    def add(package, name, **settings):
        programs.insert(-1, (package, name))
        params["lifecycle_manager"]["ros__parameters"]["node_names"].append(name)
        params[name] = {"ros__parameters": dict(use_sim_time=True, **settings)}

    # The smoother defaults clamp lateral acceleration to zero, even with vy enabled.
    add("nav2_velocity_smoother", "velocity_smoother", smoothing_frequency=10., velocity_timeout=.5,
        max_velocity=max_speed, min_velocity=min_speed,
        max_accel=accel, max_decel=decel)
    add("nav2_collision_monitor", "collision_monitor", base_frame_id="base_footprint", odom_frame_id="odom",
        cmd_vel_in_topic="cmd_vel_smoothed", cmd_vel_out_topic="cmd_vel", transform_tolerance=.5,
        state_topic="collision_monitor_state",
        source_timeout=1., observation_sources=["scan"], scan=dict(type="scan", topic="scan"),
        polygons=["CheckBase"], CheckBase=dict(type="circle", radius=STOP_RADIUS, action_type="stop",
                                               min_points=2, visualize=False))
    add("nav2_behaviors", "behavior_server", robot_base_frame="base_footprint")
    add("nav2_route", "route_server", base_frame="base_footprint",
        edge_cost_functions=["DistanceScorer"], DistanceScorer=dict(plugin="nav2_route::DistanceScorer"))
    # A cold FollowPath acknowledgement in WSL can take several hundred ms, past Nav2's 20 ms default.
    add("nav2_bt_navigator", "bt_navigator", robot_base_frame="base_footprint",
        transform_tolerance=.5, default_server_timeout=750, default_cancel_timeout=500,
        navigators=["navigate_to_pose"],
        navigate_to_pose=dict(plugin="nav2_bt_navigator::NavigateToPoseNavigator"))
    from . import sim_terrain, unitree_geometry
    if unitree_geometry.enabled():
        unitree_geometry.configure(params)
    if sim_terrain.adapter():
        sim_terrain.configure(params)
        params["controller_server"]["ros__parameters"]["progress_checker"]["plugin"] = (
            "nav2_controller::PoseProgressChecker")
        monitor = params["collision_monitor"]["ros__parameters"]
        if unitree_geometry.capsule_enabled():
            monitor["CheckBase"]["points"] = json.dumps(unitree_geometry.standing_box())
        else:
            monitor["polygons"].append("FootprintApproach")
            monitor["FootprintApproach"] = dict(
                monitor["CheckBase"], action_type="approach",
                time_before_collision=1.2, simulation_time_step=.1)
        routes = params["route_server"]["ros__parameters"]
        routes["edge_cost_functions"].append("CostmapScorer")
        # A blocked centerline raises edge cost. Smac still has to find a
        # collision-free path, and the tracker can ask for a different edge.
        routes.update(costmap_topic="global_costmap/costmap_raw", aggregate_blocked_ids=False,
                      CostmapScorer=dict(plugin="nav2_route::CostmapScorer", invalid_on_collision=False),
                      operations=["CollisionMonitor"],
                      CollisionMonitor=dict(plugin="nav2_route::CollisionMonitor", reroute_on_collision=True))
    remap_commands(programs)


def remap_commands(programs):
    # Only the monitor publishes the final velocity consumed by the synthetic plant.
    for i, (package, name) in enumerate(programs):
        if name == "route_server":
            # PathConverter also publishes "plan". Keep the raw network
            # polyline out of the Smac preview and station endpoint check.
            programs[i] = (package, name, "-r", "plan:=route_plan")
        elif name in ("controller_server", "behavior_server", "velocity_smoother"):
            programs[i] = (package, name, "-r", "cmd_vel:=cmd_vel_nav")


def parameter_summary(params):
    """Startup configuration, with omitted options resolved against Nav2 1.5.2."""
    server = params["controller_server"]["ros__parameters"]
    controller = server["FollowPath"]
    local = params["local_costmap"]["local_costmap"]["ros__parameters"]
    smoother = params["velocity_smoother"]["ros__parameters"]
    rows = {}

    def add(group, settings, key, default, unit=""):
        value = settings.get(key, default)
        source = "AS2 启动配置" if key in settings else "Nav2 1.5.2 源码"
        rows[key] = dict(value=value, default=default, unit=unit, source=source, group=group, reload=True)

    for key, default in (("vx_max", .5), ("vx_min", -.35), ("vy_max", .5)):
        add("运动能力", controller, key, default, "m/s")
    add("运动能力", controller, "wz_max", 1.9, "rad/s")
    for key, default in (("ax_max", 3.), ("ax_min", -3.), ("ay_max", 3.), ("ay_min", -3.)):
        add("运动能力", controller, key, default, "m/s²")
    add("运动能力", controller, "az_max", 3.5, "rad/s²")
    add("预测采样", controller, "model_dt", .05, "s")
    add("预测采样", controller, "time_steps", 56)
    add("预测采样", controller, "batch_size", 1000)
    add("障碍物避让", local, "resolution", .05, "m")
    add("障碍物避让", local["inflation_layer"], "inflation_radius", .55, "m")
    add("障碍物避让", local["inflation_layer"], "cost_scaling_factor", 10.)
    add("路径跟踪", server, "controller_frequency", 20., "Hz")
    for key, weight in (("PathAngleCritic", 2.2), ("PreferForwardCritic", 5.)):
        name = key + ".cost_weight"
        add("运动方向", {name: controller[key]["cost_weight"]} if key in controller else {}, name, weight)
    add("目标到达", server["goal_checker"], "xy_goal_tolerance", .25, "m")
    add("目标到达", server["goal_checker"], "yaw_goal_tolerance", .25, "rad")
    add("运动平滑", smoother, "smoothing_frequency", 20., "Hz")
    add("运动平滑", smoother, "velocity_timeout", 1., "s")
    add("验证调试", controller, "publish_optimal_trajectory", False)
    return rows
