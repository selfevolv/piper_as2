"""Unitree business messages for a browser-validated DataChannel."""

import asyncio
import json
from time import monotonic
from types import SimpleNamespace

from unitree_webrtc_connect.msgs.pub_sub import WebRTCDataChannelPubSub
from unitree_webrtc_connect.webrtc_datachannel import WebRTCDataChannel
from unitree_webrtc_sdk import RobotConnection
from unitree_webrtc_sdk.as2.sport.sport_api import SPORT_API_ID_MOVE, SPORT_API_ID_STOPMOVE
from unitree_webrtc_sdk.core import runtime
from scripts.data import storage_wire
from scripts.data.ssh_kcp import WINDOW
from communication.webrtc.topics import USLAM_COMMAND


class BrowserChannel(WebRTCDataChannel):
    """Use Connect's framing and RPC resolver without a second peer or heartbeat."""

    def __init__(self, send):
        self.channel = SimpleNamespace(readyState="open", send=send)
        self.data_channel_opened = True
        self.pub_sub = WebRTCDataChannelPubSub(self.channel)
        # Browser telemetry and SDK file replies both retain the original bytes.
        self.decoder = SimpleNamespace(decode=lambda data, metadata: data)


class BrowserConnection(RobotConnection):
    def __init__(self, ip, mode="STA-L", serial=None):
        # The browser owns ICE. This SDK adapter only encodes messages and
        # must never open a second cloud session or retain account credentials.
        super().__init__(ip=ip, serial_number=serial, method="LocalAP" if mode == "AP" else "LocalSTA", robot="As2")
        self.link_mode = mode
        self.ssh_lock = asyncio.Lock()
        self.ssh_target = None
        from runtime.config.as2_config import manual_cbf_ip
        self.manual_cbf = mode in ("STA-L", "WIRED") and bool(ip) and manual_cbf_ip() == ip
        self.source = self.remote = ""
        self._loop = runtime.background_loop()
        self._dc = BrowserChannel(self._send)
        self._outbox = []
        self._bulk = []
        self.subscriptions = {}
        self.wireless_frame = None
        self._move = None

    @property
    def datachannel(self):
        return self._dc

    async def _connect(self, loop):
        raise RuntimeError("Only the browser can establish a WebRTC session")

    def _send(self, message):
        frame = json.loads(message)
        if (frame["topic"] == USLAM_COMMAND and isinstance(frame.get("data"), str)
                and frame["data"].startswith(storage_wire.SSH_UP)):
            if len(self._bulk) < WINDOW:
                self._bulk.append(frame)
            return
        if frame["topic"] == "rt/api/sport/request":
            api = frame["data"]["header"]["identity"]["api_id"]
            if api == SPORT_API_ID_MOVE:
                self._move = monotonic(), frame
                return
            if api == SPORT_API_ID_STOPMOVE:
                self._move = None
        if len(self._outbox) >= 128:
            self.close()
            raise ConnectionError("Browser send queue full")
        self._outbox.append((monotonic(), frame))

    def exchange(self, frames):
        """Run SDK callbacks and drain once per browser heartbeat on the SDK loop."""
        if not isinstance(frames, list) or not all(isinstance(f, dict) and "type" in f for f in frames):
            raise ValueError("Invalid browser frames")
        return runtime.call_blocking(self.loop, self._exchange(frames), timeout=0.5)

    async def _exchange(self, frames):
        if not self.is_connected:
            raise ConnectionError("Browser disconnected")
        pub = self._dc.pub_sub
        for frame in frames:
            if frame["type"] in ("msg", "res"):
                pub.run_resolve(frame)
            else:
                self._on_raw_message(frame)
        now = monotonic()
        pending, self._outbox = self._outbox, []
        move, self._move = self._move, None
        if any(now - t > (0.1 if f["type"] == "req" else 1.5) for t, f in pending):
            self.close()
            raise ConnectionError("Browser command expired")
        if move and now - move[0] <= 0.1:
            pending.append(move)
        if self.wireless_frame and (frame := self.wireless_frame()):
            pending.append((now, frame))
        # Control and stop are drained first. Stale/unaccepted bulk datagrams
        # are retransmitted by KCP, never put on the control expiry queue.
        bulk, self._bulk = self._bulk, []
        return [frame for _, frame in pending] + bulk if self.is_connected else []

    def close(self):
        if self.is_connected:
            self._dc.data_channel_opened = False
            runtime.call_soon(self.loop, self._finish)

    def _finish(self):
        # Finish behind already scheduled SDK unsubscribes, never replay queued commands.
        self._dc.channel.readyState = "closed"
        self._outbox.clear()
        self._bulk.clear()
        self.wireless_frame = None
        self._move = None
        pub = self._dc.pub_sub
        pub.connection_lost_reason = "Browser disconnected"
        pub.future_resolver.reject_all_pending(ConnectionError(pub.connection_lost_reason))

    async def close_async(self):
        self.close()
