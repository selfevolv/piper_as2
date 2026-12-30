"""Loopback bridge for authenticated SSH frames over WebRTC."""
import asyncio
import json
import secrets
from contextlib import suppress
from pathlib import Path

from starlette.routing import WebSocketRoute
from starlette.websockets import WebSocketDisconnect

from communication.webrtc.topics import USLAM_COMMAND, USLAM_REPORT
from scripts.data import storage_wire as wire

PATH = "/api/ssh/stream"
PORT = 8771


def paired_profile(conn):
    """Match the connected Orin by an authenticated, fresh tunnel reply, never by a default IP."""
    from data.library.storage_link import Wireless
    from runtime.config.as2_target import directory, profile_names

    keys = {}
    for name in profile_names():
        path = directory(name)/"ssh.key"
        if path.is_file():
            keys.setdefault(path.read_bytes(), []).append(name)
    if not keys:
        raise ValueError("本机尚未配对 Orin SSH")
    for key, names in keys.items():
        try:
            cipher = wire.AESGCM(key)
        except ValueError:
            continue
        link = Wireless(conn, cipher, wire.SSH_COMMAND, wire.SSH_REPLY)
        unsubscribe = conn.subscribe(USLAM_REPORT, link.receive)
        try:
            try:
                link.open()
            except TimeoutError:
                continue
            link.window("close")
            if len(names) != 1:
                raise ValueError("多个设备使用相同的 SSH 配对密钥，请检查配对")
            return names[0]
        finally:
            unsubscribe()
    raise ValueError("当前 AS2 未返回有效的 SSH 配对响应，请检查机载隧道服务和配对密钥")


async def resolve(peer, port):
    from runtime.config.as2_target import NeedsPairingCheck, Target, current

    try:
        return current(peer)
    except NeedsPairingCheck:
        pass
    async with peer.ssh_lock:
        # Another reader may have verified the same browser session while we waited.
        try:
            return current(peer)
        except NeedsPairingCheck:
            pass
        address = peer.ip or ""
        try:
            name = await asyncio.to_thread(paired_profile, peer)
        except OSError as exc:
            raise ValueError("无法完成 Orin SSH 配对验证，请检查连接") from exc
        if not peer.is_connected or (peer.ip or "") != address:
            raise ValueError("AS2 连接已切换，请重新检查")
        peer.ssh_target = Target(name, address, "", port, secrets.token_hex(32))
        return current(peer)


async def preview_target(peer, port):
    """Keep live lidar traffic on the browser's existing robot connection."""
    from runtime.config.as2_target import Target

    target = await resolve(peer, port)
    if target.relay_port:
        return target
    # Recheck local pairing on each open. Invalidate proxies from older sessions.
    bound = peer.ssh_target
    if not bound or bound.name != target.name or bound.relay_port != port:
        peer.ssh_target = Target(target.name, "", "", port, secrets.token_hex(32))
    return peer.ssh_target


