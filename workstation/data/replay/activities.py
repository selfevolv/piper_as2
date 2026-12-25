"""Small operating-session summaries, independent of optional full recordings."""
from contextlib import contextmanager
from datetime import datetime
import json
import logging
import sqlite3
import time
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from data.library.resource_store import database, dump


class Model(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False, extra="forbid")


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100, pattern=r"^[^\x00-\x1f]+$")]
SceneId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Measure = Annotated[float, Field(ge=0, le=1e9)]
Coord = Annotated[float, Field(ge=-1e7, le=1e7)]


class Session(Model):
    mode: Literal["manual", "mapping"]
    origin: Literal["real", "sim"]
    created: int = Field(ge=0, le=253402214400000)
    seconds: Measure
    status: Literal["completed", "cancelled", "interrupted", "failed"]
    message: str = Field(default="", max_length=200)
    sceneId: SceneId | None = None
    scene: Name | None = None
    sceneVersion: Digest | None = None
    source: str | None = Field(default=None, pattern=r"^sim-[0-9a-f]{32}$")
    version: Digest | None = None
    frame: Literal["map"] | None = None
    resolution: Measure | None = None
    algorithm: Name | None = None
    speedMax: Measure | None = None
    contacts: int | None = Field(default=None, ge=0, le=10**12)
    travel: Measure | None = None
    uncertaintyMax: Measure | None = None
    track: list[tuple[Coord, Coord]] | None = Field(default=None, max_length=128)


class Record(Model):
    op: Literal["record"]
    item: Session


class Edit(Model):
    op: Literal["rename", "trash", "restore", "purge", "classify"]
    ids: list[Annotated[str, Field(pattern=r"^act-[0-9a-f]{32}$")]] = Field(min_length=1, max_length=4096)
    name: Name | None = None
    confirm: list[str] | None = None
    sceneId: SceneId | Literal[""] | None = None
    scene: Name | Literal[""] | None = None
    origin: Literal["real", "sim", "unknown"] | None = None


Command = Annotated[Record | Edit, Field(discriminator="op")]


@contextmanager
def transaction(write=False):
    try:
        with database() as db:
            db.execute("CREATE TABLE IF NOT EXISTS activities(id TEXT PRIMARY KEY, doc BLOB NOT NULL)")
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
    except sqlite3.Error as exc:
        raise OSError("运行记录读写失败") from exc


def read():
    with transaction() as db:
        return dict(items=[json.loads(raw) for raw, in db.execute("SELECT doc FROM activities ORDER BY rowid DESC")])


def insert(db, key, title, data):
    start = datetime.fromtimestamp(data["created"] / 1000)
    doc = dict(data, id="act-" + key, type="activity", name=f"{title} {start:%Y-%m-%d %H:%M:%S}", deleted=0,
               sceneLocked=bool(data.get("sceneId")), originLocked=data["origin"] != "unknown")
    db.execute("INSERT OR IGNORE INTO activities VALUES(?,?)", (doc["id"], dump(doc)))
    return doc


def record_mapping(job):
    """Only the terminal mapping job publishes a summary. Never interrupt map publication."""
    if job.get("phase") not in ("saved", "cancelled", "error"):
        return
    try:
        start = datetime.fromisoformat(job["started_at"])
        finish = datetime.fromisoformat(job["finished_at"])
        status = {"saved": "completed", "error": "failed", "cancelled": "cancelled"}[job["phase"]]
        data = {k: job[k] for k in ("frames", "points", "message", "sceneId", "sceneVersion", "algorithm",
                                     "params", "version", "frame") if job.get(k) is not None}
        source = job.get("dataset") or job.get("source")
        if source and source != "onboard":
            data["source"] = source
        if status == "completed":
            data["mapId"] = job["id"]
        if data.get("sceneId"):
            data["scene"] = job.get("sceneName") or data["sceneId"]
        if job.get("resolution"):
            data["params"] = dict(data.get("params", {}), resolution=job["resolution"])
        survey = job.get("mode") == "survey"
        data.update(mode="mapping", created=int(start.timestamp()*1000), seconds=max(0, (finish-start).total_seconds()),
                    status=status, origin="real", originNote="机载原厂去畸变点云 · RTAB-Map" if survey else "机载录制建图")
        with transaction(True) as db:
            insert(db, job["id"], "地图续建" if survey else "机载建图", data)
    except Exception:
        logging.exception("Could not append mapping summary")


def record(db, item):
    data = item.model_dump(exclude_none=True)
    if item.origin == "real":
        if data.keys() - {"mode", "origin", "created", "seconds", "status", "message"} or item.mode != "manual":
            raise ValueError("真机遥控不提供仿真指标")
        title = "真机遥操作"
        data["originNote"] = "真机遥控会话，仅记录指令回执"
    else:
        if not item.sceneId or not item.scene:
            raise ValueError("仿真记录缺少场景")
        if bool(item.version) != bool(item.frame) or (item.track and not item.version):
            raise ValueError("轨迹缺少地图版本或坐标系")
        title = "仿真遥操作" if item.mode == "manual" else "仿真建图"
        data["originNote"] = "仿真实例反馈"
        if item.version:
            data["mapId"] = "slam-" + item.version
        if item.mode != "mapping":
            data.pop("algorithm", None)
        if item.resolution is not None:
            data["params"] = {"resolution": data.pop("resolution")}
    return insert(db, uuid4().hex, title, data)


def change(command):
    with transaction(True) as db:
        if isinstance(command, Record):
            return record(db, command.item)
        op = command.op
        if len(set(command.ids)) != len(command.ids):
            raise ValueError("重复的运行记录")
        if op == "purge" and command.confirm != command.ids:
            raise ValueError("请确认要永久删除的运行记录")
        if op == "rename" and (len(command.ids) != 1 or not command.name):
            raise ValueError("请选择一项运行记录并填写名称")
        if op == "classify" and bool(command.sceneId) != bool(command.scene):
            raise ValueError("场景编号与名称不匹配")
        for key in command.ids:
            row = db.execute("SELECT doc FROM activities WHERE id=?", (key,)).fetchone()
            item = json.loads(row[0]) if row else None
            if not item or bool(item["deleted"]) != (op in ("restore", "purge")):
                raise ValueError("运行记录已变化，请刷新")
            if op == "purge":
                db.execute("DELETE FROM activities WHERE id=?", (key,))
                continue
            if op == "rename":
                item["name"] = command.name
            elif op == "classify":
                if command.sceneId is not None and not item["sceneLocked"]:
                    item.update(sceneId=command.sceneId, scene=command.scene or "")
                if command.origin and not item["originLocked"]:
                    item.update(origin=command.origin, originNote="人工标注" if command.origin != "unknown" else "未标明")
            else:
                item["deleted"] = int(time.time()*1000) if op == "trash" else 0
            db.execute("UPDATE activities SET doc=? WHERE id=?", (dump(item), key))
        return {}
