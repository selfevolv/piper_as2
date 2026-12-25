"""SDK2 AS2 voice IDs missing from unitree-webrtc-sdk 1.3.1."""

from unitree_webrtc_sdk.as2.audio.audio_api import *  # noqa: F401,F403

ROBOT_API_ID_AUDIO_ASR = 1002  # No public SDK2 AS2 method or WebRTC service.
ROBOT_API_ID_AUDIO_START_PLAY = 1003
