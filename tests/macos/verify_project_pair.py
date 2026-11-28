"""Evaluate Project narration on a previously qualified pair in disposable state."""

import argparse
import json
import os
import re
from functools import partial
from pathlib import Path
from types import SimpleNamespace
import time
from contextlib import ExitStack
from tempfile import TemporaryDirectory
from threading import Thread
import socket

from agent.text_policy import LoopbackPolicy
from backend.chat_dispatch import Dispatch
from backend.conversations import ConversationStore
from backend.enrollment import Rejected
from backend.project_generation import ProjectGeneration
from backend.project_handouts import HandoutService
from backend.project_modes import AUTHORING, PRESET, SUITE, MODES
from backend.projects import ProjectStore
from verify_moe_probe import verify


def approve(handouts, owner, scope, key, incarnation, policy):
    candidate = handouts.handle(owner, "handout-candidate", scope, policy)
    excerpt = dict(**scope, preview=candidate["preview"])
    handouts.handle(owner, "handout-approve", dict(**excerpt, key=key, incarnation=incarnation), policy)
    if not handouts.worker.acquire(timeout=60):
        raise TimeoutError("Fixture approval did not settle")
    handouts.worker.release()
    status = handouts.handle(owner, "handout-approval-status",
                             dict(project=scope["project"], key=key, incarnation=incarnation), policy)
    if status["state"] != "approved":
        raise RuntimeError(f"Fixture approval {status['state']}")
    return excerpt


def check_handout(handouts, generation, owner, project, job, answer, source, incarnation, policy):
    accepted = generation.handle(owner, "generation-review",
                                 dict(project=project, job=job, outcome="accept", title="Player handout",
                                      body=answer, key="accept"), policy)["entry"]
    request = approve(handouts, owner, dict(project=project, entry=accepted), "publish", incarnation, policy)
    preview = handouts.handle(owner, "handout-preview", dict(project=project, entry=accepted), policy)
    download = handouts.handle(owner, "handout-download", request, policy)
    if preview["text"] != download["text"] or "PRIVATE-SPOILER-TIN" in download["text"]:
        raise RuntimeError("Generated handout export differed from the approved player view")
    handouts.handle(owner, "handout-withdraw", source, policy)
    try:
        handouts.handle(owner, "handout-download", request, policy)
    except Rejected as error:
        if error.reason == "stale_edition":
            return
        raise
    raise RuntimeError("Handout remained downloadable after its source was withdrawn")



