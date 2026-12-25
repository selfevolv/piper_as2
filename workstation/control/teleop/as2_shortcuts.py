"""Explicit allowlist for the AS2 WebRTC keyboard's Shift layer."""

from pathlib import PurePosixPath

from control.teleop.as2_control import WALKING


# The same entries supply the displayed keys and server-side dispatch rules.
# For special stances the last value is the only mode allowed to request exit.
KEYS = {
    "LeftSideGait": ("1", "左倾步态", "stance", 6),
    "RightSideGait": ("2", "右倾步态", "stance", 7),
    "HandStand": ("3", "前腿倒立", "stance", 8),
    "BipedStand": ("4", "后腿站立", "stance", 9),
    "FrontJump": ("5", "向前跳", "jump"),
    "UpJump": ("6", "原地上跳", "jump"),
    "FrontFlip": ("7", "前空翻", "flip"),
    "BackFlip": ("8", "后空翻", "flip"),
    "SetAutoRecovery": ("9", "跌倒自动起身", "switch"),
    "SwitchJoystick": ("0", "遥控器摇杆", "switch"),
    "Greeting": ("Q", "拜年", "gesture"),
    "Heart": ("W", "比心", "gesture"),
    "Content": ("E", "开心", "gesture"),
    "Handshake": ("R", "握手", "gesture"),
    "Stretch": ("T", "伸懒腰", "gesture"),
    "PushUp": ("Y", "俯卧撑", "gesture"),
    "Dance1": ("U", "舞蹈一", "gesture"),
    "Dance2": ("I", "舞蹈二", "gesture"),
    "GetState": ("O", "查询运动状态", "read"),
    "TtsMaker": ("A", "文字朗读", "speech"),
    "PlayStream": ("S", "播放本机音频", "pcm"),
    "PlayWavFile": ("D", "播放机载 WAV", "wav"),
    "PlayStop": ("F", "停止播放", "stop"),
    "GetVolume": ("G", "查询音量", "read"),
    "SetVolume": ("H", "设置音量", "volume"),
    "LedControl": ("J", "头灯颜色", "led"),
    "GetVuiMode": ("K", "查询语音模式", "read"),
    "SetVuiMode": ("L", "设置语音模式", "vui"),
    "GetWakeupName": ("Z", "查询唤醒词", "read"),
    "SetWakeupName": ("X", "设置唤醒词", "wake"),
    "GetAsrEnable": ("C", "查询语音识别", "read"),
    "SetAsrEnable": ("V", "开关语音识别", "toggle"),
    "GetOfflineVoiceEnable": ("B", "查询离线语音指令", "read"),
    "SetOfflineVoiceEnable": ("N", "开关离线语音指令", "toggle"),
}
MOTIONS = {"stance", "jump", "flip", "gesture"}


def is_sport(method):
    return KEYS[method][2] in MOTIONS | {"switch"} or method == "GetState"


def available(method, mode):
    spec = KEYS[method]
    if spec[2] in MOTIONS:
        return mode in WALKING or (spec[2] == "stance" and mode == spec[3])
    if spec[2] == "switch":
        return mode in WALKING or mode in (1, 2)
    return True


def arguments(method, data, mode):
    """Reject unexpected types, out-of-range parameters and stale enter/exit requests."""
    spec = KEYS[method]
    kind = spec[2]
    if not isinstance(data, dict):
        raise ValueError("参数格式错误")

    def number(key, low, high):
        value = data.get(key)
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{key} 应为 {low} 至 {high} 的整数")
        return value

    def text(key, limit):
        value = data.get(key)
        if not isinstance(value, str) or not value.strip() or len(value) > limit or "\0" in value:
            raise ValueError(f"请填写 1 至 {limit} 个字符")
        return value.strip()

    if kind == "pcm":
        return (number("samples", 1, 480000),)
    if kind == "stance":
        enter = mode != spec[3]
        if data.get("enter") is not enter:
            raise ValueError("姿态已变化，请重新选择")
        return (enter,)
    if kind in ("switch", "toggle"):
        enabled = number("enabled", 0, 1)
        return (bool(enabled) if kind == "switch" else enabled,)
    if kind == "speech":
        return text("text", 200), number("speaker", 0, 1)
    if kind == "volume":
        return (number("volume", 0, 100),)
    if kind == "led":
        return tuple(number(c, 0, 255) for c in "rgb")
    if kind == "vui":
        return (number("mode", 1, 3),)
    if kind == "wav":
        path = PurePosixPath(text("path", 240))
        if not path.is_absolute() or ".." in path.parts or path.suffix.lower() != ".wav":
            raise ValueError("请填写机器狗上的 WAV 文件绝对路径")
        return (str(path),)
    if kind == "wake":
        if not (data.get("cn") or data.get("en")):
            raise ValueError("至少填写一个唤醒词")
        return tuple(text(k, 40) if data.get(k) else None for k in ("cn", "en"))
    if data:
        raise ValueError("该操作无需参数")
    return ()
