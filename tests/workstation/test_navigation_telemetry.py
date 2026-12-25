"""ROS plan samples through the AS2NAV channel. No ROS graph or hardware."""
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'workstation'))
from navigation.mission.navigation_live import NavigationSession
from onboard.navigation.mission.navigation import Patrol, RosTransport


class Plans(unittest.TestCase):
    def setUp(self):
        self.transport = RosTransport.__new__(RosTransport)
        self.transport.goal_stamp = (1, 0)
        self.transport.path = []
        self.transport.free_heading = True
        self.transport.ready = lambda: True
        self.transport.pose = lambda: [.25, 1.5, -.4]
        self.client = NavigationSession(NS(is_connected=True, subscribe=lambda *_: lambda: None))
        self.map_id = 'office'
        self.patrol = Patrol(self.transport, lambda text: self.client.receive({'data': text}), lambda: self.map_id)
        self.patrol.task_map = self.map_id
        self.patrol.phase = 'running'

    def sample(self, stamp, points, frame='map'):
        self.transport.plan(NS(header=NS(stamp=NS(sec=1, nanosec=stamp), frame_id=frame),
                               poses=[NS(pose=NS(position=NS(x=x, y=y))) for x, y in points]))
        self.patrol.report()
        return self.client.snapshot()

    def test_replans_supersede_older_messages_including_empty_plans(self):
        old = [[1., 2.], [3., 4.]]
        new = [[1., 2.], [2., 3.], [3., 4.]]
        self.assertEqual(self.sample(1, old)['path'], old)
        self.assertEqual(self.sample(3, new)['path'], new)
        self.assertEqual(self.sample(2, old)['path'], new)
        self.assertEqual(self.sample(5, [])['path'], [])
        self.assertEqual(self.sample(4, old)['path'], [])
        self.assertEqual(self.sample(6, old, 'odom')['path'], [])
        self.assertEqual(self.sample(7, [[float('nan'), 0]])['path'], [])

    def test_long_plan_preserves_every_nav2_sample(self):
        source = [[i/13, -i/17] for i in range(5000)]
        state = self.sample(1, source)
        self.assertEqual(state['path'], source)

    def test_missing_pose_map_change_and_disconnection(self):
        self.assertEqual(self.sample(1, [[2, 3]])['pose'], [.25, 1.5, -.4])
        self.client.conn.is_connected = False
        self.assertIsNone(self.client.snapshot()['pose'])
        self.assertEqual(self.client.snapshot()['path'], [])
        self.client.conn.is_connected = True
        self.client.uploading = 'new'
        self.assertEqual(self.client.snapshot()['path'], [])
        self.assertIsNone(self.client.snapshot()['pose'])
        self.client.uploading = None
        self.map_id = None
        state = self.sample(2, [[1, 2]])
        self.assertEqual(state['path'], [])
        self.assertIsNone(state['pose'])
        self.map_id = 'new'
        self.transport.pose = lambda: None
        state = self.sample(3, [[2., 1.]])
        self.assertEqual(state['path'], [])
        self.assertIsNone(state['pose'])
