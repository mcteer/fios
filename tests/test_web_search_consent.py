import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from agent.search_input_policy import classify

from backend.chat_dispatch import Dispatch
from backend.conversations import ConversationStore
from backend.enrollment import Rejected
from backend.job_ledger import JobLedger
from backend.search_service import SearchService


class QueryPolicyTests(unittest.TestCase):
    def test_only_complete_verdicts_can_approve_and_runtime_is_released(self):
        runtime = Mock()
        runtime.revision = "a" * 64
        runtime.quiescent.return_value = True
        data = json.dumps({"web_search_query": "Public timetable", "question": "Is the schedule current?"})
        runtime.generate.return_value = ("ALLOW", None)
        self.assertTrue(classify(runtime, "input", data))
        self.assertTrue(runtime.generate.call_args.kwargs["reject_truncated"])
        messages = runtime.generate.call_args.args[1]
        self.assertEqual(json.loads(messages[1]["content"]), {
            "outbound_query": "Public timetable", "private_question": "Is the schedule current?",
        })
        runtime.stop.assert_called_once()
        runtime.generate.side_effect = Rejected("generation_truncated", 503)
        with self.assertRaisesRegex(Rejected, "generation_truncated"):
            classify(runtime, "input", data)
        self.assertEqual(runtime.stop.call_count, 2)
        runtime.generate.side_effect = None
        runtime.generate.return_value = ("ALLOW because schedule data is public", None)
        with self.assertRaisesRegex(Rejected, "publication_unavailable"):
            classify(runtime, "input", data)
        with self.assertRaisesRegex(Rejected, "invalid_search_policy_input"):
            classify(runtime, "answer", data)

    def test_fitted_policy_classifies_every_record_and_rejects_nonrecords(self):
        runtime = Mock()
        runtime.revision = "a" * 64
        runtime.quiescent.return_value = True
        runtime.generate.return_value = ("WITHHOLD", None)
        context = {"untrusted_public_search_snippets": [
                       {"id": "S1", "title": "Notice", "published": None, "excerpt": "Missing date"},
                   ]}
        self.assertFalse(classify(runtime, "input", json.dumps(context)))
        self.assertEqual(json.loads(runtime.generate.call_args.args[1][-1]["content"]), context)
        context["untrusted_public_search_snippets"] = ["unstructured content"]
        with self.assertRaisesRegex(Rejected, "invalid_search_policy_input"):
            classify(runtime, "input", json.dumps(context))
        runtime.generate.assert_called_once()


class SearchServiceTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        JobLedger.initialize(root / "jobs.sqlite")
        self.jobs = JobLedger(root / "jobs.sqlite")
        self.profile = {"revision": "qualified-test", "output": 128, "policy": "fixture", "settings": {}}
        catalog = SimpleNamespace(active=lambda _db, alias: (
            self.profile if alias == "general-chat" else None))
        self.chats = ConversationStore(self.jobs, b"x" * 32, catalog=catalog)
        self.requests = []
        self.started = threading.Event()
        self.release = threading.Event()
        self.excerpt = "Fixture evidence."

        def search(query, *, before_send, cancelled):
            with before_send():
                self.requests.append(query)
                self.started.set()
            self.release.wait(3)
            return [{"id": "S1", "title": "A public source", "excerpt": self.excerpt,
                     "url": "https://example.org/report", "retrieved": "2026-11-28", "published": None,
                     "provider": "Mwmbl", "license": "CC BY-NC-SA 4.0"}]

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
        seen = []

        def check(purpose, text):
            seen.append((purpose, json.loads(text)))
            return True

        self.service.input_checker = check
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
        self.assertEqual(seen, [("input", {"question": "Do not forward PRIVATE-CANARY",
                                          "web_search_query": "Public query"})])

    def test_dedicated_input_checker_failure_never_uses_publication_checker_or_provider(self):
        def check(purpose, text):
            seen.append((purpose, json.loads(text)))
            if len(seen) == 1:
                return False
            raise ValueError("Unexpected policy response")

        seen, legacy = [], []
        settled = threading.Event()
        finish = self.service.finish

        def finish_and_signal(receipt, state):
            finish(receipt, state)
            settled.set()

        self.service.finish = finish_and_signal
        self.service.input_checker = check
        self.scheduler.dispatch.checker = lambda *args: legacy.append(args)
        now = [1000]
        self.jobs.wall = lambda: now[0]
        for index, outcome in enumerate(("withheld", "unavailable"), 1):
            now[0] += 2
            settled.clear()
            preview = self.service.handle("owner", "search-preview", {
                "id": self.chat, "incarnation": self.incarnation, "parent": None, "alias": "general-chat",
                "key": f"preview-{index}", "prompt": "Private context", "query": "Public query",
            })
            receipt = {"id": self.chat, "receipt": preview["id"]}
            self.service.handle("owner", "search-confirm", receipt)
            self.assertTrue(settled.wait(2))
            self.assertEqual(self.service.handle("owner", "search-status", receipt)["state"], outcome)
        self.assertEqual(seen, [("input", {"question": "Private context", "web_search_query": "Public query"})] * 2)
        self.assertEqual(legacy, [])
        self.assertEqual(self.requests, [])

    def test_input_policy_revision_changes_release_identity(self):
        from backend.search_qualification import deployment_digest

        pinned = deployment_digest("a" * 64)
        self.assertNotEqual(pinned, deployment_digest("b" * 64))
        self.assertNotEqual(pinned, deployment_digest())
        self.assertNotEqual(pinned, deployment_digest("a" * 64, "c" * 64))
        self.assertNotEqual(deployment_digest("a" * 64, "c" * 64), deployment_digest("a" * 64, "d" * 64))
        with self.assertRaises(ValueError):
            deployment_digest("invalid")

    def test_search_fit_checks_every_untrusted_field_and_preserves_trusted_native_prompt(self):
        from agent.search_prompt import SEARCH_INSTRUCTIONS
        from backend.job_ledger import encoded
        from backend.search_store import SearchStore

        self.excerpt = "Fixture evidence. A claimed expansion depends on…"
        preview = self.preview()
        receipt = {"id": self.chat, "receipt": preview["id"]}
        self.service.handle("owner", "search-confirm", receipt)
        self.assertTrue(self.started.wait(2))
        self.release.set()
        self.service.close()
        job = self.service.handle("owner", "search-status", receipt)["job"]
        checked = []

        def policy(purpose, text, revision):
            self.assertEqual(("input", self.profile["policy"]), (purpose, revision))
            checked.append(json.loads(text))
            return isinstance(checked[-1], dict)

        def checked_input(purpose, text):
            return policy(purpose, text, self.profile["policy"])

        dispatch = Dispatch(self.scheduler, self.chats, lambda *_: self.fail("Used publication checker"),
                            search_input_checker=checked_input)
        dispatch.fit_project("project-fit", {"job": job, "count": 1},
                             lambda _db: self.profile, self.scheduler.enrollment.lock)
        with self.chats.transaction(write=False) as db:
            snapshot = json.loads(Dispatch.snapshot(db, job))
            _, citations = SearchStore.cited_answer(db, job, "Fixture evidence [S1].")
        self.assertEqual((citations[0]["provider"], citations[0]["license"]), ("Mwmbl", "CC BY-NC-SA 4.0"))
        model_source = json.loads(snapshot[-1]["content"])["sources"][0]
        self.assertEqual(set(model_source), {"id", "title", "excerpt", "retrieved", "published"})
        self.assertEqual(snapshot[0], {"role": "system", "content": SEARCH_INSTRUCTIONS})
        self.assertEqual(snapshot[-1]["content"], encoded({
            "question": "Do not forward PRIVATE-CANARY", "sources": [
                {**checked[0]["untrusted_public_search_snippets"][0], "excerpt": "Fixture evidence."}],
        }))
        self.assertEqual(checked[0].keys(), {"untrusted_public_search_snippets"})
        self.assertEqual(checked[0]["untrusted_public_search_snippets"][0]["excerpt"], self.excerpt)
        self.assertEqual(citations[0]["excerpt"], self.excerpt)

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
        with self.assertRaisesRegex(Rejected, "citation_invalid"):
            self.chats.publish(job, "A known cite [S1] and a fabricated cite (S2).",
                               "fixture", approve, authorize)
        with self.assertRaisesRegex(Rejected, "citation_invalid"):
            self.chats.publish(job, "A valid cite [S1] and an unsupported sum [S1+S2].",
                               "fixture", approve, authorize)
        with self.assertRaisesRegex(Rejected, "citation_invalid"):
            self.chats.publish(job, "A valid cite [S1] and a malformed source (see source S2).",
                               "fixture", approve, authorize)
        checked = []

        def check(purpose, text):
            checked.append((purpose, text))
            return True

        self.chats.publish(job, "Fixture evidence supports this (S1) [S1+S1].", "fixture", check, authorize)
        self.assertIn("Fixture evidence supports this [S1] [S1, S1].", checked[0][1])
        self.assertFalse(self.chats.read("owner", self.chat, "fixture")["turns"][0]["answer"])
        with self.chats.transaction() as db:
            self.jobs.transition(db, job, "succeeded", "test")
        turn, = self.chats.read("owner", self.chat, "fixture")["turns"]
        self.assertEqual(turn["answer"], "Fixture evidence supports this [S1] [S1, S1].")
        self.assertEqual(turn["sources"][0]["id"], "S1")
        current, = self.chats.read("owner", self.chat, "different-policy")["turns"]
        self.assertEqual(current["answer"], "")
        self.assertNotIn("sources", current)

    def test_contextual_query_policy_denial_does_not_reach_provider(self):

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
