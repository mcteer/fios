"""Native Project test admission and grant-bound transfer for enrolled Studios."""

import base64
import binascii
from hashlib import sha256
import json

from agent.code_review import LANGUAGES, REPORT_BYTES, ReviewOutputError, findings, instructions_for, merge, messages
from agent.text_policy import require_approved

from .code_qualification import decision, latest, valid_digest
from .code_scanner import scan
from .enrollment import Rejected, STUDIOS
from .job_ledger import encoded, identifier, integer
from .project_code import CodeAdmission, INTENT
from .projects import ProjectStore
from .sandbox_broker import CONSOLE_LIMIT, Console

RESOURCE = "project_test"
REVIEW_RESOURCE = "project_review"
RESOURCES = (RESOURCE, REVIEW_RESOURCE)
PAGE = 1024
TEST_STATES = {"passed", "tests_failed", "no_tests", "timed_out", "infrastructure_failed"}
GRANT = {"job", "generation", "grant", "epoch"}
OPERATIONS = {
    "sandbox-input": GRANT | {"cursor"},
    "sandbox-output": GRANT | {"sequence", "data"},
    "sandbox-finish": GRANT | {"state", "frames"},
    "code-review-finish": GRANT | {"state", "frames", "usage"},
}
ACTIONS = {"code-capabilities", "code-preview", "code-start", "test-start", "code-status", "code-stop", "code-recent"}


