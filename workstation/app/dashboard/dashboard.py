"""AS2 keyboard console. Simulation and live traffic use distinct URL namespaces."""

# Also support launching this service directly by filename.
if not __package__:
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import argparse
from typing import Literal
import anyio
from pydantic import BaseModel, ConfigDict
from mapping.capture.slam_events import receive_events
from control.teleop.as2_shortcuts import KEYS
from app.dashboard.as2_platform import SENSORS, SENSOR_FILES, recent_recordings
from perception.state.as2_snapshots import body_snapshots
from ipaddress import IPv4Address
from contextlib import asynccontextmanager
import httpx
from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from runtime.config.runtime_config import DASHBOARD_PORT, SENSOR_PORT
from runtime.workers.sensor_worker import SensorWorker
import os
from urllib.parse import parse_qs

from control.teleop.as2_control import MOVE_DEFAULTS, MOVE_LIMITS, POSE_PROFILES, Control
from simulation.runtime.as2_demo import SimulatedSport, sample_cloud
from simulation.runtime.manager import Simulation
from perception.state import robot_state
from communication.http.local_http import CONNECTION_HEADERS, json_body, http_error, result, cloud
from simulation.navigation.navigation import Console
from app.dashboard.as2_page import (workspace, CAMERA_PAGE, PAGE_HEADERS, PAGE, POINTCLOUD_PAGE,
                      POINTCLOUD_VIEWER, viewer)
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route
from starlette.websockets import WebSocket, WebSocketDisconnect
from functools import partial


def ui_config(request):
    server = request.app.state.server
    from runtime.config.as2_config import local_device
    from app.diagnostics.webrtc_server import SERIAL
    sn = os.getenv("UNITREE_SERIAL_NUMBER", "")
    return JSONResponse(dict(entry="dashboard", sn=sn if SERIAL.fullmatch(sn) else "",
                             wiredIp=local_device(wired=True)[0],
                             discoveryIp=os.getenv("UNITREE_DISCOVERY_IP", server.source), ip=server.default_ip or local_device()[0], source=server.source,
                             motion=dict(defaults=MOVE_DEFAULTS, limits=MOVE_LIMITS),
                             poses=POSE_PROFILES, bindings=KEYS))


def live_observation(control):
    return control.observation() if control else {"connected": False}


api = APIRouter()


class SshSetup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["status", "create", "change", "test", "pair", "wireless", "wired"]
    identity: str = ""
    previous: str = ""
    public: str = ""


@api.post("/api/orin/ssh")
async def orin_ssh(request: Request):
    from runtime.config.orin_ssh import setup
    from subprocess import SubprocessError
    try:
        data = json_body(request, SshSetup)
    except ValueError:
        raise HTTPException(400, "SSH 设置参数无效") from None
    try:
        if data.action == "wired":
            from scripts.deployment.ssh import wired_address
            address = await anyio.to_thread.run_sync(partial(wired_address, inspect=True))
            if address in ("disconnected", "address", "ambiguous"):
                return {"state": address}
            return {"state": "ready", "address": str(IPv4Address(address))}
        if data.action != "wireless":
            return await anyio.to_thread.run_sync(partial(setup, **data.model_dump()))

        from communication.webrtc.ssh_relay import resolve
        from runtime.config.as2_target import current
        server = request.app.state.server
        peer = server.session.conn
        target = await resolve(peer, server.server_port)
        if server.session.conn is not peer:
            raise ValueError("AS2 连接已切换，请重新检查")
        result = await anyio.to_thread.run_sync(partial(setup, "wireless", target=target))
        if server.session.conn is not peer or current(peer) != target:
            raise ValueError("AS2 连接已切换，请重新检查")
        return dict(result, target=target.ip or peer.serial_number)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except (OSError, SubprocessError, RuntimeError):
        raise HTTPException(400, "请检查 Windows OpenSSH、文件权限和连接状态") from None


class OrinQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    transport: str
    view: str = "status"
    module: str | None = None
    task: str | None = None
    offset: int = 0


