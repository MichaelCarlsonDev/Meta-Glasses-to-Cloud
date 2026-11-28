#!/usr/bin/env python3
"""Receive one iPhone batch and clean up only after cloud verification."""
from __future__ import annotations

import argparse
import hashlib
from http import HTTPStatus
from ipaddress import IPv4Address
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from threading import Condition, Event
import time
from types import SimpleNamespace

from receive import MIB, UPLOAD_PATH, Receiver, UploadHandler, instance_lock, load_token
from relay import MEDIA, REMOTE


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
    def do_POST(self):
        server = self.server
        if self.path not in {"/v1/finish", UPLOAD_PATH}:
            super().do_POST()
            return
        if not self.authorized():
            return
        if self.path == "/v1/finish":
            with server.gate:
                server.closing = True
                server.gate.wait_for(lambda: server.active == 0)
            try:
                self.send_json(HTTPStatus.OK, {"batch_received": True})
            finally:
                server.finished.set()
            return

        with server.gate:
            accepted = not server.closing
            if accepted:
                server.active += 1
        if not accepted:
            self.send_json(HTTPStatus.CONFLICT, {"error": "This batch has closed."})
            return
        try:
            super().do_POST()
        finally:
            with server.gate:
                server.active -= 1
                server.gate.notify_all()


def receive_batch(ip, port, inbox, token, wait):
    options = SimpleNamespace(workers=4, max_bytes=2048 * MIB, reserve_bytes=512 * MIB, upload_timeout=600)
    with Receiver((ip, port), inbox, options, token, None) as server:
        server.RequestHandlerClass = BatchHandler
        server.finished = Event()
        server.gate = Condition()
        server.active = 0
        server.closing = False
        server.timeout = 0.5
        print(f"Listening on http://{ip}:{port}. Run your iPhone Shortcut now.", flush=True)
        deadline = time.monotonic() + wait
        while not server.finished.is_set():
            if time.monotonic() >= deadline:
                print("No finish signal received. Staged files are retained.")
                return False
            server.handle_request()
    return True


def count_media(inbox):
    return sum(
        not path.is_symlink() and path.is_file() and path.suffix.lower() in MEDIA
        for first in inbox.glob("[0-9a-f][0-9a-f]") if first.is_dir() and not first.is_symlink()
        for digest in first.iterdir() if digest.is_dir() and not digest.is_symlink()
        for path in digest.iterdir()
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", type=IPv4Address, help="Override the detected Mac Wi-Fi IPv4 address")
    parser.add_argument("--port", type=int, default=8788)
    parser.add_argument("--wait", type=int, default=1800, help="Seconds to wait for the Shortcut's finish signal")
    parser.add_argument("--remote", default="archive:Meta Glasses")
    parser.add_argument("--retry", action="store_true", help="Upload retained files without starting a receiver")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or args.wait < 1:
        parser.error("Use a valid port and a positive wait time.")
    if not REMOTE.fullmatch(args.remote):
        parser.error("Use a named rclone remote, for example archive:Meta Glasses.")
    name, folder = args.remote.split(":", 1)
    if folder.startswith("/") or "\\" in folder or {".", ".."}.intersection(folder.split("/")):
        parser.error("Use a relative remote path without traversal segments.")
    remote = f"{name}:{folder.rstrip('/')}"
    rclone = shutil.which("rclone")
    if not rclone:
        parser.error("Install and configure rclone before running a batch.")
    remotes = subprocess.run([rclone, "listremotes"], capture_output=True, text=True, check=True, timeout=15)
    if name + ":" not in remotes.stdout.splitlines():
        parser.error(f"Configure {name}: in rclone first.")

    key = hashlib.sha256(remote.encode()).hexdigest()[:16]
    root = Path.home() / "Library/Application Support/GlassesRelay/Batches" / key
    inbox = root / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    with instance_lock(inbox):
        (inbox / ".glasses-relay-spool").touch()
        if not args.retry:
            interface, detected_ip = mac_wifi()
            ip = str(args.bind) if args.bind else detected_ip
            if not ip:
                parser.error("No Wi-Fi IPv4 address found. Connect to Wi-Fi or specify --bind.")
            if ip == detected_ip:
                name = wifi_name(interface) or "Wi-Fi (network name hidden or unavailable)"
                print(f"Network: {name} ({interface})")
            else:
                print("Network: manual IPv4 binding")
            print(f"IPv4 address: {ip}", flush=True)
            token = load_token(Path.home() / ".config/glasses-relay/upload-token")
            if not receive_batch(ip, args.port, inbox, token, args.wait):
                print("Use --retry to upload what was received, or start a new batch to resend.")
                return 1

        count = count_media(inbox)
        if not count:
            print("No media received. Nothing to upload.")
            return 0

        print(f"Sending {count} staged file(s) to {remote}…", flush=True)
        relay = Path(__file__).resolve().with_name("relay.py")
        result = subprocess.run([
            sys.executable, str(relay), "once", "--source", str(inbox),
            "--state", str(root / "state"), "--remote", remote, "--rclone", rclone,
            "--consume-spool", "--settle-seconds", "0", "--max-pending", str(max(32, count)),
            "--retry-now", "--recheck-delivered",
        ])
        remaining = count_media(inbox)
        if result.returncode or remaining:
            print(f"Batch incomplete. {remaining} file(s) remain on this Mac. Run with --retry to resume.")
            return 1
        print("Done. Cloud copies verified and Mac staging files removed.")
        osascript = shutil.which("osascript")
        if osascript:
            subprocess.run([osascript, "-e", 'display notification "Cloud copies verified. Mac staging files removed." with title "Glasses Relay"'], check=False)
        return 0


if __name__ == "__main__":
    os.umask(0o077)
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("\nStopped. Unverified staged media is available for retry.")
    except (OSError, subprocess.SubprocessError) as error:
        sys.exit(f"Glasses Relay: {error}")
