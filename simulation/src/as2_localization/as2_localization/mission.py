"""Isolated Nav2 feedback loop. Commands arrive exclusively on the supervisor pipe."""
import argparse
import base64
from functools import partial
import json
import math
import os
from pathlib import Path
import queue
import tempfile
import threading
import time

import numpy as np
import rclpy
from rclpy.action import ActionClient, ActionServer
from rclpy.time import Time
from geometry_msgs.msg import TwistStamped
from nav_msgs.msg import OccupancyGrid, Path as RosPath
from rosgraph_msgs.msg import Clock

from .arena import Arena, DT, BINS, SURVEY
from .arena_scene import SCENE, WALLS
from shared.as2 import GOAL_XY, GOAL_YAW, SMAC_TOLERANCE, LENGTH, WIDTH, HEIGHT, MASS, RADIUS, SPEED_MAX, SWEEP_RADIUS
from .experiment import Trial, compatible_map, publish_result, save_map
from .sport import SportModes
from .evaluation import Evaluation
from .mines import Terrain
from .levels import Levels
from .runtime import LYRICAL, isolated_ros, services
from .tracking import configure, experimental

from .patrol import Navigator, action_failure
from shared.lio_map import PCD, revision

ZERO = (0., 0., 0.)


def transform(frame, x, y):
    dx, dy, a = frame
    return [dx + x*math.cos(a)-y*math.sin(a), dy + x*math.sin(a)+y*math.cos(a)]


def emit(**data):
    print("AS2 "+json.dumps(data, allow_nan=False, separators=(",", ":")), flush=True)


def raster(grid):
    m = grid.info
    p = m.origin.position
    # ROS bottom-up signed occupancy, 255 denotes unknown.
    return dict(x=p.x, y=p.y, w=m.width, h=m.height, res=m.resolution,
                cells=base64.b64encode(grid.data.tobytes()).decode("ascii"))


def read_pipe(inbox):
    try:
        with open(0, "rb", closefd=False) as pipe:
            for line in pipe:
                inbox.put(json.loads(line))
    finally:
        inbox.put(dict(op="exit"))


