"""WebRTC-to-native-action roundtrip without network or robot control."""
import base64
import hashlib
from unittest.mock import patch
import importlib.util
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/"workstation"))
from navigation.mission.navigation_live import NavigationSession
spec = importlib.util.spec_from_file_location("nav_onboard", ROOT/"onboard/navigation/mission/navigation.py")
nav = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nav)


class Transport:
    free_heading = True
    def __init__(self):
        self.goals = []
        self.finish = None
    def pose(self): return [.2, .3, .4]
    def ready(self): return True
    def start(self, pose, accepted, finished, feedback):
        self.path = []
        self.goals.append(pose)
        self.finish = finished
        accepted(object())
    def cancel(self, handle, callback):
        callback(True)
        self.finish('cancelled')


class Connection:
    is_connected = True
    def subscribe(self, topic, callback):
        self.callback = callback
        return lambda: None
    def publish(self, topic, text):
        self.adapter.command(text)


class Roundtrip(unittest.TestCase):
    def test_preview_is_independent_of_command_ack_and_motion(self):
        conn = Connection()
        client = NavigationSession(conn)
        transport = Transport()
        points = [[1, 2, 0], [3, 4, None]]
        result = dict(path=[[1, 2], [1, 4], [3, 4]], yaw=0.1)
        def preview(start, goal, done):
            self.assertEqual([start, goal], points)
            done(result)
        transport.preview = preview
        conn.adapter = nav.Patrol(transport, lambda text: conn.callback({"data": text}), lambda: "hall")
        conn.adapter.ack = "previous"
        conn.adapter.report()
        self.assertEqual(client.preview("hall", points), result)
        self.assertEqual(conn.adapter.ack, "previous")
        self.assertEqual(transport.goals, [])
        self.assertEqual(conn.adapter.phase, "idle")

    def test_recovery_commands_and_retired_bridge_reports(self):
        conn = Connection()
        client = NavigationSession(conn)
        sent = []
        conn.publish = lambda topic, text: sent.append(json.loads(text.removeprefix('as2nav/')))
        def report(epoch):
            conn.callback({'data':'AS2NAV '+json.dumps(dict(epoch=epoch,phase='interrupted',
                desiredMap={'id':'a'},runtime=dict(phase='recovering',error='SCAN exited')))})
        report('old')
        self.assertIn('SCAN', client.snapshot()['note'])
        client.action(dict(op='retry_navigation', mapId='a'))
        report('new')
        client.action(dict(op='unload_map', mapId='a'))
        report('old')
        self.assertEqual(client.snapshot()['epoch'],'new')
        self.assertEqual(client.snapshot()['pending'],sent[-1]['id'])
        self.assertEqual([c['op'] for c in sent],['retry_navigation','unload_map'])

    def test_stale_report_preserves_stop_context_until_fresh_report(self):
        conn = Connection()
        client = NavigationSession(conn)
        report = dict(epoch='session', phase='running', available=True, mapId='office',
                      frame='map', pose=[1,2,0], path=[[2,3]], waypoints=[[2,3,0]])
        with patch('navigation.mission.navigation_live.monotonic', return_value=1):
            conn.callback({'data':'AS2NAV '+json.dumps(report)})
        with patch('navigation.mission.navigation_live.monotonic', return_value=31):
            stale = client.snapshot()
            self.assertFalse(stale['available'])
            self.assertIsNone(stale['pose'])
            self.assertEqual(stale['path'], [])
            self.assertEqual((stale['phase'], stale['waypoints']), ('running', report['waypoints']))
            conn.callback({'data':'AS2NAV '+json.dumps(report)})
            self.assertTrue(client.snapshot()['available'])

    def test_controller_timeout_is_distinct_from_map_and_pose_readiness(self):
        client = NavigationSession(Connection())
        client.state = dict(epoch="session", available=False)
        self.assertIn("加载地图", client.snapshot()["note"])
        client.state.update(mapId="office")
        self.assertIn("位姿", client.snapshot()["note"])
        client.state.update(available=True, phase="failed", error="Controller patience exceeded")
        report = client.snapshot()
        self.assertIn("controller_server", report["note"])
        self.assertEqual(report["error"], "Controller patience exceeded")

    def test_inspect_isolated_from_navigation(self):
        conn = Connection()
        client = NavigationSession(conn)
        def publish(topic, text):
            self.assertEqual(topic, 'rt/uslam/client_command')
            self.assertTrue(text.startswith('as2inspect/'))
            query = json.loads(text[11:])
            for key in ('foreign', query['id']):
                conn.callback({'data': {'data': 'AS2INSPECT '+json.dumps(dict(id=key, total=3))}})
        conn.publish = publish
        client.pending = 'unrelated'
        report = client.inspect(dict(op='overview'))
        self.assertNotEqual(report['id'], 'foreign')
        self.assertEqual(report['total'], 3)
        self.assertEqual(client.pending, 'unrelated')
        self.assertFalse(client.inspections)
        client.close()
        with self.assertRaises(ValueError):
            client.inspect(dict(op='overview'))

    def test_onboard_log_limits(self):
        from tempfile import TemporaryDirectory
        from onboard.navigation.mission.inspect_nav import inspect_nav
        with TemporaryDirectory() as path:
            root = Path(path)
            folder = root/('a'*32)
            folder.mkdir()
            (folder/'nav_driver.log').write_text('x'*9000+'\ntoken=private\nlast')
            query = dict(op='log', mapId=folder.name, source='nav_driver')
            text = inspect_nav(root, query)['text']
            self.assertTrue(text.endswith('last'))
            self.assertNotIn('private', text)
            self.assertLessEqual(len(text), 1200)
            for bad in [dict(op='delete'), dict(mapId='..'), dict(source='../secret')]:
                with self.assertRaises(ValueError):
                    inspect_nav(root, {**query, **bad})

    def test_pending_survives_status_reads_until_ack_or_new_epoch(self):
        conn = Connection()
        client = NavigationSession(conn)
        conn.publish = lambda topic, text: None
        def report(epoch, ack=None):
            conn.callback({"data":"AS2NAV "+json.dumps(dict(epoch=epoch, ack=ack))})
        report("first")
        first = client.action({"op":"pause"})["pending"]
        self.assertEqual(client.action({"op":"status"})["pending"], first)
        last = client.action({"op":"stop"})["pending"]
        report("first", first)
        self.assertEqual(client.snapshot()["pending"], last)
        report("first", last)
        self.assertNotIn("pending", client.snapshot())
        client.action({"op":"pause"})
        report("second")
        self.assertNotIn("pending", client.snapshot())

    def test_stations_pause_resume_and_real_start_return(self):
        conn = Connection()
        client = NavigationSession(conn)
        transport = Transport()
        conn.adapter = nav.Patrol(transport,
            lambda text: conn.callback({"data": {"data": text}}), lambda: "map-one")
        self.assertTrue(client.action({"op":"status"})["available"])
        reply = client.action({"op":"start", "mapId":"map-one",
            "waypoints":[[1., 2., None], [3., 4., 0.]], "returnPose":[99.,99.,99.]})
        self.assertEqual(reply["ack"], reply["pending"])
        self.assertEqual(transport.goals[-1], [1., 2., None])
        self.assertEqual(client.action({"op":"pause"})["phase"], "paused")
        self.assertEqual(client.action({"op":"resume"})["phase"], "running")
        transport.finish('')
        self.assertEqual(transport.goals[-1], [3.,4.,0.])
        transport.finish('')
        self.assertEqual(transport.goals[-1], [.2,.3,.4])
        transport.finish('')
        self.assertEqual(client.snapshot()["completed"], 3)
        self.assertEqual(client.snapshot()["phase"], "arrived")
        self.assertEqual(client.action({"op":"stop"})["phase"], "stopped")

    def test_unavailable_bridge_and_wrong_map_do_not_submit(self):
        conn = Connection()
        client = NavigationSession(conn)
        with self.assertRaises(ValueError):
            client.action({"op":"start"})
        transport = Transport()
        conn.adapter = nav.Patrol(transport,
            lambda text: conn.callback({"data":text}), lambda: "map-one")
        client.action({"op":"status"})
        reply = client.action({"op":"start","mapId":"wrong","waypoints":[[1.,2.,0.]]})
        self.assertIn("地图",reply["error"])
        self.assertFalse(transport.goals)
        conn.is_connected = False
        self.assertFalse(client.snapshot()["available"])

