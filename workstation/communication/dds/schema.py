"""Sensor allowlist. Import official IDL only in the isolated DDS worker."""

from runtime.config.runtime_config import ROOT as root
import sys
from importlib.metadata import version
from cyclonedds.idl import make_idl_struct, annotations, types
from rosbags.typesys import Stores, get_typestore

if version("cyclonedds") != "0.10.2":
    raise RuntimeError("Use the validated Python 3.10 / CycloneDDS 0.10.2 environment")
sys.path.insert(0, str(root / ".cache/sdk2py"))
from unitree_sdk2py.idl import unitree_go, unitree_hg, sensor_msgs, std_msgs, geometry_msgs, nav_msgs

go = unitree_go.msg.dds_
hg = unitree_hg.msg.dds_
geom = geometry_msgs.msg.dds_
Header = std_msgs.msg.dds_.Header_
ROS = get_typestore(Stores.ROS2_FOXY)


# Derive missing DDS declarations from the very same Foxy schema used to decode bags.
# Only the fixed types below are registered. Never accept a type from a remote peer.
_named = {"std_msgs/msg/Header": Header, "geometry_msgs/msg/Vector3": geom.Vector3_,
          "geometry_msgs/msg/Quaternion": geom.Quaternion_}


def field_type(spec):
    kind, value = spec
    if kind.name == "NAME":
        return _named[value]
    item, size = value
    if kind.name == "BASE" and not size:
        return {"float32": types.float32, "float64": types.float64, "string": str}[item]
    if kind.name == "ARRAY":
        return types.array[field_type(item), size]
    if kind.name == "SEQUENCE" and not size:
        return types.sequence[field_type(item)]
    raise ValueError(f"Unsupported DDS field {spec}")


def declare(package, message):
    ros = f"{package}/msg/{message}"
    fields = {key: field_type(spec) for key, spec in ROS.fielddefs[ros][1]}
    cls = make_idl_struct(message + "_", f"{package}.msg.dds_.{message}_", fields)
    cls.__module__ = __name__
    _named[ros] = annotations.final(cls)
    return cls


Imu_ = declare("sensor_msgs", "Imu")
JointState_ = declare("sensor_msgs", "JointState")
LaserScan_ = declare("sensor_msgs", "LaserScan")
Transform_ = declare("geometry_msgs", "Transform")
TransformStamped_ = declare("geometry_msgs", "TransformStamped")
TFMessage_ = declare("tf2_msgs", "TFMessage")


CLOUD = "rt/utlidar/cloud_livox_mid360"
LASER_IMU = "rt/utlidar/imu_livox_mid360"
VIDEO = "rt/frontvideostream"
POINT = sensor_msgs.msg.dds_.PointCloud2_
ROBOT = {
    "rt/odom": nav_msgs.msg.dds_.Odometry_,
    "rt/imu": Imu_,
    "rt/joint_states": JointState_,
    "rt/tf": TFMessage_,
    "rt/tf_static": TFMessage_,
    "rt/scan": LaserScan_,
    CLOUD: POINT,
    LASER_IMU: Imu_,
    "rt/utlidar/lidar_state": go.LidarState_,
    "rt/sportmodestate": go.SportModeState_,
    "rt/lf/sportmodestate": go.SportModeState_,
    "rt/lowstate": hg.LowState_,
    "rt/lowstate_raw": hg.LowState_,
    "rt/lf/lowstate": hg.LowState_,
    "rt/secondary_imu": hg.IMUState_,
    "rt/lf/secondary_imu": hg.IMUState_,
    "rt/lf/bmsstate": hg.BmsState_,
    "rt/lf/secondary_bmsstate": hg.BmsState_,
    "rt/lf/mainboardstate": hg.MainBoardState_,
    VIDEO: go.Go2FrontVideoData_,
    "rt/uwbstate": go.UwbState_,
    "rt/wirelesscontroller": go.WirelessController_,
    "rt/wirelesscontroller_unprocessed": go.WirelessController_,
    "rt/utlidar/robot_pose": geom.PoseStamped_,
    "rt/utlidar/range_info": geom.PointStamped_,
    "rt/uslam/frontend/cloud_world_ds": POINT,
    "rt/uslam/localization/cloud_world": POINT,
    "rt/uslam/navigation/global_path": POINT,
    "rt/uslam/frontend/odom": nav_msgs.msg.dds_.Odometry_,
    "rt/uslam/localization/odom": nav_msgs.msg.dds_.Odometry_,
    "rt/lio_sam_ros2/mapping/odometry": nav_msgs.msg.dds_.Odometry_,
}


def name(cls):
    return cls.__idl_typename__.replace(".", "::")


def ros_name(cls):
    return name(cls).replace("::msg::dds_::", "/msg/").rstrip("_")


def decode(cls, raw):
    if ros_name(cls) in ROS.types:
        return ROS.deserialize_cdr(raw, ros_name(cls))
    return cls.deserialize(raw)
