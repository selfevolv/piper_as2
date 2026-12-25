from pathlib import Path
import sys
import unittest
from importlib.util import find_spec

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/"simulation/src/as2_localization"))
from shared.recorded_obstacles import configure, endpoints
from shared.lio_registration import Locator, distinct


def local(points, pose):
    x, y, a = pose
    p = points.copy()
    c, s = np.cos(a), np.sin(a)
    p[:, :2] = (p[:, :2] - (x, y)) @ [[c, -s], [s, c]]
    return p


class Registration(unittest.TestCase):
    def setUp(self):
        self.rng = np.random.default_rng(51)
        self.points = self.rng.uniform([10, -9, -.12], [17, -4, .8], size=(300, 3))
        self.pose = (12.4, -5.2, 1.37)
        self.scan = local(self.points[:230], self.pose) + self.rng.normal(0, .01, (230, 3))

    def test_same_position_opposite_yaw_is_distinct_but_full_turn_is_not(self):
        self.assertTrue(distinct(self.pose, np.array(self.pose)+[0,0,np.pi]))
        self.assertFalse(distinct(self.pose, np.array(self.pose)+[.01,0,2*np.pi]))

    def test_blind_and_prior(self):
        floor = self.rng.uniform([-5, -5, -.23], [5, 5, -.22], size=(1500, 3))
        loc = Locator(self.points)
        for prior in (None, (12.5, -5.25, 1.4)):
            pose = loc.locate(np.vstack([self.scan, floor]), prior)
            self.assertIsNotNone(pose)
            self.assertTrue(0 < loc.score <= 1)
            if prior:
                self.assertIsNone(loc.alternative)
            np.testing.assert_allclose(pose, self.pose, atol=.015)
        self.assertIsNone(loc.locate(self.scan, (0., 0., 0.)))
        self.assertIsNone(loc.locate(floor))
        self.assertIsNone(loc.score)
        self.assertIsNone(loc.alternative)

    def test_same_projection_different_heights(self):
        loc = Locator(np.vstack([self.points, self.points + [12., 0., .65]]))
        np.testing.assert_allclose(loc.locate(self.rng.permutation(self.scan)), self.pose, atol=.015)

    def test_recovery_disambiguates_independent_fits_without_seeding_or_faking_one(self):
        loc = Locator(np.vstack([self.points, self.points + [12, 0, 0]]))
        for offset in (0, 12):
            expected = np.array(self.pose) + [offset, 0, 0]
            predicted = expected + [.08, .05, 2*np.pi]
            recovered = loc.locate(self.scan, dense=True, recovery=predicted)
            np.testing.assert_allclose(recovered, expected, atol=.015)
            self.assertIsNotNone(loc.alternative)
        for inconsistent in ((0., 0., 0.), (12.4, -5.2, 1.37+np.pi), (np.nan, 0., 0.)):
            self.assertIsNone(loc.locate(self.scan, dense=True, recovery=inconsistent))
            self.assertIsNone(loc.score)

    def test_equal_copies_return_a_fit_without_an_external_veto(self):
        loc = Locator(np.vstack([self.points, self.points + [12, 0, 0]]))
        for dense in (False, True):
            x, y, yaw = loc.locate(self.scan, dense=dense)
            self.assertIsNotNone(loc.alternative)
            self.assertAlmostEqual(loc.score, loc.alternative, delta=.01)
            self.assertAlmostEqual(abs(loc.alternative_pose[0]-x), 12., delta=.02)
            self.assertLess(min(abs(x-self.pose[0]-dx) for dx in (0, 12)), .015)
            np.testing.assert_allclose((y, yaw), self.pose[1:], atol=.015)
        np.testing.assert_allclose(loc.locate(self.scan, self.pose), self.pose, atol=.015)
        self.assertIsNone(loc.alternative_pose)

    @unittest.skipUnless(find_spec("cv2"), "dense MuJoCo fixture requires the Lyrical FLANN backend")
    def test_independent_ray_returns(self):
        from as2_localization.arena import Arena, ranges
        arena = Arena()
        az, el = np.meshgrid(np.arange(360)*np.pi/180, np.linspace(-.09, .24, 10))
        az, el = az.ravel(), el.ravel()

        def rays(angle):
            return np.column_stack([np.cos(angle)*np.cos(el), np.sin(angle)*np.cos(el), np.sin(el)])

        def capture(x, y, a):
            origin = np.array([x, y, .2285])
            d = ranges(arena.model, arena.d, origin, rays(az+a), arena.base)
            valid = (d > .08) & (d < 15.)
            return rays(az)[valid] * d[valid, None]

        loc = Locator(capture(0., 0., 0.))
        for pose in ((.38, .16, 1.28), (-.4, -.15, -2.73), (.3, -.3, .38)):
            scan = capture(*pose)
            guess = loc.locate(scan)
            self.assertIsNotNone(guess)
            np.testing.assert_allclose(guess, pose, atol=.05)

    def test_index_order_and_distances(self):
        # A repeated map must yield the same nearest-neighbour scores even
        # when other maps have been indexed in the meantime.
        query = np.ascontiguousarray(self.points[::3] + .06, dtype=np.float32)
        reference = Locator(self.points)
        _, d = reference._nearest(query)
        exact = np.square(query[:, None] - reference.points).sum(axis=2).min(axis=1)
        np.testing.assert_allclose(d, exact, atol=1e-7)
        Locator(self.points[::-1]*2)
        np.testing.assert_array_equal(d, Locator(self.points)._nearest(query)[1])

    def test_corridor(self):
        points = np.array([[x, y, .2] for x in np.arange(-8, 8, .08) for y in (-1., 1.)])
        scan = local(points[100:300], (.2, .0, -.25))
        loc = Locator(points)
        fit = loc.locate(scan, (.2, 0., -.25))
        np.testing.assert_allclose(fit[1:], (0., -.25), atol=.015)


