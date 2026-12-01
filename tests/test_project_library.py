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

    def test_new_project_needs_only_a_name_and_optional_memory(self):
        for mode in (None, "default"):
            args = {"key": f"trip-{mode}", "title": "Summer trip"}
            if mode:
                args["memory"] = mode
            created = self.call("create", **args)
            self.assertEqual(created, self.call("create", **args))
            project = next(row for row in self.call("list", before=None)["items"] if row["id"] == created["id"])
            self.assertEqual(project["kind"], "general")
            self.assertEqual(project["settings"]["memory"], mode or "project-only")

    def test_project_memory_is_directional_and_owner_scoped(self):
        import json
        from backend.chat_dispatch import Dispatch

        chats = self.chats
        def thread(owner, label, memory=None):
            project = None
            if memory:
                mode = {} if memory == "legacy" else {"memory": memory}
                project = self.call("create", owner, key=label, title=label, kind="coding", **mode)["id"]
            return chats.create(owner, label, project=project), project

        private, _ = thread("gm", "private")
        shared, _ = thread("gm", "shared", "default")
        isolated, isolated_id = thread("gm", "isolated", "legacy")
        # Previously stored projects have no memory setting.
        with chats.transaction() as db:
            db.execute("UPDATE content.projects SET settings=json_remove(settings,'$.memory') WHERE id=?", (isolated_id,))
        sibling = chats.create("gm", "sibling", project=isolated_id)
        foreign, _ = thread("other", "foreign", "default")
        def turn(owner, conversation, key, publish=False, inventory=False):
            job = chats.submit(owner, conversation, self.jobs.context(), key, None, "general-chat",
                               "Remember the dragon lantern", inventory,
                               inventory_context="observations" if inventory else None)["job"]
            if publish:
                with chats.transaction() as db:
                    db.execute("UPDATE content.turns SET state='completed' WHERE job=?", (job,))
                    db.execute("INSERT INTO content.segments VALUES (?,1,?,'digest','approved')", (job, key))
            return job

        turn("gm", private, "outside-answer", True)
        turn("gm", shared, "shared-answer", True)
        turn("gm", isolated, "isolated-answer", True)
        turn("other", foreign, "foreign-answer", True)
        diagnostics, _ = thread("gm", "diagnostics", "default")
        turn("gm", diagnostics, "operator-answer", True, True)
        for target, expected, denied in [
            (sibling, ["isolated-answer"], ["outside-answer", "shared-answer"]),
            (thread("gm", "another", "default")[0], ["shared-answer", "outside-answer"], ["isolated-answer"]),
            (thread("gm", "ordinary")[0], ["shared-answer"], ["isolated-answer"]),
        ]:
            job = turn("gm", target, "ask-" + target)
            with chats.transaction(write=False) as db:
                prompt = Dispatch.prompt(db, job, {"policy": "approved"})
                for value in expected:
                    self.assertIn(value, prompt)
                for value in [*denied, "foreign-answer", "operator-answer"]:
                    self.assertNotIn(value, prompt)
                self.assertNotIn(expected[0], Dispatch.prompt(db, job, {"policy": "withdrawn"}))
                transcript = json.loads(prompt)
                self.assertEqual(transcript[-1]["role"], "user")
                self.assertEqual(transcript[0]["role"], "system")
                data = json.loads(transcript[-1]["content"])
                self.assertEqual(data["current_question"], "Remember the dragon lantern")
                for value in expected:
                    self.assertIn({"question": "Remember the dragon lantern", "answer": value}, data["earlier_exchanges"])
                short = json.loads(Dispatch.prompt(db, job, {"policy": "approved", "context": 160, "output": 80}))
                self.assertIn("Current local date", short[0]["content"])
                self.assertEqual(short[1:], [{"role": "user", "content": data["current_question"]}])
        chats.delete("gm", shared)
        with chats.transaction(write=False) as db:
            self.assertNotIn("shared-answer", Dispatch.prompt(db, job, {"policy": "approved"}))
        with self.assertRaises(Rejected):
            self.call("create", key="bad", title="Bad", kind="coding", memory="global")

    def test_folder_history_scopes_pages_cursors_and_deleted_chats(self):
        project = self.call("create", key="library", title="Library", kind="coding")["id"]
        standalone = self.chats.create("gm", "unbound")
        children = {self.chats.create("gm", f"child-{i}", project=project) for i in range(52)}
        self.chats.delete("gm", children.pop())
        first = self.chats.history("gm", "approved", project=project)
        last = self.chats.history("gm", "approved", first["next"], project=project)
        self.assertEqual(len(first["conversations"]), 50)
        self.assertIsNone(last["next"])
        self.assertEqual({row["id"] for row in first["conversations"] + last["conversations"]}, children)
        with self.assertRaisesRegex(Rejected, "unknown_conversation"):
            self.chats.history("gm", "approved", standalone, project=project)
        with self.assertRaisesRegex(Rejected, "unknown_project"):
            self.chats.history("other", "approved", project=project)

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
