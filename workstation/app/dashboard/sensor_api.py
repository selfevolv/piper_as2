"""Explicit dashboard routes to the isolated data runtime and the browser-owned Orin session."""
from mapping.capture.slam_events import SlamCommand

import httpx
from app.dashboard.as2_platform import SENSORS
from fastapi import APIRouter, Depends, HTTPException, Request
from communication.http.local_http import json_body
from pydantic import JsonValue, TypeAdapter
from starlette.responses import StreamingResponse

router = APIRouter(prefix=SENSORS)
# Only these data endpoints may pass through the dashboard to the DDS process.
SENSOR_READS = ("/scene-maps", "/activities", "/patrols", "/resources", "/resources/tasks", "/resources/download", "/simulation/read",
                "/task-status", "/lowstate", "/state", "/cloud", "/replay", "/replay-cloud", "/library/preview",
                "/maps/list", "/maps/status", "/maps/grid", "/maps/cloud", "/maps/static", "/maps/export")
SENSOR_WRITES = ("/activities", "/patrols", "/resources", "/start", "/stop", "/select", "/record", "/finish", "/maps/action")


sensor_body = TypeAdapter(dict[str, JsonValue])
FORWARDED = {"content-type", "content-length", "x-topic", "x-sequence", "x-columns",
             "x-valid-points", "content-disposition", "etag"}


class SensorStream(StreamingResponse):
    """Always release the pooled connection, including ASGI send failures."""
    def __init__(self, upstream):
        self.upstream = upstream
        headers = {k: v for k, v in upstream.headers.items() if k in FORWARDED}
        super().__init__(upstream.aiter_raw(), upstream.status_code, headers)

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            await self.upstream.aclose()


async def forward(request: Request, data=None, *, upload=False):
    server = request.app.state.server
    if server.worker and not server.worker.running:
        raise HTTPException(503, "采集服务不可用，请检查本机数据服务")
    origin = f"http://127.0.0.1:{server.sensor_port}"
    path = request.url.path.removeprefix(SENSORS)
    url = httpx.URL(origin + path, query=request.scope["query_string"] or None)
    client = request.app.state.client
    try:
        headers = {"Origin": origin}
        if upload:
            headers["Content-Length"] = request.headers["content-length"]
            outgoing = client.build_request("POST", url, content=request.stream(), headers=headers, timeout=60)
        else:
            outgoing = client.build_request(request.method, url, json=data, headers=headers)
        upstream = await client.send(outgoing, stream=True)
    except ValueError:
        raise HTTPException(400, "无效采集请求") from None
    except httpx.HTTPError:
        raise HTTPException(503, "采集服务不可用，请检查本机数据服务") from None
    return SensorStream(upstream)


@router.post("/resources/upload")
async def upload(request: Request):
    return await forward(request, upload=True)


async def read_sensor(request: Request):
    return await forward(request)


async def capture_data(request: Request):
    try:
        return json_body(request, sensor_body)
    except ValueError:
        raise HTTPException(400, "无效采集请求") from None


async def write_sensor(request: Request, data=Depends(capture_data)):
    return await forward(request, data)


for path in SENSOR_READS:
    router.add_api_route(path, read_sensor)
for path in SENSOR_WRITES:
    router.add_api_route(path, write_sensor, methods=["POST"])


@router.post("/rtc")
async def preview(request: Request, data=Depends(capture_data)):
    peer = request.app.state.server.session.conn
    if not peer or not peer.is_connected:
        raise HTTPException(409, "浏览器未连接")
    data.update(robot=peer.ip, local=peer.source)
    return await forward(request, data)


@router.post("/slam")
def slam(request: Request):
    from communication.webrtc.browser_rtc import network
    server = request.app.state.server
    try:
        command = json_body(request, SlamCommand)
    except ValueError:
        raise HTTPException(409, "无效建图请求") from None
    try:
        # Only start conflicts with a separate sensor preview. Status and stop
        # travel on the existing robot connection even if the worker is down.
        if command.action == "start":
            if server.worker and not server.worker.running:
                raise HTTPException(503, "采集服务不可用")
            network(server.sensor_port, check_idle=True)
        return server.session.map_action(**command.model_dump())
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(409, str(exc)[:120]) from None
    except (OSError, KeyError):
        raise HTTPException(503, "采集服务不可用") from None
