"""Authenticated controller adapter for one permitted reader handoff."""

from contextlib import closing, nullcontext
from http.client import HTTPConnection, HTTPException
import json
import re
import threading
import time
from urllib.parse import urlsplit

from .enrollment import Rejected
from .web_search import SearxProvider, source_date, source_url

DIGEST = re.compile(r"[0-9a-f]{64}")
MAX_ROBOTS = 256 * 1024
MAX_REPLY = MAX_ROBOTS * 6 + 4096
PATH = re.compile(r"/[A-Za-z0-9._~!$&'()*+,;=:@/-]*")
UNRESERVED = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"


def page_url(uri):
    """Check canonical public result syntax before the controller allocates a debit."""
    if source_url(uri) is None or "?" in uri or "#" in uri:
        raise Rejected("reader_denied", 422)
    url = urlsplit(uri)
    path = url.path or "/"
    if (url.netloc not in (url.hostname, url.hostname + ":443")
            or url.hostname.rsplit(".", 1)[-1] in {"home", "lan"}
            or not PATH.fullmatch(path) or "//" in path or set(path.split("/")) & {".", ".."}):
        raise Rejected("reader_denied", 422)
    return "https://" + url.hostname + path


def robots_url(uri):
    """Use the result's own HTTPS origin for an independently authorized lookup."""
    return "https://" + urlsplit(page_url(uri)).hostname + "/robots.txt"


def robots_allows(rules, uri):
    """Check exact agent groups and most-specific matching rules.

    Unsupported or ambiguous policy denies the read. Missing policy is reported
    as None only for an upstream 404 or 410.
    """
    if rules is None:
        return True
    if not isinstance(rules, str) or len(rules.encode()) > MAX_ROBOTS:
        return False
    target = urlsplit(uri).path or "/"
    groups = []
    agents = []
    patterns = []
    has_rule = False
    for raw in rules.splitlines():
        line = raw.partition("#")[0].strip()
        if not line:
            continue
        field, sep, value = line.partition(":")
        field, value = field.strip().lower(), value.strip()
        if not sep or not field or len(value) > 2048:
            return False
        if field == "user-agent":
            if not re.fullmatch(r"[A-Za-z_-]+|\*", value):
                return False
            if has_rule:
                groups.append((agents, patterns))
                agents, patterns, has_rule = [], [], False
            agents.append(value.lower())
        elif field in {"allow", "disallow"}:
            if not agents:
                return False
            has_rule = True
            if not value:
                continue
            if not value.startswith("/") or value.count("*") > 1 or "$" in value[:-1]:
                return False
            if not re.fullmatch(r"[!-~]+", value) or re.search(r"%(?![0-9a-fA-F]{2})", value):
                return False
            # Percent-encoded unreserved ASCII is equivalent to literal text.
            value = re.sub(r"%([0-9a-fA-F]{2})", lambda m: (
                chr(int(m[1], 16)) if chr(int(m[1], 16)) in UNRESERVED else m[0].upper()), value)
            patterns.append((value, field == "allow"))
    if agents:
        groups.append((agents, patterns))
    agent = "fiosresearch" if any("fiosresearch" in names for names, _ in groups) else "*"
    best = (0, True)
    for names, patterns in groups:
        if agent not in names:
            continue
        for rule, allowed in patterns:
            pattern = re.escape(rule.removesuffix("$")).replace(r"\*", ".*")
            if rule.endswith("$"):
                pattern += r"\Z"
            if re.match(pattern, target):
                best = max(best, (len(rule), allowed))
    return best[1]


class PageReader:
    """Use a fixed local reader endpoint with one timed POST per durable permit."""

    def __init__(self, port, secret):
        if (type(port) is not int or not 1 <= port <= 65535
                or not isinstance(secret, str) or not DIGEST.fullmatch(secret)):
            raise ValueError("Invalid reader configuration")
        self.port = port
        self.secret = secret
        self.lock = threading.Lock()
        self.transports = {}

    def cancel(self, event):
        """Signal cancellation and interrupt any controller connection for this run."""
        with self.lock:
            event.set()
            if event in self.transports:
                SearxProvider.interrupt(self.transports[event])

    def request(self, uri, *, robots, permit, revision, before_send=nullcontext, cancelled=None, timeout=10):
        """Hand off one exact request while the caller's admission guard is held.

        Callers must persist the permit and invoke their guard independently for
        each physical request. The reader closes outbound work on disconnect.
        """
        uri = page_url(uri)
        if (isinstance(timeout, bool) or not 0 < timeout <= 10
                or not isinstance(permit, str) or not DIGEST.fullmatch(permit)
                or not isinstance(revision, str) or not DIGEST.fullmatch(revision)
                or type(robots) is not bool or (robots and uri != robots_url(uri))):
            raise Rejected("reader_denied", 422)
        event = cancelled if cancelled is not None else threading.Event()
        try:
            with closing(HTTPConnection("127.0.0.1", self.port, timeout=timeout)) as connection:
                connection.connect()
                with closing(connection.sock) as transport:
                    watchdog = threading.Timer(timeout, SearxProvider.interrupt, (transport,))
                    watchdog.daemon = True
                    watchdog.start()
                    try:
                        with self.lock:
                            if event.is_set() or event in self.transports:
                                raise Rejected("reader_unavailable", 503)
                            self.transports[event] = transport
                        with before_send():
                            transport.settimeout(min(timeout, 0.25))
                            issued = int(time.time() * 1000)
                            body = json.dumps({"uri": uri, "robots": robots, "permit": permit,
                                               "revision": revision, "issued": issued,
                                               "expires": issued + int(timeout * 1000)})
                            connection.request("POST", "/read", body,
                                               {"Authorization": "Bearer " + self.secret,
                                                "Content-Type": "application/json", "Connection": "close"})
                            transport.settimeout(timeout)
                        with connection.getresponse() as response:
                            if response.status in {400, 403, 409}:
                                raise Rejected("reader_denied", 422)
                            if (response.status != 200
                                    or response.headers.get_content_type() != "application/json"
                                    or response.getheader("Content-Encoding", "identity") != "identity"):
                                raise Rejected("reader_unavailable", 503)
                            data = response.read(MAX_REPLY + 1)
                    finally:
                        with self.lock:
                            if self.transports.get(event) is transport:
                                self.transports.pop(event)
                        watchdog.cancel()
            if event.is_set() or len(data) > MAX_REPLY:
                raise Rejected("reader_unavailable", 503)
            return _response(json.loads(data), robots)
        except Rejected:
            raise
        except (OSError, HTTPException, ValueError, RecursionError):
            raise Rejected("reader_unavailable", 503) from None


def _response(result, robots):
    if not isinstance(result, dict):
        raise Rejected("reader_unavailable", 503)
    if robots:
        if result.keys() == {"rules"} and (result["rules"] is None or (
                isinstance(result["rules"], str) and len(result["rules"].encode()) <= MAX_ROBOTS)):
            return result
    elif (result.keys() == {"title", "excerpt", "published", "retrieved"}
          and isinstance(result["title"], str) and 0 < len(result["title"].encode()) <= 256
          and isinstance(result["excerpt"], str) and 0 < len(result["excerpt"].encode()) <= 2048
          and (result["published"] is None or source_date(result["published"]) is not None)
          and source_date(result["retrieved"]) is not None):
        return result
    raise Rejected("reader_unavailable", 503)
