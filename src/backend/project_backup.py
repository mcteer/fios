"""Stage matched private content checkpoints under the existing service lock."""

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory

from .conversations import ConversationStore
from .enrollment import private_path
from .job_ledger import JobLedger, encoded
from .job_protocol import service_lock
from .search_store import SearchStore
from .research_store import ResearchStore
from .art_storage import ArtStorage
from .project_code import CodeAdmission
from .projects import ProjectStore

MEMBERS = ("jobs.sqlite", "conversations.sqlite", "inference.key")


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def private_write(path, data):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def copy_content(source, target):
    private_path(source)
    target.touch(mode=0o600, exist_ok=False)
    with (closing(sqlite3.connect(source.absolute().as_uri() + "?mode=ro", uri=True)) as src,
          closing(sqlite3.connect(target)) as dst):
        src.backup(dst)


def validated_key(path):
    private_path(path)
    with path.open("rb") as file:
        key = file.read(33)
    if len(key) != 32:
        raise ValueError("Invalid inference key")
    return key


def verify(directory):
    private_path(directory, directory=True)
    manifest = directory / "manifest.json"
    private_path(manifest)
    with manifest.open("rb") as stream:
        hashes = json.loads(stream.read(4097))
    if not isinstance(hashes, dict) or hashes.keys() != set(MEMBERS):
        raise ValueError("Incomplete checkpoint")
    for name in MEMBERS:
        private_path(directory / name)
        if hashes[name] != checksum(directory / name):
            raise ValueError("Checkpoint member changed")
    JobLedger(directory / "jobs.sqlite")
    with closing(sqlite3.connect((directory / "conversations.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
        if (db.execute("PRAGMA quick_check").fetchone()[0] != "ok"
                or db.execute("PRAGMA foreign_key_check").fetchone() is not None
                or db.execute("PRAGMA user_version").fetchone()[0] not in (0, 1, 2, 3, 4, 5, 6, 7)):
            raise ValueError("Incompatible content checkpoint")
    return validated_key(directory / "inference.key")


def publish(stage, target):
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    for path in stage.iterdir():
        with path.open("rb") as stream:
            os.fsync(stream.fileno())
    fd = os.open(stage, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    # The new target and staging directory share a private parent and filesystem.
    stage.rename(target)
    fd = os.open(target.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def checkpoint(state, key_path, target):
    target = target.absolute()
    private_path(target.parent, directory=True)
    with service_lock(state), TemporaryDirectory(prefix=".fios-backup-", dir=target.parent) as temp:
        stage = Path(temp) / "snapshot"
        stage.mkdir(mode=0o700)
        JobLedger(state / "jobs.sqlite").backup(stage / "jobs.sqlite")
        copy_content(state / "conversations.sqlite", stage / "conversations.sqlite")
        private_write(stage / "inference.key", validated_key(key_path))
        private_write(stage / "manifest.json", encoded({name: checksum(stage / name) for name in MEMBERS}).encode())
        verify(stage)
        publish(stage, target)


def restore_stage(state, snapshot, target):
    """Produce a verified restore set while leaving the original state usable."""
    snapshot, target = snapshot.absolute(), target.absolute()
    private_path(target.parent, directory=True)
    with service_lock(state), TemporaryDirectory(prefix=".fios-restore-", dir=target.parent) as temp:
        key = verify(snapshot)
        stage = Path(temp) / "restored"
        stage.mkdir(mode=0o700)
        JobLedger(state / "jobs.sqlite").backup(stage / "jobs.sqlite")
        jobs = JobLedger(stage / "jobs.sqlite")
        with closing(jobs.connect()) as db:
            live_debits = (db.execute("SELECT * FROM search_debits").fetchall()
                           if db.execute("SELECT 1 FROM sqlite_master "
                                         "WHERE name='search_debits'").fetchone() else ())
            research_debits = (db.execute("SELECT * FROM research_debits").fetchall()
                               if db.execute("SELECT 1 FROM sqlite_master "
                                             "WHERE name='research_debits'").fetchone() else ())
        jobs.restore(snapshot / "jobs.sqlite")
        copy_content(snapshot / "conversations.sqlite", stage / "conversations.sqlite")
        private_write(stage / "inference.key", key)
        store = ConversationStore(jobs, key)
        with store.transaction() as db:
            # A newer deletion must survive a restore from a matched older pair.
            live_content = state / "conversations.sqlite"
            if live_content.exists() or live_content.is_symlink():
                private_path(live_content)
                db.execute("ATTACH DATABASE ? AS live_content", (live_content.absolute().as_uri() + "?mode=ro",))
                if db.execute("SELECT 1 FROM live_content.sqlite_schema "
                              "WHERE name='project_tombstones' AND type='table'").fetchone():
                    db.execute("""INSERT OR IGNORE INTO content.project_tombstones
                                  SELECT id FROM live_content.project_tombstones""")
                if db.execute("SELECT 1 FROM live_content.sqlite_schema "
                              "WHERE name='project_receipts' AND type='table'").fetchone():
                    # Older campaign deletes left a scoped success receipt after
                    # erasing the Project, before campaign tombstones existed.
                    db.execute("""INSERT OR IGNORE INTO content.project_tombstones
                                  SELECT r.scope FROM live_content.project_receipts r
                                  WHERE r.scope != '' AND r.reply = '{}'
                                    AND NOT EXISTS (SELECT 1 FROM live_content.projects p
                                                    WHERE p.id = r.scope)""")
            projects = ProjectStore(store)
            for (project,) in db.execute("""SELECT p.id FROM content.projects p
                                            JOIN content.project_tombstones t ON t.id=p.id""").fetchall():
                projects.erase(db, project)
            SearchStore.invalidate(db)
            ResearchStore.invalidate(db)
            CodeAdmission.invalidate(db)
            ArtStorage.invalidate(db)
            db.executemany("INSERT OR IGNORE INTO main.research_debits VALUES (?,?,?,?)", research_debits)
            db.executemany("INSERT OR IGNORE INTO main.search_debits VALUES (?,?,?)", live_debits)
            db.execute("DELETE FROM content.project_handout_approvals")
            db.execute("UPDATE content.project_approval_receipts SET state='failed' WHERE state='pending'")
        publish(stage, target)
