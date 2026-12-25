"""Shared FAST-LIO pose conversion and offline viewer format."""
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
from scipy.spatial.transform import Rotation


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "workstation"))
from mapping.registration.local_map import encode_map, level_basis


def trajectory(data, up):
    poses = []
    basis = np.eye(3)
    if up is not None:
        z = np.asarray(up, dtype=float)
        if not 8 < np.linalg.norm(z) < 12:
            raise ValueError("expected static specific force in m/s^2")
        basis = level_basis(z / np.linalg.norm(z))
    for stamp, x, y, z, *quat in data['poses']:
        if poses and stamp <= poses[-1]['stamp_ns']:
            raise ValueError("unordered poses")
        pose = np.eye(4)
        pose[:3, :3] = basis @ Rotation.from_quat(quat).as_matrix()
        pose[:3, 3] = basis @ [x,y,z]
        if not np.isfinite(pose).all():
            raise ValueError("invalid pose")
        poses.append(dict(stamp_ns=stamp,stage="map",map_T_sensor=pose.tolist(),
                          rmse_m=None,overlap=None))
    if not poses:
        raise ValueError('missing trajectory')
    return basis, poses


def export(output, basis, poses, model, *, up, scans, source_poses, **extra):
    xyz = np.asarray([p["map_T_sensor"] for p in poses])[:,:3,3]
    raw = encode_map(model)
    meta = dict(method="fast_lio",frame="level" if up is not None else "camera_init",
                basis_from_camera_init=basis.tolist(),child="body",calibrated=False,
                source_poses=source_poses, map_points=len(model),map_scans=scans,localized=0, **extra,
                map_sha256=hashlib.sha256(raw).hexdigest(),
                max_distance_m=float(np.linalg.norm(xyz-xyz[0],axis=1).max()),
                end_distance_m=float(np.linalg.norm(xyz[-1]-xyz[0])),
                max_step_m=float(np.linalg.norm(np.diff(xyz,axis=0),axis=1).max(initial=0)))
    output.mkdir()
    (output/'map.ply').write_bytes(raw)
    (output/'trajectory.json').write_text(json.dumps(dict(**meta,poses=poses),allow_nan=False))
    print(json.dumps(meta))
