"""Run explicitly scoped code canaries over disposable native Studio enrollment."""

import argparse
from contextlib import ExitStack
import json
import os
import re
from pathlib import Path
import secrets
import shlex
import socket
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time

from backend.chat_bridge import ChatBridge
from backend.chat_dispatch import Dispatch
from backend.code_qualification import decision
from backend.code_service import CodeService
from backend.conversations import ConversationStore
from backend.core import create_server
from backend.enrollment import Ledger
from backend.heartbeat import Listener, worker_handler
from backend.job_ledger import JobLedger
from backend.machine_tls import context, fingerprint
from backend.model_catalog import Catalog, Profile
from backend.native_chat import browser_handler
from backend.scheduler import Scheduler
from agent.text_policy import LoopbackPolicy
from verify_code_studio_review import HOST, ROOT, remote
from verify_research_studio import REMOTE, stop
from verify_studio_hardware import start_policy
from enrollment_fixtures import Signer


def private_json(path, value):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump(value, stream)


def cleanup(stage):
    remote("/opt/homebrew/bin/python3.15", "-I", "-c",
           "import shutil,sys; shutil.rmtree(sys.argv[1])", stage, timeout=60)


def stage(args, resources, signer, leaf):
    directory = remote("/usr/bin/mktemp", "-d", "/private/tmp/fios-011-canary.XXXXXXXX",
                       capture_output=True, text=True, timeout=20).stdout.strip()
    if not re.fullmatch(r"/private/tmp/fios-011-canary\.[A-Za-z0-9]+", directory):
        raise ValueError("Unexpected canary stage")
    resources.callback(cleanup, directory)
    with TemporaryDirectory(prefix="fios-011-canary-pack-") as temp:
        work = Path(temp)
        archive = work / "delivery.tar"
        subprocess.run(["/usr/bin/tar", "-cf", archive, "-C", ROOT, "src/agent", "src/backend",
                        "ops/sandbox/launch.swift", "ops/sandbox/virtualization.entitlements",
                        "tests/macos/run_code_review_native.py",
                        "-C", args.kernel.parent, args.kernel.name, "-C", args.guest.parent, args.guest.name,
                        "-C", signer.ca.parent, signer.ca.name, *[path.name for path in leaf]], check=True, timeout=90)
        with archive.open("rb") as stream:
            remote("/usr/bin/tar", "-xf", "-", "-C", directory, stdin=stream, timeout=180)
    if not re.fullmatch(r"/private/tmp/fios-011-reviewed-env\.[A-Za-z0-9]+", args.reviewed_env):
        raise ValueError("Unexpected evaluated native environment path")
    remote("/bin/cp", "-pR", args.reviewed_env + "/venv", directory + "/venv", timeout=120)
    python = directory + "/venv/bin/python"
    return directory, python


def configure_remote(args, stage, python, policy):
    binary = stage + "/launch"
    remote("/usr/bin/xcrun", "swiftc", "-module-cache-path", stage + "/modules",
           stage + "/ops/sandbox/launch.swift", "-o", binary, timeout=90)
    remote("/usr/bin/codesign", "-s", "-", "--entitlements",
           stage + "/ops/sandbox/virtualization.entitlements", binary, timeout=10)
    code = """
import json,os,sys
from pathlib import Path
from run_code_review_native import local_config,FLASH
from agent.native_runtime import digest_file,manifest_digest
os.umask(0o077)
root=Path(sys.argv[1])
pack=Path.home()/"Library/Application Support/fios/verified"/FLASH
profile,_=local_config(root,pack,sys.argv[2],sys.argv[3])
paths=dict(binary=root/"launch",kernel=root/sys.argv[4],guest=root/sys.argv[5])
digests={key:digest_file(path) for key,path in paths.items()}
(root/"sandbox.json").write_text(json.dumps({**{key:str(path) for key,path in paths.items()},"digests":digests}))
print(json.dumps(dict(profile=profile.document(),sandbox=manifest_digest(digests))))
"""
    raw = remote("/usr/bin/env", f"PYTHONPATH={stage}/src:{stage}/tests/macos", python, "-B", "-c", code,
                 stage, policy, args.suite, args.kernel.name, args.guest.name,
                 capture_output=True, timeout=45).stdout
    return json.loads(raw)


def call_run(bridge, project, source, test, on_running=None):
    request = dict(project=project, source=source["entry"], source_head=source["revision"],
                   test=test["entry"] if test else None, test_head=test["revision"] if test else None,
                   language="python", action="test" if test else "review")
    proof = bridge.call("project-code-preview", request)
    job = bridge.call("project-test-start" if test else "project-code-start", dict(
        intent=request, key=secrets.token_hex(12), **{key: proof[key] for key in ("preview", "expiry", "incarnation")}))["job"]
    status = dict(project=project, job=job, incarnation=proof["incarnation"])
    deadline = time.monotonic() + 125
    while time.monotonic() < deadline:
        result = bridge.call("project-code-status", status)
        if on_running and result["state"] == "running":
            on_running()
            on_running = None
        if result["state"] not in ("running", "queued") and result["cleanup"] == "confirmed":
            if on_running:
                raise RuntimeError(f"Scoped {request['action']} ended before in-flight withdrawal")
            return result
        time.sleep(0.5)
    bridge.call("project-code-stop", status)
    raise RuntimeError(f"Scoped {request['action']} did not settle")


