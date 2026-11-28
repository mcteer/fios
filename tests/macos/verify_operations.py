"""Exercise the disposable native operations bridge and browser on fios-core."""

import argparse
from contextlib import ExitStack, closing, contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import secrets
import socket
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time
from urllib.request import urlopen

from backend.chat_bridge import ChatBridge
from backend.core import create_server
from backend.enrollment import Ledger, STUDIOS
from backend.heartbeat import Listener
from backend.job_ledger import JobLedger
from backend.job_protocol import worker
from backend.native_chat import operations_handler
from backend.native_release import LaunchdAdapter
from backend.release_activator import (
    Activator, LocalReleases, ManagementImageAdapter, Release, ReleaseCatalog,
    WATCHDOG_LOCK, digest_tree,
)
from backend.scheduler import MIB, Scheduler
from verify_enrollment import run, wait_for
from verify_scheduling import ROOT, preview
from verify_supervision import Jobs


def paired_usage_fixture(scheduler):
    enrollment = scheduler.enrollment
    identities = {}

    def report(slot, action, **fields):
        pin, session = identities[slot]
        return worker(scheduler, f"/v1/jobs/{action}", slot, pin,
                      dict(version=1, node=slot, session=session, **fields))

    def observe(slot, sequence):
        pin, session = identities[slot]
        sampled = int(enrollment.wall())
        enrollment.accept(slot, pin, dict(version=1, node=slot, session=session, sequence=sequence,
                                          sampled_at=sampled, memory_bytes=2048 * MIB,
                                          logical_cpus=2, load_1m=0))
        report(slot, "capacity", sequence=sequence, sampled_at=sampled, available_bytes=1024 * MIB,
               resident_revision=None)

    for slot, pin in zip(STUDIOS, ("a" * 64, "b" * 64)):
        enrollment.change("approve", slot, None, machine=slot, pin=pin)
        identities[slot] = pin, enrollment.open_session(slot, pin)
        observe(slot, 1)

    scheduler.jobs.submit("local-operator", dict(incarnation=scheduler.jobs.context(), key="paired-demo",
                                                profile="fake-pair-v1", tokens=20, deadline=60))
    grants = {}
    for slot in STUDIOS:
        offer = report(slot, "poll")
        grants[slot] = {name: offer[name] for name in ("epoch", "job", "generation", "grant")}
        report(slot, "ready", **grants[slot])
    left, right = STUDIOS
    usage = dict(input=dict(kind="measured", value=10), output=dict(kind="estimated", value=4))
    for _ in range(2):
        report(left, "finish", **grants[left], result="ok", usage=usage)
        report(right, "finish", **grants[right], result="ok")
    for slot in STUDIOS:
        challenge = report(slot, "poll")["challenge"]
        observe(slot, 2)
        report(slot, "cleaned", challenge=challenge, sequence=2, disposition="quiescent")


@contextmanager
def operations_browser(root, *, releases=None, observations=None, usage_fixture=False):
    root.mkdir(mode=0o700)
    state = root / "enrollment"
    Ledger.initialize(state)
    path = root / "jobs.sqlite"
    JobLedger.initialize(path)
    jobs = JobLedger(path)
    jobs.migrate()
    elapsed_offset = [0]
    enrollment = Ledger(state, clock=lambda: time.monotonic() + elapsed_offset[0])
    scheduler = Scheduler(jobs, enrollment)
    if usage_fixture:
        paired_usage_fixture(scheduler)
        observations = root
        elapsed_offset[0] = 11
    scheduler.operations_directory = observations
    scheduler.releases = releases
    secret = secrets.token_bytes(32)
    key = root / "operations.key"
    key.touch(mode=0o600)
    key.write_bytes(secret)
    with ExitStack() as resources:
        native = Listener(("127.0.0.1", 0), operations_handler(scheduler, secret)).start()
        resources.callback(native.close)
        bridge = ChatBridge(native.address[1], key, route="/v1/operations")
        show = resources.enter_context(create_server(root, 0, operations=bridge))
        server = Thread(target=show.serve_forever)
        server.start()
        resources.callback(server.join, 3)
        resources.callback(show.shutdown)
        if releases:
            stopping = Event()

            def dispatch():
                while not stopping.wait(0.25):
                    scheduler.reconcile_operations()

            processing = Thread(target=dispatch)
            processing.start()
            resources.callback(processing.join, 20)
            resources.callback(stopping.set)
        yield bridge, f"http://127.0.0.1:{show.server_port}/"


def browser(root):
    executable = root / "operations-webkit"
    subprocess.run(["/usr/bin/xcrun", "swiftc", ROOT / "tests/macos/check_operations_webkit.swift",
                    "-module-cache-path", root / "swift-cache", "-o", executable], check=True, timeout=90)
    with operations_browser(root / "browser", usage_fixture=True) as (bridge, url):
        subprocess.run([executable, url], check=True, timeout=25)
        state = bridge.call("status", {})["hosts"]["studio-a"]
        if not state["draining"] or state["generation"] != 1:
            raise ValueError("The browser did not create exactly one durable drain")