class Mission(Trial):
    def __init__(self, mode, work, terrain=None, plant=None, sport=None):
        if not LYRICAL:
            raise RuntimeError("FAST-LIO2 navigation requires ROS 2 Lyrical")
        if mode == "localization" and not compatible_map(work, terrain.version if terrain else SCENE):
            raise ValueError("Inconsistent or unsupported cloud map")
        super().__init__("mapping" if mode in ("survey", "teach", "rebuild", "extend", "explore") else mode)
        from .teaching import Teaching
        self.teach = Teaching() if mode == "teach" else None
        self.extending = mode == "extend"
        self.exploring = mode == "explore"
        self.work = work
        if plant is None and os.getenv("AS2_SIM_BASE") == "unitree":
            from .unitree_arena import UnitreeArena
            plant = UnitreeArena(terrain)
        self.plant = plant if plant is not None else Arena(terrain)
        self.terrain = terrain
        self.scan_route = self.scan_engine = None
        self.lio = self.handoff = None
        if mode != "unmapped":
            from .lio_bridge import FastLio
            self.plant.enable_lidar3d()
            self.lio = FastLio(self)
        elif not hasattr(self.plant, "worker"):
            self.plant.lidar3d = None
        self.keep_plant = False
        self.reseed_at = None
        self.version = terrain.version if terrain else SCENE
        self.map_id = revision(work) if self.mode == "localization" else None
        self.tf_pose = None
        self.path_xy, self.local_xy, self.history = [], [], []
        self.tracked_xy = []
        self.vel, self.received = ZERO, -100
        self.iteration = self.first_tick = round(self.plant.d.time / DT)
        self.first_travel = self.plant.travel
        self.next_release = None
        self.released = None
        self.pacing_ms = 0.
        self.follow = self.follow_handle = self.done = None
        self.cancel_sent = False
        self.explorer = None
        self.navigator = None
        self.terrain_stream = None
        self.scan_reference = False
        self.clear_task()
        self.nav_params = {}
        self.envelope = {}
        self.candidates = []
        self.preview = None
        self.dirty = {}
        self.phase = "localizing" if self.mode == "localization" else self.mode
        # Nav2 lifecycle work runs on the host clock. It can lag accelerated
        # simulator ticks, particularly when software WebGL shares the CPU.
        self.startup_deadline = time.monotonic()+45
        self.survey_ticks = 0
        self.survey_paused = False
        self.note = ""
        self.survey = list(terrain.survey if terrain else SURVEY) if mode == "rebuild" else []
        self.manual_mapping = mode in ("survey", "teach", "extend")
        self.saving = False
        self.auto = False
        self.saved_seed = False
        self.manual_until = 0.
        self.sport = sport or SportModes()
        self.down = False
        self.latest_ping = 0.
        self.costs = set()
        self.approach_source = self.stop_source = ""
        from . import sim_terrain, unitree_geometry
        self.cbf_enabled = experimental() and unitree_geometry.capsule_enabled()
        self.manual_scan = None
        if self.mode == "localization":
            self.navigator = Navigator(self)
            self.scan_reference = bool(sim_terrain.adapter() and self.navigator.network
                                       and os.getenv("AS2_SIM_SCAN_REFERENCE") == "1")
            if sim_terrain.adapter() and not self.scan_reference:
                self.terrain_stream = sim_terrain.Terrain(self)
                if self.navigator.network and os.getenv("AS2_SIM_ROUTE_FIRST") == "1":
                    self.create_subscription(RosPath, "/transformed_global_plan", self.tracked_plan, 5)
            if experimental() and os.getenv("AS2_EXPLORE") == "1":
                from .frontiers import Explorer
                self.explorer = Explorer()
            for stage in ("nav", "smoothed"):
                self.create_subscription(TwistStamped, "/cmd_vel_"+stage,
                                         partial(self.measure, stage), 20)
            from nav2_msgs.msg import CollisionMonitorState
            self.create_subscription(CollisionMonitorState, "/collision_monitor_state", self.monitor_state, 10)
            self.create_subscription(RosPath, "/plan", self.new_plan, 5)
            self.create_subscription(TwistStamped, "/cmd_vel", self.command, 10)
            for key in ("global", "local"):
                self.create_subscription(OccupancyGrid, f"/{key}_costmap/costmap",
                                         lambda g, k=key:self.layer(k, g), 2)

    def configure_navigation(self, programs, params):
        configure(programs, params)
        if "collision_monitor" not in params:
            return
        # Display exactly the configured costmap footprint and independent stop zone.
        layer = params["local_costmap"]["local_costmap"]["ros__parameters"]
        stop = params["collision_monitor"]["ros__parameters"]["CheckBase"]
        if "footprint" in layer:
            self.envelope["footprint"] = json.loads(layer["footprint"])
        if stop["type"] == "polygon":
            points = json.loads(stop["points"])
            self.envelope.update(stopPolygon=points, stopZone=max(math.hypot(*xy) for xy in points))
        else:
            self.envelope["stopZone"] = stop["radius"]

    def monitor_state(self, msg):
        # The monitor owns stopping. This status is display-only.
        self.stop_source = msg.polygon_name if msg.action_type == msg.STOP else ""
        if not self.cbf_enabled:
            self.approach_source = msg.polygon_name if msg.action_type == msg.APPROACH else ""

    def destroy_node(self):
        if self.terrain_stream:
            self.terrain_stream.close()
        if self.scan_engine:
            self.scan_engine.shutdown()
        if hasattr(self.plant, "close") and not self.keep_plant and self.handoff is None:
            self.plant.close()
        if self.explorer:
            self.explorer.close()
        if self.lio and self.lio.filter:
            self.lio.filter.close()
            publish_result(self.work, "ekf.json", list(self.lio.filter.recent))
        if self.lio and (self.lio.rtab or self.lio.sam):
            self.lio.map.close()
        if self.lio and self.lio.memory:
            self.lio.memory.close()
            mem = self.lio.memory
            publish_result(self.work, "memory.json", dict(sent=mem.sent, skipped=mem.skipped,
                dropped=mem.dropped, error=mem.error, stats=getattr(mem, "stats", None)))
            if self.lio.memory.error:
                self.get_logger().error(self.lio.memory.error)
        # Action clients are waitables, not ordinary ROS clients. Drop their
        # handles before the next phase claims the same node and logger.
        for item in list(self.waitables):
            if isinstance(item, (ActionClient, ActionServer)):
                item.destroy()
        super().destroy_node()

    def map_update(self, msg):
        super().map_update(msg)
        self.dirty["map"] = raster(msg)

    def layer(self, key, grid):
        self.costs.add(key)
        self.dirty[key] = raster(grid)

    def tracked_plan(self, msg):
        # /plan may contain just a connector. Show the actual controller
        # segment separately from the Smac endpoint used for station checks.
        if self.phase == "running" and self.tf_pose is not None and msg.header.frame_id == "odom":
            self.tracked_xy = [transform(self.tf_pose, p.pose.position.x, p.pose.position.y)
                               for p in msg.poses]

    def new_plan(self, msg):
        if self.phase in ("starting", "running") and msg.header.frame_id == "map" and msg.poses:
            self.path_xy = [[p.pose.position.x, p.pose.position.y] for p in msg.poses]

    def measure(self, stage, msg):
        if self.evaluation and self.phase in ("starting", "running", "braking"):
            v = msg.twist
            self.evaluation.record(self.plant.d.time, stage, (v.linear.x, v.linear.y, v.angular.z),
                                   received_ns=time.monotonic_ns() if stage == "nav" else None)

    def command(self, msg):
        self.measure("monitor", msg)
        if self.phase == "running":
            msg = msg.twist
            self.vel = (msg.linear.x, msg.linear.y, msg.angular.z)
            self.received = self.iteration

    def position(self):
        x, y, a = self.lio.odom if self.lio else self.plant.odom
        h = self.tf_pose or ZERO
        return [*transform(h, x, y), a+h[2]]

    def spin_to(self, deadline):
        while (left := deadline - time.monotonic()) > 0:
            rclpy.spin_once(self, timeout_sec=min(.005, left))

    def pace(self):
        # Anchor consecutive publications to the monotonic clock. Charge sensor
        # and registration time to this tick instead of sleeping a full DT again.
        begin = time.monotonic()
        if self.next_release is None or begin-self.next_release >= DT:
            self.next_release = begin
        self.spin_to(self.next_release)
        self.released = time.monotonic()
        self.pacing_ms = (self.released-begin)*1000.
        self.next_release += DT

    def manual_velocity(self, requested):
        from shared.cbf import filter_velocity
        self.approach_source = ""
        if not self.cbf_enabled or not any(requested):
            return requested
        if self.manual_scan is None or self.iteration - self.manual_scan[0] > 1:
            self.approach_source = "CBF-QP · 等待扫描"
            return ZERO
        scan = self.manual_scan[1]
        r = np.asarray(scan["ranges"])
        angles = scan["angle_min"] + np.arange(len(r))*scan["angle_increment"]
        valid = np.isfinite(r)
        if not valid.any() or np.isnan(r).any() or (r < scan["range_min"]).any():
            self.approach_source = "CBF-QP · 扫描无效"
            return ZERO
        xy = r[valid, None] * np.column_stack((np.cos(angles[valid]), np.sin(angles[valid])))
        try:
            result = filter_velocity(requested, xy)
        except (ValueError, ArithmeticError, np.linalg.LinAlgError):
            self.approach_source = "CBF-QP · 无解"
            return ZERO
        if tuple(requested) != result:
            self.approach_source = "CBF-QP"
        return result

    def advance(self, drive):
        a = self.plant
        a.step(drive)
        if a.contacts:
            if self.evaluation:
                self.stop("blocked", "仿真发生碰撞，需重置")
                self.report()
            raise RuntimeError("simulation contact, reset required")
        self.iteration += 1
        stamp = Time(nanoseconds=(10+self.iteration)*100_000_000).to_msg()
        s = a.d.sensordata
        self.stamp = stamp
        if self.lio:
            frame = self.lio.tick(a.lidar3d, stamp, BINS)
            if frame is None:
                self.rays = np.full(BINS, 15.)
                return
            # Advance Nav2 to the actual end of the deskewed scan. Advancing
            # ahead of TF blocks Collision Monitor on a future lookup.
            stamp = Time(nanoseconds=self.lio.last).to_msg()
            # Manual mapping also runs on wall time. Include physics and scan
            # registration in the tick budget, just as in localized driving.
            if (self.mode == "localization" and self.phase != "localizing") or self.manual_mapping:
                self.pace()
            else:
                self.next_release = self.released = None
            if self.lio.correction is not None:
                self.lio.publish_tf(stamp)
            self.rays = np.minimum(frame[2]["ranges"], 15.)
            if self.cbf_enabled:
                self.manual_scan = (self.iteration, frame[2])
            self.publish(frame, stamp)
            if self.terrain_stream:
                self.terrain_stream.offer(self.lio, BINS, stamp)
        else:
            # Unmapped manual motion only needs the local display scan.
            self.rays = a.scan()
        self.clock_pub.publish(Clock(clock=stamp))
        self.stamp = stamp
        if self.evaluation and self.phase not in ("arrived", "blocked"):
            self.evaluation.sample(a.d.time, s[[0, 1, 5]].tolist(), self.position(),
                                   self.path_xy if self.phase == "running" else None, self.rays, RADIUS)

    def stop(self, phase, note=""):
        if self.scan_route and self.scan_route.children:
            self.scan_route.send(TwistStamped().twist)
            self.scan_route.close()
        self.phase, self.note = phase, note
        self.vel, self.received = ZERO, -100
        self.candidates = []
        self.preview = None
        self.auto = False
        self.local_xy = []
        self.tracked_xy = []
        self.sent = self.result = None

    def request_plan(self, goal, auto=False):
        self.down = False
        self.stop("planning")
        self.auto, self.goal = auto, goal
        self.path_xy = []
        if self.scan_reference:
            self.preview = self.navigator.reference()
            return
        if auto:
            return
        if self.waypoints or (self.navigator and self.navigator.network):
            self.preview = self.navigator.preview()
        elif any(self.auto_yaw):
            self.preview = self.navigator.resolve_headings()

    def scan_controller(self):
        from .scan_planner import ScanPlanner
        if not self.scan_engine:
            self.scan_engine = ScanPlanner(self)
        self.scan_route = self.scan_engine
        return self.scan_route

    def execute(self):
        if not self.ready() or not self.has_localization():
            self.stop("paused", "等待导航服务或重新定位")
            return
        self.route_edge, self.route_rerouted = None, False
        self.follow = self.navigator.execute()
        if not self.evaluation:
            self.evaluation = Evaluation(self.plant.d.time, self.plant.d.sensordata[[0, 1, 5]].tolist())
            if hasattr(self, "timing_hz"):
                self.evaluation.attach_timing(self.controller_log, self.timing_hz)
        self.phase = "starting"

    def ready(self):
        if self.scan_reference:
            return self.navigator.active and self.navigator.route.server_is_ready()
        return self.navigator.ready()

    def clear_task(self):
        if self.scan_route:
            self.scan_route.close()
            self.scan_route = None
        self.route_edge, self.route_rerouted = None, False
        self.evaluation = None
        self.nearby = []
        self.waypoints, self.route_ids, self.completed = [], [], 0
        self.loop_number = self.loops = 1
        self.auto_yaw = []
        self.goal, self.path_xy, self.replans = None, [], 0

    def relocalize(self, candidate=None):
        if self.phase not in ("ready", "arrived", "paused", "blocked", "preview") or not self.stationary():
            return
        if candidate is not None and (not self.has_localization() or not self.lio.global_fit
                                      or self.lio.global_fit.get("id") != candidate
                                      or self.lio.alternate_tf is None):
            self.note = "定位候选已更新，请重新选择"
            return
        if self.phase not in ("paused", "blocked"):
            self.clear_task()
        self.stop("localizing", "正在重新定位")
        if candidate is not None:
            self.lio.recovery = self.lio.alternate_tf
        elif self.goal and self.lio.correction is not None:
            self.lio.recovery = self.lio.correction
        elif not self.goal:
            self.lio.recovery = None
        self.lio.correction = None
        self.lio.global_fit = self.lio.alternate_tf = None
        self.pose = self.tf_pose = None
        self.path_xy = []
        self.reseed_at = self.iteration
        self.startup_deadline = time.monotonic()+15

    def stationary(self):
        s = self.plant.d.sensordata
        return math.hypot(*s[:2]) < .02 and abs(s[5]) < .02

    def has_localization(self):
        return (self.mode == "localization" and self.phase != "localizing" and self.reseed_at is None
                and self.grid is not None and self.tf_pose is not None and self.pose is not None
                and self.lio.correction is not None)

    def process(self, cmd):
        op = cmd["op"]
        if (op == "repeat" or cmd.get("planner") == "scan") and not experimental():
            self.note = "路线复现和 SCAN-Planner 仅在实验配置下可用"
            return
        direct = op == "go" and ("goal" in cmd or "waypoints" in cmd)
        if self.explorer:
            if op == "explore":
                self.explorer.request(self)
                return
            if direct or op in ("drive", "plan", "patrol", "cancel", "relocalize"):
                self.explorer.cancel()
            if op == "pause" and self.explorer.search:
                self.explorer.restore(self)
                return
        if op in ("SwitchGait", "SpeedLevel"):
            manual = self.manual_mapping and not self.saving and self.grid is not None
            allowed = (manual or self.phase in ("ready", "arrived", "paused", "unmapped"))
            self.sport.configure(cmd, allowed and not self.down and self.vel == ZERO and self.stationary())
            return
        if op == "mark" and self.teach:
            if self.teach.samples:
                self.teach.mark(cmd["seconds"])
            return
        if op in ("survey", "teach", "rebuild", "extend", "explore", "load_map"):
            if self.phase not in ("ready", "arrived", "unmapped") or self.vel != ZERO or not self.stationary():
                self.note = "请先停止移动并结束当前任务"
                self.dirty["switchRejected"] = True
                return
            if op == "load_map":
                if not cmd.get("id") or not compatible_map(self.work, self.version, cmd["id"]):
                    self.note = "地图版本与场景不匹配"
                    self.dirty["switchRejected"] = True
                    return
                return "localization"
            return op
        if self.mapping and op == "save_map" and self.grid:
            self.vel, self.saving, self.note = ZERO, True, "正在停车并生成地图"
            return
        if self.mapping and not self.manual_mapping:
            if op == "takeover" and not self.saving:
                self.manual_mapping, self.survey_paused = True, False
                self.vel, self.note = ZERO, "已切换为手动采集"
            if op in ("pause", "resume") and not self.saving:
                self.survey_paused = op == "pause"
                self.note = "自动扫描已暂停" if self.survey_paused else ""
            return
        if self.manual_mapping or self.phase == "unmapped":
            if op == "pause":
                self.vel = ZERO
            elif op == "drive" and not self.saving and (not self.mapping or self.grid):
                self.vel = self.sport.move(cmd["velocity"])
                self.down = cmd.get("down", False)
                self.manual_until, self.note = time.monotonic()+.42, ""
            return
        if op == "ping":
            self.latest_ping = time.monotonic()
        elif self.phase == "localizing":
            return
        elif op == "relocalize":
            self.relocalize(cmd.get("candidate"))
        elif op in ("plan", "patrol", "go", "resume") and not self.has_localization():
            self.note = "请先完成定位"
        elif op == "drive":
            if self.phase != "manual" and (self.phase not in ("ready", "arrived", "paused") or not self.stationary()):
                return
            if self.phase == "arrived":
                self.clear_task()
            self.stop("manual")
            self.path_xy = []
            self.down = cmd["down"]
            self.vel = self.sport.move(cmd["velocity"])
            self.manual_until = time.monotonic() + .42
        elif op == "repeat" and self.phase in ("ready","arrived","blocked","paused"):
            if not self.has_localization() or self.follow or self.done and not self.done.done():
                self.note = "等待定位或上一个控制器退出"
                return
            self.clear_task()
            self.scan_controller().begin(cmd["route"], cmd["loops"], cmd["back"])
        elif op == "cancel":
            self.clear_task()
            self.stop("ready")
        elif op == "pause" and self.phase not in ("arrived", "braking"):
            self.stop("paused" if self.goal else "ready")
        elif (direct or op in ("plan", "patrol")) and self.phase in (
                "ready","preview","arrived","paused","blocked"):
            self.clear_task()
            if self.navigator:
                self.navigator.show_candidates(cmd.get("candidates") is True)
            if direct and self.scan_reference:
                return self.stop("blocked", "本次实验请预览路网并选择 SCAN-Planner")
            if direct:
                self.latest_ping = time.monotonic()
            points = cmd["waypoints"] if "waypoints" in cmd else [cmd["goal"]]
            self.auto_yaw = [p[2] is None for p in points]
            # PoseStamped needs a valid quaternion even when FreeHeading ignores it.
            poses = [[x, y, a if a is not None else self.position()[2]] for x, y, a in points]
            if "waypoints" in cmd:
                self.loops = cmd.get("loops", 1)
                self.waypoints = poses
            self.request_plan(poses[0], direct)
        elif op == "go" and self.phase == "preview":
            # A fresh owner command starts the same watchdog window as a ping.
            self.latest_ping = time.monotonic()
            if cmd.get("planner") == "scan":
                self.evaluation = Evaluation(self.plant.d.time, self.plant.d.sensordata[[0, 1, 5]].tolist())
                if self.scan_reference:
                    self.scan_controller().follow_reference()
                else:
                    self.scan_controller().preview_route()
            elif self.scan_reference:
                self.stop("blocked", "本次实验请选择 SCAN-Planner")
            else:
                self.execute()
        elif op == "resume" and self.goal and self.phase in ("paused","blocked"):
            self.latest_ping = time.monotonic()
            if self.scan_route and not self.scan_reference:
                return self.scan_route.launch()
            self.request_plan(self.goal, True)
        elif op == "crate" and self.phase in ("preview","running","paused","blocked","ready"):
            try:
                self.plant.obstacle(cmd.get("point"))
            except ValueError:
                self.note = "障碍物距底盘太近或超出场景"
                return
            if self.goal and not self.scan_route:
                self.replans += 1
                if self.phase == "preview":
                    self.request_plan(self.goal)

    def update(self):
        if self.explorer:
            self.explorer.tick(self)
        if self.phase == "localizing":
            if (self.grid and self.tf_pose and self.pose and self.ready()
                    and (self.scan_reference or (self.planner.server_is_ready() and len(self.costs)==2)) and self.iteration-self.first_tick>36
                    and (self.reseed_at is None or self.iteration >= self.reseed_at+10)):
                self.phase = "paused" if self.goal else "ready"
                self.note = "重新定位完成" if self.reseed_at is not None else ""
                self.reseed_at = None
            elif time.monotonic() > self.startup_deadline:
                if self.reseed_at is None:
                    raise RuntimeError(f"localization failed: map={self.map_count} matches={self.pose_count} costs={self.costs}")
                self.stop("blocked", "未收到新的定位结果，请重新定位")
        elif self.phase == "planning":
            if self.follow is None and (not self.done or self.done.done()):
                if self.auto and not self.scan_reference:
                    self.execute()
                    return
                try:
                    preview = next(self.preview) if self.preview else self.path(self.stamp)
                except ValueError as error:
                    self.stop("blocked", str(error))
                else:
                    if preview:
                        _, self.path_xy = preview
                        if self.scan_reference and self.auto:
                            self.scan_controller().follow_reference()
                        else:
                            self.phase = "preview"
        if self.follow and self.follow.done():
            handle = self.follow.result()
            self.follow = None
            if handle.accepted:
                self.follow_handle, self.done = handle, handle.get_result_async()
                self.cancel_sent = False
                if self.phase == "starting":
                    self.phase, self.received = "running", self.iteration
            elif self.phase == "starting":
                self.stop("blocked", f"第 {self.completed+1} 站的导航请求被拒绝")
        if self.phase == "running":
            if self.scan_route:
                return self.scan_route.tick()
            if self.done.done():
                response = self.done.result()
                if response.status != 4 or response.result.error_code:
                    self.stop("blocked", action_failure(response, f"第 {self.completed+1} 站导航失败"))
                elif not experimental() or (self.waypoints and (
                        self.completed+1 < len(self.waypoints) or self.loop_number < self.loops)):
                    self.finish_station()
                else:
                    # Check the final station once, after the existing braking phase.
                    self.stop("braking")
        if self.phase == "braking" and np.linalg.norm(self.plant.d.qvel)<.015:
            if self.scan_route and not self.scan_reference:
                self.phase = "arrived"
            else:
                self.finish_station()
        if self.phase != "running" and self.done and not self.done.done():
            if not self.cancel_sent:
                self.follow_handle.cancel_goal_async()
                self.cancel_sent = True

    def review_experimental_station(self, position, free):
        station = f"第 {self.completed+1} 站"
        # A route segment or Smac tolerance endpoint may differ from the requested stop.
        distance = math.dist(position[:2], self.goal[:2])
        yaw = abs(math.remainder(position[2]-self.goal[2], math.tau))
        xy_limit = self.nav_params.get("xy_goal_tolerance", {}).get("value", GOAL_XY)
        # Only the benchmark explicitly labels its final patrol stop as ordinary return.
        if (os.getenv("AS2_UNITREE_WEB") == "1" and os.getenv("AS2_SIM_RETURN_LAST") == "1"
                and self.waypoints and self.completed == len(self.waypoints)-1 and not free):
            xy_limit = .05
        yaw_limit = self.nav_params.get("yaw_goal_tolerance", {}).get("value", GOAL_YAW)
        # Only Smac can select a nearby endpoint. Never replace a user pose
        # or accept a short route segment / failed action as a completed stop.
        if (not getattr(self, "scan_reference", False) and free and xy_limit < distance <= SMAC_TOLERANCE and self.path_xy
                and xy_limit < math.dist(self.goal[:2], self.path_xy[-1]) <= SMAC_TOLERANCE
                and math.dist(position[:2], self.path_xy[-1]) <= xy_limit):
            self.nearby.append(dict(station=self.completed+1, loop=self.loop_number,
                                    goal=self.goal[:2], actual=list(position[:2]), distance=distance,
                                    reason="Smac 在目标容差内选择了附近的可达路径末点"))
        elif distance > xy_limit or (not free and yaw > yaw_limit):
            detail = f"位置误差 {100*distance:.1f} cm"
            if not free:
                detail += f"，朝向误差 {math.degrees(yaw):.1f}°"
            self.stop("blocked", f"{station}未到达原目标，{detail}")
            return False
        if free:
            self.goal[2] = position[2]
        return True

    def finish_station(self):
        # Onboard, Nav2 owns arrival. Measure drift without changing the action result.
        position = self.position()
        free = bool(self.auto_yaw and self.auto_yaw[self.completed])
        if experimental() and not self.review_experimental_station(position, free):
            return
        if self.evaluation:
            self.evaluation.station(position, self.goal, free)
        if self.waypoints:
            self.completed += 1
            if self.completed == len(self.waypoints) and self.loop_number < self.loops:
                self.loop_number += 1
                self.completed = 0
            if self.completed < len(self.waypoints):
                self.request_plan(self.waypoints[self.completed], True)
                return
        self.stop("arrived")

    def report(self):
        p = self.position()
        if self.phase != "localizing" and (not self.history or math.dist(p[:2], self.history[-1][:2]) > .063):
            sensor = getattr(self.lio, "sensor_pose", None)
            self.history.append([*p[:2], float(sensor[2, 3])] if sensor is not None else p[:2])
        s = self.plant.d.sensordata
        out = dict(phase=self.phase, note=self.note, frame=self.iteration, t=round(self.plant.d.time,2),
                   sceneVersion=self.version, localized=self.has_localization(), saving=self.saving,
                   teaching=self.teach is not None, marks=len(self.teach.stops) if self.teach else 0,
                   manualMapping=self.manual_mapping and not self.saving,
                   autoSurvey=self.mapping and not self.manual_mapping, exploring=self.exploring, surveyPaused=self.survey_paused,
                   gait=self.sport.GAITS[self.sport.gait], sport=self.sport.state(self.down),
                   down=self.down, velocity=s[[0,1,5]].tolist(),
                   pose=p, truth=self.plant.d.qpos.tolist(), odom=list(self.lio.odom) if self.lio else self.plant.odom.tolist(),
                   registration=self.lio.registration()
                   if self.has_localization() and self.lio.locator else None,
                   localization="FAST-LIO2 + ICP" if self.lio else "",
                   speed=math.hypot(*s[:2]), yaw_rate=s[5], acceleration=s[6:9].tolist(),
                   scan=np.round(self.rays,3).tolist(), travel=self.plant.travel, tf=self.tf_pose,
                   path=self.tracked_xy or self.path_xy, arc=self.local_xy, candidates=self.candidates, trail=self.history[-600:],
                   crate=self.plant.crate, registrations=self.lio.matches if self.lio else 0, maps=self.map_count, replans=self.replans,
                   contacts=self.plant.contacts, goal=self.goal, cmd=self.vel, walls=[] if self.terrain else WALLS, radius=RADIUS,
                   body=dict(length=LENGTH, width=WIDTH, height=HEIGHT, mass=MASS, speed_max=SPEED_MAX),
                   stopSource=self.stop_source, approachSource=self.approach_source,
                   routeEdge=self.route_edge, rerouted=self.route_rerouted, nearby=self.nearby, auto_yaw=self.auto_yaw,
                   sweepRadius=SWEEP_RADIUS, navParams=self.nav_params,
                   waypoints=self.waypoints, loop=self.loop_number, loops=self.loops, route_ids=self.route_ids,
                   completed=(self.loop_number-1)*len(self.waypoints)+self.completed,
                   waypoint_index=min(self.completed, len(self.waypoints)-1) if self.waypoints else 0)
        out["scanPlanner"] = self.scan_route.state() if self.scan_route else None
        out.update(self.evaluation.report(p, self.goal, self.plant.contacts) if self.evaluation else
                   dict(evaluation=None, commandCount=0, commands=[]))
        if out["evaluation"] and self.auto_yaw and self.auto_yaw[min(self.completed, len(self.auto_yaw)-1)]:
            out["evaluation"]["yawErrorRad"] = None
        out.update(self.envelope)
        if self.map_id:
            out["id"] = self.map_id
            out["networkActive"] = bool(self.navigator and self.navigator.network)
            if self.terrain_stream:
                out["cmuFrames"] = self.terrain_stream.published
        if self.terrain:
            z, slope = self.terrain.surface(self.plant.d.qpos[:2])
            out.update(scene=self.terrain.key,ground=z,slope=slope,lidarHeight=HEIGHT/2)
        if os.getenv("AS2_UNITREE_WEB") == "1":
            if self.lio and self.lio.correction is not None and hasattr(self.lio, "sensor_pose"):
                from .geometry import planar
                import mujoco
                world = planar(*self.lio.correction) @ self.lio.sensor_pose
                quat = np.empty(4)
                mujoco.mju_mat2Quat(quat, world[:3, :3].flatten())
                out.update(angles=self.plant.joints, quaternion_wxyz=quat.tolist(),
                           position_m=[*p[:2], self.lio.mount+float(world[2,3])])
            out.update(simBase="Unitree C++ · SDK2", lidarHeight=self.plant.lidar3d.mount,
                       localization=self.lio.map.algorithm if self.mapping and self.lio.rtab else
                       "FAST-LIO2 + KISS-Matcher-SAM" if self.mapping and self.lio.sam else
                       "FAST-LIO2 · 三维示教" if self.teach else "FAST-LIO2" if self.mapping else out["localization"])
        emit(**out, **self.dirty)
        self.dirty = {}
        return out

    def cleanup_progress(self, algorithm):
        self.note = algorithm
        self.saving = True
        self.report()

    def finish_survey(self, demo):
        # Build a complete candidate before touching the compatible working map.
        # Publish its manifest last so readers can reject interrupted writes.
        with tempfile.TemporaryDirectory(dir=self.work) as folder:
            stage = Path(folder)
            from shared.lio_map import save_cloud
            extra = ()
            if self.lio.rtab or self.lio.sam:
                if self.lio.rtab:
                    xyz = self.lio.map.finish(stage, self.cleanup_progress)
                else:
                    xyz = self.lio.map.finish(stage)
                self.grid = self.lio.publish_grid(self.stamp)
                extra = ("session.txt",) if self.lio.sam else ("memory.db", "session.txt", "status.json", "cleanup.log", "rays.txt")
            else:
                xyz = self.lio.map.cloud()
            summary = save_map(stage, self.grid, cloud_sha=save_cloud(stage, xyz))
            summary.update(algorithm="FAST-LIO2", lidarHeight=self.lio.mount, points=len(xyz), odometryFrames=self.lio.iteration)
            if self.teach:
                summary.update(heightFrame="lio_origin")
            if self.lio.sam:
                summary.update(backend="KISS-Matcher-SAM")
            elif self.lio.rtab:
                summary.update(backend="RTAB-Map", cleanup=self.lio.map.cleanup)
                root = os.environ.get("AS2_MEMORY_DIR")
                if root:
                    from shared.rtab_survey import install
                    install(stage, Path(root)/revision(stage))
                    extra = ("session.txt", "status.json")
            publish_result(stage, "trace.json", dict(map=revision(stage), frame="map",
                                                       sessions=self.lio.map.traces))
            extra += ("trace.json",)
            publish_result(stage, "survey.json", dict(summary, scene=self.version, id=revision(stage),
                           scans=self.iteration-self.first_tick, travel=self.plant.travel-self.first_travel,
                           draft=not demo))
            if self.teach:
                publish_result(stage, "route.json", self.teach.export(revision(stage)))
                extra += ("route.json",)
            for name in (*extra, PCD, "room.pgm", "room.yaml", "grid.json", "survey.json"):
                (stage / name).replace(self.work / name)

        if self.stationary():
            from shared.lio_map import SurveyHandoff
            self.handoff = SurveyHandoff(self.plant, self.version, revision(self.work), self.lio.odom)

    def resume_survey(self, handoff):
        if self.lio and handoff and self.mode == "localization":
            self.lio.continuity = handoff.consume(self.plant, self.version, self.map_id, self.stationary())

    def loop(self, children, inbox, demo, survey_frames):
        begin = time.monotonic()
        surveyed = None
        recording = []
        while True:
            if any(p.poll() is not None for p in children):
                raise RuntimeError("ROS node stopped, inspect arena logs")
            if not demo:
                while not inbox.empty():
                    cmd = inbox.get()
                    if cmd["op"] == "exit":
                        return
                    next_mode = self.process(cmd)
                    if next_mode:
                        return next_mode
                if (not self.mapping and time.monotonic()-self.latest_ping > 1.2 and
                        (self.phase in ("starting","running") or self.auto)):
                    self.stop("paused","控制心跳中断")
            drive = ZERO
            if self.phase in ("manual", "unmapped") or self.manual_mapping:
                if time.monotonic() > self.manual_until:
                    self.vel = ZERO
                drive = self.manual_velocity(self.vel)
                if self.phase == "manual" and self.vel == ZERO and np.linalg.norm(self.plant.d.qvel) < .005:
                    self.stop("paused" if self.goal else "ready")
            if self.mapping:
                if not self.grid and time.monotonic() > self.startup_deadline:
                    raise RuntimeError("SLAM did not publish a map")
                if self.manual_mapping or self.saving:
                    complete = self.saving and np.linalg.norm(self.plant.d.qvel)<.005
                elif self.survey_paused:
                    # Keep the clock and stationary scans alive without advancing
                    # the script, consuming its travel budget or saving on pause.
                    surveyed = None
                    complete = False
                else:
                    if self.iteration-self.first_tick>40 and self.grid:
                        if self.exploring and not self.survey:
                            from .frontiers import visible_goal
                            self.survey = visible_goal(self.grid, self.lio.odom)
                            if not self.survey:
                                self.survey_paused = True
                                self.note = "当前无直达探索点，可接管或结束采集"
                        self.survey_ticks += 1
                        drive = self.plant.survey(self.survey, self.lio.odom)
                    if not self.exploring and self.survey_ticks > 650:
                        raise RuntimeError("survey timeout")
                    complete = not self.survey and not self.exploring
                if complete:
                    surveyed = surveyed or self.iteration
                    if self.iteration>surveyed+18:
                        try:
                            self.finish_survey(demo)
                        except ValueError:
                            if demo or self.lio.rtab:
                                raise
                            surveyed, self.saving = None, False
                            self.survey_paused = not self.manual_mapping
                            self.note = "观测不足，请继续扫描后再保存"
                            continue
                        if not demo:
                            self.phase, self.note, self.saving = "localizing", "正在载入新地图", False
                            self.report()
                        return "localization"
            elif self.phase == "running" and self.iteration-self.received < 4:
                drive = self.vel
            self.advance(drive)
            fast = (self.mapping and not self.manual_mapping and not self.survey_paused) or self.phase=="localizing"
            if self.released is not None:
                self.spin_to(self.released+.030)
            else:
                self.spin_to(time.monotonic()+(.032 if fast else .064 if demo else DT))
            if not self.mapping:
                self.update()
            if not demo or self.iteration%2==0 or self.dirty:
                layers = self.dirty
                frame = self.report()
                if demo:
                    frames = survey_frames if self.mapping else recording
                    frames.append({**layers, **frame})
                if self.phase == "ready":
                    if not self.saved_seed:
                        self.saved_seed = True
                        publish_result(self.work,"seed.json",dict(frame, map=raster(self.grid),
                                       id=revision(self.work),scene=self.terrain.key if self.terrain else SCENE))
                    if demo:
                        self.request_plan(self.terrain.goal if self.terrain else [5.,0.,math.pi/2], True)
                if demo and self.phase in ("arrived","blocked"):
                    heading = self.plant.d.qpos[2]-self.goal[2]
                    if (self.phase!="arrived" or math.dist(self.plant.d.qpos[:2],self.goal[:2])>.28
                            or math.cos(heading)<math.cos(.22)
                            or self.plant.travel < (math.hypot(*self.goal[:2])-.3 if self.terrain else 5.1)):
                        raise RuntimeError(f"trial failed: {self.phase} {self.note} at {self.position()}")
                    publish_result(self.work,"demo.json",dict(id=revision(self.work), survey=survey_frames,
                                                               frames=recording, sceneVersion=self.version))
                    return
            if demo and time.monotonic()-begin>90:
                raise RuntimeError("demo timeout")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--work",type=Path,required=True)
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--extend", action="store_true")
    parser.add_argument("--explore", action="store_true")
    parser.add_argument("--rebuild", action="store_true")
    parser.add_argument("--scene", default="arena")
    parser.add_argument("--version")
    parser.add_argument("--teach", action="store_true")
    parser.add_argument("--manual-survey", action="store_true")
    parser.add_argument("--no-prior", action="store_true", help="Start with odometry even when a map exists")
    args = parser.parse_args()
    if args.demo and (args.manual_survey or args.no_prior):
        parser.error("Demo requires automatic mapping or a compatible prior")
    with isolated_ros():
        run(args)


