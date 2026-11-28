"""Check and approve a manually reviewed player edition outside the HTTP request."""

from hmac import compare_digest
import json
import secrets
import sqlite3
import time
from threading import Lock, Thread

from .enrollment import Rejected
from .job_ledger import encoded, identifier

SCHEMA = """
CREATE TABLE IF NOT EXISTS content.project_approval_receipts (
    position INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE,
    project TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    entry TEXT NOT NULL REFERENCES project_entries(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL REFERENCES project_revisions(id) ON DELETE CASCADE,
    incarnation TEXT NOT NULL, key TEXT NOT NULL, token TEXT NOT NULL,
    policy TEXT NOT NULL, expires REAL NOT NULL, state TEXT NOT NULL,
    UNIQUE(project,incarnation,key)
);
CREATE UNIQUE INDEX IF NOT EXISTS content.project_pending_edition
    ON project_approval_receipts(entry) WHERE state='pending';
CREATE TABLE IF NOT EXISTS content.project_handout_approvals (
    entry TEXT PRIMARY KEY REFERENCES project_entries(id) ON DELETE CASCADE,
    receipt TEXT NOT NULL REFERENCES project_approval_receipts(id) ON DELETE CASCADE
);
"""

ACTIONS = {
    "handout-candidate": "project entry",
    "handout-preview": "project entry",
    "handout-approve": "project entry preview incarnation key",
    "handout-approval-status": "project incarnation key",
    "handout-download": "project entry preview",
    "handout-withdraw": "project entry preview",
}


def visible(db, project, entry, revision, policy, incarnation, *, expected=None, ancestors=(), visited=None):
    # Traverse only approved revisions. The limit bounds validation even with
    # deeply nested handouts and protects against malformed restored histories.
    if visited is None:
        visited = set()
    if len(ancestors) >= 8 or revision in ancestors or len(visited) >= 128:
        return False
    row = db.execute("""
        SELECT v.source,r.id FROM content.project_entries e
        JOIN content.project_revisions v ON e.head=v.id
        JOIN content.project_handout_approvals a ON a.entry=e.id
        JOIN content.project_approval_receipts r ON r.id=a.receipt
        WHERE e.project=? AND e.id=? AND e.head=? AND r.revision=e.head
          AND r.policy=? AND r.incarnation=? AND r.state='approved'
    """, (project, entry, revision, policy, incarnation)).fetchone()
    if row is None or (expected is not None and row["id"] != expected):
        return None
    marker = (entry, revision, row["id"])
    if marker in visited:
        return row["id"]
    approved = lineage_visible(
        db, project, row["source"], policy, incarnation, ancestors=(*ancestors, revision), visited=visited)
    if approved:
        visited.add(marker)
    return row["id"] if approved else None


def lineage_visible(db, project, source, policy, incarnation, *, ancestors=(), visited=None):
    lineage = json.loads(source) if source else None
    if not isinstance(lineage, dict):
        return True
    if lineage.get("audience") != "player":
        return False
    receipts = lineage.get("approvals", {})
    return all(receipts.get(entry) and visible(db, project, entry, revision, policy, incarnation,
                   expected=receipts[entry], ancestors=ancestors, visited=visited)
               for entry, revision in lineage["revisions"])


