"""One outbound PCM stream per WebRTC session. All mutations run on its loop."""
from math import ceil
from weakref import WeakKeyDictionary, ref

import av
from aiortc.mediastreams import MediaStreamError
from unitree_webrtc_connect import QueuedAudioTrack
from unitree_webrtc_sdk.rpc.internal import RPC_ERR_CLIENT_SEND

from .audio_api import AUDIO_ERR_FAILED

# A reconnect replaces connection.raw. Never attach the old queue to a new peer.
_tracks = WeakKeyDictionary()
_INPUT_RATE = 16000
_INPUT_FRAME = 320 * 2  # 20 ms of mono s16
_MAX_BUFFER = 30 * _INPUT_RATE * 2


class _PCMTrack(QueuedAudioTrack):
    _OUTPUT_FRAME = QueuedAudioTrack.SAMPLES_PER_FRAME * 4  # stereo s16

    def __init__(self, connection, warmup):
        # Keep warm-up separate so PlayStop can clear speech without losing it.
        super().__init__(warmup=0)
        self._connection = ref(connection)
        self._silent_frames = ceil(warmup * 50)
        self._input = bytearray()
        self._output = bytearray()
        self._converter = None
        self.owner = None

    def push(self, owner, pcm):
        if self.owner is not None and self.owner != owner:
            return AUDIO_ERR_FAILED
        if len(self._input) + len(pcm) > _MAX_BUFFER:
            return AUDIO_ERR_FAILED
        self.owner = owner
        self._input.extend(pcm)
        return 0

    def clear(self):
        super().clear()
        self._input.clear()
        self._output.clear()
        self._converter = None
        self.owner = None

    def stop(self):
        self.clear()
        super().stop()

    def _convert(self, frame):
        for out in self._converter.resample(frame):
            self._output.extend(memoryview(out.planes[0])[:out.samples * 4])

    def _next_pcm(self):
        # Convert at playback speed, with one filter across consecutive chunks.
        while len(self._output) < self._OUTPUT_FRAME and self._input:
            chunk = self._input[:_INPUT_FRAME]
            del self._input[:len(chunk)]
            if self._converter is None:
                self._converter = av.AudioResampler(format="s16", layout="stereo", rate=self.SAMPLE_RATE)
            # libswresample can otherwise discard a very short final input.
            if len(chunk) < 64:
                chunk.extend(bytes(64 - len(chunk)))
            frame = av.AudioFrame(format="s16", layout="mono", samples=len(chunk) // 2)
            frame.sample_rate = _INPUT_RATE
            frame.planes[0].update(chunk)
            self._convert(frame)
        if len(self._output) < self._OUTPUT_FRAME and self._converter is not None:
            self._convert(None)
            self._converter = None
        pcm = self._output[:self._OUTPUT_FRAME]
        del self._output[:self._OUTPUT_FRAME]
        return pcm

    def _check_session(self):
        conn = self._connection()
        if (self.readyState != "live" or not conn or not conn.is_connected
                or conn.raw is None or _tracks.get(conn.raw) is not self):
            self.stop()
            raise MediaStreamError

    async def recv(self):
        self._check_session()
        if self._silent_frames:
            self._silent_frames -= 1
        elif self.owner is not None:
            self.enqueue_pcm(self._next_pcm())
        frame = await super().recv()
        self._check_session()
        if not self._input and not self._output and self._converter is None:
            self.owner = None
        return frame


async def enqueue(connection, session, owner, pcm, warmup):
    if not connection.is_connected or session is None or connection.raw is not session:
        return RPC_ERR_CLIENT_SEND
    if len(pcm) > _MAX_BUFFER:
        return AUDIO_ERR_FAILED
    track = _tracks.get(session)
    if track is None:
        # Adding an extra sender after negotiation would require a new offer.
        audio = next((t for t in session.pc.getTransceivers() if t.kind == "audio" and not t.stopped), None)
        if audio is None or (audio.currentDirection or audio.direction) not in ("sendrecv", "sendonly"):
            return RPC_ERR_CLIENT_SEND
        if audio.sender.track is not None:
            return AUDIO_ERR_FAILED
        track = _PCMTrack(connection, warmup)
        try:
            connection.add_track(track)
        except Exception:
            track.stop()
            return RPC_ERR_CLIENT_SEND
        _tracks[session] = track
    if track.readyState != "live":
        return RPC_ERR_CLIENT_SEND
    return track.push(owner, pcm)


async def stop_stream(connection, session, app_name):
    if not connection.is_connected or session is None or connection.raw is not session:
        return RPC_ERR_CLIENT_SEND
    track = _tracks.get(session)
    if track is None or track.owner is None:
        return None
    if app_name and app_name != track.owner[0]:
        return AUDIO_ERR_FAILED
    track.clear()
    return 0
