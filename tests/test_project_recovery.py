from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from backend.conversations import ConversationStore
from backend.job_ledger import JobLedger
from backend.project_backup import checkpoint, restore_stage
from backend.projects import ProjectStore


class ProjectRecoveryTests(unittest.TestCase):
    def test_checkpoint_restores_chat_and_projects_without_reopening_old_grants(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        state = root / "state"
        state.mkdir(mode=0o700)
        key = state / "local.key"
        key.touch(mode=0o600)
        key.write_bytes(b"x" * 32)
        JobLedger.initialize(state / "jobs.sqlite")
        jobs = JobLedger(state / "jobs.sqlite")
        chats = ConversationStore(jobs, key.read_bytes())
        chat = chats.create("gm", "chat")
        projects = ProjectStore(chats)
        project = projects.handle("gm", "create", dict(title="Campaign", kind="campaign", key="project"), None)
        for number in (1, 2):
            projects.handle("gm", "save", dict(project=project["id"], entry=None, parent=None,
                            key=f"session{number}", title="Recap", body=f"Session {number}",
                            kind="recap", session=number), None)
        snapshot, restored = root / "snapshot", root / "restored"
        archived_later = chats.create("gm", "archived-later")
        restored_later = chats.create("gm", "restored-later")
        chats.set_archived("gm", restored_later, True)
        checkpoint(state, key, snapshot)
        chats.set_archived("gm", restored_later, False)
        chats.set_archived("gm", archived_later, True)
        with chats.transaction(write=False) as db:
            deadline = db.execute("SELECT expires_at FROM content.archived_chats WHERE conversation=?",
                                  (archived_later,)).fetchone()[0]
        restore_stage(state, snapshot, restored)
        restored_jobs = JobLedger(restored / "jobs.sqlite")
        self.assertNotEqual(jobs.context(), restored_jobs.context())
        restored_chat = ConversationStore(restored_jobs, (restored / "inference.key").read_bytes())
        with restored_chat.transaction(write=False) as db:
            archive, = db.execute("SELECT conversation,expires_at FROM content.archived_chats").fetchall()
            self.assertEqual(tuple(archive), (archived_later, deadline))
        self.assertEqual(restored_chat.read("gm", chat, None)["id"], chat)
        result = ProjectStore(restored_chat).handle("gm", "entries", dict(project=project["id"], before=None), None)
        self.assertEqual([item["session"] for item in result["items"]], [1, 2])
        (snapshot / "inference.key").write_bytes(b"y" * 32)
        refused = root / "refused"
        with self.assertRaisesRegex(ValueError, "member changed"):
            restore_stage(state, snapshot, refused)
        self.assertFalse(refused.exists())
        self.assertEqual(chats.read("gm", chat, None)["id"], chat)


    def test_additive_migration_preserves_legacy_conversation(self):
        from backend.conversations import SCHEMA

        state = Path(self.enterContext(TemporaryDirectory()))
        JobLedger.initialize(state / "jobs.sqlite")
        jobs = JobLedger(state / "jobs.sqlite")
        path = state / "conversations.sqlite"
        path.touch(mode=0o600)
        chat_id = "a" * 32
        with closing(jobs.connect()) as db:
            db.execute("ATTACH DATABASE ? AS content", (str(path),))
            db.executescript(SCHEMA)
            with db:
                db.execute("""INSERT INTO content.conversations(id,owner,request_key,title,activity)
                              VALUES (?,'gm','old','Legacy conversation',0)""", (chat_id,))
        store = ConversationStore(jobs, b"x" * 32)
        self.assertEqual(store.read("gm", chat_id, None)["title"], "Legacy conversation")
        self.assertEqual(ProjectStore(store).handle("gm", "list", {"before": None}, None)["items"], [])
