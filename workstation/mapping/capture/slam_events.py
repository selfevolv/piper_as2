"""Standalone sensor events. The dashboard opens the connection and owns SLAM."""
import asyncio
import json
from time import monotonic
from typing import Literal

from communication.http.local_http import json_body
from pydantic import BaseModel, Field
from starlette.responses import JSONResponse
from starlette.websockets import WebSocketDisconnect
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException


class SlamCommand(BaseModel):
    action: Literal["start", "stop", "sync", "status"]
    duration: int = Field(default=0, ge=0)
    build: bool = True
    cleanPreview: bool = True


class Event(SlamCommand):
    deadline: float


class Standalone:
    """One in-flight action, never queued or retried, tied to one socket."""
    socket = pending = None

    async def listen(self, ws):
        if self.socket or ws.headers.get("x-as2-dashboard") != "1":
            return await ws.close(1008)
        self.socket = ws
        try:
            await ws.accept()
            async for reply in ws.iter_json():
                if not self.pending or self.pending.done():
                    return await ws.close(1008)
                self.pending.set_result(JSONResponse(reply["data"], reply["status"]))
        finally:
            self.socket = None
            if self.pending and not self.pending.done():
                self.pending.set_result(JSONResponse({"error": "控制连接已断开"}, 503))

    async def submit(self, request):
        try:
            command = json_body(request, SlamCommand)
        except ValueError:
            return JSONResponse({"error": "无效建图请求"}, 409)
        ws = self.socket
        if not ws:
            return JSONResponse(dict(phase="offline", error="请先在工作台顶部连接 AS2"))
        if self.pending:
            return JSONResponse({"error": "建图请求处理中"}, 409)
        server = request.app.state.server
        with server.center.state_lock:
            if command.action == "start" and server.center.state["source"]:
                return JSONResponse({"error": "请先停止实时预览"}, 409)
        self.pending = asyncio.get_running_loop().create_future()
        try:
            await ws.send_json(dict(**command.model_dump(), deadline=monotonic() + 2))
            return await asyncio.wait_for(self.pending, 3)
        except (WebSocketDisconnect, OSError, asyncio.TimeoutError):
            return JSONResponse({"error": "控制连接已断开"}, 503)
        finally:
            expired = self.pending.cancelled() or not self.pending.done()
            try:
                if expired and self.socket is ws:
                    await ws.close()
            finally:
                self.pending = None


async def receive_events(server):
    session = server.session
    addr = f"127.0.0.1:{server.sensor_port}"
    while True:
        await asyncio.sleep(.25)
        owner = session.conn
        if not owner or not session.control or (server.worker and not server.worker.running):
            continue
        try:
            async with connect(f"ws://{addr}/slam-events", origin=f"http://{addr}", proxy=None,
                               additional_headers={"X-AS2-Dashboard": "1"}, max_size=1024,
                               open_timeout=1, close_timeout=.5) as ws:
                while session.conn is owner and session.control:
                    try:
                        raw = await asyncio.wait_for(ws.recv(), .5)
                    except asyncio.TimeoutError:
                        continue
                    event = Event.model_validate_json(raw, strict=True)
                    try:
                        data = await asyncio.to_thread(session.map_action, event.action,
                                                       duration=event.duration, build=event.build, cleanPreview=event.cleanPreview,
                                                       owner=owner, deadline=event.deadline)
                        reply = dict(status=200, data=data)
                    except (RuntimeError, ValueError) as exc:
                        reply = dict(status=409, data={"error": str(exc)[:120]})
                    await ws.send(json.dumps(reply))
        except (OSError, ValueError, WebSocketException, asyncio.TimeoutError):
            continue
