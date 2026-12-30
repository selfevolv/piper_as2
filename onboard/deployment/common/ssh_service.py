"""Independent paired uSLAM streams to the board's own OpenSSH daemon."""
import json
from pathlib import Path
import socket
import time

if __package__:
    from scripts.data import storage_wire as wire
    from scripts.data import ssh_kcp
else:
    import storage_wire as wire
    import ssh_kcp


class SSHService(wire.Service):
    """A fresh paired session is required before opening a loopback SSH socket."""
    channel = None

    def __init__(self, root, cipher):
        super().__init__(root, cipher, wire.SSH_COMMAND, wire.SSH_REPLY)

    def reset(self):
        if self.channel is not None:
            self.channel.reset()
            self.channel = None

    def read(self, query):
        if query["op"] == "close":
            self.reset()
            self.session = None
            return 0, b""
        if query["op"] != "stream":
            raise ValueError("Expected SSH stream negotiation")
        # A retry following a lost reply reuses the original socket and KCP state.
        token = bytes.fromhex(self.session)
        if self.channel is None:
            sock = socket.create_connection(("127.0.0.1", 22), timeout=3)
            try:
                self.channel = ssh_kcp.Stream(sock, token)
            except Exception:
                sock.close()
                raise
        data = wire.SSH_STREAM + token
        return len(data), data


class SSHMultiplexer(wire.Service):
    interval = ssh_kcp.INTERVAL / 1000
    window = ssh_kcp.WINDOW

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
            if now > (stream.channel or stream).expires:
                self.sessions.pop(key).reset()

    def respond(self, text):
        if text.startswith('"' + wire.SSH_UP):
            try:
                text = json.loads(text)
            except ValueError:
                return
        if not text.startswith(wire.SSH_UP):
            yield from super().respond(text)
            return
        raw = wire.unseal(self.cipher, wire.SSH_UP, text)
        if not raw or len(raw) <= 16:
            return
        key = raw[:16].hex()
        stream = self.sessions.get(key)
        if stream and stream.channel:
            try:
                stream.channel.input(raw[16:])
                stream.expires = stream.channel.expires
            except (OSError, ValueError):
                self.sessions.pop(key).reset()

    def tick(self):
        for key, stream in list(self.sessions.items()):
            channel = stream.channel
            if channel is None:
                continue
            try:
                for packet in channel.tick():
                    yield wire.seal(self.cipher, wire.SSH_DOWN, channel.token + packet)
                if channel.finished:
                    self.sessions.pop(key).reset()
            except (OSError, ValueError):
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
