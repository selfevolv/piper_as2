"""Simulation frame validation, catalog evidence and atomic SQLite batches."""
from contextlib import closing, contextmanager
import json
import re
import shutil
import sqlite3
import time
import zlib

from data.library.resource_store import RESERVE, SIM, child, dump, find, folders


def valid_frame(f):
    if not isinstance(f, dict):
        return False
    truth = f.get("truth")
    return (
        isinstance(truth, list)
        and len(truth) == 3
        and all(type(v) in (int, float) and -1e12 < v < 1e12 for v in truth)
        and type(f.get("elapsed")) in (int, float)
        and 0 <= f["elapsed"] < 1e9
    )


SIM_MODES = ("manual", "auto", "mujoco", "grid")
SCAN_BEAMS = 180


def localized_map(frame):
    """A world truth pose cannot attest to the coordinate system of a map."""
    digest = frame.get("mapId")
    pose = frame.get("pose")
    if (frame.get("mapFrame") == "map" and isinstance(digest, str)
            and re.fullmatch("[0-9a-f]{64}", digest)
            and isinstance(pose, list) and len(pose) == 3
            and all(type(v) in (int, float) and -1e12 < v < 1e12 for v in pose)):
        return digest
    return None


def scene_key(value):
    # Old indoor snapshots sometimes put an MJCF checksum in the scene field.
    if (isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value)
            and not re.fullmatch(r"[0-9a-fA-F]{64}", value)):
        return value
    return None


def recorded_scene(frame):
    key = scene_key(frame.get("scene"))
    version = frame.get("sceneVersion")
    if version is not None and (not isinstance(version, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", version)):
        key = None
    return key, version if key else None


def scan_issue(pose, ranges):
    if not isinstance(pose, list) or len(pose) != 3 or not isinstance(ranges, list) or len(ranges) != SCAN_BEAMS:
        return f"记录缺少平面位姿或 {SCAN_BEAMS} 束激光数据"
    if any(type(x) not in (int, float) or not -1e6 < x < 1e6 for x in pose + ranges):
        return "激光或位姿数据无效"
    if min(ranges) < .08 or max(ranges) > 15:
        return "激光数据超出仿真量程"
    return ""


def observe_frame(info, frame, first):
    """Collect scene and sensor evidence for playback."""
    key, version = recorded_scene(frame)
    run = frame.get("run") if isinstance(frame.get("run"), str) else None
    if first:
        info.update(sceneId=key, sceneVersion=version, run=run, hasLidar=False)
    elif "hasLidar" not in info:
        return  # In-progress legacy archive. Analyze the entire file when listed.
    elif (key, version) != (info["sceneId"], info["sceneVersion"]):
        info["sceneId"] = info["sceneVersion"] = None
    # A grid ID alone must never establish map compatibility. Keep it only
    # alongside the independently verified, full-recording fingerprint.
    if first and "sourceMapId" in frame:
        info["sourceMapId"] = scene_key(frame["sourceMapId"])
    elif not first and frame.get("sourceMapId") != info.get("sourceMapId"):
        info["sourceMapId"] = None
    if not scan_issue(frame.get("pose"), frame.get("scan")):
        info["hasLidar"] = True


def store_frames(folder, info, frames, *, importing=False):
    """Append one batch atomically. Imported frames stream through the same schema."""
    path = child(folder, "frames.db")
    if importing and path.exists():
        raise ValueError("仿真记录已存在")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS frames(n INTEGER PRIMARY KEY,ms REAL,event TEXT,raw BLOB)")
        db.execute("CREATE INDEX IF NOT EXISTS clock ON frames(ms)")
        db.execute("CREATE TABLE IF NOT EXISTS info(doc TEXT)")
        row = db.execute("SELECT doc FROM info").fetchone()
        if row:
            saved = json.loads(row[0])
            if saved["finished"]:
                raise ValueError("录制已经结束")
            if saved["mode"] != info["mode"]:
                saved["mode"] = "mixed"
            saved["finished"] = info["finished"]
            info = saved
        else:
            info.update(frames=0, seconds=0)

        def records():
            for frame in frames:
                if not valid_frame(frame):
                    raise ValueError("仿真帧无效" if importing else "仿真时间或位置无效")
                ms = float(frame["elapsed"]) * 1000
                if importing and frame["elapsed"] < info["seconds"]:
                    raise ValueError("仿真帧无效")
                if not importing and ms < info["seconds"] * 1000 - .001:
                    raise ValueError("仿真时间或位置无效")
                # Remember any change or loss of localization, even between preview samples.
                digest = localized_map(frame)
                if not info["frames"]:
                    info["mapId"] = digest
                elif info.get("mapId") != digest:
                    info["mapId"] = None
                observe_frame(info, frame, not info["frames"])
                info["frames"] += 1
                info["seconds"] = frame["elapsed"] if importing else ms / 1000
                yield info["frames"], ms, str(frame.get("event", ""))[:100], zlib.compress(dump(frame), -1 if importing else 1)

        db.executemany("INSERT INTO frames VALUES(?,?,?,?)", records())
        if importing and not info["frames"]:
            raise ValueError("空仿真记录")
        db.execute("DELETE FROM info")
        db.execute("INSERT INTO info VALUES(?)", (dump(info),))
    return info


def write_frames(payload):
    key = payload["id"]
    if not re.fullmatch(SIM, key):
        raise ValueError("无效仿真记录")
    mode = payload.get("mode")
    if mode not in SIM_MODES:
        raise ValueError("未知仿真模式")
    frames = payload.get("frames", [])
    if not isinstance(frames, list) or len(frames) > 64:
        raise ValueError("无效帧批次")
    if payload.get("start"):
        parent = folders("simulations")[0]
        parent.mkdir(exist_ok=True, parents=True)
        folder = child(parent, key)
        folder.mkdir()
    else:
        folder = find("simulations", key)
    if shutil.disk_usage(folder).free < RESERVE and frames:
        raise ValueError("存储空间不足")
    info = dict(id=key, created=int(time.time()*1000), mode=mode,
                full=bool(payload.get("full")), finished=bool(payload.get("finish")))
    return store_frames(folder, info, frames)


@contextmanager
def sim_db(folder):
    path = child(folder, "frames.db")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        yield db


def read_frames(key, at):
    with sim_db(find("simulations", key)) as db:
        info = json.loads(db.execute("SELECT doc FROM info").fetchone()[0])
        n = db.execute(
            "SELECT n FROM frames WHERE ms<=? ORDER BY ms DESC,n DESC LIMIT 1", (at,)
        ).fetchone()
        start = max(1, (n[0] if n else 1) - 2)
        frames = []
        size = 0
        for (raw,) in db.execute(
            "SELECT raw FROM frames WHERE n>=? ORDER BY n LIMIT 48", (start,)
        ):
            raw = zlib.decompress(raw)
            frames.append(json.loads(raw))
            size += len(raw)
            if size > 5_000_000 and len(frames) >= 5:
                break
        events = list(
            db.execute("SELECT ms,event FROM frames WHERE event!='' LIMIT 1500")
        )
        return dict(info=info, frames=frames, start=start, events=events)
