from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from backend.conversations import ConversationStore
from backend.enrollment import Rejected
from backend.job_ledger import JobLedger
from backend.search_store import SearchStore


class SearchStoreTests(unittest.TestCase):
    def setUp(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "jobs.sqlite"
        JobLedger.initialize(path)
        self.jobs = JobLedger(path)
        self.now = 200000
        self.jobs.wall = lambda: self.now
        self.chats = ConversationStore(self.jobs, b"x" * 32)
        self.chat = self.chats.create("owner", "chat")
        self.store = SearchStore(self.chats)
        self.intent = dict(id=self.chat, incarnation=self.jobs.context(), parent=None,
                           alias="general-chat", key="search", prompt="Local question",
                           query="Public question")
        with self.chats.transaction(write=False) as db:
            self.intent["incarnation"] = self.jobs.incarnation(db)

    def preview(self):
        return self.store.preview("owner", self.intent, "provider-v1", "profile-v1")["id"]

    def test_claim_is_single_use_and_owner_scoped(self):
        receipt = self.preview()
        with ThreadPoolExecutor(max_workers=2) as workers:
            claims = list(workers.map(lambda _: self.store.claim("owner", self.chat, receipt,
                                                                "provider-v1", "profile-v1"), range(2)))
        self.assertEqual(sorted(claims), [False, True])
        with self.assertRaisesRegex(Rejected, "unknown_conversation"):
            self.store.status("other", self.chat, receipt)
        self.assertEqual(self.store.status("owner", self.chat, receipt)["state"], "claimed")

    def test_expired_and_reconfigured_previews_never_claim(self):
        receipt = self.preview()
        with self.assertRaisesRegex(Rejected, "search_stale"):
            self.store.claim("owner", self.chat, receipt, "provider-v2", "profile-v1")
        self.now += 301
        self.assertEqual(self.store.status("owner", self.chat, receipt)["state"], "expired")
        self.assertFalse(self.store.claim("owner", self.chat, receipt, "provider-v1", "profile-v1"))

    def test_cancellation_and_restart_settle_without_reclaim(self):
        receipt = self.preview()
        self.assertTrue(self.store.claim("owner", self.chat, receipt, "provider-v1", "profile-v1"))
        self.assertEqual(self.store.cancel("owner", self.chat, receipt)["state"], "cancelled")
        self.assertFalse(self.store.finish(receipt, "empty"))
        self.intent["key"] = "search2"
        self.now += 2
        second = self.preview()
        self.assertTrue(self.store.claim("owner", self.chat, second, "provider-v1", "profile-v1"))
        SearchStore(self.chats).recover()
        self.assertEqual(self.store.status("owner", self.chat, second)["state"], "indeterminate")
        self.assertFalse(self.store.claim("owner", self.chat, second, "provider-v1", "profile-v1"))

    def test_deletion_erases_payload_and_preserves_debit(self):
        receipt = self.preview()
        self.assertTrue(self.store.claim("owner", self.chat, receipt, "provider-v1", "profile-v1"))
        self.chats.delete("owner", self.chat)
        with self.chats.transaction(write=False) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM content.search_attempts").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM main.search_debits").fetchone()[0], 1)

    def test_restore_older_snapshot_preserves_post_snapshot_debit(self):
        from backend.project_backup import checkpoint, restore_stage

        state = self.jobs.path.parent
        root = Path(self.enterContext(TemporaryDirectory()))
        key = state / "restore.key"
        key.touch(mode=0o600)
        key.write_bytes(b"x" * 32)
        snapshot, restored = root / "snapshot", root / "restored"
        receipt = self.preview()
        checkpoint(state, key, snapshot)
        self.assertTrue(self.store.claim("owner", self.chat, receipt, "provider-v1", "profile-v1"))
        restore_stage(state, snapshot, restored)
        chats = ConversationStore(JobLedger(restored / "jobs.sqlite", wall=self.jobs.wall), b"x" * 32)
        self.assertEqual(SearchStore(chats).status("owner", self.chat, receipt)["state"], "stale")
        with chats.transaction(write=False) as db:
            self.assertEqual([row["id"] for row in db.execute("SELECT id FROM search_debits")], [receipt])
