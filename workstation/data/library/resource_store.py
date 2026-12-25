"""Shared local storage, independent of DDS and live control sessions."""

from contextlib import closing, contextmanager
import json
from pathlib import Path
import re
import sqlite3
import time
from data.library.bags import BAG, data_root
from runtime.config.runtime_config import RESOURCE_HOME

RESERVE = 1024**3
BASE = Path(__file__).resolve().parents[3]
HOME = RESOURCE_HOME
SIM = r"sim-[0-9a-f]{32}"
MAP = r"[0-9a-f]{32}"


@contextmanager
def database():
    HOME.mkdir(exist_ok=True, parents=True)
    with closing(sqlite3.connect(HOME / "catalog.db", timeout=5)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS labels(id TEXT PRIMARY KEY,name TEXT,deleted INTEGER DEFAULT 0)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS resource_tags(id TEXT PRIMARY KEY,scene_id TEXT,scene TEXT,origin TEXT)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS storage(path TEXT PRIMARY KEY,active INTEGER)"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, stamp REAL, state TEXT)"
        )
        yield db


def roots():
    with database() as db:
        return [
            Path(p)
            for (p,) in db.execute("SELECT path FROM storage ORDER BY active DESC")
        ] or [HOME]


def configure(path):
    p = Path(path)
    if (
        not p.is_absolute()
        or not p.drive
        or p.drive.startswith("\\\\")
        or ".." in p.parts
    ):
        raise ValueError("请选择本机绝对路径")
    p = p.resolve()
    if p == Path(p.anchor) or p in (
        BASE,
        BASE / "sensor-recordings",
        BASE / "sensor-maps",
    ):
        raise ValueError("请选择独立的数据目录")
    if p not in roots() and p.exists() and any(p.iterdir()):
        raise ValueError("新目录需要为空，已有数据不会移动")
    p.mkdir(exist_ok=True, parents=True)
    with database() as db:
        db.execute("INSERT OR IGNORE INTO storage VALUES(?,0)", (str(HOME),))
        db.execute("UPDATE storage SET active=0")
        db.execute("INSERT OR REPLACE INTO storage VALUES(?,1)", (str(p),))


def folders(kind):
    old = {"recordings": data_root(BASE / "sensor-recordings"), "maps": BASE / "sensor-maps"}
    result = [p / kind for p in roots()]
    if kind in old:
        result.append(old[kind])
    return result


def labels():
    with database() as db:
        return {
            k: (v, deleted)
            for k, v, deleted in db.execute("SELECT id,name,deleted FROM labels")
        }


def child(parent, key):
    p = parent / key
    if p.resolve() != parent.resolve() / key or p.is_symlink() or parent.is_symlink():
        raise ValueError("资源路径无效")
    return p


IDS = {"recordings": BAG, "maps": MAP, "simulations": SIM}


def directories(kind, parents=None):
    """Resolve each resource once in storage priority order, including legacy roots."""
    seen = set()
    for parent in folders(kind) if parents is None else parents:
        for path in parent.glob("*"):
            if path.name in seen or not re.fullmatch(IDS[kind], path.name):
                continue
            try:
                if not path.is_dir():
                    continue
                child(parent, path.name)
            except (ValueError, OSError):
                continue
            seen.add(path.name)
            yield path


def find(kind, key, deleted=False):
    if not re.fullmatch(IDS[kind], key):
        raise ValueError("无效资源编号")
    if not deleted and labels().get(key, ("", 0))[1]:
        raise ValueError("资源已移入回收站")
    for parent in folders(kind):
        p = child(parent, key)
        if p.is_dir():
            return p
    raise ValueError("资源不可用")


def dump(row):
    return json.dumps(
        row, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    ).encode()


def job_list():
    with database() as db:
        return [
            json.loads(s)
            for (s,) in db.execute(
                "SELECT state FROM jobs ORDER BY stamp DESC LIMIT 20"
            )
        ]


def save_job(job):
    with database() as db:
        db.execute(
            "INSERT OR REPLACE INTO jobs VALUES(?,?,?)",
            (job["id"], time.time(), dump(job)),
        )
