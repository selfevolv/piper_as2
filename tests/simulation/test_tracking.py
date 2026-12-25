"""Exercise the generated Lyrical launch parameters without starting DDS."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/"simulation/src/as2_localization"))
from as2_localization import tracking
from shared.as2 import RADIUS, STOP_RADIUS


class OnboardTracking(unittest.TestCase):
    def test_invalid_profile_and_changed_source_fail_closed(self):
        with patch.dict(os.environ, AS2_NAV_PROFILE="typo"), self.assertRaises(ValueError):
            tracking.experimental()
        with tempfile.TemporaryDirectory() as tmp, patch.object(tracking, "ONBOARD", Path(tmp)):
            source = Path(__file__).resolve().parents[2]/"onboard/navigation/config"
            (Path(tmp)/"configuration.json").write_bytes((source/"configuration.json").read_bytes())
            (Path(tmp)/"navigation.yaml").write_bytes(b"{}")
            with self.assertRaisesRegex(ValueError, "configuration.json"):
                tracking.onboard_settings(Path(tmp)/"room.yaml")

    @patch.dict(os.environ, AS2_SIM_BASE="unitree", AS2_UNITREE_WEB="", AS2_SIM_CMU="")
    def test_unitree_requires_measured_clouds_even_in_bench(self):
        from as2_localization import sim_terrain
        with self.assertRaisesRegex(ValueError, "AS2_SIM_CMU"):
            sim_terrain.adapt_sensors({})
        with patch.dict(os.environ, AS2_SIM_CMU="fixture"):
            self.assertEqual(sim_terrain.adapter(), "fixture")
            sim_terrain.adapt_sensors({})

    @patch.dict(os.environ, AS2_SIM_BASE="unitree", AS2_SIM_CMU="fixture",
                AS2_SIM_MONITOR="standing-capsule", AS2_MPPI_TIMING="1",
                AS2_SIM_ROUTE_FIRST="1", AS2_SIM_ROTATION_SHIM="unused")
    def test_default_uses_frozen_native_nav2(self):
        from as2_localization import runtime
        os.environ.pop("AS2_NAV_PROFILE", None)
        if not (Path(os.getenv("CONDA_PREFIX", ""))/"share/nav2_smac_planner").is_dir():
            self.skipTest("Requires installed Nav2 lattice")
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            with patch.object(runtime, "map_server_yaml", return_value=work/"room.yaml"):
                programs, params = runtime.settings("localization", work)
            tracking.configure(programs, params)
            runtime.configure_navigation(params, work, work/"ignored.geojson")
            from onboard.navigation.stack import nav_launch
            source = tracking.ONBOARD/"navigation.yaml"
            expected = nav_launch.normalize(nav_launch.verified_parameters(source), work, source,
                                            [os.environ["CONDA_PREFIX"]])
            for key, entry in expected.items():
                entry.get(key, entry)["ros__parameters"]["use_sim_time"] = True
            expected["map_server"]["ros__parameters"]["yaml_filename"] = str((work/"room.yaml").resolve())
            self.assertEqual(params, expected)
            self.assertIsNone(runtime.timing_environment(None, params))
            self.assertFalse(list(work.iterdir()))
            self.assertNotIn("route_server", params)
            self.assertEqual([p[1] for p in programs if p[2:] == ("-r", "cmd_vel:=cmd_vel_nav")],
                             ["controller_server", "behavior_server", "velocity_smoother"])
            for _, name, *_ in programs:
                self.assertTrue(params[name]["ros__parameters"]["use_sim_time"])
            self.assertEqual(params["map_server"]["ros__parameters"]["yaml_filename"],
                             str((work/"room.yaml").resolve()))
            bt = params["bt_navigator"]["ros__parameters"]
            self.assertEqual(bt["default_nav_to_pose_bt_xml"], str(tracking.ONBOARD/"navigate.xml"))
            self.assertEqual(runtime.free_heading_tree(work, None), str(tracking.ONBOARD/"navigate-free.xml"))
            monitor = params["collision_monitor"]["ros__parameters"]
            self.assertEqual(monitor["polygons"], ["CheckBase"])
            np.testing.assert_allclose(np.ptp(json.loads(monitor["CheckBase"]["points"]), axis=0),
                                       [1.245, .912])
            for key in ("global_costmap", "local_costmap"):
                layer = params[key][key]["ros__parameters"]
                self.assertTrue(layer["use_sim_time"])
                np.testing.assert_allclose(json.loads(layer["footprint"]),
                                           [[.485, .306], [-.476, .306], [-.476, -.306], [.485, -.306]])
                sensors = layer["obstacle_layer"]
                self.assertEqual([sensors[k]["topic"] for k in sensors["observation_sources"].split()],
                                 ["/measured_hits", "/measured_ground"])
            with patch.dict(os.environ, AS2_SIM_BASE="planar"):
                from as2_localization import sim_terrain
                sim_terrain.adapt_sensors(params)
                for key in ("global_costmap", "local_costmap"):
                    sensors = params[key][key]["ros__parameters"]["obstacle_layer"]
                    self.assertEqual(sensors["observation_sources"], "scan")
                    self.assertNotIn("ground", sensors)
                    self.assertEqual(sensors["scan"]["topic"], "/scan")
                    self.assertEqual(sensors["scan"]["data_type"], "LaserScan")


@patch.dict("os.environ", AS2_NAV_PROFILE="experimental")
class Tracking(unittest.TestCase):
    def test_dense_route_with_installed_nav2(self):
        from as2_localization.runtime import route_first_tree
        share = Path(os.getenv("CONDA_PREFIX", ""))/"share/nav2_bt_navigator/behavior_trees"
        if not (share/"navigate_on_route_graph_w_recovery.xml").is_file():
            self.skipTest("Requires Nav2 routing trees")
        hybrid = ET.parse(share/"navigate_w_routing_global_planning_and_control_w_recovery.xml")
        original = ET.tostring(hybrid.getroot())
        for checker, planner, controller in [
            ("position_checker", "FreeHeading", "FollowPath"),
            ("goal_checker", "GridBased", "HeadingShim")
        ]:
            result = route_first_tree(hybrid, share, planner, controller, checker)
            route = result.find(".//Sequence[@name='TrackDenseRoute']")
            self.assertEqual(route.find("ValidatePath").get("consider_unknown_as_obstacle"), "true")
            self.assertIsNone(route.find("ValidatePath").get("layer_name"))
            with patch.dict("os.environ", AS2_SIM_ROUTE_STATIC_CHECK="1"):
                probe = route_first_tree(hybrid, share, planner, controller, checker)
            check = probe.find(".//Sequence[@name='TrackDenseRoute']/ValidatePath")
            self.assertEqual(check.attrib.pop("layer_name"), "static_layer")
            self.assertEqual(ET.tostring(probe.getroot()), ET.tostring(result.getroot()))
            self.assertEqual(route.find("FollowPath").get("controller_id"), controller)
            self.assertEqual(route.find("FollowPath").get("goal_checker_id"), checker)
            self.assertEqual(route.find("FollowPath").get("path"), "{route_path}")
            last = route.find(".//ComputePathToPose[@goal='{goal}']")
            self.assertEqual(last.get("planner_id"), planner)
            self.assertIn(last, list(route))
            fallback = result.find(".//Sequence[@name='PlanDetour']")
            self.assertIsNotNone(fallback.find(".//ComputePathThroughPoses"))
            codes = {int(v) for e in fallback.findall("./Fallback/AreErrorCodesPresent")
                     for v in e.get("error_codes_to_check").split(";")}
            self.assertTrue({104, 105, 106} <= codes)
            self.assertFalse({102, 107, 108, 202, 207} & codes)
            self.assertEqual(original, ET.tostring(hybrid.getroot()))

    def test_controller_smoother_and_safety_chain(self):
        with tempfile.TemporaryDirectory() as prefix, patch.dict("os.environ", CONDA_PREFIX=prefix):
            lattice = Path(prefix)/"share/nav2_smac_planner/sample_primitives/5cm_resolution/0.5m_turning_radius/omni"
            lattice.mkdir(parents=True)
            (lattice/"output.json").write_text(json.dumps(dict(lattice_metadata=dict(
                motion_model="omni", grid_resolution=.05))))
            from as2_localization.runtime import settings
            work = Path(prefix)
            self.assertEqual(settings("mapping", work), ([], {}))
            (work/"room.yaml").write_text("image: room.pgm")
            with self.assertRaises(ValueError):
                settings("localization", work)
            with patch("as2_localization.runtime.map_server_yaml", return_value=work/"room.yaml"):
                programs, params = settings("localization", work)
            summary = {}
            tracking.configure(programs, params, diagnostics=summary)
            navigator = params["bt_navigator"]["ros__parameters"]
            from as2_localization.runtime import configure_navigation, free_heading_tree
            share = work/"share/nav2_bt_navigator/behavior_trees"
            share.mkdir(parents=True)
            for network in (None, work/"network.geojson"):
                name = ("navigate_w_routing_global_planning_and_control_w_recovery.xml" if network
                        else "navigate_to_pose_w_replanning_and_recovery.xml")
                source = share/name
                data = ('<root><PlannerSelector default_planner="GridBased"/>'
                        '<FollowPath/>' + (
                            '<Sequence><ExtractRouteNodesAsGoals/><AppendGoalPoseToGoals goal_pose="{goal}"/></Sequence>'
                            '<RecoveryNode name="ComputePathToPose"><Sequence>'
                            '<RemovePassedGoals radius="3.0"/><ComputePathThroughPoses/>'
                            '</Sequence><Sequence/></RecoveryNode>' if network else
                            '<ReactiveSequence name="CheckIfNewPathNeeded"><Inverter><GlobalUpdatedGoal/>'
                            '</Inverter><IsGoalNearby/><TruncatePathLocal/><ValidatePath/></ReactiveSequence>'
                        ) + '</root>')
                source.write_text(data)
                configure_navigation(params, work, network)
                self.assertEqual(source.read_text(), data)
                for xml, planner_id in [(navigator["default_nav_to_pose_bt_xml"], "GridBased"),
                                        (free_heading_tree(work, network), "FreeHeading")]:
                    tree = ET.parse(xml)
                    self.assertEqual(tree.find(".//PlannerSelector").get("default_planner"), planner_id)
                    checker = "position_checker" if planner_id == "FreeHeading" else "goal_checker"
                    self.assertEqual(tree.find(".//FollowPath").get("goal_checker_id"), checker)
                    if network:
                        centers, hints = tree.findall(".//RemoveInCollisionGoals")
                        self.assertEqual(centers.get("input_goals"), "{route_goals}")
                        self.assertEqual(centers.get("cost_threshold"), "253")
                        self.assertEqual(hints.get("input_goals"), centers.get("output_goals"))
                        self.assertEqual(tree.find(".//AppendGoalPoseToGoals").get("input_goals"),
                                         hints.get("output_goals"))
                        reuse = tree.find(".//Fallback/ReactiveSequence")
                        self.assertEqual([n.tag for n in reuse], ["Inverter", "GetPoseFromPath", "ArePosesNear",
                                         "IsGoalNearby", "TruncatePathLocal", "ValidatePath"])
                        self.assertEqual(reuse.find("ArePosesNear").get("target_pose"), "{goal}")
                        self.assertIsNotNone(tree.find(".//Fallback/Sequence/ComputePathThroughPoses"))
                        self.assertNotIn("radius", tree.find(".//RemovePassedGoals").attrib)
                        self.assertEqual(params["route_server"]["ros__parameters"]["graph_filepath"], str(network))
            planner = params["planner_server"]["ros__parameters"]
            self.assertEqual(planner["FreeHeading"]["goal_heading_mode"], "ALL_DIRECTION")
            self.assertNotIn("goal_heading_mode", planner["GridBased"])
            ctrl = params["controller_server"]["ros__parameters"]["FollowPath"]
            smooth = params["velocity_smoother"]["ros__parameters"]
            self.assertEqual(ctrl["omni"]["plugin"], "mppi::OmniMotionModel")
            self.assertGreater(ctrl["vy_max"], 0)
            self.assertLess(ctrl["vx_min"], 0)
            self.assertEqual(smooth["max_velocity"], [ctrl["vx_max"], ctrl["vy_max"], ctrl["wz_max"]])
            self.assertEqual(smooth["min_velocity"], [ctrl["vx_min"], -ctrl["vy_max"], -ctrl["wz_max"]])
            self.assertEqual(smooth["max_accel"], [ctrl["ax_max"], ctrl["ay_max"], ctrl["az_max"]])
            self.assertEqual(smooth["max_decel"], [ctrl["ax_min"], ctrl["ay_min"], -ctrl["az_max"]])
            for key in ("PathAngleCritic", "PreferForwardCritic", "GoalAngleCritic"):
                self.assertIn(key, ctrl["critics"])
                self.assertNotIn(key, ctrl)
            self.assertEqual(summary["ay_min"]["value"], ctrl["ay_min"])
            for key in ("global_costmap", "local_costmap"):
                self.assertEqual(params[key][key]["ros__parameters"]["robot_radius"], RADIUS)
            from copy import deepcopy
            from as2_localization import unitree_geometry
            with patch.dict("os.environ", AS2_SIM_BASE="unitree", AS2_UNITREE_WEB="1",
                            AS2_SIM_FOOTPRINT="unitree", AS2_SIM_CMU="fixture"):
                with patch("as2_localization.runtime.map_server_yaml", return_value=work/"room.yaml"):
                    services, live = settings("localization", work)
                tracking.configure(services, live)
                self.assertEqual(live["controller_server"]["ros__parameters"]["progress_checker"]["plugin"],
                                 "nav2_controller::PoseProgressChecker")
                safety = live["collision_monitor"]["ros__parameters"]
                self.assertEqual(safety["polygons"], ["CheckBase", "FootprintApproach"])
                self.assertEqual(safety["FootprintApproach"]["action_type"], "approach")
                for key in ("points", "min_points"):
                    self.assertEqual(safety["CheckBase"][key], safety["FootprintApproach"][key])
                with patch.dict("os.environ", AS2_SIM_MONITOR="standing-capsule"), patch(
                        "as2_localization.runtime.map_server_yaml", return_value=work/"room.yaml"):
                    nodes, trial = settings("localization", work)
                    tracking.configure(nodes, trial)
                zones = trial["collision_monitor"]["ros__parameters"]
                box = np.array(json.loads(zones["CheckBase"]["points"]))
                np.testing.assert_allclose(np.ptp(box, axis=0), [.720, .378])
                self.assertEqual(zones["polygons"], ["CheckBase"])
                self.assertNotIn("FootprintApproach", zones)
                self.assertEqual(zones["CheckBase"]["action_type"], "stop")
                self.assertEqual(zones["cmd_vel_in_topic"], "cmd_vel_smoothed")
                self.assertEqual(zones["cmd_vel_out_topic"], "cmd_vel")
                for key in ("global_costmap", "local_costmap"):
                    self.assertEqual(trial[key], live[key])
                self.assertIn(("nav2_route", "route_server", "-r", "plan:=route_plan"), services)
                routes = live["route_server"]["ros__parameters"]
                self.assertIn("CostmapScorer", routes["edge_cost_functions"])
                self.assertTrue(routes["CollisionMonitor"]["reroute_on_collision"])
                source.write_text(
                    '<root><PipelineSequence><ControllerSelector/><PlannerSelector/><FollowPath/><ReactiveSequence><ValidatePath/></ReactiveSequence>'
                    '<Sequence><ComputeRoute/><ExtractRouteNodesAsGoals/>'
                    '<AppendGoalPoseToGoals goal_pose="{goal}"/></Sequence>'
                    '<RecoveryNode name="ComputePathToPose"><Sequence>'
                    '<RemovePassedGoals/><GetNextFewGoals/><ComputePathThroughPoses/>'
                    '</Sequence><Sequence><ClearEntireCostmap/></Sequence></RecoveryNode>'
                    '</PipelineSequence></root>')
                direct = share/"navigate_to_pose_w_replanning_and_recovery.xml"
                direct.write_text(direct.read_text().replace("</root>", '<ComputePathToPose goal="{goal}"/></root>'))
                configure_navigation(live, work, network)
                trial = ET.parse(free_heading_tree(work, network))
                self.assertIsNotNone(trial.find(".//Parallel/Sequence//ComputeAndTrackRoute"))
                self.assertIsNone(trial.find(".//ClearEntireCostmap"))
                self.assertEqual(trial.find(".//IfThenElse/Sequence/ComputePathToPose").get("goal"), "{goal}")
                self.assertEqual(trial.find(".//GetNextFewGoals").get("input_goals"), "{station_goals}")
                server = live["controller_server"]["ros__parameters"]
                self.assertEqual(server["controller_plugins"], ["FollowPath"])
                baseline = deepcopy(server["FollowPath"])
                self.assertNotIn("PathHandler", server)
                self.assertFalse(routes["aggregate_blocked_ids"])
                remembered = deepcopy(live)
                with patch.dict("os.environ", AS2_SIM_AGGREGATE_BLOCKED_IDS="1"):
                    configure_navigation(remembered, work, network)
                self.assertEqual(remembered["route_server"]["ros__parameters"],
                                 dict(routes, aggregate_blocked_ids=True))
                self.assertEqual(remembered["controller_server"], live["controller_server"])
                self.assertEqual(remembered["collision_monitor"], live["collision_monitor"])
                self.assertEqual(remembered["planner_server"], live["planner_server"])
                test_config = deepcopy(live)
                with patch.dict("os.environ", AS2_SIM_PATH_INVERSION="1"):
                    configure_navigation(test_config, work, network)
                trial_server = test_config["controller_server"]["ros__parameters"]
                self.assertEqual(trial_server["PathHandler"], {
                    "plugin": "nav2_controller::FeasiblePathHandler", "enforce_path_inversion": True})
                self.assertEqual(trial_server["FollowPath"], baseline)
                self.assertEqual(trial_server["goal_checker"], server["goal_checker"])
                for env, option in [
                    ({"AS2_SIM_PATH_ROTATION": "1"}, {"enforce_path_rotation": True}),
                    ({"AS2_SIM_PATH_SEARCH_M": "0.5"}, {"max_robot_pose_search_dist": 0.5}),
                ]:
                    probe = deepcopy(live)
                    with patch.dict("os.environ", env):
                        configure_navigation(probe, work, network)
                    result = probe["controller_server"]["ros__parameters"]
                    self.assertEqual(result["PathHandler"],
                                     {"plugin": "nav2_controller::FeasiblePathHandler", **option})
                    self.assertEqual(result["FollowPath"], baseline)
                    self.assertEqual(result["goal_checker"], server["goal_checker"])
                probe = deepcopy(live)
                with patch.dict("os.environ", AS2_SIM_STOPPED_GOAL="1", AS2_SIM_ROTATION_SHIM="/test/overlay"):
                    configure_navigation(probe, work, network)
                result = probe["controller_server"]["ros__parameters"]
                self.assertEqual(result["goal_checker"], {
                    **server["goal_checker"], "plugin": "nav2_controller::StoppedGoalChecker"})
                self.assertEqual(result["position_checker"], server["position_checker"])
                self.assertEqual(result["HeadingShim"]["primary_controller"], baseline)
                with patch.dict("os.environ", AS2_SIM_ROTATION_SHIM="/test/overlay"):
                    configure_navigation(live, work, network)
                shim = server["HeadingShim"]
                self.assertTrue(shim["rotate_to_goal_heading"])
                self.assertEqual(shim["primary_controller"], baseline)
                self.assertEqual(server["FollowPath"], baseline)
                self.assertEqual(shim["rotate_to_heading_angular_vel"], baseline["wz_max"])
                self.assertEqual(shim["max_angular_accel"], baseline["az_max"])
                for xml, expected in [(work/"routing.xml", "HeadingShim"),
                                      (free_heading_tree(work, network), "FollowPath")]:
                    selector = ET.parse(xml).find(".//ControllerSelector")
                    self.assertEqual(selector.get("default_controller"), expected)
            pilot = deepcopy(params)
            unitree_geometry.configure(pilot)
            for key in ("global_costmap", "local_costmap"):
                layer = pilot[key][key]["ros__parameters"]
                self.assertNotIn("robot_radius", layer)
                np.testing.assert_allclose(json.loads(layer["footprint"]),
                                           [[.619,.456],[-.626,.456],[-.626,-.456],[.619,-.456]])
            mppi = pilot["controller_server"]["ros__parameters"]["FollowPath"]
            for name in ("CostCritic", "TrajectoryValidator"):
                self.assertTrue(mppi[name]["consider_footprint"])
            stop = pilot["collision_monitor"]["ros__parameters"]["CheckBase"]
            self.assertNotIn("radius", stop)
            self.assertEqual(stop["action_type"], "stop")
            np.testing.assert_allclose(json.loads(stop["points"])[0], [.619,.456])
            monitor = params["collision_monitor"]["ros__parameters"]
            self.assertEqual(monitor["CheckBase"]["radius"], STOP_RADIUS)
            self.assertEqual(monitor["cmd_vel_in_topic"], "cmd_vel_smoothed")
            self.assertEqual(monitor["cmd_vel_out_topic"], "cmd_vel")
            self.assertEqual(summary["resolution"]["value"], .02)
            self.assertEqual(params["local_costmap"]["local_costmap"]["ros__parameters"]["resolution"], .02)
            self.assertIsNone(tree.find(".//SmoothPath"))
            self.assertEqual(ctrl["batch_size"], 2000)
            self.assertEqual(summary["xy_goal_tolerance"]["value"], .032)
            self.assertFalse(params["controller_server"]["ros__parameters"]["goal_checker"]["stateful"])
            self.assertEqual(monitor["CheckBase"]["radius"], STOP_RADIUS)
            self.assertEqual(summary["controller_frequency"]["value"], 10.)
            params["global_costmap"]["global_costmap"]["ros__parameters"]["resolution"] = .1
            with self.assertRaises(ValueError):
                tracking.configure_lyrical(programs, params)
