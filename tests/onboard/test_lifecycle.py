"""Local supervisor/bridge contract. No ROS, robot endpoint or drive program."""
import asyncio
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

BOARD = Path(__file__).resolve().parents[2] / 'onboard'
sys.path.extend([str(BOARD/'lifecycle'), str(BOARD/'navigation/stack')])
from lifecycle_client import RemoteLauncher, Session
from lifecycle_service import Service
from lifecycle_process import Processes


@unittest.skipUnless(os.name == 'posix', 'Unix service transport')
class LeaseTests(unittest.IsolatedAsyncioTestCase):
    async def test_fault_barrier_disconnect_and_new_owner(self):
        with TemporaryDirectory() as tmp:
            address = str(Path(tmp)/'control.sock')
            service = Service(None, Path(tmp))
            launcher = RemoteLauncher(address)
            stack = Mock(accumulation=None)
            stack.snapshot.return_value = dict(phase='recovering', faultId='first')
            stack.tick.return_value = dict(phase='ready')
            service.start = Mock(return_value=stack)
            processes = Processes(tmp, groups=True)
            self.addCleanup(processes.close)
            processes.start('fixture', [sys.executable, '-c', 'import time; time.sleep(60)'])
            child = processes.children[0][1]
            stack.close.side_effect = processes.close
            async with await asyncio.start_unix_server(service.handle, address):
                client = await asyncio.to_thread(launcher, tmp, 'map')
                with self.assertRaisesRegex(ValueError, '正在使用'):
                    await asyncio.to_thread(launcher, tmp, 'other')
                other = Session(address)
                with self.assertRaises(ValueError):
                    await asyncio.to_thread(other.call, 'close')
                other.disconnect()
                self.assertEqual((await asyncio.to_thread(client.tick))['faultId'], 'first')
                service.advance()
                stack.tick.assert_not_called()
                await asyncio.to_thread(client.tick)
                service.advance()
                stack.tick.assert_called_once()
                client.session.disconnect()
                await asyncio.wait_for(asyncio.to_thread(child.wait), 5)
                self.assertIsNone(service.owner)
                client = await asyncio.to_thread(launcher, tmp, 'map')
                await asyncio.to_thread(client.close)
                self.assertEqual(stack.close.call_count, 2)
                self.assertEqual(service.phase, 'STOPPED')

    def test_restart_between_samples_is_preserved_without_restarting_workloads(self):
        service = Service(None, Path('.'))
        service.observe_unit('bridge', dict(ActiveState='active', NRestarts='0', MainPID='100'))
        service.observe_unit('bridge', dict(ActiveState='active', NRestarts='1', MainPID='200'))
        service.observe_unit('bridge', dict(error='systemd unavailable'))
        self.assertEqual(service.unit_faults['bridge']['previous']['MainPID'], '100')
        self.assertIsNone(service.stack)

    async def test_cleanup_failure_prevents_overlapping_publishers(self):
        service = Service(None, Path('.'))
        service.stack = Mock()
        service.stack.close.side_effect = RuntimeError('still running')
        with self.assertRaisesRegex(RuntimeError, 'still running'):
            await service.release()
        self.assertTrue(service.stopping.is_set())
        with self.assertRaises(ValueError):
            await service.request(object(), dict(op='open', mapId='map'))
