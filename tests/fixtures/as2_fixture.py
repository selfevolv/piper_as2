"""Loopback clients and simulated AS2 protocol responses. No device access."""
import asyncio
from contextlib import closing, contextmanager
from http.client import HTTPConnection
import itertools
import json
from pathlib import Path
import socket
import sys
import time
from threading import Event, Thread
import unittest
from unittest.mock import Mock


def isolated_dashboard(*args):
    """Exercise the production worker on a private test port."""
    from app.dashboard.dashboard import make_server

    with socket.create_server(("127.0.0.1", 0)) as probe:
        port = probe.getsockname()[1]
    return make_server(0, sensor_port=port, sensor_args=args)


@contextmanager
def running(app):
    with app:
        thread = Thread(target=app.runner.run, kwargs={"sockets": [app.socket]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 45
            while not app.runner.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("Loopback service failed to start")
                time.sleep(.01)
            yield app
        finally:
            app.runner.should_exit = True
            thread.join(15)
            if thread.is_alive() or not app.runner.started:
                raise RuntimeError("Loopback service failed to start or stop")


class LoopbackCase(unittest.TestCase):
    def serve(self, app):
        self.app = app
        self.origin = f"http://127.0.0.1:{app.server_port}"
        ctx = running(app)
        self.addCleanup(ctx.__exit__, None, None, None)
        return ctx.__enter__()

    def http(self, path, data=None, *, server=None, timeout=3, with_headers=False, **extra):
        port = (server or self.app).server_port
        headers = {"Origin": f"http://127.0.0.1:{port}", **extra}
        if headers["Origin"] is None:
            del headers["Origin"]
        body = data
        if data is not None and not isinstance(data, bytes):
            headers.setdefault("Content-Type", "application/json")
            body = json.dumps(data)
        conn = HTTPConnection("127.0.0.1", port, timeout=timeout)
        try:
            conn.request("GET" if body is None else "POST", path, body, headers)
            response = conn.getresponse()
            result = response.read()
        finally:
            conn.close()
        if response.getheader("Content-Type", "").startswith("application/json"):
            result = json.loads(result)
        if with_headers:
            result = result, response.headers
        return response.status, result

    def request(self, path, data=None, *, expected=200, **headers):
        code, body = self.http(path, data, **headers)
        self.assertEqual(code, expected, (path, body))
        return body

    def assert_control_boundary(self):
        """The point-cloud proxy and direct controller must reject the same invalid commands."""
        command = "/api/command/stand-up"
        self.request("/api/status")
        self.request("/api/status", Host="evil.test", expected=403)
        self.request(command, expected=404)
        self.request(command, {}, Origin="http://evil.test", expected=403)
        self.request(command, b"x" * 257, expected=400)
        for path in ("/api/unknown", "/api/command/front-flip", command + "?x=1", "/api/command/stand%2Dup"):
            with self.subTest(path=path):
                self.request(path, {}, expected=404)


# SDK2 b7fec602, include both WebRTC spellings of the aliases.
SPORT = {
    "Damp": (1001, ()), "BalanceStand": (1002, ()), "StopMove": (1003, ()),
    "StandUp": (1004, ()), "StandDown": (1005, ()), "RecoveryStand": (1006, ()),
    "Euler": (1007, (0, 0, 0)), "Move": (1008, (0, 0, 0)),
    "BodyPosition": (1009, (0.01, -0.02, 0.03, -0.04)), "SwitchGait": (1011, (0,)),
    "BodyHeight": (1013, (0.3,)), "SpeedLevel": (1015, (0,)),
    "LeftSideGait": (1016, (False,)), "RightSideGait": (1017, (False,)),
    "HandStand": (1018, (False,)), "BipedStand": (1019, (False,)),
    "FrontFlip": (1020, ()), "BackFlip": (1021, ()), "Greeting": (1022, ()),
    "Heart": (1023, ()), "Content": (1024, ()), "Dance1": (1025, ()),
    "Dance2": (1026, ()), "Handshake": (1027, ()), "HandShake": (1027, ()),
    "Stretch": (1028, ()), "Sit": (1029, (False,)), "FrontJump": (1030, ()),
    "PushUp": (1031, ()), "UpJump": (1032, ()), "GetState": (1034, ()),
    "SetAutoRecovery": (1040, (True,)), "SetAutoRecover": (1040, (True,)),
    "SwitchJoystick": (1041, (True,)),
}
AUDIO = {
    "TtsMaker": (1001, ("test", 1)), "PlayStop": (1004, ("app",)),
    "GetVolume": (1005, ()), "SetVolume": (1006, (15,)),
    "LedControl": (1010, (1, 2, 3)),
}


class FakeAS2:
    request_timeout = 2
    code = 0
    ip = "192.168.1.96"
    source = "192.168.1.89"
    remote = ip
    is_connected = True

    def __init__(self, *, threaded=True):
        from unitree_webrtc_sdk.core.runtime import background_loop
        self.loop = background_loop() if threaded else None
        self.next_request_id = itertools.count(1).__next__
        self.datachannel = Mock()
        self.callbacks = {}
        self.sent = []
        self.calls = []
        self.published = Event()

    def subscribe(self, topic, callback):
        if topic in self.callbacks:
            raise AssertionError(f"duplicate subscription to {topic}")
        self.callbacks[topic] = callback
        return lambda: self.callbacks.pop(topic)

    def close(self):
        self.is_connected = False

    def publish_request_noreply(self, topic, packet):
        from unitree_webrtc_sdk.core.runtime import current_loop
        self.on_loop = current_loop() is self.loop
        self.sent.append((topic, packet))
        self.published.set()

    async def request(self, topic, packet, timeout):
        identity = packet["header"]["identity"]
        self.calls.append((identity, timeout))
        self.sent.append((topic, packet))
        if self.code is None:
            raise asyncio.TimeoutError
        return {"data": {"header": {"identity": identity, "status": {"code": self.code}}, "data": "{}"}}

    def sport_client(self):
        from communication.webrtc.sdk import SportClient
        client = SportClient(self)
        client.Init()
        return client

    def parameters(self, case, api, service="sport"):
        topic, packet = self.sent.pop()
        case.assertEqual(topic, f"rt/api/{service}/request")
        case.assertEqual(packet["header"]["identity"]["api_id"], api)
        return json.loads(packet["parameter"])


@contextmanager
def webrtc_imports():
    web = str(Path(__file__).resolve().parents[2] / "workstation")
    if web not in sys.path:
        sys.path.insert(0, web)
    try:
        yield
    except ModuleNotFoundError as exc:
        if exc.name not in {"unitree_webrtc_sdk", "unitree_webrtc_connect"}:
            raise
        raise unittest.SkipTest("Optional WebRTC packages not installed") from exc


def require_dds():
    from importlib.metadata import PackageNotFoundError, version

    root = Path(__file__).resolve().parents[2]
    try:
        if version("cyclonedds") == "0.10.2" and (root / ".cache/sdk2py").exists():
            web = str(root / "workstation")
            if web not in sys.path:
                sys.path.insert(0, web)
            return root
    except PackageNotFoundError:
        pass
    raise unittest.SkipTest("Use the dedicated DDS 3.10 environment")


@contextmanager
def bag_db(path, topics, rows=()):
    """Create a minimal rosbag2 SQLite fixture in insertion order, visible to live readers."""
    import sqlite3

    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.execute("CREATE TABLE topics(id INTEGER PRIMARY KEY, name, type, serialization_format)")
        db.execute("CREATE TABLE messages(id INTEGER PRIMARY KEY, topic_id, timestamp, data)")
        db.executemany("INSERT INTO topics VALUES (?, ?, ?, 'cdr')", topics)
        db.executemany("INSERT INTO messages(topic_id, timestamp, data) VALUES (?, ?, ?)", rows)
        yield db
