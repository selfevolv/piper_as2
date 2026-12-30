"""Receive lossless native RGB over direct Ethernet or the paired AS2 SSH relay."""
from concurrent.futures import CancelledError
from contextlib import suppress
from ipaddress import IPv4Address
import json
import math
from queue import Empty, SimpleQueue
import re
import struct
import subprocess
from threading import Event, Lock, Thread
import time
import zlib

from runtime.config.runtime_config import RESOURCE_HOME

HEADER = struct.Struct("<4sIQI3fII")
ROOT = RESOURCE_HOME / "fastlivo2"
JOB = re.compile(r"record-[a-f0-9]{12}")
# Windows readers opened by Path.read_bytes deny FILE_SHARE_DELETE. Serialize
# only the tiny index read and rename, never frame I/O, decoding or SSH.
_index_lock = Lock()


def directory(job):
    if not isinstance(job, str) or not JOB.fullmatch(job):
        raise ValueError("无效的真彩任务")
    path = ROOT / job
    if path.is_symlink():
        raise ValueError("无效的真彩目录")
    return path


def metadata(job):
    path = directory(job) / "index.json"
    with _index_lock:
        raw = path.read_bytes()
    doc = json.loads(raw)
    if doc["job"] != job or doc["format"] != "RGB1":
        raise ValueError("真彩任务不匹配")
    return doc


def archives():
    """Native maps remain discoverable even if navigation postprocessing failed."""
    items = []
    for path in ROOT.glob("record-*/index.json"):
        with suppress(OSError, KeyError, TypeError, ValueError):
            doc = metadata(path.parent.name)
            items.append(dict(job=doc["job"], frames=doc["rgbReceived"], points=doc["rgbReceivedPoints"],
                              updated=path.stat().st_mtime, verified=doc["rgbVerified"],
                              incomplete=doc.get("rgbIncomplete", False),
                              rebuiltFrom=doc.get("rebuiltFrom")))
    return sorted(items, key=lambda row: row["updated"], reverse=True)