from tests.fixtures.as2_fixture import LoopbackCase, isolated_dashboard


class HttpNavigation(LoopbackCase):
    def attach_navigation(self):
        app = self.serve(isolated_dashboard())
        conn = Connection()
        client = NavigationSession(conn)
        transport = Transport()
        conn.adapter = nav.Patrol(transport, lambda text:conn.callback({'data':text}), lambda:'map-one')
        app.session.navigation = client
        app.session.navigation_action = lambda command, *, tab=None, follow=False: client.action(command, follow=follow)
        return client, transport

    def test_long_route_reaches_executor_over_http(self):
        _, transport = self.attach_navigation()
        self.request('/api/navigation/state')
        route = [[i / 10, 2., None] for i in range(32)]
        reply = self.request('/api/navigation/control', dict(op='start', mapId='map-one', waypoints=route))
        self.assertEqual(reply['waypoints'], route)
        for _ in route:
            transport.finish('')
        self.assertEqual(transport.goals, route)

    def test_http_loop_count_reaches_executor(self):
        client, transport = self.attach_navigation()
        self.request('/api/navigation/state')
        reply = self.request('/api/navigation/control',dict(op='start',mapId='map-one',
            waypoints=[[1.,2.,None],[3.,4.,0.]],loops=2))
        self.assertEqual(len(reply['waypoints']),2)
        self.assertEqual(reply['total'],4)
        for _ in range(4): transport.finish('')
        self.assertEqual(transport.goals,[[1.,2.,None],[3.,4.,0.],[1.,2.,None],[3.,4.,0.]])
        self.assertEqual(client.snapshot()['completed'],4)
        for count in (0,-1,True,1.5):
            self.request('/api/navigation/control',dict(op='start',mapId='map-one',
                waypoints=[[1.,2.,0.]],loops=count),expected=400)

    def test_browser_payload_reaches_native_station_transport(self):
        client, transport = self.attach_navigation()
        self.assertEqual(self.request("/api/navigation/accumulated?id=previous"), {})
        self.assertTrue(self.request("/api/navigation/state")["available"])
        reply = self.request("/api/navigation/control", {
            "op":"start", "mapId":"map-one", "waypoints":[[1.,2.,None]]})
        self.assertEqual(reply["phase"], "running")
        self.assertEqual(transport.goals, [[1.,2.,None]])
        self.request("/api/navigation/control", {"op":"stop"})
        self.assertEqual(client.snapshot()["phase"], "stopped")
        self.request("/api/navigation/control", {"op":"unknown"}, expected=400)


