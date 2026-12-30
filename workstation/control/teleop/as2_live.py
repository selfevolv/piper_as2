"""AS2 WebRTC sport state, per-tab ownership and expiring motion inputs."""

import asyncio
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from contextlib import suppress
from contextvars import ContextVar
from dataclasses import dataclass, replace
from math import isfinite
import secrets
from threading import Lock, Thread, current_thread
from time import monotonic

from unitree_webrtc_sdk.core.channel import ChannelSubscriber
from unitree_webrtc_sdk.as2.sport.sport_state import fsm_name
from unitree_webrtc_sdk.rpc.internal import RPC_ERR_CLIENT_API_TIMEOUT, RPC_ERR_SERVER_API_NOT_IMPL

from control.teleop.as2_control import (live_actions, live_jogs, MOVE_DEFAULTS, MOVE_LIMITS, POSE_PROFILES, POSE_MODES,
                         WALKING, Control, ControlError, Jog)
from control.sport.as2_motion import LowStateFeedback, SitStability, attitude_degrees, empty_sensor_frame, planar_velocity, service_summary
from control.sport.as2_feedback import FeedbackTiming
from control.sport.sport_client import SportClient
from unitree_webrtc_sdk.as2.audio.audio_client import AudioClient
from control.teleop import as2_shortcuts as shortcuts
from app.diagnostics.webrtc_server import Session


MAX_AGE = 0.65  # seconds since the last sport frame
WAITING_FEEDBACK = "等待运动状态更新"
ATTITUDE_LIMIT = max(profile["limit"] for profile in POSE_PROFILES.values())
LOWSTATE_MAX_AGE = 3.0  # ~1 Hz on the AS2 WebRTC bridge
LEASE = 1.5  # Input heartbeat only. Ownership is scoped to this connection.
request_lease = ContextVar("request_lease", default=None)
ESC_EXITS = {
    23: ("退出坐姿", "Sit", (False,)),
    **dict.fromkeys(POSE_MODES, ("恢复站立", "BalanceStand", ())),
    6: ("退出左倾", "LeftSideGait", (False,)),
    7: ("退出右倾", "RightSideGait", (False,)),
    8: ("退出倒立", "HandStand", (False,)),
    9: ("退出后腿站立", "BipedStand", (False,)),
}


# The relay samples the latest axes. The existing watchdog owns expiry and StopMove.
@dataclass
class WirelessHold(Jog):
    axes: tuple = (0., 0., 0., 0.)


WIRELESS_MODES = WALKING | POSE_MODES
WIRELESS_TIMEOUT = .22


