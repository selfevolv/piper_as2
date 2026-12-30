"""Loopback-only Web dashboard for AS2 data acquisition."""

import argparse
from anyio import from_thread, fail_after
from starlette.requests import ClientDisconnect
from ipaddress import IPv4Address
from pathlib import Path
from tempfile import TemporaryFile
from typing import Annotated, Literal
import sys
import time

from pydantic import Field, StrictBool, TypeAdapter, ValidationError
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Route, WebSocketRoute
from typing_extensions import NotRequired, TypedDict

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "workstation"))
from communication.http.local_http import LocalServer, json_body
from runtime.config.runtime_config import SENSOR_PORT, SENSOR_CACHE as CACHE
from mapping.registration.local_map import PCD, open_map
from data.capture.console import Center
from mapping.jobs.map_jobs import Maps
from data.replay import activities
from navigation.patrol import patrol_store
from simulation.navigation import scene_maps
from data.library.resource_store import job_list
from simulation.evaluation.recordings import read_frames
from data.library.assets import Library
from data.replay.replay import cloud_frame, recording, preview_cloud, CLOUD
from app.dashboard.as2_platform import UI, SENSOR_FILES, SENSOR_HEADERS, sensor_index
from mapping.capture.slam_events import Standalone

BINARY = "application/octet-stream"


def query(request, key):
    # Preserve the original first non-empty value for repeated parameters.
    return next(filter(None, request.query_params.getlist(key)), "")


def browser_source(request):
    """Only accept an unambiguous UDP binding on the configured Wi-Fi interface."""
    import psutil
    wifi = request.app.state.server.wifi
    try:
        port = int(query(request, "port"))
        addresses = {item.laddr.ip for item in psutil.net_connections(kind="udp4")
                     if item.laddr and item.laddr.port == port}
    except (ValueError, OSError, psutil.Error):
        addresses = set()
    return JSONResponse({"wifi": wifi if addresses == {wifi} else ""})


class MapDownload(StreamingResponse):
    """Keep the verified file open through the last chunk, including cancellation."""
    def __init__(self, stream, mime, name=None):
        self.stream = stream
        headers = {"Content-Length": str(stream.seek(0, 2))}
        stream.seek(0)
        if name:
            headers["Content-Disposition"] = f'attachment; filename="{name}"'
        super().__init__(iter(lambda: stream.read(256 * 1024), b""), media_type=mime, headers=headers)

    async def __call__(self, scope, receive, send):
        with self.stream:
            await super().__call__(scope, receive, send)


def map_cloud(maps, key):
    if PCD.fullmatch(key):
        return MapDownload(open_map(maps.folder, key), "application/vnd.pointcloud.pcd")
    return Response(maps.cloud(key), media_type=BINARY)


def export(maps, key):
    if PCD.fullmatch(key):
        return MapDownload(open_map(maps.folder, key), BINARY, f"AS2-{key[4:16]}.pcd")
    stream = TemporaryFile()
    try:
        maps.export(key, stream)
        return MapDownload(stream, "application/zip", "as2-map.zip")
    except BaseException:
        stream.close()
        raise


def map_read(endpoint):
    def read(request):
        try:
            return endpoint(request.app.state.server.maps, query(request, "id"))
        except (ValueError, OSError, KeyError, TypeError):
            return JSONResponse({"error": "本地地图不存在或格式无效"}, 404)
    return read


def preview(request):
    try:
        xyz = preview_cloud(query(request, "dataset"))
    except (OSError, ValueError):
        return Response(status_code=404)
    except Exception:
        return Response(status_code=422)
    return Response(xyz, 200 if xyz else 204, media_type=BINARY)


def cloud(request):
    center = request.app.state.server.center
    with center.state_lock:
        item = center.cloud
    if not item or time.perf_counter() - item[2] > 3:
        return Response(status_code=204)
    topic, number, _, values = item
    if query(request, "seen") == str(number):
        return Response(status_code=304)
    return points(request, topic, number, values)


