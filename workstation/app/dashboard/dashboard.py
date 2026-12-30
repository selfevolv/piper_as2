"""AS2 keyboard console. Simulation and live traffic use distinct URL namespaces."""

# Also support launching this service directly by filename.
if not __package__:
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import argparse
import asyncio
from contextlib import asynccontextmanager
from ipaddress import IPv4Address
import os
from urllib.parse import parse_qs

import anyio
import httpx
from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from app.dashboard.as2_page import (CAMERA_PAGE, PAGE, PAGE_HEADERS, POINTCLOUD_PAGE,
                                    POINTCLOUD_VIEWER, viewer, workspace)
from app.dashboard.as2_platform import SENSORS, SENSOR_FILES, recent_recordings
from communication.http.local_http import CONNECTION_HEADERS, cloud, http_error, result
from communication.quest.pairing import Quest, pair
from control.teleop.as2_control import MOVE_DEFAULTS, MOVE_LIMITS, POSE_PROFILES, Control
from control.teleop.as2_shortcuts import KEYS
from mapping.capture.slam_events import receive_events
from perception.state import robot_state
from perception.state.as2_snapshots import body_snapshots
from runtime.config.runtime_config import DASHBOARD_PORT, SENSOR_PORT
from runtime.workers.sensor_worker import SensorWorker
from simulation.navigation.navigation import Console
from simulation.runtime.as2_demo import SimulatedSport, sample_cloud
from simulation.runtime.manager import Simulation


def ui_config(request):
    server = request.app.state.server
    from runtime.config.as2_config import local_device, lan_source
    from app.diagnostics.webrtc_server import SERIAL
    sn = os.getenv("UNITREE_SERIAL_NUMBER", "")
    return JSONResponse(dict(entry="dashboard", sn=sn if SERIAL.fullmatch(sn) else "",
                             wiredIp=local_device(wired=True)[0],
                             discoveryIp=os.getenv("UNITREE_DISCOVERY_IP", server.source), ip=server.default_ip or local_device()[0], source=server.source or lan_source(),
                             pairedIp=local_device()[0],
                             motion=dict(defaults=MOVE_DEFAULTS, limits=MOVE_LIMITS),
                             poses=POSE_PROFILES, bindings=KEYS))


def live_observation(control):
    return control.observation() if control else {"connected": False}


api = APIRouter()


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
        from app.dashboard.sensor_api import router as sensor_router
        from communication.device.device_api import router as device_router
        from communication.orin.orin_api import router as orin_router
        from control.teleop.control_api import router as control_router
        from data.library.storage_api import router as storage_router
        from mapping.capture.capture_api import router as capture_router
        from perception.camera.face_api import router as face_router

        app = FastAPI(**options, docs_url=None, redoc_url=None, openapi_url=None)
        app.add_exception_handler(RequestValidationError, invalid_request)
        app.add_exception_handler(HTTPException, http_error)
        app.include_router(sensor_router)
        app.include_router(storage_router)
        app.include_router(face_router)
        app.include_router(capture_router)
        app.include_router(device_router)
        app.include_router(orin_router)
        app.include_router(api)
        app.include_router(control_router)
        return app

    @asynccontextmanager
    async def lifespan(self, app):
        async with super().lifespan(app), httpx.AsyncClient(trust_env=False, timeout=15) as client:
            self.initialize()
            loop = asyncio.get_running_loop()

            def rgb_tunnel(peer):
                # Called by the RGB worker, never from the control or SDK loop.
                from communication.webrtc.ssh_relay import preview_target
                if peer is not self.session.conn or not peer.is_connected:
                    raise ConnectionError("AS2 连接已更换")
                return asyncio.run_coroutine_threadsafe(preview_target(peer, self.server_port), loop).result()

            self.session.rgb_tunnel = rgb_tunnel
            app.state.client = client
            if self.worker:
                await self.worker.start(client)
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(receive_events, self)
                try:
                    if self.quest:
                        tasks.start_soon(self.quest.run)
                        while not self.quest.runner.started:
                            await anyio.sleep(.01)
                        print(f"AS2 VR http://127.0.0.1:{self.quest.server_port}/", flush=True)
                    yield
                finally:
                    if self.quest:
                        self.quest.runner.should_exit = True
                    tasks.cancel_scope.cancel()

    def configure(self, ip, source, sensor_port, sensor_args, vr_port):
        self.quest = self.cleanup.enter_context(Quest(vr_port)) if vr_port is not None else None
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


def make_server(port, ip="", source="", *, sensor_port=SENSOR_PORT, sensor_args=None, vr_port=None):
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
        Route("/api/vr/pair", pair, methods=["POST"]),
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
                     sensor_port=sensor_port, sensor_args=sensor_args, vr_port=vr_port)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=DASHBOARD_PORT)
    parser.add_argument("--ip", type=IPv4Address)
    parser.add_argument("--source", type=IPv4Address)
    parser.add_argument("--vr", dest="vr_port", action="store_const", const=8791,
                        help="Serve Quest on loopback port 8791")
    parser.add_argument("--sensors", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    os.environ["NO_PROXY"] = "*"
    with make_server(args.port, str(args.ip or ""), str(args.source or ""),
                     sensor_args=args.sensors, vr_port=args.vr_port) as server:
        server.serve("AS2 dashboard")


if __name__ == "__main__":
    main()
