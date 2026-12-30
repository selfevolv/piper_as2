"""Paired WebRTC tunnels. No robot or real SSH daemon."""
import json
import os
import tempfile
from pathlib import Path
from queue import Queue
from unittest.mock import patch

from tests.fixtures.as2_fixture import FakeAS2, LoopbackCase, webrtc_imports

with webrtc_imports():
    from scripts.communication.ssh_peer import PeerServer, route
    from communication.webrtc.topics import USLAM_REPORT, USLAM_COMMAND
    from onboard.deployment.common.ssh_service import SSHMultiplexer
    from scripts.communication.ssh_proxy import connect
    from scripts.data import storage_wire as wire


class SharedSSH(LoopbackCase):
    def test_binary_stream_recovers_lost_datagram_without_replaying_ssh_bytes(self):
        from concurrent.futures import ThreadPoolExecutor
        from io import BytesIO
        from queue import Empty
        import socket
        from threading import Event
        from types import SimpleNamespace
        from onboard.deployment.common import ssh_service
        from scripts.communication.ssh_proxy import SocketPeer, negotiate, pump
        from scripts.data import ssh_kcp

        try:
            ssh_kcp.library()
        except OSError:
            self.skipTest("Build the native library with scripts/setup/setup_kcp.py")
        cipher = wire.AESGCM(os.urandom(32))
        self.enterContext(patch.object(wire, "load_key", return_value=cipher))
        service = SSHMultiplexer(Path("."), cipher)
        self.addCleanup(service.reset)
        requests = Queue()
        server = PeerServer(0, [route])
        conn = server.conn = FakeAS2(threaded=False)
        conn.publish = lambda topic, text: requests.put(text)
        self.serve(server)
        client, daemon = socket.socketpair()
        self.enterContext(client)
        self.enterContext(daemon)
        daemon.settimeout(5)
        self.enterContext(patch.object(ssh_service, "socket", SimpleNamespace(create_connection=lambda *a, **k: client)))
        stop, lost = Event(), Event()

        def robot():
            while not stop.is_set():
                try:
                    text = requests.get(timeout=.01)
                except Empty:
                    text = None
                for reply in service.respond(text) if text else ():
                    conn.callbacks[USLAM_REPORT]({"data": reply})
                for reply in service.tick():
                    self.assertLessEqual(len(reply), wire.TEXT_LIMIT)
                    if not lost.is_set():
                        lost.set()
                        continue
                    conn.callbacks[USLAM_REPORT]({"data": {"data": reply}})

        pool = self.enterContext(ThreadPoolExecutor(2))
        worker = pool.submit(robot)
        self.addCleanup(worker.result)
        self.addCleanup(stop.set)
        ws = self.enterContext(connect(server.server_port))
        self.assertEqual(ws.recv(timeout=2), "ready")
        peer = SocketPeer(ws)
        token = negotiate(peer, cipher)
        uploaded, downloaded = os.urandom(50000), os.urandom(500000)
        source = self.enterContext(tempfile.TemporaryFile())
        source.write(uploaded)
        source.seek(0)
        output = BytesIO()
        transfer = pool.submit(pump, peer, output, token, source.fileno())
        received = bytearray()
        while chunk := daemon.recv(65536):
            received.extend(chunk)
        self.assertEqual(received, uploaded)
        daemon.sendall(downloaded)
        daemon.shutdown(socket.SHUT_WR)
        transfer.result(timeout=8)
        self.assertTrue(lost.is_set())
        self.assertEqual(output.getvalue(), downloaded)

    def test_lidar_preview_uses_the_paired_browser_session_on_lan_and_wire(self):
        import asyncio
        from communication.webrtc.browser_driver import BrowserConnection
        from communication.webrtc.ssh_relay import preview_target
        from runtime.config.as2_target import key_id
        from scripts.communication.ssh_proxy import shared_peer
        from app.dashboard.dashboard import make_server

        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(Path, "home", return_value=home))
        key = home/".config/as2/ssh.key"
        key.parent.mkdir(parents=True)
        key.write_bytes(os.urandom(32))
        self.enterContext(patch("runtime.config.as2_target.local_device", return_value=("192.168.1.5", "ab"*16)))
        self.serve(make_server(0))
        targets = []
        for mode, ip in (("STA-L", "192.168.1.5"), ("WIRED", "192.168.123.161")):
            peer = BrowserConnection(ip, mode=mode)
            peer.ssh_key_id = key_id("ab"*16)
            self.app.session.conn = peer
            target = asyncio.run(preview_target(peer, self.app.server_port))
            self.assertEqual(target.relay_port, self.app.server_port)
            with shared_peer(target):
                pass
            targets.append(target)
        with self.assertRaises(SystemExit), shared_peer(targets[0]):
            self.fail("previous preview attached to a new browser connection")

    def test_native_rgb_resumes_over_paired_wifi_and_uses_direct_wired_ssh(self):
        from io import BytesIO
        from unittest.mock import MagicMock
        import zlib
        import lz4.block
        from app.dashboard.dashboard import make_server
        from communication.webrtc.browser_driver import BrowserConnection
        from mapping.capture import rgb_stream as rgb
        from runtime.config.as2_target import key_id

        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(Path, "home", return_value=home))
        key = home/".config/as2/ssh.key"
        key.parent.mkdir(parents=True)
        key.write_bytes(os.urandom(32))
        self.enterContext(patch("runtime.config.as2_target.local_device", return_value=("192.168.1.5", "ab"*16)))
        self.enterContext(patch.object(rgb, "ROOT", home/"maps"))
        self.serve(make_server(0))
        job = "record-0123456789ab"
        peer = BrowserConnection("192.168.1.5", mode="STA-L")
        peer.ssh_key_id = key_id("ab"*16)
        self.app.session.conn = peer
        target = self.app.session.rgb_tunnel(peer)
        self.assertEqual(target.relay_port, self.app.server_port)
        self.assertIs(target, peer.ssh_target)
        raw = os.urandom(15*5000)
        block = lz4.block.compress(b"".join(raw[k::15] for k in range(15)), store_size=False)
        head = rgb.HEADER.pack(b"RGB1", 1, 100, 5000, 0, 0, 0, len(block), 0)[:36]
        packet = head + zlib.crc32(head+raw).to_bytes(4, "little") + block
        proc = MagicMock()
        proc.__enter__.return_value = proc
        launch = self.enterContext(patch("runtime.workers.worker_io.launch", return_value=proc))
        receiver = rgb.Receiver(peer, lambda: False, tunnel=self.app.session.rgb_tunnel)
        state = dict(level=[0, 0, 0, 1])
        proc.stdout = BytesIO(packet)
        with self.assertRaises(ConnectionError):
            receiver.receive(job, state, target.alias, [], target)
        args = launch.call_args.args[0]
        self.assertIn(f"--session default {target.relay_port} {target.identity}", " ".join(args))
        self.assertNotIn("ProxyCommand=none", args)
        self.assertEqual(rgb.read_frame(job, 1)[40:], raw)
        proc.stdout = BytesIO(b"DONE1 100 5000\n")
        receiver.receive(job, state, target.alias, [], target)
        self.assertTrue(launch.call_args.args[0][-1].endswith(f"{job} 2"))
        self.assertTrue(rgb.metadata(job)["rgbVerified"])
        rgb.connect("192.168.123.18", target.alias, job, 2)
        self.assertIn("ProxyCommand=none", launch.call_args.args[0])
        self.assertIn("HostName=192.168.123.18", launch.call_args.args[0])

    def test_remote_orin_reuses_paired_browser_and_rejects_stale_proxy(self):
        self.check_browser_tunnel("")

    def test_manual_lan_login_uses_paired_browser_without_saved_aes(self):
        self.enterContext(patch("runtime.config.as2_target.local_device", return_value=("", "")))
        self.check_browser_tunnel("192.168.1.5")

    def check_browser_tunnel(self, ip):
        from concurrent.futures import ThreadPoolExecutor
        from dataclasses import replace
        from threading import Event
        from communication.webrtc.browser_driver import BrowserConnection
        from websockets.sync.client import connect as websocket
        from app.dashboard.dashboard import make_server
        from data.library.storage_link import Wireless
        from scripts.communication.ssh_proxy import shared_peer
        from scripts.deployment import ssh

        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(Path, "home", return_value=home))
        key = home/".config/as2/devices/second/ssh.key"
        key.parent.mkdir(parents=True)
        key.write_bytes(os.urandom(32))
        cipher = wire.load_key(key)
        service = SSHMultiplexer(home, cipher)
        self.serve(make_server(0))
        if ip:
            from runtime.config.as2_target import key_id
            peer = BrowserConnection(ip)
            peer.ssh_key_id = key_id("ab"*16)
        else:
            peer = BrowserConnection("", mode="STA-T", serial="AS200001")
        self.app.session.conn = peer
        stop = Event()

        def simulate_robot():
            incoming = []
            while not stop.wait(.01):
                outgoing = peer.exchange(incoming)
                incoming = []
                for frame in outgoing:
                    if frame["type"] == "msg":
                        self.assertEqual(frame["topic"], USLAM_COMMAND)
                        incoming.extend(dict(type="msg", topic=USLAM_REPORT, data=reply)
                                        for reply in service.respond(frame["data"]))

        robot = self.enterContext(ThreadPoolExecutor(1)).submit(simulate_robot)
        self.addCleanup(robot.result)
        self.addCleanup(stop.set)

        def query(*, session, **options):
            target = session.target
            self.assertEqual((target.ip, target.key), (ip, ""))
            self.assertIn("--session second", str(ssh.tunnel_options(target)))
            with shared_peer(target) as proxy:
                link = Wireless(proxy, cipher, wire.SSH_COMMAND, wire.SSH_REPLY)
                proxy.receive = link.receive
                link.open()
                link.window("close")
            return {"reachable": True}

        with patch("scripts.deployment.orin.query", query), websocket(
                self.origin.replace("http:", "ws:") + "/api/orin", origin=self.origin, proxy=None) as ws:
            ws.send(json.dumps(dict(transport="wireless")))
            self.assertEqual(json.loads(ws.recv(5)), dict(reachable=True, target=ip or peer.serial_number, profile="second"))
        self.assertFalse(service.sessions)
        stale = replace(peer.ssh_target, binding="0"*64)
        with self.assertRaises(SystemExit), shared_peer(stale):
            self.fail("stale proxy attached to another session")
        with patch("scripts.communication.ssh_proxy.connect", side_effect=ConnectionRefusedError), \
                patch("subprocess.Popen") as launch, self.assertRaises(ConnectionError), shared_peer(stale):
            self.fail("remote connection fell back to LAN")
        launch.assert_not_called()

    def test_crossed_replies_and_independent_close(self):
        cipher = wire.AESGCM(os.urandom(32))
        self.enterContext(patch.object(wire, "load_key", return_value=cipher))
        service = SSHMultiplexer(Path("."), cipher)
        requests = Queue()
        server = PeerServer(0, [route])
        conn = server.conn = FakeAS2(threaded=False)
        conn.publish = lambda topic, data: requests.put((topic, data))
        self.serve(server)

        def client():
            ws = self.enterContext(connect(self.app.server_port))
            self.assertEqual(ws.recv(timeout=2), "ready")
            return ws

        def send(ws, **fields):
            ticket = os.urandom(16)
            ws.send(wire.seal(cipher, wire.SSH_COMMAND, ticket + json.dumps(fields).encode()))
            return ticket

        def exchange(count):
            commands = [requests.get(timeout=2) for _ in range(count)]
            for topic, text in reversed(commands):
                self.assertEqual(topic, USLAM_COMMAND)
                for reply in service.respond(text):
                    conn.callbacks[USLAM_REPORT]({"data": {"data": reply}})

        def result(ws, ticket):
            packet = wire.unseal(cipher, wire.SSH_REPLY, ws.recv(timeout=2))
            self.assertEqual(packet[:16], ticket)
            return packet[wire.HEADER.size:].decode()

        first, second = client(), client()
        a = send(first, op="open")
        b = send(second, op="open")
        exchange(2)
        left, right = result(first, a), result(second, b)
        self.assertNotEqual(left, right)
        # The browser can leave while both existing Orin sessions are live.
        conn.is_connected = False
        reconnect = self.enterContext(patch(
            "communication.webrtc.local_peer.connect_local",
            side_effect=lambda peer, ip: setattr(peer, "is_connected", True),
        ))
        ticket = send(first, op="close", session=left, seq=1)
        exchange(1)
        result(first, ticket)
        first.close()
        self.assertEqual(list(service.sessions), [right])
        ticket = send(second, op="close", session=right, seq=1)
        exchange(1)
        result(second, ticket)
        reconnect.assert_called_once_with(conn, conn.ip)
        self.assertFalse(service.sessions)
        self.assertTrue(conn.is_connected)
