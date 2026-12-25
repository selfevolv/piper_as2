"""Offline profile checks without ROS, real scans or robot access."""
from pathlib import Path
import runpy
import tempfile
import unittest

import numpy as np

from onboard.navigation.stack.nav_launch import verified_parameters
from onboard.perception.lidar.nav_perception import filter_echoes, load_echo_mask


class StandingProfileTests(unittest.TestCase):
    def test_spherical_margin_and_grid_edges(self):
        build = runpy.run_path(str(Path(__file__).resolve().parents[2]/'scripts/verification/standing-checkbase.py'))
        edges = [[.16499, 0, 0], [-.16499, 0, 0], [0, .1, 0]]
        clouds = [np.array(edges + [[0, 0, .02*i]]) for i in range(1, 5)]
        mask = build['calibration'](clouds)
        # Offsets (3,0,0) and (1,2,2) are inside the closed ball. (3,1,0) is outside.
        points = np.array(edges + [[.006,.1,0], [.002,.104,.004], [.006,.102,0], [.165,0,0]])
        np.testing.assert_array_equal(filter_echoes(points, mask), points[-2:])

    def test_fixed_echo_only_and_unchanged_navigation(self):
        root = Path(__file__).resolve().parents[2]
        build = runpy.run_path(str(root / 'scripts/verification/standing-checkbase.py'))
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            reference = folder / 'reference.npz'
            clouds = {str(i): np.array([[.10, 0, 0], [.04 + .02*i, .06, 0],
                                        [.21, 0, 0]]) for i in range(4)}
            np.savez(reference, **clouds)
            self.assertIsNone(load_echo_mask(folder))
            build['prepare'](reference, folder, None)
            mask = load_echo_mask(folder)
            scan = np.array([[.102, 0, 0], [.04, .06, 0], [.21, 0, 0], [.10, .012, 0]])
            np.testing.assert_array_equal(filter_echoes(scan, mask), scan[1:])
            self.assertIs(filter_echoes(scan, None), scan)
            self.assertEqual(filter_echoes(scan[:0], mask).shape, (0, 3))
            original = verified_parameters(root / 'onboard/navigation/config/navigation.yaml')
            candidate = verified_parameters(folder / 'navigation.yaml')
            self.assertEqual(original, candidate)
            with self.assertRaises(ValueError):
                build['calibration']([clouds['0']] * 4)
