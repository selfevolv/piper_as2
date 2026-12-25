import json
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from tests.fixtures.as2_fixture import LoopbackCase, require_dds, bag_db

ROOT = require_dds()
import numpy as np
from rosbags.rosbag2 import Reader, Writer
from data.capture.collector import BRIDGE_TOPICS, NORMAL, CdrSource, Capture
from communication.dds.transport import locators
from data.capture.console import Center, topic_rows
from data.quality.quality import Metric, validity
from data.capture.record import capacity, RESERVE
from data.replay.replay import DATA, recording, preview_cloud
from communication.dds.schema import CLOUD, LASER_IMU, ROBOT, ROS, ros_name
from communication.ros.standard import standard_messages
from communication.dds.transport import config
from data.capture.adapters import RECORDABLE, BrowserPreview, VIDEO_KEY


class SensorHTTP(LoopbackCase):
    def setUp(self):
        from runpy import run_path
        self.service = run_path(str(ROOT / "scripts/launch/as2-sensors.py"))
        self.serve(self.service["make_server"](0, {"rtc": {"robot": "127.0.0.1"}}))

    def test_retired_mapping_requests_cannot_start_a_job(self):
        with patch.object(self.app.maps, "action") as action:
            for mode in ("offline", "onboard"):
                self.request("/maps/action", dict(op="start", mode=mode), expected=400)
            action.assert_not_called()

    def test_legacy_static_layer_is_readable(self):
        with patch.object(self.app.maps, "static_cloud", return_value=b"xyz") as cloud:
            self.assertEqual(self.request("/maps/static?id=office"), b"xyz")
            cloud.assert_called_once_with("office")

    def test_browser_ownership_and_strict_subscription(self):
        self.assertEqual(self.request("/slam", {"action": "status"})["phase"], "offline")
        self.request("/start", {"source": "rtc", "owner": "tab"})
        self.request("/rtc", {"owner": "tab", "frames": [["rt/lf/lowstate", 12, {"tick": 1}]]})
        for age in (True, -1, 2001, float("nan")):
            with self.subTest(age=age):
                self.request("/rtc", {"owner": "tab", "frames": [[VIDEO_KEY, age, {"bytes": 1}]]}, expected=400)
        self.request("/stop", {"owner": "other"}, expected=400)
        self.request("/stop", {"owner": None}, expected=400)
        self.assertEqual(self.request("/state")["source"], "rtc")
        for invalid in [1, "true", None]:
            result = self.request("/select", {"topic": VIDEO_KEY, "enabled": invalid}, expected=400)
            self.assertEqual(result, {"error": "订阅参数无效"})
        self.assertEqual(self.request("/stop", {"owner": "tab"})["status"], "offline")

    def test_downloads_and_unmodified_cloud(self):
        from hashlib import sha256
        from io import BytesIO
        import time
        from zipfile import ZipFile
        with TemporaryDirectory() as directory:
            folder = self.app.maps.folder = Path(directory)
            raw = bytes(range(256)) * 4096
            key = "pcd-" + sha256(raw).hexdigest()
            native = folder / (key + ".pcd")
            native.write_bytes(raw)
            self.assertEqual(self.request("/maps/cloud?id=" + key), raw)
            content, headers = self.request("/maps/export?id=" + key, with_headers=True)
            self.assertEqual(content, raw)
            self.assertIn(key[4:16] + ".pcd", headers["Content-Disposition"])
            native.write_bytes(raw[:-1])
            self.request("/maps/export?id=" + key, expected=404)
            saved = folder / ("a" * 32)
            saved.mkdir()
            (saved / "map.ply").write_bytes(raw)
            with ZipFile(BytesIO(self.request("/maps/export?id=" + saved.name))) as archive:
                self.assertEqual(archive.read("map.ply"), raw)
        values = np.arange(400, dtype="<f4").reshape(-1, 4)
        self.app.center.cloud = (CLOUD, 8, time.perf_counter(), values)
        content, headers = self.request("/cloud", with_headers=True)
        self.assertEqual(content, values.tobytes())
        self.assertEqual(headers["X-Sequence"], "8")
        self.assertEqual(headers["X-Valid-Points"], "100")
        self.request("/cloud?seen=8", expected=304)


