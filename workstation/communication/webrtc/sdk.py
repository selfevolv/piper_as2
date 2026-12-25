"""Standalone AS2 SDK extensions, importable from the repository or workstation/."""
from unitree_webrtc_sdk.as2.audio.audio_client import AsyncAudioClient, AudioClient

if __package__ == "workstation.communication.webrtc":
    from ...control.sport.sport_client import AsyncSportClient, SportClient
else:
    from control.sport.sport_client import AsyncSportClient, SportClient

__all__ = ["AsyncAudioClient", "AudioClient", "AsyncSportClient", "SportClient"]
