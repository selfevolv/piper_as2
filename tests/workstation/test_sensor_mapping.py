"""Verified onboard grid projection, without a device connection or persistent map writes."""
import base64
import zlib
import hashlib
import json
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from tests.fixtures.as2_fixture import require_dds

require_dds()
import numpy as np
from mapping.registration.builder import segments, bag_scans, scan_end
from mapping.jobs.map_jobs import Maps
from mapping.registration.local_map import encode_cloud, verified_geometry
from data.library.bags import DATA, valid_dataset

BAG = "as2-20261201T161000-123456Z"
UP = [0, 0, 9.81]


def room():
    rng = np.random.default_rng(11)
    floor = rng.uniform([-2, -1, -.35], [2, 1, -.35], size=(2300, 3))
    wall = rng.uniform([2, -1, -.35], [2, 1, .8], size=(700, 3))
    return np.vstack([floor, wall])


class MapTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)/"maps"
        self.service = Maps(None, self.folder)
        self.addCleanup(self.service.close)

    def test_scan_end_uses_header_clock(self):
        times = np.array([5428.30001096, 5428.400017411112])
        end = scan_end((1759140620, 810518152), times)
        self.assertAlmostEqual(end, 1759140620.910496234, delta=.00005)
        self.assertAlmostEqual(scan_end((5428, 300010960), times), times[-1])
        with self.assertRaises(ValueError):
            scan_end((5428, 300010960), times[::-1])

    def test_reject_invalid_data(self):
        self.assertEqual(segments(list(enumerate([0, .2, 1.7, 1.9, 2.1, 1.2]))),
                         [(2, 1.7), (3, 1.9), (4, 2.1)])
        with self.assertRaises(ValueError):
            list(bag_scans("../"+BAG))
        with self.assertRaises(ValueError):
            self.service.export("../maps", BytesIO())

    def test_legacy_static_layer_is_separate_and_verified(self):
        info = self.native()
        key = info["id"]
        folder = self.service.directory(key)
        points = np.array([[.025, .025, .025]], dtype="<f4")
        (folder / "static.xyz").write_bytes(points.tobytes())
        info.update(staticPoints=1, staticSha256=hashlib.sha256(points.tobytes()).hexdigest())
        (folder / "info.json").write_text(json.dumps(info))
        saved = Maps(None, self.folder)
        raw = self.service.cloud(key)
        self.assertEqual(saved.catalog()[0]["staticPoints"], 1)
        self.assertEqual(saved.static_cloud(key), points.tobytes())
        self.assertEqual(saved.cloud(key), raw)
        package = BytesIO()
        saved.export(key, package)
        with ZipFile(package) as archive:
            self.assertEqual(archive.read("static.xyz"), points.tobytes())
        (saved.directory(key)/"static.xyz").write_bytes(bytes(12))
        with self.assertRaisesRegex(ValueError, "校验"):
            saved.static_cloud(key)

    def native(self, *, missing=False, bad_stamp=False, alignment=None):
        xyz = room().astype("<f4")
        raw = encode_cloud(dict(zip("xyz", xyz.T)), "pcd")
        digest = hashlib.sha256(raw).hexdigest()
        key, job = "pcd-" + digest, "record-012345abcdef"
        self.folder.mkdir()
        (self.folder / (key + ".pcd")).write_bytes(raw)
        rows = [[i*100000000, i*.01, 0., 0., 0., 0., 0., 1.] for i in range(1, 5)]
        if bad_stamp:
            rows[-1][0] += 10000000
        if not missing:
            doc = dict(job=job, pcd_sha256=digest, odom=len(rows), poses=rows)
            doc["alignment"] = dict(alignment or dict(rotationDegrees=0., levelFromCameraInit=np.eye(3).tolist()),
                                    lidarHeight=.35)
            doc["rtabGrid"] = dict(yaml="image: map.pgm\nresolution: 0.05\norigin: [-1, -1, 0]\n",
                                   pgm=base64.b64encode(zlib.compress(b"P5\n2 2\n255\n" + bytes([127,0,254,254]))).decode())
            (self.folder / (key + ".poses.json")).write_text(json.dumps(doc))
        scans = [(i*.1, 5) for i in range(5)]
        stats = dict(gaps=0, lag_ms=0)
        with patch("mapping.jobs.map_jobs.linked_recording", return_value=BAG), \
             patch("mapping.jobs.map_jobs.verify_recording", return_value=dict(imu=stats, cloud=stats)), \
             patch("mapping.jobs.map_jobs.bag_scans", return_value=scans):
            self.service.derive(job, key)
            self.service.thread.join(5)
        return self.service.status()

    def test_auto_save_keeps_onboard_correction(self):
        from mapping.registration.local_map import level_basis
        basis = level_basis(UP / np.linalg.norm(UP))
        with patch("mapping.grid.direction.estimate_rotation") as estimate:
            info = self.native(alignment=dict(rotationDegrees=-12., levelFromCameraInit=basis.tolist()))
        self.assertEqual(info["phase"], "saved", info)
        self.assertEqual(info["onboardRotationDegrees"], -12.)
        estimate.assert_not_called()

    def test_native_cloud_grid_and_track_use_one_pose_source(self):
        info = self.native()
        self.assertEqual(info["phase"], "saved", info)
        self.assertEqual(info["algorithm"], "FAST-LIO2")
        self.assertEqual(info["mode"], "onboard")
        self.assertEqual((info["frames"], info["original"]), (4, 5))
        grid = self.service.grid(info["id"])
        folder = self.service.directory(info["id"])
        cloud, poses, registration = verified_geometry(folder, info, grid["version"])
        self.assertEqual(cloud, (folder/"map.pcd").read_bytes())
        frame = np.asarray(json.loads(registration)["map_T_camera_init"])
        xyz = np.frombuffer(self.service.cloud(info["id"]), dtype="<f4").reshape(-1, 3)
        np.testing.assert_allclose(xyz, room() @ frame[:3, :3].T + frame[:3, 3], atol=1e-6)
        expected = np.array([row["map_T_sensor"] for row in json.loads(poses)])[:, :3, 3]
        np.testing.assert_allclose(grid["track3d"], expected)
        np.testing.assert_allclose(grid["track"], expected[:, :2])
        np.testing.assert_allclose(expected[:, 0], [.01, .02, .03, .04], atol=1e-6)
        np.testing.assert_allclose(expected[:, 2], .35, atol=.001)
        self.assertEqual(grid["resolution"], .05)
        self.assertEqual(grid["pixels"], [254, 254, 127, 0])
        for field in ("cloudSha256", "registrationSha256", "trajectorySha256", "version", "algorithm"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                verified_geometry(folder, {**info, field:""}, grid["version"])

    def test_rotated_grid_preserves_world_frame_track(self):
        key = self.native()["id"]
        original = self.service.grid(key)
        path = self.service.directory(key)/"map.yaml"
        path.write_text(path.read_text().replace(", 0.0]", ", 0.5]"))
        grid = self.service.grid(key)
        self.assertEqual(grid["yaw"], .5)
        self.assertEqual(grid["track"], original["track"])
        self.assertEqual(grid["track3d"], original["track3d"])

    def test_native_missing_poses_never_falls_back_to_icp(self):
        info = self.native(missing=True)
        self.assertEqual(info["phase"], "error")
        self.assertIn("轨迹", info["message"])

    def test_native_partial_alignment_cannot_be_saved(self):
        info = self.native(bad_stamp=True)
        self.assertEqual(info["phase"], "error")
        self.assertEqual(info["frames"], 3)
        with self.assertRaises(ValueError):
            self.service.action(dict(op="save", id=info["id"], name="bad"))

    def test_local_recording_if_available(self):
        candidates = sorted((p for p in DATA.glob("*/metadata.yaml")
                             if valid_dataset(p.parent.name)), reverse=True)
        for path in candidates:
            try:
                scans = bag_scans(path.parent.name)
                first = next(scans)
            except ValueError:
                continue
            try:
                self.assertGreaterEqual(first[1], 3)
                self.assertGreater(next(scans)[0], first[0])
            finally:
                scans.close()
            return
        self.skipTest("No completed local LiDAR bag")
