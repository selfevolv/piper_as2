#!/usr/bin/env python3
"""Serve the AS2 test dashboard and receive live PointCloud2 frames over DDS."""

import argparse
from dataclasses import dataclass
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from math import isfinite
from pathlib import Path
import socket
import sys
from threading import Event, Thread
from time import monotonic, sleep
from urllib.parse import quote, urlsplit
from xml.sax.saxutils import quoteattr



sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "web"))
from as2_camera import CAMERA_FRAME, CAMERA_PORT
from as2_control import ACTIONS, JOGS
from as2_page import (
    ASSETS, CAMERA_PAGE, HTML, JAVASCRIPT, PAGE, PAGE_HEADERS, POINTCLOUD_PAGE,
    POINTCLOUD_VIEWER, WEB_DIR, render_page,
)


DEFAULT_TOPIC = "rt/utlidar/cloud_livox_mid360"
DEFAULT_STATE_TOPIC = "rt/lf/sportmodestate"
DEFAULT_PEERS = (
    "192.168.123.161", "192.168.123.18",
    "192.168.123.161:7400", "192.168.123.18:7400",
)
STALE_SECONDS = 2
WEB = Path(__file__).with_name("pointcloud")
COORDINATE_TYPES = {7: "f4", 8: "f8"}
CONTROL_PORT = 8766
CONTROL_POST_ROUTES = {
    *(f"/api/command/{name}" for name in (*ACTIONS, "stop")),
    *(f"/api/jog/{name}" for name in (*JOGS, "stop")),
    "/api/posture/stand-up", "/api/posture/stand-down",
}