def signed_update(root, labels, docker, name, managed, observations, port):
    release_directory = root / "release"
    for directory in ("catalog", "artifacts"):
        (release_directory / directory).mkdir(mode=0o700)
    signing, public = root / "signing.pem", root / "public.pem"
    run("/usr/bin/openssl", "ecparam", "-genkey", "-name", "prime256v1", "-out", signing)
    run("/usr/bin/openssl", "pkey", "-in", signing, "-pubout", "-out", public)
    key_digest = sha256(public.read_bytes()).hexdigest()
    bad_tag = name + "-unhealthy"
    good_tag = name + "-next"

    def image_id(tag):
        return run(*docker, "image", "inspect", "--format", "{{.Id}}", tag).stdout.removeprefix("sha256:").strip()

    def manifest(artifact, predecessor, seconds):
        body = json.dumps(dict(version=1, component="management-agent", host="fios-core",
                               architecture=platform.machine(), state_schema=2, artifact=artifact,
                               predecessor=predecessor, health_seconds=seconds)).encode("ascii")
        revision = sha256(body).hexdigest()
        data = release_directory / "catalog" / (revision + ".json")
        signature = data.with_suffix(".sig")
        data.write_bytes(body)
        run("/usr/bin/openssl", "dgst", "-sha256", "-sign", signing, "-out", signature, data)
        for path in (data, signature):
            path.chmod(0o600)
        return revision

    def active_image():
        container = run(*docker, "compose", "-f", managed, "ps", "--quiet", "agent").stdout.strip()
        return image_id_from_container(container) if container else None

    def image_id_from_container(container):
        return run(*docker, "inspect", "--format", "{{.Image}}", container).stdout.removeprefix("sha256:").strip()

    def record(operation):
        with closing(sqlite3.connect(release_directory / "activation.sqlite")) as db:
            db.row_factory = sqlite3.Row
            row = db.execute("SELECT * FROM activation WHERE operation=?", (operation,)).fetchone()
            return dict(row) if row else None

    cli = [sys.executable, "-B", "-m", "backend.release_activator", "--directory", release_directory,
           "--public-key", public, "--key-digest", key_digest, "--host", "fios-core",
           "--management-compose", managed, "--management-port", str(port)]
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    build = root / "release-build"
    build.mkdir()
    recipe = build / "Dockerfile"
    recipe.write_text(f"FROM {name}:latest\nLABEL fios.acceptance=next\n")
    run(*docker, "build", "--tag", good_tag, build, limit=90)
    recipe.write_text(f"FROM {name}:latest\nENTRYPOINT [\"python\", \"-c\", \"import time; time.sleep(120)\"]\n")
    run(*docker, "build", "--tag", bad_tag, build, limit=90)
    original, good, bad = map(image_id, (name, good_tag, bad_tag))
    baseline = manifest(original, "0" * 64, 30)
    candidate = manifest(good, original, 30)
    bad_candidate = manifest(bad, good, 10)
    oversized = manifest(bad, good, 181)
    second = secrets.token_hex(16)
    if run(*cli, "verify", oversized, env=env, check=False).returncode == 0:
        raise ValueError("The local activator accepted an oversized signed deadline")
    with labels.job("activator", [*cli, "watch"]):
        wait_for(lambda: (release_directory / WATCHDOG_LOCK).is_file(), "local activation watchdog")
        run(*cli, "stage", candidate, baseline, env=env)
        boot = run("/usr/sbin/sysctl", "-n", "kern.bootsessionuuid").stdout.strip()
        catalog = ReleaseCatalog(release_directory, public, key_digest, "fios-core", platform.machine(), 2)
        activator = Activator(release_directory, boot, {"management-agent": ManagementImageAdapter(
            release_directory, managed, port=port)})
        with operations_browser(root / "release-browser", releases=LocalReleases(catalog, activator),
                                observations=observations) as (bridge, url):
            result = subprocess.run([root / "operations-webkit", url, good[:12]], timeout=55)
            if result.returncode:
                path = root / "release-browser" / "jobs.sqlite"
                with closing(sqlite3.connect(path)) as db:
                    outcomes = db.execute("SELECT state,reason FROM operations ORDER BY rowid").fetchall()
                raise ValueError(f"Browser release rehearsal ended with {outcomes}")
            core = bridge.call("status", {})["hosts"]["fios-core"]
            if not core["draining"] or core["reservation"]:
                raise ValueError("A verified release must leave the host drained and clear its activation hold")
        if active_image() != good:
            raise ValueError("The confirmed management image was not running")
        run(*cli, "apply", second, bad_candidate, candidate, env=env)
        original_deadline = record(second)["deadline"]
        if active_image() != bad:
            raise ValueError("The deliberately unhealthy fixture did not actually switch")
    with labels.job("activator-restarted", [*cli, "watch"]):
        wait_for(lambda: record(second)["phase"] == "reverted", "rollback without controller", seconds=24)
        restored = record(second)
        delay = restored["fallback_deadline"] - 60 - original_deadline
        if active_image() != good or restored["deadline"] != original_deadline or not 0 <= delay <= 2:
            raise ValueError("Rollback changed the signed deadline or failed to restore the exact image")
    print(f"Signed management update restored the exact image. Rollback began {delay:.3f}s after expiry.")


