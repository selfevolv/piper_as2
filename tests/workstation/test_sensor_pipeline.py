"""Exercise the actual dashboard and Python 3.10 worker without a DDS participant."""
import base64
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

from tests.fixtures.as2_fixture import FakeAS2, LoopbackCase, isolated_dashboard, running

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "workstation"))
from runtime.config.runtime_config import DDS_PYTHON

POINTS = struct.pack("<6f", 1, 2, 3, 4, 5, 6)


PCD = (b"VERSION .7\nFIELDS x y z\nSIZE 4 4 4\nTYPE F F F\nCOUNT 1 1 1\n"
       b"WIDTH 2048\nHEIGHT 1\nPOINTS 2048\nDATA binary\n" + POINTS * 1024)


class Orin(FakeAS2):
    phase = "idle"
    source = ""  # Browser did not expose the selected ICE address.

    def publish(self, topic, packet):
        command = packet.removeprefix("as2map/")
        emit = self.callbacks["rt/uslam/server_log"]
        if command.startswith("read/"):
            _, sha, offset = command.split("/")
            for i in range(int(offset), int(offset) + 6):
                chunk = PCD[i * 6144:(i + 1) * 6144]
                if chunk:
                    emit({"data": f"AS2PCD {sha} {i} " + base64.b64encode(chunk).decode()})
            return
        if command == "start/" + "0" * 16:
            self.phase = "recording"
        elif command == "stop/" + "0" * 16:
            self.phase = "ready"
        state = dict(phase=self.phase, liveMapping=True, captureOptions=True, nonce="0" * 16, size=len(PCD), block=6144,
                     points=2048, sha=hashlib.sha256(PCD).hexdigest())
        emit({"data": "AS2MAP " + json.dumps(state)})


def record_cloud():
    """Generate one real rosbag2 recording via the isolated recorder and ROS serializer."""
    import numpy as np
    from data.capture.record import Recorder
    from communication.dds.schema import ROS, CLOUD

    types = ROS.types
    stamp = types["builtin_interfaces/msg/Time"](1, 0)
    header = types["std_msgs/msg/Header"](stamp, "lidar")
    fields = [types["sensor_msgs/msg/PointField"](name, i * 4, 7, 1) for i, name in enumerate("xyz")]
    kind = "sensor_msgs/msg/PointCloud2"
    frame = types[kind](header, 1, 2, fields, False, 12, 24, np.frombuffer(POINTS, np.uint8), True)
    recorder = Recorder()
    recorder.start([CLOUD])
    try:
        recorder.push(CLOUD, ROS.serialize_cdr(frame, kind), 10**9)
    finally:
        recorder.stop()
    if recorder.status()["written"] != 1:
        raise RuntimeError(recorder.status())


