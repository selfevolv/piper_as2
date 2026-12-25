"""Pipe supervisor for the local-only MuJoCo / ROS mission. No device SDK imports."""
import base64
import json
import math
import os
import queue
import shutil
import sqlite3
import threading
import time
import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from control.teleop.as2_control import ACTIONS, MOVE_DEFAULTS, MOVE_LIMITS
from mapping.grid.grid_io import grid_version
from runtime.config.runtime_config import ROOT, ROS_DISTRO
from simulation.navigation import road_network
from simulation.scenes.scenes import WALLS, metadata
from simulation.navigation.map_archive import WORK, activate, navigation_map, preserve, read_version, versions
from runtime.workers.worker_io import launch, read_lines, send_line, stop_worker, worker_health

MISSION = ("wsl.exe", "-d", ROS_DISTRO, "--exec", "env")


class NavigationCommand(BaseModel):
    # Operation-specific arguments are validated after the revision and run checks.
    model_config = ConfigDict(strict=True, extra="allow")
    op: str


class CommandVersion(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)
    revision: int
    sent_ms: float = Field(ge=0, le=1e15)


class Drive(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)
    vx: float = Field(ge=-MOVE_LIMITS[0], le=MOVE_LIMITS[0])
    vy: float = Field(ge=-MOVE_LIMITS[1], le=MOVE_LIMITS[1])
    wz: float = Field(ge=-MOVE_LIMITS[2], le=MOVE_LIMITS[2])
    down: bool
    gait: Literal["walk", "trot", "high"] | None = None  # legacy dashboards


class Point(BaseModel):
    model_config = ConfigDict(strict=True, allow_inf_nan=False)
    x: float = Field(ge=-3000, le=3000)
    y: float = Field(ge=-3000, le=3000)


class Station(Point):
    # An explicit null lets navigation choose the heading. Zero is a fixed eastward heading.
    yaw: float | None = Field(ge=-180, le=180)

    def pose(self):
        return [self.x, self.y, None if self.yaw is None else math.radians(self.yaw)]


class Patrol(BaseModel, strict=True):
    waypoints: list[Station] = Field(min_length=2)
    loops: int = Field(default=1, ge=1, le=8)


def stationary(frame):
    return abs(frame.get("speed", math.inf)) < .02 and abs(frame.get("yaw_rate", math.inf)) < .02


def check_positions(grid, points, *, crate=False):
    """Validate coordinates. Only simulated crate placement needs a free cell."""
    if not grid or grid["res"] <= 0:
        raise ValueError("请等待地图加载完成")
    width, height = grid["w"], grid["h"]
    cells = base64.b64decode(grid["cells"], validate=True)
    if len(cells) != width * height:
        raise ValueError("地图数据不完整")
    for index, point in enumerate(points, 1):
        i = math.floor((point.x - grid["x"]) / grid["res"])
        j = math.floor((point.y - grid["y"]) / grid["res"])
        if not 0 <= i < width or not 0 <= j < height:
            prefix = f"第 {index} 个巡检点无效，" if len(points) > 1 else ""
            raise ValueError(prefix + "请选择地图范围内的位置")
        if crate and cells[j * width + i] > 24:
            raise ValueError("请将临时障碍放在已知空闲位置")