class ManualOwnership(LoopbackCase):
    def test_manual_enable_pauses_navigation_and_owned_control_blocks_resume(self):
        from time import time
        from unittest.mock import Mock
        from tests.fixtures.as2_fixture import FakeAS2
        from control.teleop.as2_live import LiveControl
        app = self.serve(isolated_dashboard())
        device = FakeAS2(threaded=False)
        control = LiveControl(device, Mock(**{'Move.return_value':0,'Euler.return_value':0}))
        control.stop_client = Mock(**{'StopMove.return_value':0})
        app.session.control, app.session.conn = control, device
        self.addCleanup(control.close)
        device.callbacks['rt/lf/sportmodestate']({'data':{'mode':3,'progress':0,'error_code':0}})
        connection = Connection()
        client = NavigationSession(connection)
        transport = Transport()
        connection.adapter = nav.Patrol(transport, lambda text:connection.callback({'data':text}), lambda:'map-one')
        app.session.navigation = client
        headers = {'X-AS2-Time':str(round(time()*1000))}
        self.request('/api/navigation/state')
        self.request('/api/navigation/control',{'op':'start','mapId':'map-one','waypoints':[[1.,2.,0.]]})
        self.request('/live/enable',{},expected=409,**headers)
        self.assertEqual(client.snapshot()['phase'],'paused')
        reply = self.request('/live/enable',{},**headers)
        self.assertTrue(reply['lease'])
        goals = len(transport.goals)
        self.request('/api/navigation/control',{'op':'resume'},expected=409)
        self.assertEqual(len(transport.goals),goals)
        self.assertEqual(client.snapshot()['phase'],'paused')


