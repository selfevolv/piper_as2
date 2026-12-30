"""KCP's message API over paired uSLAM, with TCP backpressure at each end."""
import ctypes as c
from collections import deque
from functools import lru_cache
import os
from pathlib import Path
import socket
import time

if __package__:
    from scripts.data import storage_wire as wire
else:
    import storage_wire as wire

# The existing uSLAM envelope admits up to 14000 ASCII characters. Leave
# room for prefix, AES-GCM nonce/tag and the random session identifier.
MTU = ((wire.TEXT_LIMIT - max(len(wire.SSH_UP), len(wire.SSH_DOWN))) // 4) * 3 - 12 - 16 - 16
MSS = MTU - 24   # IKCP_OVERHEAD
WINDOW = 32      # upstream IKCP_WND_SND
INTERVAL = 10    # milliseconds, minimum supported ikcp_nodelay interval
OUTPUT = c.CFUNCTYPE(c.c_int, c.c_void_p, c.c_int, c.c_void_p, c.c_void_p)


@lru_cache(None)
def library():
    root = Path(__file__).resolve().parent
    if __package__:
        root = root.parents[1] / ".cache/ikcp-1.7.1"
    lib = c.CDLL(str(root / ("ikcp.dll" if os.name == "nt" else "libikcp.so")))
    ptr, size = c.c_void_p, c.c_int
    signatures = {
        "create": (ptr, c.c_uint32, ptr), "release": (None, ptr),
        "setoutput": (None, ptr, OUTPUT), "setmtu": (size, ptr, size),
        "nodelay": (size, ptr, size, size, size, size),
        "send": (size, ptr, ptr, size), "input": (size, ptr, ptr, c.c_long),
        "recv": (size, ptr, ptr, size), "update": (None, ptr, c.c_uint32),
        "flush": (None, ptr),
        "waitsnd": (size, ptr), "peeksize": (size, ptr),
    }
    for name, (result, *args) in signatures.items():
        fn = getattr(lib, "ikcp_"+name)
        fn.restype, fn.argtypes = result, args
    return lib


class Stream:
    """One serial owner. KCP owns ACKs, ordering, retransmission and congestion."""
    def __init__(self, sock, token):
        self.sock = sock
        sock.setblocking(False)
        self.token = token
        self.pending = b""
        self.sent_eof = self.got_eof = False
        self.expires = time.monotonic() + 120
        self.lib = library()
        self.packets = deque()
        queue = self.packets

        @OUTPUT
        def output(data, length, control, user):
            queue.append(c.string_at(data, length))
            return 0

        self.output = output
        self.ctx = self.lib.ikcp_create(int.from_bytes(token[:4], 'little'), None)
        if not self.ctx:
            raise MemoryError
        self.lib.ikcp_setoutput(self.ctx, output)
        if self.lib.ikcp_setmtu(self.ctx, MTU) < 0:
            self.reset()
            raise OSError("Cannot configure KCP MTU")
        # Fast resend on two duplicate ACKs. nc=0 keeps congestion control on.
        self.lib.ikcp_nodelay(self.ctx, 1, INTERVAL, 2, 0)

    def reset(self):
        if self.ctx:
            self.lib.ikcp_release(self.ctx)
            self.ctx = None
        self.sock.close()

    def input(self, packet):
        if len(packet) > MTU or self.lib.ikcp_input(self.ctx, packet, len(packet)) < 0:
            raise ValueError("Invalid KCP packet")
        self.expires = time.monotonic() + 120

    def tick(self):
        kcp, ctx = self.lib, self.ctx
        # Never pop more messages when the local socket can't drain. KCP
        # will advertise its actual free receive window to the sender.
        while not self.got_eof:
            if not self.pending:
                size = kcp.ikcp_peeksize(ctx)
                if size < 0:
                    break
                buf = c.create_string_buffer(size)
                if kcp.ikcp_recv(ctx, buf, size) != size:
                    raise ValueError("Invalid KCP message length")
                if not size:  # ordered half-close
                    self.sock.shutdown(socket.SHUT_WR)
                    self.got_eof = True
                    break
                self.pending = buf.raw
            try:
                written = self.sock.send(self.pending)
            except BlockingIOError:
                break
            if not written:
                raise ConnectionError("SSH socket closed")
            self.pending = self.pending[written:]
        while not self.sent_eof and kcp.ikcp_waitsnd(ctx) < WINDOW:
            try:
                data = self.sock.recv(MSS)
            except BlockingIOError:
                break
            if kcp.ikcp_send(ctx, data, len(data)) < 0:
                raise OSError("KCP enqueue failed")
            self.sent_eof = not data
        kcp.ikcp_update(ctx, int(time.monotonic()*1000))
        if self.got_eof:
            kcp.ikcp_flush(ctx)
        while self.packets:
            yield self.packets.popleft()

    @property
    def finished(self):
        return self.sent_eof and self.got_eof and not self.lib.ikcp_waitsnd(self.ctx)
