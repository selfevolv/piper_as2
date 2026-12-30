"""FAST-LIO session for live mapping on the isolated loopback domain."""
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import time
import uuid

import numpy as np
import rclpy
from rclpy.serialization import deserialize_message
from sensor_msgs.msg import PointCloud2, Imu
from nav_msgs.msg import Odometry
from std_srvs.srv import Trigger
from profile_as2 import TOPICS, stamp_ns

BIN = 'ros2_ws/install/fast_lio/lib/fast_lio/fastlio_mapping'
PARAMS = str(Path(__file__).resolve().with_name("fastlio.yaml"))


def validate(streams, idx, key, kind, raw):
    if key not in streams or raw[:2] != b'\x00\x01':
        raise ValueError('unexpected input')
    try:
        stamp = stamp_ns(raw)
    except ValueError as exc:
        raise ValueError('invalid clock') from exc
    rows = streams[key]
    cloud = key == TOPICS[0]
    limit = 150000000 if cloud else 20000000
    if rows and not 0 < stamp-rows[-1][0] <= limit:
        delta = (stamp - rows[-1][0]) / 1e6
        stream = '点云' if cloud else 'IMU'
        raise ValueError(f'{stream}第 {len(rows)+1} 帧间隔 {delta:.3f} ms，要求大于 0 且不超过 {limit//1000000} ms')
    tp = PointCloud2 if cloud else Imu
    if kind!='sensor_msgs/msg/'+tp.__name__:
        raise ValueError('unexpected sensor type')
    msg = deserialize_message(raw,tp)
    if msg.header.frame_id!='hesai_lidar':
        raise ValueError('unrecognized sensor frame')
    end = stamp
    if cloud:
        fields = {f.name:f for f in msg.fields}
        if msg.is_bigendian or not msg.width or not msg.height or msg.row_step<msg.width*msg.point_step:
            raise ValueError('unsupported layout')
        for name,code in dict(x=7,y=7,z=7,intensity=7,ring=4,timestamp=8).items():
            f=fields[name]
            if f.datatype!=code or f.count!=1 or f.offset+{4:2,7:4,8:8}[code]>msg.point_step:
                raise ValueError('unexpected '+name)
        def field(name,dtype):
            return np.ndarray((msg.height,msg.width),dtype=dtype,buffer=msg.data,
                              offset=fields[name].offset,strides=(msg.row_step,msg.point_step)).ravel()
        stamps = field('timestamp','<f8')
        if (not np.isfinite(stamps).all() or np.any(np.diff(stamps)<0)
                or field('ring','<u2').max()!=127 or abs(stamps[0]*1e9-stamp)>1000000
                or not 0 < stamps[-1]-stamps[0] < .15):
            raise ValueError('not the expected 128-ring timing layout')
        end=round(stamps[-1]*1e9)
    else:
        for v in [msg.angular_velocity,msg.linear_acceleration]:
            if not all(map(math.isfinite,(v.x,v.y,v.z))):
                raise ValueError('invalid IMU')
    rows.append((stamp,key,idx,end))
    return msg


def imu_covers(scan, imu):
    return bool(imu) and imu[0][0] < scan[0] and scan[3] < imu[-1][0]


def covered(streams):
    imu=streams[TOPICS[1]]
    if len(imu)<100:
        raise ValueError('insufficient IMU')
    clouds=[r for r in streams[TOPICS[0]] if imu_covers(r, imu)]
    if len(clouds)<30:
        raise ValueError('insufficient fully covered scans')
    print(json.dumps(dict(covered=len(clouds),total=len(streams[TOPICS[0]]),imu=len(imu))),flush=True)
    return clouds


def save_map(node, saver, path):
    future = saver.call_async(Trigger.Request())
    rclpy.spin_until_future_complete(node, future, timeout_sec=30.)
    if not future.done():
        raise TimeoutError('FAST-LIO /map_save timed out')
    response = future.result()
    if not response.success:
        raise RuntimeError(response.message)
    if not path.is_file() or not path.stat().st_size:
        raise RuntimeError('FAST-LIO did not write the requested PCD')