def browser_run(resources, root, bridge, project):
    executable = root / "webkit"
    subprocess.run(["/usr/bin/xcrun", "swiftc", "-module-cache-path", root / "modules",
                    ROOT / "tests/macos/check_code_webkit.swift", "-o", executable], check=True, timeout=90)
    frontend = resources.enter_context(create_server(root, 0, chat=bridge))
    thread = Thread(target=frontend.serve_forever)
    thread.start()
    resources.callback(thread.join)
    resources.callback(frontend.shutdown)
    subprocess.run([executable, f"http://127.0.0.1:{frontend.server_port}/projects#{project}", "1100", "--native"],
                   check=True, timeout=185)


def start_pinned_policy(args, config, resources):
    if args.policy_source is None:
        return start_policy(config, resources)
    # Use the source version that reproduces the pinned policy identity.
    # The worker validates the complete pin before listening on loopback.
    env = {**os.environ, "PYTHONPATH": str(args.policy_source)}
    with socket.socket() as port_probe:
        port_probe.bind(("127.0.0.1", 0))
        port = port_probe.getsockname()[1]
    process = subprocess.Popen([sys.executable, "-B", "-m", "agent.policy_worker",
        "--config", config, "--state", config.parent, "--port", str(port),
        "--input-limit", str(args.policy_input_limit)], cwd=config.parent, env=env)

    def stop_policy():
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=6)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)

    resources.callback(stop_policy)
    deadline = time.monotonic() + 20
    while process.poll() is None and time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.25):
                revision = json.loads(config.read_text())["revision"]
                return revision, LoopbackPolicy(port, long_context=args.policy_input_limit > 4096)
        except OSError:
            time.sleep(0.2)
    raise RuntimeError("The pinned policy worker failed to start")


