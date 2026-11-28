from concurrent.futures import ThreadPoolExecutor
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import socket
import tempfile
from threading import Thread
from types import SimpleNamespace
import unittest

from receive import Receiver

TOKEN = "Bearer " + "x" * 43
PHOTO = b"\xff\xd8\xff" + b"glasses photo"
VIDEO = b"\x00\x00\x00\x18ftypqt  " + b"video" * (1024 * 500)


class ReceiverTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.inbox = Path(temp.name)
        options = SimpleNamespace(workers=4, max_bytes=4 * 1024 * 1024,
                                  reserve_bytes=0, upload_timeout=15)
        self.server = Receiver(("127.0.0.1", 0), self.inbox, options, TOKEN.encode(), None)
        self.listener = Thread(target=self.server.serve_forever, daemon=True)
        self.listener.start()
        self.addCleanup(self.stop_server)

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.listener.join(timeout=5)

    def request(self, verb, path="/v1/media", content=None, *, token=TOKEN, **headers):
        client = HTTPConnection(*self.server.server_address, timeout=10)
        try:
            client.request(verb, path, content, {"Authorization": token, **headers})
            response = client.getresponse()
            return response.status, json.loads(response.read())
        finally:
            client.close()

    def test_chunked_video_and_hash_lookup(self):
        digest = hashlib.sha256(VIDEO).hexdigest()
        self.assertEqual(self.request("GET", f"/v1/media/{digest}"), (200, {"present": False}))
        status, result = self.request("POST", content=iter((VIDEO[:100], VIDEO[100:])))
        self.assertEqual(status, 201)
        self.assertEqual(result["sha256"], digest)
        self.assertTrue(result["filename"].endswith(".mov"))
        self.assertEqual((self.inbox / digest[:2] / digest / result["filename"]).read_bytes(), VIDEO)
        self.assertEqual(self.request("GET", f"/v1/media/{digest.upper()}"), (200, {"present": True}))

    def test_concurrent_repeat_preserves_one_copy(self):
        def upload(filename):
            return self.request("POST", content=PHOTO, **{"X-Filename": filename})
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(upload, ("first.jpg", "renamed.jpg")))
        self.assertCountEqual((status for status, _ in results), (200, 201))
        self.assertEqual(results[0][1]["filename"], results[1][1]["filename"])
        self.assertEqual(len(list(self.inbox.rglob("*.jpg"))), 1)

    def test_auth_formats_and_size_limit(self):
        self.assertEqual(self.request("POST", content=PHOTO, token="bad")[0], 401)
        self.assertEqual(self.request("POST", content=b"")[0], 400)
        self.assertEqual(self.request("POST", content=b"unexpected")[0], 415)
        self.assertEqual(self.request("POST", content=PHOTO, **{"Content-Type": "multipart/form-data"})[0], 415)
        # Stream in small enough pieces that the 413 can be read before the socket is closed.
        self.server.options.max_bytes = 14
        self.assertEqual(self.request("POST", content=PHOTO, **{"Content-Length": "100"})[0], 413)
        self.assertEqual(self.request("POST", content=iter((b"too many bytes to fit",)))[0], 413)
        self.assertFalse(list((self.inbox / ".receiving").iterdir()))

    def test_interrupted_upload_does_not_publish_partial_media(self):
        with socket.create_connection(self.server.server_address, timeout=10) as client:
            client.sendall(f"POST /v1/media HTTP/1.1\r\nHost: localhost\r\nAuthorization: {TOKEN}\r\n"
                           "Content-Length: 1000\r\nX-Filename: partial.jpg\r\n\r\n".encode() + PHOTO)
            client.shutdown(socket.SHUT_WR)
            self.assertIn(b"400 Bad Request", client.recv(1024))
        self.assertFalse(list(self.inbox.rglob("*.jpg")))
        self.assertFalse(list((self.inbox / ".receiving").iterdir()))

    def test_url_encoded_name_cannot_escape_inbox(self):
        status, info = self.request("POST", content=PHOTO, **{"X-Filename": "..%2F..%2FTest%20one.JPG"})
        self.assertEqual(status, 201)
        self.assertEqual(info["filename"], "Test-one.jpg")
        self.assertEqual(len(list(self.inbox.rglob("Test-one.jpg"))), 1)