@unittest.skipUnless(DDS_PYTHON.is_file() and (ROOT / ".cache/sdk2py").is_dir(), "Requires DDS runtime")
class SensorPipeline(LoopbackCase):
    def test_orin_sync_and_verified_download(self):
        from mapping.capture.as2_slam import SlamSession
        with TemporaryDirectory() as folder, patch.dict(os.environ, AS2_MAPS=folder):
            with running(isolated_dashboard()) as app:
                self.app = app
                peer = app.session.conn = Orin(threaded=False)
                app.session.control = Mock(motion_busy=lambda: False)
                app.session.slam = SlamSession(peer, lambda: False, Path(folder))
                for owner, deadline in ((object(), time.monotonic()+1), (peer, time.monotonic()-1)):
                    with self.assertRaises(ValueError):
                        app.session.map_action("start", owner=owner, deadline=deadline)
                self.assertEqual(peer.phase, "idle")
                import httpx
                origin = f"http://127.0.0.1:{app.sensor_port}"
                with httpx.Client(base_url=origin, headers={"Origin": origin}, trust_env=False) as client:
                    for _ in range(50):
                        state = client.post("/slam", json={"action": "status"}).raise_for_status().json()
                        if state["phase"] == "idle":
                            break
                        time.sleep(.1)
                    self.assertEqual(state["phase"], "idle", state)
                key = "pcd-" + hashlib.sha256(PCD).hexdigest()
                if os.getenv("AS2_TEST_BROWSER") == "1":
                    subprocess.run(["node", "tests/browser/browser-sensors.cjs", str(app.server_port), key],
                                   cwd=ROOT, check=True, timeout=45)
                else:
                    def wait_for(phase):
                        for _ in range(60):
                            if self.request("/sensors/slam", {"action": "status"})["phase"] == phase:
                                return
                            time.sleep(.1)
                        self.fail("Missing phase " + phase)

                    for phase, action in (("idle", "start"), ("recording", "stop")):
                        wait_for(phase)
                        self.request("/sensors/slam", {"action": action})
                    wait_for("synced")
                path = "/sensors/maps/export?id=" + key
                data, headers = self.request(path, with_headers=True)
                self.assertEqual(data, PCD)
                self.assertIn(key[4:16], headers["Content-Disposition"])
                (Path(folder) / (key + ".pcd")).write_bytes(b"corrupt")
                self.request(path, expected=404)

    def test_preview_recording_and_worker_loss(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        with patch.dict(os.environ, AS2_RECORDINGS=directory.name):
            subprocess.run([DDS_PYTHON, "-B", "-c", "from tests.workstation.test_sensor_pipeline import record_cloud; record_cloud()"],
                           cwd=ROOT, check=True, timeout=30)
            self.serve(isolated_dashboard("--robot", "127.0.0.1"))
        worker = self.app.worker.process
        self.assertTrue(self.request("/health/services")["services"]["dds"]["running"])
        topic = "rt/lf/lowstate"
        batch = {"owner": "preview", "frames": [[topic, 0, {"tick": 42}]]}
        self.request("/sensors/rtc", batch, expected=409)
        peer = self.app.session.conn = FakeAS2(threaded=False)
        peer.ip = peer.source = "127.0.0.1"
        self.request("/sensors/start", {"source": "rtc", "owner": batch["owner"]})
        self.request("/sensors/rtc", batch)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            rows = self.request("/sensors/state")["rows"]
            if any(row["topic"] == topic and row.get("sample", {}).get("tick") == 42 for row in rows):
                break
            time.sleep(.05)
        else:
            self.fail("No telemetry returned from browser preview")
        self.request("/sensors/stop", {"owner": batch["owner"]})
        bag, = (row for row in self.request("/sensors/resources")["items"] if row["type"] == "bag")
        query = "?dataset=" + bag["id"]
        self.assertEqual(self.request("/sensors/replay" + query)["name"], bag["id"])
        path = "/sensors/replay-cloud" + query + "&frame=1"
        payload, headers = self.request(path, with_headers=True)
        self.assertEqual(payload, POINTS)
        self.assertEqual(headers["X-Valid-Points"], "2")
        self.assertEqual(headers["X-Columns"], "3")
        self.request(path + "&seen=1", expected=304)
        if os.getenv("AS2_TEST_BROWSER") == "1":
            subprocess.run(["node", "tests/browser/browser-sensors.cjs", str(self.app.server_port)],
                           cwd=ROOT, check=True, timeout=45)
        worker.kill()
        worker.wait(timeout=5)
        self.request("/sensors/state", expected=503)
        self.assertTrue(self.request("/health/services")["degraded"])
        self.request("/health/ready")
        self.request("/api/status")
        with patch.dict(os.environ, AS2_RECORDINGS=directory.name):
            self.request("/health/services/dds/start", {}, timeout=35)
        self.assertEqual(self.request("/sensors/state")["status"], "offline")
        self.request("/health/services/dds/start", {}, expected=409)

    def test_resource_upload_and_export_through_dashboard(self):
        from io import BytesIO
        from uuid import uuid4
        from zipfile import ZipFile
        from data.library import resource_store

        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        self.enterContext(patch.object(resource_store, "HOME", home))
        with patch.dict(os.environ, AS2_RESOURCE_HOME=str(home)):
            self.serve(isolated_dashboard())
        upload = uuid4().hex
        url = f"/sensors/resources/upload?id={upload}&name="
        files = {"floor.yaml": b"resolution: 0.05\norigin: [0,0,0]\n",
                 "floor.pgm": b"P5\n640 480\n255\n" + b"\x00\xfe" * (320 * 480)}
        self.request(url + "floor.yaml", b"invalid", Origin=None, expected=403)
        self.request(url + "floor.yaml", b"invalid", Origin="http://example.invalid", expected=403)
        for name, raw in files.items():
            self.request(url + name, raw, timeout=10)

        def complete(**payload):
            job = self.request("/sensors/resources", payload)
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                jobs = self.request("/api/archive")["tasks"]
                state = next(j for j in jobs if j["id"] == job["id"])
                if state["phase"] not in ("等待", "处理中"):
                    self.assertEqual(state["phase"], "已完成", state)
                    return state
                time.sleep(.1)
            self.fail("Resource job timed out")

        complete(op="import", upload=upload, name="测试地图")
        items = self.request("/sensors/resources")["items"]
        key = next(item["id"] for item in items if item["name"] == "测试地图")
        result = complete(op="export", ids=[key])
        raw = self.request("/sensors" + result["download"])
        with ZipFile(BytesIO(raw)) as archive:
            for name, content in files.items():
                self.assertEqual(archive.read(name), content)
