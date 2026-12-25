"""Run with the Lyrical Python interpreter. No DDS node or simulator is started."""
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
from unittest.mock import Mock, patch

import numpy as np

try:
    import rclpy  # noqa: F401 - verify that the native ROS bindings load
except ImportError:
    raise unittest.SkipTest("Requires ROS 2 Lyrical")

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/"simulation/src/as2_localization"))
from as2_localization.mission import Mission
from as2_localization.patrol import Navigator
from builtin_interfaces.msg import Time


class SensorTiming(unittest.TestCase):
    def test_tracked_path_is_display_only(self):
        node = SimpleNamespace(phase="running", tf_pose=(1., 2., np.pi/2), path_xy=[[8., 9.]])
        msg = SimpleNamespace(header=SimpleNamespace(frame_id="odom"),
                              poses=[SimpleNamespace(pose=SimpleNamespace(
                                  position=SimpleNamespace(x=2., y=3.)))])
        Mission.tracked_plan(node, msg)
        np.testing.assert_allclose(node.tracked_xy, [[-2., 4.]])
        self.assertEqual(node.path_xy, [[8., 9.]])

    def test_publish_current_scan_after_matching_tf_and_odometry(self):
        from rclpy.time import Time
        events = []
        node = SimpleNamespace(
            tf=SimpleNamespace(sendTransform=lambda t: events.append(("tf", t))),
            odom_pub=SimpleNamespace(publish=lambda m: events.append(("odom", m))),
            scan_pub=SimpleNamespace(publish=lambda m: events.append(("scan", m))))
        for i in (1, 2):
            stamp = Time(nanoseconds=i * 100_000_000).to_msg()
            frame = (np.eye(4), np.zeros(3), {"ranges": np.full(3, float(i))})
            Mission.publish(node, frame, stamp)
            self.assertEqual([name for name, _ in events], ["tf", "odom", "scan"])
            for _, msg in events:
                self.assertEqual(msg.header.stamp, stamp)
            self.assertEqual(list(events[-1][1].ranges), [float(i)] * 3)
            events.clear()


class RouteStatus(unittest.TestCase):
    def test_first_feedback_is_not_a_route_change(self):
        tracker = Navigator.__new__(Navigator)
        tracker.node = SimpleNamespace(phase="running", route_ids=[])
        def report(action, ids):
            tracker.route_feedback(SimpleNamespace(goal_id=SimpleNamespace(uuid=[action]),
                feedback=SimpleNamespace(current_edge_id=1, rerouted=True,
                    route=SimpleNamespace(nodes=[SimpleNamespace(nodeid=i) for i in ids]))))
            return tracker.node.route_rerouted
        self.assertFalse(report(1, [1, 2]))
        self.assertFalse(report(1, [1, 2]))
        self.assertTrue(report(1, [1, 3, 2]))
        self.assertFalse(report(2, [2, 1]))


