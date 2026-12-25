"""Parameters and process supervision for isolated ROS integration tests."""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import signal
import shutil
import subprocess
import tempfile
import time

from shared.lio_map import FREE_THRESHOLD, TAG, PCD
from .loopback import profiles
from . import tracking

LYRICAL = os.getenv("ROS_DISTRO") == "lyrical"


def map_server_yaml(work):
    path = work / "room.yaml"
    if not (work/PCD).is_file() or not path.read_text(encoding="utf8").startswith(TAG):
        raise ValueError("A FAST-LIO2 cloud map is required")
    import yaml
    meta = yaml.safe_load(path.read_text(encoding="utf8"))
    if not isinstance(meta, dict):
        raise ValueError("invalid map metadata")
    if (meta.get("image") == "room.pgm" and meta.get("mode") == "trinary"
            and meta.get("negate") == 0 and meta.get("free_thresh") == .25):
        # Keep the original YAML, its fingerprint and map-bound tasks intact.
        path = work / "room-nav2.yaml"
        meta["free_thresh"] = FREE_THRESHOLD
        path.write_text(yaml.safe_dump(meta), encoding="utf8")
    return path


def settings(mode, work):
    if mode == "mapping":
        return [], {}
    if mode != "localization":
        raise ValueError("Unsupported navigation mode")
    if not tracking.experimental():
        from . import sim_terrain
        programs, config = tracking.onboard_settings(map_server_yaml(work))
        sim_terrain.adapt_sensors(config)
        return programs, config
    common = dict(use_sim_time=True)
    configs = dict(
        map_server=dict(**common, yaml_filename=str(map_server_yaml(work)), frame_id="map"),
        planner_server=dict(**common, planner_plugins=["GridBased"]),
        lifecycle_manager=dict(**common, autostart=True, bond_timeout=0.,
                               node_names=["map_server", "planner_server"]))
    programs = [("nav2_map_server", "map_server"), ("nav2_planner", "planner_server"),
                ("nav2_lifecycle_manager", "lifecycle_manager")]
    params = {name: {"ros__parameters":value} for name, value in configs.items()}
    costmap = dict(**common, global_frame="map", robot_base_frame="base_footprint",
                   resolution=.05, track_unknown_space=True,
                   static_layer=dict(plugin="nav2_costmap_2d::StaticLayer",
                                     map_subscribe_transient_local=True))
    params["global_costmap"] = dict(global_costmap={"ros__parameters":costmap})
    return programs, params


def require_isolation():
    if (os.getenv("ROS_DOMAIN_ID") != ("76" if LYRICAL and os.getenv("AS2_NAV_BENCH") == "1" else "75")
            or (not LYRICAL and os.getenv("ROS_LOCALHOST_ONLY") != "1")
            or (LYRICAL and (os.getenv("ROS_AUTOMATIC_DISCOVERY_RANGE") != "SYSTEM_DEFAULT"
                             or os.getenv("ROS_STATIC_PEERS")))
            or os.getenv("RMW_IMPLEMENTATION") != "rmw_cyclonedds_cpp"
            or os.getenv("CYCLONEDDS_URI") not in profiles(LYRICAL)):
        raise RuntimeError("requires isolated loopback configuration")


@contextmanager
def isolated_ros():
    import rclpy
    require_isolation()
    rclpy.init()
    try:
        yield
    finally:
        rclpy.try_shutdown()


@contextmanager
def services(node, work, configure=None):
    """Keep ROS services inside the lifetime of their owning simulation node."""
    try:
        if node.mode == "unmapped":
            # Only the plant and measured sensors run until an explicit survey or map selection.
            yield ()
        else:
            with _processes(node, work, configure) as children:
                yield children
    finally:
        node.destroy_node()


