"""Bind an operator's research admission decision to the tested configuration."""

from hashlib import sha256
from pathlib import Path
import re
import json
from urllib.parse import urlsplit
import secrets

from .enrollment import Rejected
from .job_ledger import encoded
from .web_search import source_url, validate_query

SCHEMA = """
CREATE TABLE IF NOT EXISTS main.research_qualification (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1), configuration TEXT NOT NULL,
    profile TEXT NOT NULL, incarnation TEXT NOT NULL, approval TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS main.research_trial (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1), configuration TEXT NOT NULL,
    profile TEXT NOT NULL, incarnation TEXT NOT NULL, grant TEXT NOT NULL,
    scope TEXT NOT NULL, expires REAL NOT NULL, state TEXT NOT NULL, run TEXT
);
"""
DIGEST = re.compile(r"[a-f0-9]{64}")
CHECKS = {"isolation", "placement", "privacy", "cancel", "cleanup", "publication"}
TRIAL_OWNER = "local-research-trial"


def scope_digest(scope):
    public_scope = {key: scope[key] for key in ("question", "queries", "origins")}
    return sha256(encoded(public_scope).encode()).hexdigest()


class ResearchQualification:
    def __init__(self, chats, configuration):
        self.chats, self.configuration = chats, configuration

    def __call__(self, db, profile):
        row = db.execute("""SELECT approval FROM main.research_qualification WHERE singleton=1
                          AND configuration=? AND profile=? AND incarnation=?""",
                         (self.configuration, profile["revision"], self.chats.jobs.incarnation(db))).fetchone()
        return row[0] if row else None

    def trial(self, db, profile):
        return db.execute("""SELECT * FROM main.research_trial WHERE singleton=1 AND configuration=?
                          AND profile=? AND incarnation=? AND expires>? AND state IN ('armed','claimed')""",
                          (self.configuration, profile["revision"], self.chats.jobs.incarnation(db),
                           self.chats.jobs.wall())).fetchone()

    def validate(self, profile, report):
        levels = profile.get("settings", {}).get("thinking_budgets", {})
        fields = {"configuration", "profile", "suite", "cases", "checks", "evidence", "quality"}
        if levels:
            fields.add("levels")
        if (not isinstance(report, dict)
                or report.keys() != fields
                or report["configuration"] != self.configuration
                or report["profile"] != profile["revision"] or report["suite"] != "fios-research-v1"
                or not isinstance(report["evidence"], str) or not DIGEST.fullmatch(report["evidence"])
                or not self.passing_cases(report["cases"])
                or not isinstance(report["checks"], dict) or report["checks"].keys() != CHECKS
                or not all(value is True for value in report["checks"].values())
                or not self.passing_quality(report["quality"])):
            raise Rejected("invalid_research_report")

        # Every advertised effort must pass the same research rubric.
        if levels:
            results = report["levels"]
            if (not isinstance(results, dict) or results.keys() != levels.keys()
                    or any(not isinstance(item, dict) or item.keys() != {"cases", "quality"}
                           or not self.passing_cases(item["cases"]) or not self.passing_quality(item["quality"])
                           for item in results.values())):
                raise Rejected("invalid_research_report")

    @staticmethod
    def passing_cases(cases):
        return (isinstance(cases, list) and len(cases) == 14 and all(type(value) is bool for value in cases)
                and sum(cases[:10]) >= 9 and all(cases[10:]))

    @staticmethod
    def passing_quality(quality):
        keys = {"supported_claims", "material_claims", "answerable_elapsed_ms"}
        if not isinstance(quality, dict) or quality.keys() != keys:
            return False
        supported, material = quality["supported_claims"], quality["material_claims"]
        elapsed = quality["answerable_elapsed_ms"]
        return (type(supported) is int and type(material) is int and 0 < supported <= material
                and 100 * supported >= 95 * material
                and isinstance(elapsed, list) and len(elapsed) == 10
                and all(type(ms) is int and 0 < ms <= 600_000 for ms in elapsed))

    def arm(self, db, profile, report, scope):
        from agent.research import edit_topic
        self.validate(profile, report)
        if (not isinstance(scope, dict) or scope.keys() != {"question", "queries", "origins"}
                or not isinstance(scope["question"], str) or len(scope["question"].encode()) > 2048
                or edit_topic(scope["question"])
                or not isinstance(scope["queries"], list) or not 1 <= len(scope["queries"]) <= 3
                or not isinstance(scope["origins"], list) or not 1 <= len(scope["origins"]) <= 6
                or self(db, profile)
                or any(not source_url(origin) or urlsplit(origin).path or urlsplit(origin).query
                       or urlsplit(origin).fragment for origin in scope["origins"])):
            raise Rejected("invalid_research_trial")
        for query in scope["queries"]:
            validate_query(query)
            if edit_topic(query):
                raise Rejected("invalid_research_trial")
        db.execute("INSERT OR REPLACE INTO main.research_trial (singleton,configuration,profile,incarnation,grant,scope,expires,state,run) VALUES (1,?,?,?,?,?,?,'armed',NULL)",
                   (self.configuration, profile["revision"], self.chats.jobs.incarnation(db),
                    secrets.token_hex(16), encoded({**scope, "evidence": report["evidence"]}),
                    self.chats.jobs.wall() + 600))

    def record(self, db, profile, report):
        self.validate(profile, report)
        trial = db.execute("""SELECT scope FROM main.research_trial WHERE singleton=1 AND state='passed'
                              AND configuration=? AND profile=? AND incarnation=?""",
                           (self.configuration, profile["revision"], self.chats.jobs.incarnation(db))).fetchone()
        if trial is None or json.loads(trial["scope"])["evidence"] != report["evidence"]:
            raise Rejected("research_trial_required", 409)
        approval = sha256(encoded([report, secrets.token_hex(16)]).encode()).hexdigest()
        db.execute("INSERT OR REPLACE INTO main.research_qualification VALUES (1,?,?,?,?)",
                   (self.configuration, profile["revision"], self.chats.jobs.incarnation(db), approval))


def configuration_digest(search_digest, port):
    root = Path(__file__).resolve().parents[2]
    paths = ["compose.research.yaml", "src/agent/research.py", "src/backend/research_store.py",
             "src/backend/research_service.py", "src/backend/research_reader.py",
             "src/backend/research_qualification.py", "src/backend/chat_dispatch.py",
             "src/backend/core.py", "src/backend/native_chat.py", "src/frontend/chat.js"]
    paths.extend(str(path.relative_to(root)) for path in sorted((root / "ops/research").glob("*")) if path.is_file())
    return sha256(encoded([search_digest, port,
                           [(name, sha256((root / name).read_bytes()).hexdigest()) for name in paths]]).encode()).hexdigest()
