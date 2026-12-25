"""Run the unmodified SCAN planning and tracking pair on an isolated synthetic route.

Run after sourcing the Foxy workspace. Both processes are scoped to a private
namespace and the only velocity consumer is an in-memory kinematic model.
"""
import argparse
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import tempfile
import time
import uuid

import rclpy
from geometry_msgs.msg import PoseStamped, Twist
from nav_msgs.msg import Odometry, Path as Route
from sensor_msgs.msg import PointCloud2, PointField
from scan_planner_msgs.msg import Bspline
import numpy as np
import yaml


def run(root, scenario, as2, output):
    if os.environ.get('ROS_LOCALHOST_ONLY') != '1' or os.environ.get('ROS_DOMAIN_ID') != '108':
        raise RuntimeError("Use localhost on isolated domain 108")
    rclpy.init()
    ns = '/offline_scan_' + uuid.uuid4().hex[:10]
    n = rclpy.create_node('kinematics', namespace=ns)
    body = n.create_publisher(Odometry, 'body_pose', 1)
    sensor = n.create_publisher(Odometry, 'sensor_pose', 1)
    lidar = n.create_publisher(PointCloud2, 'cloud', 1)
    path = n.create_publisher(Route, 'initial_path', 1)
    commands, splines = [], []
    n.create_subscription(Twist, 'test_output', lambda m: commands.append(
        (time.monotonic(), m.linear.x, m.linear.y, m.angular.z)), 1)
    n.create_subscription(Bspline, 'planning/bspline', splines.append, 10)
    params = tempfile.TemporaryDirectory()
    children = []
    config = root/'share/scan_planner/config'
    binaries = root/'lib/scan_planner'
    try:
        for name, file in [('scan_planner_node', 'planner'), ('closed_loop_controller', 'controllers')]:
            settings = yaml.safe_load((config/(file+'.yaml')).read_text())[name]
            if file == 'planner':
                settings['ros__parameters']['fsm.navi_mode'] = 3
            elif as2:
                settings['ros__parameters']['finish_dist'] = .032
            profile = Path(params.name)/(name+'.yaml')
            profile.write_text(yaml.safe_dump({ns+'/'+name:settings}))
            args = [str(binaries/name), '--ros-args', '--params-file', str(profile),
                    '-r', '__ns:='+ns, '-r', 'cmd_vel:=test_output']
            log = tempfile.TemporaryFile(mode='w+')
            children.append((subprocess.Popen(args, stdout=log, stderr=log), log))

        trace = []
        contact = False
        target = (0., -.80) if scenario in ('turn', 'dropout', 'corner') else (1.6, 0.)
        route = Route()
        route.header.frame_id = 'world'
        for k in range(1, 13):
            p = PoseStamped()
            p.header = route.header
            p.pose.position.x, p.pose.position.y = [v*k/12 for v in target]
            p.pose.orientation.w = 1.
            route.poses.append(p)
        cloud = PointCloud2()
        cloud.header.frame_id = 'world'
        cloud.height, cloud.point_step = 1, 12
        cloud.fields = [PointField(name=c, offset=i*4, datatype=7, count=1)
                        for i, c in enumerate('xyz')]
        xy = np.mgrid[-2:3:.1, -2:2:.1].reshape(2, -1).T
        xyz = np.column_stack([xy, np.zeros(len(xy))])
        if scenario == 'wall':
            yz = np.mgrid[-2:2:.04, 0:.9:.04].reshape(2, -1).T
            xyz = np.vstack([xyz, np.column_stack([np.full(len(yz), .85), yz])])
        if scenario == 'corner':
            # A post swept by the rear of the AS2 when turning clockwise.
            xyz = np.vstack([xyz, np.mgrid[-.22:-.16:.012, .31:.37:.012, 0:.24:.02].reshape(3, -1).T])
        cloud.width, cloud.row_step = len(xyz), 12*len(xyz)
        cloud.data = xyz.astype('<f4').tobytes()
        x = y = yaw = vx = vy = w = 0.
        start = prev = time.monotonic()
        sent = lost = None
        next_cloud = 0.
        while time.monotonic()-start < 10:
            rclpy.spin_once(n, timeout_sec=.01)
            now = time.monotonic()
            if any(p.poll() is not None for p, _ in children):
                raise RuntimeError("SCAN process exited")
            if n.count_subscribers(ns+'/test_output') != 1:
                raise RuntimeError('Unexpected output subscriber')
            dt, prev = now-prev, now
            if commands:
                _, vx, vy, w = commands[-1]
            if not all(map(math.isfinite, (vx, vy, w))):
                raise ValueError('Nonfinite velocity')
            if scenario == 'dropout' and abs(w) > 0 and lost is None:
                lost = now
            if sent and (not trace or now-sent-trace[-1][0] >= .02):
                trace.append([round(value, 5) for value in (now-sent, x, y, yaw, vx, vy, w, bool(lost))])
            if lost:
                if now-lost > 1.5:
                    break
                continue
            c, s = math.cos(yaw), math.sin(yaw)
            x += (vx*c-vy*s)*dt
            y += (vx*s+vy*c)*dt
            yaw += w*dt
            if scenario == 'corner':
                # Left hind URDF collision-box center from standing AS2 FK,
                # z=0.206 m. This is a diagnostic witness, not a gait model.
                hx, hy = x-.355*c-.154*s, y-.355*s+.154*c
                if -.22 < hx < -.16 and .31 < hy < .37:
                    contact = True
            msg = Odometry()
            msg.header.frame_id = 'world'
            msg.header.stamp = n.get_clock().now().to_msg()
            pos, q = msg.pose.pose.position, msg.pose.pose.orientation
            pos.x, pos.y, pos.z = x, y, .4
            q.z, q.w = math.sin(yaw/2), math.cos(yaw/2)
            msg.twist.twist.linear.x, msg.twist.twist.linear.y = vx*c-vy*s, vx*s+vy*c
            body.publish(msg)
            if now > next_cloud:
                pos.x += .3*c
                pos.y += .3*s
                sensor.publish(msg)
                cloud.header.stamp = msg.header.stamp
                lidar.publish(cloud)
                next_cloud = now+.1
            if not sent and now-start > 2 and path.get_subscription_count() and commands:
                route.header.stamp = msg.header.stamp
                path.publish(route)
                sent = now
        active = [a for a in commands if any(a[1:])]
        print(scenario, 'splines', len(splines), 'commands', len(active),
              'first', active[:1], 'last', commands[-1:], 'end', round(x, 3),
              round(y, 3), round(yaw, 3), 'post_intersection', contact, 'after_loss',
              sum(bool(lost and a[0]-lost>1) for a in active), flush=True)
        if output:
            output.write_text(json.dumps(trace))
        if scenario == 'dropout' and lost is None:
            raise RuntimeError('Did not reach the dropout test')
        if scenario == 'wall' and active:
            raise RuntimeError('Unexpected command toward wall')
        if contact or (lost and any(a[0]-lost>1 for a in active)):
            raise RuntimeError('AS2 closed-loop replay failed')
        if scenario != 'wall' and not active:
            raise RuntimeError('No motion on an open route')
        if not sent:
            raise RuntimeError('Missing planner or controller')
    finally:
        for proc, log in children:
            if proc.poll() is None:
                proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            log.seek(0)
            print(log.read()[-420:])
            log.close()
        params.cleanup()
        n.destroy_node()
        rclpy.shutdown()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('root', type=Path)
    parser.add_argument('scenario', choices=['turn', 'dropout', 'forward', 'corner', 'wall'])
    parser.add_argument('--as2', action='store_true')
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    run(args.root.resolve(), args.scenario, args.as2, args.output)