def timing_environment(node, config):
    """Only the controller child sees the optional pluginlib overlay."""
    choice = os.getenv("AS2_MPPI_TIMING")
    required = choice == "1"
    if not tracking.experimental() or not LYRICAL or "controller_server" not in config:
        return None
    if not required and (choice is not None or os.getenv("AS2_NAV_BENCH") != "1"):
        return None
    source = Path(__file__).resolve().parents[3]
    lab = source.parent / ".cache/ros-lab/lyrical"
    if not required and not (lab/"timing-active").exists():
        return None
    name = (lab/"timing-active").read_text().strip()
    if not name.startswith("timing-") or Path(name).name != name:
        raise ValueError("Invalid timing overlay")
    overlay = lab/name
    prefix = Path(os.environ["CONDA_PREFIX"]).resolve()
    files = (source/"bench/timed_mppi.cpp", source/"build/lyrical-linux-64.lock", overlay/"lib/libas2_timed_mppi.so")
    if ((overlay/"ros-prefix").read_text().strip() != str(prefix)
            or (overlay/"sha256").read_text().splitlines() !=
            [hashlib.sha256(file.read_bytes()).hexdigest() for file in files]):
        if not required:
            node.get_logger().warning("Ignoring stale timing overlay, rebuild with simulation/build/build-timing.sh")
            return None
        raise RuntimeError("Rebuild the local Lyrical timing overlay")
    server = config["controller_server"]["ros__parameters"]
    if server["FollowPath"]["plugin"] != "nav2_mppi_controller::MPPIController":
        raise ValueError("Timing requires the official MPPI plugin")
    server["FollowPath"]["plugin"] = "as2_sim::TimedMPPI"
    node.timing_hz = server["controller_frequency"]
    return dict(os.environ, AMENT_PREFIX_PATH=str(overlay)+os.pathsep+str(prefix))


def free_heading_tree(work, network):
    if not tracking.experimental():
        return str(tracking.ONBOARD / "navigate-free.xml")
    return str(work / ("routing-free.xml" if network else "navigate-free.xml"))


def route_first_tree(tree, share, planner, controller, checker):
    """Try Nav2's dense graph path once before the hybrid recovery tree."""
    from copy import deepcopy
    import xml.etree.ElementTree as ET

    candidate = deepcopy(tree)
    bt = candidate.find("BehaviorTree")
    hybrid = bt[0]
    entry = ET.Element("Fallback", name="TrackRouteOrPlan")
    bt[0] = entry
    direct = ET.SubElement(entry, "Sequence", name="TrackDenseRoute")
    upstream = ET.parse(share / "navigate_on_route_graph_w_recovery.xml")
    route = upstream.find(".//Sequence[@name='ComputeAndSmoothRoute']")
    direct.append(route.find("ComputeRoute"))
    first, last = route.findall("ReactiveSequence")
    # Keep the official first-mile distance. An on-graph start skips only
    # the connector. A failed connector must never fall through to FollowPath.
    for part in (first, last):
        for node in list(part):
            if node.tag in ("GetCurrentPose", "GetPoseFromPath"):
                direct.append(node)
        branch = direct
        if part is first:
            near = part.find("Inverter/ArePosesNear")
            branch = ET.SubElement(direct, "Fallback")
            branch.append(near)
            branch = ET.SubElement(branch, "Sequence")
        # Always plan to the requested pose. Skipping the last connector
        # within XY tolerance would add the graph offset to the stop error.
        connector = part.find("ComputePathToPose")
        connector.set("planner_id", planner)
        branch.append(connector)
        branch.append(part.find("ConcatenatePaths"))
    # Validate the assembled path before handoff. ValidatePath writes
    # collision_poses on a validity result, not on service / TF failure.
    ET.SubElement(direct, "UnsetBlackboard", key="dense_collisions")
    check = ET.SubElement(direct, "ValidatePath", path="{route_path}",
                          consider_unknown_as_obstacle="true", collision_poses="{dense_collisions}")
    # Only the graph reference is checked against the static layer here.
    # MPPI, the trajectory validator and Smac retain the live costmaps.
    if os.getenv("AS2_SIM_ROUTE_STATIC_CHECK") == "1":
        check.set("layer_name", "static_layer")
    ET.SubElement(direct, "UnsetBlackboard", key="dense_collisions")
    action = upstream.find(".//FollowPath")
    action.attrib.update(path="{route_path}", controller_id=controller, goal_checker_id=checker)
    direct.append(action)
    recover = ET.SubElement(entry, "Sequence", name="PlanDetour")
    # Only physical path / controller failures can initiate a detour.
    errors = ET.SubElement(recover, "Fallback")
    ET.SubElement(errors, "WasEntryUpdated", entry="{dense_collisions}")
    ET.SubElement(errors, "AreErrorCodesPresent", error_code="{follow_path_error_code}",
                  error_codes_to_check="103;104;105;106")
    ET.SubElement(errors, "AreErrorCodesPresent", error_code="{compute_path_error_code}",
                  error_codes_to_check="205;206;208")
    recover.append(hybrid)
    return candidate


