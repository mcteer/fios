"""Durable, owner-scoped search consent and outbound usage."""

from datetime import datetime, timezone
import hashlib
import hmac
import json
import re
import secrets

from .enrollment import Rejected
from .job_ledger import encoded, identifier

SCHEMA = """
CREATE TABLE IF NOT EXISTS content.search_attempts (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL,
    conversation TEXT NOT NULL REFERENCES conversations(id),
    incarnation TEXT NOT NULL, request_key TEXT NOT NULL,
    digest TEXT NOT NULL, parent TEXT, alias TEXT NOT NULL,
    prompt TEXT NOT NULL, query TEXT NOT NULL, destination TEXT NOT NULL,
    profile TEXT NOT NULL, expires REAL NOT NULL, state TEXT NOT NULL,
    UNIQUE(owner, incarnation, request_key)
);
CREATE INDEX IF NOT EXISTS content.search_scope ON search_attempts(owner, state, expires);
CREATE TABLE IF NOT EXISTS content.search_evidence (
    job TEXT PRIMARY KEY REFERENCES turns(job),
    receipt TEXT NOT NULL UNIQUE REFERENCES search_attempts(id),
    sources TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS main.search_debits (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, dispatched REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS main.search_trials (
    receipt TEXT PRIMARY KEY, incarnation TEXT NOT NULL, configuration TEXT NOT NULL,
    profile TEXT NOT NULL, expires REAL NOT NULL, state TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS main.search_debit_time ON search_debits(dispatched);
"""
PENDING = ("previewed", "claimed")
OUTCOMES = {"empty", "unavailable", "indeterminate", "withheld", "cancelled", "quota", "stale"}


