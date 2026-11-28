import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from host import data_home

from photos_album import PhotosAlbum


PROJECT = Path(__file__).resolve().parents[1]
RCLONE = shutil.which("rclone")
DRIVE = "Meta to Google Drive:Meta Glasses"
PHOTOS = "Meta to Google Photos:album/Meta Glasses"
MEDIA = b"test capture contents"
DIGEST = hashlib.sha256(MEDIA).hexdigest()


def create_staged(inbox, name="Capture.JPG"):
    staged = inbox / DIGEST[:2] / DIGEST / name
    staged.parent.mkdir(parents=True, exist_ok=True)
    staged.write_bytes(MEDIA)
    return staged


class PhotosAlbumTests(unittest.TestCase):
    def test_video_404_tries_reading_without_a_range(self):
        album = PhotosAlbum("rclone", PHOTOS)
        not_found = subprocess.CalledProcessError(1, ["rclone", "cat"], stderr=b"failed to open file: (404 404 Not Found)")
        with patch("photos_album.subprocess.run", side_effect=not_found) as ranged, \
                patch.object(album, "stream_prefix", return_value=True) as stream:
            self.assertTrue(album.media_readable("video.mov"))
        self.assertIn("--head", ranged.call_args.args[0])
        self.assertNotIn("--head", stream.call_args.args[0])
        self.assertTrue(ranged.call_args.kwargs["capture_output"])

    def test_stream_read_discards_remaining_video_after_first_bytes(self):
        command = [sys.executable, "-c", "import time; print('available', flush=True); time.sleep(30)"]
        self.assertTrue(PhotosAlbum.stream_prefix(command, timeout=3))

    def test_video_404_rechecks_existing_album_item_and_cleans_on_success(self):
        with tempfile.TemporaryDirectory() as directory:
            inbox = Path(directory) / "inbox"
            capture = create_staged(inbox, "Capture.MOV")
            album = PhotosAlbum("rclone", PHOTOS, ready_wait=20)
            not_found = subprocess.CalledProcessError(1, ["rclone", "cat"], stderr=b"failed to open file: (404 404 Not Found)")
            calls = []

            def run(command, **kwargs):
                calls.append(command)
                if "cat" in command and sum("cat" in call for call in calls) == 1:
                    self.assertTrue(capture.exists())
                    raise not_found
                return subprocess.CompletedProcess(command, 0, stdout=b"video bytes")

            with patch.object(album, "list_names", return_value={f"glasses-{DIGEST}.mov"}), \
                    patch.object(album, "stream_prefix", return_value=False), \
                    patch("photos_album.subprocess.run", side_effect=run), patch("photos_album.time.sleep"):
                self.assertEqual(album.send([capture], inbox, delete_after_photos=True), (1, 0))
            self.assertEqual(sum("cat" in call for call in calls), 2)
            self.assertFalse(any("copyto" in call for call in calls))
            self.assertFalse(capture.exists())

    def test_cleanup_requires_fresh_exact_match_for_video_404_or_processing(self):
        for response, matched, modified, deleted in (
            (b"(404 404 Not Found)", True, False, True),
            (b"video still processing", True, False, True),
            (b"(404 404 Not Found)", False, False, False),
            (b"(404 404 Not Found)", True, True, False),
            (b"(403 Forbidden)", True, False, False),
        ):
            with self.subTest(response=response, matched=matched, modified=modified), tempfile.TemporaryDirectory() as directory:
                inbox = Path(directory) / "inbox"
                capture = create_staged(inbox, "Capture.MOV")
                album = PhotosAlbum("rclone", PHOTOS)
                name = f"glasses-{DIGEST}.mov"
                entries = [{name}, {name}, {name if matched else "different-" + name}]

                def fail_read(command, **kwargs):
                    if "cat" in command:
                        if modified:
                            capture.write_bytes(b"modified")
                        raise subprocess.CalledProcessError(1, command, stderr=response)
                    return subprocess.CompletedProcess(command, 0)

                with patch.object(album, "list_names", side_effect=entries), \
                        patch.object(album, "stream_prefix", return_value=False), \
                        patch("photos_album.subprocess.run", side_effect=fail_read):
                    self.assertEqual(album.send([capture], inbox, delete_after_photos=True),
                                     (1, 0) if deleted else (0, 1))
                self.assertEqual(capture.exists(), not deleted)

    def test_successful_command_without_album_entry_keeps_original(self):
        with tempfile.TemporaryDirectory() as directory:
            inbox = Path(directory) / "inbox"
            capture = create_staged(inbox)
            album = PhotosAlbum("rclone", PHOTOS)
            with patch("photos_album.subprocess.run") as run, patch("photos_album.time.sleep"):
                run.return_value.stdout = json.dumps([]).encode()
                self.assertEqual(album.send([capture], inbox, Path(directory) / "originals"), (0, 1))
            self.assertEqual(capture.read_bytes(), MEDIA)
            commands = [call.args[0] for call in run.call_args_list]
            copy = next(command for command in commands if "copyto" in command)
            self.assertIn("--gphotos-batch-mode", copy)
            self.assertIn("sync", copy)
            self.assertNotIn("delete", " ".join(copy))

    def test_changed_staged_content_cannot_use_a_prior_album_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            inbox = Path(directory) / "inbox"
            capture = create_staged(inbox)
            capture.write_bytes(b"changed bytes")
            album = PhotosAlbum("rclone", PHOTOS)
            with patch("photos_album.subprocess.run") as run:
                run.return_value.stdout = json.dumps([{"Name": f"glasses-{DIGEST}.jpg"}]).encode()
                self.assertEqual(album.send([capture], inbox, Path(directory) / "originals"), (0, 1))
                self.assertEqual(run.call_count, 2)
            self.assertEqual(capture.read_bytes(), b"changed bytes")

    def test_cleanup_keeps_listed_media_when_cloud_file_is_unreadable(self):
        with tempfile.TemporaryDirectory() as directory:
            inbox = Path(directory) / "inbox"
            capture = create_staged(inbox)
            album = PhotosAlbum("rclone", PHOTOS)
            with patch.object(album, "list_names", return_value={f"glasses-{DIGEST}.jpg"}) as listing, \
                    patch("photos_album.subprocess.run") as run:
                run.return_value.stdout = b""
                self.assertEqual(album.send([capture], inbox, delete_after_photos=True), (0, 1))
            self.assertEqual(listing.call_count, 2)
            self.assertIn("cat", run.call_args.args[0])
            self.assertEqual(capture.read_bytes(), MEDIA)


