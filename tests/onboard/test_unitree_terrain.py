"""Sensor-only regression cases. No ROS or motion required."""
from collections import deque
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

import numpy as np
import yaml

from onboard.perception.lidar.nav_map_stream import join
from onboard.perception.lidar.nav_scan import configure_nav2, double_cylinder_footprint, profile
from onboard.perception.lidar.nav_terrain import fuse, level_rotation, project, self_voxels, verify_volume


class ScanProfileTests(unittest.TestCase):
    def test_planner_tracker_and_both_goal_checkers_share_distance(self):
        config = Path(__file__).parents[2] / 'onboard/navigation/config/navigation.yaml'
        params = yaml.safe_load(config.read_bytes())
        with TemporaryDirectory() as directory:
            root = Path(directory)
            planner = {'grid_map.double_cylinder_offset': .18, 'grid_map.double_cylinder_radius': .25}
            tracker = dict(max_vx=.75, max_vy=.35, max_vyaw=1., finish_dist=.15)
            for file, node, values in [('planner', 'scan_planner_node', planner),
                                       ('controllers', 'closed_loop_controller', tracker)]:
                (root / (file + '.yaml')).write_text(yaml.safe_dump({node: {'ros__parameters': values}}))
            scan = profile(root)
            configure_nav2(params, root)
        distance = scan['/as2_scan/closed_loop_controller']['ros__parameters']['finish_dist']
        self.assertEqual(scan['/as2_scan/scan_planner_node']['ros__parameters']['manager.finish_dist'], distance)
        server = params['controller_server']['ros__parameters']
        for checker in ('goal_checker', 'position_checker'):
            self.assertEqual(server[checker]['xy_goal_tolerance'], distance)

    def test_nav2_edges_enclose_both_discs_and_keep_the_waist(self):
        radius, offset, cell = .25, .18, .02
        points = np.array(double_cylinder_footprint(radius, offset, cell))
        edges = np.roll(points, -1, axis=0) - points
        lengths = np.linalg.norm(edges, axis=1)
        self.assertTrue(np.all((lengths > 0) & (lengths <= cell)))
        for x in (-offset, offset):
            delta = points - [x, 0]
            t = np.clip(-(delta * edges).sum(axis=1) / lengths**2, 0, 1)
            distances = np.linalg.norm(delta + t[:, None] * edges, axis=1)
            self.assertGreaterEqual(distances.min(), radius - 1e-12)
        waist = points[points[:, 0] == 0, 1]
        np.testing.assert_allclose(np.sort(waist), np.sqrt(radius**2 - offset**2) * np.array([-1, 1]))


