"""Private art records and capacity accounting in Project transactions."""

from hashlib import sha256
import json
import secrets
import shutil

from .art_png import valid_png
from .enrollment import Rejected
from .job_ledger import encoded, identifier

ART_LIMIT = 4 * 1024 * 1024
MEDIA_QUOTA = 256 * 1024 * 1024


def require_art_space(path, pending_bytes):
    """Leave a GiB on the actual writing volume for normal host operations."""
    try:
        free = shutil.disk_usage(path).free
    except OSError:
        raise Rejected("quota", 429) from None
    if free - pending_bytes < 1024**3:
        raise Rejected("quota", 429)


SCHEMA = f"""
CREATE TABLE IF NOT EXISTS content.project_art_requests (
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    incarnation TEXT NOT NULL,
    intention TEXT NOT NULL,
    fingerprint BLOB NOT NULL,
    metadata TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN
        ('queued','running','checking','ready','withheld','cancelled','failed','stale')),
    charge INTEGER NOT NULL CHECK (charge >= 0),
    UNIQUE(project,incarnation,intention)
);
CREATE TABLE IF NOT EXISTS content.project_art_editions (
    id TEXT PRIMARY KEY REFERENCES project_art_requests(id) ON DELETE CASCADE,
    png BLOB NOT NULL CHECK (length(png) BETWEEN 1 AND {ART_LIMIT}),
    digest TEXT NOT NULL,
    decision TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS content.project_illustrations (
    id TEXT PRIMARY KEY REFERENCES project_art_requests(id) ON DELETE CASCADE,
    png BLOB NOT NULL CHECK(length(png) BETWEEN 1 AND {2 * ART_LIMIT}),
    digest TEXT NOT NULL,
    approval TEXT
);
CREATE TABLE IF NOT EXISTS content.project_art_approvals (
    id TEXT PRIMARY KEY REFERENCES project_art_editions(id) ON DELETE CASCADE,
    token TEXT NOT NULL
);
"""


WORKSPACE_ART_SCHEMA = """
CREATE TABLE IF NOT EXISTS content.workspace_art (
    request TEXT PRIMARY KEY REFERENCES project_art_requests(id) ON DELETE CASCADE,
    conversation TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS content.workspace_art_conversation ON workspace_art(conversation);
"""


def migrate_scopes(db):
    """Preserve legacy row order and checked editions while adding private chat scopes."""
    if db.execute("PRAGMA content.user_version").fetchone()[0] == 8:
        return
    # Rebuilding only the parent preserves the existing edition table and its FK.
    db.execute("PRAGMA foreign_keys=OFF")
    try:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("PRAGMA content.user_version").fetchone()[0] == 8:
            db.commit()
            return
        migration = """
            CREATE TABLE content.art_scopes (
                id TEXT PRIMARY KEY,
                project TEXT UNIQUE REFERENCES projects(id) ON DELETE CASCADE,
                conversation TEXT UNIQUE REFERENCES conversations(id) ON DELETE CASCADE,
                CHECK ((project IS NULL AND conversation IS NOT NULL AND conversation=id)
                    OR (conversation IS NULL AND project IS NOT NULL AND project=id))
            );
            INSERT INTO content.art_scopes(id, project) SELECT DISTINCT project, project
                FROM content.project_art_requests;
            CREATE TABLE content.art_requests_replacement (
                id TEXT PRIMARY KEY,
                project TEXT NOT NULL REFERENCES art_scopes(id) ON DELETE CASCADE,
                incarnation TEXT NOT NULL,
                intention TEXT NOT NULL,
                fingerprint BLOB NOT NULL,
                metadata TEXT NOT NULL,
                state TEXT NOT NULL CHECK (state IN
                    ('queued','running','checking','ready','withheld','cancelled','failed','stale')),
                charge INTEGER NOT NULL CHECK (charge >= 0),
                UNIQUE(project,incarnation,intention)
            );
            INSERT INTO content.art_requests_replacement(rowid,id,project,incarnation,intention,fingerprint,metadata,state,charge)
                SELECT rowid,id,project,incarnation,intention,fingerprint,metadata,state,charge
                FROM content.project_art_requests;
            DROP TABLE content.project_art_requests;
            ALTER TABLE content.art_requests_replacement RENAME TO project_art_requests;
            PRAGMA content.user_version=8;
        """
        # executescript would commit before applying the migration.
        for statement in migration.split(";"):
            if statement.strip():
                db.execute(statement)
        if db.execute("PRAGMA content.foreign_key_check").fetchone():
            raise ValueError("Artwork scope migration would leave orphaned records")
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.execute("PRAGMA foreign_keys=ON")


