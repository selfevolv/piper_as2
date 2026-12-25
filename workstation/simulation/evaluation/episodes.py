"""Read and export existing demonstrations without starting a simulator."""
import json
from pathlib import Path


def latest(directory=Path(__file__).resolve().parents[3]/".cache/lab/episodes"):
    files = [p for p in directory.glob("*.json") if len(p.stem) == 32
             and not p.is_symlink() and p.is_file() and p.stat().st_size <= 32*2**20]
    if not files:
        raise ValueError("未找到演示记录")
    return json.loads(max(files, key=lambda p:p.stat().st_mtime_ns).read_text(encoding="utf8"))


def training_arrays(doc):
    import numpy as np
    if (doc.get("source") != "offline_kinematic" or doc.get("schema") != 1 or
            doc.get("physical_feedback") is not False or not doc["frames"]):
        raise ValueError("expected offline demonstration")
    frames = doc["frames"]
    times = np.array([s["t"] for s in frames], dtype=float)
    if np.any(np.diff(times)<0):
        raise ValueError("time reversed")
    arms = [s["quest"]["arms"][0] for s in frames]
    arrays = dict(time_s=times, pose_m_rad=np.array([s["pose_m_rad"] for s in frames]),
                  body_delta=np.array([s["quest"]["body_delta"] for s in frames]),
                  piper=np.array([a["xyz_m"]+a["quat_xyzw"]+[a["gripper_fraction"]] for a in arms]),
                  velocity_mask=np.array([s["velocity"] is not None for s in frames]),
                  velocity=np.array([s["velocity"] or [0.,0.,0.] for s in frames]),
                  source=np.array([s["source"] for s in frames]), map_id=np.array(doc["scene"]["id"]),
                  physical_feedback=np.array(False))
    for key, width in (("pose_m_rad", 3), ("body_delta", 3), ("piper", 8), ("velocity", 3)):
        if arrays[key].shape != (len(times),width) or not np.isfinite(arrays[key]).all():
            raise ValueError("invalid "+key)
    if not np.isfinite(times).all():
        raise ValueError("invalid time")
    return arrays