def configure_navigation(config, work, network):
    """Only the experimental profile generates trees from installed Nav2 examples."""
    if not tracking.experimental():
        return
    import xml.etree.ElementTree as ET

    share = Path(os.environ["CONDA_PREFIX"]) / "share/nav2_bt_navigator/behavior_trees"
    direct = ET.parse(share / "navigate_to_pose_w_replanning_and_recovery.xml")
    server = config["controller_server"]["ros__parameters"]
    xy = server["goal_checker"]["xy_goal_tolerance"]
    server["position_checker"] = dict(plugin="nav2_controller::PositionGoalChecker",
                                      xy_goal_tolerance=xy, stateful=False)
    server["goal_checker_plugins"] = ["goal_checker", "position_checker"]
    from . import sim_terrain
    if sim_terrain.adapter():
        if network and os.getenv("AS2_SIM_AGGREGATE_BLOCKED_IDS") == "1":
            # Nav2 retains blocked edge IDs only for this route-tracking action.
            config["route_server"]["ros__parameters"]["aggregate_blocked_ids"] = True
        if os.getenv("AS2_SIM_STOPPED_GOAL") == "1":
            server["goal_checker"]["plugin"] = "nav2_controller::StoppedGoalChecker"
        handler = {}
        if os.getenv("AS2_SIM_PATH_INVERSION") == "1":
            handler["enforce_path_inversion"] = True
        if os.getenv("AS2_SIM_PATH_ROTATION") == "1":
            handler["enforce_path_rotation"] = True
        if search := os.getenv("AS2_SIM_PATH_SEARCH_M"):
            handler["max_robot_pose_search_dist"] = float(search)
        if handler:
            server["PathHandler"] = dict(plugin="nav2_controller::FeasiblePathHandler", **handler)
    shim = os.getenv("AS2_SIM_ROTATION_SHIM") if sim_terrain.adapter() else None
    if shim:
        # Lyrical scopes all MPPI parameters under primary_controller.
        # Keep ordinary stops on MPPI, including their free final heading.
        from copy import deepcopy
        primary = deepcopy(server["FollowPath"])
        server["controller_plugins"].append("HeadingShim")
        server["HeadingShim"] = dict(
            plugin="nav2_rotation_shim_controller::RotationShimController",
            primary_controller=primary, rotate_to_goal_heading=True,
            use_path_orientations=os.getenv("AS2_SIM_SHIM_PATH_YAW") == "1",
            rotate_to_heading_angular_vel=primary["wz_max"], max_angular_accel=primary["az_max"])
    tree = direct
    if network:
        tree = ET.parse(share / "navigate_w_routing_global_planning_and_control_w_recovery.xml")
        config["route_server"]["ros__parameters"]["graph_filepath"] = str(network)
        tree.find(".//RemovePassedGoals").attrib.pop("radius", None)
        # Recheck remaining hints on every replan. The operator's goal is
        # appended afterwards, never exposed to RemoveInCollisionGoals.
        route = tree.find(".//AppendGoalPoseToGoals/..")
        append = route.find("AppendGoalPoseToGoals")
        route.remove(append)
        planning = tree.find(".//RemovePassedGoals/..")
        # A polygon outline can miss an obstacle fully inside the footprint.
        # Check its center against Nav2 INSCRIBED_INFLATED_OBSTACLE first.
        planning.insert(0, ET.Element(
            "RemoveInCollisionGoals", input_goals="{route_goals}", output_goals="{clear_centers}",
            use_footprint="false", cost_threshold="253", consider_unknown_as_obstacle="true"))
        planning.insert(1, ET.Element(
            "RemoveInCollisionGoals", input_goals="{clear_centers}", output_goals="{route_goals}",
            use_footprint="true", consider_unknown_as_obstacle="true"))
        planning.insert(2, ET.Element("RemovePassedGoals", input_goals="{route_goals}",
                                      output_goals="{route_goals}"))
        append.set("input_goals", "{route_goals}")
        append.set("output_goals", "{station_goals}")
        planning.insert(3, append)
        planning[4].set("input_goals", "{station_goals}")
        planning[4].set("output_goals", "{station_goals}")
        next_goals = planning.find("GetNextFewGoals")
        if next_goals is not None:
            next_goals.set("input_goals", "{station_goals}")
        # Only reuse a path to this station. Short route fragments still need
        # RemovePassedGoals / GetNextFewGoals to advance the route.
        reuse = direct.find(".//ReactiveSequence[@name='CheckIfNewPathNeeded']")
        nearby = reuse.find("IsGoalNearby")
        reuse.insert(list(reuse).index(nearby), ET.Element(
            "GetPoseFromPath", path="{path}", index="-1", pose="{route_path_end}"))
        reuse.insert(list(reuse).index(nearby), ET.Element(
            "ArePosesNear", ref_pose="{route_path_end}", target_pose="{goal}", tolerance=str(xy)))
        recovery = tree.find(".//RecoveryNode[@name='ComputePathToPose']")
        fallback = ET.Element("Fallback", name="FallbackComputePathToPose")
        fallback.extend([reuse, recovery[0]])
        recovery[0] = fallback
        if network and "CollisionMonitor" in config["route_server"]["ros__parameters"].get("operations", []):
            # Track route operations alongside the stock hybrid tree. Only
            # FollowPath can complete a station. Halt both on cancel/recovery.
            parent = tree.find(".//PipelineSequence/..")
            pipeline = parent.find("PipelineSequence")
            parallel = ET.Element("Parallel", success_count="1", failure_count="1")
            track_sequence = ET.SubElement(parallel, "Sequence")
            ET.SubElement(track_sequence, "Script", code="rerouted := false; route_ready := false; route_done := false; final_path := false")
            # Tracking may find no alternate edge even when Smac can go
            # around a box inside the original corridor. Fall back to the
            # stock ComputeRoute branch, never to an unchecked path.
            tracked = ET.SubElement(track_sequence, "Fallback")
            operation = ET.SubElement(tracked, "Sequence")
            ET.SubElement(operation, "ComputeAndTrackRoute", goal="{goal}", use_poses="true",
                          route="{tracked_route}", path="{tracked_route_path}", rerouted="{rerouted}",
                          error_code_id="{compute_route_error_code}", error_msg="{compute_route_error_msg}")
            # The last survey node is not the station. Once tracking finishes,
            # hand the off-graph leg to the stock direct planner. Do not reuse
            # a path to a nearby graph node as if it were the direct plan.
            ET.SubElement(operation, "Script", code="route_done = true")
            ET.SubElement(tracked, "Script", code="rerouted = false")
            reuse.insert(0, ET.Element("ScriptCondition", code="!route_done || final_path"))
            select = ET.Element("IfThenElse")
            ET.SubElement(select, "ScriptCondition", code="route_done")
            final = ET.SubElement(select, "Sequence")
            final.append(direct.find(".//ComputePathToPose"))
            ET.SubElement(final, "Script", code="final_path = true")
            select.append(fallback[1])
            fallback[1] = select
            ET.SubElement(ET.SubElement(track_sequence, "KeepRunningUntilFailure"), "AlwaysSuccess")
            parallel.append(pipeline)
            parent[list(parent).index(pipeline)] = parallel
            # Use tracker feedback when a route operation has rerouted. The
            # ordinary query also covers startup and off-network final travel.
            # The route monitor owns edge changes. Re-querying the nearest
            # node whenever a *centerline* is blocked reintroduces passed
            # waypoints while Smac is already following a valid detour.
            route_check = tree.find(".//ReactiveSequence[ValidatePath]")
            route_check.remove(route_check.find("ValidatePath"))
            ET.SubElement(route_check, "ScriptCondition", code="route_ready && !rerouted")
            ET.SubElement(route, "Script", code="route_ready = true; rerouted = false")
            query = route.find("ComputeRoute")
            choose = ET.Element("Fallback")
            changed = ET.SubElement(choose, "Sequence")
            ET.SubElement(changed, "ScriptCondition", code="rerouted == true")
            for src, dst in (("tracked_route", "route"), ("tracked_route_path", "route_path")):
                ET.SubElement(changed, "SetBlackboard", value="{" + src + "}", output_key=dst)
            choose.append(query)
            route[list(route).index(query)] = choose

    # In the live obstacle experiment, keep sensor history during recovery.
    if network and "CollisionMonitor" in config["route_server"]["ros__parameters"].get("operations", []):
        for check in tree.iter("ValidatePath"):
            check.set("consider_unknown_as_obstacle", "true")
        for parent in list(tree.iter()):
            for child in list(parent):
                if child.tag == "RecoveryNode" and child[1].find("ClearEntireCostmap") is not None:
                    parent[list(parent).index(child)] = child[0]
                elif child.get("name") == "ClearingActions":
                    parent.remove(child)

    standard = work / ("routing.xml" if network else "navigate.xml")
    config["bt_navigator"]["ros__parameters"]["default_nav_to_pose_bt_xml"] = str(standard)
    for path, planner, checker in [(standard, "GridBased", "goal_checker"),
                                   (free_heading_tree(work, network), "FreeHeading", "position_checker")]:
        tree.find(".//PlannerSelector").set("default_planner", planner)
        if shim:
            controller = "HeadingShim" if checker == "goal_checker" else "FollowPath"
            tree.find(".//ControllerSelector").set("default_controller", controller)
        # Lyrical's stock FollowPath omits goal_checker_id. With two checkers
        # the server cannot infer which one to use from an empty ID.
        selector = tree.find(".//GoalCheckerSelector")
        if selector is not None:
            selector.set("default_goal_checker", checker)
        tree.find(".//FollowPath").set("goal_checker_id", checker)
        output = tree
        if network and sim_terrain.adapter() and os.getenv("AS2_SIM_ROUTE_FIRST") == "1":
            controller = tree.find(".//ControllerSelector").get("default_controller", "FollowPath")
            output = route_first_tree(tree, share, planner, controller, checker)
        # Nav2 also registers the installed templates in the same BT factory.
        main = output.find("BehaviorTree")
        if main is not None:
            tree_id = ("AS2Routing" if network else "AS2Navigate") + planner
            main.set("ID", tree_id)
            output.getroot().set("main_tree_to_execute", tree_id)
        ET.indent(output)
        output.write(path, encoding="utf-8")


