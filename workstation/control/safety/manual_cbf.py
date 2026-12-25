"""Read-only scan transport for locally configured WebRTC manual control."""
from concurrent.futures import ThreadPoolExecutor
import json
import secrets
from threading import Event, Thread
from time import perf_counter as monotonic

import numpy as np

from communication.webrtc.topics import USLAM_COMMAND, USLAM_REPORT
from shared.cbf import filter_velocity
from control.safety.cbfkit_solver import KitSolver


class ManualCBF:
    def __init__(self, conn):
        self.conn = conn
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="manual-cbfkit")
        self.solver = self.executor.submit(KitSolver)
        self.pending = {}
        self.sample = None
        self.last_stamp = -1
        self.limited = False
        self.closed = Event()
        self.next_scan = Event()
        self.unsubscribe = conn.subscribe(USLAM_REPORT, self.receive)
        self.worker = Thread(target=self.poll, daemon=True)
        self.worker.start()

    def poll(self):
        follow = False
        while not self.closed.is_set():
            self.next_scan.clear()
            if not self.conn.is_connected:
                self.sample = None
                self.closed.wait(.1)
                continue
            key = secrets.token_hex(16)
            sent = self.pending[key] = monotonic()
            if len(self.pending) > 5:
                self.pending.pop(next(iter(self.pending.copy()), None), None)
            try:
                mode = "next" if follow else "scan"
                self.conn.publish(USLAM_COMMAND, f"as2cbf/{mode}/{key}")
            except Exception:
                self.sample = None
            # A new frame wakes the next request. Retry at the original poll
            # cadence on loss, respecting the service's 40 ms query interval.
            follow = self.next_scan.wait(.1) or follow
            self.closed.wait(max(0., sent+.04-monotonic()))

    def receive(self, msg):
        text = msg.get("data")
        if isinstance(text, dict):
            text = text.get("data")
        if not isinstance(text, str) or not text.startswith("AS2CBF "):
            return
        try:
            data = json.loads(text[7:])
            sent = self.pending.pop(data["id"], None)
            if sent is None or self.closed.is_set():
                return
            if "error" in data:
                self.sample = None
                return
            stamp = data["stamp"]
            if type(stamp) is not int or stamp <= self.last_stamp:
                return
            age = float(data["age"])
            waited = float(data.get("waited", 0.))
            if not 0 <= waited <= monotonic()-sent:
                raise ValueError
            if "waited" in data:
                self.next_scan.set()
            xy = np.asarray(data["xy"], dtype=float) * .0001
            if (not 0 <= age <= 1 or xy.ndim != 2 or xy.shape[1] != 2 or not 0 < len(xy) <= 180
                    or not np.isfinite(xy).all()):
                raise ValueError
            self.last_stamp = stamp
            # Only subtract time spent waiting for the scan on Orin. Charge
            # both network legs and processing without synchronizing clocks.
            self.sample = sent+waited-age, xy
        except (ValueError, KeyError, TypeError, OverflowError):
            self.sample = None

    def points(self):
        sample = self.sample
        if sample is None or self.closed.is_set() or monotonic()-sample[0] > .3:
            return None
        return sample[1]

    def apply(self, velocity):
        if not any(velocity):
            self.limited = False
            return velocity
        points = self.points()
        if points is None:
            raise ValueError("等待新鲜的机载扫描")
        if not self.solver.done():
            raise ValueError("CBFKit 正在预热")
        result = filter_velocity(velocity, points, project=self.solver.result())
        self.limited = tuple(velocity) != result
        return result

    def status(self):
        if not self.solver.done():
            return "CBFKit 正在预热"
        if self.solver.exception():
            return "CBFKit 初始化失败，手动移动已锁定"
        sample = self.sample
        if sample is None or self.closed.is_set():
            return "扫描不可用，手动移动已锁定"
        if monotonic()-sample[0] > .3:
            return "扫描已过期，手动移动已锁定"
        return "正在限制速度" if self.limited else "扫描已连接"

    def close(self):
        self.closed.set()
        self.next_scan.set()
        self.executor.shutdown(wait=False, cancel_futures=True)
        self.unsubscribe()
