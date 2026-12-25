"""Separate local arrival time, source clock and publish timestamps."""

import math
import time
from collections import deque
from dataclasses import fields, is_dataclass
import numpy as np


def compact(value):
    if is_dataclass(value):
        return {
            f.name: compact(getattr(value, f.name))
            for f in fields(value)
            if not f.name.startswith("_") and f.name not in ("reserve", "wireless_remote")
        }
    if isinstance(value, dict):
        return {k: compact(v) for k, v in value.items() if k not in ("reserve", "wireless_remote")}
    if isinstance(value, (bytes, bytearray)):
        return list(value) if len(value) <= 48 else {"bytes": len(value)}
    if isinstance(value, (list, tuple, np.ndarray)):
        return [compact(v) for v in value] if len(value) <= 64 else {"length": len(value)}
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def stamp_of(m):
    stamp = m.get("header", {}).get("stamp", m.get("stamp"))
    if isinstance(stamp, dict):
        return stamp.get("sec", 0) + stamp.get("nanosec", 0) * 1e-9
    if isinstance(stamp, (int, float)):
        return stamp


def validity(t, m):
    reasons = []
    imu = m.get("imu_state", m)
    q = imu.get("quaternion")
    if q is not None and (len(q) != 4 or None in q or not 0.9 <= sum(v * v for v in q) <= 1.1):
        reasons.append("四元数无效")
    if imu.get("accelerometer") == [0, 0, 0]:
        reasons.append("机身加速度全零")
    if m.get("orientation") == dict(x=0, y=0, z=0, w=0):
        reasons.append("雷达朝向未提供")
    if m.get("linear_acceleration") == dict(x=0, y=0, z=0):
        reasons.append("雷达加速度全零")
    if "motor_state" in m and not any(j.get("q") for j in m["motor_state"][:12]):
        reasons.append("12 关节角全零")
    if "valid_points" in m and not m["valid_points"]:
        reasons.append("无有效点")
    if "soc" in m and not (0 <= m["soc"] <= 100):
        reasons.append("SOC 超出范围")
    if stamp_of(m) == 0:
        reasons.append("时间戳为零")
    return reasons


