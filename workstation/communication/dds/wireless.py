"""Translate AS2 discovery addresses only. Sensor payloads go straight to CycloneDDS."""
import socket
import struct
from ipaddress import IPv4Address

from communication.dds.transport import INTERNAL


def unicast_fields(packet):
    """Offsets of UDPv4 locators in Cyclone SPDP DATA (little-endian PL_CDR)."""
    pos = 20
    while pos + 4 <= len(packet):
        kind, flags, size = struct.unpack_from("<BBH", packet, pos)
        start = pos + 4
        end = start + size if size else len(packet)
        if not flags & 1 or end > len(packet):
            return
        pos = end
        if kind != 0x15 or flags & 6 != 4 or start + 24 > end:
            continue
        if packet[start+8:start+12] != bytes.fromhex("000100c2"):
            continue
        at = start + 4 + struct.unpack_from("<H", packet, start+2)[0]
        if at < start + 20 or packet[at:at+2] != bytes.fromhex("0003"):
            continue
        at += 4
        while at + 4 <= end:
            pid, length = struct.unpack_from("<HH", packet, at)
            at += 4
            if pid == 1 or at + length > end:
                break
            if pid in (0x31, 0x32) and length == 24:
                family, port = struct.unpack_from("<II", packet, at)
                if family == 1 and 0 < port < 65536:
                    yield pid, at, port, socket.inet_ntoa(packet[at+20:at+24])
            at += length


class WirelessDiscovery:
    def __init__(self, ip, robot, peers):
        if not IPv4Address(robot).is_private or robot in (ip, INTERNAL):
            raise ValueError("Expected a distinct AS2 wireless address")
        self.ip, self.robot = ip, robot
        self.ports = {int(peer.split(":")[1]) for peer in peers}
        self.receiver = None
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind((ip, 0))
        self.sock.setblocking(False)
        self.port = self.sock.getsockname()[1]
        self.peer = f"{ip}:{self.port}"

    def step(self):
        for _ in range(32):
            try:
                packet, (host, _) = self.sock.recvfrom(65535)
            except (BlockingIOError, ConnectionResetError):
                return
            if not packet.startswith(b"RTPS"):
                continue
            data = bytearray(packet)
            if host == self.ip:
                # Only redirect discovery traffic. Leave the user-data port untouched.
                for pid, at, port, addr in unicast_fields(packet):
                    if pid == 0x32 and addr == self.ip and port != self.port:
                        if self.receiver and self.receiver != (self.ip, port):
                            break
                        self.receiver = (self.ip, port)
                        struct.pack_into("<I", data, at+4, self.port)
                        for dest in self.ports:
                            self.sock.sendto(data, (self.robot, dest))
                        break
            elif self.receiver and host in (INTERNAL, self.robot):
                for _, at, port, addr in unicast_fields(packet):
                    if addr != INTERNAL or port not in self.ports:
                        break
                    data[at+20:at+24] = socket.inet_aton(self.robot)
                else:
                    self.sock.sendto(data, self.receiver)
