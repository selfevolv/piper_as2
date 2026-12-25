"""AS2 SportClient operations and the onboard jog watchdog."""

from collections import OrderedDict
from dataclasses import dataclass, replace
from itertools import product
from math import sqrt
import json
import logging
from pathlib import Path
from threading import Event, Lock, Thread
import time
from typing import Optional, Tuple


WALKING = frozenset((3, 4, 5))
POSE_MODES = frozenset((13, 14, 15))
STANDING = WALKING | POSE_MODES | {2}
# Command magnitudes in m/s, m/s and rad/s. Separate from robot SpeedLevel.
_motion = json.loads(Path(__file__).with_name("motion.json").read_text(encoding="utf-8"))
MOVE_DEFAULTS = tuple(_motion["defaults"])
MOVE_LIMITS = tuple(_motion["limits"])
# Absolute pitch/yaw targets in hundredths of a radian. One step per acknowledged update.
POSE_PROFILES = {
    "fine": {"step": 0.4, "limit": 8, "interval": 25},
    "normal": {"step": 1, "limit": 12, "interval": 25},
    "brisk": {"step": 1.25, "limit": 16, "interval": 25},
}


# Only named directions select signs. Magnitudes belong to a single press.
JOGS = {
    "forward": (1, 0, 0), "back": (-1, 0, 0),
    "left": (0, 1, 0), "right": (0, -1, 0),
    "turn-left": (0, 0, 1), "turn-right": (0, 0, -1),
}
HOLD_SECONDS = 0.45
TAP_SECONDS = 0.22
MOVE_INTERVAL = 0.10


@dataclass(frozen=True)
class Action:
    method: str
    modes: frozenset
    args: tuple = ()
    target: Optional[Tuple[str, int]] = None


ACTIONS = {
    "stand-up": Action("StandUp", frozenset((1,)), target=("fsm_id", 2)),
    "stand-down": Action("StandDown", STANDING, target=("fsm_id", 1)),
    "sit": Action("Sit", WALKING, (True,), ("fsm_id", 23)),
    "exit-sit": Action("Sit", frozenset((23,)), (False,), ("fsm_id", 3)),
    "balance-stand": Action("BalanceStand", STANDING, target=("fsm_id", 3)),
    "recovery-stand": Action("RecoveryStand", frozenset((0, 1)), target=("fsm_id", 3)),
    "damp": Action("Damp", frozenset((1,)), target=("fsm_id", 0)),
    "raise-body": Action("BodyHeight", WALKING | {13}, (0.34,)),
    "lower-body": Action("BodyHeight", WALKING | {13}, (0.30,)),
    "roll-left": Action("Euler", WALKING | {15}, (-0.08, 0.0, 0.0)),
    "roll-right": Action("Euler", WALKING | {15}, (0.08, 0.0, 0.0)),
    "pitch-up": Action("Euler", WALKING | {15}, (0.0, -0.08, 0.0)),
    "pitch-down": Action("Euler", WALKING | {15}, (0.0, 0.08, 0.0)),
    "yaw-left": Action("Euler", WALKING | {15}, (0.0, 0.0, 0.08)),
    "yaw-right": Action("Euler", WALKING | {15}, (0.0, 0.0, -0.08)),
    "body-forward": Action("BodyPosition", WALKING | {14}, (0.03, 0.0, 0.0, 0.0)),
    "body-back": Action("BodyPosition", WALKING | {14}, (-0.03, 0.0, 0.0, 0.0)),
    "body-left": Action("BodyPosition", WALKING | {14}, (0.0, 0.03, 0.0, 0.0)),
    "body-right": Action("BodyPosition", WALKING | {14}, (0.0, -0.03, 0.0, 0.0)),
    "body-reset": Action("BalanceStand", STANDING, target=("fsm_id", 3)),
    "gait-walk": Action("SwitchGait", WALKING, (0,), ("fsm_id", 3)),
    "gait-run": Action("SwitchGait", WALKING, (1,), ("fsm_id", 4)),
    "gait-climb": Action("SwitchGait", WALKING, (2,), ("fsm_id", 5)),
    "speed-low": Action("SpeedLevel", WALKING, (0,), ("speed_level", 0)),
    "speed-high": Action("SpeedLevel", WALKING, (1,), ("speed_level", 1)),
}


