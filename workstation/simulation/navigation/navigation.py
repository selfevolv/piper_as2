"""MuJoCo / Nav2 simulation console. Bound to loopback, no robot connections."""
import argparse
import sqlite3
import time
import uuid

from simulation.navigation.mission import MissionRunner, NavigationCommand
from simulation.scenes.scenes import ASSETS, asset, catalog
from runtime.config.runtime_config import NAVIGATION_PORT, SENSOR_PORT
from pydantic import BaseModel, Field, JsonValue, TypeAdapter
from typing import Literal

from app.dashboard.as2_page import PAGE_HEADERS
from communication.http.local_http import LocalServer, json_body, loopback, result
from data.library.resource_store import job_list, roots
from simulation.evaluation.recordings import write_frames
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route

from app.dashboard.as2_platform import SENSOR_FILES, WEB, model
from app.dashboard.as2_page import DIST

CACHE = WEB.parent / ".cache"


class ArchiveFrames(BaseModel, strict=True, extra="forbid"):
    id: str
    mode: str
    start: bool = False
    finish: bool = False
    full: bool = False
    frames: list[dict[str, JsonValue]] = Field(default_factory=list, max_length=64)


class StorageCommand(BaseModel, strict=True):
    op: Literal["cancel", "configure", "clear"]


archive_data = TypeAdapter(StorageCommand | ArchiveFrames)


def archive(request):
    """Record only historical data. Resource jobs remain owned by the sensor service."""
    try:
        if request.method == "GET":
            return JSONResponse({"tasks": job_list(), "path": str(roots()[0])})
        data = json_body(request, archive_data)
        if isinstance(data, StorageCommand):
            status, _, body = loopback(request.app.state.server.sensor_port, "/resources", request.state.body, timeout=4)
            return Response(body, status, media_type="application/json")
        return JSONResponse(write_frames(data.model_dump()))
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return JSONResponse({"error": "仿真记录或存储参数无效"}, 400)
    except (OSError, sqlite3.Error):
        return JSONResponse({"error": "数据服务或存储不可用，请检查本机服务和存储空间"}, 503)


def navigation_post(request):
    try:
        data = json_body(request, NavigationCommand)
        response = request.app.state.server.navigation.request(data.model_dump())
    except (ValueError, TimeoutError, RecursionError):
        return JSONResponse({"error": "导航参数无效"}, 400)
    except OSError:
        return JSONResponse({"error": "无法启动仿真，请检查 WSL"}, 503)
    return result(response)


def console_page(request):
    return FileResponse(DIST / "navigation.html", media_type="text/html")


def replay(request):
    try:
        return JSONResponse(request.app.state.server.navigation.artifact("demo.json"))
    except (ValueError, OSError, KeyError):
        return JSONResponse({"error": "本地资源不可用"}, 404)


def robot_model(request):
    try:
        return Response(model(), media_type="application/octet-stream")
    except (ValueError, OSError):
        return JSONResponse({"error": "本地资源不可用"}, 404)


def state(request):
    return JSONResponse(request.app.state.server.navigation.snapshot(request.headers.get("X-Simulation-Watch")))


def scene_maps(request):
    try:
        return JSONResponse(request.app.state.server.navigation.maps())
    except (OSError, sqlite3.Error):
        return JSONResponse({"error": "无法读取地图，请检查本机存储"}, 503)


def map_data(request):
    cloud = request.query_params.get("format") == "xyz"
    try:
        data = request.app.state.server.navigation.map_data(request.path_params["digest"], cloud)
        return Response(data, media_type="application/octet-stream") if cloud else JSONResponse(data)
    except (ValueError, OSError):
        return JSONResponse({"error": "地图不可用"}, 404)


def scene_asset(request):
    name = request.path_params["file"]
    try:
        path = asset(request.path_params["scene"], name, request.query_params.get("v"))
        return FileResponse(path, media_type=ASSETS[name])
    except (OSError, ValueError):
        return JSONResponse({"error": "场景资源不存在或版本已更新"}, 404)


class Console(LocalServer):
    sensor_port = SENSOR_PORT

    def __init__(self, port, routes=None, *, files=SENSOR_FILES, headers=PAGE_HEADERS, **options):
        if routes is None:
            routes = [Route("/", console_page), Route("/navigation", console_page)]
        super().__init__(port, [
            Route("/api/scenes", lambda _: JSONResponse({"scenes":catalog()})),
            Route("/api/scenes/{scene}/{file}", scene_asset),
            Route("/api/scene-maps", scene_maps),
            Route("/api/scene-maps/{digest}", map_data),
            Route("/api/state", state), Route("/api/replay", replay), Route("/as2/model.bin", robot_model),
            Route("/api/archive", archive, methods=["GET", "POST"]),
            Route("/api/control", navigation_post, methods=["POST"]), *routes,
        ], assets=True, files=files, headers=headers, **options)

    def configure(self):
        self.navigation = MissionRunner()
        self.cleanup.callback(self.navigation.close)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port",type=int,default=NAVIGATION_PORT)
    parser.add_argument("--stop",action="store_true")
    args = parser.parse_args()
    marker = CACHE / f"navigation-{args.port}.run"
    if args.stop:
        if marker.exists():
            token = uuid.UUID(hex=marker.read_text("ascii")).hex
            marker.with_name("end-"+token).touch()
            for _ in range(120):
                if not marker.exists() or marker.read_text("ascii")!=token:
                    return
                time.sleep(.1)
            raise SystemExit("未收到退出确认")
        return
    with Console(args.port) as app:
        token = uuid.uuid4().hex
        marker.parent.mkdir(exist_ok=True,parents=True)
        stop = marker.with_name("end-"+token)
        marker.write_text(token,encoding="ascii")
        try:
            app.serve("MuJoCo / Nav2", stop_file=stop)
        finally:
            stop.unlink(missing_ok=True)
            marker.unlink(missing_ok=True)


if __name__=="__main__":
    main()