class SensorTests(unittest.TestCase):
    def test_wifi_discovery_translates_only_metadata_on_local_announcements(self):
        import socket
        import struct
        from communication.dds.wireless import WirelessDiscovery, unicast_fields

        local, internal, robot = "192.168.1.89", "192.168.123.161", "192.168.1.96"
        def announcement(ip, port):
            params = b"".join(struct.pack("<HHII12x4s", pid, 24, 1, port, socket.inet_aton(ip))
                              for pid in (0x31, 0x32))
            return (b"RTPS" + bytes(16) + bytes.fromhex("150500000000100000000000000100c2")
                    + bytes(8) + bytes.fromhex("00030000") + params + bytes.fromhex("01000000"))

        with patch("communication.dds.wireless.socket.socket") as factory:
            sock = factory.return_value
            sock.getsockname.return_value = (local, 50000)
            discovery = WirelessDiscovery(local, robot, [internal + ":51001"])
            data = announcement(local, 50001)
            sock.recvfrom.side_effect = [
                (data, (local, 50002)),
                (announcement(internal, 51001), (internal, 51002)),
                (announcement(internal, 51003), (internal, 51004)),
                (data, ("192.168.1.55", 51002)), BlockingIOError()]
            discovery.step()
            outbound, inbound = sock.sendto.call_args_list
            self.assertEqual(outbound.args[1], (robot, 51001))
            self.assertEqual([p for _, _, p, _ in unicast_fields(outbound.args[0])], [50001, 50000])
            self.assertEqual(inbound.args, (announcement(robot, 51001), (local, 50001)))
            self.assertFalse(list(unicast_fields(data[:53])))

    def test_wifi_discovery_feeds_capture_and_closes_with_session(self):
        opts = dict(ip='192.168.1.89', mode='peer')
        robot = '192.168.1.96'
        center = Center(dict(wifi=opts, rtc=dict(robot=robot)))
        with patch('data.capture.console.WirelessDiscovery') as discover, patch('data.capture.console.Capture') as capture, \
                patch('data.capture.console.interface_for', return_value='Wi-Fi'), \
                patch('data.capture.console.load_peers', return_value=['192.168.123.161:51001']):
            discover.return_value.peer = '192.168.1.89:50000'
            capture.return_value.update.side_effect = lambda _: center.end.set()
            capture.return_value.topics.return_value = []
            center._run('wifi', opts)
            capture.assert_called_once_with(opts['ip'], 'peer', [discover.return_value.peer], set(), 0,
                                            wireless_robot=robot)
            discover.return_value.step.assert_called_once()
            discover.return_value.sock.close.assert_called_once()
            self.assertFalse(center.snapshot()['error'])

    def test_wifi_reader_recovers_from_jitter_but_backs_off_during_backlog(self):
        with patch("data.capture.collector.DDS") as factory, patch("data.capture.collector.time.perf_counter") as now:
            dds = factory.return_value
            dds.active = {}
            dds.readers = {CLOUD: object()}
            now.return_value = 10
            capture = Capture("192.168.1.89", "peer", [], {CLOUD, LASER_IMU}, wireless_robot="192.168.1.96")
            capture.metrics[CLOUD].last = 9.9
            imu = capture.metrics[LASER_IMU]
            imu.last, imu.lag = 10, .25
            capture.step()
            dds.select.assert_called_with({LASER_IMU})
            dds.readers = {}
            now.return_value = 10.6
            capture.step()
            self.assertGreater(capture.resume_at, 10.6)
            now.return_value = 11.1
            imu.last, imu.lag = 11.1, .9
            capture.step()
            self.assertGreater(capture.resume_at, 11.1)
            now.return_value = 11.4
            imu.last, imu.lag = 11.4, .25
            capture.step()
            dds.select.assert_called_with({LASER_IMU, CLOUD})

    def test_foxy_dds_types_match_original_wire_identifiers(self):
        from communication.dds import schema
        expected = {
            schema.Imu_: "29bff905feca0421fc4f4e2464d8",
            schema.JointState_: "23d58e12509dc1052cb7a79e165d",
            schema.LaserScan_: "0cc79155f5a55e9285932e80e7f0",
            schema.Transform_: "9c59989248b53543245e23a88b64",
            schema.TransformStamped_: "10fe79ccc5ad30dbc3640a831098",
            schema.TFMessage_: "2c0875ed509a9593d8afef28ccb2",
        }
        for cls, original in expected.items():
            with self.subTest(topic_type=cls.__name__):
                self.assertEqual(cls.__idl__.get_type_id().value.hex(), original)

    def test_preview_rate_limit_does_not_drop_recorded_frames(self):
        source = CdrSource()
        recorded = []
        source.on_cdr = lambda *frame: recorded.append(frame)
        topic = "rt/lowstate"
        with patch("data.capture.collector.decode", return_value={"tick": 1}) as decode:
            for index, now in enumerate((1, 1.005, 1.025)):
                source.consume(topic, bytes([index]), now, index)
        self.assertEqual(recorded, [(topic, bytes([i]), i) for i in range(3)])
        self.assertEqual(decode.call_count, 2)
        self.assertEqual(source.metrics[topic].n, 3)
        self.assertEqual(source.metrics[topic].bad, 0)

    def test_topic_metadata_preserves_transport_specific_visibility(self):
        from communication.dds.schema import name

        dds = Capture.__new__(Capture)
        dds.observed = {CLOUD: [dict(type=name(ROBOT[CLOUD]), process="lidar", qos="best", locators=["local"])]}
        dds.dds = SimpleNamespace(active={}, errors={CLOUD: "offline"})
        rows, _ = topic_rows(dds, set(), 1)
        self.assertFalse(rows[0]["visible"])
        self.assertTrue(rows[0]["recordable"])
        self.assertEqual(rows[0]["error"], "offline")

        rtc = BrowserPreview("camera")
        rows, _ = topic_rows(rtc, set(), 1)
        self.assertTrue(all(not r["recordable"] and r["visible"] is None for r in rows))
        self.assertEqual(next(r["type"] for r in rows if r["topic"] == VIDEO_KEY), "WebRTC Video")

    def test_browser_preview_is_session_bound_and_read_only(self):
        import time

        rtc = BrowserPreview("robot", owner="tab")
        topic = "rt/lf/lowstate"
        for owner, frames in [("old", []), ("tab", [["rt/api/sport/request", 0, {}]])]:
            with self.subTest(owner=owner), self.assertRaises(ValueError):
                rtc.receive(owner, frames)
        rtc.receive("tab", [[topic, 25, {"tick": 1}], [topic, 0, {"tick": 2}],
                            [VIDEO_KEY, 0, {"width": 640, "height": 360, "bytes": 123}]])
        rtc.update({topic, VIDEO_KEY})
        rows, _ = topic_rows(rtc, {topic, VIDEO_KEY}, time.perf_counter())
        active = {r["topic"]: r for r in rows if r["fresh"]}
        self.assertEqual(active[topic]["mean_hz"], 40)
        self.assertEqual(active[VIDEO_KEY]["last_size"], 123)
        self.assertFalse(any(r["recordable"] for r in rows))
        rtc.deadline = time.perf_counter() - 1
        with self.assertRaises(RuntimeError):
            rtc.update({topic})

    def test_reference_map_checks_digest_and_xyz_layout(self):
        import hashlib
        from mapping.registration.local_map import encode_map, read_reference_map

        with TemporaryDirectory() as directory:
            folder = Path(directory)
            path = folder / "map.ply"
            points = [[1, -2, 3.5]]
            raw = encode_map(points)
            path.write_bytes(raw)
            meta = dict(map_points=1, map_sha256=hashlib.sha256(raw).hexdigest())
            self.assertEqual(read_reference_map(folder, meta).tolist(), points)
            for invalid in (raw[:-1], raw.replace(b"float x", b"float z")):
                path.write_bytes(invalid)
                with self.assertRaisesRegex(ValueError, "checksum"):
                    read_reference_map(folder, meta)
                with self.assertRaisesRegex(ValueError, "XYZ"):
                    read_reference_map(folder, dict(meta, map_sha256=hashlib.sha256(invalid).hexdigest()))

    def test_lidar_requires_continuous_cloud_and_imu_but_not_battery(self):
        from data.capture.console import stream_health
        cloud = dict(topic=CLOUD, frames=2, valid_run=2, fresh=True, sample={"valid_points": 500})
        imu = dict(topic=LASER_IMU, frames=2, valid_run=2, fresh=True)
        wanted = {CLOUD, LASER_IMU, "rt/lf/bmsstate"}
        self.assertTrue(stream_health([imu], wanted)["雷达点云"])
        self.assertFalse(any(stream_health([cloud, imu], wanted).values()))
        for update in (dict(fresh=False), dict(valid_run=1), dict(sample={"valid_points": 0})):
            with self.subTest(**update):
                self.assertTrue(stream_health([dict(cloud, **update), imu], wanted)["雷达点云"])
        self.assertEqual(stream_health([imu], {LASER_IMU}), {"雷达 IMU": ""})

    def test_valid_run_resets_after_gap_or_invalid_cloud(self):
        metric = Metric()
        for now, points, run in [(1, 8, 1), (1.1, 9, 2), (5, 6, 1), (5.1, 0, 0)]:
            metric.add(128, now)
            metric.sample(CLOUD, dict(valid_points=points))
            self.assertEqual(metric.report(now)["valid_run"], run)

    def test_trim_rejects_interior_holes(self):
        from mapping.registration.lio import aligned_window
        frames = [dict(index=i, imu_covered=i != 2) for i in (1, 2, 3)]
        with self.assertRaisesRegex(ValueError, "coverage"):
            aligned_window({"cloud": {"frames": frames}})
        frames[1]["imu_covered"] = True
        with self.assertRaisesRegex(ValueError, "device_gap"):
            aligned_window({"cloud": {"frames": frames}, "issues": [{"reasons": ["device_gap"]}]})

    def test_jt128_optical_projection(self):
        from perception.lidar.jt128 import correct_cloud, read_angles
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "angles.csv"
            header = "Channel,Elevation,Azimuth\n"
            rows = "".join(f"{i+1},0,{i}\n" for i in range(128))
            path.write_text(header + rows + "a"*64 + ",,\n")
            angles, _ = read_angles(path)
            path.write_text(header + rows.replace("128,0,127", "127,0,127"))
            with self.assertRaises(ValueError):
                read_angles(path)

        # Forward projection at independent motor angles, including wraparound.
        motor = np.linspace(-np.pi, np.pi, 128)
        c, s = np.cos(motor), np.sin(motor)
        a = np.deg2rad(np.arange(128))
        xp, yp = 2*np.sin(a), 2*np.cos(a)
        raw = np.zeros(131, dtype=[("x","<f4"), ("y","<f4"), ("z","<f4"), ("ring","<u2")])
        raw["ring"][:128] = np.arange(128)
        raw["x"][:128], raw["y"][:128] = xp*c + yp*s, yp*c - xp*s
        raw["x"][128:] = [0., .09, np.nan]
        fields = [SimpleNamespace(name=k, count=1, offset=i*4, datatype=4 if i == 3 else 7)
                  for i, k in enumerate(raw.dtype.names)]
        msg = SimpleNamespace(fields=fields, height=1, width=len(raw), point_step=14,
                              row_step=raw.nbytes, is_bigendian=False, data=raw.view(np.uint8))
        self.assertEqual(correct_cloud(msg, angles), 128)
        out = msg.data.view(raw.dtype)
        xp -= .00760
        yp += .01367
        np.testing.assert_allclose(out["x"][:128], xp*c + yp*s, atol=3e-7)
        np.testing.assert_allclose(out["y"][:128], yp*c - xp*s, atol=3e-7)
        np.testing.assert_allclose(out["z"][:128], .01274)
        self.assertEqual(out[128:].tobytes(), raw[128:].tobytes())
        np.testing.assert_array_equal(out["ring"], raw["ring"])

    def test_lio_cdr_export_and_incomplete_rejection(self):
        import struct
        from mapping.registration.lio import PAIR, CLOUD_TOPIC, IMU_TOPIC, prepare, scan_layout
        T = ROS.types
        xyz = T["geometry_msgs/msg/Vector3"](0., 0., 0.)
        quat = T["geometry_msgs/msg/Quaternion"](0., 0., 0., 1.)
        field = T["sensor_msgs/msg/PointField"]
        fields = [field(n, i*4, 7, 1) for i, n in enumerate(("x", "y", "z", "intensity"))]
        fields += [field("ring", 16, 4, 1), field("timestamp", 18, 8, 1)]
        with TemporaryDirectory() as tmp:
            for missing in (True, False):
                src = Path(tmp) / ("src" + str(missing))
                dst = Path(tmp) / "dst"
                inputs = []
                with Writer(src, version=8) as bag:
                    channels = {k: bag.add_connection(k, v[1], typestore=ROS) for k, v in PAIR.items()}
                    for ms in range(0, 61, 10):
                        h = T["std_msgs/msg/Header"](T["builtin_interfaces/msg/Time"](1, ms*10**6), "lidar")
                        imu = T[PAIR[IMU_TOPIC][1]](h, quat, np.zeros(9), xyz, np.zeros(9), xyz, np.zeros(9))
                        items = [] if missing and ms == 0 else [(IMU_TOPIC, imu)]
                        if ms in (0, 20, 40):
                            raw = b"".join(struct.pack("<ffffHd", 1, 2, 3, 1, 127, 1+t*.001)
                                           for t in (ms, ms+15))
                            cloud = T[PAIR[CLOUD_TOPIC][1]](h, 1, 2, fields, False, 26, 52,
                                                            np.frombuffer(raw, dtype=np.uint8), True)
                            items.append((CLOUD_TOPIC, cloud))
                        for topic, msg in items:
                            data = ROS.serialize_cdr(msg, PAIR[topic][1])
                            inputs.append((PAIR[topic][0], 10**9+ms*10**6, bytes(data)))
                            delay = 30 if topic == IMU_TOPIC else 0
                            bag.write(channels[topic], 5*10**9+(ms+delay)*10**6, data)
                if missing:
                    with self.assertRaisesRegex(ValueError, "incomplete"):
                        prepare(src, dst)
                    self.assertFalse(dst.exists())
                    trimmed = Path(tmp) / "trimmed"
                    result = prepare(src, trimmed, trim_edges=True)
                    self.assertEqual(result["window"]["dropped"], 1)
                    with Reader(trimmed) as bag:
                        retained = [(c.topic, t, bytes(r)) for c, t, r in bag.messages()]
                        self.assertEqual(retained, inputs[1:])
                else:
                    self.assertEqual(prepare(src, dst)["max_ring"], 127)
                    with Reader(dst) as bag:
                        self.assertCountEqual([(c.topic, t, bytes(r)) for c, t, r in bag.messages()], inputs)
                    fields[4].offset = 12
                    with self.assertRaisesRegex(ValueError, "overlapping"):
                        scan_layout(cloud)

    def test_segments_keep_boundaries_and_detect_corruption(self):
        from data.capture.segments import split, verify
        with TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            dst = Path(tmp) / "parts"
            with Writer(src, version=8) as w:
                typename = "std_msgs/msg/String"
                channel = w.add_connection("/fixture", typename, typestore=ROS)
                for i, stamp in enumerate([100, 110, 110, 120]):
                    w.write(channel, stamp, ROS.serialize_cdr(ROS.types[typename](str(i)), typename))
            summary = split(src, dst, 1024, 10)
            self.assertEqual(summary["segments"], 3)
            self.assertEqual(summary, verify(dst))
            with self.assertRaises(FileExistsError):
                split(src, dst, 1024, 10)
            with self.assertRaises(ValueError):
                split(src, src / "nested", 1024, 10)
            with patch("data.capture.segments.shutil.disk_usage", return_value=SimpleNamespace(free=RESERVE)):
                with self.assertRaisesRegex(ValueError, "insufficient space"):
                    split(src, Path(tmp) / "low", 1024, 10)
            m = json.loads((dst / "manifest.json").read_text())
            m["parts"][1]["sha256"] = "bad"
            with self.assertRaisesRegex(ValueError, "segment mismatch"):
                verify(dst, m)

    def test_local_replay_rejects_paths(self):
        for name in ("", "..", "../as2-20261212T140421-856784Z", "as2-local.db3"):
            for read in (recording, preview_cloud):
                with self.subTest(name=name, reader=read.__name__), self.assertRaises(ValueError):
                    read(name)

    def test_library_preview_reads_only_first_cloud(self):

        name = "as2-20261212T140421-856784Z"
        with TemporaryDirectory() as tmp, patch("data.replay.replay.DATA", Path(tmp)):
            folder = Path(tmp) / name
            folder.mkdir()
            path = folder / (name + ".db3")
            with bag_db(path, [(1, CLOUD[2:], ros_name(ROBOT[CLOUD]))]) as db:
                with self.assertRaises(ValueError):
                    preview_cloud(name)
                (folder / "metadata.yaml").touch()
                self.assertEqual(preview_cloud(name), b"")
                db.executemany("INSERT INTO messages VALUES(?, 1, ?, ?)", [(1, 20, b"last"), (2, 10, b"first")])
            before = list(folder.iterdir())
            with patch("data.replay.replay.decode") as decode, patch("data.replay.replay.cloud_values") as points:
                points.return_value.tobytes.return_value = b"xyz"
                self.assertEqual(preview_cloud(name), b"xyz")
                decode.assert_called_once_with(ROBOT[CLOUD], b"first")
                points.assert_called_once_with(decode.return_value, 8000)
            self.assertCountEqual(before, folder.iterdir())
            with patch("data.replay.replay.decode") as decode, patch("data.replay.replay.preview",return_value=({}, "xyz")):
                with patch("data.replay.replay.EAGER_LIMIT", 0):
                    meta, scans = recording(name)
                decode.assert_not_called()
                self.assertEqual(len(scans), 2)
                self.assertTrue(meta["indexed"])
                self.assertEqual(scans[1], "xyz")
                decode.assert_called_once_with(ROBOT[CLOUD], b"last")

    def test_split_orin_bag(self):
        from data.library.bags import catalog
        name = "record-123456789abc"
        with TemporaryDirectory() as tmp, patch("data.replay.replay.DATA", Path(tmp)):
            folder = Path(tmp)/name
            folder.mkdir()
            (folder/"metadata.yaml").write_text(
                "rosbag2_bagfile_information:\n    duration: {nanoseconds: 1000000}\n"
                "    message_count: 2\n    relative_file_paths: [x_2.db3, x_10.db3]\n")
            for i in (2, 10):
                topics = [(i, CLOUD[2:], ros_name(ROBOT[CLOUD]))]
                with bag_db(folder/f"x_{i}.db3", topics, [(i, i, bytes([i]))]):
                    pass
            self.assertEqual(catalog(Path(tmp), None)[0]["count"], 2)
            with patch("data.replay.replay.decode", side_effect=lambda _, raw:raw), \
                 patch("data.replay.replay.preview", side_effect=lambda _, raw:({},raw)):
                meta, scans = recording(name)
                self.assertEqual(meta["name"], name)
                self.assertEqual([scans[0], scans[1]], [bytes([2]), bytes([10])])
            (folder/"x_10.db3").unlink()
            with self.assertRaises(ValueError):
                recording(name)

    def test_local_replay_timeline(self):

        for file in DATA.glob("as2-*/*.db3"):
            if file.stat().st_size > 64 * 1024**2 or not (file.parent / "metadata.yaml").exists():
                continue
            with Reader(file.parent) as bag:
                stamps = [stamp for c, stamp, raw in bag.messages()
                          if "rt" + c.topic in (LASER_IMU, CLOUD)]
            if not 0 < len(stamps) <= 20000:
                continue
            meta, clouds = recording(file.parent.name)
            json.dumps(meta, allow_nan=False)
            streams = {s["topic"]: s["events"] for s in meta["streams"]}
            timeline = sorted(e[0] for events in streams.values() for e in events)
            self.assertEqual(timeline, [(stamp - stamps[0]) / 1e6 for stamp in sorted(stamps)])
            self.assertEqual(meta["duration"], timeline[-1])
            self.assertEqual([len(c) for c in clouds],
                             [e[2]["valid_points"] for e in streams.get(CLOUD, [])])
            return
        self.skipTest("No completed local LiDAR recording")

    def test_bridge_body_profile_restricts_upstream_and_preserves_normal_settings(self):
        options = {"bridge": {"mode": "peer", "ip": "192.168.1.89"}}
        center = Center(options)
        with patch.object(center, "_run") as run:
            center.start("bridge", body_only=True)
            center.thread.join(1)
            self.assertEqual(center.selected, {"rt/lf/sportmodestate", "rt/lf/lowstate"})
            self.assertEqual(run.call_args.args[1]["topics"], center.selected)
            self.assertNotIn("topics", options["bridge"])
        with self.assertRaises(ValueError):
            Center({"wired": {}}).start("wired", body_only=True)

    def test_bridge_custom_allowlist_drives_selected_topics(self):
        center = Center({"bridge": {"mode": "multicast", "topics": ["rt/lowstate"]}})
        with patch.object(center, "_run"):
            center.start("bridge")
            center.thread.join(1)
            self.assertEqual(center.selected, {"rt/lowstate"})

    def test_bridge_lowstate_requires_a_live_wireless_source(self):
        center = Center({"wifi": {"ip": "192.168.1.89"}, "rtc": {"robot": "192.168.1.96"}})
        row = dict(topic="rt/lf/lowstate", selected=True, fresh=True, age_ms=12, frames=91,
                   origin=["192.168.123.161:1234"],
                   sample=dict(tick=54, imu_state=dict(rpy=[0]*3, quaternion=[1,0,0,0]),
                               motor_state=[{"q": .25}]*35, wireless_remote=[42]))
        state = dict(source="bridge", status="live", ip="192.168.1.89", rows=[row],
                     updated=time.perf_counter(), wireless_relay=True, upstream=["192.168.123.161"])
        center.state = state
        low = center.bridge_lowstate()
        self.assertEqual(low["angles"], [.25]*12)
        self.assertEqual(low["frames"], 91)
        self.assertNotIn("wireless_remote", low)
        for changes in (dict(source="wired"), dict(source="rtc"), dict(wireless_relay=False),
                        dict(upstream=[]), dict(updated=state["updated"]-3), dict(status="offline"),
                        dict(rows=[dict(row, fresh=False)]), dict(rows=[dict(row, selected=False)]),
                        dict(rows=[dict(row, origin=[])]), dict(rows=[dict(row, origin=["192.168.123.18:1234"])]),
                        dict(rows=[dict(row, age_ms=850)])):
            center.state = dict(state, **changes)
            self.assertEqual(center.bridge_lowstate(), {})

    def test_isolation(self):
        self.assertTrue(NORMAL <= BRIDGE_TOPICS <= set(ROBOT))
        self.assertFalse(any("cmd" in k or "/api/" in k for k in ROBOT))
        with self.assertRaises(ValueError):
            Center({"bridge": {"mode": "peer", "topics": ["rt/lowcmd"]}}).start("bridge")

    def test_local_bridge_checks_route_and_reuses_read_only_capture(self):
        opts = dict(ip="192.168.1.89", mode="peer", topics=["rt/lowstate"])
        center = Center({"bridge": opts, "rtc": {"robot": "192.168.1.96"}})
        with patch("data.capture.console.check_wifi_route") as route, patch("data.capture.console.Capture") as capture, \
                patch("data.capture.console.interface_for", return_value="Wi-Fi"), \
                patch("data.capture.console.bridge_peers", return_value=["192.168.123.161:51001"]):
            capture.return_value.update.side_effect = lambda _: center.end.set()
            capture.return_value.topics.return_value = []
            center.start("bridge")
            center.thread.join(2)
            route.assert_called_once_with(opts["ip"], "192.168.1.96")
            capture.assert_called_once_with(opts["ip"], "peer", ["192.168.123.161:51001"],
                                            {"rt/lowstate"}, 0, wireless_robot=None)
            self.assertEqual(capture.return_value.on_cdr, center.recorder.push)

    def test_safe_interface(self):
        for peers in ([], ["1.1.1.1"]):
            with self.subTest(peers=peers), self.assertRaises(ValueError):
                config("127.0.0.1", "peer", peers)
        self.assertEqual(
            locators("udp/192.168.123.161:41235@3 udp/192.168.123.22:555@3"), ["192.168.123.161:41235"]
        )

    def test_no_stale(self):
        m = Metric()
        for i in range(50):
            m.add(60, i / 10)
            m.sample("rt/imu", {"stamp": i / 10 + 1})
        self.assertAlmostEqual(m.report(5)["p99_ms"], 100)
        self.assertIn("sample", m.report(5))
        self.assertNotIn("sample", m.report(7))
        self.assertNotIn("sample", m.report(5, False))
        m.add(60, 7)
        m.sample("rt/imu", {"stamp": 6})
        self.assertFalse(m.report(7)["fresh"])
        m.add(60, 7.1)
        m.sample("rt/imu", {"stamp": 5})
        self.assertEqual(m.backwards, 1)
        self.assertIsNone(m.report(7.1)["latency_ms"])
        self.assertFalse(validity("webrtc/video", dict(width=1280, height=720)))

    def test_recordable_topics_and_capacity(self):
        self.assertIn("rt/lf/lowstate", RECORDABLE)
        self.assertNotIn("rt/lowcmd", RECORDABLE)
        self.assertIn(CLOUD, RECORDABLE)
        self.assertEqual(capacity(RESERVE), 0)
        self.assertLessEqual(capacity(RESERVE * 9), RESERVE)

    def test_guards(self):
        server = Center({})
        for op, data in [
            (server.start, {"source": "unknown"}),
            (server.select, {"topic": "rt/lowcmd", "enabled": True}),
            (server.record, {}),
        ]:
            with self.subTest(op=op), self.assertRaises(ValueError):
                op(**data)
        self.assertEqual(server.snapshot()["rows"], [])

    def test_type_support(self):
        for k in ["rt/tf", "rt/scan", "rt/joint_states", "rt/imu", "rt/odom"]:
            ROBOT[k].__idl__.populate()

    def test_saved_robot_samples(self):
        path = ROOT / ".cache/sensors/wifi-5min.json"
        if not path.exists():
            self.skipTest("No local AS2 capture")
        metrics = json.loads(path.read_text(encoding="utf8"))["metrics"]
        names = set()
        for k in ("rt/lf/lowstate", "rt/lf/bmsstate"):
            for obj in standard_messages(k, metrics[k]["sample"]):
                names.add(obj.__msgtype__)
                raw = ROS.serialize_cdr(obj, obj.__msgtype__)
                restored = ROS.deserialize_cdr(raw, obj.__msgtype__)
                self.assertEqual(restored.header.stamp.sec, 0)
                self.assertEqual(restored.header.frame_id, "")
        self.assertEqual(
            names, {"sensor_msgs/msg/JointState", "sensor_msgs/msg/Imu", "sensor_msgs/msg/BatteryState"}
        )
