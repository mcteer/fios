"""Keep the pinned search engine on an internal network and relay one query."""

from http.client import HTTPConnection, HTTPSConnection, HTTPException
from http.server import BaseHTTPRequestHandler, HTTPServer
import hmac
import ipaddress
import socket
from select import select
import ssl
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit

UPSTREAM = "api.mwmbl.org"
MAX_RESPONSE = 65536


def connected(client):
    # The Mini uses a one-request socket. Readability here means EOF or
    # unexpected input. Neither can authorize a pending upstream handoff.
    try:
        return client is not None and not select([client], [], [], 0)[0]
    except (OSError, ValueError):
        return False


class PublicConnection(HTTPSConnection):
    def __init__(self, host, *, timeout, client):
        super().__init__(host, timeout=timeout)
        self.client = client

    def send(self, data):
        if self.sock is None:
            self.connect()
        if not connected(self.client):
            raise OSError("Search controller disconnected before upstream handoff")
        super().send(data)

    def connect(self):
        if not connected(self.client):
            raise OSError("Search controller disconnected before upstream connect")
        addresses = socket.getaddrinfo(UPSTREAM, 443, type=socket.SOCK_STREAM)
        for family, kind, protocol, _, address in addresses:
            ip = ipaddress.ip_address(address[0])
            if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback:
                raise OSError("Upstream address denied")
        family, kind, protocol, _, address = addresses[0]
        raw = socket.socket(family, kind, protocol)
        try:
            raw.settimeout(self.timeout)
            raw.connect(address)
            self.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=UPSTREAM)
        except BaseException:
            raw.close()
            raise


def relay(connection, method, path, body=None, headers=None):
    try:
        connection.request(method, path, body=body, headers=headers or {})
        with connection.getresponse() as response:
            if (response.status != 200 or response.getheader("Content-Encoding", "identity") != "identity"
                    or response.headers.get_content_type() != "application/json"):
                return None
            body = response.read(MAX_RESPONSE + 1)
            return body if len(body) <= MAX_RESPONSE else None
    except (HTTPException, OSError, ValueError):
        return None
    finally:
        connection.close()


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(2)

    def log_message(self, *_args):
        pass

    def reply(self, status, body=b""):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass


class Control(Handler):
    """Only the Mini may begin a search. Bind the engine callback to that query."""

    def do_GET(self):
        if self.path != "/healthz":
            self.reply(404)
            return
        conn = HTTPConnection("search", 8080, timeout=1)
        try:
            conn.request("GET", "/healthz")
            with conn.getresponse() as response:
                response.read(64)
                self.reply(200 if response.status == 200 else 503)
        except (HTTPException, OSError):
            self.reply(503)
        finally:
            conn.close()

    def do_POST(self):
        if self.path != "/search" or not hmac.compare_digest(
                self.headers.get("Authorization", "").encode(), self.server.token):
            self.reply(403)
            return
        try:
            count = int(self.headers.get("Content-Length", "0"))
            if not 0 < count <= 2048:
                raise ValueError()
            data = parse_qs(self.rfile.read(count).decode("ascii"), strict_parsing=True,
                            max_num_fields=5)
            query, = data["q"]
            if not 0 < len(query.encode()) <= 512 or not query.strip():
                raise ValueError()
        except (KeyError, ValueError, OSError):
            self.reply(400)
            return
        with STATE_LOCK:
            STATE["query"] = query
            STATE["client"] = self.connection
            STATE["expires"] = time.monotonic() + 7
        try:
            form = urlencode(dict(q=query, engines="mwmbl", format="json", categories="general"))
            body = relay(HTTPConnection("search", 8080, timeout=7), "POST", "/search", form,
                         {"Content-Type": "application/x-www-form-urlencoded"})
        finally:
            with STATE_LOCK:
                STATE.update(query=None, client=None)
        self.reply(200, body) if body is not None else self.reply(503)


class Upstream(Handler):
    def do_GET(self):
        try:
            url = urlsplit(self.path)
            if url.path != "/api/v1/search/" or url.scheme or url.netloc:
                raise ValueError()
            query, = parse_qs(url.query, strict_parsing=True, max_num_fields=1)["s"]
        except (KeyError, ValueError):
            self.reply(400)
            return
        with STATE_LOCK:
            now = time.monotonic()
            client = STATE["client"]
            allowed = (STATE["query"] == query and now < STATE["expires"] and now - STATE["last"] >= 1
                       and connected(client))
            if allowed:
                STATE.update(query=None, last=now)
        if not allowed:
            self.reply(403)
            return
        body = relay(PublicConnection(UPSTREAM, timeout=4, client=client), "GET",
                     "/api/v1/search/?" + urlencode({"s": query}),
                     headers={"Accept-Encoding": "identity"})
        self.reply(200, body) if body is not None else self.reply(503)


STATE_LOCK = threading.Lock()
STATE = {"query": None, "client": None, "expires": 0, "last": float("-inf")}


if __name__ == "__main__":
    with open("/run/fios/search.key", "rb") as stream:
        credential = stream.read(33)
    if len(credential) != 32:
        raise SystemExit("Invalid search gateway key")
    with HTTPServer(("", 8749), Upstream) as upstream, HTTPServer(("", 8748), Control) as control:
        control.token = b"Bearer " + credential.hex().encode("ascii")
        threading.Thread(target=upstream.serve_forever, daemon=True).start()
        control.serve_forever()
