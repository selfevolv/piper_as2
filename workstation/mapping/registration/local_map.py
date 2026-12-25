"""Map files, point cloud conversion and short-range registration. No live input."""
from data.library.file_digest import sha256
import hashlib
import os
import re
from functools import lru_cache
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import numpy as np

from mapping.grid import grid_io

PCD = re.compile(r"pcd-[0-9a-f]{64}")
FILES = ("map.pgm", "map.yaml", "grid.json", "map.ply", "map.pcd", "info.json", "poses.json", "registration.json", "memory.db", "static.xyz")


def encode_cloud(fields, fmt):
    """Write the original scalar types, without PointCloud2 padding or preview sampling."""
    from io import BytesIO
    names = tuple(fields)
    arrays = [v.ravel() for v in fields.values()]
    types = [a.dtype.newbyteorder("<") for a in arrays]
    out = BytesIO()
    if fmt == "ply":
        from plyfile import PlyData, PlyElement
        vertices = np.rec.fromarrays(arrays, dtype=list(zip(names, types)))
        PlyData([PlyElement.describe(vertices, "vertex")], byte_order="<").write(out)
    elif fmt == "pcd":
        from pypcd4 import PointCloud
        PointCloud.from_points(arrays, names, types).save(out)
    else:
        raise ValueError("不支持的点云格式")
    return out.getvalue()


def encode_map(points):
    return encode_cloud(dict(zip("xyz", np.asarray(points, dtype="<f4").T)), "ply")


def cloud_file(folder):
    paths = [p for p in folder.iterdir() if p.suffix.lower() in (".ply", ".pcd")]
    if len(paths) > 1 or any(p.is_symlink() or not p.is_file() for p in paths):
        raise ValueError("请选择一份本地点云")
    return paths[0] if paths else None


def map_files(folder):
    names = [name for name in ("grid.json", "info.json", "poses.json", "registration.json", "memory.db", "static.xyz") if (folder/name).is_file()]
    if any(p.suffix.lower() in (".yaml", ".yml") for p in folder.iterdir()):
        names.extend(p.name for p in grid_io.grid_sources(folder))
    cloud = cloud_file(folder)
    if cloud:
        names.append(cloud.name)
    return names


def catalog_map(folder, info, *, strict):
    """The library requires readable originals. Mapping can list damaged layers."""
    grid = {}
    reason = info.get("planIssue")
    needs_grid = info.get("hasGrid", True) if strict else not reason and info.get("hasGrid") is not False
    if needs_grid:
        try:
            grid = grid_io.read_map(folder, preview=True, include_pixels=False, include_format=strict)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            if strict:
                raise
            reason = "导航栅格不可读"
    try:
        cloud = cloud_file(folder)
    except (OSError, ValueError):
        if strict:
            raise
        cloud = None
    return grid, cloud, reason or grid_io.plan_reason(grid)


def verified_geometry(folder, info, grid_version):
    """Only a jointly published projection may replace the native cloud for localization."""
    if (info.get("algorithm") != "FAST-LIO2" or not grid_version
            or info.get("version") != grid_version or not PCD.fullmatch(str(info.get("pcd")))):
        raise ValueError("旧地图缺少同源 FAST-LIO 点云与轨迹，请重新建图")

    def checked(filename, key):
        path = folder / filename
        if path.is_symlink() or not path.is_file():
            raise ValueError("缺少同源地图文件 " + filename)
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != info.get(key):
            raise ValueError("地图文件摘要不一致 " + filename)
        return raw

    return (checked("map.pcd", "cloudSha256"), checked("poses.json", "trajectorySha256"),
            checked("registration.json", "registrationSha256"))


def open_map(folder, key):
    """Verify and rewind the same handle that will be streamed to the browser."""
    if not PCD.fullmatch(key):
        raise ValueError("无效的地图编号")
    path = folder / (key + ".pcd")
    if path.is_symlink():
        raise ValueError("无效的地图文件")
    stream = path.open("rb")
    try:
        if sha256(stream) != key[4:]:
            raise ValueError("地图文件校验失败")
        stream.seek(0)
        return stream
    except BaseException:
        stream.close()
        raise


