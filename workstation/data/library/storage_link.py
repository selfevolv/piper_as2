"""One storage transaction on the current WebRTC connection."""
from contextlib import contextmanager
from functools import partial
import json
import os
from pathlib import Path
from queue import Empty, Queue
from threading import Lock
from time import monotonic

from communication.webrtc.topics import USLAM_COMMAND, USLAM_REPORT
from scripts.data import as2_storage as storage, storage_wire as wire

PAIRING = Path.home() / ".config/as2/storage.key"
access = Lock()


class StorageBusy(ValueError):
    pass


class Wireless:
    def __init__(self, conn, cipher, command=wire.COMMAND, reply=wire.REPLY):
        self.command, self.reply = command, reply
        self.conn, self.cipher = conn, cipher
        self.session, self.seq = None, 0
        self.responses = Queue()
        self.ticket = None

    def receive(self, message):
        text = message.get("data")
        if isinstance(text, dict):
            text = text.get("data")
        packet = wire.unseal(self.cipher, self.reply, text)
        if packet and len(packet) >= wire.HEADER.size and packet[:16] == self.ticket:
            self.responses.put(packet)

    def window(self, op, offset=0, **fields):
        # A lost acknowledgement must never cause a second deletion.
        attempts = 1 if op == "delete_selected" else 3
        timeout = {"open": 1.5, "overview": 25, "manifest": 600, "delete_selected": 25}.get(op, 2)
        if op in ("manifest", "overview"):
            attempts = 1
        for _ in range(attempts):
            self.seq += 1
            self.ticket = os.urandom(16)
            args = dict(op=op, offset=offset, session=self.session, seq=self.seq, **fields)
            data = self.ticket + json.dumps(args).encode()
            message = wire.seal(self.cipher, self.command, data)
            if len(message) > 14000:
                raise ValueError("uSLAM request too large")
            if self.conn.publish(USLAM_COMMAND, message) is False:
                continue
            parts = {}
            deadline = monotonic() + timeout
            while monotonic() < deadline:
                if not self.conn.is_connected:
                    raise ConnectionError("AS2 disconnected")
                try:
                    packet = self.responses.get(timeout=min(.5, max(0, deadline-monotonic())))
                except Empty:
                    continue
                ticket, index, error, total = wire.HEADER.unpack_from(packet)
                if ticket != self.ticket:
                    continue
                if error:
                    raise ValueError("Operation rejected")
                size = min(total-offset, wire.WINDOW*wire.BLOCK)
                chunk = packet[wire.HEADER.size:]
                if size < 0 or index >= wire.WINDOW or len(chunk) != min(wire.BLOCK, size-index*wire.BLOCK):
                    raise ValueError("Invalid uSLAM frame")
                parts[index] = chunk
                if sum(map(len, parts.values())) == size:
                    return total, b"".join(parts[i] for i in sorted(parts))
        raise TimeoutError("No uSLAM reply")

    def open(self):
        _, session = self.window("open")
        self.session = session.decode("ascii")

    def __call__(self, op, key="", output=None, **fields):
        if op == "delete_selected":
            fields["confirm"] = "permanently-delete-onboard"
        received, total = 0, None
        result = bytearray()
        while total is None or received < total:
            size, block = self.window(op, received, key=key, **fields)
            if total is not None and total != size:
                raise ValueError("Storage result changed")
            total = size
            received += len(block)
            if output is not None:
                output.write(block)
            else:
                result.extend(block)
                op = "more"
        if output is None:
            return json.loads(result)


@contextmanager
def transport(request, preferred=None, *, identity=None):
    session = request.app.state.server.session
    with session.lock:
        conn = session.conn
        connected = conn and conn.is_connected
    if preferred == "wireless":
        from runtime.config.as2_target import current
        from scripts.deployment import ssh
        if not connected or (target := current(conn)).identity != identity:
            raise ConnectionError("AS2 target changed")
        command = [ssh.SSH[0], *ssh.tunnel_options(target), "-o", "UpdateHostKeys=no",
                   "-o", "ClearAllForwardings=yes", *ssh.SSH[1:], "nice -n 19 ionice -c3 python3 -B -"]
        yield partial(storage.remote, command=command), "wireless"
        return
    if preferred != "ssh" and connected and PAIRING.is_file():
        if not access.acquire(blocking=False):
            raise StorageBusy("机载存储正在传输，请稍后刷新")
        try:
            link = Wireless(conn, wire.load_key(PAIRING))
            unsubscribe = conn.subscribe(USLAM_REPORT, link.receive)
            try:
                try:
                    link.open()
                except TimeoutError:
                    if preferred == "rtc":
                        raise
                else:
                    yield link, "rtc"
                    return
            finally:
                unsubscribe()
        finally:
            access.release()
    if preferred == "rtc" or (preferred is None and conn and not conn.ip):
        raise ConnectionError("Storage connection lost")
    storage.ssh.cache_clear()
    yield storage.remote, "ssh"
