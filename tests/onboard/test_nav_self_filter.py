"""Offline geometry and timing. No DDS or hardware needed."""
import json
from pathlib import Path
import runpy
import tempfile
import unittest

import numpy as np

from onboard.perception.body.nav_self_filter import JointHistory, Model
from onboard.perception.lidar.nav_deskew import PoseSample, pose_time, scan_time

ROOT = Path(__file__).resolve().parents[2]
URDF = ROOT/'.cache/sensors/as2_model/as2.urdf'


class JointTests(unittest.TestCase):
    def setUp(self):
        # Single articulated collision sphere. Its center moves from +Y to +Z.
        model = Model.__new__(Model)
        model.mount = np.eye(4)
        model.mount[0, 3] = .1
        model.chain = [('base_link', 'foot', np.eye(4), 0, np.array([1., 0., 0.]))]
        offset = np.eye(4)
        offset[1, 3] = .3
        model.shapes = [('foot', offset, 'sphere', .028)]
        model.limits = np.tile([-2., 2.], (12, 1))
        self.history = JointHistory(model)
        self.points = np.array([[-.1, .3, 0], [-.1, .34, 0], [-.1, .6, 0], [-.1, 0, .3]])

    def test_mesh_bounds_follow_rotated_link_without_range_cutoff(self):
        model = self.history.model
        model.pitch = .002
        model.grids = {'foot': (np.ones((1, 1, 1), bool), np.array([0., 1.4, 0.]))}
        points = np.array([[-.1, 0., 1.4009], [-.1, 0., 1.4011], [-.1, 1.4, 0.]])
        np.testing.assert_array_equal(model.filter(points, [np.pi/2]), points[1:])
        np.testing.assert_array_equal(model.filter(points, [0.]), points[:2])

    def test_interpolation_adjacent_obstacle_and_shadow(self):
        h = self.history
        h.add(0, np.full(12, -np.pi/2))
        h.add(50_000_000, np.full(12, np.pi/2))
        result, status = h.filter(self.points, 25_000_000)
        self.assertEqual(status, dict(active=True, removed=1, span_ms=50.))
        np.testing.assert_array_equal(result, self.points[1:])
        np.testing.assert_array_equal(h.filter(self.points, 50_000_000)[0], self.points[:-1])

    def test_invalid_gap_rewind_and_no_extrapolation(self):
        h = self.history
        for ns, q, stamp in [(0, 0., 1), (100_000_000, 0., 50_000_000),
                             (110_000_000, 0., 111_000_000), (120_000_000, np.nan, 105_000_000),
                             (130_000_000, 3., 125_000_000), (140_000_000, 0., 135_000_000),
                             (135_000_000, 0., 136_000_000)]:
            h.add(ns, np.full(12, q))
            result, status = h.filter(self.points, stamp)
            self.assertIs(result, self.points)
            self.assertFalse(status['active'])

    def test_factory_cloud_and_joints_ignore_different_transport_delays(self):
        source = 1_797_756_468_400_000_000
        local = 1_759_139_711_111_000_000
        poses = []
        for t, arrival in [(0, 0), (40, 43)]:
            ns = source + t*10**6
            translated = pose_time(poses, ns, local + arrival*10**6)
            poses.append(PoseSample(ns, np.zeros(3), 0., np.zeros(4), .3, translated))
        # A delayed cloud is paired in source time even after further drift.
        cloud_source = source + 20_000_000
        self.assertEqual(scan_time(*poses, cloud_source), local + 20_000_000)
        later = 20 * 3600 * 10**9
        next_source = source + later + 2_700_000_000
        self.assertEqual(pose_time(poses, next_source, local + later), local + later)
        for ms, angle in [(19, -.05), (21, .05), (70, 1.), (72, 1.)]:
            self.history.add(source + ms*10**6, np.full(12, angle))
        result, status = self.history.filter(self.points, cloud_source)
        self.assertEqual(status, dict(active=True, removed=1, span_ms=2.))
        np.testing.assert_array_equal(result, self.points[1:])

    def test_release_rejects_partial_filter(self):
        deploy = runpy.run_path(str(ROOT/'scripts/deployment/deploy-navigation.py'))
        with self.assertRaisesRegex(ValueError, 'Incomplete dynamic'):
            deploy['check_filter']({'base_link_from_jt128.json'})

    @unittest.skipUnless(URDF.exists(), 'AS2 URDF cache required')
    def test_dynamic_mesh_tracks_all_links(self):
        model = Model(URDF, np.eye(4))
        q = model.limits.mean(axis=1)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'as2_mesh.npz'
            data = dict(pitch=.002)
            for name in model.poses(q):
                data[name] = np.ones((3, 3, 3), dtype=bool)
                data[name+'_origin'] = np.full(3, -.002)
            np.savez(path, **data)
            path.with_name('base_link_from_factory_body.json').write_text('[0,0,0,0,0,0,1]')
            model.load_mesh(path)
            for angles in (q, q + .2):
                frames = model.poses(angles)
                pts = np.array([frame[:3, 3] for frame in frames.values()])
                counts = {}
                result = model.filter(np.vstack([pts, [.7, 0, 0]]), angles, counts)
                np.testing.assert_allclose(result, [[.7, 0, 0]])
                self.assertEqual(set(counts), set(frames))

    @unittest.skipUnless(URDF.exists(), 'AS2 URDF cache required')
    def test_packaged_model_and_replay(self):
        deploy = runpy.run_path(str(ROOT/'scripts/deployment/deploy-navigation.py'))
        replay = runpy.run_path(str(ROOT/'scripts/verification/replay-self-filter.py'))
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            mount = folder/'mount.json'
            mount.write_text('[0,0,0,0,0,0,1]')
            inputs = folder/'inputs.json'
            inputs.write_text(json.dumps({'cmu_live':str(mount), 'navigation_frontend.sh':str(mount)}))
            release = deploy['prepare'](folder, inputs, (mount, URDF))
            self.assertIn('joints', (release/'navigation_frontend.sh').read_text(encoding='utf8'))
            model = Model(release/'as2.urdf', np.eye(4))
            q = model.limits.mean(axis=1)
            poses = model.poses(q)
            centers = [(poses[n]@o)[:3, 3] for n, o, _, _ in model.shapes]
            data = dict(b10=np.array(centers+[[2.,0.,.2]]), t10=[0,0,0,0,0,0,1],
                        joint_ns=[0,20], joint_q=[q,q])
            h = JointHistory(model)
            stats = replay['compare'](replay['archived_frames'](data, h, None), h, None, None)
            self.assertEqual((stats['active'], stats['removed']), (1, 31))
            self.assertGreater(stats['changed_bins'], 0)
