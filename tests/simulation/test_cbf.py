"""Static obstacle cases for the offline standing-capsule profile."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from shared.cbf import filter_velocity, scan_points


class CapsuleFilter(unittest.TestCase):
    def test_inside_buffer_does_not_block_parallel_or_escape(self):
        wall = [[0., .30]]
        self.assertEqual(filter_velocity((.2, .1, 0.), wall), (.2, 0., 0.))
        self.assertEqual(filter_velocity((.2, -.1, 0.), wall), (.2, -.1, 0.))
        self.assertEqual(filter_velocity((-.2, 0., 0.), [[.45, 0.]]), (-.2, 0., 0.))
        self.assertEqual(filter_velocity((0., 0., 0.), wall), (0., 0., 0.))

    def test_endcap_and_side_together(self):
        np.testing.assert_allclose(filter_velocity((.2, .2, 0.), [[.585, 0.], [0., .47]]),
                                   [.05, .1, 0.], atol=1e-9)
        self.assertEqual(filter_velocity((.2, .1, .4), [[3., 0.]]), (.2, .1, .4))

    def test_yaw_accounts_for_front_and_rear_swing(self):
        for x, sign in ((.17, 1.), (-.17, -1.)):
            wall = [[x, .3]]
            self.assertEqual(filter_velocity((0., 0., sign), wall), (0., 0., 0.))
            self.assertEqual(filter_velocity((0., 0., -sign), wall), (0., 0., -sign))
        # Feasible coupled translation and rotation must not create a new axis.
        v = filter_velocity((.1, .2, .8), [[.17, .41]])
        self.assertLessEqual(v[1] + .17*v[2], .05 + 1e-9)
        self.assertTrue(0 <= v[1] <= .2 and 0 <= v[2] <= .8)
        self.assertAlmostEqual(v[0], .1)

    def test_corner_constraints_and_repeated_returns(self):
        points = np.tile([[.45, 0.], [0., .30]], (90, 1))
        self.assertEqual(filter_velocity((.2, .1, 0.), points), (0., 0., 0.))
        self.assertEqual(filter_velocity((-.2, -.1, 0.), points), (-.2, -.1, 0.))

    def test_missing_and_invalid_data(self):
        scan = SimpleNamespace(header=SimpleNamespace(frame_id="virtual_scan"), angle_min=0.,
                               angle_increment=.1, range_min=.08, range_max=15., ranges=[np.inf])
        self.assertEqual(filter_velocity((.1, 0., 0.), scan_points(scan)), (.1, 0., 0.))
        for ranges in ([], [np.nan], [-1.]):
            scan.ranges = ranges
            with self.assertRaises(ValueError):
                scan_points(scan)
        with self.assertRaises(ValueError):
            filter_velocity((np.inf, 0., 0.), [[1., 0.]])
        with self.assertRaises(ValueError):
            filter_velocity((.1, 0., 0.), [[0., 0.]])
