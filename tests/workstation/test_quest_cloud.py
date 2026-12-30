"""OpenCV projection and the compact Quest preview contract. No device required."""
import base64
from io import BytesIO
import json
import unittest
from unittest.mock import Mock, patch

import numpy as np

from tests.fixtures.as2_fixture import FakeAS2, LoopbackCase, webrtc_imports

with webrtc_imports():
    from app.dashboard.dashboard import make_server
    from mapping.capture import live_cloud
    from mapping.capture.quest_cloud import pixels, project_preview


class QuestCloudTransportTest(LoopbackCase):
    def test_real_loopback_projects_vr_only_and_rejects_query_parameters(self):
        from websockets.exceptions import InvalidStatus
        from websockets.sync.client import connect

        app = self.serve(make_server(0, vr_port=0))
        root = self.origin.replace("http:", "ws:")
        raw = base64.b64encode(np.array([2., 0., .5], dtype="<f4").tobytes()).decode()
        scan = dict(data=raw, pose=[0., 0., 0., 0.], stamp="10", calibrated=True, height=.5)
        line = b"XYZ " + json.dumps(scan).encode() + b"\n"

        with patch.object(app.session, "conn", FakeAS2(threaded=False)), \
                patch.object(live_cloud, "preview_target", return_value="fixture"), \
                patch.object(live_cloud, "open_reader") as reader:
            for path in ("/api/capture/cloud?view=quest", "/api/vr/cloud?view=quest"):
                with self.assertRaises(InvalidStatus) as denied:
                    connect(root + path, origin=self.origin, proxy=None)
                self.assertEqual(denied.exception.response.status_code, 403)
            reader.assert_not_called()
            for path, vr in (("/api/vr/cloud", True), ("/api/capture/cloud", False)):
                reader.return_value = Mock(stdin=BytesIO(), stdout=BytesIO(line))
                with connect(root + path, origin=self.origin, proxy=None) as ws:
                    ws.send("next")
                    response = json.loads(ws.recv(timeout=4))
                    reader.assert_called_with("fixture", quest=vr)
                    if vr:
                        self.assertEqual(len(base64.b64decode(response["projected"])), 8)
                        self.assertNotIn("data", response)
                    else:
                        self.assertEqual(response["data"], raw)
                        self.assertNotIn("projected", response)


class QuestCloudTest(unittest.TestCase):
    def test_fisheye_axes_occlusion_and_no_reverse_projection(self):
        center = np.array([.260949879, .058425665, .5 + .083565534 - .078862547])
        a = np.deg2rad(6)
        forward = np.array([np.cos(a), 0., -np.sin(a)])
        xyz = center + [forward, 3*forward, -forward, forward+[0, .5, 0], forward+[0, -.5, 0]]
        uv = pixels(xyz, .5)
        self.assertLessEqual(abs(int(uv[0]) % 320 - 160), 1)
        self.assertLessEqual(abs(int(uv[0]) // 320 - 90), 1)
        self.assertEqual(list(uv[1:3]), [65535, 65535])
        self.assertLess(uv[3] % 320, 160)
        self.assertGreater(uv[4] % 320, 160)
        self.assertTrue((pixels(xyz, None) == 65535).all())

    def test_wire_budget_pose_and_visibility(self):
        def read(points, pose):
            data = base64.b64encode(np.array(points, dtype='<f4').tobytes()).decode()
            p = project_preview(json.dumps(dict(pose=pose, data=data, stamp="10", calibrated=True, height=.5)))
            self.assertNotIn("data", p)
            return np.frombuffer(base64.b64decode(p["projected"]), '<i2').reshape(-1, 4)
        pose = [1., 2., 3., np.pi/2]
        sample = [[1., 4., 3.5], [1., 2., 3.3], [1., 0., 3.5]]
        result = read(sample, pose)
        self.assertEqual(result[:, :3].tolist(), [[2000, 0, 500], [-2000, 0, 500]])
        self.assertEqual(result[1, 3], -1)
        self.assertEqual(len(read(sample * 1000, pose)), 1500)
        self.assertEqual(len(read(sample, None)), 0)
