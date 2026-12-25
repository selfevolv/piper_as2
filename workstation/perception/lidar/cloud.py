"""PointCloud2 extraction shared with the macOS viewer."""

import numpy as np

ALL = {1: "i1", 2: "u1", 3: "i2", 4: "u2", 5: "i4", 6: "u4", 7: "f4", 8: "f8"}


def field_values(message, field):
    """Zero-copy view using the device layout, including row padding and byte order."""
    raw = message.data
    if not isinstance(raw, (bytes, bytearray, np.ndarray, memoryview)):
        raw = bytes(raw)
    dtype = (">" if message.is_bigendian else "<") + ALL[field.datatype]
    return np.ndarray((message.height, message.width), dtype=dtype, buffer=raw,
                      offset=field.offset, strides=(message.row_step, message.point_step))


def point_fields(message):
    """Named NumPy views of scalar PointCloud2 fields, respecting both strides."""
    width, height = message.width, message.height
    step, row = message.point_step, message.row_step
    if row < width * step or len(message.data) != height * row:
        raise ValueError("PointCloud2 的行宽与数据长度不一致")
    fields = {}
    for f in message.fields:
        if f.count != 1 or f.datatype not in ALL or not f.name or f.name == "_":
            continue
        dtype = np.dtype((">" if message.is_bigendian else "<") + ALL[f.datatype])
        if not 0 <= f.offset <= step - dtype.itemsize or f.name in fields:
            raise ValueError(f"PointCloud2 字段布局无效或重复 {f.name}")
        fields[f.name] = (field_values(message, f)
                          if width and height else np.empty((height, width), dtype))
    for axis in "xyz":
        if axis not in fields or fields[axis].dtype.kind != "f":
            raise ValueError(f"PointCloud2 缺少可用的 {axis} 浮点字段")
    return fields


def coordinates(fields, max_points, intensity=False):
    stride = max(1, (fields["x"].size + max_points - 1) // max_points)
    axes = ["x", "y", "z"]
    if intensity and "intensity" in fields:
        axes.append("intensity")
    with np.errstate(over="ignore", invalid="ignore"):
        xyz = np.column_stack([fields[k].ravel()[::stride] for k in axes]).astype("<f4", copy=False)
    valid = np.isfinite(xyz[:, :3]).all(axis=1)
    return xyz if valid.all() else xyz[valid]


def cloud_values(message, max_points, intensity=False):
    return coordinates(point_fields(message), max_points, intensity)


def cloud_xyz(message, max_points):
    return cloud_values(message, max_points)
