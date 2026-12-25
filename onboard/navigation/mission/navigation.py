"""Nav2 action adapter over the existing AS2 uSLAM string channel.

Patrol owns the task and drive authorization. RosTransport owns Nav2 messages;
MapRuntime owns the map intent and an exclusive connection to the supervisor.
"""
import json
import math
import os
import secrets
from collections import deque
from pathlib import Path
from time import sleep


def checked_waypoints(points, free_heading):
    def finite(value):
        return type(value) in (float, int) and math.isfinite(value)

    if not isinstance(points, list) or not points:
        raise ValueError('请选择巡检点，或先开始任务以记录返航点')
    for p in points:
        if not isinstance(p, (list, tuple)) or len(p) != 3:
            raise ValueError('巡检点需要地图坐标 x、y 和朝向')
        if not all(finite(x) for x in p[:2]):
            raise ValueError('巡检坐标无效')
        if p[2] is not None and not finite(p[2]):
            raise ValueError('巡检朝向无效')
        if p[2] is None and not free_heading:
            raise ValueError('机载 Nav2 尚未配置自由朝向行为树')
    return [list(p) for p in points]


class Route:
    """One copy of the stations, plus at most one final trip home."""
    def __init__(self, points=None, loops=1, return_to=None):
        self.points = points or []
        self.loops = loops
        self.return_to = return_to
        self.completed = 0

    @property
    def total(self):
        return len(self.points) * self.loops + int(self.return_to is not None)

    @property
    def target(self):
        if self.completed >= self.total:
            return None
        if self.return_to is not None and self.completed == self.total - 1:
            return self.return_to
        return self.points[self.completed % len(self.points)]

    def snapshot(self):
        returning = self.return_to is not None
        points = [*self.points, self.return_to] if returning else self.points
        return dict(waypoints=points, completed=self.completed, total=self.total,
                    loops=self.loops, returnHome=returning)


def view_packets(key, payload):
    import base64
    import zlib
    encoded = base64.b64encode(zlib.compress(payload, 1)).decode('ascii')
    size = 12000
    total = math.ceil(len(encoded)/size)
    for i in range(total):
        yield f"AS2VIEW {key} {i} {total} "+encoded[i*size:(i+1)*size]


class DisplaySender:
    """One pending overlay and one demand for the next sensor sample, never a FIFO."""
    def __init__(self, node, send, encode_cloud):
        from threading import Condition, Thread
        self.node, self.send, self.encode_cloud = node, send, encode_cloud
        self.changed = Condition()
        self.closed = False
        self.map_id = self.overlay = self.ticket = self.cloud = self.last = None
        self.worker = Thread(target=self.run, name="navigation-display", daemon=True)
        self.worker.start()

    def bind(self, map_id):
        with self.changed:
            if map_id != self.map_id:
                self.map_id = map_id
                self.overlay = self.ticket = self.cloud = self.last = None

    def observe(self, msg):
        with self.changed:
            self.cloud = msg
            if self.ticket:
                self.changed.notify()

    def request(self, key, map_id):
        if not isinstance(key, str) or len(key) != 32 or any(c not in '0123456789abcdef' for c in key):
            return
        with self.changed:
            if map_id and map_id == self.map_id:
                self.ticket = key
                self.changed.notify()

    def submit(self, key, layers):
        with self.changed:
            self.overlay = key, layers
            self.changed.notify()

    def close(self):
        with self.changed:
            self.closed = True
            self.changed.notify()
        self.worker.join()

    def run(self):
        while True:
            with self.changed:
                self.changed.wait_for(lambda: self.closed or self.overlay or
                    (self.ticket and self.cloud is not None and self.cloud is not self.last))
                if self.closed:
                    return
                scope = self.map_id
                if self.overlay:
                    key, layers = self.overlay
                    self.overlay = None
                else:
                    key, layers, msg = self.ticket, None, self.cloud
                    self.ticket, self.last = None, msg
            try:
                if layers is None:
                    payload = self.encode_cloud(msg, self.node.get_clock().now().nanoseconds)
                    if not payload:
                        continue
                else:
                    payload = json.dumps(layers, allow_nan=False, separators=(',', ':')).encode()
                for packet in view_packets(key, payload):
                    if self.closed or scope != self.map_id:
                        break
                    self.send(packet)
                    # Spread display bursts across DDS dispatches without sleeping the ROS executor.
                    sleep(.002)
            except Exception as exc:
                self.node.get_logger().warning(f'Local display: {exc}', throttle_duration_sec=10.)


