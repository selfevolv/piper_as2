"""One base owner per tick. No ROS dependency or hardware operations here."""
import math
from dataclasses import dataclass

ZERO = (0., 0., 0.)


def vector(value):
    result = tuple(map(float, value))
    if len(result) != 3 or not all(map(math.isfinite, result)):
        raise ValueError("expected finite xyz")
    return result


@dataclass(frozen=True)
class Command:
    mode: str
    target: tuple | None = None
    opening: float | None = None
    # None grants the base to IK. An explicit zero also locks the base.
    base: tuple | None = ZERO


class MissionNavigation:
    """Read only the collision-monitored velocity of a local ROS Mission.

    The owning executor must continue advancing the same plant and spinning
    Mission.update(), including while waiting for cancellation.
    """
    def __init__(self, mission):
        self.node = mission

    def start(self, goal):
        node = self.node
        if node.phase not in ("ready", "arrived", "paused") or not node.has_localization():
            raise RuntimeError("导航未就绪")
        node.process(dict(op="plan", goal=list(vector(goal))))
        if node.phase != "planning":
            raise RuntimeError(node.note or "导航请求被拒绝")

    def sample(self):
        node = self.node
        if not node.has_localization():
            raise RuntimeError("定位丢失")
        node.process(dict(op="ping"))
        if node.phase == "preview":
            node.process(dict(op="go"))
        if node.phase == "running":
            age = node.iteration - node.received
            if not 0 <= age < 4:
                return False, ZERO
            return False, vector(node.vel)
        if node.phase not in ("starting", "planning", "braking", "arrived"):
            raise RuntimeError(node.note or "导航中止")
        return node.phase == "arrived" and node.stationary(), ZERO

    def cancel(self):
        self.node.process(dict(op="cancel"))


class Coordinator:
    """Top-down pick and place. Poses are object centres in metres.

    The feedback for object position must be independently measured. Simulation
    callers should label the use of ground truth. All times use one clock.
    """
    def __init__(self, nav=None, *, fixed=False, clearance=.08, tolerance=.006):
        self.nav, self.fixed = nav, fixed
        self.clearance, self.tolerance = clearance, tolerance
        self.phase, self.error = "idle", ""
        self.navigating = False

    def cancel(self):
        if self.navigating:
            self.nav.cancel()
            self.navigating = False
        if self.phase != "estop":
            self.phase = "idle"

    def stop(self):
        self.cancel()
        self.phase = "estop"

    def reset(self):
        self.cancel()
        self.phase, self.error = "idle", ""

    def pause(self, now):
        if self.phase not in ("idle", "done", "failed", "paused", "estop"):
            self.saved = self.phase, now
            self.cancel()
            self.phase = "paused"

    def resume(self, now):
        if self.phase == "paused":
            phase, at = self.saved
            self._enter(phase, now - (at - self.since))
            self.last = now

    def _enter(self, phase, now):
        self.phase, self.since, self.stable, self.lost = phase, now, None, None

    def start(self, pick, place, now, nav_goals=None):
        if self.phase not in ("idle", "done", "failed"):
            raise RuntimeError("任务未结束或急停尚未复位")
        self.pick, self.place = vector(pick), vector(place)
        self.goals = None
        if nav_goals is not None:
            if self.nav is None or len(nav_goals) != 2:
                raise ValueError("需要导航接口和两个导航点")
            self.goals = tuple(map(vector, nav_goals))
        self.high = max(self.pick[2], self.place[2]) + self.clearance
        self.last, self.error = now, ""
        self._enter("nav_pick" if self.goals else "approach", now)

    def _failure(self, reason):
        self.cancel()
        self.phase, self.error = "failed", reason
        return Command("RECOVERY")

    def tick(self, now, tcp, both_contacts, object_xyz, speed, localized=True, valid=True):
        if self.phase == "estop":
            return Command("EMERGENCY_STOP")
        if self.phase == "failed":
            return Command("RECOVERY")
        if self.phase in ("done", "paused", "idle"):
            return Command("IDLE")
        try:
            tcp, obj = vector(tcp), vector(object_xyz)
            if not valid or not math.isfinite(speed) or not math.isfinite(now):
                return self._failure("反馈无效")
            if not localized:
                return self._failure("定位丢失")
            if not 0 <= now - self.last <= .25:
                return self._failure("控制周期中断")
            self.last = now
            phase = self.phase
            if phase in ("lift", "nav_place", "transport", "lower"):
                if both_contacts:
                    self.lost = None
                elif self.lost is None:
                    self.lost = now
                if (math.dist(obj, tcp) > .04 or
                        (self.lost is not None and now - self.lost > .10)):
                    return self._failure("物体脱落")
            if phase.startswith("nav_"):
                if now - self.since > 120:
                    return self._failure("导航超时")
                carrying = phase == "nav_place"
                if not self.navigating:
                    self.nav.start(self.goals[int(carrying)])
                    self.navigating = True
                arrived, base = self.nav.sample()
                if arrived and abs(speed) < .02:
                    self.navigating = False
                    self._enter("transport" if carrying else "approach", now)
                    return Command("IDLE")
                return Command("NAVIGATION", None, 0. if carrying else .07, vector(base))
            return self._move(now, tcp, both_contacts, obj, speed)
        except (ValueError, TypeError, RuntimeError, OverflowError) as exc:
            return self._failure(str(exc))

    def _move(self, now, tcp, contact, obj, speed):
        phase = self.phase
        pre = (*self.pick[:2], self.high)
        post = (*self.place[:2], self.high)
        # The arm is held in the raised configuration during navigation.
        mode, target, gap, following = {
            "approach": ("WHOLE_BODY", pre, .07, "descend"),
            "descend": ("GRASP", self.pick, .07, "closing"),
            "closing": ("GRASP", self.pick, 0., "lift"),
            "lift": ("GRASP", pre, 0., "nav_place" if self.goals else "transport"),
            "transport": ("TRANSPORT", post, 0., "lower"),
            "lower": ("PLACE", self.place, 0., "release"),
            "release": ("PLACE", self.place, .07, "retreat"),
            "retreat": ("PLACE", post, .07, "done"),
        }[phase]
        if now - self.since > (2 if phase in ("closing", "release") else 20):
            return self._failure(f"{phase} 超时")
        reached = math.dist(tcp, target) < self.tolerance and abs(speed) < .025
        if phase == "closing":
            reached &= bool(contact)
        elif phase == "lift":
            reached &= bool(contact) and obj[2] > self.pick[2] + .5*self.clearance
        elif phase in ("release", "retreat"):
            reached &= not contact and math.dist(obj, self.place) < .02
        if not reached:
            self.stable = None
        elif self.stable is None:
            self.stable = now
        elif now - self.stable >= (.25 if phase == "release" else .10):
            self._enter(following, now)
        return Command("ARM_ONLY" if self.fixed else mode, target, gap,
                       ZERO if self.fixed or phase in ("closing", "release") else None)