def standalone_clouds(folder, names, *, skip_errors=False):
    """Content-addressed bridge files live outside the managed map directories."""
    for path in folder.glob("*.pcd"):
        key = path.stem
        try:
            if not PCD.fullmatch(key) or path.is_symlink() or not path.is_file():
                continue
            stat = path.stat()
        except OSError:
            if skip_errors:
                continue
            raise
        alias = names.get(key, (None,))[0]
        yield path, stat, alias, dict(id=key, mode="pcd", name=alias or "机载点云 " + key[4:12],
                                      hasGrid=False, hasCloud=True, plannable=False,
                                      planReason=grid_io.plan_reason(None))


def read_cloud(path):
    if path is None:
        raise ValueError("地图没有点云")
    from plyfile import PlyData, PlyParseError
    try:
        if path.suffix.lower() == ".pcd":
            from pypcd4 import PointCloud
            data = PointCloud.from_path(path)
            xyz = data.numpy(["x", "y", "z"])
            if len(xyz) != data.points:
                raise ValueError("点数不符")
        else:
            vertices = PlyData.read(str(path))["vertex"]
            xyz = np.column_stack([vertices[k] for k in "xyz"])
        points = np.asarray(xyz, dtype="<f4").reshape(-1, 3)
        points = points[np.isfinite(points).all(axis=1)]
    except (ValueError, KeyError, TypeError, IndexError, EOFError, RuntimeError, PlyParseError) as exc:
        raise ValueError("无法解析点云 XYZ 坐标") from exc
    if not len(points):
        raise ValueError("点云缺少有效的 XYZ 坐标")
    return points


def read_reference_map(folder, meta=None):
    path = cloud_file(folder)
    if path and meta is not None:
        with path.open("rb") as stream:
            if sha256(stream) != meta["map_sha256"]:
                raise ValueError("reference map checksum mismatch")
    points = read_cloud(path)
    if meta is not None and len(points) != meta["map_points"]:
        raise ValueError("reference map point count mismatch")
    return points


@lru_cache(maxsize=1)
def pcl():
    root = Path(__file__).resolve().parents[3] / ".cache/pcl"
    try:
        from sysconfig import get_config_var
        path = root / "python" / ("_as2pcl" + get_config_var("EXT_SUFFIX"))
        spec = spec_from_file_location("_as2pcl", path)
        if os.name == "nt":
            with os.add_dll_directory(str(root / "Library/bin")):
                module = module_from_spec(spec)
        else:
            module = module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    except (ImportError, OSError) as exc:
        raise ValueError("点云处理需要 PCL，请运行 python scripts/setup/setup-pcl.py") from exc


def level_basis(z, min_horizontal=.1):
    """Build map axes from a unit normal. Keep PCL's precision at voxel boundaries."""
    y = np.cross(z, [1., 0., 0.])
    length = np.linalg.norm(y)
    if not np.isfinite(length) or length < min_horizontal:
        raise ValueError("雷达朝向异常")
    y /= length
    return np.vstack([np.cross(y, z), y, z])


def transform(points, pose):
    return points @ pose[:3, :3].T + pose[:3, 3]


def register(points, target, seed, *, iterations=45):
    if len(points) < 100 or np.linalg.matrix_rank(points-points.mean(0)) < 3:
        raise ValueError("insufficient 3D geometry")
    if iterations <= 0:
        raise ValueError("registration did not converge")
    pose, converged, count, unique, rmse = pcl().align(points, target, seed, .12, iterations, 1e-4)
    if count < .7 * len(points) or unique < .35 * len(points):
        raise ValueError("insufficient map overlap")
    if not converged:
        raise ValueError("registration did not converge")
    if rmse > .045:
        raise ValueError("high registration residual")
    return pose.astype(float), rmse, count / len(points)
