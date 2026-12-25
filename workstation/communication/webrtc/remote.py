"""Single-socket AS2 cloud negotiation. Only TURN credentials reach the browser."""
import asyncio
import json
from typing import Literal

from pydantic import BaseModel, Field, SecretStr, ValidationError
from starlette.websockets import WebSocketDisconnect
from unitree_webrtc_connect.encryption import rsa_load_public_key
from unitree_webrtc_connect.unitree_auth import send_sdp_to_remote_peer
from unitree_webrtc_connect.unitree_cloud import UnitreeCloud, UnitreeCloudError
from unitree_webrtc_connect.util import fetch_turn_server_info

from communication.webrtc.lan import InputError, SERIAL


class Login(BaseModel, strict=True, extra="forbid"):
    mode: Literal["STA-T"]
    region: Literal["global", "cn"]
    email: str = Field(min_length=3, max_length=254)
    password: SecretStr = Field(min_length=1, max_length=512)


def sign_in(cloud, login):
    if not cloud.login_email(login.email, login.password.get_secret_value()):
        raise InputError("登录失败，请检查账号和服务区域")


def devices(cloud):
    return [{"sn": d.sn, "name": d.alias or "AS2", "online": d.online}
            for d in cloud.list_devices()
            if str(d.series).upper() in ("AS2", "A2") and SERIAL.fullmatch(d.sn or "")]


def prepare(cloud, sn):
    key = rsa_load_public_key(cloud.get_pub_key())
    turn = fetch_turn_server_info(sn, cloud.access_token, key, region=cloud.region, device_type="As2")
    if not isinstance(turn, dict) or not all(turn.get(k) for k in ("realm", "user", "passwd")):
        raise InputError("无法获取中继服务，请检查账号授权和设备状态")
    return key, turn


def exchange(cloud, sn, key, turn, sdp):
    offer = dict(id="", type="offer", sdp=sdp, token=cloud.access_token, turnserver=turn)
    raw = send_sdp_to_remote_peer(sn, json.dumps(offer), cloud.access_token, key,
                                  region=cloud.region, device_type="As2")
    reply = json.loads(raw).get("sdp")
    if reply == "reject":
        raise InputError("设备拒绝连接，请确认是否已有其他控制端")
    if not isinstance(reply, str) or not reply.startswith("v=0") or "m=application " not in reply:
        raise InputError("远程设备未返回有效的数据通道")
    return dict(ip="", serial=sn, mode="STA-T", answer=dict(type="answer", sdp=reply))


async def negotiate(ws, data, check_owner, *, expected_serial=None):
    stage = "登录宇树账号"
    try:
        progress = data.pop("progress", False) is True
        if data == {"mode": "STA-T", "configured": True}:
            from runtime.config.as2_config import cloud_account
            account = cloud_account()
            if not account:
                raise InputError("本机未配置宇树账号，请填写 .env 或使用临时账号")
            data.update(account)
            del account
            del data["configured"]
        try:
            login = Login.model_validate(data)
        finally:
            data.clear()
        cloud = UnitreeCloud(region=login.region, device_type="As2")
        await asyncio.wait_for(asyncio.to_thread(sign_in, cloud, login), 30)
        del login
        check_owner()
        stage = "获取设备列表"
        if progress:
            await ws.send_json({"stage":"devices"})
        choices = await asyncio.wait_for(asyncio.to_thread(devices, cloud), 30)
        check_owner()
        if not choices:
            raise InputError("该账号没有绑定 AS2，请检查服务区域和设备绑定")
        await ws.send_json({"devices": choices})
        stage = "选择设备"
        selection = await asyncio.wait_for(ws.receive_json(), 120)
        check_owner()
        sn = selection.get("serial") if isinstance(selection, dict) else None
        if not any(d["sn"] == sn for d in choices):
            raise InputError("请选择当前账号绑定的 AS2")
        if expected_serial and sn != expected_serial:
            raise InputError("其他页面已连接另一台 AS2，请选择同一设备")
        stage = "获取中继服务"
        key, turn = await asyncio.wait_for(asyncio.to_thread(prepare, cloud, sn), 25)
        check_owner()
        await ws.send_json({"iceServer": dict(urls=turn["realm"], username=turn["user"], credential=turn["passwd"])})
        stage = "WebRTC 收集 ICE 候选"
        message = await asyncio.wait_for(ws.receive_json(), 20)
        check_owner()
        sdp = message.get("sdp") if isinstance(message, dict) else None
        if not isinstance(sdp, str) or not sdp.startswith("v=0") or "m=application " not in sdp:
            raise InputError("缺少 WebRTC 数据通道")
        stage = "WebRTC 交换会话描述"
        return await asyncio.wait_for(asyncio.to_thread(exchange, cloud, sn, key, turn, sdp), 20)
    except (InputError, WebSocketDisconnect):
        raise
    except ValidationError:
        raise InputError("请输入宇树账号邮箱、密码和服务区域") from None
    except asyncio.TimeoutError:
        raise InputError(stage + "超时，请重试") from None
    except UnitreeCloudError as exc:
        if exc.code == 1000:
            raise InputError("AS2 当前离线，请检查设备网络") from None
        raise InputError(f"{stage}失败，请检查区域和账号权限（{exc.code}）") from None
    except Exception:
        raise InputError(stage + "失败，请检查网络和设备状态") from None
