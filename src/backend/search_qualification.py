"""Operator-controlled admission for a pinned search configuration."""

from hashlib import sha256
from pathlib import Path
import re

from agent.search_prompt import search_instructions

from .enrollment import Rejected
from .job_ledger import encoded, identifier

SUITE = "fios-web-search-v1"
WORKFLOW = sha256(search_instructions(2).encode()).hexdigest()
SCHEMA = """
CREATE TABLE IF NOT EXISTS main.search_qualifications (
    profile TEXT PRIMARY KEY, incarnation TEXT NOT NULL, configuration TEXT NOT NULL,
    workflow TEXT NOT NULL, policy TEXT NOT NULL, trial TEXT NOT NULL, report TEXT NOT NULL
);
"""
CHECKS = {"delivery", "privacy", "cancel", "publication", "placement"}
DIGEST = re.compile("[0-9a-f]{64}")


class SearchQualification:
    def __init__(self, conversations, destination):
        self.chats, self.destination = conversations, destination

    def __call__(self, db, profile, destination):
        if destination != self.destination:
            return False
        return db.execute("""SELECT 1 FROM main.search_qualifications
                             WHERE profile=? AND incarnation=? AND configuration=? AND workflow=?
                             AND policy=?""",
                          (profile["revision"], self.chats.jobs.incarnation(db), destination,
                           WORKFLOW, profile["policy"])).fetchone() is not None

    def record(self, db, report):
        fields = {"profile", "policy", "configuration", "workflow", "trial", "suite", "cases", "checks"}
        if (not isinstance(report, dict) or report.keys() != fields
                or any(not isinstance(report[key], str) or not DIGEST.fullmatch(report[key])
                       for key in ("profile", "policy", "configuration", "workflow"))
                or report["workflow"] != WORKFLOW or report["suite"] != SUITE
                or report["configuration"] != self.destination or not passing(report)):
            raise Rejected("invalid_search_report")
        trial = db.execute("""SELECT t.configuration FROM main.search_trials t
                              WHERE t.receipt=? AND t.state='passed' AND t.incarnation=?""",
                           (identifier(report["trial"]), self.chats.jobs.incarnation(db))).fetchone()
        profile = self.chats.catalog.qualified(db, report["profile"], False)
        if not profile or profile["policy"] != report["policy"] or not trial or trial[0] != self.destination:
            raise Rejected("search_unqualified", 409)
        db.execute("""INSERT OR REPLACE INTO main.search_qualifications
                      VALUES (?,?,?,?,?,?,?)""",
                   (report["profile"], self.chats.jobs.incarnation(db), self.destination, WORKFLOW,
                    report["policy"], report["trial"], sha256(encoded(report).encode()).hexdigest()))


def passing(report):
    checks, cases = report["checks"], report["cases"]
    return (isinstance(checks, dict) and checks.keys() == CHECKS
            and all(value is True for value in checks.values())
            and isinstance(cases, list) and len(cases) == 14
            and all(type(value) is bool for value in cases)
            and sum(cases[:10]) >= 9 and all(cases[10:]))


def deployment_digest(input_policy_revision=None, fitted_policy_revision=None):
    root = Path(__file__).resolve().parents[2]
    paths = ("compose.search.yaml", "ops/search/settings.yml", "ops/search/gateway.py",
             "src/backend/search_store.py", "src/backend/search_service.py", "src/backend/web_search.py",
             "src/backend/chat_dispatch.py", "src/backend/conversations.py", "src/backend/native_chat.py",
             "src/backend/enroll.py", "src/backend/search_qualification.py",
             "src/agent/search_prompt.py", "src/agent/inference.py", "src/agent/inference_worker.py",
             "src/agent/native_runtime.py", "src/frontend/chat.js")
    digest = sha256()
    for name in paths:
        digest.update(name.encode() + b"\0")
        digest.update(sha256((root / name).read_bytes()).digest())
    for name, revision in ((b"search-input-policy", input_policy_revision),
                           (b"search-fitted-policy", fitted_policy_revision)):
        if revision is not None:
            if not isinstance(revision, str) or not DIGEST.fullmatch(revision):
                raise ValueError("Expected a pinned search policy revision")
            digest.update(name + b"\0" + bytes.fromhex(revision))
    return digest.hexdigest()
