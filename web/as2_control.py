"""AS2 SportClient operations and the onboard jog watchdog."""

from collections import OrderedDict
from dataclasses import dataclass
import logging
from threading import Event, Lock, Thread
import time
from typing import Optional, Tuple


WALKING = frozenset((3, 4, 5))
POSE_MODES = frozenset((13, 14, 15))
STANDING = WALKING | POSE_MODES | {2}
JOGS = {
    "forward": (0.12, 0.0, 0.0),
    "back": (-0.12, 0.0, 0.0),
    "left": (0.0, 0.08, 0.0),
    "right": (0.0, -0.08, 0.0),
    "turn-left": (0.0, 0.0, 0.25),
    "turn-right": (0.0, 0.0, -0.25),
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


class ControlError(Exception):
    pass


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


class Control:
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
            self._client.SetTimeout(timeout)
            code = getattr(self._client, method)(*args)
        except Exception as exc:
            logging.exception("AS2 %s failed", method)
            raise ControlError("{} 未收到有效回执".format(method)) from exc
        if code != 0:
            raise ControlError("{} 返回 SDK 错误 {}".format(method, code))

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
                    and state["process_state"] == 0 and state["fsm_id"] in (0, 1, 2)):
                self._stop_required = False
                self._stop_attempts = 0
        return state

    def _payload_locked(self, **extra):
        state = self._state
        allowed = []
        if state or self._stop_required or self._current:
            allowed.append("stop")
        if state and state["process_state"] == 0 and not self._current and not self._stop_required:
            mode = state["fsm_id"]
            allowed.extend(name for name, action in ACTIONS.items() if mode in action.modes)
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
        if not self._sdk.acquire(blocking=False):
            return 409, self._payload(error="正在执行其他动作")
        try:
            with self._motion:
                if self._current or self._stop_required:
                    return 409, self._payload_locked(error="请先停止移动")
            try:
                state = self._read_state()
            except ControlError as exc:
                self._invalidate()
                return 503, self._payload(error=str(exc))
            action = ACTIONS[name]
            if state["process_state"] != 0 or state["fsm_id"] not in action.modes:
                return 409, self._payload(error="当前姿态无法执行此指令")
            try:
                self._call(action.method, *action.args, timeout=5.0)
            except ControlError as exc:
                self._invalidate()
                return 502, self._payload(acknowledged=False, error=str(exc))
            self._invalidate()
            if action.target is None:
                try:
                    self._read_state()
                except ControlError:
                    pass
                return 200, self._payload(acknowledged=True, confirmed=False)
            deadline = time.monotonic() + 4.0
            stable = False
            while time.monotonic() < deadline:
                try:
                    state = self._read_state()
                except ControlError:
                    self._invalidate()
                    stable = False
                else:
                    if self._matches(state, action.target):
                        if stable:
                            return 200, self._payload(acknowledged=True, confirmed=True)
                        stable = True
                    else:
                        stable = False
                time.sleep(0.16)
            return 504, self._payload(acknowledged=True, confirmed=False, error="SDK 已接受，尚未确认最终状态")
        finally:
            self._sdk.release()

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

    def _stop_rpc(self):
        try:
            self._call("StopMove", timeout=0.30)
        except ControlError:
            self._invalidate()
            # A missing stop acknowledgement prevents further commands until a manual StopMove succeeds.
            with self._motion:
                self._stop_required = True
                self._stop_attempts += 1
            raise
        with self._motion:
            self._stop_required = False
            self._stop_attempts = 0

    def _stop(self, token=None):
        now = time.monotonic()
        with self._motion:
            if token is not None:
                self._remember_locked(token, now)
                if not self._current or self._current.token != token:
                    return 200, self._payload_locked(acknowledged=False, confirmed=False)
            else:
                self._stop_generation += 1
            self._retire_current_locked(now)
            self._stop_required = True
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

    def jog(self, direction, phase, token):
        now = time.monotonic()
        if phase == "stop":
            return self._stop(token)
        if phase == "renew":
            with self._motion:
                current = self._current
                if (current and current.token == token and current.direction == direction
                        and current.renewable and current.expires > now):
                    current.expires = now + HOLD_SECONDS
                    return 200, self._payload_locked(acknowledged=True, confirmed=False)
                return 409, self._payload_locked(error="按键续期已失效")
        with self._motion:
            generation = self._stop_generation
        if not self._sdk.acquire(blocking=False):
            return 409, self._payload(error="正在执行其他动作")
        try:
            with self._motion:
                if self._current or self._stop_required or token in self._retired:
                    return 409, self._payload_locked(error="当前无法开启移动")
            try:
                state = self._read_state()
            except ControlError as exc:
                self._invalidate()
                return 503, self._payload(error=str(exc))
            if state["process_state"] != 0 or state["fsm_id"] not in WALKING:
                return 409, self._payload(error="请先进入平衡站立或步态模式")
            with self._motion:
                issued = time.monotonic()
                if (token in self._retired or generation != self._stop_generation or self._stop_required
                        or self._closed.is_set() or issued - now >= HOLD_SECONDS):
                    return 409, self._payload_locked(error="移动按键已松开或超时")
                duration = HOLD_SECONDS if phase == "start" else TAP_SECONDS
                self._current = Jog(direction, token, issued + duration, phase == "start", issued + MOVE_INTERVAL)
                # Keep issuing Move and recording its cancellation in the same order.
                try:
                    self._call("Move", *JOGS[direction], timeout=0.15)
                except ControlError as exc:
                    self._retire_current_locked(time.monotonic())
                    return 502, self._payload_locked(acknowledged=False, error=str(exc))
                return 200, self._payload_locked(acknowledged=True, confirmed=False)
        finally:
            self._sdk.release()

    def _watch(self):
        while not self._closed.wait(0.025):
            if not self._sdk.acquire(blocking=False):
                continue
            try:
                with self._motion:
                    now = time.monotonic()
                    if self._current and self._current.expires <= now:
                        self._retire_current_locked(now)
                    jog = self._current
                    if jog and jog.next_move <= now:
                        jog.next_move = now + MOVE_INTERVAL
                        try:
                            self._call("Move", *JOGS[jog.direction], timeout=0.15)
                        except ControlError as exc:
                            logging.warning("AS2 watchdog: %s", exc)
                            self._retire_current_locked(time.monotonic())
                    stopping = self._stop_required and self._stop_attempts < 3
                if stopping:
                    try:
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
