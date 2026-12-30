"""OpenSSH ProxyCommand for one paired AS2. stdout is SSH binary data only."""
import os
from contextlib import contextmanager, suppress
import socket
import subprocess
import time
from pathlib import Path
import sys
from threading import Thread

ROOT = Path(__file__).resolve().parents[2]


def pump(peer, output, token, input_fd=0):
    from scripts.data import ssh_kcp
    from websockets.exceptions import ConnectionClosed

    # Use a socket pair for bounded OS pipe backpressure on Windows as well
    # as POSIX. Only this loop calls KCP. Blocking stdio never delays ACKs.
    transport, stdio = socket.socketpair()
    stream = ssh_kcp.Stream(transport, token)

    def stdin():
        with suppress(OSError):
            while data := os.read(input_fd, 65536):
                stdio.sendall(data)
            stdio.shutdown(socket.SHUT_WR)

    def stdout():
        try:
            while data := stdio.recv(65536):
                output.write(data)
                output.flush()
        except OSError:
            with suppress(OSError):
                stdio.shutdown(socket.SHUT_RDWR)

    reader = Thread(target=stdin, daemon=True)
    writer = Thread(target=stdout, daemon=True)
    reader.start()
    writer.start()
    try:
        while peer.is_connected and time.monotonic() < stream.expires:
            for packet in stream.tick():
                peer.socket.send(packet)
            if stream.got_eof:
                writer.join()
                return
            try:
                reply = peer.socket.recv(timeout=ssh_kcp.INTERVAL/1000)
            except TimeoutError:
                continue
            if not isinstance(reply, bytes):
                raise ConnectionError("Invalid SSH stream packet")
            stream.input(reply)
    except ConnectionClosed:
        return
    finally:
        stream.reset()
        stdio.close()


class SocketPeer:
    """Adapt the existing Wireless request/retry code to the local relay."""

    def __init__(self, socket):
        self.socket = socket

    @property
    def is_connected(self):
        return self.socket.close_code is None

    def publish(self, topic, message):
        # The relay owns the WebRTC handshake. Don't run the reply timer while
        # the shared SDK connection is being re-established.
        self.socket.send(message)
        reply = self.socket.recv()
        if not reply:
            return False
        self.receive({"data": reply})
        return True


def connect(port):
    from websockets.sync.client import connect as open_socket
    from communication.webrtc.ssh_relay import PATH

    host = f"127.0.0.1:{port}"
    # Windows retries a refused loopback SYN for seconds. Limit only the
    # local readiness probe; WebRTC startup and the WS handshake can take longer.
    try:
        sock = socket.create_connection(("127.0.0.1", port), timeout=.1)
    except TimeoutError as exc:
        raise ConnectionRefusedError("Local SSH relay not listening yet") from exc
    try:
        sock.settimeout(None)
        return open_socket(f"ws://{host}{PATH}", sock=sock, origin="http://" + host,
                           proxy=None, compression=None, open_timeout=30, close_timeout=1)
    except BaseException:
        sock.close()
        raise


@contextmanager
def shared_peer(target):
    port = target.relay_port or target.port

    try:
        peer = connect(port)
    except ConnectionRefusedError:
        if target.relay_port:
            raise ConnectionError("AS2 workbench session ended") from None
        process = subprocess.Popen([sys.executable, __file__, "--peer", *sys.argv[1:]], stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        while True:
            try:
                peer = connect(port)
                break
            except ConnectionRefusedError:
                if process.poll() is not None:
                    raise SystemExit("Unable to start local AS2 SSH peer")
                time.sleep(.05)
    with peer:
        if peer.recv(timeout=5) != "ready " + target.identity:
            raise SystemExit("AS2 SSH peer is bound to a different target")
        yield SocketPeer(peer)


def negotiate(peer, cipher):
    from scripts.data import storage_wire as wire
    from data.library.storage_link import Wireless

    link = Wireless(peer, cipher, wire.SSH_COMMAND, wire.SSH_REPLY)
    peer.receive = link.receive
    link.open()
    token = bytes.fromhex(link.session)
    try:
        _, reply = link.window("stream")
    except ValueError as exc:
        raise ConnectionError("Orin rejected KCP. Check the paired SSH service version.") from exc
    if len(token) != 16 or reply != wire.SSH_STREAM + token:
        raise ConnectionError("Invalid SSH stream negotiation")
    return token


def main(target):
    if os.name == "nt":
        import msvcrt
        for fd in (0, 1):
            msvcrt.setmode(fd, os.O_BINARY)
    output = os.fdopen(os.dup(1), "wb")
    # Keep SDK console messages out of the SSH stream.
    with open(os.devnull, "wb") as sink:
        os.dup2(sink.fileno(), 1)
    from scripts.data import ssh_kcp, storage_wire as wire

    try:
        ssh_kcp.library()
    except OSError as exc:
        raise SystemExit("KCP unavailable. Run python scripts/setup/setup_kcp.py") from exc
    cipher = wire.load_key(target.folder/"ssh.key")
    with output, shared_peer(target) as conn:
        pump(conn, output, negotiate(conn, cipher))


if __name__ == "__main__":
    sys.path[:0] = [str(ROOT), str(ROOT / "workstation")]
    from runtime.config.as2_target import Target, configured
    args = sys.argv[1:]
    broker = args[:1] == ["--peer"]
    if broker:
        args = args[1:]
    if not args:
        target = configured()
    elif not broker and len(args) == 4 and args[0] == "--session":
        target = Target(args[1], "", "", int(args[2]), args[3])
        if not 0 < target.relay_port < 65536 or not target.binding:
            raise SystemExit("Invalid AS2 session")
    elif len(args) == 4 and args[0] == "--target":
        target = configured(args[1], args[2])
        if target.identity != args[3]:
            raise SystemExit("AS2 configuration changed during connection")
    else:
        raise SystemExit("Invalid AS2 SSH target")
    if broker:
        from scripts.communication.ssh_peer import serve
        serve(target)
    else:
        main(target)
