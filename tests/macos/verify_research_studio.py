"""Join an isolated Mini to a native Studio for a recorded run or an explicitly armed canary."""

import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import socket
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from uuid import uuid4

from enrollment_fixtures import Signer

from agent import research
from agent.text_policy import LoopbackPolicy
from backend.chat_bridge import ChatBridge
from backend.chat_dispatch import Dispatch
from backend.conversations import ConversationStore
from backend.enroll import admin_handler, command as operator_command
from backend.enrollment import Ledger, Rejected, private_path
from backend.heartbeat import Listener, worker_handler
from backend.job_ledger import JobLedger
from backend.machine_tls import context, fingerprint
from backend.model_catalog import Catalog, Profile
from backend.native_chat import browser_handler
from backend.research_service import ResearchService
from backend.scheduler import Scheduler

from threading import Thread, RLock
from types import SimpleNamespace
from unittest.mock import patch


def fixture_search(_query, *, before_send, cancelled):
    with before_send():
        return [dict(title="Alderwick Observatory public report", url="https://fios-fixture.org/alderwick",
                     excerpt="The report gives the Alderwick Observatory opening year.", published=None,
                     retrieved="2026-11-28")]


def fixture_read(_url, *, robots, before_send, **_options):
    with before_send():
        if robots:
            return {"rules": None}
        return dict(title="Alderwick Observatory public report", excerpt="The observatory opened in 1974.",
                    published="2025-06-30", retrieved="2026-11-28")


REMOTE = """
import os, subprocess, sys, threading
child = subprocess.Popen(sys.argv[1:])
def listen():
    sys.stdin.buffer.read()
    if child.poll() is None:
        child.terminate()
threading.Thread(target=listen, daemon=True).start()
try:
    sys.exit(child.wait(timeout=650))
finally:
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=8)
        except subprocess.TimeoutExpired:
            child.kill()
"""


def stop(process):
    process.stdin.close()
    try:
        process.wait(timeout=15)
    except subprocess.TimeoutExpired:
        process.terminate()
        process.wait(timeout=10)



def public_services(args, chats):
    from backend.research_qualification import ResearchQualification, configuration_digest
    from backend.research_reader import PageReader
    from backend.search_qualification import deployment_digest
    from backend.search_service import PUBLIC_FIXTURE
    from backend.web_search import SearxProvider

    scope = json.loads(args.live_scope.read_text())
    report = json.loads(args.live_report.read_text())
    destinations = {"https://mwmbl.org", "https://www.mwmbl.org", "https://developer.mwmbl.org"}
    if scope.get("queries") != [PUBLIC_FIXTURE] or not scope.get("origins") or not set(scope["origins"]) <= destinations:
        raise ValueError("The research canary only accepts the fixed public query and named source origins")

    def credential(path):
        private_path(path)
        with path.open("rb") as stream:
            key = stream.read(33)
        if len(key) != 32:
            raise ValueError("Each disposable gateway requires its own 32-byte key")
        return key.hex()

    destination = deployment_digest(args.search_input_policy_revision, args.search_fitted_policy_revision)
    ordinary = json.loads(args.ordinary_canary_evidence.read_text())
    if (ordinary.get("configuration") != destination or ordinary.get("searches") != 1
            or ordinary.get("state") != "published" or not ordinary.get("citations")
            or ordinary.get("promotion") is not True or ordinary.get("withdrawal") is not True):
        raise ValueError("The separate ordinary search rehearsal must pass for the same deployment")
    provider_key, reader_key = credential(args.search_key), credential(args.reader_key)
    if provider_key == reader_key:
        raise ValueError("Use independent keys for the test gateways")
    search = SimpleNamespace(gate=RLock(), destination=destination,
                             recipients=("SearXNG on fios-core", "api.mwmbl.org"),
                             provider=SearxProvider(args.search_port, "mwmbl", secret=provider_key),
                             available=lambda *_: False)
    reader = PageReader(args.reader_port, reader_key)
    approval = ResearchQualification(chats, configuration_digest(destination, args.reader_port))
    return search, reader, approval, scope, report

