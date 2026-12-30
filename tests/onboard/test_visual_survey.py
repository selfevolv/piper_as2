"""Offline camera-to-RTAB projection contracts. No ROS or robot connection."""
import json
from io import BytesIO
import struct
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

from onboard.mapping.fastlio.visual_survey import Camera, compensated_mount, initial_camera, project


class VisualSurveyTest(unittest.TestCase):
    def test_livo_stream_preserves_exposure_and_requires_clean_end(self):
        from simulation.fastlivo2.survey import synchronized
        stamp = 1797613972115154744
        header = struct.pack("<Q7dI", stamp, 1., 2., 3., 0., 0., 0., 1., 1)
        frame = header + struct.pack("<3f", 4., 5., 6.) + bytes(range(6))
        (row, xyz, bgr), = synchronized(BytesIO(frame + bytes(8)), (2, 1))
        self.assertEqual(row, [stamp, 1., 2., 3., 0., 0., 0., 1.])
        np.testing.assert_array_equal(xyz, [[4., 5., 6.]])
        np.testing.assert_array_equal(bgr, [[[0, 1, 2], [3, 4, 5]]])
        for partial in (frame[:-1], frame, frame + frame + bytes(8)):
            with self.assertRaises(ValueError):
                list(synchronized(BytesIO(partial), (2, 1)))

    def test_livo_pose_without_sweep_consumes_no_scan_or_image(self):
        from simulation.fastlivo2.survey import pairs, synchronized
        pose = (0., 0., 0., 0., 0., 0., 1.)
        xyz = struct.pack("<3f", 1., 2., 3.)
        header = struct.pack("<Q7dI", 1, *pose, 0)
        data = header + struct.pack("<Q7dI", 2, *pose, 1) + xyz + b"bgr" + bytes(8)
        first, second = synchronized(BytesIO(data), (1, 1))
        self.assertEqual(first, ([1, *pose], None, None))
        np.testing.assert_array_equal(second[2], [[[98, 103, 114]]])
        with self.assertRaises(ValueError):
            list(synchronized(BytesIO(header + bytes(8)), (1, 1)))
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"complete").touch()
            (root/"poses.txt").write_text("1 0 0 0 0 0 0 1 0\n2 0 0 0 0 0 0 1 1\n")
            (root/"body.f32").write_bytes(xyz)
            a, b = pairs(root)
            self.assertEqual(a, first[:2])
            self.assertEqual(b[0], second[0])
            np.testing.assert_array_equal(b[1], second[1])

    def test_joint_replay_uses_final_geometry_without_replacing_seed(self):
        root = Path(__file__).resolve().parents[2]/"onboard/mapping"
        with TemporaryDirectory() as tmp, patch.object(sys, "path", [
                str(root/"fastlio"), str(root/"localization"), *sys.path]):
            with patch("nav_calibration.load", return_value=([0,0,.4,0,0,0,1],"operator")):
                seed = initial_camera(dict(time_sync="openvins", calibrate_camera=True, max_skew_ns=50))
            self.assertEqual(seed["intrinsics"], [400,400,640,360])
            self.assertEqual(seed["distortion"], [.2606,0,0,0])
            self.assertEqual((seed["model"],seed["size"]), ("fisheye",[1280,720]))
            np.testing.assert_allclose(seed["body_from_optical"][:3], [-.015713281,.058425665,.004702987])
            path = Path(tmp)/"record-example.camera.sqlite"
            db = sqlite3.connect(path)
            try:
                db.executescript("CREATE TABLE calibration(doc TEXT); CREATE TABLE frames(pts_ns INTEGER);"
                                 "INSERT INTO frames VALUES(100);")
                db.execute("INSERT INTO calibration VALUES(?)", (json.dumps(seed),))
                db.commit()
            finally:
                db.close()
            geometry = dict(intrinsics=[401,402,641,361], distortion=[.21,0,0,0],
                            body_from_optical=[.01,.02,.03,0,0,0,1])
            final = dict(initialized=True, offset_ns=20, camera=geometry)
            (Path(tmp)/"record-example.clock.jsonl").write_text(json.dumps(dict(final=final, calibration=seed)))
            camera = Camera(path)
            self.assertEqual(camera.initial, seed)
            self.assertEqual(camera.doc["intrinsics"], geometry["intrinsics"])
            self.assertEqual(camera.doc["distortion"], geometry["distortion"])
            np.testing.assert_allclose(camera.mount[:3,3], [.01,.02,.03])
            self.assertEqual(camera.match(120), (100,0))

    def test_nearest_optical_z_after_translation_and_invalid_pixels(self):
        image = np.full((3, 3, 3), [5, 10, 20], np.uint8)
        field = np.ones((3,3), bool)
        field[1,2] = False
        # Two hits on one ray, one behind the lens and one outside the rectified image.
        scan = np.array([[1,0,3], [1,0,1], [1,0,-1], [2,0,1]], float)
        transform = np.eye(4)[:3]
        transform[0,3] = 1
        depth, colors = project(scan, image, transform, [1,1,1,1], field)
        self.assertEqual(depth.sum(), 1)
        self.assertEqual(depth[1,1], 1)
        self.assertEqual(colors[:,3].tolist(), [0,1,0,0])
        self.assertEqual(colors[1,:3].tolist(), [5,10,20])

    def test_clock_offset_sign_and_missing_frame(self):
        camera = Camera.__new__(Camera)
        camera.clock = None
        camera.times = [100, 200]
        camera.doc = dict(offset_ns=20, max_skew_ns=5)
        self.assertEqual(camera.match(216), (200, 4))
        self.assertEqual(camera.match(125), (100, -5))
        with self.assertRaisesRegex(ValueError, "Camera skew"):
            camera.match(226)

    def test_online_clock_and_interpolated_optical_center(self):
        # Deliberately use Unix nanoseconds, a nonzero lever arm and a rotating body.
        start = 1797613972115154744
        end = start+100_000_000
        q = np.sqrt(.5)
        poses = [[start,0,0,0,0,0,0,1], [end,1,0,0,0,0,q,q]]
        camera = Camera.__new__(Camera)
        camera.clock = dict(offset_ns=-20_000_000)
        camera.doc = dict(offset_ns=0, max_skew_ns=50_000_000)
        camera.times = [start+19_999_999, start+70_000_000]
        # The closer frame lies before the first known pose after clock correction.
        pts, residual = camera.match(start, poses)
        self.assertEqual((pts,residual), (start+70_000_000,50_000_000))
        mount = np.eye(4)
        mount[0,3] = .1
        forward = compensated_mount(mount, poses, start, start+residual)
        np.testing.assert_allclose(forward[:3,3], [.5+.1*q,.1*q,0], atol=1e-9)
        np.testing.assert_allclose(forward[:3,0], [q,q,0], atol=1e-9)
        backward = compensated_mount(mount, poses, end, end-residual)
        np.testing.assert_allclose(backward[:3,3], [.1*q,.5-.1*q,0], atol=1e-9)
        with self.assertRaises(ValueError):
            compensated_mount(mount, poses, end, end+1)