def native_restart(root):
    """Verify a native launchd service really executes the selected tree."""
    release_directory = root / "native-release"
    release_directory.mkdir(mode=0o700)
    for name in ("active", "catalog", "artifacts", "readiness"):
        (release_directory / name).mkdir(mode=0o700)
    (release_directory / "readiness" / "native-controller").mkdir(mode=0o700)
    labels = Jobs(root, "local.fios-operations-native-" + secrets.token_hex(6), ROOT / "src")

    def artifact(name, ready):
        staging = release_directory / "staging"
        staging.mkdir(mode=0o700)
        source = staging / "src" / "backend" / "enroll.py"
        source.parent.mkdir(parents=True)
        # The managed process lives in its selected tree. The watchdog and
        # launcher remain outside that tree.
        code = [f"# {name}", "import json, os, pathlib, time"]
        if ready:
            code += ["run = pathlib.Path(os.environ['FIOS_NATIVE_READY'])",
                     "run.write_text(json.dumps(dict(artifact=os.environ['FIOS_ACTIVE_ARTIFACT'],"
                     "pid=os.getpid(), sampled_at=int(time.time()))))"]
        code += ["time.sleep(120)"]
        source.write_text("\n".join(code) + "\n")
        digest = digest_tree(staging)
        staging.rename(release_directory / "artifacts" / digest)
        return digest

    previous = artifact("baseline", True)
    healthy = artifact("healthy candidate", True)
    candidate = artifact("unhealthy candidate", False)
    active_directory = release_directory / "active" / "native-controller"
    active_directory.symlink_to(f"../artifacts/{previous}", target_is_directory=True)

    catalog = ReleaseCatalog(release_directory, root / "unused.pem", "", "fios-core", platform.machine(), 2)
    adapter = LaunchdAdapter(catalog, "native-controller", labels.domain)
    adapter.service = labels.target("controller")
    boot = run("/usr/sbin/sysctl", "-n", "kern.bootsessionuuid").stdout.strip()
    service = [sys.executable, "-B", "-m", "backend.native_release", "--root", release_directory,
               "--host", "fios-core", "--component", "native-controller"]
    old = Release("a" * 64, "native-controller", "fios-core", previous, "0" * 64, 6)
    new = Release("b" * 64, "native-controller", "fios-core", candidate, previous, 6)
    forward = Release("c" * 64, "native-controller", "fios-core", healthy, previous, 20)
    reverse = Release("d" * 64, "native-controller", "fios-core", previous, healthy, 20)
    with labels.job("controller", service):
        if not adapter.ready(previous, 4):
            raise ValueError("The disposable native controller did not start")
        start = Activator(release_directory, boot, {"native-controller": adapter})

        def activate(release, fallback, *, rollback=False):
            before = labels.pid("controller")
            operation = secrets.token_hex(16)
            start.apply(operation, release, fallback, rollback=rollback)
            outcome = start.reconcile(operation, confirmed=True)
            if (outcome["phase"] != "succeeded" or adapter.current() != release.artifact
                    or labels.pid("controller") == before):
                raise ValueError("The disposable process did not start the confirmed release")

        activate(forward, old)
        activate(reverse, forward, rollback=True)
        before = labels.pid("controller")
        operation = secrets.token_hex(16)
        applied = start.apply(operation, new, old)
        if applied["phase"] != "verifying" or adapter.current() != candidate or labels.pid("controller") == before:
            raise ValueError("The disposable native process did not switch")
        restarted = Activator(release_directory, boot, {"native-controller": adapter})
        wait_for(lambda: restarted.recover() and adapter.ready(previous, 1), "native rollback", seconds=15)
        if restarted.reconcile(operation)["phase"] != "reverted":
            raise ValueError("The restarted activator did not reconcile the native process")
    print("A disposable native controller passed replacement, explicit rollback, and deadline fallback.")


