"""Ground-frame survey projection with no device connection."""
import json
from pathlib import Path
import shutil
from unittest.mock import Mock, patch
import tempfile
import unittest

from tests.fixtures.as2_fixture import require_dds

require_dds()
import numpy as np
from mapping.grid.grid import FREE, OCCUPIED, UNKNOWN, save_grid
from mapping.registration.local_map import encode_cloud
from mapping.jobs.map_jobs import Maps
from mapping.registration.survey import SurveyBuilder
from mapping.registration.survey_merge import merge_survey


class SurveyMerge(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.base = np.full((2, 20), OCCUPIED, dtype=np.uint8)
        self.base[0, 2] = UNKNOWN
        save_grid(self.folder, self.base, .1, [0., 0.])
        self.reference = np.array([[.15, .05, .5], [.15, .05, 2.], [.55, .05, .5], [1.95, .05, .5]], "f")
        (self.folder / "room.pcd").write_bytes(encode_cloud(dict(zip("xyz", self.reference.T)), "pcd"))
        (self.folder / "registration.json").write_text('{"heightFrame":"ground","lidarHeight":0.4}')
        native = np.full((4, 44), -1, dtype=np.int8)
        native[:2, :2] = 100
        native[:2, 6:8] = 0
        native[:2, 8:10] = 100
        native[:2, -2:] = 0
        self.raster = np.array([-.2, 0., *native.shape], "<f8").tobytes() + native.tobytes()
        self.original = {p.name: p.read_bytes() for p in self.folder.iterdir()}
        pose = np.eye(4)
        pose[:3, 3] = [.15, .05, .4]
        self.poses = [dict(stamp_ns=i, map_T_sensor=pose.tolist()) for i in range(1, 4)]
        self.scans = [np.array([[-.15, .05, .5], [.15, .05, 0], [.15, .05, 2.], [.25, .05, .8], [1.95, .05, 0]])] * 3

    def tearDown(self):
        self.assertEqual(self.original, {p.name: p.read_bytes() for p in self.folder.iterdir()})

    def test_patch_preserves_unseen_and_outside(self):
        grid, cloud, _, registration = merge_survey(self.folder, self.scans, self.poses, "patch", .6, raster=self.raster)
        self.base[0, 1:3] = FREE, OCCUPIED
        self.assertEqual(grid["pixels"], self.base.ravel().tolist())
        np.testing.assert_array_equal(cloud[:3], self.reference[1:])
        self.assertEqual(len(cloud), 5)
        self.assertEqual(registration["observedCells"], 2)

    def test_extend_keeps_known_cells_and_coordinates(self):
        grid, cloud, _, _ = merge_survey(self.folder, self.scans, self.poses, "extend", raster=self.raster)
        self.assertEqual(grid["origin"], [-.2, 0])
        self.assertEqual(grid["width"], 22)
        self.base[0, 2] = OCCUPIED
        expected = np.pad(self.base, ((0, 0), (2, 0)), constant_values=UNKNOWN)
        expected[0, 0] = OCCUPIED
        self.assertEqual(grid["pixels"], expected.ravel().tolist())
        np.testing.assert_array_equal(cloud[:4], self.reference)

    def test_partial_native_grid_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "尺寸"):
            merge_survey(self.folder, self.scans, self.poses, "patch", .6, raster=self.raster[:-1])

    def test_job_publishes_only_a_new_child_and_keeps_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            key = "a"*32
            folder = Path(tmp)/key
            shutil.copytree(self.folder, folder)
            (folder/"info.json").write_text(json.dumps(dict(id=key, name="base", mode="import",
                                                          origin="real", created="2026")))
            center = Mock()
            maps = Maps(center, Path(tmp))
            payload = {"result.json": json.dumps(dict(frames=self.poses, joined=False, received=3)),
                       "memory.db": b"rtab", "grid.bin": self.raster}
            for i in range(3):
                payload[f"{i+1}.xyz"] = (self.scans[i] - [.15, .05, 0]).astype("<f4").tobytes()

            def receive(builder, stop):
                from mapping.registration.survey import fingerprint
                builder.base = fingerprint(folder)
                builder.unpack(Mock(read=payload.__getitem__, namelist=payload.keys))

            with patch.object(SurveyBuilder, "run", receive):
                job = maps.action(dict(op="survey", id=key, seconds=6, kind="patch", radius=.6))
                maps.thread.join()
            center.release_onboard.assert_called_once()
            self.assertEqual(maps.status()["phase"], "ready")
            with self.assertRaises(ValueError):
                maps.action(dict(op="save", id=job["id"], name="other", parent="b"*32))
            saved = maps.action(dict(op="save", id=job["id"], name="new", parent=key))
            self.assertNotEqual(saved["id"], key)
            self.assertEqual(saved["revision"], 2)
            self.assertEqual((maps.directory(saved["id"])/"memory.db").read_bytes(), b"rtab")
            self.assertTrue(next(m for m in maps.catalog() if m["id"] == saved["id"])["surveyAvailable"])
            for name, raw in self.original.items():
                self.assertEqual((folder/name).read_bytes(), raw)
