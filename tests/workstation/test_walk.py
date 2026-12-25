import json
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
import importlib.util

if not all(importlib.util.find_spec(name) for name in ("rosbags", "cyclonedds", "scipy", "PIL")):
    raise unittest.SkipTest("Requires the DDS environment")

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts/mapping"))
from relocalize_walk import solve, cKDTree, level_scan, hypotheses
from walk_extrinsics import calibrate
from refine_walk import floor_frame, fuse, transform
from mapping.registration.local_map import read_reference_map
from walk_grid import votes, classify, FREE, UNKNOWN, OCCUPIED


class WalkTests(unittest.TestCase):
    def test_floor(self):
        x, y = np.indices((30, 30)).reshape(2, -1) * 0.05
        p = np.column_stack([x, y, -0.35 + 0.02 * x - 0.01 * y])
        frame = floor_frame(p)
        self.assertTrue(np.allclose(transform(p, frame)[:, 2], 0))
        self.assertAlmostEqual(np.linalg.det(frame[:3, :3]), 1.0)
        with self.assertRaises(ValueError):
            floor_frame(p[:3])

    def test_distinct_scan_votes(self):
        p = np.tile([1.01, 1.01, 0.4], (100, 1))
        self.assertEqual(len(fuse([p], 0.05)), 0)
        _, g, o, u = votes([p], 0.05, [[0, 0]])
        self.assertEqual(int(o.max()), 1)
        self.assertEqual(int((classify(g, o, u) == OCCUPIED).sum()), 0)
        _, g, o, u = votes([p] * 3, 0.05, [[0, 0]] * 3)
        self.assertEqual(int((classify(g, o, u) == OCCUPIED).sum()), 1)

    def test_conflicts(self):
        g = np.array([0, 4, 20, 4, 4])
        self.assertEqual(
            classify(g, np.array([0, 0, 4, 2, 0]), np.array([0, 0, 0, 0, 8])).tolist(),
            [UNKNOWN, FREE, OCCUPIED, UNKNOWN, UNKNOWN],
        )
        self.assertLess(0.25, 1 - UNKNOWN / 255)
        self.assertGreater(0.65, 1 - UNKNOWN / 255)

    def test_near_low_hit_is_ambiguous(self):
        scan = np.array([[0.52, 0.04, 0.15]])
        _, g, o, u = votes([scan] * 4, 0.05, [[0, 0]] * 4)
        self.assertTrue((classify(g, o, u) == UNKNOWN).all())
        self.assertEqual(u.max(), 4)

    def test_registered_frames_and_native_cloud_are_not_transformed_twice(self):
        scripts = Path(__file__).resolve().parents[2] / "scripts"
        points = np.array([[1.02, 0.02, 0.02], [2.02, 0.02, 0.02]], dtype="<f4")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stamps = list(range(11))
            data = dict(registered=stamps, scans=11,
                        poses=[[t, 1, 0, 0, 0, 0, 0, 1] for t in stamps])
            (root / "poses.json").write_text(json.dumps(data))
            # Missing frame 10 must not be opened when using a cut-off.
            for stamp in stamps[:10]:
                np.save(root / f"{stamp}.npy", np.vstack([points, [1.04, 0.02, 0.02]]))
            (root / "fastlio.pcd").write_bytes(
                b"FIELDS x y z\nSIZE 4 4 4\nTYPE F F F\nCOUNT 1 1 1\n"
                b"POINTS 2\nDATA binary\n" + points.tobytes())
            for path, options, scans in (("assemble-lio.py", {"until_ns": 9}, 10), ("assemble.py", {}, 11)):
                assemble = runpy.run_path(str(scripts / "mapping" / path))["assemble"]
                output = root / str(scans)
                assemble(root, output, up=[0, 0, 9.81], **options)
                record = json.loads((output / "trajectory.json").read_bytes())
                self.assertEqual(record["map_scans"], scans)
                self.assertEqual(len(record["poses"]), scans)
                np.testing.assert_allclose(read_reference_map(output, record), points, atol=1e-5)


class ColdStartTest(unittest.TestCase):
    def test_unknown_position_and_heading(self):
        rng = np.random.default_rng(42)
        floor = rng.uniform([-2, -2, 0], [2, 2, 0], (500, 3))
        structures = rng.uniform([-2, -2, .15], [2, 2, 2.9], (1200, 3))
        model = np.vstack((floor, structures))
        yaw = np.radians(-57)
        c, s = np.cos(yaw), np.sin(yaw)
        rotation = np.array([[c, 0, s], [s, 0, -c], [0, 1, 0]])
        scan = (model-[.6, -.4, .4]) @ rotation
        result = solve(model, cKDTree(model), scan, np.array([0., 9.81, 0.]))
        np.testing.assert_allclose(result["xy"], [.6, -.4], atol=.005)
        self.assertAlmostEqual(result["yaw"], yaw, places=3)

    def test_reject_floor_only_and_ambiguous_geometry(self):
        with self.assertRaises(ValueError):
            level_scan(np.zeros((10, 3)), np.array([0., 9.8, 0.]))
        line = np.column_stack((np.linspace(-1, 1, 100), np.zeros(100), np.ones(100)))
        with self.assertRaises(ValueError):
            hypotheses(line, line)


class SurveyTests(unittest.TestCase):
    def setUp(self):
        self.rotation = np.array([[0, 0, 1], [1, 0, 0], [0, 1, 0]])
        self.translation = np.array([.2, -.03, .08])
        x = np.random.default_rng(24).uniform(-1., 1., (10, 3))
        y = x @ self.rotation.T + self.translation
        pairs = [dict(id=i, lidar=a.tolist(), base=b.tolist()) for i,(a,b) in enumerate(zip(x,y))]
        self.data = dict(parent="base_link", child="hesai_lidar", units="m", fit=pairs[:6], holdout=pairs[6:])

    def test_sensor_to_base_direction(self):
        result = calibrate(self.data, .001)
        m = np.array(result["base_T_lidar"])
        np.testing.assert_allclose(m[:3, :3], self.rotation, atol=1e-10)
        np.testing.assert_allclose(m[:3, 3], self.translation, atol=1e-10)
        self.assertLess(result["holdout"]["max_m"], 1e-10)

    def test_reject_wrong_scale_or_frame(self):
        for key, value in (("parent","map"),("units","mm"),("child","base_link")):
            with self.assertRaises(ValueError):
                calibrate({**self.data, key:value}, .01)

    def test_reject_reused_targets(self):
        self.data["holdout"][0] = dict(self.data["fit"][0], id=40)
        with self.assertRaises(ValueError):
            calibrate(self.data, .01)

    def test_bad_holdout(self):
        self.data["holdout"][0]["base"][0] += .05
        with self.assertRaises(ValueError):
            calibrate(self.data, .01)

    def test_collinear(self):
        for i, row in enumerate(self.data["fit"]):
            row["lidar"] = [i, 0, 0]
        with self.assertRaises(ValueError):
            calibrate(self.data, .01)