def run_lio(node, feed, bag, scans, snapshot):
    from registered_survey import xyz
    from rclpy.qos import qos_profile_sensor_data

    pubs={TOPICS[0]:node.create_publisher(PointCloud2,'/lidar_points',5),
          TOPICS[1]:node.create_publisher(Imu,'/lidar_imu',256)}
    poses=[]
    output = Path('maps') / (bag+'-'+uuid.uuid4().hex[:8])
    output.mkdir()
    saver = node.create_client(Trigger, '/map_save')
    def ros_time_ns(msg):
        return msg.header.stamp.sec*10**9+msg.header.stamp.nanosec
    def receive(msg):
        pos=msg.pose.pose.position
        q=msg.pose.pose.orientation
        if (msg.header.frame_id,msg.child_frame_id)!=('camera_init','body'):
            raise ValueError('Unexpected FAST-LIO odometry frame')
        poses.append([ros_time_ns(msg),pos.x,pos.y,pos.z,q.x,q.y,q.z,q.w])
        if snapshot.streaming:
            snapshot.update(poses)
        else:
            snapshot.odometry(msg)

    def body(msg):
        scans.collect(ros_time_ns(msg), xyz(msg))
        if snapshot.streaming:
            snapshot.update(poses)

    node.create_subscription(Odometry,'/Odometry',receive,100)
    if not snapshot.streaming:
        node.create_subscription(PointCloud2, '/cloud_registered', snapshot.receive, qos_profile_sensor_data)
    node.create_subscription(PointCloud2, '/cloud_registered_body', body, qos_profile_sensor_data)
    pcd = output.resolve() / 'fastlio.pcd'
    args = [BIN, '--ros-args', '--params-file', PARAMS,
            '-p', 'publish.scan_publish_en:=true', '-p', 'pcd_save.pcd_save_en:=true',
            '-p', 'pcd_save.interval:=-1', '-p', 'pcd_save.leaf_size:=0.05',
            '-p', f'map_file_path:={pcd}']
    proc=subprocess.Popen(args,
                          env=dict(os.environ,AS2_REPLAY_ONLY='1'))
    try:
        until=time.monotonic()+8
        while not all(node.count_subscribers(t) for t in ('/lidar_points','/lidar_imu')):
            if proc.poll()!=None or time.monotonic()>until:
                raise RuntimeError('FAST-LIO unavailable')
            rclpy.spin_once(node,timeout_sec=.05)
        if not saver.wait_for_service(timeout_sec=5.0):
            raise RuntimeError('FAST-LIO /map_save unavailable')
        count = feed(pubs, proc)
        until=time.monotonic()+1.0
        while time.monotonic()<until:
            rclpy.spin_once(node,timeout_sec=.05)
        if not poses or not np.isfinite(poses).all() or proc.poll()!=None:
            raise RuntimeError('no usable odometry')
        save_map(node, saver, pcd)
        return output, poses, count
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


def finish(output, poses, scans, bag, survey, progress):
    pcd = output / 'fastlio.pcd'
    # FAST-LIVO2 retains the original sweeps and rgb.bag instead of writing
    # an intermediate FAST-LIO PCD. Both use the same RTAB-Map export.
    native = (output/'result/complete').is_file()
    original = poses
    if not native:
        pcd.rename(output/'fastlio-original.pcd')
    poses = survey.finish(output, poses, progress)
    result=dict(odom=len(poses),last_xyz=poses[-1][1:4],calibrated=False,
                output=str(output), scans=scans)
    result.update(algorithm=survey.graph.algorithm,cleanup=survey.graph.cleanup)
    result["alignment"] = survey.alignment
    if native:
        # Join native and optimized poses by exposure stamp. RTAB corrections
        # must never be baked into the independently archived camera_init RGB.
        result["nativeRgb"] = dict(job=bag, frame="camera_init", poses=original)
    if survey.graph.mem.camera:
        camera = survey.graph.mem.camera
        result["visual"] = dict(calibration=camera.doc, stats=survey.graph.mem.stats, clock=camera.clock)
        if camera.doc.get("calibrate_camera"):
            result["visual"]["initial"] = camera.initial
    (output/'poses.json').write_text(json.dumps(dict(**result,job=bag,poses=poses,rtabGrid=survey.native_grid)))
    print(json.dumps(result),flush=True)
    return result
