"""Local data library. Only catalog IDs can be used to act on a resource."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import lru_cache
import re
import shutil
import sqlite3
from threading import RLock, Event
import time
from uuid import uuid4

from data.library.file_digest import sha256
from data.library.bags import bag_files
from data.library.resource_store import (
    RESERVE,
    directories,
    child,
    roots,
    database,
    labels,
    configure,
    save_job,
    job_list,
)
from data.library import resource_archive as archive
from mapping.registration.local_map import catalog_map, map_files, standalone_clouds
from data.replay.comparison import compare_run
from data.library.asset_metadata import annotate, bag_details, classify, simulation_info


def size(path):
    return sum(
        p.stat().st_size for p in path.iterdir() if p.is_file() and not p.is_symlink()
    )


def map_origin(info, resources):
    source = info.get("source")
    if info["mode"] == "survey":
        return "real", "机载原厂去畸变点云 · RTAB-Map"
    if info["mode"] == "onboard":
        return "real", "机载录制建图"
    if info["mode"] == "offline" and isinstance(source, str):
        bag = resources.get(source)
        if bag and bag[1]["type"] in ("bag", "sim"):
            return bag[1]["origin"], "来源录包 · " + bag[1]["originNote"]
        if info.get("origin") in ("real", "sim"):
            return info["origin"], "建图时保存的录包来源"
    return "unknown", "缺少可追溯的采集来源"


@lru_cache(maxsize=128)
def cloud_digest(path, mtime_ns, size):
    with path.open("rb") as stream:
        return sha256(stream)


def recording_catalog(names):
    """Read native recording evidence without traversing unrelated maps."""
    result = {}
    for kind, tag, label in (("recordings", "bag", "录制数据"), ("simulations", "sim", "仿真记录")):
        for folder in directories(kind):
            try:
                if tag == "bag":
                    info = bag_details(folder)
                else:
                    info = simulation_info(folder)
                    if not info["frames"]:
                        continue
                    info["format"] = "完整录制" if info["full"] else "标准录制"
                when = datetime.fromtimestamp(info["created"] / 1000)
                alias, deleted = names.get(folder.name, (None, 0))
                title = alias or f"{label} {when:%Y-%m-%d %H:%M:%S}"
                result[folder.name] = folder, dict(info, id=folder.name, type=tag, name=title,
                                                    size=size(folder), deleted=deleted)
            except (ValueError, OSError, sqlite3.Error, KeyError, TypeError, OverflowError, AttributeError):
                continue

    return result


def catalog(maps):
    names = labels()
    result = recording_catalog(names)
    for p, m in maps.entries(names, deleted=True):
        try:
            grid = m.get("hasGrid", True)
            # The planner validates the original YAML and grid. Do not trust a stale grid.json.
            g, cloud, reason = catalog_map(p, m, strict=True)
            res = g.get("resolution")
            if not grid and not cloud:
                continue
            ext = cloud.suffix[1:].lower() if cloud else None
            if grid:
                version = g["version"]
            else:
                stat = cloud.stat()
                version = cloud_digest(cloud, stat.st_mtime_ns, stat.st_size)
            origin, note = map_origin(m, result)
            when = (
                int(datetime.fromisoformat(m["created"]).timestamp() * 1000)
                if m.get("created")
                else None
            )
            key = m["id"]
            alias, deleted = names.get(key, (None, 0))
            result[key] = p, dict(
                id=key, type="map", name=alias or m["name"], size=size(p), deleted=deleted,
                mode=m["mode"],
                created=when,
                resolution=res,
                dimensions=f"{g['width'] * res:g} × {g['height'] * res:g} m" if grid else "—",
                source=m.get("source") if isinstance(m.get("source"), str) else None,
                version=version,
                frame="map" if grid else None,
                parent=m.get("parent"), revision=m.get("revision", 1),
                sceneId=m.get("sceneId"), sceneName=m.get("sceneName"), sceneVersion=m.get("sceneVersion"),
                algorithm=m.get("algorithm"), params=m.get("params"),
                pcd=m.get("pcd"), remote=m.get("remote"),
                frames=m.get("frames"), points=m.get("points"), rmse=m.get("rmse"),
                staticPoints=m.get("staticPoints"),
                origin=origin, originNote=note, plannable=not reason, planReason=reason,
                format=g["imageFormat"]+" / YAML" if grid else ext.upper(),
                hasGrid=grid, cloudFormat=ext, hasCloud=bool(cloud),
                readonly=key == "walk",
            )
        except (OSError, KeyError, ValueError, TypeError):
            continue
    for path, stat, _, item in standalone_clouds(maps.folder, names, skip_errors=True):
        result[path.stem] = path, dict(
            item, type="map", created=int(stat.st_mtime * 1000), size=stat.st_size,
            format="PCD", version=path.stem[4:], frame=None, cloudFormat="pcd",
            origin="real", originNote="机载建图同步", readonly=True, deleted=0,
        )
    annotate({key: row for key, (_, row) in result.items()})
    return result


def valid_name(name):
    if (
        not isinstance(name, str)
        or not 1 <= len(name.strip()) <= 100
        or re.search(r'[\\/:*?"<>|\x00-\x1f]', name)
        or name.strip() in (".", "..")
    ):
        raise ValueError("请输入有效的名称，最多 100 个字符")
    return name.strip()


class Library:
    def __init__(self, maps):
        self.maps = maps
        self.lock = RLock()
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.active = {}
        self.uploads = set()
        for j in job_list():
            if j["phase"] in ("等待", "处理中"):
                j.update(phase="已中断", finished_at=datetime.now(timezone.utc).isoformat())
                save_job(j)

    def listing(self, compare=None):
        if compare:
            return compare_run(compare)
        items = [r for _, r in catalog(self.maps).values()]
        root = roots()[0]
        used = sum(x["size"] for x in items)
        free = shutil.disk_usage(root).free
        storage = dict(
            path=str(root),
            free=free,
            used=used,
            cache=sum(size(d / "indexes") for d in roots() if (d / "indexes").is_dir()),
        )
        return dict(items=items, storage=storage)

    def download(self, key):
        if re.fullmatch("[a-f0-9]{32}", key) and key not in self.active:
            for root in roots():
                file = root / "exports" / (key + ".zip")
                if file.is_file() and file.resolve() == file:
                    return file
        raise ValueError("资源不可用")

    def staging(self, key):
        if not re.fullmatch("[a-f0-9]{32}", key):
            raise ValueError("上传编号无效")
        return child(roots()[0] / "incoming", key)

    def close(self):
        with self.lock:
            for event, _ in self.active.values():
                event.set()
        self.pool.shutdown()

    def upload(self, key, name, length, src):
        with self.lock:
            path = self.staging(key)
            target = path / archive.part_name(name)
            if self.locked(key) or key in self.uploads:
                raise ValueError("正在处理此上传")
            path.mkdir(parents=True, exist_ok=True)
            if length + RESERVE > shutil.disk_usage(path).free:
                raise ValueError("存储空间不足")
            self.uploads.add(key)
        try:
            handle = target.open("xb")
            try:
                with handle:
                    while length:
                        chunk = src.read(min(length, 1024 * 1024))
                        if not chunk:
                            raise ValueError("上传中断")
                        handle.write(chunk)
                        length -= len(chunk)
            except BaseException:
                target.unlink(missing_ok=True)
                raise
            return dict(ok=True)
        finally:
            with self.lock:
                self.uploads.remove(key)

    def import_resource(self, base, data, check):
        stage = self.staging(data["upload"])
        title = valid_name(data["name"])
        kind, uid = archive.prepare_import(stage, base, title, check)
        check(0)
        taken = {r["name"] for _, r in catalog(self.maps).values()}
        label = title
        if label in taken:
            if not data.get("keep"):
                raise ValueError("已跳过同名资源")
            i = 2
            while label in taken:
                label = f"{title} ({i})"
                i += 1
        dest = base / kind
        dest.mkdir(exist_ok=True)
        with database() as db:
            db.execute("INSERT INTO labels(id,name) VALUES(?,?)", (uid, label))
            stage.rename(dest / uid)

    def process(self, j, event, data, entries):
        key = j["id"]
        base = roots()[0]
        target = base / "exports" / f"{key}.part"
        done = 0
        last = 0

        def check(n):
            nonlocal done, last
            if event.is_set():
                raise InterruptedError()
            done += n
            if time.monotonic() - last > 0.4:
                if shutil.disk_usage(base).free < RESERVE:
                    raise ValueError("磁盘剩余空间不足")
                last = time.monotonic()
                j["progress"] = min(99, int(100 * done / max(1, j["size"])))
                save_job(j)

        try:
            j.update(phase="处理中", started_at=datetime.now(timezone.utc).isoformat())
            check(0)
            if data["op"] == "export":
                archive.export_resource(target, entries, data.get("format", "raw"), check)
                check(0)
                target.replace(target.with_suffix(".zip"))
                j["download"] = "/resources/download?id=" + key
            else:
                self.import_resource(base, data, check)
            j.update(phase="已完成", progress=100)
        except InterruptedError:
            j.update(phase="已取消")
        except Exception as exc:
            j.update(
                phase="失败",
                error=str(exc)[:110]
                if isinstance(exc, ValueError)
                else "格式有误或存储空间不足",
            )
        finally:
            j["finished_at"] = datetime.now(timezone.utc).isoformat()
            try:
                save_job(j)
                if data["op"] == "import":
                    shutil.rmtree(self.staging(data["upload"]), ignore_errors=True)
                else:
                    target.unlink(missing_ok=True)
            finally:
                with self.lock:
                    self.active.pop(key, None)

    def locked(self, key):
        return any(key in resources for _, resources in self.active.values())

    def submit(self, data, ids, entries):
        if data["op"] == "import":
            path = self.staging(data["upload"])
            if not path.is_dir() or self.locked(data["upload"]) or data["upload"] in self.uploads:
                raise ValueError("未找到上传文件")
            amount = size(path)
            title = "导入 · " + valid_name(data["name"])
            resources = [data["upload"]]
        else:
            if data.get("format", "raw") not in archive.EXPORT_FORMATS:
                raise ValueError("导出格式无效")
            amount = sum(item["size"] for _, item in entries)
            title = "导出 · " + (entries[0][1]["name"] if len(entries) == 1 else f"{len(entries)} 项")
            resources = ids
        key, event = uuid4().hex, Event()
        job = dict(id=key, title=title, phase="等待", progress=0, size=amount,
                   created_at=datetime.now(timezone.utc).isoformat())
        save_job(job)
        self.active[key] = (event, resources)
        self.pool.submit(self.process, job, event, data, entries)
        return job

    def action(self, data):
        with self.lock:
            op = data["op"]
            if op == "cancel":
                if data["id"] in self.active:
                    self.active[data["id"]][0].set()
                return {}
            if op == "configure":
                if (
                    self.active or self.uploads
                    or self.maps.center.recorder.detail["recording"]
                    or self.maps.status()["phase"] in ("running", "stopping", "ready")
                ):
                    raise ValueError("当前有任务正在使用存储目录")
                configure(data["path"])
                return {}
            if op == "clear":
                if self.active:
                    raise ValueError("请等待任务完成")
                for base in roots():
                    for pattern in ("indexes/*.idx", "exports/*.zip"):
                        for p in base.glob(pattern):
                            if (
                                p.resolve().parent == base / p.parent.name
                                and re.fullmatch("[a-f0-9]{32}|[a-f0-9]{65}", p.stem)
                            ):
                                p.unlink()
                for job in job_list():
                    if job.pop("download", None):
                        job.update(phase="缓存已清理")
                        save_job(job)
                return {}
            ids = data.get("ids", [])
            if (
                not isinstance(ids, list)
                or len(ids) != len(set(ids))
                or (not ids and op != "import")
            ):
                raise ValueError("请选择资源")
            items = catalog(self.maps) if ids else {}
            if any(k not in items for k in ids):
                raise ValueError("资源不存在")
            entries = [items[k] for k in ids]
            if op in ("export", "import"):
                return self.submit(data, ids, entries)
            if op == "classify":
                return classify(data, [row for _, row in entries])
            if op not in ("rename", "restore", "trash", "purge"):
                raise ValueError("未知操作")
            remove = {}
            job = self.maps.status()
            for folder, r in entries:
                if r.get("readonly") or bool(r["deleted"]) != (
                    op in ("purge", "restore")
                ):
                    raise ValueError("只读资源或资源状态已改变")
                if self.locked(r["id"]) or (
                    job["phase"] in ("running", "stopping", "ready")
                    and job.get("source") == r["id"]
                ):
                    raise ValueError("资源正在使用")
                if (
                    r["type"] == "sim"
                    and not r.get("finished")
                    and time.time() - (folder / "frames.db").stat().st_mtime < 30
                ):
                    raise ValueError("仿真录制仍在进行")
                if op == "purge":
                    if r["type"] == "bag":
                        allowed = {"metadata.yaml", "transfer.json", *(f.name for f in bag_files(folder))}
                    elif r["type"] == "map":
                        allowed = set(map_files(folder))
                    else:
                        allowed = {"frames.db"}
                    remove[folder] = list(folder.iterdir())
                    if data.get("confirm") != ids or any(
                        p.name not in allowed or not p.is_file() or p.is_symlink()
                        for p in remove[folder]
                    ):
                        raise ValueError("永久删除需要确认且资源目录不能包含其他文件")
            with database() as db:
                for folder, r in entries:
                    key = r["id"]
                    if op == "purge":
                        for file in remove[folder]:
                            file.unlink()
                        folder.rmdir()
                        db.execute("DELETE FROM labels WHERE id=?", (key,))
                        db.execute("DELETE FROM resource_tags WHERE id=?", (key,))
                    elif op == "rename":
                        db.execute(
                            "INSERT OR REPLACE INTO labels(id,name) VALUES(?,?)",
                            (key, valid_name(data["name"])),
                        )
                    else:
                        db.execute("INSERT OR IGNORE INTO labels(id) VALUES(?)", (key,))
                        db.execute(
                            "UPDATE labels SET deleted=? WHERE id=?",
                            (int(time.time() * 1000) if op == "trash" else 0, key),
                        )
            return {}
