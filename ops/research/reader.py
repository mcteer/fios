"""Loopback-only research reader with one bounded public HTTPS request per permit."""

from datetime import date, datetime, timezone
from http.client import HTTPResponse, HTTPException
from http.server import BaseHTTPRequestHandler, HTTPServer
from html.parser import HTMLParser
import hmac
import ipaddress
import json
import multiprocessing
from multiprocessing.connection import wait
import re
import socket
import ssl
import time
import unicodedata
from urllib.parse import urlsplit

MAX_BODY = 256 * 1024
AGENT = "FiosResearch"
DIGEST = re.compile(r"[a-f0-9]{64}")
LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
PATH = re.compile(r"/[A-Za-z0-9._~!$&'()*+,;=:@/-]*")


def public_target(value):
    """Validate a narrow, query-free URL form before DNS or network access."""
    if not isinstance(value, str) or not value.isascii() or len(value) > 2048:
        raise ValueError("unsafe URL")
    if any(ord(c) <= 32 or ord(c) == 127 for c in value) or not value.startswith("https://"):
        raise ValueError("unsafe URL")
    url = urlsplit(value)
    host = url.hostname or ""
    labels = host.split(".")
    if (url.netloc not in (host, host + ":443") or len(labels) < 2
            or not all(LABEL.fullmatch(label) for label in labels)
            or not labels[-1][0].isalpha() or labels[-1] in
            {"localhost", "local", "internal", "lan", "home", "test", "invalid", "example", "onion"}
            or "?" in value or "#" in value):
        raise ValueError("unsafe URL")
    path = url.path or "/"
    if not PATH.fullmatch(path) or "//" in path or set(path.split("/")) & {".", ".."}:
        raise ValueError("unsafe path")
    return host, path, "https://" + host + path


def public_peer(value):
    address = ipaddress.ip_address(value)
    if isinstance(address, ipaddress.IPv6Address) and not address in ipaddress.IPv6Network("2000::/3"):
        return False
    return (address.is_global and not address.is_multicast and not address.is_reserved
            and not address.is_loopback and not getattr(address, "ipv4_mapped", None)
            and not getattr(address, "sixtofour", None)
            and not getattr(address, "teredo", None))


class WireLimit:
    """Bound bytes consumed by HTTP parsing, including chunk framing."""

    def __init__(self, stream):
        self.stream = stream
        self.remaining = 16 * 1024

    def consume(self, method, size):
        if size < 0:
            size = self.remaining + 1
        data = method(min(size, self.remaining + 1))
        self.remaining -= len(data)
        if self.remaining < 0:
            raise ValueError("wire limit")
        return data

    def readline(self, size=-1):
        return self.consume(self.stream.readline, size)

    def read(self, size=-1):
        return self.consume(self.stream.read, size)

    def flush(self):
        self.stream.flush()

    def close(self):
        self.stream.close()


class BoundedResponse(HTTPResponse):
    def __init__(self, transport):
        super().__init__(transport)
        self.fp = WireLimit(self.fp)


class Passage(HTMLParser):
    hidden_tags = frozenset({"script", "style", "navigation", "nav", "noscript", "template", "svg", "iframe"})

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = []
        self.in_head = False
        self.in_title = False
        self.title = []
        self.result = []
        self.published = None

    def handle_starttag(self, tag, attrs):
        if tag in self.hidden_tags:
            self.hidden.append(tag)
        elif self.hidden:
            return
        elif tag == "head":
            self.in_head = True
        elif tag == "title":
            self.in_title = True
        elif tag == "meta" and self.in_head:
            fields = dict(attrs)
            if fields.get("property") == "article:published_time":
                self.published = parse_date(fields.get("content"))

    def handle_endtag(self, tag):
        if self.hidden:
            if self.hidden[-1] == tag:
                self.hidden.pop()
        elif tag == "head":
            self.in_head = False
        elif tag == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.hidden:
            return
        if self.in_title:
            self.title.append(data)
        elif not self.in_head:
            self.result.append(data)


def parse_date(value):
    if not value or len(value) > 32:
        return None
    try:
        if len(value) == 10:
            return date.fromisoformat(value).isoformat()
        timestamp = datetime.fromisoformat(value)
        return timestamp.astimezone(timezone.utc).isoformat() if timestamp.tzinfo else None
    except (OverflowError, ValueError):
        return None


def limited(value, size):
    cleaned = "".join(" " if unicodedata.category(c).startswith("C") else c for c in value)
    return " ".join(cleaned.split()).encode()[:size].decode(errors="ignore")


def extract(text, content_type):
    if content_type == "text/plain":
        return "", limited(text, 2048), None
    passage = Passage()
    passage.feed(text)
    passage.close()
    return limited(" ".join(passage.title), 256), limited(" ".join(passage.result), 2048), passage.published


