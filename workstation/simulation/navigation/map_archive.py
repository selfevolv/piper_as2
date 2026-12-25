"""Native Nav2 map versions shared by the supervisor and the read-only resource library."""
import base64
from dataclasses import dataclass
import hashlib
from io import BytesIO
import json
import math
import re
import shutil
import tempfile
from pathlib import Path

from data.library import resource_store
from mapping.grid import grid_io
from runtime.config.runtime_config import ROOT

WORK = ROOT / ".cache/ros-lab/lyrical/runtime"
FILES = ("room.yaml", "room.pgm", "survey.json")
CLOUD = "fastlio.pcd"


def navigation_map(scene, frame):
    """Bind map coordinates to both the persisted occupancy files and the physical scene."""
    if not frame.get("map") or frame["phase"] in ("mapping", "unmapped", "boot", "error"):
        return None
    # Older indoor seed files used 'scene' for the SHA-256 of the arena MJCF.
    version = frame.get("sceneVersion") or frame.get("scene")
    digest = frame.get("id")
    if not all(isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v) for v in (version, digest)):
        return None
    if scene.get("version", version) != version:
        return None
    # room.yaml covers scale and origin. The scene hash also covers the mesh transform.
    key = f"map/{scene['id']}/{version}/{digest}"
    return hashlib.sha256(key.encode()).hexdigest()


def source(folder):
    if folder.resolve() != folder:
        raise ValueError("无效的地图目录")
    files = {}
    for name, limit in zip(FILES, (65536, 16*1024**2, 65536)):
        path = folder / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size > limit:
            raise ValueError("场景地图文件不完整")
        files[name] = path.read_bytes()
    survey = json.loads(files["survey.json"])
    if not isinstance(survey, dict) or survey.get("id") != grid_io.grid_version(files["room.yaml"], BytesIO(files["room.pgm"])):
        raise ValueError("地图正在更换，或版本与建图记录不符")
    # Any cloud marker commits the entire set to the new format. Never
    # reinterpret a corrupt FAST-LIO2 map as a standalone occupancy grid.
    path = folder / CLOUD
    config = files["room.yaml"]
    if survey.get("algorithm") == "FAST-LIO2" or b"fastlio.pcd" in config or path.is_symlink() or path.exists():
        n = survey.get("points")
        if (survey.get("algorithm") != "FAST-LIO2" or type(n) is not int or n < 100
                or path.is_symlink() or not path.is_file() or path.stat().st_size > 128*1024**2):
            raise ValueError("场景点云文件不完整")
        raw = path.read_bytes()
        tag = b"# fastlio.pcd sha256=" + hashlib.sha256(raw).hexdigest().encode() + b"\n"
        if not config.startswith(tag) or config.count(b"fastlio.pcd") != 1:
            raise ValueError("场景点云与栅格版本不符")
        header = raw[:512].partition(b"DATA binary\n")
        if (not header[1] or len(raw) != len(header[0])+len(header[1])+12*n
                or f"\nPOINTS {n}\n".encode() not in header[0]):
            raise ValueError("场景点云与建图点数不符")
        files[CLOUD] = raw
    return files, survey


def version(scene, survey):
    return navigation_map(scene, dict(map=True, phase="offline", id=survey.get("id"), scene=survey.get("scene")))


def algorithm_name(files, survey):
    if CLOUD not in files:
        return "历史栅格"
    label = "FAST-LIO2"
    if isinstance(survey.get("backend"), str) and survey["backend"]:
        label += " + " + survey["backend"]
    if isinstance(survey.get("cleanup"), str) and survey["cleanup"]:
        label += " → " + survey["cleanup"]
    return label


