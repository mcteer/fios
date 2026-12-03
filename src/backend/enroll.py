"""Local operator CLI and the native enrollment service."""

import argparse
import errno
from contextlib import ExitStack
import json
import os
import re
from pathlib import Path
import platform
import signal
import socket
import sqlite3
import stat
import subprocess
import sys
import threading
import time

from .enrollment import Ledger, Rejected, STUDIOS
from .heartbeat import Listener, json_object, snapshot_handler, worker_handler
from . import job_protocol
from .job_ledger import JobLedger
from .machine_tls import context, management_address, verified_worker_leaf
from .wire import peer_uid, read_until, timeout
from .scheduler import Scheduler

ADMIN_LIMIT = 8192


def admin_handler(ledger, openssl, ca, operator, scheduler=None):
    def handle(conn, _peer, deadline):
        try:
            if peer_uid(conn) != operator:
                raise Rejected("identity", 403)
            raw, remainder = read_until(conn, b"\n", ADMIN_LIMIT, deadline)
            if remainder:
                raise Rejected("invalid")
            data = json_object(raw)
            action = data.get("action")
            if action == "status" and data.keys() == {"action"}:
                result = ledger.status()
            elif isinstance(action, str) and action in job_protocol.OPERATOR_FIELDS:
                result = job_protocol.operator(scheduler, action, data)
            elif action == "operations-tariffs-import":
                if scheduler is None or scheduler.operations is None:
                    raise Rejected("operations_unavailable", 503)
                if data.keys() != {"action", "entries"}:
                    raise Rejected("invalid_tariffs")
                result = {"installed": scheduler.operations.import_tariffs("admin", job_protocol.OWNER,
                                                                          data["entries"])}
            elif action == "large-policy-check":
                deadline = time.monotonic() + 33
                if scheduler is None or scheduler.catalog is None or scheduler.dispatch is None:
                    raise Rejected("rehearsal_unavailable", 409)
                if data.keys() != {"action", "report"}:
                    raise Rejected("invalid_policy_fixture")
                result = scheduler.catalog.verify_policy_fixture(
                    data["report"], scheduler.dispatch.checker, scheduler.dispatch.policy_revision)
            elif action in ("large-rehearsal-open", "large-rehearsal-observe", "large-rehearsal-record",
                            "large-rehearsal-close"):
                if scheduler is None or scheduler.catalog is None or scheduler.dispatch is None:
                    raise Rejected("rehearsal_unavailable", 409)
                with scheduler.enrollment.lock:
                    if action == "large-rehearsal-close":
                        if data.keys() != {"action"}:
                            raise Rejected("invalid_rehearsal")
                        scheduler.catalog.rehearsal = None
                        scheduler.sweep()
                        result = {}
                    elif data.keys() != {"action", "report"}:
                        raise Rejected("invalid_rehearsal")
                    elif action == "large-rehearsal-open":
                        result = scheduler.catalog.open_rehearsal(data["report"])
                    else:
                        with scheduler.dispatch.conversations.transaction() as db:
                            if action == "large-rehearsal-observe":
                                scheduler.catalog.record_rehearsal_observation(db, data["report"])
                                result = {}
                            else:
                                result = {"revision": scheduler.catalog.record_large_qualification(db, data["report"])}
            elif action == "large-model-suite":
                if scheduler is None or scheduler.catalog is None:
                    raise Rejected("scheduling_unavailable", 503)
                if data.keys() != {"action", "suite"}:
                    raise Rejected("invalid_moe_suite")
                result = {"evaluation": scheduler.catalog.register_large_suite(data["suite"])}
            elif action == "large-review-verdict":
                if scheduler is None or scheduler.catalog is None:
                    raise Rejected("scheduling_unavailable", 503)
                if data.keys() != {"action", "blind", "digest", "verdict"}:
                    raise Rejected("invalid_review_verdict")
                with scheduler.enrollment.lock:
                    with scheduler.jobs.transaction() as db:
                        job = scheduler.reviews.grade(db, data["blind"], data["digest"], data["verdict"])
                    scheduler.reviews.samples.pop(job, None)
                result = {}
            elif action == "large-model-stage-check":
                if scheduler is None or scheduler.catalog is None:
                    raise Rejected("scheduling_unavailable", 503)
                if data.keys() != {"action", "candidate", "approval", "stage"}:
                    raise Rejected("invalid_stage")
                result = scheduler.catalog.large_stage_authority(
                    data["candidate"], data["approval"], data["stage"])
            elif action == "large-model-stage":
                if scheduler is None or scheduler.catalog is None:
                    raise Rejected("scheduling_unavailable", 503)
                if data.keys() != {"action", "request"}:
                    raise Rejected("invalid_stage")
                result = scheduler.catalog.decide_large_stage(data["request"])
            elif action == "large-model-resources":
                if scheduler is None or scheduler.catalog is None:
                    raise Rejected("scheduling_unavailable", 503)
                if data.keys() != {"action", "candidate", "comparable", "budgets", "observations"}:
                    raise Rejected("invalid_evidence")
                result = scheduler.catalog.evaluate_large_resources(
                    data["candidate"], data["comparable"], data["budgets"], data["observations"])
            elif action == "large-model-register":
                if scheduler is None or scheduler.catalog is None:
                    raise Rejected("scheduling_unavailable", 503)
                if data.keys() != {"action", "profile"}:
                    raise Rejected("invalid_profile")
                from .model_catalog import Profile
                profile = Profile.parse(data["profile"])
                scheduler.catalog.register_large(profile)
                result = {"revision": profile.revision}
            elif isinstance(action, str) and action.startswith("search-operator-"):
                service = getattr(scheduler, "search", None)
                if service is None:
                    raise Rejected("search_unavailable", 503)
                result = service.operator(action, data)
            elif isinstance(action, str) and action.startswith("research-operator-"):
                service = getattr(scheduler, "research", None)
                if service is None:
                    raise Rejected("research_unavailable", 503)
                result = service.operator(action, data)
            elif action in ("sandbox-operator-status", "sandbox-operator-decide"):
                service = getattr(scheduler, "code", None)
                if service is None:
                    raise Rejected("sandbox_unavailable", 503)
                if data.keys() != ({"action"} if action.endswith("-status") else {"action", "report"}):
                    raise Rejected("invalid_evidence")
                result = service.operator(data.get("report"))
            elif action in ("art-operator-status", "art-operator-decide"):
                art = getattr(scheduler, "art_qualification", None)
                if art is None:
                    raise Rejected("art_unavailable", 503)
                expected = {"action"} if action == "art-operator-status" else {"action", "request"}
                if data.keys() != expected or ("request" in expected and not isinstance(data["request"], dict)):
                    raise Rejected("invalid_evidence")
                result = art.operator(data.get("request"))
            elif action == "project-mode-record":
                from .project_modes import record

                if scheduler is None or scheduler.catalog is None or scheduler.dispatch is None:
                    raise Rejected("scheduling_unavailable", 503)
                if data.keys() != {"action", "report"}:
                    raise Rejected("invalid_evidence")
                result = record(scheduler.catalog, data["report"], scheduler.dispatch.policy_revision)
                scheduler.sweep()
            elif action == "model-record":
                if scheduler is None or scheduler.catalog is None:
                    raise Rejected("scheduling_unavailable", 503)
                if data.keys() != {"action", "profile", "evidence"} or not isinstance(data["evidence"], dict):
                    raise Rejected("invalid_evidence")
                from .model_catalog import Profile
                profile = Profile.parse(data["profile"])
                if profile.document()["alias"] == "paired-coding":
                    scheduler.catalog.record_joint(profile, data["evidence"])
                elif data["evidence"].get("synthetic") is False:
                    scheduler.catalog.record(profile, data["evidence"])
                else:
                    raise Rejected("invalid_evidence")
                scheduler.sweep()
                result = {"revision": profile.revision}
            elif action in ("model-status", "model-trial", "model-promote", "model-withdraw"):
                if scheduler is None or scheduler.catalog is None:
                    raise Rejected("scheduling_unavailable", 503)
                expected = {
                    "model-status": {"action"},
                    "model-trial": {"action", "revision", "slot"},
                    "model-promote": {"action", "alias", "expected", "revision"},
                    "model-withdraw": {"action", "alias", "expected"},
                }[action]
                if data.keys() != expected:
                    raise Rejected("invalid")
                if action in ("model-status", "model-trial"):
                    with scheduler.jobs.transaction(write=False) as db:
                        if action == "model-status":
                            result = {"aliases": scheduler.catalog.inspect(db)}
                        else:
                            result = {"trial": scheduler.catalog.latest_trial(db, data["revision"], data["slot"])}
                else:
                    scheduler.catalog.change(data["alias"], data["expected"], data.get("revision"))
                    scheduler.sweep()
                    result = {}
            else:
                if action not in ("approve", "rotate", "revoke"):
                    raise Rejected("invalid")
                expected_fields = {"action", "node", "expected"}
                if action != "revoke":
                    expected_fields |= {"machine", "leaf"}
                if data.keys() != expected_fields or data["node"] not in STUDIOS:
                    raise Rejected("invalid")
                machine = data.get("machine")
                pin = (verified_worker_leaf(openssl, ca, data["leaf"], machine)
                       if action != "revoke" else None)
                ledger.change(action, data["node"], data["expected"], machine=machine, pin=pin)
                result = {}
            response = {"ok": True, **result}
        except Rejected as error:
            ledger.count(error.reason)
            response = {"ok": False, "reason": error.reason}
            if error.reason == "queue_full":
                response["retry_after"] = 5
        except (ValueError, RecursionError):
            ledger.count("invalid")
            response = {"ok": False, "reason": "invalid"}
        except sqlite3.Error:
            ledger.count("store")
            response = {"ok": False, "reason": "store"}
        timeout(conn, deadline)
        conn.sendall(json.dumps(response).encode("ascii") + b"\n")
    return handle


