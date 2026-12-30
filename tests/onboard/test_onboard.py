"""Offline tests. No ssh or live ROS graph."""
from contextlib import chdir
import importlib.util
import json
import signal
import subprocess
from tempfile import TemporaryDirectory
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from tests.fixtures.as2_fixture import bag_db

ROOT = Path(__file__).resolve().parents[2]


def load(path):
    spec = importlib.util.spec_from_file_location('local_test_module', ROOT/path)
    module = importlib.util.module_from_spec(spec)
    with patch.object(sys, 'path', [str((ROOT / path).parent), str(ROOT / "workstation"), *sys.path]):
        spec.loader.exec_module(module)
    return module


def load_slam():
    with patch.dict(sys.modules, profile_as2=load('onboard/data/profile_as2.py'), fcntl=Mock(LOCK_EX=2, LOCK_NB=4)):
        return load('onboard/mapping/fastlio/slam.py')


class OnboardTests(unittest.TestCase):
    def test_timed_capture_without_replay(self):
        mod = load_slam()
        with TemporaryDirectory() as tmp, chdir(tmp), patch.object(mod.subprocess, 'Popen') as launch:
            Path('logs').mkdir()
            Path('maps').mkdir()
            launch.return_value.poll.return_value = None
            adapter = mod.Adapter(Mock())
            adapter.command('as2map/start/' + adapter.nonce + '/15/0')
            self.assertEqual(launch.call_args.args[0][-3:], ['15', '0', '0'])
            counts = dict(zip(mod.profile_as2.TOPICS, (10, 20)))
            with (patch.object(mod.profile_as2, 'preview_worker'),
                  patch.object(mod, 'record', return_value=15) as record,
                  patch.object(mod.profile_as2, 'verify_bag', return_value=(None, counts)),
                  patch.object(mod.subprocess, 'run') as replay):
                mod.worker(adapter.job, 15, False)
                self.assertEqual(record.call_args.args[-2:], (15, False))
                replay.assert_not_called()
            state = mod.Adapter(Mock()).state()
            self.assertEqual((state['phase'], state['job'], state['frames']), ('recorded', adapter.job, 10))

    def test_interrupted_job_is_not_restarted(self):
        mod = load_slam()
        with TemporaryDirectory() as tmp, patch.object(mod.subprocess, 'Popen') as launch:
            root = Path(tmp)
            mod.LATEST = root / 'latest.json'
            job = 'record-123456abcdef'
            mod.save(root/'as2-job.json', dict(job=job))
            mod.Path = lambda name: root if name == 'logs' else Path(name)
            server = mod.Adapter(Mock())
            state = server.state()
            self.assertEqual((state['phase'], state['job']), ('failed', job))
            server.tick()
            launch.assert_not_called()

    def test_systemd_notifications(self):
        slam = load_slam()
        with patch.object(slam, 'socket') as socket:
            slam.notify('@manager', b'READY=1')
            slam.notify('/run/notify', b'WATCHDOG=1')
            send = socket.socket.return_value.__enter__.return_value.sendto
            send.assert_any_call(b'READY=1', '\0manager')
            send.assert_any_call(b'WATCHDOG=1', '/run/notify')
        unit = (ROOT/'onboard/deployment/mapping/as2-onboard.service').read_text()
        for line in ('User=unitree', 'Type=notify', 'Restart=on-failure', 'WatchdogSec=25'):
            self.assertIn(line, unit.splitlines())

    def load_lio_session(self):
        modules = {name: Mock() for name in ('rclpy','rclpy.serialization','std_srvs.srv',
                    'sensor_msgs.msg','nav_msgs.msg')}
        with patch.dict(sys.modules, modules, profile_as2=load('onboard/data/profile_as2.py')):
            return load('onboard/mapping/fastlio/lio_session.py')

    def load_live(self):
        with patch.dict(sys.modules, lio_session=self.load_lio_session(), preview=Mock(),
                        profile_as2=load('onboard/data/profile_as2.py')):
            return load('onboard/mapping/fastlio/live_mapping.py')

    def test_live_scan_requires_imu_coverage_and_is_sent_once(self):
        live = self.load_live()
        source = live.LiveInput(Path("."))
        cloud, imu = live.profile_as2.TOPICS
        pubs = {cloud: Mock(), imu: Mock()}

        def validated(streams, idx, topic, end, raw):
            streams[topic].append((idx, topic, idx, end))

        with patch.object(live.lio_session, 'validate', validated):
            for row in [(1, cloud, 3, b'early'), (2, imu, 2, b'a'),
                        (4, cloud, 6, b'covered'), (6, imu, 6, b'b')]:
                source.push(row, pubs)
            pubs[cloud].publish.assert_not_called()
            source.push((7, imu, 7, b'c'), pubs)
            source.push((8, cloud, 10, b'late'), pubs)
            pubs[cloud].publish.assert_called_once_with(b'covered')
            with self.assertRaisesRegex(ValueError, 'counts'):
                source.complete({cloud: 4, imu: 3})

            counts = {cloud: 3, imu: 3}
            with patch.object(live.lio_session, 'covered', return_value=[(4, cloud, 4, 6)]):
                source.complete(counts)
                source.sent[0] = 8
                with self.assertRaisesRegex(ValueError, 'Incomplete'):
                    source.complete(counts)

    def test_live_result_reuses_registered_body_scans(self):
        import io
        live = self.load_live()
        scans = live.BodyScans(io.BytesIO())
        graph = Mock()
        points = np.array([[1., 2., 3.]], dtype=np.float32)
        scans.collect(42, points)
        with self.assertRaisesRegex(ValueError, 'pairs'):
            scans.transfer([[41]], graph)
        scans.transfer([[42]], graph)
        self.assertEqual(graph.collect.call_count, 2)
        np.testing.assert_array_equal(graph.collect.call_args.args[2], points)

    def test_mapper_runs_during_recording_and_closes_after_capture(self):
        mod = load_slam()
        with TemporaryDirectory() as tmp, chdir(tmp), patch.object(mod.subprocess, 'Popen') as launch:
            Path('logs').mkdir()
            proc = launch.return_value
            proc.wait.return_value = 0
            proc.poll.return_value = None
            def recording(folder, state, duration, build, clean, session, mapper):
                self.assertTrue(clean)
                self.assertIs(mapper, proc)
                self.assertEqual(launch.call_args.args[0][-3:], ['live', folder.name, '1'])
                proc.stdin.write.assert_not_called()
                return 15
            with patch.object(mod, 'record', recording), patch.object(mod.subprocess, 'run') as rerun:
                mod.worker('record-123456abcdef')
                proc.stdin.write.assert_called_once_with(b'1')
                rerun.assert_not_called()

    def test_failed_live_mapper_preserves_recording_until_stop(self):
        slam = load_slam()
        job = 'record-123456abcdef'
        mapper, recorder = Mock(), Mock(returncode=2)
        mapper.poll.return_value = 1
        recorder.poll.return_value = None
        with TemporaryDirectory() as tmp, chdir(tmp):
            Path('logs').mkdir()
            folder = Path('recordings') / job
            folder.mkdir(parents=True)
            state = Path('logs') / (job + '.json')
            slam.save(state.with_suffix('.live-error'), dict(error='invalid clock'))

            def stop(_):
                status = json.loads(state.read_text())
                self.assertEqual(status['phase'], 'recording')
                self.assertIn('仍在录制', status['error'])
                recorder.send_signal.assert_not_called()
                state.with_suffix('.stop').touch()

            with (patch.object(slam.subprocess, 'Popen', side_effect=[mapper, recorder]),
                  patch.object(slam.time, 'sleep', side_effect=stop),
                  patch.object(slam.shutil, 'disk_usage', return_value=SimpleNamespace(free=10**10))):
                with self.assertRaisesRegex(RuntimeError, 'invalid clock'):
                    slam.worker(job)
            recorder.send_signal.assert_called_once_with(signal.SIGINT)
            mapper.stdin.write.assert_not_called()
            (folder / 'metadata.yaml').write_text('closed')
            adapter = slam.Adapter(Mock())
            adapter.job = job
            adapter.report()
            self.assertEqual(adapter.last['phase'], 'failed')
            self.assertEqual(adapter.last['rawBytes'], len('closed'))

    def test_native_save_requires_service_success_and_file(self):
        lio_session = self.load_lio_session()
        node, client = Mock(), Mock()
        future = client.call_async.return_value
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/'fastlio.pcd'
            future.done.return_value = False
            with self.assertRaises(TimeoutError):
                lio_session.save_map(node, client, path)
            future.done.return_value = True
            future.result.return_value = SimpleNamespace(success=False, message='empty')
            with self.assertRaisesRegex(RuntimeError, 'empty'):
                lio_session.save_map(node, client, path)
            future.result.return_value.success = True
            with self.assertRaisesRegex(RuntimeError, 'did not write'):
                lio_session.save_map(node, client, path)
            path.write_bytes(b'PCD')
            lio_session.save_map(node, client, path)

    def test_committed_batches_and_cumulative_preview(self):
        import sqlite3
        import numpy as np
        mod = load_slam()
        with patch.dict(sys.modules, profile_as2=mod.profile_as2):
            preview = load('onboard/mapping/preview/preview.py')
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            batches = preview.batches(folder)
            self.assertEqual(next(batches), [])
            for i in range(2):
                db = sqlite3.connect(folder/f'{folder.name}_{i}.db3')
                try:
                    db.executescript('CREATE TABLE messages(id INTEGER PRIMARY KEY,topic_id,data);'
                                     'CREATE TABLE topics(id,name,type);'
                                     'INSERT INTO topics VALUES(1,"cloud","PointCloud2");')
                    db.execute('INSERT INTO messages VALUES(1,1,?)',(bytes([i]),))
                    self.assertEqual(next(batches), [])
                    db.commit()
                    self.assertEqual(next(batches), [(1,'cloud','PointCloud2',bytes([i]))])
                finally:
                    db.close()
            path = folder/'preview.oct'
            snap = preview.Snapshot(path)
            fields = [SimpleNamespace(name=a,offset=j*4,datatype=7,count=1) for j,a in enumerate('xyz')]
            msg = SimpleNamespace(width=3,height=1,row_step=48,point_step=16,fields=fields,is_bigendian=False)
            with patch.object(preview, 'compress', side_effect=[b'first', None, b'coarser']) as encode:
                for i in range(2):
                    snap.next = 0
                    msg.data = np.array([[-1,2,3,11],[np.nan,0,0,0],[4+i,5,6,22]],dtype='<f4').tobytes()
                    snap.receive(msg)
            self.assertEqual([c.args[1] for c in encode.call_args_list], [.06,.06,.12])
            self.assertEqual(path.read_bytes(), b'coarser')
            np.testing.assert_allclose(np.sort(snap.xyz[:,0]), [-1.02,4.02,4.98], atol=1e-5)
            points = np.zeros((4096,4), dtype='<f4')
            points[:,:2] = np.indices((64,64)).reshape(2,-1).T
            msg.width, msg.row_step, msg.data = len(points), points.nbytes, points.tobytes()
            snap.next = 0
            with patch.object(preview, 'compress', return_value=b'large'):
                snap.receive(msg)
            self.assertEqual(len(snap.xyz), 4099)

    def test_preview_file_change_notifies_once_between_status_reports(self):
        board = load_slam()
        with TemporaryDirectory() as tmp:
            board.LATEST = Path(tmp) / 'latest.json'
            adapter = board.Adapter(Mock())
            adapter.job = 'record-0123456789ab'
            adapter.last = dict(phase='recording')
            with patch.object(board, 'Path', return_value=Path(tmp)), patch.object(adapter, 'report') as report:
                adapter.tick()
                report.assert_not_called()
                path = Path(tmp) / (adapter.job + '.oct')
                path.write_bytes(b'new')
                adapter.tick()
                adapter.tick()
                report.assert_called_once_with()
                adapter.last = dict(phase='processing')
                adapter.preview_stamp = None
                adapter.tick()
                report.assert_called_once_with()

    def test_preview_notification_wakes_reader_without_extra_status(self):
        from threading import Event, current_thread
        mod = load('workstation/mapping/capture/as2_slam.py')
        conn = Mock(is_connected=True)
        heartbeat, received = Event(), Event()
        conn.publish.side_effect = lambda *_: heartbeat.set()
        session = mod.SlamSession(conn, lambda: False)
        self.addCleanup(session.close)
        self.assertTrue(heartbeat.wait(1))
        callers = []
        def preview(state):
            callers.append(current_thread())
            received.set()
        session.preview = preview
        state = dict(nonce='0'*16, phase='recording', job='record-0123456789ab', preview=dict(sha='a'*64))
        message = dict(data='AS2MAP ' + json.dumps(state))
        session.receive(message)
        self.assertTrue(received.wait(1))
        self.assertEqual(callers, [session.thread])
        session.receive(message)
        self.assertFalse(session.wake.is_set())
        conn.publish.assert_called_once_with('rt/uslam/client_command', 'as2map/status')

    def test_wireless_preview_is_verified_and_keeps_stop_available(self):
        import base64
        import hashlib
        board = load_slam()
        mod = load('workstation/mapping/capture/as2_slam.py')
        conn = Mock(is_connected=True, source='wifi')
        with patch.object(mod, 'Thread'):
            session = mod.SlamSession(conn, lambda: True)
        with self.assertRaisesRegex(ValueError, '暂停同步'):
            session.send('read/full-map/0')
        self.addCleanup(session.close)
        job = 'record-0123456789ab'
        with TemporaryDirectory() as tmp:
            board.LATEST = Path(tmp)/'latest.json'
            adapter = board.Adapter(lambda text: session.receive(dict(data=text)))
        adapter.job = job
        def send(topic, cmd):
            self.assertEqual(session.action('status')['phase'],'recording')
            adapter.command(cmd)
        conn.publish.side_effect = send
        # Cross multiple request windows, including a short final fragment.
        raw = (b'<PCL-OCT-COMPRESSED>' + bytes(4) + b'\x01\x01\x00' +
               (86692).to_bytes(8, 'little')).ljust(2*board.WINDOW*board.BLOCK+7, b'\0')
        sha = hashlib.sha256(raw).hexdigest()
        with patch.object(adapter,'state',side_effect=lambda:dict(job=job, phase='recording')), \
                patch.object(board.profile_as2,'snapshot',return_value=(sha,raw)):
            adapter.report()
            adapter.snapshots[sha] = b'x'*len(raw)
            session.preview(session.last[1])
            self.assertNotIn('preview',session.action('status'))
            adapter.report(True)
            conn.publish.reset_mock()
            session.preview(session.last[1])
            self.assertEqual([int(call.args[1].split('/')[-1]) for call in conn.publish.call_args_list],
                             [0, board.WINDOW, 2*board.WINDOW])
            self.assertEqual(session.last[1]['preview']['points'], 86692)
            self.assertEqual(session.action('status')['preview'],'pcl:'+base64.b64encode(raw).decode())
            job = 'record-ffffffffffff'
            adapter.report(True)
            self.assertNotIn('preview',session.action('status'))
            self.assertEqual(session.action('stop')['phase'],'closing')

    def test_map_transfer_uses_only_current_pcd_and_retries_at_block(self):
        import numpy as np
        mod = load_slam()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            mod.LATEST = root/'latest.json'
            fields = 'x y z intensity normal_x normal_y normal_z curvature'
            header = (f'VERSION 0.7\nFIELDS {fields}\nSIZE 4 4 4 4 4 4 4 4\n'
                      'TYPE F F F F F F F F\nCOUNT 1 1 1 1 1 1 1 1\n'
                      'WIDTH 900\nHEIGHT 1\nPOINTS 900\nDATA binary\n').encode()
            records = np.arange(900*8, dtype='<f4').reshape(900,8)
            native = root/'fastlio.pcd'
            native.write_bytes(header + records.tobytes())
            job = 'record-123456789abc'
            (root/'poses.json').write_text(json.dumps(dict(job=job, poses=[[t,0,0,0,0,0,0,1] for t in (1,2)])))
            meta = dict(mod.point_map(dict(output=tmp, odom=2, scans=2)), job=job)
            self.assertFalse((root/'map.pcd').exists())
            self.assertEqual(meta['points'], 900)
            mod.save(mod.LATEST, meta)
            sent = []
            server = mod.Adapter(sent.append)
            server.command(json.dumps('as2map/status'))
            self.assertEqual(json.loads(sent.pop().split(' ', 1)[1])['phase'], 'ready')
            server.command('as2map/read/'+'0'*64+'/0')
            server.tick()
            self.assertFalse(sent)
            for idx in (0,1):
                server.command(json.dumps('as2map/read/'+meta['sha']+'/'+str(idx)))
                server.tick()
            MapTransfer = load('workstation/mapping/capture/as2_slam.py').MapTransfer
            transfer = MapTransfer(meta)
            transfer.receive(sent[1])
            def retry(cmd):
                sent.clear()
                server.command('as2map/' + cmd)
                for message in reversed(sent):
                    transfer.receive(message)

            partial = root / 'map.part'
            with self.assertRaises(TimeoutError):
                transfer.download(lambda _: None, partial, timeout=0)
            partial.write_bytes(native.read_bytes()[:meta['block']+5])
            transfer = MapTransfer(meta)
            transfer.download(retry, partial, timeout=0)
            self.assertEqual(partial.read_bytes(), native.read_bytes())
            self.assertEqual(transfer.received, meta['size'])

            # Exercise both directions of the chunk protocol without ROS or WebRTC.
            client = load('workstation/mapping/capture/as2_slam.py').SlamSession
            session = client.__new__(client)
            session.folder = root/'local'
            def deliver(command):
                sent.clear()
                server.command('as2map/'+command)
                for message in sent:
                    session.transfer.receive(message)
            session.send = deliver
            session.sync(meta)
            track = session.folder/(session.saved+'.poses.json')
            self.assertEqual(json.loads(track.read_bytes())['pcd_sha256'], meta['sha'])
            self.assertEqual(track.read_bytes(), (root/'poses.json').read_bytes())
            track.write_bytes(b'{}')
            with self.assertRaisesRegex(ValueError, '轨迹'):
                session.sync(meta)

            partial.write_bytes(bytes(meta['block']))
            transfer = MapTransfer(meta)
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                transfer.download(retry, partial, timeout=0)
            self.assertFalse(partial.exists())

    def test_large_native_pcd_transfer(self):
        import base64, hashlib
        points = 200_001
        raw = (f'FIELDS x y z intensity\nSIZE 4 4 4 4\nTYPE F F F F\nCOUNT 1 1 1 1\n'
               f'WIDTH {points}\nHEIGHT 1\nPOINTS {points}\nDATA binary\n').encode()+bytes(points*16)
        sha = hashlib.sha256(raw).hexdigest()
        mod = load('workstation/mapping/capture/as2_slam.py')
        transfer = mod.MapTransfer(dict(sha=sha, size=len(raw), points=points, block=6144))
        def send(command):
            first = int(command.split('/')[-1])
            for i in reversed(range(first, min(first+6, transfer.count))):
                data = base64.b64encode(raw[i*6144:(i+1)*6144]).decode()
                transfer.receive(f'AS2PCD {sha} {i} {data}')
        with TemporaryDirectory() as tmp:
            key = 'pcd-'+sha
            transfer.download(send, Path(tmp)/(key+'.pcd'), timeout=0)
            with mod.open_map(Path(tmp), key) as stream:
                self.assertEqual(stream.read(), raw)
            (Path(tmp)/(key+'.pcd')).write_bytes(raw[:-1])
            with self.assertRaisesRegex(ValueError, "校验失败"):
                mod.open_map(Path(tmp), key)

    def test_preview_choice_reaches_capture_without_disabling_mapping(self):
        board = load_slam()
        mod = load('workstation/mapping/capture/as2_slam.py')
        with TemporaryDirectory() as tmp, chdir(tmp), patch.object(board, 'LATEST', Path('latest.json')):
            Path('logs').mkdir()
            for enabled in (True, False):
                conn = Mock(is_connected=True, source='wifi')
                with patch.object(mod, 'Thread'):
                    session = mod.SlamSession(conn, lambda: False)
                adapter = board.Adapter(lambda msg: session.receive({'data':msg}))
                adapter.report(True)
                self.assertTrue(session.action('status')['cleanupOptions'])
                session.action('start', cleanPreview=enabled)
                with patch.object(board.subprocess, 'Popen') as launch:
                    launch.return_value.poll.return_value = None
                    adapter.command(conn.publish.call_args.args[1])
                    self.assertEqual(launch.call_args.args[0][-2:], ['1',str(int(enabled))])
                adapter.marker.unlink()
                session.close()

    def test_wireless_session_reuses_connection_and_requires_fresh_state(self):
        mod = load('workstation/mapping/capture/as2_slam.py')
        conn = Mock(is_connected=True, source='wifi')
        with patch.object(mod, "Thread"):
            session = mod.SlamSession(conn, lambda: False)
        self.addCleanup(session.close)
        for state in (dict(phase="idle", nonce=1234567890123456), dict(phase="synced", nonce="0"*16)):
            session.receive({"data": "AS2MAP " + json.dumps(state)})
            self.assertEqual(session.action("status")["phase"], "offline")
        with self.assertRaises(ValueError):
            session.action("start")
        session.receive({"data": "AS2MAP " + json.dumps(dict(phase="idle", nonce="0"*16, captureOptions=True))})
        with self.assertRaisesRegex(ValueError, "实时建图"):
            session.action("start")
        for phase, action, nonce in [("idle", "start", "0"*16), ("recording", "stop", "1"*16)]:
            state = json.dumps(dict(phase=phase, nonce=nonce, liveMapping=True, captureOptions=True))
            session.receive({"data": {"data": "AS2MAP " + state}})
            self.assertNotIn("nonce", session.action("status"))
            session.action(action)
            conn.publish.assert_called_with("rt/uslam/client_command", f"as2map/{action}/{nonce}")
            with self.assertRaises(ValueError):
                session.action(action)
        conn.source = "ethernet"
        session.send("status")
        conn.publish.assert_called_with("rt/uslam/client_command", "as2map/status")
        with patch.object(mod, "monotonic", return_value=session.last[0] + 9):
            self.assertEqual(session.action("status")["phase"], "offline")
            with self.assertRaises(ValueError):
                session.action("stop")
        self.assertEqual(conn.publish.call_count, 3)

    def test_ros_node_releases_graph_on_failure(self):
        profile = load('onboard/data/profile_as2.py')
        ros = Mock()
        with patch.dict(sys.modules, rclpy=ros):
            with self.assertRaisesRegex(RuntimeError, "recording"):
                with profile.ros_node("test") as node:
                    raise RuntimeError("recording")
        node.destroy_node.assert_called_once_with()
        ros.shutdown.assert_called_once_with()


    def test_link_loss_requires_heartbeat_and_respects_cancel(self):
        arm = load('onboard/data/arm.py')
        for beats, expect in [([], False), (['beat']*4, True), (['beat']*4+['cancel'], False)]:
            now = [0]
            path = SimpleNamespace(
                stat=lambda: SimpleNamespace(st_size=min(len(beats), int(now[0]))),
                read_text=lambda: '\n'.join(beats))
            result = arm.wait_for_loss(path, lambda: now[0], lambda dt: now.__setitem__(0,now[0]+dt))
            self.assertEqual(result, expect, beats)

    def test_rosbag2_record_progress_and_stop(self):
        slam = load_slam()
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)/'record-123456789abc'
            folder.mkdir()
            state = folder.with_suffix('.json')
            cloud, imu = slam.profile_as2.TOPICS
            topics = [(4, imu, 'sensor_msgs/msg/Imu'), (7, cloud, 'sensor_msgs/msg/PointCloud2')]
            with bag_db(folder/(folder.name+'_0.db3'), topics) as db:
                db.execute('INSERT INTO messages(topic_id) VALUES(4),(7),(4)')
                progress = []
                def step(_):
                    row = json.loads(state.read_text())
                    progress.append((row['frames'],row['imu']))
                    if len(progress) == 1:
                        db.execute('INSERT INTO messages(topic_id) VALUES(7),(4)')
                    else:
                        state.with_suffix('.stop').touch()
                proc = Mock(returncode=2)
                proc.poll.return_value = None
                with patch.object(slam.subprocess, 'Popen', return_value=proc) as start, \
                        patch.object(slam.time, 'sleep', side_effect=step), \
                        patch.object(slam.shutil, 'disk_usage', return_value=SimpleNamespace(free=10**10)):
                    slam.record(folder, state)
                self.assertEqual(progress, [(1, 2), (2, 3)])
                self.assertEqual(start.call_args.args[0], ['ros2','bag','record','-s','sqlite3',
                    '--qos-profile-overrides-path', ROOT/'onboard/data/sensors.yaml','-o',folder,cloud,imu])
                proc.send_signal.assert_called_once_with(signal.SIGINT)
                proc.wait.assert_called_once_with(timeout=15)

    def test_rosbag2_early_exit_and_timeout(self):
        slam = load_slam()
        with patch.object(slam.subprocess,'Popen') as start, patch.object(slam,'LIMIT',0), \
                patch.object(slam.shutil,'disk_usage',return_value=SimpleNamespace(free=10**10)):
            proc = start.return_value
            proc.poll.return_value = 2
            with self.assertRaisesRegex(RuntimeError,'early'):
                slam.record(Path('unused'), Path('unused.json'))
            proc.poll.return_value = None
            proc.wait.side_effect = [subprocess.TimeoutExpired('ros2',15), 1]
            with self.assertRaisesRegex(RuntimeError,'finish closing'):
                slam.record(Path('unused'), Path('unused.json'))
            proc.kill.assert_called_once()


    def test_stream_clocks_and_rollback(self):
        mod = load('onboard/data/profile_as2.py')
        seen = {}
        mod.observe(seen, 'cloud', 10, 80, 100)
        mod.observe(seen, 'cloud', 100000010, 1200000080, 100)
        row = seen['cloud']
        mod.finish_stream(row)
        self.assertEqual(row['device_hz'], 10)
        self.assertEqual(row['payload_bytes'], 200)
        self.assertEqual(row['elapsed_difference_s'], 1.1)
        self.assertEqual(row['first_plus_one_s'], 1.2)
        mod.observe(seen, 'cloud', 10, 1300000080, 100)
        mod.finish_stream(row)
        self.assertIsNone(row['elapsed_difference_s'])
        self.assertIsNone(row['first_plus_one_s'])


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.deploy = load('scripts/deployment/deploy-as2.py')
        self.deploy.password_input = Mock(return_value=None)
        self.deploy.subprocess = Mock(spec=subprocess)
        self.run_process = self.deploy.subprocess.run

    def cli(self, *args):
        with patch.object(sys, 'argv', ['deploy', *args]):
            self.deploy.main()

    def test_reject_unsafe_arguments_before_ssh(self):
        with patch.object(self.deploy, 'remote') as send, patch('sys.stderr'):
            for value in ['500', '-1']:
                with self.subTest(seconds=value), self.assertRaises(SystemExit):
                    self.cli('record', '--seconds', value)
            send.assert_not_called()
            self.run_process.assert_not_called()

    def test_ssh_prefers_existing_ethernet_and_does_not_configure_it(self):
        resolve = self.deploy.subprocess.check_output
        resolve.side_effect = ['', '192.168.123.47\n']
        with self.assertRaises(SystemExit):
            self.deploy.remote('uname -m')
        self.run_process.assert_not_called()
        self.deploy.remote('uname -m')
        self.assertIn('-ResolveOnly', resolve.call_args.args[0])
        command = self.run_process.call_args.args[0]
        self.assertIn('BindAddress=192.168.123.47', command)
        self.assertIn('StrictHostKeyChecking=yes', command)

    def test_slam_bootstrap_pins_the_orin_key_on_either_address(self):
        self.deploy.wired_bind = Mock(return_value=['-o', 'BindAddress=192.168.123.99'])
        self.deploy.subprocess.check_output.return_value = '192.168.3.99'
        for dhcp, target in [(True, '192.168.3.4'), (False, '192.168.123.18')]:
            with self.subTest(dhcp=dhcp):
                self.deploy.prepare_slam(dhcp)
                args = self.run_process.call_args.args[0]
                for option in ('StrictHostKeyChecking=yes', 'HostKeyAlias=192.168.123.18',
                               'HostName='+target, 'BatchMode=yes'):
                    self.assertIn(option, args)
                self.assertIn('-tt', args)
                self.assertIsNone(self.run_process.call_args.kwargs['input'])

    def test_sudo_input_is_never_in_commands_or_read_only_checks(self):
        self.deploy.wired_bind = Mock(return_value=['-o', 'BindAddress=192.168.123.99'])
        self.deploy.password_input.return_value = b'example-$-secret\n'
        self.cli('verify-slam')
        self.deploy.password_input.assert_not_called()
        self.cli('prepare-slam')
        args, kwargs = self.run_process.call_args
        command = args[0]
        self.assertIn('-T', command)
        self.assertNotIn('-tt', command)
        self.assertIn('HostKeyAlias=192.168.123.18', command)
        self.assertIn('sudo -S', command[-1])
        self.assertIn('exec </dev/null', command[-1])
        self.assertNotIn('example-$-secret', str(command))
        self.assertEqual(kwargs['input'], self.deploy.password_input.return_value)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows DPAPI')
    def test_encrypted_sudo_setting_round_trip(self):
        credentials = load('scripts/deployment/orin_sudo.py')
        with TemporaryDirectory() as tmp:
            env = Path(tmp) / '.env'
            env.write_text('UNITREE_AES_KEY=dummy\n', encoding='utf8')
            credentials.ENV_FILE = env
            self.assertIsNone(credentials.password_input())
            first = 'test-密码-$-#-example'
            with patch.object(credentials, 'getpass', return_value=first), \
                    patch.object(sys, 'argv', ['orin_sudo.py']), \
                    patch.object(sys.stdin, 'isatty', return_value=True), \
                    patch.object(sys.stderr, 'isatty', return_value=True), patch('builtins.print'):
                credentials.configure()
            saved = env.read_text(encoding='utf8')
            self.assertNotIn(first, saved)
            self.assertIn('UNITREE_AES_KEY=dummy', saved)
            self.assertEqual(credentials.password_input(), (first + '\n').encode())
            env.write_text(credentials.KEY+'=invalid\n', encoding='utf8')
            with self.assertRaises(SystemExit):
                credentials.password_input()

    def test_storage_install_pairs_over_pinned_ssh_before_start(self):
        self.deploy.subprocess.check_output.return_value = b"x"*32
        with TemporaryDirectory() as root, patch.object(Path, "home", return_value=Path(root)), \
                patch.object(self.deploy, "remote") as remote, patch.object(self.deploy, "wired_bind", return_value=[]):
            self.cli("install-storage")
            self.assertEqual((Path(root)/".config/as2/storage.key").read_bytes(), b"x"*32)
            self.assertIn("StrictHostKeyChecking=yes", self.deploy.subprocess.check_output.call_args.args[0])
            verify, activate = [c.args[0] for c in remote.call_args_list[-2:]]
            for name in ("storage_wire.py", "as2_storage_remote.py", "storage_service.py", "as2-storage.service"):
                self.assertIn("  "+name+"\n", verify)
            self.assertIn("bash env.sh storage-check", verify)
            self.assertIn("systemctl --user restart as2-storage.service", activate)

    def test_slam_installer_verifies_native_files_before_activation(self):
        self.deploy.wired_bind = Mock(return_value=[])
        with patch.object(self.deploy, 'remote') as remote, patch.object(self.deploy, 'terminal') as terminal:
            self.cli('install-slam')
        self.run_process.assert_called_once()
        self.assertIn('StrictHostKeyChecking=yes', self.run_process.call_args.args[0])
        preflight, verify, confirm = [c.args[0] for c in remote.call_args_list]
        self.assertIn("mark finish 0", confirm)
        activate = terminal.call_args.args[0]
        self.assertTrue(terminal.call_args.kwargs['sudo'])
        self.assertIn('command -v systemctl', preflight)
        self.assertIn('sha256sum -c', verify)
        for name in ('activate-slam.sh', 'as2-onboard.service', 'env.sh', 'slam.py', 'sensors.yaml', 'fastlio.yaml', 'lio_session.py', 'live_mapping.py', 'preview.py',
                     'registered_survey.py', 'visual_survey.py', 'as2-front-720p.json', 'camera_clock.cpp', 'camera_clock.py',
                     'rtab_survey.py', 'memory.py', 'lio_map.py', 'grid.py', 'direction.py',
                     'memory_worker.cpp', 'static_cloud.py', 'CMakeLists.txt'):
            self.assertIn('  '+name+'\n', verify)
        self.assertIn('bash env.sh slam-check', verify)
        self.assertIn('exec bash activate-slam.sh', activate)

    def test_changed_fastlio_config_cannot_be_uploaded(self):
        self.assertIn('mapping/fastlio/fastlio.yaml', self.deploy.FILES)
        with patch.object(self.deploy.json, 'loads', return_value={'fastlio_sha256': 'changed'}):
            with self.assertRaisesRegex(ValueError, 'FAST-LIO'):
                self.deploy.upload([ROOT/'onboard/mapping/fastlio/fastlio.yaml'], 'release')
        self.run_process.assert_not_called()

    def test_upload_allowlist(self):
        self.assertIn('StrictHostKeyChecking=yes',self.deploy.SSH)
        self.assertIn('BatchMode=yes',self.deploy.SSH)
        for name in self.deploy.FILES:
            path = ROOT/'onboard'/name
            self.assertTrue(path.is_file() and not path.is_symlink())
            self.assertIn(path.suffix,('.py','.sh','.yaml','.cpp'))


    def test_record_is_bounded(self):
        with patch.object(self.deploy, 'remote') as send:
            self.cli('record', '--seconds', '40')
            send.assert_called_once_with('cd ~/as2_platform\nbash current/env.sh record 40')