@api.post("/api/orin")
def orin_status(request: Request):
    from scripts.deployment.orin import query
    try:
        command = json_body(request, OrinQuery)
        return query(**command.model_dump())
    except ValueError:
        raise HTTPException(400, "Invalid Orin query") from None


@api.websocket("/api/capture/cloud")
async def capture_cloud(ws: WebSocket):
    from mapping.capture.live_cloud import cloud_stream
    await cloud_stream(ws)


@api.websocket("/api/ssh/stream")
async def ssh_stream(ws: WebSocket):
    from communication.webrtc.ssh_relay import handle
    await handle(ws)


@api.websocket("/api/orin")
async def orin_stream(ws: WebSocket):
    from runtime.config.as2_target import current
    from communication.webrtc.ssh_relay import resolve
    from scripts.deployment.orin import query
    from app.dashboard.orin_session import OrinSession

    await ws.accept()
    session = None
    owner = ws.app.state.server.session
    try:
        while True:
            raw = await ws.receive_text()
            if len(raw) > 256:
                await ws.close(code=1009)
                return
            try:
                if session is None:
                    peer = owner.conn
                    target = await resolve(peer, ws.app.state.server.server_port)
                    if owner.conn is not peer:
                        raise ValueError("AS2 连接已切换，请重新查询")
                    reader = getattr(owner, "orin_reader", None)
                    if reader and reader[0] is peer and reader[1].target == target:
                        session = reader[1]
                    else:
                        session = OrinSession(target)
                        owner.orin_reader = (peer, session)
                    session.users += 1
                elif owner.conn is not peer or current(peer) != session.target:
                    raise ValueError("AS2 连接已切换，请重新查询")
            except ValueError as exc:
                await ws.send_json({"error": str(exc)})
                await ws.close()
                return
            try:
                command = OrinQuery.model_validate_json(raw, strict=True)
                read = partial(query, session=session, **command.model_dump())
                result = await anyio.to_thread.run_sync(read)
            except ValueError:
                await ws.close(code=1008)
                return
            if owner.conn is not peer or (peer and not peer.is_connected):
                await ws.close(code=1000)
                return
            result["target"] = session.target.ip or peer.serial_number
            result["profile"] = session.target.name
            await ws.send_json(result)
    except WebSocketDisconnect:
        pass
    finally:
        if session:
            session.users -= 1
            if not session.users:
                if getattr(owner, "orin_reader", None) == (peer, session):
                    owner.orin_reader = None
                with anyio.CancelScope(shield=True):
                    await anyio.to_thread.run_sync(session.close)


@api.get("/health/live")
async def live():
    return {"live": True}


@api.get("/health/services")
async def services(request: Request):
    server = request.app.state.server
    dds = server.worker.health() if server.worker else {"status": "external"}
    if not server.worker or server.worker.running:
        try:
            response = await request.app.state.client.get(f"http://127.0.0.1:{server.sensor_port}/health/ready",
                                                          timeout=.75)
            if not response.is_success or response.json().get("ready") is not True:
                raise ValueError
            dds.update(available=True, running=True)
        except (ValueError, AttributeError, httpx.HTTPError):
            dds.update(available=False, error="数据服务未就绪")
    workers = {"navigation": server.navigation.health(), "simulation": server.simulation.health(), "dds": dds}
    return {"services": workers, "connected": bool(server.session.control),
            "degraded": any(s.get("available") is False or s["status"] == "failed" for s in workers.values())}


@api.post("/health/services/dds/start")
async def start_dds(request: Request):
    worker = request.app.state.server.worker
    if not worker or worker.health()["running"]:
        raise HTTPException(409, "当前数据进程不需要启动")
    await worker.start(request.app.state.client)
    if not worker.running:
        raise HTTPException(503, worker.error)
    return worker.health()


async def invalid_request(request, exc):
    return JSONResponse({"error": "无效请求"}, 400)