def command(path, data):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        deadline = time.monotonic() + (34 if data.get("action") == "large-policy-check" else 3)
        timeout(conn, deadline)
        conn.connect(str(path))
        if peer_uid(conn) != os.geteuid():
            raise ValueError("Unexpected operator socket owner")
        body = json.dumps(data, ensure_ascii=True).encode("ascii")
        if len(body) >= ADMIN_LIMIT:
            raise ValueError("Operator request exceeds limit")
        early_denial = None
        try:
            conn.sendall(body + b"\n")
        except OSError as error:
            # A denied peer can close before reading. Darwin may report
            # ENOTCONN on the write while the denial is still readable.
            if not isinstance(error, BrokenPipeError) and error.errno != errno.ENOTCONN:
                raise
            early_denial = error
        raw, rest = read_until(conn, b"\n", ADMIN_LIMIT, deadline)
        if rest:
            raise ValueError("Unexpected operator response")
        response = json_object(raw)
        if early_denial and response != {"ok": False, "reason": "identity"}:
            raise early_denial
        return response


def installed_search_defaults(args, release_root, artifact):
    """A signed controller release may provision search alongside its existing chat identity."""
    if not args.inference_key or args.search_gateway_key or not artifact or release_root.name != artifact:
        return
    path = release_root / "ordinary-search.json"
    if not path.exists():
        return
    data = json_object(path.read_bytes())
    if data.keys() != {"policy_port", "policy_revision"}:
        raise ValueError("Invalid installed search configuration")
    args.search_input_policy_port = args.search_fitted_policy_port = data["policy_port"]
    args.search_input_policy_revision = args.search_fitted_policy_revision = data["policy_revision"]
    args.search_gateway_key = args.inference_key.with_name("search-gateway.key")
    args.search_trial_key = args.inference_key.with_name("search-trial.key")


