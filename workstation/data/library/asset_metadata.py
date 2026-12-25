"""Catalog annotations. Keep source evidence separate from editable, local labels."""
from functools import lru_cache
import json
import re
import sqlite3
import zlib

from data.library.resource_store import database, find
from simulation.evaluation.recordings import observe_frame, scene_key, sim_db
from data.library.bags import bag_info, manifest, transfer_receipt
from data.replay.comparison import map_id
from communication.dds.schema import CLOUD, LASER_IMU


def bag_details(folder):
    doc, paths = manifest(folder)
    info = bag_info(folder, (doc, paths))
    custom = doc.get("custom_data")
    origin = custom.get("as2_origin") if isinstance(custom, dict) else None
    if isinstance(custom, dict):
        scene = scene_key(custom.get("as2_scene_id"))
        if scene:
            title = custom.get("as2_scene_name")
            info.update(sceneId=scene, sceneName=title if isinstance(title, str) else None,
                        sceneVersion=map_id(custom.get("as2_scene_version")))
        if custom.get("as2_map_frame") == "map" and map_id(custom.get("as2_map_sha256")):
            info.update(frame="map", mapId=custom["as2_map_sha256"])
    remote, _ = transfer_receipt(folder, paths)
    if remote and origin == "sim":
        info.update(origin="unknown", originNote="机载同步清单与录包来源冲突")
    elif remote:
        info.update(origin="real", originNote="机载同步 · " + remote, remote=remote)
    elif origin in ("real", "sim"):
        way = {"wired": "有线 DDS", "wifi": "无线 DDS", "bridge": "DDS 桥接"}
        note = way.get(str(custom.get("as2_source"))) if origin == "real" else None
        info.update(origin=origin, originNote=note or "录包元数据 · as2_origin")
    else:
        info.update(origin="unknown", originNote="录包未注明来源")
    rows = doc.get("topics_with_message_count")
    info["topicsList"] = []
    if rows and all(isinstance(row, dict) and isinstance(row.get("topic_metadata"), dict)
                    and type(row.get("message_count")) is int for row in rows):
        for row in rows:
            topic = row["topic_metadata"]
            if isinstance(topic.get("name"), str) and isinstance(topic.get("type"), str):
                info["topicsList"].append(dict(name=topic["name"], type=topic["type"], count=row["message_count"]))

        def count(topic, msg_type):
            return sum(r["message_count"] for r in rows
                       if r["topic_metadata"].get("name") == topic[2:]
                       and r["topic_metadata"].get("type") == msg_type
                       and r["topic_metadata"].get("serialization_format") == "cdr")

        clouds = count(CLOUD, "sensor_msgs/msg/PointCloud2")
        info["hasLidar"] = bool(clouds or count(LASER_IMU, "sensor_msgs/msg/Imu"))
    return info


@lru_cache(maxsize=128)
def _legacy_summary(folder, signature):
    """Derive missing evidence in memory, without changing historical recordings."""
    summary = {}
    try:
        with sim_db(folder) as db:
            for (raw,) in db.execute("SELECT raw FROM frames ORDER BY n"):
                decoder = zlib.decompressobj()
                frame = json.loads(decoder.decompress(raw, 8 * 1024**2))
                if not isinstance(frame, dict) or not decoder.eof:
                    raise ValueError
                observe_frame(summary, frame, not summary)
    except (ValueError, TypeError, zlib.error):
        return dict(hasLidar=False)
    return summary


def simulation_info(folder):
    with sim_db(folder) as db:
        info = json.loads(db.execute("SELECT doc FROM info").fetchone()[0])
    if "hasLidar" not in info:
        file = (folder / "frames.db").stat()
        info.update(_legacy_summary(folder, (file.st_size, file.st_mtime_ns)))
    info.pop("mappingReason", None)
    info.update(origin="sim", originNote="仿真帧存档", frame="map" if info.get("mapId") else None)
    return info


def scene_name(key, fallback):
    if not key:
        return ""
    from simulation.scenes.scenes import metadata
    try:
        return metadata(key)["name"]
    except ValueError:
        # The original scene pack may no longer be installed.
        return fallback if isinstance(fallback, str) and fallback.strip() else key


