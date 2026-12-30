"""Offline enrollment and encrypted signaling against an isolated Quest endpoint."""
import asyncio
import base64
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from tests.fixtures.as2_fixture import LoopbackCase, webrtc_imports

with webrtc_imports():
    import httpx
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from communication.quest.pairing import Quest
    from communication.quest.wireless import Installer, ORIGIN, check_desktop, load_profile, signaling


class QuestLinkTest(LoopbackCase):
    def setUp(self):
        self.key = os.urandom(32)
        self.profile = dict(pc="192.0.2.10", quest="192.0.2.11", key=base64.b64encode(self.key).decode())

    def test_preflight_distinguishes_missing_invalid_and_changed_network(self):
        with TemporaryDirectory() as home:
            path = Path(home) / "link.json"
            with self.assertRaisesRegex(ValueError, "尚未配对"):
                load_profile(path)
            valid = dict(self.profile, pc="10.0.0.1", quest="10.0.0.2")
            for bad in (None, {}, self.profile, dict(valid, quest=valid["pc"]), dict(valid, key="invalid")):
                path.write_text(json.dumps(bad), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "配对资料无效"):
                    load_profile(path)
            path.write_text(json.dumps(valid), encoding="utf-8")
            with patch("communication.quest.wireless.socket.socket") as sock:
                self.assertEqual(load_profile(path), valid)
                sock.return_value.__enter__.return_value.bind.side_effect = OSError()
                with self.assertRaisesRegex(ValueError, "未找到配对地址"):
                    load_profile(path)

    def test_preflight_does_not_consume_or_display_offer(self):
        quest = self.serve(Quest(0))
        self.assertIn("选择", check_desktop(quest.server_port))
        offer = {"id": str(uuid4()), "sdp": "v=0 offer"}
        quest.exchange(True, offer)
        hint = check_desktop(quest.server_port)
        self.assertIn("等待 Quest", hint)
        self.assertNotIn(offer["sdp"], hint)
        self.assertEqual(quest.exchange(False, {}), offer)
        with patch("communication.quest.wireless.httpx.Client.post", side_effect=httpx.ConnectError("offline")):
            with self.assertRaisesRegex(ValueError, "start-as2.ps1 -VR"):
                check_desktop(quest.server_port)

    def test_only_installer_enrolls_with_one_session_ticket(self):
        setup = self.serve(Installer(self.profile, 0))
        self.request("/enroll", b"other", expected=403)
        self.request("/enroll", setup.ticket.encode(), Origin="http://example.org", expected=403)
        config = self.request("/enroll", setup.ticket.encode())
        self.assertEqual(config["key"], self.profile["key"])
        manifest = self.request("/offline.js")
        for path in (b"/three.core.min.js", b"/cloud.js", b"/chase.js", b"/surround.js", b"/rig.js",
                     b"/voxelLayer.js", b"/sceneVoxels.js", b"/potree.js", b"/Pass.js", b"/Potree-LICENSE.txt",
                     b"/as2/model.bin.gz", b"/as2/rig.json", b"/as2/LICENSE"):
            self.assertIn(path, manifest)
        self.assertFalse(setup.complete.is_set())
        self.request("/done", setup.ticket.encode())
        self.assertTrue(setup.complete.is_set())

    def test_only_authenticated_pairing_is_relayed(self):
        quest = self.serve(Quest(0))
        offer = {"id": str(uuid4()), "sdp": "v=0\\r\\n"}
        quest.exchange(True, offer)
        cipher = AESGCM(self.key)
        iv = os.urandom(12)
        data = iv + cipher.encrypt(iv, b"{}", b"AS2-Quest-1")

        async def run():
            app = signaling(self.profile, quest.server_port)
            transport = httpx.ASGITransport(app=app, client=(self.profile["quest"], 50000))
            async with httpx.AsyncClient(transport=transport, base_url="http://192.0.2.10:8792",
                                         headers={"Origin": ORIGIN}) as client:
                for path in ("/", "/enroll", "/setup", "/api/vr/pair", "/live/api/command/stop"):
                    self.assertEqual((await client.post(path, content=data)).status_code, 404)
                for headers in ({"Origin": "http://example.org"}, {"Host": "example.org"}):
                    self.assertEqual((await client.post("/pair", content=data, headers=headers)).status_code, 403)
                self.assertEqual((await client.post("/pair", content=b"{}")).status_code, 403)
                self.assertEqual((await client.post("/pair", content=data[:-1])).status_code, 403)
                response = await client.post("/pair", content=data)
                self.assertEqual(response.status_code, 200)
                body = response.content
                self.assertEqual(json.loads(cipher.decrypt(body[:12], body[12:], b"AS2-PC-1"+iv)), offer)
                self.assertEqual((await client.post("/pair", content=data)).status_code, 409)
                second = os.urandom(12)
                answer = dict(offer, sdp="v=0 answer")
                sealed = second + cipher.encrypt(second, json.dumps(answer).encode(), b"AS2-Quest-1")
                self.assertEqual((await client.post("/pair", content=sealed)).status_code, 200)
                self.assertEqual(quest.exchange(True, {}), answer)

        asyncio.run(run())
