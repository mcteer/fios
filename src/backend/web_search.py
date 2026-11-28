"""Validation at the boundary between private chat and search."""

from contextlib import closing, nullcontext
from datetime import date, datetime, timezone
from http.client import HTTPConnection, HTTPException
import ipaddress
import json
import re
import socket
import threading
import unicodedata
from urllib.parse import urlencode, urlsplit

from .enrollment import Rejected


def validate_query(query):
    if not isinstance(query, str) or not query.strip():
        raise Rejected("invalid_query")
    try:
        size = len(query.encode())
    except UnicodeError:
        raise Rejected("invalid_query") from None
    if size > 512:
        raise Rejected("too_large", 413)
    # SearXNG treats leading routing tokens as commands. Reject before showing consent.
    normalized = unicodedata.normalize("NFKC", query)
    if any(unicodedata.category(char).startswith("C") for char in query):
        raise Rejected("invalid_query")
    if any(word.startswith(("!", ":", "?")) for word in normalized.split()):
        raise Rejected("invalid_query")
    return query


DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", re.ASCII)
MAX_BODY = 65536


def source_url(value):
    """Allow conventional HTTPS navigation and reject ambiguous browser URL forms."""
    if (not isinstance(value, str) or not value.isascii() or len(value) > 2048
            or any(ord(char) <= 32 or ord(char) == 127 for char in value)
            or "\\" in value or not value.startswith("https://")):
        return None
    try:
        url = urlsplit(value)
        host = url.hostname
        if not host or url.netloc.lower() not in (host, f"{host}:443"):
            return None
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            return None
        labels = host.split(".")
        if (len(labels) < 2 or not all(DNS_LABEL.fullmatch(label) for label in labels)
                or not labels[-1][0].isalpha()
                or labels[-1] in {"localhost", "local", "internal", "test", "invalid", "example", "onion"}):
            return None
        return value
    except ValueError:
        return None


def bounded_text(value, limit):
    if not isinstance(value, str):
        return ""
    cleaned = " ".join("".join(char if not unicodedata.category(char).startswith("C") else " "
                              for char in value).split())
    return cleaned.encode()[:limit].decode(errors="ignore")


def source_date(value):
    if not isinstance(value, str) or len(value) > 32:
        return None
    try:
        if len(value) == 10:
            return date.fromisoformat(value).isoformat()
        instant = datetime.fromisoformat(value)
        return instant.astimezone(timezone.utc).isoformat() if instant.tzinfo else None
    except (ValueError, OverflowError):
        return None


class SearxProvider:
    """Only dial the fixed local gateway, with a single bounded form POST."""

    def __init__(self, port, engine, *, timeout=10, secret=None):
        if not 1 <= port <= 65535 or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", engine):
            raise ValueError("Invalid search provider configuration")
        if secret is not None and not re.fullmatch(r"[0-9a-f]{64}", secret):
            raise ValueError("Invalid search gateway credential")
        self.port, self.engine, self.timeout, self.secret = port, engine, timeout, secret
        self.transport_lock = threading.Lock()
        self.transports = {}

    def search(self, query, *, before_send=nullcontext, cancelled=None):
        form = urlencode(dict(q=validate_query(query), format="json", engines=self.engine,
                              categories="general", safesearch="2"))
        token = {"Authorization": f"Bearer {self.secret}"} if self.secret else {}
        headers = {"Content-Type": "application/x-www-form-urlencoded",
                   "Accept-Encoding": "identity", "Connection": "close", **token}
        with closing(HTTPConnection("127.0.0.1", self.port, timeout=self.timeout)) as connection:
            try:
                # The gateway address is numeric, so there is no resolver wait.
                connection.connect()
                with closing(connection.sock) as transport:
                    if cancelled is None:
                        cancelled = threading.Event()
                    watchdog = threading.Timer(self.timeout, self.interrupt, (transport,))
                    watchdog.daemon = True
                    watchdog.start()
                    # Cancellation can also close the captured socket while the
                    # HTTP reader owns it. Never wait for the upstream body.
                    self.register_transport(cancelled, transport)
                    try:
                        with before_send():
                            transport.settimeout(min(self.timeout, 0.25))
                            connection.request("POST", "/search", form, headers)
                            transport.settimeout(self.timeout)
                        with connection.getresponse() as response:
                            if (response.status != 200
                                    or response.getheader("Content-Encoding", "identity") != "identity"
                                    or response.headers.get_content_type() != "application/json"):
                                raise Rejected("search_unavailable", 503)
                            body = response.read(MAX_BODY + 1)
                    finally:
                        self.unregister_transport(cancelled)
                        watchdog.cancel()
                if len(body) > MAX_BODY:
                    raise Rejected("search_unavailable", 503)
                payload = json.loads(body)
                return self.sources(payload, self.engine)
            except (OSError, HTTPException, ValueError, RecursionError):
                raise Rejected("search_unavailable", 503) from None

    def register_transport(self, cancelled, transport):
        with self.transport_lock:
            self.transports[cancelled] = transport
            if cancelled.is_set():
                self.interrupt(transport)

    def unregister_transport(self, cancelled):
        with self.transport_lock:
            self.transports.pop(cancelled, None)

    def cancel(self, cancelled):
        with self.transport_lock:
            cancelled.set()
            transport = self.transports.get(cancelled)
            if transport is not None:
                self.interrupt(transport)

    @staticmethod
    def interrupt(transport):
        try:
            transport.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    @staticmethod
    def sources(payload, engine):
        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            raise Rejected("search_unavailable", 503)
        if payload.get("unresponsive_engines") and not payload["results"]:
            raise Rejected("search_unavailable", 503)
        findings = []
        seen = set()
        retrieved = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for raw in payload["results"]:
            if not isinstance(raw, dict):
                continue
            url = source_url(raw.get("url"))
            title = bounded_text(raw.get("title"), 256)
            excerpt = bounded_text(raw.get("content"), 1024)
            if url is None or url in seen or not title or not excerpt:
                continue
            seen.add(url)
            findings.append({"id": f"S{len(findings) + 1}", "url": url, "title": title,
                             "excerpt": excerpt, "retrieved": retrieved,
                             "published": source_date(raw.get("publishedDate"))})
            if engine == "mwmbl":
                findings[-1]["provider"] = "Mwmbl"
                findings[-1]["license"] = "CC BY-NC-SA 4.0"
            if len(findings) == 5:
                break
        return findings