class ArtStorage:
    """Use the caller's existing serialized content and ledger transaction."""

    def __init__(self, projects, quota=MEDIA_QUOTA):
        self.projects = projects
        self.jobs = projects.chats.jobs
        self.quota = quota

    @staticmethod
    def invalidate(db):
        db.execute("""DELETE FROM content.project_illustrations WHERE id IN (
            SELECT id FROM content.project_art_requests WHERE state IN ('queued','running','checking')
        )""")
        # A restored ledger has a new incarnation. Old in-flight requests no
        # longer own capacity. Keep finished bytes quarantined by incarnation.
        db.execute("""
            UPDATE content.project_art_requests
            SET state='stale', charge=length(cast(metadata AS blob))
            WHERE state IN ('queued','running','checking')
        """)

    def reserve(self, db, owner, project, intention, metadata, *, media_budget=ART_LIMIT, chat=False):
        from .conversations import valid_key

        if chat:
            self.projects.chats.owned(db, owner, project)
            db.execute("INSERT OR IGNORE INTO content.art_scopes(id,conversation) VALUES (?,?)",
                       (project, project))
        else:
            if self.projects.owned(db, owner, project)["kind"] not in ("campaign", "general"):
                raise Rejected("unknown_project", 404)
            db.execute("INSERT OR IGNORE INTO content.art_scopes(id,project) VALUES (?,?)", (project, project))
        scope = db.execute("SELECT conversation FROM content.art_scopes WHERE id=?", (project,)).fetchone()
        if not scope or bool(scope[0]) != chat:
            raise Rejected("unknown_request", 404)
        key = valid_key(intention)
        current = self.jobs.incarnation(db)
        payload = encoded(metadata)
        fingerprint = self.projects.fingerprint(["art", project, current, payload])
        prior = db.execute("""
            SELECT id,state,fingerprint FROM content.project_art_requests
            WHERE project=? AND incarnation=? AND intention=?
        """, (project, current, key)).fetchone()
        if prior:
            if prior["fingerprint"] != fingerprint:
                raise Rejected("conflict", 409)
            return prior["id"], prior["state"]
        if len(payload.encode()) > 16 * 1024:
            raise Rejected("too_large", 413)
        reserved = len(payload.encode()) + media_budget
        charged = db.execute("""
            SELECT coalesce(sum(r.charge),0) FROM content.project_art_requests r
            JOIN content.art_scopes a ON a.id=r.project
            LEFT JOIN content.projects p ON p.id=a.project
            LEFT JOIN content.conversations c ON c.id=a.conversation
            WHERE p.owner=? OR c.owner=?
        """, (owner, owner)).fetchone()[0]
        if charged + reserved > self.quota:
            raise Rejected("quota", 429)
        pending = db.execute("""SELECT coalesce(sum(charge), 0) FROM content.project_art_requests
                                WHERE state IN ('queued','running','checking')""").fetchone()[0]
        require_art_space(self.projects.chats.path, pending + reserved)
        request = secrets.token_hex(16)
        db.execute("""
            INSERT INTO content.project_art_requests
                (id,project,incarnation,intention,fingerprint,metadata,state,charge)
            VALUES (?,?,?,?,?,?,'queued',?)
        """, (request, project, current, key, fingerprint, payload, reserved))
        return request, "queued"

    def scoped(self, db, owner, project, request):
        scope = db.execute("SELECT conversation FROM content.art_scopes WHERE id=?",
                           (identifier(project),)).fetchone()
        if scope and scope[0]:
            self.projects.chats.owned(db, owner, project)
        else:
            self.projects.owned(db, owner, project)
        row = db.execute("""
            SELECT * FROM content.project_art_requests WHERE id=? AND project=? AND incarnation=?
        """, (identifier(request), project, self.jobs.incarnation(db))).fetchone()
        if row is None:
            raise Rejected("unknown_request", 404)
        return row

    def advance(self, db, owner, project, request, state):
        row = self.scoped(db, owner, project, request)
        prior = row["state"]
        transitions = {"queued": {"running"}, "running": {"checking"}, "checking": set()}
        terminal = {"cancelled", "failed", "withheld", "stale"}
        if state == prior:
            return
        if prior not in transitions or state not in transitions[prior] | terminal:
            raise Rejected("stale_request", 409)
        charge = len(row["metadata"].encode()) if state in terminal else row["charge"]
        if state in terminal:
            db.execute("DELETE FROM content.project_illustrations WHERE id=?", (request,))
        db.execute("UPDATE content.project_art_requests SET state=?, charge=? WHERE id=?", (state, charge, request))

    def settle(self, db, owner, project, request, *, png, decision, checked_digest):
        """Commit bytes after the caller verifies the exact live checker and lease."""
        row = self.scoped(db, owner, project, request)
        size = json.loads(row["metadata"]).get("size")
        if not valid_png(png, size, ART_LIMIT):
            raise Rejected("invalid_media")
        digest = sha256(png).hexdigest()
        if digest != checked_digest or not decision:
            raise Rejected("invalid_media")
        if row["state"] == "ready":
            prior = db.execute(
                "SELECT digest,decision FROM content.project_art_editions WHERE id=?", (request,)).fetchone()
            if prior and (prior["digest"], prior["decision"]) == (digest, decision):
                return digest
        if row["state"] != "checking":
            raise Rejected("stale_request", 409)
        require_art_space(self.projects.chats.path, len(png))
        db.execute("INSERT INTO content.project_art_editions VALUES (?,?,?,?)", (request, png, digest, decision))
        db.execute("UPDATE content.project_art_requests SET state='ready', charge=? WHERE id=?",
                   (len(png) + len(row["metadata"].encode()), request))
        return digest