class Patrol:
    """Sequential user stations using an injected native action transport."""
    def __init__(self, transport, send, map_id, drive=None):
        self.display = self.maps = None
        self.drive, self.drive_task = drive, None
        self.stop_token = None
        self.driver_pid = None
        self.task_id = self.task_version = None
        self.task_kind = None
        self.review = False
        self.checkpoint = None
        self.checkpoint_error = ''
        self._saved = None
        self.frame_calibration = None
        self.map_request = None
        self.cancel_result = None
        self.transport, self.send, self.map_id = transport, send, map_id
        self.epoch = secrets.token_hex(8)
        self.phase, self.error = 'idle', ''
        self.home = None
        self.clear_route()
        self.goal_token = self.handle = None
        self.ack = None
        self.task_map = None
        self.preview_key = None
        self.seen = deque(maxlen=64)

    def clear_route(self):
        self.route = Route()
        self.feedback = {}
        self.review = False

    def forget_task(self):
        self.stop_token = None
        self.clear_route()
        self.task_id = self.task_version = self.task_kind = None
        self.drive_task = self.task_map = self.home = None
        self.cancel_result = None
        self.phase, self.error = 'idle', ''
        self.save_progress()

    def save_progress(self):
        """Only write on transitions, to a per-boot runtime directory. Never save authority."""
        if not self.checkpoint:
            return
        record = None
        if self.task_map and self.task_version:
            record = dict(schema=1, mapId=self.task_map, version=self.task_version,
                          calibration=self.frame_calibration, id=self.task_id, kind=self.task_kind,
                          home=self.home, phase=self.phase, review=self.review, **self.route.snapshot())
        if self._saved == record and record is not None and not self.checkpoint_error:
            return
        try:
            if record is None:
                self.checkpoint.unlink(missing_ok=True)
            else:
                temp = self.checkpoint.with_suffix('.tmp')
                temp.write_text(json.dumps(record, allow_nan=False), encoding='utf8')
                temp.replace(self.checkpoint)
            self._saved = record
            self.checkpoint_error = ''
        except (ValueError, OSError) as exc:
            self.checkpoint_error = '无法保存巡检进度：' + str(exc)

    def restore_progress(self, checkpoint, desired):
        self.checkpoint = checkpoint
        if not checkpoint.exists():
            return
        try:
            item = json.loads(checkpoint.read_bytes())
            if (not desired or item['schema'] != 1 or item['mapId'] != desired['id']
                    or item['version'] != desired['version'] or item['calibration'] != self.frame_calibration):
                checkpoint.unlink()
                return
            phase, loops, count = item['phase'], item['loops'], item['completed']
            home = checked_waypoints([item['home']], False)[0] if item['home'] is not None else None
            points = checked_waypoints(item['waypoints'], self.transport.free_heading) if item['waypoints'] else []
            if type(loops) is not int or loops < 1 or type(count) is not int:
                raise ValueError('圈数或站点进度无效')
            return_to = points.pop() if item['returnHome'] and points else None
            route = Route(points, loops, return_to)
            if (phase not in ('starting', 'running', 'paused', 'interrupted', 'failed', 'arrived', 'stopped')
                    or not 0 <= count <= route.total or route.total != item['total']):
                raise ValueError('任务阶段或站点进度无效')
            route.completed = count
            self.task_id, self.task_kind = item['id'], item['kind']
            self.task_map, self.task_version = desired['id'], desired['version']
            self.route, self.home = route, home
            self.review = phase in ('starting', 'running') or item.get('review', False)
            self.phase = 'interrupted' if self.review else phase
            if self.review:
                self.error = '机载服务已重启，请核对当前站点，继续将重试该站'
            self.save_progress()
        except (KeyError, ValueError, TypeError, OSError) as exc:
            self.checkpoint_error = '无法读取巡检进度：' + str(exc)

    def gate(self, op):
        if self.drive and self.drive_task:
            command = dict(op=op, taskid=self.drive_task)
            # A pause followed by stop can share the same native StopMove.
            # Resume may reuse the task ID, but must not reuse its receipt.
            if op in ('pause', 'stop'):
                self.stop_token = self.stop_token or secrets.token_hex(8)
                command['stopToken'] = self.stop_token
            if self.driver_pid is not None:
                command['processId'] = self.driver_pid
            self.drive(command)

    def interrupt(self, reason):
        """A retiring Action server cannot guarantee a final callback."""
        handle = self.handle
        self.goal_token = self.handle = None
        if self.active:
            self.phase, self.error = 'interrupted', reason
            self.gate('stop')
            self.save_progress()
        self.drive_task = None
        self.feedback = {}
        if handle is not None:
            self.cancel_result = 'requested'
            def record(accepted):
                self.cancel_result = 'accepted' if accepted else 'rejected'
            self.transport.cancel(handle, self.for_goal(record))

    @property
    def active(self):
        return self.phase in ('running', 'starting')

    @property
    def pending(self):
        # An interrupted goal is still ours until rejection or a terminal result.
        return self.goal_token is not None and not self.active

    def snapshot(self):
        pose, current = self.transport.pose(), self.map_id()
        if not current or pose is None or not all(map(math.isfinite, pose)):
            pose = None
        same_map = bool(current and current == self.task_map)
        path = self.transport.path if same_map and self.phase == 'running' else []
        route = self.route if same_map else Route()
        return dict(epoch=self.epoch, ack=self.ack, phase=self.phase, error=self.error,
                    available=bool(current and pose is not None and self.transport.ready()),
                    mapId=current, frame='map', pose=pose, home=self.home if same_map else None,
                    feedback=self.feedback if route.points else {},
                    path=path, pathPreview=hasattr(self.transport, 'preview'),
                    cancelling=self.pending, freeHeading=bool(self.transport.free_heading),
                    **route.snapshot())

    def report(self):
        data = self.snapshot()
        view = data.get('localView', {})
        layers = {k: view.pop(k) for k in ('occupied', 'inflated', 'attempts') if k in view}
        output = self.display
        if output:
            output.bind(data.get('mapId') if 'localView' in data else None)
            if output.map_id:
                data['cloudPull'] = 'delta16cm'
        if layers or data.get('cloudPull'):
            data['viewId'] = secrets.token_hex(8)
        self.send('AS2NAV '+json.dumps(data, allow_nan=False, separators=(',', ':')))
        if layers:
            output.submit(data['viewId'], layers)

    def preview(self, data):
        # Preview replies never acknowledge commands or alter patrol progress.
        key = data['previewId']
        if not isinstance(key, str) or not key.isalnum():
            return

        def reply(result):
            payload = json.dumps(result, allow_nan=False, separators=(',', ':')).encode()
            for packet in view_packets(key, payload):
                self.send(packet)

        def complete(result):
            if self.preview_key == key:
                self.preview_key = None
                reply(result)

        try:
            if (data.get('epoch') != self.epoch or not data.get('mapId') or data['mapId'] != self.map_id()
                    or data.get('runtimeId') != getattr(self, 'instance', None)):
                raise ValueError('导航地图已切换')
            if self.active or self.pending or self.preview_key:
                raise ValueError('规划器正在处理其他目标')
            start, goal = checked_waypoints(data.get('waypoints'), self.transport.free_heading)
            if start[2] is None:
                raise ValueError('缺少规划起点朝向')
        except (TypeError, ValueError) as exc:
            return reply(dict(error=str(exc)))
        self.preview_key = key
        try:
            self.transport.preview(start, goal, complete)
        except Exception as exc:
            complete(dict(error=str(exc)))

    def command(self, text):
        if text.startswith('"'):
            try: text = json.loads(text)
            except ValueError: return
        if not isinstance(text, str) or not text.startswith('as2nav/'):
            return
        data = None
        try:
            data = json.loads(text[7:])
            if not isinstance(data, dict): raise ValueError('导航请求格式错误')
            if data.get('op') == 'status':
                if 'previewId' in data:
                    return self.preview(data)
                if 'historyId' in data:
                    history = getattr(self.maps.runtime, 'accumulation', None) if self.maps else None
                    if history and data.get('epoch') == self.epoch:
                        history.request(data['historyId'], data.get('odomSession'), self.send, view_packets)
                    return
                if 'cloudId' in data:
                    if self.display and data.get('epoch') == self.epoch:
                        self.display.request(data['cloudId'], data.get('mapId'))
                    return
                return self.report()
            key = data.get('id')
            if not isinstance(key, str) or not key: raise ValueError('缺少导航请求编号')
            if data.get('epoch') != self.epoch: raise ValueError('导航服务已重启，请刷新状态')
            if key in self.seen:
                self.ack = key
                return self.report()
            if self.map_request and self.map_request[0]['id'] == key:
                return
            self.error = ''
            if self.dispatch(data) is False:
                return  # map worker will acknowledge on the ROS executor
            self.seen.append(key)
            self.ack = key
        except (ValueError, TypeError, KeyError, OSError) as exc:
            self.ack = data.get('id') if isinstance(data, dict) else None
            self.error = str(exc)
        self.report()

    def dispatch(self, data):
        op = data['op']
        if op in ('pause', 'stop'):
            if op == 'pause' and not self.active:
                raise ValueError('当前没有可暂停的任务')
            # Stop can supersede pause while the same cancel request is in flight.
            cancel = self.handle is not None and self.phase in ('running', 'failed')
            self.gate(op)
            self.phase = 'paused' if op == 'pause' else 'stopped'
            if op == 'stop':
                self.clear_route()
            self.save_progress()
            if cancel:
                self.cancel_goal()
            return
        if self.pending or self.phase == 'starting':
            raise ValueError('正在处理导航请求，请等待确认')
        if op == 'resume':
            if self.phase not in ('paused', 'failed', 'interrupted') or self.route.target is None:
                raise ValueError('没有可继续的任务')
            if self.drive_task is None:
                self.drive_task = secrets.token_hex(16)
        elif op in ('start', 'return'):
            self.replace_route(data)
        else:
            raise ValueError('不支持的导航操作')
        self.stop_token = None
        self.issue()

    def replace_route(self, data):
        """Check the entire replacement before changing the task or drive owner."""
        op = data['op']
        loops = data.get('loops', 1) if op == 'start' else 1
        if type(loops) is not int or loops < 1:
            raise ValueError('巡检圈数必须为正整数')
        if self.active:
            raise ValueError('请先暂停当前任务')
        current = self.map_id()
        if not current or data.get('mapId') != current:
            raise ValueError('任务地图与机载定位地图不一致')
        if op == 'return' and (self.home is None or self.task_map != current):
            raise ValueError('当前地图没有返航点，请先开始巡检')
        points = [self.home] if op == 'return' else data['waypoints']
        points = checked_waypoints(points, self.transport.free_heading)
        pose = self.transport.pose()
        if not self.transport.ready() or pose is None:
            raise ValueError('等待机载 Nav2 和地图定位就绪')

        self.drive_task = secrets.token_hex(16)
        self.task_id, self.task_kind = secrets.token_hex(16), op
        desired = getattr(self.maps, 'desired_map', None)
        self.task_version = desired['version'] if desired else None
        self.task_map = current
        if op == 'start':
            self.home = list(pose)
        return_to = self.home if op == 'start' and data.get('returnPose') is not None else None
        self.route = Route(points, loops, return_to)

    def for_goal(self, callback):
        # A resume or a new station can reuse both drive_task and waypoint index.
        # Even a late cancellation response must be scoped to the original request.
        token = self.goal_token

        def receive(*args):
            if self.goal_token is token:
                callback(*args)
            elif callback == self.accepted and args[0] is not None:
                # A late acceptance after server replacement cannot grant drive authority.
                self.transport.cancel(args[0], lambda _: None)
        return receive

    def issue(self):
        self.feedback = {}
        current = self.map_id()
        if not current or current != self.task_map or not self.transport.ready() or self.transport.pose() is None:
            self.end_route('机载定位或导航服务不可用')
            return
        self.phase = 'starting'
        self.review = False
        self.cancel_result = None
        self.save_progress()
        self.goal_token = object()
        self.transport.start(self.route.target, self.for_goal(self.accepted),
                             self.for_goal(self.finished), self.for_goal(self.update_feedback))

    def accepted(self, handle):
        if self.handle is not None:
            return
        self.handle = handle
        if handle is None:
            self.goal_token = None
            if self.active:
                self.end_route('Nav2 拒绝任务')
        elif self.pending:
            self.cancel_goal()
        else:
            self.phase = 'running'
            self.gate('enable')
            self.save_progress()
        self.report()

    def cancel_goal(self):
        self.cancel_result = 'requested'
        self.transport.cancel(self.handle, self.for_goal(self.cancelled))

    def cancelled(self, accepted):
        self.cancel_result = 'accepted' if accepted else 'rejected'
        if not accepted:
            self.phase, self.error = 'failed', 'Nav2 未确认取消，请检查机载状态'
        self.report()

    def end_route(self, error):
        if self.active:
            self.gate('stop')
        self.phase = 'failed' if error else 'arrived'
        self.error = error
        self.save_progress()

    def finished(self, error):
        self.goal_token = self.handle = None
        if self.active:
            if not error:
                self.route.completed += 1
            if error or self.route.target is None:
                self.end_route(error)
            else:
                self.issue()
        self.report()

    def update_feedback(self, data):
        if self.active:
            self.feedback = data

    def close(self):
        self.dispatch({'op':'stop'})


