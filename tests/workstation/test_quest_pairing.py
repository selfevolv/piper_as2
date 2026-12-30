"""Run both loopback listeners with synthetic SDP, without connecting to a device."""
import base64
import hashlib
import re
from unittest.mock import patch
from uuid import uuid4

from tests.fixtures.as2_fixture import LoopbackCase, webrtc_imports

with webrtc_imports():
    from app.dashboard.dashboard import make_server


class QuestPairingTest(LoopbackCase):
    def test_opt_in(self):
        self.serve(make_server(0))
        self.assertIsNone(self.app.quest)
        self.assertIn("-VR", self.request("/api/vr/pair", {}, expected=503)["error"])

    def test_isolated_origins_and_assets(self):
        quest = self.serve(make_server(0, vr_port=0)).quest
        origin = f"http://127.0.0.1:{quest.server_port}"
        for server, path, wrong in [(quest, "/pair", self.origin), (self.app, "/api/vr/pair", origin)]:
            for value in (wrong, None, "https://example.org"):
                self.request(path, {}, server=server, Origin=value, expected=403)
            self.request(path, {}, server=server, Host="example.org", expected=403)
            self.request(path, b"{}", server=server, expected=400)
            self.request(path, {"sdp": "v=0" + "a"*65536}, server=server, expected=400)
            self.request(path, {"id": str(uuid4()), "sdp": "invalid"}, server=server, expected=400)
        for path in ("/live/enable", "/api/vr/pair", "/api/command/stop"):
            self.request(path, {}, server=quest, expected=404)
        for path in ("/api/ui", "/api/overview/live", "/health/ready", "/assets/index.js",
                     "/three.cjs", "/vr-control.js"):
            self.request(path, server=quest, expected=404)
        for path in ("/", "/vr.js", "/vr-peer.js", "/cloud.js", "/chase.js", "/surround.js", "/rig.js",
                     "/voxelLayer.js", "/sceneVoxels.js", "/potree.js", "/Pass.js", "/Potree-LICENSE.txt", "/as2/rig.json",
                     "/as2/model.bin.gz", "/as2/LICENSE", "/vr.css", "/icon.svg", "/three.module.min.js", "/three.core.min.js"):
            code, (body, headers) = self.http(path, server=quest, with_headers=True)
            self.assertEqual(code, 200, path)
            self.assertTrue(body)
            if path == "/":
                aliases = re.search(br'<script type="importmap">([^<]+)</script>', body).group(1)
                digest = base64.b64encode(hashlib.sha256(aliases).digest()).decode()
                self.assertIn(f"'sha256-{digest}'", headers["Content-Security-Policy"])
            self.assertIsNone(headers.get("Access-Control-Allow-Origin"))
            self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])

    def test_single_use_answer_replacement_and_expiry(self):
        quest = self.serve(make_server(0, vr_port=0)).quest
        offer = {"id": str(uuid4()), "sdp": "v=0\r\no=offer\r\n" + "a"*4096}
        answer = dict(offer, sdp="v=0\r\no=answer\r\n")
        desktop = "/api/vr/pair"
        with patch("communication.quest.pairing.monotonic", return_value=100) as clock:
            self.assertEqual(self.request(desktop, offer), {})
            self.assertEqual(self.request("/pair", {}, server=quest), offer)
            self.request("/pair", dict(answer, id=str(uuid4())), server=quest, expected=400)
            self.request("/pair", answer, server=quest)
            self.request("/pair", answer, server=quest, expected=400)
            self.assertEqual(self.request("/pair", {}, server=quest), {})
            self.assertEqual(self.request(desktop, {}), answer)
            self.request(desktop, dict(offer, id=str(uuid4())))
            self.assertEqual(self.request(desktop, {}), {})
            self.request("/pair", answer, server=quest, expected=400)
            clock.return_value = 130
            self.assertEqual(self.request("/pair", {}, server=quest), {})
