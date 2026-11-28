#!/usr/bin/env python3
"""Receive one iPhone batch and clean up only after cloud verification."""
from __future__ import annotations

import argparse
from contextlib import contextmanager, nullcontext
from datetime import date
import hashlib
from http import HTTPStatus
from ipaddress import IPv4Address
from itertools import count
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
from threading import Condition, Event
import time
from types import SimpleNamespace

from receive import MIB, UPLOAD_PATH, Receiver, UploadHandler, instance_lock, load_token
from host import data_home, lan_address, token_path
from relay import MEDIA, REMOTE
from photos_album import DEFAULT_READY_WAIT, PhotosAlbum
from progress import screen


LOCAL_BATCH = re.compile(r"Batch-[0-9]{4}-[0-9]{2}-[0-9]{2}(?:-[0-9]+)?")


def mac_command(*args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=8, check=True)
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout.strip()


def wifi_name(interface):
    output = mac_command("/usr/sbin/networksetup", "-getairportnetwork", interface)
    match = re.match(r"^Current (?:Wi-Fi|AirPort) Network:\s*(.+)$", output)
    name = match.group(1) if match else ""
    if not name or name.casefold() in {"<redacted>", "redacted"}:
        summary = mac_command("/usr/sbin/ipconfig", "getsummary", interface)
        match = re.search(r"^\s*SSID\s*:\s*(.+)$", summary, re.MULTILINE)
        name = match.group(1).strip() if match else ""
    return name if name and name.casefold() not in {"<redacted>", "redacted"} else ""


def mac_wifi():
    ports = mac_command("/usr/sbin/networksetup", "-listallhardwareports")
    devices = re.findall(r"^Hardware Port: (?:Wi-Fi|AirPort)\s*\nDevice: (en\d+)\s*$",
                         ports, flags=re.MULTILINE)
    for interface in devices:
        ip = mac_command("/usr/sbin/ipconfig", "getifaddr", interface)
        if ip:
            return interface, ip
    return "", ""


