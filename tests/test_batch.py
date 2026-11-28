from http.client import HTTPConnection
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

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


@unittest.skipUnless(RCLONE, "requires rclone")
class BatchTests(unittest.TestCase):
    def test_receive_finish_cleanup_and_retry_after_conflict(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            cloud = home / "cloud"
            config = home / "rclone.conf"
            config.write_text(f"[archive]\ntype = alias\nremote = {cloud}\n")
            env = {**os.environ, "HOME": str(home), "RCLONE_CONFIG": str(config)}
            token_path = home / ".config/glasses-relay/upload-token"
            with socket.socket() as reserved:
                reserved.bind(("127.0.0.1", 0))
                port = reserved.getsockname()[1]

            def post(path, content=None, auth=None):
                conn = HTTPConnection("127.0.0.1", port, timeout=5)
                try:
                    conn.request("POST", path, content, {
                        "Authorization": auth or "Bearer " + token_path.read_text().strip(),
                        "X-Filename": "test.jpg",
                    })
                    response = conn.getresponse()
                    return response.status, json.loads(response.read())
                finally:
                    conn.close()

            def transfer(expected):
                with subprocess.Popen(
                    [sys.executable, str(PROJECT / "batch.py"), "--bind", "127.0.0.1",
                     "--port", str(port), "--wait", "12"],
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
                        status, receipt = post("/v1/media", PHOTO)
                        self.assertEqual(status, 201)
                        self.assertTrue(receipt["stored"])
                        self.assertEqual(post("/v1/finish"), (200, {"batch_received": True}))
                        output, _ = worker.communicate(timeout=20)
                        self.assertEqual(worker.returncode, expected, output)
                    finally:
                        if worker.poll() is None:
                            worker.terminate()

            staged = home / "Library/Application Support/GlassesRelay/Batches"
            transfer(0)
            uploaded, = cloud.rglob("test.jpg")
            self.assertEqual(uploaded.read_bytes(), PHOTO)
            self.assertFalse(list(staged.rglob("test.jpg")))

            uploaded.write_bytes(b"x" * len(PHOTO))
            transfer(1)
            retained, = staged.rglob("test.jpg")
            self.assertEqual(retained.read_bytes(), PHOTO)
            uploaded.unlink()
            completed = subprocess.run([sys.executable, str(PROJECT / "batch.py"), "--retry"],
                                       env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            self.assertIn("Cloud copies verified", completed.stdout)
            self.assertEqual(uploaded.read_bytes(), PHOTO)
            self.assertFalse(retained.exists())