class Stations(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", AS2_NAV_PROFILE="onboard"))
        n = self.node = Mission.__new__(Mission)
        n.stamp = Time(sec=7)
        n.scan_reference = False
        n.mapping = n.manual_mapping = n.cancel_sent = False
        n.scan_route = n.explorer = n.done = n.follow = None
        n.phase, n.iteration, n.work = "ready", 0, Path("map")
        n.plant = SimpleNamespace(d=SimpleNamespace(time=0., sensordata=np.zeros(6), qvel=np.zeros(3)))
        n.nav_params = {}
        n.has_localization = Mock(return_value=True)
        n.position = Mock(return_value=[0., 0., .5])
        nav = n.navigator = Navigator.__new__(Navigator)
        nav.node, nav.network, nav.active = n, None, True
        nav.show_candidates = Mock()
        nav.route, nav.single = Mock(), Mock()
        nav.preview = Mock(side_effect=AssertionError("Execution requested a preview"))

    def dispatch(self):
        n = self.node
        result = Future()
        handle = Mock(accepted=True)
        handle.get_result_async.return_value = result
        sent = Future()
        sent.set_result(handle)
        n.navigator.single.send_goal_async.return_value = sent
        n.update()
        n.update()
        self.assertEqual(n.phase, "running")
        return n.navigator.single.send_goal_async.call_args.args[0]

    def arrive(self, position, code=0):
        n = self.node
        n.position.return_value = position
        n.done.set_result(SimpleNamespace(status=4 if not code else 6,
                          result=SimpleNamespace(error_code=code, error_msg="test")))
        n.update()

    @patch.dict("os.environ", AS2_NAV_ROUTE="1", AS2_SIM_SCAN_REFERENCE="1", AS2_UNITREE_WEB="1")
    def test_onboard_ignores_stale_experimental_network(self):
        node = Mock(work=Path("map"))
        with patch("as2_localization.patrol.ActionClient"), patch("as2_localization.patrol.AsyncParameterClient"), \
                patch.object(Path, "is_file", return_value=True), patch.object(Path, "read_bytes") as read:
            self.assertIsNone(Navigator(node).network)
            read.assert_not_called()

    def test_onboard_requires_success_status_and_zero_error(self):
        n = self.node
        for status, error in ((4, 206), (6, 0)):
            n.process(dict(op="go", waypoints=[[1., 0., 0.]]))
            self.dispatch()
            n.position.return_value = [1., 0., 0.]
            n.done.set_result(SimpleNamespace(status=status,
                result=SimpleNamespace(error_code=error, error_msg="test")))
            n.update()
            self.assertEqual((n.phase, n.completed), ("blocked", 0))
            self.assertIsNone(n.evaluation.max_station_error)

    def test_onboard_displays_distinct_costmap_and_collision_monitor_polygons(self):
        from as2_localization.tracking import onboard_settings
        import json
        programs, config = onboard_settings(Path("map/map.yaml"))
        n = self.node
        n.envelope = {}
        n.configure_navigation(programs, config)
        layer = config["local_costmap"]["local_costmap"]["ros__parameters"]
        stop = config["collision_monitor"]["ros__parameters"]["CheckBase"]
        self.assertEqual(n.envelope["footprint"], json.loads(layer["footprint"]))
        self.assertEqual(n.envelope["stopPolygon"], json.loads(stop["points"]))
        self.assertGreater(n.envelope["stopZone"], 0.)

    def test_nav2_success_advances_even_when_diagnostic_errors_exceed_legacy_limits(self):
        n = self.node
        n.process(dict(op="go", waypoints=[[1., 0., 0.], [2., 0., None]]))
        first = self.dispatch()
        self.assertEqual(first.behavior_tree, "")
        self.assertEqual(first.pose.header.stamp, n.stamp)
        self.arrive([.8, 0., .4])
        self.assertEqual((n.phase, n.completed), ("planning", 1))
        n.position.return_value = [.8, 0., 1.2]
        second = self.dispatch()
        self.assertTrue(second.behavior_tree.endswith("onboard/navigation/config/navigate-free.xml"))
        self.assertAlmostEqual(second.pose.pose.orientation.z, np.sin(.6))
        n.plant.d.qvel[0] = .1
        self.arrive([1.9, 0., -2.])
        self.assertEqual((n.phase, n.completed), ("arrived", 2))
        report = n.evaluation.report(n.position(), n.goal, [])["evaluation"]
        self.assertAlmostEqual(report["maxStationErrorM"], .2)
        self.assertAlmostEqual(report["maxStationYawRad"], .4)

    def test_onboard_rejects_experimental_commands_before_replacing_preview(self):
        n = self.node
        n.phase = "preview"
        for cmd in (dict(op="repeat"), dict(op="go", planner="scan")):
            n.process(cmd)
            self.assertEqual(n.phase, "preview")
            self.assertIn("实验", n.note)
            self.assertIsNone(n.scan_route)

    @patch.dict("os.environ", AS2_UNITREE_WEB="1", AS2_SIM_RETURN_LAST="1")
    @patch.dict("os.environ", AS2_NAV_PROFILE="experimental")
    def test_ordinary_return_only_changes_final_xy_review(self):
        n = self.node
        n.process(dict(op="go", waypoints=[[1., 0., 0.], [0., 0., 0.]]))
        self.dispatch()
        self.arrive([1.04, 0., 0.])
        self.assertEqual(n.phase, "blocked")
        for pos, status in (([1., 0., 0.], "planning"), ([.04, 0., .5], "blocked"),
                            ([.051, 0., 0.], "blocked"), ([.04, 0., 0.], "arrived")):
            if n.phase == "blocked":
                n.process(dict(op="resume"))
            self.dispatch()
            self.arrive(pos)
            self.assertEqual(n.phase, status)

    @patch.dict("os.environ", AS2_NAV_PROFILE="experimental")
    def test_scan_uses_dense_route_and_exact_stop_without_smac(self):
        from as2_localization.patrol import pose
        n = self.node
        n.navigator.network = Path("graph")
        n.scan_reference = True
        n.process(dict(op="patrol", waypoints=[[1., 0., None], [0., 0., 0.]]))
        result = SimpleNamespace(path=SimpleNamespace(header=SimpleNamespace(frame_id="map"),
            poses=[pose([x, 0., 0.]) for x in (0., .01, .99)]),
            route=SimpleNamespace(nodes=[SimpleNamespace(nodeid=12)]))
        def routed(*args):
            yield from ()
            return result
        with patch("as2_localization.patrol.compute", routed):
            n.update()
        self.assertEqual(n.phase, "preview")
        self.assertEqual(n.route_ids, [12])
        self.assertEqual([p[0] for p in n.path_xy], [0., .01, .99, 1.])
        self.assertEqual(n.completed, 0)

    @patch.dict("os.environ", AS2_NAV_PROFILE="experimental")
    def test_mixed_patrol_preserves_original_return_goal(self):
        n = self.node
        n.navigator.network = Path("graph")
        n.process(dict(op="go", waypoints=[[1., 0., None], [0., 0., 0.]], loops=2))
        self.assertTrue(self.dispatch().behavior_tree.endswith("routing-free.xml"))
        self.arrive([1., 0., 2.])
        self.assertEqual(n.completed, 1)
        self.assertEqual(self.dispatch().behavior_tree, "")
        self.arrive([0., 0., 0.])
        self.assertEqual((n.loop_number, n.completed), (2, 0))
        self.dispatch()
        self.arrive([1., 0., -1.])
        request = self.dispatch()
        self.assertEqual(request.pose.pose.orientation.w, 1.)
        self.arrive([0., 0., 1.])
        self.assertEqual(n.phase, "blocked")
        self.assertIn("第 2 站", n.note)
        n.process(dict(op="resume"))
        self.dispatch()
        self.arrive([0., 0., 0.])
        self.assertEqual((n.phase, n.completed), ("arrived", 2))

    @patch.dict("os.environ", AS2_NAV_PROFILE="experimental")
    def test_failed_action_and_distant_endpoint_do_not_count_as_arrival(self):
        n = self.node
        n.navigator.network = None
        n.process(dict(op="go", goal=[1., 0., None]))
        self.assertTrue(self.dispatch().behavior_tree.endswith("navigate-free.xml"))
        self.arrive([.5, 0., .1])
        self.assertEqual(n.phase, "blocked")
        n.process(dict(op="resume"))
        self.dispatch()
        self.arrive([1., 0., .2], 206)
        self.assertIn("206", n.note)
        self.assertIn("目标被占用", n.note)
        for code, reason in [(205, "同格朝向冲突"), (208, "未找到可通行路径"),
                             (305, "分段起点"), (306, "分段目标"), (308, "分段规划"), (9001, "test")]:
            n.process(dict(op="resume"))
            self.dispatch()
            self.arrive([.93, 0., .2], code)
            self.assertIn(reason, n.note)
            self.assertFalse(n.nearby)
        self.assertEqual(n.phase, "blocked")

    @patch.dict("os.environ", AS2_NAV_PROFILE="experimental")
    def test_nearby_stop_keeps_original_and_never_applies_to_explicit_yaw(self):
        n = self.node
        for yaw in (None, 0.):
            n.process(dict(op="go", goal=[1., 0., yaw]))
            self.dispatch()
            n.path_xy = [[0., 0.], [.92, 0.]]
            self.arrive([.93, 0., 0.])
            self.assertEqual(n.goal[:2], [1., 0.])
            if yaw is None:
                self.assertEqual(n.phase, "arrived")
                self.assertEqual(n.nearby[0]["goal"], [1., 0.])
                self.assertAlmostEqual(n.nearby[0]["distance"], .07)
            else:
                self.assertEqual(n.phase, "blocked")
                self.assertFalse(n.nearby)

    def test_revisit_is_one_junction_without_adding_new_links(self):
        from as2_localization.patrol import survey_junctions
        points = [dict(properties=dict(id=i), geometry=dict(type="Point", coordinates=[x, 0.]))
                  for i, x in enumerate([0., 1., 1.02, 2., 1.01])]
        roads = [dict(properties=dict(id=10+i, startid=a, endid=b, revisit={a,b} == {1,2}),
                      geometry=dict(type="MultiLineString", coordinates=[]))
                 for i,(a,b) in enumerate([(0,1),(1,2),(2,1),(2,3),(3,2),(1,0)])]
        result = survey_junctions(dict(features=points+roads))
        self.assertEqual((result["nodes"], result["roads"]), (4, 2))
        self.assertEqual([(f["properties"]["startid"], f["properties"]["endid"])
                          for f in result["features"][4:]], [(0,1),(1,3),(3,1),(1,0)])
        self.assertEqual(roads[3]["properties"]["startid"], 2)

    @patch.dict("os.environ", AS2_NAV_PROFILE="experimental")
    def test_final_pose_is_checked_after_braking(self):
        n = self.node
        n.process(dict(op="go", goal=[1., 0., None]))
        self.dispatch()
        n.plant.d.qvel[0] = .1
        self.arrive([1., 0., .1])
        self.assertEqual(n.phase, "braking")
        n.plant.d.qvel[0] = 0.
        n.position.return_value = [1.047, 0., .1]
        n.update()
        self.assertEqual(n.phase, "blocked")
        self.assertFalse(n.nearby)

    def test_retry_blocked_second_leg_preserves_first_station(self):
        n = self.node
        n.process(dict(op="go", waypoints=[[1., 0., None], [2., 1., .5]]))
        self.dispatch()
        self.arrive([1., 0., .1])
        self.dispatch()
        self.arrive([1., 0., .1], 306)
        self.assertEqual((n.phase, n.completed), ("blocked", 1))
        n.process(dict(op="resume"))
        request = self.dispatch()
        self.assertEqual(request.pose.pose.position.x, 2.)
        self.assertEqual(request.pose.pose.position.y, 1.)
        self.assertEqual(request.behavior_tree, "")
        self.arrive([2., 1., .5])
        self.assertEqual((n.phase, n.completed), ("arrived", 2))

    def test_pause_cancels_current_goal_before_resume(self):
        n = self.node
        n.process(dict(op="go", goal=[1., 0., .5]))
        self.dispatch()
        n.process(dict(op="pause"))
        n.update()
        n.follow_handle.cancel_goal_async.assert_called_once()
        n.stationary = Mock(return_value=True)
        n.sport = Mock()
        n.process(dict(op="drive", velocity=[.1, 0., 0.], down=False))
        self.assertEqual(n.phase, "manual")
        n.process(dict(op="pause"))
        n.process(dict(op="resume"))
        n.update()
        n.navigator.single.send_goal_async.assert_called_once()
        n.done.set_result(None)
        self.dispatch()
        self.arrive([1., 0., .5])
        self.assertEqual(n.phase, "arrived")

    def test_explicit_single_preview_still_waits_for_go(self):
        n = self.node
        n.navigator.network = None
        n.path = Mock(return_value=(None, [[0.,0.],[1.,0.]]))
        n.stamp = None
        n.process(dict(op="plan", goal=[1., 0., 0.]))
        n.update()
        self.assertEqual(n.phase, "preview")
        n.navigator.single.send_goal_async.assert_not_called()