class BatchHandler(UploadHandler):
    def count_header(self, name):
        values = self.headers.get_all(name, [])
        if not values:
            return None
        if len(values) != 1 or not re.fullmatch(r"[0-9]{1,8}", values[0]):
            raise ValueError(f"{name} must be a whole number.")
        return int(values[0])

    def do_POST(self):
        if self.path not in {"/v1/finish", UPLOAD_PATH}:
            super().do_POST()
            return
        if not self.authorized():
            return
        try:
            expected = self.count_header("X-Media-Count")
            index = self.count_header("X-Media-Index")
            if self.path == "/v1/finish":
                self.finish_batch(expected)
            else:
                self.receive_item(expected, index)
        except ValueError as error:
            self.send_json(HTTPStatus.BAD_REQUEST, {"error": str(error)})

    def finish_batch(self, expected):
        server = self.server
        with server.gate:
            if server.closing:
                self.send_json(HTTPStatus.CONFLICT, {"error": "This batch is already closing."})
                return
            server.closing = True
            server.gate.wait_for(lambda: server.active == 0)
            target = server.expected if server.expected is not None else server.finish_expected
            if target is None:
                target = expected
            matches = (target is None or server.received == target)
            if expected is not None and target != expected:
                matches = False
            if not matches:
                if server.expected is None and server.finish_expected is None:
                    server.finish_expected = expected
                server.closing = False
                screen.note(f"iPhone transfer incomplete: {server.received}/{target} received. Waiting for the rest.")
                self.send_json(HTTPStatus.CONFLICT, {"error": "Batch count does not match.",
                                                     "received": server.received, "expected": target})
                return
        screen.note(f"iPhone transfer complete: {server.received} file(s) received.")
        try:
            self.send_json(HTTPStatus.OK, {"batch_received": True})
        finally:
            server.finished.set()

    def receive_item(self, expected, index):
        server = self.server
        if (expected is None) != (index is None) or (index is not None and not 1 <= index <= expected):
            raise ValueError("Send X-Media-Count and a one-based X-Media-Index together.")
        with server.gate:
            if server.closing or index in server.in_flight or index in server.completed:
                self.send_json(HTTPStatus.CONFLICT, {"error": "The batch or item is already closed or in progress."})
                return
            if (server.expected is not None and server.expected != expected) or (expected is not None and server.legacy):
                raise ValueError("Use the same batch count and index headers for every item.")
            server.expected = expected
            server.legacy = expected is None
            if index is not None:
                server.in_flight.add(index)
            server.active += 1
            self.item_label = f"file {index}/{expected}" if index is not None else "file"
        try:
            self.item_stored = False
            self.next_progress = time.monotonic() + 1
            self.show_transfer(0, log=f"Receiving {self.item_label} from iPhone…")
            super().do_POST()
        finally:
            with server.gate:
                server.in_flight.discard(index)
                server.active -= 1
                server.last_upload_activity = time.monotonic()
                if index is None and not self.item_stored:
                    server.legacy_failed = True
                if not self.item_stored:
                    screen.note("An iPhone upload did not complete.")
                server.gate.notify_all()

    def report_progress(self, size):
        now = time.monotonic()
        if now < self.next_progress:
            return
        self.next_progress = now + 1
        self.show_transfer(size)

    def show_transfer(self, size, log=None):
        length = self.headers.get("Content-Length", "")
        total = int(length) if re.fullmatch(r"[0-9]{1,12}", length) else None
        detail = f"{size / MIB:.1f}/{total / MIB:.1f} MiB" if total else f"{size / MIB:.1f} MiB received"
        screen.show(f"iPhone → Mac · {self.item_label}", size, total, detail=detail, log=log)

    def save(self):
        status, result = super().save()
        self.item_stored = True
        server = self.server
        index = self.count_header("X-Media-Index")
        with server.gate:
            if index is not None:
                server.completed.add(index)
            server.received += 1
            count = str(server.received)
            if server.expected is not None:
                count += f"/{server.expected}"
            screen.show("iPhone → Mac", server.received if server.expected is not None else None,
                        server.expected, detail=f"{count} received",
                        log=f"Received {count}: {result['filename']} ({result['bytes'] / MIB:.1f} MiB)")
        return status, result


def wait_for_batch(server, wait, idle_seconds):
    started = time.monotonic()
    previous_status = None
    while not server.finished.is_set():
        server.handle_request()
        with server.gate:
            if server.closing or server.active:
                previous_status = None
                continue
            now = time.monotonic()
            last_activity = server.last_upload_activity or started
            expected = server.expected if server.expected is not None else server.finish_expected
            complete = server.received == expected if expected is not None else not server.legacy_failed
            if server.received and complete:
                if now - last_activity >= idle_seconds:
                    server.closing = True
                    screen.clear()
                    return True
                continue

            if now - last_activity >= wait:
                server.closing = True
                screen.note("Timed out before the iPhone batch completed. Staged files are retained.")
                return False
            if server.received:
                status = (f"Waiting for remaining iPhone files: {server.received}/{expected} received."
                          if expected is not None else "An iPhone upload failed. Waiting for the Shortcut to finish.")
                if previous_status != status:
                    screen.show("iPhone → Mac", server.received, expected, detail=status, log=status)
                    previous_status = status
    return True


def receive_batch(ip, port, inbox, token, wait, idle_seconds):
    options = SimpleNamespace(workers=4, max_bytes=2048 * MIB, reserve_bytes=512 * MIB, upload_timeout=600)
    with Receiver((ip, port), inbox, options, token, None) as server:
        server.RequestHandlerClass = BatchHandler
        server.finished = Event()
        server.gate = Condition()
        server.active = 0
        server.expected = None
        server.finish_expected = None
        server.received = 0
        server.legacy = False
        server.legacy_failed = False
        server.last_upload_activity = None
        server.in_flight = set()
        server.completed = set()
        server.closing = False
        server.timeout = 0.5
        print(f"Listening on http://{ip}:{port}. Run your iPhone Shortcut now.", flush=True)
        return wait_for_batch(server, wait, idle_seconds)


