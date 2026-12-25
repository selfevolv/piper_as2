"""Compare the isolated simulator with the frozen onboard stack, without a ROS graph."""
import importlib.util
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(ROOT / "simulation/src/as2_localization"))
sys.path.append(str(ROOT / "onboard/mapping/localization"))
from as2_localization import localization_config as config
from nav_localization import Registration, planar


class FrozenConfiguration(unittest.TestCase):
    def test_effective_settings(self):
        mapping = ROOT / "onboard/mapping"
        fastlio = yaml.safe_load((mapping / "fastlio/fastlio.yaml").read_bytes())["/**"]
        ekf = yaml.safe_load((mapping / "localization/ekf.yaml").read_bytes())["as2_ekf"]["ros__parameters"]
        self.assertEqual(config.fastlio_settings(), fastlio)
        self.assertEqual(config.ekf_settings("lio"), dict(ekf, use_sim_time=True))

    def test_experiments_are_explicit(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(config.filter_mode(), "lio")
            os.environ["AS2_NAV_BENCH"] = "1"
            for mode in ("off", "fusion", "slip"):
                os.environ["AS2_EKF"] = mode
                with self.assertRaises(ValueError):
                    config.filter_mode()
                with patch.dict(os.environ, AS2_NAV_PROFILE="experimental"):
                    self.assertEqual(config.filter_mode(), mode)
            self.assertIn("twist0", config.ekf_settings("fusion"))
            self.assertNotIn("twist0", config.ekf_settings("lio"))

    def test_initial_reference_and_covariance(self):
        frames = config.odometry_frames()
        first = planar(2., 3., np.pi / 2)
        pose, velocity, initial = frames.update(first, 1)
        self.assertTrue(initial)
        self.assertIsNone(velocity)
        np.testing.assert_allclose(pose, 0., atol=1e-10)
        pose, velocity, _ = frames.update(first @ planar(.1, 0, 0), 100000001)
        np.testing.assert_allclose(pose, [.1, 0, 0], atol=1e-10)
        np.testing.assert_allclose(velocity, [1., 0, 0], atol=1e-10)
        rotated = config.pose_covariance(frames.reference, np.diag([1, 2, 3, 4, 5, 6]))
        np.testing.assert_allclose(np.reshape(rotated, (6, 6)), np.diag([2, 1, 3, 5, 4, 6]), atol=1e-10)


@unittest.skipUnless(importlib.util.find_spec("rclpy"), "requires the offline ROS Python environment")
class SimulationAdapter(unittest.TestCase):
    def test_program_parameters_and_measurement(self):
        from as2_localization import lio_bridge, local_filter
        from rclpy.time import Time
        from nav_msgs.msg import Odometry

        programs, params = [], {}
        with patch.object(lio_bridge, "BINARY", Path(__file__)):
            lio_bridge.configure_lio(programs, params)
        self.assertEqual(params, {"laser_mapping": config.fastlio_settings()})
        with TemporaryDirectory() as folder:
            node = Mock(work=Path(folder))
            node.create_publisher.side_effect = [Mock(), Mock()]
            f = local_filter.LocalFilter(node, "lio")
            self.assertEqual(yaml.safe_load(f.config.read_bytes())["/**"]["ros__parameters"],
                             config.ekf_settings("lio"))
            covariance = np.diag([1., 2., 3., 4., 5., 6.]).ravel()
            initial = planar(1., 2., np.pi / 2)
            self.assertIsNone(f.update(1, initial, np.eye(4), covariance, None)[-1])
            f.pose.publish.assert_not_called()
            f.result = Odometry()
            f.result.header.stamp = Time(nanoseconds=100000001).to_msg()
            f.result.pose.pose.position.x = .08
            f.result.pose.pose.orientation.w = 1.
            measured, _, filtered, _ = f.update(
                100000001, initial @ planar(.1, 0, 0), np.eye(4), covariance, None)
            self.assertAlmostEqual(measured[0, 3], .1)
            self.assertAlmostEqual(filtered[0, 3], .08)
            msg = f.pose.publish.call_args.args[0]
            self.assertAlmostEqual(msg.pose.covariance[0], 2.)
            self.assertAlmostEqual(msg.twist.twist.linear.x, 1.)

    def test_initialization_waits_for_registration_and_filtered_odometry(self):
        from as2_localization.lio_bridge import FastLio
        child = Mock()
        child.poll.return_value = None
        sim = SimpleNamespace(filter=Mock(last=None), node=Mock(), correction=None, iteration=0)

        def advance(_):
            sim.iteration += 1
            sim.correction = (0., 0., 0.)
            if sim.iteration == 2:
                sim.filter.last = 100000001

        sim.node.advance.side_effect = advance
        with patch("as2_localization.lio_bridge.rclpy.spin_once"):
            FastLio.initialize(sim, child)
        self.assertEqual(sim.iteration, 2)

    def test_matching_loss_and_recovery_schedule(self):
        from as2_localization.lio_bridge import FastLio

        def solver():
            return Mock(score=.9, alternative=None, alternative_pose=None)
        ref = Registration(solver(), {})
        self.addCleanup(ref.close)
        sim = SimpleNamespace(locator=solver(), matches=0, matched=0, correction=None,
                              recovery=None, continuity=None, hint=None, node=SimpleNamespace(pose_count=0))
        points = np.ones((3, 3))
        for i in range(1, 61):
            sim.iteration = i
            flat = planar(.01 * i, 0., 0.)
            result = (1., 2., .1) if i == 16 or i >= 46 else None
            ref.locator.locate.return_value = sim.locator.locate.return_value = result
            ref.observe(flat, points)
            if ref.future:
                ref.future.result(timeout=2)
                ref.poll()
            FastLio.register(sim, points, flat)
            self.assertEqual(sim.locator.locate.call_count, ref.locator.locate.call_count, i)
            self.assertEqual(sim.matched, ref.matched, i)
            self.assertEqual(sim.correction is None, ref.correction is None, i)
            if ref.correction is not None:
                np.testing.assert_allclose(planar(*sim.correction), ref.correction, atol=1e-10)