def qualify(args):
    if not re.fullmatch(r"/private/tmp/fios-010-(?:native|canary)\.[a-zA-Z0-9]+", args.trial_directory):
        raise ValueError("Use a disposable Studio research runtime directory")
    ssh = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", args.host]
    raw = subprocess.check_output([*ssh, shlex.join(["cat", args.config])], timeout=10)
    profile = Profile.parse(json.loads(raw)["profile"])
    with ExitStack() as stack:
        root = Path(stack.enter_context(TemporaryDirectory(prefix="fios-010-studio-", dir="/tmp")))
        signer = Signer(root, "research")
        server = signer.issue("fios-core", server=True)
        client = signer.issue("edge-b")
        directory = root / "state"
        Ledger.initialize(directory)
        ledger = Ledger(directory)
        pin = fingerprint(ssl.PEM_cert_to_DER_cert(client[0].read_text()))
        ledger.change("approve", "studio-b", None, machine="edge-b", pin=pin)
        JobLedger.initialize(directory / "jobs.sqlite")
        jobs = JobLedger(directory / "jobs.sqlite")
        jobs.migrate()
        catalog = Catalog(jobs, synthetic=True)
        chats = ConversationStore(jobs, b"s" * 32, catalog=catalog)
        scheduler = Scheduler(jobs, ledger, catalog=catalog)
        policy = profile.document()["policy"]
        checker = LoopbackPolicy(args.checker_port) if args.checker_port else (lambda *_: True)
        scheduler.dispatch = Dispatch(scheduler, chats, checker, policy_revision=policy)
        catalog.record(profile, dict(slot="studio-b", peak_bytes=args.peak, passed=True, synthetic=True))
        catalog.change("deep-research", None, profile.revision, synthetic=True)
        if args.live_scope:
            search, reader, approval, scope, report = public_services(args, chats)
            approval.validate(profile.document() | {"revision": profile.revision}, report)
        else:
            search = SimpleNamespace(gate=RLock(), destination="recorded", recipients=("Recorded fixture",),
                                     provider=SimpleNamespace(search=fixture_search), available=lambda *_: True)
            reader = SimpleNamespace(request=fixture_read)
            approval = lambda *_: "isolated fixture"
        if args.fixture_diagnostics:
            original_report = research.report
            original_proposal = research.proposal

            def capture(operation):
                def examine(raw, *parameters):
                    try:
                        return operation(raw, *parameters)
                    except Rejected:
                        # This harness only receives the authored sample above.
                        print(json.dumps({"fixture_stage": operation.__name__, "raw": raw[:4096]}), flush=True)
                        raise
                return examine

            stack.enter_context(patch.object(research, "report", capture(original_report)))
            stack.enter_context(patch.object(research, "proposal", capture(original_proposal)))
        scheduler.research = ResearchService(scheduler, search, reader, approval)
        stack.callback(scheduler.research.close)
        if args.live_scope:
            socket_path = root / "research-admin.sock"
            operator = Listener(str(socket_path), admin_handler(ledger, None, None, os.geteuid(), scheduler),
                                capacity=1, family=socket.AF_UNIX).start()
            stack.callback(operator.close)

            def operate(action, **payload):
                if operator_command(socket_path, {"action": action, **payload}).get("ok") is not True:
                    raise RuntimeError(f"{action} did not pass on the isolated admin socket")

            operate("research-operator-arm", report=report, scope=scope)
        tls = context(signer.ca, *server, server=True)
        listener = Listener(("127.0.0.1", 0), worker_handler(ledger, tls, scheduler)).start()
        stack.callback(listener.close)
        secret_file = root / "browser.key"
        key = secrets.token_bytes(32)
        secret_file.touch(mode=0o600)
        secret_file.write_bytes(key)
        native = Listener(("127.0.0.1", 0), browser_handler(
            scheduler, key, research_trial=bool(args.live_scope))).start()
        stack.callback(native.close)
        bridge = ChatBridge(native.address[1], secret_file)

        basename = "grant-" + uuid4().hex
        remote = args.trial_directory + "/" + basename
        subprocess.run([*ssh, shlex.join(["mkdir", "-m", "700", remote])], check=True, timeout=10)
        remote_files = [remote + "/" + path.name for path in (signer.ca, *client)]
        # The disposable trial's parent owns the copied certificate and key.
        stack.callback(subprocess.run, [*ssh, shlex.join(["/usr/bin/python3", "-c",
            "import shutil,sys; shutil.rmtree(sys.argv[1])", remote])], check=True, timeout=10)
        subprocess.run(["scp", "-q", "-o", "BatchMode=yes", signer.ca, *client, f"{args.host}:{remote}/"],
                       check=True, timeout=12)

        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        command = [args.python, "-B", "-c", REMOTE, args.python, "-B", "-m", "backend.host_agent",
                   "--node", "studio-b", "--test-loopback", "--remote", "127.0.0.1", "--server-name", "fios-core",
                   "--port", str(port), "--ca", remote_files[0], "--cert", remote_files[1], "--key",
                   remote_files[2], "--research-config", args.config, "--runtime-state", remote]
        process = subprocess.Popen(["ssh", "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes",
            "-R", f"127.0.0.1:{port}:127.0.0.1:{listener.address[1]}", args.host,
            "PYTHONPATH=" + shlex.quote(args.code) + " " + shlex.join(command)], stdin=subprocess.PIPE)
        stack.callback(stop, process)
        deadline = time.monotonic() + 35
        while time.monotonic() < deadline:
            listing = bridge.call("catalog", {})
            if listing["research"]["reason"] == "ready":
                break
            if process.poll() is not None:
                raise RuntimeError("Isolated Studio worker exited")
            time.sleep(0.5)
        else:
            raise RuntimeError("Studio did not report fresh admission capacity")

        if args.live_scope:
            from verify_research_browser import container
            from verify_research_live import verify

            port = container(stack, secret_file, native.address[1])
            try:
                evidence = verify(port, scope, webkit=True)
            finally:
                with jobs.transaction(write=False) as db:
                    searches = db.execute("SELECT count(*) FROM search_debits").fetchone()[0]
                    reads = db.execute("SELECT count(*) FROM research_debits").fetchone()[0]
                print(f"Research canary charged {searches} searches and {reads} reader requests.",
                      file=sys.stderr, flush=True)
            if searches != 1 or not 1 <= reads <= 12:
                raise RuntimeError("Canary did not use exactly the authorized search and scoped page reads")
            evidence.update(searches=searches, reader_requests=reads)
            normal = Listener(("127.0.0.1", 0), browser_handler(scheduler, key)).start()
            stack.callback(normal.close)
            normal_bridge = ChatBridge(normal.address[1], secret_file)
            if normal_bridge.call("catalog", {})["research"]["available"]:
                raise RuntimeError("The trial granted ordinary research admission")
            with jobs.transaction(write=False) as db:
                if db.execute("SELECT state FROM research_trial").fetchone()[0] != "passed":
                    raise RuntimeError("Research trial did not record a passing receipt")
            operate("research-operator-enable", report=report)
            if normal_bridge.call("catalog", {})["research"]["available"]:
                raise RuntimeError("Research admission ignored the ordinary search dependency")
            # The ordinary provider passed in a separate disposable ledger.
            # Replay only its admission signal to exercise this owner's gate.
            with patch.object(search, "available", lambda _db, alias: alias == "general-chat"):
                if not normal_bridge.call("catalog", {})["research"]["available"]:
                    raise RuntimeError("Exact research admission was not enabled")
                operate("research-operator-disable")
                if normal_bridge.call("catalog", {})["research"]["available"]:
                    raise RuntimeError("Research admission was not withdrawn")
            with jobs.transaction(write=False) as db:
                if approval(db, {"revision": profile.revision}) or db.execute(
                        "SELECT count(*) FROM search_debits").fetchone()[0] != 1:
                    raise RuntimeError("Withdrawal or one-query accounting failed")
            evidence.update(promotion=True, withdrawal=True)
        else:
            conversation = bridge.call("create", {"key": "research-native-fixture"})["id"]
            request = dict(id=conversation, key="native-research", parent=None,
                           prompt="What year did Alderwick Observatory open according to the public report?",
                           incarnation=listing["incarnation"], revision=listing["research"]["revision"])
            start = time.monotonic()
            bridge.call("research-start", request)
            status_request = {"id": conversation, "key": request["key"]}
            while time.monotonic() - start < 605:
                status = bridge.call("research-status", status_request)
                if status["state"] not in {"planning", "retrieving", "evaluating", "synthesizing"}:
                    break
                time.sleep(0.5)
            if status["state"] != "published":
                raise RuntimeError("Native recorded run settled " + str(status["state"]) + "/" + str(status["reason"]))
            history = bridge.call("conversation", {"id": conversation})
            turn, = history["turns"]
            if "1974" not in turn["answer"] or not any(source["kind"] == "page" for source in turn["sources"]):
                raise RuntimeError("Report lacks the recorded page fact and citation")
            evidence = dict(elapsed_seconds=round(time.monotonic() - start, 3), page_citation=True)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            with jobs.transaction(write=False) as db:
                holds = db.execute("SELECT count(*) FROM holds").fetchone()[0]
            if not holds:
                break
            time.sleep(0.25)
        if holds:
            raise RuntimeError("Studio did not release its holds")
        print(json.dumps(dict(profile=profile.revision, holds=holds,
                              checker=policy if args.checker_port else "fixture", **evidence)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="mcteer@fios-edge-b.local")
    for option in ("trial-directory", "config", "code", "python"):
        parser.add_argument("--" + option, required=True)
    parser.add_argument("--peak", type=int, required=True)
    parser.add_argument("--checker-port", type=int)
    parser.add_argument("--fixture-diagnostics", action="store_true")
    parser.add_argument("--live-scope", type=Path)
    parser.add_argument("--live-report", type=Path)
    parser.add_argument("--search-port", type=int)
    parser.add_argument("--search-key", type=Path)
    parser.add_argument("--search-input-policy-revision")
    parser.add_argument("--search-fitted-policy-revision")
    parser.add_argument("--ordinary-canary-evidence", type=Path)
    parser.add_argument("--reader-port", type=int)
    parser.add_argument("--reader-key", type=Path)
    args = parser.parse_args()
    live_fields = (args.live_report, args.search_port, args.search_key, args.reader_port, args.reader_key,
                   args.search_input_policy_revision, args.search_fitted_policy_revision,
                   args.ordinary_canary_evidence)
    if args.live_scope:
        if not all(live_fields) or not args.checker_port or args.fixture_diagnostics:
            parser.error("An armed live trial requires offline evidence, a real checker and both disposable gateways")
    elif any(live_fields):
        parser.error("Pass the exact approved public scope to enable the live trial path")
    qualify(args)
