"""Source-explicit read views. No device transport, automatic fallback or command routing."""
from simulation.evaluation.episodes import latest
from math import cos, isfinite, sin, hypot

JOINTS = tuple(f"{leg}_{part}_joint" for leg in ("FR", "FL", "RR", "RL")
               for part in ("hip", "thigh", "calf"))


def scalar(v):
    return v if type(v) in (float, int) and abs(v) < 1e100 and isfinite(v) else None


def vector(v, size):
    if isinstance(v, list) and len(v) == size and all(scalar(x) is not None for x in v):
        return v
    return None


def view(source, status, coordinates, **values):
    state = dict(schema=1, source=source, status=status, coordinates=coordinates, valid=False,
                 frame=None, instance=None, time=None, clock=None, position_m=None,
                 quaternion_wxyz=None, joints_rad={}, arms=[])
    state.update(values)
    state["joints_rad"] = {name: scalar(state["joints_rad"].get(name)) for name in JOINTS}
    return state


def physical(sample):
    return view("mujoco", sample["status"], "world_z_up", clock="simulation_s",
                **{k:v for k,v in sample.items() if k not in ("source", "status")})


def snapshot(record):
    samples = record["samples"]
    low = samples.get("rt/lf/lowstate") or {}
    sport = samples.get("rt/lf/sportmodestate") or {}
    q = None
    for s in (low, sport):
        candidate = vector((s.get("imu_state") or {}).get("quaternion"), 4)
        if candidate and abs(hypot(*candidate)-1) < .06:
            q = candidate
            break
    position = vector(sport.get("position"), 3)
    motors = low.get("motor_state") or []
    joints = {name:scalar(m.get("q")) for name, m in zip(JOINTS, motors) if isinstance(m, dict)}
    return view("snapshot", "historical", "device_report", instance=record["file"],
                report_ended=record["ended"], synchronized=False, position_m=position,
                quaternion_wxyz=q, joints_rad=joints,
                valid=q is not None or position is not None or any(x is not None for x in joints.values()))


def episode_frame(episode, index):
    sample = episode["frames"][index]
    x, y, yaw = sample["pose_m_rad"]
    return view("episode", sample["phase"], "synthetic_base_footprint",
                instance=episode["id"], map_id=episode["scene"]["id"],
                frame=index, time=sample["t"], clock="monotonic_elapsed_s",
                valid=sample["localized"], position_m=[x,y,0.],
                quaternion_wxyz=[cos(yaw/2),0.,0.,sin(yaw/2)],
                arms=sample["quest"]["arms"], body_delta_m_rad=sample["quest"]["body_delta"])


def read(server, params, snapshots):
    if any(len(v) != 1 for v in params.values()):
        return 400, {"error": "请指定唯一来源和索引"}
    source = params.get("source", [None])[0]
    allowed = {"source", "index"} if source in ("snapshot", "episode") else {"source"}
    if params.keys()-allowed:
        return 400, {"error": "不支持此参数"}
    if source == "mujoco":
        status, sample = server.simulation.request("state")
        return status, physical(sample)
    if source not in ("snapshot", "episode"):
        return 400, {"error": "需要指定 mujoco、episode 或 snapshot"}
    raw = params.get("index", ["0"])[0]
    if len(raw) > 8 or not raw.isascii() or not raw.isdecimal():
        return 400, {"error": "索引必须是非负整数"}
    index = int(raw)
    try:
        if source == "snapshot":
            return 200, snapshot(snapshots()[index])
        return 200, episode_frame(latest(), index)
    except (IndexError, KeyError, ValueError, TypeError, OSError, AttributeError, OverflowError):
        return 404, {"error": "没有对应的本机记录或格式无效"}