class Dashboard(Console):
    def create_app(self, **options):
        from control.teleop.control_api import router
        from app.dashboard.sensor_api import router as sensor_router
        from data.library.storage_api import router as storage_router
        from perception.camera.face_api import router as face_router

        app = FastAPI(**options, docs_url=None, redoc_url=None, openapi_url=None)
        app.add_exception_handler(RequestValidationError, invalid_request)
        app.add_exception_handler(HTTPException, http_error)
        app.include_router(sensor_router)
        app.include_router(storage_router)
        app.include_router(face_router)
        app.include_router(api)
        app.include_router(router)
        return app

    @asynccontextmanager
    async def lifespan(self, app):
        async with super().lifespan(app), httpx.AsyncClient(trust_env=False, timeout=15) as client:
            self.initialize()
            app.state.client = client
            if self.worker:
                await self.worker.start(client)
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(receive_events, self)
                try:
                    yield
                finally:
                    tasks.cancel_scope.cancel()

    def configure(self, ip, source, sensor_port, sensor_args):
        self.default_ip, self.source = ip, source
        self.sensor_port = sensor_port
        self.worker = None
        if sensor_args is not None:
            self.worker = SensorWorker(sensor_port, sensor_args)
            self.cleanup.callback(self.worker.close)

    def initialize(self):
        from control.teleop.as2_live import LiveSession
        from mapping.capture.as2_slam import CaptureGrid
        from app.diagnostics.webrtc_server import Session, close_session

        super().configure()
        self.simulation = Simulation()
        self.cleanup.callback(self.simulation.close)
        self.session = LiveSession()
        self.session.capture_grid = CaptureGrid(self.sensor_port)
        self.diagnostics = Session(self.session.lock)
        self.cleanup.callback(close_session, self.diagnostics)
        self.cleanup.callback(close_session, self.session)
        self.control = Control("demo", lambda _: SimulatedSport())
        self.cleanup.callback(self.control.close)
        self.sample = sample_cloud()


def make_server(port, ip="", source="", *, sensor_port=SENSOR_PORT, sensor_args=None):
    from app.diagnostics.webrtc_server import connection_routes

    pages = ("/", "/orin", "/faces", "/simulation", "/lab", PAGE, "/real", "/storage", "/diagnostics", POINTCLOUD_PAGE)
    routes = [
        *(Route(path, workspace) for path in pages),
        Route(SENSORS, lambda _: RedirectResponse(SENSORS + "/", 302)),
        Route(CAMERA_PAGE, lambda _: RedirectResponse("/real#live-camera", 302)),
        Route(POINTCLOUD_VIEWER, viewer),
        Route("/cloud", lambda r: cloud(r, r.app.state.server.sample, "demo/stairs", "demo", 1, '"demo"')),
        Route("/favicon.ico", lambda _: Response(status_code=204, media_type="image/x-icon")),
        Route("/navigation", lambda _: RedirectResponse("/lab", 302)),
        Route("/api/ui", ui_config),
        Route("/api/status", lambda r: result(r.app.state.server.control.status())),
        Route("/api/overview", lambda _: JSONResponse(dict(recordings=recent_recordings(), sensors=SENSORS))),
        Route("/api/overview/live", lambda r: JSONResponse(live_observation(r.app.state.server.session.control))),
        Route("/api/robot-state", lambda r: result(robot_state.read(
            r.app.state.server, parse_qs(r.url.query, keep_blank_values=True), body_snapshots))),
        Route("/api/simulation", lambda r: result(r.app.state.server.simulation.request("state"))),
        *connection_routes(),
        Route(SENSORS + "/", workspace),
    ]
    return Dashboard(port, routes, files=SENSOR_FILES, headers=PAGE_HEADERS | CONNECTION_HEADERS, ip=ip, source=source,
                     sensor_port=sensor_port, sensor_args=sensor_args)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=DASHBOARD_PORT)
    parser.add_argument("--ip", type=IPv4Address)
    parser.add_argument("--source", type=IPv4Address)
    parser.add_argument("--sensors", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    os.environ["NO_PROXY"] = "*"
    with make_server(args.port, str(args.ip or ""), str(args.source or ""), sensor_args=args.sensors) as server:
        server.serve("AS2 dashboard")


if __name__ == "__main__":
    main()