class HandoutService:
    def __init__(self, projects, check, policy):
        self.projects = projects
        self.chats = projects.chats
        self.check = check
        self.policy = policy
        self.worker = Lock()
        # Serialize receipt transactions with the approval worker. The policy
        # call does not hold this lock, so reconnects can still read pending.
        self.receipts = Lock()
        # Never replay an unknown checker call after a native restart.
        with self.chats.transaction() as db:
            db.execute("UPDATE content.project_approval_receipts SET state='failed' WHERE state='pending'")

    def edition(self, db, project, entry_id, policy):
        entry = self.projects.entry(db, project, entry_id)
        revision = db.execute("SELECT title,body,source FROM content.project_revisions WHERE id=?",
                              (entry["head"],)).fetchone()
        if not lineage_visible(db, project, revision["source"], policy, self.chats.jobs.incarnation(db)):
            raise Rejected("stale_edition", 409)
        rendering = (revision["title"] + "\n\n" + revision["body"] + "\n").replace("\r\n", "\n")
        token = self.projects.fingerprint([project, entry_id, entry["head"], policy, rendering]).hex()
        return entry["head"], rendering, token

    def receipt(self, row):
        state = row["state"]
        if state == "pending" and row["expires"] <= self.chats.jobs.wall():
            state = "failed"
        return {"id": row["id"], "state": state}

    def handle(self, owner, action, data, policy):
        from .conversations import valid_key

        expected = set(ACTIONS[action].split())
        by_id = action == "handout-approval-status" and data.keys() == {"project", "incarnation", "receipt"}
        if not by_id and data.keys() != expected:
            raise Rejected("invalid")
        project = data["project"]
        write = action in ("handout-approve", "handout-withdraw")
        with self.receipts, self.chats.transaction(write=write) as db:
            self.projects.owned(db, owner, project)
            incarnation = self.chats.jobs.incarnation(db)
            if "incarnation" in data and identifier(data["incarnation"]) != incarnation:
                raise Rejected("ledger_changed", 409)
            if action in ("handout-approve", "handout-approval-status"):
                lookup = "id" if by_id else "key"
                value = identifier(data["receipt"]) if by_id else valid_key(data["key"])
                prior = db.execute("SELECT * FROM content.project_approval_receipts "
                                   f"WHERE project=? AND incarnation=? AND {lookup}=?",
                                   (project, incarnation, value)).fetchone()
                if prior:
                    if action == "handout-approve" and (prior["entry"], prior["token"]) != (
                            data["entry"], data["preview"]):
                        raise Rejected("conflict", 409)
                    return self.receipt(prior)
                if action == "handout-approval-status":
                    raise Rejected("unknown_receipt", 404)
            revision, rendering, token = self.edition(db, project, data["entry"], policy)
            if action == "handout-candidate":
                return {"text": rendering, "preview": token, "incarnation": incarnation}
            if "preview" in data and (not isinstance(data["preview"], str) or data["preview"] != token):
                raise Rejected("stale_edition", 409)
            if action == "handout-approve":
                if policy is None:
                    raise Rejected("publication_unavailable", 503)
                self.expire(db)
                existing = db.execute("SELECT 1 FROM content.project_approval_receipts "
                                      "WHERE entry=? AND state='pending'", (data["entry"],)).fetchone()
                counts = db.execute("SELECT count(*) FROM content.project_approval_receipts WHERE state='pending'").fetchone()[0]
                if existing or counts >= 8:
                    raise Rejected("busy", 429)
                receipt = secrets.token_hex(16)
                db.execute("""INSERT INTO content.project_approval_receipts
                    (id,project,entry,revision,incarnation,key,token,policy,expires,state)
                    VALUES (?,?,?,?,?,?,?,?,?,'pending')""",
                           (receipt, project, data["entry"], revision, incarnation, value, token, policy,
                            self.chats.jobs.wall() + 60))
                if self.chats.remaining(db, owner) < 0:
                    raise Rejected("quota", 429)
                result = {"id": receipt, "state": "pending"}
            elif action == "handout-withdraw":
                db.execute("DELETE FROM content.project_handout_approvals WHERE entry=?", (data["entry"],))
                db.execute("UPDATE content.project_approval_receipts SET state='stale' "
                           "WHERE entry=? AND state='pending'", (data["entry"],))
                return {}
            else:
                if action == "handout-download" and self.projects.entry(db, project, data["entry"])["kind"] != "handout":
                    raise Rejected("unknown_entry", 404)
                approved = db.execute("""
                    SELECT r.token FROM content.project_handout_approvals a
                    JOIN content.project_approval_receipts r ON a.receipt=r.id
                    WHERE a.entry=? AND r.incarnation=? AND r.policy=? AND r.state='approved'
                """, (data["entry"], incarnation, policy)).fetchone()
                if not approved or not compare_digest(token, approved["token"]):
                    raise Rejected("stale_edition", 409)
                return {"text": rendering, "preview": token}
        self.wake()
        return result

    def expire(self, db):
        db.execute("UPDATE content.project_approval_receipts SET state='failed' "
                   "WHERE state='pending' AND expires<=?", (self.chats.jobs.wall(),))

    def wake(self):
        if self.worker.acquire(blocking=False):
            Thread(target=self.run, name="fios-handout-checker", daemon=True).start()

    def run(self):
        try:
            self.drain()
        except sqlite3.Error:
            # Status still reports expiry and a service restart fences pending work.
            return

    def drain(self):
        # Hold the single-worker lock through the empty-queue decision. A later
        # admission can then wake the worker without racing its shutdown.
        released = False
        try:
            while True:
                with self.receipts, self.chats.transaction() as db:
                    self.expire(db)
                    row = db.execute("SELECT * FROM content.project_approval_receipts "
                                     "WHERE state='pending' ORDER BY position LIMIT 1").fetchone()
                    if row is None:
                        self.worker.release()
                        released = True
                        return
                    state = "stale"
                    if self.current(db, row):
                        _, rendering, _ = self.edition(db, row["project"], row["entry"], row["policy"])
                        state = "checking"
                if state == "checking":
                    try:
                        # The publication checker expects an answer and its request.
                        # Keep the exact rendering separate from the review context.
                        payload = encoded({"request": "Review this standalone Project edition for publication.",
                                           "answer": rendering})
                        allowed = self.check("answer", payload, row["policy"])
                        state = "approved" if allowed is True else "denied"
                    except Exception:
                        state = "failed"
                for attempt in range(4):
                    try:
                        self.settle(row, state)
                        break
                    except sqlite3.OperationalError:
                        if attempt == 3:
                            raise
                        time.sleep(0.025 * (attempt + 1))
        finally:
            if not released:
                self.worker.release()

    def settle(self, row, state):
        with self.receipts, self.chats.transaction() as db:
            self.expire(db)
            if not self.current(db, row):
                state = "stale"
            updated = db.execute("UPDATE content.project_approval_receipts SET state=? "
                                 "WHERE id=? AND state='pending'", (state, row["id"]))
            if updated.rowcount and state == "approved":
                db.execute("INSERT OR REPLACE INTO content.project_handout_approvals VALUES (?,?)",
                           (row["entry"], row["id"]))

    def current(self, db, row):
        if row["incarnation"] != self.chats.jobs.incarnation(db) or row["policy"] != self.policy():
            return False
        try:
            _, _, token = self.edition(db, row["project"], row["entry"], row["policy"])
            return compare_digest(token, row["token"])
        except Rejected:
            return False
