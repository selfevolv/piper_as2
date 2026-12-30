"""Observe uSLAM DDS endpoint changes while connecting the web workbench.

Use the dds310 environment and pass the Ethernet IPv4 interface including its
prefix length. Only reads DDS discovery metadata. No cloud reader or writer.
"""
import argparse
from datetime import datetime, timezone
from ipaddress import IPv4Interface
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "workstation"))
from communication.dds.transport import DDS
from cyclonedds.builtin import BuiltinDataReader, BuiltinTopicDcpsSubscription


def events(interface):
    bus = DDS(str(interface.ip), "multicast", [], interface.network)
    subscriptions = BuiltinDataReader(bus.node, BuiltinTopicDcpsSubscription)
    readers = {}
    previous = None
    while True:
        bus.discover()
        for sample in subscriptions.take(1024):
            key = str(sample.key)
            if not sample.sample_info.valid_data or not sample.topic_name:
                readers.pop(key, None)
            elif sample.topic_name.startswith("rt/uslam/"):
                readers[key] = (sample.topic_name, sample.type_name, str(sample.participant_key), sample.qos.asdict())
        # Resolve participants on each pass. Endpoints can arrive first.
        rows = []
        for role, endpoints in (("reader", readers), ("writer", bus.pubs)):
            for guid, (topic, typename, participant, qos) in sorted(endpoints.items()):
                if not topic.startswith("rt/uslam/"):
                    continue
                peer = bus.processes.get(participant, {})
                rows.append(dict(role=role, topic=topic, guid=guid, type=typename,
                                 process=peer.get("process"), locators=peer.get("locators", []),
                                 qos={key: qos.get(key) for key in ("Reliability", "Durability", "History")}))
        if rows != previous:
            yield dict(time=datetime.now(timezone.utc).isoformat(), endpoints=rows)
            previous = rows
        time.sleep(.25)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("interface", type=IPv4Interface, help="e.g. 192.168.123.99/24")
    try:
        for event in events(parser.parse_args().interface):
            print(json.dumps(event), flush=True)
    except KeyboardInterrupt:
        pass
