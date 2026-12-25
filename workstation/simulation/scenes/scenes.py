"""Read-only local scene registry. The HTTP service never fetches or compiles assets."""

import hashlib
import json
import re
from functools import lru_cache
from runtime.config.runtime_config import ROOT, use_localization_package

# Use the same MJCF digest as the simulator without importing ROS or MuJoCo.
use_localization_package()
from as2_localization.arena_scene import SCENE, WALLS as WALLS
from as2_localization.levels import Levels

BUILT = ROOT / ".cache/sim-scenes/built"
INDOOR = dict(id="arena", name="室内实验场", version=SCENE)
ASSETS = {"world.glb": "model/gltf-binary", "height.bin": "application/octet-stream"}


def metadata(key):
    if key == Levels.key:
        return Levels().metadata()
    if key == "arena":
        return INDOOR.copy()
    if not isinstance(key, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", key):
        raise ValueError("无效的场景编号")
    folder = BUILT / key
    try:
        manifest = folder / "scene.json"
        if folder.resolve() != folder or manifest.is_symlink() or manifest.stat().st_size > 65536:
            raise ValueError
        data = json.loads(manifest.read_text("utf8"))
        version = data.pop("version")
        digest = hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()
        if data["id"] != key or digest != version:
            raise ValueError
        for name in ("world.glb", "height.bin", "walls.bin"):
            path = folder / name
            if path.is_symlink() or not path.is_file() or len(data["hashes"][name]) != 64:
                raise ValueError
        prefix = f"/api/scenes/{key}/"
        data.update(version=version, model=prefix + "world.glb?v=" + version)
        data["terrain"]["url"] = prefix + "height.bin?v=" + version
        return data
    except (OSError, TypeError, KeyError, ValueError, AttributeError):
        raise ValueError("场景资源缺失或已更改，请重新编译场景") from None


def catalog():
    entries = [INDOOR, Levels().metadata()]
    for folder in sorted(
        BUILT.glob("*/scene.json"), key=lambda p: (p.parent.name.startswith("niosh"), p.parent.name)
    ):
        try:
            if folder.parent.name not in ("arena", Levels.key):
                entries.append(metadata(folder.parent.name))
        except ValueError:
            continue
    return entries


@lru_cache(maxsize=64)
def checksum(path, mtime_ns, size):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def asset(key, name, version=None):
    if name not in ASSETS or key in ("arena", Levels.key):
        raise ValueError
    meta = metadata(key)
    if version and version != meta["version"]:
        raise ValueError
    path = BUILT / key / name
    stat = path.stat()
    if checksum(path, stat.st_mtime_ns, stat.st_size) != meta["hashes"][name]:
        raise ValueError
    return path
