"""Run the research browser contract through the Mini HTTP bridge and WebKit."""

import argparse
from contextlib import ExitStack
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import secrets
import socket
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import time
from urllib.request import urlopen

from backend.chat_bridge import ChatBridge
from backend.core import create_server


CONVERSATION = "a" * 32
JOB = "b" * 32
INCARNATION = "c" * 32
INITIAL_REVISION = "d" * 64
UPDATED_REVISION = "e" * 64
PROGRESS = [
    dict(id="S1", title="Primary fixture", state="evaluating"),
    dict(id="S2", title="Source 2", state="discarded"),
    dict(id="S3", title="Supporting fixture", state="selected"),
]


class ResearchFixture:
    """Provide only approved view data and record Start envelope use."""

    def __init__(self):
        self.runs = {}
        self.starts = []
        self.revision = INITIAL_REVISION
        self.refusals = []
        self.stops = []
        self.lost_ack = 0

    def call(self, action, data):
        if action == "catalog":
            return {"incarnation": INCARNATION,
                    "aliases": {"general-chat": {"available": True, "search": True}},
                    "research": {"available": True, "revision": self.revision,
                                 "thinking": ["low", "medium", "high", "extra-high"], "default_thinking": "high",
                                 "provider": "Fixture provider",
                                 "upstream": ("Fixture upstream" if self.revision == INITIAL_REVISION
                                              else "Updated fixture upstream"),
                                 "reader_rules": "Includes same-site access-policy requests.",
                                 "limits": {"searches": 3, "reads": 6, "seconds": 600,
                                            "bytes": 262144, "tokens": 96000}}}
        if action == "history":
            return {"conversations": [{"id": CONVERSATION, "title": "Research fixture"}], "next": None}
        if action == "create":
            return {"id": CONVERSATION}
        if action == "conversation":
            turns = []
            if any(run["state"] == "published" for run in self.runs.values()):
                turns.append({"job": JOB, "state": "completed", "prompt": "Summarize public fixture evidence",
                              "answer": "The fixture supports the conclusion [S1].",
                              "sources": [{"id": "S1", "kind": "page", "title": "Primary fixture",
                                           "url": "https://example.org/result",
                                           "excerpt": "Literal <img> text.",
                                           "retrieved": "2026-11-28", "published": "2026-11-01"}]})
            return {"title": "Research fixture", "turns": turns}
        if data["id"] != CONVERSATION:
            raise ValueError("Incorrect fixture conversation")
        if action == "research-start":
            if data["incarnation"] != INCARNATION or data["parent"] is not None:
                raise ValueError("The Start envelope does not match the displayed scope")
            expected = "extra-high" if data["prompt"] == "Compare public fixture sources" else "high"
            if data.get("thinking") != expected:
                raise ValueError("Research start lost its displayed effort")
            if data["prompt"] == "Check private example@fixture.invalid":
                self.refusals.append("research_edit_topic")
                raise FixtureProblem(422, "research_edit_topic")
            if self.revision == INITIAL_REVISION:
                self.revision = UPDATED_REVISION
            if data["revision"] != self.revision:
                self.refusals.append("research_scope_changed")
                raise FixtureProblem(409, "research_scope_changed")
            self.starts.append(data)
            state = {"Compare public fixture sources": "evaluating",
                     "Plan public fixture search": "planning",
                     "Read public fixture sources": "retrieving",
                     "Write public fixture report": "synthesizing",
                     "Summarize public fixture evidence": "published"}[data["prompt"]]
            run = self.runs.setdefault(data["key"], dict(
                key=data["key"], state=state, sources=PROGRESS if state == "evaluating" else [],
                remaining={"searches": 1, "reads": 5, "seconds": 550}))
            if state == "planning" and not self.lost_ack:
                self.lost_ack += 1
                raise FixtureProblem(503, "controller_timeout")
            return run
        if action in ("research-status", "research-stop"):
            if data["key"] is None:
                return next(run for run in self.runs.values() if run["state"] == "evaluating")
            run = self.runs[data["key"]]
            if action == "research-stop":
                self.stops.append(run["state"])
                run["state"] = "cancelled"
            return run
        raise ValueError("Unexpected fixture action")


