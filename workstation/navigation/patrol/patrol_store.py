"""Map-bound patrol definitions and immutable run snapshots in the local catalog."""
from contextlib import contextmanager
import json
import sqlite3
import time
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from data.library.resource_store import database, dump

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80, pattern=r"^[^\x00-\x1f]+$")]
Key = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
Coord = Annotated[float, Field(ge=-1e7, le=1e7)]
Magnitude = Annotated[float, Field(ge=0, le=1e9)]
Counter = Annotated[int, Field(ge=0, le=10**12)]
Samples = Annotated[list[tuple[Coord, Coord]], Field(max_length=4096)]
# [elapsed seconds, linear m/s, max XY standard deviation in m, contact steps]
Telemetry = tuple[Magnitude | None, Magnitude | None, Magnitude | None, Counter | None]
VelocitySample = tuple[Magnitude, Literal["nav", "smoothed", "monitor", "actual"], Coord, Coord, Coord]
Metric = Annotated[str, Field(pattern=r"^[a-zA-Z][a-zA-Z0-9]{0,39}$")]
Kind = Literal["point", "route", "result"]


class Model(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)


class Binding(Model):
    kind: Literal["scene", "grid"]
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")
    version: str = Field(pattern=r"^[a-f0-9]{64}$")
    frame: Literal["map"]
    name: Name


class Pose(Model):
    x: Coord
    y: Coord
    yaw: float | None = Field(default=None, ge=-180, le=180)


class Position(Pose):
    name: Name


class PointEdit(Position):
    id: Key | None = None


class Point(PointEdit):
    binding: Binding


class Stop(Model):
    pointId: Key | None = None
    point: Position | None = None
    temporary: Pose | None = None
    action: Literal["arrive", "wait", "snapshot", "dwell"]


MAX_LOOPS = 8


class Route(Model):
    name: Name
    id: Key | None = None
    binding: Binding
    stops: list[Stop] = Field(min_length=2)
    loops: int = Field(ge=1, le=MAX_LOOPS)


class NearbyStop(Model):
    station: int = Field(ge=1)
    loop: int = Field(ge=1, le=MAX_LOOPS)
    goal: tuple[Coord, Coord]
    actual: tuple[Coord, Coord]
    distance: Magnitude
    reason: str


class Result(Model):
    nearby: list[NearbyStop] | None = None
    name: Name
    binding: Binding
    routeId: Key | None = None
    status: Literal["arrived", "cancelled", "blocked", "failed", "paused", "completed", "interrupted"]
    environment: Literal["real", "sim"]
    completed: int = Field(ge=0)
    total: int = Field(ge=1)
    started: int | None = Field(default=None, ge=0, le=10**15)
    duration: Magnitude | None = None
    message: str = Field(default="", max_length=500)
    track: Samples
    plan: Samples | None = None
    telemetry: list[Telemetry] | None = Field(default=None, max_length=4096)
    commands: list[VelocitySample] | None = Field(default=None, max_length=4096)
    truncated: bool | None = None
    evaluation: dict[Metric, Coord | None] | None = Field(default=None, max_length=48)
    travel: Magnitude | None = None
    speedMax: Magnitude | None = None
    uncertaintyMax: Magnitude | None = None
    contacts: Counter | None = None
    source: str | None = Field(default=None, pattern=r"^sim-[0-9a-f]{32}$")


class Change(Model):
    revision: int = Field(ge=0)


class SavePoint(Change):
    op: Literal["point"]
    item: Point


class SavePoints(Change):
    op: Literal["points"]
    binding: Binding
    points: list[PointEdit] = Field(min_length=1)


class SaveRoute(Change):
    op: Literal["route"]
    item: Route


class Delete(Change):
    op: Literal["delete"]
    kind: Kind
    id: Key


class Ref(Model):
    type: Kind
    id: Key


class Batch(Change):
    op: Literal["rename", "trash", "restore", "purge", "export"]
    rows: list[Ref] = Field(min_length=1, max_length=10000)
    name: Name | None = None


class Append(Model):
    op: Literal["result"]
    item: Result


Command = Annotated[SavePoint | SavePoints | SaveRoute | Delete | Batch | Append, Field(discriminator="op")]


@contextmanager
def transaction(write=False):
    # Use the same local home as labels and jobs, even after a recording root changes.
    try:
        with database() as db:
            db.execute("CREATE TABLE IF NOT EXISTS patrol_plan(singleton INTEGER PRIMARY KEY CHECK(singleton=1),"
                       "revision INTEGER NOT NULL, doc BLOB NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS patrol_results(id TEXT PRIMARY KEY, doc BLOB NOT NULL, track BLOB NOT NULL)")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
    except sqlite3.Error as exc:
        raise OSError("巡检数据读写失败") from exc


