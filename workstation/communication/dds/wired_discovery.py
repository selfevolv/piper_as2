"""One read-only DDS discovery window on a single Ethernet interface."""
from ipaddress import IPv4Interface
import json
import sys
import time

from communication.dds.schema import ROBOT, name
from communication.dds.transport import DDS


def quadrupeds(publications):
    addresses = set()
    for topic in ("rt/sportmodestate", "rt/lf/sportmodestate"):
        for pub in publications.get(topic, ()):
            if pub["type"] == name(ROBOT[topic]):
                addresses.update(locator.split(":")[0] for locator in pub["locators"])
    return addresses


def discover(interface):
    bus = DDS(str(interface.ip), "multicast", [], interface.network)
    # Keep processing participant and writer announcements in either arrival order.
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        bus.discover()
        time.sleep(.1)
    return sorted(quadrupeds(bus.discover()))


if __name__ == "__main__":
    print(json.dumps(discover(IPv4Interface(sys.argv[1]))))