def project(points, heights, yaw=0.):
    return endpoints(np.array(points, float), np.array(heights), yaw, 180, .27, 12., 6.,
                     (-.03, .065), (.065, .62))


class Observations(unittest.TestCase):
    def test_no_clearing_through_obstacle_or_missing_returns(self):
        points = [[1, .01, 0], [2, 0, 0], [3, 0, 0], [.5, 0, 0], [0, 1, 0], [0, 7, 0]]
        hits, floor = project(points, [.065, .62, 0, 0, np.nan, 0])
        np.testing.assert_allclose(hits, [[1, .01]])
        np.testing.assert_allclose(floor, [[.5, 0]])

    def test_actual_bearing_and_rotated_sensor(self):
        hits, floor = project([[.01, 3, 0], [-1, 0, 0]], [.3, 0], np.pi/2)
        np.testing.assert_allclose(hits, [[3, -.01]])
        np.testing.assert_allclose(floor, [[0, 1]], atol=1e-12)

    def test_empty_and_invalid_ranges(self):
        hits, floor = project([[0, 0, 0], [0, 1, 0], [1, 0, 0]], [0, np.nan, -.2])
        self.assertEqual((len(hits), len(floor)), (0, 0))

    def test_ground_only_clears_and_collision_monitor_is_untouched(self):
        params = dict(collision_monitor={"topic": "/scan"})
        for key in ("global_costmap", "local_costmap"):
            params[key] = {key: {"ros__parameters": dict(obstacle_layer=dict(
                scan=dict(topic="/scan", marking=True, clearing=True, raytrace_max_range=12.)))}}
        configure(params)
        for key in ("global_costmap", "local_costmap"):
            obs = params[key][key]["ros__parameters"]["obstacle_layer"]
            self.assertTrue(obs["scan"]["marking"])
            self.assertFalse(obs["ground"]["marking"])
            self.assertTrue(obs["ground"]["clearing"])
            self.assertEqual(obs["ground"]["raytrace_max_range"], 12.)
        self.assertEqual(params["collision_monitor"]["topic"], "/scan")

    def test_indoor_observations_preserve_unknown_and_keepout_filters(self):
        from as2_localization.sim_terrain import configure
        params = {"collision_monitor": {"scan": "independent"}}
        for key in ("global_costmap", "local_costmap"):
            params[key] = {key: {"ros__parameters": dict(
                filters=["keepout"], plugins=["static_layer", "obstacle_layer", "inflation_layer"],
                obstacle_layer=dict(scan=dict(topic="/scan", marking=True, clearing=True)))}}
        configure(params)
        for key in ("global_costmap", "local_costmap"):
            layer = params[key][key]["ros__parameters"]
            self.assertEqual(layer["filters"], ["keepout"])
            self.assertTrue(layer["track_unknown_space"])
            self.assertEqual(layer["obstacle_layer"]["combination_method"], 0)
            self.assertIn("static_layer", layer["plugins"])
        self.assertEqual(params["collision_monitor"]["scan"], "independent")


if __name__ == "__main__":
    unittest.main()