class MissionRunner:
    def __init__(self, work=WORK/"arena"):
        self.profile = os.getenv("AS2_NAV_PROFILE", "onboard")
        if self.profile not in ("onboard", "experimental"):
            raise ValueError("AS2_NAV_PROFILE must be onboard or experimental")
        self.indoor = work
        self.scene = metadata("arena")
        self.work = work
        self.guard = threading.RLock()
        self.worker = None
        self.closed = False
        self.run = None
        self.revision = 0
        self.watch = None
        self.stopping = False
        self.frame = {}
        self.transition = self.map_meta = None
        self.last = self.touch = time.monotonic()
        self.load()

    def health(self):
        with self.guard:
            error = self.frame["note"] if self.frame["phase"] == "error" else ""
            return worker_health(self.worker, shutil.which("wsl.exe") is not None, error, stopping=self.stopping)

    def artifact(self, name, expected=None):
        path = self.work/name
        if path.is_symlink() or path.stat().st_size > (16 if self.scene["id"]=="arena" else 128)*1024**2:
            raise ValueError("invalid simulation artifact")
        item = json.loads(path.read_text("utf8"))
        if expected is None:
            with (self.work/"room.pgm").open("rb") as image:
                expected = grid_version((self.work/"room.yaml").read_bytes(), image)
        if not isinstance(item, dict) or item.get("id") != expected:
            raise ValueError("地图已更新，请重新运行演示")
        source = item.get("sceneVersion") or item.get("scene")
        if (source or self.scene["id"] != "arena") and source != self.scene["version"]:
            raise ValueError("场景已更新，请重新建图")
        return item

    def has_replay(self, expected):
        try:
            return bool(self.artifact("demo.json", expected)["frames"])
        except (OSError, KeyError, ValueError):
            return False

    def load(self):
        revision = None
        self.transition = self.map_meta = None
        # Scene geometry is for the viewer only. A stored map does not establish live localization.
        self.frame = dict(phase="offline", note="", truth=[0., 0., 0.], pose=[0., 0., 0.],
                          walls=WALLS if self.scene["id"] == "arena" else [])
        try:
            item = read_version(self.work, self.scene, pixels=True)
            revision = item.survey["id"]
            if not item.compatible:
                self.frame["note"] = "地图不支持当前场景定位，请使用 FAST-LIO2 重新建图"
            else:
                self.frame.update(id=item.survey["id"], sceneVersion=self.scene["version"], map=item.preview())
                network = self.work/"active-network.geojson"
                if self.profile == "experimental" and network.is_file():
                    self.frame["networkActive"] = json.loads(network.read_bytes()).get("map") == item.survey["id"]
                seed = self.artifact("seed.json", revision)
                for key in ("scan", "truth", "pose", "ground", "slope", "lidarHeight", "body", "radius"):
                    if key in seed:
                        self.frame[key] = seed[key]
        except (OSError, KeyError, TypeError, ValueError):
            pass
        self.replay_available = self.has_replay(revision)

    def _versions(self, digest=None, *, pixels=False):
        rows = versions(self.indoor, [self.scene], scene_id=self.scene["id"], digest=digest, pixels=pixels)
        return (m for m in rows if m.compatible)

    def map_data(self, key, cloud):
        with self.guard:
            item = next(self._versions(key, pixels=not cloud), None)
            if not item or not item.saved:
                raise ValueError("找不到已保存的地图")
            if cloud:
                return item.files["fastlio.pcd"].split(b"DATA binary\n", 1)[1]
            preview = item.preview()
            preview["yaw"] = item.grid.get("yaw", 0)
            graph = road_network.read(item)
            if graph:
                preview["roads"] = [f["geometry"]["coordinates"][0] for f in graph["features"]
                                    if "startid" in f["properties"] and
                                    f["properties"]["startid"] < f["properties"]["endid"]]
            return preview

    def manage(self, data):
        """Edit saved resources under the session lock, without issuing motion commands."""
        op = data["op"]
        if op == "store_map":
            key = navigation_map(self.scene, self.frame)
            if not key or data.get("mapId") != key or data.get("mapFrame") != "map":
                raise ValueError("地图已变化，请刷新后重试")
            if self.frame["phase"] not in ("ready", "localizing", "arrived", "offline", "paused", "blocked", "preview"):
                raise ValueError("请先暂停任务再保存地图")
            name = data.get("name")
            if not isinstance(name, str) or not 1 <= len(name.strip()) <= 50 or not name.strip().isprintable():
                raise ValueError("地图名称需要 1 至 50 个字符")
            name = name.strip()
            preserve(self.work, self.scene, name=name, expected=key)
            if self.profile == "experimental":
                road_network.generate(next(self._versions(key)))
            self.map_meta = None
            return {"mapId": key, "name": name}

        key = data.get("mapId") if op in ("rename_map", "delete_map") else data["mapId"]
        item = next(self._versions(key), None)
        if op in ("rename_route", "delete_route"):
            if not item:
                raise ValueError("找不到已保存的路线")
            return item.edit_route(data)
        if op == "regenerate_network":
            if not item or not item.saved:
                raise ValueError("请先保存地图")
            return road_network.generate(item, force=True)

        if not item or not item.saved or item.digest != key:
            raise ValueError("找不到已保存的地图")
        deleting = op == "delete_map"
        active = navigation_map(self.scene, self.frame) == key
        if deleting and active and self.worker:
            raise ValueError("请先结束当前地图的仿真")
        name = data.get("name", "")
        if not deleting and (not isinstance(name, str) or not 1 <= len(name.strip()) <= 50 or not name.isprintable()):
            raise ValueError("请输入 1 至 50 个字符")
        preserve(item.folder, self.scene, expected=key, deleted=deleting, name=None if deleting else name.strip())
        self.map_meta = None
        if deleting and active:
            # Only remove the disposable working copy. The archived files stay in trash.
            for file in ("survey.json", "room.pgm", "room.yaml", "fastlio.pcd", "memory.db", "grid.json"):
                (self.work/file).unlink(missing_ok=True)
            self.load()

    def maps(self):
        with self.guard:
            current = navigation_map(self.scene, self.frame) if not self.transition else None
            items = [dict(mapId=m.digest, name=m.name, created=m.created,
                          algorithm=m.algorithm, height=m.survey.get("lidarHeight", 0),
                          extendable=self.profile == "experimental" and (m.folder/"memory.db").is_file(),
                          resolution=m.grid["resolution"],
                          current=m.digest == current, saved=m.saved, route=m.route(),
                          network=road_network.status(m) if self.profile == "experimental" else None) for m in self._versions()]
            items.sort(key=lambda m:(not m["current"], -m["created"]))
            return dict(scene=self.scene["id"], items=items)

    def _label(self, key):
        if key and (not self.map_meta or self.map_meta[0] != key):
            try:
                item = next(self._versions(key), None)
            except (OSError, sqlite3.Error):
                return None, False, None
            saved = bool(item and item.saved)
            self.map_meta = (key, item.name if saved else None, saved, item.algorithm if item else None)
        return self.map_meta[1:] if key else (None, False, None)

    def select(self, key):
        if self.worker or self.stopping or self.closed:
            raise ValueError("请先结束当前仿真")
        self.scene = metadata(key)
        self.work = self.indoor if key == "arena" else self.indoor.parent/"mines"/key
        self.run = self.watch = None
        self.load()

    def snapshot(self, watch=None):
        with self.guard:
            if watch and watch == self.watch:
                self.send("ping")
            self.touch = time.monotonic()
            age = self.touch-self.last
            phase = "stopping" if self.stopping else "boot" if self.transition else self.frame["phase"]
            map_id = navigation_map(self.scene, self.frame) if phase != "boot" else None
            name, saved, algorithm = self._label(map_id)
            return dict(self.frame, navProfile=self.profile, run=self.run, revision=self.revision, replay_available=self.replay_available,
                        scene=self.scene["id"], sceneVersion=self.scene["version"],
                        mapId=map_id, mapFrame="map" if map_id else None, mapName=name, mapSaved=saved, mapAlgorithm=algorithm,
                        localized=bool(map_id and self.worker and not self.stopping and age <= 4
                                       and self.frame.get("localized") is True),
                        active=bool(self.worker), age=round(age, 3), phase=phase)

    def start(self, rebuild, manual=False, no_prior=False, *, mode=None, cmu=False):
        with self.guard:
            if self.closed:
                raise ValueError("服务已关闭")
            if self.worker:
                raise ValueError("已有仿真进程")
            self.work.mkdir(parents=True, exist_ok=True)
            args = [*MISSION, f"AS2_NAV_PROFILE={self.profile}", "bash", "simulation/bench/run-unitree.sh", "mission"]
            if self.profile == "experimental" and cmu:
                args.append("--cmu")
            if self.scene["id"] != "arena":
                if metadata(self.scene["id"])["version"] != self.scene["version"]:
                    raise ValueError("场景已更新，请重新选择")
                args.extend(["--scene", self.scene["id"], "--version", self.scene["version"]])
            if rebuild:
                preserve(self.work, self.scene)
                args.append("--rebuild")
            if mode in ("extend", "explore", "teach"):
                args.append("--"+mode)
            if manual:
                args.append("--manual-survey")
            self.load()
            if not rebuild and (no_prior or ("map" not in self.frame and (self.work/"survey.json").exists())):
                args.append("--no-prior")
            if rebuild or "--no-prior" in args:
                self.frame = {}
            try:
                with (self.work / "console.log").open("ab") as log:
                    proc = launch(args, cwd=ROOT, stderr=log)
            except OSError:
                self.frame.update(phase="error", note="无法启动仿真，请检查 WSL")
                raise
            self.run = uuid.uuid4().hex
            self.worker = proc
            self.frame.update(phase="boot",note="")
            self.last = self.touch = time.monotonic()
            self.reader = threading.Thread(target=self.read, args=(proc,), daemon=True)
            try:
                self.reader.start()
            except RuntimeError:
                self.worker = None
                stop_worker(proc)
                raise

    def read(self, proc):
        error = ""
        try:
            inbox = read_lines(proc.stdout)
            while not self.stopping:
                if time.monotonic() - self.last > 120:
                    error = "仿真进程超时"
                    break
                try:
                    line = inbox.get(timeout=1)
                except queue.Empty:
                    continue
                if line is None:
                    break
                if not line.startswith(b"AS2 "):
                    continue
                packet = json.loads(line[4:])
                with self.guard:
                    self.accept(packet)
                    if self.last-self.touch>180:
                        self.shutdown()
        except (OSError, ValueError, KeyError, TypeError):
            error = "仿真数据流中断"
        finally:
            stop_worker(proc, timeout=8)
            with self.guard:
                self.worker = None
                self.watch = None
                self.load()
                if error or not self.stopping:
                    self.frame.update(phase="error", note=error or "启动或运行失败，请检查 WSL 运行日志")
                self.stopping = False

    def accept(self, packet):
        # During a service switch a few queued packets can still belong to the old map.
        phase = packet["phase"]
        if self.transition and phase != self.transition and not packet.pop("switchRejected", False):
            return
        self.transition = None
        previous = self.frame["phase"]
        if (self.frame.get("id") != packet.get("id") or
                (phase != previous and {phase, previous} & {"unmapped", "mapping", "boot"})):
            self.frame = {}
            self.replay_available = False
            self.map_meta = None
        self.frame.update(packet)
        self.last = time.monotonic()

    def send(self, op, **payload):
        if not self.worker or self.stopping:
            return
        try:
            send_line(self.worker, json.dumps(dict(op=op, **payload)))
        except (OSError, ValueError):
            self.stopping = True

    def shutdown(self):
        with self.guard:
            if self.worker and not self.stopping:
                self.send("exit")
                self.stopping = True

    def close(self):
        with self.guard:
            self.closed = True
            if not self.worker:
                return
            self.shutdown()
            reader = self.reader
        reader.join(timeout=16)

    def request(self, data):
        """Serialize changes to the current simulation. Only motion needs a watchdog."""
        with self.guard:
            try:
                op = data["op"]
                version = CommandVersion.model_validate(data)
                age = time.time() * 1000 - version.sent_ms
                if not -100 <= age <= 1000 or data.get("run") != self.run:
                    raise ValueError("仿真指令已过期")
                if version.revision != self.revision:
                    raise ValueError("任务已变化，请确认当前目标后重试")
                detail = self.action(data)
                self.revision += 1
                if op in ("go", "resume", "repeat") and self.frame["phase"] != "mapping":
                    self.watch = uuid.uuid4().hex
                    return 200, {"watch": self.watch, "revision": self.revision}
                if op != "crate":
                    self.watch = None
                return 200, {"revision": self.revision, **(detail or {})}
            except (sqlite3.Error, OSError):
                if op in ("load_map", "store_map"):
                    return 503, {"error": "无法访问地图，请检查本机存储"}
                return 503, {"error": "仿真启动或存储失败，请检查 WSL 和可用空间"}
            except ValidationError as exc:
                issue = exc.errors()[0]
                message = {"revision": "导航页面版本过旧，请刷新页面后重新选点",
                           "loops": "巡检圈数必须为 1 至 8 的整数",
                           "down": "趴下时不能移动", "gait": "无效的模拟步态或速度"}
                default = "导航参数无效" if issue["type"] == "missing" else "参数超出范围"
                if issue["loc"][0] == "waypoints":
                    if len(issue["loc"]) == 1:
                        return 409, {"error": "请至少选择 2 个巡检点"}
                    return 409, {"error": f"第 {issue['loc'][1] + 1} 个巡检点的坐标或朝向无效"}
                return 409, {"error": message.get(issue["loc"][0], default)}
            except (ValueError, TypeError, KeyError, OverflowError) as exc:
                return 409, {"error": str(exc) if isinstance(exc, ValueError) else "导航参数无效"}

    def change_map(self, d):
        op = d["op"]
        if op == "rebuild" and self.scene.get("presetSurvey") is False:
            raise ValueError("当前场景没有预设扫描路线")
        if self.worker and (self.frame["phase"] not in ("unmapped", "ready", "arrived")
                            or not stationary(self.frame) or any(self.frame.get("cmd", ()))):
            raise ValueError("请先结束任务并等待机器人停稳")
        if op == "load_map":
            if d.get("mapFrame") != "map" or not d.get("mapId"):
                raise ValueError("请选择兼容的地图和坐标系")
            item = next(self._versions(d["mapId"]), None)
            if not item or not item.saved:
                raise ValueError("地图已变化或不兼容，请选择 FAST-LIO2 地图或重新建图")
            graph = road_network.read(item) if d.get("network") is True else None
            if d.get("network") is True and not graph:
                raise ValueError("请先生成路网")
            activate(self.work, item)
            road_network.select(self.work, graph)
            if not self.worker:
                self.load()
                return
            self.send(op, id=item.survey["id"])
            self.transition = "localizing"
        elif not self.worker:
            self.start(True, manual=op == "survey", mode=op)
        else:
            preserve(self.work, self.scene)
            self.send(op)
            self.transition = "mapping"

    def action(self, d):
        with self.guard:
            op = d["op"]
            if op == "scene":
                return self.select(d["scene"])
            if self.closed or self.stopping or d.get("run") != self.run:
                raise ValueError("仿真实例已变化")
            if self.profile != "experimental" and (op in ("repeat", "regenerate_network", "extend")
                                                   or d.get("network") or d.get("planner") == "scan"):
                raise ValueError("路网、SCAN 和 RTAB-Map 续建仅在实验配置中可用")
            if op == "launch":
                if not isinstance(d.get("noPrior", False), bool):
                    raise ValueError("地图加载参数无效")
                return self.start(False, no_prior=d.get("noPrior", False), cmu=d.get("cmu") is True)
            if op == "shutdown":
                return self.shutdown()
            phase = self.frame["phase"]
            # Brakes may arrive while ROS services for a new scene or survey are starting.
            if self.transition or phase == "boot":
                if op == "pause":
                    return self.send(op)
                raise ValueError("请等待仿真就绪")
            if op in ("rename_route", "delete_route", "regenerate_network", "rename_map", "delete_map", "store_map"):
                return self.manage(d)
            if op == "extend":
                key = navigation_map(self.scene, self.frame)
                if not key or key != d.get("mapId") or not (self.work/"memory.db").is_file():
                    raise ValueError("请先载入有 RTAB-Map 数据库的地图")
            if op in ("survey", "teach", "rebuild", "explore", "extend", "load_map"):
                return self.change_map(d)
            if not self.worker:
                raise ValueError("请先启动仿真")
            if op == "mode":
                action = ACTIONS.get(d.get("command"))
                if not action or action.method not in ("SwitchGait", "SpeedLevel"):
                    raise ValueError("无效的步态或设备速度")
                state = self.frame.get("sport")
                if not state or time.monotonic()-self.last > 4:
                    raise ValueError("请等待仿真运动状态更新")
                manual = (phase == "mapping" and self.frame.get("manualMapping")
                          and not self.frame.get("saving") and self.frame.get("map"))
                if (not manual and phase not in ("ready", "paused", "arrived", "unmapped")
                        or self.frame.get("down") or state.get("fsm_id") not in action.modes
                        or state.get("process_state") != 0 or any(self.frame.get("cmd", ()))
                        or not stationary(self.frame)):
                    raise ValueError("请先站立并停稳，再切换步态或速度")
                # The SDK separates SpeedLevel from Move. Use existing local
                # operating bounds, never inferred firmware multipliers.
                value, = action.args
                params = {}
                if action.method == "SpeedLevel":
                    params["limits"] = MOVE_DEFAULTS if value == 0 else MOVE_LIMITS
                return self.send(action.method, data=value, revision=self.revision+1, **params)
            if phase == "mapping":
                if op == "pause":
                    return self.send(op)
                if op == "mark" and self.frame.get("teaching"):
                    seconds = float(d["seconds"])
                    if not math.isfinite(seconds) or seconds < 0:
                        raise ValueError("请输入有效停留时间")
                    return self.send(op, seconds=seconds)
                if self.frame.get("saving"):
                    raise ValueError("正在生成地图")
                if self.frame.get("autoSurvey") and op == "takeover":
                    return self.send(op)
                if self.frame.get("autoSurvey") and op == "resume" and self.frame.get("surveyPaused"):
                    return self.send(op)
                if op == "save_map" and (self.frame.get("autoSurvey") or self.frame.get("manualMapping")):
                    if not self.frame.get("map"):
                        raise ValueError("请等待首张地图")
                    return self.send(op)
                if not self.frame.get("manualMapping") or op != "drive" or d.get("down") is not False:
                    raise ValueError("请先结束采集")
            if phase == "unmapped" and op not in ("drive", "pause"):
                raise ValueError("请先选择地图或前往采集建图")
            if phase == "localizing":
                raise ValueError("等待定位完成")
            if op in ("plan", "patrol", "go", "repeat", "resume", "relocalize"):
                expected = navigation_map(self.scene, self.frame)
                if not expected or d.get("mapId") != expected or d.get("mapFrame") != "map":
                    raise ValueError("地图版本或坐标系不匹配，请重新选择巡检任务")
                if op != "relocalize" and (self.frame.get("localized") is not True or time.monotonic()-self.last > 4):
                    raise ValueError("请先完成定位")
            if op == "repeat":
                if phase not in ("ready", "arrived", "blocked", "paused") or not stationary(self.frame):
                    raise ValueError("请先停车并等待任务结束")
                item = next(self._versions(d["mapId"]), None)
                route = item.route() if item else None
                if not route or len(route["keys"])<2:
                    raise ValueError("没有可用的示教路线")
                loops = d.get("loops",1)
                if type(loops) is not int or not 1 <= loops <= 8:
                    raise ValueError("巡检圈数需为 1 至 8")
                return self.send(op, route=route["keys"], loops=loops, back=d.get("back") is True)
            if op == "relocalize":
                if phase not in ("ready", "arrived", "paused", "blocked", "preview") or not stationary(self.frame):
                    raise ValueError("请先暂停任务并等待机器人停稳")
                if "candidate" in d:
                    registration = self.frame.get("registration") or {}
                    search = registration.get("search") or {}
                    if (type(d["candidate"]) is not int or d["candidate"] != search.get("id")
                            or not registration.get("alternatePose") or not self.frame.get("localized")):
                        raise ValueError("定位候选已更新，请重新选择")
                    return self.send(op, candidate=d["candidate"])
                return self.send(op)
            if op == "drive":
                if phase not in ("manual", "mapping", "unmapped") and (
                        phase not in ("ready", "arrived", "paused") or not stationary(self.frame)):
                    raise ValueError("请先暂停任务并等待机器人停稳")
                drive = Drive.model_validate(d)
                if math.hypot(drive.vx / MOVE_LIMITS[0], drive.vy / MOVE_LIMITS[1]) > 1 + 1e-9:
                    raise ValueError("无效的模拟步态或速度")
                velocity = [drive.vx, drive.vy, drive.wz]
                if drive.down and any(velocity):
                    raise ValueError("趴下时不能移动")
                return self.send("drive", velocity=velocity, down=drive.down)
            direct = op == "go" and any(k in d for k in ("waypoints", "x", "y", "yaw"))
            if direct and d.get("planner") != "nav2":
                raise ValueError("直接启动点位任务请选择 Nav2")
            if op in ("plan", "patrol") or direct:
                if phase not in ("ready", "paused", "preview", "arrived", "blocked"):
                    raise ValueError("请先暂停当前任务")
                patrol = Patrol.model_validate(d) if op == "patrol" or (direct and "waypoints" in d) else None
                goals = patrol.waypoints if patrol else [Station.model_validate(d)]
                check_positions(self.frame.get("map"), goals)
                debug = {"candidates": True} if d.get("candidates") is True else {}
                if patrol:
                    return self.send(op, waypoints=[goal.pose() for goal in goals], loops=patrol.loops, **debug)
                return self.send(op, goal=goals[0].pose(), **debug)
            if op == "crate" and d.get("clear") is not True:
                point = Point.model_validate(d)
                check_positions(self.frame.get("map"), [point], crate=True)
                return self.send(op, point=[point.x, point.y])
            if op not in ("pause","resume","cancel","go","crate"):
                raise ValueError("不支持的导航操作")
            if op=="go" and phase!="preview":
                raise ValueError("请选择导航目标或预览路径")
            if op=="go" and d.get("planner")=="scan":
                return self.send(op, planner="scan")
            if op=="resume" and phase not in ("paused","blocked"):
                raise ValueError("没有待恢复的任务")
            self.send(op)
