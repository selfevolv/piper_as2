"""Local control plane for read-only capture. One transport per session."""

from contextlib import ExitStack
from collections import deque
from datetime import datetime, timezone
import gc
import logging
from ipaddress import IPv4Address
import json
import psutil
import subprocess
import sys
import threading
import time
from communication.dds.schema import CLOUD, LASER_IMU
from data.capture.collector import BRIDGE_TOPICS, Capture, NORMAL
from data.capture.adapters import RTC, VIDEO_KEY, BrowserPreview, RECORDABLE
from data.capture.record import Recorder
from communication.dds.transport import INTERNAL, bridge_peers, load_peers, interface_for
from communication.dds.wireless import WirelessDiscovery

BODY_TOPICS = {"rt/lf/lowstate", "rt/lf/sportmodestate"}


def check_wifi_route(source, robot):
    """Match the launcher's read-only check even when bridge is started via the UI."""
    if sys.platform != "win32":
        return
    command = f"""
    $ip=Get-NetIPAddress -IPAddress {IPv4Address(source)} -AddressState Preferred -ErrorAction Stop
    $route=Get-NetRoute -PolicyStore ActiveStore -DestinationPrefix {INTERNAL}/32 -ErrorAction Stop
    if ($route.Count -gt 1 -or $route.InterfaceIndex -ne $ip.InterfaceIndex -or
        $route.NextHop -ne '{IPv4Address(robot)}') {{ exit 1 }}
    """
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if result.returncode:
        raise RuntimeError(f"无线 DDS 路由未就绪，请核对 {source} 经 {robot} 到 {INTERNAL}/32 的路由。")


STREAM_NAMES = {
    CLOUD: "雷达点云", LASER_IMU: "雷达 IMU",
}


def stream_health(rows, wanted):
    """Only the selected task inputs gate readiness. Keep partial previews visible."""
    required = wanted & {CLOUD, LASER_IMU}
    observed = {row["topic"]: row for row in rows}
    checks = {}
    for topic in sorted(required):
        row = observed.get(topic, {})
        if not row.get("frames"):
            reason = "等待首帧"
        elif not row.get("fresh"):
            reason = "数据中断"
        elif topic == CLOUD and not row.get("sample", {}).get("valid_points"):
            reason = "无有效点"
        elif not row["valid_run"] and row.get("issues"):
            reason = "、".join(row["issues"])
        elif row["valid_run"] < 2:
            reason = "等待连续帧"
        else:
            reason = ""
        checks[STREAM_NAMES[topic]] = reason
    return checks


def topic_rows(adapter, wanted, now, allowed=None):
    """Build one consistent preview from discovery and the latest selected samples."""
    rows = []
    cloud = None
    pauses = getattr(adapter, "pauses", None)
    for t, endpoints, meta in sorted(adapter.topics()):
        supported = meta["supported"] and (allowed is None or t in allowed)
        selected = t in wanted and supported
        row = dict(meta, topic=t, selected=selected, supported=supported,
                   recordable=t in RECORDABLE and adapter.records_cdr,
                   publishers=sorted({p["process"] for p in endpoints}),
                   qos=[p["qos"] for p in endpoints], frames=0, hz=0, mbps=0, fresh=False)
        rows.append(row)
        if not selected or t not in adapter.metrics:
            continue
        row.update(adapter.metrics[t].report(now, row["present"] and adapter.ready))
        if t == CLOUD and pauses is not None:
            row["preview_pauses"] = pauses
        if row["fresh"]:
            if t in adapter.clouds and (not cloud or t == CLOUD):
                cloud = (t, *adapter.clouds[t])
    return rows, cloud


def supports_body(options):
    return options.get("mode") == "peer" and not options.get("topics")