class Peer:
    is_connected = True
    def __init__(self):
        self.commands=[]
        self.data=bytearray()
        self.epoch='peer-test'
    def subscribe(self, topic, callback):
        self.receive=callback
        return lambda:None
    def publish(self, topic, data):
        c=json.loads(data.removeprefix('as2nav/'))
        self.commands.append(c)
        state=dict(epoch=self.epoch,ack=c.get('id'),available=False,mapId='',phase='loading')
        if c['op']=='map_begin':
            self.size,self.sha=c['size'],c['sha']
        if c['op']=='map_chunk':
            assert len(self.data)==c['offset']
            self.data.extend(base64.b64decode(c['data']))
            state['upload']={'nextOffset':len(self.data)}
        if c['op']=='map_commit':
            assert len(self.data)==self.size
            assert hashlib.sha256(self.data).hexdigest()==self.sha
            state.update(candidateMapId=c['mapId'],phase='localizing')
        self.receive({'data':'AS2NAV '+json.dumps(state)})

class MapUpload(unittest.TestCase):
    def test_new_epoch_cancels_old_transfer_even_when_ack_matches(self):
        class Restart(Peer):
            def publish(self, topic, data):
                command=json.loads(data.removeprefix('as2nav/'))
                self.commands.append(command)
                self.receive({'data':'AS2NAV '+json.dumps(dict(epoch='new',ack=command['id']))})
        peer=Restart()
        client=NavigationSession(peer)
        peer.receive({'data':'AS2NAV '+json.dumps(dict(epoch=peer.epoch))})
        with patch('navigation.mission.navigation_live.map_bundle',return_value=b'map'):
            client.load_map('b'*32)
            client.transfer.join(2)
        self.assertFalse(client.transfer.is_alive())
        self.assertEqual([c['op'] for c in peer.commands],['map_begin'])
        self.assertEqual(client.snapshot()['epoch'],'new')
        self.assertFalse(client.upload_error)
        client.close()

    def test_chunk_bytes_ack_and_no_motion(self):
        peer=Peer();nav=NavigationSession(peer)
        peer.receive({'data':'AS2NAV '+json.dumps(dict(epoch=peer.epoch))})
        payload=bytes(range(256))*100
        with patch('navigation.mission.navigation_live.map_bundle',return_value=payload):
            nav.action({'op':'load_map','mapId':'a'*32})
            nav.transfer.join(2)
        self.assertFalse(nav.transfer.is_alive())
        self.assertEqual(bytes(peer.data),payload)
        self.assertEqual(nav.snapshot()['phase'],'localizing')
        self.assertFalse(nav.snapshot()['available'])
        self.assertEqual([c['op'] for c in peer.commands],['map_begin']+['map_chunk']*4+['map_commit'])
        nav.close()

    def test_loading_or_failed_map_cannot_start_task(self):
        peer=Peer();nav=NavigationSession(peer)
        for name,value in [('uploading','a'*32),('upload_error','地图无效')]:
            setattr(nav,name,value)
            with self.assertRaises(ValueError):nav.action({'op':'start'})
            setattr(nav,name,None if name=='uploading' else '')
        self.assertEqual(peer.commands,[])
        nav.close()

    def test_remote_error_stops_transfer_and_disables_old_map(self):
        class Reject(Peer):
            def publish(self, topic, data):
                c=json.loads(data.removeprefix('as2nav/'))
                self.commands.append(c)
                self.receive({'data':'AS2NAV '+json.dumps(dict(epoch=self.epoch,
                    ack=c['id'],error='地图校验失败',available=True,mapId='old',phase='ready'))})
        peer=Reject();nav=NavigationSession(peer)
        peer.receive({'data':'AS2NAV '+json.dumps(dict(epoch=peer.epoch))})
        with patch('navigation.mission.navigation_live.map_bundle',return_value=b'map'):
            nav.action({'op':'load_map','mapId':'b'*32})
            nav.transfer.join(2)
        self.assertEqual([c['op'] for c in peer.commands],['map_begin'])
        self.assertFalse(nav.snapshot()['available'])
        self.assertEqual(nav.snapshot()['note'],'地图校验失败')
        nav.close()


