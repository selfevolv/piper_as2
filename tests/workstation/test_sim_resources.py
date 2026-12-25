"""Exercise the simulation command boundary with temporary native map files only."""
import base64
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from tests.fixtures.as2_fixture import webrtc_imports

with webrtc_imports():
    from simulation.navigation.mission import MissionRunner
    from simulation.navigation.map_archive import read_version
    from mapping.grid import grid_io
    from simulation.scenes.scenes import INDOOR


class SimulationResources(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch("data.library.resource_store.roots", return_value=[root]))
        self.work = root/"arena"
        self.work.mkdir()
        self.cloud = bytes(1200)
        raw = b"# PCD\nPOINTS 100\nDATA binary\n"+self.cloud
        yaml = (f"# fastlio.pcd sha256={hashlib.sha256(raw).hexdigest()}\n"
                "image: room.pgm\nresolution: 0.1\norigin: [1, 2, 0]\n").encode()
        pgm = b"P5\n2 1\n255\n\x00\xff"
        digest = hashlib.sha256(yaml+pgm).hexdigest()
        survey = dict(id=digest, scene=INDOOR["version"], algorithm="FAST-LIO2", points=100, draft=True)
        self.route = dict(map=digest, frame="map", keys=[0, 1], stops={"1": 3},
                          samples=[[t, t, 2, .5, 0, 0, 1] for t in (0, 1)], extra="keep")
        for name, data in {"room.pgm": pgm, "room.yaml": yaml, "fastlio.pcd": raw,
                           "survey.json": json.dumps(survey).encode(),
                           "route.json": json.dumps(self.route).encode()}.items():
            (self.work/name).write_bytes(data)
        self.runner = MissionRunner(self.work)
        self.key = self.runner.snapshot()["mapId"]
        self.folder = root/"scene-maps"/"arena"/self.key

    def test_map_algorithm_uses_survey_metadata(self):
        self.assertEqual(self.runner.snapshot()["mapAlgorithm"], "FAST-LIO2")
        path = self.work/"survey.json"
        path.write_text(json.dumps(dict(json.loads(path.read_text()), backend="RTAB-Map", cleanup="DUFOMap + SOR")))
        self.runner.load()
        label = "FAST-LIO2 + RTAB-Map → DUFOMap + SOR"
        self.assertEqual(self.runner.snapshot()["mapAlgorithm"], label)
        self.assertEqual(self.runner.maps()["items"][0]["algorithm"], label)

    def test_long_patrol_keeps_every_station(self):
        from simulation.navigation.mission import Patrol
        stations = [dict(x=i, y=0, yaw=None) for i in range(24)]
        patrol = Patrol.model_validate(dict(waypoints=stations))
        self.assertEqual([p.pose() for p in patrol.waypoints], [[i, 0, None] for i in range(24)])
        with self.assertRaises(ValueError):
            Patrol.model_validate(dict(waypoints=stations[:1]))

    def test_profile_is_selected_by_server(self):
        with patch.dict("os.environ", AS2_NAV_PROFILE="onboard"):
            runner = MissionRunner(self.work)
            self.assertEqual(runner.snapshot()["navProfile"], "onboard")
            for data in (dict(op="repeat"), dict(op="go", planner="scan"), dict(op="load_map", network=True)):
                with self.assertRaisesRegex(ValueError, "实验"):
                    runner.action(data)
        with patch.dict("os.environ", AS2_NAV_PROFILE="experimental"):
            self.assertEqual(MissionRunner(self.work).snapshot()["navProfile"], "experimental")

    def request(self, op, status=200, **args):
        runner = self.runner
        data = dict(op=op, mapId=self.key, mapFrame="map", run=runner.run,
                    revision=runner.revision, sent_ms=time.time()*1000)
        code, reply = runner.request(data | args)
        self.assertEqual(code, status, reply)
        return reply

    def test_original_map_bytes_bind_scene_seed_and_replay(self):
        from shared.lio_map import revision
        digest = revision(self.work)
        self.assertEqual(grid_io.read_map(self.work)["version"], digest)
        self.assertEqual(read_version(self.work, INDOOR).grid["version"], digest)
        for name in ("seed.json", "demo.json"):
            (self.work/name).write_text(json.dumps(dict(id=digest, frames=[1])))
        self.runner.load()
        self.assertTrue(self.runner.replay_available)
        config = self.work/"room.yaml"
        config.write_bytes(config.read_bytes()+b"# changed\n")
        self.assertNotEqual(revision(self.work), digest)
        with self.assertRaises(ValueError):
            read_version(self.work, INDOOR)
        with self.assertRaises(ValueError):
            self.runner.artifact("demo.json")

    def test_legacy_unknown_shade_does_not_change_revision_or_enable_localization(self):
        (self.work/"fastlio.pcd").unlink()
        config = b"image: room.pgm\nmode: trinary\nnegate: 0\nfree_thresh: 0.25\nresolution: 0.1\norigin: [0,0,0]\n"
        image = b"P5\n1 1\n255\n\xcd"
        digest = hashlib.sha256(config+image).hexdigest()
        (self.work/"room.yaml").write_bytes(config)
        (self.work/"room.pgm").write_bytes(image)
        (self.work/"survey.json").write_text(json.dumps(dict(id=digest, scene=INDOOR["version"])))
        item = read_version(self.work, INDOOR, pixels=True)
        self.assertEqual(item.grid["pixels"], [127])
        self.assertEqual(item.grid["version"], digest)
        self.assertFalse(item.compatible)

    def test_map_storage_and_active_deletion(self):
        self.assertIsNone(self.runner.maps()["items"][0]["route"])
        self.request("store_map", 409, name="bad", mapId="a"*64)
        self.request("store_map", name="\t survey ")
        self.assertEqual(self.runner.snapshot()["mapName"], "survey")
        self.request("rename_map", 409, name="\t new")
        self.request("rename_map", name=" new ")
        self.assertEqual(self.runner.snapshot()["mapName"], "new")
        self.assertEqual(self.runner.map_data(self.key, True), self.cloud)
        self.assertEqual(base64.b64decode(self.runner.map_data(self.key, False)["cells"]), bytes([100, 0]))
        self.runner.worker = object()
        self.request("delete_map", 409)
        self.runner.worker = None
        self.request("delete_map")
        self.assertIsNone(self.runner.snapshot()["mapId"])
        self.assertFalse(self.runner.maps()["items"])
        self.assertTrue((self.folder/"fastlio.pcd").is_file())
        self.assertTrue(json.loads((self.folder/"metadata.json").read_bytes())["deleted"])

    def test_legacy_map_is_archived_before_deletion(self):
        path = self.work/"survey.json"
        doc = json.loads(path.read_bytes())
        del doc["draft"]
        path.write_text(json.dumps(doc))
        self.request("delete_map")
        self.assertEqual(json.loads((self.folder/"survey.json").read_bytes()), doc)
        self.assertTrue(json.loads((self.folder/"metadata.json").read_bytes())["deleted"])
        self.assertFalse(self.runner.maps()["items"])

    def test_route_edit_repeat_and_transition_guard(self):
        with patch.dict("os.environ", AS2_NAV_PROFILE="experimental"):
            self.runner = MissionRunner(self.work)
        self.request("store_map", name="survey")
        self.request("rename_route", 409, name="stale", revision=0)
        self.request("rename_route", 409, name=" ")
        self.request("rename_route", name=" entry ")
        self.assertEqual(json.loads((self.folder/"route.json").read_bytes()), self.route | {"name": "entry"})
        runner = self.runner
        runner.worker = object()
        runner.frame.update(phase="ready", localized=True, speed=0, yaw_rate=0)
        with patch.object(runner, "send") as send:
            self.request("repeat", loops=2, back=True)
            send.assert_called_once_with("repeat", route=[[0, 2, .5, 1, None], [1, 2, .5, 1, 3]], loops=2, back=True)
            runner.transition = "mapping"
            self.request("delete_route", 409)
            self.request("pause")
            send.assert_called_with("pause")
        runner.transition = None
        self.request("delete_route")
        self.assertTrue((self.folder/"route.deleted.json").is_file())
        self.assertIsNone(runner.maps()["items"][0]["route"])
        self.request("repeat", 409)