def fields(header, expected):
    if len(header) != HEADER.size:
        raise ValueError("真彩帧头不完整")
    magic, seq, stamp, n, x, y, z, size, crc = HEADER.unpack(header)
    raw = 15*n
    if (magic != b"RGB1" or seq != expected or not stamp or not 0 < raw <= 0x7e000000
            or not 0 < size <= raw + raw//255 + 16 or not all(map(math.isfinite, (x,y,z)))):
        raise ValueError("真彩帧序或格式不匹配")
    return stamp, n, size, crc


def decode(header, block, expected):
    import lz4.block

    _, count, size, crc = fields(header, expected)
    if len(block) != size:
        raise ValueError("压缩帧不完整")
    try:
        planes = lz4.block.decompress(block, uncompressed_size=count*15)
    except lz4.block.LZ4BlockError as exc:
        raise ValueError("真彩解压失败") from exc
    if len(planes) != count*15:
        raise ValueError("真彩帧长度错误")
    raw = bytearray(len(planes))
    for k in range(15):
        raw[k::15] = planes[k*count:(k+1)*count]
    if zlib.crc32(raw, zlib.crc32(header[:36])) != crc:
        raise ValueError("原生 XYZ/RGB 字节校验失败")
    return raw


def read_frame(job, seq):
    if seq < 1:
        raise ValueError("无效的帧号")
    path = directory(job) / f"{seq}.lz4"
    if path.is_symlink():
        raise ValueError("无效的真彩帧")
    with path.open("rb") as stream:
        header = stream.read(HEADER.size)
        return header + decode(header, stream.read(), seq)


def addresses(hosts):
    """Only the Orin's own LAN interfaces, never the robot's WebRTC endpoint."""
    from dotenv import dotenv_values
    from runtime.config.as2_config import ENV_FILE, LAN

    override = dotenv_values(ENV_FILE, encoding="utf-8-sig", interpolate=False).get("AS2_ORIN_STREAM_IP")
    candidates = [IPv4Address(ip) for ip in ([override] if override else hosts)]
    candidates = [ip for ip in candidates if any(ip in network for network in LAN)]
    if not candidates:
        raise ValueError("未收到 Orin 可直连的局域网地址")
    return candidates


def connect(host, alias, job, seq, target=None):
    from scripts.deployment.ssh import SSH, tunnel_options
    from runtime.workers.worker_io import launch

    # Proxy options precede SSH defaults. --session binds the proxy to this
    # browser peer; it cannot open another robot connection or change targets.
    if target is not None:
        if not target.relay_port or target.alias != alias:
            raise ValueError("真彩转接与当前配对的 Orin 不匹配")
        route = tunnel_options(target)
    else:
        route = ["-o", "ProxyCommand=none", "-o", f"HostKeyAlias={alias}", "-o", f"HostName={host}"]
    command = f"exec /usr/bin/python3 -Bu ~/as2_platform/mapping/current/rgb_send.py {job} {seq}"
    return launch([SSH[0], *route, *SSH[1:-1], "-o", "Compression=no",
                   "-o", "ControlPath=none", "-o", "ClearAllForwardings=yes",
                   "-o", "IPQoS=cs1", "-o", "ServerAliveInterval=3", "-o", "ServerAliveCountMax=2",
                   SSH[-1], command],
                  stderr=subprocess.DEVNULL)


class Receiver:
    def __init__(self, peer, stopping, *, tunnel=None):
        self.peer, self.stopping = peer, stopping
        self.tunnel = tunnel
        self.closed, self.wake = Event(), Event()
        self.process = self.thread = None
        self.inbox = SimpleQueue()
        self.state = {}
        self.status = {}
        self.active = None

    def observe(self, state):
        if not state.get("rgbMapping"):
            return
        job = state.get("job")
        if job and (not isinstance(job, str) or not JOB.fullmatch(job)):
            return
        if state.get("rgbFrames") and job and (self.state.get("job") != job or not self.state.get("rgbFrames")):
            self.inbox.put(state)
            if self.active and self.active != job:
                self.interrupt()
        self.state = state
        if not self.thread:
            self.thread = Thread(target=self.run, daemon=True, name="as2-native-rgb")
            self.thread.start()
        self.wake.set()

    def close(self):
        self.closed.set()
        self.wake.set()
        self.interrupt()

    def interrupt(self):
        process = self.process
        if process is not None:
            with suppress(OSError):
                process.kill()

    def report(self, job):
        status = self.status.get(job, {})
        return {k:v for k,v in status.items() if k.startswith("rgb")}

    def run(self):
        from runtime.config.as2_target import current
        pending = {}
        alias = None
        target = None
        wired = getattr(self.peer, "link_mode", "") == "WIRED"
        while not self.closed.is_set():
            self.wake.wait()
            self.wake.clear()
            state = self.state
            if self.closed.is_set():
                return
            job = state.get("job")
            try:
                if not alias:
                    if wired:
                        alias = current(self.peer).alias if getattr(self.peer, "ssh_key_id", "") else "192.168.123.18"
                    else:
                        if not self.tunnel:
                            raise ValueError("未绑定工作台的 AS2 无线会话")
                        target = self.tunnel(self.peer)
                        alias = target.alias
                    # Recover unfinished transfers only for this paired Orin.
                    for path in ROOT.glob("record-*/index.json"):
                        with suppress(OSError, ValueError, KeyError):
                            doc = metadata(path.parent.name)
                            if doc.get("host") == alias and not (doc.get("rgbVerified") or doc.get("rgbIncomplete")):
                                pending[doc["job"]] = doc
                with suppress(Empty):
                    while True:
                        entry = self.inbox.get_nowait()
                        pending[entry["job"]] = entry
                if not pending:
                    continue
                if job not in pending:
                    job = next(iter(pending))
                self.active = job
                self.receive(job, pending[job], alias, state.get("rgbHosts", []), target)
                pending.pop(job)
                self.wake.set()
            except CancelledError:
                return
            except (ValueError, OSError, KeyError, TypeError, ImportError, subprocess.SubprocessError) as exc:
                message = str(exc)[:150]
                if isinstance(exc, PermissionError) and str(exc.filename).endswith(
                        ("index.tmp", "index.json", "frame.part")):
                    message = "本机真彩存档暂时无法写入，正在重试"
                self.status[job] = dict(self.status.get(job, {}), rgbError=message)
                if job in pending:
                    pending[job] = pending.pop(job)
                self.closed.wait(1)
                self.wake.set()
            finally:
                self.active = None

    def receive(self, job, state, alias, advertised, target):
        path = directory(job)
        path.mkdir(parents=True, exist_ok=True)
        doc = dict(job=job, host=alias, format="RGB1", frame="camera_init", level=state["level"],
                   rgbReceived=0, rgbReceivedPoints=0, rgbStamp="0", rgbVerified=False)
        if (path/"index.json").exists():
            doc = metadata(job)
            if doc["host"] != alias:
                raise ValueError("真彩存档来自另一台 Orin")
        else:
            self.commit(path, doc)
        self.status.setdefault(job, doc)
        if doc["rgbVerified"] or doc.get("rgbIncomplete"):
            self.status[job] = doc
            return
        if not doc["level"] or len(doc["level"]) != 4:
            raise ValueError("缺少机载雷达安装标定")
        hosts = [None] if target else sorted(addresses(advertised), key=lambda ip: str(ip) != "192.168.123.18")
        for host in hosts:
            if self.closed.is_set():
                return
            with connect(host, alias, job, doc["rgbReceived"]+1, target) as process:
                self.process = process
                try:
                    if self.closed.is_set():
                        return
                    stream = process.stdout
                    magic = stream.read(4)
                    if not magic:
                        continue
                    self.copy(path, stream, doc, magic)
                    return
                finally:
                    self.process = None
                    with suppress(OSError):
                        process.kill()
        if target:
            raise ConnectionError("无线真彩转接失败，请检查 SSH 配对、工作台 KCP 库及机载 SSH 服务版本。真彩帧仍在机载保存")
        raise ConnectionError("Orin 有线直连失败，请检查 SSH 配对和机载服务。真彩帧仍在机载保存")

    @staticmethod
    def commit(path, doc):
        temp = path / "index.tmp"
        temp.write_text(json.dumps(doc), encoding="utf8")
        # Windows may deny replacement while an HTTP reader has the old
        # index open. Retry the rename without dropping the SSH stream or
        # exposing a partially written index. Persistent errors go to run().
        deadline = time.monotonic() + 1
        while True:
            try:
                with _index_lock:
                    temp.replace(path / "index.json")
                return
            except PermissionError as exc:
                if getattr(exc, "winerror", None) not in (5, 32) or time.monotonic() >= deadline:
                    raise
                time.sleep(.01)

    def copy(self, path, stream, doc, magic):
        while not self.closed.is_set():
            while self.stopping():
                if self.closed.wait(.05):
                    return
            seq = doc["rgbReceived"]+1
            if magic == b"HALT":
                doc = dict(doc, rgbIncomplete=True, rgbError="机载真彩流中断，已保留连续帧，存档不完整")
            elif magic == b"DONE":
                totals = list(map(int, stream.readline(100).split()))
                if totals != [seq-1, int(doc["rgbStamp"]), doc["rgbReceivedPoints"]]:
                    raise ValueError("原生帧数、时间或点数与存档不一致")
                doc = dict(doc, rgbVerified=True)
            else:
                header = magic + stream.read(HEADER.size-4)
                stamp, count, size, _ = fields(header, seq)
                block = stream.read(size)
                decode(header, block, seq)
                if stamp <= int(doc["rgbStamp"]):
                    raise ValueError("真彩曝光时间未递增")
                temp = path / "frame.part"
                with temp.open("wb") as output:
                    output.write(header)
                    output.write(block)
                temp.replace(path / f"{seq}.lz4")
                doc = dict(doc, rgbReceived=seq, rgbStamp=str(stamp),
                           rgbReceivedPoints=doc["rgbReceivedPoints"]+count)
            self.commit(path, doc)
            self.status[doc["job"]] = doc
            if doc["rgbVerified"] or doc.get("rgbIncomplete"):
                return
            magic = stream.read(4)
            if not magic:
                raise ConnectionError("真彩连接中断，正在从上一完整帧续传")
