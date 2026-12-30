"""Read local occupancy grids, their source files and optional reference matches."""
import base64
import hashlib
import zlib
from io import BytesIO
import json
from pathlib import Path

from data.library.file_digest import sha256

MAP = Path(__file__).resolve().parents[3] / ".cache/as2-nav-walk"


def plan_reason(grid):
    """Grid availability only. The onboard loader separately validates the localization cloud."""
    if not grid:
        return "缺少导航栅格，三维点云不能直接规划路径"
    if not grid["cells"]["free"]:
        return "栅格中没有已观测的空闲区域"
    return ""


def grid_version(config, image):
    """Fingerprint original YAML followed by encoded image bytes, as in ROS lio_map.revision."""
    return sha256(image, hashlib.sha256(config))


def _metadata(raw):
    from ruamel.yaml import YAML
    from ruamel.yaml.error import YAMLError

    try:
        meta = YAML(typ="safe").load(raw)
    except YAMLError as exc:
        raise ValueError("无法解析地图 YAML") from exc
    if not isinstance(meta, dict):
        raise ValueError("缺少地图参数")
    return meta


def _grid_source(folder, *, scene=False):
    files = [folder/"room.yaml", folder/"room.pgm"] if scene else list(folder.iterdir())
    configs = [p for p in files if p.suffix.lower() in (".yaml", ".yml")]
    images = [p for p in files if p.suffix.lower() in (".pgm", ".png")]
    if len(configs) != 1 or configs[0].is_symlink() or configs[0].stat().st_size > 4 * 1024**2:
        raise ValueError("需要一份有效的本地地图 YAML")
    yaml = configs[0]
    raw = yaml.read_bytes()
    meta = _metadata(raw)
    if "image" in meta:
        images = [p for p in images if meta["image"] in (p.name, "./" + p.name)]
    if len(images) != 1 or images[0].is_symlink() or not images[0].is_file():
        raise ValueError("地图图片必须是同目录下的 PGM 或 PNG")
    return yaml, images[0], raw, meta


def grid_sources(folder):
    return _grid_source(folder)[:2]


def read_map(folder=MAP, *, max_cells=None, preview=False, scene=False, include_pixels=True, include_format=False):
    _, image, raw, meta = _grid_source(folder, scene=scene)
    with image.open("rb") as stream:
        result = _decode(stream, meta, max_cells=max_cells, preview=preview, scene=scene, include_pixels=include_pixels)
        stream.seek(0)
        result["version"] = grid_version(raw, stream)
    if include_format:
        result["imageFormat"] = image.suffix[1:].upper()
    return result


def rtab_grid(payload):
    """Decode the paired PGM/YAML without following paths from the manifest."""
    if not isinstance(payload, dict):
        raise ValueError("机载结果缺少 RTAB-Map 原生栅格，请同步新版建图任务")
    try:
        meta = _metadata(payload["yaml"].encode("ascii"))
        stream = zlib.decompressobj()
        pgm = stream.decompress(base64.b64decode(payload["pgm"], validate=True), 16*1024**2 + 1024)
    except (AttributeError, KeyError, TypeError, ValueError, zlib.error) as exc:
        raise ValueError("RTAB-Map 栅格传输格式错误") from exc
    if not stream.eof or stream.unused_data or meta.get("image") != "map.pgm" or not pgm.startswith(b"P5"):
        raise ValueError("RTAB-Map 栅格不完整")
    grid = _decode(BytesIO(pgm), meta, max_cells=None, preview=False, scene=False, include_pixels=True)
    if grid["resolution"] != .05:
        raise ValueError("RTAB-Map 栅格分辨率与机载配置不匹配")
    return grid


def scene_grid(files, version, *, include_pixels):
    """Decode the exact snapshot already verified against the scene survey."""
    meta = _metadata(files["room.yaml"])
    if "image" in meta and meta["image"] not in ("room.pgm", "./room.pgm"):
        raise ValueError("场景栅格必须引用同目录的 room.pgm")
    grid = _decode(BytesIO(files["room.pgm"]), meta, preview=True, scene=True, include_pixels=include_pixels)
    grid["version"] = version
    return grid


def _decode(image, meta, *, max_cells=None, preview, scene, include_pixels):
    import math
    from PIL import Image

    try:
        res = float(meta["resolution"])
        x, y, yaw = map(float, meta["origin"])
        low, high = float(meta.get("free_thresh", .25)), float(meta.get("occupied_thresh", .65))
        negate = meta.get("negate", 0)
        mode = meta.get("mode", "trinary").lower()
        if (mode not in ("trinary", "scale", "raw") or negate not in (0, 1)
                or not 0 <= low < high <= 1 or res <= 0
                or not all(map(math.isfinite, (res, x, y, yaw)))):
            raise ValueError("地图图片、阈值或坐标参数无效")
        if not preview and (yaw or mode != "trinary"):
            raise ValueError("参考地图与建图输出需要无旋转的三值栅格")
        # Original simulated SLAM files encode unknown as 205 (occupancy ~0.19608).
        # Match the Nav2 runtime fix while keeping their byte-level version stable.
        if (scene and meta.get("image") == "room.pgm" and meta.get("mode") == "trinary"
                and meta.get("negate") == 0 and meta.get("free_thresh") == .25):
            low = .196
        with Image.open(image, formats=("PPM", "PNG")) as source:
            w, h = source.size
            if w*h > (max_cells or 16 * 1024**2):
                raise ValueError("地图超过当前栅格处理内存预算")
            def shade(v):
                if mode == "raw":
                    return 254 if v == 0 else 0 if v == 100 else 127
                p = (v if negate else 255-v) / 255
                return 0 if p >= high else 254 if p <= low else 127
            pixels = source.convert("L").point([shade(i) for i in range(256)])
            if "A" in source.getbands() or "transparency" in source.info:
                alpha = source.convert("RGBA").getchannel("A")
                pixels.paste(127, mask=alpha.point([255]*255+[0]))
            data = pixels.transpose(Image.Transpose.FLIP_TOP_BOTTOM).tobytes()
    except (KeyError, AttributeError, TypeError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("无法解析地图图片或 YAML") from exc
    result = dict(width=w, height=h, resolution=res, origin=[x, y], yaw=yaw, mode=mode,
                  cells=dict(occupied=data.count(0), unknown=data.count(127), free=data.count(254)))
    if include_pixels:
        result["pixels"] = list(data)
    return result


def reference_grid(folder=MAP):
    grid = read_map(folder)
    try:
        report = json.loads((folder/"relocalization.json").read_bytes())
        with (folder / "map.ply").open("rb") as stream:
            ref = sha256(stream)
        if (report["grid"] != grid["version"] or report["reference"] != ref
                or not report["offline_only"] or len(report["matches"]) < 9):
            return grid
        summary = {key: float(report[key]) for key in ("yaw", "radius", "rmse")}
        for key in ("xy", "prior"):
            x, y = report[key]
            summary[key] = [float(x), float(y)]
        summary["count"] = len(report["matches"])
        json.dumps(summary, allow_nan=False)
        grid["replay"] = summary
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return grid
