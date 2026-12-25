"""Loopback-only, read-only AS2 WebRTC dashboard (separate from DDS/control)."""

# Also support launching this service directly by filename.
if not __package__:
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import argparse
import base64
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from functools import partial, wraps
from ipaddress import IPv4Address
from threading import Lock

import httpx
from perception.camera.as2_camera import Camera, CameraUnavailable
from control.sport.as2_motion import service_summary
from app.dashboard.as2_page import PAGE_HEADERS, workspace
from unitree_webrtc_sdk.as2.sport.sport_client import SportClient
from communication.webrtc.lan import SERIAL, InputError, robot_address, wired_interfaces, wired_source
from communication.webrtc.browser_rtc import handle
from communication.http.local_http import CONNECTION_HEADERS, LocalServer, json_body
from pydantic import TypeAdapter
from runtime.config.runtime_config import DDS_PYTHON, DIAGNOSTIC_PORT, ROOT
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, Response
from starlette.routing import Route, WebSocketRoute
from unitree_webrtc_sdk.as2.video.video_client import VideoClient


def check_signaling(ip):
    """Check the first LocalSTA handshake response, without keys or an SDP offer."""
    url = f"http://{ip}:9991/con_notify"
    try:
        with httpx.stream("POST", url, headers={"Accept-Encoding": "identity"},
                          timeout=4, trust_env=False, follow_redirects=False) as response:
            body = next(response.iter_raw(32768), b"")
            data = json.loads(base64.b64decode(body))
            if response.status_code != 200 or not isinstance(data, dict) or not data.get("data1"):
                raise ValueError
    except (httpx.HTTPError, ValueError):
        raise InputError("未收到宇树 WebRTC 握手响应。请核对设备 IP、网段和网络隔离设置。") from None


def wired_candidates(interface):
    # CycloneDDS uses a separate Python runtime and one domain per process.
    result = subprocess.run([DDS_PYTHON, "-B", "-X", "utf8", "-m",
                             "communication.dds.wired_discovery", str(interface)],
                            cwd=ROOT / "workstation", capture_output=True, check=True,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    devices = []
    for ip in json.loads(result.stdout):
        try:
            wired_source(ip, [interface])
            check_signaling(ip)
        except InputError:
            continue
        devices.append(dict(ip=ip, source=str(interface.ip)))
    return devices


def discover_wired(request):
    try:
        interfaces = wired_interfaces()
    except InputError as exc:
        raise HTTPException(503, str(exc)) from None
    if not interfaces:
        return JSONResponse(dict(devices=[], message="未找到可用的有线网卡，请检查网线和 IPv4 设置"))
    devices, failures = [], []
    with ThreadPoolExecutor() as pool:
        for interface, job in [(nic, pool.submit(wired_candidates, nic)) for nic in interfaces]:
            try:
                devices.extend(job.result())
            except (OSError, subprocess.CalledProcessError, ValueError):
                failures.append(str(interface.ip))
    message = "DDS 发现失败 · " + "、".join(failures) if failures else ""
    return JSONResponse(dict(devices=devices, message=message))


class Session:
    def __init__(self, lock=None):
        self.lock = lock or Lock()
        self.socket_owner = None
        self.tabs = {}
        self.conn = self.sport = self.camera = None

    def close(self):
        self.tabs.clear()
        self.socket_owner = None
        conn = self.conn
        self.conn = self.sport = self.camera = None
        if conn:
            conn.close()

    def attach(self, conn):
        self.conn = conn
        self.sport = SportClient(connection=conn)
        video = VideoClient(connection=conn)
        for client in (self.sport, video):
            client.SetTimeout(2)
            client.Init()
        self.camera = Camera("webrtc", client_factory=lambda _: video)

    def status(self):
        if not self.conn or not self.conn.is_connected:
            return {"connected": False}
        result = {"connected": True, "ip": self.conn.ip}
        try:
            code, data = self.sport.GetState()
            if code == 0 and isinstance(data, dict) and data.get("fsm_name"):
                return {**result, "mode": data["fsm_name"], "fsm": int(data["fsm_id"])}
            if code == 3104:
                return {**result, "warning": "GetState 超时（3104） · " + service_summary(self.conn)}
        except Exception:
            pass
        return {**result, "warning": "通道已连接，暂未收到姿态数据。"}


CONNECTION_BODY = TypeAdapter(dict[str, str])


def connection_operation(operation):
    """Serialize HTTP and WebSocket access to one device session."""
    @wraps(operation)
    def endpoint(request, *, session_name="session"):
        session = getattr(request.app.state.server, session_name)
        try:
            data = json_body(request, CONNECTION_BODY)
        except ValueError:
            raise HTTPException(400, "请求格式无效。") from None
        if not session.lock.acquire(blocking=False):
            raise HTTPException(409, "连接正在处理，请稍后重试。")
        try:
            return operation(session, data)
        except (InputError, CameraUnavailable) as error:
            raise HTTPException(400, str(error)) from None
        except Exception:
            raise HTTPException(502, "WebRTC 通信失败，请检查网络和设备状态后重试。") from None
        finally:
            session.lock.release()
    return endpoint


@connection_operation
def check(session, data):
    ip = data.get("target", "").strip()
    if data.get("mode") == "WIRED":
        wired_source(ip)
    else:
        ip = robot_address(ip, data.get("source", "").strip())
    check_signaling(ip)
    return JSONResponse({"ip": ip})


@connection_operation
def disconnect(session, data):
    if len(session.tabs) > 1:
        raise InputError("多个页面正在使用连接，请在当前页面退出")
    session.close()
    return JSONResponse(session.status())


@connection_operation
def status(session, data):
    return JSONResponse(session.status())


@connection_operation
def snapshot(session, data):
    if not session.conn or not session.conn.is_connected:
        raise InputError("请先连接机械狗。")
    return Response(session.camera.frame(), media_type="image/jpeg")


def cloud_status(request):
    from runtime.config.as2_config import cloud_status as status
    return JSONResponse(status(), headers={"Cache-Control": "no-store"})


def connection_routes():
    routes = [
        Route("/api/wired-discovery", discover_wired, methods=["POST"]),
        Route("/api/cloud-status", cloud_status),
        Route("/rtc", lambda _: Response(status_code=403)),
        Route("/check", check, methods=["POST"]),
    ]
    for prefix, name in (("", "session"), ("/diagnostics", "diagnostics")):
        routes.append(WebSocketRoute(prefix + "/rtc", partial(handle, session_name=name)))
        for endpoint in (disconnect, status, snapshot):
            routes.append(Route(prefix + "/" + endpoint.__name__, partial(endpoint, session_name=name), methods=["POST"]))
    return routes


def diagnostics(request):
    sn = os.getenv("UNITREE_SERIAL_NUMBER", "")
    source = os.getenv("UNITREE_DISCOVERY_IP", "")
    return JSONResponse(dict(entry="diagnostics", sn=sn if SERIAL.fullmatch(sn) else "",
                             source=str(IPv4Address(source)) if source else ""))


def close_session(session):
    with session.lock:
        session.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=DIAGNOSTIC_PORT)
    port = parser.parse_args().port
    # The transport uses requests for LAN signaling. Keep it off system proxies.
    os.environ["NO_PROXY"] = "*"
    with LocalServer(port, [Route("/", workspace), Route("/api/ui", diagnostics), *connection_routes()],
                     assets=True, headers=PAGE_HEADERS | CONNECTION_HEADERS) as server:
        server.session = server.diagnostics = Session()
        server.cleanup.callback(close_session, server.session)
        server.serve("AS2 LocalSTA:")


if __name__ == "__main__":
    main()
