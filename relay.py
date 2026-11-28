#!/usr/bin/env python3
"""Upload a dedicated media folder to an rclone remote."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time

from host import file_lock
from progress import cloud_copy, screen

MEDIA = {".jpg", ".jpeg", ".heic", ".heif", ".png", ".dng", ".mov", ".mp4", ".m4v"}
REMOTE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_. -]*:[^\r\n]*")
APPLE_PREFIX = re.compile(r"^[a-f0-9]{64}--")


def fingerprint(info):
    return f"{info.st_dev}:{info.st_ino}:{info.st_size}:{info.st_mtime_ns}:{info.st_ctime_ns}"


def object_key(digest, original):
    stem, extension = os.path.splitext(original)
    safe = re.sub(r"[^a-zA-Z0-9._-]+", "-", stem).strip(".-")[:96] or "capture"
    return f"originals/{digest[:2]}/{digest}/{safe}{extension.lower()}"


def stage(source, expected, blobs):
    if source.is_symlink():
        return None
    flags = os.O_RDONLY
    for flag in ("O_NOFOLLOW", "O_NONBLOCK", "O_BINARY"):
        flags |= getattr(os, flag, 0)
    fd = os.open(source, flags)
    temporary = None
    try:
        with os.fdopen(fd, "rb") as incoming:
            initial = os.fstat(incoming.fileno())
            if not stat.S_ISREG(initial.st_mode) or fingerprint(initial) != expected:
                return None
            digest = hashlib.sha256()
            with tempfile.NamedTemporaryFile(dir=blobs, prefix=".stage-", delete=False) as outgoing:
                temporary = Path(outgoing.name)
                for chunk in iter(lambda: incoming.read(1024 * 1024), b""):
                    digest.update(chunk)
                    outgoing.write(chunk)
                if fingerprint(os.fstat(incoming.fileno())) != expected:
                    return None
                outgoing.flush()
                os.fsync(outgoing.fileno())
        content_id = digest.hexdigest()
        os.replace(temporary, blobs / content_id)
        return content_id
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class Relay:
    def __init__(self, options, db):
        self.options = options
        self.db = db
        self.blobs = options.state / "blobs"
        self.blobs.mkdir(exist_ok=True)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY, target TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS objects (
                digest TEXT PRIMARY KEY, key TEXT NOT NULL, uploaded INTEGER NOT NULL DEFAULT 0,
                attempts INTEGER NOT NULL DEFAULT 0, retry_at REAL NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS files (
                path TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, digest TEXT NOT NULL
            );
        """)
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO settings VALUES (1, ?)", (options.remote,))
        if self.db.execute("SELECT target FROM settings WHERE id = 1").fetchone()[0] != options.remote:
            raise ValueError("This state belongs to a different destination. Choose a fresh state directory.")
        pending = {row[0] for row in self.db.execute("SELECT digest FROM objects WHERE uploaded = 0")}
        for blob in self.blobs.iterdir():
            if (blob.name.startswith((".stage-", ".upload-"))
                    or re.fullmatch(r"[a-f0-9]{64}", blob.name)) and blob.name not in pending:
                blob.unlink()
        # A missing staged file can be rebuilt while its source remains available.
        with self.db:
            for digest in pending:
                if not (self.blobs / digest).is_file():
                    self.db.execute("DELETE FROM files WHERE digest = ?", (digest,))
                    self.db.execute("DELETE FROM objects WHERE digest = ?", (digest,))

    def sources(self):
        for directory, subdirectories, names in os.walk(self.options.source, onerror=self.scan_error):
            subdirectories[:] = sorted(name for name in subdirectories if not name.startswith("."))
            for name in sorted(names):
                if name.startswith(".") or Path(name).suffix.lower() not in MEDIA:
                    continue
                yield Path(directory) / name

    @staticmethod
    def scan_error(error):
        print(f"Source scan failed: {error}", file=sys.stderr, flush=True)
        raise error

    def ingest(self):
        available = self.options.max_pending - self.pending()
        for source in self.sources():
            try:
                info = source.lstat()
                if (not stat.S_ISREG(info.st_mode) or not info.st_size
                        or time.time() - info.st_mtime < self.options.settle_seconds):
                    continue
                current = fingerprint(info)
                cached = self.db.execute(
                    "SELECT fingerprint FROM files WHERE path = ?", (str(source),)
                ).fetchone()
                if cached == (current,):
                    continue
                if available < 1:
                    return
                digest = stage(source, current, self.blobs)
                if digest is None:
                    continue
                filename = APPLE_PREFIX.sub("", source.name) if self.options.consume_spool else source.name
                with self.db:
                    added = self.db.execute(
                        "INSERT OR IGNORE INTO objects(digest, key) VALUES (?, ?)",
                        (digest, object_key(digest, filename)),
                    ).rowcount
                    if self.options.recheck_delivered:
                        added += self.db.execute(
                            "UPDATE objects SET uploaded = 0, attempts = 0, retry_at = 0 "
                            "WHERE digest = ? AND uploaded = 1", (digest,),
                        ).rowcount
                    self.db.execute("INSERT OR REPLACE INTO files VALUES (?, ?, ?)",
                                    (str(source), current, digest))
                if self.db.execute("SELECT uploaded FROM objects WHERE digest = ?", (digest,)).fetchone()[0]:
                    (self.blobs / digest).unlink(missing_ok=True)
                available -= added
            except FileNotFoundError:
                continue

    def pending(self):
        return self.db.execute("SELECT count(*) FROM objects WHERE uploaded = 0").fetchone()[0]

    def transfer(self, digest, key, label=None):
        blob = self.blobs / digest
        destination = self.options.remote + key
        base = [self.options.rclone, "--retries", "2", "--low-level-retries", "3",
                "--contimeout", "15s", "--timeout", "90s"]
        timeout = self.options.transfer_timeout
        # Preserve the media extension so rclone can infer remote MIME metadata.
        fd, named_path = tempfile.mkstemp(dir=self.blobs, prefix=".upload-", suffix=Path(key).suffix)
        os.close(fd)
        named_blob = Path(named_path)
        try:
            named_blob.unlink()
            os.link(blob, named_blob)
            command = [*base, "copyto", str(named_blob), destination, "--ignore-existing"]
            if label:
                cloud_copy(command, timeout, label, blob.stat().st_size)
            else:
                subprocess.run([*command, "--stats", "0"], check=True, timeout=timeout)
        finally:
            named_blob.unlink(missing_ok=True)
        if label:
            screen.show(label, detail="Verifying cloud copy", log=f"Verifying cloud copy: {Path(key).name}")
        result = subprocess.run([*base, "lsjson", destination, "--stat", "--hash-type", "SHA-256",
                                 "--hash-type", "MD5"], check=True, stdout=subprocess.PIPE, timeout=timeout)
        metadata = json.loads(result.stdout)
        if not metadata or metadata.get("IsDir") or metadata.get("Size") != blob.stat().st_size:
            return False
        hashes = {name.lower().replace("-", ""): value.lower()
                  for name, value in (metadata.get("Hashes") or {}).items() if value}
        if "sha256" in hashes:
            return hashes["sha256"] == digest
        if "md5" in hashes:
            checksum = hashlib.md5(usedforsecurity=False)
            with blob.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    checksum.update(chunk)
            return hashes["md5"] == checksum.hexdigest()
        result = subprocess.run([*base, "hashsum", "SHA-256", destination, "--download"],
                                check=True, stdout=subprocess.PIPE, timeout=timeout)
        fields = result.stdout.split(maxsplit=1)
        return bool(fields and fields[0].lower() == digest.encode("ascii"))

    def upload(self):
        sent = failed = 0
        jobs = self.db.execute(
            "SELECT digest, key, attempts FROM objects WHERE uploaded = 0 AND retry_at <= ? ORDER BY rowid",
            (float("inf") if self.options.retry_now else time.time(),),
        ).fetchall()
        for index, (digest, key, attempts) in enumerate(jobs, start=1):
            label = f"Cloud file {index}/{len(jobs)}" if self.options.show_progress else None
            if label:
                screen.show(label, 0, 1, detail="Preparing", log=f"{label}: {Path(key).name}")
            try:
                success = self.transfer(digest, key, label)
                if not success:
                    screen.note(f"Cloud verification failed for {digest[:12]}", file=sys.stderr)
            except subprocess.TimeoutExpired:
                screen.note(f"Transfer timed out for {digest[:12]}", file=sys.stderr)
                success = False
            except (subprocess.CalledProcessError, json.JSONDecodeError):
                success = False
            if success:
                with self.db:
                    self.db.execute("UPDATE objects SET uploaded = 1 WHERE digest = ?", (digest,))
                (self.blobs / digest).unlink(missing_ok=True)
                sent += 1
                if self.options.show_progress:
                    screen.show("Cloud verified", sent, len(jobs), detail=f"{sent}/{len(jobs)} files",
                                log=f"Cloud verified {sent}/{len(jobs)}: {Path(key).name}")
            else:
                delay = min(1800, 15 * 2 ** min(7, attempts))
                with self.db:
                    self.db.execute("UPDATE objects SET attempts = attempts + 1, retry_at = ? WHERE digest = ?",
                                    (time.time() + delay, digest))
                failed += 1
                screen.note(f"Upload failed for {digest[:12]}. Retry in {delay}s.", file=sys.stderr)
                # Try the next job next pass so an offline remote doesn't stall the whole queue.
                break
        screen.clear()
        return sent, failed

    def clean_spool(self):
        if not self.options.consume_spool:
            return
        rows = self.db.execute("""
            SELECT path, fingerprint FROM files JOIN objects USING (digest) WHERE uploaded = 1
        """).fetchall()
        for filename, expected in rows:
            path = Path(filename)
            if not path.is_relative_to(self.options.source):
                continue
            try:
                if fingerprint(path.lstat()) == expected:
                    path.unlink()
            except FileNotFoundError:
                pass
            with self.db:
                self.db.execute("DELETE FROM files WHERE path = ?", (filename,))

    def step(self):
        self.ingest()
        sent, failed = self.upload()
        self.clean_spool()
        print(f"Uploaded this pass: {sent} | Pending: {self.pending()} | Transfer failures: {failed}", flush=True)
        return failed


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("once", "run", "status"))
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--remote", required=True, help="Configured rclone remote:path")
    parser.add_argument("--rclone", default="rclone")
    parser.add_argument("--consume-spool", action="store_true", help="Delete delivered files only from the Relay bridge spool")
    parser.add_argument("--retry-now", action="store_true", help="Ignore retry delays during this run")
    parser.add_argument("--show-progress", action="store_true", help="Show cloud transfer progress and verification")
    parser.add_argument("--recheck-delivered", action="store_true", help="Verify fresh submissions against the remote even if a receipt already exists")
    parser.add_argument("--settle-seconds", type=int, default=10)
    parser.add_argument("--interval", type=int, default=30)
    parser.add_argument("--max-pending", type=int, default=32)
    parser.add_argument("--transfer-timeout", type=int, default=3600)
    options = parser.parse_args()
    if not REMOTE.fullmatch(options.remote) or options.remote.partition(":")[1] != ":":
        parser.error("Use a named rclone remote, for example archive:folder")
    remote_name, folder = options.remote.split(":", 1)
    if any(part in (".", "..") for part in folder.split("/")) or folder.startswith("/") or "\\" in folder:
        parser.error("Use a relative remote folder without traversal segments")
    options.remote = f"{remote_name}:{folder.rstrip('/') + '/' if folder else ''}"
    if min(options.interval, options.max_pending, options.transfer_timeout) < 1 or options.settle_seconds < 0:
        parser.error("Time and queue limits must be positive, except settle seconds may be zero")
    options.source = options.source.resolve(strict=True)
    options.state = options.state.resolve()
    if (not options.source.is_dir() or options.state.is_relative_to(options.source)
            or options.source.is_relative_to(options.state)):
        parser.error("Source and state must be separate directories")
    if options.consume_spool and (options.source.name != "inbox" or not (options.source / ".glasses-relay-spool").is_file()):
        parser.error("Spool cleanup is reserved for an explicitly marked bridge inbox")
    options.state.mkdir(parents=True, mode=0o700, exist_ok=True)
    with file_lock(options.state / "run.lock"):
        with sqlite3.connect(options.state / "relay.sqlite3") as db:
            db.execute("PRAGMA journal_mode = WAL")
            relay = Relay(options, db)
            if options.mode == "status":
                uploaded = db.execute("SELECT count(*) FROM objects WHERE uploaded = 1").fetchone()[0]
                print(f"Uploaded total: {uploaded} | Pending: {relay.pending()}")
                return 0
            while True:
                failed = relay.step()
                if options.mode == "once":
                    return int(bool(failed))
                time.sleep(options.interval)


if __name__ == "__main__":
    if os.name != "nt":
        os.umask(0o077)
    try:
        sys.exit(cli())
    except (OSError, ValueError, sqlite3.Error) as error:
        sys.exit(f"Glasses Relay: {error}")
    except KeyboardInterrupt:
        sys.exit(130)
