"""Check research admission and recovery authority with private temporary state."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from backend.conversations import ConversationStore
from backend.enrollment import Rejected
from backend.job_ledger import JobLedger
from backend.orbstack_recovery import HostSupervisor
from backend.research_qualification import CHECKS, ResearchQualification
import test_orbstack_recovery


class ResearchOperationsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.ledger = self.root / "jobs.sqlite"
        JobLedger.initialize(self.ledger)
        self.chats = ConversationStore(JobLedger(self.ledger), b"x" * 32)
        self.config, self.revision = "a" * 64, "b" * 64
        self.qualification = ResearchQualification(self.chats, self.config)
        self.profile = {"revision": self.revision}
        self.report = dict(configuration=self.config, profile=self.revision, suite="fios-research-v1",
                           cases=[True] * 14, checks=dict.fromkeys(CHECKS, True), evidence="c" * 64,
                           quality=dict(supported_claims=19, material_claims=20, answerable_elapsed_ms=[100] * 10))
        self.scope = dict(question="Public population report", queries=["population"],
                          origins=["https://fios-fixture.org"])

    def test_promotion_requires_the_same_passed_trial(self):
        with self.chats.transaction() as db:
            failed = {**self.report, "quality": {**self.report["quality"], "supported_claims": 18}}
            with self.assertRaisesRegex(Rejected, "invalid_research_report"):
                self.qualification.arm(db, self.profile, failed, self.scope)
            self.qualification.arm(db, self.profile, self.report, self.scope)
            self.assertEqual(self.qualification.trial(db, self.profile)["state"], "armed")
            with self.assertRaisesRegex(Rejected, "research_trial_required"):
                self.qualification.record(db, self.profile, self.report)
            db.execute("UPDATE research_trial SET state='passed'")
            with self.assertRaisesRegex(Rejected, "research_trial_required"):
                self.qualification.record(db, self.profile, {**self.report, "evidence": "d" * 64})
            self.qualification.record(db, self.profile, self.report)
            first = self.qualification(db, self.profile)
            self.qualification.record(db, self.profile, self.report)
            self.assertNotEqual(first, self.qualification(db, self.profile))
            self.assertIsNone(ResearchQualification(self.chats, "e" * 64)(db, self.profile))

    def test_budgeted_profile_requires_passing_quality_at_each_effort(self):
        levels = {"low": 64, "medium": 128, "high": 256, "extra-high": 512}
        profile = {**self.profile, "settings": {"thinking_budgets": levels}}
        with self.assertRaisesRegex(Rejected, "invalid_research_report"):
            self.qualification.validate(profile, self.report)
        result = {"cases": self.report["cases"], "quality": self.report["quality"]}
        report = {**self.report, "levels": dict.fromkeys(levels, result)}
        self.qualification.validate(profile, report)
        report["levels"]["high"] = {**result, "cases": [True] * 13 + [False]}
        with self.assertRaisesRegex(Rejected, "invalid_research_report"):
            self.qualification.validate(profile, report)

    def test_reader_recovers_only_while_research_and_search_are_enabled(self):
        base = test_orbstack_recovery.OrbStackRecoveryTests()
        base.setUp()
        self.addCleanup(base.doCleanups)
        compose = self.root / "research.yaml"
        compose.write_text("services: {}")

        class Budget:
            def reserve(self, service):
                if service != "research-reader":
                    raise AssertionError(service)
                return "allowed"

        supervisor = HostSupervisor(base.recovery, Budget(), research_reader=compose,
                                    search_ledger=self.ledger, probe=lambda _: False)
        self.assertEqual(supervisor.check()["research-reader"], "stopped")
        with self.chats.transaction() as db:
            incarnation = self.chats.jobs.incarnation(db)
            db.execute("INSERT INTO research_qualification VALUES (1,?,?,?,'fixture')",
                       (self.config, self.revision, incarnation))
        self.assertEqual(supervisor.check()["research-reader"], "stopped")
        with self.chats.transaction() as db:
            db.execute("INSERT INTO search_qualifications VALUES (?,?,?,?,?,?,?)",
                       ("search", incarnation, "config", "workflow", "policy", "trial", "report"))
        self.assertEqual(supervisor.check()["research-reader"], "recovering")
        with self.chats.transaction() as db:
            db.execute("DELETE FROM research_qualification")
        self.assertEqual(supervisor.check()["research-reader"], "stopped")

    def test_restore_keeps_post_checkpoint_debits_and_fences_staged_runs(self):
        from backend.project_backup import checkpoint, restore_stage

        state = self.root
        key = state / "inference.key"
        key.touch(mode=0o600)
        key.write_bytes(b"x" * 32)
        with self.chats.transaction() as db:
            self.qualification.arm(db, self.profile, self.report, self.scope)
            before = self.chats.jobs.incarnation(db)
        backup = state / "checkpoint"
        checkpoint(state, key, backup)
        with self.chats.transaction() as db:
            db.execute("INSERT INTO main.research_debits VALUES ('charged','owner','run',?)",
                       (self.chats.jobs.wall(),))
        restored = state / "restored"
        restore_stage(state, backup, restored)
        chats = ConversationStore(JobLedger(restored / "jobs.sqlite"), b"x" * 32)
        with chats.transaction(write=False) as db:
            self.assertNotEqual(chats.jobs.incarnation(db), before)
            self.assertIsNone(ResearchQualification(chats, self.config).trial(db, self.profile))
            self.assertEqual(db.execute("SELECT id FROM main.research_debits").fetchone()[0], "charged")