class Navigation(Patrol):
    """Attach to an existing spinning rclpy node and String bridge sender."""
    def __init__(self, node, send, map_id):
        from std_msgs.msg import String
        from nav_diagnostics import MotionDiagnostics, LocalView, cloud_layer
        output = node.create_publisher(String, '/as2_nav/task_control', 1)
        super().__init__(RosTransport(node), send, map_id,
                         lambda cmd: output.publish(String(data=json.dumps(cmd))))
        self.relocalize_pub = node.create_publisher(String, '/as2_nav/relocalize', 1)
        self.relocalizing = None
        self.diagnostics = MotionDiagnostics()
        self.diagnostics.attach(node)
        self.display = DisplaySender(node, send, cloud_layer)
        self.local_view = LocalView(node, self.transport.buffer, self.display.observe)
        self.map_done = node.create_guard_condition(self.finish_map)
        self.timer = node.create_timer(.5, self.tick)
        self.fault_id = self.instance = None
        self.recovery_enabled = os.environ.get('AS2_NAV_RECOVERY') == '1'
        self.load_calibration()

    def load_calibration(self):
        from nav_calibration import load
        try:
            self.frame_calibration, self.frame_source = load()
            self.frame_error = ''
        except (ValueError, KeyError, OSError) as exc:
            self.frame_calibration = self.frame_source = None
            self.frame_error = str(exc)

    def reset_view(self):
        self.transport.path = []
        self.transport.goal_stamp = None
        self.local_view.reset()
        self.display.bind(None)

    def tick(self):
        state = self.maps.tick()
        runtime = state['runtime']
        if self.instance != state['runtimeId']:
            self.instance = state['runtimeId']
            self.preview_key = None
            self.reset_view()
            self.transport.buffer.clear()
            self.diagnostics.reset()
            self.driver_pid = None
        fault = runtime.get('faultId')
        if runtime.get('phase') == 'error' and not fault:
            fault = state['runtimeId']
        if fault and fault != self.fault_id:
            self.interrupt(runtime.get('error') or '机载导航中断')
            self.reset_view()
            self.diagnostics.drive = None
        self.fault_id = fault
        self.driver_pid = runtime.get('driverPid')
        if self.relocalizing:
            stack, key = self.relocalizing
            loc = runtime.get('localization') or {}
            if (stack is not self.maps.runtime or fault or
                    (loc.get('relocalizationId') == key and loc.get('localized'))):
                self.relocalizing = None
        self.report()

    def finish_map(self):
        if not self.map_request:
            return
        data, future = self.map_request
        if not future.done():
            return
        self.map_request = None
        self.ack = data['id']
        try:
            self.maps.finish(future)
            if data['op'] == 'map_commit':
                self.committed(data)
            self.seen.append(self.ack)
            self.error = ''
        except (ValueError, OSError) as exc:
            self.error = str(exc)
        self.report()

    def committed(self, data):
        self.diagnostics.reset()
        target = getattr(self.maps, 'desired_map', None)
        if data['mapId'] != self.task_map or (target and target['version'] != self.task_version):
            self.forget_task()

    def snapshot(self):
        runtime = self.maps.snapshot() if self.maps else None
        data = super().snapshot()
        data.update(self.diagnostics.snapshot(self.phase, self.drive_task, self.task_map, self.stop_token))
        data['stopRequested'] = self.stop_token is not None
        drive = data['motion']['drive']
        if drive and drive.get('processId') != self.driver_pid:
            drive = data['motion']['drive'] = None
        data.update(frameCalibration=self.frame_calibration, frameCalibrationSource=self.frame_source,
                    recoveryEnabled=self.recovery_enabled, drive=drive, checkpointError=self.checkpoint_error)
        if self.frame_error:
            data.update(frameCalibrationError=self.frame_error, available=False)
        if self.task_id:
            task = dict(id=self.task_id, kind=self.task_kind, mapId=self.task_map, version=self.task_version,
                        phase=self.phase, review=self.review, error=self.error, cancelResult=self.cancel_result)
            if self.task_map != data.get('mapId'):
                task.update(self.route.snapshot())
            data['task'] = task
        if runtime:
            data.update(candidateMapId=runtime.get('candidateMapId'), upload=runtime.get('upload'),
                        runtime=runtime.get('runtime'), desiredMap=runtime.get('desiredMap'),
                        runtimeId=runtime.get('runtimeId'))
            if self.phase in ('idle', 'stopped', 'arrived') and runtime['phase'] != 'ready':
                data.update(phase=runtime['phase'], available=False)
            if runtime.get('error') and not runtime.get('upload') and not self.error:
                data.update(error=runtime['error'], available=False)
            if self.relocalizing:
                loc = (runtime.get('runtime') or {}).get('localization') or {}
                if runtime['phase'] not in ('error', 'recovering'):
                    data.update(phase='localizing', pose=None, available=False, path=[])
                    if loc.get('error'):
                        data['error'] = loc['error']
        if data.get('mapId') and data.get('pose') and data.get('available'):
            goal = self.transport.goal_stamp if data['phase'] == 'running' else None
            data['localView'] = self.local_view.snapshot(goal)
            history = getattr(self.maps.runtime, 'accumulation', None) if self.maps else None
            if history:
                history.describe(data['localView'])
            elif (data.get('runtime') or {}).get('components', {}).get('history', {}).get('error'):
                data['localView']['accumulationError'] = '累计点云不可用，请检查 nav_accumulated.log'
        return data

    def request_relocalization(self, data):
        from std_msgs.msg import String
        if self.phase in ('running', 'starting') or self.pending:
            raise ValueError('请先停止导航，再全局重定位')
        if not self.maps or self.map_request or not self.maps.runtime or (
                not data.get('mapId') or data['mapId'] != self.maps.runtime_map_id):
            raise ValueError('请先加载所选地图')
        if not self.relocalize_pub.get_subscription_count():
            raise ValueError('机载定位服务尚未连接')
        self.relocalizing = (self.maps.runtime, data['id'])
        self.home = None
        self.route.return_to = None
        if self.task_kind == 'return':
            self.clear_route()
            self.phase = 'stopped'
        self.save_progress()
        self.relocalize_pub.publish(String(data=data['mapId'] + '/' + data['id']))

    def dispatch(self, data):
        if data['op'] == 'relocalize':
            return self.request_relocalization(data)
        if self.relocalizing and data['op'] in ('start', 'return', 'resume'):
            raise ValueError('正在全局重定位')
        op = data['op']
        if op in ('retry_navigation', 'unload_map'):
            if self.active or self.pending:
                raise ValueError('请先停止导航')
            if not self.maps.runtime_map_id or data.get('mapId') != self.maps.runtime_map_id:
                raise ValueError('机载地图已变化，请刷新状态')
            if op == 'retry_navigation':
                if self.map_request:
                    raise ValueError('正在处理地图传输请求')
                if self.maps.upload:
                    self.maps.cancel_upload()
                self.maps.retry()
            else:
                self.maps.unload()
                self.map_request = None
                self.forget_task()
            self.relocalizing = None
            return
        if op in ('start', 'resume', 'return'):
            if self.map_request:
                raise ValueError('正在提交地图，请等待确认')
            if self.maps.upload:
                self.maps.cancel_upload()
        if op not in ('configure_frames', 'map_begin', 'map_chunk', 'map_commit'):
            return super().dispatch(data)
        if self.active or self.pending:
            change = '修改安装参数' if op == 'configure_frames' else '切换地图'
            raise ValueError('请先暂停巡检，再' + change)
        if op == 'configure_frames':
            if self.maps and self.maps.transferring:
                raise ValueError('请等待地图传输完成')
            from nav_calibration import save
            try:
                save(data['transform'])
                self.load_calibration()
                if self.maps:
                    self.forget_task()
                    self.maps.reload()
            except OSError as exc:
                raise ValueError('安装参数保存或重新加载失败：' + str(exc)) from exc
            return

        if not self.maps:
            raise ValueError('机载地图启动服务未配置')
        future = self.maps.prepare(data)
        self.map_request = data, future
        future.add_done_callback(lambda _: self.map_done.trigger())
        return False


