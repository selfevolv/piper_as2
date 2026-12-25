"""Serialized, bounded command exchange with an isolated MuJoCo worker."""

import json
import os
import queue
import threading

from runtime.workers.worker_io import launch, read_lines, send_line, stop_worker, worker_health
from simulation.scenes.assets import CACHE, ROOT

PYTHON = ROOT / ".venvs/sim" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
SETUP = "请运行 python scripts/setup/setup_as2.py sim 并按 docs/development/testing.md 准备模型资源"


class Simulation:
    def __init__(self, python=PYTHON):
        self.python = python
        self.lock = threading.Lock()
        self.process = None
        self.instance = None
        self.closed = False
        self.error = ""

    def health(self):
        # The exchange lock may be waiting for a cold interpreter for up to 20 s.
        return worker_health(self.process, self.python.is_file() and CACHE.is_dir(), self.error)

    def _start(self, piper=False):
        if not self.python.is_file():
            raise FileNotFoundError(SETUP)
        args = [str(self.python), "-E", "-s", "-B", "-u", "-X", "utf8", "-m", "simulation.runtime.worker"]
        if piper:
            args.append("--piper")
        self.process = launch(args, cwd=ROOT / "workstation")
        self.replies = read_lines(self.process.stdout)

    def _stop(self):
        proc, self.process = self.process, None
        self.instance = None
        if proc:
            stop_worker(proc, terminate_timeout=0)

    def close(self):
        with self.lock:
            self.closed = True
            self._stop()

    def request(self, op, instance=None, payload=None):
        stopped = dict(source="mujoco", status="stopped", valid=False)
        with self.lock:
            if self.closed:
                return 503, dict(stopped, error="服务已关闭")
            if op not in (
                "start",
                "start_piper",
                "state",
                "resume",
                "pause",
                "slow",
                "step",
                "whole_body",
                "reset",
                "stop",
            ):
                return 400, {"error": "无效仿真命令"}
            if op not in ("start", "start_piper", "state") and (
                not self.instance or instance != self.instance
            ):
                return 409, {"error": "仿真实例已改变，请刷新状态"}
            if op == "start_piper" and self.process is not None:
                return 409, {"error": "已有仿真实例，请先停止再切换"}
            if op == "stop":
                self._stop()
                return 200, stopped
            try:
                starting = self.process is None
                if starting:
                    if op not in ("start", "start_piper"):
                        return 200, stopped
                    self._start(op == "start_piper")
                if op == "whole_body":
                    send_line(self.process, json.dumps(payload))
                else:
                    send_line(self.process, "state" if op in ("start", "start_piper") else op)
                line = self.replies.get(timeout=20 if starting or op == "start_piper" else 2)
                if line is None:
                    raise OSError("物理进程意外退出")
                reply = json.loads(line)
                if "fatal" in reply:
                    raise OSError(reply["fatal"])
                if "error" in reply:
                    return 409, reply
                self.instance = reply["instance"]
                self.error = ""
                return 200, reply
            except (OSError, ValueError, KeyError, TypeError, RuntimeError, queue.Empty) as exc:
                self._stop()
                self.error = "物理进程超时" if isinstance(exc, queue.Empty) else "物理进程不可用"
                return 503, dict(stopped, error=f"{self.error}。{SETUP}")
