"""Convert one closed AS2 recording to a calibrated FAST-LIVO2 replay."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

import cv2
import numpy as np
from rosbags.rosbag1 import Writer
from rosbags.typesys import Stores, get_typestore

ONBOARD = Path(__file__).resolve().parents[2] / "onboard"
sys.path.extend(str(ONBOARD / part) for part in ("data", "mapping/fastlio", "mapping/localization"))
from profile_as2 import TOPICS, stamp_ns
from visual_survey import Camera


def parameters(camera):
    # Rectification in visual_survey keeps K. FAST-LIVO2 takes optical_from_lidar.
    optical = np.linalg.inv(camera.mount)
    fx, fy, cx, cy = map(float, camera.doc["intrinsics"])
    w, h = camera.doc["size"]
    return dict(
        laserMapping=dict(cam_model="Pinhole", cam_width=w, cam_height=h, scale=1.0,
                          cam_fx=fx, cam_fy=fy, cam_cx=cx, cam_cy=cy,
                          cam_d0=0., cam_d1=0., cam_d2=0., cam_d3=0.),
        extrin_calib=dict(extrinsic_T=[0.] * 3, extrinsic_R=np.eye(3).ravel().tolist(),
                          Rcl=optical[:3, :3].ravel().tolist(), Pcl=optical[:3, 3].tolist()),
        preprocess=dict(lidar_type=6, scan_line=128, blind=0.08),
        time_offset=dict(img_time_offset=0.0))


def check_cloud(cloud, stamp):
    layout = {f.name: (f.datatype, f.count) for f in cloud.fields}
    required = dict(x=7, y=7, z=7, intensity=7, timestamp=8, ring=4)
    if (cloud.is_bigendian or not cloud.width or not cloud.height
            or cloud.row_step < cloud.point_step * cloud.width
            or cloud.row_step * cloud.height != len(cloud.data)
            or any(layout.get(k) != (v, 1) for k, v in required.items())
            or any(f.name in required and f.offset + {4: 2, 7: 4, 8: 8}[f.datatype] > cloud.point_step
                   for f in cloud.fields)):
        raise ValueError("Unexpected JT128 PointCloud2 layout")
    offset = next(f.offset for f in cloud.fields if f.name == "timestamp")
    times = np.ndarray((cloud.height, cloud.width), "<f8", cloud.data, offset,
                       (cloud.row_step, cloud.point_step)).ravel()
    # Same JT128 absolute-second clock contract as lio_session.validate.
    if (not np.isfinite(times).all() or np.any(np.diff(times) < 0)
            or abs(times[0]*1e9 - stamp) > 1_000_000 or not 0 < times[-1] - times[0] < .15):
        raise ValueError("Invalid per-point JT128 times")


def convert(folder, output):
    bag, = folder.glob("*.db3")
    camera = Camera(folder.with_suffix(".camera.sqlite"))
    offset = camera.clock["offset_ns"] if camera.clock else camera.doc["offset_ns"]
    store = get_typestore(Stores.ROS2_HUMBLE)
    noetic = get_typestore(Stores.ROS1_NOETIC)
    output.mkdir()
    kinds = ["sensor_msgs/msg/" + name for name in ("PointCloud2", "Imu", "Image")]
    with Writer(output / "as2.bag") as writer, closing(sqlite3.connect(
            bag.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        links = [writer.add_connection(topic, kind, typestore=noetic) for topic, kind in
                 zip(("/lidar_points", "/lidar_imu", "/front/image"), kinds)]
        last = {}
        for topic, kind, raw in db.execute(
                "SELECT t.name,t.type,m.data FROM messages m JOIN topics t ON m.topic_id=t.id "
                "WHERE t.name IN (?,?) ORDER BY m.id", TOPICS):
            i = TOPICS.index(topic)
            stamp = stamp_ns(raw)
            if kind != kinds[i] or stamp <= last.get(i, -1) or raw[:2] != b"\x00\x01":
                raise ValueError(f"Invalid {topic} message or time")
            last[i] = stamp
            if i == 0:
                check_cloud(store.deserialize_cdr(raw, kind), stamp)
            writer.write(links[i], stamp, store.cdr_to_ros1(raw, kind))
        if len(last) != 2:
            raise ValueError("Missing JT128 or IMU data")

        types = noetic.types
        with closing(sqlite3.connect(camera.uri, uri=True)) as video:
            for pts, jpeg in video.execute("SELECT pts_ns,jpeg FROM frames ORDER BY pts_ns"):
                stamp = pts + offset
                image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
                if image is None or list(image.shape[1::-1]) != camera.doc["size"]:
                    raise ValueError("Image does not match camera calibration")
                rectified = cv2.remap(image, *camera.maps, cv2.INTER_LINEAR)
                time = types["builtin_interfaces/msg/Time"](*divmod(stamp, 10**9))
                header = types["std_msgs/msg/Header"](0, time, "front_optical")
                msg = types[kinds[2]](header, *image.shape[:2], "bgr8", 0,
                                      image.shape[1]*3, rectified.ravel())
                writer.write(links[2], stamp, noetic.serialize_ros1(msg, kinds[2]))
    (output / "as2.yaml").write_text(json.dumps(parameters(camera), allow_nan=False))
    (output / "source.json").write_text(json.dumps(dict(
        recording=folder.name, calibration=camera.doc, offset_ns=offset, clock=camera.clock)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("output", type=Path)
    convert(**vars(parser.parse_args()))
