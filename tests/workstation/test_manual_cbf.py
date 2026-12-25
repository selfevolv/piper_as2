"""Manual scan correlation and optional CBFKit solver checks, no hardware."""
import json
import sys
from pathlib import Path
from threading import Event
from time import perf_counter as monotonic
from unittest.mock import patch
import unittest

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / 'workstation'))
from control.safety.manual_cbf import ManualCBF, KitSolver, filter_velocity


class ManualFilterTests(unittest.TestCase):
    @patch("control.safety.manual_cbf.monotonic")
    def test_next_scan_charges_both_network_legs_but_not_wait_for_frame(self, clock):
        gate = ManualCBF.__new__(ManualCBF)
        gate.closed, gate.next_scan = Event(), Event()
        gate.sample, gate.last_stamp = None, -1
        gate.pending = {"ok": 1., "bad": 1.2}
        clock.return_value = 1.2
        def receive(key, stamp, waited):
            data = dict(id=key, stamp=stamp, age=.12, waited=waited, xy=[[2000, 0]])
            gate.receive({"data": "AS2CBF " + json.dumps(data)})
        receive("ok", 1, .1)
        self.assertIsNotNone(gate.points())
        clock.return_value = 1.29
        self.assertIsNone(gate.points())
        receive("bad", 2, .2)
        self.assertIsNone(gate.sample)

    def test_only_fresh_correlated_measurements(self):
        gate = ManualCBF.__new__(ManualCBF)
        gate.closed = Event()
        gate.pending = {"first": monotonic(), "old": monotonic(), "invalid": monotonic()}
        gate.sample, gate.last_stamp = None, -1

        def reply(key, stamp, points):
            message = dict(id=key, stamp=stamp, age=.01, xy=points)
            gate.receive({"data": {"data": "AS2CBF " + json.dumps(message)}})

        reply("stray", 100, [[1000, 0]])
        self.assertIsNone(gate.points())
        reply("first", 10, [[5000, 0]])
        reply("old", 9, [[1000, 0]])
        self.assertEqual(gate.points().tolist(), [[.5, 0.]])
        gate.sample = (monotonic()-1, gate.sample[1])
        with self.assertRaises(ValueError):
            gate.apply((.1, 0., 0.))
        self.assertEqual(gate.apply((0., 0., 0.)), (0., 0., 0.))
        reply("invalid", 11, [])
        self.assertIsNone(gate.sample)

    def test_kit_solver(self):
        try:
            solver = KitSolver()
        except ModuleNotFoundError as exc:
            if exc.name != "cbfkit":
                raise
            self.skipTest("optional CBFKit dependency")
        for points, velocity in [([[.45, 0]], (.2, 0., 0.)),
                                 ([[.45, 0]], (-.2, 0., 0.)),
                                 ([[.17, .41]], (.1, .2, .8)),
                                 ([[.585, 0], [0, .47]], (.2, .2, 0.))]:
            actual = filter_velocity(velocity, points, project=solver)
            expected = filter_velocity(velocity, points)
            for a, e in zip(actual, expected):
                self.assertAlmostEqual(a, e, delta=1e-5)