class CodeService:
    def __init__(self, scheduler, configuration):
        self.scheduler = scheduler
        self.jobs = scheduler.jobs
        self.store = scheduler.dispatch.conversations
        self.projects = ProjectStore(self.store)
        self.policy = scheduler.dispatch.policy_revision
        base = {"slot", "artifact", "minimum_bytes"}
        if (not isinstance(configuration, dict) or configuration.keys() not in (base, base | {"review"})
                or configuration["slot"] not in STUDIOS or not valid_digest(configuration["artifact"])):
            raise ValueError("Invalid sandbox deployment")
        integer(configuration["minimum_bytes"], 512 * 1024**2, 8 * 1024**3)
        self.placement = {key: configuration[key] for key in base}
        self.profile = sha256(encoded([self.placement, self.policy, "sandbox-v1"]).encode()).hexdigest()
        self.review = configuration.get("review")
        if "review" in configuration and (
                not isinstance(self.review, dict)
                or self.review.keys() != {"model", "scanner"}
                or not valid_digest(self.review["model"])
                or not isinstance(self.review["scanner"], str)
                or not self.review["scanner"].startswith("sha256:")
                or not valid_digest(self.review["scanner"][7:])):
            raise ValueError("Invalid review deployment")
        self.review_profiles = {
            language: sha256(encoded([self.placement["slot"], self.review, self.policy,
                                      "defensive-review-v2", language, instructions_for(language)]).encode()).hexdigest()
            if self.review else None
            for language in LANGUAGES
        }
        self.admission = CodeAdmission(self.projects, self.configuration)
        # A Studio holds one job. Raw console frames live only until their
        # authenticated lease settles or is fenced, never in the ledger.
        self.frames = {}
        self.scan_results = {}
        self.scanning = set()

    def configuration(self, db, action, language):
        profile = self.profile if action == "test" else self.review_profiles.get(language)
        if not profile or language not in LANGUAGES:
            return None
        row = latest(db, self.jobs.incarnation(db), action, language, profile)
        if not row or row["decision"] != "promote":
            return None
        common = dict(profile=profile, qualification=row["sequence"], language=language,
                      policy=self.policy, slot=self.placement["slot"])
        if action == "review":
            model = self.scheduler.catalog.active(db, "coding")
            if (not model or model["revision"] != self.review["model"] or model["policy"] != self.policy
                    or common["slot"] not in model["peaks"]):
                return None
            return dict(common, model=model["revision"], context=model["context"], output=model["output"],
                        minimum_bytes=model["peaks"][common["slot"]])
        return {**self.placement, **common}

    def current(self, db, job, intent):
        action = "test" if intent["resource_class"] == RESOURCE else "review"
        if self.configuration(db, action, intent.get("language")) != intent.get("sandbox"):
            return False
        row = db.execute("""
            SELECT 1 FROM content.project_code_runs r
            JOIN content.project_entries source ON source.project=r.project
              AND source.id=json_extract(r.intent,'$.source')
              AND source.head=json_extract(r.intent,'$.source_head')
            LEFT JOIN content.project_entries tests ON tests.project=r.project
              AND tests.id=json_extract(r.intent,'$.test')
              AND tests.head=json_extract(r.intent,'$.test_head')
            WHERE r.job=? AND r.incarnation=? AND (r.action='review' OR tests.id IS NOT NULL)
        """, (job, self.jobs.incarnation(db))).fetchone()
        return row is not None

    def operator(self, report=None):
        sandbox_checks = {"read_only", "offline", "privilege", "separate_completion", "disk_and_output",
                          "resource_limits", "cancellation", "deadline", "restart", "disposal"}
        review_checks = {"privacy", "publication", "ownership", "isolation", "cleanup",
                         "model_passed_twice", "combined_passed_twice"}
        profiles = {"test": dict.fromkeys(LANGUAGES, self.profile), "review": self.review_profiles}
        with self.scheduler.enrollment.lock, self.store.transaction() as db:
            incarnation = self.jobs.incarnation(db)
            if report is None:
                slot = self.placement["slot"]
                observed = self.scheduler.fresh(slot) or {}
                return {"profiles": profiles, "slot": slot,
                        "worker_ready": {
                            "test": observed.get("sandbox_ready", False)
                                    and observed.get("sandbox_revision") == self.placement["artifact"],
                            "review": bool(self.review and observed.get("review_revision") == self.review["model"]),
                        },
                        "decisions": {action: {language: self.configuration(db, action, language)
                                               for language in LANGUAGES} for action in profiles}}
            if (not isinstance(report, dict) or report.keys() != {
                    "capability", "profile", "language", "verb", "expected", "evidence", "checks"}
                    or report["capability"] not in ("test", "review")
                    or report["language"] not in LANGUAGES):
                raise Rejected("invalid_evidence")
            action = report["capability"]
            profile = profiles[action][report["language"]]
            if profile is None or report["profile"] != profile:
                raise Rejected("invalid_evidence")
            verb, checks, evidence = (report[key] for key in ("verb", "checks", "evidence"))
            if verb in ("pass", "fail"):
                expected_checks = sandbox_checks if action == "test" else review_checks
                if (not isinstance(checks, dict) or checks.keys() != expected_checks
                        or any(type(value) is not bool for value in checks.values())
                        or all(checks.values()) != (verb == "pass") or not valid_digest(evidence)):
                    raise Rejected("invalid_evidence")
                evidence = sha256(encoded(report).encode()).hexdigest()
            elif checks is not None or evidence is not None:
                raise Rejected("invalid_evidence")
            sequence = decision(db, incarnation, action, report["language"], profile,
                                verb, report["expected"], evidence)
        self.scheduler.sweep()
        return {"sequence": sequence}

    def fit(self, db, intent, capacity, slot, *, preparing):
        action = "review" if intent["resource_class"] == REVIEW_RESOURCE else "test"
        current = self.configuration(db, action, intent.get("language"))
        if not current or current != intent.get("sandbox") or slot != current["slot"]:
            return False
        if action == "review":
            return (capacity and capacity["single_capable"] and capacity["pressure"] == "normal"
                    and capacity.get("review_revision") == current["model"]
                    and (not preparing or capacity["available"] >= current["minimum_bytes"]))
        return (capacity and capacity.get("sandbox_revision") == current["artifact"]
                and capacity["pressure"] == "normal"
                and (not preparing or (capacity.get("sandbox_ready") is True
                                       and capacity["available"] >= current["minimum_bytes"])))

    def handle(self, owner, action, data):
        if action == "code-capabilities" and data.keys() == {"project"}:
            with self.store.transaction(write=False) as db:
                self.admission.owned(db, owner, data)
                return {action: [language for language in LANGUAGES if self.configuration(db, action, language)]
                        for action in ("review", "test")}
        if action == "code-recent" and data.keys() == {"project", "entry"}:
            with self.store.transaction(write=False) as db:
                self.admission.owned(db, owner, data)
                self.projects.entry(db, data["project"], data["entry"])
                rows = db.execute("""
                    SELECT r.job,r.action,r.state,json_extract(r.intent,'$.source_head') AS revision
                    FROM content.project_code_runs r JOIN main.jobs j ON j.id=r.job
                    WHERE r.project=? AND json_extract(r.intent,'$.source')=? AND j.owner=?
                    ORDER BY j.position DESC LIMIT 10
                """, (data["project"], data["entry"], owner)).fetchall()
                return {"job": rows[0]["job"] if rows else None, "items": [dict(row) for row in rows],
                        "incarnation": self.jobs.incarnation(db)}
        if action == "code-preview" and data.keys() == INTENT:
            return self.admission.preview(owner, data)
        if action in ("code-start", "test-start") and data.keys() == {"intent", "incarnation", "key", "expiry", "preview"}:
            intent = data["intent"]
            if not isinstance(intent, dict) or intent.get("action") != ("test" if action == "test-start" else "review"):
                raise Rejected("invalid")

            def enqueue(db, request, config, _texts):
                if self.jobs.restoring(db):
                    raise Rejected("restoring", 409)
                is_review = request["action"] == "review"
                assignment = dict(resource_class=REVIEW_RESOURCE if is_review else RESOURCE,
                                  profile=config["profile"], sandbox=config, language=request["language"],
                                  tokens=config["output"] if is_review else 1)
                key = self.projects.fingerprint(["sandbox", request["project"], data["key"]]).hex()
                return self.jobs.enqueue(db, owner, key, encoded(assignment), 120)["id"]

            with self.scheduler.enrollment.lock:
                return self.admission.start(owner, intent, data["incarnation"], data["key"],
                                            data["expiry"], data["preview"], enqueue)
        if action in ("code-status", "code-stop"):
            from .conversations import valid_key

            by_job = data.keys() == {"project", "job", "incarnation"}
            by_key = data.keys() == {"project", "key", "incarnation"}
            if not (by_job or by_key):
                raise Rejected("invalid")
            scope, incarnation = identifier(data["project"]), identifier(data["incarnation"])
            with self.scheduler.enrollment.lock:
                self.scheduler.sweep()
                if by_key:
                    with self.store.transaction(write=False) as db:
                        self.projects.owned(db, owner, scope)
                        if incarnation != self.jobs.incarnation(db):
                            raise Rejected("ledger_changed", 409)
                        row = db.execute("""SELECT reply FROM content.project_receipts
                                            WHERE owner=? AND scope=? AND key=?""",
                                         (owner, scope, valid_key(data["key"]))).fetchone()
                        received = json.loads(row["reply"]).get("job") if row else None
                        if not received:
                            raise Rejected("unknown_job", 404)
                        job = identifier(received)
                else:
                    job = identifier(data["job"])
                if action == "code-stop":
                    self.admission.read(owner, scope, job, incarnation)
                    self.scheduler.cancel(owner, job)
                result = self.admission.read(owner, scope, job, incarnation)
                with self.jobs.transaction(write=False) as db:
                    result["cleanup"] = "pending" if db.execute(
                        "SELECT 1 FROM holds WHERE job=?", (job,)).fetchone() else "confirmed"
                    row = self.jobs.owned(db, owner, job)
                    if result["state"] in ("queued", "running") and row["state"] not in (
                            "queued", "preparing", "running"):
                        state = row["outcome"] if row["state"] == "stopping" else row["state"]
                        result["state"] = "cancelled" if state == "cancelled" else "stale"
                return result
        raise Rejected("invalid")

    def discard(self, job):
        self.frames.pop(job, None)
        self.scan_results.pop(job, None)

    def review_context(self, job, row, texts, authority):
        lock = self.scheduler.enrollment.lock
        with lock:
            if job in self.scan_results:
                return self.scan_results[job]
            if job in self.scanning:
                raise Rejected("scan_pending", 409)
            self.scanning.add(job)
        try:
            config = json.loads(row["intent"])["sandbox"]
            static = scan(self.review["scanner"], config["language"], texts["source"])
            with lock, self.store.transaction(write=False) as db:
                authority(db)
                self.admission.active(db, job, "running")
                self.scan_results[job] = static
            return static
        except ReviewOutputError:
            raise Rejected("static_scan_unavailable", 503) from None
        finally:
            with lock:
                self.scanning.discard(job)

    def transfer(self, operation, slot, session, data, authorize_peer):
        if data.keys() != OPERATIONS[operation]:
            raise Rejected("invalid")
        job = identifier(data["job"])

        def authority(db):
            authorize_peer()
            row = self.scheduler.authorize_slot(db, slot, session, data)
            intent = json.loads(row["intent"])
            if intent["resource_class"] not in RESOURCES or not self.fit(db, intent, self.scheduler.fresh(slot),
                                                                  slot, preparing=False):
                raise Rejected("fenced", 409)
            return row

        lock = self.scheduler.enrollment.lock
        if operation == "sandbox-input":
            with lock, self.store.transaction() as db:
                row = authority(db)
                stage = db.execute("SELECT state FROM content.project_code_runs WHERE job=?", (job,)).fetchone()
                if stage and stage["state"] == "queued":
                    request, texts = self.admission.claim(db, job)
                else:
                    active, texts = self.admission.active(db, job, "running")
                    request = json.loads(active["intent"])
            if request["action"] == "review":
                config = json.loads(row["intent"])["sandbox"]
                static = self.review_context(job, row, texts, authority)
                payload = encoded(dict(operation=job, generation=row["generation"], model=config["model"],
                                       input_limit=config["context"] - config["output"],
                                       output_limit=config["output"],
                                       messages=messages(request["language"], texts["source"], static))).encode()
            else:
                payload = encoded(dict(operation=job, generation=row["generation"],
                                       language=request["language"], **texts)).encode()
            offset = integer(data["cursor"], 0, len(payload) - 1)
            end = min(offset + PAGE, len(payload))
            return {"data": base64.b64encode(payload[offset:end]).decode(),
                    "cursor": end if end < len(payload) else None, "digest": sha256(payload).hexdigest()}

        if operation == "sandbox-output":
            with lock, self.store.transaction(write=False) as db:
                authority(db)
                self.admission.active(db, job, "running")
                sequence = integer(data["sequence"], 0, 15)
                try:
                    part = base64.b64decode(data["data"], validate=True)
                except (ValueError, TypeError, binascii.Error):
                    raise Rejected("invalid") from None
                parts = self.frames.setdefault(job, [])
                if not part or len(part) > PAGE or sequence > len(parts):
                    raise Rejected("invalid")
                if sequence < len(parts):
                    if parts[sequence] != part:
                        raise Rejected("conflict", 409)
                else:
                    parts.append(part)
                return {"accepted": True}

        state = data["state"]
        is_review = operation == "code-review-finish"
        if (not isinstance(state, str) or is_review and state not in ("complete", "partial", "failed")
                or not is_review and state not in TEST_STATES):
            raise Rejected("invalid")
        with lock, self.store.transaction(write=False) as db:
            row = authority(db)
            active, texts = self.admission.active(db, job, "running")
            if (active["action"] == "review") != is_review:
                raise Rejected("invalid")
            config = json.loads(row["intent"])["sandbox"]
            parts = self.frames.get(job, [])
            if integer(data["frames"], 0, CONSOLE_LIMIT // PAGE) != len(parts):
                raise Rejected("frame_gap", 409)
            raw = b"".join(parts)
            static = self.scan_results.get(job) if is_review else None
        result = None
        if is_review and state != "failed":
            if static is None:
                raise Rejected("unreviewed_prompt", 409)
            try:
                model = findings(raw.decode(), texts["source"], "model") if state == "complete" else []
            except (UnicodeError, ReviewOutputError):
                state, model = "partial", []
            result = merge(static, model)
            state = "partial" if state == "partial" or result["partial"] else "complete"
            result["partial"] = state == "partial"
            try:
                require_approved(lambda purpose, content: self.scheduler.dispatch.checker(
                    purpose, content, self.policy), "answer", encoded({
                        "request": "Defensive source review", "source": texts["source"], "answer": result}))
            except Rejected as error:
                state = "withheld" if error.reason == "publication_withheld" else "failed"
                result = None
        elif not is_review and state in ("passed", "tests_failed", "no_tests"):
            console = Console()
            console.append(raw)
            text = console.text()
            # Bound the encoded display envelope as well as the raw stream.
            while len(encoded({"stdout": text}).encode()) > REPORT_BYTES:
                text = text[:len(text) // 2] + "\n[output truncated]"
            result = {"stdout": text}
            try:
                require_approved(lambda purpose, content: self.scheduler.dispatch.checker(
                    purpose, content, self.policy), "answer", encoded({
                        "request": "Display ordinary offline test console output", "answer": text}))
            except Rejected:
                result = None
        with lock, self.store.transaction() as db:
            row = authority(db)
            if raw != b"".join(self.frames.get(job, [])):
                raise Rejected("frame_changed", 409)
            self.admission.settle(db, job, state, result)
            if is_review:
                from .job_ledger import usage_counts

                counts = usage_counts(data["usage"] or {}, config["output"],
                                      input_limit=config["context"] - config["output"])
                db.execute("UPDATE jobs SET usage=? WHERE id=?", (encoded(counts), job))
                if self.scheduler.operations:
                    self.scheduler.operations.record_usage(db, row, counts)
            self.scheduler.stop(db, row, "succeeded" if state in (
                "passed", "tests_failed", "no_tests", "complete", "partial") else "failed", state)
            self.discard(job)
        return {"accepted": True}
