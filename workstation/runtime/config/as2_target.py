"""Select a paired AS2 without sending its credentials to the browser."""
from dataclasses import dataclass, field
from hashlib import sha256
from ipaddress import IPv4Address
from pathlib import Path
import re

from runtime.config.as2_config import LAN, local_device


def key_id(key):
    return sha256(bytes.fromhex(key)).hexdigest() if key else ""


def directory(name):
    root = Path.home()/".config/as2"
    if name == "default":
        return root
    if not re.fullmatch("[a-z0-9][a-z0-9_-]*", name):
        raise ValueError("Invalid AS2 profile")
    return root/"devices"/name


@dataclass(frozen=True)
class Target:
    name: str
    ip: str
    key: str = field(repr=False)
    relay_port: int = 0
    binding: str = ""

    @property
    def folder(self):
        return directory(self.name)

    @property
    def identity(self):
        if self.binding:
            return self.binding
        return sha256(f"{self.name}/{self.ip}/{key_id(self.key)}".encode()).hexdigest()

    @property
    def alias(self):
        return "192.168.123.18" if self.name == "default" else "as2-" + self.name

    @property
    def port(self):
        # A port is only a lookup hint. Check the complete identity on reuse.
        if self.name == "default" and self.ip == local_device()[0]:
            return 8771
        return 10000 + int(self.identity[:8], 16) % 39000


def configured(name="default", ip=None):
    address, key = local_device() if name == "default" else local_device(directory(name)/"device.env")
    address = IPv4Address(ip or address)
    if not key or not any(address in network for network in LAN):
        raise ValueError("AS2 无线地址或设备密钥未配置")
    return Target(name, str(address), key)


def profile_names():
    yield "default"
    for path in (directory("default")/"devices").glob("*"):
        if path.is_dir() and re.fullmatch("[a-z0-9][a-z0-9_-]*", path.name) and path.name != "default":
            yield path.name


class NeedsPairingCheck(ValueError):
    """An authenticated browser session needs a fresh Orin tunnel response."""


def current(peer):
    if peer is None or not peer.is_connected:
        raise ValueError("请先连接 AS2")
    bound = getattr(peer, "ssh_target", None)
    if not peer.ip:
        if bound and not bound.ip:
            return bound
        if getattr(peer, "serial_number", None):
            raise NeedsPairingCheck("请通过当前连接验证 Orin 配对")
        raise ValueError("当前连接无法确认 SSH 目标")
    if not getattr(peer, "ssh_key_id", "") or not any(IPv4Address(peer.ip) in net for net in LAN):
        raise ValueError("当前连接无法确认 SSH 目标")
    matches = []
    has_config = False
    for name in profile_names():
        try:
            target = configured(name, peer.ip)
        except ValueError:
            continue
        has_config = True
        if key_id(target.key) == peer.ssh_key_id:
            matches.append(target)
    if not has_config:
        # Never reuse a preview-only binding or an independent SDK connection.
        if not (bound and bound.ip == peer.ip and bound.relay_port and bound.binding and not bound.key):
            raise NeedsPairingCheck("请通过当前连接验证 Orin 配对")
        matches.append(bound)
    if not matches:
        raise ValueError("当前机身未匹配本机设备配置，请核对 .env 或设备档案中的 IP 和 AES 密钥")
    if len(matches) > 1:
        raise ValueError("多个设备使用相同的 AES 密钥，未连接 SSH")
    target = matches[0]
    if not (target.folder/"ssh.key").is_file():
        raise ValueError("当前 AS2 未配对 SSH")
    return target
