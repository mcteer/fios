from concurrent.futures import ThreadPoolExecutor
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import unittest
from urllib.parse import parse_qs

from backend.enrollment import Rejected
from backend.web_search import SearxProvider, validate_query


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.received = threading.Event()
        self.release = threading.Event()
        self.release.set()
        self.response = 200, json.dumps({"results": [
            {"title": "Public record", "url": "https://example.org/page", "content": "An excerpt"},
            {"title": "Local", "url": "https://127.0.0.1/private", "content": "Never displayed"},
            {"title": "Duplicate", "url": "https://example.org/page", "content": "Same source"},
        ]}).encode(), {}

        case = self

        class LocalProvider(BaseHTTPRequestHandler):
            def do_POST(self):
                case.requests.append((self.path, self.rfile.read(int(self.headers["Content-Length"]))))
                case.received.set()
                case.release.wait(4)
                status, body, headers = case.response
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                for key, value in headers.items():
                    self.send_header(key, value)
                self.end_headers()
                try:
                    self.wfile.write(body)
                except OSError:
                    pass

            def log_message(self, *_args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), LocalProvider)
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.provider = SearxProvider(self.server.server_port, "mwmbl")

    def test_post_contains_only_approved_query_and_fixed_settings(self):
        query = "weather in Zürich  + forecast"
        sources = self.provider.search(query)
        self.assertEqual(self.requests, [("/search", self.requests[0][1])])
        self.assertEqual(parse_qs(self.requests[0][1].decode()), {
            "q": [query], "format": ["json"], "engines": ["mwmbl"],
            "categories": ["general"], "safesearch": ["2"],
        })
        self.assertEqual([(s["id"], s["url"], s["excerpt"]) for s in sources],
                         [("S1", "https://example.org/page", "An excerpt")])

    def test_refuses_redirects_and_unsafe_encodings(self):
        for response in [(302, b"", {"Location": "http://127.0.0.1/other"}),
                         (200, b"", {"Content-Encoding": "gzip"}),
                         (200, b" " * 65537, {})]:
            self.response = response
            with self.assertRaisesRegex(Rejected, "search_unavailable"):
                self.provider.search("public test")
        self.assertEqual(len(self.requests), 3)

    def test_invalid_queries_never_send(self):
        for query in ["!wiki hidden", "today :en", "？ provider", "secret\ntext", "é" * 257]:
            with self.assertRaises(Rejected):
                self.provider.search(query)
        self.assertEqual(self.requests, [])
        self.assertEqual(validate_query("¿Qué día es?"), "¿Qué día es?")


    def test_cancellation_interrupts_the_local_gateway_read(self):
        self.release.clear()
        cancelled = threading.Event()
        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                result = pool.submit(self.provider.search, "public test", cancelled=cancelled)
                self.assertTrue(self.received.wait(1))
                self.provider.cancel(cancelled)
                with self.assertRaisesRegex(Rejected, "search_unavailable"):
                    result.result(timeout=1)
        finally:
            self.release.set()