def live_jogs():
    # Accept only named axes. Keep diagonal translation within the same speed
    # envelope as a single key, independently of the requested yaw rate.
    jogs = {}
    for x, y, turn in product(("", "forward", "back"), ("", "left", "right"),
                              ("", "turn-left", "turn-right")):
        if not (x or y or turn):
            continue
        scale = sqrt(0.5) if x and y else 1.0
        name = "+".join(filter(None, (x, y, turn)))
        jogs[name] = (JOGS[x][0] * scale if x else 0.0,
                      JOGS[y][1] * scale if y else 0.0,
                      JOGS[turn][2] if turn else 0.0)
    return jogs


def live_actions():
    # Compose fixed presets only. Zero angles keep Euler mode, unlike BalanceStand.
    # The streaming topic has no speed_level field. Report acceptance only.
    actions = {k: replace(a, target=None) if a.method == "SpeedLevel" else a
               for k, a in ACTIONS.items() if a.method not in ("BodyPosition", "Euler")}
    for pitch, yaw in product(("", "pitch-up", "pitch-down"), ("", "yaw-left", "yaw-right")):
        name = "+".join(filter(None, (pitch, yaw))) or "euler-neutral"
        angles = (0.0, ACTIONS[pitch].args[1] if pitch else 0.0, ACTIONS[yaw].args[2] if yaw else 0.0)
        actions[name] = replace(ACTIONS["pitch-up"], args=angles)
    return actions


