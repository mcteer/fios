"""Verify a previously armed public canary through an isolated Mini web UI."""

import argparse
from http.client import HTTPConnection
import json
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import time
from urllib.parse import urlsplit
from uuid import uuid4

from backend.research_qualification import scope_digest


def verify(port, scope, *, webkit=False):
    url = f"http://127.0.0.1:{port}"

    def request(method, path, data=None, headers=None):
        connection = HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            connection.request(method, path, json.dumps(data) if data is not None else None, headers or {})
            with connection.getresponse() as response:
                raw = response.read(2 * 1024 * 1024)
                if response.status != 200:
                    raise RuntimeError(f"Canary browser request failed with status {response.status}")
                return raw, response.getheader("Set-Cookie")
        finally:
            connection.close()

    page, session = request("GET", "/chat")
    token = re.search(rb'name="chat-csrf" content="([a-f0-9]+)"', page)[1].decode()
    headers = {"Origin": url, "Cookie": session.split(";")[0], "Content-Type": "application/json",
               "X-Chat-CSRF": token}

    def post(action, **data):
        return json.loads(request("POST", "/api/v1/chat/" + action, data, headers)[0])

    catalog = json.loads(request("GET", "/api/v1/chat/catalog")[0])
    research = catalog.get("research") or {}
    if not research.get("available") or research.get("reason") != "ready":
        raise RuntimeError("The isolated research canary needs an active operator grant and Studio capacity")
    if research.get("armed_scope") != scope_digest(scope):
        raise RuntimeError("The browser is missing the matching one-run operator grant")
    conversation = post("create", key=uuid4().hex)["id"]
    key = uuid4().hex
    intent = dict(id=conversation, key=key, parent=None, prompt=scope["question"],
                  revision=research["revision"], incarnation=catalog["incarnation"])
    started = time.monotonic()
    result = post("research-start", **intent)
    if post("research-start", **intent)["id"] != result["id"]:
        raise RuntimeError("The Start replay did not return the original receipt")
    while time.monotonic() - started < research["limits"]["seconds"] + 5:
        status = post("research-status", id=conversation, key=key)
        if status["state"] == "published":
            break
        if status["state"] not in {"planning", "retrieving", "evaluating", "synthesizing"}:
            raise RuntimeError(f"Canary settled {status['state']} ({status.get('reason')})")
        time.sleep(0.5)
    else:
        raise RuntimeError("Canary exhausted its deadline")
    history = json.loads(request("GET", "/api/v1/chat/conversation/" + conversation)[0])
    turn, = history["turns"]
    pages = [source for source in turn.get("sources", []) if source.get("kind") == "page"]
    if not pages or not turn["answer"] or any(
            f"{parts.scheme}://{parts.netloc}" not in scope["origins"]
            for parts in (urlsplit(source["url"]) for source in pages)):
        raise RuntimeError("Canary did not publish checked page evidence within the allowed scope")
    evidence = dict(elapsed_seconds=round(time.monotonic() - started, 3),
                    page_citations=len(pages), total_citations=len(turn["sources"]))
    if webkit:
        with TemporaryDirectory(prefix="fios-live-webkit-") as directory:
            binary = Path(directory) / "check-research"
            subprocess.run(["swiftc", "tests/macos/check_research_webkit.swift", "-module-cache-path",
                            str(Path(directory) / "modules"), "-o", binary], check=True, timeout=60)
            subprocess.run([binary, f"{url}/chat#{conversation}", "--published"], check=True, timeout=35)
        evidence["webkit"] = True
    return evidence


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--isolated-browser-port", type=int, required=True)
    parser.add_argument("--scope", type=Path, required=True)
    arguments = parser.parse_args()
    if not 1 <= arguments.isolated_browser_port <= 65535 or arguments.isolated_browser_port == 8741:
        parser.error("Use a dedicated trial browser port")
    print(json.dumps(verify(arguments.isolated_browser_port, json.loads(arguments.scope.read_text()))))