class FixtureProblem(Exception):
    def __init__(self, status, reason):
        super().__init__(reason)
        self.status = status


class FixtureHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        try:
            if self.path != "/v1/chat" or not compare_digest(
                    self.headers.get("Authorization", ""), "Bearer " + self.server.key.hex()):
                self.send_error(403)
                return
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            reply = self.server.fixture.call(request["action"], request["data"])
        except (KeyError, StopIteration):
            status, reply = 404, {"reason": "not_found"}
        except FixtureProblem as error:
            status, reply = error.status, {"reason": str(error)}
        except ValueError:
            status, reply = 400, {"reason": "invalid"}
        else:
            status = 200
        body = json.dumps(reply).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def background(resources, server):
    worker = Thread(target=server.serve_forever)
    worker.start()
    resources.callback(worker.join, 5)
    resources.callback(server.shutdown)


def container(resources, key_file, native_port):
    """Start a named temporary frontend using the repository image contract."""
    docker = ["docker", "--context", "orbstack"]
    name = "fios-research-browser-" + secrets.token_hex(6)
    image = name + ":test"
    key_file.chmod(0o444)
    with socket.socket() as candidate:
        candidate.bind(("127.0.0.1", 0))
        port = candidate.getsockname()[1]
    resources.callback(subprocess.run, [*docker, "image", "rm", image],
                       capture_output=True, timeout=15)
    subprocess.run([*docker, "build", "--tag", image, "."], check=True, timeout=180)
    resources.callback(subprocess.run, [*docker, "rm", "-f", name],
                       capture_output=True, timeout=15)
    subprocess.run([*docker, "run", "-d", "--name", name, "--network=host",
                    "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                    "--memory", "128m", "--pids-limit", "32",
                    "--mount", f"type=bind,src={key_file},dst=/chat-key,readonly", image,
                    "python", "-B", "-m", "backend.core", "--port", str(port),
                    "--chat-port", str(native_port), "--chat-key", "/chat-key"],
                   check=True, capture_output=True, timeout=20)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        try:
            with urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1) as response:
                if response.status == 200:
                    return port
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("Disposable research frontend failed to start")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--orbstack", action="store_true", help="Run the frontend in a disposable OrbStack container.")
    args = parser.parse_args()
    with ExitStack() as resources:
        directory = Path(resources.enter_context(TemporaryDirectory(prefix="fios-research-browser-")))
        key_file = directory / "fixture.key"
        key_file.touch(mode=0o600)
        key = secrets.token_bytes(32)
        key_file.write_bytes(key)
        native = resources.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler))
        native.key, native.fixture = key, ResearchFixture()
        background(resources, native)

        if args.orbstack:
            port = container(resources, key_file, native.server_port)
        else:
            web = resources.enter_context(create_server(
                directory, 0, chat=ChatBridge(native.server_port, key_file)))
            background(resources, web)
            port = web.server_port
        binary = directory / "check-research"
        subprocess.run(["swiftc", "tests/macos/check_research_webkit.swift", "-module-cache-path",
                        str(directory / "modules"), "-o", binary], check=True, timeout=60)
        subprocess.run([binary, f"http://127.0.0.1:{port}/chat"], check=True, timeout=35)
        subprocess.run([binary, f"http://127.0.0.1:{port}/chat#{CONVERSATION}", "--published"],
                       check=True, timeout=35)
        calls = native.fixture.starts
        if [call["prompt"] for call in calls] != [
            "Compare public fixture sources", "Plan public fixture search", "Read public fixture sources",
            "Write public fixture report", "Summarize public fixture evidence",
        ]:
            raise RuntimeError("The browser repeated a Start or skipped a phase")
        if native.fixture.stops != ["evaluating", "planning", "retrieving", "synthesizing"]:
            raise RuntimeError("The browser did not confirm Stop in every active phase")
        if native.fixture.lost_ack != 1:
            raise RuntimeError("The browser did not recover a committed Start with a lost acknowledgment")
        if native.fixture.refusals != ["research_edit_topic", "research_scope_changed"]:
            raise RuntimeError("The browser did not exercise private and stale refusals")


if __name__ == "__main__":
    main()
