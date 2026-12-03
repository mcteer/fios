"""Validate operator and worker messages at the native service boundary."""

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path

from .enrollment import Ledger, Rejected, private_path
from .job_ledger import JobLedger, identifier, integer
from .operations import RELEASE_VERBS
from . import post_training

WORKER_FIELDS = {
    "capacity": {"sequence", "sampled_at", "available_bytes", "resident_revision"},
    "poll": set(),
    "services": {"sequence", "report"},
    "ready": {"job", "generation", "grant", "epoch"},
    "renew": {"job", "generation", "grant", "epoch"},
    "cleaned": {"challenge", "sequence", "disposition"},
}
WORKER_FIELDS["finish"] = WORKER_FIELDS["ready"] | {"result"}
WORKER_FIELDS["review-append"] = WORKER_FIELDS["ready"] | {"sequence", "data"}
WORKER_ROUTES = {f"/v1/jobs/{action}": action for action in WORKER_FIELDS}
OWNER = "local-operator"
TRIAL_OWNER = "local-pair-trial"
OPERATOR_FIELDS = {
    "operations-status": (),
    "operations-releases": (),
    "operations-submit": ("incarnation", "key", "host", "generation", "verb", "revision", "previous", "service"),
    "operations-get": ("operation",),
    "job-context": (),
    "training-submit": ("incarnation", "trial", "slot", "seconds", "headroom"),
    "training-status": ("job",),
    "training-cancel": ("job",),
    "specialist-status": (),
    "specialist-decide": ("evidence", "verb", "expected"),
    "specialist-withdraw-source": ("source",),
    "job-submit": ("incarnation", "key", "profile", "tokens", "deadline"),
    "job-get": ("job",),
    "job-list": ("cursor",),
    "job-events": ("job", "cursor"),
    "job-cancel": ("job",),
    "pair-trial-submit": ("incarnation", "key", "candidate", "recipe"),
    "large-review-page": ("blind", "cursor"),
    "large-trial-submit": ("incarnation", "key", "candidate", "recipe", "approval"),
    "pair-trial-inspect": ("job",),
    "pair-trial-cancel": ("job",),
}


