"""Pull one factory scan at a time over the paired SSH tunnel."""
from contextlib import suppress
from queue import Empty
import shlex

import anyio
from starlette.websockets import WebSocketDisconnect

from communication.webrtc.ssh_relay import preview_target
from runtime.workers.worker_io import launch, read_lines, send_line, stop_worker
from scripts.deployment import ssh


# No recorder, map, navigation runtime or permanent service is required.
# Only this fixed program crosses SSH. Browser input is never passed to a shell.
_READER = """
import base64, json, math, select, sys, time
from collections import deque
from pathlib import Path
from geometry_msgs.msg import PoseStamped
import numpy as np
import rclpy
from rclpy.qos import QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import PointCloud2
from profile_as2 import ros_node

# Preserve factory odom XYZ for accumulation. Pair the footprint at scan time.
poses = deque(maxlen=128)
try:
    height = float(json.loads((Path.home()/'as2_platform/config/navigation-frames.json').read_text())['transform'][2])
except (OSError, ValueError, KeyError, IndexError, TypeError):
    height = None

def stamp(msg):
    t = msg.header.stamp
    return t.sec*10**9 + t.nanosec

def pose(msg):
    if msg.header.frame_id.lstrip('/') != 'odom':
        return
    t = stamp(msg)
    if poses and t <= poses[-1][0]:
        poses.clear()
    p, q = msg.pose.position, msg.pose.orientation
    yaw = math.atan2(2*(q.w*q.z + q.x*q.y), 1-2*(q.y*q.y + q.z*q.z))
    poses.append((t, np.array([p.x,p.y,p.z]), yaw))

def footprint(t):
    if height is None or len(poses)<2 or not poses[0][0]<=t<=poses[-1][0]:
        return
    while poses[1][0]<t:
        poses.popleft()
    t0,p0,a0 = poses[0]
    t1,p1,a1 = poses[1]
    u = (t-t0)/(t1-t0)
    x,y,z = p0 + (p1-p0)*u
    base = [x,y,z-height,a0 + math.remainder(a1-a0,2*math.pi)*u]
    if np.isfinite(base).all():
        return base

def scan(msg):
    global frame, source
    if msg.header.frame_id.lstrip('/') != 'odom' or (frame and poses and poses[0][0]<=source):
        return
    fields = {f.name:f for f in msg.fields}
    if not msg.width or not msg.height:
        return
    columns = []
    for axis in 'xyz':
        f = fields[axis]
        if f.datatype != 7 or f.count != 1 or f.offset + 4 > msg.point_step:
            raise ValueError('Expected float32 XYZ')
        columns.append(np.ndarray((msg.height,msg.width), '>f4' if msg.is_bigendian else '<f4',
            buffer=msg.data, offset=f.offset, strides=(msg.row_step,msg.point_step)).ravel())
    xyz = np.column_stack(columns)
    xyz = xyz[np.isfinite(xyz).all(axis=1) & (xyz != 0).any(axis=1)]
    if len(xyz):
        source = stamp(msg)
        frame = base64.b64encode(xyz.astype('<f4',copy=False).tobytes()).decode('ascii')

with ros_node('as2_live_preview') as node:
    node.create_subscription(PoseStamped, '/utlidar/robot_pose', pose,
        QoSProfile(depth=128, reliability=ReliabilityPolicy.BEST_EFFORT))
    node.create_subscription(PointCloud2, '/utlidar/cloud_deskewed', scan,
        QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT))
    while select.select([sys.stdin],[],[],10)[0] and sys.stdin.readline():
        frame = ''
        deadline = time.monotonic()+1
        base = None
        while time.monotonic()<deadline:
            rclpy.spin_once(node,timeout_sec=.1)
            if frame:
                base = footprint(source)
                if base or height is None:
                    break
        print('XYZ '+json.dumps(dict(data=frame, pose=base, calibrated=height is not None,
            stamp=str(source) if frame else None, **(dict(height=height) if quest else {}))),flush=True)
"""

_ENV = """set -e
source /opt/ros/foxy/setup.bash
source ~/cyclonedds_ws/install/local_setup.bash
source ~/unitree_ros2/cyclonedds_ws/install/local_setup.bash
export ROS_DOMAIN_ID=0 RMW_IMPLEMENTATION=rmw_cyclonedds_cpp OPENBLAS_NUM_THREADS=1
export CYCLONEDDS_URI='<CycloneDDS><Domain><General><Interfaces><NetworkInterface address="192.168.123.18"/></Interfaces><AllowMulticast>spdp</AllowMulticast></General></Domain></CycloneDDS>'
cd ~/as2_platform/current
exec nice -n 10 python3 -Bu -c """


def open_reader(target, *, quest=False):
    reader = 'quest = ' + repr(quest) + '\n' + _READER
    command = 'bash -c ' + shlex.quote(_ENV + shlex.quote(reader))
    return launch([ssh.SSH[0], *ssh.tunnel_options(target), '-o', 'UpdateHostKeys=no',
                   '-o', 'ClearAllForwardings=yes', *ssh.SSH[1:], command])


def _project_preview(line):
    # Keep the first OpenCV import and the projection off the control event loop.
    from mapping.capture.quest_cloud import project_preview
    return project_preview(line)


async def cloud_stream(ws, *, quest=False):
    await ws.accept()
    owner = ws.app.state.server.session
    peer = owner.conn
    if peer is None or not peer.is_connected:
        return await ws.close(code=1008, reason='请先连接 AS2')
    try:
        target = await preview_target(peer, ws.app.state.server.server_port)
    except ValueError as exc:
        return await ws.close(code=1008, reason=str(exc))
    process = None
    try:
        while True:
            with anyio.fail_after(10):
                if await ws.receive_text() != 'next':
                    return await ws.close(code=1008)
            if owner.conn is not peer or not peer.is_connected:
                return await ws.close(code=1000)
            if process is None:
                process = open_reader(target, quest=quest)
                lines = read_lines(process.stdout)
            send_line(process, 'next')
            while True:
                line = await anyio.to_thread.run_sync(lines.get, True, 8)
                if line is None:
                    raise ConnectionError()
                if line.startswith(b'XYZ '):
                    break
            if owner.conn is not peer or not peer.is_connected:
                return await ws.close(code=1000)
            if not quest:
                await ws.send_text(line[4:].strip().decode('ascii'))
                continue

            # Only the headset needs camera projection and paced delivery.
            projected = await anyio.to_thread.run_sync(_project_preview, line[4:])
            if owner.conn is not peer or not peer.is_connected:
                return await ws.close(code=1000)
            await ws.send_json(projected)
            await anyio.sleep(.2)
    except WebSocketDisconnect:
        pass
    except (OSError, Empty, TimeoutError):
        # The user may have exited the view while SSH was starting.
        with suppress(WebSocketDisconnect):
            await ws.close(code=1011, reason='雷达预览中断，请检查 Orin 连接')
    finally:
        if process is not None:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(stop_worker, process, .5)
