"""Offline library tests. All imports, recordings and deletions use temporary roots."""

import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from threading import Event
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

from tests.fixtures.as2_fixture import require_dds

require_dds()
from data.library import resource_store as store
from simulation.evaluation.recordings import read_frames, write_frames
from data.library.assets import Library
from mapping.jobs.map_jobs import Maps


class LibraryTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.home = self.base / "store"
        paths = patch.multiple(store, BASE=self.base, HOME=self.home)
        paths.start()
        self.addCleanup(paths.stop)
        self.lib = Library(Maps(None))
        self.addCleanup(self.lib.close)

    def job(self, ok=True, **args):
        j = self.lib.action(args)
        self.lib.pool.submit(lambda: None).result(timeout=25)
        self.assertEqual(j["phase"], "已完成" if ok else "失败", j)
        self.assertLessEqual(j["created_at"], j["started_at"])
        self.assertLessEqual(j["started_at"], j["finished_at"])
        self.assertFalse((self.home / "exports" / (j["id"] + ".part")).exists())
        return j["id"]

    def upload(self, files):
        key = uuid4().hex
        for name, raw in files.items():
            self.lib.upload(key, name, len(raw), io.BytesIO(raw))
        return key

    def row(self, key):
        return next(r for r in self.lib.listing()["items"] if r["id"] == key)


    def test_projection_import_preserves_verified_geometry_and_new_identity(self):
        import json
        import numpy as np
        from data.library.resource_archive import import_map
        from mapping.registration.local_map import verified_geometry
        from mapping.jobs.map_jobs import write_map

        folder = self.base / "projection"
        folder.mkdir()
        info = dict(id="a"*32, pcd="pcd-" + "b"*64, algorithm="FAST-LIO2")
        grid = dict(width=2, height=2, resolution=.1, origin=[-1, 2], pixels=[0, 254, 205, 254])
        write_map(folder, info, grid, np.eye(3, dtype="<f4"), [dict(map_T_sensor=np.eye(4).tolist())],
                  dict(heightFrame="ground", lidarHeight=.42))
        names = {p.name for p in folder.iterdir()}
        before = verified_geometry(folder, info, info["version"])
        _, new_id = import_map(folder, "copy", names)
        restored = json.loads((folder / "info.json").read_bytes())
        self.assertNotEqual(info["id"], new_id)
        self.assertEqual(restored["id"], new_id)
        self.assertEqual(verified_geometry(folder, restored, info["version"]), before)
        (folder / "poses.json").write_bytes(b"[]")
        with self.assertRaisesRegex(ValueError, "poses.json"):
            import_map(folder, "tampered", names)

    def test_catalogs_share_cloud_identity_but_keep_their_own_time_and_fields(self):
        from datetime import datetime
        from hashlib import sha256
        folder = self.base / "bridge"
        folder.mkdir()
        key = "pcd-" + sha256(b"cloud").hexdigest()
        (folder / (key + ".pcd")).write_bytes(b"cloud")
        with store.database() as db:
            db.execute("INSERT INTO labels(id,name) VALUES(?,?)", (key, "机载原图"))
        with patch.object(self.lib.maps, "folder", folder):
            entry = next(m for m in self.lib.maps.catalog() if m["id"] == key)
            row = self.row(key)
        for field in ("id", "name", "hasGrid", "hasCloud", "plannable", "planReason"):
            self.assertEqual(row[field], entry[field])
        self.assertEqual(entry["name"], "机载原图")
        self.assertTrue(entry["named"])
        self.assertTrue(row["readonly"])
        self.assertNotIn("named", row)
        self.assertEqual(row["created"], int(datetime.fromisoformat(entry["created"]).timestamp()*1000))

    def test_unreadable_original_stays_diagnosable_but_out_of_library(self):
        files = {"site.pgm": b"P5\n1 1\n255\n\xfe", "site.yaml": b"resolution: 0.05\norigin: [0,0,0]\n"}
        self.job(op="import", upload=self.upload(files), name="测试地图")
        key = next(r["id"] for r in self.lib.listing()["items"] if r["name"] == "测试地图")
        (store.find("maps", key)/"site.pgm").write_bytes(b"invalid")
        entry = next(m for m in self.lib.maps.catalog() if m["id"] == key)
        self.assertFalse(entry["plannable"])
        self.assertEqual(entry["planReason"], "导航栅格不可读")
        self.assertNotIn(key, {r["id"] for r in self.lib.listing()["items"]})

    def test_manual_assignment_protects_native_fields_and_readonly_files(self):
        from hashlib import sha256

        bridge = self.base / "maps"
        bridge.mkdir()
        cloud = b"archived PCD"
        key = "pcd-" + sha256(cloud).hexdigest()
        path = bridge / (key + ".pcd")
        path.write_bytes(cloud)
        registration = dict(op="classify", ids=[key], sceneId="site-3", scene="三楼", origin="sim")
        with patch.object(self.lib.maps, "folder", bridge):
            self.lib.action(registration)
            row = self.row(key)
            self.assertTrue(row["readonly"] and row["originLocked"])
            self.assertFalse(row["sceneLocked"])
            self.assertEqual((row["sceneId"], row["scene"], row["origin"]), ("site-3", "三楼", "real"))
            with self.assertRaises(ValueError):
                self.lib.action(dict(op="classify", ids=[key], origin="sim"))
            with self.assertRaises(ValueError):
                self.lib.action(dict(registration, sceneId="../../bad"))
            self.lib.action(dict(registration, sceneId="", scene=""))
            self.assertFalse(self.row(key)["sceneId"])
            self.assertEqual(path.read_bytes(), cloud)

    def test_interrupted_upload_can_retry_without_overwriting(self):
        key = uuid4().hex
        name = "metadata.yaml"
        with self.assertRaises(ValueError):
            self.lib.upload(key, name, 4, io.BytesIO(b"ab"))
        self.lib.upload(key, name, 4, io.BytesIO(b"good"))
        with self.assertRaises(FileExistsError):
            self.lib.upload(key, name, 3, io.BytesIO(b"bad"))
        self.assertEqual((self.lib.staging(key) / name).read_bytes(), b"good")
        self.assertFalse(self.lib.uploads)

    def test_bad_batch_keeps_prior_frames_and_mode(self):
        key = "sim-" + uuid4().hex
        frame = dict(elapsed=1, truth=[0, 0, 0])
        write_frames(dict(id=key, mode="manual", start=True, frames=[frame]))
        before = read_frames(key, 0)
        with self.assertRaises(ValueError):
            write_frames(dict(id=key, mode="auto", frames=[dict(frame, elapsed=2), frame]))
        self.assertEqual(read_frames(key, 0), before)


    def test_cancel_during_export_releases_resources_and_keeps_original(self):
        key = "sim-" + uuid4().hex
        frames = [dict(elapsed=0, truth=[0, 0, 0])]
        write_frames(dict(id=key, mode="manual", frames=frames, start=True, finish=True))
        started, resume = Event(), Event()
        original = ZipFile.open

        def pause(archive, name, *args, **kwargs):
            if name == "frames.jsonl":
                started.set()
                resume.wait(5)
            return original(archive, name, *args, **kwargs)

        with patch.object(ZipFile, "open", pause):
            job = self.lib.action(dict(op="export", ids=[key]))
            try:
                self.assertTrue(started.wait(5))
                with self.assertRaisesRegex(ValueError, "资源正在使用"):
                    self.lib.action(dict(op="trash", ids=[key]))
                self.lib.action(dict(op="cancel", id=job["id"]))
            finally:
                resume.set()
            self.lib.pool.submit(lambda: None).result(timeout=10)
        self.assertEqual(job["phase"], "已取消")
        self.assertFalse(list((self.home/"exports").iterdir()))
        self.assertEqual(read_frames(key, 0)["frames"], frames)
        self.job(op="export", ids=[key])

    def test_simulation_persistence_and_import(self):
        key = "sim-" + uuid4().hex
        for n in range(3):
            batch = [
                dict(elapsed=i / 10, truth=[i, 0, 0], event="启动" if not i else "")
                for i in range(n * 48, (n + 1) * 48)
            ]
            write_frames(
                dict(id=key, mode="manual", frames=batch, start=n == 0, finish=n == 2)
            )
            self.assertEqual(read_frames(key, 0)["info"]["finished"], n == 2)
        page = read_frames(key, 6000)
        self.assertEqual(page["frames"][2]["truth"][0], 60)
        self.assertEqual(len(page["frames"]), 48)
        self.assertEqual(page["events"], [(0, "启动")])
        with self.assertRaises(ValueError):
            write_frames(dict(id=key, mode="manual", frames=[]))
        def interrupt(path, *args):
            path.write_bytes(b"incomplete")
            self.assertFalse(path.with_suffix(".zip").exists())
            raise OSError("disk full")

        with patch("data.library.resource_archive.export_resource", interrupt):
            failed = self.job(False, op="export", ids=[key], format="raw")
            with self.assertRaises(ValueError):
                self.lib.download(failed)
        export = self.job(op="export", ids=[key], format="raw")
        path = self.home / "exports" / (export + ".zip")
        with ZipFile(path) as z:
            self.assertEqual(len(z.read("frames.jsonl").splitlines()), 144)
        upload = self.upload({"package.zip": path.read_bytes()})
        self.job(op="import", upload=upload, name="仿真副本")
        copy = next(i for i in self.lib.listing()["items"] if i["name"] == "仿真副本")
        self.assertNotEqual(copy["id"], key)
        self.assertEqual(copy["origin"], "sim")
        self.assertEqual(read_frames(copy["id"], 6000)["frames"], page["frames"])

    def test_grid_origin_requires_matching_id_and_version(self):
        files = {"floor.pgm": b"P5\n2 2\n255\n\x00\x7f\xfe\xfe",
                 "floor.yaml": b"resolution: 0.05\norigin: [0,0,0]\n"}
        for name in ("甲区", "乙区"):
            self.job(op="import", upload=self.upload(files), name=name)
        a = next(row for row in self.lib.listing()["items"] if row["name"] == "甲区")
        self.lib.action(dict(op="classify", ids=[a["id"]], sceneId="site-a", scene="甲区", origin="real"))

        def record(**frame):
            key = "sim-" + uuid4().hex
            pose = [0, 0, 0]
            samples = [dict(elapsed=0, truth=pose, pose=pose, mapFrame="map", **frame)]
            write_frames(dict(id=key, mode="grid", start=True, finish=True, frames=samples))
            return self.row(key)

        self.assertFalse(record(mapId=a["version"]).get("source"))
        self.assertFalse(record(mapId="f"*64, sourceMapId=a["id"]).get("source"))
        match = record(mapId=a["version"], sourceMapId=a["id"])
        self.assertEqual((match["source"], match["sceneId"], match["origin"]), (a["id"], "site-a", "sim"))

    def test_import_grid_trash_restore_and_purge(self):
        files = {
            "floor.pgm": b"P5\n2 2\n255\n\x00\x7f\xfe\xfe",
            "floor.yaml": b"resolution: 0.05\norigin: [0,0,0]\n",
        }
        self.job(op="import", upload=self.upload(files), name="二楼")
        item = next(i for i in self.lib.listing()["items"] if i["name"] == "二楼")
        self.assertEqual(item["origin"], "unknown")
        self.assertTrue(item["plannable"])
        k = item["id"]
        self.assertEqual(self.lib.maps.grid(k)["pixels"], [254, 254, 0, 127])
        self.lib.action(dict(op="classify", ids=[k], sceneId="site-2", scene="二楼", origin="real"))
        self.assertEqual(self.row(k)["version"], self.lib.maps.grid(k)["version"])
        (store.find("maps", k)/"floor.yaml").write_bytes(files["floor.yaml"] + b"# changed\n")
        self.assertNotEqual(self.row(k)["version"], item["version"])
        self.assertEqual(self.row(k)["version"], self.lib.maps.grid(k)["version"])
        self.job(False, op="import", upload=self.upload(files), name="二楼")
        self.lib.action(dict(op="rename", ids=[k], name="会议室"))
        self.lib.action(dict(op="trash", ids=[k]))
        self.assertNotIn(k, {m["id"] for m in self.lib.maps.catalog()})
        self.assertTrue(self.row(k)["deleted"])
        self.assertEqual(next(m["name"] for m in self.lib.maps.catalog(deleted=True) if m["id"] == k), "会议室")
        with self.assertRaises(ValueError):
            store.find("maps", k)
        self.lib.action(dict(op="restore", ids=[k]))
        self.assertEqual((self.row(k)["origin"], self.row(k)["scene"]), ("real", "二楼"))
        self.assertEqual(
            next(i for i in self.lib.listing()["items"] if i["id"] == k)["name"],
            "会议室",
        )
        self.lib.action(dict(op="trash", ids=[k]))
        with self.assertRaises(ValueError):
            self.lib.action(dict(op="purge", ids=[k]))
        self.lib.action(dict(op="purge", ids=[k], confirm=[k]))
        self.assertFalse((self.home / "maps" / k).exists())
        with self.assertRaises(ValueError):
            self.lib.action(dict(op="trash", ids=["walk"]))
        with self.assertRaises(ValueError):
            self.upload({"../unsafe.db3": b"bad"})

    def test_native_clouds_and_grid_roundtrip(self):
        import numpy as np
        cases = {
            "floor A (1).ply": b"ply\nformat ascii 1.0\ncomment survey\nelement vertex 2\nproperty float z\nproperty uchar red\nproperty float x\nproperty float y\nend_header\n3 234 1 2\n6 200 4 5\n",
            "scan.pcd": b"VERSION .7\nFIELDS x y z intensity normal_x normal_y normal_z curvature\nSIZE 4 4 4 4 4 4 4 4\nTYPE F F F F F F F F\nCOUNT 1 1 1 1 1 1 1 1\nWIDTH 2\nHEIGHT 1\nPOINTS 2\nDATA ascii\n1 2 3 42 1 0 0 0\n4 5 6 19 0 1 0 0\n",
        }
        for filename, raw in cases.items():
            self.job(op="import", upload=self.upload({filename: raw}), name=filename)
            item = next(i for i in self.lib.listing()["items"] if i["name"] == filename)
            self.assertFalse(item["hasGrid"])
            self.assertTrue(item["planReason"])
            key = item["id"]
            self.assertEqual(np.frombuffer(self.lib.maps.cloud(key), "<f4").tolist(), [1,2,3,4,5,6])
            output = io.BytesIO()
            self.lib.maps.export(key, output)
            with ZipFile(output) as archive:
                self.assertEqual(archive.read(filename), raw)
        files = {"hall.pgm": b"P2\n# test\n3 1\n255\n0 90 255\n",
                 "survey.yml": b"image: hall.pgm\norigin: [1, 2, 0.4]\nresolution: 0.2\nnegate: 1\nfree_thresh: 0.4\noccupied_thresh: 0.8\n"}
        self.job(op="import", upload=self.upload(files), name="hall")
        key = next(i["id"] for i in self.lib.listing()["items"] if i["name"] == "hall")
        grid = self.lib.maps.grid(key)
        self.assertEqual(grid["pixels"], [254,254,0])
        self.assertEqual(grid["yaw"], .4)
        output = io.BytesIO()
        self.lib.maps.export(key, output)
        with ZipFile(output) as archive:
            for name, raw in files.items():
                self.assertEqual(archive.read(name), raw)