@unittest.skipUnless(RCLONE and os.name != "nt", "requires rclone and a POSIX subprocess shim")
class PhotosBatchTests(unittest.TestCase):
    def test_retry_uses_old_staging_and_supports_both_original_retention_modes(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            bin_dir = home / "bin"
            bin_dir.mkdir()
            config = home / "rclone.conf"
            config.write_text(
                f'[Meta to Google Drive]\ntype = alias\nremote = {home / "drive"}\n'
                f'[Meta to Google Photos]\ntype = alias\nremote = {home / "photos"}\n'
            )
            shim = bin_dir / "rclone"
            shim.write_text(f"""#!{sys.executable}
import json
import os
import sys
args = sys.argv[1:]
if args == ['listremotes', '--json']:
    print(json.dumps([{{'Name':'Meta to Google Drive','Type':'drive'}},
                      {{'name':'Meta to Google Photos:','type':'google photos'}}]))
    raise SystemExit(0)
if 'cat' in args and 'Meta to Google Photos:album/Meta Glasses/glasses-{DIGEST}.mov' in args:
    print('failed to open file: (404 404 Not Found)', file=sys.stderr)
    raise SystemExit(1)
if '--gphotos-batch-mode' in args:
    flag = args.index('--gphotos-batch-mode')
    assert args[flag+1] == 'sync'
    del args[flag:flag+2]
os.execv({RCLONE!r}, [{RCLONE!r}, *args])
""")
            shim.chmod(0o700)
            env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home), "LOCALAPPDATA": str(home),
                   "XDG_DATA_HOME": str(home), "RCLONE_CONFIG": str(config),
                   "PATH": str(bin_dir) + os.pathsep + os.environ["PATH"]}
            with patch.dict(os.environ, env):
                batches = data_home() / "Batches"
            old_root = batches / hashlib.sha256(DRIVE.encode()).hexdigest()[:16]
            photos_root = batches / hashlib.sha256(PHOTOS.encode()).hexdigest()[:16]
            original_capture = create_staged(old_root / "inbox")
            command = [sys.executable, str(PROJECT / "batch.py"), "--retry", "--staged-from", DRIVE, "--remote", PHOTOS]
            missing = subprocess.run([*command[:-1], "Wrong name:album/Meta Glasses"], env=env,
                                     capture_output=True, text=True, timeout=30)
            self.assertEqual(missing.returncode, 2)
            self.assertIn("Meta to Google Photos: (google photos)", missing.stderr)
            self.assertTrue(original_capture.exists())
            result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("Google Photos album confirmed", result.stdout)
            self.assertIn("Local originals retained", result.stdout)
            self.assertFalse(original_capture.exists())
            copy, = (photos_root / "photos-originals").rglob("Capture.JPG")
            self.assertEqual(copy.read_bytes(), MEDIA)
            album_file, = (home / "photos").rglob("*.jpg")
            self.assertEqual(album_file.name, f"glasses-{DIGEST}.jpg")
            self.assertEqual(album_file.read_bytes(), MEDIA)
            self.assertFalse((home / "drive").exists())

            second = create_staged(old_root / "inbox")
            result = subprocess.run([*command, "--archive-to-drive", DRIVE], env=env,
                                    capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("Cloud copies verified", result.stdout)
            self.assertFalse(second.exists())
            self.assertEqual(list((home / "photos").rglob("*.jpg")), [album_file])
            drive_file, = (home / "drive").rglob("*.jpg")
            self.assertEqual(drive_file.read_bytes(), MEDIA)

            direct_capture = create_staged(photos_root / "inbox", "Capture.MOV")
            result = subprocess.run(["bash", str(PROJECT / "run.sh"), "--retry", "--remote", PHOTOS], env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("Staging files removed", result.stdout)
            self.assertFalse((photos_root / "inbox").exists())
            self.assertIn(f"Local batch: {photos_root / 'Batch-'}", result.stdout)
            self.assertFalse(list(photos_root.glob("Batch-*")))
            self.assertTrue((photos_root / ".receiver.lock").exists())
            self.assertIn("read-back 404", result.stdout)
            self.assertEqual(len(list((home / "photos").rglob("*.mov"))), 1)
            self.assertEqual(album_file.read_bytes(), MEDIA)
            self.assertEqual(copy.read_bytes(), MEDIA)
