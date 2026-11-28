#!/usr/bin/env python3
"""Receive Apple Shortcuts file uploads into a private local media archive."""
from __future__ import annotations

import argparse
import hashlib
import hmac
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import ssl
import tempfile
import threading
import time
from urllib.parse import unquote

from host import file_lock, token_path
from relay import MEDIA

MIB = 1024 * 1024
UPLOAD_PATH = "/v1/media"
LOOKUP = re.compile(r"/v1/media/([a-fA-F0-9]{64})")
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")


class RequestError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def load_token(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        with path.open("x") as file:
            file.write(secrets.token_urlsafe(32) + "\n")
    except FileExistsError:
        pass
    if path.is_symlink() or not path.is_file() or (os.name != "nt" and path.stat().st_mode & 0o077):
        raise ValueError("Token file must be a private regular file (chmod 600).")
    value = path.read_text(encoding="ascii").strip()
    if not TOKEN.fullmatch(value):
        raise ValueError("Invalid token file. Move it aside and restart to generate a new token.")
    return ("Bearer " + value).encode("ascii")


def media_name(header, sample, digest):
    original = unquote(header or "", errors="replace")
    original = original.replace("\\", "/").rsplit("/", 1)[-1]
    stem, extension = os.path.splitext(original)
    if extension.lower() not in MEDIA:
        stem = original
        if sample.startswith(b"\xff\xd8\xff"):
            extension = ".jpg"
        elif sample.startswith(b"\x89PNG\r\n\x1a\n"):
            extension = ".png"
        elif sample[4:8] == b"ftyp":
            brand = sample[8:12]
            if brand in (b"heic", b"heix", b"hevc", b"hevx", b"mif1", b"msf1"):
                extension = ".heic"
            else:
                extension = ".mov" if brand == b"qt  " else ".mp4"
        else:
            raise RequestError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Supply a supported media file name.")
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "-", stem).strip("._-")[:96] or "capture-" + digest[:12]
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])", stem.split(".", 1)[0]):
        stem = "capture-" + stem
    return stem + extension.lower()


class Receiver(ThreadingHTTPServer):
    # One request per socket and a bounded number of in-flight uploads.
    daemon_threads = False
    allow_reuse_address = True

    def __init__(self, address, inbox, options, token, tls):
        self.inbox = inbox
        self.options = options
        self.token = token
        self.tls = tls
        self.slots = threading.BoundedSemaphore(options.workers)
        self.commit_lock = threading.Lock()
        self.scratch = inbox / ".receiving"
        self.scratch.mkdir(exist_ok=True)
        for item in self.scratch.glob("incoming-*"):
            if item.is_file():
                item.unlink()
        super().__init__(address, UploadHandler)

    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, address):
        try:
            request.settimeout(30)
            if self.tls:
                request = self.tls.wrap_socket(request, server_side=True)
        except OSError:
            self.shutdown_request(request)
            self.slots.release()
            return
        try:
            super().process_request_thread(request, address)
        finally:
            self.slots.release()

    def existing(self, digest):
        directory = self.inbox / digest[:2] / digest
        if directory.is_symlink() or directory.parent.is_symlink() or not directory.is_dir():
            return None
        return next((p for p in directory.iterdir() if p.is_file() and not p.is_symlink()), None)

    def commit(self, temporary, filename, digest):
        with self.commit_lock:
            existing = self.existing(digest)
            if existing:
                return False, existing
            path = self.inbox / digest[:2] / digest / filename
            path.parent.mkdir(parents=True, exist_ok=True)
            os.replace(temporary, path)
            return True, path


