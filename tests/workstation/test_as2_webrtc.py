"""Read-only WebRTC integration, with no network or robot required."""
import json
from ipaddress import IPv4Interface
from pathlib import Path
import tempfile
from unittest.mock import Mock, patch

from tests.fixtures.as2_fixture import LoopbackCase, webrtc_imports

with webrtc_imports():
    from app.diagnostics import webrtc_server as rtc
    from runtime.config import as2_config
    from communication.webrtc import browser_rtc
    from communication.webrtc import lan


class LocalConnectionTests(LoopbackCase):
    def test_binary_uslam_headers_preserve_original_points(self):
        import struct
        from communication.webrtc.browser_driver import BrowserChannel

        channel = BrowserChannel(lambda text: None)
        stamp = (123456789).to_bytes(8, "little")
        topic = "rt/uslam/frontend/cloud_world_ds"
        header = json.dumps(dict(type="msg", topic=topic, data={})).encode()
        body = bytes(range(256))
        for prefix in (struct.pack("<HH", len(header), 0), struct.pack("<III", 2, len(header), 0)):
            packet = browser_rtc.packet_data(stamp + prefix + header + body, channel)
            self.assertEqual(packet["time"], 123456789)
            self.assertEqual(packet["frames"][0]["topic"], topic)
            self.assertEqual(packet["frames"][0]["data"]["data"], body)
            with self.assertRaises(lan.InputError):
                browser_rtc.packet_data(stamp + prefix + header[:-1], channel)

    def test_readdress_preserves_paired_key_and_matching_cbf_only(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(as2_config, "ENV_FILE", Path(tmp)/".env"):
            env = as2_config.ENV_FILE
            key = "a"*32
            for cbf in ("192.168.1.20", "192.168.1.99"):
                env.write_text(f"UNITREE_ROBOT_IP=192.168.1.20\nUNITREE_AES_KEY={key}\nAS2_MANUAL_CBF_IP={cbf}", encoding="utf-8-sig")
                as2_config.update_address("192.168.1.20", "192.168.1.37", "192.168.1.8")
                self.assertEqual(as2_config.local_device(), ("192.168.1.37", key))
                self.assertEqual(as2_config.manual_cbf_ip(), "192.168.1.37" if cbf.endswith(".20") else cbf)
                self.assertEqual(as2_config.lan_source(), "192.168.1.8")
                with self.assertRaises(ValueError):
                    as2_config.update_address("192.168.1.20", "192.168.1.38", "")


    def test_wired_discovery_only_lists_local_quadrupeds_with_unitree_signaling(self):
        self.serve(rtc.LocalServer(0, rtc.connection_routes()))
        interface = IPv4Interface("10.2.0.9/24")
        candidates = ["10.2.0.9", "10.2.0.20", "10.2.0.21", "10.2.0.22", "10.2.1.5"]
        with (patch.object(rtc, "wired_interfaces", return_value=[interface]),
              patch.object(rtc.subprocess, "run", return_value=Mock(stdout=json.dumps(candidates))),
              patch.object(lan, "local_address", side_effect=lambda ip, _: "10.2.0.8" if ip == "10.2.0.22" else "10.2.0.9"),
              patch.object(rtc, "check_signaling", side_effect=[lan.InputError(), None]) as check):
            result = self.request("/api/wired-discovery", {})
            self.assertEqual(result["devices"], [dict(ip="10.2.0.21", source="10.2.0.9")])
            self.assertEqual([call.args[0] for call in check.call_args_list], ["10.2.0.20", "10.2.0.21"])

    def test_wired_uses_local_signaling_and_limits_configured_key_to_wired_target(self):
        sdp = "v=0\r\nm=application 9"
        request = dict(mode="WIRED", sdp=sdp)
        with (tempfile.TemporaryDirectory() as tmp,
              patch.object(as2_config, "ENV_FILE", Path(tmp) / ".env"),
              patch.object(lan, "local_address", return_value="10.2.0.9"),
              patch.object(lan, "wired_interfaces", return_value=[IPv4Interface("10.2.0.9/24")]),
              patch.object(browser_rtc, "send_sdp_to_local_peer", return_value=json.dumps({"sdp": sdp})) as send):
            as2_config.ENV_FILE.write_text("UNITREE_ROBOT_IP=192.168.1.50\nUNITREE_WIRED_IP=10.2.0.20\nUNITREE_AES_KEY="+"a"*32)
            self.assertEqual(browser_rtc.answer(request)["mode"], "WIRED")
            self.assertEqual(send.call_args.args[0], "10.2.0.20")
            self.assertEqual(json.loads(send.call_args.args[1])["id"], "STA_localNetwork")
            self.assertEqual(send.call_args.kwargs["aes_128_key"], "a"*32)
            with self.assertRaises(lan.InputError):
                browser_rtc.answer(dict(request, target="10.2.0.21"))
            with self.assertRaises(lan.InputError):
                browser_rtc.answer(dict(request, target="10.2.1.21", key="b"*32))
            send.assert_called_once()
            browser_rtc.answer(dict(request, target="10.2.0.21", key="b"*32))
            self.assertEqual(send.call_args.args[0], "10.2.0.21")
            self.assertEqual(send.call_args.kwargs["aes_128_key"], "b"*32)

    @patch.object(browser_rtc, "send_sdp_to_local_peer")
    def test_ap_handshake_selects_direct_offer(self, send):
        sdp = "v=0\r\nm=application 9"
        send.return_value = json.dumps({"sdp": sdp})
        browser_rtc.answer(dict(sdp=sdp, target="192.168.12.1", mode="AP",
                                source="192.168.12.2", key="a"*32))
        self.assertEqual(send.call_args.args[0], "192.168.12.1")
        self.assertEqual(json.loads(send.call_args.args[1])["id"], "abcd")
        send.side_effect = browser_rtc.AesKeyRejectedError("abcdef01"*4)
        with self.assertRaisesRegex(rtc.InputError, "AES") as error:
            browser_rtc.answer(dict(sdp=sdp, target="192.168.12.1", mode="AP",
                                    source="192.168.12.2", key="abcdef01"*4))
        self.assertNotIn("abcdef01", str(error.exception))

    def test_cloud_session_filters_devices_and_keeps_token_local(self):
        from websockets.sync.client import connect
        from communication.webrtc import remote
        app = rtc.LocalServer(0, rtc.connection_routes())
        app.session = rtc.Session()
        app.diagnostics = rtc.Session(app.session.lock)
        self.serve(app)
        url = self.origin.replace("http:", "ws:") + "/rtc"
        login = json.dumps(dict(mode="STA-T", region="cn", email="owner@example.org", password="fake"))
        sdp = "v=0\r\nm=application 9"
        turn = dict(realm="turn:example.org", user="turn-user", passwd="temporary")
        with (patch.object(remote, "UnitreeCloud") as factory,
              patch.object(remote, "rsa_load_public_key", return_value="pub"),
              patch.object(remote, "fetch_turn_server_info", return_value=turn) as fetch,
              patch.object(remote, "send_sdp_to_remote_peer", return_value=json.dumps({"sdp": sdp})) as send):
            cloud = factory.return_value
            cloud.region = "cn"
            cloud.access_token = "private-token"
            cloud.list_devices.return_value = [Mock(series="A2", sn="AS200001", alias="Test", online=False),
                                               Mock(series="G1", sn="G1000001")]
            for serial in ("G1000001", "AS200001"):
                with connect(url, origin=self.origin, proxy=None) as ws:
                    ws.send(login)
                    self.assertEqual(json.loads(ws.recv(2)), {"devices":[dict(sn="AS200001", name="Test", online=False)]})
                    ws.send(json.dumps({"serial":serial}))
                    result = json.loads(ws.recv(2))
                    if serial == "G1000001":
                        self.assertIn("error", result)
                        fetch.assert_not_called()
                        continue
                    self.assertEqual(result, {"iceServer":dict(urls=turn["realm"], username="turn-user", credential="temporary")})
                    ws.send(json.dumps({"sdp":sdp}))
                    answer = json.loads(ws.recv(2))
                    self.assertNotIn("private-token", str(answer))
                    self.assertEqual(answer["answer"]["sdp"], sdp)
                    self.assertEqual(json.loads(send.call_args.args[1])["turnserver"], turn)
                    ws.send('{"validated":true}')
                    connected = json.loads(ws.recv(2))
                    self.assertTrue(connected.pop("tab"))
                    self.assertTrue(connected.pop("group"))
                    self.assertEqual(connected, dict(connected=True, ip="", serial=serial, link_mode="STA-T"))
            factory.assert_called_with(region="cn", device_type="As2")

    def test_control_ice_prefers_the_target_per_media_and_keeps_unmatched_candidates(self):
        from communication.webrtc.lan import prefer_address
        def section(host, other):
            return ("m=application 5000 UDP/DTLS/SCTP webrtc-datachannel\r\n"
                    f"c=IN IP4 {other}\r\n"
                    f"a=candidate:1 1 udp 100 {other} 5000 typ host\r\n"
                    f"a=candidate:2 1 udp 99 {host} 5001 typ host\r\n"
                    "a=end-of-candidates\r\n")
        robot, local = "192.168.1.96", "192.168.1.89"
        local_sdp = section(local, "192.168.123.99")
        remote_sdp = section(robot, "169.254.36.226")
        other = section("10.0.0.1", "10.0.0.2")
        self.assertEqual(prefer_address(other, robot), other)
        self.assertTrue(prefer_address(remote_sdp + other, robot).endswith(other))
        incomplete = remote_sdp + "a=candidate:3 2 udp 89 10.0.0.1 5002 typ host\r\n"
        self.assertEqual(prefer_address(incomplete, robot), incomplete)
        malformed = remote_sdp.replace("5001 typ", "65536 typ")
        self.assertEqual(prefer_address(malformed, robot), malformed)
        self.assertEqual(prefer_address(remote_sdp, robot), remote_sdp.replace(
            "a=candidate:1 1 udp 100 169.254.36.226 5000 typ host\r\n", ""
        ).replace("169.254.36.226", robot).replace("5000", "5001"))
        with patch.object(browser_rtc, "send_sdp_to_local_peer", return_value=json.dumps({"sdp":"v=0\r\n"+remote_sdp})) as send:
            reply = browser_rtc.answer(dict(sdp="v=0\r\n"+local_sdp, target=robot, source=local, key="a"*32))
            self.assertEqual(json.loads(send.call_args.args[1])["id"], "STA_localNetwork")
            self.assertNotIn("169.254.", reply["answer"]["sdp"])
            self.assertNotIn("192.168.123.99", send.call_args.args[1])
            self.assertNotIn("a"*32, str(reply))

    def test_env_key_is_local_and_bound_to_the_configured_ip(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / ".env"
            with patch.object(as2_config, "ENV_FILE", env):
                self.assertEqual(as2_config.local_device(), ("", ""))
                ip = "192.168.1.70"
                for key in ("", "invalid", "a"*32, "b"*32):
                    env.write_text(f'UNITREE_ROBOT_IP={ip}\nUNITREE_AES_KEY="{key}"\n', encoding="utf-8-sig")
                    self.assertEqual(as2_config.key_for_ip(ip), key if len(key) == 32 else "")
                    self.assertEqual(as2_config.key_for_ip("192.168.1.71"), "")

    @patch.object(lan.socket, "socket")
    def test_selected_interface_and_exact_numeric_serial(self, factory):
        sock = factory.return_value.__enter__.return_value
        peer = ("192.168.1.74", 10131)
        sock.recvfrom.side_effect = [
            (b"malformed", peer),
            (b'{"sn":"999999","ip":"192.168.1.7"}', peer),
            (b'{"sn":"12345678912345678"}', peer),
        ]
        self.assertEqual(lan.robot_address("12345678912345678", "192.168.1.89"), peer[0])
        sock.setsockopt.assert_any_call(lan.socket.IPPROTO_IP, lan.socket.IP_MULTICAST_IF,
                                        lan.socket.inet_aton("192.168.1.89"))
        for call in sock.sendto.call_args_list:
            self.assertEqual(lan.json.loads(call.args[0])["sn"], "12345678912345678")

    @patch.object(lan.socket, "socket")
    def test_no_response_does_not_fall_back_to_virtual_adapter(self, factory):
        factory.return_value.__enter__.return_value.recvfrom.side_effect = TimeoutError()
        with patch.object(lan, "discover_ip_sn") as fallback, self.assertRaises(rtc.InputError):
            lan.robot_address("12345678912345678", "192.168.1.89")
        fallback.assert_not_called()

    def test_match_serial_number_only(self):
        with patch.object(lan, "discover_ip_sn", return_value={"ABC123": "192.168.1.70"}) as discover:
            self.assertEqual(lan.robot_address("ABC123"), "192.168.1.70")
            discover.assert_called_once_with(device_type="As2", sn="ABC123")
            with self.assertRaises(rtc.InputError):
                lan.robot_address("ABC124")

    def test_no_bad_destinations_or_passwords(self):
        for address in ["127.0.0.1", "203.0.113.1", "http://example.org", ""]:
            with self.assertRaises(rtc.InputError):
                lan.robot_address(address)
        with self.assertRaises(rtc.InputError):
            browser_rtc.answer(dict(sdp="v=0\r\nm=application 9", target="192.168.1.75", key="invalid"))

    @patch.object(rtc.httpx, "stream")
    def test_tcp_alone_does_not_prove_webrtc(self, stream):
        response = stream.return_value.__enter__.return_value
        response.status_code = 200
        response.iter_raw.return_value = iter([b"not a signaling response"])
        with self.assertRaises(rtc.InputError):
            rtc.check_signaling("192.168.1.70")
        response.iter_raw.assert_called_once_with(32768)
        stream.return_value.__exit__.assert_called_once()

    @patch.object(rtc, "check_signaling")
    def test_connection_endpoints_share_an_exclusive_session(self, handshake):
        app = rtc.LocalServer(0, rtc.connection_routes())
        app.session = rtc.Session()
        self.serve(app)
        for path in ("/check", "/disconnect", "/status", "/snapshot"):
            with self.subTest(path=path):
                self.request(path, {"target": 0}, expected=400)
                self.request(path, {}, expected=400, **{"Content-Type": "text/plain"})
                with app.session.lock:
                    self.request(path, {}, expected=409)
        handshake.assert_not_called()
        ip = "192.168.1.70"
        self.assertEqual(self.request("/check", {"target": ip}), {"ip": ip})
        handshake.assert_called_once_with(ip)
        self.request("/snapshot", {}, expected=400)
        self.assertEqual(self.request("/status", {}), {"connected": False})
        app.session.conn = conn = Mock(is_connected=True)
        app.session.camera = Mock(**{"frame.return_value": b"jpeg"})
        self.assertEqual(self.request("/snapshot", {}), b"jpeg")
        self.assertEqual(self.request("/disconnect", {}), {"connected": False})
        conn.close.assert_called_once()

    @patch.object(browser_rtc, "answer", return_value={"ip": "127.0.0.1", "answer": {}})
    def test_cancelled_handshake_cannot_attach_or_close_a_replacement(self, answer):
        from websockets.sync.client import connect

        app = rtc.LocalServer(0, rtc.connection_routes())
        app.session = rtc.Session()
        app.diagnostics = rtc.Session(app.session.lock)
        self.serve(app)
        url = self.origin.replace("http:", "ws:")
        with connect(url + "/rtc", origin=self.origin, proxy=None) as old:
            old.send("{}")
            self.assertIn("answer", json.loads(old.recv(2)))
            with connect(url + "/diagnostics/rtc", origin=self.origin, proxy=None) as other:
                self.assertIn("error", json.loads(other.recv(2)))
            self.assertFalse(self.request("/disconnect", {})["connected"])
            with connect(url + "/rtc", origin=self.origin, proxy=None) as current:
                current.send("{}")
                self.assertIn("answer", json.loads(current.recv(2)))
                current.send('{"validated":true}')
                self.assertTrue(json.loads(current.recv(2))["connected"])
                conn = app.session.conn
                old.send('{"validated":true}')
                self.assertIn("error", json.loads(old.recv(2)))
                self.assertIs(app.session.conn, conn)
                self.assertTrue(conn.is_connected)
        self.assertEqual(answer.call_count, 2)

    @patch.object(browser_rtc, "robot_address")
    def test_reject_malformed_offer_before_discovery(self, discover):
        offer = {"sdp": "v=0\r\nm=application 9", "target": "ABC123"}
        for bad in ({"source": True}, {"key": 123}, {"target": None}, {"sdp": []}):
            with self.subTest(bad=bad), self.assertRaises(rtc.InputError):
                browser_rtc.answer(offer | bad)
        discover.assert_not_called()

    @patch.object(rtc, "SportClient")
    @patch.object(rtc, "VideoClient")
    def test_status_and_snapshot(self, video, sport):
        session = rtc.Session()
        conn = Mock(ip="192.168.1.70", is_connected=True)
        session.attach(conn)
        sport.return_value.GetState.return_value = 0, {"fsm_id": "3", "fsm_name": "NORMAL_WALK"}
        self.assertEqual(session.status()["fsm"], 3)
        video.return_value.GetImageSample.assert_not_called()
        jpeg = bytes([255, 216, 255, 217])
        video.return_value.GetImageSample.return_value = (0, jpeg)
        self.assertEqual(session.camera.frame(), jpeg)
        session.close()
        conn.close.assert_called_once()
        self.assertEqual(session.status(), {"connected": False})