class Metric:
    def __init__(self):
        self.n = self.size = self.gaps = self.bad = self.backwards = self.same = 0
        self.first = self.last = self.stamp = self.firststamp = None
        self.longest = 0.0
        self.since = deque()
        self.invalid = 0
        self.clock = None
        self.base_offset = None
        self.lag = None
        self.peak_lag = 0.0
        self.stamp_steps = deque(maxlen=64)
        self.missed = 0
        self.period = None
        self.preview = {}
        self.issues = []
        self.stamp_kind = "未收到"
        self.frame = ""
        self.tick = None
        self.tick_step = None
        self.tick_deltas = deque(maxlen=100)
        self.jumps = 0
        self.checked = 0
        self.intervals = deque(maxlen=10000)
        self.last_size = 0
        self.last_wall = None
        self.valid_run = 0

    def add(self, nbytes, now):
        self.last_size = nbytes
        self.last_wall = time.time()
        if self.last is None:
            self.first = now
        else:
            gap = now - self.last
            self.intervals.append(gap * 1000)
            self.longest = max(self.longest, gap)
            if gap > 2.5:
                self.gaps += 1
                self.valid_run = 0
        self.last = now
        self.n += 1
        self.size += nbytes
        self.since.append((now, self.n, self.size))
        while self.since and now - self.since[0][0] > 5:
            self.since.popleft()

    def sample(self, t, m):
        self.preview = m
        self.checked += 1
        self.frame = m.get("header", {}).get("frame_id", "")
        self.issues = validity(t, m)
        # LiDAR IMUs can provide acceleration and gyro without an orientation estimate.
        invalid = any(reason != "雷达朝向未提供" for reason in self.issues)
        self.valid_run = 0 if invalid else self.valid_run + 1
        self.lag = None
        if self.issues:
            self.invalid += 1
        s = stamp_of(m)
        self.clock = None
        if s is None:
            self.stamp_kind = "无标准时间戳"
        elif s <= 0:
            self.stamp_kind = "零或无效"
        else:
            self.stamp_kind = "设备时基，未对时" if s < 1e9 else "Unix 时间，未确认同步"
            if self.stamp is not None:
                self.backwards += int(s < self.stamp)
                self.same += int(s == self.stamp)
                if s < self.stamp:
                    self.base_offset = None
                    self.stamp_steps.clear()
                    self.period = None
                # Estimate gaps only on regular, fully decoded sensor streams.
                step = s - self.stamp
                if 0 < step <= 1 and ("valid_points" in m or "angular_velocity" in m):
                    self.stamp_steps.append(step)
                    if len(self.stamp_steps) >= 16:
                        p = sorted(self.stamp_steps)[len(self.stamp_steps) // 2]
                        if (
                            sum(abs(x - p) < p * 0.1 for x in self.stamp_steps)
                            >= len(self.stamp_steps) * 0.6
                        ):
                            self.period = p
                if (
                    self.period
                    and 0 < step <= 10
                    and abs(step / self.period - round(step / self.period)) < 0.12
                ):
                    self.missed += max(0, round(step / self.period) - 1)
            # Unknown clock offset cancels. This measures additional lag since the
            # fastest observed arrival, not absolute one-way network latency.
            offset = self.last - s
            if self.base_offset is None or self.base_offset > offset:
                self.base_offset = offset
            self.lag = offset - self.base_offset
            self.peak_lag = max(self.peak_lag, self.lag)
            if self.lag > 0.8:
                self.issues.append("设备时序落后，暂停实时展示")
            if self.firststamp is None:
                self.firststamp = s
            self.stamp = s
        tick = m.get("tick")
        if isinstance(tick, int) and t == "rt/lf/lowstate":
            if self.tick is not None:
                delta = (tick - self.tick) % 2**32
                if 0 < delta < 10000:
                    self.tick_deltas.append(delta)
                    if len(self.tick_deltas) >= 20:
                        step = sorted(self.tick_deltas)[len(self.tick_deltas) // 2]
                        self.tick_step = step
                        if delta > step and delta % step == 0:
                            self.jumps += delta // step - 1
            self.tick = tick

    def report(self, now, live=True, full=False):
        age = now - self.last if self.last is not None else None
        n = self.n
        span = (self.last - self.first) if n else 0
        rate = (n - 1) / span if n > 1 and span > 0 else 0
        hz = mbps = 0
        if self.since:
            oldest, count, size = self.since[0]
            duration = max(0.001, self.last - oldest)
            hz = (n - count) / duration
            mbps = (self.size - size) * 8e-6 / duration
        fresh = (
            live
            and age is not None
            and bool(self.preview)
            and age <= max(0.8, min(5, 3.2 / max(rate, 0.1)))
            and (self.lag is None or (self.lag <= 0.8 and self.lag + age <= 1.35))
        )
        if not fresh:
            hz = mbps = 0
        ordered = sorted(self.intervals)

        def pct(p):
            return round(ordered[math.ceil(len(ordered) * p) - 1], 3) if ordered else None

        info = dict(
            frames=n,
            valid_run=self.valid_run,
            bytes=self.size,
            age_ms=round(age * 1000) if n else None,
            last_size=self.last_size,
            last_wall=self.last_wall,
            p95_ms=pct(0.95),
            p99_ms=pct(0.99),
            mean_interval_ms=round(1000 / rate, 3) if rate else None,
            fresh=fresh,
            hz=round(hz, 2),
            mbps=round(mbps, 4),
            mean_hz=round(rate, 3),
            mean_mbps=round(self.size * 8e-6 / span, 4) if span else 0,
            span_s=round(span, 3),
            interval_ms=round(1000 / hz, 3) if hz else None,
            max_gap_ms=round(1000 * self.longest, 2),
            gaps_over_2500ms=self.gaps,
            errors=self.bad,
            checked=self.checked,
            invalid=self.invalid,
            issues=self.issues,
            stamp_kind=self.stamp_kind,
            stamp_first=self.firststamp,
            stamp_last=self.stamp,
            backwards=self.backwards,
            duplicates=self.same,
            frame=self.frame,
            latency_ms=self.clock,
            estimated_missing_ticks=self.jumps if self.tick_step else None,
            relative_lag_ms=round(self.lag * 1000, 2) if self.lag is not None else None,
            peak_lag_ms=round(self.peak_lag * 1000, 2) if self.base_offset is not None else None,
            estimated_skips=self.missed if self.period else None,
            stamp_period_ms=round(self.period * 1000, 3) if self.period else None,
            tick_step=self.tick_step,
        )
        if full or fresh:
            info["sample"] = self.preview
        return info
