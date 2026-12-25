"""Use the same Python environment as the static-map exporter."""
import importlib.util
from pathlib import Path
import tempfile
import unittest


@unittest.skipUnless(importlib.util.find_spec("dufomap"), "Requires the static-map environment")
class StaticCloud(unittest.TestCase):
    def test_jt128_blind_zone_uses_each_origin_and_keeps_rgb_aligned(self):
        import numpy as np
        from scripts.mapping.static_cloud import StreamingMap, static_cloud

        y, z = (np.mgrid[-12:12, -12:12] + .5) * .05
        wall = np.column_stack((np.full(y.size, .025), y.ravel(), z.ravel()))
        origin = np.array([-4., 0., 0.])
        near = origin + (wall - origin) / 32
        mixed = np.stack((near, wall), axis=1).reshape(-1, 3).astype('<f4')
        model = StreamingMap()
        model.add(near, origin)
        self.assertFalse(model.pending)
        model.add(mixed, origin)
        preview = model.snapshot()
        self.assertGreater(len(preview), 400)
        self.assertTrue(np.all(preview[:, 0] > 0))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            np.vstack((near, mixed)).astype('<f4').tofile(root/'xyz.bin')
            (root/'rays.txt').write_text(
                f"1 {len(near)} -4 0 0 0\n2 {len(mixed)} -4 0 0 0\n")
            colors = np.full(len(near)+len(mixed), 0xFF000001, '<u4')
            colors[len(near)+1::2] = 0xFF000002
            colors.tofile(root/'colors.bin')
            result = static_cloud(root)
            self.assertEqual(set(map(tuple, result)), set(map(tuple, preview)))
            rgb = np.fromfile(root/'static.rgb', '<u4')
            np.testing.assert_array_equal(rgb, np.full(len(result), 2))

    def test_moving_occluder_in_front_of_wall(self):
        import numpy as np
        from scripts.mapping.static_cloud import static_cloud

        y, z = np.mgrid[-2:2:.025, -1:1:.025]
        wall = np.stack([np.full_like(y, 4), y, z], axis=-1).reshape(-1, 3)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (root / "xyz.bin").open("wb") as cloud, (root / "rays.txt").open("w") as rays:
                for key, center in enumerate(np.linspace(-.7, .7, 12), 1):
                    points = wall.copy()
                    # The nearer object replaces the wall return on each occluded ray.
                    points[(abs(y.ravel()/2-center) < .18) & (abs(z.ravel()) < .65)] *= .5
                    points.astype("<f4").tofile(cloud)
                    print(key, len(points), 0, 0, 0, 0, file=rays)
            result = static_cloud(root)
        self.assertGreater(len(result), 2800)
        self.assertTrue(np.all(np.abs(result[:, 0]-4) <= .05))

    def test_stream_reclassifies_a_previous_snapshot(self):
        import numpy as np
        from scripts.mapping.static_cloud import StreamingMap

        y, z = np.mgrid[-2:2:.025, -1:1:.025]
        wall = np.stack([np.full_like(y, 4), y, z], axis=-1).reshape(-1, 3).astype('<f4')
        blocked = wall.copy()
        blocked[abs(blocked[:, 1]) < .6] *= .5
        model = StreamingMap()
        model.add(blocked, [0, 0, 0])
        self.assertTrue(np.any(model.snapshot()[:, 0] < 3))
        model.add(wall, [0, 0, 0])
        cleared = model.snapshot()
        self.assertGreater(len(cleared), 2800)
        self.assertTrue(np.all(np.abs(cleared[:, 0] - 4) <= .05))
