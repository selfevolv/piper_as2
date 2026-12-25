"""Vendor-frame conversion without ROS, hardware or motion commands."""
import math
import unittest

import numpy as np

from onboard.perception.lidar.nav_deskew import HeightPairs, body_points, interpolate, leveled
from onboard.perception.lidar.nav_perception import scan_and_cloud
from onboard.mapping.localization.nav_sensors import rigid
from onboard.mapping.localization.nav_factory import FactoryFrames


class FactoryDeskew(unittest.TestCase):
    def test_bracket_and_wrap(self):
        left = (100, np.zeros(3), math.radians(179))
        right = (120, np.array([2, 4, 6]), math.radians(-179))
        position, yaw = interpolate(left, right, 110)
        np.testing.assert_allclose(position, [1, 2, 3])
        self.assertAlmostEqual(yaw, math.pi)
        with self.assertRaises(ValueError):
            interpolate(left, right, 121)

    def test_deskewed_odom_round_trip_and_scan(self):
        # Forward wall and ground with a nontrivial heading and tilted body.
        position = np.array([3, 2, .3])
        level = leveled(np.array([[3, 3, .1], [3, 2.5, -.1]]), position, math.pi/2)
        mount = rigid([.3, 0, .4, .5, .5, .5, .5])
        current = rigid([.31, .02, .39, .51, .48, .52, .49])
        body = body_points(level, current, mount)
        scan, cloud = scan_and_cloud(body, current)
        # The height cut applies only to the scan. SCAN still needs the ground.
        np.testing.assert_allclose(cloud, [[1, 0, .2], [.5, 0, 0]], atol=1e-6)
        ranges = scan['ranges']
        self.assertEqual(np.flatnonzero(np.isfinite(ranges)).tolist(), [90])
        self.assertAlmostEqual(ranges[90], 1.)

    def test_height_pairing(self):
        received = []
        pairs = HeightPairs(lambda *pair: received.append(pair))
        for stamp, height in enumerate([.087, .343, float('nan'), 0]):
            pairs.add(1, stamp, height)
            pairs.add(0, stamp, stamp)
        pairs.add(0, 4, 4)
        pairs.add(1, 5, .1)
        pairs.add(1, 4, .32)
        self.assertEqual(received, [(0, .087), (1, .343), (4, .32)])

    def test_height_independent_of_start_pose_and_vendor_z_origin(self):
        mount = rigid([.3,0,.4,0,0,0,1])
        for start in (.1, .3):
            frames = FactoryFrames(mount, rigid([.28,0,.06,0,0,0,1]))
            frames.convert([0,0,start,0,0,0,1], .087 if start == .1 else .34)
            for z in (.3, 1.3):
                _, sensor, _ = frames.convert([0,0,z,0,0,0,1], .34)
                self.assertAlmostEqual(sensor[2,3] + .4, .4)
            a = .1
            _, tilted, _ = frames.convert([0,0,.3,0,math.sin(a/2),0,math.cos(a/2)], .34)
            self.assertAlmostEqual(tilted[2,3]+.4, .34+.06*math.cos(a)-.28*math.sin(a))

    def test_factory_origin_motion_and_sensor_offset(self):
        mount = rigid([.3, 0, .4, .5, .5, .5, .5])
        frames = FactoryFrames(mount, rigid([.28,0,.06,0,0,0,1]))
        k = math.sqrt(.5)
        start, sensor, _ = frames.convert([2, 3, .30, 0, 0, k, k], .34)
        np.testing.assert_allclose(start, np.eye(4), atol=1e-9)
        np.testing.assert_allclose(sensor[:3, 3], [.3, 0, 0], atol=1e-9)
        # A metre along initial heading, then a clockwise quarter-turn.
        base, sensor, cloud = frames.convert([2, 4, .32, 0, 0, 0, 1], .36, np.array([[1, 0, -.4]]))
        np.testing.assert_allclose(base[:2, 3], [1, 0], atol=1e-9)
        np.testing.assert_allclose(sensor[:3, 3], [1, -.3, .02], atol=1e-9)
        np.testing.assert_allclose(cloud @ sensor[:3, :3].T + sensor[:3, 3],
                                   [[1, -1, -.38]], atol=1e-6)