class TerrainTests(unittest.TestCase):
    def setUp(self):
        self.mount = np.eye(4)
        self.mount[:3, 3] = [.3, 0, .4]
        body = np.eye(4)
        body[2, 3] = .3
        shapes = [('base_link', body, 'box', np.array([.2, .1, .2]))]
        self.model = SimpleNamespace(mount=self.mount, shapes=shapes,
                                     poses=lambda q: q or {'base_link': np.eye(4)},
                                     grids={}, pitch=.002)
        self.h = np.full((128, 128), np.nan)
        self.g = np.zeros((24, 128, 128), np.uint8)

    def terrain(self, q=None):
        return project(self.h, self.g, np.eye(3), self.mount, self.model, q)[0]

    def test_body_cull_preserves_voxel_indices_at_both_feet(self):
        grid = np.ones((1, 1, 1), bool)
        self.model.grids = {k: (grid, np.zeros(3)) for k in ('left', 'right')}
        frames = {k: np.eye(4) for k in self.model.grids}
        frames['left'][1, 3], frames['right'][1, 3] = -.4, .4
        # Distant points are interleaved with hits on opposite voxel faces.
        local = np.array([[2., 0., 0.], [0., .424, 0.], [0., 0., 0.],
                          [0., -.424, 0.], [-2., 0., 0.]])
        mask = self_voxels(local, np.eye(3), self.model, frames, .025)
        np.testing.assert_array_equal(mask, [False, True, False, True, False])

    def test_source_stamp_join_never_reuses_a_map(self):
        heights = deque([(10, 'old'), (100000, 'new')])
        grids = deque([(50000, 'other'), (100297, 'match')])
        volume = deque([(99999, 'vol')])
        self.assertEqual(list(join(heights, grids, volume)),
                         [((100000, 'new'), (100297, 'match'), (99999, 'vol'))])
        self.assertFalse(heights or grids or volume)

    def test_production_pair_without_volume(self):
        h, c = deque([(400, 'height')]), deque([(650, 'bits')])
        self.assertEqual(list(join(h, c)), [((400, 'height'), (650, 'bits'))])

    def test_moving_odom_origin_rotation_and_missing_volume(self):
        pose = np.eye(4)
        pose[:3, 3] = [5., 6., 2.]
        pose[:2, :2] = [[0, -1], [1, 0]]
        volume = np.zeros((38, 128, 128), np.uint8)
        volume[0, 1, 0] = volume[37, 127, 127] = 1
        self.g[10, 5, 12] = 1
        out, points, indices = fuse(self.g, volume, [5., 6., 2.], pose)
        self.assertEqual(np.argwhere(out).tolist(), [[10, 5, 12]])
        self.assertEqual(indices.tolist(), [[65, 63, 12]])
        np.testing.assert_allclose(points[0], [.075, -.025, .025])
        volume.fill(0)
        self.assertTrue(np.array_equal(fuse(self.g, volume, [5., 6., 2.], pose)[0], self.g))

    def test_volume_z_preserved_and_collision_only_cells_retained(self):
        self.h[64, 65] = -.375
        self.g[5, 64, 65] = self.g[9, 64, 66] = 1
        volume = np.zeros((38, 128, 128), np.uint8)
        volume[0, 0, 0] = 1
        # Actual height 5.1 cm. Snapping to the collision center makes it 7.5 cm.
        grid, info = verify_volume(self.h, self.g, volume, [.05, 0., -.374], np.eye(4),
                             self.mount, self.model, None)
        self.assertEqual(info['collisionOnly'], 1)
        self.assertEqual(grid[64, 65:67].tolist(), [0, 100])

    def test_no_free_from_sentinel_mesh_or_overhang(self):
        self.g[4, 64, 64:69] = 1
        self.h[64, 65:68] = -.375
        self.g[11, 64, 66] = 1
        self.g[20, 64, 67:69] = 1
        self.assertEqual(self.terrain()[64, 64:69].tolist(), [-1, 0, 100, 0, -1])

    def test_box_top_and_moving_leg(self):
        self.h[64, 65:67] = -.225
        self.g[7, 64, 65:67] = 1
        self.model.grids = {'leg': (np.ones((4, 4, 4), bool), np.array([.018, -.003, -.003]))}

        def poses(x):
            link = np.eye(4)
            link[:3, 3] = [x, .025, .175]
            return {'base_link': np.eye(4), 'leg': link}

        self.model.poses = poses
        self.assertEqual(self.terrain(.075)[64, 65:67].tolist(), [-1, 100])
        self.assertEqual(self.terrain(.125)[64, 65:67].tolist(), [100, -1])
        self.g.fill(0)
        self.assertTrue((self.terrain(.125) == -1).all())

    def test_floor_quantization_and_leg_shadow_do_not_create_lethal_cells(self):
        # AS2 in place: columns 3/4/5 and 3/5, 5 cm voxels. A nearby
        # lower floor sample used to turn a surface into a lethal cell.
        self.h[63, 64] = -.425
        self.h[64, 64:67] = -.325
        self.g[3:6, 64, 64] = 1
        self.g[[3, 5], 64, 65] = 1
        self.g[5, 64, 66] = 1
        self.assertEqual(self.terrain()[64, 64:67].tolist(), [-1, -1, 100])
        self.g[6, 64, 64:66] = 1
        self.assertEqual(self.terrain()[64, 64:66].tolist(), [100, 100])

    def test_footprint_is_not_a_blanket_mask(self):
        self.h[64, 64:67] = -.375
        self.g[4, 64, 64:67] = 1
        self.g[8, 64, 64] = 1
        self.g[5, 64, 65] = 1
        self.h[64, 65] = np.nan
        self.assertEqual(self.terrain()[64, 64:67].tolist(), [100, 100, 0])

    def test_articulated_clearance(self):
        self.g[15, 65, 65] = 1
        self.assertEqual(self.terrain()[65, 65], -1)
        raised = np.eye(4)
        raised[2, 3] = .7
        self.model.shapes = [('link', np.eye(4), 'box', np.array([.1, .1, .05]))]
        self.assertEqual(self.terrain({'link': raised})[65, 65], 100)

    def test_mesh_extends_above_urdf_primitive(self):
        self.g[15, 64, 72] = 1
        self.assertEqual(self.terrain()[64, 72], -1)
        self.model.grids = {'base_link': (np.ones((1, 1, 1), bool), np.array([0., 0., .56]))}
        self.assertEqual(self.terrain()[64, 72], 100)

    def test_supported_packet_pitch_and_clear_floor(self):
        self.h.fill(-.375)
        self.g[4] = 1
        grid, _ = project(self.h, self.g, np.eye(3), self.mount, self.model, None,
                          resolution=float(np.float32(.05)))
        self.assertTrue((grid == 0).all())

    def layers(self):
        return project(self.h, self.g, np.eye(3), self.mount, self.model, None,
                       split_layers=True, resolution=float(np.float32(.05)))

    def test_height_grade_and_no_fill_across_missing_observations(self):
        self.g[3, 64, 60] = 1
        self.g[4, 64, 61:64] = 1
        self.h[64, 60:64] = [-.425, -.375, np.nan, -.375]
        local, blockers, stats = self.layers()
        self.assertEqual(local[64, 60], 0)
        self.assertGreater(local[64, 61], 0)
        self.assertLess(local[64, 61], 100)
        self.assertEqual(local[64, 62:64].tolist(), [-1, 0])
        self.assertTrue((blockers == -1).all())
        self.assertEqual(stats['graded'], 1)

    def test_front_voxel_is_local_until_confirmed_by_height_and_solid_column(self):
        # At the front edge of the footprint. No special exemption near the start.
        self.h[65, 73] = -.375
        self.g[[4, 8], 65, 73] = 1
        for height in [-.375, -.175, np.nan]:
            self.h[65, 73] = height
            local, blockers, _ = self.layers()
            self.assertEqual((local[65, 73], blockers[65, 73]), (100, -1))
        self.g[4:9, 65, 73] = 1
        self.h[65, 73] = -.175
        local, blockers, _ = self.layers()
        self.assertEqual((local[65, 73], blockers[65, 73]), (100, 100))
        self.h[65, 73] = -.375
        self.g[5:, 65, 73] = 0
        local, blockers, _ = self.layers()
        self.assertEqual((local[65, 73], blockers[65, 73]), (0, -1))

    def test_low_solid_step_stays_lethal_locally_and_costly_globally(self):
        self.model.shapes[0][3][2] = .05
        self.g[3:7, 69, 56] = 1
        self.h[69, 56] = -.275
        local, blockers, stats = self.layers()
        self.assertAlmostEqual(stats['belly'], .25)
        self.assertEqual(local[69, 56], 100)
        self.assertTrue(0 < blockers[69, 56] < 100)
        self.g[7:10, 69, 56] = 1
        self.h[69, 56] = -.125
        local, blockers, _ = self.layers()
        self.assertEqual((local[69, 56], blockers[69, 56]), (100, 100))

    def test_no_free_space_from_height_alone(self):
        self.h.fill(-.375)
        local, blockers, _ = self.layers()
        self.assertTrue((local == -1).all())
        self.assertTrue((blockers == -1).all())

    def test_remove_yaw(self):
        r = np.array([[0., -1, 0], [1, 0, 0], [0, 0, 1]])
        tilt = np.array([[1., 0, 0], [0, .8, -.6], [0, .6, .8]])
        pose = np.eye(4)
        pose[:3, :3] = r @ tilt
        np.testing.assert_allclose(level_rotation(pose), tilt, atol=1e-12)
