"""Map transfer tests run without ROS, sockets, SDK or a simulator."""
import sys
from unittest.mock import Mock, patch
import base64
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

board = Path(__file__).resolve().parents[2] / 'onboard'
sys.path.extend([str(board / "lifecycle"), str(board / 'navigation/stack'), str(board / 'mapping/localization'), str(board / 'perception/lidar')])
import nav_stack as stack_module

import nav_launch
import signal
import nav_runtime as m


class Runtime:
    def __init__(self): self.phase, self.closed = 'localizing', False
    def tick(self): return dict(phase=self.phase, error='')
    def close(self): self.closed = True


class MapRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.launched = []
        def launch(folder, map_id):
            runtime = Runtime()
            self.launched.append((folder,map_id,runtime))
            return runtime
        self.state = Path(self.folder.name)/"session"
        self.manager = m.MapRuntime(self.folder.name, launch, self.state)
        self.addCleanup(self.manager.close)
        self.map = 'a'*32
    def bundle(self, map_id=None, **update):
        key = map_id or self.map
        grid = dict(width=2,height=2,resolution=.05,origin=[-1,2,.1],
                    pixels=base64.b64encode(bytes([0,254,205,100])).decode())
        grid.update(update)
        return json.dumps(dict(mapId=key,grid=grid)).encode()
    def begin(self, payload=None, key=None):
        key = key or self.map
        payload = payload or self.bundle(key)
        begin=dict(op='map_begin',mapId=key,size=len(payload),sha=hashlib.sha256(payload).hexdigest())
        self.manager.command(begin)
        return payload,begin
    def chunk(self, raw, offset=0, key=None):
        return self.manager.command(dict(op='map_chunk',mapId=key or self.map,offset=offset,
                     data=base64.b64encode(raw).decode()))
    def commit(self, key=None):
        self.manager.command(dict(op='map_commit',mapId=key or self.map))
        return self.settle()
    def settle(self):
        while self.manager._job:
            _, future = self.manager._job
            future.exception(timeout=5)
            self.manager.tick()
        return self.manager.snapshot()
    def loaded(self):
        payload,_=self.begin()
        self.chunk(payload)
        self.commit()
        self.launched[-1][2].phase='ready'
        self.assertEqual(self.manager.tick()['mapId'],self.map)
    def test_flip_dimensions_origin_and_only_ready_marks_active(self):
        raw,_ = self.begin()
        self.chunk(raw)
        s = self.commit()
        self.assertIsNone(s['mapId'])
        self.assertEqual(s['phase'],'localizing')
        folder = self.launched[0][0]
        self.assertEqual((folder/'map.pgm').read_bytes(),b'P5\n2 2\n255\n'+bytes([205,100,0,254]))
        cfg=json.loads((folder/'map.yaml').read_text())
        self.assertEqual(cfg['origin'],[-1,2,.1])
        self.assertEqual(cfg['resolution'],.05)
        self.assertGreater(205/255, cfg['free_thresh'])
        self.launched[0][2].phase='ready'
        self.assertEqual(self.manager.tick()['mapId'],self.map)
        self.commit()
        self.assertEqual(len(self.launched),1)
    def test_begin_chunk_retries_and_order(self):
        raw,begin=self.begin()
        self.chunk(raw[:11])
        self.manager.command(begin)
        self.chunk(raw[:11])
        self.assertEqual(self.manager.snapshot()['upload']['nextOffset'],11)
        for data,offset in [(b'bad',0),(raw[15:],15)]:
            with self.assertRaises(ValueError):self.chunk(data,offset)
        with self.assertRaises(ValueError):self.commit()
        self.chunk(raw[11:],11)
        self.commit()
        self.assertEqual(len(self.launched),1)
    def test_failed_transfer_keeps_previous_map_and_runtime(self):
        self.loaded()
        previous=self.launched[0][2]
        other='b'*32
        raw,_=self.begin(key=other)
        self.chunk(b'x'*len(raw),key=other)
        self.assertEqual(self.manager.snapshot()['phase'], 'ready')
        with self.assertRaisesRegex(ValueError,'摘要'):self.commit(other)
        self.assertFalse(self.manager.transferring)
        self.assertFalse(previous.closed)
        self.assertEqual(self.manager.tick()['mapId'],self.map)
        self.assertTrue((Path(self.folder.name)/self.map/'map.pgm').exists())
    def test_switch_and_reload_stop_previous_before_launch(self):
        self.loaded()
        other = 'b'*32
        raw, _ = self.begin(key=other)
        with self.assertRaises(ValueError):
            self.manager.reload()
        self.chunk(raw, key=other)
        launch = self.manager.launcher

        def replace(folder, map_id):
            self.assertTrue(self.launched[-1][2].closed)
            self.assertIsNone(self.manager.active_map_id)
            self.assertEqual(folder, Path(self.folder.name)/other)
            return launch(folder, map_id)

        self.manager.launcher = replace
        self.assertEqual(self.commit(other)['phase'], 'localizing')
        self.assertIsNone(self.manager.active_map_id)
        self.launched[-1][2].phase = 'ready'
        self.assertEqual(self.manager.tick()['mapId'], other)
        self.manager.reload()
        self.settle()
        self.assertIsNone(self.manager.active_map_id)
        self.assertEqual([key for _, key, _ in self.launched], [self.map, other, other])

    def test_retry_uses_committed_intent_after_failed_launch(self):
        self.loaded()
        other = 'b'*32
        raw, _ = self.begin(key=other)
        self.chunk(raw, key=other)
        with patch.object(self.manager, 'launcher', side_effect=OSError('missing')):
            state = self.commit(other)
            self.assertIn('missing', state['error'])
            self.assertEqual(state['desiredMap']['id'], other)
            self.assertIsNone(state['mapId'])
            self.assertEqual(state['runtime']['phase'], 'error')
        self.manager.retry()
        self.settle()
        self.assertEqual(self.launched[-1][1], other)

    def test_bridge_relaunch_restores_intent_but_not_runtime_or_upload(self):
        self.loaded()
        original = self.manager.snapshot()
        self.begin(key='b'*32)
        self.manager.close(preserve=True)
        self.manager = m.MapRuntime(self.folder.name, self.manager.launcher, self.state)
        self.addCleanup(self.manager.close)
        self.manager.restore()
        state = self.settle()
        self.assertEqual(state['desiredMap'], original['desiredMap'])
        self.assertNotEqual(state['runtimeId'], original['runtimeId'])
        self.assertIsNone(state['upload'])
        self.assertIsNone(state['mapId'])
        self.manager.unload()
        self.settle()
        self.manager.restore()
        self.assertIsNone(self.manager.desired_map)

    def test_restore_rejects_damaged_grid_and_discards_only_staging(self):
        self.loaded()
        self.manager.close(preserve=True)
        root = Path(self.folder.name)
        (root / self.map / 'map.pgm').write_bytes(b'incomplete')
        stage = root / ('.upload-' + 'a'*16)
        stage.mkdir()
        self.manager = m.MapRuntime(root, self.manager.launcher, self.state)
        self.manager.restore()
        self.assertIn('map.pgm', self.settle()['error'])
        self.manager.close()
        self.assertEqual(len(self.launched), 1)
        self.assertFalse(stage.exists())
        self.assertTrue((root / self.map / 'bundle.json').is_file())

    def test_failed_cleanup_blocks_replacement_publishers(self):
        self.loaded()
        self.manager.runtime.close = Mock(side_effect=OSError('old TF publisher'))
        self.manager.reload()
        self.assertIn('old TF publisher', self.settle()['error'])
        self.manager.retry()
        self.assertIn('old TF publisher', self.settle()['error'])
        self.assertEqual(len(self.launched), 1)

    def test_unload_supersedes_unpublished_commit(self):
        raw, _ = self.begin()
        self.chunk(raw)
        pending = self.manager.prepare(dict(op='map_commit', mapId=self.map))
        self.manager.unload()
        with self.assertRaises(ValueError):
            self.manager.finish(pending)
        self.assertIsNone(self.settle()['desiredMap'])
        self.assertFalse(self.launched)

    def test_unload_reaps_late_launch_without_publishing_it(self):
        from threading import Event
        started, release = Event(), Event()
        launch = self.manager.launcher
        def delayed(folder, key):
            started.set()
            release.wait(timeout=5)
            return launch(folder, key)
        self.manager.launcher = delayed
        raw, _ = self.begin()
        self.chunk(raw)
        self.manager.command(dict(op='map_commit', mapId=self.map))
        self.assertTrue(started.wait(timeout=5))
        self.manager.unload()
        self.assertIsNone(self.manager.snapshot()['desiredMap'])
        release.set()
        self.assertEqual(self.settle()['phase'], 'idle')
        self.assertTrue(self.launched[-1][2].closed)

    def test_invalid_grid_never_launches_or_replaces(self):
        for changes in [dict(width=-1),dict(height=True),dict(resolution=0),dict(origin=[0,0,float('nan')]),dict(pixels='AA==')]:
            raw,_=self.begin(self.bundle(**changes))
            self.chunk(raw)
            with self.assertRaises(ValueError):self.commit()
        self.assertEqual(self.launched,[])
    def test_same_identity_cannot_replace_different_map(self):
        self.loaded()
        raw,_=self.begin(self.bundle(origin=[9,9,0]))
        self.chunk(raw)
        with self.assertRaisesRegex(ValueError,'不同内容'):self.commit()
        self.assertFalse(self.launched[0][2].closed)
    def test_path_escape_and_launch_failure_are_explicit(self):
        with self.assertRaises(ValueError): self.begin(key='../map')
        for key in ['a'*32,'b'*64,'pcd-'+'c'*64]:self.assertEqual(m.identity(key),key)
        raw,_=self.begin()
        self.chunk(raw)
        def fail(*args):raise OSError('Nav2 missing')
        self.manager.launcher=fail
        self.assertIn('Nav2 missing', self.commit()['error'])
        self.assertEqual(self.manager.snapshot()['phase'],'error')
        self.assertIsNone(self.manager.tick()['mapId'])
        self.assertTrue((Path(self.folder.name)/self.map/'map.pgm').exists())
    def test_failed_localization_invalidates_active_identity(self):
        self.loaded()
        self.launched[0][2].phase='localizing'
        self.assertEqual(self.manager.snapshot()['mapId'], self.map)
        self.assertIsNone(self.manager.tick()['mapId'])


