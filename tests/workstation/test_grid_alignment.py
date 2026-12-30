"""The Nav2 raster, localization cloud, and trajectory must stay in one frame."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from tests.fixtures.as2_fixture import require_dds

ROOT = require_dds()
import numpy as np
from mapping.grid.alignment import rotate_map
from mapping.grid.direction import estimate_rotation
from mapping.grid.grid_io import read_map
from mapping.jobs.map_jobs import write_map
from mapping.registration.local_map import read_cloud, verified_geometry
from mapping.registration.lio_projection import FastLioBuilder


class AlignmentTest(unittest.TestCase):
    def test_onboard_export_and_sync_keep_the_same_heading_with_tilted_lidar(self):
        from scipy.spatial.transform import Rotation
        paths = [str(ROOT / name) for name in ("onboard/mapping/fastlio", "onboard/mapping/localization",
                 "shared", "workstation/mapping/grid")]
        with patch.object(sys, "path", paths + sys.path), patch.dict(sys.modules):
            import registered_survey as export
        level = Rotation.from_euler("zx", [20, 75], degrees=True).as_matrix()
        stamps = [100, 200, 300]
        survey = export.RegisteredSurvey.__new__(export.RegisteredSurvey)
        survey.pending, survey.paired, survey.buffered = {}, stamps, None
        survey.level = level
        graph = survey.graph = Mock(stamps=stamps, origin=np.array([0., 0.]))
        graph.mem.camera = None
        graph.mem.mapping = .4
        graph.finish.return_value = np.tile([1., 0., 0.], (100, 1))
        graph.pixels.return_value = np.array([[-1, -1], [0, 100]], np.int8)
        rows = [[t, 0., 0., 0., 0., 0., 0., 1.] for t in stamps]
        with tempfile.TemporaryDirectory() as tmp, patch.object(export, "estimate_rotation", return_value=30.):
            folder = Path(tmp)
            np.savetxt(folder/"rays.txt", [[i, 100, 1., 0., 0., 0.] for i in range(3)])
            poses = survey.finish(folder, rows, None)
            self.assertEqual(json.loads((folder/"fastlio-original.poses.json").read_bytes()), rows)
            self.assertEqual(read_map(folder)["resolution"], .05)
            cloud = folder/"fastlio.pcd"
            digest = hashlib.sha256(cloud.read_bytes()).hexdigest()
            key = "pcd-" + digest
            cloud.rename(folder/(key+".pcd"))
            (folder/(key+".poses.json")).write_text(json.dumps(dict(job="test", pcd_sha256=digest,
                poses=poses, odom=len(poses), alignment=survey.alignment, rtabGrid=survey.native_grid)))
            builder = FastLioBuilder()
            builder.load(folder, key, "test")
            for stamp in stamps:
                builder.add(stamp/1e9)
            self.assertEqual(builder.grid()["pixels"], read_map(folder)["pixels"])
            self.assertEqual(builder.grid()["origin"], read_map(folder)["origin"])
            expected = Rotation.from_euler("z", 30, degrees=True).as_matrix()
            np.testing.assert_allclose(builder.xyz[0], expected[:, 0]+[0, 0, .4], atol=1e-6)
            pose = builder.frame @ builder.native[-1]
            np.testing.assert_allclose(pose[:3, 3], expected[:, 0]+[0, 0, .4], atol=1e-6)
            np.testing.assert_allclose(pose[:3, :3], expected @ level, atol=1e-6)

    def test_wall_correction_uses_map_y_up_and_ignores_scan_boundary(self):
        import cv2
        pixels = np.full((220, 220), 127, dtype=np.uint8)
        corners = cv2.boxPoints(((110, 110), (160, 96), 17)).round().astype(np.int32)
        grid = dict(width=220, height=220, pixels=pixels)
        cv2.fillConvexPoly(pixels, corners, 254)
        self.assertIsNone(estimate_rotation(grid))
        cv2.polylines(pixels, [corners], True, 0, 3)
        self.assertAlmostEqual(estimate_rotation(grid), -17, delta=1)

    def test_rotated_bundle_preserves_cell_centers_and_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            info = dict(algorithm="FAST-LIO2", pcd="pcd-" + "0"*64)
            grid = dict(width=2, height=1, resolution=.5, origin=[1, 2], pixels=[0, 254],
                        track=[[1.25, 2.25]], track3d=[[1.25, 2.25, 1]])
            xyz = np.array(grid["track3d"], dtype="<f4")
            pose = np.eye(4)
            pose[:3, 3] = xyz[0]
            registration = dict(map_T_camera_init=pose.tolist())
            write_map(folder, info, grid, xyz, [dict(map_T_sensor=pose.tolist())], registration)
            xyz.tofile(folder / "static.xyz")
            rotated = rotate_map(folder, 90)
            result = read_map(folder)
            self.assertEqual(result["origin"], [-2.5, 1])
            self.assertEqual((result["width"], result["height"], result["pixels"]), (1, 2, [0, 254]))
            _, trajectory, frame = verified_geometry(folder, rotated, result["version"])
            expected = [-2.25, 1.25, 1]
            self.assertEqual(json.loads((folder/"grid.json").read_bytes())["track"], [expected[:2]])
            np.testing.assert_allclose(read_cloud(folder/"map.pcd"), [expected])
            np.testing.assert_allclose(np.fromfile(folder/"static.xyz", "<f4"), expected)
            sensor = json.loads(trajectory)[0]["map_T_sensor"]
            self.assertEqual(sensor, json.loads(frame)["map_T_camera_init"])
            np.testing.assert_allclose(np.array(sensor)[:3, 3], expected)
            np.testing.assert_allclose(np.array(sensor)[:3, 0], [0, 1, 0])
            (folder/"poses.json").write_text("[]")
            with self.assertRaisesRegex(ValueError, "poses.json"):
                rotate_map(folder, -90)
