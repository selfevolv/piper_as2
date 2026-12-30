"""Isolated Orin snapshots. No SSH or robot access."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.deployment import orin
from tests.fixtures.as2_fixture import webrtc_imports


class OrinTests(unittest.TestCase):
    def test_wireless_login_checks_only_account_on_paired_target(self):
        import asyncio
        from types import SimpleNamespace
        with webrtc_imports():
            from communication.device.device_api import orin_ssh
            from fastapi import HTTPException
            from runtime.config import as2_target, orin_ssh as config
            from starlette.requests import Request

        target = as2_target.Target("second", "", "", 1234, "binding")
        peer = SimpleNamespace(serial_number="AS2", is_connected=True, ip="", ssh_target=target,
                               ssh_lock=asyncio.Lock())
        server = SimpleNamespace(session=SimpleNamespace(conn=peer), server_port=1234)
        request = Request({"type": "http", "app": SimpleNamespace(state=SimpleNamespace(server=server)),
                           "headers": [(b"content-type", b"application/json")]})
        request.state.body = b'{"action":"wireless"}'
        cfg = dict(hostname=config.BOARD, user="unitree", port="22")
        with TemporaryDirectory() as tmp, patch.object(Path, "home", return_value=Path(tmp)), \
                patch.object(config, "settings", return_value=cfg), patch.object(config, "local_device"), \
                patch.object(config.subprocess, "run") as run, patch.object(orin, "query") as query:
            run.return_value = SimpleNamespace(returncode=0, stdout=b"unitree\n", stderr=b"")
            self.assertEqual(asyncio.run(orin_ssh(request))["target"], "AS2")
            run.assert_called_once()
            args = run.call_args.args[0]
            self.assertIn("--session second 1234 binding", " ".join(args))
            self.assertEqual(args[-2:], ["as2-edu", "id -un"])
            query.assert_not_called()
            run.return_value.stdout = b"other\n"
            with self.assertRaises(HTTPException):
                asyncio.run(orin_ssh(request))

    def test_shared_hotspot_address_requires_distinct_paired_targets(self):
        from types import SimpleNamespace
        with webrtc_imports():
            from runtime.config import as2_config, as2_target
        with TemporaryDirectory() as tmp, patch.object(Path, "home", return_value=Path(tmp)), \
                patch.object(as2_config, "ENV_FILE", Path(tmp)/"default.env"):
            a, b = "a"*32, "b"*32
            def profile(name, key):
                folder = as2_target.directory(name)
                folder.mkdir(parents=True, exist_ok=True)
                path = as2_config.ENV_FILE if name == "default" else folder/"device.env"
                path.write_text(f"UNITREE_ROBOT_IP=192.168.12.1\nUNITREE_AES_KEY={key}\n")
                (folder/"ssh.key").write_bytes(bytes.fromhex(key)*2)

            profile("default", a)
            peer = SimpleNamespace(ip="192.168.12.1", is_connected=True, link_mode="AP",
                                   ssh_key_id=as2_target.key_id(b))
            with self.assertRaises(ValueError):
                as2_target.current(peer)
            profile("second", b)
            second = as2_target.current(peer)
            self.assertEqual(second.alias, "as2-second")
            self.assertEqual(second.folder, as2_target.directory("second"))
            self.assertNotIn(b, str(orin.ssh.tunnel_options(second)))
            peer.ssh_key_id = as2_target.key_id(a)
            first = as2_target.current(peer)
            self.assertNotEqual(first.identity, second.identity)
            self.assertNotEqual(first.port, second.port)
            peer.ip = "192.168.110.45"
            self.assertEqual(as2_target.current(peer).ip, peer.ip)
            profile("second", a)
            with self.assertRaises(ValueError):
                as2_target.current(peer)

    def test_uncommitted_missing_and_old_process_are_independent(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"slam.py"
            path.write_bytes(b"local edit")
            remote = dict(state="active", installed="slam-new", running="slam-old",
                          hashes={"slam.py": hashlib.sha256(b"local edit").hexdigest()})

            def snapshot(*args):
                return {"modules": {"slam": remote.copy()}}

            with patch.object(orin, "read_remote", snapshot), patch.object(orin, "package_files", return_value=[path]):
                def current():
                    data = orin.query("wireless", "diff", "slam")
                    return next(m for m in data["modules"] if m["id"] == "slam")

                row = current()
                self.assertTrue(row["match"])
                self.assertFalse(row["active_match"])
                path.write_bytes(b"another edit")
                self.assertEqual(current()["changes"][0]["path"], "slam.py")
                path.unlink()
                remote["running"] = None
                row = current()
                self.assertIsNone(row["match"])
                self.assertIsNone(row["active_match"])
                self.assertIsNone(row["local"])

    def test_persistent_details_do_not_scan_other_modules_or_accept_shell_input(self):
        from unittest.mock import Mock
        session = Mock()
        session.run.return_value = [json.dumps({"modules": {"ssh": {"logs": "sample"}}})]
        with patch.object(orin.releases, "credentials", return_value="true"):
            for name in ("../other", "ssh; id"):
                with self.assertRaises(ValueError):
                    orin.query("wireless", "logs", name, session=session)
            session.run.assert_not_called()
            result = orin.query("wireless", "logs", "ssh", session=session)
            self.assertEqual([row["id"] for row in result["modules"]], ["ssh"])
            self.assertEqual(result["modules"][0]["logs"], "sample")
            self.assertNotIn("as2-navigation.service", session.run.call_args.args[0])

    def test_auto_only_switches_for_missing_ethernet(self):
        with patch.object(orin, "read_remote", side_effect=[
            orin.ssh.WiredUnavailable("no cable"), {"modules": {}},
            RuntimeError("Host key verification failed"), {"modules": {}},
        ]) as read:
            self.assertEqual(orin.query("auto")["transport"], "wireless")
            self.assertFalse(orin.query("auto")["reachable"])
            self.assertEqual(orin.query("auto")["transport"], "wired")
            self.assertEqual([call.args[0] for call in read.call_args_list],
                             ["wired", "wireless", "wired", "wired"])

    def test_dashboard_rejects_custom_command_and_returns_unknown_offline(self):
        with webrtc_imports():
            from communication.orin.orin_api import orin_status
            from fastapi import HTTPException
            from starlette.requests import Request

        def post(**data):
            request = Request({"type": "http", "headers": [(b"content-type", b"application/json")]})
            request.state.body = json.dumps(dict(transport="wired", **data)).encode()
            return orin_status(request)

        with patch.object(orin, "read_remote", side_effect=OSError("offline")) as remote:
            with self.assertRaises(HTTPException):
                post(view="logs", module="nav", command="whoami")
            with self.assertRaises(HTTPException):
                post(view="logs", module="../other")
            remote.assert_not_called()
            data = post()
            self.assertFalse(data["reachable"])
            self.assertTrue(all(m["state"] == "unknown" and m["match"] is None for m in data["modules"]))
