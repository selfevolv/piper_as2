#!/usr/bin/env python3
"""Serve the AS2 test dashboard and receive live PointCloud2 frames over DDS."""

import argparse
from dataclasses import dataclass
from pathlib import Path
import socket
import sys
from threading import Event, Thread
from time import monotonic, sleep
from urllib.parse import quote
from xml.sax.saxutils import quoteattr
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "workstation"))
from communication.http.local_http import LocalServer, cloud, loopback
from perception.camera.as2_camera import CAMERA_FRAME
from runtime.config.runtime_config import CAMERA_PORT, CLOUD_PORT, CONTROL_PORT
from control.teleop.as2_control import ACTIONS, JOGS
from app.dashboard.as2_page import (
    CAMERA_PAGE, PAGE, PAGE_HEADERS, POINTCLOUD_PAGE,
    POINTCLOUD_VIEWER, viewer, workspace,
)


DEFAULT_TOPIC = "rt/utlidar/cloud_livox_mid360"
DEFAULT_PEERS = (
    "192.168.123.161", "192.168.123.18",
    "192.168.123.161:7400", "192.168.123.18:7400",
)
STALE_SECONDS = 2
CONTROL_POST_ROUTES = {
    *(f"/api/command/{name}" for name in (*ACTIONS, "stop")),
    *(f"/api/jog/{name}" for name in (*JOGS, "stop")),
    "/api/posture/stand-up", "/api/posture/stand-down",
}


from perception.lidar.cloud import cloud_xyz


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


def page(request):
    response = workspace(request)
    response.headers.update(PAGE_HEADERS)
    return response


class CloudServer(LocalServer):
    def __init__(self, port, topic):
        super().__init__(port, [
            *(Route(path, page) for path in ("/", PAGE, POINTCLOUD_PAGE, CAMERA_PAGE)),
            Route("/api/ui", lambda _: JSONResponse({"entry": "onboard", "dashboard": True})),
            Route("/cloud", send_cloud),
            Route("/favicon.ico", lambda _: Response(status_code=204)),
            Route("/api/status", forward_api),
            Route(CAMERA_FRAME, camera_frame),
            *(Route(path, forward_api, methods=["POST"]) for path in CONTROL_POST_ROUTES),
            Route(POINTCLOUD_VIEWER, viewer),
        ], assets=True)
        self.topic = topic
        self.control_port = CONTROL_PORT
        self.camera_port = CAMERA_PORT
        self.latest = None
        self.stopping = Event()


def camera_frame(request):
    return forward_api(request, camera=True)


def forward_api(request, *, camera=False):
    server = request.app.state.server
    path = request.url.path
    body = request.state.body if request.method == "POST" else None
    port = server.camera_port if camera else server.control_port
    service = "机械狗相机服务" if camera else "机械狗控制服务"
    headers = {"Cross-Origin-Resource-Policy": "same-origin"} if camera else None
    try:
        status, upstream, payload = loopback(port, path, body, timeout=3 if camera else 11,
                                             content_type=request.headers.get("Content-Type"))
    except TimeoutError:
        return JSONResponse({"error": f"{service}未及时返回"}, 504, headers)
    except OSError:
        return JSONResponse({"error": f"无法连接{service}"}, 502, headers)
    return Response(payload, status, headers, media_type=upstream.get("Content-Type"))


def send_cloud(request):
    server = request.app.state.server
    frame = server.latest
    topic = quote(server.topic)
    if frame is None or monotonic() - frame.received_at >= STALE_SECONDS:
        state = "waiting" if frame is None else "stale"
        return Response(status_code=204, headers={"X-Cloud-Topic": topic, "X-Cloud-State": state})
    return cloud(request, frame.payload, topic, quote(frame.coordinate_frame), frame.sequence, f'"{frame.sequence}"')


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interface", default="en8", help="连接机械狗的有线网口")
    parser.add_argument("--peer", action="append", help="DDS 发现地址，可附加 UDP 端口并重复指定")
    parser.add_argument("--domain", type=int, default=0, help="DDS 域 ID")
    parser.add_argument("--topic", default=DEFAULT_TOPIC, help="完整 DDS 点云话题，包含 rt/ 前缀")
    parser.add_argument("--port", type=int, default=CLOUD_PORT, help="本地网页端口")
    parser.add_argument("--max-points", type=int, default=120_000, help="网页每帧的最大点数")
    parser.add_argument("--list-topics", action="store_true", help="只读扫描 DDS 发布话题 8 秒")
    args = parser.parse_args()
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
        with CloudServer(args.port, args.topic) as server:
            worker = Thread(target=receive_clouds, args=(reader, server, args.max_points))
            worker.start()
            print(f"在 {args.interface} 等待 {args.topic}，DDS domain {args.domain}", flush=True)
            try:
                server.serve("打开")
            finally:
                server.stopping.set()
                worker.join()

        # Keep the configured DDS domain alive until all readers have stopped.
        del reader, topic, participant, domain
    except KeyboardInterrupt:
        pass
    except (DDSException, OSError) as error:
        parser.exit(1, f"启动失败 · {error}\n")


if __name__ == "__main__":
    main()
