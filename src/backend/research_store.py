"""Private research records, separate from visible chat until publication."""

import hashlib
import hmac
import json
import secrets

from .enrollment import Rejected
from .job_ledger import encoded, identifier
from .search_store import SearchStore

ACTIVE = ("planning", "retrieving", "evaluating", "synthesizing")
ACTIVE_SQL = "('planning','retrieving','evaluating','synthesizing')"
LIMITS = dict(searches=3, reads=6, seconds=600, bytes=262144, tokens=96000)
RESERVE_BYTES = 384 * 1024
SCHEMA = """
CREATE TABLE IF NOT EXISTS content.research_runs (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, conversation TEXT NOT NULL,
    incarnation TEXT NOT NULL, request_key TEXT NOT NULL, digest TEXT NOT NULL,
    parent TEXT, prompt TEXT NOT NULL, revision TEXT NOT NULL, profile TEXT NOT NULL,
    policy TEXT NOT NULL, expires REAL NOT NULL, state TEXT NOT NULL,
    sources TEXT NOT NULL DEFAULT '[]', reason TEXT, searches INTEGER NOT NULL DEFAULT 0,
    reads INTEGER NOT NULL DEFAULT 0, calls INTEGER NOT NULL DEFAULT 0,
    tokens INTEGER NOT NULL DEFAULT 0, turn TEXT,
    UNIQUE(owner,incarnation,request_key)
);
CREATE UNIQUE INDEX IF NOT EXISTS content.research_one_active ON research_runs ((1))
    WHERE state IN ('planning','retrieving','evaluating','synthesizing');
CREATE TABLE IF NOT EXISTS content.research_steps (
    job TEXT PRIMARY KEY, run TEXT NOT NULL, payload TEXT NOT NULL, result TEXT, policy TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS content.research_actions (
    id TEXT PRIMARY KEY, run TEXT NOT NULL, operation TEXT NOT NULL, target_digest TEXT NOT NULL,
    revision TEXT NOT NULL, state TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS content.research_frames (
    job TEXT NOT NULL REFERENCES research_steps(job), seq INTEGER NOT NULL, data BLOB NOT NULL,
    PRIMARY KEY(job,seq)
);
CREATE TABLE IF NOT EXISTS content.research_sources (
    job TEXT PRIMARY KEY, sources TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS main.research_debits (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, run TEXT NOT NULL, dispatched REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS main.research_debit_time ON research_debits(dispatched);
"""


class ResearchStore:
    def __init__(self, chats):
        self.chats = chats

    def prior(self, db, owner, data):
        self.chats.owned(db, owner, data["id"])
        if identifier(data["incarnation"]) != self.chats.jobs.incarnation(db):
            raise Rejected("ledger_changed", 409)
        digest = hmac.new(self.chats.key, encoded(data).encode(), hashlib.sha256).hexdigest()
        row = db.execute("""SELECT * FROM content.research_runs WHERE owner=? AND incarnation=?
                            AND request_key=?""", (owner, data["incarnation"], data["key"])).fetchone()
        if row and not hmac.compare_digest(row["digest"], digest):
            raise Rejected("conflict", 409)
        return row, digest

    def create(self, db, owner, data, digest, profile):
        SearchStore.check_parent(db, data["id"], data["parent"])
        if db.execute(f"SELECT 1 FROM content.research_runs WHERE state IN {ACTIVE_SQL}").fetchone():
            raise Rejected("research_busy", 429)
        if self.chats.remaining(db, owner) < RESERVE_BYTES:
            raise Rejected("quota", 429)
        # Terminal rows retain only small opaque replay fences and are bounded.
        if db.execute("SELECT count(*) FROM content.research_runs WHERE owner=?", (owner,)).fetchone()[0] >= 10000:
            raise Rejected("quota", 429)
        run = secrets.token_hex(16)
        db.execute("""INSERT INTO content.research_runs
            (id,owner,conversation,incarnation,request_key,digest,parent,prompt,revision,profile,policy,expires,state)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,'planning')""",
                   (run, owner, data["id"], data["incarnation"], data["key"], digest,
                    data["parent"], data["prompt"], data["revision"], profile["revision"],
                    profile["policy"], self.chats.jobs.wall() + LIMITS["seconds"]))
        return self.by_id(db, run)

    @staticmethod
    def by_id(db, run):
        return db.execute("SELECT * FROM content.research_runs WHERE id=?", (run,)).fetchone()

    def owned(self, db, owner, conversation, key):
        self.chats.owned(db, owner, conversation)
        if key is None:
            return db.execute(f"""SELECT * FROM content.research_runs
                              WHERE owner=? AND conversation=? AND state IN {ACTIVE_SQL}""",
                              (owner, conversation)).fetchone()
        row = db.execute("""SELECT * FROM content.research_runs WHERE owner=? AND conversation=?
                            AND request_key=? AND incarnation=?""",
                         (owner, conversation, key, self.chats.jobs.incarnation(db))).fetchone()
        if row is None:
            raise Rejected("unknown_research", 404)
        return row

    def view(self, row, policy):
        if row is None:
            return {"state": "idle"}
        sources = []
        if row["state"] in ACTIVE:
            for source in json.loads(row["sources"]):
                sources.append(dict(id=source["id"], state=source["state"],
                                    title=(source["title"] if source.get("checked") and row["policy"] == policy
                                           else "Source " + source["id"][1:])))
        return dict(id=row["id"], key=row["request_key"], state=row["state"], reason=row["reason"],
                    sources=sources, turn=row["turn"],
                    remaining=dict(searches=LIMITS["searches"] - row["searches"],
                                   reads=LIMITS["reads"] - row["reads"],
                                   seconds=max(0, int(row["expires"] - self.chats.jobs.wall()))))

    @staticmethod
    def settle(db, run, state, reason=None, turn=None):
        db.execute("""UPDATE content.research_runs SET state=?,reason=?,turn=?,prompt='',sources='[]'
                      WHERE id=?""", (state, reason, turn, run))
        db.execute("DELETE FROM content.research_frames WHERE job IN "
                   "(SELECT job FROM content.research_steps WHERE run=?)", (run,))
        db.execute("DELETE FROM content.research_steps WHERE run=?", (run,))
        db.execute("DELETE FROM content.research_actions WHERE run=?", (run,))

    @classmethod
    def invalidate(cls, db):
        rows = db.execute(f"SELECT id,state FROM content.research_runs WHERE state IN {ACTIVE_SQL}").fetchall()
        for row in rows:
            state = "indeterminate" if row["state"] == "retrieving" else "unavailable"
            cls.settle(db, row["id"], state, "research_interrupted")
