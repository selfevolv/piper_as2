"""Local AS2 spot check. No motion commands, device settings changes or key writes."""
import argparse
import asyncio
from contextlib import suppress
from ipaddress import IPv4Address
import logging
import os
from pathlib import Path
import re
import sys
import time
import tkinter as tk
from tkinter import ttk

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "workstation"))
from runtime.config.as2_config import local_device
from control.sport.as2_motion import attitude_degrees, empty_sensor_frame, service_summary
from control.sport.sport_client import SportClient
from communication.audio.audio_client import AudioClient
from unitree_webrtc_sdk import RobotConnection
from unitree_webrtc_sdk.as2.sport.sport_state import SportStateMonitor
from unitree_webrtc_sdk.core.channel import ChannelSubscriber


def prompt(ip):
    win = tk.Tk()
    win.title("AS2 · 原地测试")
    win.resizable(False, False)
    win.attributes("-topmost", True)
    win.after(1800, lambda: win.attributes("-topmost", False))
    form = ttk.Frame(win, padding=22)
    form.pack()
    ttk.Label(form, text=f"AS2    {ip}", font=("Microsoft YaHei UI", 14, "bold")).pack(anchor="w")
    ttk.Label(form, text="读取运动状态和音量，不发送运动指令，不改变音量。").pack(anchor="w", pady=(8, 14))
    ttk.Label(form, text="AES 密钥（仅本机内存使用）").pack(anchor="w")
    entry = ttk.Entry(form, show="*", width=44, exportselection=False)
    entry.pack(fill="x", pady=6)
    entry.focus_set()
    hint = ttk.Label(form, text="可选轻提示音，共三声。预热 12 秒，请等约 20 秒。")
    hint.pack(anchor="w", pady=(0, 12))
    buttons = ttk.Frame(form)
    buttons.pack(fill="x")
    result = []

    def submit(sound):
        key = entry.get().strip()
        if not re.fullmatch("[0-9a-fA-F]{32}", key):
            hint.config(text="请输入 32 位十六进制密钥。", foreground="#b42318")
            return
        result.append((key, sound))
        entry.delete(0, "end")
        win.destroy()

    ttk.Button(buttons, text="只读测试", command=lambda: submit(False)).pack(side="left")
    ttk.Button(buttons, text="测试并播放轻提示音", command=lambda: submit(True)).pack(side="left", padx=10)
    ttk.Button(buttons, text="取消", command=win.destroy).pack(side="right")
    win.bind("<Return>", lambda _: submit(False))
    win.after(300000, win.destroy)
    win.mainloop()
    return result[0] if result else (None, False)


def tone():
    t = np.arange(8000) / 16000
    def note(hz):
        return (1100 * np.hanning(len(t)) * np.sin(2*np.pi*hz*t)).astype("<i2").tobytes()
    return note(523.25) + bytes(6400) + note(659.25) + bytes(6400) + note(784)


async def audio_stats(conn):
    sender = next(s for s in conn.raw.pc.getSenders() if s.kind == "audio")
    stats = await sender.getStats()
    packets = sum(s.packetsSent for s in stats.values() if s.type == "outbound-rtp")
    reports = [(s.packetsReceived, s.packetsLost) for s in stats.values() if s.type == "remote-inbound-rtp"]
    return packets, sender.track is not None and sender.track.owner is None, reports


def check(conn, sound):
    sport, audio = SportClient(conn), AudioClient(conn, warmup=12)
    for client in (sport, audio):
        client.SetTimeout(3)
        client.Init()
    low = ChannelSubscriber("rt/lowstate", connection=conn)
    low.Init()
    with SportStateMonitor(conn) as mon:
        print("Motion services", service_summary(conn), flush=True)
        code, state = sport.GetState()
        print("GetState", code, "fsm", int(state["fsm_id"]) if isinstance(state, dict) and
              str(state.get("fsm_id")).isdigit() else "unknown", flush=True)
        code, data = audio.GetVolume()
        volume = data.get("volume") if isinstance(data, dict) else None
        print("GetVolume", code, volume if type(volume) is int else "unknown", flush=True)
        if mon.age is None:
            print("Sport service version response code", sport.GetServerApiVersion()[0], flush=True)
        sample = low.Read(timeout=1.5)
        low.Close()
        print("LowState", sample is not None, "IMU degrees", attitude_degrees(sample), flush=True)
        if mon.age is None:
            mon.WaitIdle(timeout=2)
        first = mon.state
        time.sleep(.55)
        latest = mon.state
        print("Sport IMU degrees", attitude_degrees(latest),
              "zero timestamp and sensors", bool(latest and empty_sensor_frame(latest)), flush=True)
        print("SportState", mon.fsm_id, mon.name, "progress", mon.progress,
              "updated", first is not mon.state, "age", round(mon.age, 3) if mon.age is not None else None,
              flush=True)
    if not sound:
        return
    if volume == 0:
        print("Muted, skipped playback", flush=True)
        return
    code = audio.PlayStream("as2-check", "chime", tone())
    print("PlayStream", code, flush=True)
    if code == 0:
        time.sleep(11.5)
        before, _, first_report = asyncio.run_coroutine_threadsafe(audio_stats(conn), conn.loop).result(2)
        time.sleep(5)
        after, drained, last_report = asyncio.run_coroutine_threadsafe(audio_stats(conn), conn.loop).result(2)
        print("Audio RTP packet delta", after - before, "queue drained", drained,
              "RTCP receiver estimates (packets, lost)", first_report, last_report, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ip", type=IPv4Address)
    parser.add_argument("--sound", action="store_true", help="Play a short test chime")
    args = parser.parse_args()
    saved_ip, key = local_device()
    ip = str(args.ip) if args.ip else saved_ip
    if not ip:
        parser.error("请设置 .env 中的 UNITREE_ROBOT_IP 或指定 --ip")
    logging.disable(logging.CRITICAL)
    os.environ["NO_PROXY"] = "*"
    if ip == saved_ip and key:
        sound = args.sound
    else:
        key, sound = prompt(ip)
    if not key:
        print("Cancelled", flush=True)
        return
    conn = RobotConnection(ip=ip, method="LocalSTA", robot="As2", aes_key=key)
    try:
        print("Connecting", flush=True)
        from communication.webrtc.local_peer import connect_local
        connect_local(conn, ip)
        print("Connected", conn.is_connected, flush=True)
        check(conn, sound)
    except Exception as exc:
        print("Error", type(exc).__name__, flush=True)
    finally:
        with suppress(Exception):
            conn.close()
        print("Finished", flush=True)


if __name__ == "__main__":
    main()
