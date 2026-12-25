"""Local ROS 2 SCAN-Planner route adapter. No simulation state or actuator access."""
from copy import deepcopy
import math
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import threading
import time
from collections import deque

import numpy as np
import yaml
from geometry_msgs.msg import PoseStamped, Twist, TwistStamped
from nav_msgs.msg import Odometry, Path as Route
from sensor_msgs.msg import PointCloud2
from visualization_msgs.msg import Marker
from sensor_msgs_py.point_cloud2 import create_cloud_xyz32
from scan_planner_msgs.msg import Bspline

from .geometry import planar
from .teaching import advance
from shared.as2 import CRUISE, SIDESTEP, TURN, HEIGHT, STOP_RADIUS, GOAL_YAW

ROOT = Path(os.environ["AS2_SCAN_ROOT"])


def pose3(node):
    pose = planar(*node.lio.correction) @ node.lio.sensor_pose
    pose[2, 3] += node.lio.mount
    return pose


def odometry(pose, stamp, velocity):
    msg = Odometry()
    msg.header.frame_id, msg.header.stamp = "map", stamp
    msg.child_frame_id = "base_link"
    p, q, v = msg.pose.pose.position, msg.pose.pose.orientation, msg.twist.twist.linear
    p.x, p.y, p.z = map(float, pose[:3, 3])
    # Convert the complete rotation, including roll and pitch, to ROS xyzw.
    import mujoco
    quat = np.empty(4)
    mujoco.mju_mat2Quat(quat, pose[:3, :3].flatten())
    q.w, q.x, q.y, q.z = map(float, quat)
    v.x, v.y, v.z = map(float, velocity)
    return msg


