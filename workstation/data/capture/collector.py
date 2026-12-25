"""DDS sensor sampling, independent of the web UI, control code or ROS installation."""

import time
from collections import defaultdict
import numpy as np
from communication.dds.transport import DDS, INTERNAL, JETSON
from communication.dds.schema import CLOUD, LASER_IMU, VIDEO, POINT, ROBOT, decode, name
from data.quality.quality import Metric, compact
from perception.lidar.cloud import cloud_values, field_values

NORMAL = {
    CLOUD,
    LASER_IMU,
    "rt/lf/sportmodestate",
    "rt/lf/lowstate",
    "rt/lf/bmsstate",
    "rt/lf/mainboardstate",
    "rt/utlidar/lidar_state",
    "rt/uwbstate",
}
# The local bridge profile is read-only and cannot expand the initial selection.
BRIDGE_TOPICS = NORMAL | {
    "rt/lowstate", "rt/sportmodestate", "rt/secondary_imu", "rt/lf/secondary_imu",
    "rt/utlidar/robot_pose", "rt/uslam/frontend/odom", "rt/uslam/localization/odom",
    "rt/odom", "rt/imu", "rt/joint_states", "rt/tf", "rt/tf_static", "rt/scan",
    "rt/lf/secondary_bmsstate", "rt/lowstate_raw",
}
BENCH_PROFILES = {
    "cloud": {CLOUD},
    "imu": {LASER_IMU},
    "pair": {LASER_IMU, CLOUD},
    "motion": {LASER_IMU, CLOUD, "rt/lf/sportmodestate", "rt/lf/lowstate"},
    "normal": NORMAL,
    "high": NORMAL | {"rt/lowstate", "rt/sportmodestate"},
}


def preview(t, message):
    if ROBOT[t] is POINT:
        values = cloud_values(message, max(1, message.width * message.height), True)
        meta = {
            k: compact(getattr(message, k))
            for k in (
                "header",
                "height",
                "width",
                "fields",
                "point_step",
                "row_step",
                "is_bigendian",
                "is_dense",
            )
        }
        meta.update(
            valid_points=len(values), raw_points=message.width * message.height, columns=values.shape[1]
        )
        if len(values):
            meta.update(min=compact(np.nanmin(values, axis=0)), max=compact(np.nanmax(values, axis=0)))
        for f in message.fields:
            if (f.name in ("timestamp", "ring") and f.datatype in (4, 8) and f.count == 1
                    and 0 <= f.offset <= message.point_step - {4: 2, 8: 8}[f.datatype] and len(values)):
                a = field_values(message, f)
                meta[f.name + "_range"] = compact([np.min(a), np.max(a)])
        return meta, values
    if t == VIDEO:
        return {
            "time_frame": message.time_frame,
            **{k: len(getattr(message, k)) for k in ("video720p", "video360p", "video180p")},
        }, None
    m = compact(message)
    if "motor_state" in m:
        m["motor_state"] = m["motor_state"][:12]
    return m, None


class CdrSource:
    """Record every CDR frame before throttling expensive UI previews."""

    records_cdr = True

    def __init__(self):
        self.metrics = defaultdict(Metric)
        self.clouds = {}
        self.last_decode = {}
        self.on_cdr = self.on_sample = None

    def consume(self, topic, raw, now, arrival):
        metric = self.metrics[topic]
        metric.add(len(raw), now)
        if self.on_cdr:
            self.on_cdr(topic, raw, arrival)
        if topic in ("rt/lowstate", "rt/lowstate_raw", "rt/sportmodestate"):
            if now - self.last_decode.get(topic, 0) < 0.02:
                return
            self.last_decode[topic] = now
        try:
            message = decode(ROBOT[topic], raw)
            sample, cloud = preview(topic, message)
            metric.sample(topic, sample)
            if cloud is not None:
                self.clouds[topic] = (metric.n, now, cloud)
            if self.on_sample:
                self.on_sample(topic, message, sample)
        except Exception as exc:
            self.decode_error(topic, exc)

    def decode_error(self, topic, exc):
        metric = self.metrics[topic]
        metric.bad += 1
        metric.valid_run = 0
        metric.preview = {}
        metric.issues = [f"{type(exc).__name__}: {str(exc)[:120]}"]