def replay(request, *, frame=False):
    try:
        name = query(request, "dataset")
        if not frame:
            meta, _ = recording(name, int(query(request, "at") or 0), False)
            return JSONResponse(meta)
        number = int(query(request, "frame") or "0")
        if query(request, "seen") == str(number):
            return Response(status_code=304)
        return points(request, CLOUD, number, cloud_frame(name, number))
    except ValueError as exc:
        return JSONResponse({"error": str(exc)[:100]}, 400)
    except Exception:
        return JSONResponse({"error": "录包解析失败，请检查文件完整性"}, 422)


def points(request, topic, n, values):
    step = 1 if query(request, "raw") == "1" else max(1, (len(values) + 19999) // 20000)
    view = values[::step]
    binary = memoryview(view).cast("B") if view.size and view.flags.c_contiguous else view.tobytes()
    return Response(binary, media_type=BINARY, headers={
        "X-Topic": topic, "X-Sequence": str(n), "X-Columns": str(values.shape[1]),
        "X-Valid-Points": str(len(values)),
    })


def resource(load):
    def read(request):
        try:
            return JSONResponse(load(request.app.state.server.library, request))
        except (ValueError, KeyError, OSError, TypeError, OverflowError):
            return JSONResponse({"error": "本地资源读取失败"}, 400)
    return read


@resource
def simulation_frames(library, request):
    return read_frames(query(request, "id"), float(query(request, "at") or 0))


def download(request):
    try:
        path = request.app.state.server.library.download(query(request, "id"))
        return FileResponse(path, filename=f"as2-{path.stem[:8]}.zip")
    except (ValueError, OSError):
        return JSONResponse({"error": "资源不可用"}, 404)


def task_status(request):
    server = request.app.state.server
    task = server.maps.status()
    state = server.center.snapshot()
    rec = state["record"]
    return JSONResponse(dict(phase=task["phase"], mode=task.get("mode"), stage=task.get("stage"), parent=task.get("parent"),
                             frames=task.get("frames", 0), capture=state["status"],
                             recording=rec["recording"], dropped=rec.get("dropped", 0),
                             error=rec.get("error") or state.get("error") or task.get("message", "")))


class Upload:
    """Read ASGI chunks on demand from the synchronous library worker."""
    def __init__(self, request):
        self.stream = request.stream()
        self.buffer = b""

    async def chunk(self):
        with fail_after(60):
            return await self.stream.__anext__()

    def read(self, size):
        if not self.buffer:
            self.buffer = from_thread.run(self.chunk)
        data, self.buffer = self.buffer[:size], self.buffer[size:]
        return data


def upload(request):
    try:
        server = request.app.state.server
        return JSONResponse(server.library.upload(query(request, "id"), query(request, "name"),
                                                  int(request.headers["content-length"]), Upload(request)))
    except (ClientDisconnect, TimeoutError, StopAsyncIteration):
        return JSONResponse({"error": "上传中断"}, 400)
    except OSError:
        return JSONResponse({"error": "文件已存在或无法保存"}, 400)
    except (TypeError, ValueError, KeyError) as exc:
        return JSONResponse({"error": str(exc)[:120]}, 400)


class ResourceAction(TypedDict):
    op: Literal["cancel", "configure", "clear", "export", "import", "rename", "trash", "restore", "purge", "classify"]
    sceneId: NotRequired[str]
    scene: NotRequired[str]
    origin: NotRequired[Literal["real", "sim", "unknown"]]
    ids: NotRequired[list[str]]
    confirm: NotRequired[list[str]]
    id: NotRequired[str]
    path: NotRequired[str]
    name: NotRequired[str]
    format: NotRequired[str]
    upload: NotRequired[str]
    keep: NotRequired[StrictBool]


class Start(TypedDict):
    source: str
    owner: NotRequired[str]
    body_only: NotRequired[StrictBool]


class Stop(TypedDict):
    owner: NotRequired[str]


Frame = tuple[str, Annotated[float, Field(ge=0, le=2000)], dict]


class BrowserFrames(TypedDict):
    owner: str
    frames: Annotated[list[Frame], Field(max_length=128)]
    robot: NotRequired[str]
    local: NotRequired[str]


class Selection(TypedDict):
    topic: str
    enabled: StrictBool


class Record(TypedDict):
    topics: NotRequired[list[str]]


class MapAction(TypedDict):
    op: Literal["stop", "save", "save_capture", "discard", "survey", "alignment", "align"]
    degrees: NotRequired[Literal["auto"] | float]
    kind: NotRequired[Literal["extend", "patch"]]
    radius: NotRequired[float]
    samePose: NotRequired[StrictBool]
    initialPose: NotRequired[list[float]]
    id: NotRequired[str]
    name: NotRequired[str]
    source: NotRequired[str]
    seconds: NotRequired[int]
    parent: NotRequired[str]


class CaptureResult(TypedDict):
    job: str
    pcd: str


def capture(operation):
    def submit(server, data):
        with server.center.control:
            operation(server.center, **data)
        return server.center.snapshot()
    return submit


def write(path, schema, operation, invalid="未知操作", storage_error="无法保存数据，请检查磁盘空间和目录权限"):
    adapter = TypeAdapter(schema)

    def submit(request):
        try:
            return JSONResponse(operation(request.app.state.server, json_body(request, adapter)))
        except (ValidationError, KeyError, TypeError):
            return JSONResponse({"error": invalid}, 400)
        except (ValueError, TimeoutError) as exc:
            return JSONResponse({"error": str(exc)[:120]}, 400)
        except OSError:
            return JSONResponse({"error": storage_error}, 500)

    return Route(path, submit, methods=["POST"])


def browser_info(request):
    server = request.app.state.server
    with server.center.state_lock:
        busy = bool(server.center.state["source"])
    return JSONResponse(dict(wifi=server.wifi, busy=busy))


class SensorServer(LocalServer):
    def configure(self, opts, workspace=False):
        self.workspace = workspace
        self.wifi = opts.get("wifi", {}).get("ip", "")
        self.center = Center(opts)
        self.cleanup.callback(self.center.stop)
        self.maps = Maps(self.center)
        self.cleanup.callback(self.maps.close)
        self.library = Library(self.maps)
        self.cleanup.callback(self.library.close)


def make_server(port, opts, *, workspace=False):
    events = Standalone()
    routes = [
        Route("/api/ui", lambda _: JSONResponse({"entry": "sensors"})),
        Route("/browser-info", browser_info), Route("/browser-source", browser_source),
        Route("/as2/model.bin", lambda req: FileResponse(UI / "as2/model.bin.gz", media_type=BINARY,
                                                       headers={"Content-Encoding": "gzip"})),
        Route("/favicon.ico", lambda req: Response(status_code=204)),
        Route("/", sensor_index),
        Route("/resources", resource(lambda library, req: library.listing(query(req, "compare")))),
        Route("/resources/tasks", resource(lambda *_: job_list())),
        Route("/resources/download", download),
        Route("/simulation/read", simulation_frames),
        Route("/scene-maps", scene_maps.get),
        Route("/activities", resource(lambda *_: activities.read())),
        write("/activities", activities.Command, lambda _, data: activities.change(data), "运行记录无效，请检查记录内容"),
        Route("/patrols", resource(lambda _, req: patrol_store.read(query(req, "id"), query(req, "deleted") == "1"))),
        write("/patrols", patrol_store.Command, lambda _, data: patrol_store.apply(data), "巡检数据无效，请检查地图版本、坐标和任务配置"),
        Route("/task-status", task_status),
        Route("/lowstate", lambda req: JSONResponse(req.app.state.server.center.bridge_lowstate())),
        Route("/resources/upload", upload, methods=["POST"]),
        write("/resources", ResourceAction, lambda server, data: server.library.action(data)),
        Route("/state", lambda req: JSONResponse(req.app.state.server.center.snapshot())),
        Route("/library/preview", preview),
        Route("/cloud", cloud),
        Route("/replay", replay),
        Route("/replay-cloud", lambda req: replay(req, frame=True)),
        Route("/maps/list", map_read(lambda maps, _: JSONResponse(maps.catalog()))),
        Route("/maps/status", map_read(lambda maps, _: JSONResponse(maps.status()))),
        Route("/maps/grid", map_read(lambda maps, key: JSONResponse(maps.grid(key)))),
        Route("/maps/cloud", map_read(map_cloud)),
        Route("/maps/static", map_read(lambda maps, key: Response(maps.static_cloud(key), media_type=BINARY))),
        Route("/maps/export", map_read(export)),
        write("/start", Start, capture(Center.start), "未配置此来源"),
        write("/stop", Stop, capture(Center.stop), "采集会话已变更"),
        write("/rtc", BrowserFrames, capture(Center.rtc), "无效的传感器数据"),
        write("/select", Selection, capture(Center.select), "订阅参数无效"),
        write("/record", Record, capture(Center.record), "请先订阅有数据的标准 ROS 2 话题"),
        write("/finish", TypedDict("Finish", {}), capture(Center.finish)),
        write("/maps/action", MapAction, lambda server, data: server.maps.action(data),
              "当前任务不支持此操作", "无法保存地图，请检查磁盘空间和目录权限"),
        # Local dashboard callback. Not in the browser's dashboard proxy allowlist.
        write("/maps/derive", CaptureResult, lambda server, data: server.maps.derive(**data)),
        Route("/slam", events.submit, methods=["POST"]),
        WebSocketRoute("/slam-events", events.listen),
    ]
    return SensorServer(port, routes, assets=True, files=SENSOR_FILES, headers=SENSOR_HEADERS, opts=opts, workspace=workspace)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--managed", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--workspace", action="store_true", help="Open bookmarks in the main dashboard")
    p.add_argument("--wired", type=IPv4Address)
    p.add_argument("--wifi", type=IPv4Address)
    p.add_argument("--robot", type=IPv4Address)
    p.add_argument("--trace", type=Path, default=CACHE / "jetson-current.txt")
    p.add_argument("--peer", action="append", default=[])
    p.add_argument("--relay-topics", nargs="+", help="Read-only topic subset for the local bridge profile")
    p.add_argument("--domain", type=int, default=0)
    p.add_argument("--port", type=int, default=SENSOR_PORT)
    p.add_argument("--start", choices=["wired", "wifi", "rtc", "bridge"])
    args = p.parse_args()
    opts = {}
    if args.wired:
        opts["wired"] = dict(ip=str(args.wired), domain=args.domain, mode="multicast")
    if args.wifi:
        opts["wifi"] = dict(
            ip=str(args.wifi),
            domain=args.domain,
            mode="peer",
            trace=args.trace if args.trace.exists() else None,
            peers=args.peer,
        )
    if args.robot and args.robot.is_private:
        opts["rtc"] = dict(robot=str(args.robot))
    if args.wifi or args.wired:
        # Use the same trusted peers as the old local bridge, without a second transport.
        opts["bridge"] = dict(ip=str(args.wifi or args.wired), domain=args.domain,
                              mode="peer" if args.wifi else "multicast",
                              trace=opts.get("wifi", {}).get("trace"), topics=args.relay_topics)
    with make_server(args.port, opts, workspace=args.workspace) as server:
        stopfile = CACHE / f"stop-{args.port}"
        if not args.managed:
            stopfile.unlink(missing_ok=True)

        if args.start:
            server.center.start(args.start)
        if args.managed and sys.platform == "win32":
            # Load BLAS before the parent watcher blocks on the Windows CRT stdin handle.
            import scipy.linalg
        server.serve("AS2", managed=args.managed, stop_file=None if args.managed else stopfile)


if __name__ == "__main__":
    main()
