"""Resolve and authorize exact Project code revisions before dispatch."""

from hmac import compare_digest
import json
import re

from agent.code_review import LANGUAGES, REPORT_BYTES

from .enrollment import Rejected
from .job_ledger import encoded, identifier, integer
from .projects import ProjectStore, bounded

PREVIEW_SECONDS = 300
ACTIONS = ("review", "test")
RESERVATION = REPORT_BYTES
TERMINAL = {
    "review": ("complete", "partial", "withheld", "failed", "cancelled", "stale"),
    "test": ("passed", "tests_failed", "no_tests", "timed_out", "cancelled", "stale",
             "infrastructure_failed"),
}
RESULT_STATES = ("complete", "partial", "passed", "tests_failed", "no_tests")
SCHEMA = """
CREATE TABLE IF NOT EXISTS content.project_code_runs (
    job TEXT PRIMARY KEY,
    project TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    incarnation TEXT NOT NULL, action TEXT NOT NULL, intent TEXT NOT NULL,
    configuration TEXT NOT NULL, state TEXT NOT NULL, checked_result TEXT,
    reserved INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS content.project_code_scope ON project_code_runs(project,job);
"""
INTENT = {"project", "source", "source_head", "test", "test_head", "language", "action"}


def validate(intent):
    if not isinstance(intent, dict) or intent.keys() != INTENT or intent["language"] not in LANGUAGES or intent["action"] not in ACTIONS:
        raise Rejected("invalid")
    identifier(intent["project"])
    identifier(intent["source"])
    integer(intent["source_head"], 1, 2**63 - 1)
    if intent["action"] == "test":
        if identifier(intent["test"]) == intent["source"]:
            raise Rejected("invalid")
        integer(intent["test_head"], 1, 2**63 - 1)
    elif intent["test"] is not None or intent["test_head"] is not None:
        raise Rejected("invalid")


def source(db, project, entry, revision):
    row = ProjectStore.entry(db, project, entry)
    if row["kind"] != "source":
        raise Rejected("not_source", 409)
    if row["head"] != revision:
        raise Rejected("source_changed", 409)
    body = db.execute("SELECT body FROM content.project_revisions WHERE id=? AND entry=?",
                      (revision, entry)).fetchone()
    if body is None:
        raise Rejected("source_changed", 409)
    return bounded(body["body"], 16_384)


