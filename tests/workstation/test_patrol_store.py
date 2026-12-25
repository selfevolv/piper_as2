"""Exercise the same typed patrol requests as the local data API."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from pydantic import TypeAdapter
from tests.fixtures.as2_fixture import webrtc_imports

with webrtc_imports():
    from navigation.patrol import patrol_store as store

command = TypeAdapter(store.Command)
grid = dict(kind="grid", id="site", version="a"*64, frame="map", name="Site")


def apply(**data):
    return store.apply(command.validate_python(data))


class PatrolStoreTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("data.library.resource_store.HOME", root))
        self.point = dict(name="Dock", x=1, y=2, yaw=None)
        result = apply(op="point", revision=0, item=dict(self.point, binding=grid))
        self.key = result["saved"]["id"]
        self.route = dict(name="Round", binding=dict(grid, name="Renamed"), loops=2, stops=[
            dict(point=self.point, action="wait"), dict(pointId=self.key, action="arrive")])

    def test_batch_points_commit_together(self):
        first = dict(self.point, name="Entrance")
        before = store.read()
        with self.assertRaises(ValueError):
            apply(op="points", revision=1, binding=grid, points=[first, self.point])
        self.assertEqual(store.read(), before)
        result = apply(op="points", revision=1, binding=grid, points=[first, dict(self.point, name="Exit")])
        self.assertEqual(result["revision"], 2)
        self.assertEqual([p["name"] for p in result["saved"]], ["Entrance", "Exit"])

    def test_map_version_and_revision_rejections_leave_no_inline_points(self):
        before = store.read()
        for revision, binding in [(0, grid), (1, dict(grid, version="b"*64))]:
            with self.assertRaises(ValueError):
                apply(op="route", revision=revision, item=dict(self.route, binding=binding))
            self.assertEqual(store.read(), before)

    def test_temporary_stops_keep_pose_and_only_explicit_references_link_points(self):
        temporary = dict(temporary=dict(x=1., y=2., yaw=None), action="arrive")
        stops = [temporary, dict(pointId=self.key, action="arrive")]
        result = apply(op="route", revision=1, item=dict(self.route, stops=stops))
        route = dict(type="route", id=result["saved"]["id"])
        self.assertEqual(len(result["points"]), 1)
        updated = dict(self.point, id=self.key, x=4, yaw=-90)
        result = apply(op="points", revision=2, binding=grid, points=[updated])
        self.assertEqual(len(result["points"]), 1)
        exported = apply(op="export", revision=3, rows=[route])
        self.assertEqual(exported["routes"][0]["stops"], stops)
        self.assertEqual(exported["points"][0]["x"], 4)
        self.assertEqual(exported["points"][0]["yaw"], -90)
        point = dict(type="point", id=self.key)
        with self.assertRaises(ValueError):
            apply(op="trash", revision=3, rows=[point])
        apply(op="trash", revision=3, rows=[route, point])
        apply(op="restore", revision=4, rows=[route, point])
        self.assertEqual(store.read()["routes"][0]["stops"], stops)

    def test_reject_mixed_stop_sources_and_invalid_batch_updates(self):
        before = store.read()
        invalid = dict(temporary=dict(x=1, y=2), action="arrive", pointId=self.key)
        with self.assertRaises(ValueError):
            apply(op="route", revision=1, item=dict(self.route, stops=[self.route["stops"][0], invalid]))
        update = dict(self.point, id=self.key, x=42)
        for binding, points in [(dict(grid, version="f"*64), [update]), (grid, [update, update])]:
            with self.assertRaises(ValueError):
                apply(op="points", revision=1, binding=binding, points=points)
        self.assertEqual(store.read(), before)

    def test_route_and_referenced_points_change_together(self):
        plan = apply(op="route", revision=1, item=self.route)
        self.assertEqual([p["name"] for p in plan["points"]], ["Dock", "Dock (2)"])
        route = dict(type="route", id=plan["saved"]["id"])
        point = dict(type="point", id=self.key)
        export = apply(op="export", revision=2, rows=[route])
        self.assertEqual({p["id"] for p in export["points"]}, {p["id"] for p in plan["points"]})
        with self.assertRaises(ValueError):
            apply(op="trash", revision=2, rows=[point])
        apply(op="trash", revision=2, rows=[point, route])
        with self.assertRaises(ValueError):
            apply(op="restore", revision=3, rows=[route])
        apply(op="restore", revision=3, rows=[route, point])
        self.assertEqual(store.read()["routes"], plan["routes"])

    def test_long_route_and_visits_round_trip(self):
        stops = [dict(pointId=self.key, action="arrive") for _ in range(24)]
        apply(op="route", revision=1, item=dict(self.route, stops=stops, loops=6))
        self.assertEqual(store.read()["routes"][0]["stops"], stops)
        visits = [dict(station=i+1, loop=lap, goal=(1., 2.), actual=(1., 2.),
                       distance=0., reason="test") for lap in range(1, 7) for i in range(len(stops))]
        result = apply(op="result", item=dict(name="Run", binding=grid, environment="sim",
                       status="completed", total=len(visits), completed=len(visits), nearby=visits, track=[]))
        detail = store.read(result["id"])
        self.assertEqual(detail["completed"], 144)
        self.assertEqual(len(detail["nearby"]), 144)
        self.assertEqual(detail["nearby"][-1]["station"], 24)

    def test_run_series_are_optional_and_do_not_change_plan_revision(self):
        series = dict(track=[(0., 1.), (1., 1.)], plan=[], commands=[],
                      telemetry=[(0., 0., None, 0), (1., 0., None, 0)])
        result = apply(op="result", item=dict(name="Run", binding=grid, environment="real",
                                              status="completed", total=1, completed=1, **series))
        self.assertTrue(result["timed"])
        self.assertEqual(store.read()["revision"], 1)
        detail = store.read(result["id"])
        for key, values in series.items():
            self.assertNotIn(key, result)
            self.assertEqual(detail[key], [list(v) for v in values])