class RosTransport:
    """Translate Nav2 responses into acceptance, feedback and a single terminal error string."""
    SUCCEEDED = 4  # action_msgs/GoalStatus.STATUS_SUCCEEDED

    def __init__(self, node):
        from nav2_msgs.action import ComputePathToPose, NavigateToPose
        from rclpy.action import ActionClient
        from tf2_ros import Buffer, TransformListener
        from nav_msgs.msg import Path as RosPath
        self.path = []
        self.goal_stamp = None
        self.path_sub = node.create_subscription(RosPath, '/plan', self.plan, 5)
        self.node, self.action = node, NavigateToPose
        self.plan_action = ComputePathToPose
        self.planner = ActionClient(node, ComputePathToPose, '/compute_path_to_pose')
        self.client = ActionClient(node, NavigateToPose, '/navigate_to_pose')
        self.buffer = Buffer()
        self.listener = TransformListener(self.buffer, node)
        self.free_heading = os.environ.get('AS2_NAV_FREE_BT', '')

    def ready(self):
        return self.client.server_is_ready()

    def pose(self):
        from rclpy.time import Time
        from tf2_ros import TransformException
        try:
            t = self.buffer.lookup_transform('map', 'base_footprint', Time()).transform
            q = t.rotation
            return [t.translation.x, t.translation.y,
                    math.atan2(2*(q.w*q.z+q.x*q.y), 1-2*(q.y*q.y+q.z*q.z))]
        except TransformException:
            return None

    def plan(self, msg):
        # /plan can still deliver messages queued for the previous station.
        stamp = msg.header.stamp
        if self.goal_stamp is None or (stamp.sec, stamp.nanosec) < self.goal_stamp:
            return
        # A delayed replan for the same station must not replace a newer path.
        self.goal_stamp = (stamp.sec, stamp.nanosec)
        self.path = []
        if msg.header.frame_id != 'map' or not msg.poses:
            return
        points = [[p.pose.position.x, p.pose.position.y] for p in msg.poses]
        if not all(math.isfinite(x) and math.isfinite(y) for x, y in points):
            return
        self.path = points

    @classmethod
    def result_error(cls, future):
        try:
            result = future.result()
            code = getattr(result.result, 'error_code', 0)
            if result.status == cls.SUCCEEDED and not code:
                return ''
            return getattr(result.result, 'error_msg', '') or f'Nav2 状态 {result.status}，错误 {code}'
        except Exception as exc:
            return str(exc) or 'Nav2 结果读取失败'

    def preview(self, start, goal, done):
        if not self.planner.server_is_ready():
            return done(dict(error='Nav2 全局规划器未就绪'))
        request = self.plan_action.Goal()
        request.use_start = True
        request.planner_id = 'FreeHeading' if goal[2] is None else 'GridBased'
        for pose, (x, y, yaw) in ((request.start, start), (request.goal, goal)):
            pose.header.frame_id = 'map'
            pose.pose.position.x, pose.pose.position.y = float(x), float(y)
            angle = start[2] if yaw is None else yaw
            pose.pose.orientation.z, pose.pose.orientation.w = math.sin(angle/2), math.cos(angle/2)

        def finished(future):
            error = self.result_error(future)
            if error:
                return done(dict(error=error))
            path = future.result().result.path
            xy = [[p.pose.position.x, p.pose.position.y] for p in path.poses]
            if path.header.frame_id != 'map' or not xy or not all(math.isfinite(v) for p in xy for v in p):
                return done(dict(error='Nav2 未返回有效地图路径'))
            q = path.poses[-1].pose.orientation
            yaw = math.atan2(2*(q.w*q.z+q.x*q.y), 1-2*(q.y*q.y+q.z*q.z))
            done(dict(path=xy, yaw=yaw) if math.isfinite(yaw) else dict(error='路径朝向无效'))

        def accepted(future):
            try:
                handle = future.result()
                if not handle.accepted:
                    return done(dict(error='Nav2 拒绝规划请求'))
                handle.get_result_async().add_done_callback(finished)
            except Exception as exc:
                done(dict(error=str(exc)))

        self.planner.send_goal_async(request).add_done_callback(accepted)

    def start(self, point, accepted, finished, feedback):
        self.path = []
        request = self.action.Goal()
        request.pose.header.frame_id = 'map'
        request.pose.header.stamp = self.node.get_clock().now().to_msg()
        stamp = request.pose.header.stamp
        self.goal_stamp = (stamp.sec, stamp.nanosec)
        p = request.pose.pose
        p.position.x, p.position.y = map(float, point[:2])
        yaw = point[2]
        if yaw is None:
            request.behavior_tree = self.free_heading
            pose = self.pose()
            if pose is None:
                return accepted(None)
            yaw = pose[2]
        p.orientation.z, p.orientation.w = math.sin(yaw/2), math.cos(yaw/2)

        def on_feedback(msg):
            f = msg.feedback
            feedback(dict(distanceRemaining=f.distance_remaining, recoveries=f.number_of_recoveries))

        def on_response(future):
            try:
                handle = future.result()
            except Exception as exc:
                self.node.get_logger().error(f"Nav2 请求失败 — {exc}")
                return accepted(None)
            if not handle.accepted:
                return accepted(None)
            accepted(handle)
            handle.get_result_async().add_done_callback(lambda done: finished(self.result_error(done)))

        try:
            response = self.client.send_goal_async(request, feedback_callback=on_feedback)
        except Exception as exc:
            self.node.get_logger().error(f"Nav2 请求失败 — {exc}")
            return accepted(None)
        response.add_done_callback(on_response)

    def cancel(self, handle, callback):
        def done(future):
            try:
                confirmed = bool(future.result().goals_canceling)
            except Exception:
                confirmed = False
            callback(confirmed)

        try:
            cancellation = handle.cancel_goal_async()
        except Exception:
            return callback(False)
        cancellation.add_done_callback(done)


