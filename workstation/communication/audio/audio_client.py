from math import isfinite
from typing import Optional

from unitree_webrtc_sdk.as2.audio.audio_client import AsyncAudioClient as _Audio
from unitree_webrtc_sdk.core import runtime
from unitree_webrtc_sdk.core.connection import RobotConnection
from unitree_webrtc_sdk.rpc.client import make_blocking
from unitree_webrtc_sdk.rpc.internal import RPC_ERR_CLIENT_API_NOT_REG, RPC_ERR_CLIENT_SEND

from .audio_api import AUDIO_ERR_FAILED, ROBOT_API_ID_AUDIO_START_PLAY, ROBOT_API_ID_AUDIO_STOP_PLAY
from .pcm_track import enqueue, stop_stream


class AsyncAudioClient(_Audio):
    """AS2 voice client with SDK2-style PCM playback over the WebRTC audio track."""

    def __init__(self, connection: Optional[RobotConnection] = None, *, warmup: float = 9.0):
        super().__init__(connection)
        if not isfinite(warmup) or not 0 <= warmup <= 60:
            raise ValueError("warmup must be between 0 and 60 seconds")
        self._warmup = warmup

    def Init(self):
        super().Init()
        # Keep the SDK2 method ID for Init/IsApiRegistered only.
        self._RegistApi(ROBOT_API_ID_AUDIO_START_PLAY, 0)

    async def PlayStream(self, app_name: str, stream_id: str, pcm_data: bytes) -> int:
        """Queue 16 kHz mono signed 16-bit little-endian PCM. Zero means queued.

        No file, voice RPC or remote playback acknowledgement is involved.
        """
        if not self.IsApiRegistered(ROBOT_API_ID_AUDIO_START_PLAY):
            return RPC_ERR_CLIENT_API_NOT_REG
        if (not isinstance(app_name, str) or not isinstance(stream_id, str)
                or not isinstance(pcm_data, (bytes, bytearray, memoryview))):
            return AUDIO_ERR_FAILED
        pcm = bytes(pcm_data)
        if not pcm or len(pcm) % 2:
            return AUDIO_ERR_FAILED
        conn = self.connection
        if not conn.is_connected:
            return RPC_ERR_CLIENT_SEND
        return await runtime.run_on(conn.loop, enqueue(
            conn, conn.raw, (app_name, stream_id), pcm, self._warmup))

    async def PlayStop(self, app_name: str = "") -> int:
        """Discard queued stream audio. Keep native stop for other voice playback."""
        if not self.IsApiRegistered(ROBOT_API_ID_AUDIO_STOP_PLAY):
            return RPC_ERR_CLIENT_API_NOT_REG
        conn = self.connection
        if not conn.is_connected:
            return RPC_ERR_CLIENT_SEND
        # Data-channel-only clients have no local WebRTC audio sender.
        if getattr(conn, "raw", None) is None:
            return await super().PlayStop(app_name)
        code = await runtime.run_on(conn.loop, stop_stream(conn, conn.raw, app_name))
        if code is None:
            return await super().PlayStop(app_name)
        return code


AudioClient = make_blocking(AsyncAudioClient)
