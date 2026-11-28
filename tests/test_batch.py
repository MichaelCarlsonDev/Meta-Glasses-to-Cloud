from datetime import date
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
from threading import Event, Lock
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from host import data_home

import batch

PROJECT = Path(__file__).resolve().parents[1]
PHOTO = b"\xff\xd8\xffbatch media"
RCLONE = shutil.which("rclone")


class MacNetworkTests(unittest.TestCase):
    def test_detects_actual_wifi_interface_and_hidden_ssid(self):
        answers = {
            ("-listallhardwareports",): "Hardware Port: Ethernet\nDevice: en0\n\n"
                                        "Hardware Port: Wi-Fi\nDevice: en3\nEthernet Address: 00:00",
            ("getifaddr", "en3"): "192.168.1.51",
            ("-getairportnetwork", "en3"): "",
            ("getsummary", "en3"): "  SSID : <redacted>",
        }
        with patch.object(batch, "mac_command", side_effect=lambda _, *args: answers[args]):
            self.assertEqual(batch.mac_wifi(), ("en3", "192.168.1.51"))
            self.assertEqual(batch.wifi_name("en3"), "")


class BatchTimerTests(unittest.TestCase):
    def test_local_batch_uses_upload_date_and_retry_keeps_it(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with batch.locked_inbox(root) as inbox:
                (inbox / ".glasses-relay-spool").touch()
                capture = inbox / "ab" / ("ab" * 32) / "test.jpg"
                capture.parent.mkdir(parents=True)
                capture.write_bytes(PHOTO)
                with patch.object(batch, "date") as clock:
                    clock.today.return_value = date(2026, 2, 3)
                    dated = batch.name_local_batch(root, inbox)
                self.assertEqual(dated, root / "Batch-2026-02-03" / "inbox")
                self.assertFalse(inbox.exists())
                self.assertEqual(batch.staged_media(dated)[0].read_bytes(), PHOTO)
                with self.assertRaises(OSError), batch.locked_inbox(root, retry=True):
                    self.fail("A second process acquired the batch lock")

            with self.assertRaisesRegex(ValueError, "Run with --retry first"), batch.locked_inbox(root):
                self.fail("A new batch opened while a dated batch was pending")
            with batch.locked_inbox(root, retry=True) as inbox:
                with patch.object(batch, "date") as clock:
                    clock.today.return_value = date(2026, 2, 4)
                    self.assertEqual(batch.name_local_batch(root, inbox), dated)
                batch.staged_media(inbox)[0].unlink()
                batch.clean_local_batch(root, inbox)
                self.assertFalse(dated.parent.exists())
                self.assertTrue((root / ".receiver.lock").exists())

    def test_inbox_cleanup_preserves_unexpected_files_and_keeps_batch_locked(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with batch.locked_inbox(root) as inbox:
                pending = inbox / "unexpected-data"
                pending.write_text("keep this")
                batch.remove_empty_inbox(inbox)
                self.assertEqual(pending.read_text(), "keep this")
                pending.unlink()
                batch.remove_empty_inbox(inbox)
                self.assertFalse(inbox.exists())
                with self.assertRaises(OSError), batch.locked_inbox(root):
                    self.fail("A second process lock was acquired before release")
            with batch.locked_inbox(root) as inbox:
                self.assertTrue(inbox.is_dir())

    def test_later_upload_resets_countdown_and_active_upload_cannot_close_batch(self):
        server = SimpleNamespace(finished=Event(), gate=Lock(), closing=False, active=0,
                                 received=1, expected=None, finish_expected=None,
                                 legacy_failed=False, last_upload_activity=100)
        ticks = iter((102, 103, 104, 105, 106, 109))
        now = 100

        def handle_request():
            nonlocal now
            now = next(ticks)
            if now in (104, 105):
                server.active = 1 if now == 104 else 0
                if now == 105:
                    server.received = 2
                    server.last_upload_activity = now
        server.handle_request = handle_request
        with patch.object(batch.time, "monotonic", side_effect=lambda: now), patch("builtins.print") as log:
            self.assertTrue(batch.wait_for_batch(server, wait=10, idle_seconds=4))
        self.assertTrue(server.closing)
        self.assertEqual(now, 109)
        log.assert_not_called()


@unittest.skipUnless(RCLONE, "requires rclone")
class BatchTests(unittest.TestCase):
    def test_receive_finish_cleanup_and_retry_after_conflict(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            cloud = home / "cloud"
            config = home / "rclone.conf"
            config.write_text(f"[archive]\ntype = alias\nremote = {cloud}\n")
            env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home), "LOCALAPPDATA": str(home),
                   "XDG_DATA_HOME": str(home), "RCLONE_CONFIG": str(config)}
            token_path = home / ".config/glasses-relay/upload-token"
            with socket.socket() as reserved:
                reserved.bind(("127.0.0.1", 0))
                port = reserved.getsockname()[1]

            def post(path, content=None, auth=None, **headers):
                conn = HTTPConnection("127.0.0.1", port, timeout=5)
                try:
                    conn.request("POST", path, content, {
                        "Authorization": auth or "Bearer " + token_path.read_text().strip(),
                        "X-Filename": "test.jpg",
                        **headers,
                    })
                    response = conn.getresponse()
                    return response.status, json.loads(response.read())
                finally:
                    conn.close()

            def transfer(expected, counted=False, automatic=False):
                with subprocess.Popen(
                    [sys.executable, str(PROJECT / "batch.py"), "--bind", "127.0.0.1",
                     "--port", str(port), "--wait", "12", "--idle-seconds", "1" if automatic else "30"],
                    env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                ) as worker:
                    try:
                        for _ in range(60):
                            try:
                                denied, _ = post("/v1/finish", auth="invalid")
                                self.assertEqual(denied, 401)
                                break
                            except ConnectionRefusedError:
                                time.sleep(0.05)
                        else:
                            self.fail("Receiver failed to start")
                        count_headers = {"X-Media-Count": "2"} if counted else {}
                        item_headers = {**count_headers, "X-Media-Index": "1"} if counted else {}
                        status, receipt = post("/v1/media", PHOTO, **item_headers)
                        self.assertEqual(status, 201)
                        self.assertTrue(receipt["stored"])
                        if counted:
                            if automatic:
                                time.sleep(1.35)
                                self.assertIsNone(worker.poll())
                            self.assertEqual(post("/v1/finish", **count_headers), (409, {
                                "error": "Batch count does not match.", "received": 1, "expected": 2,
                            }))
                            self.assertFalse(cloud.exists())
                            self.assertEqual(post("/v1/media", PHOTO, **item_headers)[0], 409)
                            self.assertEqual(post("/v1/media", PHOTO, **{**count_headers, "X-Media-Index": "2"})[0], 200)
                        if not automatic:
                            self.assertEqual(post("/v1/finish", **count_headers), (200, {"batch_received": True}))
                        output, _ = worker.communicate(timeout=20)
                        self.assertEqual(worker.returncode, expected, output)
                        self.assertNotIn("Traceback", output)
                        if automatic:
                            self.assertIn("Waiting for remaining iPhone files: 1/2 received", output)
                            self.assertNotIn("Waiting for more iPhone files", output)
                            self.assertNotIn("No more iPhone files for", output)
                        if counted:
                            for message in ("Receiving file 1/2", "iPhone transfer incomplete: 1/2", "Received 2/2",
                                            "Uploading to cloud", "Cloud verified 1/1"):
                                self.assertIn(message, output)
                    finally:
                        if worker.poll() is None:
                            worker.terminate()

            with patch.dict(os.environ, env):
                staged = data_home() / "Batches"
            transfer(0, counted=True, automatic=True)
            uploaded, = cloud.rglob("test.jpg")
            self.assertEqual(uploaded.read_bytes(), PHOTO)
            self.assertFalse(list(staged.rglob("inbox")))
            self.assertFalse(list(staged.rglob("Batch-*")))

            uploaded.write_bytes(b"x" * len(PHOTO))
            transfer(1)
            retained, = staged.rglob("test.jpg")
            self.assertEqual(retained.read_bytes(), PHOTO)
            dated = retained.parents[3]
            self.assertRegex(dated.name, r"^Batch-\d{4}-\d{2}-\d{2}$")
            uploaded.unlink()
            completed = subprocess.run([sys.executable, str(PROJECT / "batch.py"), "--retry"],
                                       env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            self.assertIn("Cloud copies verified", completed.stdout)
            self.assertIn(f"Local batch: {dated}", completed.stdout)
            self.assertEqual(uploaded.read_bytes(), PHOTO)
            self.assertFalse(retained.exists())
            self.assertFalse(dated.exists())
