"""Per-session ICE candidate selection for the local AS2 control page."""

import json
import re
import socket
import subprocess
from contextlib import contextmanager
from threading import Lock
from unittest.mock import patch
from ipaddress import IPv4Address, IPv4Interface
from time import monotonic

import ifaddr
from aiortc.sdp import candidate_from_sdp
from runtime.config.as2_config import LAN
from unitree_webrtc_connect import discover_ip_sn
from unitree_webrtc_connect.multicast_scanner import (
    FAMILY_GROUPS,
    MULTICAST_PORT,
    RECV_PORT,
)


def local_address(target, source):
    if source:
        return str(IPv4Address(source))
    # Query the selected source without sending a packet or changing OS routes.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.connect((target, 9991))
        return sock.getsockname()[0]


def prefer_address(sdp, address):
    """Keep each media section intact if the requested address isn't offered."""
    if not address:
        return sdp
    # Keep browser-specific SDP extensions and the original line endings.
    return "".join(_prefer_media(part, address) for part in re.split(r"(?m)(?=^m=)", sdp))


def _prefer_media(section, address):
    lines = section.splitlines(keepends=True)
    try:
        candidates = {line: candidate_from_sdp(line.removeprefix("a=candidate:"))
                      for line in lines if line.startswith("a=candidate:")}
    except (ValueError, AssertionError):
        return section
    selected = {line: c for line, c in candidates.items() if c.ip == address and c.protocol.lower() == "udp"}
    # Never strand a component, e.g. an unbundled RTCP transport.
    if not selected or {c.component for c in candidates.values()} != {c.component for c in selected.values()}:
        return section
    primary = next((c for c in selected.values() if c.component == 1), None)
    result = "".join(line for line in lines if line not in candidates or line in selected)
    if not primary:
        return result
    # Preserve inactive and trickle-ICE placeholders, and every unknown attribute.
    result = re.sub(r"(?m)^c=IN IP[46] (?!0\.0\.0\.0\s|::\s)\S+", f"c=IN IP4 {address}", result)
    return re.sub(r"(?m)^(m=\S+ )(?![09] )\d+(?= )", rf"\g<1>{primary.port}", result)


SERIAL = re.compile(r"[A-Za-z0-9_-]{6,64}")


class InputError(ValueError):
    pass


def discover_on_interface(sn, source):
    """Send only the targeted AS2 query, restricted to one LAN interface."""
    interface = socket.inet_aton(source)
    groups = FAMILY_GROUPS["As2"]
    query = json.dumps({"name": "unitree_dapengche", "sn": sn}).encode()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("", RECV_PORT))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, interface)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
        for group in groups:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                            socket.inet_aton(group) + interface)
        for _ in range(3):
            for group in groups:
                sock.sendto(query, (group, MULTICAST_PORT))
            until = monotonic() + 1
            while (remaining := until - monotonic()) > 0:
                sock.settimeout(remaining)
                try:
                    packet, peer = sock.recvfrom(2048)
                except socket.timeout:
                    break
                try:
                    reply = json.loads(packet)
                except ValueError:
                    continue
                if isinstance(reply, dict) and str(reply.get("sn")) == sn:
                    return reply.get("ip") or peer[0]
    return None


def wired_interfaces():
    """Use Windows hardware adapter metadata, never an alias or an IP prefix guess."""
    command = ("Get-NetAdapter -Physical -ErrorAction Stop | "
               "Where-Object { $_.InterfaceType -eq 6 -and $_.Status -eq 'Up' } | "
               "Select-Object -ExpandProperty ifIndex")
    try:
        result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                                capture_output=True, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        indexes = {int(line) for line in result.stdout.split()}
        return [IPv4Interface((addr.ip, addr.network_prefix))
                for adapter in ifaddr.get_adapters() if adapter.index in indexes
                for addr in adapter.ips if addr.is_IPv4 and any(IPv4Address(addr.ip) in net for net in LAN)]
    except (OSError, subprocess.CalledProcessError, ValueError):
        raise InputError("无法读取本机有线网卡") from None


def wired_source(target, interfaces=None):
    try:
        ip = IPv4Address(target)
    except ValueError:
        raise InputError("请填写 AS2 机身的有线 IPv4 地址") from None
    if not any(ip in network for network in LAN):
        raise InputError("请填写 AS2 机身的局域网 IPv4 地址")
    try:
        if interfaces is None:
            interfaces = wired_interfaces()
        source = local_address(target, "")
        for interface in interfaces:
            if source == str(interface.ip) and ip != interface.ip and ip in interface.network:
                return source
    except OSError:
        pass
    raise InputError("请检查网线和路由，确保电脑有线网卡与 AS2 在同一网段")


def robot_address(target, source=""):
    if SERIAL.fullmatch(target):
        if source:
            try:
                target = discover_on_interface(target, str(IPv4Address(source)))
            except (ValueError, OSError):
                raise InputError("无法使用该网卡。请核对电脑当前的局域网 IPv4 地址。") from None
        else:
            target = discover_ip_sn(device_type="As2", sn=target).get(target)
        if not target:
            raise InputError("未发现该序列号。请核对序列号，或改填路由器显示的设备 IP。")
    try:
        ip = IPv4Address(target)
        if any(ip in net for net in LAN):
            return str(ip)
    except ValueError:
        pass
    raise InputError("请填写机械狗的局域网 IPv4 地址或设备序列号。")


# The SDK accepts an ICE address but its LAN HTTP requests otherwise follow
# the OS default route, which may be a VPN. Scope changes to SDK signaling.
_signaling_lock = Lock()


@contextmanager
def signaling_interface(ip, source):
    from unitree_webrtc_connect import unitree_auth as auth
    import requests

    with _signaling_lock:
        if not source:
            yield
            return

        class BoundAdapter(requests.adapters.HTTPAdapter):
            def init_poolmanager(self, *args, **kwargs):
                super().init_poolmanager(*args, source_address=(source, 0), **kwargs)

        def probe(host, port, timeout=1.5):
            try:
                with socket.create_connection((host, port), timeout, (source, 0)):
                    return True
            except OSError:
                return False

        with requests.Session() as session:
            session.trust_env = False
            session.mount("http://"+ip+":", BoundAdapter())
            session.exceptions = requests.exceptions
            with (patch.object(auth, "requests", session), patch.object(auth, "_probe_tcp_port", probe)):
                yield
