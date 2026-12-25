"""Deployment boundaries without an SSH connection or a robot."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from scripts.deployment import releases, release_history


class ReleaseTransport(unittest.TestCase):
    def test_only_missing_files_are_sent_but_entire_release_is_verified(self):
        with TemporaryDirectory() as tmp:
            files = [Path(tmp) / name for name in ("cbf.py", "cbf_preview.py")]
            for path in files:
                path.write_text(path.name)
            remote, scp = Mock(return_value="cbf.py\n"), Mock()
            opts = ["-o", "ProxyCommand=paired"]
            with patch.object(releases, "credentials", return_value="check-pairing"):
                releases.publish("cbf", files, opts, remote, scp)
            scp.assert_called_once_with([files[0]], unittest.mock.ANY, opts)
            prepare, commit = remote.call_args_list
            self.assertIn("check-pairing", prepare.args[0])
            self.assertIn(releases.manifest(files), commit.args[0])
            self.assertIn("systemd-run --user", commit.args[0])
            self.assertIn("NoNewPrivileges=yes", commit.args[0])
            self.assertLess(commit.args[0].index("sha256sum --quiet"), commit.args[0].index("systemctl --user restart"))

    def test_upload_failure_never_submits_job(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "cbf.py"
            path.write_bytes(b"sample")
            remote = Mock(return_value="cbf.py\n")
            with self.assertRaises(ConnectionError):
                releases.publish("cbf", [path], None, remote, Mock(side_effect=ConnectionError))
            prepare, failed = remote.call_args_list
            self.assertTrue(prepare.kwargs["capture"])
            self.assertIn("mark finish 1", failed.args[0])
            self.assertNotIn("systemd-run", failed.args[0])

    def test_history_survives_overlapping_uploads_and_preserves_exit_evidence(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"logs").mkdir()
            first, second = "1"*32, "2"*32
            for token in (first, second):
                job = dict(action="install", module="install", release="releases/"+token[:12],
                           service=dict(link="current", unit=""), hashes={"source.py": "a"*64})
                release_history.record(root, token, "upload", job)
            release_history.record(root, first, "verify")
            (root/"logs"/f"deploy-{first}.log").write_text("digest mismatch")
            release_history.record(root, first, "finish", status=2)
            latest = release_history.report(root, releases.LINKS, offset=0)
            self.assertEqual(latest["token"], second)
            self.assertEqual(latest["result"], "pending")
            self.assertEqual({j["token"] for j in latest["history"]}, {first, second})
            detail = release_history.report(root, releases.LINKS, first)
            self.assertEqual((detail["phase"], detail["exit"], detail["reason"]), ("verify", 2, "digest mismatch"))
            self.assertEqual(detail["changes"], ["source.py"])
            release_history.record(root, second, "finish", status=0)
            done = release_history.report(root, releases.LINKS, second)
            self.assertFalse(done["installed_match"])
            self.assertNotIn("active_match", done)
            with self.assertRaises(ValueError):
                releases.status_script("../other")

    def test_unpaired_wireless_rollback_does_not_contact_device(self):
        with TemporaryDirectory() as tmp, patch.object(Path, "home", return_value=Path(tmp)):
            remote = Mock()
            with self.assertRaises(SystemExit):
                releases.publish("nav-rollback", (), ["-o", "ProxyCommand=paired"], remote, Mock())
            remote.assert_not_called()
