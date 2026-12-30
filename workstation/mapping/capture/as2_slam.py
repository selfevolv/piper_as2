"""Receive the Orin adapter's latest native PCD on an existing AS2 session."""
from communication.webrtc.topics import USLAM_COMMAND, USLAM_REPORT
import base64
import hashlib
import json
import math
import re
import struct
from threading import Condition, Event, Thread
from time import monotonic

from data.library.file_digest import sha256
from mapping.registration.local_map import open_map
from runtime.config.runtime_config import MAPS
from mapping.capture.rgb_stream import Receiver

RECORD = re.compile(r"record-[0-9a-f]{12}")
WINDOW = 6  # In-flight fragments per request, shared with onboard/mapping/fastlio/slam.py.


class CaptureGrid:
    """Forward only a capture seen in progress, never an old Orin 'latest' reply.

    This is owned by the dashboard across reconnects. The data worker can only
    use an already synchronized local recording, never SSH or a robot command.
    """

    def __init__(self, port):
        self.port = port
        self.job = self.result = None
        self.retry_at = 0

    def observe(self, state):
        job = state.get("job")
        if (state.get("phase") in ("starting", "recording", "processing")
                and isinstance(job, str) and RECORD.fullmatch(job) and self.job != job):
            self.job = job
            self.result = None
            self.retry_at = 0

    def submit(self, job, pcd):
        if not job or job != self.job or self.result or monotonic() < self.retry_at:
            return
        from communication.http.local_http import loopback

        payload = json.dumps(dict(job=job, pcd=pcd)).encode()
        try:
            status, _, body = loopback(self.port, "/maps/derive", payload, timeout=1)
            reply = json.loads(body)
            if status == 200:
                result = dict(id=reply["id"], dataset=reply["dataset"])
            elif status == 400:
                result = dict(message=reply["error"])
            else:
                raise OSError
        except (OSError, ValueError, KeyError, TypeError):
            self.retry_at = monotonic() + 10
            return
        if self.job == job:
            self.result = result


def preview_track(encoded):
    if not isinstance(encoded, str) or not 0 < len(encoded) <= 128 * 16:
        return []
    try:
        path = list(struct.iter_unpack("<fff", base64.b64decode(encoded, validate=True)))
    except (ValueError, struct.error):
        return []
    return path if all(math.isfinite(x) for p in path for x in p) else []