def plan(db):
    row = db.execute("SELECT revision,doc FROM patrol_plan").fetchone()
    return (row[0], json.loads(row[1])) if row else (0, {"point": {}, "route": {}})


def catalog(db, revision, items, deleted=False):
    def visible(rows):
        return [dict(row, deleted=row.get("deleted", 0)) if deleted else row
                for row in rows if deleted or not row.get("deleted")]

    results = (json.loads(raw) for raw, in db.execute("SELECT doc FROM patrol_results ORDER BY rowid DESC"))
    return dict(revision=revision, points=visible(items["point"].values()),
                routes=visible(items["route"].values()), results=visible(results))


def result_data(db, key, *, detail=False, deleted=False):
    query = "SELECT doc,track" if detail else "SELECT doc"
    row = db.execute(query + " FROM patrol_results WHERE id=?", (key,)).fetchone()
    if not row:
        raise ValueError("找不到任务结果")
    data = json.loads(row[0])
    if data.get("deleted") and not deleted:
        raise ValueError("任务结果已移入回收站")
    if detail:
        # Earlier runs stored a bare XY array in the track column.
        series = json.loads(row[1])
        data.update({"track": series} if isinstance(series, list) else series)
    return data


def read(key="", deleted=False):
    with transaction() as db:
        if key:
            return result_data(db, key, detail=True, deleted=deleted)
        return catalog(db, *plan(db), deleted=deleted)


def map_key(binding):
    return binding["kind"], binding["id"], binding["version"], binding["frame"]


def validate_pose(binding, pose):
    if binding["kind"] == "scene" and max(abs(pose["x"]), abs(pose["y"])) > 3000:
        raise ValueError("巡检点超出仿真坐标范围")


def save(items, kind, data, *, inline=False):
    records = items[kind]
    key = data.get("id") or uuid4().hex
    binding = data["binding"]
    target = map_key(binding)
    old = records.get(key, {})
    if data.get("id") and (not old or old.get("deleted") or map_key(old["binding"]) != target):
        raise ValueError("原资产已移除，或地图版本和坐标系不匹配")
    names = {row["name"].casefold() for row in records.values()
             if key != row["id"] and not row.get("deleted") and map_key(row["binding"]) == target}
    if data["name"].casefold() in names:
        if not inline:
            raise ValueError("当前地图已有同名的" + ("巡检点" if kind == "point" else "路线") + "，请修改名称或直接选用")
        base, suffix = data["name"][:67], 2
        while f"{base} ({suffix})".casefold() in names:
            suffix += 1
        data["name"] = f"{base} ({suffix})"
    if kind == "point":
        validate_pose(binding, data)
    else:
        for stop in data["stops"]:
            if sum(stop.get(field) is not None for field in ("pointId", "point", "temporary")) != 1:
                raise ValueError("每站需指定且仅指定一个已有点位、新建点位或临时站点")
            if (binding["kind"] == "scene") != (stop["action"] == "dwell"):
                raise ValueError("所选地图不支持此到站动作")
            new = stop.pop("point", None)
            if stop["temporary"] is not None:
                validate_pose(binding, stop["temporary"])
                del stop["pointId"]
                continue
            del stop["temporary"]
            if new:
                # Inline points are committed with their route, never left behind on failure.
                stop["pointId"] = save(items, "point", dict(new, binding=binding), inline=True)["id"]
            point = items["point"].get(stop["pointId"])
            if not point or point.get("deleted") or map_key(point["binding"]) != target:
                raise ValueError("巡检点不存在，或与路线的地图版本和坐标系不一致")
    stamp = int(time.time()*1000)
    records[key] = dict(data, id=key, created=old.get("created", old.get("updated", stamp)), updated=stamp)
    return records[key]


def validate_plan(items):
    # Check the final state of the whole selection, independent of row order.
    for group in items.values():
        names = set()
        for row in group.values():
            if not row.get("deleted"):
                label = map_key(row["binding"]), row["name"].casefold()
                if label in names:
                    raise ValueError(f"当前地图已有「{row['name']}」，请先重命名")
                names.add(label)
    for route in items["route"].values():
        for stop in route["stops"]:
            if "temporary" in stop:
                continue
            point = items["point"].get(stop["pointId"])
            if not point:
                raise ValueError(f"路线「{route['name']}」仍在引用此点，请先移除关联")
            if not route.get("deleted") and point.get("deleted"):
                raise ValueError(f"巡检点「{point['name']}」与路线「{route['name']}」关联，请一起操作")


