"""Storage regressions for the private chat ledger."""
from concurrent.futures import ThreadPoolExecutor
import sqlite3
import tempfile
from pathlib import Path
from threading import Barrier
import unittest

from backend.conversations import ConversationStore
from backend.enrollment import Rejected
from backend.job_ledger import JobLedger, usage_counts, usage_view


class LedgerFixture(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "jobs.sqlite"
        JobLedger.initialize(self.path)
        self.jobs = JobLedger(self.path)


class ChatLedgerTests(LedgerFixture):
    def test_migration_preserves_populated_v1_and_allows_mini_hold(self):
        old = self.jobs.submit("owner", dict(incarnation=self.jobs.context(), key="one",
                                             profile="fake-single-v1", tokens=8, deadline=60))
        with self.jobs.transaction() as db:
            db.execute("INSERT INTO holds(slot,job,kind) VALUES ('studio-a',?,'cleanup')",
                       (old["id"],))
        self.jobs.migrate()
        self.jobs.migrate()
        jobs = JobLedger(self.path)
        self.assertEqual(jobs.get("owner", old["id"])["slots"], ["studio-a"])
        self.assertEqual(jobs.events("owner", old["id"], 0)[0]["state"], "queued")
        with jobs.transaction() as db:
            db.execute("INSERT INTO holds(slot,kind) VALUES ('fios-core','cleanup')")

    def test_real_restore_of_v1_snapshot_fences_all_slots(self):
        snapshot = self.path.with_name("backup.sqlite")
        self.jobs.backup(snapshot)
        self.jobs.migrate()
        self.jobs.restore(snapshot)
        with self.jobs.transaction(write=False) as db:
            holds = {row["slot"] for row in db.execute("SELECT slot FROM holds")}
            self.assertEqual(holds, {"fios-core", "studio-a", "studio-b"})
            self.assertFalse(JobLedger.restoring(db))

    def test_directional_usage_has_no_fake_tariff(self):
        counts = usage_counts({"input": {"kind": "measured", "value": 21}}, 8, input_limit=32)
        self.assertEqual(counts["output"], {"kind": "unknown"})
        self.assertIsNone(usage_view('{"input":{"kind":"measured","value":21}}',
                                     synthetic=False)["cost"])
        with self.assertRaises(Rejected):
            usage_counts({"output": {"kind": "measured", "value": 21}}, 8, input_limit=32)


class ConversationStorageTests(LedgerFixture):
    def setUp(self):
        super().setUp()
        self.store = ConversationStore(self.jobs, b"k" * 32, quota=70_000)

    def test_archive_is_owner_scoped_and_repeatable(self):
        chat = self.store.create("alice", "archive")
        for archived in (True, True, False, False):
            with self.assertRaisesRegex(Rejected, "unknown_conversation"):
                self.store.set_archived("bob", chat, archived)
            self.store.set_archived("alice", chat, archived)
            self.assertEqual(bool(self.store.history("alice", None, archived=True)["conversations"]), archived)
            self.assertEqual(bool(self.store.history("alice", None)["conversations"]), not archived)
            self.assertFalse(self.store.history("bob", None, archived=True)["conversations"])

    def test_archive_expires_at_thirty_days_even_after_a_restart(self):
        now = 2_000_000_000
        self.jobs.wall = lambda: now
        chat = self.store.create("alice", "expiring")
        keep = self.store.create("alice", "restored")
        self.store.submit("alice", chat, self.jobs.context(), "turn", None, "general-chat", "Private text", False)
        for thread in (chat, keep):
            self.store.set_archived("alice", thread, True)
        now += 30 * 86400 - 1
        self.store.set_archived("alice", chat, True)
        self.store.set_archived("alice", keep, False)
        self.assertEqual(len(self.store.history("alice", None, archived=True)["conversations"]), 1)
        now += 1
        restarted = ConversationStore(self.jobs, b"k" * 32)
        with self.assertRaisesRegex(Rejected, "unknown_conversation"):
            restarted.set_archived("alice", chat, False)
        self.assertFalse(restarted.history("alice", None, archived=True)["conversations"])
        self.assertEqual(restarted.history("alice", None)["conversations"][0]["id"], keep)
        with restarted.transaction(write=False) as db:
            row = db.execute("SELECT prompt,state FROM content.turns WHERE conversation=?", (chat,)).fetchone()
            self.assertEqual(tuple(row), ("", "deleted"))

    def test_legacy_archives_get_full_window_and_idle_cleanup(self):
        from contextlib import closing
        import sqlite3

        conversation = self.store.create("alice", "legacy-archive")
        with closing(sqlite3.connect(self.store.path)) as db, db:
            db.execute("DROP TABLE archived_chats")
            db.execute("CREATE TABLE archived_chats(conversation TEXT PRIMARY KEY REFERENCES conversations(id))")
            db.execute("INSERT INTO archived_chats VALUES (?)", (conversation,))
        now = 2_000_000_000
        self.jobs.wall = lambda: now
        store = ConversationStore(self.jobs, b"k" * 32)
        now += 30 * 86400 - 1
        store.purge_archives()
        with closing(sqlite3.connect(store.path)) as db:
            self.assertEqual(db.execute("SELECT expires_at FROM archived_chats").fetchone(), (now + 1,))
            now += 1
            store.purge_archives()
            self.assertEqual(db.execute("SELECT title,deleted FROM conversations WHERE id=?",
                                        (conversation,)).fetchone(), ("", 1))

    def test_owner_quota_race_replay_delete_and_reuse(self):
        first = self.store.create("alice", "first")
        second = self.store.create("alice", "second")
        gate = Barrier(2)
        incarnation = self.jobs.context()

        def submit(item):
            conversation, key = item
            gate.wait(timeout=3)
            try:
                return self.store.submit("alice", conversation, incarnation, key, None,
                                         "coding", "Calculate a total", False)
            except Rejected as error:
                return error.reason

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(submit, ((first, "one"), (second, "two"))))
        self.assertIn("quota", results)
        admitted = next(result for result in results if isinstance(result, dict))
        loser = second if admitted["conversation"] == first else first
        with self.assertRaisesRegex(Rejected, "quota"):
            self.store.submit("alice", loser, incarnation, "next", None, "coding", "Sum", False)
        winning_key = "one" if loser == second else "two"
        self.assertEqual(self.store.submit("alice", admitted["conversation"], incarnation,
                                           winning_key, None, "coding", "Calculate a total", False),
                         admitted)
        with self.assertRaises(Rejected):
            self.store.delete("bob", admitted["conversation"])
        self.store.delete("alice", admitted["conversation"])
        next_turn = self.store.submit("alice", loser, incarnation, "next", None,
                                      "coding", "Sum", False)
        self.assertEqual(next_turn["conversation"], loser)

    def test_owned_cursor_walks_long_history_without_changing_the_current_head(self):
        thread = self.store.create("alice", "long-chat")
        other = self.store.create("bob", "other-chat")
        incarnation = self.jobs.context()
        submitted = []
        for index in range(100):
            receipt = self.store.submit(
                "alice", thread, incarnation, f"turn-{index}",
                submitted[-1] if submitted else None, "general-chat", f"Test message {index}", False)
            submitted.append(receipt["job"])
            with self.store.transaction() as db:
                self.jobs.transition(db, receipt["job"], "cancelled", "fixture")
        latest = self.store.read("alice", thread, "fixture-policy")
        self.assertEqual(latest["turns"][-1]["job"], submitted[-1])
        cursor = latest["before"]
        seen = [turn["job"] for turn in latest["turns"]]
        while cursor:
            page = self.store.read("alice", thread, "fixture-policy", before=cursor)
            seen = [turn["job"] for turn in page["turns"]] + seen
            cursor = page["before"]
        self.assertEqual(seen, submitted)
        with self.assertRaisesRegex(Rejected, "unknown_job"):
            self.store.read("bob", other, "fixture-policy", before=latest["before"])
        with self.assertRaisesRegex(Rejected, "conversation_changed"):
            self.store.submit("alice", thread, incarnation, "stale", submitted[0],
                              "general-chat", "Stale browser tab", False)

    def test_settlement_and_restore_release_quota_without_leaking_content(self):
        first = self.store.create("alice", "first")
        second = self.store.create("alice", "second")
        snapshot = self.path.with_name("backup.sqlite")
        self.jobs.backup(snapshot)
        incarnation = self.jobs.context()
        original = self.store.submit("alice", first, incarnation, "turn1", None,
                                     "general-chat", "Original prompt", False)
        with self.jobs.transaction() as db:
            self.jobs.transition(db, original["job"], "cancelled", "test")
        pending = self.store.submit("alice", second, incarnation, "turn2", None,
                                    "general-chat", "Second prompt", False)
        self.jobs.restore(snapshot)
        with self.assertRaisesRegex(Rejected, "ledger_changed"):
            self.store.submit("alice", second, incarnation, "turn2", None,
                              "general-chat", "Second prompt", False)
        replacement = self.store.submit("alice", second, self.jobs.context(), "turn3",
                                        pending["job"], "general-chat", "Explicit retry", False)
        self.assertNotEqual(replacement["job"], pending["job"])
        self.assertNotIn("Original prompt", self.jobs.path.read_bytes().decode("utf-8", "ignore"))

    def test_full_content_database_rolls_back_the_linked_job_and_quota(self):
        class FullContentStore(ConversationStore):
            full = False

            def attach(self, db):
                super().attach(db)
                if self.full:
                    pages = db.execute("PRAGMA content.page_count").fetchone()[0]
                    db.execute(f"PRAGMA content.max_page_count={pages}")

        store = FullContentStore(self.jobs, b"k" * 32, quota=100_000)
        conversation = store.create("alice", "first")
        arguments = ("alice", conversation, self.jobs.context(), "entry", None,
                     "general-chat", "fixture " * 1800, False)
        # Compact pages left by migrations before simulating an exhausted file.
        with sqlite3.connect(store.path) as content:
            content.execute("VACUUM")
        store.full = True
        with self.assertRaises(sqlite3.OperationalError) as failure:
            store.submit(*arguments)
        self.assertEqual(failure.exception.sqlite_errorcode, sqlite3.SQLITE_FULL)
        self.assertEqual(store.read("alice", conversation, "policy")["turns"], [])
        with self.jobs.transaction(write=False) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM jobs").fetchone()[0], 0)
        store.full = False
        stored = store.submit(*arguments)
        self.assertEqual(store.read("alice", conversation, "policy")["turns"][0]["job"], stored["job"])

    def test_changed_digest_key_cannot_replay_a_prior_chat_receipt(self):
        conversation = self.store.create("alice", "first")
        request = ("alice", conversation, self.jobs.context(), "turn", None,
                   "coding", "Sum the fixture rows.", False)
        original = self.store.submit(*request)
        reopened = ConversationStore(self.jobs, b"j" * 32)
        with self.assertRaisesRegex(Rejected, "conflict"):
            reopened.submit(*request)
        self.assertEqual(self.store.submit(*request), original)