class LiveControl(Control):
    """Only fresh, valid motion frames can authorize an action or another Move."""

    stop_ack_timeout = 1.0  # WebRTC reply budget in seconds, not a delay before sending.
    move_interval = 0.05  # 20 Hz target, with margin above the SDK's 10 Hz minimum.
    idle_read_confirms_stop = False  # A cached frame cannot acknowledge an in-flight StopMove.
    jogs = live_jogs()
    # Older clients can still complete a jog without sending a speed vector.
    legacy_profiles = {"fine": MOVE_DEFAULTS, "normal": (.30, .16, .55), "brisk": MOVE_LIMITS}

    actions = live_actions()

    def __init__(self, conn, sport):
        self.conn = conn
        self.sport = sport
        self.guard = Lock()
        self.owner = None
        self.seat_only = False
        self.pose_version = 0
        self.pose_since = 0
        self._sit = SitStability()
        self._saw_sit_entry = False
        self._sit_exit_until = 0
        self.input_epoch = 0
        self.input_reason = ""
        self.jog_permit = None
        self._neutral_ticks = 0
        self._next_wireless = 0.
        self._move_loop = conn.loop if isinstance(conn.loop, asyncio.AbstractEventLoop) else None
        self.manual_cbf = None
        self._cbf_failure = None
        self._pending_move = None
        self._last_move = None
        self._velocity = (0., 0., 0.)
        self._move_gap_ms = self._move_wait_ms = None
        self._move_merged = 0
        self.running_key = None
        self.unavailable_keys = set()
        self.last_led = None
        # A long gesture must not hold the jog watchdog's lock or change
        # StopMove's timeout. Both clients reuse the existing WebRTC channel.
        self.key_sport = SportClient(connection=conn)
        self.stop_client = SportClient(connection=conn)
        self.stop_client.Init()
        self._stop_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="as2-stop")
        self._stop_job = None
        self._retry_at = 0
        self.audio = AudioClient(connection=conn)
        for client in (self.key_sport, self.audio):
            client.Init()
            client.SetTimeout(3)
        self.until = self.received = 0.0
        self.frame = None
        self._body_velocity = None
        self.issue = "等待运动状态订阅"
        self.diagnostic = ""
        self.sport_count = 0
        self.low = LowStateFeedback()
        self.low_retry_at = 0.0
        self._low_lock = Lock()
        self.preview_budget = FeedbackTiming(pause_gap=MAX_AGE)
        self.low_sub = ChannelSubscriber("rt/lowstate", connection=conn)
        self.sub = ChannelSubscriber("rt/sportmodestate", connection=conn)
        self.low_sub.Init(self.receive_low)
        try:
            self.sub.Init(self.receive)
        except Exception:
            self.low_sub.Close()
            raise
        super().__init__("webrtc", lambda _: sport)

    def _sample_link(self, now):
        # Only change the optional subscription. Never touch the sport topic,
        # input lease, stop queue or the transport's retransmission settings.
        if self._closed.is_set() or not self.conn.is_connected:
            return
        budget = self.preview_budget
        pause = now < budget.reduced_until
        if pause == self.low.paused or now < self.low_retry_at:
            return
        with self._low_lock:
            if self._closed.is_set():
                return
            with self.guard:
                if not pause and (self.owner or self.running_key or not self.frame or self.issue
                                  or self._transitioning(self.frame) or now - self.received > MAX_AGE
                                  or (budget.last_recovery is not None
                                      and now - budget.last_recovery < budget.stable_seconds)):
                    return
            # Subscribe/unsubscribe on the SDK loop outside the control locks.
            self.low_retry_at = now + 5
            if pause:
                self.low_sub.Close()
            else:
                self.low_sub.Init(self.receive_low)
            with self.guard:
                self.low.set_paused(pause)

    @staticmethod
    def _transitioning(state):
        return state and state["process_state"] and state.get("sit_phase") != "held"

    def motion_busy(self):
        # A hint for the encoder only. Never acquire motion locks on the video path.
        return bool(self._current or self._stop_required or self.running_key
                    or self._transitioning(self.frame))

    def receive_low(self, msg):
        # The slow sensor topic is diagnostic only. It never refreshes control.
        angles = self.low.joint_angles(msg)
        with self.guard:
            self.low.receive(monotonic(), msg, angles)

    def _low_snapshot(self):
        return self.low.snapshot(monotonic(), self.conn.is_connected, LOWSTATE_MAX_AGE)

    def receive(self, msg):
        # This callback runs on the SDK event loop. Never block on an RPC here.
        placeholder = fault = False
        try:
            fault = isinstance(msg, dict) and int(msg.get("error_code", 0)) != 0
            mode, progress = msg["mode"], float(msg["progress"])
            if fault or type(mode) is not int or mode < 0 or not isfinite(progress) or progress < 0:
                raise ValueError
            state = dict(fsm_id=mode, fsm_name=fsm_name(mode), process_state=int(progress != 0),
                         progress=progress)
            state["rpy_deg"] = attitude_degrees(msg)
            placeholder = empty_sensor_frame(msg)
        except (ValueError, KeyError, TypeError, OverflowError):
            state = None
        with self.guard:
            now = monotonic()
            self.sport_count += 1
            self.preview_budget.sport_frame(now)
            # A burst can arrive between polls. Invalidate input from before
            # the gap even when no status request observed the stale frame.
            self._check_gap(now)
            if not state or not self.frame or (mode, progress) != (self.frame["fsm_id"], self.frame["progress"]):
                self.pose_version += 1
                self.pose_since = now
                self._sit.reset()
                # A new connection or a recovered stream may already be seated.
                self._saw_sit_entry = bool(self.frame and self.frame["fsm_id"] in WALKING)
            if state and mode == 23 and not placeholder and self.conn.is_connected:
                if progress == 0:
                    state["sit_phase"] = "idle"
                elif now < self._sit_exit_until:
                    state["sit_phase"] = "exiting"
                elif progress != 1:
                    state["sit_phase"] = "entering"
                else:
                    quiet = self._sit.observe(msg, state["rpy_deg"], now)
                    if now - self.pose_since < 2:
                        state["sit_phase"] = "entering" if self._saw_sit_entry else "unverified"
                    else:
                        state["sit_phase"] = "held" if quiet else "unverified"
                if self.frame and self.frame.get("sit_phase") != state["sit_phase"]:
                    self.pose_version += 1
            else:
                self._sit.reset()
                if state and mode != 23:
                    self._sit_exit_until = 0
            if (fault or not self.conn.is_connected
                    or (self.seat_only and state and not placeholder and mode != 23)):
                self.owner = None
            elif (state is None or placeholder) and self.owner and self.until and not self.issue:
                self._pause_input("invalid")
            self.frame, self.received = state, now
            self._body_velocity = planar_velocity(msg) if state and not placeholder else None
            self.issue = "" if state else ("设备报告错误，控制已锁定" if fault else "运动帧无效，等待有效反馈")
            if state and placeholder:
                self.issue = "运动帧的时间戳、IMU 四元数和加速度全为零，等待有效反馈。"

        self._sample_link(now)

    def diagnose(self, client):
        # GetState may time out on this firmware. Never use its delayed answer to arm.
        try:
            client.SetTimeout(2)
            code, data = client.GetState()
            if code == 0 and isinstance(data, dict):
                self.diagnostic = "GetState 已返回，仍需连续状态帧"
            else:
                self.diagnostic = f"GetState 返回码 {code}" if code else "GetState 内容无效"
                if code == RPC_ERR_CLIENT_API_TIMEOUT and not self._closed.is_set():
                    self.diagnostic += " · " + service_summary(self.conn)
        except Exception as exc:
            self.diagnostic = "GetState 查询异常 " + type(exc).__name__

    def _check_gap(self, now):
        # Never recycle the owner's secret on a missed heartbeat. A zero
        # deadline blocks input until the same page polls for a new epoch.
        if self.owner and self.until and now >= self.until:
            self._pause_input("heartbeat")
        if self.frame and now - self.received > MAX_AGE:
            if self.owner and self.until:
                self.input_epoch += 1
                self.input_reason = "feedback"
            self.frame = None
            self.issue = WAITING_FEEDBACK

    def _pause_input(self, reason):
        self.until = 0.0
        self.input_epoch += 1
        self.input_reason = reason

    def pause(self, permit):
        with self._motion, self.guard:
            # A late blur must never cancel a newer press or a different tab.
            if not self._matches_input(permit):
                return
            self._pause_input("focus")
            self._stop_generation += 1
            self._retire_current_locked(monotonic())

    def _fresh(self):
        now = monotonic()
        if not self.conn.is_connected or self._closed.is_set():
            dc = getattr(self.conn, "datachannel", None)
            reason = getattr(getattr(dc, "pub_sub", None), "connection_lost_reason", None)
            if isinstance(reason, str) and reason.startswith("no heartbeat response"):
                self.issue = "WebRTC 心跳超时，真机已断开，请重新连接"
            elif reason in ("ICE connection failed", "peer connection failed"):
                self.issue = "WebRTC 网络连接失败，请检查链路后重新连接"
            else:
                self.issue = "WebRTC 通道已断开"
            self.frame = None
            self.owner = None
        self._check_gap(now)
        return self.frame

    def _can_check_sit(self, state):
        # A persistent SIT flag is only a reason to query GetState, never
        # evidence on its own that the robot is ready to rise.
        return bool(state and not self.issue and state["fsm_id"] == 23 and state.get("progress") == 1
                    and state.get("sit_phase") != "exiting"
                    and self.received - self.pose_since >= 2)

    def _matches(self, state, target):
        # Confirm only the target of Sit(True). Keep the raw busy flag on
        # all other paths, including the ordinary action and jog gates.
        if target == ("fsm_id", 23) and state.get("fsm_id") == 23 and state.get("sit_phase") == "held":
            return True
        return super()._matches(state, target)

    def _enable_error(self, state, seat_only):
        if self.issue:
            return self.issue
        if seat_only and not self._can_check_sit(state):
            return "坐姿已变化，请刷新状态"
        if (not state or (state["process_state"] and not seat_only)
                or self._stop_required or self._current or self.running_key):
            return "请等待设备状态恢复且动作结束"
        if self.owner:
            return "已有页面正在控制真机"

    def enable(self, seat_only=False):
        if not self._sdk.acquire(blocking=False):
            return 409, {"error": "请等待上一个动作结束"}
        try:
            with self._motion, self.guard:
                reason = self._enable_error(self._fresh(), seat_only)
                if reason:
                    return 409, {"error": reason}
                self.seat_only = seat_only
                self.owner = secrets.token_urlsafe(24)
                self.input_epoch = 0
                self.input_reason = ""
                self.until = monotonic() + LEASE
                return 200, {"lease": self.owner}
        finally:
            self._sdk.release()

    def disable(self, lease):
        with self.guard:
            if not lease or self.owner != lease:
                return
            self.owner = None
        # A pending jog also rechecks authorization before dispatch.
        with self._motion:
            self._stop_generation += 1
            self._retire_current_locked(monotonic())

    def permitted(self, lease):
        with self.guard:
            self._fresh()
            return bool(lease and self.owner == lease)

    def _matches_input(self, permit):
        return bool(self.owner and self.until and permit == (self.owner, str(self.input_epoch)))

    def _valid_input(self, permit, *, seat_exit=False):
        return not self.issue and self._matches_input(permit) and (not self.seat_only or seat_exit)

    def _escape_locked(self, state, mine):
        mode = state["fsm_id"] if state else None
        stop = {"kind": "stop", "label": "停止移动"}
        lock = {"kind": "lock", "label": "锁定控制" if mine else "控制已锁定"}
        if self._current or self._stop_required or not state or self.issue or mode not in range(27):
            return stop
        key = shortcuts.KEYS.get(self.running_key)
        if key and key[2] in ("jump", "flip", "gesture"):
            return lock
        if (mine and mode in ESC_EXITS and not self.running_key
                and (not state["process_state"] or self._can_check_sit(state))):
            label, method, args = ESC_EXITS[mode]
            return dict(kind="exit", label=label, mode=mode, version=self.pose_version,
                        sdk=method + ("(False)" if args else "()"))
        return stop if mode in WALKING or mode in (6, 7, 8, 9) else lock

    def _sit_check_error(self, held):
        try:
            started = monotonic()
            self.sport.SetTimeout(0.45)
            code, data = self.sport.GetState()
        except TimeoutError:
            return "坐姿查询超时（450 ms）"
        except Exception:
            return "坐姿查询失败"
        if code == RPC_ERR_CLIENT_API_TIMEOUT or monotonic() - started > .45:
            return "坐姿查询超时（450 ms）"
        if code != 0:
            return f"坐姿查询返回 SDK 错误 {code}"
        if not isinstance(data, dict) or data.get("fsm_id") is None or data.get("process_state") is None:
            return "坐姿查询缺少姿态或动作状态"
        if str(data["fsm_id"]) != "23" or data.get("fsm_name", "SIT") != "SIT":
            return "设备查询结果已不是坐姿"
        # This controller keeps process_state=1 for the entire seated hold.
        # Only allow the explicit Sit(False) request, never assume global idle.
        if held and str(data["process_state"]) == "1" and data.get("fsm_name") == "SIT":
            return ""
        if str(data["process_state"]) != "0":
            return "设备仍上报坐姿动作忙碌"
        return ""

    def escape_pose(self, permit, mode, version):
        # The client can only request the exact exit it displayed. Never
        # reinterpret an old Esc press as a new posture or an enter action.
        if not self._sdk.acquire(blocking=False):
            return 409, {"error": "另一个动作尚未结束，未切换姿态"}
        try:
            with self._motion, self.guard:
                state = self._fresh()
                if not self._valid_input(permit, seat_exit=mode == 23):
                    return 403, {"error": "控制已锁定或按键已失效"}
                if (self._escape_locked(state, True)["kind"] != "exit"
                        or state["fsm_id"] != mode or self.pose_version != version):
                    return 409, {"error": "姿态已变化或当前无法退出，请核对状态"}
                generation = self._stop_generation
                verify_sit = bool(state["process_state"])
            if verify_sit:
                reason = self._sit_check_error(state.get("sit_phase") == "held")
                if reason:
                    return 409, {"error": reason + "，未发送起身指令"}
            with self._motion, self.guard:
                state = self._fresh()
                if (not state or state["fsm_id"] != mode or self.pose_version != version
                        or generation != self._stop_generation or not self._valid_input(permit, seat_exit=mode == 23)
                        or self._escape_locked(state, True)["kind"] != "exit"):
                    return 409, {"error": "控制或姿态已变化，未执行退出"}
                label, method, args = ESC_EXITS[mode]
                if verify_sit:
                    if state.get("sit_phase") == "held" and monotonic() - self.received > self._sit.max_gap:
                        return 409, {"error": "坐姿反馈延迟，未发送起身指令"}
                    self._sit.reset()
                    self.pose_since = monotonic()
                    self._sit_exit_until = self.pose_since + 2
                    self.frame = dict(state, sit_phase="exiting")
                if self.seat_only:
                    self.owner = None
                else:
                    self._pause_input("escape")
                    self.pose_version += 1
                self._stop_generation += 1
            try:
                self._invoke(self.sport, method, *args, timeout=5.0)
            except ControlError as exc:
                return 502, {"error": str(exc), "acknowledged": False}
            return 200, {"acknowledged": True, "confirmed": False, "label": label}
        finally:
            self._sdk.release()

    def _input_ready(self):
        with self.guard:
            return self._fresh() and self._valid_input(request_lease.get())

    def _jog_speeds(self, profile, speeds):
        if speeds is None:
            return self.legacy_profiles.get(profile) if isinstance(profile, str) else None
        if profile != "fine" or not isinstance(speeds, (tuple, list)):
            return None
        values = tuple(speeds)
        if len(values) == 3 and all(type(v) in (int, float) and 0 < v <= cap
                                    for v, cap in zip(values, MOVE_LIMITS)):
            return values

    def jog(self, direction, phase, token, profile="fine", *, speeds=None):
        # A token-specific stop must still work while feedback is paused.
        if phase == "renew":
            with self._motion:
                if self._cbf_failure and self._cbf_failure[0] == token:
                    return 409, {"error": self._cbf_failure[1]}
        if phase in ("start", "tap") and self.manual_cbf is not None:
            if (not self.manual_cbf.solver.done() or self.manual_cbf.solver.exception()
                    or self.manual_cbf.points() is None):
                return 409, {"error": self.manual_cbf.status()}
        if phase != "stop" and not self._input_ready():
            return 403, {"error": "移动输入已失效"}
        return super().jog(direction, phase, token, profile, speeds=speeds)

    def _can_walk_locked(self, state):
        return (state and not self.issue and not self.running_key and not self._stop_required
                and not state["process_state"] and state["fsm_id"] in WALKING)

    def _wireless_ready(self, permit):
        state = self._fresh()
        return (state and self._valid_input(permit) and not self.running_key and not self._stop_required
                and not state["process_state"] and state["fsm_id"] in WIRELESS_MODES)

    def wireless(self, permit, token, revision, axes):
        if not any(axes):
            return self._stop(token)
        if self.manual_cbf is not None:
            return 409, {"error": "CBF-QP 模式下请使用速度方向键，原生四轴不提供速度单位"}
        received = monotonic()

        def accept(generation):
            with self._motion, self.guard:
                now = monotonic()
                if not self._wireless_ready(permit):
                    return 403, {"error": "当前状态不允许四轴遥控"}
                current = self._current
                if token in self._retired or now >= received + WIRELESS_TIMEOUT:
                    return 409, {"error": "摇杆输入已过期"}
                if revision == 0:
                    if current or generation != self._stop_generation:
                        return 409, {"error": "已有动作或已停止"}
                    self.jog_permit = permit
                    self._neutral_ticks = 0
                    self._next_wireless = now
                    self._current = WirelessHold("wireless", token, received + WIRELESS_TIMEOUT,
                                                 True, float("inf"), axes=axes)
                elif (isinstance(current, WirelessHold) and current.can_renew(token, now)
                      and permit == self.jog_permit and revision > current.revision):
                    current.axes = axes
                    current.revision = revision
                    current.expires = received + WIRELESS_TIMEOUT
                else:
                    return 409, {"error": "摇杆输入已结束或乱序"}
                return 200, {"acknowledged": True, "confirmed": False}

        return self._run_motion(WIRELESS_MODES, accept, token=token) if revision == 0 else accept(None)

    def _retire_current_locked(self, now):
        if isinstance(self._current, WirelessHold):
            self._neutral_ticks = 4
            self._next_wireless = now
        super()._retire_current_locked(now)

    def wireless_frame(self):
        # Called on the SDK loop. Never wait behind an SDK request for its own reply.
        if not self._motion.acquire(blocking=False):
            return None
        try:
            now = monotonic()
            if now < self._next_wireless or self._closed.is_set():
                return None
            current = self._current
            if isinstance(current, WirelessHold):
                if not self.guard.acquire(blocking=False):
                    return None
                try:
                    if now >= current.expires or not self._wireless_ready(self.jog_permit):
                        self._retire_current_locked(now)
                finally:
                    self.guard.release()
            if self._neutral_ticks:
                self._neutral_ticks -= 1
                axes = (0., 0., 0., 0.)
            elif isinstance(current, WirelessHold):
                axes = current.axes
            else:
                return None
            self._next_wireless = now + self.move_interval
            return {"type": "msg", "topic": "rt/wirelesscontroller",
                    "data": dict(zip(("lx", "ly", "rx", "ry"), axes))}
        finally:
            self._motion.release()

    def steer(self, permit, token, revision, direction):
        # Only retarget a live hold. Never start, un-retire or queue a jog.
        with self._motion, self.guard:
            state = self._fresh()
            if not self._valid_input(permit) or permit != self.jog_permit:
                return 403, {"error": "换向输入已失效"}
            current = self._current
            now = monotonic()
            if (not self._can_walk_locked(state) or not current or not current.can_renew(token, now)
                    or isinstance(current, WirelessHold) or revision <= current.revision or direction not in self.jogs):
                return 409, {"error": "当前移动已结束或换向请求已过期"}
            current.steer(direction, revision, now)
            if self._move_loop is not None:
                try:
                    self._schedule_move_locked(now)
                except ControlError as exc:
                    self._retire_current_locked(now)
                    return 502, {"error": str(exc)}
                current.next_move = now + self.move_interval
            return 200, {"acknowledged": True, "confirmed": False}

    def _schedule_move_locked(self, now):
        # At most one callback in the SDK loop. The current jog owns the
        # direction, so steering never leaves old velocity packets queued.
        pending = self._pending_move
        self._pending_move = (self._current, now)
        if pending is not None:
            self._move_merged += 1
            return
        try:
            self._move_loop.call_soon_threadsafe(self._dispatch_move)
        except RuntimeError as exc:
            self._pending_move = None
            raise ControlError("WebRTC 发送线程不可用") from exc

    def _ramp_velocity(self, jog, now):
        target = self._jog_velocity(jog)
        if not jog.renewable:
            return target
        # One full axis range in 200 ms. Repeated steering events share the same
        # time budget, and delayed callbacks never jump multiple steps.
        previous = (0., 0., 0.)
        elapsed = self.move_interval
        if self._last_move and self._last_move[0] is jog:
            previous = self._velocity
            elapsed = min(elapsed, max(0., now - self._last_move[1]))
        # Interpolate along the segment to preserve the diagonal speed envelope.
        delta = tuple(goal - start for goal, start in zip(target, previous))
        distance = max(abs(d) / cap for d, cap in zip(delta, jog.speeds))
        if distance <= elapsed / .2:
            return target
        fraction = elapsed / (.2 * distance)
        return tuple(start + d * fraction for start, d in zip(previous, delta))

    def _dispatch_move(self, solved=None):
        # Running on the SDK loop makes its no-reply Move publish inline.
        # Never block that loop behind HTTP or a stop request.
        if self._closed.is_set():
            return
        if not self._motion.acquire(blocking=False):
            self._move_loop.call_later(.001, self._dispatch_move, solved)
            return
        try:
            if solved is None:
                jog, queued = self._pending_move
                self._pending_move = None
            else:
                jog, queued, revision, future = solved
                if revision != jog.revision:
                    return
            if jog is None or self._current is not jog or self._stop_required:
                return
            with self.guard:
                state = self._fresh()
                now = monotonic()
                if not self._can_walk_locked(state) or not self._valid_input(self.jog_permit) or now >= jog.expires:
                    self._retire_current_locked(now)
                    return
                if solved is None:
                    args = self._ramp_velocity(jog, now)
                    if self.manual_cbf is not None:
                        revision = jog.revision
                        work = self.manual_cbf.executor.submit(self.manual_cbf.apply, args)

                        def finished(future):
                            if not self._closed.is_set():
                                self._move_loop.call_soon_threadsafe(
                                    self._dispatch_move, (jog, queued, revision, future))
                        work.add_done_callback(finished)
                        return
                else:
                    # Recheck ownership, expiry and revision after solving. A stop
                    # retires this jog even when the solver is still running.
                    reason = None
                    if self.manual_cbf.points() is None:
                        reason = "CBFKit 扫描已失效"
                    elif future.cancelled() or future.exception():
                        reason = "CBFKit 求解未完成"
                    elif now - queued > self.move_interval:
                        reason = "CBFKit 求解或调度超时"
                    if reason:
                        self._retire_current_locked(now)
                        self.issue = f"{reason}，已取消本次按键"
                        self._cbf_failure = jog.token, self.issue
                        return
                    args = future.result()
                try:
                    self._invoke(self.sport, "Move", *args, timeout=.15)
                except ControlError:
                    self._retire_current_locked(now)
                    self.issue = "移动指令发送失败，已取消本次按键"
                    return
                self._move_wait_ms = round((now - queued) * 1000)
                self._move_gap_ms = (round((now - self._last_move[1]) * 1000)
                                     if self._last_move and self._last_move[0] is jog else None)
                self._velocity = args
                self._last_move = (jog, now)
                # Do not immediately repeat a delayed send on the next timer tick.
                jog.next_move = max(jog.next_move, now + self.move_interval / 2)
        finally:
            self._motion.release()

    def _queue_stop_locked(self):
        # Move dispatch and token retirement both hold _motion. Once retired,
        # no new Move may start until the single outstanding RPC succeeds.
        if self._stop_job is None:
            self._stop_job = self._stop_worker.submit(self._stop_rpc)
        return self._stop_job

    def _record_stop_locked(self, success):
        super()._record_stop_locked(success)
        self._stop_job = None
        self._retry_at = 0 if success else monotonic() + 0.25

    def _watch_stop(self):
        with self._motion:
            if (not self._closed.is_set() and self._stop_required
                    and self._stop_attempts < 3 and monotonic() >= self._retry_at):
                self._queue_stop_locked()

    def _stop(self, token=None):
        with self._motion:
            if self._closed.is_set():
                return 409, self._payload_locked(error="真机连接已关闭")
            if not self._request_stop_locked(token):
                return 200, self._payload_locked(acknowledged=False, confirmed=False,
                                                 stop_pending=self._stop_required)
            if token is None:
                with self.guard:
                    if self.owner and self.until:
                        self._pause_input("stop")
            job = self._queue_stop_locked()
        # Keep fast acknowledgements synchronous, but never tie HTTP to the
        # full WebRTC timeout. A 202 means queued, not accepted by the robot.
        try:
            job.result(timeout=0.05)
        except FutureTimeout:
            return 202, self._payload(acknowledged=False, confirmed=False, stop_pending=True)
        except ControlError as exc:
            return 502, self._payload(acknowledged=False, error=str(exc))
        return 200, self._payload(acknowledged=True, confirmed=False)

    def body_velocity(self):
        with self.guard:
            age = monotonic() - self.received
            if (self._closed.is_set() or not self.conn.is_connected or self.issue or not self.frame
                    or self._body_velocity is None or age > MAX_AGE):
                return None
            return dict(v=self._body_velocity, age=age)

    def observation(self):
        """Read current telemetry without renewing a lease or advancing control state."""
        with self.guard:
            if self._closed.is_set() or not self.conn.is_connected:
                return {"connected": False}
            age = monotonic() - self.received
            sport = self.frame if not self.issue and age <= MAX_AGE else None
            low = self._low_snapshot()
            return dict(connected=True, ip=self.conn.ip or self.conn.serial_number,
                        mode=sport["fsm_id"] if sport else None,
                        age_ms=round(age * 1000) if sport else None,
                        rpy_deg=(sport or {}).get("rpy_deg") or low.get("rpy_deg"),
                        joints_rad=low.get("joints_rad"))

    def snapshot(self, lease="", *, background=False):
        with self._motion, self.guard:
            state = self._fresh()
            mine = bool(lease and self.owner == lease)
            if mine and not background:
                self.until = monotonic() + LEASE
            ready = bool(state and not self.issue and not background)
            self._state = state
            stop_only = self.issue or self.running_key or (mine and (self.seat_only or background))
            check_sit = self._can_check_sit(state)
            keys = [method for method in shortcuts.KEYS if self._key_ready(method, state)] if mine and ready else []
            problem = self.issue
            if mine and not state and self.issue == WAITING_FEEDBACK:
                problem = f"连接仍在，运动反馈已中断 {round((monotonic() - self.received) * 1000)} ms，动作暂停"
            if self._stop_required:
                problem = ("停止移动尚未确认，请检查设备并重试停止" if self._stop_attempts
                           else "正在停止移动")
            elif not state and self.diagnostic and not self.received:
                problem += " · " + self.diagnostic
            elif self.owner and not mine:
                problem = "另一个页面已启用控制"
            timing = self.preview_budget.stats()
            timing.update(move_gap_ms=self._move_gap_ms, move_wait_ms=self._move_wait_ms,
                          move_merged=self._move_merged)
            if isinstance(self.conn.source, str) and self.conn.source and self.conn.remote:
                timing["ice_route"] = f"{self.conn.source} → {self.conn.remote}"
                if self.conn.ip:
                    timing["ice_target_match"] = timing["ice_route"].endswith(" → " + self.conn.ip)
            # The browser projects these checks. Every command rechecks the live state and permit.
            return self._payload_locked(
                stop_only=bool(stop_only), connected=bool(self.conn.is_connected), ip=self.conn.ip,
                link_mode=getattr(self.conn, "link_mode", "STA-L"), serial=getattr(self.conn, "serial_number", None),
                can_enable=ready and not self._enable_error(state, check_sit),
                can_steer=bool(mine and ready and not self.seat_only and self._can_walk_locked(state)),
                escape=self._escape_locked(state, mine), check_sit=check_sit,
                shortcuts=keys, shortcut_busy=self.running_key, shortcut_unsupported=sorted(self.unavailable_keys),
                seat_only=mine and self.seat_only,
                stop_pending=self._stop_required, stop_failed=bool(self._stop_attempts),
                sport_frames=self.sport_count, lowstate=self._low_snapshot(),
                timing=timing, manualCBF=self.manual_cbf.status() if self.manual_cbf else None,
                armed=mine and ready, paused=mine and not ready,
                input_epoch=self.input_epoch if mine else 0,
                input_reason=self.input_reason if mine else "",
                warning=problem,
                age_ms=round((monotonic()-self.received)*1000) if self.sport_count else None)

    def _key_ready(self, method, state):
        if not state or self.issue or self.seat_only or method in self.unavailable_keys:
            return False
        if method == "PlayStop":
            return self.running_key != "PlayStop"
        return (not self.running_key and not self._current and not self._stop_required
                and not state["process_state"] and shortcuts.available(method, state["fsm_id"]))

    def shortcut(self, method, data, permit):
        if method not in shortcuts.KEYS:
            return 404, {"error": "未知快捷键"}
        # Reserve the command before releasing the SDK lock. The regular
        # dispatch path rechecks running_key before every non-stop call.
        if not self._sdk.acquire(blocking=False):
            return 409, {"error": "正在执行其他动作"}
        try:
            with self._motion, self.guard:
                state = self._fresh()
                if not self._valid_input(permit):
                    return 403, {"error": "快捷键已失效"}
                if not self._key_ready(method, state):
                    return 409, {"error": "当前状态不可用，请确认机器狗已停稳"}
                try:
                    args = shortcuts.arguments(method, data, state["fsm_id"])
                except ValueError as exc:
                    return 400, {"error": str(exc)}
                if method == "PlayStream":
                    # Authorize only. The audio samples never leave the browser via HTTP.
                    return 200, {"authorized": True}
                if method == "LedControl":
                    now = monotonic()
                    if self.last_led is not None and now - self.last_led < .2:
                        return 429, {"error": "请间隔至少 200 毫秒再调节头灯"}
                    self.last_led = now
                if method != "PlayStop":
                    self.running_key = method
        finally:
            self._sdk.release()
        try:
            client = self.key_sport if shortcuts.is_sport(method) else self.audio
            result = getattr(client, method)(*args)
            code, value = result if isinstance(result, tuple) else (result, None)
            if code == RPC_ERR_SERVER_API_NOT_IMPL:
                with self.guard:
                    self.unavailable_keys.add(method)
                return 422, {"error": f"设备未实现 {method}（3203），本次连接已禁用该接口"}
            if code != 0:
                return 502, {"error": f"{method} 返回 {code}，未确认执行结果"}
            if method == "GetState" and isinstance(value, dict):
                value = {k: value[k] for k in ("fsm_id", "fsm_name", "speed_level",
                         "auto_recovery_switch", "process_state") if k in value}
            return 200, {"acknowledged": True, "value": value}
        except Exception:
            return 502, {"error": f"{method} 未收到有效回执，请核实设备状态"}
        finally:
            if method != "PlayStop":
                with self.guard:
                    self.running_key = None

    def command(self, name):
        if name != "stop" and not self._input_ready():
            return 403, {"error": "动作输入已失效"}
        return super().command(name)

    def attitude(self, pitch, yaw):
        if any(type(v) not in (int, float) or not -ATTITUDE_LIMIT <= v <= ATTITUDE_LIMIT for v in (pitch, yaw)):
            return 400, {"error": "无效的姿态调节幅度"}
        if not self._input_ready():
            return 403, {"error": "姿态输入已失效"}
        angles = (0.0, pitch / 100, yaw / 100)
        action = replace(self.actions["euler-neutral"], args=angles)
        return self._execute_action(action, timeout=MAX_AGE)

    def _call(self, method, *args, timeout=1.0):
        if method == "StopMove":
            return self._invoke(self.stop_client, method, timeout=timeout)
        with self.guard:
            state = self._fresh()
            if not state:
                raise ControlError(self.issue)
            if method == "GetState":
                args[0].update(state)
                return
            watchdog = current_thread() is self._watchdog
            permit = self.jog_permit if watchdog else request_lease.get()
            if self.running_key or state["process_state"] or not self._valid_input(permit):
                raise ControlError("控制已锁定或动作尚未结束")
            mode = state["fsm_id"]
            if method == "Move":
                valid = mode in WALKING
                if valid and not watchdog:
                    self.jog_permit = permit
            elif method == "Euler":
                valid = (mode in self.actions["euler-neutral"].modes and len(args) == 3
                         and args[0] == 0 and all(abs(v) <= ATTITUDE_LIMIT / 100 for v in args[1:]))
            else:
                valid = any(a.method == method and a.args == args and mode in a.modes
                            for a in self.actions.values())
            if not valid:
                raise ControlError("当前 WebRTC 状态不允许此动作")
            if method == "Move":
                if self._move_loop is not None:
                    self._schedule_move_locked(monotonic())
                    return
                if self.manual_cbf is not None:
                    raise ControlError("CBF-QP 需要实时 WebRTC 通道")
        super()._call(method, *args, timeout=timeout)

    def close(self):
        with self.guard:
            self.owner = None
        with self._motion:
            self._closed.set()
        if self.manual_cbf is not None:
            self.manual_cbf.close()
        self._stop_worker.shutdown(wait=True)
        super().close()
        with suppress(Exception):
            self.sub.Close()
        with self._low_lock, suppress(Exception):
            self.low_sub.Close()


