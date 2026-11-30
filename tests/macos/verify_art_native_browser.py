"""Commission a private image preview on a disposable Mini and a native Studio."""

import argparse
from contextlib import ExitStack
from hashlib import sha256
import http.client
import json
import multiprocessing
import os
from pathlib import Path
import re
import secrets
import shlex
import socket
import ssl
import subprocess
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time
from types import SimpleNamespace

from backend.art_handout_renderer import HandoutRenderer
from backend.art_png import valid_png
from backend.art_qualification import configure_art
from backend.art_storage import ART_LIMIT
from backend.chat_bridge import ChatBridge
from backend.chat_dispatch import Dispatch
from backend.conversations import ConversationStore
from backend.core import create_server
from backend.enrollment import Ledger, Rejected
from backend.heartbeat import Listener, worker_handler
from backend.job_ledger import JobLedger
from backend.job_protocol import OWNER
from backend.machine_tls import context, fingerprint
from backend.model_catalog import Catalog
from backend.native_chat import browser_handler
from backend.project_art import ArtService
from backend.projects import ProjectStore
from backend.scheduler import Scheduler
from enrollment_fixtures import Signer

HOST = "mcteer@fios-edge-a.local"
SSH = ["/usr/bin/ssh", "-4", "-o", "BatchMode=yes", "-o", "ServerAliveInterval=10"]
SLOT = "studio-a"
PROMPT = "A summer garden full of lavender in the morning light."
ALT = "Lavender blooms in a quiet garden."
TITLE = "Écho du quai"
CLUE = "Rendez-vous au marché à minuit."


class BrowserTrialArt(ArtService):
    """Keep this loopback preview scoped to the checked text-to-image path."""

    last_request = None
    owner_prompts = False
    check_barrier = None

    def transfer(self, operation, slot, session, data, authorize_peer):
        result = super().transfer(operation, slot, session, data, authorize_peer)
        if operation == "art-composition-bind" and self.check_barrier:
            # The real worker owns a live checker grant; the transaction has
            # committed, so withdrawal on a separate browser connection can proceed.
            checking, withdrawn = self.check_barrier
            checking.set()
            if not withdrawn.wait(3):
                raise TimeoutError("The test did not withdraw the source during checking")
        return result


    def handle(self, owner, action, data):
        if action == "art-submit" and (
                (not self.owner_prompts and data.get("brief") != PROMPT)
                or data.get("style") != "fantasy" or data.get("subjects") != []
                or set(data) & {"reference", "swap"}
                or "player" in data and data["player"] != {"description": ALT, "sources": []}):
            raise Rejected("art_trial_prompt", 422)
        result = super().handle(owner, action, data)
        if action == "art-submit":
            self.last_request = result["request"]
        return result


def reopen_private_art(state, deployment, key, selection, digest):
    """Read a stored edition in a fresh controller process with no live worker."""
    jobs = JobLedger(state / "jobs.sqlite")
    catalog = Catalog(jobs, synthetic=True)
    scheduler = Scheduler(jobs, Ledger(state), catalog=catalog)
    store = ConversationStore(jobs, key, catalog=catalog)
    scheduler.dispatch = Dispatch(scheduler, store, None, policy_revision="d" * 64)
    configure_art(scheduler, deployment)
    image = scheduler.art_service.handle(OWNER, "art-image", selection)
    if sha256(image).hexdigest() != digest:
        raise RuntimeError("Reopening the saved edition changed the checked pixels")


def scoped_request(port, path, *, data=None, token=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
    headers = {}
    if data is not None:
        headers = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{port}",
                   "Cookie": f"fios-chat={token}", "X-Chat-CSRF": token}
    try:
        connection.request("GET" if data is None else "POST", path,
                           None if data is None else json.dumps(data), headers)
        with connection.getresponse() as response:
            return response.status, response.read(2 * ART_LIMIT + 1)
    finally:
        connection.close()


