"""Dashboard data management. Only explicit recording IDs, never client paths."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from threading import Lock
from typing import Literal

from fastapi.responses import StreamingResponse
from fastapi import APIRouter, HTTPException, Request
from communication.http.local_http import json_body
from pydantic import BaseModel, ConfigDict, Field
from runtime.config.runtime_config import ROOT
from data.library.resource_store import roots
from data.library.bags import transfer_receipt
from mapping.capture.as2_slam import RECORD

if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))
from scripts.data import as2_storage as storage
from data.library.storage_link import StorageBusy, transport

router = APIRouter(prefix="/api/storage")
transfer = Lock()


def replicas():
    # The catalog can also point to a user-selected storage disk.
    found = dict(storage.copies(storage.ARCHIVE))
    for base in roots():
        for child in (base / "orin-backups").glob("*"):
            if child.is_dir() and not child.is_symlink():
                found.setdefault(child.name, child)
        for child in (base / "recordings").glob("rosbag2_as2_*"):
            if child.is_dir() and not child.is_symlink():
                found.setdefault(child.name[len("rosbag2_as2_"):], child)
        for marker in (base / "recordings").glob("*/transfer.json"):
            try:
                data = json.loads(marker.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("remote"), str):
                    found.setdefault(data["remote"], marker.parent)
            except (ValueError, OSError):
                continue
    return found


def local_size(folder):
    return sum((Path(base) / name).stat().st_size for base, _, files in os.walk(folder)
               for name in files if not (Path(base) / name).is_symlink())


def computer():
    base = roots()[0]
    disk = shutil.disk_usage(base)
    groups = {}
    rows = []
    details = {}
    for name in ("recordings", "maps", "indexes", "simulations", "orin-backups"):
        parent = base / name
        if not parent.is_dir() or parent.is_symlink():
            continue
        if name != "recordings":
            groups[name] = local_size(parent)
            continue
        for folder in parent.iterdir():
            if folder.is_dir() and not folder.is_symlink():
                rows.append([local_size(folder), folder.name, "LOCAL"])
                details[folder.name] = storage.agent.details(folder)
    downloads = {p.name: local_size(p) for p in (base / "orin-backups").glob("*")
                 if p.is_dir() and not p.is_symlink()}
    return dict(total=disk.total, free=disk.free, rows=sorted(rows, reverse=True), downloads=downloads,
                groups=groups, details=details, location=str(base))


def with_copies(data):
    copies = replicas()
    for _, key, _ in data["rows"]:
        if key in copies:
            data["details"][key]["copy"] = str(copies[key])
    return data


def progressive_scan(request):
    """Publish disk usage before running du and inspecting recording metadata."""
    from app.dashboard.orin_session import OrinSession
    from runtime.config.as2_target import current

    owner = request.app.state.server.session
    peer = owner.conn
    reader = getattr(owner, "orin_reader", None)
    shared = reader[1] if peer is not None and reader and reader[0] is peer else None

    def packet(data):
        if owner.conn is not peer or (peer is not None and not peer.is_connected):
            raise ConnectionError("AS2 changed")
        return json.dumps(data) + "\n"

    def inspect(session, channel):
        def read(source):
            # A failed inventory must not terminate the shared bash -e session.
            lines = session.run("nice -n 19 ionice -c3 python3 -IB - <<'PY' || true\n" + source + "\nPY")
            if len(lines) != 1:
                raise ValueError("Invalid storage response")
            return json.loads(lines[0])

        root = "Path.home() / 'as2_platform'"
        disk = read("import json, shutil\nfrom pathlib import Path\n"
                    f"d = shutil.disk_usage({root})\nprint(json.dumps(dict(total=d.total, free=d.free)))")
        yield packet(dict(**disk, channel=channel))
        source = Path(storage.agent.__file__).read_text(encoding="utf8")
        data = read(source + f"\nprint(json.dumps(worker({root}, 'overview')))")
        if channel == "wireless":
            data["identity"] = session.target.identity
        yield packet(dict(with_copies(data), channel=channel))

    try:
        if shared is not None:
            if current(peer) != shared.target:
                raise ConnectionError("AS2 target changed")
            stream = inspect(shared, "wireless")
            try:
                capacity = next(stream)
            except ConnectionError:
                if owner.conn is not peer or not peer.is_connected or shared.target.name != "default":
                    raise
            else:
                yield capacity
                yield from stream
                return
        with transport(request) as (remote, channel):
            if channel == "rtc":
                yield packet(dict(with_copies(remote("overview")), channel=channel))
            else:
                session = OrinSession(None, command=[*storage.ssh()[:-1], "bash -se"])
                try:
                    yield from inspect(session, "ssh")
                finally:
                    session.close()
    except StorageBusy as exc:
        yield json.dumps({"error": str(exc)}) + "\n"
    except (OSError, ValueError, subprocess.SubprocessError, SystemExit):
        yield json.dumps({"error": "机载存储读取失败，请检查 AS2 连接后刷新"}) + "\n"


class ScanOptions(BaseModel):
    progress: bool = False


@router.post("/scan/{source}")
def scan(source: Literal["local", "orin"], request: Request):
    try:
        if source == "local":
            return computer()
        if request.state.body and json_body(request, ScanOptions).progress:
            return StreamingResponse(progressive_scan(request), media_type="application/x-ndjson")
        with transport(request) as (remote, channel):
            data = remote("overview")
            data["channel"] = channel
        return with_copies(data)
    except StorageBusy as exc:
        raise HTTPException(409, str(exc)) from exc
    except (OSError, ValueError, subprocess.SubprocessError, SystemExit) as exc:
        message = "请连接 AS2 并检查机载存储服务，或接入网线" if source == "orin" else "本机资源目录不可用"
        raise HTTPException(503, message) from exc


class Recording(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel: Literal["rtc", "ssh", "wireless"] | None = None
    identity: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    key: str = Field(pattern=r"^(record|paced|capture|static)-[A-Za-z0-9_-]+$", max_length=128)


@router.post("/recording/{action}")
def recording(action: Literal["verify", "backup", "sync", "lookup"], request: Request):
    try:
        body = json_body(request, Recording)
    except ValueError:
        raise HTTPException(400, "无效录包编号") from None
    if not transfer.acquire(blocking=False):
        raise HTTPException(409, "已有备份或校验任务正在进行")
    try:
        key = body.key
        target = replicas().get(key)
        if action in ("lookup", "sync"):
            if not RECORD.fullmatch(key):
                raise HTTPException(400, "无效采集任务")
            dataset = target.name if target and transfer_receipt(target)[0] == key else None
            if action == "lookup":
                return dict(dataset=dataset)
            owner = request.app.state.server.session
            peer, slam = owner.conn, owner.slam
            state = slam.action("status") if slam else {}
            if (not peer or not peer.is_connected or not slam or slam.conn is not peer
                    or state.get("job") != key or (state.get("phase") == "failed" and not state.get("rawBytes"))
                    or state.get("phase") not in ("recorded", "synced", "retry", "failed")):
                raise HTTPException(409, "采集任务已变化，请刷新后重试")
            if dataset:
                return dict(dataset=dataset)
            reader = getattr(owner, "orin_reader", None)
            if reader and reader[0] is peer:
                body.channel, body.identity = "wireless", reader[1].target.identity
            else:
                body.channel, body.identity = None, None
        if action in ("backup", "sync") and target:
            raise HTTPException(409, "发现已有副本，请刷新后校验")
        if action == "verify" and not target:
            raise HTTPException(409, "未找到本机副本，请刷新列表")
        with transport(request, body.channel, identity=body.identity) as (remote, _):
            if action == "sync" and (owner.conn is not peer or not peer.is_connected):
                raise HTTPException(409, "AS2 连接已变化，请重试")
            if action in ("backup", "sync"):
                base = roots()[0]
                if remote("bytes", key) > shutil.disk_usage(base).free:
                    raise HTTPException(409, "本机资源盘空间不足，请更换存储目录")
            hashes = remote("manifest", key)
            if action in ("backup", "sync"):
                # Standard ROS bags enter the existing resource catalog. Other formats retain every original file.
                bag = "metadata.yaml" in hashes and any(n.endswith(".db3") for n in hashes) and all(
                    n == "metadata.yaml" or n.endswith(".db3") for n in hashes)
                target = base / "recordings" / ("rosbag2_as2_" + key) if bag else base / "orin-backups" / key
                receipt = bool(bag and RECORD.fullmatch(key) and all(
                    name == "metadata.yaml" or re.fullmatch(key + r"_[0-9]+\.db3", name) for name in hashes))
                if action == "sync" and not receipt:
                    raise HTTPException(409, "原始录包分片与采集任务不匹配")
                storage.backup(key, target, hashes, fetch=remote, receipt=receipt)
            else:
                storage.verify(target, hashes)
        if action == "sync":
            if transfer_receipt(target)[0] != key:
                raise HTTPException(409, "录包已下载，请在数据管理中核对元数据")
            slam.recording_synced(key)
            return dict(dataset=target.name)
        return dict(copy=str(target), files=len(hashes))
    except (OSError, ValueError, subprocess.SubprocessError, SystemExit) as exc:
        raise HTTPException(409, "未能完成传输或校验，请检查连接、可用空间及录包状态") from exc
    finally:
        transfer.release()


class SelectedRecording(Recording):
    version: str = Field(pattern=r"^[0-9a-f]{64}$")
    confirm: Literal["permanently-delete-onboard"]


@router.post("/delete-selected")
def delete_selected(request: Request):
    try:
        item = json_body(request, SelectedRecording)
    except ValueError:
        raise HTTPException(400, "请重新选择并确认机载录包") from None
    if not transfer.acquire(blocking=False):
        raise HTTPException(409, "请等待当前操作完成")
    try:
        with transport(request, item.channel, identity=item.identity) as (remote, _):
            return remote("delete_selected", item.key, expected=item.version)
    except (OSError, ValueError, subprocess.SubprocessError, SystemExit) as exc:
        raise HTTPException(409, "无法确认删除结果，请刷新并检查录包是否在用或已变化") from exc
    finally:
        transfer.release()
