from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import json
import time
import unittest

from backend.conversations import ConversationStore
from backend.enrollment import Rejected
from backend.job_ledger import JobLedger
from backend.project_handouts import HandoutService
from backend.projects import ProjectStore


class HandoutTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        JobLedger.initialize(directory / "jobs.sqlite")
        self.jobs = JobLedger(directory / "jobs.sqlite")
        projects = ProjectStore(ConversationStore(self.jobs, b"x" * 32))
        self.project = projects.handle("owner", "create", dict(title="Test", kind="campaign", key="create"), None)["id"]
        saved = projects.handle("owner", "save", dict(project=self.project, entry=None, parent=None,
                                key="entry", title="Letter", body="Go to the quay.", kind="handout", session=None), None)
        self.entry = saved["entry"]
        self.begin, self.release = Event(), Event()
        self.calls = []
        self.addCleanup(self.release.set)

        def check(*args):
            self.calls.append(args)
            self.begin.set()
            return self.release.wait(3)

        self.service = HandoutService(projects, check, lambda: "policy")

    def call(self, action, owner="owner", **data):
        return self.service.handle(owner, "handout-" + action, dict(project=self.project, **data), "policy")

    def submit(self):
        candidate = self.call("candidate", entry=self.entry)
        request = dict(entry=self.entry, preview=candidate["preview"], incarnation=candidate["incarnation"], key="approve")
        receipt = self.call("approve", **request)
        self.assertTrue(self.begin.wait(1))
        self.assertEqual(self.call("approve", **request), receipt)
        self.assertEqual(receipt["state"], "pending")
        return request

    def status(self, request):
        return self.call("approval-status", incarnation=request["incarnation"], key=request["key"])

    def settle(self, request, expected):
        self.release.set()
        deadline = time.monotonic() + 2
        while self.status(request)["state"] == "pending" and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.status(request)["state"], expected)
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(self.service.worker.acquire(timeout=1))
        self.service.worker.release()

    def test_replay_and_exact_export(self):
        request = self.submit()
        with self.assertRaisesRegex(Rejected, "unknown_project"):
            self.call("approval-status", owner="other", incarnation=request["incarnation"], key=request["key"])
        with self.assertRaisesRegex(Rejected, "stale_edition"):
            self.call("download", entry=self.entry, preview=request["preview"])
        self.settle(request, "approved")
        purpose, payload, revision = self.calls[0]
        self.assertEqual((purpose, revision), ("answer", "policy"))
        self.assertEqual(json.loads(payload), {
            "request": "Review this standalone Project edition for publication.",
            "answer": "Letter\n\nGo to the quay.\n",
        })
        self.assertEqual(self.call("download", entry=self.entry, preview=request["preview"])["text"],
                         "Letter\n\nGo to the quay.\n")

    def test_withdrawal_fences_a_late_approval(self):
        request = self.submit()
        self.call("withdraw", entry=self.entry, preview=request["preview"])
        self.settle(request, "stale")
        with self.assertRaisesRegex(Rejected, "stale_edition"):
            self.call("download", entry=self.entry, preview=request["preview"])


    def test_source_withdrawal_during_derived_approval_prevents_export(self):
        projects = self.service.projects
        clue = projects.handle("owner", "save", dict(project=self.project, entry=None, parent=None,
            key="clue", title="Clue", body="A silver lantern hangs above the door.", kind="note", session=None),
            "policy")
        candidate = self.call("candidate", entry=clue["entry"])
        source_request = dict(entry=clue["entry"], preview=candidate["preview"],
                              incarnation=candidate["incarnation"], key="approve-source")
        source = self.call("approve", **source_request)
        self.assertTrue(self.begin.wait(1))
        self.settle(source_request, "approved")
        self.calls.clear()
        self.begin.clear()
        self.release.clear()
        lineage = json.dumps({"audience": "player", "revisions": [[clue["entry"], clue["revision"]]],
                              "approvals": {clue["entry"]: source["id"]}})
        with projects.chats.transaction() as db:
            derived = projects.save(db, self.project, dict(entry=None, parent=None, title="Derived handout",
                body="Look for the silver lantern.", kind="handout", session=None), source=lineage)
        self.entry = derived["entry"]
        request = self.submit()
        self.call("withdraw", entry=clue["entry"], preview=candidate["preview"])
        self.settle(request, "stale")
        with self.assertRaisesRegex(Rejected, "stale_edition"):
            self.call("download", entry=self.entry, preview=request["preview"])