class CodeAdmission:
    """Bind previews and replay receipts to the existing content transaction."""

    def __init__(self, projects, configuration):
        self.projects = projects
        self.chats = projects.chats
        self.configuration = configuration

    def owned(self, db, owner, intent):
        project = self.projects.owned(db, owner, intent["project"])
        if project["kind"] not in ("coding", "general"):
            raise Rejected("not_coding_project", 409)

    @staticmethod
    def inputs(db, intent):
        scope = intent["project"]
        result = {"source": source(db, scope, intent["source"], intent["source_head"])}
        if intent["action"] == "test":
            result["test"] = source(db, scope, intent["test"], intent["test_head"])
        return result

    def available(self, db, intent):
        config = self.configuration(db, intent["action"], intent["language"])
        if not config:
            raise Rejected("code_unavailable", 503)
        return config

    def signature(self, owner, incarnation, expiry, intent, config):
        return self.projects.fingerprint(["code-preview-v1", owner, incarnation, expiry, intent, config]).hex()

    def preview(self, owner, intent):
        validate(intent)
        with self.chats.transaction(write=False) as db:
            self.owned(db, owner, intent)
            texts = self.inputs(db, intent)
            config = self.available(db, intent)
            incarnation = self.chats.jobs.incarnation(db)
            # Use a single signed integer timestamp so callers cannot alter the expiry.
            expiry = int(self.chats.jobs.wall() * 1000) + PREVIEW_SECONDS * 1000
            proof = self.signature(owner, incarnation, expiry, intent, config)
            return dict(texts, incarnation=incarnation, config=config, expiry=expiry, preview=proof)

    def start(self, owner, intent, incarnation, key, expiry, preview, enqueue):
        from .conversations import valid_key

        validate(intent)
        identifier(incarnation)
        valid_key(key)
        integer(expiry, 1, 2**63 - 1)
        if not isinstance(preview, str) or not re.fullmatch(r"[0-9a-f]{64}", preview):
            raise Rejected("invalid")
        scope = intent["project"]
        fingerprint = self.projects.fingerprint(["code-start-v1", incarnation, expiry, preview, intent])
        with self.chats.transaction() as db:
            self.owned(db, owner, intent)
            if incarnation != self.chats.jobs.incarnation(db):
                raise Rejected("ledger_changed", 409)
            prior = db.execute("SELECT digest,reply FROM content.project_receipts WHERE owner=? AND scope=? AND key=?",
                               (owner, scope, key)).fetchone()
            if prior:
                if not compare_digest(prior["digest"], fingerprint):
                    raise Rejected("conflict", 409)
                return json.loads(prior["reply"])
            config = self.available(db, intent)
            if not compare_digest(preview, self.signature(owner, incarnation, expiry, intent, config)):
                raise Rejected("preview_changed", 409)
            if self.chats.jobs.wall() * 1000 >= expiry:
                raise Rejected("preview_expired", 409)
            texts = self.inputs(db, intent)
            if db.execute("SELECT count(*) FROM content.project_receipts WHERE owner=?",
                          (owner,)).fetchone()[0] >= 10000:
                raise Rejected("quota", 429)
            # The dispatcher inserts its ledger row in this same transaction.
            job = identifier(enqueue(db, intent, config, texts))
            db.execute("INSERT INTO content.project_code_runs VALUES (?,?,?,?,?,?,'queued',NULL,?)",
                       (job, scope, incarnation, intent["action"], encoded(intent), encoded(config), RESERVATION))
            result = {"job": job}
            if self.chats.remaining(db, owner) < 0:
                raise Rejected("quota", 429)
            db.execute("INSERT INTO content.project_receipts VALUES (?,?,?,?,?)",
                       (owner, scope, key, fingerprint, encoded(result)))
            return result


    def claim(self, db, job):
        """Claim only after native lease authorization in the same write transaction."""
        row, texts = self.active(db, job, "queued")
        db.execute("UPDATE content.project_code_runs SET state='running' WHERE job=?", (job,))
        return json.loads(row["intent"]), texts

    def active(self, db, job, state):
        row = db.execute("SELECT * FROM content.project_code_runs WHERE job=? AND state=?",
                         (identifier(job), state)).fetchone()
        if row is None or row["incarnation"] != self.chats.jobs.incarnation(db):
            raise Rejected("code_stale", 409)
        intent = json.loads(row["intent"])
        if row["configuration"] != encoded(self.available(db, intent)):
            raise Rejected("code_stale", 409)
        return row, self.inputs(db, intent)

    def settle(self, db, job, state, checked_result=None):
        """Publish only data already checked under the current worker grant."""
        row, _ = self.active(db, job, "running")
        if (state not in TERMINAL[row["action"]]
                or (state in ("complete", "partial") and not isinstance(checked_result, dict))
                or (checked_result is not None and state not in RESULT_STATES)):
            raise Rejected("invalid")
        body = None if checked_result is None else encoded(checked_result)
        if body is not None and len(body.encode()) > REPORT_BYTES:
            raise Rejected("too_large", 413)
        db.execute("UPDATE content.project_code_runs SET state=?,checked_result=?,reserved=0 WHERE job=?",
                   (state, body, job))

    @staticmethod
    def fence(db, job, state):
        """Discard an active result independently of source or qualification changes."""
        if state not in ("cancelled", "stale", "failed", "infrastructure_failed", "timed_out"):
            raise Rejected("invalid")
        # Unknown and already settled operations are idempotent no-ops.
        review = state in TERMINAL["review"]
        sandbox = state in TERMINAL["test"]
        return db.execute("""UPDATE content.project_code_runs SET state=?,reserved=0
                             WHERE job=? AND state IN ('queued','running')
                             AND ((action='review' AND ?) OR (action='test' AND ?))""",
                          (state, identifier(job), review, sandbox)).rowcount == 1

    def read(self, owner, project, job, incarnation):
        with self.chats.transaction(write=False) as db:
            self.projects.owned(db, owner, project)
            if identifier(incarnation) != self.chats.jobs.incarnation(db):
                raise Rejected("ledger_changed", 409)
            row = db.execute("SELECT * FROM content.project_code_runs WHERE project=? AND job=?",
                             (project, identifier(job))).fetchone()
            if row is None:
                raise Rejected("unknown_job", 404)
            intent = json.loads(row["intent"])
            result = json.loads(row["checked_result"]) if row["checked_result"] is not None else None
            return dict(job=row["job"], action=row["action"], state=row["state"], source_head=intent["source_head"],
                        test_head=intent["test_head"], result=result)

    @staticmethod
    def invalidate(db):
        """Keep settled history after a restore and fence old active requests."""
        db.execute("""UPDATE content.project_code_runs SET state='stale', reserved=0
                      WHERE state IN ('queued','running')""")
