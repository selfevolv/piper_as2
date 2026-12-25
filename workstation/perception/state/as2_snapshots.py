"""Allowlisted AS2 report fields shared by the console and the recorder."""
import json
from pathlib import Path

CACHE = Path(__file__).resolve().parents[3] / ".cache" / "sensors"


def body_snapshot(filename="wifi-live.json"):
    """Expose only display fields from an independent, dated test report."""
    path = CACHE / filename
    fields = {
        "rt/lf/sportmodestate": ("mode", "position", "imu_state"),
        "rt/lf/lowstate": ("motor_state", "imu_state"),
        "rt/lf/bmsstate": ("soc", "soh", "current", "bmsvoltage", "temperature"),
        "rt/lf/mainboardstate": ("temperature",),
    }
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        samples = {}
        for topic, keys in fields.items():
            obj = data["metrics"][topic]["sample"]
            samples[topic] = {k: obj[k] for k in keys}
        result = dict(file=path.name, ended=data["ended"], samples=samples)
        json.dumps(result, allow_nan=False)
        return result
    except (OSError, ValueError, KeyError, TypeError):
        return None


def body_snapshots():
    names = ("wifi-paced.json", "wifi-live.json", "wifi-normal.json", "wifi-fast.json",
             "wifi-5min.json", "wired-normal.json")
    return [item for name in names if (item := body_snapshot(name)) is not None]
