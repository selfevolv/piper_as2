"""Orin status and diagnostics over a shared session for the active device."""
from functools import partial

import anyio
from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict

from communication.http.local_http import json_body

router = APIRouter()


class OrinQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    transport: str
    view: str = "status"
    module: str | None = None
    task: str | None = None
    offset: int = 0


@router.post("/api/orin")
def orin_status(request: Request):
    from scripts.deployment.orin import query
    try:
        command = json_body(request, OrinQuery)
        return query(**command.model_dump())
    except ValueError:
        raise HTTPException(400, "Invalid Orin query") from None


@router.websocket("/api/orin")
async def orin_stream(ws: WebSocket):
    from runtime.config.as2_target import current
    from communication.webrtc.ssh_relay import resolve
    from scripts.deployment.orin import query
    from communication.orin.session import OrinSession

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
