"""Passive planar navigation measurements. No ROS dependency or control outputs."""
from collections import deque
import math

import numpy as np


def squared_error(xy, path):
    """Distance to the current map-frame polyline, including repeated poses."""
    points = np.asarray(path, dtype=float)
    if len(points) == 1:
        return math.dist(xy, points[0]) ** 2
    offsets = xy - points[:-1]
    edges = np.diff(points, axis=0)
    lengths = (edges * edges).sum(axis=1)
    fractions = np.divide((offsets * edges).sum(axis=1), lengths,
                          out=np.zeros_like(lengths), where=lengths > 0)
    residual = offsets - edges * fractions.clip(0, 1)[:, None]
    return float((residual ** 2).sum(axis=1).min())


class Evaluation:
    def __init__(self, now, velocity):
        self.start = self.previous = now
        self.velocity = velocity
        self.commands = deque(maxlen=96)  # Overlap consecutive HTTP polls.
        self.nav_receipts = deque(maxlen=96)
        self.recoveries = {}
        self.timing_log = None
        self.durations = []
        self.timing = dict(controlTimeouts=None, controlP50Ms=None, controlP95Ms=None, controlP99Ms=None)
        self.count = self.tracked = self.nav = 0
        self.distance = self.reverse = self.lateral = self.rotation = self.error = 0.
        self.clearance = self.first = self.last = None
        self.acceleration = self.angular = None
        self.max_station_error = self.max_station_yaw = None

    def station(self, pose, goal, free):
        self.max_station_error = max(self.max_station_error or 0., math.dist(pose[:2], goal[:2]))
        if not free:
            yaw = abs(math.remainder(pose[2]-goal[2], math.tau))
            self.max_station_yaw = max(self.max_station_yaw or 0., yaw)

    def attach_timing(self, log, hz):
        self.timing_log = log
        self.offset = log.stat().st_size
        self.deadline_ns = 1e9/hz

    def read_timing(self):
        if self.timing_log is None:
            return
        before = len(self.durations)
        with self.timing_log.open("rb") as stream:
            stream.seek(self.offset)
            for line in stream:
                if not line.endswith(b"\n"):
                    break
                self.offset += len(line)
                tag, _, value = line.strip().partition(b" ")
                if tag == b"AS2_MPPI_NS" and value.isdigit():
                    self.durations.append(int(value))
        if len(self.durations) != before:
            ns = np.asarray(self.durations)
            ms = np.percentile(ns, [50, 95, 99])/1e6
            self.timing = dict(controlSamples=len(ns), controlTimeouts=int(np.sum(ns > self.deadline_ns)),
                               controlP50Ms=float(ms[0]), controlP95Ms=float(ms[1]), controlP99Ms=float(ms[2]))

    def feedback(self, goal_id, count):
        # Nav2 reports a cumulative count per NavigateToPose action.
        self.recoveries[goal_id] = max(self.recoveries.get(goal_id, 0), count)

    def record(self, now, stage, velocity, *, received_ns=None):
        self.commands.append([round(now - self.start, 6), stage, *velocity])
        self.count += 1
        if stage == "nav":
            if not self.nav:
                self.first = now
            self.last = now
            self.nav += 1
            if received_ns is not None:
                self.nav_receipts.append((self.nav, received_ns))

    def sample(self, now, velocity, pose, path, scan, radius):
        dt = now - self.previous
        if dt <= 0:
            return
        self.record(now, "actual", velocity)
        vx, vy, wz = velocity
        self.acceleration = max(self.acceleration or 0., math.dist(velocity[:2], self.velocity[:2])/dt)
        self.angular = max(self.angular or 0., abs(wz - self.velocity[2])/dt)
        self.velocity, self.previous = velocity, now
        self.distance += math.hypot(vx, vy)*dt
        self.reverse += max(-vx, 0.)*dt
        self.lateral += abs(vy)*dt
        self.rotation += abs(wz)*dt
        nearest = float(np.min(scan))
        if nearest < 15.:  # 15 is also the no-return marker in Arena.scan().
            gap = nearest - radius
            self.clearance = gap if self.clearance is None else min(self.clearance, gap)
        if path:
            self.error += squared_error(pose[:2], path)
            self.tracked += 1

    def report(self, pose, goal, contacts):
        self.read_timing()
        hz = None
        if self.nav > 1 and self.last > self.first:
            hz = (self.nav - 1)/(self.last - self.first)
        return dict(commandCount=self.count, commands=list(self.commands),
                    navReceiptNs=list(self.nav_receipts), evaluation=dict(
            elapsedS=self.previous-self.start, distanceM=self.distance, reverseM=self.reverse,
            lateralM=self.lateral, rotationRad=self.rotation, minScanClearanceM=self.clearance,
            peakAcceleration=self.acceleration, peakAngularAcceleration=self.angular,
            trackingRmseM=math.sqrt(self.error/self.tracked) if self.tracked else None,
            maxStationErrorM=self.max_station_error, maxStationYawRad=self.max_station_yaw,
            goalErrorM=math.dist(pose[:2], goal[:2]) if goal else None,
            yawErrorRad=abs(math.remainder(pose[2]-goal[2], math.tau)) if goal and goal[2] is not None else None,
            collisions=int(bool(contacts)), controlHz=hz,
            recoveries=sum(self.recoveries.values()) if self.recoveries else None,
            **self.timing))
