from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from backend.chat_dispatch import Dispatch
from backend.conversations import ConversationStore
from backend.enrollment import Ledger, Rejected
from backend.job_ledger import JobLedger
from backend.model_catalog import Catalog, Profile
from backend.project_generation import ProjectGeneration, current
from backend.project_modes import PRESET, SUITE, record
from backend.projects import ProjectStore
from backend.scheduler import Scheduler


class ProjectGenerationTests(unittest.TestCase):
    def setUp(self):
        state = Path(self.enterContext(TemporaryDirectory())) / "state"
        Ledger.initialize(state)
        JobLedger.initialize(state / "jobs.sqlite")
        self.jobs = JobLedger(state / "jobs.sqlite")
        self.jobs.migrate()
        self.catalog = Catalog(self.jobs, synthetic=True)
        self.policy = "d" * 64
        self.profile = Profile.parse(dict(alias="general-chat", host_class="m4-pro-mini", artifact="a"*64,
            engine="b"*64, template="c"*64, policy=self.policy, evaluation="e"*64, license="Apache-2.0",
            context=4096, output=512, settings={"temperature": 0}))
        self.catalog.record(self.profile, dict(slot="fios-core", peak_bytes=1000, passed=True, synthetic=True))
        self.catalog.change("general-chat", None, self.profile.revision, synthetic=True)
        self.chats = ConversationStore(self.jobs, b"a" * 32, catalog=self.catalog)
        self.scheduler = Scheduler(self.jobs, Ledger(state), catalog=self.catalog)
        self.scheduler.dispatch = Dispatch(self.scheduler, self.chats, lambda *_: True, policy_revision=self.policy)
        self.projects = ProjectStore(self.chats)
        self.service = ProjectGeneration(self.projects, self.scheduler)
        self.project = self.projects.handle("gm", "create", dict(title="Campaign", kind="campaign", key="create"),
                                            self.policy)["id"]
        self.data = dict(project=self.project, mode="session", alias="general-chat", brief="Prepare the quay.",
                         required=[], incarnation=self.jobs.context(), key="generate")

    def grant_for_fixture(self, mode, result="pass"):
        # Fixtures exercise dispatch without allowing synthetic report import.
        with self.jobs.transaction() as db:
            db.execute("""INSERT INTO project_mode_decisions(incarnation,mode,profile,preset,policy,suite,result)
                          VALUES (?,?,?,?,?,?,?)""",
                       (self.jobs.incarnation(db), mode, self.profile.revision, PRESET, self.policy, SUITE, result))

    def submit(self):
        return self.service.handle("gm", "generate", self.data, self.policy)

    def test_owned_draft_uses_the_same_workspace_order_as_text(self):
        self.grant_for_fixture("session")
        thread = self.chats.create("gm", "bound-thread", project=self.project)
        private = self.chats.create("gm", "private-thread")
        with self.assertRaisesRegex(Rejected, "unknown_project"):
            self.service.handle("gm", "generate", {**self.data, "thread": private}, self.policy)
        request = {**self.data, "thread": thread}
        draft = self.service.handle("gm", "generate", request, self.policy)
        self.assertEqual(self.service.handle("gm", "generate", request, self.policy), draft)
        text = self.chats.submit("gm", thread, self.jobs.context(), "after-draft", None, "general-chat",
                                 "Summarize the location.", False)
        items = self.chats.workspace("gm", thread, self.policy)["items"]
        self.assertEqual(items[0], {"id": draft["job"], "kind": "draft", "mode": "session"})
        self.assertEqual(items[1]["id"], text["job"])
        self.assertEqual(items[1]["kind"], "turn")
        self.assertEqual(self.chats.workspace("gm", private, self.policy)["items"], [])

    def test_missing_qualification_refuses_enqueue_and_withdrawal_fences_existing_job(self):
        with self.assertRaisesRegex(Rejected, "mode_unqualified"):
            self.submit()
        self.assertEqual(self.scheduler.describe("gm"), [])
        with self.assertRaisesRegex(Rejected, "invalid_evidence"):
            record(self.catalog, {}, self.policy)
        self.grant_for_fixture("session")
        job = self.submit()["job"]
        self.assertEqual(self.submit()["job"], job)
        self.assertEqual(self.chats.history("gm", self.policy)["conversations"], [])
        self.data.update(mode="campaign", key="other")
        with self.assertRaisesRegex(Rejected, "mode_unqualified"):
            self.submit()
        self.grant_for_fixture("session", "withdraw")
        self.grant_for_fixture("session")
        result = self.service.handle("gm", "generation-status", dict(project=self.project, job=job), self.policy)
        self.assertEqual(result, {"state": "stale"})

    def test_source_change_fences_frozen_context(self):
        source = dict(project=self.project, entry=None, parent=None, key="recap", title="Recap",
                      body="The quay is sealed.", kind="recap", session=1)
        entry = self.projects.handle("gm", "save", source, self.policy)
        self.grant_for_fixture("session")
        job = self.submit()["job"]
        with self.chats.transaction(write=False) as db:
            text = self.scheduler.dispatch.prompt(db, job, {})
        self.assertIn("The quay is sealed.", text)
        source.update(entry=entry["entry"], parent=entry["revision"], key="changed", body="The quay is open.")
        self.projects.handle("gm", "save", source, self.policy)
        with self.chats.transaction(write=False) as db:
            with self.assertRaisesRegex(Rejected, "fenced"):
                current(db, job)

    def test_player_generation_excludes_private_corpus_and_fences_withdrawal(self):
        from backend.project_handouts import HandoutService
        from threading import Event

        public = self.projects.handle("gm", "save", dict(project=self.project, entry=None, parent=None,
            key="public", title="Quay clues", body="A brass lantern hangs above the quay.",
            kind="note", session=None), self.policy)["entry"]
        hidden = self.projects.handle("gm", "save", dict(project=self.project, entry=None, parent=None,
            key="secret", title="Quay secret", body="GM-CANARY-900 is the villain.",
            kind="canon", session=None), self.policy)["entry"]
        self.grant_for_fixture("handout")
        self.data.update(mode="handout", brief=hidden)
        with self.assertRaisesRegex(Rejected, "unknown_entry"):
            self.submit()

        done = Event()
        checks = HandoutService(self.projects, lambda *_: done.set() or True, lambda: self.policy)
        selection = dict(project=self.project, entry=public)
        candidate = checks.handle("gm", "handout-candidate", selection, self.policy)
        approval = dict(**selection, preview=candidate["preview"], incarnation=self.jobs.context(), key="allow")
        checks.handle("gm", "handout-approve", approval, self.policy)
        self.assertTrue(done.wait(1))
        self.assertTrue(checks.worker.acquire(timeout=2))
        checks.worker.release()
        self.data.update(brief=public)
        job = self.submit()["job"]
        with self.chats.transaction(write=False) as db:
            prompt = self.scheduler.dispatch.prompt(db, job, {})
        self.assertIn("brass lantern", prompt)
        self.assertNotIn("GM-CANARY-900", prompt)
        checks.handle("gm", "handout-withdraw", dict(**selection, preview=candidate["preview"]), self.policy)
        with self.chats.transaction(write=False) as db:
            with self.assertRaisesRegex(Rejected, "fenced"):
                current(db, job)
        checks.handle("gm", "handout-approve", {**approval, "key": "approve-again"}, self.policy)
        self.assertTrue(checks.worker.acquire(timeout=2))
        checks.worker.release()
        with self.chats.transaction(write=False) as db:
            with self.assertRaisesRegex(Rejected, "fenced"):
                current(db, job)

    def test_worker_draft_requires_explicit_review_before_project_changes(self):
        from base64 import b64encode
        from backend.job_protocol import local

        self.grant_for_fixture("session")
        for kind, key, body in (("recap", "recap", "Required quay recap."),
                                ("note", "optional", "Optional quay reference.")):
            self.projects.handle("gm", "save", dict(project=self.project, entry=None, parent=None,
                key=key, title=key, body=body, kind=kind, session=1 if kind == "recap" else None), self.policy)
        job = self.submit()["job"]
        session = self.scheduler.open_local_session()
        self.scheduler.local_capacity(session, dict(sequence=1, sampled_at=int(self.scheduler.enrollment.wall()),
            available_bytes=10000, resident_revision=None, pressure="normal", memory_bytes=10000))
        with self.jobs.transaction() as db:
            assignment = self.scheduler.poll(db, "fios-core", session)
        grant = {name: assignment[name] for name in ("job", "grant", "epoch", "generation")}
        self.assertEqual(grant["job"], job)
        process = dict(version=1, node="fios-core", session=session, **grant)
        local(self.scheduler, "ready", process)

        def worker(action, **fields):
            return self.scheduler.dispatch.handle(action, "fios-core", session,
                {**grant, **fields}, authorize_peer=lambda: None)

        with self.assertRaisesRegex(Rejected, "context_not_checked"):
            worker("prompt", cursor=0)
        worker("project-options", cursor=0)
        from base64 import b64decode

        with self.assertRaisesRegex(Rejected, "invalid"):
            worker("project-fit", count=0)
        worker("project-fit", count=1)
        worker("project-fit", count=1)
        text = b64decode(worker("prompt", cursor=0)["data"])
        self.assertIn(b"Required quay recap", text)
        self.assertNotIn(b"Optional quay reference", text)
        worker("append", sequence=0, data=b64encode(b"Proposed quay scene.").decode())
        worker("publish", frames=1)
        self.assertIsNone(self.service.handle("gm", "generation-status",
                          dict(project=self.project, job=job), self.policy)["answer"])
        local(self.scheduler, "finish", {**process, "result": "ok"})
        status = self.service.handle("gm", "generation-status", dict(project=self.project, job=job), self.policy)
        self.assertEqual(status["answer"], "Proposed quay scene.")
        scope = dict(project=self.project, before=None)
        self.assertEqual(len(self.projects.handle("gm", "entries", scope, self.policy)["items"]), 2)
        self.assertEqual(status["omitted"], 1)
        review = dict(project=self.project, job=job, outcome="accept", title="Quay scene",
                      body="Edited approved scene.", key="accept")
        result = self.service.handle("gm", "generation-review", review, self.policy)
        self.assertEqual(self.service.handle("gm", "generation-review", review, self.policy), result)
        accepted = self.projects.handle("gm", "read", dict(project=self.project, entry=result["entry"]), self.policy)
        self.assertEqual(accepted["body"], "Edited approved scene.")
        self.assertEqual(accepted["generation"]["job"], job)
