"""Owner-scoped Project revisions and selective imports in the native content store."""

from contextlib import closing
from hmac import digest
import json
import secrets
import sqlite3

from .enrollment import Rejected
from .job_ledger import encoded, identifier, integer
from .project_modes import PRESET

KINDS = ("canon", "character", "faction", "place", "recap", "source", "review", "note", "handout")
PAGE = 25

SCHEMA = """
CREATE TABLE IF NOT EXISTS content.projects (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, kind TEXT NOT NULL,
    title TEXT NOT NULL, settings TEXT NOT NULL, version INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS content.project_owner ON projects(owner,id);
CREATE TABLE IF NOT EXISTS content.project_entries (
    id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    kind TEXT NOT NULL, session INTEGER, head INTEGER
);
CREATE INDEX IF NOT EXISTS content.project_entry_scope ON project_entries(project,id);
CREATE TABLE IF NOT EXISTS content.project_revisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    entry TEXT NOT NULL REFERENCES project_entries(id) ON DELETE CASCADE,
    parent INTEGER, title TEXT NOT NULL, body TEXT NOT NULL, source TEXT
);
CREATE INDEX IF NOT EXISTS content.project_revision_entry ON project_revisions(entry,id);
CREATE TABLE IF NOT EXISTS content.project_receipts (
    owner TEXT NOT NULL, scope TEXT NOT NULL, key TEXT NOT NULL,
    digest BLOB NOT NULL, reply TEXT NOT NULL, PRIMARY KEY(owner,scope,key)
);
"""

TOMBSTONES = """
CREATE TABLE IF NOT EXISTS content.project_tombstones (id TEXT PRIMARY KEY);
"""

FIELDS = {
    "list": "before", "create": "key title kind", "rename": "project key title version",
    "settings": "project key preferences version", "delete": "project key version",
    "entries": "project before", "search": "project before query",
    "revisions": "project entry before", "read": "project entry",
    "save": "project key entry parent title body kind session",
    "copy-preview": "project conversation selection",
    "copy-chat": "project conversation selection preview key",
}


def bounded(value, limit, *, empty=False):
    if not isinstance(value, str) or "\x00" in value or (not empty and not value.strip()):
        raise Rejected("invalid")
    try:
        if len(value.encode()) > limit:
            raise Rejected("too_large", 413)
    except UnicodeError:
        raise Rejected("invalid") from None
    return value