def serve():
    """Separate optional ROS process. Mapping is unaffected if Nav2 is absent."""
    import rclpy
    from std_msgs.msg import String
    from rclpy.qos import qos_profile_sensor_data
    rclpy.init()
    node = rclpy.create_node('as2_navigation_bridge')
    sender = node.create_publisher(String, '/uslam/server_log', 10)
    from nav_runtime import MapRuntime
    from lifecycle_client import RemoteLauncher, endpoint
    from rclpy.executors import ExternalShutdownException
    state_dir = None
    if os.environ.get('AS2_NAV_RECOVERY') == '1':
        base = os.environ.get('RUNTIME_DIRECTORY')
        state_dir = Path(base) if base else Path(os.environ['XDG_RUNTIME_DIR']) / 'as2-navigation'
        state_dir.mkdir(mode=0o700, exist_ok=True)
    maps = MapRuntime(Path(os.environ.get('AS2_HOME', str(Path.home()/'as2_platform')))/'maps/nav',
                      RemoteLauncher(endpoint()), state_dir=state_dir)
    adapter = Navigation(node, lambda text: sender.publish(String(data=text)),
                         lambda: maps.active_map_id)
    adapter.maps = maps
    if state_dir:
        maps.restore()
        adapter.restore_progress(state_dir / 'patrol.json', maps.desired_map)
    node.create_subscription(String, '/uslam/client_command',
                             lambda msg: adapter.command(msg.data), qos_profile_sensor_data)
    crashed = False
    try:
        rclpy.spin(node)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    except BaseException:
        crashed = True
        raise
    finally:
        try:
            if rclpy.ok():
                if crashed:
                    adapter.gate('stop')
                else:
                    adapter.close()
        finally:
            adapter.display.close()
            maps.close(preserve=crashed)
            if not crashed and state_dir:
                adapter.checkpoint.unlink(missing_ok=True)
            adapter.diagnostics.close()
            node.destroy_node()
            if rclpy.ok():
                rclpy.shutdown()


if __name__ == '__main__':
    serve()
