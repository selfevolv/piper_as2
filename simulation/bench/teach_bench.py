"""Exercise the mission interface in separate cold-start processes (run-unitree.sh --teach-trial)."""
import argparse
from contextlib import redirect_stdout
from functools import partial
import hashlib
import json
import os
from pathlib import Path
import queue
import time

import numpy as np
from geometry_msgs.msg import TwistStamped

from as2_localization.mission import Mission
from as2_localization.runtime import isolated_ros, services
from as2_localization.tracking import configure
from as2_localization.levels import Levels
from bench_courses import Course


def fixture(kind):
    if kind == Levels.key:
        return Levels()
    room = Course("T09")
    room.key = kind
    room.supports = []
    if kind in ("ramp", "stairs"):
        rise, run, width, far = .24, 2.4, 1.49, 6.5
        if kind != "stairs":
            # One convex hull, so the join has no hidden box edge that can
            # strike a foot. The inclined face intersects the floor at x=1.
            room.decks = [[(x, y, z) for y in (-width, width) for x, z in
                           ((0., -rise/run), (1.+run, rise), (far, rise),
                            (far, -.2), (0., -.2))]]
        else:
            for i in range(6):
                h = (i+1)*rise/6
                room.supports.append(((1.2+.4*i, 0., h/2), (.2, 1.49, h/2), 0.))
            room.supports.append(((4.95, 0., rise/2), (1.55, 1.49, rise/2), 0.))
    elif kind == "gate":
        room.boxes += [(2., -1.5, 2.5, -.8), (2., .8, 2.5, 1.8)]
    elif kind != "flat":
        raise ValueError(kind)
    geometry = [room.boxes, room.supports, getattr(room, "decks", [])]
    room.version = hashlib.sha256(json.dumps(geometry).encode()).hexdigest()
    return room