def run(args):
    work = args.work
    if args.scene == Levels.key:
        terrain = Levels(args.version)
        if args.demo:
            raise ValueError("Use interactive teaching or --teach-trial for this scene")
    else:
        terrain = Terrain(args.scene, args.version) if args.scene != "arena" else None
    if terrain:
        work = work.parent/"mines"/terrain.key
    work.mkdir(parents=True, exist_ok=True)
    inbox = queue.SimpleQueue()
    if not args.demo:
        threading.Thread(target=read_pipe,args=(inbox,),daemon=True).start()
    if args.extend or args.explore:
        mode = "extend" if args.extend else "explore"
    elif args.teach:
        mode = "teach"
    elif args.manual_survey:
        mode = "survey"
    elif args.rebuild:
        if isinstance(terrain, Levels):
            raise ValueError("No preset survey for this scene")
        mode = "rebuild"
    elif not args.no_prior and compatible_map(work, terrain.version if terrain else SCENE):
        mode = "localization"
    else:
        mode = "rebuild" if args.demo else "unmapped"

    # Switch only the ROS services. Interactive sessions keep their MuJoCo
    # state, measured odometry, clock and trail. Demos use a fresh start pose.
    plant = None
    sport = SportModes()
    survey_frames, history = [], []
    handoff = None
    while mode:
        node = Mission(mode, work, terrain, plant, sport)
        node.resume_survey(handoff)
        if not args.demo:
            node.history = history
            plant = node.plant
        with services(node, work, node.configure_navigation) as children:
            mode = node.loop(children, inbox, args.demo, survey_frames)
            node.keep_plant = bool(mode and not args.demo)
            handoff = node.handoff


if __name__=="__main__":
    main()
