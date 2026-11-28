from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from backend.conversations import ConversationStore
from backend.enrollment import Rejected
from backend.job_ledger import JobLedger
from backend.projects import ProjectStore


class ProjectLibraryTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        directory = Path(temp.name)
        JobLedger.initialize(directory / "jobs.sqlite")
        self.jobs = JobLedger(directory / "jobs.sqlite")
        self.chats = ConversationStore(self.jobs, b"x" * 32)
        self.projects = ProjectStore(self.chats)

    def call(self, action, owner="gm", **data):
        return self.projects.handle(owner, action, data, None)

    def test_revision_scope_and_replay(self):
        project = self.call("create", key="create", title="Campaign", kind="campaign")["id"]
        first = self.call("save", project=project, entry=None, parent=None,
                          key="first", title="Quay", body="Blue lantern", kind="place", session=None)
        update = dict(project=project, entry=first["entry"], parent=first["revision"],
                      key="edit", title="Quay", body="Green lantern", kind="place", session=None)
        second = self.call("save", **update)
        self.assertEqual(self.call("save", **update), second)
        with self.assertRaisesRegex(Rejected, "conflict"):
            self.call("save", **{**update, "key": "new"})
        with self.assertRaisesRegex(Rejected, "unknown_project"):
            self.call("entries", owner="other", project=project, before=None)
        self.assertEqual(self.call("search", project=project, query="blue", before=None)["items"], [])
        self.assertEqual(self.call("search", project=project, query="green", before=None)
                         ["items"][0]["body"], "Green lantern")
        self.projects = ProjectStore(ConversationStore(self.jobs, b"x" * 32))
        self.assertEqual([row["body"] for row in self.call("revisions", project=project,
                         entry=first["entry"], before=None)["items"]], ["Green lantern", "Blue lantern"])
        self.call("delete", project=project, version=1, key="delete")
        self.assertEqual(self.call("delete", project=project, version=1, key="delete"), {})
        self.assertEqual(self.call("list", before=None)["items"], [])
        with self.assertRaisesRegex(Rejected, "unknown_project"):
            self.call("create", key="create", title="Campaign", kind="campaign")


    def test_selected_copy_keeps_original_and_survives_original_deletion(self):
        project = self.call("create", key="create", title="Campaign", kind="campaign")["id"]
        chat = self.chats.create("gm", "chat")
        job = self.chats.submit("gm", chat, self.jobs.context(), "turn", None,
                                "general-chat", "original message", False)["job"]
        with self.chats.transaction() as db:
            db.execute("UPDATE main.jobs SET state='succeeded' WHERE id=?", (job,))
            db.execute("INSERT INTO content.segments VALUES (?,1,?,?,?)",
                       (job, "published reply", "digest", "policy"))
        with self.chats.transaction():
            pass
        args = dict(project=project, conversation=chat, selection=[{"job": job, "side": "assistant"}])
        preview = self.projects.handle("gm", "copy-preview", args, "policy")
        self.assertEqual([part["text"] for part in preview["messages"]], ["published reply"])
        commit = dict(**args, preview=preview["preview"], key="copy")
        with self.assertRaisesRegex(Rejected, "unknown_message"):
            self.projects.handle("gm", "copy-chat", commit, "new_policy")
        saved = self.projects.handle("gm", "copy-chat", commit, "policy")
        self.assertEqual(self.projects.handle("gm", "copy-chat", commit, "policy"), saved)
        self.assertEqual(self.chats.read("gm", chat, "policy")["turns"][0]["prompt"], "original message")
        self.chats.delete("gm", chat)
        copy = self.call("read", project=project, entry=saved["entries"][0])
        self.assertEqual(copy["body"], "published reply")
        self.assertEqual(copy["source"], {})

    def test_quota_rejection_keeps_previous_revision_and_allows_retry(self):
        project = self.call("create", key="make", title="Archive", kind="coding")["id"]
        row = dict(project=project, entry=None, parent=None, key="source", title="Source",
                   body="A short excerpt.", kind="source", session=None)
        first = self.call("save", **row)
        with self.chats.transaction(write=False) as db:
            self.chats.quota -= self.chats.remaining(db, "gm") - 512
        edit = dict(row, entry=first["entry"], parent=first["revision"], key="edit", body="a" * 2048)
        with self.assertRaisesRegex(Rejected, "quota"):
            self.call("save", **edit)
        unchanged = self.call("read", project=project, entry=first["entry"])
        self.assertEqual(unchanged["revision"], first["revision"])
        edit["body"] = "Reviewed source."
        retry = self.call("save", **edit)
        self.assertGreater(retry["revision"], first["revision"])
