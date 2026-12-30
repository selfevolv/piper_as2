"""Single-connection CLI transport. The web server uses browser-owned peers."""
import asyncio
from unittest.mock import patch

from aiortc import rtcicetransport, RTCPeerConnection, RTCBundlePolicy, RTCConfiguration
from unitree_webrtc_connect import webrtc_driver
from unitree_webrtc_sdk.core import runtime

from communication.webrtc.lan import local_address, prefer_address, signaling_interface
from runtime.config.as2_config import lan_source, local_device


def connect_local(conn, ip, timeout=18):
    source = local_address(ip, lan_source() if ip == local_device()[0] else '')

    class LocalICE(rtcicetransport.Connection):
        async def get_component_candidates(self, component, addresses, timeout=5):
            return await super().get_component_candidates(component, [source], timeout)

        def check_incoming(self, message, addr, protocol):
            # A multihomed peer can introduce its link-local IP again after SDP.
            if addr[0] == ip:
                super().check_incoming(message, addr, protocol)

    class LocalPeer(RTCPeerConnection):
        def __init__(self, configuration=None):
            config = configuration or RTCConfiguration()
            config.bundlePolicy = RTCBundlePolicy.MAX_BUNDLE
            super().__init__(config)

        async def setRemoteDescription(self, description):
            description.sdp = prefer_address(description.sdp, ip)
            await super().setRemoteDescription(description)

    # SDK 1.3.1 constructs its peer internally and waits for validation before
    # the public connect_timeout starts. Scope the factory to this CLI handshake.
    with (signaling_interface(ip, source),
          patch.object(webrtc_driver, 'RTCPeerConnection', LocalPeer),
          patch.object(rtcicetransport, 'Connection', LocalICE)):
        runtime.call_blocking(runtime.background_loop(),
                              asyncio.wait_for(conn.connect_async(), timeout), timeout=timeout+2)