class Center:
    def __init__(self, options):
        self.options = options
        self.control = threading.RLock()
        self.onboard = False
        self.incident = None
        self.state_lock = threading.Lock()
        self.thread = None
        self.end = threading.Event()
        self.recorder = Recorder()
        self.selected = set()
        self.set_idle()

    def set_idle(self, error="", checks=None):
        with self.state_lock:
            self.state = {"source": "", "rows": [], "status": "offline", "error": error, "checks": checks or {}}
            self.cloud = None
            self.preview = None

    def snapshot(self):
        with self.state_lock:
            result = dict(self.state)
        if result.get("updated") and time.perf_counter() - result["updated"] > 2:
            result.update(rows=[], status="offline", checks={}, error="采集端无响应")
        settings = {
            k: {
                a: b
                for a, b in opts.items()
                if a in ("ip", "robot", "domain")
            }
            for k, opts in self.options.items()
        }
        return dict(result, incident=self.incident, onboard=self.onboard,
                    sources=list(self.options), settings=settings, record=self.recorder.status(),
                    body_option=supports_body(self.options.get("bridge", {})))

    def bridge_lowstate(self):
        """Expose only the latest wireless bridge diagnostics, never a replay or wired source."""
        with self.state_lock:
            state = self.state
            wifi = self.options.get("wifi", {}).get("ip")
            robot = self.options.get("rtc", {}).get("robot")
            if (not wifi or not robot or state.get("source") != "bridge" or state["status"] != "live"
                    or state.get("ip") != wifi or not state.get("wireless_relay")
                    or INTERNAL not in state.get("upstream", [])):
                return {}
            topic = "rt/lf/lowstate"
            row = next((r for r in state["rows"] if r["topic"] == topic), None)
            if (not row or not row["selected"] or not row["fresh"] or row.get("issues")
                    or {address.partition(":")[0] for address in row.get("origin", [])} != {INTERNAL}):
                return {}
            elapsed = time.perf_counter() - state["updated"]
            if not 0 <= elapsed <= .8 or row["age_ms"] + elapsed * 1000 > 800:
                return {}
            sample = row["sample"]
            imu = sample.get("imu_state", {})
            return dict(robot=robot, frames=row["frames"], tick=sample.get("tick"),
                        age_ms=row["age_ms"] + round(elapsed * 1000),
                        imu={k: imu.get(k) for k in ("quaternion", "rpy")},
                        angles=[m.get("q") for m in sample.get("motor_state", [])[:12]])

    def start(self, source, owner=None, body_only=False):
        if self.onboard:
            raise ValueError("机载录制期间请勿重复采集")
        if source not in self.options:
            raise ValueError("未配置此来源")
        if self.thread and self.thread.is_alive():
            raise ValueError("请先断开当前采集")
        opts = self.options[source]
        if type(body_only) is not bool or (body_only and (source != "bridge" or not supports_body(opts))):
            raise ValueError("当前来源不支持仅机身状态")
        self.end.clear()
        if source == "bridge":
            topics = frozenset(BODY_TOPICS if body_only else opts.get("topics") or NORMAL)
            if not topics <= BRIDGE_TOPICS:
                raise ValueError("当前桥接配置包含不支持的传感器")
            opts = dict(opts, topics=topics, body_only=body_only)
            self.selected = set(topics)
        else:
            self.selected = RTC - {VIDEO_KEY} if source == "rtc" else set(NORMAL)
        self.set_idle()
        with self.state_lock:
            self.state.update(source=source, status="connecting", body_only=body_only)
            if source == "rtc":
                self.preview = BrowserPreview(opts["robot"], owner=owner)
        self.thread = threading.Thread(target=self._run, args=(source, opts), daemon=True)
        self.thread.start()

    def stop(self, owner=None):
        preview = self.preview
        if owner is not None and (not preview or preview.owner != owner):
            raise ValueError("采集会话已变更")
        self.end.set()
        self.set_idle()
        if self.thread:
            self.thread.join(timeout=5)
        self.recorder.stop()

    def reserve_onboard(self):
        with self.control:
            if self.state.get("source") or self.onboard:
                raise ValueError("请先断开电脑采集，避免重复订阅")
            self.onboard = True

    def release_onboard(self):
        with self.control:
            self.onboard = False

    def rtc(self, owner, frames, robot="", local=""):
        with self.state_lock:
            if not self.preview:
                raise ValueError("浏览器预览已结束")
            self.preview.receive(owner, frames)
            self.preview.origin = robot or self.preview.origin
            self.preview.local = local

    def select(self, topic, enabled):
        if not enabled and self.recorder.detail["recording"] and topic in self.recorder.topics:
            raise ValueError("录制期间不能取消该话题")
        with self.state_lock:
            if not any(row["topic"] == topic and row["supported"] for row in self.state["rows"]):
                raise ValueError("仅可订阅所列传感器")
            if enabled:
                self.selected.add(topic)
            else:
                self.selected.discard(topic)
                if self.cloud and self.cloud[0] == topic:
                    self.cloud = None

    def record(self, topics=None):
        state = self.snapshot()
        available = {
            row["topic"] for row in state["rows"]
            if row.get("recordable") and row["selected"] and row["fresh"]
        }
        if topics is not None and not set(topics) <= available:
            raise ValueError("请先订阅有数据的标准 ROS 2 话题")
        self.recorder.start(sorted(available) if topics is None else topics, source=state.get("source"))

    def finish(self):
        self.recorder.stop()

    def _save_incident(self, history, reason):
        if not history:
            return
        from data.library.resource_store import roots
        try:
            folder = roots()[0] / "diagnostics"
            folder.mkdir(exist_ok=True, parents=True)
            key = datetime.now(timezone.utc).strftime("incident-%Y%m%dT%H%M%S-%fZ.json")
            path = folder / key
            path.write_text(json.dumps(dict(reason=reason, samples=list(history)), ensure_ascii=False),
                            encoding="utf8")
            self.incident = str(path)
        except OSError:
            logging.warning("未能保存采集异常回溯", exc_info=True)

    def _run(self, source, opts):
        history = deque(maxlen=151)
        last_fresh = None
        incident_saved = False
        adapter = discovery = None
        error = ""
        try:
            dds = source in ("wired", "wifi", "bridge")
            wireless_bridge = source == "bridge" and opts["mode"] == "peer"
            if dds:
                trace = opts.get("trace")
                if wireless_bridge:
                    target = self.options.get("rtc", {}).get("robot")
                    if not target:
                        raise ValueError("无线桥接需要指定机械狗地址")
                    check_wifi_route(opts["ip"], target)
                    peers = bridge_peers(trace)
                else:
                    peers = load_peers(trace) + opts.get("peers", [])
                robot = None
                if source == "wifi" and not opts.get("peers"):
                    robot = self.options.get("rtc", {}).get("robot")
                    if robot:
                        if not peers:
                            raise ValueError("缺少 DDS 发现记录，请先运行 -RefreshPeers")
                        discovery = WirelessDiscovery(opts["ip"], robot, peers)
                        peers = [discovery.peer]
                adapter = Capture(opts["ip"], opts["mode"], peers, self.selected,
                                  opts.get("domain", 0), wireless_robot=robot)
            elif source == "rtc":
                adapter = self.preview
            else:
                raise ValueError("未知采集来源")
            adapter.on_cdr = self.recorder.push
            nic = interface_for(opts["ip"]) if dds else ""
            local = ""
            last = 0
            previous = set()
            began = time.perf_counter()
            last_sys = 0
            proc = psutil.Process()
            cpu = proc.cpu_percent()
            net = None
            net_last = None
            while not self.end.is_set():
                with self.state_lock:
                    wanted = set(self.selected)
                for t in previous - wanted:
                    adapter.metrics.pop(t, None)
                    adapter.clouds.pop(t, None)
                previous = wanted
                if discovery:
                    discovery.step()
                adapter.update(wanted)
                now = time.perf_counter()
                if now - last < 0.2:
                    continue
                last = now
                if now - last_sys >= 1:
                    cpu = proc.cpu_percent()
                    counter = psutil.net_io_counters(pernic=True).get(nic)
                    net = None
                    if counter and net_last is not None:
                        net = round(max(0, counter.bytes_recv - net_last) * 8e-6 / (now - last_sys), 3)
                    net_last = counter.bytes_recv if counter else None
                    last_sys = now
                if source == "rtc" and adapter.local != local:
                    local = adapter.local
                    net_last = net = None
                    try:
                        nic = interface_for(local) if local else ""
                    except RuntimeError:
                        nic = ""
                rows, cloud = topic_rows(adapter, wanted, now, opts.get("topics"))
                upstream = sorted({addr.partition(":")[0] for row in rows if row["present"] and row["selected"]
                                   for addr in row["origin"]}) if source == "bridge" else []
                fresh = any(r["fresh"] for r in rows)
                # A bounded diagnostic trace contains only rates and timing, never controller payloads.
                history.append(dict(at=time.time(), source=source, dropped=self.recorder.detail.get("dropped",0),
                                    streams={r["topic"]:{k:r.get(k) for k in
                                             ("hz","frames","mbps","fresh","relative_lag_ms","preview_pauses")}
                                             for r in rows if r["selected"]}))
                while history and history[0]["at"] < history[-1]["at"] - 30:
                    history.popleft()
                if fresh or not wanted:
                    last_fresh = now if fresh else None
                elif last_fresh and now - last_fresh >= 4 and not incident_saved:
                    self._save_incident(history, "所有已选数据流停更")
                    incident_saved = True
                streams = stream_health(rows, wanted) if adapter.records_cdr else {}
                ready = not any(streams.values()) if streams else any(r["fresh"] for r in rows)
                missing = [name for name, error in streams.items() if error]
                with self.state_lock:
                    if self.end.is_set():
                        break
                    self.cloud = cloud
                    self.state = dict(
                        source=source,
                        browserPending=source == "rtc" and not adapter.owner,
                        body_only=opts.get("body_only", False),
                        rows=rows,
                        wireless_relay=wireless_bridge,
                        interface=nic,
                        ip=opts.get("ip", getattr(adapter, "local", "")),
                        endpoint=None,
                        upstream=upstream,
                        uptime=round(now - began),
                        cpu=cpu,
                        memory=round(proc.memory_info().rss / 1048576, 1),
                        host_ram=psutil.virtual_memory().percent,
                        net=net,
                        overflow=getattr(adapter, "overflow", 0),
                        checks=streams,
                        reconnects=getattr(adapter, "reconnects", None),
                        status=("live" if ready else "waiting") if adapter.ready else "connecting",
                        domain=opts.get("domain", 0) if dds else None,
                        updated=now,
                        error=("等待" + "、".join(missing) + "，请查看连接详情"
                               if adapter.ready and missing and now - began > 5 else
                               "未收到机身数据，请核对无线链路和 DDS 发布端口缓存。"
                               if wireless_bridge and not fresh and now - began > 10 else ""),
                    )
        except Exception as exc:
            error = str(exc)[:160] if isinstance(exc, (RuntimeError, ValueError)) else type(exc).__name__
        finally:
            if error and not self.end.is_set() and not incident_saved:
                self._save_incident(history, error)
            with ExitStack() as cleanup:
                if discovery:
                    cleanup.callback(discovery.sock.close)
                if adapter and hasattr(adapter, "close"):
                    cleanup.callback(adapter.close)
                cleanup.callback(self.recorder.stop)
                if self.end.is_set():
                    error = ""
                self.set_idle(error)
            del adapter
            gc.collect()