class Capture(CdrSource):
    ready = True

    def __init__(self, address, mode, peers, selected, domain=0, *, wireless_robot=None):
        super().__init__()
        self.dds = DDS(address, mode, peers, [wireless_robot] if wireless_robot else [INTERNAL, JETSON], domain)
        self.mode = mode
        self.domain = domain
        self.address = address
        self.selected = set(selected)
        self.observed = {}
        self.last_poll = 0
        self.start = time.perf_counter()
        self.wireless = bool(wireless_robot)
        self.paced = mode == "peer"
        self.pauses = 0
        self.resume_at = 0
        self.last_pause = 0

    def topics(self):
        for t, endpoints in self.observed.items():
            active = t in self.dds.active
            yield t, endpoints, dict(
                key=t, type=endpoints[0]["type"], present=active, visible=active,
                supported=t in ROBOT and any(p["type"] == name(ROBOT[t]) for p in endpoints),
                origin=sorted({e for p in endpoints for e in p["locators"]}),
                error=self.dds.errors.get(t, ""),
            )

    def _cloud_stalled(self, pc, now):
        lagging = (pc.lag or 0) > 0.28 and pc.last > self.last_pause
        return lagging or now - max(pc.last, self.last_pause) > 4

    def update(self, wanted):
        self.selected = wanted
        self.step()

    def step(self):
        now = time.perf_counter()
        refresh = now >= self.last_poll + 0.5
        if refresh:
            self.dds.discover()
            self.observed.update(self.dds.active)
            self.last_poll = now
        # Overloaded links can deliver valid but increasingly old scans, even
        # with BEST_EFFORT. Temporarily release only the cloud reader so the
        # publisher can catch up. Never change the robot's publication settings.
        pc = self.metrics.get(CLOUD)
        streaming = self.paced and pc and CLOUD in self.selected and CLOUD in self.dds.readers
        if self.wireless and CLOUD in self.selected:
            # A scan is ~2 MB. Do not subscribe continuously on a slow radio.
            # The small IMU stream gives us a live measure of the sender backlog.
            imu = self.metrics.get(LASER_IMU)
            lag = (imu.lag or 0) if imu and now - imu.last < 2 else 0
            received = pc and pc.last > self.last_pause
            if CLOUD in self.dds.readers and (received or lag > 1.1):
                self.pauses += 1
                self.last_pause = now
                self.resume_at = now + .2
                refresh = True
            # Allow for normal Wi-Fi jitter after one second of recovery.
            # Keep backing off while the sensor is genuinely falling behind.
            if self.resume_at and lag > (.45 if now - self.last_pause >= 1 else .15):
                self.resume_at = now + .1
        elif streaming and not self.resume_at and self._cloud_stalled(pc, now):
            self.pauses += 1
            self.resume_at = now + 0.85
            self.last_pause = now
            refresh = True
        if self.resume_at and now >= self.resume_at:
            self.resume_at = 0
            refresh = True
        if refresh:
            self.dds.select(self.selected - {CLOUD} if self.resume_at else self.selected)
        idle = True
        for topic, raw, info in self.dds.read():
            idle = False
            self.consume(topic, raw, time.perf_counter(), info)
        if idle:
            time.sleep(0.001)

    def report(self, full=False):
        now = time.perf_counter()
        return dict(
            interface=self.dds.interface,
            ip=self.address,
            mode=self.mode,
            domain=self.domain,
            cloud_pauses=self.pauses,
            reader_reliable=self.dds.prefer_reliable,
            duration_s=round(now - self.start, 3),
            observed=self.observed if full else self.dds.active,
            errors=self.dds.errors,
            selected=sorted(self.selected),
            metrics={
                t: m.report(now, t in self.dds.readers and t in self.selected, full)
                for t, m in self.metrics.items()
            },
        )