class SearchStore:
    def __init__(self, conversations):
        self.chats = conversations

    def preview(self, owner, intent, destination, profile):
        from .conversations import PROMPT_BYTES, valid_key
        from .web_search import validate_query

        conversation, incarnation = (identifier(intent[key]) for key in ("id", "incarnation"))
        key = valid_key(intent["key"])
        parent = None if intent["parent"] is None else identifier(intent["parent"])
        prompt, query = intent["prompt"], validate_query(intent["query"])
        if not isinstance(prompt, str) or not prompt.strip():
            raise Rejected("invalid")
        try:
            size = len(prompt.encode())
        except UnicodeError:
            raise Rejected("invalid") from None
        if size > PROMPT_BYTES:
            raise Rejected("too_large", 413)
        digest = hmac.new(self.chats.key, encoded([intent, destination, profile]).encode(),
                          hashlib.sha256).hexdigest()
        with self.chats.transaction() as db:
            self.chats.owned(db, owner, conversation)
            if incarnation != self.chats.jobs.incarnation(db):
                raise Rejected("ledger_changed", 409)
            prior = db.execute("SELECT * FROM content.search_attempts "
                               "WHERE owner=? AND incarnation=? AND request_key=?",
                               (owner, incarnation, key)).fetchone()
            if prior:
                if not hmac.compare_digest(prior["digest"], digest):
                    raise Rejected("conflict", 409)
                return self.result(prior)
            self.check_parent(db, conversation, parent)
            count = db.execute("SELECT count(*) FROM content.search_attempts "
                               "WHERE owner=? AND state='previewed'", (owner,)).fetchone()[0]
            if count >= 10 or self.chats.remaining(db, owner) < size + len(query.encode()):
                raise Rejected("quota", 429)
            receipt = secrets.token_hex(16)
            db.execute("""INSERT INTO content.search_attempts VALUES
                          (?,?,?,?,?,?,?,?,?,?,?,?,?,'previewed')""",
                       (receipt, owner, conversation, incarnation, key, digest, parent, intent["alias"],
                        prompt, query, destination, profile, self.chats.jobs.wall() + 300))
            return self.result(self.owned(db, owner, conversation, receipt))

    @staticmethod
    def check_parent(db, conversation, parent):
        last = db.execute("SELECT job,state FROM content.turns WHERE conversation=? "
                          "ORDER BY rowid DESC LIMIT 1", (conversation,)).fetchone()
        if (last["job"] if last else None) != parent or (last and last["state"] == "active"):
            raise Rejected("conversation_changed", 409)

    def owned(self, db, owner, conversation, receipt):
        self.chats.owned(db, owner, conversation)
        row = db.execute("SELECT * FROM content.search_attempts WHERE id=? AND owner=? AND conversation=?",
                         (identifier(receipt), owner, conversation)).fetchone()
        if row is None:
            raise Rejected("unknown_search", 404)
        return row

    @staticmethod
    def result(row):
        return {key: row[key] for key in ("id", "state", "expires")}

    def claim(self, owner, conversation, receipt, destination, profile, *, trial=False):
        with self.chats.transaction() as db:
            row = self.owned(db, owner, conversation, receipt)
            if row["state"] != "previewed":
                return False
            if (row["destination"], row["profile"]) != (destination, profile):
                raise Rejected("search_stale", 409)
            self.check_parent(db, conversation, row["parent"])
            now = self.chats.jobs.wall()
            self.debit(db, owner, receipt, now)
            if trial:
                consumed = db.execute("""UPDATE main.search_trials SET state='claimed'
                                         WHERE receipt=? AND state='approved' AND expires>?
                                         AND incarnation=? AND configuration=? AND profile=?""",
                                      (receipt, now, row["incarnation"], destination, profile)).rowcount
                if consumed != 1:
                    raise Rejected("search_trial_unavailable", 409)
            db.execute("UPDATE content.search_attempts SET state='claimed' WHERE id=?", (receipt,))
            return True

    @staticmethod
    def debit(db, owner, receipt, now, *, research=False):
        """Share upstream limits across ordinary chat and research."""
        active = db.execute("""SELECT owner FROM content.search_attempts
                               WHERE state IN ('claimed','answering')""").fetchall()
        if not research:
            active += db.execute("""SELECT owner FROM content.research_runs
                                    WHERE state='retrieving'""").fetchall()
        counts = db.execute("""
            SELECT count(*), count(CASE WHEN owner=? THEN 1 END)
            FROM main.search_debits WHERE dispatched>?
        """, (owner, now - 3600)).fetchone()
        if len(active) >= 2 or any(item["owner"] == owner for item in active) or counts[0] >= 30 or counts[1] >= 10:
            raise Rejected("quota", 429)
        month = datetime.fromtimestamp(now, timezone.utc).replace(day=1, hour=0, minute=0,
                                                                   second=0, microsecond=0)
        upstream = db.execute("SELECT count(*), max(dispatched) FROM main.search_debits "
                              "WHERE dispatched>=?", (month.timestamp(),)).fetchone()
        if upstream[0] >= 1000 or (upstream[1] is not None and now - upstream[1] < 1):
            raise Rejected("quota", 429)
        db.execute("INSERT INTO main.search_debits VALUES (?,?,?)", (receipt, owner, now))

    def enqueue(self, receipt, sources, authorize):
        with self.chats.transaction() as db:
            row = db.execute("SELECT * FROM content.search_attempts WHERE id=? AND state='claimed'",
                             (receipt,)).fetchone()
            if row is None:
                return
            authorize(db, row)
            context = encoded(sources)
            turn = self.chats.submit(row["owner"], row["conversation"], row["incarnation"], receipt,
                                     row["parent"], row["alias"], row["prompt"], False,
                                     transaction=db, web_search=True)
            if self.chats.remaining(db, row["owner"]) < len(context.encode()):
                raise Rejected("quota", 429)
            db.execute("INSERT INTO content.search_evidence VALUES (?,?,?)",
                       (turn["job"], receipt, context))
            self.settle(db, receipt, "answering", allowed=("claimed",))

    @staticmethod
    def cited_answer(db, job, answer):
        """Normalize citation punctuation and resolve references for an exact search job."""
        row = db.execute("""SELECT e.sources, a.state FROM content.search_evidence e
                            JOIN content.search_attempts a ON a.id=e.receipt WHERE e.job=?""",
                         (job,)).fetchone()
        if row is None:
            return answer, None
        if row["state"] != "answering":
            raise Rejected("fenced", 409)
        sources = {source["id"]: source for source in json.loads(row["sources"])}
        # Normalize complete grouped citations before checking source membership.
        group = r"S[0-9]+(?:[ \t]*[,+][ \t]*S[0-9]+)*"

        def canonical(match):
            references = match.group(1) or match.group(2)
            return "[" + re.sub(r"[ \t]*[,+][ \t]*", ", ", references) + "]"

        answer = re.sub(r"\((" + group + r")\)|\[(" + group + r")\]", canonical, answer)
        for span in re.findall(r"\[[^\[\]\r\n]*\]|\([^()\r\n]*\)", answer):
            if re.search(r"\bS[0-9]+\b", span) and not re.fullmatch(r"\[" + group + r"\]", span):
                raise Rejected("citation_invalid", 403)
        groups = re.findall(r"\[(S[0-9]+(?:\s*,\s*S[0-9]+)*)\]", answer)
        references = list(dict.fromkeys(ref.strip() for group in groups for ref in group.split(",")))
        if ("https://" in answer.lower() or "http://" in answer.lower()
                or any(ref not in sources for ref in references)
                or not references and answer.strip() != "The search excerpts do not provide enough evidence."):
            raise Rejected("citation_invalid", 403)
        return answer, [sources[ref] for ref in references]

    def status(self, owner, conversation, receipt):
        with self.chats.transaction() as db:
            return self.status_view(db, self.owned(db, owner, conversation, receipt))

    def status_view(self, db, row):
        receipt = row["id"]
        result = self.result(row)
        job = db.execute("""SELECT j.id, j.state FROM content.search_evidence e
                            JOIN main.jobs j ON j.id=e.job WHERE e.receipt=?""", (receipt,)).fetchone()
        if job is None and result["state"] == "answering":
            result["state"] = "withheld"
        if job and result["state"] == "answering":
            result["job"] = job["id"]
            if job["state"] == "succeeded":
                result["state"] = "published"
            elif job["state"] in ("failed", "expired", "denied", "cancelled"):
                result["state"] = "withheld"
        return result

    def cancel(self, owner, conversation, receipt):
        with self.chats.transaction() as db:
            row = self.owned(db, owner, conversation, receipt)
            if row["state"] in PENDING:
                self.settle(db, receipt, "cancelled")
            return self.result(self.owned(db, owner, conversation, receipt))

    def finish(self, receipt, state):
        if state not in OUTCOMES:
            raise ValueError("Invalid search outcome")
        with self.chats.transaction() as db:
            return self.settle(db, receipt, state, allowed=("claimed",))

    @staticmethod
    def settle(db, receipt, state, *, allowed=PENDING):
        states = ",".join("?" for _ in allowed)
        return db.execute("UPDATE content.search_attempts SET state=?, prompt='', query='' "
                          f"WHERE id=? AND state IN ({states})", (state, receipt, *allowed)).rowcount == 1

    def recover(self):
        with self.chats.transaction() as db:
            self.invalidate(db)

    @staticmethod
    def invalidate(db):
        db.execute("UPDATE main.search_trials SET state='revoked' WHERE state IN ('approved','claimed')")
        db.execute("""UPDATE content.search_attempts
                      SET state=CASE WHEN state='claimed' THEN 'indeterminate' ELSE 'stale' END,
                          prompt='', query='' WHERE state IN ('claimed','previewed')""")