class ScanPlanner:
    def __init__(self, node):
        if {name for _, name in socket.if_nameindex()} != {"lo"}:
            raise RuntimeError("SCAN simulation requires isolated loopback")
        self.node = node
        self.body = node.create_publisher(Odometry, "body_pose", 1)
        self.sensor = node.create_publisher(Odometry, "sensor_pose", 1)
        self.cloud = node.create_publisher(PointCloud2, "cloud", 1)
        self.reference = node.create_publisher(Route, "initial_path", 1)
        self.output = node.create_publisher(TwistStamped, "cmd_vel_nav", 1)
        self.children = []
        self.reapers = []
        self.zero_tick = None
        self.subs = []
        self.durations = []
        self.times = deque(maxlen=31)
        self.previous = None
        self.serial = 0
        self.pause_until = None
        self.route = []
        self.path = []
        self.index = 0

    def follow_reference(self):
        """One ComputeRoute leg. Mission owns station order and final acceptance."""
        n = self.node
        self.taught = False
        self.origin = n.plant.travel
        self.route = [[x, y, 0., n.goal[2], None] for x, y in n.path_xy]
        self.stations = [len(self.route)-1]
        self.index = 0
        self.pause_until = None
        self.launch()

    def preview_route(self):
        """Use the validated global guide for arbitrary UI goals without a teaching."""
        n = self.node
        path = n.path_xy
        route = []
        first = 0
        for x,y,yaw in n.waypoints or [n.goal]:
            last = min(range(first,len(path)), key=lambda j: math.dist(path[j][:2], (x,y)))
            for pt in path[first:last]:
                if not route or math.dist(pt[:2], route[-1][:2]) >= .25:
                    route.append([*pt[:2], 0., 0., None])
            if route and route[-1][4] is None and math.dist(route[-1][:2], (x,y)) < .1:
                route.pop()
            route.append([x,y,0.,yaw,.25 if n.waypoints else 0.])
            first = last
        self.begin(route,n.loops,False, taught=False)

    def begin(self, route, loops, back, taught=True):
        self.taught = taught
        self.origin = self.node.plant.travel
        self.route = list(route)
        self.stations = [i for i, p in enumerate(route) if p[4] is not None or i == len(route)-1]
        n = self.node
        if taught and math.dist((*n.position()[:2], n.lio.sensor_pose[2, 3]), route[0][:3]) > .25 and self.stations[0] != 0:
            self.stations.insert(0, 0)
        self.durations.clear()
        if back or taught and loops > 1:
            for p in reversed(route[:-1]):
                self.route.append([*p[:4], None])
            self.stations.append(len(self.route)-1)
        n = self.node
        n.loops = loops
        n.waypoints = [[*self.route[i][:2], self.route[i][3]] for i in self.stations]
        self.index = 0
        self.pause_until = None
        self.launch()

    def launch(self):
        n = self.node
        self.close()
        self.serial += 1
        topic = f"/scan_{self.serial}"
        self.has_spline = False
        self.velocity = Twist()
        self.command_at = self.sent = self.previous = None
        self.path = []
        self.last_step, self.anchor = n.iteration, n.position()
        self.align = False
        self.last_xy = self.anchor[:2]
        self.travel = 0.
        self.times.clear()
        self.subs = [n.create_subscription(Marker, topic+"/optimal", self.optimal, 2),
                     n.create_subscription(Twist, topic+"/velocity", self.command, 1),
                     n.create_subscription(Bspline, topic+"/spline", self.spline, 1)]
        if not n.scan_reference:
            n.goal = n.waypoints[n.completed]
        n.phase, n.note = "running", "正在加载 SCAN-Planner"
        n.latest_ping = time.monotonic()
        self.log = n.work/"scan.log"
        config = {}
        for name, filename in (("scan_planner_node","planner"), ("closed_loop_controller","controllers")):
            params = yaml.safe_load((ROOT/(filename+".yaml")).read_text())[name]
            cfg = params["ros__parameters"]
            cfg["use_sim_time"] = True
            if name == "scan_planner_node":
                cfg.update({"fsm.navi_mode":3, "grid_map.frame_id":"map", "grid_map.body_height":n.lio.mount,
                            "grid_map.resolution":.04,
                            "grid_map.double_cylinder_radius":STOP_RADIUS,
                            "grid_map.double_cylinder_offset":0.,
                            "grid_map.obstacles_inflation_z_down":max(.4, HEIGHT-n.lio.mount),
                            "manager.max_vel":CRUISE, "optimization.max_vel":CRUISE})
                if n.scan_reference:
                    from .unitree_geometry import stop_polygon
                    # Each circle circumscribes half of the protected rectangle.
                    corners = stop_polygon()
                    offset = max(abs(x) for x, _ in corners)/2
                    cfg["grid_map.double_cylinder_offset"] = offset
                    cfg["grid_map.double_cylinder_radius"] = math.hypot(offset, max(abs(y) for _, y in corners))
            else:
                cfg.update(max_vx=CRUISE, max_vy=SIDESTEP, max_vyaw=TURN, kp_pos=2.4, finish_dist=.02)
            config[name] = params
        path = n.work/"scan.yaml"
        path.write_text(yaml.safe_dump(config))
        with self.log.open("a") as out:
            for name in config:
                self.children.append(subprocess.Popen([str(ROOT/name),"--ros-args","--params-file",str(path),
                    "-r","optimal_list:="+topic+"/optimal",
                    "-r","cmd_vel:="+topic+"/velocity","-r","planning/bspline:="+topic+"/spline"],
                    stdout=out, stderr=subprocess.STDOUT))
        self.offset = self.log.stat().st_size

    def command(self, msg):
        self.velocity, self.command_at = msg, self.node.iteration

    def optimal(self, msg):
        # Use upstream's evaluated B-spline, not its control polygon.
        if msg.type == Marker.LINE_STRIP:
            self.path = [[p.x, p.y, p.z] for p in msg.points]
            self.node.path_xy = [p[:2] for p in self.path]

    def spline(self, msg):
        self.has_spline = True
        self.node.replans += 1
        self.node.note = ""
        with self.log.open("rb") as stream:
            stream.seek(self.offset)
            chunk = stream.read()
            self.offset = stream.tell()
        self.durations.extend(1000*float(x) for x in re.findall(rb'total time:\x1b\[42m([0-9.eE+-]+)',chunk))

    def close(self):
        for sub in self.subs:
            self.node.destroy_subscription(sub)
        self.subs.clear()
        for proc in self.children:
            if proc.poll() is None:
                proc.send_signal(signal.SIGINT)
        # ROS shutdown commonly takes two control periods. Retired nodes
        # have generation-specific output topics and no live subscriptions.
        if self.children:
            worker = threading.Thread(target=self.reap, args=(self.children,))
            self.children = []
            self.reapers = [t for t in self.reapers if t.is_alive()]
            self.reapers.append(worker)
            worker.start()

    @staticmethod
    def reap(children):
        for proc in children:
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()

    def shutdown(self):
        self.close()
        for worker in self.reapers:
            worker.join()

    def send(self, twist):
        if self.node.lio.retrying:
            # Do not drive on a rejected registration during ICP retries.
            # Discard the previous filtered command as well as the new one.
            self.node.vel = (0., 0., 0.)
            twist = Twist()
        if twist == Twist():
            if self.zero_tick == self.node.iteration:
                return
            self.zero_tick = self.node.iteration
        else:
            self.zero_tick = None
        msg = TwistStamped()
        msg.header.frame_id, msg.header.stamp = "base_footprint", self.node.stamp
        msg.twist = twist
        self.output.publish(msg)
        self.times.append(time.monotonic())

    def tick(self):
        n = self.node
        if not n.has_localization():
            return n.stop("blocked","定位丢失，请重新定位")
        if any(p.poll() is not None for p in self.children):
            return n.stop("blocked","SCAN-Planner 已退出，请检查规划日志")
        pose = pose3(n)
        xyz = pose[:3,3]
        pos = n.position()
        end = self.stations[0 if n.scan_reference else n.completed]
        distance = math.dist(pos[:2], n.goal[:2])
        yaw = math.remainder(n.goal[2]-pos[2], math.tau)
        if n.scan_reference and n.auto_yaw[n.completed]:
            yaw = 0.
        point = (*pos[:2], n.lio.sensor_pose[2, 3]) if self.taught else pos[:2]
        # Use the same 3D waypoint capture radius for station alignment.
        in_range = math.dist(point, self.route[end][:len(point)]) < .25
        # Dense road samples are guidance, never mandatory teaching stops.
        station = (n.scan_reference or self.index == end) and in_range
        at_goal = station and distance <= .032 and abs(yaw) <= GOAL_YAW
        if self.pause_until is not None and not at_goal:
            self.pause_until = None
            n.note = ""
        if self.pause_until is not None:
            self.send(Twist())
            if n.iteration < self.pause_until:
                return
            self.pause_until = None
            if n.scan_reference:
                return n.stop("braking")
            n.completed += 1
            self.index = end+1
            if n.completed == len(self.stations):
                if n.loop_number >= n.loops:
                    return n.stop("braking")
                self.index = n.completed = 0
                n.loop_number += 1
            return self.launch()
        if math.dist(self.anchor[:2],pos[:2]) >= .16 or abs(math.remainder(pos[2]-self.anchor[2], math.tau)) >= .25:
            self.anchor, self.last_step = pos, n.iteration
        if n.iteration-self.last_step > 120:
            return n.stop("blocked","路线阻断或未取得进展，已停车。清障后可继续")
        self.travel += math.dist(pos[:2], self.last_xy)
        self.last_xy = pos[:2]
        index = advance(self.route, self.index, end, point, self.travel)
        if index != self.index:
            self.index, self.travel = index, 0.
        if station and distance <= .032:
            self.align = True
        if self.align and in_range and distance <= .08:
            turn = Twist()
            if abs(yaw) > GOAL_YAW:
                turn.angular.z = max(-TURN,min(TURN,1.5*yaw))
            if distance > .032:
                # Hold the rotation centre against stance drift in body axes.
                dx,dy = n.goal[0]-pos[0], n.goal[1]-pos[1]
                c,s = math.cos(pos[2]),math.sin(pos[2])
                turn.linear.x = 2.4*(dx*c+dy*s)
                turn.linear.y = 2.4*(dy*c-dx*s)
            elif abs(yaw) <= GOAL_YAW and n.lio.twist is not None and math.hypot(*n.lio.twist[:2]) < .02 and abs(n.lio.twist[2]) < .02:
                self.pause_until = n.iteration+math.ceil((self.route[end][4] or 0.)*10)
                n.note = "巡检点停留"
            return self.send(turn)
        if self.align:
            return self.launch()
        v = np.zeros(3) if self.previous is None else (xyz-self.previous)*10.
        self.previous = xyz.copy()
        msg = odometry(pose,n.stamp,v)
        self.body.publish(msg)
        self.sensor.publish(msg)
        points = n.lio.body_cloud @ pose[:3,:3].T + xyz
        self.cloud.publish(create_cloud_xyz32(msg.header, points.astype(np.float32)))
        if self.sent is None and self.command_at is not None and self.reference.get_subscription_count() and self.body.get_subscription_count() >= 3 and self.cloud.get_subscription_count():
            self.sent = n.iteration
        if self.sent is not None and n.iteration-self.sent == 3:
            path = Route()
            path.header = msg.header
            for x,y,z,yaw,_ in self.route[self.index:end+1]:
                item = PoseStamped()
                item.header = msg.header
                item.pose.position.x, item.pose.position.y, item.pose.position.z = x,y,z
                item.pose.orientation.z, item.pose.orientation.w = math.sin(yaw/2), math.cos(yaw/2)
                path.poses.append(item)
            self.reference.publish(path)
            n.note = "正在规划三维路线"
        if n.lio.retrying:
            n.note = "点云配准重试中，已暂停移动"
        elif n.note == "点云配准重试中，已暂停移动":
            n.note = ""
        if self.command_at is not None and n.iteration-self.command_at >= 4:
            return n.stop("blocked","SCAN 控制指令超时")
        cmd = deepcopy(self.velocity) if self.has_spline else Twist()
        if self.index == end or self.index+1 == end:
            # Two 10 Hz command/observation cycles elapse before the gait
            # responds. Bound the upstream velocity at the predicted range.
            speed = math.hypot(cmd.linear.x, cmd.linear.y)
            measured = math.hypot(*n.lio.twist[:2]) if n.lio.twist is not None else 0.
            approach = max(0., distance - .2*measured)
            bound = 2.4*approach
            if speed > bound:
                cmd.linear.x *= bound/speed
                cmd.linear.y *= bound/speed
        self.send(cmd)

    def state(self):
        hz = (len(self.times)-1)/(self.times[-1]-self.times[0]) if len(self.times)>1 else None
        return dict(taught=self.taught, distance=self.node.plant.travel-self.origin,
                    approachingStart=self.taught and self.node.completed == 0 and self.stations[0] == 0,
                    reference=[p[:3] for p in self.route], spline=self.path, index=min(self.index,len(self.route)-1),
                    hz=hz, planningMs=self.durations[-1] if self.durations else None)