class StackTests(unittest.TestCase):
    def test_smoother_is_the_final_velocity_publisher(self):
        for name in ('controller_server', 'behavior_server'):
            self.assertEqual(stack_module.REMAPS[name], [('cmd_vel', 'cmd_vel_nav')])
        self.assertEqual(stack_module.REMAPS['velocity_smoother'],
                         [('cmd_vel', 'cmd_vel_nav'), ('cmd_vel_smoothed', 'cmd_vel')])

    def test_native_requires_active_lifecycles_and_action_server(self):
        launcher = Mock(remappings={})
        client = launcher.node.create_client.return_value
        client.service_is_ready.return_value = True
        state = client.call_async.return_value.result.return_value.current_state
        state.id = 2
        with TemporaryDirectory() as folder, patch.dict(sys.modules, {'lifecycle_msgs.srv': Mock()}):
            runtime = nav_launch.NativeRuntime(launcher, folder, {}, [])
            self.addCleanup(runtime.close)
            self.assertEqual(runtime.snapshot()['phase'], 'localizing')
            self.assertEqual(runtime.snapshot()['phase'], 'localizing')
            state.id = 3
            launcher.client.server_is_ready.return_value = False
            self.assertEqual(runtime.snapshot()['phase'], 'localizing')
            launcher.client.server_is_ready.return_value = True
            self.assertEqual(runtime.snapshot()['phase'], 'ready')
            client.service_is_ready.return_value = False
            self.assertEqual(runtime.snapshot()['phase'], 'localizing')
            runtime.close()
            self.assertEqual(launcher.node.destroy_client.call_count, len(nav_launch.MANAGED))

    def test_native_shutdown_signals_only_direct_children_and_reaps_timeout(self):
        with TemporaryDirectory() as folder, patch.object(stack_module.subprocess, 'Popen') as spawn:
            processes = stack_module.Processes(folder)
            processes.start('map_server', ['map_server'])
            child = spawn.return_value
            child.poll.return_value = None
            child.wait.side_effect = [stack_module.subprocess.TimeoutExpired('map_server', 5), 0]
            processes.close()
            processes.close()
            child.send_signal.assert_called_once()
            child.kill.assert_called_once()
            self.assertEqual(child.wait.call_count, 2)

    def test_missing_mount_remains_unready_and_shutdown_scopes_children(self):
        with TemporaryDirectory() as folder:
            root=Path(folder);release=root/'release';release.mkdir();maps=root/'map';maps.mkdir()
            (root/'lib').mkdir();(root/'lib/libgomp.so.1').touch();(release/'nav_drive.py').touch()
            calls=[]
            def popen(args,**kwargs):
                child=Mock(pid=1234+len(calls));child.poll.return_value=None
                calls.append((args,kwargs,child));return child
            native=Mock();native.snapshot.return_value={'phase':'ready','error':''}
            nav=Mock(return_value=native)
            with patch.dict('os.environ',{'AS2_HOME':str(root/'home'),'AS2_NAV_PREFIX':str(root)},clear=True),patch.object(stack_module,'RELEASE',release),patch.object(stack_module.subprocess,'Popen',popen),patch.object(stack_module.os,'killpg',create=True) as kill:
                stack=stack_module.Stack(nav,maps,'map-a')
                self.assertNotIn('odometryFilter',stack.tick())
                commands=[r[0] for r in calls]
                self.assertEqual([c[-1] for c in commands[:2]],['clock','lio'])
                self.assertFalse(any(str(release/'nav_sensors.py') in c for c in commands))
                self.assertFalse(any('as2_ekf' in str(c) for c in commands))
                self.assertEqual(commands[-1][-1],'drive')
                localized=next(row for row in calls if str(release/'nav_localization.py') in row[0])
                self.assertEqual(localized[1]['env']['LD_PRELOAD'],str(root/'lib/libgomp.so.1'))
                for row in calls:
                    if row is not localized:self.assertNotIn('LD_PRELOAD',row[1]['env'])
                    self.assertTrue(row[1]['start_new_session'])
                state=stack.tick();self.assertEqual(state['phase'],'localizing')
                self.assertTrue(any('BASE_FROM_BODY' in r for r in state['requirements']))
                calls[0][2].poll.return_value=7
                self.assertEqual(stack.tick()['phase'],'error')
                self.assertIn('sensor_clock',stack.tick()['error'])
                stack.close();stack.close()
                self.assertEqual([call.args[0] for call in kill.call_args_list if call.args[1] == signal.SIGINT],
                                 [row[2].pid for row in reversed(calls)])
                native.close.assert_not_called()
                nav.assert_not_called()
    def test_factory_pose_is_the_only_ekf_input(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root/'lib').mkdir()
            (root/'lib/libgomp.so.1').touch()
            env = dict(AS2_HOME=folder, AS2_NAV_PREFIX=folder, AS2_NAV_ODOMETRY='robot_pose',
                       AS2_NAV_BASE_FROM_BODY='[0.3,0,0.4,0,0,0,1]')
            with (patch.dict('os.environ', env, clear=True), patch.object(stack_module, 'RELEASE', root),
                  patch.object(stack_module.Processes, 'start') as start):
                stack = stack_module.Stack(Mock(), root, 'map-a')
                commands = {call.args[0]: call.args[1] for call in start.call_args_list}
                self.assertEqual(set(commands), {'as2_ekf', 'nav_factory', 'nav_localization', 'nav_perception'})
                self.assertEqual(stack.tick()['odometryFilter'], 'EKF')
                self.assertIn('/as2_nav/lio_odom:=/as2_nav/factory_odom', commands['as2_ekf'])
                self.assertIn('frequency:=50.0', commands['as2_ekf'])
                stack.close()

    def test_child_exit_is_error_and_native_creation_failure_reaps(self):
        with TemporaryDirectory() as folder:
            root=Path(folder);(root/'lib').mkdir();(root/'lib/libgomp.so.1').touch()
            children=[]
            def popen(*args,**kwargs):
                child=Mock(pid=1234+len(children));child.poll.return_value=None;children.append(child);return child
            with patch.dict('os.environ',{'AS2_HOME':str(root/'home'),'AS2_NAV_PREFIX':str(root)},clear=True),patch.object(stack_module,'RELEASE',root),patch.object(stack_module.subprocess,'Popen',popen),patch.object(stack_module.os,'killpg',create=True) as kill:
                nav=Mock(side_effect=RuntimeError('native deps absent'))
                stack=stack_module.Stack(nav,root,'map-a')
                nav.assert_not_called()
                nav.localization={'mapId':'map-a','localized':True}
                with patch.object(stack_module,'frame_available',return_value=True):
                    stack.tick()
                    self.assertIsInstance(stack.job.exception(),RuntimeError)
                    result=stack.tick()
                    self.assertEqual(result['phase'],'error')
                    self.assertIn('native deps',result['error'])
                    self.assertEqual(stack.tick()['phase'],'error')
                nav.assert_called_once()
                stack.close()
                self.assertEqual(sum(c.args[1] == signal.SIGINT for c in kill.call_args_list),len(children))
                for child in children:child.wait.assert_called_once()

    def test_scan_fault_replaces_control_path_without_losing_position_or_replaying_goals(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            (root/'lib').mkdir()
            (root/'lib/libgomp.so.1').touch()
            (root/'nav_drive.py').touch()
            (root/'libas2_layer.so').touch()
            (root/'libas2_scan.so').touch()
            (root/'planner.yaml').write_text('scan_planner_node: {ros__parameters: {}}')
            (root/'controllers.yaml').write_text('closed_loop_controller: {ros__parameters: {finish_dist: 0.15}}')
            env = dict(AS2_HOME=folder, HOME=folder, ROS_DOMAIN_ID='7', AS2_NAV_PREFIX=folder, AS2_NAV_ODOMETRY='robot_pose',
                       CYCLONEDDS_URI='private-loopback', LD_PRELOAD='unrelated.so',
                       AS2_NAV_RECOVERY='1', AS2_NAV_BASE_FROM_BODY='[0,0,0,0,0,0,1]')
            children = []
            def spawn(*args, **kwargs):
                child = Mock(pid=1200+len(children))
                children.append(child)
                child.poll.return_value = None
                return child
            nav = Mock()
            nodes = ('scan_planner_node', 'closed_loop_controller')
            nav.node.count_publishers.return_value = 1
            nav.return_value.transform_tolerance = .55
            nav.node.get_clock.return_value.now.return_value.nanoseconds = 10**9
            nav.return_value.snapshot.return_value = dict(phase='ready', error='')
            with (patch.dict('os.environ', env, clear=True),
                  patch.dict(sys.modules, {'nav_accumulated': Mock()}) as modules,
                  patch.object(stack_module, 'RELEASE', root),
                  patch.object(stack_module.subprocess, 'Popen', spawn),
                  patch.object(stack_module.os, 'killpg', create=True),
                  patch.object(stack_module, 'frame_available', return_value=True)):
                modules['nav_accumulated'].Accumulation.return_value.error = ''
                modules['nav_accumulated'].Accumulation.return_value.processes.failure.return_value = ''
                stack = stack_module.Stack(nav, root, 'map-a')
                try:
                    for name in nodes:
                        args, environment, options = stack.commands[name]
                        self.assertEqual(options['cwd'], root)
                        self.assertEqual(environment['ROS_DOMAIN_ID'], '7')
                        self.assertEqual(args[0], str(root/name))
                        self.assertEqual(environment['LD_LIBRARY_PATH'], f'{root}:{root}/lib')
                        self.assertEqual(environment['CYCLONEDDS_URI'], 'private-loopback')
                        self.assertNotIn('LD_PRELOAD', environment)
                        self.assertEqual(args[-1], '__ns:=/as2_scan')
                    self.assertEqual(stack.commands['nav_perception'][1]['AS2_SCAN_SUPERVISED'], '1')
                    old = dict(stack.processes.children)
                    nav.localization = dict(processId=old['nav_localization'].pid, mapId='map-a', localized=True)
                    nav.driver = dict(processId=old['nav_driver'].pid, enabled=False)
                    nav.perception = dict(processId=old['nav_perception'].pid, frames=1, scanStamp=11)
                    nav.fused_ns = 10**9
                    stack.tick()
                    stack.job.result()
                    self.assertEqual(stack.tick()['phase'], 'ready')
                    old['scan_planner_node'].poll.return_value = -11
                    self.assertEqual(stack.snapshot()['phase'], 'ready')
                    report = stack.tick()
                    self.assertEqual(report['lastFault']['code'], -11)
                    self.assertTrue(report['localization']['localized'])
                    self.assertIsNone(stack.job)
                    self.assertEqual(stack.tick()['faultId'], report['faultId'])
                    stack.job.result()
                    new = dict(stack.processes.children)
                    for name in ('nav_perception', 'nav_localization', 'nav_factory', 'as2_ekf'):
                        self.assertIs(old[name],new[name])
                    for name in ('scan_planner_node', 'closed_loop_controller', 'nav_driver'):
                        self.assertIsNot(old[name],new[name])
                    stack.tick()
                    stack.job.result()
                    self.assertEqual(stack.tick()['phase'], 'recovering')
                    nav.driver = dict(processId=new['nav_driver'].pid, enabled=False)
                    self.assertEqual(stack.tick()['phase'], 'recovering')
                    nav.perception['scanStamp'] = 12
                    nav.fused_ns = 1
                    self.assertEqual(stack.tick()['phase'], 'recovering')
                    nav.fused_ns = 10**9
                    self.assertEqual(stack.tick()['phase'], 'ready')
                    new['nav_localization'].poll.return_value = 1
                    self.assertFalse(stack.tick()['localization'].get('localized'))
                    stack.tick()
                    stack.job.result()
                    dict(stack.processes.children)['nav_localization'].poll.return_value = 1
                    self.assertEqual(stack.tick()['phase'], 'error')
                    self.assertIsNone(stack.job)
                finally:
                    stack.close()

    def test_native_starts_once_after_matching_localization_and_real_frame(self):
        with TemporaryDirectory() as folder:
            root=Path(folder);(root/'lib').mkdir();(root/'lib/libgomp.so.1').touch();(root/'nav_drive.py').touch()
            child=Mock(pid=1234);child.poll.return_value=None
            native=Mock();native.snapshot.return_value={'phase':'ready','error':'','lifecycles':{'map_server':3}}
            nav=Mock(return_value=native)
            with patch.dict('os.environ',{'AS2_HOME':str(root/'home'),'AS2_NAV_PREFIX':str(root)},clear=True),patch.object(stack_module,'RELEASE',root),patch.object(stack_module.subprocess,'Popen',return_value=child),patch.object(stack_module.os,'killpg',create=True),patch.object(stack_module,'frame_available',return_value=False) as frame:
                stack_module.os.environ['AS2_NAV_BASE_FROM_BODY']='[0,0,0,0,0,0,1]'
                stack=stack_module.Stack(nav,root,'map-a')
                filters=[c for c in stack_module.subprocess.Popen.call_args_list
                         if str(c.args[0][0]).endswith('ekf_node')]
                self.assertEqual(len(filters),1)
                self.assertIn('odometry/filtered:=/odom',filters[0].args[0])
                self.assertIn(str(root/'ekf.yaml'),filters[0].args[0])
                self.assertNotIn('frequency:=50.0',filters[0].args[0])
                self.assertIn('nav-ekf-',filters[0].kwargs['env']['LD_LIBRARY_PATH'])
                for call in stack_module.subprocess.Popen.call_args_list:
                    if call is not filters[0]:
                        self.assertNotIn('LD_LIBRARY_PATH',call.kwargs['env'])
                self.assertEqual(stack.tick()['phase'],'localizing')
                nav.assert_not_called();frame.assert_not_called()
                nav.localization={'mapId':'wrong','localized':True,'sensorPose':[1,2,3]}
                self.assertEqual(stack.tick()['phase'],'localizing')
                frame.assert_not_called()
                nav.localization={'mapId':'map-a','localized':False,'error':'ambiguous candidates'}
                self.assertEqual(stack.tick()['localization']['error'],'ambiguous candidates')
                nav.assert_not_called()
                nav.localization={'mapId':'map-a','localized':True,'sensorPose':[1,2,3],'score':.8}
                self.assertEqual(stack.tick()['phase'],'localizing')
                nav.assert_not_called()
                frame.return_value=True
                stack.tick()
                stack.job.result()
                result=stack.tick()
                self.assertEqual(result['phase'],'ready')
                self.assertEqual(result['localization']['score'],.8)
                self.assertEqual(result['localization']['sensorPose'],[1,2,3])
                frame.return_value=False
                self.assertEqual(stack.tick()['phase'],'localizing')
                frame.return_value=True
                self.assertEqual(stack.tick()['phase'],'ready')
                nav.assert_called_once_with(root)
                stack.close();native.close.assert_called_once()


if __name__=='__main__':unittest.main()
