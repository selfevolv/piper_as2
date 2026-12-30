"""Lost negotiation replies must never create a second SSH socket."""
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from onboard.deployment.common.ssh_service import SSHMultiplexer, ssh_kcp, wire


class SSHStream(unittest.TestCase):
    def test_paired_stream_retry_and_expiry(self):
        cipher = wire.AESGCM(os.urandom(32))
        mux = SSHMultiplexer(Path("."), cipher)

        def command(**query):
            ticket = os.urandom(16)
            request = wire.seal(cipher, wire.SSH_COMMAND, ticket + json.dumps(query).encode())
            replies = list(mux.respond(request))
            if replies:
                reply = wire.unseal(cipher, wire.SSH_REPLY, replies[0])
                self.assertEqual(reply[:16], ticket)
                return reply[wire.HEADER.size:]

        with patch.object(ssh_kcp, "Stream") as stream, patch("socket.create_connection") as connect:
            session = command(op="open").decode()
            self.assertIsNone(command(op="stream", session=os.urandom(16).hex(), seq=1))
            connect.assert_not_called()
            for seq in (1, 2):
                self.assertEqual(command(op="stream", session=session, seq=seq),
                                 wire.SSH_STREAM + bytes.fromhex(session))
            self.assertIsNone(command(op="stream", session=session, seq=2))
            connect.assert_called_once_with(("127.0.0.1", 22), timeout=3)
            stream.assert_called_once_with(connect.return_value, bytes.fromhex(session))
            stream.return_value.expires = 0
            mux.expire()
            stream.return_value.reset.assert_called_once()
            self.assertFalse(mux.sessions)