def source_metadata(source):
    """Persist only evidence from the original. Manual labels follow the source in the catalog."""
    try:
        raw = bag_details(find("recordings", source))
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, AttributeError):
        return {}  # The scan reader supplies the diagnostic if the raw data are unavailable.
    fields = {}
    if raw.get("origin") in ("sim", "real"):
        fields["origin"] = raw["origin"]
    if raw.get("sceneId"):
        fields.update(sceneId=raw["sceneId"], sceneName=scene_name(raw["sceneId"], raw.get("sceneName")),
                      sceneVersion=raw.get("sceneVersion"))
    return fields


def tags():
    with database() as db:
        return {k: (key, title, origin) for k, key, title, origin in
                db.execute("SELECT id,scene_id,scene,origin FROM resource_tags")}


def check_revision(previous, current):
    # Manual labels are editable. Resolve them at save time without embedding them in info.json.
    labels = tags()

    def scene(row):
        return (row.get("sceneId") or labels.get(row.get("source"), (None,))[0]
                or labels.get(row["id"], (None,))[0])

    before, after = scene(previous), scene(current)
    if before and after and before != after:
        raise ValueError("原地图与录包所属场景不同，请另存为新地图")


def annotate(items):
    labels = tags()
    by_version = {}
    for row in items.values():
        key, label, origin = labels.get(row["id"], (None, None, None))
        intrinsic = scene_key(row.get("sceneId"))
        row["sceneLocked"] = bool(intrinsic)
        row["sceneId"] = intrinsic or key
        row["scene"] = scene_name(row["sceneId"], row.get("sceneName") if intrinsic else label)
        row.setdefault("sceneVersion", None)
        row["originLocked"] = row["origin"] in ("real", "sim")
        if not row["originLocked"] and origin:
            row.update(origin=origin, originNote="手动标注")
        if row["type"] == "map" and row.get("hasGrid"):
            by_version.setdefault(row["version"], []).append(row["id"])

    # A copied grid can have the same digest but belong to a different site.
    for row in items.values():
        if row["type"] == "sim" and row["mode"] == "grid":
            matches = by_version.get(row.get("mapId"), [])
            if "sourceMapId" in row:
                if row["sourceMapId"] in matches:
                    row["source"] = row["sourceMapId"]
            elif len(matches) == 1:
                row["source"] = matches[0]
    for row in sorted(items.values(), key=lambda r: r.get("mode") == "grid"):
        source = items.get(row.get("source"))
        if not source:
            continue
        if not row["sceneLocked"] and source["sceneId"]:
            row.update(sceneId=source["sceneId"], scene=source["scene"],
                       sceneVersion=source["sceneVersion"], sceneLocked=True)
        if not row["originLocked"] and source["origin"] in ("real", "sim"):
            row.update(origin=source["origin"], originNote="来源录包 · " + source["originNote"], originLocked=True)


def classify(data, rows):
    """Only annotate missing provenance. Omitted fields keep their current values."""
    update_scene = "sceneId" in data or "scene" in data
    key, title = data.get("sceneId"), data.get("scene")
    if update_scene:
        if key == title == "":
            key = title = None
        elif (not scene_key(key) or not isinstance(title, str) or not 1 <= len(title.strip()) <= 100
              or re.search(r"[\x00-\x1f]", title)):
            raise ValueError("请选择场景或填写有效的场地名称")
        else:
            title = scene_name(key, title.strip())
    origin = data.get("origin")
    if "origin" in data and origin not in ("real", "sim", "unknown"):
        raise ValueError("来源无效")
    if any(row["deleted"] for row in rows):
        raise ValueError("请先恢复已删除的资源")
    changed = 0
    with database() as db:
        for row in rows:
            scene = update_scene and not row["sceneLocked"]
            source = origin and not row["originLocked"]
            if not (scene or source):
                continue
            changed += 1
            db.execute("INSERT OR IGNORE INTO resource_tags(id) VALUES(?)", (row["id"],))
            if scene:
                db.execute("UPDATE resource_tags SET scene_id=?,scene=? WHERE id=?", (key, title, row["id"]))
            if source:
                db.execute("UPDATE resource_tags SET origin=? WHERE id=?",
                           (None if origin == "unknown" else origin, row["id"]))
        if not changed:
            raise ValueError("资源已有明确来源或场景，无法覆盖")
    return {"updated": changed}