class Relay:
    def __init__(self, conn, target=None):
        self.target = target
        self.conn = conn
        self.cipher = wire.load_key(target.folder/"ssh.key" if target else Path.home()/".config/as2/ssh.key")
        self.users = 0
        self.reconnect = asyncio.Lock()
        self.pending = {}
        self.streams = {}
        self.loop = asyncio.get_running_loop()
        self.unsubscribe = conn.subscribe(USLAM_REPORT, self.receive)

    def receive(self, message):
        text = message.get("data")
        if isinstance(text, dict):
            text = text.get("data")
        if isinstance(text, str) and text.startswith(wire.SSH_DOWN):
            packet = wire.unseal(self.cipher, wire.SSH_DOWN, text)
            if packet and len(packet) > 16:
                self.loop.call_soon_threadsafe(self.forward, packet[:16], packet[16:])
            return
        packet = wire.unseal(self.cipher, wire.SSH_REPLY, text)
        if packet and len(packet) >= wire.HEADER.size:
            self.loop.call_soon_threadsafe(self.deliver, packet[:16], text)

    def deliver(self, ticket, text):
        future = self.pending.get(ticket)
        if future and not future.done():
            future.set_result(text)

    def forward(self, token, packet):
        queue = self.streams.get(token)
        if queue is not None and not queue.full():
            queue.put_nowait(packet)
        # Never block the SDK callback on a slow local process. KCP only
        # acknowledges delivered segments and recovers missing datagrams.

    async def duplex(self, ws, token, sequence):
        from scripts.data.ssh_kcp import MTU, WINDOW

        # This authenticated loopback WebSocket carries binary KCP datagrams.
        # Only the robot's String topics require the encrypted ASCII envelope.
        output = self.streams[token] = asyncio.Queue(maxsize=WINDOW)

        async def downstream():
            while True:
                await ws.send_bytes(await output.get())

        async def upstream():
            while self.conn.is_connected:
                message = await ws.receive()
                packet = message.get("bytes")
                if not packet or len(packet) > MTU:
                    return
                text = wire.seal(self.cipher, wire.SSH_UP, token + packet)
                self.conn.publish(USLAM_COMMAND, text)

        tasks = [asyncio.create_task(fn()) for fn in (downstream, upstream)]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            self.streams.pop(token, None)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            # Cancelling an OpenSSH child must also stop retransmissions on Orin.
            if self.conn.is_connected:
                close = dict(op="close", session=token.hex(), seq=sequence + 1)
                data = secrets.token_bytes(16) + json.dumps(close).encode()
                with suppress(OSError, RuntimeError):
                    self.conn.publish(USLAM_COMMAND, wire.seal(self.cipher, wire.SSH_COMMAND, data))

    async def ensure_connected(self):
        # A browser-bound proxy may never reconnect to another device.
        if self.target and self.target.relay_port:
            if not self.conn.is_connected:
                raise ConnectionError("AS2 disconnected")
            return
        from communication.webrtc.local_peer import connect_local

        async with self.reconnect:
            if not self.conn.is_connected:
                await asyncio.to_thread(self.conn.close)
                await asyncio.to_thread(connect_local, self.conn, self.conn.ip)

    async def stream(self, ws):
        await ws.send_text("ready " + self.target.identity if self.target else "ready")
        while True:
            message = await ws.receive()
            text = message.get("text")
            if not text:
                return
            raw = wire.unseal(self.cipher, wire.SSH_COMMAND, text)
            if not raw or len(raw) < 18:
                return
            # Only session negotiation uses request/reply.
            await self.ensure_connected()
            ticket = raw[:16]
            if ticket in self.pending:
                return
            response = self.pending[ticket] = self.loop.create_future()
            try:
                self.conn.publish(USLAM_COMMAND, text)
                reply = await asyncio.wait_for(response, 1.5)
            except (asyncio.TimeoutError, ConnectionError):
                # The proxy retries with a fresh authenticated sequence number.
                reply = ""
            finally:
                self.pending.pop(ticket, None)
            await ws.send_text(reply)
            packet = wire.unseal(self.cipher, wire.SSH_REPLY, reply)
            if packet:
                data = packet[wire.HEADER.size:]
                if data.startswith(wire.SSH_STREAM) and len(data) == len(wire.SSH_STREAM)+16:
                    token = data[len(wire.SSH_STREAM):]
                    query = json.loads(raw[16:])
                    if (query.get("session") != token.hex() or type(query.get("seq")) is not int
                            or token in self.streams):
                        return
                    return await self.duplex(ws, token, query["seq"])


async def handle(ws):
    server = ws.app.state.server
    relay = getattr(server, "relay", None)
    shared = relay is not None
    if not shared:
        peer = server.session.conn
        target = getattr(peer, "ssh_target", None)
        if not target or not peer.is_connected or target.relay_port != server.server_port:
            return await ws.close(code=1008)
        relay = Relay(peer, target)
    relay.users += 1
    try:
        await ws.accept()
        await relay.stream(ws)
    except (WebSocketDisconnect, OSError):
        pass
    finally:
        relay.users -= 1
        if not shared:
            relay.unsubscribe()
        with suppress(RuntimeError, OSError, WebSocketDisconnect):
            await ws.close()


route = WebSocketRoute(PATH, handle)