@contextmanager
def _processes(node, work, configure):
    import yaml

    mode = node.mode

    programs, config = settings(mode, work)
    if configure:
        configure(programs, config)
    from .lio_bridge import configure_lio
    configure_lio(programs, config)
    if mode == "localization":
        network = getattr(getattr(node, "navigator", None), "network", None)
        if tracking.experimental() and not network:
            programs[:] = [p for p in programs if p[1] != "route_server"]
            config.pop("route_server", None)
            config["lifecycle_manager"]["ros__parameters"]["node_names"].remove("route_server")
        if getattr(node, "scan_reference", False):
            if not tracking.experimental():
                raise ValueError("SCAN requires AS2_NAV_PROFILE=experimental")
            unused = {"planner_server", "controller_server", "behavior_server", "bt_navigator"}
            programs[:] = [p for p in programs if p[1] not in unused]
            names = config["lifecycle_manager"]["ros__parameters"]["node_names"]
            names[:] = [name for name in names if name not in unused]
            config["route_server"]["ros__parameters"].update(
                graph_filepath=str(network), edge_cost_functions=["DistanceScorer"])
            config["route_server"]["ros__parameters"].pop("operations", None)
        else:
            configure_navigation(config, work, network)
        node.nav_params.update(tracking.parameter_summary(config))
    controller_env = timing_environment(node, config)
    # A synchronous write to a host-mounted log can stall a waypoint
    # transition as well as MPPI. Keep both log streams off disk until exit.
    spool = tempfile.TemporaryDirectory(dir="/dev/shm") if mode == "localization" else None
    logs = Path(spool.name) if spool else work
    node.controller_log = logs/"controller_server.log"
    params = work / (mode+".yaml")
    params.write_text(yaml.safe_dump(config), encoding="utf8")
    children = []
    try:
        for package, exe, *args in programs:
            binary = Path(os.environ["CONDA_PREFIX"]) / "lib" / package / exe
            target = logs/(exe+".log")
            with target.open("w") as log:
                env = controller_env if exe == "controller_server" else None
                if exe == "controller_server" and "HeadingShim" in config[exe]["ros__parameters"]:
                    env = dict(env or os.environ)
                    overlay = os.environ["AS2_SIM_ROTATION_SHIM"]
                    env["AMENT_PREFIX_PATH"] = overlay + ":" + env["AMENT_PREFIX_PATH"]
                    env["LD_LIBRARY_PATH"] = overlay + "/lib:" + env["LD_LIBRARY_PATH"]
                if exe == "fastlio_mapping":
                    env = dict(os.environ, AS2_REPLAY_ONLY="1")
                if spool:
                    env = dict(env or os.environ, ROS_LOG_DIR=str(logs/"ros"))
                child = subprocess.Popen([str(binary), "--ros-args", "--params-file", str(params), *args],
                                         stdout=log, stderr=subprocess.STDOUT,
                                         env=env)
                children.append(child)
                if exe == "fastlio_mapping" and node.mode == "localization":
                    node.lio.initialize(child)
                if (mode == "localization"
                        and exe in config["lifecycle_manager"]["ros__parameters"]["node_names"]):
                    wait_for_lifecycle(node, child, exe)
        yield children
    finally:
        # Stop publishing before the monitor destroys its lifecycle publishers.
        # Lyrical can otherwise dispatch a queued Twist during on_cleanup().
        for child, program in zip(children, programs):
            exe = program[1]
            if exe == "velocity_smoother" and child.poll() is None:
                child.send_signal(signal.SIGINT)
                try:
                    child.wait(timeout=1.)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
                try:
                    drain_monitor(node)
                except Exception as error:
                    node.get_logger().warning(f"Monitor shutdown interrupted: {error}")
        for child in children:
            if child.poll() is None:
                child.send_signal(signal.SIGINT)
        deadline = time.monotonic()+4
        for child in children:
            try:
                child.wait(timeout=max(.05, deadline-time.monotonic()))
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()
        if spool:
            for log in logs.glob("*.log"):
                shutil.copyfile(log, work/log.name)
            if (logs/"ros").exists():
                shutil.copytree(logs/"ros", work/"controller-ros", dirs_exist_ok=True)
            spool.cleanup()