def staged_media(inbox):
    return sorted(
        path
        for first in inbox.glob("[0-9a-f][0-9a-f]") if first.is_dir() and not first.is_symlink()
        for digest in first.iterdir() if digest.is_dir() and not digest.is_symlink()
        for path in digest.iterdir()
        if not path.is_symlink() and path.is_file() and path.suffix.lower() in MEDIA
    )


def normalize_target(value):
    if not REMOTE.fullmatch(value):
        raise ValueError("Use a named rclone remote, for example archive:Meta Glasses.")
    name, folder = value.split(":", 1)
    if folder.startswith("/") or "\\" in folder or {".", ".."}.intersection(folder.split("/")):
        raise ValueError("Use a relative remote path without traversal segments.")
    return f"{name}:{folder.rstrip('/')}"


def configured_remotes(rclone):
    command = [rclone, "listremotes"]
    listing = subprocess.run([*command, "--json"], capture_output=True, text=True, timeout=15)
    if listing.returncode == 0:
        rows = json.loads(listing.stdout)
        if rows is not None and not isinstance(rows, list):
            raise ValueError("rclone returned an unexpected remote listing.")
        remotes = {}
        for row in rows or []:
            if not isinstance(row, dict):
                raise ValueError("rclone returned an unexpected remote listing.")
            fields = {key.casefold(): value for key, value in row.items()}
            if not all(isinstance(fields.get(key), str) for key in ("name", "type")):
                raise ValueError("rclone did not return the name and type of each remote.")
            remotes[fields["name"].rstrip(":")] = fields["type"].strip().casefold()
        return remotes

    # Older rclone versions do not provide JSON output for listremotes.
    listing = subprocess.run([*command, "--long"], capture_output=True, text=True, timeout=15)
    if listing.returncode:
        raise ValueError(f"rclone couldn't list configured remotes. {listing.stderr.strip()}")
    return {name.strip(): info.strip().casefold()
            for line in listing.stdout.splitlines()
            for name, colon, info in [line.partition(":")] if colon and name.strip()}


def batch_root(target):
    key = hashlib.sha256(target.encode()).hexdigest()[:16]
    root = data_home() / "Batches" / key
    if sys.platform.startswith("linux") and not root.exists():
        legacy = Path.home() / "Library/Application Support/GlassesRelay/Batches" / key
        if legacy.is_dir():
            return legacy
    return root


@contextmanager
def locked_inbox(root, *, retry=False):
    root.mkdir(parents=True, exist_ok=True)
    with instance_lock(root):
        inbox = root / "inbox"
        pending = [
            folder / "inbox" for folder in root.iterdir()
            if LOCAL_BATCH.fullmatch(folder.name) and ordinary_directory(folder)
            and ordinary_directory(folder / "inbox")
            and (folder / "inbox" / ".glasses-relay-spool").is_file()
            and staged_media(folder / "inbox")
        ]
        if pending:
            if len(pending) > 1 or staged_media(inbox):
                raise ValueError(f"Multiple batches are pending in {root}. Keep the staged files and review their folders before retrying.")
            if not retry:
                raise ValueError(f"Local batch {pending[0].parent.name} is pending. Run with --retry first.")
            inbox = pending[0]
        inbox.mkdir(exist_ok=True)
        # Older Unix releases lock the inbox itself.
        legacy_lock = instance_lock(inbox) if os.name != "nt" else nullcontext()
        with legacy_lock:
            yield inbox