class UploadHandler(BaseHTTPRequestHandler):
    server: Receiver
    protocol_version = "HTTP/1.1"
    server_version = "GlassesRelay"

    def log_message(self, format, *args):
        # Standard access logs can disclose identifiers or request paths.
        return

    def send_json(self, status, payload):
        self.close_connection = True
        data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def handle_expect_100(self):
        if not self.authorized():
            return False
        return super().handle_expect_100()

    def authorized(self):
        values = self.headers.get_all("Authorization", [])
        if len(values) == 1 and hmac.compare_digest(self.server.token, values[0].encode("latin-1")):
            return True
        self.send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid upload token."})
        return False

    def do_GET(self):
        if not self.authorized():
            return
        match = LOOKUP.fullmatch(self.path)
        if self.path == "/v1/health":
            self.send_json(HTTPStatus.OK, {"ok": True})
        elif match:
            digest = match[1].lower()
            self.send_json(HTTPStatus.OK, {"present": self.server.existing(digest) is not None})
        else:
            self.send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown path."})

    def body_chunks(self):
        lengths = self.headers.get_all("Content-Length", [])
        encoding = self.headers.get_all("Transfer-Encoding", [])
        deadline = time.monotonic() + self.server.options.upload_timeout
        remaining_budget = self.server.options.max_bytes

        def read_bytes(count):
            while count:
                if time.monotonic() > deadline:
                    raise RequestError(HTTPStatus.REQUEST_TIMEOUT, "Upload took too long.")
                data = self.rfile.read1(min(count, MIB))
                if not data:
                    raise RequestError(HTTPStatus.BAD_REQUEST, "Incomplete upload.")
                count -= len(data)
                yield data

        if not encoding:
            if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,12}", lengths[0]):
                raise RequestError(HTTPStatus.LENGTH_REQUIRED, "Send Content-Length or chunked encoding.")
            size = int(lengths[0])
            if size > remaining_budget:
                raise RequestError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "File exceeds upload limit.")
            yield from read_bytes(size)
            return

        if lengths or len(encoding) != 1 or encoding[0].lower() != "chunked":
            raise RequestError(HTTPStatus.BAD_REQUEST, "Invalid transfer encoding.")
        while True:
            if time.monotonic() > deadline:
                raise RequestError(HTTPStatus.REQUEST_TIMEOUT, "Upload took too long.")
            line = self.rfile.readline(128)
            marker = line[:-2].split(b";", 1)[0]
            if not line.endswith(b"\r\n") or not re.fullmatch(b"[0-9A-Fa-f]{1,12}", marker):
                raise RequestError(HTTPStatus.BAD_REQUEST, "Invalid chunk length.")
            length = int(marker, 16)
            if not length:
                for _ in range(16):
                    trailer = self.rfile.readline(1024)
                    if trailer == b"\r\n":
                        return
                    if not trailer.endswith(b"\r\n") or b":" not in trailer:
                        break
                raise RequestError(HTTPStatus.BAD_REQUEST, "Invalid chunk trailer.")
            if length > remaining_budget:
                raise RequestError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "File exceeds upload limit.")
            remaining_budget -= length
            yield from read_bytes(length)
            if self.rfile.read(2) != b"\r\n":
                raise RequestError(HTTPStatus.BAD_REQUEST, "Missing chunk delimiter.")

    def report_progress(self, size):
        pass

    def save(self):
        digest = hashlib.sha256()
        sample = bytearray()
        size = 0
        with tempfile.NamedTemporaryFile(dir=self.server.scratch, prefix="incoming-", delete=False) as file:
            temporary = Path(file.name)
        try:
            with temporary.open("wb") as file:
                for data in self.body_chunks():
                    if shutil.disk_usage(self.server.inbox).free < self.server.options.reserve_bytes + len(data):
                        raise RequestError(HTTPStatus.INSUFFICIENT_STORAGE, "Receiver is low on disk space.")
                    if len(sample) < 32:
                        sample.extend(data[:32 - len(sample)])
                    digest.update(data)
                    size += len(data)
                    file.write(data)
                    self.report_progress(size)
                if not size:
                    raise RequestError(HTTPStatus.BAD_REQUEST, "Empty upload.")
                content_hash = digest.hexdigest()
                filename = media_name(self.headers.get("X-Filename"), sample, content_hash)
                file.flush()
                os.fsync(file.fileno())
            created, path = self.server.commit(temporary, filename, content_hash)
        finally:
            temporary.unlink(missing_ok=True)
        return (HTTPStatus.CREATED if created else HTTPStatus.OK,
                {"stored": True, "duplicate": not created, "sha256": content_hash,
                 "bytes": size, "filename": path.name})

    def do_POST(self):
        if not self.authorized():
            return
        if self.path != UPLOAD_PATH:
            self.send_json(HTTPStatus.NOT_FOUND, {"error": "Unknown path."})
            return
        content_type = self.headers.get_content_type()
        if content_type.startswith("multipart/") or content_type in ("application/json", "application/x-www-form-urlencoded"):
            self.send_json(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, {"error": "Send the file itself as the request body."})
            return
        try:
            status, result = self.save()
        except RequestError as error:
            status, result = error.status, {"error": str(error)}
        except TimeoutError:
            status, result = HTTPStatus.REQUEST_TIMEOUT, {"error": "Connection timed out."}
        except OSError as error:
            print(f"Upload storage error: {error}", flush=True)
            status, result = HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "File could not be stored. Retry later."}
        self.send_json(status, result)


def instance_lock(inbox):
    return file_lock(inbox / ".receiver.lock")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="127.0.0.1", help="Use your LAN IPv4 address to accept iPhone uploads")
    parser.add_argument("--port", type=int, default=8788)
    parser.add_argument("--inbox", type=Path, default=Path.home() / "GlassesRelayInbox")
    parser.add_argument("--token-file", type=Path, default=token_path())
    parser.add_argument("--max-mib", type=int, default=2048)
    parser.add_argument("--reserve-mib", type=int, default=512)
    parser.add_argument("--upload-timeout", type=int, default=600)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--tls-cert", type=Path)
    parser.add_argument("--tls-key", type=Path)
    options = parser.parse_args()
    if not 1 <= options.port <= 65535 or not 1 <= options.workers <= 32:
        parser.error("Choose port 1–65535 and 1–32 workers.")
    if min(options.max_mib, options.upload_timeout) < 1 or options.reserve_mib < 0:
        parser.error("Upload limit and timeout must be positive. Disk reserve may be zero.")
    options.max_bytes = options.max_mib * MIB
    options.reserve_bytes = options.reserve_mib * MIB
    if bool(options.tls_cert) != bool(options.tls_key):
        parser.error("Provide both --tls-cert and --tls-key for HTTPS.")
    tls = None
    if options.tls_cert:
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version = ssl.TLSVersion.TLSv1_2
        tls.load_cert_chain(options.tls_cert, options.tls_key)
    inbox = options.inbox.expanduser().resolve()
    token_file = options.token_file.expanduser().resolve()
    if token_file.is_relative_to(inbox):
        parser.error("Store the token outside the inbox.")
    inbox.mkdir(parents=True, mode=0o700, exist_ok=True)
    with instance_lock(inbox):
        token = load_token(options.token_file.expanduser())
        with Receiver((options.bind, options.port), inbox, options, token, tls) as server:
            print(f"Listening on {'https' if tls else 'http'}://{options.bind}:{options.port}")
            print(f"Inbox: {inbox}\nUpload token is in: {token_file}", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                return


if __name__ == "__main__":
    if os.name != "nt":
        os.umask(0o077)
    try:
        main()
    except (OSError, ValueError) as error:
        raise SystemExit(f"Glasses Relay receiver: {error}") from error