def installed_coding_defaults(args, release_root, artifact):
    """Read the optional policy binding from the signed controller artifact."""
    if (not args.inference_key or args.coding_policy_port is not None or args.coding_policy_revision is not None
            or not artifact or release_root.name != artifact):
        return
    path = release_root / "coding-policy.json"
    if not path.exists():
        return
    data = json_object(path.read_bytes())
    if data.keys() != {"policy_port", "policy_revision"}:
        raise ValueError("Invalid installed coding policy configuration")
    args.coding_policy_port = data["policy_port"]
    args.coding_policy_revision = data["policy_revision"]


def serve(args):
    release_root = Path(__file__).resolve().parents[2]
    artifact = os.environ.get("FIOS_ACTIVE_ARTIFACT")
    installed_search_defaults(args, release_root, artifact)
    installed_coding_defaults(args, release_root, artifact)
    directory = args.state_dir.absolute()
    ledger = Ledger(directory)
    if not args.openssl.is_absolute() or not args.openssl.is_file():
        raise ValueError("Specify a reviewed absolute OpenSSL executable")
    if not args.test_loopback and (args.worker_port != 8742 or args.snapshot_port != 8743):
        raise ValueError("Unexpected production port")
    address = management_address(args.bind, args.test_loopback)
    if args.test_loopback and address != "127.0.0.1":
        raise ValueError("Test service requires loopback")
    tls = context(args.ca, args.cert, args.key, server=True)
    endpoint = directory / "operator.sock"
    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    signal.signal(signal.SIGINT, lambda *_: stopping.set())
    if args.inference_key and (args.synthetic_scheduling or not args.policy_port
                               or not re.fullmatch(r"[a-f0-9]{64}", args.policy_revision or "")):
        raise ValueError("Inference requires a pinned policy endpoint and its own scheduler mode")
    if (args.policy_port is not None or args.policy_revision is not None) and not args.inference_key:
        raise ValueError("A policy endpoint requires inference configuration")
    coding_port, coding_revision = args.coding_policy_port, args.coding_policy_revision
    if coding_port is not None or coding_revision is not None:
        if (not args.inference_key
                or (coding_port is not None and (not 1 <= coding_port <= 65535
                    or coding_port in (args.policy_port, args.search_input_policy_port, args.search_fitted_policy_port)))
                or not re.fullmatch(r"[a-f0-9]{64}", coding_revision or "")
                or coding_revision == args.policy_revision):
            raise ValueError("Coding policy requires a pinned revision and an independent checker")
    search_policy_port = args.search_input_policy_port
    search_policy_revision = args.search_input_policy_revision
    search_fitted_port = args.search_fitted_policy_port
    search_fitted_revision = args.search_fitted_policy_revision
    for port, revision in ((search_policy_port, search_policy_revision),
                           (search_fitted_port, search_fitted_revision)):
        if port is None and revision is None:
            continue
        if (not args.search_gateway_key or not args.inference_key or port is None
                or not 1 <= port <= 65535 or port == args.policy_port
                or not re.fullmatch(r"[a-f0-9]{64}", revision or "")):
            raise ValueError("Search policy requires a distinct loopback endpoint and pinned revision")
    if search_fitted_port is not None and search_policy_port is None:
        raise ValueError("A dedicated fitted search policy requires a pinned outbound search policy")
    if search_fitted_port is not None and search_fitted_port == search_policy_port:
        if search_fitted_revision != search_policy_revision:
            raise ValueError("Search policies sharing an endpoint must use the same revision")
    if bool(args.chat_bridge_key) != bool(args.chat_bridge_port) or (
            args.chat_bridge_key and not args.inference_key):
        raise ValueError("The chat bridge requires an explicit key, port and inference configuration")
    operations_key = getattr(args, "operations_bridge_key", None)
    operations_port = getattr(args, "operations_bridge_port", None)
    recovery_state = getattr(args, "operations_recovery_state", None)
    host_keys = getattr(args, "operations_host_keys", None)
    release_relay_keys = getattr(args, "operations_release_relay_keys", None)
    release_args = tuple(getattr(args, "operations_" + name, None) for name in (
        "release_root", "release_public_key", "release_key_digest", "management_compose"))
    native_releases = getattr(args, "operations_native_release", ())
    native_activator = getattr(args, "operations_native_activator", None)
    if (operations_key is None) != (operations_port is None):
        raise ValueError("The operations bridge requires an explicit key and port")
    if operations_port is not None and not 1 <= operations_port <= 65535:
        raise ValueError("Invalid operations bridge port")
    if (recovery_state or host_keys or release_relay_keys or native_activator or any(release_args)) and not operations_key:
        raise ValueError("Host operation configuration requires the private operations bridge")
    if any(release_args) and not all(release_args):
        raise ValueError("Managed releases require the private catalog, key, pin and approved Compose file")
    if native_releases and not all(release_args):
        raise ValueError("Native release roles require an installed release catalog")
    specialist_deployment = getattr(args, "specialist_deployment", None)
    if specialist_deployment and (not args.inference_key or args.large_rehearsal):
        raise ValueError("Specialist serving requires the native chat controller")
    art_deployment = getattr(args, "art_deployment", None)
    if art_deployment and (not args.inference_key or args.large_rehearsal):
        raise ValueError("Art deployment requires an ordinary private inference controller")
    renderer_path = getattr(args, "art_renderer", None)
    renderer_sha = getattr(args, "art_renderer_sha256", None)
    if bool(renderer_path) != bool(renderer_sha) or renderer_path and not art_deployment:
        raise ValueError("The campaign art renderer requires its digest and private deployment")
    deployment = getattr(args, "sandbox_deployment", None)
    if deployment and (not args.inference_key or args.large_rehearsal):
        raise ValueError("Sandbox deployment requires an ordinary private inference controller")
    if args.pair_trials and not args.inference_key:
        raise ValueError("Paired trials require inference scheduling")
    with ExitStack() as stack:
        stack.enter_context(job_protocol.service_lock(directory))
        scheduler = None
        local_worker = None
        chat_bridge = operations_bridge = search_trial_bridge = research_trial_bridge = None
        other_keys = []
        if args.inference_key:
            from functools import partial

            from agent.text_policy import LoopbackPolicy
            from .chat_dispatch import Dispatch
            from .conversations import ConversationStore
            from .enrollment import private_path
            from .model_catalog import Catalog
            from .native_chat import browser_handler, local_handler

            private_path(args.inference_key)
            with args.inference_key.open("rb") as key_file:
                key = key_file.read(33)
            other_keys.append(key)
            if len(key) != 32:
                raise ValueError("Inference key must contain 32 random bytes")
            jobs = JobLedger(directory / "jobs.sqlite")
            with jobs.transaction(write=False) as db:
                if db.execute("PRAGMA user_version").fetchone()[0] != 2:
                    raise ValueError("Migrate the job ledger before enabling inference")
            catalog = Catalog(jobs, rehearsal=args.large_rehearsal)
            trial_recipes = None
            if args.pair_trials:
                private_path(args.pair_trials)
                with args.pair_trials.open("rb") as recipe_file:
                    recipe_bytes = recipe_file.read(65537)
                if len(recipe_bytes) > 65536:
                    raise ValueError("Paired trial configuration exceeds its size limit")
                trial_recipes = json_object(recipe_bytes)
            scheduler = Scheduler(jobs, ledger, catalog=catalog, trial_recipes=trial_recipes,
                                  trial_hardware=not args.test_loopback)
            rehearsal_directory = None
            if args.large_rehearsal:
                if not args.chat_bridge_key or not args.pair_trials:
                    raise ValueError("Rehearsal needs a private browser bridge and fixed trial recipes")
                import tempfile

                rehearsal_directory = Path(stack.enter_context(tempfile.TemporaryDirectory(
                    prefix="moe-rehearsal-", dir=directory)))
            store = ConversationStore(jobs, key, catalog=catalog, directory=rehearsal_directory)
            input_checker = (partial(LoopbackPolicy(search_policy_port), revision=search_policy_revision)
                             if search_policy_port is not None else None)
            fitted_checker = (partial(LoopbackPolicy(search_fitted_port), revision=search_fitted_revision)
                              if search_fitted_port is not None else None)
            scheduler.dispatch = Dispatch(
                scheduler, store, LoopbackPolicy(args.policy_port, long_context=args.policy_long_context),
                policy_revision=args.policy_revision, long_context=args.policy_long_context,
                search_input_checker=fitted_checker,
                coding_policy=(coding_revision, LoopbackPolicy(coding_port, coding=True)
                               if coding_port is not None else None) if coding_revision else None)
            if specialist_deployment:
                from .specialist_release import SpecialistRelease

                scheduler.specialists = SpecialistRelease(scheduler, specialist_deployment)
            if art_deployment:
                from .art_qualification import configure_art

                configure_art(scheduler, art_deployment)
                if renderer_path:
                    from .art_handout_renderer import HandoutRenderer
                    from .art_reference import ReferenceStaging
                    from .projects import ProjectStore

                    renderer = HandoutRenderer(renderer_path, renderer_sha)
                    scheduler.art_service.renderer = renderer
                    scheduler.art_references = ReferenceStaging(ProjectStore(store), renderer.normalize_reference,
                                                               scheduler.clock)
            if deployment:
                from .code_service import CodeService

                private_path(deployment)
                with deployment.open("rb") as stream:
                    declared = stream.read(4097)
                if len(declared) > 4096:
                    raise ValueError("Sandbox deployment exceeds its size limit")
                scheduler.code = CodeService(scheduler, json_object(declared))

            search = None
            if args.search_gateway_key:
                from .search_qualification import SearchQualification, deployment_digest
                from .search_service import SearchService
                from .web_search import SearxProvider

                if args.large_rehearsal:
                    raise ValueError("Search uses a separate qualification session")
                private_path(args.search_gateway_key)
                with args.search_gateway_key.open("rb") as key_file:
                    search_key = key_file.read(33)
                if len(search_key) != 32 or search_key in other_keys:
                    raise ValueError("Use an independent search gateway key")
                other_keys.append(search_key)
                digest = deployment_digest(search_policy_revision, search_fitted_revision)
                search = SearchService(scheduler, SearxProvider(args.search_gateway_port, "mwmbl",
                                       secret=search_key.hex()), digest, ("SearXNG on fios-core", "api.mwmbl.org"),
                                       SearchQualification(store, digest), input_checker=input_checker)
                scheduler.search = search
                stack.callback(search.close)
                if args.search_trial_key:
                    private_path(args.search_trial_key)
                    with args.search_trial_key.open("rb") as key_file:
                        trial_key = key_file.read(33)
                    if len(trial_key) != 32 or trial_key in other_keys:
                        raise ValueError("Use an independent search trial key")
                    other_keys.append(trial_key)
                    search_trial_bridge = Listener(("127.0.0.1", args.search_trial_port),
                                     browser_handler(scheduler, trial_key, search=search, search_trial=True),
                                     capacity=4)
                    stack.callback(search_trial_bridge.close)

            if args.research_reader_key:
                from .research_qualification import ResearchQualification, configuration_digest
                from .research_reader import PageReader
                from .research_service import ResearchService

                if search is None or not args.chat_bridge_key:
                    raise ValueError("Research requires the private chat and search bridges")
                private_path(args.research_reader_key)
                with args.research_reader_key.open("rb") as key_file:
                    reader_key = key_file.read(33)
                if len(reader_key) != 32 or reader_key in other_keys:
                    raise ValueError("Use an independent research reader key")
                other_keys.append(reader_key)
                binding = configuration_digest(search.destination, args.research_reader_port)
                scheduler.research = ResearchService(scheduler, search,
                    PageReader(args.research_reader_port, reader_key.hex()), ResearchQualification(store, binding))
                stack.callback(scheduler.research.close)
                if args.research_trial_key:
                    private_path(args.research_trial_key)
                    with args.research_trial_key.open("rb") as key_file:
                        trial_key = key_file.read(33)
                    if len(trial_key) != 32 or trial_key in other_keys:
                        raise ValueError("Use an independent research trial key")
                    other_keys.append(trial_key)
                    research_trial_bridge = Listener(("127.0.0.1", args.research_trial_port),
                        browser_handler(scheduler, trial_key, research_trial=True), capacity=4)
                    stack.callback(research_trial_bridge.close)

            def verify_peer(conn):
                if peer_uid(conn) != os.geteuid():
                    raise Rejected("identity", 403)

            path = directory / "inference.sock"
            if path.exists() or path.is_symlink():
                if not stat.S_ISSOCK(path.lstat().st_mode):
                    raise ValueError("Unexpected Mini worker socket path")
                path.unlink()
            local_worker = Listener(str(path), local_handler(scheduler, verify_peer), capacity=4,
                                    family=socket.AF_UNIX)
            stack.callback(path.unlink, missing_ok=True)
            stack.callback(local_worker.close)
            path.chmod(0o600)
            if args.chat_bridge_key:
                private_path(args.chat_bridge_key)
                with args.chat_bridge_key.open("rb") as key_file:
                    bridge_secret = key_file.read(33)
                if len(bridge_secret) != 32 or bridge_secret in other_keys:
                    raise ValueError("Use an independent 32-byte chat bridge key")
                other_keys.append(bridge_secret)
                from .inventory import read_node

                def inventory():
                    mini = read_node(args.chat_observations, "fios-core", int(ledger.wall()))
                    nodes = {"fios-core": mini, **ledger.snapshot()}
                    return {node: {key: record[key] for key in ("state", "observation")}
                            for node, record in nodes.items()}

                chat_bridge = Listener(("127.0.0.1", args.chat_bridge_port),
                                       browser_handler(scheduler, bridge_secret, inventory,
                                                       rehearsal=args.large_rehearsal, search=search), capacity=8)
                stack.callback(chat_bridge.close)
        if args.synthetic_scheduling:
            if not args.test_loopback:
                raise ValueError("Synthetic scheduling requires loopback")
            try:
                scheduler = Scheduler(JobLedger(directory / "jobs.sqlite"), ledger)
            except (OSError, ValueError, sqlite3.Error):
                print("scheduling unavailable", file=sys.stderr, flush=True)
        if operations_key:
            from .enrollment import private_path
            from .native_chat import operations_handler

            if scheduler is None and not args.inference_key and not args.synthetic_scheduling:
                from .model_catalog import Catalog

                # A host can be enrolled and maintained before it has an
                # approved model. The catalog keeps synthetic jobs out.
                jobs = JobLedger(directory / "jobs.sqlite")
                scheduler = Scheduler(jobs, ledger, catalog=Catalog(jobs))
            if scheduler is None or scheduler.operations is None:
                raise ValueError("Migrate the job ledger before enabling operations")
            private_path(operations_key)
            with operations_key.open("rb") as key_file:
                secret = key_file.read(33)
            if len(secret) != 32 or secret in other_keys:
                raise ValueError("Use an independent 32-byte operations bridge key")
            scheduler.operations_directory = args.chat_observations
            if host_keys:
                from .operation_mailbox import load_key

                private_path(host_keys, directory=True)
                for node in STUDIOS:
                    host_key = load_key(host_keys / (node + ".key"))
                    if host_key in (secret, *other_keys, *scheduler.operation_keys.values()):
                        raise ValueError("Use independent keys for each host operations relay")
                    scheduler.operation_keys[node] = host_key
            if release_relay_keys:
                from .operation_mailbox import load_key

                private_path(release_relay_keys, directory=True)
                for node in STUDIOS:
                    key = load_key(release_relay_keys / (node + ".key"))
                    forbidden = (secret, *other_keys, *scheduler.operation_keys.values(), *scheduler.release_keys.values())
                    if key in forbidden:
                        raise ValueError("Use independent keys for each Studio release relay")
                    scheduler.release_keys[node] = key
            if recovery_state:
                from .orbstack_recovery import RecoveryBudget

                budget_path = recovery_state / "recovery.sqlite"
                private_path(budget_path)
                boot = subprocess.check_output(["/usr/sbin/sysctl", "-n", "kern.bootsessionuuid"],
                                               text=True, timeout=3).strip()
                scheduler.recovery_budget = RecoveryBudget(budget_path, boot)
            if all(release_args):
                from .release_activator import Activator, LocalReleases, ManagementImageAdapter, ReleaseCatalog

                root, public_key, key_digest, compose = release_args
                if not re.fullmatch(r"[a-f0-9]{64}", key_digest):
                    raise ValueError("Expected a pinned release key digest")
                platform_name = platform.machine()
                catalog = ReleaseCatalog(root, public_key, key_digest, "fios-core", platform_name, 2)
                boot = subprocess.check_output(["/usr/sbin/sysctl", "-n", "kern.bootsessionuuid"],
                                               text=True, timeout=3).strip()
                adapters = {"management-agent": ManagementImageAdapter(root, compose)}
                for role in native_releases:
                    from .native_release import LaunchdAdapter

                    if role in adapters:
                        raise ValueError("Duplicate native release role")
                    adapters[role] = LaunchdAdapter(catalog, role, f"gui/{os.getuid()}")
                activator = Activator(root, boot, adapters)
                scheduler.releases = LocalReleases(catalog, activator)
            if native_activator:
                from .release_activator import LocalReleases
                from .release_ipc import ReleaseClient

                native = ReleaseClient(native_activator)
                if scheduler.releases:
                    scheduler.releases.add(native, native)
                else:
                    scheduler.releases = LocalReleases(native, native)
            operations_bridge = Listener(("127.0.0.1", operations_port),
                                         operations_handler(scheduler, secret), capacity=4)
            stack.callback(operations_bridge.close)
        if endpoint.exists() or endpoint.is_symlink():
            if not stat.S_ISSOCK(endpoint.lstat().st_mode):
                raise ValueError("Unexpected operator socket path")
            endpoint.unlink()
        admin = Listener(str(endpoint), admin_handler(ledger, args.openssl, args.ca, os.geteuid(),
                                                     scheduler),
                         capacity=1, family=socket.AF_UNIX)
        stack.callback(endpoint.unlink, missing_ok=True)
        stack.callback(admin.close)
        endpoint.chmod(0o600)
        workers = Listener((address, args.worker_port), worker_handler(ledger, tls, scheduler),
                           per_peer=3, overload=lambda: ledger.count("overload"))
        stack.callback(workers.close)
        readings = Listener(("127.0.0.1", args.snapshot_port),
                            snapshot_handler(ledger, lambda: readings.address[1]), capacity=4)
        stack.callback(readings.close)
        listeners = (admin, readings, workers) + tuple(
            listener for listener in (local_worker, chat_bridge, operations_bridge, search_trial_bridge, research_trial_bridge) if listener is not None)
        for listener in listeners:
            listener.start()
        from .host_agent import attest_readiness

        print(json.dumps({"worker_port": workers.address[1], "snapshot_port": readings.address[1]}),
              flush=True)
        next_sweep = time.monotonic()
        while not stopping.wait(0.25):
            if not all(listener.thread.is_alive() for listener in listeners):
                raise RuntimeError("A native listener stopped")
            if scheduler and time.monotonic() >= next_sweep:
                next_sweep = time.monotonic() + 1
                try:
                    scheduler.sweep()
                    if scheduler.dispatch:
                        scheduler.dispatch.conversations.purge_archives()
                    attest_readiness()
                    scheduler.reconcile_operations()
                except sqlite3.Error:
                    # Requests also sweep and cannot grant work while storage fails.
                    ledger.count("job_store")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", type=Path)
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("init", "serve"):
        p = sub.add_parser(name)
        p.add_argument("--state-dir", type=Path, required=True)
        if name == "serve":
            p.add_argument("--bind", required=True)
            for flag in ("ca", "cert", "key", "openssl"):
                p.add_argument(f"--{flag}", type=Path, required=True)
            p.add_argument("--worker-port", type=int, default=8742)
            p.add_argument("--snapshot-port", type=int, default=8743)
            p.add_argument("--test-loopback", action="store_true")
            p.add_argument("--synthetic-scheduling", action="store_true")
            p.add_argument("--inference-key", type=Path)
            p.add_argument("--sandbox-deployment", type=Path)
            p.add_argument("--art-deployment", type=Path)
            p.add_argument("--specialist-deployment", type=Path)
            p.add_argument("--art-renderer", type=Path)
            p.add_argument("--art-renderer-sha256")
            p.add_argument("--pair-trials", type=Path)
            p.add_argument("--large-rehearsal", action="store_true")
            p.add_argument("--policy-port", type=int)
            p.add_argument("--policy-revision")
            p.add_argument("--policy-long-context", action="store_true")
            p.add_argument("--coding-policy-port", type=int)
            p.add_argument("--coding-policy-revision")
            p.add_argument("--search-gateway-key", type=Path)
            p.add_argument("--search-gateway-port", type=int, default=8748)
            p.add_argument("--search-input-policy-port", type=int)
            p.add_argument("--search-input-policy-revision")
            p.add_argument("--search-fitted-policy-port", type=int)
            p.add_argument("--search-fitted-policy-revision")
            p.add_argument("--research-reader-key", type=Path)
            p.add_argument("--research-reader-port", type=int, default=8751)
            p.add_argument("--research-trial-key", type=Path)
            p.add_argument("--research-trial-port", type=int, default=8752)
            p.add_argument("--search-trial-key", type=Path)
            p.add_argument("--search-trial-port", type=int, default=8750)
            p.add_argument("--chat-bridge-key", type=Path)
            p.add_argument("--chat-bridge-port", type=int)
            p.add_argument("--operations-bridge-key", type=Path)
            p.add_argument("--operations-bridge-port", type=int)
            p.add_argument("--operations-recovery-state", type=Path)
            p.add_argument("--operations-host-keys", type=Path)
            p.add_argument("--operations-release-relay-keys", type=Path)
            p.add_argument("--operations-release-root", type=Path)
            p.add_argument("--operations-release-public-key", type=Path)
            p.add_argument("--operations-release-key-digest")
            p.add_argument("--operations-management-compose", type=Path)
            p.add_argument("--operations-native-release", action="append", default=[])
            p.add_argument("--operations-native-activator", type=Path)
            p.add_argument("--chat-observations", type=Path, default=Path(".fios/observations"))
    sub.add_parser("operations-tariffs-import").add_argument("schedule", type=Path)
    sub.add_parser("status")
    sub.add_parser("model-status")
    trial = sub.add_parser("model-trial")
    trial.add_argument("revision")
    trial.add_argument("slot", choices=("fios-core", *STUDIOS))
    sub.add_parser("model-record").add_argument("report", type=Path)
    sub.add_parser("search-operator-status")
    sub.add_parser("search-operator-disable")
    sub.add_parser("search-operator-enable").add_argument("report", type=Path)
    sub.add_parser("research-operator-status")
    sub.add_parser("research-operator-disable")
    sub.add_parser("research-operator-enable").add_argument("report", type=Path)
    research_arm = sub.add_parser("research-operator-arm")
    research_arm.add_argument("report", type=Path)
    research_arm.add_argument("scope", type=Path)
    search_approve = sub.add_parser("search-operator-approve")
    search_approve.add_argument("receipt")
    search_approve.add_argument("report", type=Path)
    sub.add_parser("project-mode-record").add_argument("report", type=Path)
    sub.add_parser("sandbox-operator-status")
    sub.add_parser("sandbox-operator-decide").add_argument("report", type=Path)
    sub.add_parser("large-model-register").add_argument("manifest", type=Path)
    sub.add_parser("large-model-resources").add_argument("report", type=Path)
    sub.add_parser("large-model-stage").add_argument("report", type=Path)
    sub.add_parser("large-model-suite").add_argument("report", type=Path)
    sub.add_parser("large-rehearsal-close")
    for action in ("large-rehearsal-open", "large-rehearsal-observe", "large-rehearsal-record", "large-policy-check"):
        sub.add_parser(action).add_argument("report", type=Path)
    sub.add_parser("large-review-verdict").add_argument("report", type=Path)
    stage_check = sub.add_parser("large-model-stage-check")
    stage_check.add_argument("candidate")
    stage_check.add_argument("approval", type=int)
    stage_check.add_argument("stage", choices=("probe", "full"))
    for action in ("model-promote", "model-withdraw"):
        p = sub.add_parser(action)
        from .model_catalog import MODEL_ALIASES

        p.add_argument("alias", choices=MODEL_ALIASES)
        p.add_argument("--expected", required=action == "model-withdraw")
        if action == "model-promote":
            p.add_argument("revision")
    for name in ("approve", "rotate", "revoke"):
        p = sub.add_parser(name)
        p.add_argument("node", choices=STUDIOS)
        p.add_argument("--expected", required=name != "approve")
        if name != "revoke":
            p.add_argument("--machine", required=True)
            p.add_argument("--leaf", type=Path, required=True)
    job_protocol.cli(sub)
    for action in ("project-backup", "project-restore-stage"):
        checkpoint_parser = sub.add_parser(action)
        checkpoint_parser.add_argument("--state-dir", required=True, type=Path)
        checkpoint_parser.add_argument("--target", required=True, type=Path)
        if action == "project-backup":
            checkpoint_parser.add_argument("--inference-key", required=True, type=Path)
        else:
            checkpoint_parser.add_argument("--snapshot", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.action == "init":
            Ledger.initialize(args.state_dir)
        elif args.action == "serve":
            serve(args)
        elif args.action in ("job-init", "job-migrate", "job-backup", "job-restore"):
            job_protocol.offline(args)
        elif args.action in ("project-backup", "project-restore-stage"):
            from .project_backup import checkpoint, restore_stage
            if args.action == "project-backup":
                checkpoint(args.state_dir, args.inference_key, args.target)
            else:
                restore_stage(args.state_dir, args.snapshot, args.target)
        else:
            if args.socket is None:
                parser.error("--socket is required")
            data = {"action": args.action}
            if args.action in job_protocol.OPERATOR_FIELDS:
                data.update({key: getattr(args, key) for key in job_protocol.OPERATOR_FIELDS[args.action]
                             if args.action != "operations-submit" or getattr(args, key) is not None})
            elif args.action == "operations-tariffs-import":
                from .enrollment import private_path

                private_path(args.schedule)
                with args.schedule.open("rb") as schedule:
                    raw = schedule.read(ADMIN_LIMIT)
                if len(raw) == ADMIN_LIMIT:
                    raise ValueError("Tariff schedule exceeds its size limit")
                data["entries"] = json.loads(raw)
            elif args.action == "large-model-register":
                with args.manifest.open("rb") as manifest:
                    data["profile"] = json_object(manifest.read(ADMIN_LIMIT))
            elif args.action in ("large-rehearsal-open", "large-rehearsal-observe", "large-rehearsal-record", "large-policy-check"):
                with args.report.open("rb") as report_file:
                    data["report"] = json_object(report_file.read(ADMIN_LIMIT))
            elif args.action == "large-model-suite":
                with args.report.open("rb") as report_file:
                    data["suite"] = json_object(report_file.read(ADMIN_LIMIT))
            elif args.action == "large-review-verdict":
                with args.report.open("rb") as report_file:
                    report = json_object(report_file.read(ADMIN_LIMIT))
                if report.keys() != {"blind", "digest", "verdict"}:
                    raise ValueError("Invalid review verdict")
                data.update(report)
            elif args.action == "large-model-stage-check":
                data.update(candidate=args.candidate, approval=args.approval, stage=args.stage)
            elif args.action == "large-model-stage":
                with args.report.open("rb") as report_file:
                    data["request"] = json_object(report_file.read(ADMIN_LIMIT))
            elif args.action == "large-model-resources":
                with args.report.open("rb") as report_file:
                    report = json_object(report_file.read(ADMIN_LIMIT))
                if report.keys() != {"candidate", "comparable", "budgets", "observations"}:
                    raise ValueError("Invalid resource report")
                data.update(report)
            elif args.action in {"search-operator-approve", "search-operator-enable"}:
                with args.report.open("rb") as report_file:
                    data["report"] = json_object(report_file.read(ADMIN_LIMIT))
                if args.action == "search-operator-approve":
                    data["receipt"] = args.receipt
            elif args.action in {"research-operator-arm", "research-operator-enable"}:
                with args.report.open("rb") as report_file:
                    data["report"] = json_object(report_file.read(ADMIN_LIMIT))
                if args.action == "research-operator-arm":
                    with args.scope.open("rb") as scope_file:
                        data["scope"] = json_object(scope_file.read(ADMIN_LIMIT))
            elif args.action in ("project-mode-record", "sandbox-operator-decide"):
                with args.report.open("rb") as report_file:
                    data["report"] = json_object(report_file.read(ADMIN_LIMIT))
            elif args.action == "model-record":
                with args.report.open("rb") as report_file:
                    report = json_object(report_file.read(ADMIN_LIMIT))
                if report.keys() != {"profile", "evidence"}:
                    raise ValueError("Invalid qualification report")
                data.update(report)
            elif args.action == "model-trial":
                data.update(revision=args.revision, slot=args.slot)
            elif args.action in ("model-promote", "model-withdraw"):
                data.update(alias=args.alias, expected=args.expected)
                if args.action == "model-promote":
                    data["revision"] = args.revision
            elif args.action in ("approve", "rotate", "revoke"):
                data.update(node=args.node, expected=args.expected)
            if args.action in {"approve", "rotate"}:
                with args.leaf.open("rb") as stream:
                    data.update(machine=args.machine, leaf=stream.read(ADMIN_LIMIT).decode("ascii"))
            result = command(args.socket, data)
            print(json.dumps(result))
            if result.get("ok") is not True:
                raise SystemExit(1)
    except OSError as error:
        parser.exit(1, f"Enrollment operation failed (OS error {error.errno})\n")
    except (ValueError, RuntimeError, sqlite3.Error):
        parser.exit(1, "Enrollment operation failed\n")


if __name__ == "__main__":
    main()
