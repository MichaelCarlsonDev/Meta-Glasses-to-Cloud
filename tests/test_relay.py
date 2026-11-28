import hashlib
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.error import URLError
from urllib.request import urlopen

PROJECT = Path(__file__).resolve().parents[1]
RCLONE = shutil.which("rclone")


@unittest.skipUnless(RCLONE, "requires rclone")
class RelayIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.inbox = self.root / "inbox"
        self.inbox.mkdir()
        self.target = self.root / "cloud"
        self.state = self.root / "state"
        self.config = self.root / "rclone.conf"
        self.config.write_text(f"[archive]\ntype = alias\nremote = {self.target}\n")

    def relay(self, *args, expected=0):
        result = subprocess.run(
            [sys.executable, str(PROJECT / "relay.py"), "once", "--source", str(self.inbox),
             "--state", str(self.state), "--remote", "archive:glasses", "--rclone", RCLONE,
             "--settle-seconds", "0", "--transfer-timeout", "20", *args],
            env={**os.environ, "RCLONE_CONFIG": str(self.config)},
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def uploaded(self):
        return {p.relative_to(self.target).as_posix(): p.read_bytes()
                for p in self.target.rglob("*") if p.is_file()}

    def test_original_bytes_duplicates_collisions_and_partial_files(self):
        video = b"video data" * 600_000
        picture = b"picture data"
        (self.inbox / "photo.JPG").write_bytes(picture)
        (self.inbox / "duplicate.heic").write_bytes(picture)
        (self.inbox / "clip.MOV").write_bytes(video)
        (self.inbox / ".export-photo.jpg").write_bytes(b"hidden staging")
        (self.inbox / "unfinished.mov.part").write_bytes(b"partial")
        (self.inbox / "empty.mov").touch()
        elsewhere = self.root / "personal.jpg"
        elsewhere.write_bytes(b"outside source")
        (self.inbox / "link.jpg").symlink_to(elsewhere)
        nested = self.inbox / "another camera"
        nested.mkdir()
        (nested / "photo.JPG").write_bytes(b"other photo, same name")
        self.assertIn("Uploaded this pass: 3", self.relay().stdout)
        actual = self.uploaded()
        self.assertCountEqual(actual.values(), [picture, video, b"other photo, same name"])
        self.assertEqual((self.inbox / "clip.MOV").read_bytes(), video)
        digest = hashlib.sha256(video).hexdigest()
        self.assertEqual(actual[f"glasses/originals/{digest[:2]}/{digest}/clip.mov"], video)
        self.assertIn("Uploaded this pass: 0", self.relay().stdout)
        self.assertEqual(self.uploaded(), actual)

    def test_spool_retains_bytes_on_failure_and_retries_after_restart(self):
        marker = self.inbox / ".glasses-relay-spool"
        marker.touch()
        video = self.inbox / ("a" * 64 + "--capture.MP4")
        video.write_bytes(b"keep me offline")
        saved_config = self.config.read_text()
        self.config.write_text("")
        failed = self.relay("--consume-spool", expected=1)
        self.assertIn("Pending: 1", failed.stdout)
        self.assertTrue(video.exists())
        with sqlite3.connect(self.state / "relay.sqlite3") as db:
            retry_at, attempts, uploaded = db.execute(
                "SELECT retry_at, attempts, uploaded FROM objects"
            ).fetchone()
            self.assertGreater(retry_at, time.time())
            self.assertEqual((attempts, uploaded), (1, 0))
            db.execute("UPDATE objects SET retry_at = 0")
        self.config.write_text(saved_config)
        # Simulate a crash after rclone committed the destination but before the relay recorded it.
        digest = hashlib.sha256(video.read_bytes()).hexdigest()
        previous = self.target / f"glasses/originals/{digest[:2]}/{digest}/capture.mp4"
        previous.parent.mkdir(parents=True)
        previous.write_bytes(video.read_bytes())
        self.assertIn("Uploaded this pass: 1", self.relay("--consume-spool").stdout)
        self.assertEqual(self.uploaded(), {previous.relative_to(self.target).as_posix(): b"keep me offline"})
        self.assertFalse(video.exists())
        self.assertTrue(marker.exists())
        self.assertEqual(list((self.state / "blobs").iterdir()), [])

    def test_mismatched_remote_and_unmarked_cleanup_are_rejected(self):
        result = self.relay("--consume-spool", expected=2)
        self.assertIn("explicitly marked", result.stderr)
        self.relay()
        result = self.relay("--remote", "archive:other", expected=1)
        self.assertIn("different destination", result.stderr)
        result = self.relay("--remote", "archive:../outside", expected=2)
        self.assertIn("traversal", result.stderr)

    def test_remote_content_is_immutable(self):
        data = b"original video"
        (self.inbox / "clip.mov").write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        destination = self.target / f"glasses/originals/{digest[:2]}/{digest}/clip.mov"
        destination.parent.mkdir(parents=True)
        destination.write_bytes(b"altered  video")
        self.relay(expected=1)
        self.assertEqual(destination.read_bytes(), b"altered  video")
        self.assertEqual((self.state / "blobs" / digest).read_bytes(), data)

    def test_webdav_without_provider_hash(self):
        self.target.mkdir()
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        with subprocess.Popen([RCLONE, "serve", "webdav", str(self.target), "--addr", f"127.0.0.1:{port}"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as server:
            try:
                for _ in range(40):
                    try:
                        with urlopen(url, timeout=0.5):
                            break
                    except URLError:
                        time.sleep(0.05)
                else:
                    self.fail("WebDAV did not start")
                self.config.write_text(f"[archive]\ntype = webdav\nurl = {url}\nvendor = other\n")
                (self.inbox / "capture.heic").write_bytes(b"original handheld photo")
                result = self.relay()
                self.assertIn("Uploaded this pass: 1", result.stdout)
                self.assertCountEqual(self.uploaded().values(), [b"original handheld photo"])
            finally:
                server.terminate()
                server.wait(timeout=5)