def retrieve(uri, robots):
    host, path, _ = public_target(uri)
    if robots and path != "/robots.txt":
        raise ValueError("incorrect robots path")
    # Bind the validated address to the actual socket. Never resolve again during connect.
    addresses = socket.getaddrinfo(host + ".", 443, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    if not addresses or any(not public_peer(address[4][0]) for address in addresses):
        raise ValueError("nonpublic resolution")
    family, kind, protocol, _, peer = addresses[0]
    with socket.socket(family, kind, protocol) as raw:
        raw.settimeout(5)
        raw.connect(peer)
        if raw.getpeername()[0] != peer[0]:
            raise ValueError("peer changed")
        with ssl.create_default_context().wrap_socket(raw, server_hostname=host) as transport:
            request = (f"GET {path} HTTP/1.1\r\nHost: {host}\r\nUser-Agent: {AGENT}/1.0\r\n"
                       "Accept: text/plain, text/html\r\nAccept-Encoding: identity\r\nConnection: close\r\n\r\n")
            transport.sendall(request.encode("ascii"))
            with BoundedResponse(transport) as response:
                response.begin()
                if robots and response.status in {404, 410}:
                    return {"rules": None}
                content_type = response.headers.get_content_type()
                if (response.status != 200 or len(response.headers.get_all("Content-Type", [])) != 1
                        or (robots and content_type != "text/plain")
                        or content_type not in {"text/plain", "text/html"}
                        or response.headers.get_all("Content-Encoding", ["identity"]) != ["identity"]):
                    raise ValueError("unsupported response")
                response.fp.remaining = MAX_BODY
                body = response.read(MAX_BODY + 1)
    if len(body) > MAX_BODY:
        raise ValueError("body limit")
    text = body.decode("utf-8-sig", errors="strict")
    if robots:
        return {"rules": text}
    title, excerpt, published = extract(text, content_type)
    if not excerpt:
        raise ValueError("empty page")
    return {"title": title or host, "excerpt": excerpt, "published": published,
            "retrieved": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def physical_request(pipe, uri, robots):
    with pipe:
        try:
            pipe.send(retrieve(uri, robots))
        except (OSError, ValueError, HTTPException, RecursionError):
            pipe.send(None)


class Control(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(1)

    def log_message(self, *_args):
        # Requests can contain private source selections and replay credentials.
        pass

    def reply(self, status, value):
        body = json.dumps(value, ensure_ascii=False).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass

    def do_GET(self):
        self.reply(200 if self.path == "/healthz" else 404, {})

    def do_POST(self):
        headers = self.headers.get_all("Authorization", [])
        if self.path != "/read" or len(headers) != 1 or not hmac.compare_digest(
                headers[0].encode(), self.server.token):
            self.reply(403, {})
            return
        try:
            length, = self.headers.get_all("Content-Length", [])
            if ("Transfer-Encoding" in self.headers or self.headers.get_all("Content-Type") != ["application/json"]
                    or not length.isascii() or not length.isdecimal() or not 0 < int(length) <= 4096):
                raise ValueError()
            raw = self.rfile.read(int(length))
            args = json.loads(raw)
            if (not isinstance(args, dict)
                    or args.keys() != {"uri", "robots", "permit", "revision", "issued", "expires"}
                    or type(args["robots"]) is not bool or type(args["expires"]) is not int
                    or type(args["issued"]) is not int
                    or any(not isinstance(args[name], str) or not DIGEST.fullmatch(args[name])
                           for name in ("permit", "revision"))):
                raise ValueError()
            public_target(args["uri"])
            now = int(time.time() * 1000)
            seconds = (args["expires"] - now) / 1000
            if (not 0 < seconds <= 10 or not self.server.born_at < args["issued"] <= now
                    or not 0 < args["expires"] - args["issued"] <= 10000):
                raise ValueError()
        except (OSError, TypeError, ValueError, RecursionError):
            self.reply(400, {})
            return

        expired = [permit for permit, expiry in self.server.used.items() if now >= expiry]
        for permit in expired:
            del self.server.used[permit]
        if args["permit"] in self.server.used or len(self.server.used) >= 64:
            self.reply(409, {})
            return
        # Consume before starting a worker. A lost response never grants a resend.
        # The controller persists the debit across reader process restarts.
        self.server.used[args["permit"]] = args["expires"]
        context = multiprocessing.get_context("fork")
        parent, child = context.Pipe(duplex=False)
        process = context.Process(target=physical_request, args=(child, args["uri"], args["robots"]))
        result = None
        with parent, child:
            if wait([self.connection], timeout=0):
                return
            process.start()
            child.close()
            try:
                # Bound resolver time too, and kill the physical request on local disconnect.
                ready = wait([self.connection, parent], timeout=seconds)
                if self.connection not in ready and parent in ready:
                    result = parent.recv()
            except (OSError, EOFError):
                pass
            finally:
                if process.is_alive():
                    process.kill()
                process.join()
                process.close()
        self.reply(200 if result is not None else 503, result or {})


if __name__ == "__main__":
    with open("/run/fios/research.key", "rb") as stream:
        key = stream.read(33)
    if len(key) != 32:
        raise SystemExit("Invalid reader key")
    with HTTPServer(("", 8751), Control) as server:
        server.token = b"Bearer " + key.hex().encode("ascii")
        server.used = {}
        server.born_at = int(time.time() * 1000)
        server.serve_forever()