def recovery(root, *, outage, release=False):
    name = "fios-operations-" + secrets.token_hex(6)
    docker = ("/usr/local/bin/docker", "--context", "orbstack")
    orb = "/usr/local/bin/orb"
    observations = root / "observations"
    observations.mkdir(mode=0o711)
    managed = root / "management.json"
    env = dict(os.environ, FIOS_INVENTORY_ID="fios-core", FIOS_OBSERVATIONS_DIR=str(observations))
    config = json.loads(run(*docker, "compose", "-f", ROOT / "compose.management.yaml",
                            "config", "--format", "json", env=env).stdout)
    config["name"] = name
    agent = config["services"]["agent"]
    agent.pop("build")
    agent["image"] = name
    with socket.socket() as reserve:
        reserve.bind(("127.0.0.1", 0))
        port = reserve.getsockname()[1]
    agent["command"].extend(("--port", str(port)))
    agent["healthcheck"]["test"][-1] = agent["healthcheck"]["test"][-1].replace(":8745/", f":{port}/")
    managed.write_text(json.dumps(config))
    compose = (*docker, "compose", "-f", managed)
    labels = Jobs(root, f"local.{name}", ROOT / "src")
    outcome = root / "observations/services-fios-core.json"

    def dependencies():
        with outcome.open() as stream:
            return json.load(stream)["services"]

    def reporting():
        with urlopen(f"http://127.0.0.1:{port}/v1/host", timeout=2) as response:
            report = json.load(response)
        return (report["host"]["state"] == "reporting"
                and report["dependencies"]["services"]["management-agent"] == "ready")

    before = run(*docker, "inspect", "--format", "{{.Id}} {{.Image}}", "fios-core-1").stdout
    if outage:
        allowed = {"fios-core-1", "fios-management-agent-1"}
        if set(run(*docker, "ps", "--format", "{{.Names}}").stdout.splitlines()) - allowed:
            raise ValueError("Stop unrelated containers before the OrbStack outage rehearsal")
    started = None
    try:
        run(*docker, "build", "-f", ROOT / "Dockerfile.management", "--tag", name, ROOT, limit=120)
        args = [sys.executable, "-B", "-m", "backend.host_agent", "--node", "fios-core",
                "--directory", observations, "--watch", "--recover-orbstack",
                "--supervisor-state", root / "supervisor", "--management-compose", managed,
                "--management-port", str(port)]
        if release:
            (root / "release").mkdir(mode=0o700)
            args.extend(("--management-release", root / "release"))
        if outage:
            args.extend(("--preview-compose", ROOT / "compose.yaml"))
        with labels.job("supervisor", args):
            wait_for(reporting, "management canary reports after native startup", seconds=25)
            if release:
                signed_update(root, labels, docker, name, managed, observations, port)
            if outage:
                if run(orb, "list").stdout.strip():
                    raise ValueError("Other OrbStack workloads are running")
                started = time.monotonic()
                run(orb, "stop", limit=45)
                wait_for(lambda: dependencies().get("orbstack") in {"starting", "restarting_docker"},
                         "supervisor observed and started OrbStack", seconds=35)
                wait_for(reporting, "management canary reports after the engine outage", seconds=120)
                wait_for(lambda: preview() is None, "the original preview returns", seconds=25)
                elapsed = time.monotonic() - started
                print(f"OrbStack, management observations and preview recovered in {elapsed:.1f} seconds.")
            else:
                run(*compose, "stop", "agent")
                wait_for(lambda: dependencies().get("management-agent") == "waiting"
                         or reporting(), "supervisor detected the stopped agent", seconds=20)
                wait_for(reporting, "supervisor restores the management canary", seconds=75)
                print("Management canary stopped and restored under the native supervisor.")
    finally:
        if started is not None:
            run(orb, "start", limit=45)
            run(*docker, "start", "fios-core-1", limit=25)
            wait_for(lambda: preview() is None, "original preview health", seconds=25)
        run(*compose, "down", limit=30)
        for tag in (name + "-unhealthy", name + "-next", name):
            if run(*docker, "image", "inspect", tag, check=False).returncode == 0:
                run(*docker, "image", "rm", tag)
    after = run(*docker, "inspect", "--format", "{{.Id}} {{.Image}}", "fios-core-1").stdout
    if before != after:
        raise ValueError("The original preview identity changed during the rehearsal")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--recovery", action="store_true")
    parser.add_argument("--outage", action="store_true")
    parser.add_argument("--release", action="store_true")
    args = parser.parse_args()
    if sys.platform != "darwin" or socket.gethostname().split(".")[0] != "fios-core":
        raise ValueError("Run operations acceptance on fios-core")
    preview()
    try:
        with TemporaryDirectory(prefix="fios-operations-") as directory:
            root = Path(directory)
            browser(root)
            if args.recovery or args.outage or args.release:
                recovery(root, outage=args.outage, release=args.release)
            if args.release:
                native_restart(root)
    finally:
        preview()


if __name__ == "__main__":
    main()