def ordinary_directory(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISDIR(info.st_mode) and not (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def name_local_batch(root, inbox):
    if inbox.parent == root:
        label = f"Batch-{date.today().isoformat()}"
        for number in count(1):
            folder = root / (label if number == 1 else f"{label}-{number}")
            try:
                folder.mkdir()
            except FileExistsError:
                continue
            inbox = inbox.rename(folder / "inbox")
            break
    print(f"Local batch: {inbox.parent}", flush=True)
    return inbox


def clean_local_batch(root, inbox):
    remove_empty_inbox(inbox)
    if inbox.parent != root and not inbox.exists():
        try:
            inbox.parent.rmdir()
        except OSError:
            pass


def remove_empty_inbox(inbox):
    known = {inbox / ".receiver.lock", inbox / ".glasses-relay-spool"}
    for marker in known:
        if not marker.is_symlink() and marker.is_file() and not marker.stat().st_size:
            marker.unlink()
    empty_dirs = [inbox / ".receiving"]
    for prefix in inbox.glob("[0-9a-f][0-9a-f]"):
        if ordinary_directory(prefix):
            empty_dirs.extend(path for path in prefix.iterdir()
                              if re.fullmatch(r"[0-9a-f]{64}", path.name))
            empty_dirs.append(prefix)
    for directory in (*empty_dirs, inbox):
        if not ordinary_directory(directory):
            continue
        try:
            directory.rmdir()
        except OSError:
            pass
    if inbox.exists():
        screen.note(f"Staging folder still contains other files: {inbox}")


def send_archive(rclone, remote, inbox, count):
    relay = Path(__file__).resolve().with_name("relay.py")
    result = subprocess.run([
        sys.executable, str(relay), "once", "--source", str(inbox),
        "--state", str(batch_root(remote) / "state"), "--remote", remote, "--rclone", rclone,
        "--consume-spool", "--settle-seconds", "0", "--max-pending", str(max(32, count)),
        "--retry-now", "--recheck-delivered", "--show-progress",
    ])
    return result.returncode == 0


def notify(message):
    screen.note(message)
    osascript = shutil.which("osascript")
    if osascript:
        subprocess.run([osascript, "-e",
                        f'display notification "{message}" with title "Glasses Relay"'], check=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", type=IPv4Address, help="Override the detected local IPv4 address")
    parser.add_argument("--port", type=int, default=8788)
    parser.add_argument("--wait", type=int, default=1800, help="Seconds to wait for a missing or incomplete iPhone transfer")
    parser.add_argument("--idle-seconds", type=int, default=10,
                        help="Quiet time after the last successful iPhone transfer before cloud upload (default: %(default)s seconds)")
    parser.add_argument("--remote", default="archive:Meta Glasses", help="Archive destination, or a Google Photos album")
    parser.add_argument("--retry", action="store_true", help="Upload retained files without starting a receiver")
    parser.add_argument("--staged-from", help="With --retry, read a batch staged under a different destination")
    cleanup = parser.add_mutually_exclusive_group()
    cleanup.add_argument("--archive-to-drive", help="After Google Photos, verify a Drive archive and clear local staging")
    cleanup.add_argument("--delete-after-photos", action="store_true",
                         help="Remove staging after Photos confirmation. For a processing video or read-back 404, an exact fresh album match is sufficient")
    parser.add_argument("--photos-ready-wait", type=int, default=DEFAULT_READY_WAIT,
                        help="Optional seconds to retry unreadable videos before checking again for an exact album match (default: %(default)s)")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or min(args.wait, args.idle_seconds) < 1:
        parser.error("Use a valid port and a positive wait time.")
    if args.photos_ready_wait < 0:
        parser.error("--photos-ready-wait cannot be negative.")
    if args.staged_from and not args.retry:
        parser.error("--staged-from requires --retry.")
    try:
        remote = normalize_target(args.remote)
        staging_target = normalize_target(args.staged_from) if args.staged_from else remote
        drive_archive = normalize_target(args.archive_to_drive) if args.archive_to_drive else None
    except ValueError as error:
        parser.error(str(error))

    rclone = shutil.which("rclone")
    if not rclone:
        parser.error("Install and configure rclone before running a batch.")
    backends = configured_remotes(rclone)
    name, folder = remote.split(":", 1)
    if name not in backends:
        available = ", ".join(f"{label}: ({backend})" for label, backend in sorted(backends.items())) or "none"
        parser.error(f"rclone did not list {name}: in the current config. Available remotes: {available}. "
                     "Use the exact remote name or set RCLONE_CONFIG to the config you used.")
    is_photos = bool(re.match(r"^google ?photos(?:\s|$)", backends[name]))
    if is_photos and not re.fullmatch(r"album/[^/]+", folder):
        parser.error("For Google Photos, use a destination such as 'Meta to Google Photos:album/Meta Glasses'.")
    if args.delete_after_photos and not is_photos:
        parser.error(f"--delete-after-photos requires a Google Photos remote. "
                     f"{name}: is configured as {backends[name]}.")
    if drive_archive and (not is_photos or not re.match(
            r"^drive(?:\s|$)", backends.get(drive_archive.split(":", 1)[0], ""))):
        parser.error("--archive-to-drive requires a Google Photos destination and a configured Google Drive archive.")

    root = batch_root(staging_target)
    with locked_inbox(root, retry=args.retry) as inbox:
        (inbox / ".glasses-relay-spool").touch()
        if not args.retry:
            interface, detected_ip = mac_wifi() if sys.platform == "darwin" and not args.bind else ("", "")
            ip = str(args.bind) if args.bind else detected_ip or lan_address()
            if not ip:
                parser.error("No local IPv4 address found. Connect to your network or specify --bind.")
            if ip == detected_ip:
                name = wifi_name(interface) or "Wi-Fi (network name hidden or unavailable)"
                print(f"Network: {name} ({interface})")
            else:
                print("Network: manual IPv4 binding" if args.bind else "Network: default-route IPv4")
            print(f"IPv4 address: {ip}", flush=True)
            token = load_token(token_path())
            if not receive_batch(ip, args.port, inbox, token, args.wait, args.idle_seconds):
                print("Use --retry to upload what was received, or start a new batch to resend.")
                return 1

        files = staged_media(inbox)
        if not files:
            clean_local_batch(root, inbox)
            print(f"No media staged for {staging_target}. Nothing to upload.")
            return 0
        dated_inbox = name_local_batch(root, inbox)
        files = [dated_inbox / path.relative_to(inbox) for path in files]
        inbox = dated_inbox

        if is_photos:
            album = PhotosAlbum(rclone, remote, ready_wait=args.photos_ready_wait)
            originals = None if drive_archive or args.delete_after_photos else batch_root(remote) / "photos-originals"
            print(f"Uploading to Google Photos: {len(files)} staged file(s) to {remote}", flush=True)
            confirmed, failed = album.send(files, inbox, originals, delete_after_photos=args.delete_after_photos)
            if failed or confirmed != len(files):
                screen.note("Google Photos batch incomplete. Pending files stay staged. Retry with the same options.")
                return 1
            if args.delete_after_photos:
                clean_local_batch(root, inbox)
                notify("Done. Google Photos album entries confirmed. Staging files removed.")
                return 0
            if originals is not None:
                clean_local_batch(root, inbox)
                screen.note(f"Local originals retained at {originals}")
                notify("Done. Google Photos album confirmed. Local originals retained.")
                return 0

        destination = drive_archive or remote
        screen.clear()
        print(f"Uploading to cloud: {len(files)} staged file(s) to {destination}", flush=True)
        copied = send_archive(rclone, destination, inbox, len(files))
        remaining = len(staged_media(inbox))
        if not copied or remaining:
            print(f"Batch incomplete. {remaining} file(s) remain in {inbox.parent}. Run with --retry to resume.")
            return 1
        clean_local_batch(root, inbox)
        notify("Done. Cloud copies verified and staging files removed.")
        return 0


if __name__ == "__main__":
    if os.name != "nt":
        os.umask(0o077)
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        screen.clear()
        sys.exit("\nStopped. Unverified staged media is available for retry.")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        screen.clear()
        sys.exit(f"Glasses Relay: {error}")