def wait_for_lifecycle(node, child, exe):
    """Stagger local DDS discovery without advancing the plant or /clock."""
    from lifecycle_msgs.srv import GetState
    client = node.create_client(GetState, f"/{exe}/get_state")
    try:
        deadline = time.monotonic()+5.
        while child.poll() is None and time.monotonic() < deadline:
            if client.wait_for_service(timeout_sec=.05):
                if child.poll() is None:
                    return
                break
        raise RuntimeError(f"{exe} unavailable during DDS startup")
    finally:
        node.destroy_client(client)


def drain_monitor(node):
    """Finish pending simulated-time TF lookups before the monitor's SIGINT cleanup."""
    import rclpy
    from lifecycle_msgs.msg import Transition
    from lifecycle_msgs.srv import ChangeState
    from rclpy.time import Time
    from rosgraph_msgs.msg import Clock

    if not rclpy.ok() or not hasattr(node, "stamp"):
        return
    client = node.create_client(ChangeState, "/collision_monitor/change_state")
    try:
        if not client.wait_for_service(timeout_sec=.3):
            return
        request = ChangeState.Request()
        request.transition.id = Transition.TRANSITION_DEACTIVATE
        future = client.call_async(request)
        # The plant loop and velocity source have stopped. Only move the ROS
        # clock forward until the single-threaded monitor processes the request.
        now = Time.from_msg(node.stamp).nanoseconds
        for i in range(1, 21):
            node.clock_pub.publish(Clock(clock=Time(nanoseconds=now+i*100_000_000).to_msg()))
            rclpy.spin_until_future_complete(node, future, timeout_sec=.05)
            if future.done():
                return
    finally:
        node.destroy_client(client)