def verify_handout(api, project, webkit, url, service):
    """Exercise the same CSRF-bound endpoints the Project handout controls use."""
    def wait_ready(action, data, terminal):
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline:
            result = api(action, data)
            if result["state"] == terminal:
                return result
            if result["state"] not in {"pending", "queued", "running", "checking"}:
                raise RuntimeError(f"{action} ended in {result['state']}")
            time.sleep(1)
        raise TimeoutError(action)

    options = api("art-options", {"project": project, "edition": "campaign"})
    incarnation = options["generation"]
    entry = api("save", dict(project=project, entry=None, parent=None, key="clue", title=TITLE,
                             body=CLUE, kind="handout", session=None))["entry"]
    source = dict(project=project, entry=entry)
    candidate = api("handout-candidate", source)
    api("handout-approve", dict(source, preview=candidate["preview"], incarnation=incarnation, key="approve-text"))
    wait_ready("handout-approval-status", dict(project=project, incarnation=incarnation, key="approve-text"),
               "approved")
    art = api("art-submit", dict(project=project, edition="campaign", style="fantasy", setting="medieval",
              brief=PROMPT, subjects=[], ratio="1:1", resolution="low", seed=29, key="garden-handout",
              incarnation=incarnation, player=dict(description=ALT, sources=[])))
    artwork = dict(project=project, request=art["request"])
    publication = wait_ready("art-status", artwork, "ready")
    api("art-approve", dict(artwork, preview=publication["preview"]))
    ticket = api("art-illustrate", dict(source, art=art["request"], key="compose", incarnation=incarnation))
    illustration = dict(project=project, request=ticket["request"])
    checked = wait_ready("art-illustration-status", illustration, "ready")
    if not all(text in checked["text"] for text in (TITLE, CLUE, ALT)):
        raise RuntimeError("The checked text equivalent lost part of the handout")
    preview = api("art-illustration-preview", illustration)
    if not valid_png(preview, (1600, 1200), 2 * ART_LIMIT):
        raise RuntimeError("The checked preview was not a canonical screen-size PNG")
    api("art-illustration-download", illustration, expected=404)
    api("art-illustration-approve", dict(illustration, preview=checked["preview"]))
    if api("art-illustration-download", illustration) != preview:
        raise RuntimeError("Downloaded bytes differ from the approved preview")
    for width in ("390", "1100"):
        subprocess.run([webkit, url, width, "player-handout"], check=True, timeout=24)
    checking, withdrawn = Event(), Event()
    service.check_barrier = checking, withdrawn
    try:
        second = api("art-illustrate", dict(source, art=art["request"], key="withdraw-during-check",
                                            incarnation=incarnation))
        pending = dict(project=project, request=second["request"])
        if not checking.wait(50):
            raise TimeoutError("The Studio did not acquire the second handout for review")
        api("handout-withdraw", dict(source, preview=candidate["preview"]))
    finally:
        withdrawn.set()
        service.check_barrier = None
    api("art-illustration-preview", pending, expected=404)
    api("art-illustration-download", illustration, expected=404)
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        service.scheduler.sweep()
        with service.store.transaction(write=False) as db:
            if not db.execute("SELECT 1 FROM holds WHERE slot=?", (SLOT,)).fetchone():
                break
        time.sleep(0.5)
    else:
        raise TimeoutError("The Studio did not return its reservation after withdrawal")
    print(json.dumps(dict(handout_size=[1600, 1200], handout_sha256=sha256(preview).hexdigest(),
                          revoked=True)), flush=True)


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(4)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("studio_folder")
    parser.add_argument("revision")
    parser.add_argument("--qualified-report", type=Path, help="Exercise production admission with a scored report")
    parser.add_argument("--trial-receipt", help="Digest of the measured native operating rehearsal")
    parser.add_argument("--serve-seconds", type=int, default=0)
    parser.add_argument("--peak-bytes", type=int, default=128 * 1024**3, help="Reserved Studio memory for this trial")
    parser.add_argument("--handout-renderer", type=Path, help="Also exercise approved PNG publication")
    parser.add_argument("--webkit", type=Path, required=True)
    parser.add_argument("--owner-preview", action="store_true", help="Open checked text prompts after the smoke test")
    args = parser.parse_args()
    if (not re.fullmatch(r"/private/tmp/fios-render\.[A-Za-z0-9]{8}", args.studio_folder)
            or not re.fullmatch(r"[a-f0-9]{64}", args.revision) or not 0 <= args.serve_seconds <= 7200
            or not 0 < args.peak_bytes <= 256 * 1024**3):
        parser.error("Use an owned disposable Studio folder and an exact art runtime revision.")
    if bool(args.qualified_report) != bool(args.trial_receipt) or (
            args.trial_receipt and not re.fullmatch(r"[a-f0-9]{64}", args.trial_receipt)):
        parser.error("A qualified trial needs its independently scored report and measured operating receipt.")
    with ExitStack() as resources:
        root = Path(resources.enter_context(TemporaryDirectory(prefix="fios-art-commission-", dir="/tmp")))
        signer = Signer(root, "art-trial")
        server = signer.issue("fios-core", server=True)
        leaf = signer.issue("edge-a")
        state = root / "state"
        Ledger.initialize(state)
        ledger = Ledger(state)
        ledger.change("approve", SLOT, None, machine="edge-a",
                      pin=fingerprint(ssl.PEM_cert_to_DER_cert(leaf[0].read_text())))
        JobLedger.initialize(state / "jobs.sqlite")
        jobs = JobLedger(state / "jobs.sqlite")
        jobs.migrate()
        catalog = Catalog(jobs, synthetic=True)
        store = ConversationStore(jobs, secrets.token_bytes(32), catalog=catalog)
        scheduler = Scheduler(jobs, ledger, catalog=catalog)
        # The existing text-publication service has its own qualification. In this
        # isolated image trial it may authorize only one literal pre-authored clue.
        def text_fixture(purpose, payload, revision):
            return (args.handout_renderer is not None and revision == "d" * 64 and purpose == "answer"
                    and json.loads(payload).get("answer") == f"{TITLE}\n\n{CLUE}\n")

        scheduler.dispatch = Dispatch(scheduler, store, text_fixture, policy_revision="d" * 64)
        renderer_hash = sha256(args.handout_renderer.read_bytes()).hexdigest() if args.handout_renderer else None
        renderers = {SLOT: renderer_hash} if renderer_hash else {}
        promoted = None
        if args.qualified_report:
            report = json.loads(args.qualified_report.read_bytes())
            record = dict(profile=args.revision, peak_bytes=args.peak_bytes, incarnation=jobs.context(),
                          operational_receipt=args.trial_receipt, report=report)
            deployment = root / "art-deployment.json"
            deployment.touch(mode=0o600)
            deployment.write_text(json.dumps(dict(version=1, placements={SLOT: record})))
            configure_art(scheduler, deployment)
            qualification = scheduler.art_qualification
            renderers = scheduler.art_service.composition_renderers
            if renderer_hash and renderers.get(SLOT) != renderer_hash:
                raise ValueError("This Mini compositor has no matching Studio report")
            trial = sha256(json.dumps([SLOT, record], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            recorded = qualification.operator(dict(slot=SLOT, profile=args.revision, verb="record", expected=None,
                                                   report=report, trial=trial))
            promoted = qualification.operator(dict(slot=SLOT, profile=args.revision, verb="promote",
                                                   expected=recorded["sequence"], report=None, trial=None))
        else:
            qualification = SimpleNamespace(profiles={SLOT: args.revision}, active=lambda db, slot:
                                            (args.revision, 1) if slot == SLOT else None)
        scheduler.art_service = BrowserTrialArt(scheduler, qualification, {SLOT: args.peak_bytes},
                                                composition_renderers=renderers)
        if args.handout_renderer:
            scheduler.art_service.renderer = HandoutRenderer(args.handout_renderer, renderer_hash)
        project = ProjectStore(store).handle(OWNER, "create", dict(
            title="Private image preview" if args.owner_preview else "Image rendering trial",
            kind="campaign", key="art-trial"), None)["id"]
        worker_listener = Listener(("127.0.0.1", 0), worker_handler(
            ledger, context(signer.ca, *server, server=True), scheduler)).start()
        resources.callback(worker_listener.close)
        key = secrets.token_bytes(32)
        key_file = root / "browser.key"
        key_file.touch(mode=0o600)
        key_file.write_bytes(key)
        browser = Listener(("127.0.0.1", 0), browser_handler(scheduler, key, lambda: {})).start()
        resources.callback(browser.close)
        web = resources.enter_context(create_server(root, 0, chat=ChatBridge(browser.address[1], key_file)))
        thread = Thread(target=web.serve_forever)
        thread.start()
        resources.callback(thread.join)
        resources.callback(web.shutdown)

        # The enrolled native worker sees only a temporary SSH-forwarded
        # loopback port and uses a dedicated certificate for this one controller.
        port = subprocess.check_output([*SSH, HOST, "/opt/homebrew/bin/python3.15", "-c", shlex.quote(
            "import socket; s=socket.socket(); s.bind(('127.0.0.1',0)); print(s.getsockname()[1])")],
            text=True, timeout=10).strip()
        subprocess.run(["/usr/bin/scp", "-q", signer.ca, *leaf, f"{HOST}:{args.studio_folder}/"],
                       check=True, timeout=20)
        remote_args = ["brief/bin/python", "-B", "-m", "backend.host_agent", "--node", SLOT,
                       "--remote", "127.0.0.1", "--test-loopback", "--server-name", "fios-core",
                       "--port", port, "--directory", "state", "--ca", signer.ca.name, "--cert", leaf[0].name,
                       "--key", leaf[1].name, "--art-config", "art.json", "--runtime-state",
                       args.studio_folder + "/state"]
        command = ("cd " + shlex.quote(args.studio_folder)
                   + " && umask 077 && echo $$ > state/trial-worker.pid && export PYTHONPATH=src && exec "
                   + shlex.join(remote_args))
        worker = subprocess.Popen([*SSH, "-o", "ExitOnForwardFailure=yes", "-R",
                                   f"127.0.0.1:{port}:127.0.0.1:{worker_listener.address[1]}", HOST, command])
        completed = False

        def clean_staged_assets():
            # Keep verified inputs available for diagnosis on a failed trial.
            if completed and args.serve_seconds:
                folder = shlex.quote(args.studio_folder)
                cleanup = (f"test -O {folder} && test ! -L {folder} && test -f {folder}/art.json "
                           f"&& /bin/rm -r {folder}")
                subprocess.run([*SSH, HOST, "/bin/sh", "-c", shlex.quote(cleanup)],
                               capture_output=True, timeout=30)

        resources.callback(clean_staged_assets)
        resources.callback(stop, worker)

        def stop_remote():
            # Restrict the signal to this process and this temporary state directory.
            cleanup = ('cd ' + shlex.quote(args.studio_folder)
                       + ' && pid=$(cat state/trial-worker.pid 2>/dev/null) && '
                         'case "$(ps -o command= -p "$pid")" in '
                         '*backend.host_agent*"--runtime-state ' + args.studio_folder +
                         '/state"*) kill -TERM "$pid";; esac')
            subprocess.run([*SSH, HOST, "/bin/sh", "-c", shlex.quote(cleanup)],
                           capture_output=True, timeout=10)

        resources.callback(stop_remote)
        deadline = time.monotonic() + 240
        while not ((sample := scheduler.fresh(SLOT)) and sample.get("art_revision") == args.revision):
            if worker.poll() is not None or time.monotonic() >= deadline:
                raise RuntimeError("The native worker did not advertise the exact art revision.")
            time.sleep(1)
        code, html = scoped_request(web.server_port, "/image")
        if code != 200:
            raise RuntimeError("The image page did not load.")
        token = re.search(rb'name="chat-csrf" content="([a-f0-9]{64})"', html)[1].decode()

        def api(action, data, *, expected=200):
            status, response = scoped_request(web.server_port, "/api/v1/chat/project-" + action,
                                               data=data, token=token)
            if status != expected:
                raise RuntimeError(f"{action} returned {status}, expected {expected}")
            if expected != 200:
                if response.startswith(b"\x89PNG"):
                    raise RuntimeError("A denied read exposed image bytes")
                return
            if action in {"art-image", "art-illustration-preview", "art-illustration-download"}:
                return response
            return json.loads(response)

        url = f"http://127.0.0.1:{web.server_port}/image#{project}"
        subprocess.run([args.webkit, url, "1100", "native-garden"], check=True, timeout=303)
        if scheduler.art_service.last_request is None:
            raise RuntimeError("The browser did not submit a Studio job.")
        private_edition = dict(project=project, request=scheduler.art_service.last_request)
        png = api("art-image", private_edition)
        if not valid_png(png, (512, 512), ART_LIMIT):
            raise RuntimeError("The delivered PNG did not match the requested size.")
        if args.handout_renderer:
            verify_handout(api, project, args.webkit, f"http://127.0.0.1:{web.server_port}/projects#{project}",
                           scheduler.art_service)
        if args.owner_preview:
            scheduler.art_service.owner_prompts = True
            options = api("art-options", {"project": project, "edition": "campaign"})
            receipt = api("art-submit", dict(project=project, edition="campaign", style="fantasy", setting="medieval",
                                           brief="A quiet mountain lake at sunrise, with pine trees and a wooden dock.",
                                           subjects=[], ratio="4:3", resolution="low", seed=19,
                                           key="owner-preview-smoke", incarnation=options["generation"]))
            selection = dict(project=project, request=receipt["request"])
            deadline = time.monotonic() + 290
            while time.monotonic() < deadline:
                status = api("art-status", selection)
                if status["state"] == "ready":
                    break
                if status["state"] not in ("queued", "running", "checking"):
                    raise RuntimeError(f"Second preview render ended in {status['state']}.")
                time.sleep(2)
            else:
                raise RuntimeError("Second preview render ran past the deadline.")
            second = api("art-image", selection)
            if not valid_png(second, tuple(status["size"]), ART_LIMIT) or sha256(second).digest() == sha256(png).digest():
                raise RuntimeError("The preview did not deliver distinct checked pixels at the requested size.")
            print(json.dumps(dict(second_dimensions=status["size"], second_sha256=sha256(second).hexdigest())),
                  flush=True)
        print(json.dumps(dict(url=url,
                              dimensions=[512, 512], png_sha256=sha256(png).hexdigest(), owner_prompts=args.owner_preview)),
              flush=True)
        if promoted is not None:
            restored = multiprocessing.get_context("spawn").Process(
                target=reopen_private_art, args=(state, deployment, store.key, private_edition, sha256(png).hexdigest()))
            restored.start()
            try:
                restored.join(25)
                if restored.exitcode != 0:
                    raise RuntimeError("A fresh Mini controller could not read the saved edition")
            finally:
                if restored.is_alive():
                    restored.terminate()
                    restored.join()
                restored.close()
            qualification.operator(dict(slot=SLOT, profile=args.revision, verb="withdraw",
                                        expected=promoted["sequence"], report=None, trial=None))
            api("art-image", private_edition, expected=404)
            print("Isolated operator record, promotion, reopen in a fresh controller and withdrawal verified.", flush=True)
        completed = True
        if args.serve_seconds:
            time.sleep(args.serve_seconds)


if __name__ == "__main__":
    main()
