from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest

from backend.chat_dispatch import Dispatch
from backend.conversations import ConversationStore
from backend.enrollment import Rejected
from backend.job_ledger import JobLedger
from backend.search_service import SearchService


class SearchServiceTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        JobLedger.initialize(root / "jobs.sqlite")
        self.jobs = JobLedger(root / "jobs.sqlite")
        self.profile = {"revision": "qualified-test", "output": 128, "policy": "fixture"}
        catalog = SimpleNamespace(active=lambda _db, alias: (
            self.profile if alias == "general-chat" else None))
        self.chats = ConversationStore(self.jobs, b"x" * 32, catalog=catalog)
        self.requests = []
        self.started = threading.Event()
        self.release = threading.Event()

        def search(query, *, before_send, cancelled):
            with before_send():
                self.requests.append(query)
                self.started.set()
            self.release.wait(3)
            return [{"id": "S1", "title": "A public source", "excerpt": "Fixture evidence.",
                     "url": "https://example.org/report", "retrieved": "2026-11-28", "published": None}]

        self.scheduler = SimpleNamespace(catalog=catalog, enrollment=SimpleNamespace(lock=threading.RLock()),
                                         dispatch=SimpleNamespace(conversations=self.chats, checker=lambda *_: True))
        self.service = SearchService(self.scheduler, SimpleNamespace(search=search),
                                     "provider-v1", ["fixture"], lambda *_: True)
        self.addCleanup(self.service.close)
        self.addCleanup(self.release.set)
        self.chat = self.chats.create("owner", "chat")
        with self.chats.transaction(write=False) as db:
            self.incarnation = self.jobs.incarnation(db)

    def preview(self):
        return self.service.handle("owner", "search-preview", {
            "id": self.chat, "incarnation": self.incarnation, "parent": None, "alias": "general-chat",
            "key": "preview", "prompt": "Do not forward PRIVATE-CANARY", "query": "Public query",
        })

    def test_confirm_replay_sends_only_query_and_enqueues_once(self):
        preview = self.preview()
        self.assertEqual(self.requests, [])
        request = {"id": self.chat, "receipt": preview["id"]}
        with self.assertRaisesRegex(Rejected, "unknown_conversation"):
            self.service.handle("other", "search-confirm", request)
        self.service.handle("owner", "search-confirm", request)
        self.assertTrue(self.started.wait(2))
        self.service.handle("owner", "search-confirm", request)
        self.release.set()
        self.service.close()
        outcome = self.service.handle("owner", "search-status", request)
        self.assertEqual(outcome["state"], "answering")
        with self.chats.transaction(write=False) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM main.jobs").fetchone()[0], 1)
            prompt = Dispatch.prompt(db, outcome["job"], self.profile)
            self.assertIn("Fixture evidence", prompt)
            self.assertNotIn("https://example.org", prompt)
        self.assertEqual(self.requests, ["Public query"])

    def test_cancelled_provider_result_cannot_enqueue(self):
        preview = self.preview()
        request = {"id": self.chat, "receipt": preview["id"]}
        self.service.handle("owner", "search-confirm", request)
        self.assertTrue(self.started.wait(2))
        self.assertEqual(self.service.handle("owner", "search-cancel", request)["state"], "cancelled")
        self.release.set()
        self.service.close()
        with self.chats.transaction(write=False) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM main.jobs").fetchone()[0], 0)

    def test_trial_requires_admin_grant_for_fixed_public_query(self):
        from backend.search_qualification import CHECKS, SUITE, WORKFLOW
        from backend.search_service import PUBLIC_FIXTURE, PUBLIC_QUESTION, TRIAL_OWNER

        trial_chat = self.chats.create(TRIAL_OWNER, "trial-chat")
        preview = self.service.handle(TRIAL_OWNER, "search-preview", {
            "id": trial_chat, "incarnation": self.incarnation, "parent": None, "alias": "general-chat",
            "key": "trial", "prompt": PUBLIC_QUESTION, "query": PUBLIC_FIXTURE,
        })
        data = {"id": trial_chat, "receipt": preview["id"]}
        with self.assertRaisesRegex(Rejected, "search_trial_unavailable"):
            self.service.handle(TRIAL_OWNER, "search-confirm", data)
        with self.assertRaisesRegex(Rejected, "unknown_conversation"):
            self.service.handle("owner", "search-confirm", data)
        report = dict(profile=self.profile["revision"], policy=self.profile["policy"],
                      suite=SUITE, workflow=WORKFLOW, configuration="provider-v1",
                      cases=[True] * 14, checks=dict.fromkeys(CHECKS, True))
        self.service.operator("search-operator-approve", dict(action="search-operator-approve",
                                                              receipt=preview["id"], report=report))
        self.service.handle(TRIAL_OWNER, "search-confirm", data)
        self.assertTrue(self.started.wait(2))
        self.service.handle(TRIAL_OWNER, "search-confirm", data)
        self.assertEqual(self.requests, [PUBLIC_FIXTURE])

    def test_cancelled_model_answer_cannot_publish_citations(self):
        preview = self.preview()
        request = {"id": self.chat, "receipt": preview["id"]}
        self.service.handle("owner", "search-confirm", request)
        self.assertTrue(self.started.wait(2))
        self.release.set()
        self.service.close()
        job = self.service.handle("owner", "search-status", request)["job"]
        with self.chats.transaction() as db:
            self.jobs.transition(db, job, "preparing", "test")
            self.jobs.transition(db, job, "running", "test")
        self.scheduler.stop = lambda db, row, outcome, reason: self.jobs.transition(
            db, row["id"], outcome, reason)
        self.assertEqual(self.service.handle("owner", "search-cancel", request)["state"], "cancelled")
        with self.assertRaisesRegex(Rejected, "fenced"):
            self.chats.publish(job, "Fixture evidence [S1].", "fixture", lambda *_: True, lambda *_: None)
        turn, = self.chats.read("owner", self.chat, "fixture")["turns"]
        self.assertEqual(turn["answer"], "")
        self.assertNotIn("sources", turn)

    def test_citations_publish_with_the_answer_and_require_current_policy(self):
        preview = self.preview()
        request = {"id": self.chat, "receipt": preview["id"]}
        self.service.handle("owner", "search-confirm", request)
        self.assertTrue(self.started.wait(2))
        self.release.set()
        self.service.close()
        job = self.service.handle("owner", "search-status", request)["job"]
        with self.chats.transaction() as db:
            self.jobs.transition(db, job, "preparing", "test")
            self.jobs.transition(db, job, "running", "test")
        approve, authorize = lambda *_: True, lambda *_: None
        with self.assertRaisesRegex(Rejected, "citation_invalid"):
            self.chats.publish(job, "Unsupported reference [S2].", "fixture", approve, authorize)
        with self.assertRaisesRegex(Rejected, "citation_invalid"):
            self.chats.publish(job, "A valid cite [S1] and an unsupported group [S1, S2].",
                               "fixture", approve, authorize)
        self.chats.publish(job, "Fixture evidence supports this [S1].", "fixture", approve, authorize)
        self.assertFalse(self.chats.read("owner", self.chat, "fixture")["turns"][0]["answer"])
        with self.chats.transaction() as db:
            self.jobs.transition(db, job, "succeeded", "test")
        turn, = self.chats.read("owner", self.chat, "fixture")["turns"]
        self.assertEqual(turn["sources"][0]["id"], "S1")
        current, = self.chats.read("owner", self.chat, "different-policy")["turns"]
        self.assertEqual(current["answer"], "")
        self.assertNotIn("sources", current)

    def test_contextual_query_policy_denial_does_not_reach_provider(self):
        import json

        checked = []

        def policy(purpose, text, revision):
            checked.append((purpose, json.loads(text), revision))
            return False

        self.scheduler.dispatch.checker = policy
        preview = self.preview()
        self.service.handle("owner", "search-confirm", {"id": self.chat, "receipt": preview["id"]})
        self.service.close()
        self.assertEqual(checked, [("input", {"web_search_query": "Public query",
                                              "question": "Do not forward PRIVATE-CANARY"}, "fixture")])
        self.assertEqual(self.requests, [])
        self.assertEqual(self.service.store.status("owner", self.chat, preview["id"])["state"], "withheld")
