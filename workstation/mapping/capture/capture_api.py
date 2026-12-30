"""Local RGB archives, orthophotos and live desktop and Quest cloud streams."""
import json
import re

from fastapi import APIRouter, HTTPException, WebSocket
from starlette.responses import FileResponse, JSONResponse, Response

router = APIRouter()


@router.get("/api/capture/livo")
def rgb_archives():
    from mapping.capture.rgb_stream import archives
    return JSONResponse(archives(), headers={"Cache-Control": "no-store"})


@router.get("/api/capture/livo/{key}")
def rgb_index(key: str):
    from mapping.capture.rgb_stream import metadata
    from runtime.config.runtime_config import MAPS

    try:
        if re.fullmatch(r"pcd-[a-f0-9]{64}", key):
            poses = MAPS / (key + ".poses.json")
            if poses.is_symlink():
                raise ValueError
            doc = json.loads(poses.read_bytes())
            if doc["pcd_sha256"] != key[4:]:
                raise ValueError
            key = doc["job"]
        return JSONResponse(metadata(key), headers={"Cache-Control": "no-store"})
    except (KeyError, ValueError, OSError):
        raise HTTPException(404) from None


@router.get("/api/capture/livo/{job}/{seq}")
def rgb_frame(job: str, seq: int):
    from mapping.capture.rgb_stream import read_frame, metadata

    try:
        info = metadata(job)
        if seq > info["rgbReceived"]:
            return Response(status_code=204, headers={"Cache-Control": "no-store"})
        frame = read_frame(job, seq)
    except (KeyError, ValueError, OSError):
        raise HTTPException(409, "真彩帧不完整或校验失败") from None
    return Response(frame, media_type="application/octet-stream", headers={"Cache-Control": "no-store"})


@router.get("/api/capture/rgb/{name}")
def rgb_replay(name: str):
    """Local replay artifacts exported by simulation/fastlivo2/rgb.py."""
    from runtime.config.runtime_config import RESOURCE_HOME

    if not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
        raise HTTPException(404)
    path = RESOURCE_HOME / "indexes" / "fastlivo2" / (name + ".rgb")
    if path.is_symlink() or not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="application/octet-stream", headers={"Cache-Control": "no-store"})


@router.get("/api/orthophoto/{version}")
def orthophoto(version: str):
    """Optional full-extent preview, keyed by the ROS grid fingerprint."""
    from runtime.config.runtime_config import RESOURCE_HOME

    if not re.fullmatch("[a-f0-9]{64}", version):
        raise HTTPException(404)
    path = RESOURCE_HOME / "indexes" / "orthophotos" / (version + ".png")
    if path.is_symlink() or not path.is_file():
        return Response(status_code=204)
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "no-store"})


@router.websocket("/api/capture/cloud")
async def capture_cloud(ws: WebSocket):
    from mapping.capture.live_cloud import cloud_stream
    await cloud_stream(ws)


@router.websocket("/api/vr/cloud")
async def vr_cloud(ws: WebSocket):
    # Loopback rejects WebSocket query strings. Use a fixed, same-origin route.
    from mapping.capture.live_cloud import cloud_stream
    await cloud_stream(ws, quest=True)
