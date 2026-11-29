from pathlib import Path
import runpy
from contextlib import contextmanager
from http.server import HTTPServer
from io import BytesIO
from socket import AF_INET, SOCK_STREAM
from threading import Thread
import unittest
from unittest.mock import MagicMock, patch
from backend.enrollment import Rejected

from backend.research_reader import PageReader, page_url, robots_allows

READER = runpy.run_path(str(Path(__file__).resolve().parents[1] / "ops/research/reader.py"))


class ResearchReaderTests(unittest.TestCase):
    def test_robots_uses_most_specific_group_and_path(self):
        rules = """User-agent: *
Disallow: /
User-agent: FiosResearch
Disallow: /archive
Allow: /archive/latest$
"""
        self.assertTrue(robots_allows(rules, "https://example.org/archive/latest"))
        self.assertFalse(robots_allows(rules, "https://example.org/archive/latest/more"))
        self.assertTrue(robots_allows(None, "https://example.org/public"))

    def test_destination_requires_public_https_and_unambiguous_path(self):
        path = READER["public_target"]
        self.assertEqual(path("https://example.org/notes")[:2], ("example.org", "/notes"))
        for url in ("https://127.0.0.1/a", "https://example.local/a",
                    "https://example.org/a?session=x", "https://example.org/a#section",
                    "https://example.org/a%2fb", "https://example.org/a/../b"):
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    path(url)
                with self.assertRaisesRegex(Rejected, "reader_denied"):
                    page_url(url)

    def test_markup_and_subresource_urls_are_excluded_from_extraction(self):
        html = """<html><head><title>Public report</title><meta property="article:published_time"
                    content="2025-12-11"><style>hide this</style></head>
                  <body><nav>navigation</nav><script>ignored</script><p>One finding.</p>
                    <img src="https://example.org/unused"><div>Another finding.</div></body></html>"""
        output = READER["extract"](html, "text/html")
        self.assertEqual(output, ("Public report", "One finding. Another finding.", "2025-12-11"))

    def test_refuses_mixed_answers_before_connecting(self):
        records = [
            (AF_INET, SOCK_STREAM, 6, "", ("93.184.216.34", 443)),
            (AF_INET, SOCK_STREAM, 6, "", ("192.168.1.2", 443)),
        ]
        with patch("socket.getaddrinfo", return_value=records), patch("socket.socket") as dial:
            with self.assertRaisesRegex(ValueError, "nonpublic resolution"):
                READER["retrieve"]("https://example.org/article", False)
            dial.assert_not_called()


    def test_chunk_framing_consumes_wire_budget(self):
        data = b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nTransfer-Encoding: chunked\r\n\r\n1\r\na\r\n0\r\n\r\n"
        class Transport:
            def makefile(self, _mode):
                return BytesIO(data)

        with READER["BoundedResponse"](Transport()) as response:
            response.begin()
            response.fp.remaining = 10
            with self.assertRaisesRegex(ValueError, "wire limit"):
                response.read(11)


    def test_https_request_pins_peer_and_does_not_follow_redirect(self):
        records = [(AF_INET, SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
        transport = MagicMock()
        transport.makefile.return_value = BytesIO(
            b"HTTP/1.1 302 Found\r\nLocation: https://example.org/elsewhere\r\n"
            b"Content-Type: text/plain\r\nContent-Length: 0\r\n\r\n")
        with (patch("socket.getaddrinfo", return_value=records) as resolve,
              patch("socket.socket") as sock,
              patch("ssl.create_default_context") as tls):
            raw = sock.return_value.__enter__.return_value
            raw.getpeername.return_value = ("93.184.216.34", 443)
            tls.return_value.wrap_socket.return_value.__enter__.return_value = transport
            with self.assertRaisesRegex(ValueError, "unsupported response"):
                READER["retrieve"]("https://example.org/article", False)
        resolve.assert_called_once()
        raw.connect.assert_called_once_with(("93.184.216.34", 443))
        tls.return_value.wrap_socket.assert_called_once_with(raw, server_hostname="example.org")
        sent, = transport.sendall.call_args.args
        self.assertTrue(sent.startswith(b"GET /article HTTP/1.1\r\nHost: example.org\r\n"))
        self.assertNotIn(b"Authorization:", sent)
        self.assertNotIn(b"Cookie:", sent)
        self.assertNotIn(b"Referer:", sent)


class ReaderControlTests(unittest.TestCase):
    def setUp(self):
        def fixtures(url, robots):
            self.assertEqual(url, "https://example.org/article")
            self.assertFalse(robots)
            return {"title": "Fixture", "excerpt": "Finding", "published": None,
                    "retrieved": "2026-11-28T00:00:00+00:00"}

        # Replace only the public transport. Local HTTP, permits and payload
        # processing run through the same handlers used by the container.
        fixture = patch.dict(READER["physical_request"].__globals__, {"retrieve": fixtures})
        fixture.start()
        self.addCleanup(fixture.stop)
        key = "1" * 64
        server = HTTPServer(("127.0.0.1", 0), READER["Control"])
        self.addCleanup(server.server_close)
        server.token, server.used, server.born_at = b"Bearer " + key.encode("ascii"), {}, 0
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.reader = PageReader(server.server_port, key)

    def test_guard_refusal_does_not_consume_permit_and_replay_is_denied(self):
        @contextmanager
        def refused():
            raise Rejected("stale", 409)
            yield

        uri = "https://example.org/article"
        params = dict(robots=False, permit="2" * 64, revision="3" * 64)
        with self.assertRaisesRegex(Rejected, "stale"):
            self.reader.request(uri, before_send=refused, **params)
        self.assertEqual(self.reader.request(uri, **params)["excerpt"], "Finding")
        with self.assertRaisesRegex(Rejected, "reader_denied"):
            self.reader.request(uri, **params)
