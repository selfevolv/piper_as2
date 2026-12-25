"""Independent paired uSLAM streams to the board's own OpenSSH daemon."""
import base64
from pathlib import Path
import select
import socket
import time

if __package__:
    from scripts.data import storage_wire as wire
else:
    import storage_wire as wire


class SSHService(wire.Service):
    stream = None

    def __init__(self, root, cipher):
        super().__init__(root, cipher, wire.SSH_COMMAND, wire.SSH_REPLY)

    def reset(self):
        if self.stream is not None:
            self.stream.close()
            self.stream = None
        self.turn = 0
        self.cached = None

    def read(self, query):
        if query["op"] == "close":
            self.reset()
            self.session = None
            return 0, b""
        turn = query["turn"]
        if query["op"] != "exchange" or type(turn) is not int or turn < 1:
            raise ValueError("Bad exchange")
        # An authenticated retry has a new wire sequence but the same stream turn.
        if turn == self.turn:
            return self.cached
        if turn != self.turn + 1:
            raise ValueError("Out of order")
        data = base64.b64decode(query["block"], validate=True)
        try:
            if self.stream is None:
                self.stream = socket.create_connection(("127.0.0.1", 22), timeout=3)
            if data:
                self.stream.sendall(data)
            ready, _, _ = select.select([self.stream], [], [], 0)
            packet = b"\0"
            if ready:
                incoming = self.stream.recv(wire.BLOCK - 1)
                packet = b"\0" + incoming if incoming else b"\1"
        except OSError:
            self.reset()
            self.session = None
            raise
        self.turn = turn
        self.cached = len(packet), packet
        return self.cached


class SSHMultiplexer(wire.Service):
    def __init__(self, root, cipher):
        self.sessions = {}
        super().__init__(root, cipher, wire.SSH_COMMAND, wire.SSH_REPLY)

    def reset(self):
        for stream in self.sessions.values():
            stream.reset()
        self.sessions.clear()

    def expire(self):
        now = time.monotonic()
        for key, stream in list(self.sessions.items()):
            if now > stream.expires:
                self.sessions.pop(key).reset()

    def answer(self, ticket, query):
        if query.get("op") == "open":
            stream = SSHService(self.root, self.cipher)
            frames = list(stream.answer(ticket, query))
            self.sessions[stream.session] = stream
            yield from frames
            return
        key = query.get("session")
        if not isinstance(key, str) or key not in self.sessions:
            return
        stream = self.sessions[key]
        try:
            yield from stream.answer(ticket, query)
        finally:
            if stream.session is None:
                self.sessions.pop(key, None)


if __name__ == "__main__":
    home = Path.home() / "as2_platform"
    service = SSHMultiplexer(home, wire.load_key(home / "config/ssh.key"))
    wire.spin(service, "as2_ssh", service.expire)
