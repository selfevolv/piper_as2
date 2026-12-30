from pathlib import Path
import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tests.fixtures.as2_fixture import webrtc_imports


def public():
    from base64 import b64encode
    return "ssh-ed25519 " + b64encode(b"\0\0\0\x0bssh-ed25519\0\0\0\x20" + os.urandom(32)).decode("ascii")


class EnrollmentTests(unittest.TestCase):
    def test_only_current_request_can_install_pinned_host_and_pairing(self):
        with webrtc_imports():
            from runtime.config import orin_ssh as ssh
            from runtime.config.ssh_enrollment import approve, parse_request

        with TemporaryDirectory() as root, patch.object(Path, "home", return_value=Path(root)), \
                patch.object(ssh, "pending", None), patch.object(ssh, "local_device", return_value=("", "")), \
                patch.object(ssh, "settings") as settings, patch.object(ssh, "wired_bind") as wired:
            folder = Path(root) / ".ssh"
            folder.mkdir()
            login, host, secret = public(), public(), os.urandom(32)
            (folder / "alice").touch()
            (folder / "alice.pub").write_text(login + " alice")
            settings.side_effect = lambda: dict(
                hostname=ssh.BOARD if (folder / "config").exists() else "as2-edu",
                user="unitree", port="22", identityfile=str(folder / "alice"))

            def issue():
                request = ssh.setup("enroll", "alice")
                recipient, key = parse_request(request["code"])
                self.assertEqual(login, key)
                return approve(recipient, key, host, secret)

            old, current = issue(), issue()
            with self.assertRaises(ValueError):
                ssh.setup("accept", "alice", approval=old)
            known = folder / "as2_edu_known_hosts"
            self.assertFalse(known.exists())
            other = ssh.BOARD + " " + public()
            known.write_text(other)
            with self.assertRaises(ValueError):
                ssh.setup("accept", "alice", approval=current)
            self.assertEqual(known.read_text(), other)
            self.assertFalse((folder / "config").exists())
            known.unlink()
            result = ssh.setup("accept", "alice", approval=current)
            self.assertTrue(result["paired"] and result["valid"])
            self.assertEqual(known.read_text().strip(), ssh.BOARD + " " + host)
            self.assertIn("IdentityFile ~/.ssh/alice", (folder / "config").read_text())
            self.assertEqual((Path(root) / ".config/as2/ssh.key").read_bytes(), secret)
            with self.assertRaises(ValueError):
                ssh.setup("accept", "alice", approval=current)
            wired.assert_not_called()

    def test_approval_requires_matching_review_on_same_connection_and_cannot_replay(self):
        import asyncio
        import json
        from types import SimpleNamespace

        with webrtc_imports():
            from communication.device.device_api import orin_ssh
            from fastapi import HTTPException
            from runtime.config.as2_target import Target
            from runtime.config.ssh_enrollment import Enrollment, fingerprint
            from starlette.requests import Request

        target = Target("default", "", "", 1234, "binding")
        def peer():
            return SimpleNamespace(serial_number="AS2", is_connected=True, ip="", ssh_target=target,
                                   ssh_lock=asyncio.Lock())

        session = SimpleNamespace(conn=peer())
        server = SimpleNamespace(session=session, server_port=1234)
        request = Request({"type": "http", "app": SimpleNamespace(state=SimpleNamespace(server=server)),
                           "headers": [(b"content-type", b"application/json")]})

        def post(action, **fields):
            request.state.body = json.dumps(dict(action=action, **fields)).encode()
            return asyncio.run(orin_ssh(request))

        login, host, secret = public(), public(), os.urandom(32)
        enrollment = Enrollment(login)
        with TemporaryDirectory() as root, patch.object(Path, "home", return_value=Path(root)), \
                patch("runtime.config.ssh_approval.subprocess.run") as run:
            target.folder.mkdir(parents=True)
            (target.folder / "ssh.key").write_bytes(secret)
            run.return_value = SimpleNamespace(returncode=0, stdout=host.encode(), stderr=b"")
            preview = post("review", code=enrollment.code)
            self.assertEqual(preview["fingerprint"], fingerprint(enrollment.code))
            session.conn = peer()
            with self.assertRaises(HTTPException):
                post("approve", confirmation=preview["confirmation"])
            preview = post("review", code=enrollment.code)
            with self.assertRaises(HTTPException):
                post("approve", confirmation="wrong")
            run.assert_not_called()
            result = post("approve", confirmation=preview["confirmation"])
            self.assertEqual(enrollment.open(login, result["approval"]), (host, secret))
            with self.assertRaises(HTTPException):
                post("approve", confirmation=preview["confirmation"])
            run.assert_called_once()
            self.assertEqual(run.call_args.kwargs["input"], login.encode())
            self.assertIn("--session default 1234 binding", " ".join(run.call_args.args[0]))
