"""One local physics engine per subprocess. The only input is the parent pipe."""

import json
import queue
import sys
import time
import uuid

from runtime.workers.worker_io import read_lines
from simulation.runtime.physics import Drop


class Session:
    def __init__(self, piper=False):
        if piper:
            from simulation.runtime.mobile import Mobile

            self.sim = Mobile(walking=True)
        else:
            self.sim = Drop()
        self.reset()
        if piper:
            self.running = True
            self.schedule(time.monotonic())

    def reset(self):
        self.sim.reset()
        self.instance = uuid.uuid4().hex
        self.running = False
        self.speed = 1.0

    def schedule(self, now):
        self.start = now
        self.at_frame = self.sim.frame

    def tick(self, now):
        if self.running:
            due = self.at_frame + int((now - self.start) * self.speed / self.sim.dt)
            count = due - self.sim.frame
            if count > 0:
                # Bound work after computer sleep or long scheduling stalls.
                self.sim.step(min(count, 100))
                if count > 100:
                    self.schedule(now)

    def command(self, op):
        if op.startswith("{"):
            if not hasattr(self.sim, "command"):
                return {"error": "请先启动联合仿真"}
            try:
                self.sim.command(json.loads(op))
            except (KeyError, TypeError, ValueError) as exc:
                return {"error": str(exc)}
        elif op == "reset":
            self.reset()
        elif op in ("resume", "slow"):
            self.running = True
            self.speed = 0.2 if op == "slow" else 1.0
            self.schedule(time.monotonic())
        elif op == "pause":
            self.running = False
        elif op == "step":
            if self.running:
                return {"error": "请先暂停再单步"}
            self.sim.step()
        elif op != "state":
            return {"error": "无效操作"}
        return dict(
            self.sim.observe(),
            instance=self.instance,
            speed=self.speed,
            status="running" if self.running else "paused",
        )


def main():
    # Windows BLAS initialization must precede the blocking stdin reader.
    session = Session(piper="--piper" in sys.argv)
    inbox = read_lines(sys.stdin)
    while True:
        try:
            op = inbox.get(timeout=0.006 if session.running else None)
        except queue.Empty:
            session.tick(time.monotonic())
            continue
        if op is None:
            return
        session.tick(time.monotonic())
        print(json.dumps(session.command(op.strip()), allow_nan=False), flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(json.dumps({"fatal": str(exc)}), flush=True)
        raise SystemExit(1)
