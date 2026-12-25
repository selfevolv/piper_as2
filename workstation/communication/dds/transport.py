"""Read-only DDS transport. No auto-selected interface or DDS writers."""

from pathlib import Path
import ipaddress
import re
import socket
import time
import psutil
from cyclonedds.domain import Domain, DomainParticipant
from cyclonedds.builtin import BuiltinDataReader, BuiltinTopicDcpsParticipant, BuiltinTopicDcpsPublication
from cyclonedds.qos import Policy, Qos
from cyclonedds.sub import DataReader, ddspy_take
from cyclonedds.topic import Topic
from runtime.config.runtime_config import SENSOR_CACHE
from communication.dds.schema import ROBOT, name

INTERNAL = "192.168.123.161"
JETSON = "192.168.123.18"


def locators(data):
    # Use only numeric DDS locators advertised by the confirmed AS2, never arbitrary peer text.
    return sorted(set(re.findall(rf"udp/({re.escape(INTERNAL)}:\d{{1,5}})@", data)))


def load_peers(path):
    values = locators(Path(path).read_text(encoding="utf-8-sig")) if path else []
    return [v for v in values if 0 < int(v.split(":")[1]) < 65536]


def bridge_peers(trace):
    peers = load_peers(trace)
    extra = SENSOR_CACHE / "body-peers.txt"
    if (trace == SENSOR_CACHE / "jetson-current.txt" and extra.is_file()
            and extra.stat().st_mtime > trace.stat().st_mtime):
        return sorted(set(peers + load_peers(extra)))
    return peers


def interface_for(address):
    for dev, addrs in psutil.net_if_addrs().items():
        if any(a.family == socket.AF_INET and a.address == address for a in addrs):
            if psutil.net_if_stats()[dev].isup:
                return dev
    raise RuntimeError("Address missing or interface down: " + address)


def config(address, mode, peers, domain=0):
    ip = ipaddress.IPv4Address(address)
    if mode not in ("multicast", "peer", "both") or not 0 <= domain <= 232:
        raise ValueError("Invalid discovery mode/domain")
    entries = []
    for peer in peers:
        host, _, port = peer.partition(":")
        target = ipaddress.IPv4Address(host)
        if not target.is_private or target.is_multicast or target.is_unspecified:
            raise ValueError("Expected a private device address")
        if port and not 1 <= int(port) <= 65535:
            raise ValueError("Invalid peer port")
        endpoint = str(target) + (f":{int(port)}" if port else "")
        entries.append(f'<Peer address="{endpoint}"/>')
    if mode == "peer" and not peers:
        raise ValueError("Explicit peer required")
    if mode == "multicast":
        entries = []
    mc = "false" if mode == "peer" else "spdp"
    return f"""<CycloneDDS><Domain><General>
      <Interfaces><NetworkInterface address="{ip}"/></Interfaces><AllowMulticast>{mc}</AllowMulticast>
      </General><Discovery><Peers>{"".join(entries)}</Peers><ParticipantIndex>none</ParticipantIndex>
      <SPDPInterval>2s</SPDPInterval></Discovery>
      <Internal><SocketReceiveBufferSize min="4MB"/></Internal></Domain></CycloneDDS>"""


def property_value(qos, key):
    return qos.get("Property<__" + key + ">", {}).get("value", "")


def participant(s):
    q = s.qos.asdict()
    locators = re.findall(r"udp/([0-9.]+):(\d+)", property_value(q, "NetworkAddresses"))
    locators = [f"{ip}:{p}" for ip, p in locators if not ipaddress.ip_address(ip).is_multicast]
    return dict(process=property_value(q, "ProcessName"), locators=locators)


class DDS:
    def __init__(self, address, mode, peers, allowed_ips, domain=0):
        self.address = address
        self.interface = interface_for(address)
        self.allowed = allowed_ips if isinstance(allowed_ips, ipaddress.IPv4Network) else set(allowed_ips)
        self.prefer_reliable = True
        self.domain = Domain(domain, config(address, mode, peers, domain))
        self.node = DomainParticipant(domain)
        self.participants = BuiltinDataReader(self.node, BuiltinTopicDcpsParticipant)
        self.publications = BuiltinDataReader(self.node, BuiltinTopicDcpsPublication)
        self.processes, self.pubs, self.readers, self.topics = {}, {}, {}, {}
        self.active = {}
        self.errors = {}
        self.next_check = 0

    def discover(self):
        if time.monotonic() >= self.next_check:
            self.next_check = time.monotonic() + 1
            if interface_for(self.address) != self.interface:
                raise RuntimeError("Interface changed")
        for s in self.participants.take(256):
            key = str(s.key)
            if not s.sample_info.valid_data:
                self.processes.pop(key, None)
                continue
            item = participant(s)
            loc = [e for e in item["locators"] if self.accepts(e.split(":")[0])]
            if loc:
                self.processes[key] = dict(item, locators=loc)
        for s in self.publications.take(512):
            key = str(s.key)
            if not s.sample_info.valid_data or not s.topic_name:
                self.pubs.pop(key, None)
                continue
            self.pubs[key] = (s.topic_name, s.type_name, str(s.participant_key), s.qos.asdict())
        active = {}
        for key, (topic, typename, p, qos) in self.pubs.items():
            if p not in self.processes:
                continue
            item = dict(self.processes[p], guid=key, type=typename, qos=qos)
            active.setdefault(topic, []).append(item)
        self.active = active
        return active

    def accepts(self, address):
        if isinstance(self.allowed, ipaddress.IPv4Network):
            return address != self.address and ipaddress.IPv4Address(address) in self.allowed
        return address in self.allowed

    def select(self, selected):
        wanted = set(selected).intersection(ROBOT)
        for t in list(self.readers):
            if t not in wanted or t not in self.active:
                del self.readers[t]
        for t in wanted.intersection(self.active):
            if t in self.readers or t in self.errors:
                continue
            matching = [pub for pub in self.active[t] if pub["type"] == name(ROBOT[t])]
            if not matching:
                self.errors[t] = "IDL mismatch"
                continue
            try:
                if t not in self.topics:
                    self.topics[t] = Topic(self.node, t, ROBOT[t])
                # A reliable stream of fragmented scans can build minutes of backlog on Wi-Fi.
                reliable = self.prefer_reliable and all(
                    p["qos"].get("Reliability", {}).get("kind") == "Reliable" for p in matching
                )
                rel = (
                    Policy.Reliability.Reliable(max_blocking_time=100000000)
                    if reliable
                    else Policy.Reliability.BestEffort
                )
                depth = 2 if "cloud" in t or "video" in t else 128
                self.readers[t] = DataReader(
                    self.node, self.topics[t], qos=Qos(rel, Policy.History.KeepLast(depth))
                )
            except Exception as e:
                self.errors[t] = str(e)[:150]

    def read(self):
        # CycloneDDS 0.10.2 DataReader.take, retaining CDR for exact size and zero-copy PointCloud2 parsing.
        for topic, reader in list(self.readers.items()):
            samples = ddspy_take(reader._ref, 128)
            if isinstance(samples, int):
                raise RuntimeError(f"DDS take error {samples}")
            for raw, info in samples:
                if info.valid_data:
                    yield topic, raw, info