def batch(db, items, change):
    op = change.op
    if op == "rename" and (len(change.rows) != 1 or not change.name):
        raise ValueError("请选择一个巡检项并输入新名称")
    stamp = int(time.time()*1000)
    selected = {"point": {}, "route": {}, "result": {}}
    for ref in change.rows:
        key, kind = ref.id, ref.type
        if key in selected[kind]:
            raise ValueError("巡检选择重复，请刷新")
        if kind == "result":
            row = result_data(db, key, detail=op == "export", deleted=True)
        else:
            row = items[kind].get(key)
        if not row or bool(row.get("deleted")) != (op in ("purge", "restore")):
            raise ValueError("所选巡检数据状态已变化，请刷新")
        selected[kind][key] = row
        if op == "export":
            continue
        if op == "purge":
            if kind == "result":
                db.execute("DELETE FROM patrol_results WHERE id=?", (key,))
            else:
                del items[kind][key]
            continue
        if op == "rename":
            row.setdefault("created", row.get("updated", stamp))
            row.update(name=change.name, updated=stamp)
        elif op == "trash":
            row["deleted"] = stamp
        else:
            row.pop("deleted")
        if kind == "result":
            db.execute("UPDATE patrol_results SET doc=? WHERE id=?", (dump(row), key))
    if op == "export":
        for route in selected["route"].values():
            for stop in route["stops"]:
                if "temporary" in stop:
                    continue
                key = stop["pointId"]
                selected["point"][key] = items["point"][key]
        return {"format": "as2-patrol-v1", **{k+"s": list(v.values()) for k, v in selected.items()}}
    validate_plan(items)


def append(db, items, result):
    if result.completed > result.total or (result.status in ("arrived", "completed") and result.completed != result.total):
        raise ValueError("任务进度无效")
    if result.binding.kind == "scene" and result.environment != "sim":
        raise ValueError("仿真场景只可保存仿真结果")
    route = items["route"].get(result.routeId)
    if route and map_key(route["binding"]) != map_key(result.binding.model_dump()):
        raise ValueError("执行记录与路线的地图版本不一致")
    if result.telemetry is not None and len(result.track) != len(result.telemetry):
        raise ValueError("轨迹与测量样本数量不一致")
    if result.source and result.environment != "sim":
        raise ValueError("离线路径预览不可引用仿真录制")
    # Keep large series out of catalog reads. Empty arrays and missing fields differ.
    fields = ("track", "plan", "telemetry", "commands")
    series = {key: value for key in fields if (value := getattr(result, key)) is not None}
    data = result.model_dump(exclude=set(fields), exclude_none=True)
    if result.plan:
        data["planned"] = len(result.plan)
    if result.telemetry:
        times = [s[0] for s in result.telemetry]
        data["timed"] = (len(times) >= 2 and None not in times and times[0] < times[-1]
                         and all(a <= b for a, b in zip(times, times[1:])))
    data.update(id=uuid4().hex, created=int(time.time()*1000), samples=len(result.track))
    db.execute("INSERT INTO patrol_results VALUES(?,?,?)", (data["id"], dump(data), dump(series)))
    return data


def apply(change):
    with transaction(write=True) as db:
        revision, items = plan(db)
        if isinstance(change, Append):
            # Appending a completed run cannot overwrite another tab's route edits.
            return append(db, items, change.item)
        if change.revision != revision:
            raise ValueError("巡检点或路线已更新，请刷新后重新选择")
        legacy = isinstance(change, Delete)
        if legacy:
            # Older clients used a single delete request. Keep it recoverable.
            change = Batch(op="trash", revision=revision, rows=[Ref(type=change.kind, id=change.id)])
        saved = None
        if isinstance(change, Batch):
            exported = batch(db, items, change)
            if exported is not None:
                return exported
        elif isinstance(change, SavePoints):
            binding = change.binding.model_dump()
            keys = [p.id for p in change.points if p.id]
            if len(set(keys)) != len(keys):
                raise ValueError("不能重复更新同一巡检点")
            saved = [save(items, "point", dict(point.model_dump(), binding=binding))
                     for point in change.points]
        else:
            saved = save(items, change.op, change.item.model_dump())
        revision += 1
        db.execute("INSERT OR REPLACE INTO patrol_plan VALUES(1,?,?)", (revision, dump(items)))
        if isinstance(change, Batch) and not legacy:
            return dict(revision=revision)
        return dict(catalog(db, revision, items), saved=saved)
