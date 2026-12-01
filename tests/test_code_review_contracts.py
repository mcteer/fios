from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from backend.conversations import ConversationStore
from backend.enrollment import Rejected
from backend.job_ledger import JobLedger
from backend.project_code import CodeAdmission
from backend.projects import ProjectStore


class CodeAdmissionTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / "jobs.sqlite"
        JobLedger.initialize(path)
        self.now = 100
        self.jobs = JobLedger(path, wall=lambda: self.now)
        self.chats = ConversationStore(self.jobs, b"k" * 32)
        self.projects = ProjectStore(self.chats)
        self.project = self.projects.handle("owner", "create",
            {"key": "project", "kind": "coding", "title": "Calculator"}, None)["id"]
        self.src = self.save("module", "value = 2")
        self.tests = self.save("tests", "assert value == 2")
        self.config = {"generation": 1, "qualified": "fixture"}
        self.admission = CodeAdmission(self.projects, lambda *_: self.config)
        self.intent = dict(project=self.project, source=self.src["entry"], source_head=self.src["revision"],
                           test=self.tests["entry"], test_head=self.tests["revision"],
                           language="python", action="test")
        with self.chats.transaction() as db:
            db.execute("CREATE TABLE dispatched (id TEXT PRIMARY KEY)")

    def save(self, key, body, previous=None):
        return self.projects.handle("owner", "save", dict(
            key=key, project=self.project, entry=previous["entry"] if previous else None,
            parent=previous["revision"] if previous else None,
            body=body, title=key, kind="source", session=None), None)

    def start(self, proof, key="run", owner="owner"):
        def enqueue(db, intent, config, texts):
            self.assertEqual(texts, dict(source="value = 2", test="assert value == 2")
                             if intent["action"] == "test" else dict(source="value = 2"))
            db.execute("INSERT INTO dispatched VALUES (?)", (key,))
            return format(self.count_in(db), "032x")

        return self.admission.start(owner, self.intent, proof["incarnation"], key,
                                    proof["expiry"], proof["preview"], enqueue)

    @staticmethod
    def count_in(db):
        return db.execute("SELECT count(*) FROM dispatched").fetchone()[0]

    def count(self):
        with self.chats.transaction(write=False) as db:
            return self.count_in(db)

    def test_valid_start_and_expired_first_start_and_replay(self):
        for action in ("review", "test"):
            with self.subTest(action=action):
                original = self.intent.copy()
                if action == "review":
                    self.intent.update(action="review", test=None, test_head=None)
                proof = self.admission.preview("owner", self.intent)
                self.now += 299.999
                result = self.start(proof, action)
                self.now = proof["expiry"] / 1000
                before = self.count()
                with self.assertRaisesRegex(Rejected, "preview_expired"):
                    self.start(proof, action + "-new")
                self.now += 1
                with self.assertRaisesRegex(Rejected, "preview_expired"):
                    self.start(proof, action + "-later")
                self.assertEqual(self.start(proof, action), result)
                self.assertEqual(self.count(), before)
                self.intent = original

    def test_heads_generation_and_owner_are_rechecked(self):
        proof = self.admission.preview("owner", self.intent)
        with self.assertRaisesRegex(Rejected, "unknown_project"):
            self.start(proof, owner="other")
        self.config["generation"] = 2
        with self.assertRaisesRegex(Rejected, "preview_changed"):
            self.start(proof)
        proof = self.admission.preview("owner", self.intent)
        changed = self.save("tests-edited", "assert value > 0", self.tests)
        with self.assertRaisesRegex(Rejected, "source_changed"):
            self.start(proof)
        self.intent["test_head"] = changed["revision"]
        proof = self.admission.preview("owner", self.intent)
        self.save("source-edited", "value = 3", self.src)
        with self.assertRaisesRegex(Rejected, "source_changed"):
            self.start(proof)
        self.assertEqual(self.count(), 0)

    def test_changed_accepted_intent_and_new_incarnation_fail_closed(self):
        proof = self.admission.preview("owner", self.intent)
        self.start(proof)
        self.intent["language"] = "javascript"
        with self.assertRaisesRegex(Rejected, "conflict"):
            self.start(proof)
        with self.jobs.transaction() as db:
            db.execute("UPDATE metadata SET incarnation=?", ("b" * 32,))
        with self.assertRaisesRegex(Rejected, "ledger_changed"):
            self.start(proof)
        self.assertEqual(self.count(), 1)


    def test_legacy_schema_read_delete_and_quota_rollback(self):
        with self.chats.transaction() as db:
            db.execute("DROP TABLE content.project_code_runs")
            # The version-five fixture predates the artwork tables and scopes.
            for table in ("project_art_approvals", "project_illustrations", "project_art_editions",
                          "project_art_requests", "art_scopes"):
                db.execute(f"DROP TABLE content.{table}")
            db.execute("PRAGMA content.user_version=5")
        self.chats = ConversationStore(self.jobs, b"k" * 32)
        self.admission = CodeAdmission(ProjectStore(self.chats), lambda *_: self.config)
        proof = self.admission.preview("owner", self.intent)
        self.chats.quota = 4096
        with self.assertRaisesRegex(Rejected, "quota"):
            self.start(proof)
        self.assertEqual(self.count(), 0)
        self.chats.quota = 64 * 1024
        job = self.start(proof)["job"]
        result = self.admission.read("owner", self.project, job, proof["incarnation"])
        self.assertEqual(result["state"], "queued")
        self.assertIsNone(result["result"])
        self.projects.handle("owner", "delete", dict(project=self.project, key="delete", version=1), None)
        with self.assertRaisesRegex(Rejected, "unknown_project"):
            self.admission.read("owner", self.project, job, proof["incarnation"])
        with self.chats.transaction(write=False) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM content.project_code_runs").fetchone()[0], 0)

    def test_finish_rechecks_revisions_and_withdrawal_before_storing(self):
        proof = self.admission.preview("owner", self.intent)
        job = self.start(proof)["job"]
        with self.chats.transaction() as db:
            intent, texts = self.admission.claim(db, job)
        self.assertEqual(intent, self.intent)
        self.assertEqual(texts["test"], "assert value == 2")
        self.config = None
        with self.assertRaisesRegex(Rejected, "code_unavailable"), self.chats.transaction() as db:
            self.admission.settle(db, job, "passed", {"stdout": "discard me"})
        with self.chats.transaction() as db:
            self.assertTrue(self.admission.fence(db, job, "stale"))
        run = self.admission.read("owner", self.project, job, proof["incarnation"])
        self.assertEqual(run["state"], "stale")
        self.assertIsNone(run["result"])

    def test_promotion_binds_fingerprint_and_incarnation(self):
        from backend.code_qualification import decision, latest

        inc = self.jobs.context()
        key = (inc, "review", "python", "a" * 64)
        with self.chats.transaction() as db:
            with self.assertRaisesRegex(Rejected, "code_unqualified"):
                decision(db, *key, "promote", None)
            current = decision(db, *key, "pass", None, "b" * 64)
            with self.assertRaisesRegex(Rejected, "qualification_changed"):
                decision(db, *key, "promote", None)
            promoted = decision(db, *key, "promote", current)
            self.assertEqual(latest(db, *key)["evidence"], "b" * 64)
            self.assertIsNone(latest(db, *key[:-1], "c" * 64))
            self.assertIsNone(latest(db, "d" * 32, *key[1:]))
            decision(db, *key, "withdraw", promoted)
            self.assertEqual(latest(db, *key)["decision"], "withdraw")

    def test_matched_restore_fences_pending_and_preserves_checked_history(self):
        from backend.project_backup import checkpoint, restore_stage

        proof = self.admission.preview("owner", self.intent)
        finished = self.start(proof, "finished")["job"]
        pending = self.start(proof, "pending")["job"]
        with self.chats.transaction() as db:
            self.admission.claim(db, finished)
            self.admission.settle(db, finished, "passed", {"stdout": "2"})
        root = Path(self.enterContext(TemporaryDirectory()))
        state = self.jobs.path.parent
        key = state / "local.key"
        key.touch(mode=0o600)
        key.write_bytes(b"k" * 32)
        snapshot = root / "snapshot"
        restored = root / "restored"
        deleted = self.projects.handle("owner", "create", {
            "key": "older-project", "kind": "coding", "title": "Deleted before restore",
        }, None)["id"]
        self.projects.handle("owner", "save", dict(
            project=deleted, key="old-source", entry=None, parent=None,
            title="Module", body="expired = True", kind="source", session=None), None)
        checkpoint(state, key, snapshot)
        self.projects.handle("owner", "delete", dict(project=deleted, key="delete-older", version=1), None)
        restore_stage(state, snapshot, restored)

        jobs = JobLedger(restored / "jobs.sqlite")
        store = ConversationStore(jobs, b"k" * 32)
        admission = CodeAdmission(ProjectStore(store), lambda *_: self.config)
        with self.assertRaisesRegex(Rejected, "ledger_changed"):
            admission.read("owner", self.project, finished, proof["incarnation"])
        self.assertEqual(admission.read("owner", self.project, finished, jobs.context())["result"], {"stdout": "2"})
        self.assertEqual(admission.read("owner", self.project, pending, jobs.context())["state"], "stale")
        with store.transaction(write=False) as db:
            self.assertEqual(db.execute("SELECT sum(reserved) FROM content.project_code_runs").fetchone()[0], 0)
            with self.assertRaisesRegex(Rejected, "unknown_project"):
                ProjectStore.owned(db, "owner", deleted)
            count = db.execute("SELECT count(*) FROM content.project_revisions WHERE body='expired = True'").fetchone()[0]
            self.assertEqual(count, 0)