def preview_payload(meta, raw):
    """Keep the PCL frame compressed through the local HTTP/WebSocket hops."""
    if not raw or len(raw) != meta.get("size") or hashlib.sha256(raw).hexdigest() != meta.get("sha"):
        return None
    if meta.get("encoding") == "pcl-octree":
        if (len(raw) < 1140 or not raw.startswith(b"<PCL-OCT-COMPRESSED>") or raw[24:27] != b"\x01\x01\x00"
                or int.from_bytes(raw[27:35], "little") != meta.get("points")):
            return None
        return dict(preview="pcl:" + base64.b64encode(raw).decode("ascii"), track=preview_track(meta.get("track")))
    # Older wired tools and controllers send dense little-endian float32 XYZ.
    if "encoding" not in meta and len(raw)%12 == 0 and meta.get("points", len(raw)//12) == len(raw)//12:
        return dict(preview=base64.b64encode(raw).decode("ascii"))
    return None


class MapTransfer:
    def __init__(self, meta):
        self.sha = meta["sha"]
        self.size = meta["size"]
        self.points = meta["points"]
        self.block = meta["block"]
        if (not isinstance(self.sha, str) or not re.fullmatch("[0-9a-f]{64}", self.sha)
                or any(type(v) is not int for v in (self.size, self.points, self.block))
                or self.block <= 0 or self.points <= 0
                or self.size <= 0):
            raise ValueError("无效的机载地图清单")
        self.count = (self.size + self.block - 1) // self.block
        self.parts = {}
        self.received = self.first = 0
        self.changed = Condition()

    def receive(self, message):
        """Called from the WebRTC callback. Ignore stale maps and malformed blocks."""
        try:
            tag, sha, index, encoded = message.split(" ", 3)
            if tag != "AS2PCD" or sha != self.sha:
                return
            i = int(index)
            if not self.first <= i < min(self.count, self.first + WINDOW):
                return
            expected = min(self.block, self.size - i*self.block)
            if len(encoded) != 4*((expected+2)//3):
                return
            data = base64.b64decode(encoded, validate=True)
        except ValueError:
            return
        if len(data) == expected:
            with self.changed:
                if self.first <= i < self.first + WINDOW:
                    self.parts[i] = data
                    self.changed.notify_all()

    def download(self, send, partial, timeout=1.4):
        """Only buffer the current WebRTC window, even for large PCD files."""
        if partial.is_symlink():
            raise ValueError("无效的地图临时文件")
        digest = hashlib.sha256()
        with partial.open("r+b" if partial.exists() else "x+b") as output:
            size = output.seek(0, 2)
            if size > self.size:
                raise ValueError("临时文件超出地图长度")
            self.received = size if size == self.size else size - size % self.block
            self.first = (self.received + self.block - 1) // self.block
            output.truncate(self.received)
            output.seek(0)
            sha256(output, digest)
            for chunk in self.chunks(send, timeout):
                output.write(chunk)
                digest.update(chunk)
                self.received += len(chunk)
        if digest.hexdigest() != self.sha:
            partial.unlink(missing_ok=True)
            raise ValueError("点云 SHA-256 校验失败")

    def chunks(self, send, timeout=1.4):
        """Retry from the first missing fragment. Keep out-of-order arrivals."""
        while self.first < self.count:
            start = self.first
            end = min(self.count, start + WINDOW)
            for _ in range(4):
                send(f"read/{self.sha}/{start}")
                with self.changed:
                    self.changed.wait_for(lambda: all(k in self.parts for k in range(start, end)), timeout)
                    if start in self.parts:
                        chunks = []
                        while self.first in self.parts:
                            chunks.append(self.parts.pop(self.first))
                            self.first += 1
                        break
            else:
                raise TimeoutError(f"点云分块 {start} 未收到")
            yield from chunks


class SlamSession:
    """One subscription per live connection, lazy until the acquisition page opens."""

    def __init__(self, conn, motion_busy, folder=MAPS, *, capture_grid=None, stop_pending=lambda: False,
                 rgb_tunnel=None):
        self.conn, self.motion_busy = conn, motion_busy
        self.capture_grid = capture_grid
        self.folder = folder
        self.issue = ""
        self.last = (0, {})
        self.pending = None
        self.transfer = self.saved = self.failure = self.synced = None
        self.preview_transfer = None
        self.snapshot = (None, None, None)
        self.closed = Event()
        self.wake = Event()
        self.stop_pending = stop_pending
        self.rgb = Receiver(conn, lambda: stop_pending() or bool(self.pending and self.pending[1] > monotonic()),
                            tunnel=rgb_tunnel)
        self.unsubscribe = conn.subscribe(USLAM_REPORT, self.receive)
        self.thread = Thread(target=self.poll, daemon=True, name="as2-map")
        self.thread.start()

    def close(self):
        self.closed.set()
        self.wake.set()
        self.rgb.close()
        self.unsubscribe()
        self.thread.join(timeout=2)

    def receive(self, message):
        text = message.get("data")
        if isinstance(text, dict):
            text = text.get("data")
        if not isinstance(text, str):
            return
        transfer = self.transfer or self.preview_transfer
        if text.startswith("AS2PCD ") and transfer:
            transfer.receive(text)
        elif text.startswith("AS2MAP ") and len(text) < 4096:
            try:
                state = json.loads(text[7:])
            except ValueError:
                return
            if (isinstance(state, dict) and isinstance(state.get("nonce"), str)
                    and re.fullmatch("[0-9a-f]{16}", state["nonce"])
                    and state.get("phase") in ("idle", "starting", "recording", "processing", "recorded", "ready", "failed")):
                previous = self.last[1]
                if self.capture_grid:
                    self.capture_grid.observe(state)
                self.last = monotonic(), state
                self.rgb.observe(state)
                if (pending := self.pending) and state.get("phase") != pending[0]:
                    self.pending = None
                # The callback also delivers the blocks. Never wait for a
                # transfer here. The worker reads only the newest manifest.
                if (state["phase"] == "recording" and state.get("preview")
                        and (previous.get("job") != state.get("job")
                             or previous.get("preview") != state["preview"])):
                    self.wake.set()

    def send(self, command, *, preview=False):
        if self.closed.is_set() or not self.conn or not self.conn.is_connected:
            raise ValueError("真机已断开")
        if command.startswith("read/") and not preview and self.motion_busy():
            raise ValueError("真机控制占用中，暂停同步")
        self.conn.publish(USLAM_COMMAND, "as2map/" + command)

    @staticmethod
    def identity(state):
        track = state.get("trajectory")
        return state.get("job"), state.get("sha"), track.get("sha") if isinstance(track, dict) else None

    def sync(self, state):
        transfer = MapTransfer(state)
        key = "pcd-" + transfer.sha
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / (key + ".pcd")
        if path.exists():
            open_map(self.folder, key).close()
        else:
            partial = path.with_suffix(".part")
            self.transfer = transfer
            transfer.download(self.send, partial)
            partial.replace(path)
        if "trajectory" in state:
            track = MapTransfer(state["trajectory"])
            target = path.with_suffix(".poses.json")
            if target.is_symlink():
                raise ValueError("无效的机载轨迹文件")
            if target.exists():
                if hashlib.sha256(target.read_bytes()).hexdigest() != track.sha:
                    raise ValueError("已保存轨迹与机载清单不符")
            else:
                partial = self.folder / (track.sha + ".poses.part")
                self.transfer = track
                track.download(self.send, partial)
                data = json.loads(partial.read_bytes())
                if (not isinstance(data, dict) or data.get("pcd_sha256") != transfer.sha
                        or data.get("job") != state["job"]):
                    raise ValueError("机载轨迹与点云不匹配")
                partial.replace(target)
        self.saved = key
        self.synced = self.identity(state)

    def preview(self, state):
        job = state.get("job")
        if not isinstance(job,str) or not RECORD.fullmatch(job):
            return
        meta = state["preview"]
        transfer = MapTransfer(meta)
        if self.snapshot[:2] == (job,transfer.sha):
            # Moving through known cells can leave the compressed octree
            # unchanged. Refresh its position without another block request.
            payload = self.snapshot[2]
            if "track" in payload:
                self.snapshot = job, transfer.sha, dict(payload, track=preview_track(meta.get("track")))
            return
        def request(command):
            latest = self.last[1]
            if (self.closed.is_set() or self.pending or self.stop_pending()
                    or latest.get("job") != job or latest.get("phase") != "recording"):
                raise InterruptedError("已暂停预览回传")
            self.send(command, preview=True)

        self.preview_transfer = transfer
        try:
            raw = b"".join(transfer.chunks(request))
            payload = preview_payload(meta, raw)
            if payload and self.last[1].get("job") == job and self.last[1].get("phase") == "recording":
                self.snapshot = job, transfer.sha, payload
        finally:
            self.preview_transfer = None

    def poll(self):
        next_status = 0
        while not self.closed.is_set():
            try:
                # Preview notifications do not increase the robot heartbeat rate.
                if monotonic() >= next_status:
                    next_status = monotonic() + 2
                    self.send("status")
                    self.issue = ""
                self.wake.clear()
                if self.closed.is_set():
                    break
                stamp, state = self.last
                if (monotonic()-stamp < 8 and state.get("phase") == "recording" and state.get("preview")
                        and not self.pending):
                    try:
                        self.preview(state)
                    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
                        pass  # A missed snapshot must never mask Stop or block final sync.
                if (monotonic()-stamp < 8 and state.get("phase") == "ready"
                        and not self.pending and not self.failure and not self.motion_busy()
                        and self.synced != self.identity(state)):
                    try:
                        self.sync(state)
                    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
                        self.failure = str(exc)[:120]
                    finally:
                        self.transfer = None
                if (self.capture_grid and state.get("phase") == "ready"
                        and self.synced == self.identity(state)):
                    self.capture_grid.submit(state.get("job"), self.saved)
            except (ValueError, OSError, RuntimeError) as exc:
                self.issue = str(exc)[:120]
            self.wake.wait(max(0, next_status - monotonic()))

    def recording_synced(self, job):
        grid = self.capture_grid
        if grid and grid.job == job and grid.result and not grid.result.get("id"):
            grid.result = None
            grid.retry_at = 0
            self.wake.set()

    def action(self, action, *, duration=0, build=True, cleanPreview=True):
        now = monotonic()
        stamp, state = self.last
        phase = state.get("phase")
        if pending := self.pending:
            expected, until = pending
            if phase != expected or now >= until:
                self.pending = None
        data = {k:state[k] for k in ("phase","job","limit","duration","build","rawBytes","captureOptions",
                "liveMapping","cleanupOptions","cleanPreview","seconds","frames","imu","size","points",
                "error","algorithm","cleanup","cameraClock","cameraFrames","rgbMapping","rgb","level",
                "manualStop","rgbFrames","rgbTime","rgbPoints","rgbComplete","rgbError","rgbAge") if k in state}
        if data.get("rgb"):
            data.update(self.rgb.report(data.get("job")))
        transfer = self.transfer
        if transfer:
            data.update(phase="syncing", received=transfer.received, size=transfer.size)
        elif not stamp or now-stamp > 8 or self.issue:
            data = dict(phase="offline", error=self.issue or "等待 Orin 建图服务响应")
        elif pending := self.pending:
            data["phase"] = "starting" if pending[0] != "recording" else "closing"
        elif phase == "ready":
            if self.synced == self.identity(state):
                data.update(phase="synced", id=self.saved)
                if self.capture_grid and self.capture_grid.job and self.capture_grid.job == data.get("job"):
                    data["grid"] = self.capture_grid.result or dict(pending=True)
            elif self.failure:
                data.update(phase="retry", error=self.failure)
        if action == "status":
            job, _, payload = self.snapshot
            if job and data.get("job")==job and data["phase"] in ("recording","closing","processing","syncing"):
                data.update(payload)
            return data
        if action == "sync" and data["phase"] == "retry":
            self.failure = None
            return dict(phase="ready")
        if ((action == "start" and data["phase"] in ("idle","failed","recorded","synced"))
                or (action == "stop" and data["phase"] == "recording")):
            command = action + "/" + state["nonce"]
            if action == "start" and build and not state.get("liveMapping"):
                raise ValueError("请先更新 Orin 采集服务以使用实时建图")
            if action == "start" and (duration or not build or not cleanPreview):
                if not state.get("captureOptions"):
                    raise ValueError("请先更新 Orin 采集服务以使用定时录制或仅录制")
                if duration > state["limit"]:
                    raise ValueError("采集时长超过机载服务上限")
                command += f"/{duration}/{int(build)}"
                if build and not cleanPreview:
                    if not state.get("cleanupOptions"):
                        raise ValueError("请先更新 Orin 采集服务以选择预览清理方式")
                    command += "/0"
            self.send(command)
            self.pending = phase, now+6
            return dict(phase="starting" if action == "start" else "closing")
        raise ValueError("当前状态不允许此操作")
