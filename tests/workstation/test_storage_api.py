"""Temporary Orin home, simulated SSH and actual loopback dashboard routes."""
import contextlib
import io
import json
import unittest

from scripts.data import as2_storage as tool
from pathlib import Path
import os
import sys
import tempfile
from unittest.mock import Mock, patch

from tests.fixtures.as2_fixture import LoopbackCase, webrtc_imports

with webrtc_imports():
    from app.dashboard.dashboard import make_server
    from data.library import storage_api as api


class StorageAPI(LoopbackCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.archive = self.base / "recordings"
        self.key = "record-abcdef123456"
        self.original = self.base / "as2_platform/recordings" / self.key
        self.original.mkdir(parents=True)
        (self.original / "part.db3").write_bytes(b"raw")
        (self.original / "metadata.yaml").write_text("  duration:\n    nanoseconds: 3000000000\n")
        for change in [
            patch.dict(os.environ, HOME=str(self.base), USERPROFILE=str(self.base),
                       AS2_RESOURCE_HOME=str(self.base), AS2_RECORDINGS=str(self.base / "old")),
            patch.object(api.storage, "ARCHIVE", self.archive),
            patch.object(api, "roots", return_value=[self.base]),
            patch.object(api.storage, "ssh", return_value=[sys.executable, "-B", "-"]),
        ]:
            change.start()
            self.addCleanup(change.stop)
        self.serve(make_server(0))

    def wireless(self):
        from tests.fixtures.as2_fixture import FakeAS2
        from data.library import storage_link
        from onboard.data.storage_service import StorageService
        from scripts.data import storage_wire as wire
        path = self.base / "storage.key"
        path.write_bytes(os.urandom(32))
        self.enterContext(patch.object(storage_link, "PAIRING", path))
        service = StorageService(self.base/"as2_platform", wire.load_key(path))

        class Peer(FakeAS2):
            drop = disconnect = False
            link_mode = "AP"

            def publish(peer, topic, text):
                self.assertEqual(topic, "rt/uslam/client_command")
                self.assertNotIn("part.db3", text)
                peer.sent.append(text)
                replies = list(service.respond(json.dumps(text)))
                if len(replies) > 1 and peer.disconnect:
                    peer.is_connected = False
                    return
                if len(replies) > 1 and peer.drop:
                    peer.drop = False
                    replies.pop()
                callback = peer.callbacks["rt/uslam/server_log"]
                for reply in reversed(replies):
                    callback({"data": {"data": reply}})
        peer = Peer(threaded=False)
        self.app.session.conn = peer
        return peer, service

    def test_progress_uses_current_orin_session_and_rejects_changed_target(self):
        from types import SimpleNamespace
        from runtime.config import as2_target

        peer, _ = self.wireless()
        target = SimpleNamespace(identity="a"*64, name="paired")
        calls = []

        def read(script):
            calls.append(script)
            scope = {}
            with contextlib.redirect_stdout(io.StringIO()) as out:
                exec(script.split("\n", 1)[1].rsplit("\nPY", 1)[0], scope)
            return out.getvalue().splitlines()

        self.app.session.orin_reader = (peer, SimpleNamespace(target=target, run=read))
        with patch.object(as2_target, "current", return_value=target):
            raw = self.request("/api/storage/scan/orin", {"progress": True})
            disk, listing = map(json.loads, raw.splitlines())
            self.assertNotIn("rows", disk)
            self.assertGreater(disk["total"], 0)
            self.assertEqual(listing["channel"], "wireless")
            self.assertEqual(listing["details"][self.key]["duration"], 3)
            self.assertEqual(len(calls), 2)
            self.assertFalse(peer.sent)
            self.request("/api/storage/delete-selected", dict(
                key=self.key, version=listing["details"][self.key]["version"],
                channel="wireless", identity="b"*64, confirm="permanently-delete-onboard"), expected=409)
            self.assertTrue(self.original.exists())

    def test_remote_inventory_uses_active_channel_without_wired_fallback(self):
        peer, _ = self.wireless()
        peer.link_mode, peer.ip = "STA-T", ""
        with patch.object(api.storage, "remote") as wired:
            listing = self.request("/api/storage/scan/orin", {})
            self.assertEqual(listing["channel"], "rtc")
            (self.base/"storage.key").unlink()
            self.request("/api/storage/scan/orin", {}, expected=503)
            wired.assert_not_called()

    def test_sync_only_completed_recording_and_reuse_local_copy(self):
        peer, _ = self.wireless()
        slam = self.app.session.slam = Mock(conn=peer)
        shard = self.original / (self.key + "_0.db3")
        (self.original / "part.db3").rename(shard)
        route = "/api/storage/recording/"
        selection = dict(key=self.key)
        self.assertIsNone(self.request(route+"lookup", selection)["dataset"])
        slam.action.return_value = dict(phase="recording", job=self.key)
        self.request(route+"sync", selection, expected=409)
        self.assertFalse(peer.sent)
        slam.action.return_value = dict(phase="recorded", job=self.key)
        copied = self.request(route+"sync", selection)
        self.assertEqual(api.transfer_receipt(self.archive / copied["dataset"])[0], self.key)
        self.assertTrue(shard.is_file())
        peer.sent.clear()
        self.assertEqual(self.request(route+"lookup", selection), copied)
        self.assertEqual(self.request(route+"sync", selection), copied)
        self.assertFalse(peer.sent)

    def test_wifi_inventory_loss_and_verified_copy(self):
        peer, service = self.wireless()
        data = os.urandom(160000)
        (self.original/"part.db3").write_bytes(data)
        with patch.object(api.storage, "remote", side_effect=AssertionError("unexpected SSH")):
            listing = self.request("/api/storage/scan/orin", {})
            self.assertEqual(listing["channel"], "rtc")
            self.assertEqual(listing["details"][self.key]["duration"], 3)
            peer.drop = True
            selection = dict(key=self.key, channel="rtc")
            copied = self.request("/api/storage/recording/backup", selection, timeout=8)
            self.assertFalse(peer.drop)
            self.assertEqual((Path(copied["copy"])/"part.db3").read_bytes(), data)
            peer.link_mode = "STA-L"
            self.assertEqual(self.request("/api/storage/recording/verify", selection)["files"], 2)
            self.assertFalse(peer.callbacks)
            self.assertEqual(list(service.respond(peer.sent[-1])), [])
            self.assertEqual(list(service.respond("as2storage/invalid")), [])

    def test_wifi_disconnect_no_partial_copy_or_ssh_delete(self):
        peer, _ = self.wireless()
        (self.original/"part.db3").write_bytes(os.urandom(90000))
        peer.disconnect = True
        with patch.object(api.storage, "remote") as remote:
            selection = dict(key=self.key, channel="rtc")
            self.request("/api/storage/recording/backup", selection, expected=409)
            self.assertFalse(list(self.archive.iterdir()))
            self.request("/api/storage/delete-selected", dict(selection, version="a"*64,
                         confirm="permanently-delete-onboard"), expected=409)
            remote.assert_not_called()

    def test_wifi_confirm_and_replay(self):
        peer, service = self.wireless()
        data = dict(key=self.key, channel="rtc", version="b"*64)
        self.request("/api/storage/delete-selected", data, expected=400)
        self.assertFalse(peer.sent)
        with patch.object(tool.agent, "worker", return_value={"removed": self.key}) as worker:
            data["confirm"] = "permanently-delete-onboard"
            self.request("/api/storage/delete-selected", data)
            self.assertEqual(list(service.respond(peer.sent[-1])), [])
            worker.assert_called_once_with(self.base/"as2_platform", "delete_selected", self.key, expected=data["version"])

    def test_backup_verify_and_scan(self):
        data = dict(key=self.key)
        endpoint = "/api/storage/recording/"
        self.assertEqual(self.request("/api/storage/scan/orin", {})["details"][self.key]["duration"], 3)
        self.request(endpoint + "verify", data, expected=409)
        self.request(endpoint + "backup", data)
        self.assertEqual(self.request(endpoint + "verify", data)["files"], 2)
        self.assertGreater(self.request("/api/storage/scan/local", {})["rows"][0][0], 0)
        self.request(endpoint + "backup", data, expected=409)
        (self.archive / ("rosbag2_as2_" + self.key) / "part.db3").write_bytes(b"bad")
        self.request(endpoint + "verify", data, expected=409)
        self.assertEqual((self.original / "part.db3").read_bytes(), b"raw")

    def test_download_checks_target_capacity_before_fetch(self):
        with patch.object(api.shutil, "disk_usage") as usage:
            usage.return_value.free = 1
            self.request("/api/storage/recording/backup", dict(key=self.key), expected=409)
        self.assertFalse(self.archive.exists())

    def test_delete_needs_explicit_versioned_selection(self):
        data = dict(key=self.key, version="a" * 64)
        with patch.object(api.storage, "remote", return_value={"removed":self.key}) as remote:
            self.request("/api/storage/delete-selected", data, expected=400)
            remote.assert_not_called()
            data["confirm"] = "permanently-delete-onboard"
            self.request("/api/storage/delete-selected", data)
            remote.assert_called_once_with("delete_selected", self.key, expected=data["version"])

    def test_no_destructive_action_or_arbitrary_path(self):
        for action, body in [("remove", dict(key=self.key)), ("backup", dict(key="../maps")),
                             ("verify", dict(key=self.key, apply=True))]:
            self.request("/api/storage/recording/" + action, body, expected=400)
        self.assertFalse(self.archive.exists())
        self.assertTrue(self.original.is_dir())


class Storage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.root = self.home / "as2_platform"
        self.key = "record-abcdef123456"
        self.item = self.root / "recordings" / self.key
        self.item.mkdir(parents=True)
        self.file = self.item / "part.db3"
        self.file.write_bytes(bytes(range(256)) * 50)
        (self.item / "metadata.yaml").write_text("bag")
        self.lock = self.root / "logs/acquire.lock"
        self.lock.parent.mkdir()
        self.lock.touch()
        self.archive = self.home / "copies"
        self.copy = self.archive / self.key
        for change in [
            patch.dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home),
                       AS2_RESOURCE_HOME=str(self.home), AS2_RECORDINGS=str(self.home / "old")),
            patch.object(tool, "ssh", return_value=[sys.executable, "-B", "-"]),
        ]:
            change.start()
            self.addCleanup(change.stop)

    def cli(self, *args):
        output = io.StringIO()
        with patch.object(sys, "argv", ["tool", *args, "--archive", str(self.archive)]), contextlib.redirect_stdout(output):
            tool.main()
        return output.getvalue()

    def test_inventory_backup_and_preview(self):
        self.assertIn(self.key, self.cli())
        self.assertFalse(self.archive.exists())
        self.cli("backup", self.key)
        self.assertEqual(self.file.read_bytes(), (self.copy / self.file.name).read_bytes())
        self.cli("clean", self.key)
        self.assertTrue(self.file.exists())
        with self.assertRaises(ValueError):
            self.cli("backup", self.key)

    def test_transfer_marker_is_not_proof(self):
        local = self.home / "recordings/as2-local"
        local.mkdir(parents=True)
        (local / "transfer.json").write_text(json.dumps({"remote": self.key}))
        (local / "metadata.yaml").write_text("bag")
        (local / "part.db3").write_bytes(b"bad")
        self.assertIn("as2-local", self.cli())
        with self.assertRaises(ValueError):
            self.cli("clean", self.key, "--apply")
        self.assertTrue(self.file.exists())

    def test_unsafe_inputs(self):
        for key in ("../maps", "record-../other", "*", "current"):
            with self.assertRaises(ValueError):
                tool.agent.recording(self.root, key)
        (self.item / "part.db3-wal").touch()
        self.assertIn("SKIP-SQLite", self.cli())
        with self.assertRaises(ValueError):
            tool.agent.snapshot(self.item)

    @unittest.skipUnless(sys.platform == "linux", "Linux acquisition lock and /proc")
    def test_explicit_delete_scoped_to_unchanged_selection(self):
        other = self.item.parent / "record-123456abcdef"
        other.mkdir()
        def version():
            return tool.agent.inventory(self.root, True)["details"][self.key]["version"]
        expected = version()
        self.file.write_bytes(b"updated")
        with self.assertRaises(ValueError):
            tool.agent.worker(self.root, "delete_selected", self.key, expected=expected)
        self.assertTrue(self.file.exists())
        extra = self.item / "other.txt"
        extra.touch()
        with self.assertRaises(ValueError):
            tool.agent.worker(self.root, "delete_selected", self.key, expected=version())
        extra.unlink()
        tool.agent.worker(self.root, "delete_selected", self.key, expected=version())
        self.assertFalse(self.item.exists())
        self.assertTrue(other.exists())
        self.assertFalse(self.copy.exists())

    @unittest.skipUnless(sys.platform == "linux", "Linux acquisition lock and /proc")
    def test_protections_and_verified_cleanup(self):
        import fcntl
        self.cli("backup", self.key)
        hashes = tool.remote("manifest", self.key)
        def remove():
            tool.agent.worker(self.root, "remove", self.key, expected=hashes)
        with self.lock.open() as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                remove()
        with self.file.open("rb"), self.assertRaises(ValueError):
            remove()
        link = self.item / "other"
        link.symlink_to(self.lock)
        with self.assertRaises(ValueError):
            remove()
        link.unlink()
        self.file.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            remove()
        self.assertTrue((self.item / "metadata.yaml").exists())
        self.file.write_bytes((self.copy / "part.db3").read_bytes())
        self.cli("clean", self.key, "--apply")
        self.assertFalse(self.item.exists())
        self.assertTrue((self.copy / "part.db3").is_file())
        self.assertTrue(self.lock.exists())
