"""Private, connection-scoped navigation instance. No motion commands on this channel."""
import json
import os
from pathlib import Path
import socket


def endpoint():
    return str(Path(os.environ['XDG_RUNTIME_DIR']) / 'as2-lifecycle' / 'control.sock')


class Session:
    def __init__(self, address):
        self.sock = socket.socket(socket.AF_UNIX)
        try:
            self.sock.connect(address)
            self.reader = self.sock.makefile('rb')
        except BaseException:
            self.sock.close()
            raise

    def call(self, op, **fields):
        self.sock.sendall(json.dumps(dict(op=op, **fields)).encode() + b'\n')
        line = self.reader.readline()
        if not line:
            raise ConnectionError('生命周期服务已断开')
        reply = json.loads(line)
        if 'failure' in reply:
            raise ValueError(reply['failure'])
        return reply

    def disconnect(self):
        self.reader.close()
        self.sock.close()


class RemoteStack:
    def __init__(self, launcher, map_id):
        self.launcher = launcher
        self.session = Session(launcher.address)
        self.ack = self.accumulation = None
        try:
            self.session.call('open', mapId=map_id)
        except BaseException:
            self.session.disconnect()
            raise

    def tick(self):
        try:
            reply = self.session.call('snapshot', ack=self.ack)
        except (ValueError, OSError) as exc:
            self.launcher.lost = exc
            raise
        state = reply['runtime']
        self.ack = state.get('faultId')
        path = reply.get('history')
        if self.accumulation and str(self.accumulation.path) != path:
            self.accumulation.close()
            self.accumulation = None
        if path and not self.accumulation:
            from nav_accumulated import HistoryReader
            self.accumulation = HistoryReader(Path(path))
        return state

    def close(self):
        if self.accumulation:
            self.accumulation.close()
        try:
            self.session.call('close')
        except (ValueError, OSError) as exc:
            self.launcher.lost = exc
            raise
        finally:
            self.session.disconnect()


class RemoteLauncher:
    def __init__(self, address):
        self.address = address
        self.lost = None

    def __call__(self, directory, map_id):
        try:
            return RemoteStack(self, map_id)
        except OSError as exc:
            self.lost = exc
            raise


if __name__ == '__main__':
    session = Session(endpoint())
    try:
        print(json.dumps(session.call('status'), ensure_ascii=False, indent=2))
    finally:
        session.disconnect()
