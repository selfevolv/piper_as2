"""Quest-style pose deltas for an offline, single virtual end effector (no IK/CAN)."""
from math import atan2, asin
import numpy as np


def number(x, low, high):
    if type(x) not in (int, float) or not low <= x <= high:
        raise ValueError("参数超出范围")
    return x


# OpenXR right/up/back to the local preview's forward/left/up convention.
AXES = np.array([[0., 0., -1.], [-1., 0., 0.], [0., 1., 0.]])


def values(raw, n, limit):
    if not isinstance(raw, list) or len(raw) != n:
        raise ValueError("输入维度不匹配")
    return np.array([number(x, -limit, limit) for x in raw], dtype=float)


def pose(hand):
    if hand["tracked"] is not True or hand["valid"] is not True:
        return None
    xyz = AXES @ values(hand["pos"], 3, 100.)
    q = values(hand["quat"], 4, 1.)
    if abs(q @ q - 1) > .005:
        raise ValueError("四元数无效")
    q /= np.linalg.norm(q)
    return xyz, np.r_[AXES @ q[:3], q[3]]


def product(a, b):
    return np.r_[a[3]*b[:3]+b[3]*a[:3]+np.cross(a[:3], b[:3]), a[3]*b[3]-a[:3]@b[:3]]


def delta(q, initial):
    result = product(q, initial * [-1, -1, -1, 1])
    return -result if result[3] < 0 else result


def stick(v):
    return np.sign(v) * np.maximum(0., np.abs(v)-.12)/.88


class VirtualPiper:
    def __init__(self, device_id="piper_1"):
        self.id = device_id
        self.xyz = np.zeros(3)
        self.q = np.array([0., 0., 0., 1.])
        self.opening = 1.

    def state(self):
        return dict(id=self.id, source="virtual_relative_target", xyz_m=self.xyz.tolist(),
                    quat_xyzw=self.q.tolist(), gripper_fraction=self.opening)


class Quest:
    def __init__(self):
        self.arms = {"piper_1": VirtualPiper()}
        self.arm_id = "piper_1"
        self.base_hand = "left"
        self.body = np.zeros(3)
        self.reset()

    def reset(self):
        self.ready = set()
        self.anchors = {}
        self.space = None
        self.mono = None
        self.frame = -1
        self.offset = None
        self.tracked = [False, False]

    def state(self):
        return dict(arms=[a.state() for a in self.arms.values()], tracked=self.tracked.copy(),
                    body_delta=self.body.tolist(), base_hand=self.base_hand,
                    engaged=sorted(self.anchors), ready=sorted(self.ready))

    def read(self, packet, now):
        try:
            return self._read(packet, number(now, 0, 1e20))
        except (ValueError, KeyError, TypeError) as error:
            # Keep sequence and time checks across interruptions, but require neutral input again.
            self.ready.clear()
            self.anchors.clear()
            self.tracked = [False, False]
            if isinstance(error, ValueError):
                raise
            raise ValueError("手柄数据不完整") from error

    def _read(self, packet, now):
        frame = packet["frame"]
        if type(frame) is not int or frame <= self.frame:
            raise ValueError("手柄帧号无效")
        stamp = number(packet["mono"], 0, 1e20)
        if self.mono is not None and stamp <= self.mono:
            raise ValueError("手柄采样时间倒退")
        space = packet["space"]
        offset = now-stamp
        if self.offset is not None and abs(offset-self.offset) > .25:
            raise ValueError("手柄时钟异常或已过期")
        if (packet["state"] != "FOCUSED" or space not in ("stage", "local", "anchor")
                or packet.get("calib", 0) != 0 or not isinstance(packet.get("anchor", {}), dict)
                or (space == "anchor" and packet["anchor"].get("tracked") is not True)
                or self.space not in (None, space) or pose(packet["head"]) is None):
            raise ValueError("头显失焦、追踪丢失或参考空间改变")
        self.frame = frame
        self.offset = offset if self.offset is None else min(self.offset, offset)
        self.mono, self.space = stamp, space
        sides = ["left", "right"]
        parsed = {}
        for side in sides:
            hand = packet[side]
            sample = pose(hand)
            if sample is None:
                self.ready.discard(side)
                self.anchors.pop(side, None)
                continue
            for button in ("stick_click", "primary", "secondary"):
                if type(hand[button]) is not bool:
                    raise ValueError("按键必须为布尔值")
            xy = stick(values(hand["stick"], 2, 1.))
            squeeze = number(hand["squeeze"], 0., 1.)
            trigger = number(hand["trigger"], 0., 1.)
            if squeeze < .25 and trigger < .1 and not np.any(xy):
                self.ready.add(side)
            if side in self.ready:
                parsed[side] = (*sample, xy, squeeze, trigger)
        self.tracked = [packet[k]["valid"] is True and packet[k]["tracked"] is True for k in sides]
        if not any(self.tracked):
            raise ValueError("双手失去追踪")
        base = self.base_hand
        other = "right" if base == "left" else "left"
        velocity = [0., 0., 0.]
        if base in parsed:
            xyz, q, xy, grip, trigger = parsed[base]
            if grip < .5:
                self.anchors.pop(base, None)
            elif base not in self.anchors:
                if not np.any(xy) and (other not in parsed or not np.any(parsed[other][2])):
                    self.anchors[base] = (xyz, q, self.body.copy())
            else:
                turn, speed = parsed[other][2] if other in parsed else (0., 0.)
                gain = .5+.3*speed
                velocity = [float(xy[1]*gain), float(-xy[0]*gain), float(-turn)]
            if trigger < .5:
                self.anchors.pop("body", None)
            elif "body" not in self.anchors:
                self.anchors["body"] = (xyz, q, self.body.copy())
            else:
                origin, initial, offset = self.anchors["body"]
                x, y, z, w = delta(q, initial)
                roll = atan2(2*(w*x+y*z), 1-2*(x*x+y*y))
                pitch = asin(np.clip(2*(w*y-z*x), -1, 1))
                self.body = np.clip(offset+[xyz[2]-origin[2], roll, pitch], [-.1,-.35,-.35], [.1,.35,.35])
        else:
            self.anchors.pop("body", None)
        if other in parsed:
            xyz, q, _, grip, trigger = parsed[other]
            arm = self.arms[self.arm_id]
            if grip < .5:
                self.anchors.pop(other, None)
            elif other not in self.anchors:
                self.anchors[other] = (xyz, q, trigger, arm.xyz.copy(), arm.q.copy(), arm.opening)
            else:
                origin, initial, t0, offset, rotation, opening = self.anchors[other]
                target = offset + xyz - origin
                if np.linalg.norm(target) > .5:
                    raise ValueError("超过虚拟末端测试范围")
                arm.xyz = target
                arm.q = product(delta(q, initial), rotation)
                arm.opening = float(np.clip(opening+t0-trigger, 0., 1.))
        return velocity