class ControlError(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


def make_client(interface):
    from unitree_sdk2py.as2.sport.sport_client import SportClient
    from unitree_sdk2py.core.channel import ChannelFactoryInitialize

    ChannelFactoryInitialize(0, interface)
    client = SportClient()
    client.Init()
    return client


@dataclass
class Jog:
    direction: str
    token: str
    expires: float
    renewable: bool
    next_move: float
    speeds: Tuple[float, float, float] = MOVE_DEFAULTS
    revision: int = 0

    def can_renew(self, token, now):
        return self.renewable and self.token == token and self.expires > now

    def steer(self, direction, revision, now):
        self.direction = direction
        self.revision = revision
        self.expires = now + HOLD_SECONDS
        self.next_move = now


class Control:
    actions = ACTIONS
    jogs = JOGS
    move_interval = MOVE_INTERVAL
    stop_ack_timeout = 0.30
    idle_read_confirms_stop = True

    def __init__(self, interface, client_factory=make_client):
        self._interface = interface
        self._client_factory = client_factory
        self._client = None
        self._sdk = Lock()
        self._motion = Lock()
        self._current = None
        self._retired = OrderedDict()
        self._stop_generation = 0
        self._stop_required = False
        self._stop_attempts = 0
        self._state = None
        self._closed = Event()
        self._watchdog = Thread(target=self._watch, name="as2-jog-watchdog", daemon=True)
        self._watchdog.start()

    def _call(self, method, *args, timeout=1.0):
        try:
            if self._client is None:
                self._client = self._client_factory(self._interface)
        except Exception as exc:
            logging.exception("AS2 client initialization failed")
            raise ControlError("SDK 初始化失败") from exc
        self._invoke(self._client, method, *args, timeout=timeout)

    @staticmethod
    def _invoke(client, method, *args, timeout):
        try:
            client.SetTimeout(timeout)
            code = getattr(client, method)(*args)
        except Exception as exc:
            logging.exception("AS2 %s failed", method)
            raise ControlError("{} 未收到有效回执".format(method)) from exc
        if code != 0:
            raise ControlError("{} 返回 SDK 错误 {}".format(method, code), code)

    def _read_state(self):
        state = {}
        self._call("GetState", state)
        try:
            if not isinstance(state["fsm_name"], str) or not state["fsm_name"]:
                raise ValueError("fsm_name")
            for key in ("fsm_id", "process_state"):
                state[key] = int(state[key])
        except (KeyError, TypeError, ValueError) as exc:
            raise ControlError("运动服务未返回有效的姿态数据") from exc
        with self._motion:
            self._state = state
            # In these modes locomotion cannot be active, even if StopMove had no reply.
            if (self._stop_required and self._stop_attempts and not self._current
                    and self.idle_read_confirms_stop
                    and state["process_state"] == 0 and state["fsm_id"] in (0, 1, 2)):
                self._stop_required = False
                self._stop_attempts = 0
        return state

    def _payload_locked(self, *, stop_only=False, **extra):
        state = self._state
        allowed = []
        if state or self._stop_required or self._current:
            allowed.append("stop")
        if not stop_only and state and state["process_state"] == 0 and not self._current and not self._stop_required:
            mode = state["fsm_id"]
            allowed.extend(name for name, action in self.actions.items() if mode in action.modes)
            if mode in WALKING:
                allowed.extend(JOGS)
        return {"state": state, "allowed": allowed, **extra}

    def _payload(self, **extra):
        with self._motion:
            return self._payload_locked(**extra)

    def _invalidate(self):
        with self._motion:
            self._state = None

    def status(self):
        with self._motion:
            if self._current:
                return 200, self._payload_locked()
        if not self._sdk.acquire(blocking=False):
            return 409, self._payload(error="正在执行指令，请稍后刷新")
        try:
            self._read_state()
        except ControlError as exc:
            self._invalidate()
            return 503, self._payload(error=str(exc))
        finally:
            self._sdk.release()
        return 200, self._payload()

    def _matches(self, state, target):
        key, expected = target
        try:
            return state["process_state"] == 0 and int(state[key]) == expected
        except (KeyError, TypeError, ValueError):
            return False

    def command(self, name):
        if name == "stop":
            return self._stop()
        return self._execute_action(self.actions[name])

    def _run_motion(self, modes, ready, *, token=None):
        """Reserve the SDK through state verification, dispatch and acknowledgement."""
        if not self._sdk.acquire(blocking=False):
            return 409, self._payload(error="正在执行其他动作")
        try:
            with self._motion:
                if self._current or self._stop_required or (token is not None and token in self._retired):
                    reason = "请先停止移动" if token is None else "当前无法开启移动"
                    return 409, self._payload_locked(error=reason)
                generation = self._stop_generation
            try:
                state = self._read_state()
            except ControlError as exc:
                self._invalidate()
                return 503, self._payload(error=str(exc))
            if state["process_state"] != 0 or state["fsm_id"] not in modes:
                reason = "当前姿态无法执行此指令" if token is None else "请先进入平衡站立或步态模式"
                return 409, self._payload(error=reason)
            return ready(generation)
        finally:
            self._sdk.release()

    def _execute_action(self, action, *, timeout=5.0):
        return self._run_motion(action.modes, lambda generation: self._dispatch_action(action, timeout, generation))

    def _dispatch_action(self, action, timeout, generation):
        with self._motion:
            if self._stop_required or generation != self._stop_generation:
                return 409, self._payload_locked(error="停止请求已取消本次动作")
        try:
            self._call(action.method, *action.args, timeout=timeout)
        except ControlError as exc:
            self._invalidate()
            return 502, self._payload(acknowledged=False, error=str(exc))
        self._invalidate()
        return self._confirm_action(action.target, generation)

    def _confirm_action(self, target, generation):
        if target is None:
            try:
                self._read_state()
            except ControlError:
                pass
            return 200, self._payload(acknowledged=True, confirmed=False)
        deadline = time.monotonic() + 4.0
        stable = False
        while time.monotonic() < deadline:
            with self._motion:
                if generation != self._stop_generation:
                    return 409, self._payload_locked(acknowledged=True, confirmed=False,
                                                     error="已请求停止移动，姿态结果未确认")
            try:
                state = self._read_state()
            except ControlError:
                self._invalidate()
                stable = False
            else:
                matched = self._matches(state, target)
                if matched and stable:
                    return 200, self._payload(acknowledged=True, confirmed=True)
                stable = matched
            time.sleep(0.16)
        return 504, self._payload(acknowledged=True, confirmed=False, error="SDK 已接受，尚未确认最终状态")

    def _remember_locked(self, token, now):
        self._retired[token] = now
        self._retired.move_to_end(token)
        while self._retired and next(iter(self._retired.values())) < now - 30.0:
            self._retired.popitem(last=False)

    def _retire_current_locked(self, now):
        if self._current:
            self._remember_locked(self._current.token, now)
            self._current = None
            self._stop_required = True

    def _record_stop_locked(self, success):
        self._stop_required = not success
        self._stop_attempts = 0 if success else self._stop_attempts + 1

    def _stop_rpc(self):
        try:
            self._call("StopMove", timeout=self.stop_ack_timeout)
        except ControlError:
            with self._motion:
                self._state = None
                self._record_stop_locked(False)
            raise
        with self._motion:
            self._record_stop_locked(True)

    def _request_stop_locked(self, token):
        now = time.monotonic()
        if token is not None:
            self._remember_locked(token, now)
            if not self._current or self._current.token != token:
                return False
        else:
            self._stop_generation += 1
        self._retire_current_locked(now)
        self._stop_required = True
        return True

    def _stop(self, token=None):
        with self._motion:
            if not self._request_stop_locked(token):
                return 200, self._payload_locked(acknowledged=False, confirmed=False)
        if not self._sdk.acquire(timeout=0.40):
            return 409, self._payload(error="已取消后续移动，正在等待停止回执")
        try:
            with self._motion:
                stop_required = self._stop_required
            if stop_required:
                self._stop_rpc()
        except ControlError as exc:
            return 502, self._payload(acknowledged=False, error=str(exc))
        finally:
            self._sdk.release()
        return 200, self._payload(acknowledged=True, confirmed=False)

    def _jog_speeds(self, profile, speeds):
        # The independent onboard tool only exposes fixed, conservative commands.
        if profile == "fine" and speeds is None:
            return MOVE_DEFAULTS

    def _jog_velocity(self, jog):
        return tuple(axis * speed for axis, speed in zip(self.jogs[jog.direction], jog.speeds))

    def jog(self, direction, phase, token, profile="fine", *, speeds=None):
        now = time.monotonic()
        if phase == "stop":
            return self._stop(token)
        speeds = self._jog_speeds(profile, speeds)
        if speeds is None:
            return 400, self._payload(error="无效的指令速度，请检查前后、横移与转向范围")
        if phase == "renew":
            with self._motion:
                current = self._current
                if current and current.can_renew(token, now) and current.direction == direction:
                    current.expires = now + HOLD_SECONDS
                    return 200, self._payload_locked(acknowledged=True, confirmed=False)
                return 409, self._payload_locked(error="按键续期已失效")
        with self._motion:
            generation = self._stop_generation
        # Capture cancellation before competing for the SDK, not after reading state.
        return self._run_motion(WALKING, lambda _: self._start_jog(
            direction, phase, token, speeds, now, generation), token=token)

    def _start_jog(self, direction, phase, token, speeds, now, generation):
        with self._motion:
            issued = time.monotonic()
            if (token in self._retired or generation != self._stop_generation or self._stop_required
                    or self._closed.is_set() or issued - now >= HOLD_SECONDS):
                return 409, self._payload_locked(error="移动按键已松开或超时")
            duration = HOLD_SECONDS if phase == "start" else TAP_SECONDS
            # Freeze the speed for this token, including renewals and steering.
            self._current = Jog(direction, token, issued + duration, phase == "start",
                                issued + self.move_interval, speeds=speeds)
            # Keep issuing Move and recording its cancellation in the same order.
            try:
                self._call("Move", *self._jog_velocity(self._current), timeout=0.15)
            except ControlError as exc:
                self._retire_current_locked(time.monotonic())
                return 502, self._payload_locked(acknowledged=False, error=str(exc))
            return 200, self._payload_locked(acknowledged=True, confirmed=False)

    def _watch(self):
        delay = 0.025
        while not self._closed.wait(delay):
            delay = 0.025
            if not self._sdk.acquire(blocking=False):
                # WebRTC can retry a stop while another client awaits its reply.
                self._watch_stop()
                continue
            try:
                with self._motion:
                    now = time.monotonic()
                    if self._current and self._current.expires <= now:
                        self._retire_current_locked(now)
                    jog = self._current
                    if jog and jog.next_move <= now:
                        # Keep the cadence anchored to the previous deadline. If
                        # the worker was stalled, skip missed ticks, never burst.
                        jog.next_move += self.move_interval
                        if jog.next_move < now + self.move_interval / 2:
                            jog.next_move = now + self.move_interval
                        try:
                            self._call("Move", *self._jog_velocity(jog), timeout=0.15)
                        except ControlError as exc:
                            logging.warning("AS2 watchdog: %s", exc)
                            self._retire_current_locked(time.monotonic())
                    if self._current:
                        due = min(self._current.next_move, self._current.expires)
                        delay = max(0.001, min(delay, due - time.monotonic()))
            finally:
                self._sdk.release()
            self._watch_stop()

    def _watch_stop(self):
        if not self._sdk.acquire(blocking=False):
            return
        try:
            with self._motion:
                if not self._stop_required or self._stop_attempts >= 3:
                    return
            self._stop_rpc()
        except ControlError as exc:
            logging.warning("AS2 watchdog: %s", exc)
            self._closed.wait(0.25)
        finally:
            self._sdk.release()

    def close(self):
        self._closed.set()
        self._watchdog.join()
        with self._sdk:
            with self._motion:
                self._retire_current_locked(time.monotonic())
                stopping = self._stop_required
            if stopping:
                try:
                    self._stop_rpc()
                except ControlError as exc:
                    logging.warning("AS2 shutdown: %s", exc)