@dataclass
class SceneMap:
    digest: str
    name: str
    created: int
    scene: dict
    survey: dict
    files: dict
    grid: dict
    archived: bool
    compatible: bool
    folder: Path | None = None

    @property
    def algorithm(self):
        return algorithm_name(self.files, self.survey)

    @property
    def saved(self):
        # Pre-existing native maps predate the explicit save workflow.
        return self.archived or not self.survey.get("draft")

    def _read_route(self):
        path = self.folder/"route.json"
        if not path.is_file() or path.is_symlink() or not self.saved:
            return None, None
        doc = json.loads(path.read_text(encoding="utf8"))
        if doc["map"] != self.survey["id"] or doc["frame"] != "map":
            raise ValueError("路线与地图不匹配")
        keys = []
        for i in doc["keys"]:
            row = doc["samples"][i]
            if len(row) != 7 or not all(map(math.isfinite, row)):
                raise ValueError("无效示教位姿")
            keys.append([*row[1:4], row[6], doc["stops"].get(str(i))])
        return doc, dict(name=doc.get("name") or self.name, keys=keys, duration=doc["samples"][-1][0])

    def route(self):
        _, summary = self._read_route()
        return summary

    def edit_route(self, data):
        doc, _ = self._read_route()
        if not doc:
            raise ValueError("找不到已保存的路线")
        path = self.folder/"route.json"
        if data["op"] == "delete_route":
            path.replace(self.folder/"route.deleted.json")
            return
        name = data["name"].strip()
        if not name or not name.isprintable() or len(name) > 50:
            raise ValueError("请输入 1 至 50 个字符")
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(dict(doc, name=name)), encoding="utf8")
        tmp.replace(path)

    def preview(self):
        """Use only the persisted grid, never a historical robot pose as current localization."""
        g = self.grid
        # Saved grids and the ROS occupancy stream both store rows south to north.
        cells = bytes(g["pixels"]).translate(bytes.maketrans(bytes([0, 127, 254]), bytes([100, 255, 0])))
        return dict(w=g["width"], h=g["height"], x=g["origin"][0], y=g["origin"][1],
                    res=g["resolution"], cells=base64.b64encode(cells).decode("ascii"))


def read_version(folder, scene, meta=None, *, pixels=False):
    files, survey = source(folder)
    digest = version({"id": scene["id"]}, survey)
    if not digest or (meta is not None and folder.name != digest):
        raise ValueError("地图版本与记录不匹配")
    grid = grid_io.scene_grid(files, survey["id"], include_pixels=pixels)
    archived_copy = meta is not None
    stamp = int(meta["created"]) if archived_copy else int((folder/"survey.json").stat().st_mtime*1000)
    label = algorithm_name(files, survey)
    name = (meta or {}).get("mapName") or f"{scene['name']} · {label} {digest[:7]}"
    compatible = (CLOUD in files and scene.get("version") == survey["scene"]
                  and grid["yaw"] == 0 and grid["mode"] == "trinary")
    return SceneMap(digest, name, stamp, scene, survey, files, grid, archived_copy, compatible, folder)


def archived(scene_id=None, digest=None):
    """A digest is only a lookup key, never a client-provided path."""
    if digest is not None and (not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest)):
        raise ValueError("地图版本无效")
    pattern = f"{scene_id or '*'}/{digest or '*'}/metadata.json"
    for root in resource_store.roots():
        for path in (root/"scene-maps").glob(pattern):
            key = path.parent.parent.name
            if not re.fullmatch("[a-z0-9-]{1,64}", key):
                continue
            try:
                if path.resolve() != path or path.stat().st_size > 4096:
                    continue
                meta = json.loads(path.read_bytes())
                if isinstance(meta, dict) and isinstance(meta.get("name"), str):
                    yield path.parent, key, meta
            except (OSError, ValueError):
                continue


def versions(indoor, scenes, *, scene_id=None, digest=None, pixels=False):
    """The named archive takes precedence over an identical working copy."""
    catalog = {s["id"]: s for s in scenes}

    def candidates():
        for folder, key, meta in archived(scene_id, digest):
            yield folder, catalog.get(key, dict(id=key, name=meta["name"])), meta
        for key, scene in catalog.items():
            if scene_id is None or scene_id == key:
                yield indoor if key == "arena" else indoor.parent/"mines"/key, scene, None

    seen = set()
    for folder, scene, meta in candidates():
        try:
            item = read_version(folder, scene, meta, pixels=pixels)
        except (KeyError, ValueError, OSError, TypeError, OverflowError):
            continue
        if item.digest not in seen and (digest is None or item.digest == digest):
            seen.add(item.digest)
            if not (item.archived and meta.get("deleted")):
                yield item


