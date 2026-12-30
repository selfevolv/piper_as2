"""Dashboard connection settings, SSH enrollment and the paired SSH stream."""
from functools import partial
from ipaddress import IPv4Address
from typing import Literal

import anyio
from fastapi import APIRouter, HTTPException, Request, WebSocket
from pydantic import BaseModel, ConfigDict

from communication.http.local_http import json_body

router = APIRouter()


class LanAddress(BaseModel, extra="forbid"):
    previous: str
    address: str
    source: str


@router.post("/api/lan-address")
async def lan_address(request: Request):
    from runtime.config.as2_config import update_address
    server = request.app.state.server
    if server.session.conn or server.diagnostics.conn:
        raise HTTPException(409, "请先断开当前设备")
    try:
        data = json_body(request, LanAddress)
        update_address(data.previous, data.address, data.source)
    except (ValueError, OSError):
        raise HTTPException(400, "请核对局域网 IPv4、本机地址及本机配对配置") from None
    server.default_ip, server.source = data.address, data.source
    return {"ip": data.address}


class SshSetup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["status", "create", "change", "test", "pair", "wireless", "wired", "enroll", "accept",
                    "review", "approve"]
    code: str = ""
    confirmation: str = ""
    approval: str = ""
    identity: str = ""
    previous: str = ""
    public: str = ""


@router.post("/api/orin/ssh")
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
        if data.action not in ("wireless", "review", "approve"):
            return await anyio.to_thread.run_sync(partial(setup, **data.model_dump(exclude={"code", "confirmation"})))

        from communication.webrtc.ssh_relay import resolve
        from runtime.config.as2_target import current
        server = request.app.state.server
        peer = server.session.conn
        target = await resolve(peer, server.server_port)
        if server.session.conn is not peer:
            raise ValueError("AS2 连接已切换，请重新检查")
        if data.action == "review":
            from runtime.config.ssh_approval import Approval
            review = Approval(target, data.code)
            peer.ssh_approval = review
            return dict(target=target.ip or peer.serial_number, fingerprint=review.fingerprint,
                        confirmation=review.token)
        if data.action == "approve":
            review = getattr(peer, "ssh_approval", None)
            if not review or review.token != data.confirmation or review.target != target:
                raise ValueError("申请或连接已变化，请重新核对")
            peer.ssh_approval = None
            # The command targets the reviewed device even if the UI switches while it runs.
            return dict(approval=await anyio.to_thread.run_sync(review.grant))
        result = await anyio.to_thread.run_sync(partial(setup, "wireless", target=target))
        if server.session.conn is not peer or current(peer) != target:
            raise ValueError("AS2 连接已切换，请重新检查")
        return dict(result, target=target.ip or peer.serial_number)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except (OSError, SubprocessError, RuntimeError):
        raise HTTPException(400, "请检查 Windows OpenSSH、文件权限和连接状态") from None


@router.websocket("/api/ssh/stream")
async def ssh_stream(ws: WebSocket):
    from communication.webrtc.ssh_relay import handle
    await handle(ws)
