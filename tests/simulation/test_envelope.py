"""Offline checks on the planar plant. No navigation stack or hardware."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import mujoco as mj
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/"simulation/src/as2_localization"))
ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / ".cache/as2-offline-policy"
sys.path.insert(0, str(ROOT / "workstation"))
from simulation.runtime.physics import load_model
from as2_localization.as2_walk import Walk
from as2_localization.arena import Arena
from shared.as2 import CRUISE, LENGTH, PADDING, RADIUS, SIDESTEP, TURN, WIDTH, SWEEP_RADIUS
from as2_localization.envelope import sampled_footprint


class PlantGeometry(unittest.TestCase):
    @patch.dict("os.environ", AS2_SIM_BASE="planar", AS2_SIM_FOOTPRINT="polygon")
    def test_polygon_contacts_use_asymmetric_sweep_without_planning_margin(self):
        for yaw in (0., np.pi/4, np.pi/2, -np.pi/2):
            edge = max(np.array(sampled_footprint()) @ [np.sin(yaw), np.cos(yaw)])
            for gap in (-.002, .002):
                plant = Arena(SimpleNamespace(boxes=[(-2, edge+gap, 2, edge+gap+.1)]))
                plant.d.qpos[2] = yaw
                mj.mj_forward(plant.model, plant.d)
                self.assertEqual(plant.d.ncon > 0, gap < 0)

    def test_body_twist_matches_sensors_and_integrated_pose(self):
        for twist in ((CRUISE, 0, 0), (-CRUISE, 0, 0), (0, SIDESTEP, 0),
                      (CRUISE, -SIDESTEP, 0), (0, 0, TURN), (-CRUISE, SIDESTEP, -TURN)):
            with self.subTest(twist=twist):
                plant = Arena()
                for _ in range(15):
                    plant.step(twist)
                self.assertEqual(plant.contacts, 0)
                np.testing.assert_allclose(plant.odom, plant.d.qpos, atol=1.e-9, rtol=0)
                # World-frame inertia causes lag when the body rotates under drive.
                np.testing.assert_allclose(plant.d.sensordata[[0, 1, 5]], twist, atol=.07)

    def test_odometry_preserves_independent_frame_through_turn_and_stop(self):
        plant = Arena()
        plant.odom[:] = (1., -2., np.pi/2)
        for twist in [(.4, -.2, .9)]*8 + [(0., 0., 0.)]*4:
            plant.step(twist)
            x, y, angle = plant.d.qpos
            np.testing.assert_allclose(plant.odom, [1.-y, -2.+x, angle+np.pi/2], atol=1.e-9, rtol=0)

    def test_rotated_corridor_contact_boundary(self):
        for yaw in (0., np.pi/4, np.pi/2):
            span = 2*SWEEP_RADIUS
            self.assertLess(span, 2*RADIUS)
            for gap in (-.002, .002):
                half = (span + gap)/2
                walls = [(-2, half, 2, half+.1), (-2, -half-.1, 2, -half)]
                plant = Arena(SimpleNamespace(boxes=walls))
                plant.d.qpos[2] = yaw
                mj.mj_forward(plant.model, plant.d)
                self.assertEqual(plant.d.ncon > 0, gap < 0)

    def test_candidate_contains_nominal_body_and_charges_padding_once(self):
        box = np.array(sampled_footprint())
        self.assertTrue(np.all(np.abs(box) >= [LENGTH/2, WIDTH/2]))
        padded = np.abs(sampled_footprint(PADDING))
        np.testing.assert_allclose(padded, np.abs(box) + PADDING)
        self.assertLess(padded[:, 1].max(), RADIUS)
        self.assertGreater(np.linalg.norm(padded, axis=1).max(), RADIUS)
        for invalid in (-.01, np.nan, np.inf):
            with self.assertRaises(ValueError):
                sampled_footprint(invalid)


class WalkTest(unittest.TestCase):
    def test_wrong_pack(self):
        with self.assertRaisesRegex(ValueError, "verified AS2"):
            Walk(Path(__file__))

    @unittest.skipUnless((CACHE/"walk.zip").is_file(), "needs optional AS2 normal-walk pack")
    def test_velocity_sequence(self):
        sys.path.append(str(CACHE/"ort"))
        walk = Walk(CACHE/"walk.zip")
        model = load_model()
        model.opt.timestep = walk.physics_dt
        data = mj.MjData(model)
        walk.reset(model)
        data.qpos[walk.q] = walk.rest
        data.qpos[2] = .39
        for _ in range(round(1/model.opt.timestep)):
            data.ctrl[walk.motor] = 180*(walk.rest-data.qpos[walk.q])-5*data.qvel[walk.v]
            mj.mj_step(model, data)
        times = []
        for velocity in ([.25, 0, 0], [0, .2, 0], [0, 0, .8], [0, 0, 0]):
            for _ in range(20):
                walk.advance(model, data, velocity)
                self.assertGreater(data.xmat[model.jnt_bodyid[0], 8], .9)
            times.append(data.qvel[:6].copy())
        self.assertAlmostEqual(data.time, 9.)
        self.assertGreater(times[0][0], 0)
        self.assertGreater(times[1][1], 0)
        self.assertGreater(times[2][5], 0)
        self.assertLess(np.linalg.norm(times[3]), np.linalg.norm(times[2]))