def preserve(folder: Path, scene, *, name=None, expected=None, deleted=False):
    """Archive before replacement. Soft deletion preserves the original files and name."""
    if expected is None and not (folder/"survey.json").is_file():
        if (folder/CLOUD).is_symlink() or (folder/CLOUD).exists():
            raise ValueError("缺少场景点云建图记录，无法归档")
        return
    files, survey = source(folder)
    digest = version({"id": scene["id"]}, survey)
    if not digest:
        raise ValueError("无法验证原场景地图版本")
    if expected is not None and (digest != expected or version(scene, survey) != expected):
        raise ValueError("地图已变化，请刷新后重试")
    for dest, _, meta in archived(scene["id"], digest):
        if version({"id": scene["id"]}, source(dest)[1]) != digest:
            raise ValueError("历史场景地图校验失败")
        if deleted:
            meta["deleted"] = True
        elif name is not None and (name != meta.get("mapName") or meta.get("deleted")):
            meta["mapName"] = name
            if meta.get("deleted"):
                meta["deleted"] = False
        else:
            return
        with tempfile.TemporaryDirectory(dir=dest) as tmp:
            path = Path(tmp)/"metadata.json"
            path.write_text(json.dumps(meta), encoding="utf-8")
            path.replace(dest/"metadata.json")
        return
    dest = resource_store.roots()[0]/"scene-maps"/scene["id"]/digest
    if dest.parent.resolve() != dest.parent or dest.exists():
        raise ValueError("无效的地图历史目录")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp)/"record"
        stage.mkdir()
        for filename, raw in files.items():
            (stage/filename).write_bytes(raw)
        trace = folder/"trace.json"
        if trace.is_file() and not trace.is_symlink() and json.loads(trace.read_bytes())["map"] == survey["id"]:
            shutil.copyfile(trace, stage/"trace.json")
        route = folder/"route.json"
        if route.is_file() and not route.is_symlink() and json.loads(route.read_text())["map"] == survey["id"]:
            shutil.copyfile(route, stage/"route.json")
        db = folder/"memory.db"
        if survey.get("backend") == "RTAB-Map" and db.is_file() and not db.is_symlink():
            shutil.copyfile(db, stage/"memory.db")
        meta = dict(name=scene["name"], mapName=name, created=int((folder/"survey.json").stat().st_mtime*1000))
        if deleted:
            meta["deleted"] = True
        (stage/"metadata.json").write_text(json.dumps(meta), encoding="utf-8")
        stage.rename(dest)


def activate(folder, item):
    """Only validated local native files can become the Nav2 work set."""
    if CLOUD not in item.files:
        raise ValueError("旧栅格缺少定位点云，请使用 FAST-LIO2 重新建图")
    if not item.compatible:
        raise ValueError("地图与场景不兼容")
    if not item.archived:  # Already the current working copy, e.g. launch without prior.
        return
    if folder.resolve() != folder:
        raise ValueError("无效的地图目录")
    preserve(folder, item.scene)
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        stage = Path(tmp)
        for filename, raw in item.files.items():
            (stage/filename).write_bytes(raw)
        if item.folder and (item.folder/"memory.db").is_file():
            shutil.copyfile(item.folder/"memory.db", stage/"memory.db")
            (stage/"memory.db").replace(folder/"memory.db")
        else:
            (folder/"memory.db").unlink(missing_ok=True)
        # Replace the survey marker last. Readers only admit complete digest-matched sets.
        for filename in ("room.yaml", "room.pgm", CLOUD, "survey.json"):
            (stage/filename).replace(folder/filename)