class MapBundle(unittest.TestCase):
    def test_original_pcd_and_registration_metadata_are_preserved(self):
        from tempfile import TemporaryDirectory
        from navigation.mission.navigation_live import map_bundle
        with TemporaryDirectory() as temporary:
            folder=Path(temporary)
            original=b"# original native PCD bytes\nDATA binary\n\x00\xff\x13"
            (folder/'map.pcd').write_bytes(original)
            (folder/'info.json').write_text(json.dumps(dict(id='a'*32,mode='onboard',frame='camera_init',height=.42)))
            (folder/'registration.json').write_text(json.dumps(dict(sensorHeight=.42,mapFrame='camera_init')))
            grid=dict(width=2,height=2,resolution=.05,origin=[-1,2],yaw=.2,pixels=[0,127,254,0])
            with patch('data.library.resource_store.find',return_value=folder), patch('mapping.grid.grid_io.read_map',return_value=grid):
                bundle=json.loads(map_bundle('a'*32))
            self.assertEqual(base64.b64decode(bundle['cloud']['data']),original)
            self.assertEqual(bundle['cloud']['sha256'],hashlib.sha256(original).hexdigest())
            self.assertEqual(bundle['metadata']['info']['frame'],'camera_init')
            self.assertEqual(bundle['metadata']['registration']['sensorHeight'],.42)
            self.assertEqual(bundle['grid']['origin'],[-1,2,.2])
            self.assertEqual(base64.b64decode(bundle['grid']['pixels']),bytes(grid['pixels']))

    def test_projected_pcd_requires_matching_grid_poses_and_registration(self):
        from tempfile import TemporaryDirectory
        from navigation.mission.navigation_live import map_bundle
        with TemporaryDirectory() as tmp:
            folder=Path(tmp)
            info=dict(pcd='pcd-'+'b'*64,algorithm='FAST-LIO2',version='c'*64)
            for name,raw,key in [('map.pcd',b'projected','cloudSha256'),
                                 ('poses.json',b'[{}]','trajectorySha256'),
                                 ('registration.json',b'{"heightFrame":"ground"}','registrationSha256')]:
                (folder/name).write_bytes(raw)
                info[key]=hashlib.sha256(raw).hexdigest()
            grid=dict(width=1,height=1,resolution=.05,origin=[0,0],pixels=[254],version=info['version'])
            with patch('data.library.resource_store.find',return_value=folder), patch('mapping.grid.grid_io.read_map',return_value=grid):
                (folder/'info.json').write_text(json.dumps(info))
                data=json.loads(map_bundle('a'*32))
                self.assertEqual(base64.b64decode(data['cloud']['data']),b'projected')
                self.assertEqual(data['metadata']['registration']['heightFrame'],'ground')
                self.assertEqual(data['metadata']['poses'],[{}])
                for key in ('version','trajectorySha256','cloudSha256','registrationSha256','algorithm'):
                    (folder/'info.json').write_text(json.dumps(info | {key:'changed'}))
                    with self.assertRaises(ValueError):
                        map_bundle('a'*32)

    def test_grid_without_native_pcd_is_rejected(self):
        from tempfile import TemporaryDirectory
        from navigation.mission.navigation_live import map_bundle
        with TemporaryDirectory() as temporary:
            folder=Path(temporary)
            (folder/'info.json').write_text('{}')
            grid=dict(width=1,height=1,resolution=.05,origin=[0,0],pixels=[254])
            with patch('data.library.resource_store.find',return_value=folder), patch('mapping.grid.grid_io.read_map',return_value=grid):
                with self.assertRaisesRegex(ValueError,'原始三维 PCD'):
                    map_bundle('b'*32)
