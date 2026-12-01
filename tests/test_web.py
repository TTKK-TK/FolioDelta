import http.client
import json
import threading
import unittest
from pathlib import Path

from foliodelta.web import ReviewServer

ROOT = Path(__file__).resolve().parents[1]


class WebTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ReviewServer(0)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def request(self, method, path, body=None, headers=None):
        client = http.client.HTTPConnection(*self.server.server_address, timeout=5)
        try:
            client.request(method, path, body=body, headers=headers or {})
            response = client.getresponse()
            return response.status, dict(response.getheaders()), response.read()
        finally:
            client.close()

    def test_home_and_static_assets(self):
        code, headers, page = self.request("GET", "/")
        self.assertEqual(code, 200)
        self.assertIn(self.server.token.encode(), page)
        self.assertNotIn(b"__FOLIO_TOKEN__", page)
        self.assertIn("no-store", headers["Cache-Control"])
        for path in ("/app.js", "/style.css"):
            self.assertEqual(self.request("GET", path)[0], 200)

    def test_local_comparison_and_rejected_requests(self):
        before = (ROOT / "examples" / "before.docx").read_bytes()
        after = (ROOT / "examples" / "after.docx").read_bytes()
        headers = {
            "Content-Type": "application/octet-stream",
            "X-Folio-First-Bytes": str(len(before)),
            "X-Folio-Token": self.server.token,
            "Origin": self.server.base_url,
        }
        status, _, body = self.request("POST", "/compare", before + after, headers)
        self.assertEqual(status, 200)
        self.assertIn("东门".encode(), body)
        for extra in ({"X-Folio-Token": ""}, {"Origin": "https://example.org"}):
            code, _, message = self.request(
                "POST", "/compare", before + after, {**headers, **extra}
            )
            self.assertEqual(code, 403)
            self.assertTrue(json.loads(message)["error"])
        self.assertEqual(
            self.request(
                "POST", "/compare", b"ab", {**headers, "X-Folio-First-Bytes": "1"}
            )[0],
            422,
        )

    def test_host_and_body_bounds(self):
        self.assertEqual(
            self.request("GET", "/", headers={"Host": "example.org"})[0], 403
        )
        self.assertEqual(self.request("GET", "/missing")[0], 404)
        headers = {
            "X-Folio-Token": self.server.token,
            "X-Folio-First-Bytes": "0",
            "Content-Type": "application/octet-stream",
        }
        self.assertEqual(self.request("POST", "/compare", b"abc", headers)[0], 413)