@contextmanager
def service_lock(directory, filename="service.lock"):
    """Serialize processes opening the same private service lock."""
    private_path(directory, directory=True)
    descriptor = os.open(directory / filename,
                         os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        private_path(directory / filename)
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(descriptor)


def offline(args):
    directory = args.state_dir.absolute()
    # Confirm this is an existing private enrollment state directory.
    Ledger(directory)
    with service_lock(directory):
        path = directory / "jobs.sqlite"
        if args.action == "job-init":
            JobLedger.initialize(path)
        elif args.action == "job-migrate":
            JobLedger(path).migrate()
        elif args.action == "job-backup":
            JobLedger(path).backup(args.target)
        else:
            JobLedger(path).restore(args.snapshot)


def cli(sub):
    for name in ("job-init", "job-migrate", "job-backup", "job-restore"):
        parser = sub.add_parser(name)
        parser.add_argument("--state-dir", type=Path, required=True)
        if name == "job-backup":
            parser.add_argument("--target", type=Path, required=True)
        if name == "job-restore":
            parser.add_argument("--snapshot", type=Path, required=True)

    for name, fields in OPERATOR_FIELDS.items():
        parser = sub.add_parser(name)
        for field in fields:
            if field == "cursor":
                parser.add_argument("--cursor", type=int, default=0)
            elif name == "operations-submit" and field in ("revision", "previous", "service"):
                parser.add_argument(f"--{field}")
            elif field == "job":
                parser.add_argument("job")
            else:
                parser.add_argument(f"--{field}", required=True,
                                    type=int if field in ("tokens", "deadline", "approval", "generation", "seconds", "headroom", "expected") else str)


def operations_report(scheduler, data):
    operations = scheduler.operations
    if operations is None:
        raise Rejected("operations_unavailable", 503)
    report = data["report"]
    fields = data.keys() - {"action", "report"}
    if report == "maintenance" and not fields:
        return operations.maintenance("admin")
    if report == "host-history" and fields == {"period"}:
        return operations.host_history("admin", data["period"])
    if report == "usage-report" and fields == {"period", "group"}:
        return operations.usage_report("admin", data["period"], data["group"])
    raise Rejected("invalid")


def operator(scheduler, action, data):
    if scheduler is None:
        raise Rejected("scheduling_unavailable", 503)
    # These are read-only views on the existing authenticated status action.
    if action == "operations-status" and "report" in data:
        return operations_report(scheduler, data)
    fields = OPERATOR_FIELDS[action]
    required = {"action", *fields}
    if action == "operations-submit":
        verb = data.get("verb")
        if verb not in ("unload", *RELEASE_VERBS):
            required.remove("revision")
        if verb not in RELEASE_VERBS:
            required.remove("previous")
        if verb != "retry-dependency":
            required.remove("service")
    if data.keys() != required and not ("cursor" in required and data.keys() == required - {"cursor"}):
        raise Rejected("invalid")
    if action.startswith("operations-"):
        if scheduler.operations is None:
            raise Rejected("operations_unavailable", 503)
        if action == "operations-status":
            return scheduler.operations_status()
        if action == "operations-releases":
            return {"releases": scheduler.releases.options if scheduler.releases else [],
                    "studio_hosts": sorted(scheduler.release_keys)}
        if action == "operations-get":
            return scheduler.operations.lookup("admin", data["operation"])
        return scheduler.operate("admin", OWNER, {key: data[key] for key in fields if key in data})
    if action.startswith("specialist-"):
        if scheduler.specialists is None:
            raise Rejected("specialist_unavailable", 503)
        result = scheduler.specialists.operator(action, data)
        scheduler.sweep()
        return result
    scheduler.sweep()
    jobs = scheduler.jobs
    if action == "large-review-page":
        with scheduler.enrollment.lock, jobs.transaction(write=False) as db:
            return scheduler.reviews.page(db, data["blind"], data.get("cursor", 0))
    if action == "job-context":
        return {"incarnation": jobs.context()}
    if action in ("pair-trial-submit", "large-trial-submit"):
        if action == "large-trial-submit":
            integer(data["approval"], 1, 2**63 - 1)
        return {"job": scheduler.submit_trial(TRIAL_OWNER, data)}
    if action == "job-submit":
        return {"job": jobs.submit(OWNER, {key: data[key] for key in fields})}
    if action == "job-list":
        # A page of full job views fits within the existing Unix response bound.
        return {"jobs": scheduler.describe(OWNER, after=integer(data.get("cursor", 0), 0, 2**63 - 1))}
    if action == "training-submit":
        return {"job": post_training.submit(scheduler, data)}
    job = identifier(data["job"])
    if action == "training-status":
        with jobs.transaction(write=False) as db:
            row = jobs.owned(db, post_training.OWNER, job)
            result = jobs.view(db, row)
            result["candidates"] = {slot: receipt["training_candidate"]
                                    for slot, receipt in json.loads(row["receipts"]).items()
                                    if (row["state"] == "succeeded" and "training_candidate" in receipt
                                        and result["intent"].get("incarnation") == jobs.incarnation(db))}
        return {"job": result}
    if action == "training-cancel":
        return {"job": scheduler.cancel(post_training.OWNER, job)}
    if action == "pair-trial-inspect":
        return {"job": scheduler.describe(TRIAL_OWNER, job=job, diagnostics=True)[0]}
    if action == "pair-trial-cancel":
        return {"job": scheduler.cancel(TRIAL_OWNER, job)}
    if action == "job-get":
        return {"job": scheduler.describe(OWNER, job=job)[0]}
    if action == "job-events":
        return {"events": jobs.events(OWNER, job, integer(data.get("cursor", 0), 0, 2**63 - 1))}
    return {"job": scheduler.cancel(OWNER, job)}


def local(scheduler, operation, data):
    if operation == "session" and not data:
        return {"session": scheduler.open_local_session()}
    return worker_operation(scheduler, operation, "fios-core", data, local_peer=True)


def worker(scheduler, route, node, pin, data):
    operation = WORKER_ROUTES[route]
    with scheduler.enrollment.lock:
        scheduler.enrollment.authorize(node, pin, "inference" if operation == "review-append" else "scheduling")
        return worker_operation(scheduler, operation, node, data)


def worker_operation(scheduler, operation, node, data, *, local_peer=False):
    if operation not in WORKER_FIELDS:
        raise Rejected("invalid")
    required = WORKER_FIELDS[operation] | {"version", "node", "session"}
    if operation == "capacity" and scheduler.catalog is not None:
        required |= {"pressure"}
        if local_peer:
            required |= {"memory_bytes"}
    if operation == "capacity" and not local_peer and "sandbox_revision" in data:
        required.update(("sandbox_revision", "sandbox_ready"))
    if operation == "capacity" and not local_peer and "review_revision" in data:
        required.add("review_revision")
    if operation == "capacity" and not local_peer:
        required.update(data.keys() & {"narrator_revision", "specialist_art_revision"})
    if operation == "capacity" and not local_peer and "training_revision" in data:
        required.update(("training_revision", "pressure"))
        if "single_capable" in data:
            required.add("single_capable")
    if operation == "capacity" and not local_peer and "art_revision" in data:
        required.add("art_revision")
    version = data.get("version")
    pair_capable = type(version) is int and version in (2, 3, 5, 6) and not local_peer and scheduler.catalog is not None
    large_capable = pair_capable and version in (3, 6)
    research_capable = (type(version) is int and version in (4, 5, 6) and not local_peer
                        and scheduler.catalog is not None)
    if operation == "review-append" and not large_capable:
        raise Rejected("protocol_version", 409)
    if operation == "capacity" and large_capable:
        required |= {"large_revision", "single_capable"}
    if operation == "capacity" and research_capable:
        required |= {"research_revision", "single_capable"}
    fields = data.keys()
    if operation == "services":
        fields = fields - {"receipt", "release_receipt"}
    if operation == "finish":
        fields -= {"resident", "training_candidate", "training_base", "training_lineage"}
        fields = fields - ({"usage", "transport_evidence", "trial_measurement", "failure"} if pair_capable else {"usage", "failure"})
        if large_capable:
            fields -= {"phase_observation", "review_output"}
    if (fields != required or (not (pair_capable or research_capable) and (type(version) is not int or version != 1))
            or data["node"] != node):
        raise Rejected("invalid")
    session = identifier(data["session"])
    with scheduler.enrollment.lock:
        if session != scheduler.session(node):
            raise Rejected("session", 409)
        scheduler.sweep()
        if operation == "capacity":
            if local_peer:
                return scheduler.local_capacity(session, {key: data[key] for key in
                                                required - {"version", "node", "session"}})
            return scheduler.set_capacity(node, session, data)
        if operation == "services":
            if local_peer:
                raise Rejected("forbidden", 403)
            return scheduler.record_services(node, session, data["sequence"], data["report"],
                                             data.get("receipt"), data.get("release_receipt"))
        dispatch = getattr(scheduler, "dispatch", None)
        transaction = (dispatch.conversations.transaction if dispatch is not None
                       and (scheduler.art_service is not None or scheduler.code is not None or operation == "finish"
                            or (pair_capable and operation == "poll"))
                       else scheduler.jobs.transaction)
        with transaction() as db:
            if operation == "poll":
                return scheduler.poll(db, node, session, pair_capable=pair_capable,
                                      large_capable=large_capable, research_capable=research_capable)
            if operation != "cleaned":
                return scheduler.assignment(db, operation, node, session, data, pair_capable=pair_capable,
                                            large_capable=large_capable, research_capable=research_capable)
            response = scheduler.cleanup(db, node, session, data)
        # A lost response can be acknowledged again only after durable release.
        if "clean_ack" in response:
            scheduler.cleaned[node] = response["clean_ack"]
            scheduler.challenges.pop(node, None)
            scheduler.capacity[node]["idle"] = scheduler.clock()
        return {}
