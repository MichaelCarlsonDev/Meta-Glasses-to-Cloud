"""Send the batch to an app-created Google Photos album through rclone."""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import time
from threading import Timer

from relay import fingerprint
from progress import cloud_copy, screen

VIDEO_EXTENSIONS = {".mov", ".mp4", ".m4v"}
READ_NOT_FOUND = re.compile(rb"\b404(?:\s+404)?\s+not found\b", re.IGNORECASE)
VIDEO_PROCESSING = re.compile(
    rb"\b(?:video (?:is )?(?:still )?processing|video (?:is )?not (?:yet )?ready|status[\W_]+processing)\b",
    re.IGNORECASE,
)
DEFAULT_READY_WAIT = 0


class VideoNotReady(Exception):
    pass


def digest_file(path):
    digest = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def retain_original(path, inbox, originals, digest):
    retained = originals / path.relative_to(inbox)
    retained.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(path, retained)
    except FileExistsError:
        if retained.is_symlink() or not retained.is_file() or digest_file(retained) != digest:
            raise ValueError(f"Original archive has a conflicting file: {retained}")
    # Create the archive entry before removing the staging entry.
    path.unlink()


class PhotosAlbum:
    def __init__(self, rclone, remote, transfer_timeout=3600, ready_wait=DEFAULT_READY_WAIT):
        self.command = [rclone, "--retries", "2", "--low-level-retries", "3",
                        "--contimeout", "15s", "--timeout", "90s"]
        self.remote = remote
        self.transfer_timeout = transfer_timeout
        self.ready_wait = ready_wait

    def list_names(self):
        result = subprocess.run(
            [*self.command, "lsjson", self.remote, "--files-only"],
            stdout=subprocess.PIPE, check=True, timeout=300,
        )
        return {entry["Name"] for entry in json.loads(result.stdout)
                if not entry.get("IsDir") and isinstance(entry.get("Name"), str)}

    @staticmethod
    def stream_prefix(command, timeout):
        # A full GET can work where a byte-range request fails. Stop after the first bytes.
        with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
            def stop():
                if process.poll() is None:
                    process.kill()

            timer = Timer(timeout, stop)
            timer.daemon = True
            timer.start()
            try:
                return bool(os.read(process.stdout.fileno(), 32))
            finally:
                timer.cancel()
                stop()

    def media_readable(self, filename, timeout=45):
        command = [*self.command, "cat", f"{self.remote}/{filename}", "--retries", "1", "--low-level-retries", "1"]
        deadline = time.monotonic() + timeout
        try:
            result = subprocess.run([*command, "--head", "32"], capture_output=True, check=True, timeout=timeout)
        except subprocess.CalledProcessError as error:
            message = error.stderr or b""
            not_found = READ_NOT_FOUND.search(message)
            if Path(filename).suffix.lower() not in VIDEO_EXTENSIONS or not (not_found or VIDEO_PROCESSING.search(message)):
                raise
            remaining = deadline - time.monotonic()
            if not_found and remaining > 0 and self.stream_prefix(command, min(remaining, 10)):
                return True
            raise VideoNotReady("read-back 404" if not_found else "video still processing") from error
        return bool(result.stdout)

    def media_checks(self, entries):
        pending = entries
        deadline = None
        deferred = {}
        retry_delay = 2
        while pending:
            waiting = []
            for entry in pending:
                budget = 45 if deadline is None else min(45, deadline - time.monotonic())
                if budget <= 0:
                    yield entry, deferred[entry]
                    continue
                try:
                    readable = self.media_readable(entry[2], timeout=budget)
                except VideoNotReady as error:
                    deferred[entry] = error
                    waiting.append(entry)
                except subprocess.CalledProcessError as error:
                    lines = (error.stderr or b"").decode(errors="replace").splitlines()
                    yield entry, (lines[-1] if lines else f"Google Photos read-back exited with {error.returncode}")
                except subprocess.TimeoutExpired:
                    yield entry, "Google Photos read-back timed out"
                else:
                    yield entry, None if readable else "Google Photos returned no media bytes"
            if not waiting:
                return
            if deadline is None:
                deadline = time.monotonic() + self.ready_wait
            seconds_left = deadline - time.monotonic()
            if seconds_left <= 0:
                for entry in waiting:
                    yield entry, deferred[entry]
                return
            screen.show("Verifying Google Photos", detail=f"Waiting for {len(waiting)} video(s) to become readable",
                        log=f"Google Photos video read-back is not ready. Retrying {len(waiting)} video(s).")
            time.sleep(min(retry_delay, seconds_left))
            retry_delay = min(retry_delay * 2, 15)
            pending = waiting

    def send(self, paths, inbox, originals=None, *, delete_after_photos=False):
        subprocess.run([*self.command, "mkdir", self.remote], check=True, timeout=120)
        visible = self.list_names()
        awaiting_confirmation = []
        failed = 0
        for index, path in enumerate(paths, 1):
            label = f"Google Photos {index}/{len(paths)}"
            screen.show(label, index - 1, len(paths), detail="Preparing",
                        log=f"{label}: {path.name}")
            received_fingerprint = fingerprint(path.lstat())
            digest = digest_file(path)
            if digest != path.parent.name:
                screen.note(f"Staged file no longer matches its received checksum: {path.name}")
                failed += 1
                continue
            filename = f"glasses-{digest}{path.suffix.lower()}"
            if filename not in visible:
                try:
                    cloud_copy([
                        *self.command, "copyto", str(path), f"{self.remote}/{filename}",
                        "--ignore-existing", "--gphotos-batch-mode", "sync",
                    ], self.transfer_timeout, label, path.stat().st_size)
                except subprocess.SubprocessError as error:
                    screen.note(f"Google Photos transfer failed for {path.name}: {error}")
                    failed += 1
                    break
            awaiting_confirmation.append((path, digest, filename, received_fingerprint))

        targets = {filename for _, _, filename, _ in awaiting_confirmation}
        if targets and (targets - visible or delete_after_photos):
            screen.show("Verifying Google Photos", 0, len(paths), detail="Checking album")
            # A successful create can take a moment to appear in the album.
            for delay in (0, 1, 2, 4):
                if delay:
                    time.sleep(delay)
                visible = self.list_names()
                if targets <= visible:
                    break

        entries = []
        for entry in awaiting_confirmation:
            if entry[2] not in visible:
                screen.note(f"Google Photos has not confirmed {entry[0].name} in the album. Keeping the staged file.")
                failed += 1
            else:
                entries.append(entry)

        confirmed = 0
        checks = self.media_checks(entries) if delete_after_photos else ((entry, None) for entry in entries)
        for (path, digest, filename, received_fingerprint), error in checks:
            album_only = isinstance(error, VideoNotReady)
            if album_only and filename not in self.list_names():
                error = "Video no longer appears in the destination album"
                album_only = False
            if error is not None and not album_only:
                screen.note(f"Google Photos cleanup deferred for {path.name}: {error}. Keeping the staged file.")
                failed += 1
                continue
            if delete_after_photos:
                if fingerprint(path.lstat()) != received_fingerprint:
                    screen.note(f"Staged file changed during verification: {path.name}. Keeping the staged file.")
                    failed += 1
                    continue
                path.unlink()
            elif originals is not None:
                retain_original(path, inbox, originals, digest)
            confirmed += 1
            if album_only:
                screen.note(f"Google Photos album entry confirmed ({error}). Removed staging copy: {path.name}")
                log = None
            elif delete_after_photos:
                log = f"Google Photos confirmed and readable. Removed staging copy: {path.name}"
            else:
                log = f"Google Photos album confirmed: {path.name}"
            screen.show("Verifying Google Photos", confirmed, len(paths), detail=f"{confirmed}/{len(paths)} confirmed", log=log)
        screen.clear()
        return confirmed, failed
