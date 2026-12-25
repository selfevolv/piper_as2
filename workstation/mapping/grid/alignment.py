"""Rotate one unpublished map bundle in a common, ground-relative map frame."""
import json
import math
from pathlib import Path

import numpy as np

from data.library.file_digest import sha256
from mapping.grid import grid_io
from mapping.grid.grid import rotated_pixels, save_grid
from mapping.registration.local_map import cloud_file, verified_geometry


def _write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding="utf8")


def _digest(path):
    with path.open("rb") as stream:
        return sha256(stream)


def _rotate_grid(folder, grid, rotation):
    pixels, origin = rotated_pixels(grid, rotation)
    resolution = grid["resolution"]
    yaml, image = grid_io.grid_sources(folder)
    save_grid(folder, pixels, resolution, origin)
    for path in (yaml, image):
        if path.name not in ("map.yaml", "map.pgm"):
            path.unlink()
    meta = grid_io.read_map(folder, include_pixels=False)
    path = folder / "grid.json"
    if path.exists():
        previous = json.loads(path.read_bytes())
        for key in ("track", "track3d"):
            if previous.get(key):
                points = np.array(previous[key], dtype=float)
                points[:, :2] = points[:, :2] @ rotation.T
                meta[key] = points.tolist()
    _write(path, meta)
    return meta


def _rotate_cloud(path, rotation):
    if path.suffix.lower() == ".pcd":
        from pypcd4 import PointCloud
        cloud = PointCloud.from_path(path)
        vertices = cloud.pc_data.copy()
        if not len(vertices) or len(vertices) != cloud.points:
            raise ValueError("点云点数不符")
        cloud = PointCloud(cloud.metadata, vertices)
    else:
        from plyfile import PlyData
        cloud = PlyData.read(str(path), mmap=False)
        vertices = cloud["vertex"].data
    # Preserve packed RGB and all other scalar channels.
    for x, y in (("x", "y"), ("normal_x", "normal_y")):
        if x in vertices.dtype.names and y in vertices.dtype.names:
            vertices[x], vertices[y] = rotation @ np.vstack((vertices[x], vertices[y]))
        elif x == "x":
            raise ValueError("点云缺少 XY 坐标")
    if path.suffix.lower() == ".pcd":
        cloud.save(path)
    else:
        cloud.write(str(path))


def _rotate_registration(path, transform):
    data = json.loads(path.read_bytes())
    if "map_T_camera_init" in data:
        data["map_T_camera_init"] = (transform @ data["map_T_camera_init"]).tolist()
    if "sourceTransform" in data:
        # Imports use row vectors. Keep native poses and original source hashes intact.
        frame = data["sourceTransform"]
        frame["G"] = (frame["G"] @ transform[:3, :3].T).tolist()
        frame["offset"] = (transform[:3, :3] @ frame["offset"]).tolist()
    _write(path, data)


def rotate_map(directory: Path, degrees: float) -> dict:
    """Rotate a private staging copy CCW about map (0, 0). Discard stage on error."""
    if not math.isfinite(degrees):
        raise ValueError("地图角度无效")
    if (directory / "memory.db").exists():
        raise ValueError("续建地图的 RTAB-Map 数据库使用固定坐标系，无法旋转")
    info_path = directory / "info.json"
    info = json.loads(info_path.read_bytes())
    grid = grid_io.read_map(directory)
    if info.get("version", grid["version"]) != grid["version"]:
        raise ValueError("地图栅格摘要不一致")
    if info.get("pcd"):
        verified_geometry(directory, info, grid["version"])
    cloud = cloud_file(directory)
    poses = directory / "poses.json"
    registration = directory / "registration.json"
    static = directory / "static.xyz"
    files = {"cloudSha256": cloud, "trajectorySha256": poses,
             "registrationSha256": registration, "staticSha256": static}
    for key, path in files.items():
        if info.get("pcd") and path != static:
            continue  # verified_geometry already checked these files.
        if key in info and (not path or not path.is_file() or _digest(path) != info[key]):
            raise ValueError("地图文件摘要不一致 " + key)

    angle = math.radians(degrees)
    c, s = math.cos(angle), math.sin(angle)
    transform = np.eye(4)
    transform[:2, :2] = np.round([[c, -s], [s, c]], 15)
    rotation = transform[:2, :2]
    meta = _rotate_grid(directory, grid, rotation)
    if cloud:
        _rotate_cloud(cloud, rotation)
    if poses.exists():
        rows = json.loads(poses.read_bytes())
        for row in rows:
            row["map_T_sensor"] = (transform @ row["map_T_sensor"]).tolist()
        _write(poses, rows)
    if registration.exists():
        _rotate_registration(registration, transform)
    if static.exists():
        xyz = np.fromfile(static, "<f4").reshape(-1, 3)
        xyz[:, :2] = xyz[:, :2] @ rotation.T
        xyz.tofile(static)
    for key, path in files.items():
        if path and path.exists():
            info[key] = _digest(path)
    info.update(version=meta["version"], rotationDegrees=degrees,
                free=meta["cells"]["free"], occupied=meta["cells"]["occupied"])
    _write(info_path, info)
    return info
