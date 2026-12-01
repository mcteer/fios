from hashlib import sha256
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
import zlib

from backend.art_storage import ART_LIMIT, ArtStorage
from backend.conversations import ConversationStore
from backend.enrollment import Rejected
from backend.job_ledger import JobLedger
from backend.projects import ProjectStore


def png():
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\0\x10\x20\x30")) + chunk(b"IEND", b""))


class ArtStorageTests(unittest.TestCase):
    def setUp(self):
        state = TemporaryDirectory()
        self.addCleanup(state.cleanup)
        path = Path(state.name) / "jobs.sqlite"
        JobLedger.initialize(path)
        self.chats = ConversationStore(JobLedger(path), b"x" * 32)
        self.projects = ProjectStore(self.chats)
        self.project = self.projects.handle("gm", "create", dict(kind="campaign", title="Play", key="create"),
                                            None)["id"]
        self.art = ArtStorage(self.projects, ART_LIMIT + 1024)
        self.metadata = dict(size=[1, 1], audience="gm", brief="original fixture")

    def test_v7_scope_migration_preserves_checked_campaign_bytes_and_identity(self):
        import sqlite3
        from backend.art_storage import SCHEMA

        raw = png()
        request = "f" * 32
        with sqlite3.connect(self.chats.path) as db:
            # Reconstruct the v7 parent and child schema with an existing edition.
            for name in ("workspace_art", "project_art_approvals", "project_illustrations",
                         "project_art_editions", "project_art_requests", "art_scopes"):
                db.execute(f"DROP TABLE {name}")
            db.executescript(SCHEMA.replace("content.", ""))
            db.execute("INSERT INTO project_art_requests VALUES (?,?,?,?,?,?,?,?)",
                       (request, self.project, self.chats.jobs.context(), "seed", b"fingerprint",
                        '{"size":[1,1]}', "ready", len(raw)))
            db.execute("INSERT INTO project_art_editions VALUES (?,?,?,?)",
                       (request, raw, sha256(raw).hexdigest(), "1"))
            db.execute("PRAGMA user_version=7")

        reopened = ConversationStore(self.chats.jobs, b"x" * 32)
        with reopened.transaction(write=False) as db:
            self.assertEqual(db.execute("PRAGMA content.user_version").fetchone()[0], 8)
            self.assertIsNone(db.execute("PRAGMA content.foreign_key_check").fetchone())
            row = self.art.scoped(db, "gm", self.project, request)
            self.assertEqual(row["intention"], "seed")
            saved = db.execute("SELECT png FROM content.project_art_editions WHERE id=?", (request,)).fetchone()
            self.assertEqual(saved["png"], raw)

    def test_chat_scope_is_private_and_charged_with_campaign_media(self):
        thread = self.chats.create("gm", "private")
        with self.chats.transaction() as db:
            request, _ = self.art.reserve(db, "gm", thread, "chat-art", self.metadata, chat=True)
            with self.assertRaisesRegex(Rejected, "unknown_conversation"):
                self.art.scoped(db, "other", thread, request)
            with self.assertRaisesRegex(Rejected, "quota"):
                self.art.reserve(db, "gm", self.project, "campaign-art", self.metadata)
        self.chats.delete("gm", thread)
        with self.chats.transaction() as db:
            self.assertIsNone(db.execute("SELECT id FROM content.project_art_requests WHERE id=?",
                                        (request,)).fetchone())
            self.art.reserve(db, "gm", self.project, "campaign-art", self.metadata)

    def test_low_disk_refuses_new_work_and_late_pixels_but_allows_retry_and_cleanup(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        with self.chats.transaction() as db:
            request, _ = self.art.reserve(db, "gm", self.project, "existing", self.metadata)
            for stage in ("running", "checking"):
                self.art.advance(db, "gm", self.project, request, stage)
            with patch("shutil.disk_usage", return_value=SimpleNamespace(free=1024**3)):
                self.assertEqual(self.art.reserve(db, "gm", self.project, "existing", self.metadata),
                                 (request, "checking"))
                with self.assertRaisesRegex(Rejected, "quota"):
                    self.art.reserve(db, "gm", self.project, "new", self.metadata)
                with self.assertRaisesRegex(Rejected, "quota"):
                    self.art.settle(db, "gm", self.project, request, png=png(), decision="policy",
                                    checked_digest=sha256(png()).hexdigest())
                self.assertEqual(db.execute("SELECT count(*) FROM content.project_art_editions").fetchone()[0], 0)
                self.art.advance(db, "gm", self.project, request, "cancelled")

    def test_replay_quota_and_owner_scope(self):
        with self.chats.transaction() as db:
            request, _ = self.art.reserve(db, "gm", self.project, "first", self.metadata)
            self.assertEqual(self.art.reserve(db, "gm", self.project, "first", self.metadata),
                             (request, "queued"))
            with self.assertRaisesRegex(Rejected, "conflict"):
                self.art.reserve(db, "gm", self.project, "first", dict(self.metadata, brief="changed"))
            with self.assertRaisesRegex(Rejected, "quota"):
                self.art.reserve(db, "gm", self.project, "second", self.metadata)
            with self.assertRaisesRegex(Rejected, "unknown_project"):
                self.art.scoped(db, "other", self.project, request)
            self.art.advance(db, "gm", self.project, request, "cancelled")
            retry, state = self.art.reserve(db, "gm", self.project, "second", self.metadata)
            self.assertNotEqual(request, retry)
            self.assertEqual(state, "queued")
            with self.assertRaisesRegex(Rejected, "stale_request"):
                self.art.advance(db, "gm", self.project, request, "running")

    def test_only_current_checked_canonical_pixels_commit_once(self):
        with self.chats.transaction() as db:
            request, _ = self.art.reserve(db, "gm", self.project, "first", self.metadata)
            arguments = dict(png=png(), decision="test-policy", checked_digest=sha256(png()).hexdigest())
            with self.assertRaisesRegex(Rejected, "stale_request"):
                self.art.settle(db, "gm", self.project, request, **arguments)
            for stage in ("running", "checking"):
                self.art.advance(db, "gm", self.project, request, stage)
            for invalid in (png() + b"metadata", png()[:-1], b"not pixels"):
                with self.assertRaisesRegex(Rejected, "invalid_media"):
                    self.art.settle(db, "gm", self.project, request, png=invalid,
                                    decision="test-policy", checked_digest=sha256(invalid).hexdigest())
            for _ in range(2):
                self.assertEqual(self.art.settle(db, "gm", self.project, request, **arguments),
                                 arguments["checked_digest"])
            self.assertEqual(self.art.scoped(db, "gm", self.project, request)["state"], "ready")
        self.projects.handle("gm", "delete", dict(project=self.project, version=1, key="delete"), None)
        with self.chats.transaction(write=False) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM content.project_art_editions").fetchone()[0], 0)

    def test_restore_fences_active_requests_and_releases_their_media_reservation(self):
        from backend.project_backup import checkpoint, restore_stage

        state = self.chats.path.parent
        key = state / "source.key"
        key.touch(mode=0o600)
        key.write_bytes(b"x" * 32)
        with self.chats.transaction() as db:
            composition = ArtStorage(self.projects, 2 * ART_LIMIT + 1024)
            request, _ = composition.reserve(db, "gm", self.project, "before-restore",
                                                 self.metadata, media_budget=2 * ART_LIMIT)
            db.execute("INSERT INTO content.project_illustrations VALUES (?,?,?,NULL)",
                       (request, png(), sha256(png()).hexdigest()))
        snapshot, restored = state / "snapshot", state / "restored"
        checkpoint(state, key, snapshot)
        restore_stage(state, snapshot, restored)
        restored_store = ConversationStore(JobLedger(restored / "jobs.sqlite"), b"x" * 32)
        restored_art = ArtStorage(ProjectStore(restored_store), ART_LIMIT + 1024)
        with restored_store.transaction() as db:
            with self.assertRaisesRegex(Rejected, "unknown_request"):
                restored_art.scoped(db, "gm", self.project, request)
            self.assertEqual(db.execute("SELECT state FROM content.project_art_requests").fetchone()[0], "stale")
            self.assertEqual(db.execute("SELECT count(*) FROM content.project_illustrations").fetchone()[0], 0)
            self.assertNotEqual(restored_art.reserve(db, "gm", self.project, "after-restore", self.metadata)[0],
                                request)

    def test_restore_of_a_deleted_campaign_cannot_resurrect_art_or_consume_text_budget(self):
        from backend.project_backup import checkpoint, restore_stage

        state = self.chats.path.parent
        key = state / "source.key"
        key.touch(mode=0o600)
        key.write_bytes(b"x" * 32)
        with self.chats.transaction() as db:
            text_before = self.chats.remaining(db, "gm")
            request, _ = self.art.reserve(db, "gm", self.project, "original", self.metadata)
            for stage in ("running", "checking"):
                self.art.advance(db, "gm", self.project, request, stage)
            self.art.settle(db, "gm", self.project, request, png=png(), decision="policy",
                            checked_digest=sha256(png()).hexdigest())
            self.assertEqual(self.chats.remaining(db, "gm"), text_before)
        checkpoint(state, key, state / "before-deletion")
        self.projects.handle("gm", "delete", dict(project=self.project, version=1, key="deleted"), None)
        with self.chats.transaction() as db:
            self.assertEqual(db.execute("SELECT id FROM content.project_tombstones").fetchone()[0], self.project)
            # Releases before 012 retained the delete receipt for a campaign
            # but wrote a tombstone only for coding Projects.
            db.execute("DELETE FROM content.project_tombstones WHERE id=?", (self.project,))
        restore_stage(state, state / "before-deletion", state / "restored")
        recovered = ConversationStore(JobLedger(state / "restored/jobs.sqlite"), key.read_bytes())
        with recovered.transaction(write=False) as db:
            with self.assertRaisesRegex(Rejected, "unknown_project"):
                ArtStorage(ProjectStore(recovered)).scoped(db, "gm", self.project, request)
            self.assertEqual(db.execute("SELECT count(*) FROM content.project_art_editions").fetchone()[0], 0)
