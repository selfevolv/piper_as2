from contextlib import ExitStack
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
import runpy
import struct
from threading import Event, Thread
from time import monotonic
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np


pointcloud = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "script" / "as2-pointcloud.py")
)
cloud_xyz = pointcloud["cloud_xyz"]
CloudServer = pointcloud["CloudServer"]
Frame = pointcloud["Frame"]

from as2_camera import CAMERA_FRAME, Camera, CameraUnavailable
from server import CameraHandler, Handler


JPEG = b"\xff\xd8test JPEG\xff\xd9"


def sample():
    point = lambda x, y, z: struct.pack(">fffI", z, x, y, 0)
    return SimpleNamespace(
        fields=[
            SimpleNamespace(name=axis, offset=offset, datatype=7, count=1)
            for axis, offset in [("z", 0), ("x", 4), ("y", 8)]
        ],
        width=2, height=2, point_step=16, row_step=36, is_bigendian=True,
        data=(point(1, 2, 3) + point(4, 5, 6) + b"pad!"
              + point(7, 8, 9) + point(float("nan"), 10, 11) + b"pad!"),
    )


class CloudTests(unittest.TestCase):
    def test_preserves_xyz_across_padded_big_endian_rows(self):
        xyz = cloud_xyz(sample(), max_points=4)
        np.testing.assert_array_equal(xyz, [[1, 2, 3], [4, 5, 6], [7, 8, 9]])
        np.testing.assert_array_equal(cloud_xyz(sample(), max_points=2), [[1, 2, 3], [7, 8, 9]])

    def test_rejects_truncated_frames(self):
        message = sample()
        message.data = message.data[:-1]
        with self.assertRaises(ValueError):
            cloud_xyz(message, max_points=4)

    def test_busy_camera_reuses_only_a_recent_frame(self):
        client = Mock()
        client.GetImageSample.return_value = 0, JPEG
        factory = Mock(return_value=client)
        camera = Camera("test", client_factory=factory)
        capturing = Event()
        release = Event()

        def slow_frame():
            capturing.set()
            if not release.wait(3):
                raise TimeoutError
            return 0, JPEG

        factory.assert_not_called()
        with patch("as2_camera.monotonic", return_value=10) as clock:
            self.assertEqual(camera.frame(), JPEG)
            client.GetImageSample.side_effect = slow_frame
            thread = Thread(target=camera.frame)
            thread.start()
            try:
                self.assertTrue(capturing.wait(3))
                self.assertEqual(camera.frame(), JPEG)
                clock.return_value = 11
                with self.assertRaises(CameraUnavailable):
                    camera.frame()
                self.assertEqual(client.GetImageSample.call_count, 2)
            finally:
                release.set()
                thread.join()
        factory.assert_called_once_with("test")

    def test_dashboard_reuses_live_viewer_and_guards_control_forwarding(self):
        with ExitStack() as cleanup:
            upstream = cleanup.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
            camera_service = cleanup.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), CameraHandler))
            dashboard = cleanup.enter_context(CloudServer(0, "test"))
            upstream.allowed_hosts = {f"127.0.0.1:{upstream.server_port}"}
            camera_service.allowed_hosts = {f"127.0.0.1:{camera_service.server_port}"}
            camera_client = Mock()
            camera_client.GetImageSample.side_effect = [
                (0, list(JPEG)), (0, b"truncated"), (3102, None), (0, JPEG),
            ]
            camera_service.camera = Camera("test", client_factory=Mock(return_value=camera_client))
            upstream.control = Mock()
            upstream.control.status.return_value = (200, {"state": {"fsm_id": 1}})
            upstream.control.command.return_value = (409, {"error": "simulated rejection"})
            upstream.control.jog.return_value = (200, {"accepted": True})
            dashboard.control_port = upstream.server_port
            dashboard.camera_port = camera_service.server_port
            for server in (upstream, camera_service, dashboard):
                thread = Thread(target=server.serve_forever)
                thread.start()
                cleanup.callback(thread.join)
                cleanup.callback(server.shutdown)

            http = HTTPConnection("127.0.0.1", dashboard.server_port, timeout=3)
            cleanup.callback(http.close)
            camera_http = HTTPConnection("127.0.0.1", camera_service.server_port, timeout=3)
            cleanup.callback(camera_http.close)
            origin = f"http://127.0.0.1:{dashboard.server_port}"

            def request(method, path, body=None, headers=None, connection=http):
                connection.request(method, path, body=body, headers=headers or {})
                response = connection.getresponse()
                return response.status, response.read(), response.headers

            code, page, _ = request("GET", "/")
            self.assertEqual(code, 200)
            page = page.decode()
            tabs = ["机械狗测试", "机械狗点云测试", "机械狗相机测试"]
            positions = [page.index(label) for label in tabs]
            self.assertEqual(positions, sorted(positions))
            self.assertIn('href="/" aria-current="page"', page)
            self.assertIn('href="/camera"', page)
            self.assertNotIn("/assets/as2-camera.js", page)
            self.assertIn(b'id="device-controls"', request("GET", "/before/arm-test/python")[1])
            view = request("GET", "/pointcloud")[1]
            self.assertIn(b'href="/pointcloud" aria-current="page"', view)
            self.assertIn(b'src="/pointcloud/viewer"', view)
            self.assertNotIn(b"/assets/as2.js", view)
            self.assertIn(b'<canvas id="cloud"', request("GET", "/pointcloud/viewer")[1])
            self.assertEqual(request("GET", "/viewer.js")[0], 200)
            self.assertEqual(request("GET", "/cloud")[2]["X-Cloud-State"], "waiting")
            payload = struct.pack("<3f", 1, 2, 3)
            dashboard.latest = Frame(1, monotonic(), "test", payload)
            code, points, headers = request("GET", "/cloud")
            self.assertEqual((code, points, headers["X-Cloud-State"]), (200, payload, "live"))

            preview = request("GET", "/camera")[1]
            self.assertIn(b'href="/camera" aria-current="page"', preview)
            self.assertIn(b'id="camera-frame"', preview)
            self.assertIn(b'/assets/as2-camera.js', preview)
            self.assertNotIn(b'/assets/as2.js', preview)
            self.assertEqual(request("GET", "/assets/as2-camera.js")[0], 200)
            self.assertEqual(request("GET", "/api/status", connection=camera_http)[0], 404)
            self.assertEqual(request("POST", "/api/command/stand-up", connection=camera_http)[0], 501)
            self.assertEqual(request("POST", CAMERA_FRAME, headers={"Origin": origin})[0], 404)
            self.assertEqual(request("GET", CAMERA_FRAME, headers={"Host": "bad.test"})[0], 403)
            self.assertEqual(request("GET", CAMERA_FRAME, headers={"Host": "bad.test"}, connection=camera_http)[0], 403)
            camera_client.GetImageSample.assert_not_called()
            code, image, headers = request("GET", CAMERA_FRAME)
            self.assertEqual((code, image, headers["Content-Type"]), (200, JPEG, "image/jpeg"))
            self.assertEqual(headers["Cache-Control"], "no-store")
            self.assertEqual(headers["Cross-Origin-Resource-Policy"], "same-origin")
            for _ in range(2):
                code, error, headers = request("GET", CAMERA_FRAME)
                self.assertEqual(code, 503)
                self.assertIn(b'"error"', error)
                self.assertIn("application/json", headers["Content-Type"])
            self.assertEqual(request("GET", CAMERA_FRAME)[0], 200)
            self.assertEqual(request("GET", "/api/status")[0], 200)
            self.assertEqual(request("GET", "/api/status", headers={"Host": "bad.test"})[0], 403)
            command = "/api/command/stand-up"
            self.assertEqual(request("POST", command, headers={"Origin": "http://bad.test"})[0], 403)
            self.assertEqual(request("POST", command, b"x" * 257, {"Origin": origin})[0], 400)
            self.assertEqual(request("POST", "/api/unknown", headers={"Origin": origin})[0], 404)
            upstream.control.command.assert_not_called()
            code, result, _ = request("POST", command, headers={"Origin": origin})
            self.assertEqual((code, result), (409, b'{"error": "simulated rejection"}'))
            upstream.control.command.assert_called_once_with("stand-up")
            code, _, _ = request(
                "POST", "/api/jog/forward", b'{"phase":"tap","token":"test-move"}',
                {"Origin": origin, "Content-Type": "application/json"},
            )
            self.assertEqual(code, 200)
            upstream.control.jog.assert_called_once_with("forward", "tap", "test-move")


if __name__ == "__main__":
    unittest.main()