class ProjectStore:
    def __init__(self, conversations):
        self.chats = conversations
        with closing(sqlite3.connect(":memory:")) as fts:
            fts.execute("CREATE VIRTUAL TABLE search_probe USING fts5(body)")

    @staticmethod
    def owned(db, owner, project):
        row = db.execute("SELECT * FROM content.projects WHERE owner=? AND id=?",
                         (owner, identifier(project))).fetchone()
        if row is None:
            raise Rejected("unknown_project", 404)
        return row

    @staticmethod
    def entry(db, project, entry):
        row = db.execute("SELECT * FROM content.project_entries WHERE project=? AND id=?",
                         (project, identifier(entry))).fetchone()
        if row is None:
            raise Rejected("unknown_entry", 404)
        return row

    def handle(self, owner, action, data, policy):
        from .conversations import valid_key

        if action == "create":
            # Normalize before fingerprinting so either spelling can replay a creation.
            data = {"kind": "general", **data}
        fields = set(FIELDS.get(action, "").split())
        if action == "create" and "memory" in data:
            fields.add("memory")
            if data["memory"] not in ("default", "project-only"):
                raise Rejected("invalid")
        if action not in FIELDS or data.keys() != fields:
            raise Rejected("invalid")
        write = "key" in data
        project_id = data.get("project")
        with self.chats.transaction(write=write) as db:
            if not write:
                if "project" in data:
                    self.owned(db, owner, project_id)
                return self.read(db, owner, action, data, policy)
            key = valid_key(data["key"])
            scope = identifier(project_id) if "project" in data else ""
            fingerprint = self.fingerprint([action, data])
            prior = db.execute("SELECT digest,reply FROM content.project_receipts "
                               "WHERE owner=? AND scope=? AND key=?", (owner, scope, key)).fetchone()
            if prior:
                if prior["digest"] != fingerprint:
                    raise Rejected("conflict", 409)
                reply = json.loads(prior["reply"])
                if action == "create":
                    self.owned(db, owner, reply["id"])
                return reply
            project = self.owned(db, owner, scope) if scope else None
            if action != "delete" and db.execute("SELECT count(*) FROM content.project_receipts WHERE owner=?",
                                                 (owner,)).fetchone()[0] >= 10000:
                raise Rejected("quota", 429)
            reply = self.mutate(db, owner, action, data, project, policy)
            db.execute("INSERT INTO content.project_receipts VALUES (?,?,?,?,?)",
                       (owner, scope, key, fingerprint, encoded(reply)))
            if action != "delete" and self.chats.remaining(db, owner) < 0:
                raise Rejected("quota", 429)
            return reply

    def fingerprint(self, value):
        return digest(self.chats.key, encoded(value).encode(), "sha256")

    def mutate(self, db, owner, action, data, project, policy):
        if action == "create":
            if data["kind"] not in ("general", "campaign", "coding"):
                raise Rejected("invalid")
            if db.execute("SELECT count(*) FROM content.projects WHERE owner=?",
                          (owner,)).fetchone()[0] >= 100:
                raise Rejected("quota", 429)
            project_id = secrets.token_hex(16)
            db.execute("INSERT INTO content.projects VALUES (?,?,?,?,?,1)",
                       (project_id, owner, data["kind"], bounded(data["title"], 320),
                        encoded({"preset": PRESET, "preferences": "", "memory": data.get("memory", "project-only")})))
            return {"id": project_id}
        if action == "save":
            return self.save(db, project["id"], data)
        if action == "copy-chat":
            preview = self.copy_preview(db, owner, data, policy)
            if preview["preview"] != data["preview"]:
                raise Rejected("conflict", 409)
            notes = []
            for item in preview["messages"]:
                source = encoded([data["conversation"], item["job"], item["side"]])
                saved = self.save(db, project["id"], dict(entry=None, parent=None, title="Chat excerpt",
                                  body=item["text"], kind="note", session=None), source=source)
                notes.append(saved["entry"])
            return {"entries": notes}
        if project["version"] != integer(data["version"], 1, 2**63 - 1):
            raise Rejected("conflict", 409)
        if action == "delete":
            # Restoring an older checkpoint must respect a later deletion of either kind of Project.
            db.execute("INSERT INTO content.project_tombstones VALUES (?)", (project["id"],))
            self.erase(db, project["id"])
            return {}
        if action == "rename":
            db.execute("UPDATE content.projects SET title=?,version=version+1 WHERE id=?",
                       (bounded(data["title"], 320), project["id"]))
        else:
            settings = json.loads(project["settings"])
            settings["preferences"] = bounded(data["preferences"], 4096, empty=True)
            if len(encoded(settings).encode()) > 4096:
                raise Rejected("too_large", 413)
            db.execute("UPDATE content.projects SET settings=?,version=version+1 WHERE id=?",
                       (encoded(settings), project["id"]))
        return {"version": project["version"] + 1}

    def erase(self, db, project):
        for (conversation,) in db.execute("SELECT conversation FROM content.project_generations WHERE project=?",
                                          (project,)).fetchall():
            self.chats.erase(db, conversation)
        for (conversation,) in db.execute("SELECT conversation FROM content.workspace_projects WHERE project=?",
                                          (project,)).fetchall():
            self.chats.erase(db, conversation)
        db.execute("DELETE FROM content.project_receipts WHERE scope=?", (project,))
        db.execute("DELETE FROM content.projects WHERE id=?", (project,))

    def save(self, db, project, data, *, source=None):
        title = bounded(data["title"], 320)
        body = bounded(data["body"], 16384)
        kind, session = data["kind"], data["session"]
        if kind not in KINDS:
            raise Rejected("invalid")
        if kind == "recap":
            integer(session, 1, 1_000_000)
        elif session is not None:
            raise Rejected("invalid")
        entry_id, parent = data["entry"], data["parent"]
        if entry_id is None:
            if parent is not None:
                raise Rejected("invalid")
            if db.execute("SELECT count(*) FROM content.project_entries WHERE project=?",
                          (project,)).fetchone()[0] >= 1000:
                raise Rejected("quota", 429)
            entry_id = secrets.token_hex(16)
            db.execute("INSERT INTO content.project_entries VALUES (?,?,?,?,NULL)",
                       (entry_id, project, kind, session))
        else:
            entry = self.entry(db, project, entry_id)
            integer(parent, 1, 2**63 - 1)
            if (entry["head"], entry["kind"], entry["session"]) != (parent, kind, session):
                raise Rejected("conflict", 409)
            source = db.execute("SELECT source FROM content.project_revisions WHERE id=?", (parent,)).fetchone()[0]
        result = db.execute("INSERT INTO content.project_revisions(entry,parent,title,body,source) VALUES (?,?,?,?,?)",
                            (entry_id, parent, title, body, source))
        db.execute("UPDATE content.project_entries SET head=? WHERE id=?", (result.lastrowid, entry_id))
        return {"entry": entry_id, "revision": result.lastrowid}

    def copy_preview(self, db, owner, data, policy):
        conversation = data["conversation"]
        self.chats.owned(db, owner, conversation)
        selection = data["selection"]
        if not isinstance(selection, list) or not 1 <= len(selection) <= 16:
            raise Rejected("invalid")
        seen, messages = set(), []
        for item in selection:
            if not isinstance(item, dict) or item.keys() != {"job", "side"}:
                raise Rejected("invalid")
            job, side = identifier(item["job"]), item["side"]
            if side not in ("user", "assistant") or (job, side) in seen:
                raise Rejected("invalid")
            seen.add((job, side))
            row = db.execute("""
                SELECT t.prompt,s.text FROM content.turns t
                LEFT JOIN content.segments s ON t.job=s.job AND s.policy=?
                WHERE t.job=? AND t.owner=? AND t.conversation=? AND t.state='completed'
            """, (policy, job, owner, conversation)).fetchone()
            value = row["prompt" if side == "user" else "text"] if row else None
            if value is None:
                raise Rejected("unknown_message", 404)
            messages.append(dict(job=job, side=side, text=bounded(value, 16384)))
        preview = self.fingerprint([owner, data["project"], conversation, policy, messages]).hex()
        return {"messages": messages, "preview": preview}

    def read(self, db, owner, action, data, policy):
        before = data.get("before")
        if action == "list":
            if before is not None:
                self.owned(db, owner, before)
            rows = db.execute("SELECT * FROM content.projects WHERE owner=? AND id>? ORDER BY id LIMIT ?",
                              (owner, before or "", PAGE + 1)).fetchall()
            items = [{**dict(row), "settings": json.loads(row["settings"])} for row in rows[:PAGE]]
            return {"items": items, "next": items[-1]["id"] if len(rows) > PAGE else None}
        project = data["project"]
        if action == "copy-preview":
            return self.copy_preview(db, owner, data, policy)
        if action in ("read", "revisions"):
            entry = self.entry(db, project, data["entry"])
            base = "SELECT id AS revision,title,body,source,parent FROM content.project_revisions WHERE entry=?"
            if action == "read":
                row = db.execute(base + " AND id=?", (entry["id"], entry["head"])).fetchone()
                return self.excerpt(db, owner, row, entry)
            if before is not None:
                integer(before, 1, 2**63 - 1)
                if not db.execute(base + " AND id=?", (entry["id"], before)).fetchone():
                    raise Rejected("unknown_entry", 404)
            rows = db.execute(base + " AND id<=? ORDER BY id DESC LIMIT ?",
                              (entry["id"], before - 1 if before is not None else 2**63 - 1, PAGE + 1)).fetchall()
            items = [self.excerpt(db, owner, row, entry) for row in rows[:PAGE]]
            return {"items": items, "next": items[-1]["revision"] if len(rows) > PAGE else None}
        if before is not None:
            self.entry(db, project, before)
        if action == "entries":
            cursor = self.entry(db, project, before) if before is not None else None
            rows = db.execute("""
                SELECT e.id,e.kind,e.session,r.id AS revision,r.title
                FROM content.project_entries e JOIN content.project_revisions r ON e.head=r.id
                WHERE e.project=? AND (coalesce(e.session,0),e.id)>(?,?)
                ORDER BY coalesce(e.session,0),e.id LIMIT ?
            """, (project, (cursor["session"] or 0) if cursor else 0, before or "", PAGE + 1)).fetchall()
            items = [dict(row) for row in rows[:PAGE]]
            return {"items": items, "next": items[-1]["id"] if len(rows) > PAGE else None}
        rows = db.execute("""
            SELECT e.id,e.kind,e.session,r.id AS revision,r.title,r.body
            FROM content.project_entries e JOIN content.project_revisions r ON e.head=r.id
            WHERE e.project=? ORDER BY coalesce(e.session,0),e.id
        """, (project,)).fetchall()
        from .project_context import search
        rows = search(rows, bounded(data["query"], 320))
        if before is not None:
            start = next((i for i, row in enumerate(rows) if row["id"] == before), None)
            if start is None:
                raise Rejected("unknown_entry", 404)
            rows = rows[start + 1:]
        items = [dict(row) for row in rows[:PAGE]]
        return {"items": items, "next": items[-1]["id"] if len(rows) > PAGE else None}

    @staticmethod
    def excerpt(db, owner, row, entry):
        result = dict(row)
        source = result.pop("source")
        if source:
            provenance = json.loads(source)
            if isinstance(provenance, dict):
                return dict(result, id=entry["id"], kind=entry["kind"], session=entry["session"],
                            generation=provenance)
            conversation, job, side = provenance
            exists = db.execute("SELECT 1 FROM content.conversations WHERE id=? AND owner=? AND deleted=0",
                                (conversation, owner)).fetchone()
            result["source"] = dict(conversation=conversation, job=job, side=side) if exists else {}
        return dict(result, id=entry["id"], kind=entry["kind"], session=entry["session"])

    @staticmethod
    def used(db, owner):
        content = db.execute("""
            SELECT coalesce(sum(length(cast(r.title AS blob))+length(cast(r.body AS blob))
                +coalesce(length(r.source),0)+128),0)
            FROM content.project_revisions r JOIN content.project_entries e ON r.entry=e.id
            JOIN content.projects p ON p.id=e.project WHERE p.owner=?
        """, (owner,)).fetchone()[0]
        projects = db.execute("SELECT coalesce(sum(length(cast(title AS blob))+length(settings)+128),0) "
                              "FROM content.projects WHERE owner=?", (owner,)).fetchone()[0]
        receipts = db.execute("SELECT coalesce(sum(length(reply)+length(key)+128),0) "
                              "FROM content.project_receipts WHERE owner=?", (owner,)).fetchone()[0]
        approvals = db.execute("""
            SELECT count(*) FROM content.project_approval_receipts r
            JOIN content.projects p ON r.project=p.id WHERE p.owner=?
        """, (owner,)).fetchone()[0]
        generations = db.execute("""
            SELECT coalesce(sum(length(cast(g.context AS blob))+coalesce(length(g.review),0)+256),0)
            FROM content.project_generations g JOIN content.projects p ON g.project=p.id WHERE p.owner=?
        """, (owner,)).fetchone()[0]
        code_runs = db.execute("""
            SELECT coalesce(sum(length(cast(r.intent AS blob))+length(cast(r.configuration AS blob))
                +coalesce(length(cast(r.checked_result AS blob)),0)+r.reserved+256),0)
            FROM content.project_code_runs r JOIN content.projects p ON r.project=p.id WHERE p.owner=?
        """, (owner,)).fetchone()[0]
        return content + projects + receipts + approvals * 512 + generations + code_runs
