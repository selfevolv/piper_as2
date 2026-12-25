from pathlib import Path
import sys
import tempfile
from unittest.mock import patch
from tests.fixtures.as2_fixture import LoopbackCase
import json
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "workstation"))
from mapping.grid import grid_io


class OfflineMapTest(LoopbackCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        meta = dict(width=2, height=2, resolution=.05, origin=[-1, 0],
                    cells=dict(occupied=1, free=2, unknown=1))
        (self.root / "grid.json").write_text(json.dumps(meta))
        (self.root / "map.pgm").write_bytes(b"P5\n2 2\n255\n"+bytes([0, 127, 254, 254]))
        (self.root / "map.yaml").write_text(
            "image: map.pgm\nmode: trinary\nresolution: 0.05\norigin: [-1,0,0]\n"
            "negate: 0\noccupied_thresh: 0.65\nfree_thresh: 0.25\n")

    def test_coordinates(self):
        self.assertEqual(grid_io.read_map(self.root)["pixels"], [254, 254, 0, 127])

    def test_walk_grid_against_nav2_layout(self):
        from types import SimpleNamespace as Value
        import runpy

        check = Path(__file__).resolve().parents[2] / "simulation/bench/check_walk_grid.py"
        verify = runpy.run_path(str(check))["verify"]
        info = Value(width=2, height=2, resolution=.05, origin=Value(position=Value(x=-1, y=0)))
        verify(Value(info=info, data=[0, 0, 100, -1]), self.root)
        with self.assertRaisesRegex(ValueError, "grid mismatch"):
            verify(Value(info=info, data=[100, -1, 0, 0]), self.root)

    def test_grid_availability_is_independent_of_removed_browser_search_limits(self):
        grid = dict(width=1200, height=900, resolution=.2, yaw=.2, cells={"free": 1})
        self.assertEqual(grid_io.plan_reason(grid), "")
        grid["cells"]["free"] = 0
        self.assertTrue(grid_io.plan_reason(grid))

    def test_truncated(self):
        (self.root / "map.pgm").write_bytes(b"P5\n2 2\n255\n")
        with self.assertRaises(ValueError):
            grid_io.read_map(self.root)

    def test_unknown_transform(self):
        f = self.root / "map.yaml"
        f.write_text(f.read_text().replace("[-1,0,0]", "[-1,0,1]"))
        with self.assertRaises(ValueError):
            grid_io.read_map(self.root)

    def test_only_bundle_files_under_assets_are_public(self):
        from communication.http.local_http import LocalServer

        bundles = self.root / "assets"
        bundles.mkdir()
        for name in ("app.js", ".hidden.js", "app.js.map", ".env"):
            (bundles / name).write_bytes(b"bundle")
        (self.root / "outside.js").write_bytes(b"private")
        with patch("communication.http.local_http.DIST", self.root):
            self.serve(LocalServer(0, [], assets=True))
        script, headers = self.request("/assets/app.js", with_headers=True)
        self.assertEqual(script, b"bundle")
        self.assertEqual(headers.get_content_type(), "text/javascript")
        self.request("/assets/app.js", expected=304, **{"If-None-Match": headers["ETag"]})
        for name in (".hidden.js", ".env", "app.js.map", "../outside.js", "%2e%2e%5coutside.js"):
            self.request("/assets/" + name, expected=404)

    def test_replay_bound_to_both_maps(self):
        import hashlib
        raw = b"reference"
        (self.root/"map.ply").write_bytes(raw)
        data = dict(grid=grid_io.read_map(self.root)["version"], reference=hashlib.sha256(raw).hexdigest(),
                    matches=[{}]*12, offline_only=True, xy=[0, 0], prior=[0, 0],
                    yaw=0, rmse=.025, radius=.03)
        report = self.root/"relocalization.json"
        report.write_text(json.dumps(data))
        self.assertIn("replay", grid_io.reference_grid(self.root))
        for key in ("grid", "reference"):
            report.write_text(json.dumps({**data, key: "other"}))
            self.assertNotIn("replay", grid_io.reference_grid(self.root))
        report.write_text(json.dumps({**data, "matches": []}))
        self.assertNotIn("replay", grid_io.reference_grid(self.root))