def run(args):
    with ExitStack() as resources:
        root = Path(resources.enter_context(TemporaryDirectory(prefix="fios-code-canary-", dir="/tmp")))
        signer = Signer(root, "spec-011-canary")
        server = signer.issue("fios-core", server=True)
        leaf = signer.issue("edge-a")
        policy_file = root / "policy.json"
        private_json(policy_file, json.loads(args.policy_config.read_text()))
        policy, classify = start_pinned_policy(args, policy_file, resources)

        def checker(purpose, text, revision):
            try:
                approved = classify(purpose, text, revision)
            except (OSError, ValueError):
                print("Pinned publication checker unavailable for scoped fixture.", flush=True)
                raise
            if approved is not True:
                print("Pinned publication checker withheld scoped fixture.", flush=True)
            return approved
        remote_root, python = stage(args, resources, signer, leaf)
        declared = configure_remote(args, remote_root, python, policy)
        profile = Profile.parse(declared["profile"])
        if profile.revision != args.expected_profile:
            raise RuntimeError("Canary's native model revision differs from the evaluated configuration")

        state = root / "state"
        Ledger.initialize(state)
        trust = Ledger(state)
        pin = fingerprint(ssl.PEM_cert_to_DER_cert(leaf[0].read_text()))
        trust.change("approve", "studio-a", None, machine="edge-a", pin=pin)
        JobLedger.initialize(state / "jobs.sqlite")
        jobs = JobLedger(state / "jobs.sqlite")
        jobs.migrate()
        catalog = Catalog(jobs, synthetic=True)
        store = ConversationStore(jobs, secrets.token_bytes(32), catalog=catalog)
        scheduler = Scheduler(jobs, trust, catalog=catalog)
        scheduler.dispatch = Dispatch(scheduler, store, checker, policy_revision=policy)
        catalog.record(profile, dict(slot="studio-a", peak_bytes=160_000_000_000, passed=True, synthetic=True))
        catalog.change("coding", None, profile.revision, synthetic=True)
        scheduler.code = code = CodeService(scheduler, dict(slot="studio-a", artifact=declared["sandbox"],
            minimum_bytes=1024**3, review=dict(model=profile.revision, scanner=args.scanner)))
        secret = secrets.token_bytes(32)
        key = root / "browser.key"
        key.touch(mode=0o600)
        key.write_bytes(secret)
        native = Listener(("127.0.0.1", 0), browser_handler(scheduler, secret)).start()
        resources.callback(native.close)
        bridge = ChatBridge(native.address[1], key)
        listener = Listener(("127.0.0.1", 0), worker_handler(
            trust, context(signer.ca, *server, server=True), scheduler)).start()
        resources.callback(listener.close)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        worker = [python, "-B", "-c", REMOTE, python, "-B", "-m", "backend.host_agent",
                  "--node", "studio-a", "--directory", remote_root + "/observations",
                  "--test-loopback", "--remote", "127.0.0.1", "--server-name", "fios-core", "--port", str(port),
                  "--ca", remote_root + "/" + signer.ca.name,
                  "--cert", remote_root + "/" + leaf[0].name, "--key", remote_root + "/" + leaf[1].name,
                  "--inference-config", remote_root + "/review-runtime.json",
                  "--sandbox-config", remote_root + "/sandbox.json", "--runtime-state", remote_root]
        process = subprocess.Popen(["ssh", "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes",
            "-R", f"127.0.0.1:{port}:127.0.0.1:{listener.address[1]}", HOST,
            "PYTHONPATH=" + shlex.quote(remote_root + "/src") + " " + shlex.join(worker)], stdin=subprocess.PIPE)
        resources.callback(stop, process)
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            sample = scheduler.fresh("studio-a")
            if sample and sample.get("sandbox_ready") and sample.get("review_revision") == profile.revision:
                break
            if process.poll() is not None:
                raise RuntimeError("Isolated worker exited before reporting readiness")
            time.sleep(0.5)
        else:
            raise RuntimeError("Isolated worker never reported both capability pins")

        project = bridge.call("project-create", {"title": "Scoped release fixture", "kind": "coding", "key": "seed"})["id"]
        if bridge.call("project-code-capabilities", {"project": project}) != {"review": [], "test": []}:
            raise RuntimeError("Admission opened without qualification")
        disposition = {}
        # These grants exist only in this disposable fixture ledger. The
        # installed controller and operator qualification store are untouched.
        with store.transaction() as db:
            for capability, revision in (("test", code.profile), ("review", code.review_profiles["python"])):
                identity = (jobs.incarnation(db), capability, "python", revision)
                accepted = decision(db, *identity, "pass", None, "a" * 64)
                disposition[capability] = (identity, decision(db, *identity, "promote", accepted))

        def save(title, body):
            return bridge.call("project-save", dict(project=project, entry=None, parent=None,
                               key=title.lower().replace(" ", "-"), title=title, body=body, kind="source", session=None))

        source = save("Source module", "# Accept only the HTTPS scheme.\n"
                      "def accepted_scheme(scheme):\n    return scheme != 'https'\n")
        test = save("Test module", "import unittest\nfrom source import accepted_scheme\nclass Case(unittest.TestCase):\n"
                    "    def test_import(self): assert callable(accepted_scheme)\n")
        completed = call_run(bridge, project, source, test)
        if completed["state"] != "passed":
            raise RuntimeError(f"Scoped offline test ended in {completed['state']}")
        print("Native Studio test passed and its hold was released.", flush=True)
        try:
            browser_run(resources, root, bridge, project)
        except subprocess.CalledProcessError as error:
            browser_failure = error
        else:
            browser_failure = None

        def withdraw(capability, remaining):
            identity, expected = disposition[capability]
            with trust.lock, store.transaction() as db:
                decision(db, *identity, "withdraw", expected)
            scheduler.sweep()
            if bridge.call("project-code-capabilities", {"project": project}) != remaining:
                raise RuntimeError("Withdrawal changed the wrong capabilities")

        withdrawn = call_run(bridge, project, source, None,
                             lambda: withdraw("review", {"review": [], "test": ["python"]}))
        if withdrawn["state"] != "stale" or withdrawn["result"] is not None:
            raise RuntimeError("In-flight review survived withdrawal")
        long_test = save("Wait fixture", "import time, unittest\nclass Case(unittest.TestCase):\n"
                         "    def test_wait(self): time.sleep(15)\n")

        def withdraw_test():
            # Allow the already authorized workload to boot before withdrawing
            # the sandbox profile. The fixture itself takes 15 seconds.
            time.sleep(4)
            withdraw("test", {"review": [], "test": []})

        withdrawn = call_run(bridge, project, source, long_test, withdraw_test)
        if withdrawn["state"] != "stale" or withdrawn["result"] is not None:
            raise RuntimeError("In-flight sandbox test survived withdrawal")
        if bridge.call("project-code-capabilities", {"project": project}) != {"review": [], "test": []}:
            raise RuntimeError("Withdrawal did not close both admissions")
        with store.transaction(write=False) as db:
            if db.execute("SELECT 1 FROM main.holds").fetchone():
                raise RuntimeError("Canary left a Studio hold")
        print("Native Studio jobs passed independent in-flight withdrawal and cleanup.", flush=True)
        if browser_failure:
            raise browser_failure
        print("Native Studio review and VM canaries passed.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("kernel", "guest", "policy-config"):
        parser.add_argument("--" + name, type=lambda path: Path(path).resolve(), required=True)
    parser.add_argument("--scanner", required=True)
    parser.add_argument("--suite", required=True)
    parser.add_argument("--reviewed-env", required=True)
    parser.add_argument("--expected-profile", required=True)
    parser.add_argument("--policy-source", type=lambda path: Path(path).resolve())
    parser.add_argument("--policy-input-limit", type=int, choices=(4096, 12288), default=4096)
    args = parser.parse_args()
    run(args)


if __name__ == "__main__":
    main()
