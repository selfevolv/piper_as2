import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "workstation"))
from simulation.runtime.manipulation import Coordinator, MissionNavigation, ZERO


class FakeMission:
    def __init__(self):
        self.phase = "ready"
        self.vel = (.1, .2, .3)
        self.received = self.iteration = 0

    def has_localization(self):
        return True

    def stationary(self):
        return True

    def process(self, msg):
        self.phase = {"plan": "planning", "cancel": "ready", "go": "running"}.get(msg["op"], self.phase)


class TestCoordinator(unittest.TestCase):
    def setUp(self):
        self.node = FakeMission()
        self.task = Coordinator(MissionNavigation(self.node))
        self.task.start(ZERO, (0., .5, 0.), 0., (ZERO, (0., .5, 0.)))

    def tick(self, t, **kwargs):
        return self.task.tick(t, ZERO, False, ZERO, 0., **kwargs)

    def test_single_owner_and_watchdog(self):
        self.assertEqual(self.tick(.02).base, ZERO)
        self.node.phase = "preview"
        self.assertEqual(self.tick(.04).base, self.node.vel)
        self.node.iteration = 4
        self.assertEqual(self.tick(.06).base, ZERO)
        self.node.phase = "arrived"
        self.assertEqual(self.tick(.08).base, ZERO)
        self.assertIsNone(self.tick(.10).base)
        self.assertEqual(self.tick(.5).mode, "RECOVERY")

    def test_interruption(self):
        self.tick(.02)
        self.task.pause(.03)
        self.assertEqual(self.node.phase, "ready")
        self.assertEqual(self.tick(2.).mode, "IDLE")
        self.task.resume(2.01)
        self.assertEqual(self.tick(2.02).mode, "NAVIGATION")
        self.task.stop()
        self.task.cancel()
        self.assertEqual(self.tick(2.03).mode, "EMERGENCY_STOP")
        self.task.reset()
        self.assertEqual(self.tick(2.04).mode, "IDLE")

    def test_feedback_fail_closed(self):
        self.assertEqual(self.tick(.1, localized=False).mode, "RECOVERY")
        self.assertEqual(self.node.phase, "ready")
        self.task.start(ZERO, ZERO, .2)
        self.assertEqual(self.tick(math.nan).mode, "RECOVERY")

    def test_grasp_requires_contacts_and_lift(self):
        self.task.cancel()
        self.task.start(ZERO, ZERO, 0.)
        for k in range(1, 28):
            tcp = (0., 0., .08) if self.task.phase == "approach" else ZERO
            command = self.task.tick(k*.1, tcp, False, ZERO, 0.)
        self.assertEqual(command.mode, "RECOVERY")
        self.assertIn("closing", self.task.error)