def trial(work, kind, task, start=None):
    room = fixture(kind)
    work.mkdir(parents=True, exist_ok=True)
    inbox = queue.SimpleQueue()
    teach = task == "teach"
    trace, commands = [], []

    def stamp_ns(stamp):
        return stamp.sec*1_000_000_000 + stamp.nanosec

    def observe(msg, info):
        v = msg.twist
        commands.append(dict(stamp=stamp_ns(msg.header.stamp), source=info["source_timestamp"],
                             dispatch=time.monotonic_ns(), twist=[v.linear.x, v.linear.y, v.angular.z]))

    if not teach and task not in ("cold", "alternate"):
        doc = json.loads((work/"route.json").read_text())
        route = [[p[1], p[2], p[3], p[6], doc["stops"].get(str(i))]
                 for i in doc["keys"] for p in [doc["samples"][i]]]

    def send(op, **args):
        inbox.put(dict(op=op, **args))

    class Trial(Mission):
        started = paused = blocked = None
        resumed = False

        fault = None

        def report(self):
            frame = super().report()
            state = frame["phase"]
            t = frame["frame"]
            trace.append(dict(wall=time.monotonic(), stamp=stamp_ns(self.stamp), **{k: frame.get(k) for k in
                         ("frame", "phase", "pose", "truth", "contacts", "note", "cmd", "speed",
                          "localized", "registration", "completed", "loop", "replans", "marks")}))
            if self.lio and hasattr(self.lio, "sensor_pose"):
                trace[-1]["lioZ"] = float(self.lio.sensor_pose[2, 3])
                trace[-1]["retrying"] = self.lio.retrying
                if frame.get("scanPlanner"):
                    trace[-1]["approachingStart"] = frame["scanPlanner"]["approachingStart"]
                trace[-1]["origin"] = self.lio.source
                trace[-1]["sinceLaunch"] = time.monotonic()-launched
            if t > 1200:
                send("exit")
            elif teach:
                if self.grid and self.started is None:
                    self.started = t
                if self.started is not None and not self.saving:
                    elapsed = t-self.started
                    drive_ticks = 980 if kind == "levels" else 130
                    if elapsed < drive_ticks:
                        send("drive", velocity=[.35, 0., 0.], down=False)
                    elif kind in ("ramp", "stairs", "levels") and elapsed < drive_ticks+30:
                        send("drive", velocity=[0., 0., .52], down=False)
                    else:
                        send("pause")
                        send("save_map")
            elif task == "alternate":
                if state == "ready" and self.started is None:
                    self.started = t
                    search = frame["registration"]["search"]
                    if search and "id" in search:
                        send("relocalize", candidate=search["id"])
                    else:
                        send("exit")
                elif state in ("ready", "blocked"):
                    send("exit")
            elif task == "cold":
                if state == "ready":
                    send("exit")
            elif self.started is None:
                if state == "ready":
                    self.started = t
                    if task in ("closed", "static"):
                        send("crate", point=[2.25, 0.])
                    send("repeat", route=route, loops=2 if task == "loops" else 1, back=False)
            else:
                send("ping")
                elapsed = t-self.started
                moving = (self.lio.twist is not None and np.hypot(*self.lio.twist[:2]) >= .25)
                inject = task == "loss" and elapsed == 20 or task in ("silence", "moving_loss", "transient") and moving
                if inject and self.fault is None and state == "running":
                    self.fault = t
                    trace[-1]["disconnect"] = True
                if task == "silence":
                    # Disconnect upstream velocity only after motion has begun.
                    # Leave the planner, localization and stop pipeline intact.
                    if self.fault == t:
                        sub = next(s for s in self.scan_route.subs if s.topic_name.endswith("/velocity"))
                        self.scan_route.subs.remove(sub)
                        self.destroy_subscription(sub)
                    if state == "blocked":
                        if self.blocked is None:
                            self.blocked = t
                        if t-self.blocked >= 15:
                            send("exit")
                        return frame
                if task == "transient" and self.fault == t:
                    locator = self.lio.locator

                    def reject_once(*args, **kwargs):
                        del locator.locate
                        return None
                    locator.locate = reject_once
                if task in ("loss", "moving_loss"):
                    # Fail ICP candidates only. Keep FAST-LIO, sensor streams,
                    # controller and the normal rejection deadline untouched.
                    if self.fault == t:
                        self.lio.locator._align = lambda scan, seed: None
                    if state == "blocked" and not self.resumed:
                        if self.blocked is None:
                            self.blocked = t
                        if t-self.blocked >= 15:
                            send("relocalize")
                        return frame
                    if state == "localizing" and "_align" in vars(self.lio.locator):
                        del self.lio.locator._align
                    if state == "paused" and frame["localized"] and not self.resumed:
                        self.resumed = True
                        send("resume")
                if task == "crossing" and 18 <= elapsed <= 65:
                    send("crate", point=[2.25, (elapsed-40)*.055] if elapsed < 65 else None)
                if task == "interrupt":
                    if elapsed == 24:
                        send("pause")
                    if 37 <= elapsed < 45 and state in ("manual", "paused"):
                        send("drive", velocity=[0., .1, 0.], down=False)
                    if elapsed >= 56 and state == "paused":
                        send("resume")
                if state == "blocked" and task == "closed" and not self.resumed:
                    if self.blocked is None:
                        self.blocked = t
                    if t-self.blocked >= 15:
                        send("crate", point=None)
                        send("resume")
                        self.resumed = True
                elif state in ("arrived", "blocked"):
                    send("exit")
            return frame

    with isolated_ros():
        # Only MuJoCo receives the initial physical placement. FAST-LIO
        # starts a new odometry frame; no previous session or pose hint.
        launched = time.monotonic()
        plant = None
        if start is not None:
            from as2_localization.unitree_arena import UnitreeArena
            plant = UnitreeArena(room, start)
        node = Trial("teach" if teach else "localization", work, room, plant)
        if not teach:
            node.create_subscription(TwistStamped, "cmd_vel_nav", observe, 20)
        with services(node, work, partial(configure, diagnostics=node.nav_params)) as children:
            try:
                with open(os.devnull, "w") as sink, redirect_stdout(sink):
                    node.loop(children, inbox, False, [])
            except RuntimeError as error:
                trace.append(dict(frame=node.iteration, phase="failed", note=str(error),
                                  contacts=node.plant.contacts, wall=time.monotonic(),
                                  truth=node.plant.d.qpos.tolist(), localized=False))
                raise
            finally:
                (work/(task+".json")).write_text(json.dumps(trace, ensure_ascii=False))
                if not teach:
                    stats = dict(commands=commands, planningMs=node.scan_engine.durations if node.scan_engine else [])
                    (work/(task+".control.json")).write_text(json.dumps(stats))
                np.save(work/(task+".npy"), np.asarray(node.plant.truth))
                if trace:
                    print(task, trace[-1], flush=True)


if __name__ == "__main__":
    if os.environ.get("AS2_NAV_BENCH") != "1" or os.environ.get("AS2_SIM_BASE") != "unitree":
        raise RuntimeError("Use run-unitree.sh --teach-trial")
    parser = argparse.ArgumentParser()
    parser.add_argument("work", type=Path)
    parser.add_argument("kind")
    parser.add_argument("task")
    parser.add_argument("--start", nargs=3, type=float, metavar=("X", "Y", "YAW"))
    trial(**vars(parser.parse_args()))
