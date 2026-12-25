"""Own the local SDK connection shared by SSH, SCP and SFTP."""
import asyncio
from contextlib import asynccontextmanager
import logging
import os

from communication.http.local_http import LocalServer
from communication.webrtc.ssh_relay import Relay, route
from communication.webrtc.local_peer import connect_local
from unitree_webrtc_sdk import RobotConnection


class PeerServer(LocalServer):
    @asynccontextmanager
    async def lifespan(self, app):
        async with super().lifespan(app):
            self.relay = Relay(self.conn, getattr(self, "target", None))
            self.cleanup.callback(self.relay.unsubscribe)
            loop = asyncio.get_running_loop()
            idle = loop.time()
            task = asyncio.create_task(self.watch(idle))
            try:
                yield
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def watch(self, idle):
        loop = asyncio.get_running_loop()
        while True:
            await asyncio.sleep(1)
            if self.relay.users:
                idle = loop.time()
            elif loop.time() - idle > 3:
                self.runner.should_exit = True
                return


def serve(target):
    # Bind before creating ICE. Concurrent first clients race only for this
    # loopback port; the winning process owns the peer until the last user exits.
    try:
        server = PeerServer(target.port, [route])
    except OSError:
        return
    with server:
        server.target = target
        ip, key = target.ip, target.key
        logging.disable(logging.CRITICAL)
        os.environ["NO_PROXY"] = "*"
        method = "LocalAP" if ip == "192.168.12.1" else "LocalSTA"
        server.conn = RobotConnection(ip=ip, method=method, robot="As2", aes_key=key)
        server.cleanup.callback(server.conn.close)
        connect_local(server.conn, ip)
        server.serve("AS2 SSH")