def cloud_xyz(message, max_points):
    import numpy as np

    fields = {field.name: field for field in message.fields}
    byte_order = ">" if message.is_bigendian else "<"
    width, height = message.width, message.height
    point_step, row_step = message.point_step, message.row_step
    raw = bytes(message.data)
    if row_step < width * point_step or len(raw) != height * row_step:
        raise ValueError("PointCloud2 的行宽与数据长度不一致")
    coordinates = []
    stride = max(1, (width * height + max_points - 1) // max_points)
    for axis in ("x", "y", "z"):
        field = fields.get(axis)
        if field is None or field.count != 1 or field.datatype not in COORDINATE_TYPES:
            raise ValueError(f"PointCloud2 缺少可用的 {axis} 浮点字段")
        dtype = np.dtype(byte_order + COORDINATE_TYPES[field.datatype])
        if not 0 <= field.offset <= point_step - dtype.itemsize:
            raise ValueError(f"PointCloud2 的 {axis} 字段偏移超出单点布局")
        if not width or not height:
            return np.empty((0, 3), dtype="<f4")
        values = np.ndarray(
            shape=(height, width), dtype=dtype, buffer=raw,
            offset=field.offset, strides=(row_step, point_step),
        )
        coordinates.append(values.ravel()[::stride])

    with np.errstate(over="ignore", invalid="ignore"):
        xyz = np.column_stack(coordinates).astype("<f4", copy=False)
    return xyz[np.isfinite(xyz).all(axis=1)]


def dds_config(interface, peers):
    peer_xml = "".join(f"<Peer address={quoteattr(peer)}/>" for peer in peers)
    # A real scan is over 1 MiB before DDS splits it into UDP fragments.
    return f"""<CycloneDDS><Domain>
        <General><Interfaces><NetworkInterface name={quoteattr(interface)} multicast="true"/></Interfaces>
        <AllowMulticast>true</AllowMulticast></General>
        <Discovery><Peers>{peer_xml}</Peers>
        <ParticipantIndex>none</ParticipantIndex><SPDPInterval>1s</SPDPInterval></Discovery>
        <Internal><SocketReceiveBufferSize min="4MB"/></Internal>
        </Domain></CycloneDDS>"""


def list_topics(participant, duration):
    from cyclonedds.builtin import BuiltinDataReader, BuiltinTopicDcpsPublication
    from cyclonedds.internal import InvalidSample

    reader = BuiltinDataReader(participant, BuiltinTopicDcpsPublication)
    seen = set()
    deadline = monotonic() + duration
    while monotonic() < deadline:
        for sample in reader.take(64):
            if isinstance(sample, InvalidSample):
                continue
            publication = (sample.topic_name, sample.type_name)
            if publication not in seen:
                seen.add(publication)
                print(*publication, sep="\t", flush=True)
        sleep(0.05)

    if not any("PointCloud2" in type_name for _, type_name in seen):
        print("在本次发现窗口内未发现 PointCloud2 发布者。", file=sys.stderr)


@dataclass(frozen=True)
class Frame:
    sequence: int
    received_at: float
    coordinate_frame: str
    payload: bytes


class CloudServer(ThreadingHTTPServer):
    def __init__(self, port, topic, state_topic=DEFAULT_STATE_TOPIC):
        super().__init__(("127.0.0.1", port), CloudHandler)
        self.topic = topic
        self.control_port = CONTROL_PORT
        self.camera_port = CAMERA_PORT
        self.latest = None
        self.state_topic = state_topic
        self.latest_robot_state = None
        self.stopping = Event()
        self.preview = False


class CloudHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def reply(self, status, body=b"", content_type=None, headers=None):
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if self.close_connection:
            self.send_header("Connection", "close")
        if status not in {204, 304}:
            self.send_header("Content-Length", str(len(body)))
        if content_type:
            self.send_header("Content-Type", content_type)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def valid_host(self):
        host = self.headers.get("Host")
        port = self.server.server_port
        return host in {f"127.0.0.1:{port}", f"localhost:{port}"}

    def json_error(self, status, message, headers=None):
        self.reply(status, json.dumps({"error": message}, ensure_ascii=False).encode(),
                   "application/json; charset=utf-8", headers)

    def do_GET(self):
        if not self.valid_host():
            self.reply(403)
            return

        path = urlsplit(self.path).path
        try:
            if path in {"/", "/overview", PAGE, POINTCLOUD_PAGE, CAMERA_PAGE}:
                headers = dict(PAGE_HEADERS)
                headers["Content-Security-Policy"] = headers["Content-Security-Policy"].replace(
                    "frame-ancestors 'none'", "frame-ancestors http://192.168.1.189:8503 http://127.0.0.1:8503"
                )
                self.reply(200, render_page(path, dashboard=True, preview=self.server.preview), HTML, headers)
            elif path in ASSETS:
                name, content_type = ASSETS[path]
                self.reply(200, (WEB_DIR / name).read_bytes(), content_type)
            elif path == POINTCLOUD_VIEWER:
                self.reply(200, (WEB / "index.html").read_bytes(), HTML)
            elif path == "/viewer.js":
                self.reply(200, (WEB / "viewer.js").read_bytes(), JAVASCRIPT)
            elif path == "/cloud":
                self.send_cloud()
            elif path == "/robot-state":
                self.send_robot_state()
            elif path in {"/api/status", CAMERA_FRAME}:
                self.forward_api(path)
            elif path == "/favicon.ico":
                self.reply(204)
            else:
                self.reply(404)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass

    def do_POST(self):
        self.close_connection = True
        try:
            if not self.valid_host() or self.headers.get("Origin") != "http://" + self.headers["Host"]:
                self.json_error(403, "控制请求必须来自机械狗页面")
            elif self.path not in CONTROL_POST_ROUTES:
                self.json_error(404, "未知动作指令")
            else:
                lengths = self.headers.get_all("Content-Length", [])
                length = lengths[0] if lengths else "0"
                if (self.headers.get("Transfer-Encoding") is not None or len(lengths) > 1
                        or not length.isascii() or not length.isdecimal() or len(length) > 3
                        or int(length) > 256):
                    self.json_error(400, "无效的控制请求长度")
                    return
                size = int(length)
                body = self.rfile.read(size)
                if len(body) != size:
                    self.json_error(400, "控制请求不完整")
                    return
                self.forward_api(self.path, body)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass

    def forward_api(self, path, body=None):
        if self.server.preview:
            self.json_error(403, "离线演示已停用设备接口")
            return
        camera = path == CAMERA_FRAME
        port = self.server.camera_port if camera else self.server.control_port
        service = "机械狗相机服务" if camera else "机械狗控制服务"
        response_headers = {"Cross-Origin-Resource-Policy": "same-origin"} if camera else None
        upstream = HTTPConnection("127.0.0.1", port, timeout=3 if camera else 11)
        headers = {}
        if self.command == "POST":
            headers["Origin"] = f"http://127.0.0.1:{port}"
            if self.headers.get("Content-Type"):
                headers["Content-Type"] = self.headers["Content-Type"]
        try:
            upstream.request(self.command, path, body=body, headers=headers)
            response = upstream.getresponse()
            result = response.read()
        except TimeoutError:
            self.json_error(504, f"{service}未及时返回", response_headers)
            return
        except (OSError, HTTPException):
            self.json_error(502, f"无法连接{service}", response_headers)
            return
        finally:
            upstream.close()
        self.reply(response.status, result, response.getheader("Content-Type"), response_headers)

    def send_robot_state(self):
        if self.server.preview:
            self.server.latest_robot_state = monotonic(), self.server.demo_state
        snapshot = self.server.latest_robot_state
        body = {"topic": self.server.state_topic, "status": "waiting"}
        if snapshot is not None:
            received_at, state = snapshot
            if monotonic() - received_at < STALE_SECONDS:
                body.update(state, status="live")
            else:
                body["status"] = "stale"
        self.reply(200, json.dumps(body, allow_nan=False).encode(), "application/json")

    def send_cloud(self):
        if self.server.preview:
            self.server.latest = self.server.demo_frame
        frame = self.server.latest
        headers = {"X-Cloud-Topic": quote(self.server.topic)}
        if frame is None:
            self.reply(204, headers={**headers, "X-Cloud-State": "waiting"})
            return

        age = 0 if self.server.preview else monotonic() - frame.received_at
        if age >= STALE_SECONDS:
            self.reply(204, headers={**headers, "X-Cloud-State": "stale"})
            return

        tag = f'"{frame.sequence}"'
        headers.update({
            "ETag": tag,
            "X-Cloud-State": "live",
            "X-Cloud-Sequence": str(frame.sequence),
            "X-Cloud-Frame": quote(frame.coordinate_frame),
        })
        if self.headers.get("If-None-Match") == tag:
            self.reply(304, headers=headers)
        else:
            self.reply(200, frame.payload, "application/octet-stream", headers)


def receive_clouds(reader, server, max_points):
    from cyclonedds.internal import InvalidSample

    sequence = 0
    last_error = None
    while not server.stopping.is_set():
        for message in reader.take(1):
            if isinstance(message, InvalidSample):
                continue
            try:
                xyz = cloud_xyz(message, max_points)
            except ValueError as error:
                if str(error) != last_error:
                    last_error = str(error)
                    print(last_error, file=sys.stderr, flush=True)
                continue

            last_error = None
            sequence += 1
            server.latest = Frame(sequence, monotonic(), message.header.frame_id, xyz.tobytes())
            if sequence == 1:
                print(f"收到首帧 · {message.header.frame_id} · {len(xyz):,} 点", flush=True)

        server.stopping.wait(0.02)


def robot_state(message):
    def vector(values):
        return [float(value) if isfinite(value) else None for value in values]

    imu = message.imu_state
    return {
        "stamp": {"sec": message.stamp.sec, "nanosec": message.stamp.nanosec},
        "position": vector(message.position),
        "imu_state": {
            "rpy": vector(imu.rpy),
            "quaternion": vector(imu.quaternion),
            "gyroscope": vector(imu.gyroscope),
            "accelerometer": vector(imu.accelerometer),
            "temperature": imu.temperature,
        },
    }


def receive_robot_state(reader, server):
    from cyclonedds.internal import InvalidSample

    while not server.stopping.is_set():
        for message in reader.take(1):
            if not isinstance(message, InvalidSample):
                server.latest_robot_state = monotonic(), robot_state(message)
        server.stopping.wait(0.05)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interface", default="en8", help="连接机械狗的有线网口")
    parser.add_argument("--peer", action="append", help="DDS 发现地址，可附加 UDP 端口并重复指定")
    parser.add_argument("--domain", type=int, default=0, help="DDS 域 ID")
    parser.add_argument("--topic", default=DEFAULT_TOPIC, help="完整 DDS 点云话题，包含 rt/ 前缀")
    parser.add_argument("--state-topic", default=DEFAULT_STATE_TOPIC, help="完整 DDS 运动状态话题")
    parser.add_argument("--port", type=int, default=8765, help="本地网页端口")
    parser.add_argument("--max-points", type=int, default=120_000, help="网页每帧的最大点数")
    parser.add_argument("--list-topics", action="store_true", help="只读扫描 DDS 发布话题 8 秒")
    parser.add_argument("--preview", action="store_true", help="仅使用模拟数据，关闭设备接口")
    args = parser.parse_args()
    if args.preview:
        from preview import serve_preview
        serve_preview(CloudServer, Frame, args.port)
        return
    if args.interface not in {name for _, name in socket.if_nameindex()}:
        parser.error(f"当前没有网口 {args.interface!r}，请用 --interface 指定实际有线网口")
    if not 0 <= args.domain <= 232 or not 1 <= args.port <= 65535 or args.max_points < 1:
        parser.error("domain 应为 0–232，port 应为 1–65535，max-points 应为正整数")

    from cyclonedds.core import DDSException
    from cyclonedds.domain import Domain, DomainParticipant
    from cyclonedds.qos import Policy, Qos
    from cyclonedds.sub import DataReader
    from cyclonedds.topic import Topic
    from unitree_sdk2py.idl.sensor_msgs.msg.dds_ import PointCloud2_
    from unitree_sdk2py.idl.unitree_go.msg.dds_ import SportModeState_

    try:
        peers = args.peer or DEFAULT_PEERS
        domain = Domain(args.domain, dds_config(args.interface, peers))
        participant = DomainParticipant(args.domain)
        if args.list_topics:
            list_topics(participant, duration=8)
            return

        topic = Topic(participant, args.topic, PointCloud2_)
        qos = Qos(Policy.Reliability.Reliable(max_blocking_time=100_000_000), Policy.History.KeepLast(1))
        reader = DataReader(participant, topic, qos)
        state_topic = Topic(participant, args.state_topic, SportModeState_)
        state_reader = DataReader(
            participant, state_topic, Qos(Policy.Reliability.BestEffort, Policy.History.KeepLast(1))
        )
        with CloudServer(args.port, args.topic, args.state_topic) as server:
            worker = Thread(target=receive_clouds, args=(reader, server, args.max_points))
            state_worker = Thread(target=receive_robot_state, args=(state_reader, server))
            worker.start()
            state_worker.start()
            print(f"打开 http://127.0.0.1:{server.server_port}", flush=True)
            print(f"在 {args.interface} 等待 {args.topic}，DDS domain {args.domain}", flush=True)
            try:
                server.serve_forever()
            finally:
                server.stopping.set()
                worker.join()
                state_worker.join()

        # Keep the configured DDS domain alive until all readers have stopped.
        del state_reader, state_topic, reader, topic, participant, domain
    except KeyboardInterrupt:
        pass
    except (DDSException, OSError) as error:
        parser.exit(1, f"启动失败 · {error}\n")


if __name__ == "__main__":
    main()