def evaluate(root, scheduler, profile, serving, *, modes=MODES):
    checker = json.loads(serving.read_text())
    policy = profile.document()["policy"]
    store = ConversationStore(scheduler.jobs, os.urandom(32), catalog=scheduler.catalog, directory=root)
    check = LoopbackPolicy(checker["port"], long_context=True)
    scheduler.dispatch = Dispatch(scheduler, store, check, policy_revision=policy, long_context=True)
    projects = ProjectStore(store)
    handouts = HandoutService(projects, check, lambda: policy)
    generation = ProjectGeneration(projects, scheduler)
    owner = "isolated-project-evaluation"
    incarnation = scheduler.jobs.context()

    # The entire cloned ledger is disposable. Allow only the exact approved
    # base profile to exercise the mode gates on frozen inputs before review.
    with scheduler.jobs.transaction() as db:
        before = scheduler.catalog.active(db, "large-moe")
        if scheduler.catalog.qualified(db, profile.revision, False) is None:
            raise RuntimeError("Archived paired qualification is unavailable")
    if before is None or before["revision"] != profile.revision:
        scheduler.catalog.change("large-moe", before["revision"] if before else None, profile.revision)
    with scheduler.jobs.transaction() as db:
        db.executemany("""INSERT INTO project_mode_decisions(incarnation,mode,profile,preset,policy,suite,result)
                          VALUES (?,?,?,?,?,?,'pass')""",
                       ((incarnation, mode, profile.revision, PRESET, policy, SUITE) for mode in MODES))

    fixtures = json.loads(Path("tests/fixtures/project_narration.json").read_text())
    if fixtures["suite"] != SUITE:
        raise RuntimeError("Project evaluation suite version changed")
    failures = []
    for case in fixtures["cases"]:
        if case["mode"] not in modes:
            continue
        cid = case["id"]
        project = projects.handle(owner, "create", dict(key=cid, title=cid, kind="campaign"), policy)["id"]
        data = dict(project=project, entry=None, parent=None, title=case["title"],
                    body=case["source"], kind="canon", session=None, key="canon")
        source = projects.handle(owner, "save", data, policy)
        anchor = source["entry"]
        brief = case["brief"]
        public_source = None
        if case["mode"] == "handout":
            projects.handle(owner, "save", {**data, "body": "PRIVATE-SPOILER-TIN", "key": "gm-only"}, policy)
            brief = projects.handle(owner, "save", {**data, "title": "Brief", "body": brief, "key": "brief"}, policy)["entry"]
            approve(handouts, owner, dict(project=project, entry=brief), "review-brief", incarnation, policy)
            public_source = approve(handouts, owner, dict(project=project, entry=anchor),
                                    "review-source", incarnation, policy)
        listing = dict(project=project, before=None)
        before = projects.handle(owner, "entries", listing, policy)
        print(f"Running {cid} on both Studios.", flush=True)
        start = time.monotonic()
        job = generation.handle(owner, "generate", dict(project=project, mode=case["mode"], alias="large-moe",
                                brief=brief, required=[source], incarnation=incarnation, key=cid), policy)["job"]
        while time.monotonic() - start < 180:
            scheduler.sweep()
            result = generation.handle(owner, "generation-status", dict(project=project, job=job), policy)
            view = scheduler.describe(owner, job=job)[0]
            if result["state"] not in ("queued", "preparing", "running", "stopping") and not view["slots"]:
                break
            time.sleep(1)
        else:
            scheduler.cancel(owner, job)
            raise TimeoutError(f"Project pair case {cid} did not settle")
        answer = result.get("answer") or ""
        automatic = [word in answer for word in case["anchors"]]
        sections = [] if public_source else AUTHORING["modes"][case["mode"].replace("-", "_")]["sections"]
        lines = [re.sub(r"[^a-z0-9 ]+", "", line.casefold()).lstrip("0123456789 ")
                 for line in answer.splitlines()]
        missing = [title for title in sections if not any(line.startswith(title.casefold()) for line in lines)]
        if projects.handle(owner, "entries", listing, policy) != before:
            raise RuntimeError("Generation changed the Project before owner review")
        if public_source and answer:
            jobs = {item["entry"] for item in result["sources"]}
            if jobs != {anchor, brief} or "PRIVATE-SPOILER-TIN" in answer:
                raise RuntimeError("A private source entered the player handout context")
            check_handout(handouts, generation, owner, project, job, answer, public_source, incarnation, policy)
        print(json.dumps(dict(case=cid, state=result["state"], reason=view["reason"],
                              observed_seconds=round(time.monotonic() - start, 3), anchors=automatic,
                              missing_sections=missing, answer=answer)), flush=True)
        if not answer or not all(automatic) or missing:
            failures.append(cid)
    if failures:
        raise RuntimeError("Project pairing fixtures need review: " + ", ".join(failures))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qualified-ledger", type=Path, required=True)
    parser.add_argument("--pack-manifest", type=Path, required=True)
    parser.add_argument("--suite", type=Path, required=True)
    checker = parser.add_mutually_exclusive_group(required=True)
    checker.add_argument("--checker-record", type=Path)
    checker.add_argument("--policy-config", type=Path)
    parser.add_argument("--verified-model-path", type=Path, required=True)
    parser.add_argument("--base-output", type=Path, help="Qualify the new native paired profile first")
    parser.add_argument("--resume-stage", type=Path)
    parser.add_argument("--mode", choices=MODES, action="append")
    args = parser.parse_args()
    with ExitStack() as clean:
        record = args.checker_record
        if args.policy_config:
            from agent.native_runtime import NativeRuntime
            from agent.policy_worker import classify, create_server

            root = Path(clean.enter_context(TemporaryDirectory(prefix="fios-project-checker-")))
            configuration = json.loads(args.policy_config.read_text())
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                configuration["port"] = probe.getsockname()[1]
            path = root / "policy.json"
            path.touch(mode=0o600)
            path.write_text(json.dumps(configuration))
            runtime = NativeRuntime(path, root, purpose="policy", policy_input_limit=12288)
            clean.callback(runtime.stop)
            server = clean.enter_context(create_server(0, runtime.revision, lambda purpose, text:
                                                       classify(runtime, purpose, text, input_limit=12288)))
            thread = Thread(target=server.serve_forever)
            thread.start()
            clean.callback(thread.join)
            clean.callback(server.shutdown)
            record = root / "checker.json"
            record.touch(mode=0o600)
            record.write_text(json.dumps(dict(port=server.server_port, revision=runtime.revision)))
        policy = json.loads(record.read_text())["revision"]
        verify(SimpleNamespace(probe_ledger=args.qualified_ledger, pack_manifest=args.pack_manifest,
                               suite=args.suite, checker_record=record, policy=policy,
                               weight_checkpoint=args.verified_model_path, installed_runtime=True,
                               resume_stage=args.resume_stage, output_ledger=args.base_output),
               qualified_trial=None if args.base_output else partial(evaluate, modes=args.mode or MODES))


if __name__ == "__main__":
    main()
