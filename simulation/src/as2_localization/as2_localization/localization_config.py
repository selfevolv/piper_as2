"""Simulation adapters for the frozen FAST-LIO and robot_localization inputs."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path

import numpy as np
import yaml

from .tracking import experimental


ONBOARD = Path(__file__).resolve().parents[4] / "onboard"
MAPPING = ONBOARD / "mapping"


def fastlio_settings():
    data = (MAPPING / "fastlio/fastlio.yaml").read_bytes()
    manifest = json.loads((ONBOARD / "navigation/config/configuration.json").read_bytes())
    if hashlib.sha256(data).hexdigest() != manifest["fastlio_sha256"]:
        raise ValueError("fastlio.yaml does not match configuration.json")
    # FAST-LIO drains on its wall timer before the simulator advances /clock.
    # Its scan and IMU measurements carry the simulated acquisition times.
    return yaml.safe_load(data)["/**"]


def filter_mode():
    mode = os.getenv("AS2_EKF") or "lio"
    if mode != "lio" and not (experimental() and os.getenv("AS2_NAV_BENCH") == "1"
                              and mode in ("off", "fusion", "slip")):
        raise ValueError("AS2_EKF overrides require an experimental navigation benchmark")
    return mode


def ekf_settings(mode):
    settings = yaml.safe_load((MAPPING / "localization/ekf.yaml").read_bytes())["as2_ekf"]["ros__parameters"]
    settings["use_sim_time"] = True
    if mode in ("fusion", "slip"):
        settings.update(twist0="/bench_filter/velocity", twist0_config=[i in (6, 7) for i in range(15)])
    return settings


def odometry_frames():
    spec = importlib.util.spec_from_file_location("as2_nav_sensors", MAPPING / "localization/nav_sensors.py")
    sensors = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sensors)
    # The simulated LiDAR and IMU share the chassis origin and axes.
    return sensors.Frames([0., 0., 0., 0., 0., 0., 1.])


def pose_covariance(reference, covariance):
    # nav_sensors.receive uses the same fixed odom basis for position and angle.
    basis = np.zeros((6, 6))
    basis[:3, :3] = basis[3:, 3:] = reference[:3, :3]
    return (basis @ np.asarray(covariance).reshape(6, 6) @ basis.T).ravel().tolist()
