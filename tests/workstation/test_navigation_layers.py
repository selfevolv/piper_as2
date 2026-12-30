"""Roundtrip the passive display frames without DDS or WebRTC."""
import base64
import random
import json
import sys
import unittest
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace as NS

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'workstation'))
from navigation.mission.navigation_live import NavigationSession
from onboard.navigation.mission.navigation import DisplaySender, Patrol, view_packets


def output(sent):
    def submit(key, layers):
        sent.extend(view_packets(key, json.dumps(layers).encode()))
    return NS(bind=lambda _: None, map_id=None, submit=submit)


class LayerTransportTests(unittest.TestCase):
    def test_static_history_is_pulled_once_per_snapshot_and_scoped_to_odom(self):
        import struct
        requests = []
        xyz = random.Random(123).randbytes(24000)
        def publish(topic, text):
            request = json.loads(text[7:])
            requests.append(request)
            raw = struct.pack('<4d', 3., 400., -1., .025)+xyz
            for part in reversed(list(view_packets(request['historyId'], raw))):
                client.receive(dict(data=part))

        client = NavigationSession(NS(is_connected=True, subscribe=lambda *args: None, publish=publish))
        def status(session):
            view = dict(odomSession=session, accumulation=session+':1000')
            client.receive(dict(data='AS2NAV '+json.dumps(dict(epoch='same', mapId='A', localView=view))))
        status('first')
        layer = client.accumulated('first:1000')
        self.assertEqual(base64.b64decode(layer['data']), xyz)
        self.assertEqual(layer['origin'], [400., -1., .025])
        self.assertGreaterEqual(client.accumulated('first:1000')['age'], 3.)
        self.assertEqual(len(requests), 1)
        self.assertNotIn('data', client.snapshot()['localView'])
        status('second')
        self.assertEqual(client.accumulated('first:1000'), {})

    def test_pulled_cloud_is_independent_of_status_and_overlay(self):
        requests = []
        def publish(topic, text):
            requests.append(json.loads(text[7:]))
            bridge.command(text)

        client = NavigationSession(NS(is_connected=True, subscribe=lambda *args: None, publish=publish))
        node = NS(get_clock=lambda: NS(now=lambda: NS(nanoseconds=0)))
        send = lambda text: client.receive(dict(data=text))
        bridge = Patrol(NS(free_heading=True), send, lambda: "map")
        bridge.snapshot = lambda: dict(epoch=bridge.epoch, mapId="map", localView={}, ack="task")
        bridge.display = DisplaySender(node, send, lambda msg, now: b"\x64\x00"+msg)
        self.addCleanup(bridge.display.close)
        bridge.report()
        received = client.received
        view_id = client.state["viewId"]
        parts = list(view_packets(view_id, json.dumps(dict(occupied=dict(
            data=base64.b64encode(random.Random(1).randbytes(18000)).decode(), age=.1))).encode()))
        send(parts[0])
        bridge.display.observe(b"oldold")
        xyz = random.Random(2).randbytes(24000)
        bridge.display.observe(xyz)
        client.wait_view("")
        snap = client.snapshot()
        self.assertEqual(base64.b64decode(snap["localView"]["cloud"]["data"]), xyz)
        self.assertGreaterEqual(snap["localView"]["cloud"]["ageAtRead"], .1)
        client.wait_view("")  # A second tab still on the old cursor.
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0]["op"], "status")
        for part in parts[1:]:
            send(part)
        self.assertIn("occupied", client.snapshot()["localView"])
        self.assertEqual(client.received, received)
        self.assertEqual(client.state["ack"], "task")
        self.assertIsNone(bridge.ack)
        self.assertFalse(bridge.seen)
        send('AS2NAV {"epoch":"other","localView":{}}')
        self.assertEqual(client.snapshot()["localView"], {})

    def test_out_of_order_missing_and_late_fragments(self):
        receiver = NavigationSession(NS(is_connected=True, subscribe=lambda *args: None))
        sent = []
        data = base64.b64encode(random.Random(123).randbytes(36000)).decode()
        layers = dict(planner='SCAN',occupied=dict(data=data,age=.1,format='delta16cm'))
        bridge = NS(display=output(sent), snapshot=lambda:dict(epoch="test",localView=dict(layers)),send=sent.append)
        Patrol.report(bridge)
        self.assertGreater(len(sent),3)
        self.assertTrue(sent[0].startswith('AS2NAV '))
        self.assertLess(max(map(len,sent)), 12500)
        def receive(text):
            receiver.receive({'data':{'data':text}})
        receive(sent[0])
        received = receiver.received
        for part in reversed(sent[2:]):
            receive(part)
        self.assertNotIn('occupied',receiver.snapshot()['localView'])
        receive(sent[1])
        self.assertEqual(receiver.snapshot()['localView'],layers)
        self.assertEqual(received,receiver.received)
        receive('AS2NAV {"epoch":"other","localView":{}}')
        for part in sent[1:]:
            receive(part)
        self.assertEqual(receiver.snapshot()['localView'],{})

    @patch("navigation.mission.navigation_live.monotonic")
    def test_interleaved_views_keep_sample_age_and_never_renew_status(self, clock):
        sent = []
        client = NavigationSession(NS(is_connected=True, subscribe=lambda *args: None,
                                      publish=lambda *args: sent.append(args)))

        def begin(t, name, map_id="A"):
            clock.return_value = t
            packets = []
            view = dict(occupied=dict(data=name, age=.1))
            Patrol.report(NS(display=output(packets), snapshot=lambda:dict(epoch="one", mapId=map_id, localView=view),
                             send=packets.append))
            client.receive(dict(data=packets[0]))
            return dict(data=packets[1])

        first = begin(1, "first")
        second = begin(1.3, "second")
        client.receive(first)
        self.assertAlmostEqual(client.snapshot()["localView"]["occupied"]["age"], .4)
        late = begin(1.5, "late")
        client.receive(second)
        latest = begin(1.6, "latest")
        self.assertEqual(client.snapshot()["localView"]["occupied"]["data"], "second")
        client.receive(latest)
        clock.return_value = 1.8
        client.receive(late)
        self.assertEqual(client.snapshot()["localView"]["occupied"]["data"], "latest")
        self.assertAlmostEqual(client.snapshot()["age"], .2)
        client.action(dict(op="status"), follow=True)
        client.action(dict(op="status"), follow=True)
        self.assertEqual(len(sent), 1)
        clock.return_value = 3.7
        stale = client.snapshot()
        self.assertTrue(stale["stale"])
        self.assertNotIn("localView", stale)
        old = begin(4, "old")
        begin(4.1, "new", "B")
        client.receive(old)
        self.assertNotIn("occupied", client.snapshot()["localView"])
