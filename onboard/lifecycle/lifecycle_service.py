"""Long-lived user service. A task bridge connection owns one verified map at a time."""
import asyncio
import json
import os
from pathlib import Path
import signal
import socket
import time

from lifecycle_client import endpoint
from lifecycle_component import component_states
from nav_runtime import identity, map_files, verify_files


async def unit_state(unit, *scope):
    # Query the owning manager. The system SLAM watchdog and user bridge retain
    # their existing restart policy even when no map is selected.
    env = os.environ.copy()
    env.pop('LD_LIBRARY_PATH', None)
    try:
        proc = await asyncio.create_subprocess_exec(
            '/usr/bin/systemctl', *scope, 'show', unit,
            '--property=ActiveState,SubState,Result,MainPID,NRestarts,ExecMainStatus,ExecMainCode',
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env)
        data, error = await proc.communicate()
    except OSError as exc:
        return {'error': str(exc)}
    if proc.returncode:
        return {'error': error.decode().strip()}
    return dict(line.split('=', 1) for line in data.decode(errors='replace').splitlines() if '=' in line)


class Service:
    def __init__(self, launch, root):
        self.launch = launch
        self.root = root
        self.stack = self.owner = None
        self.stopping = asyncio.Event()
        self.cleanup_error = None
        self.lock = asyncio.Lock()
        self.ack = None
        self.phase = 'STOPPED'
        self.last_fault = None
        self.units = {}
        self.unit_faults = {}

    def observe_unit(self, name, current):
        previous = self.units.get(name, {})
        self.units[name] = current
        if 'error' in current:
            return
        restarted = int(current.get('NRestarts', 0)) > int(previous.get('NRestarts', 0))
        failed = current.get('ActiveState') == 'failed' or current.get('Result') not in (None, 'success')
        if restarted or (failed and previous != current):
            event = dict(name=name, at=time.monotonic(), previous=previous, current=current)
            self.unit_faults[name] = event
            print(json.dumps({'unitFault': event}, ensure_ascii=False), flush=True)

    async def monitor_units(self):
        # systemd owns these restart counters. A quick restart between samples
        # remains visible without another watchdog or a second restart request.
        while not self.stopping.is_set():
            mapping, bridge = await asyncio.gather(unit_state('as2-onboard.service'),
                                                    unit_state('as2-navigation.service', '--user'))
            self.observe_unit('mapping', mapping)
            self.observe_unit('bridge', bridge)
            await asyncio.sleep(5)

    def start(self, key):
        folder = self.root / identity(key)
        if folder.is_symlink():
            raise ValueError('机载地图目录无效')
        manifest = json.loads((folder / 'manifest.json').read_bytes())
        verify_files(folder, map_files(folder, key, manifest['sha']))
        return self.launch(folder, key)

    async def release(self):
        stack, self.stack = self.stack, None
        self.ack = self.owner = None
        if stack is not None:
            self.phase = 'STOPPING'
            try:
                await asyncio.to_thread(stack.close)
                self.phase = 'STOPPED'
            except Exception as exc:
                # Never overlap old and new publishers after uncertain cleanup.
                self.phase = 'FAILED'
                self.cleanup_error = exc
                self.stopping.set()
                raise

    def advance(self):
        if self.stack is None:
            return
        state = self.stack.snapshot()
        # Let the task layer observe and interrupt a failed route before rebuilding.
        if state.get('phase') == 'recovering' and state.get('faultId') != self.ack:
            return
        state = self.stack.tick()
        self.phase = {'localizing': 'STARTING', 'error': 'FAILED', 'recovering': 'RECOVERING',
                      'ready': 'READY'}[state['phase']]
        event = state.get('lastFault')
        if event and event != self.last_fault:
            self.last_fault = event
            print(json.dumps({'fault': event}, ensure_ascii=False), flush=True)

    async def monitor(self):
        while not self.stopping.is_set():
            self.advance()
            await asyncio.sleep(.5)

    async def request(self, peer, data):
        op = data['op']
        if op == 'status':
            runtime = self.stack.snapshot() if self.stack else {'phase': 'idle'}
            return dict(units=self.units, unitFaults=self.unit_faults, lastFault=self.last_fault,
                        runtime=runtime, state=self.phase, components=component_states(runtime))
        if op == 'open':
            async with self.lock:
                if self.owner or self.stopping.is_set():
                    raise ValueError('导航实例正在使用或关闭')
                self.phase = 'STARTING'
                try:
                    self.stack = await asyncio.to_thread(self.start, data['mapId'])
                except Exception as exc:
                    self.last_fault = dict(name='startup', error=str(exc), mapId=data.get('mapId'))
                    print(json.dumps({'fault': self.last_fault}, ensure_ascii=False), flush=True)
                    self.phase = 'FAILED'
                    raise
                self.owner = peer
            return {}
        if self.owner is not peer:
            raise ValueError('该连接未持有导航实例')
        if op == 'close':
            async with self.lock:
                await self.release()
            return {}
        if op == 'snapshot':
            self.ack = data.get('ack')
            history = self.stack.accumulation
            return dict(runtime=self.stack.snapshot(),
                        history=str(history.path) if history and not history.error else None)
        raise ValueError('未知生命周期请求')

    async def handle(self, reader, writer):
        try:
            while line := await reader.readline():
                try:
                    reply = await self.request(writer, json.loads(line))
                except Exception as exc:
                    reply = dict(failure=str(exc))
                writer.write(json.dumps(reply).encode() + b'\n')
                await writer.drain()
        except ConnectionError:
            pass
        finally:
            async with self.lock:
                if self.owner is writer:
                    await self.release()
            writer.close()


async def run(service, node):
    import rclpy
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, service.stopping.set)
    server = await asyncio.start_unix_server(service.handle, endpoint())
    async with server:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as notify:
            address = os.environ.pop('NOTIFY_SOCKET')
            notify.sendto(b'READY=1', '\0'+address[1:] if address.startswith('@') else address)
        spin = asyncio.create_task(asyncio.to_thread(rclpy.spin, node))
        monitor = asyncio.create_task(service.monitor())
        units = asyncio.create_task(service.monitor_units())
        stop = asyncio.create_task(service.stopping.wait())
        try:
            done, _ = await asyncio.wait([spin, monitor, units, stop], return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            service.stopping.set()
            server.close()
            async with service.lock:
                await service.release()
            rclpy.try_shutdown()
            await spin
        if spin in done and stop not in done:
            raise RuntimeError('Lifecycle ROS executor stopped unexpectedly')
        if service.cleanup_error:
            raise service.cleanup_error


def main():
    import rclpy
    from rclpy.signals import SignalHandlerOptions
    from nav_stack import StackLauncher
    rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
    node = rclpy.create_node('as2_lifecycle')
    root = Path(os.environ.get('AS2_HOME', Path.home()/'as2_platform'))/'maps/nav'
    try:
        asyncio.run(run(Service(StackLauncher(node), root), node))
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
