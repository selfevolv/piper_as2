"""Short-lived AS2 camera session and current-user face templates."""
import asyncio
from contextlib import suppress
from datetime import datetime, timezone
import json
from pathlib import Path
from uuid import UUID, uuid4

import numpy as np
from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from starlette.websockets import WebSocketState

from scripts.deployment.orin_sudo import _dpapi

router = APIRouter(prefix="/api/faces")
LIBRARY = Path.home() / ".config/as2/faces"


@router.get("")
def people():
    records = []
    try:
        for path in LIBRARY.glob("*.face"):
            data = json.loads(_dpapi(path.read_bytes(), protect=False))
            records.append({k: data[k] for k in ("id", "created", "name", "samples", "checks", "mean")})
    except (KeyError, OSError, ValueError):
        raise HTTPException(500, "当前 Windows 用户无法读取人脸库") from None
    return sorted(records, key=lambda r: r["created"], reverse=True)


@router.delete("/{person}")
def remove(person: UUID, request: Request):
    if request.headers.get("origin") != "http://" + request.headers["host"]:
        raise HTTPException(403, "请在本机工作台删除")
    try:
        (LIBRARY / f"{person}.face").unlink()
    except FileNotFoundError:
        raise HTTPException(404, "记录已不存在") from None
    except OSError:
        raise HTTPException(500, "无法删除人脸记录") from None
    return {"deleted": True}


def store(record):
    LIBRARY.mkdir(parents=True, exist_ok=True)
    private = _dpapi(json.dumps(record).encode(), protect=True)
    path = LIBRARY / (record["id"] + ".face")
    temp = path.with_suffix(".tmp")
    try:
        temp.write_bytes(private)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


class Enrollment:
    def __init__(self):
        self.phase = "preview"
        self.guide = None
        self.total = np.zeros(512)
        self.samples = self.checks = 0
        self.mean = self.low = self.high = None

    def observe(self, frame):
        faces = frame["faces"]
        vectors = [face.pop("embedding", None) for face in faces]
        similarity = None
        if len(vectors) == 1 and vectors[0] is not None:
            v = np.asarray(vectors[0])
            if v.shape != (512,) or not np.isfinite(v).all():
                raise ValueError("人脸特征格式异常")
            if self.phase == "capture":
                pose = faces[0].get("direction")
                if self.guide != "front" or pose == "front":
                    self.total += v
                    self.samples += 1
                if pose == self.guide:
                    if pose == "right":
                        self.freeze()
                    else:
                        self.guide = "left" if pose == "front" else "right"
            elif self.phase == "verify":
                similarity = float(np.clip(self.total @ v, -1, 1))
                self.checks += 1
                if self.checks == 1:
                    self.low = self.high = self.mean = similarity
                else:
                    self.low = min(self.low, similarity)
                    self.high = max(self.high, similarity)
                    self.mean += (similarity - self.mean) / self.checks
        return dict(**frame, phase=self.phase, guide=self.guide, samples=self.samples, checks=self.checks,
                    similarity=similarity, mean=self.mean, min=self.low, max=self.high)

    def freeze(self):
        self.total /= np.linalg.norm(self.total)
        self.phase = "verify"
        self.guide = None

    def command(self, msg):
        action = msg.get("action")
        if action == "reset":
            self.__init__()
        elif action == "capture" and self.phase == "preview":
            self.phase = "capture"
            self.guide = "front"
        elif action == "verify" and self.phase == "capture" and np.linalg.norm(self.total):
            self.freeze()
        elif action == "save" and self.phase == "verify" and self.checks:
            name = msg.get("name")
            if not isinstance(name, str) or not 1 <= len(name.strip()) <= 64:
                raise ValueError("请输入 1 至 64 个字符的姓名")
            return dict(id=str(uuid4()), name=name.strip(), created=datetime.now(timezone.utc).isoformat(),
                        model="buffalo_l/w600k_r50", embedding=self.total.tolist(),
                        samples=self.samples, checks=self.checks, mean=self.mean)
        else:
            raise ValueError("请检查当前录入阶段和有效帧数")


def analyze(jpeg, extract):
    try:
        from perception.camera.face_inference import observe
        return observe(jpeg, extract)
    except ValueError:
        raise
    except ImportError as exc:
        raise ValueError("请安装工作台 WebRTC 环境的人脸推理依赖") from exc
    except Exception as exc:
        raise ValueError("本机人脸分析失败，请检查 buffalo_l 模型及运行环境") from exc


@router.websocket("/enroll")
async def enroll(ws: WebSocket):
    await ws.accept()
    owner = ws.app.state.server.session
    peer = owner.conn
    state = Enrollment()
    try:
        tab = await ws.receive_text()
        local = tab == "local-camera"
        while True:
            packet = await ws.receive()
            if packet["type"] == "websocket.disconnect":
                return
            if not local and (not peer or owner.conn is not peer or not peer.is_connected or tab not in owner.tabs):
                raise ValueError("请在当前标签页连接 AS2 后重新打开相机")
            if packet.get("bytes") is not None:
                data = await asyncio.to_thread(analyze, packet["bytes"], state.phase != "preview")
                await ws.send_json(state.observe(data))
                continue
            msg = json.loads(packet["text"])
            if not isinstance(msg, dict):
                raise ValueError("无效录入请求")
            try:
                record = state.command(msg)
                if record:
                    await asyncio.to_thread(store, record)
                    await ws.send_json({"saved": True})
                    return
                await ws.send_json(state.observe({"faces": []}))
            except ValueError as exc:
                await ws.send_json({"error": str(exc)})
            except OSError:
                await ws.send_json({"error": "无法加密保存，请检查 Windows 账户与目录权限"})
    except WebSocketDisconnect:
        pass
    except ValueError as exc:
        await ws.send_json({"fatal": str(exc)})
    finally:
        if ws.application_state == WebSocketState.CONNECTED:
            with suppress(WebSocketDisconnect):
                await ws.close()
