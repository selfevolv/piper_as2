"""Navigation scoring is offline and independent of the robot control stack."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from simulation.bench.bench_report import assess_stations, outcome, write_batch


class BenchReportTests(unittest.TestCase):
    def test_progress_distinguishes_interrupted_batch_from_complete_run(self):
        with TemporaryDirectory() as tmp:
            batch = Path(tmp)
            rows = [dict(case="T01", passed=True)] * 2
            write_batch(batch, rows, 9)
            summary = json.loads((batch/"summary.json").read_bytes())
            self.assertEqual(summary, dict(planned=9, trials=2, passed=2, complete=False, passRate=1))
            rows.append(dict(case="T02", passed=False, failure="timeout"))
            write_batch(batch, rows, 3)
            self.assertTrue(json.loads((batch/"summary.json").read_bytes())["complete"])
            self.assertEqual(json.loads((batch/"report.json").read_bytes()), rows)

    def test_station_score_is_independent_of_nav2_acceptance(self):
        for error, yaw, passed in ((.0366, None, True), (.04, .1, True),
                                   (.0401, None, False), (.03, .101, False)):
            row = dict(phase="arrived", passed=True, maxStationErrorM=error, maxStationYawRad=yaw)
            assess_stations(row, .1)
            self.assertEqual(row["phase"], "arrived")
            self.assertEqual(row["stationLimitM"], .04)
            self.assertEqual(row["passed"], passed)

    def test_arrival_and_expected_rejection_are_distinct(self):
        arrival = dict(case="T01", phase="arrived", contacts=0, error=.01, yaw=None)
        self.assertTrue(outcome(arrival))
        for change in [dict(error=.28), dict(yaw=.22), dict(contacts=1), dict(failure="timeout")]:
            self.assertFalse(outcome(arrival | change))
        blocked = dict(case="T14", phase="blocked", contacts=0, distance=0, failure="没有可通行路径，请另选目标")
        self.assertTrue(outcome(blocked))
        for change in [dict(case="T01"), dict(distance=.01), dict(contacts=1), dict(failure="timeout")]:
            self.assertFalse(outcome(blocked | change))
