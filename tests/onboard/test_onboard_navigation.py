"""No ROS, network or motion. Native-action lifecycle contract for the bridge."""
from types import SimpleNamespace as NS
from onboard.communication import nav_boundary
from onboard.control import nav_drive
from onboard.navigation.mission import nav_diagnostics
from unittest.mock import Mock, patch
import sys
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from concurrent.futures import Future
import unittest

spec = importlib.util.spec_from_file_location('onboard_navigation', Path(__file__).parents[2]/'onboard/navigation/mission/navigation.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class DiagnosticsTests(unittest.TestCase):
    def test_stop_response_belongs_to_current_request(self):
        d = nav_diagnostics.MotionDiagnostics()
        d.authorization(NS(data=json.dumps(dict(enabled=False, stopToken='first', stopResponse=0))))
        def drive(token):
            return d.snapshot('paused', 'task', 'office', token)['motion']['drive']
        self.assertTrue(drive('first')['stopMatched'])
        self.assertEqual(drive('first')['stopResponse'], 0)
        self.assertNotIn('stopToken', drive('first'))
        for token in (None, 'second'):
            self.assertFalse(drive(token)['stopMatched'])
            self.assertIsNone(drive(token)['stopResponse'])

    def test_segments_and_authorization(self):
        d = nav_diagnostics.MotionDiagnostics()
        d.snapshot('starting', 'private', 'office')
        d.velocity('nav', d.start, .1, 0, 0)
        d.velocity('nav', d.start, 0, 0, 0)
        d.velocity('nav', d.start, float('nan'), 0, 0)
        d.authorization(NS(data=json.dumps(dict(enabled=True, taskid='private'))))
        live = d.snapshot('running', 'private', 'office')
        self.assertTrue(live['motion']['drive']['matched'])
        self.assertNotIn('private', json.dumps(live, allow_nan=False))
        self.assertIsNone(d.snapshot('starting', 'private', 'office')['lastMotion'])
        frozen = d.snapshot('paused', 'other', 'office')['lastMotion']
        self.assertFalse(frozen['drive']['matched'])
        self.assertEqual((frozen['nav']['count'], frozen['nav']['nonzero']), (2, 1))
        self.assertNotIn('output', frozen)
        self.assertNotIn('collision', frozen)
        before = d.start
        d.snapshot('running', 'private', 'office')
        d.velocity('published', before-1, .3, 0, 0)
        d.velocity('nav', d.start, .3, 0, 0)
        current = d.snapshot('running', 'private', 'office')
        self.assertIsNone(current['motion']['published'])
        self.assertEqual(current['motion']['nav']['count'], 1)
        self.assertEqual(current['lastMotion']['nav']['v'], [0, 0, 0])
        d.reset()
        cleared = d.snapshot('idle', None, 'new-map')
        self.assertIsNone(cleared['lastMotion'])

    def test_only_successful_move_publications(self):
        node, events = Mock(), []
        modules = {'unitree_api.msg': NS(Request=object, Response=object),
                   'nav_drive': nav_drive, 'nav_diagnostics': nav_diagnostics}
        with patch.dict(sys.modules, modules), patch.object(nav_drive, 'request'), \
                patch.object(nav_diagnostics, 'publication_observer', return_value=events.append):
            replies = []
            publish = nav_boundary.vendor(node, replies.append)
            publish([1003, {}, 1, False, 17])
            reply = node.create_subscription.call_args.args[2]
            identity = NS(api_id=1003, id=-1)
            response = NS(header=NS(identity=identity, status=NS(code=0)))
            reply(response)
            self.assertFalse(replies)
            identity.id = node.create_publisher.return_value.publish.call_args.args[0].header.identity.id
            reply(response)
            self.assertEqual(replies, [[17, 0]])
            values = dict(x=.1, y=0., z=0.)
            publish([1008, values, 0, True])
            node.create_publisher.return_value.publish.side_effect = RuntimeError
            with self.assertRaises(RuntimeError):
                publish([1008, values, 0, True])
            self.assertEqual(events, [values])

    @unittest.skipUnless(sys.platform.startswith('linux') and importlib.util.find_spec('geometry_msgs'),
                         'requires onboard ROS message definitions')
    def test_linux_telemetry_without_ros_graph(self):
        d, callbacks = nav_diagnostics.MotionDiagnostics(), {}
        self.addCleanup(d.close)
        def subscribe(cls, topic, cb, qos):
            callbacks[topic] = (cls, cb)
        d.attach(NS(create_subscription=subscribe))
        d.snapshot('running', 'id', 'office')
        for topic in ('/cmd_vel_nav', '/cmd_vel'):
            cls, receive = callbacks[topic]
            msg = cls()
            msg.twist.linear.x = .1
            receive(msg)
        record = nav_diagnostics.publication_observer()
        record(dict(x=.1, y=0., z=0.))
        motion = d.snapshot('running', 'id', 'office')['motion']
        for key in ('nav', 'smooth', 'published'):
            self.assertEqual(motion[key]['v'], [.1, 0., 0.])
        d.close()
        record(dict(x=.1, y=0., z=0.))


class Transport:
    free_heading = True
    def __init__(self): self.started, self.cancelled, self.path = [], [], []
    def pose(self): return [0., 0., .4]
    def ready(self): return True
    def start(self, goal, accepted, finished, feedback):
        self.path = []
        self.started.append((goal, finished))
        accepted(len(self.started))
    def cancel(self, handle, callback):
        self.cancelled.append(handle)
        callback(True)


class PatrolTests(unittest.TestCase):
    def setUp(self):
        self.transport, self.messages = Transport(), []
        self.map = 'map-a'
        self.p = module.Patrol(self.transport, self.messages.append, lambda:self.map)
    def command(self, op, **kw):
        key = str(len(self.messages))
        data = dict(id=key, epoch=self.p.epoch, op=op, **kw)
        self.p.command('as2nav/'+json.dumps(data))
        return data
    def start(self):
        return self.command('start', mapId=self.map, waypoints=[[1, 2, None], [3, 4, 0.]])
    def test_order_original_goals_and_duplicate(self):
        request = self.start()
        self.p.command('as2nav/'+json.dumps(request))
        self.assertEqual(len(self.transport.started), 1)
        self.transport.started[0][1]('')
        self.assertEqual(self.transport.started[1][0], [3, 4, 0.])
        self.transport.started[1][1]('')
        self.assertEqual((self.p.snapshot()['completed'], self.p.phase), (2, 'arrived'))
        self.command('return', mapId=self.map)
        self.assertEqual(self.transport.started[-1][0], [0., 0., .4])

    def test_finite_loops_append_home_only_after_last_loop(self):
        self.command('start', mapId=self.map, waypoints=[[1,2,None],[3,4,0.]], loops=2, returnPose=[0,0,0])
        expected = [[1,2,None],[3,4,0.],[1,2,None],[3,4,0.],[0.,0.,.4]]
        for index, point in enumerate(expected):
            self.assertEqual(self.transport.started[index][0], point)
            self.transport.started[index][1]('')
        self.assertEqual((self.p.snapshot()['completed'],self.p.phase),(5,'arrived'))

    def test_invalid_later_station_leaves_paused_route_resumable(self):
        self.start()
        self.transport.started[0][1]('')
        self.command('pause')
        self.transport.started[1][1]('cancelled')
        previous = self.p.snapshot()
        for point in ([1, 2], [False, 2, None], [1, 2, float('inf')]):
            self.command('start', mapId=self.map, waypoints=[[9, 9, 0], point], loops=3)
            state = self.p.snapshot()
            self.assertTrue(state['error'])
            for key in ('phase', 'waypoints', 'home', 'completed', 'total', 'loops'):
                self.assertEqual(state[key], previous[key])
        self.command('resume')
        self.assertEqual([goal for goal, _ in self.transport.started],
                         [[1, 2, None], [3, 4, 0.], [3, 4, 0.]])

    def test_rejected_replacement_preserves_drive_until_stop(self):
        sent = []
        gate = nav_drive.DriveGate(lambda *args: sent.append(args))
        self.p.drive = gate.control
        self.start()
        owner = gate.task
        self.assertIsNotNone(owner)
        self.command('return', mapId=self.map)
        self.start()
        self.assertEqual(gate.task, owner)
        self.command('stop')
        self.assertIsNone(gate.task)
        self.assertEqual([event[0] for event in sent], [1003])
        self.assertEqual(self.transport.cancelled, [1])

    def test_finished_task_cannot_resume_or_return_on_another_map(self):
        self.command('start', mapId=self.map, waypoints=[[1,2,0]])
        self.transport.started[0][1]('')
        self.command('pause')
        self.command('resume')
        self.assertEqual(self.p.phase, 'arrived')
        self.map = 'map-b'
        self.command('return', mapId=self.map)
        self.assertIn('地图', self.p.error)
        self.assertIsNone(self.p.snapshot()['home'])
        self.assertFalse(self.p.snapshot()['waypoints'])
        self.assertEqual(len(self.transport.started), 1)

    def test_map_commit_discards_only_foreign_task_state(self):
        nav = module.Navigation.__new__(module.Navigation)
        nav.relocalizing = None
        nav.diagnostics = nav_diagnostics.MotionDiagnostics()
        module.Patrol.__init__(nav, self.transport, self.messages.append, lambda: self.map)
        future = Future()
        future.set_result(None)
        nav.maps = NS(prepare=lambda data:future, finish=lambda f:f.result())
        nav.map_done, nav.report = Mock(), Mock()
        nav.task_map, nav.home = self.map, [1, 2, 0]
        nav.phase, nav.route = 'paused', module.Route([[3, 4, 0]])
        nav.dispatch(dict(id='a', op='map_commit', mapId=self.map))
        nav.finish_map()
        self.assertEqual(nav.phase, 'paused')
        self.assertEqual(nav.home, [1, 2, 0])
        nav.dispatch(dict(id='b', op='map_commit', mapId='map-b'))
        nav.finish_map()
        self.assertEqual(nav.phase, 'idle')
        self.assertIsNone(nav.home)
        self.assertFalse(nav.route.points)

    def test_fault_retires_old_action_and_does_not_replay_motion(self):
        callbacks, commands = [], []
        self.transport.start = lambda point, *args: callbacks.append(args)
        self.p.drive = commands.append
        self.p.driver_pid = 81
        self.start()
        callbacks[0][0](1)
        callbacks[0][1]('')
        self.p.interrupt('scan_planner_node exited (-11)')
        self.assertEqual(self.p.phase, 'interrupted')
        self.assertFalse(self.p.pending)
        self.assertEqual([c['op'] for c in commands], ['enable','stop'])
        self.assertEqual(commands[-1]['processId'], 81)
        self.p.driver_pid = 93
        self.command('resume')
        callbacks[1][0](2)  # old server replies after the replacement starts
        callbacks[1][1]('')
        self.assertEqual(self.transport.cancelled, [2])
        self.assertEqual(self.p.route.completed, 1)
        self.assertEqual(len(commands), 2)
        callbacks[2][0](3)
        self.assertEqual(commands[-1]['processId'], 93)
        self.assertNotEqual(commands[-1]['taskid'], commands[0]['taskid'])
        self.command('stop')
        callbacks[2][1]('')
        self.assertEqual(self.p.phase, 'stopped')
        self.assertFalse(self.p.route.points)

    def test_bridge_restart_restores_progress_but_not_authority(self):
        desired = dict(id=self.map, version='a'*64)
        self.p.maps = NS(desired_map=desired)
        with TemporaryDirectory() as tmp:
            file = Path(tmp)/'patrol.json'
            self.p.restore_progress(file, desired)
            self.command('start', mapId=self.map, waypoints=[[1,2,None],[3,4,0]],
                         loops=2, returnPose=[0,0,0])
            self.transport.started[0][1]('')
            self.assertNotIn(self.p.drive_task, file.read_text())
            new = module.Patrol(self.transport, self.messages.append, lambda:self.map)
            new.restore_progress(file, desired)
            self.assertEqual(new.route.snapshot(), self.p.route.snapshot())
            self.assertEqual(new.phase, 'interrupted')
            self.assertTrue(new.review)
            self.assertIsNone(new.drive_task)
            self.assertEqual(len(self.transport.started), 2)
            new.dispatch(dict(op='resume'))
            self.assertEqual(self.transport.started[-1][0], [3,4,0])
            self.assertNotEqual(new.drive_task, self.p.drive_task)
            other = module.Patrol(self.transport, self.messages.append, lambda:self.map)
            other.restore_progress(file, dict(desired, version='b'*64))
            self.assertIsNone(other.route.target)
            self.assertFalse(file.exists())

    def test_bridge_timer_recovers_service_without_a_client_or_motion_replay(self):
        nav = module.Navigation.__new__(module.Navigation)
        commands = []
        module.Patrol.__init__(nav, self.transport, self.messages.append,
                               lambda:nav.maps.active_map_id, commands.append)
        target = dict(id=self.map, version='b'*64)
        nav.diagnostics = nav_diagnostics.MotionDiagnostics()
        nav.local_view = Mock()
        nav.local_view.snapshot.return_value = {}
        nav.display = Mock(map_id=None)
        self.transport.goal_stamp = (1,0)
        nav.instance = 'run'
        nav.driver_pid = 71
        nav.fault_id = nav.relocalizing = nav.frame_source = None
        nav.recovery_enabled = True
        nav.frame_error = ''
        state = dict(runtimeId='run', desiredMap=target, phase='ready', runtime=dict(phase='ready'))
        nav.maps = NS(desired_map=target, active_map_id=self.map, upload=None, runtime=None,
                      tick=Mock(return_value=state), snapshot=lambda:state)
        nav.dispatch(dict(op='start',mapId=self.map,waypoints=[[1,2,0]]))
        nav.maps.active_map_id = None
        state.update(phase='recovering',runtime=dict(phase='recovering',faultId='crash',error='SCAN'))
        nav.tick()
        nav.tick()
        report = json.loads(self.messages[-1].removeprefix('AS2NAV '))
        self.assertEqual(report['task']['phase'], 'interrupted')
        self.assertEqual(report['task']['waypoints'], [[1,2,0]])
        self.assertIsNone(report['mapId'])
        self.assertEqual([cmd['op'] for cmd in commands], ['enable','stop'])
        nav.maps.active_map_id = self.map
        state.update(phase='ready',runtime=dict(phase='ready',driverPid=91))
        nav.tick()
        self.assertTrue(nav.snapshot()['available'])
        self.assertEqual(nav.phase,'interrupted')
        self.assertEqual(len(self.transport.started),1)
        self.assertEqual(nav.maps.tick.call_count,3)
        nav.dispatch(dict(op='stop'))
        nav.tick()
        self.assertFalse(nav.route.points)
        self.assertEqual(nav.phase,'stopped')

    def test_path_is_scoped_to_current_goal_and_map(self):
        self.start()
        self.transport.path = [[1, 2]]
        self.assertTrue(self.p.snapshot()['path'])
        self.map = 'map-b'
        self.assertFalse(self.p.snapshot()['path'])
        self.map = 'map-a'
        self.transport.started[0][1]('')
        self.assertFalse(self.p.snapshot()['path'])
        self.transport.path = [[3, 4]]
        self.transport.started[1][1]('failed')
        self.assertFalse(self.p.snapshot()['path'])
        self.transport.pose = lambda: None
        self.command('resume')
        self.assertIn('不可用', self.p.error)

    def test_large_loop_count_keeps_one_route(self):
        self.command('start', mapId=self.map, waypoints=[[1,2,0]], loops=10000)
        state = self.p.snapshot()
        self.assertEqual(len(state['waypoints']), 1)
        self.assertEqual(state['total'], 10000)

    def test_delayed_old_plan_does_not_replace_current_path(self):
        transport = module.RosTransport.__new__(module.RosTransport)
        transport.goal_stamp = (12, 3)
        msg = NS(header=NS(stamp=NS(sec=12, nanosec=4), frame_id='map'),
                 poses=[NS(pose=NS(position=NS(x=4, y=5)))])
        transport.plan(msg)
        msg.header.stamp.nanosec = 2
        msg.poses = []
        transport.plan(msg)
        self.assertEqual(transport.path, [[4, 5]])

    def test_invalid_loop_count_does_not_start(self):
        for loops in (0,-1,True,1.5,'2'):
            self.command('start', mapId=self.map, waypoints=[[1,2,0.]], loops=loops)
            self.assertEqual(self.transport.started,[])
            self.assertIn('圈数',self.p.error)
    def test_pause_waits_for_terminal_cancel_before_resume(self):
        self.start()
        self.command('pause')
        self.command('resume')
        self.assertEqual(len(self.transport.started), 1)
        self.assertTrue(self.p.pending)
        self.transport.started[0][1]('cancelled')
        self.command('resume')
        self.assertEqual(len(self.transport.started), 2)
        self.assertEqual(self.transport.started[-1][0], [1, 2, None])
    def test_failure_map_change_and_stop_do_not_advance(self):
        self.start()
        self.transport.started[0][1]('Start occupied')
        self.assertEqual((self.p.phase, self.p.snapshot()['completed']), ('failed', 0))
        self.map = 'map-b'
        self.command('resume')
        self.assertEqual(len(self.transport.started), 1)
        self.command('stop')
        self.assertEqual(self.p.snapshot()['waypoints'], [])
    def test_wrong_map_epoch_unavailable_or_free_heading_rejected(self):
        self.command('start', mapId='different', waypoints=[[1, 2, 0]])
        self.assertEqual(len(self.transport.started), 0)
        self.p.command('as2nav/'+json.dumps(dict(op='start',epoch='stale',id='x',mapId=self.map,waypoints=[[1,2,0]])))
        self.assertEqual(len(self.transport.started), 0)
        self.transport.free_heading = False
        self.start()
        self.assertIn('自由朝向', self.p.error)
        self.assertEqual(len(self.transport.started), 0)
        self.transport.free_heading = True
        self.transport.pose = lambda:None
        self.start()
        self.assertFalse(self.p.snapshot()['available'])
        self.assertEqual(len(self.transport.started), 0)
    def test_malformed_command_keeps_bridge_alive_without_action(self):
        self.p.command('as2nav/{')
        self.assertTrue(self.p.error)
        self.assertFalse(self.transport.started)
        self.p.command('as2nav/'+json.dumps(dict(op='status')))
        self.assertEqual(self.p.phase, 'idle')

    def test_localization_loss_between_stations_stops_drive_once(self):
        events = []
        self.p.drive = lambda cmd: events.append(cmd['op'])
        self.start()
        self.transport.pose = lambda: None
        self.transport.started[0][1]('')
        self.assertEqual(self.p.phase, 'failed')
        self.assertEqual(self.p.snapshot()['completed'], 1)
        self.command('resume')
        self.assertEqual(events, ['enable', 'stop'])
        self.assertEqual(len(self.transport.started), 1)

    def test_stop_during_pause_does_not_cancel_twice_or_forget_home(self):
        commands = []
        self.p.drive = commands.append
        self.start()
        self.command('pause')
        self.command('stop')
        self.assertEqual(commands[-1]['stopToken'], commands[-2]['stopToken'])
        self.assertEqual(self.transport.cancelled, [1])
        self.assertTrue(self.p.pending)
        self.transport.started[0][1]('cancelled')
        self.assertEqual(self.p.snapshot()['waypoints'], [])
        self.command('return', mapId=self.map)
        self.assertEqual(self.transport.started[-1][0], [0., 0., .4])

    def test_old_cancel_response_cannot_fail_resumed_goal(self):
        replies = []
        commands = []
        self.p.drive = commands.append
        self.transport.cancel = lambda handle, reply: replies.append(reply)
        self.start()
        self.command('pause')
        self.transport.started[0][1]('cancelled')
        self.command('resume')
        replies[0](False)
        state = self.p.snapshot()
        self.assertEqual((state['phase'], state['error'], state['completed']), ('running', '', 0))
        self.assertFalse(state['cancelling'])
        self.assertIsNone(self.p.stop_token)
        self.command('stop')
        self.assertNotEqual(commands[1]['stopToken'], commands[-1]['stopToken'])

    def test_only_current_station_can_update_feedback_or_advance(self):
        callbacks = []
        def start(point, accepted, finished, feedback):
            callbacks.append((finished, feedback))
            accepted(object())
        self.transport.start = start
        self.start()
        done, old_feedback = callbacks[0]
        done('')
        callbacks[1][1]({'distanceRemaining': 3})
        old_feedback({'distanceRemaining': 99})
        done('')
        state = self.p.snapshot()
        self.assertEqual((state['phase'], state['completed']), ('running', 1))
        self.assertEqual(state['feedback'], {'distanceRemaining': 3})
        callbacks[1][0]('')
        self.assertEqual(self.p.phase, 'arrived')

    def test_cancel_refusal_keeps_goal_owned_until_terminal_result(self):
        self.transport.cancel = lambda handle, reply: reply(False)
        self.start()
        self.command('pause')
        self.assertEqual(self.p.phase, 'failed')
        self.assertTrue(self.p.snapshot()['cancelling'])
        self.command('resume')
        self.assertEqual(len(self.transport.started), 1)
        self.transport.started[0][1]('')
        self.command('resume')
        self.assertEqual(self.transport.started[-1][0], [1, 2, None])
        self.assertEqual(len(self.transport.started), 2)

    def test_delayed_goal_acceptance_cannot_override_stop(self):
        callbacks=[]
        self.transport.start=lambda goal, accepted, finished, feedback:callbacks.append((accepted,finished))
        self.start()
        self.command('stop')
        callbacks[0][0](1)
        self.assertEqual(self.transport.cancelled, [1])
        callbacks[0][1]('cancelled')
        self.assertEqual(self.p.phase, 'stopped')
        self.assertFalse(self.p.pending)

    def test_stop_during_acceptance_waits_before_replacement(self):
        callbacks = []
        self.transport.start = lambda goal, accepted, finished, feedback: callbacks.append((accepted, finished))
        self.start()
        self.command('stop')
        self.start()
        self.assertEqual(len(callbacks), 1)
        self.assertEqual(self.p.phase, 'stopped')
        self.assertTrue(self.p.pending)
        callbacks[0][0](1)
        self.assertEqual(self.transport.cancelled, [1])
        self.start()
        self.assertEqual(len(callbacks), 1)
        callbacks[0][1]('cancelled')
        self.start()
        self.assertEqual(len(callbacks), 2)
        callbacks[1][0](2)
        self.assertEqual((self.p.phase, self.p.handle), ('running', 2))

    def test_rejection_after_pause_releases_pending_for_resume(self):
        callbacks = []
        self.transport.start = lambda goal, accepted, finished, feedback: callbacks.append((accepted, finished))
        self.start()
        self.command('pause')
        self.command('resume')
        self.assertEqual(len(callbacks), 1)
        callbacks[0][0](None)
        self.assertEqual(self.p.phase, 'paused')
        self.assertFalse(self.p.pending)
        self.command('resume')
        self.assertEqual(len(callbacks), 2)


class RosTransportTests(unittest.TestCase):
    def setUp(self):
        self.transport = module.RosTransport.__new__(module.RosTransport)
        self.transport.node = Mock()
        self.transport.action = Mock()
        self.transport.client = Mock()
        self.transport.free_heading = 'free.xml'
        self.accepted, self.finished = Mock(), Mock()

    def start(self, yaw=0.):
        self.transport.start([1, 2, yaw], self.accepted, self.finished, Mock())

    def test_free_heading_without_localization_cannot_send(self):
        self.transport.pose = lambda: None
        self.start(None)
        self.accepted.assert_called_once_with(None)
        self.transport.client.send_goal_async.assert_not_called()

    def test_nav2_status_and_action_error_are_both_required(self):
        for status, code, message, expected in (
                (4, 0, '', ''), (4, 305, 'occupied', 'occupied'),
                (6, 0, '', 'Nav2 状态 6，错误 0')):
            future = Mock()
            future.result.return_value = NS(status=status, result=NS(error_code=code, error_msg=message))
            self.assertEqual(self.transport.result_error(future), expected)
        future.result.side_effect = RuntimeError('result unavailable')
        self.assertEqual(self.transport.result_error(future), 'result unavailable')

    def test_result_callback_exception_is_not_a_second_nav2_result(self):
        self.start()
        response = self.transport.client.send_goal_async.return_value
        handle = response.result.return_value
        handle.accepted = True
        response.add_done_callback.call_args.args[0](response)
        self.accepted.assert_called_once_with(handle)
        result = handle.get_result_async.return_value
        result.result.return_value = NS(status=4, result=NS())
        self.finished.side_effect = RuntimeError('report failed')
        with self.assertRaisesRegex(RuntimeError, 'report failed'):
            result.add_done_callback.call_args.args[0](result)
        self.finished.assert_called_once_with('')


class Gate(unittest.TestCase):
    def test_startup_and_ungated_velocities_never_send_requests(self):
        sent=[];g=nav_drive.DriveGate(lambda *v:sent.append(v))
        g.velocity(1,2,3)
        g.control({'op':'pause','taskid':'x'})
        self.assertEqual(sent,[])
    def test_native_body_velocity_then_user_stop_once(self):
        sent=[];g=nav_drive.DriveGate(lambda *v:sent.append(v))
        g.control({'op':'enable','taskid':'task'})
        self.assertEqual(sent,[])
        g.velocity(.1,-.2,.3)
        self.assertEqual(sent,[(1008,{'x':.1,'y':-.2,'z':.3},0,True)])
        g.control({'op':'pause','taskid':'different'})
        self.assertEqual(len(sent),1)
        g.control({'op':'pause','taskid':'task'})
        self.assertEqual(sent[-1],(1003,{},1,False))
        g.control({'op':'stop','taskid':'task'});g.velocity(1,1,1)
        self.assertEqual(len(sent),2)
    def test_original_protection_and_task_identity_are_preserved(self):
        g=nav_drive.DriveGate(lambda *v:None);g.control({'op':'enable','taskid':'a'})
        with self.assertRaises(ValueError):g.control({'op':'enable','taskid':'b'})
        with self.assertRaises(ValueError):g.velocity(float('nan'),0,0)
        with self.assertRaises(ValueError):g.control({'op':'enable','taskid':''})
    def test_exact_existing_request_schema(self):
        def kind():return NS(header=NS(identity=NS(id=0,api_id=0),policy=NS(priority=0,noreply=False)),parameter='')
        msg=nav_drive.request(kind,1008,{'x':.1,'y':.2,'z':.3},0,True)
        self.assertEqual(msg.header.identity.api_id,1008)
        self.assertTrue(msg.header.policy.noreply)
        self.assertEqual(json.loads(msg.parameter),{'x':.1,'y':.2,'z':.3})


if __name__ == '__main__': unittest.main()