class LiveSession(Session):
    control = slam = capture_grid = navigation = rgb_tunnel = None

    def navigation_action(self, command, *, tab=None, follow=False):
        from navigation.mission.navigation_live import MOTION_COMMANDS, NavigationSession
        with self.lock:
            if not self.control or not self.conn or not self.conn.is_connected:
                if command["op"] == "status":
                    return dict(connected=False, available=False, phase="offline", note="请先连接 AS2", bodyVelocity=None)
                raise ValueError("请先连接 AS2")
            if not self.navigation:
                self.navigation = NavigationSession(self.conn)
            if command["op"] in MOTION_COMMANDS:
                if self.tabs and tab not in self.tabs:
                    raise ValueError("请先在当前页面连接 AS2")
                if self.control.motion_busy() or self.control.owner:
                    raise ValueError("请先结束人工遥控，再开始巡检")
                state = self.navigation.snapshot()
                if state.get("pending") or state.get("cancelling") or state.get("phase") in (
                        "running", "starting", "returning", "canceling"):
                    raise ValueError("已有导航任务或指令等待确认，请勿重复启动")
            reply = self.navigation.action(command, follow=follow)
            return dict(reply, bodyVelocity=self.control.body_velocity())

    def map_action(self, action, *, duration=0, build=True, cleanPreview=True, owner=None, deadline=None):
        from mapping.capture.as2_slam import SlamSession
        with self.lock:
            if owner is not None and (owner is not self.conn or monotonic() > deadline):
                raise ValueError("建图请求已过期")
            if not self.control or not self.conn or not self.conn.is_connected:
                return dict(phase="offline", error="请先在工作台顶部连接 AS2")
            if not self.slam:
                control = self.control
                self.slam = SlamSession(self.conn, control.motion_busy, capture_grid=self.capture_grid,
                                        rgb_tunnel=self.rgb_tunnel,
                                        stop_pending=lambda: control._stop_required)
            return self.slam.action(action, duration=duration, build=build, cleanPreview=cleanPreview)

    def attach(self, conn):
        super().attach(conn)
        self.control = LiveControl(conn, self.sport)
        if getattr(conn, "manual_cbf", False) is True:
            from control.safety.manual_cbf import ManualCBF
            self.control.manual_cbf = ManualCBF(conn)
        conn.wireless_frame = self.control.wireless_frame
        diagnostic = SportClient(connection=conn)
        diagnostic.Init()
        Thread(target=self.control.diagnose, args=(diagnostic,), daemon=True).start()

    def status(self):
        control = self.control
        return control.snapshot() if control else {"connected": False}

    def close(self):
        if self.navigation:
            with suppress(Exception):
                self.navigation.close()
            self.navigation = None
        if self.slam:
            with suppress(Exception):
                self.slam.close()
            self.slam = None
        control, self.control = self.control, None
        if control:
            control.close()
        super().close()
