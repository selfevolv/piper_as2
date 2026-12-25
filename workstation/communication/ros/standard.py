"""Pure ROS 2 adapters. No writers, no extrapolated calibration or synchronized stamps."""

import math
import numpy as np
from communication.dds.schema import ROS

T = ROS.types


def standard_messages(topic, sample, *, frame="", joint_names=None):
    """Translate a compact snapshot to ROS types. Unknown source time stays zero.

    Caller must choose at most one source per sensor and supply calibrated frames.
    Missing odometry frame/velocity semantics deliberately preclude publishing /odom.
    """
    stamp = sample.get("stamp") or {}
    header = T["std_msgs/msg/Header"](
        T["builtin_interfaces/msg/Time"](stamp.get("sec", 0), stamp.get("nanosec", 0)), frame
    )
    if topic in ("rt/lf/lowstate", "rt/lowstate", "rt/lowstate_raw"):
        motors = sample.get("motor_state", [])[:12]
        if len(motors) == 12 and all(math.isfinite(m[k]) for m in motors for k in ("q", "dq", "tau_est")):
            names = list(joint_names) if joint_names is not None else [f"motor_{i}" for i in range(12)]
            if len(names) != 12 or len(set(names)) != 12:
                raise ValueError("Require 12 distinct, verified motor names")
            yield T["sensor_msgs/msg/JointState"](
                header,
                names,
                *(np.array([m[k] for m in motors], dtype=np.float64) for k in ("q", "dq", "tau_est")),
            )
    if topic in (
        "rt/lowstate",
        "rt/lf/lowstate",
        "rt/lowstate_raw",
        "rt/lf/sportmodestate",
        "rt/sportmodestate",
    ):
        imu = sample["imu_state"]
        w, x, y, z = imu["quaternion"]
        if 0.9 < sum(v * v for v in (w, x, y, z)) < 1.1 and any(imu["accelerometer"]):
            vec = T["geometry_msgs/msg/Vector3"]
            yield T["sensor_msgs/msg/Imu"](
                header,
                T["geometry_msgs/msg/Quaternion"](x, y, z, w),
                np.zeros(9),
                vec(*imu["gyroscope"]),
                np.zeros(9),
                vec(*imu["accelerometer"]),
                np.zeros(9),
            )
    if topic == "rt/lf/bmsstate" and 0 <= sample["soc"] <= 100 and sample["bmsvoltage"][0] > 0:
        cells = [v / 1000 for v in sample["cell_vol"] if v > 0]
        yield T["sensor_msgs/msg/BatteryState"](
            header,
            sample["bmsvoltage"][0] / 1000,
            math.nan,
            sample["current"] / 1000,
            math.nan,
            math.nan,
            math.nan,
            sample["soc"] / 100,
            0,
            0,
            0,
            True,
            np.array(cells, dtype=np.float32),
            np.array([], dtype=np.float32),
            "",
            "",
        )
