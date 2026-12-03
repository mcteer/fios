"""Verify browser, native capability and worker boundaries together on loopback."""

import base64
from contextlib import ExitStack
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile
from threading import Thread
import time
from uuid import uuid4
import unittest

from backend.chat_bridge import BridgeError, ChatBridge
from backend.chat_dispatch import Dispatch
from backend.conversations import ConversationStore
from backend.core import create_server
from backend.enroll import peer_uid
from backend.enrollment import Ledger, Rejected
from backend.heartbeat import Listener
from backend.job_ledger import JobLedger
from backend.model_catalog import Catalog, Profile
from backend.native_chat import browser_handler, local_handler, worker_call
from backend.scheduler import Scheduler


TRIAL_POLICY_REVISION = os.environ.get("FIOS_CHAT_TRIAL_POLICY_REVISION", "d"*64)
DEFAULT_TRIAL_PROFILE = dict(alias="general-chat", host_class="m4-pro-mini",
                     artifact="a"*64, engine="b"*64, template="c"*64,
                     policy=TRIAL_POLICY_REVISION, evaluation="e"*64, license="Apache-2.0",
                     context=1024, output=256, settings={"temperature": 0})
TRIAL_PROFILE = json.loads(os.environ["FIOS_CHAT_TRIAL_PROFILE"]) if os.environ.get(
    "FIOS_CHAT_TRIAL_PROFILE") else DEFAULT_TRIAL_PROFILE


class StreamDeadlineTests(unittest.TestCase):
    def test_cluster_settings_and_inventory_bridge_require_admin(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from backend import core

        handler = object.__new__(core.Handler)
        handler.path = "/chat"
        handler.chat_cookie = lambda: None
        handler.reply = Mock()
        handler.chat_reply = Mock()
        handler.server = SimpleNamespace(chat=Mock())
        for role in ("user", None, "admin"):
            with self.subTest(role=role):
                handler.chat_get(role)
                page = handler.reply.call_args.args[1]
                for marker in (b'id="inventory"', b'Chat Settings', b'href="/cluster"'):
                    self.assertEqual(marker in page, role == "admin")
                self.assertIn(b'id="history"', page)
                if role != "admin":
                    handler.chat_result("submit", {"inventory": True, "role": "admin"}, role=role)
                    handler.chat_reply.assert_called_with(403, {"reason": "forbidden"})
                    handler.server.chat.call.assert_not_called()

    def test_art_reads_are_bounded_and_do_not_starve_cancellation(self):
        from threading import BoundedSemaphore
        from types import SimpleNamespace
        from unittest.mock import Mock
        from backend import core

        handler = object.__new__(core.Handler)
        media = BoundedSemaphore(2)
        handler.server = SimpleNamespace(media_slots=media, control_slots=BoundedSemaphore(1), chat=Mock())
        handler.chat_reply = Mock()
        media.acquire()
        media.acquire()
        handler.chat_result("project-art-image", {})
        handler.chat_reply.assert_called_once_with(503, {"reason": "busy"})
        handler.server.chat.call.assert_not_called()
        handler.chat_result("project-art-stop", {})
        handler.server.chat.call.assert_called_once_with("project-art-stop", {})

    def test_research_stop_uses_reserved_control_slots(self):
        from threading import BoundedSemaphore
        from types import SimpleNamespace
        from unittest.mock import Mock

        from backend import core

        handler = object.__new__(core.Handler)
        busy = BoundedSemaphore(1)
        self.assertTrue(busy.acquire(blocking=False))
        bridge = Mock()
        bridge.call.return_value = {"state": "cancelled"}
        handler.server = SimpleNamespace(control_slots=BoundedSemaphore(1), chat_slots=busy, chat=bridge)
        handler.chat_reply = Mock()
        handler.chat_result("research-stop", {"id": "fixture", "key": "fixture-key"})
        handler.chat_reply.assert_called_once_with(200, {"state": "cancelled"})

    def test_live_turn_can_publish_after_the_former_stream_limit(self):
        from io import BytesIO
        from threading import Lock
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        from backend import core

        bridge = Mock()
        job = "a" * 32
        turn = dict(job=job, state="running", answer="", revision="b" * 64, usage=None)
        bridge.call.side_effect = (
            {"ticket": "ticket"}, {"turns": [turn]},
            {"ticket": None}, {"turns": [dict(turn, state="succeeded", answer="Finished")]},
        )
        handler = object.__new__(core.Handler)
        handler.server = SimpleNamespace(stream_lock=Lock(), stream_jobs=set(), chat=bridge)
        handler.wfile = BytesIO()
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        clock = iter((0, 0, 126))
        with patch.object(core, "time", SimpleNamespace(monotonic=lambda: next(clock), sleep=lambda _: None)):
            handler.chat_stream("test-conversation", job, after=0)
        self.assertIn(b"Finished", handler.wfile.getvalue())
        self.assertEqual([call.args[0] for call in bridge.call.call_args_list],
                         ["stream", "conversation", "stream", "conversation"])
        self.assertEqual(handler.server.stream_jobs, set())


class ChatWebTests(unittest.TestCase):
    def setUp(self):
        resources = ExitStack()
        self.addCleanup(resources.close)
        # Keep the Unix socket path below platform sockaddr_un limits.
        root = Path(resources.enter_context(tempfile.TemporaryDirectory(dir="/tmp")))
        state = root / "state"
        Ledger.initialize(state)
        self.now = 1000
        enrollment = Ledger(state, wall=lambda: self.now, clock=lambda: self.now)
        JobLedger.initialize(state / "jobs.sqlite")
        jobs = JobLedger(state / "jobs.sqlite")
        jobs.migrate()
        catalog = Catalog(jobs, synthetic=True)
        store = ConversationStore(jobs, b"p" * 32, catalog=catalog)
        scheduler = Scheduler(jobs, enrollment, catalog=catalog)
        scheduler.dispatch = Dispatch(scheduler, store, lambda *_: True, policy_revision=TRIAL_POLICY_REVISION)
        self.catalog = catalog
        self.scheduler = scheduler
        profile = Profile.parse(TRIAL_PROFILE)
        catalog.record(profile, dict(slot="fios-core", peak_bytes=1000, passed=True, synthetic=True))
        catalog.change("general-chat", None, profile.revision, synthetic=True)

        def verify(conn):
            if peer_uid(conn) != os.geteuid():
                raise Rejected("identity", 403)

        self.worker_path = state / "worker.sock"
        local = Listener(str(self.worker_path), local_handler(scheduler, verify), family=socket.AF_UNIX)
        resources.callback(local.close)
        local.start()
        self.worker = lambda op, data: worker_call(self.worker_path, op, data, verify)
        key = b"s" * 32
        key_file = root / "bridge.key"
        key_file.write_bytes(key)
        inventory = {
            "fios-core": {"state": "reporting", "observation": {"sampled_at": 1000,
                                                               "memory_bytes": 25769803776}},
            "studio-a": {"state": "stale", "observation": {"sampled_at": 900,
                                                         "memory_bytes": 274877906944}},
            "studio-b": {"state": "awaiting", "observation": None},
        }
        search = self.configure_search(scheduler, resources)
        native = Listener(("127.0.0.1", 0), browser_handler(
            scheduler, key, lambda: inventory, search=search, search_trial=getattr(self, "search_trial", False)))
        resources.callback(native.close)
        native.start()
        self.native = native.address[1]
        self.bridge = ChatBridge(self.native, key_file)
        self.root, self.key_file, self.resources = root, key_file, resources
        if os.environ.get("FIOS_CHAT_TEST_IMAGE"):
            self.run_container(root, key_file, resources)
        else:
            frontend = resources.enter_context(create_server(root, 0, chat=self.bridge))
            self.web_port = frontend.server_port
            web = Thread(target=frontend.serve_forever)
            web.start()
            resources.callback(web.join)
            resources.callback(frontend.shutdown)

    def configure_search(self, scheduler, resources):
        search = None
        if self._testMethodName == "test_search_preview_confirmation_and_stop" or getattr(self, "search_fixture", False):
            from threading import Event
            from types import SimpleNamespace
            from backend.search_service import SearchService

            self.search_requests = []
            self.search_started, self.search_release = Event(), Event()

            def search_query(query, *, before_send, cancelled):
                with before_send():
                    self.search_requests.append(query)
                    self.search_started.set()
                self.search_release.wait(5)
                if getattr(self, "search_fixture", False):
                    return self.sources
                return [{"id": "S1", "title": "Fixture", "excerpt": "Public evidence",
                         "url": "https://example.org/result", "retrieved": "2026-11-28", "published": None}]

            search = SearchService(scheduler, SimpleNamespace(search=search_query),
                                   "fixture", ["Fixture upstream"], lambda *_: True)
            resources.callback(search.close)
            resources.callback(self.search_release.set)
        return search

    def run_container(self, root, key_file, resources):
        name = "fios-chat-test-" + uuid4().hex[:12]
        self.container = name
        key_file.chmod(0o444)
        with socket.socket() as candidate:
            candidate.bind(("127.0.0.1", 0))
            self.web_port = candidate.getsockname()[1]
        docker = ["docker", "--context", "orbstack"]
        resources.callback(subprocess.run, [*docker, "rm", "-f", name],
                           capture_output=True, timeout=15)
        subprocess.run([*docker, "run", "-d", "--name", name, "--network=host",
                        "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
                        "--memory", "128m", "--pids-limit", "32",
                        "--mount", f"type=bind,src={key_file},dst=/chat-key,readonly",
                        os.environ["FIOS_CHAT_TEST_IMAGE"], "python", "-B", "-m", "backend.core",
                        "--directory", "/observations", "--port", str(self.web_port),
                        "--chat-port", str(self.native), "--chat-key", "/chat-key"], check=True,
                       timeout=20, capture_output=True)
        info = subprocess.run([*docker, "inspect", name], capture_output=True,
                              timeout=15, check=True, text=True)
        mounts = json.loads(info.stdout)[0]["Mounts"]
        self.assertEqual([(item["Destination"], item["RW"]) for item in mounts],
                         [("/chat-key", False)])
        end = time.monotonic() + 15
        while time.monotonic() < end:
            try:
                status, _, _ = self.request("GET", "/healthz")
                if status == 200:
                    return
            except OSError:
                pass
            time.sleep(0.1)
        raise RuntimeError("Isolated chat container failed to start")

    def request(self, method, route, data=None, headers=None):
        connection = HTTPConnection("127.0.0.1", self.web_port, timeout=3)
        try:
            body = json.dumps(data) if data is not None else None
            connection.request(method, route, body, headers or {})
            response = connection.getresponse()
            return response.status, response.headers, response.read()
        finally:
            connection.close()

    def test_workspace_navigation_labels_and_destinations_are_consistent(self):
        for path, current in (("/", None), ("/chat", None), ("/projects", None), ("/cluster", "/cluster")):
            status, headers, body = self.request("GET", path)
            self.assertEqual(status, 200)
            navigation = re.search(rb'<nav [^>]*class="workspace-links"[^>]*>(.*?)</nav>', body, re.DOTALL)
            self.assertIsNotNone(navigation, path)
            links = navigation[1]
            self.assertEqual(re.findall(rb'<a href="([^"]+)"[^>]*>([^<]+)</a>', links),
                             [(b"/chat", b"New Chat"), (b"/cluster", b"Admin")])
            self.assertIn(b'id="sidebar-project-toggle"', links)
            self.assertIn(b'title="New Project"', links)
            self.assertIn(b'aria-label="Recent chats"', links)
            selected = re.findall(rb'<a href="([^"]+)"[^>]*aria-current="page"', links)
            self.assertEqual(selected, [current.encode()] if current else [])
            if path in ("/", "/chat"):
                self.assertIn(b'id="composer"', body)
                self.assertIn("img-src 'self' blob:", headers["Content-Security-Policy"])
            else:
                self.assertNotIn(b'id="composer"', body)

    def test_thinking_selection_is_bound_to_qualified_profile_and_retry(self):
        profile = Profile.parse({**DEFAULT_TRIAL_PROFILE, "alias": "coding", "host_class": "m3-ultra-studio",
                                 "context": 2048, "output": 768,
                                 "settings": {"temperature": 0, "thinking_budgets":
                                              dict(low=64, medium=128, high=256, **{"extra-high": 512})}})
        self.catalog.record(profile, dict(slot="studio-a", peak_bytes=1000, passed=True, synthetic=True))
        self.catalog.change("coding", None, profile.revision, synthetic=True)
        catalog = self.bridge.call("catalog", {})
        self.assertEqual(set(catalog["aliases"]["coding"]["thinking"]), {"low", "medium", "high", "extra-high"})
        conversation = self.bridge.call("create", {"key": "thinking-test"})["id"]
        request = dict(id=conversation, incarnation=catalog["incarnation"], key="thinking-request", parent=None,
                       alias="coding", prompt="Write a short Python function.", inventory=False, thinking="high")
        receipt = self.bridge.call("submit", request)
        self.assertEqual(self.bridge.call("submit", request), receipt)
        with self.assertRaisesRegex(BridgeError, "conflict"):
            self.bridge.call("submit", {**request, "thinking": "extra-high"})
        with self.assertRaisesRegex(BridgeError, "thinking_unavailable"):
            self.bridge.call("submit", {**request, "key": "thinking-mini", "alias": "general-chat",
                                       "id": self.bridge.call("create", {"key": "new-mini-thread"})["id"]})
        with self.scheduler.dispatch.conversations.transaction(write=False) as db:
            intent = json.loads(db.execute("SELECT intent FROM jobs WHERE id=?", (receipt["job"],)).fetchone()[0])
            self.assertEqual(intent["thinking"], "high")
            self.assertEqual(intent["profile"], profile.revision)

    def test_chat_art_never_uses_an_unselected_campaign(self):
        from types import SimpleNamespace
        from backend.job_protocol import OWNER
        from backend.project_art import ArtService
        from backend.projects import ProjectStore

        chats = self.scheduler.dispatch.conversations
        projects = ProjectStore(chats)
        thread = self.bridge.call("create", {"key": "private-art-chat"})["id"]
        other = self.bridge.call("create", {"key": "unrelated-chat"})["id"]
        slot = "studio-a"
        profile = "f" * 64
        qualification = SimpleNamespace(profiles={slot: profile},
                                        active=lambda db, candidate: (profile, 2) if candidate == slot else None)
        self.scheduler.art_service = ArtService(self.scheduler, qualification, {slot: 1000})
        generation = self.bridge.call("project-chat-art-options", {"project": thread, "edition": "campaign"})
        request = dict(project=thread, edition="campaign", style="fantasy", ratio="1:1", resolution="low",
                       brief="An empty cloister at dawn", subjects=[], key="chat-art", seed=5,
                       incarnation=generation["generation"])
        started = self.bridge.call("project-chat-art-submit", request)
        self.assertEqual(started, self.bridge.call("project-chat-art-submit", request))
        text = self.bridge.call("submit", dict(id=thread, key="after-image", parent=None,
                                              alias="general-chat", prompt="Describe the cloister.",
                                              inventory=False, incarnation=generation["generation"]))
        route = "/api/v1/chat/workspace/"
        status, _, body = self.request("GET", route + thread)
        self.assertEqual(status, 200)
        page = json.loads(body)
        self.assertEqual([(item["kind"], item["id"]) for item in page["items"]],
                         [("image", started["request"]), ("turn", text["job"])])
        self.assertEqual(page["items"][1]["turn"]["prompt"], "Describe the cloister.")
        self.assertIsNone(page["before"])
        older = json.loads(self.request("GET", route + thread + "?before=" + text["job"])[2])
        self.assertEqual(older["items"], page["items"][:1])
        foreign = json.loads(self.request("GET", route + other + "?before=" + text["job"])[2])
        self.assertEqual(foreign["items"], [])
        self.assertEqual(self.bridge.call("project-chat-art-history", {"project": other})["items"], [])
        with self.assertRaises(BridgeError):
            self.bridge.call("project-chat-art-image", {"project": other, "request": started["request"]})
        self.assertEqual(self.bridge.call("project-list", {"before": None})["items"], [])
        self.bridge.call("delete", {"id": thread})
        self.assertEqual(self.scheduler.jobs.get(OWNER, started["job"])["state"], "cancelled")

        project = projects.handle(OWNER, "create", dict(title="Campaign", kind="campaign", key="campaign"), None)["id"]
        bound = self.bridge.call("create", {"key": "bound-art-chat", "project": project})["id"]
        result = self.bridge.call("project-chat-art-submit", {**request, "project": bound, "key": "campaign-art"})
        self.assertEqual(self.bridge.call("project-art-history", {"project": project})["items"][0]["request"],
                         result["request"])
        self.bridge.call("delete", {"id": bound})
        self.assertEqual(self.bridge.call("project-art-history", {"project": project})["items"][0]["request"],
                         result["request"])

    @unittest.skipUnless(os.environ.get("FIOS_PROJECT_TEST_WEBKIT"), "macOS Project WebKit acceptance only")
    def test_projects_page_in_webkit(self):
        from backend.job_protocol import OWNER
        from backend.projects import ProjectStore

        store = self.scheduler.dispatch.conversations
        projects = ProjectStore(store)
        project = projects.handle(OWNER, "create", {"title": "Benchmark", "kind": "campaign", "key": "bench"},
                                  TRIAL_POLICY_REVISION)["id"]
        store.create(OWNER, "folder-chat", project=project)
        with store.transaction() as db:
            for index in range(1000):
                projects.save(db, project, dict(entry=None, parent=None, kind="note", session=None,
                    title=f"Entry {index}", body=f"The tide at Brine Quay. Record number {index}."))
        subprocess.run([os.environ["FIOS_PROJECT_TEST_WEBKIT"],
                        f"http://127.0.0.1:{self.web_port}/projects", project], check=True, timeout=25)

    @unittest.skipUnless(os.environ.get("FIOS_CODE_TEST_WEBKIT"), "macOS Code WebKit acceptance only")
    def test_code_actions_in_webkit(self):
        from concurrent.futures import ThreadPoolExecutor
        from backend.code_qualification import decision
        from backend.code_service import CodeService
        from backend.job_protocol import OWNER

        profile = Profile.parse({**DEFAULT_TRIAL_PROFILE, "alias": "coding",
                                 "host_class": "m3-ultra-studio", "policy": TRIAL_POLICY_REVISION})
        self.catalog.record(profile, dict(slot="studio-a", peak_bytes=1000, passed=True, synthetic=True))
        self.catalog.change("coding", None, profile.revision, synthetic=True)
        self.scheduler.code = code = CodeService(self.scheduler, {
            "slot": "studio-a", "artifact": "f" * 64, "minimum_bytes": 512 * 1024**2,
            "review": {"model": profile.revision, "scanner": "sha256:" + "b" * 64},
        })
        with code.store.transaction() as db:
            review_key = (code.jobs.incarnation(db), "review", "python", code.review_profiles["python"])
            passed = decision(db, *review_key, "pass", None, "a" * 64)
            decision(db, *review_key, "promote", passed)
            test_key = (code.jobs.incarnation(db), "test", "python", code.profile)

        def publish_fixture(project):
            # Worker/report validation runs separately in the mTLS tests.
            # Insert a checked result here to exercise its real browser path.
            deadline = time.monotonic() + 18
            while time.monotonic() < deadline:
                with code.store.transaction() as db:
                    row = db.execute("SELECT job FROM content.project_code_runs WHERE project=? AND action='review'",
                                     (project,)).fetchone()
                    if row:
                        job = row["job"]
                        self.assertIsNone(db.execute("""SELECT job FROM content.project_code_runs
                                                        WHERE project=? AND action='test'""", (project,)).fetchone())
                        code.jobs.transition(db, job, "preparing", "fixture")
                        code.jobs.transition(db, job, "running", "fixture")
                        code.admission.claim(db, job)
                        code.admission.settle(db, job, "complete", {"findings": [{
                            "severity": "medium", "class": "input-validation", "first": 1, "last": 1,
                            "origin": "model", "risk": "<strong>Fixture observation</strong>",
                            "correction": "Check input", "regression": "Exercise bounds",
                        }]})
                        code.jobs.transition(db, job, "succeeded", "fixture")
                        return job
                time.sleep(0.1)
            self.fail("Browser did not start a review")

        def run_case(project, promotion, withdrawn):
            report = publish_fixture(project)
            with self.assertRaisesRegex(BridgeError, "unknown_entry"):
                self.bridge.call("project-handout-candidate", {"project": project, "entry": report})
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                with code.store.transaction() as db:
                    if db.execute("""
                        SELECT 1 FROM content.project_code_runs r JOIN main.jobs j ON j.id=r.job
                        WHERE r.project=? AND r.action='test' AND j.state='cancelled'
                    """, (project,)).fetchone():
                        sequence = decision(db, *test_key, "withdraw", promotion)
                        break
                time.sleep(0.1)
            else:
                self.fail("Browser did not cancel its test")
            withdrawn.set()
            return sequence

        from threading import Event
        from unittest.mock import patch

        handle = code.handle
        prior = None
        for width in ("390", "1100"):
            with code.store.transaction() as db:
                passed = decision(db, *test_key, "pass", prior, "a" * 64)
                promotion = decision(db, *test_key, "promote", passed)
            project = code.projects.handle(OWNER, "create", {
                "title": "Code fixture", "kind": "coding", "key": "code-" + width,
            }, None)["id"]
            body = "value = 2"
            if width == "1100":
                chat = code.store.create(OWNER, "code-source-chat")
                turn = code.store.submit(OWNER, chat, code.jobs.context(), "code-source-turn", None,
                                         "general-chat", "Show a source excerpt.", False)["job"]
                with code.store.transaction() as db:
                    db.execute("UPDATE main.jobs SET state='succeeded' WHERE id=?", (turn,))
                    db.execute("INSERT INTO content.segments VALUES (?,1,?,?,?)",
                               (turn, body, "fixture-digest", TRIAL_POLICY_REVISION))
                # Import reads only reconciled, completed turns.
                with code.store.transaction():
                    pass
                selection = dict(project=project, conversation=chat, selection=[{"job": turn, "side": "assistant"}])
                preview = code.projects.handle(OWNER, "copy-preview", selection, TRIAL_POLICY_REVISION)
                imported = code.projects.handle(OWNER, "copy-chat", {
                    **selection, "key": "copy-source", "preview": preview["preview"],
                }, TRIAL_POLICY_REVISION)["entries"][0]
                body = code.projects.handle(OWNER, "read", {"project": project, "entry": imported}, None)["body"]
            for name, body in (("Source module", body), ("Test module", "assert value == 2")):
                code.projects.handle(OWNER, "save", {
                    "project": project, "key": name.replace(" ", "-"), "entry": None, "parent": None,
                    "kind": "source", "session": None, "title": name, "body": body,
                }, None)
            withdrawn = Event()

            def handle_fixture(owner, action, data):
                reply = handle(owner, action, data)
                if action == "code-stop":
                    # The browser reopens its source after cancellation. Let the
                    # fixture commit the withdrawal before the browser can refresh.
                    self.assertTrue(withdrawn.wait(10), "Fixture did not withdraw offline tests")
                return reply

            with patch.object(code, "handle", handle_fixture), ThreadPoolExecutor(max_workers=1) as worker:
                result = worker.submit(run_case, project, promotion, withdrawn)
                try:
                    subprocess.run([os.environ["FIOS_CODE_TEST_WEBKIT"],
                                    f"http://127.0.0.1:{self.web_port}/projects#{project}", width],
                                   check=True, timeout=26)
                finally:
                    prior = result.result()
            with code.store.transaction(write=False) as db:
                self.assertIsNone(db.execute("SELECT job FROM content.project_code_runs WHERE project=?",
                                             (project,)).fetchone())

    def test_search_preview_confirmation_and_stop(self):
        status, _, html = self.request("GET", "/chat")
        self.assertEqual(status, 200)
        self.assertIn(b'id="web-search" type="checkbox" disabled', html)
        script = os.environ.get("FIOS_SEARCH_TEST_WEBKIT")
        if script:
            from backend.job_protocol import OWNER
            from backend.search_store import SearchStore

            chats = self.scheduler.dispatch.conversations
            search = SearchStore(chats)
            saved = chats.create(OWNER, "webkit-citation")
            with chats.transaction(write=False) as db:
                profile = self.catalog.active(db, "general-chat")
            demo = search.preview(OWNER, dict(id=saved, incarnation=chats.jobs.context(), parent=None,
                                  alias="general-chat", key="fixture", prompt="Show the fixture evidence",
                                  query="Fixture"), "fixture", profile["revision"])["id"]
            self.assertTrue(search.claim(OWNER, saved, demo, "fixture", profile["revision"]))
            search.enqueue(demo, [{"id": "S1", "title": "Fixture citation", "url": "https://example.org/result",
                                 "excerpt": "A <strong>literal</strong> excerpt.",
                                 "retrieved": "2026-11-28T00:00:00+00:00", "published": None}], lambda *_: None)
            job = search.status(OWNER, saved, demo)["job"]
            with chats.transaction() as db:
                chats.jobs.transition(db, job, "preparing", "fixture")
                chats.jobs.transition(db, job, "running", "fixture")
            chats.publish(job, "Here is the approved fixture [S1].", TRIAL_POLICY_REVISION,
                          lambda *_: True, lambda *_: None)
            with chats.transaction() as db:
                chats.jobs.transition(db, job, "succeeded", "fixture")
                db.execute("UPDATE search_debits SET dispatched=dispatched-2 WHERE id=?", (demo,))
            subprocess.run([script, f"http://127.0.0.1:{self.web_port}/chat"], check=True, timeout=25)
            self.assertEqual(self.search_requests, ["Offline canary"])
            return

        token = re.search(rb'name="chat-csrf" content="([0-9a-f]+)"', html)[1].decode()
        headers = {"Origin": f"http://127.0.0.1:{self.web_port}", "Content-Type": "application/json",
                   "Cookie": f"fios-chat={token}", "X-Chat-CSRF": token}

        def post(action, **data):
            status, _, body = self.request("POST", "/api/v1/chat/" + action, data, headers)
            self.assertEqual(status, 200, body)
            return json.loads(body)

        status, _, body = self.request("GET", "/api/v1/chat/catalog")
        self.assertEqual(status, 200)
        catalog = json.loads(body)
        self.assertTrue(catalog["aliases"]["general-chat"]["search"])
        chat = post("create", key="search-chat")["id"]
        preview = post("search-preview", id=chat, incarnation=catalog["incarnation"], parent=None,
                       alias="general-chat", key="initial", prompt="PRIVATE-CANARY", query="Public query")
        self.assertEqual(preview["recipients"], ["Fixture upstream"])
        self.assertEqual(preview["query"], "Public query")
        self.assertEqual(self.search_requests, [])
        data = {"id": chat, "receipt": preview["id"]}
        self.assertEqual(self.request("POST", "/api/v1/chat/search-confirm", data)[0], 403)
        post("search-confirm", **data)
        self.assertTrue(self.search_started.wait(2))
        post("search-confirm", **data)
        self.assertEqual(self.search_requests, ["Public query"])
        self.assertEqual(post("search-cancel", **data)["state"], "cancelled")
        self.search_release.set()
        self.assertEqual(post("search-status", **data)["state"], "cancelled")

    @unittest.skipUnless(os.environ.get("FIOS_ART_TEST_WEBKIT"), "macOS campaign art WebKit acceptance only")
    def test_campaign_art_preview_in_webkit(self):
        from hashlib import sha256

        from backend.art_handout_renderer import HandoutRenderer
        from backend.art_reference import ReferenceStaging
        from backend.job_protocol import OWNER
        from backend.projects import ProjectStore

        store = self.scheduler.dispatch.conversations
        projects = ProjectStore(store)
        executable = Path(os.environ["FIOS_ART_TEST_RENDERER"])
        renderer = HandoutRenderer(executable, sha256(executable.read_bytes()).hexdigest())
        self.scheduler.art_references = ReferenceStaging(projects, renderer.normalize_reference, self.scheduler.clock)
        project = projects.handle(
            OWNER, "create", {"title": "Art preview", "kind": "campaign", "key": "art-browser"},
            TRIAL_POLICY_REVISION)["id"]
        for width in (390, 1100):
            for page in ("projects", "image"):
                subprocess.run([os.environ["FIOS_ART_TEST_WEBKIT"],
                                f"http://127.0.0.1:{self.web_port}/{page}#{project}", str(width)],
                               check=True, timeout=15)
        from types import SimpleNamespace

        submitted = []

        def art_action(owner, action, data):
            self.assertEqual(owner, OWNER)
            if action == "art-submit":
                submitted.append(data)
                return {"request": "a" * 32}
            if action == "art-history":
                return {"items": [], "before": None}
            if action == "art-status":
                return {"state": "failed"}
            self.fail(f"Unexpected art action {action}")

        self.scheduler.art_service = SimpleNamespace(
            available=lambda swap=False, likeness=False: None if swap else "b" * 32, handle=art_action)
        # Exercise generation from an explicitly selected campaign bookmark.
        subprocess.run([os.environ["FIOS_ART_TEST_WEBKIT"],
                        f"http://127.0.0.1:{self.web_port}/image#{project}", "1100"], check=True, timeout=15)
        self.assertEqual(len(submitted), 1)
        self.assertEqual((submitted[0]["brief"], submitted[0]["resolution"], submitted[0]["ratio"]),
                         ("A quiet market under a mountain.", "high", "16:9"))
        subprocess.run([os.environ["FIOS_ART_TEST_WEBKIT"],
                        f"http://127.0.0.1:{self.web_port}/projects#{project}", "390"],
                       check=True, timeout=15)

    def test_campaign_art_reviewed_png_uses_authenticated_binary_bridge(self):
        from types import SimpleNamespace
        from test_art_storage import png

        image = png()
        def lookup(owner, operation, data):
            from backend.job_protocol import OWNER
            self.assertEqual(owner, OWNER)
            self.assertIn(operation, ("art-image", "art-illustration-download"))
            if data != {"project": "a" * 32, "request": "b" * 32}:
                raise Rejected("art_not_available", 404)
            return image
        self.scheduler.art_service = SimpleNamespace(handle=lookup)
        _, page_headers, html = self.request("GET", "/projects")
        self.assertIn("img-src 'self' blob:", page_headers["Content-Security-Policy"])
        token = re.search(rb'name="chat-csrf" content="([0-9a-f]+)"', html)[1].decode()
        headers = {"Origin": f"http://127.0.0.1:{self.web_port}", "Content-Type": "application/json",
                   "Cookie": f"fios-chat={token}", "X-Chat-CSRF": token}
        data = dict(project="a" * 32, request="b" * 32)
        path = "/api/v1/chat/project-art-image"
        self.assertEqual(self.request("POST", path, data)[0], 403)
        status, response, actual = self.request("POST", path, data, headers)
        self.assertEqual((status, response["Content-Type"], actual), (200, "image/png", image))
        self.assertEqual((response["Cache-Control"], response["X-Content-Type-Options"]), ("no-store", "nosniff"))
        self.assertEqual(self.request("POST", path, dict(data, request="c" * 32), headers)[0], 404)
        download = "/api/v1/chat/project-art-illustration-download"
        status, response, actual = self.request("POST", download, data, headers)
        self.assertEqual((status, actual), (200, image))
        self.assertEqual(response["Content-Disposition"], 'attachment; filename="handout.png"')

    def test_campaign_art_preview_is_scoped_and_has_no_generation_route(self):
        _, _, html = self.request("GET", "/projects")
        token = re.search(rb'name="chat-csrf" content="([0-9a-f]+)"', html)[1].decode()
        headers = {"Origin": f"http://127.0.0.1:{self.web_port}", "Content-Type": "application/json",
                   "Cookie": f"fios-chat={token}", "X-Chat-CSRF": token}

        def post(action, data):
            code, _, body = self.request("POST", "/api/v1/chat/project-" + action, data, headers)
            return code, json.loads(body)

        campaign = post("create", dict(title="Campaign", kind="campaign", key="art-campaign"))[1]["id"]
        coding = post("create", dict(title="Coding", kind="coding", key="art-coding"))[1]["id"]
        status, options = post("art-options", dict(project=campaign, edition="5.2.1"))
        self.assertEqual((status, options["generation"], options["generation_state"]),
                         (200, None, "not_configured"))
        self.assertEqual(post("art-options", dict(project=coding, edition="5.2.1"))[0], 404)
        self.assertEqual(post("art-options", dict(project="a" * 32, edition="5.2.1"))[0], 404)
        data = dict(project=campaign, edition="5.2.1", style="fantasy", ratio="3:4",
                    brief="A clothed child reads a book in a library.",
                    subjects=[dict(name="Reader", species="shadar-kai", lineage="", palette="")])
        code, preview = post("art-prepare", data)
        self.assertEqual(code, 200)
        self.assertIn("pale ash-gray", preview["brief"].lower())
        self.assertEqual(preview["size"], [768, 1024])
        code, hi = post("art-prepare", dict(data, resolution="high"))
        self.assertEqual((code, hi["size"]), (200, [1008, 1344]))
        themed = dict(data, brief="A steampunk orc in half plate carrying a light crossbow in Sharn.", subjects=[])
        code, steam = post("art-prepare", themed)
        self.assertEqual((code, steam["setting"]), (200, "steampunk"))
        self.assertIn("steam-age silhouette with riveted metal", steam["brief"])
        self.assertEqual(post("art-prepare", dict(themed, setting=None))[0], 400)
        self.assertEqual(post("art-prepare", dict(data, resolution="arbitrary"))[0], 400)
        self.assertNotEqual(post("art-submit", data)[0], 200)

    def test_campaign_art_reference_upload_is_private_and_requires_permission(self):
        from hashlib import sha256

        from backend.art_reference import ReferenceStaging
        from backend.job_protocol import OWNER
        from backend.projects import ProjectStore
        from test_art_storage import png

        _, _, html = self.request("GET", "/projects")
        token = re.search(rb'name="chat-csrf" content="([0-9a-f]+)"', html)[1].decode()
        project = self.bridge.call("project-create", dict(title="Art", kind="campaign", key="photo-project"))["id"]
        headers = {"Origin": f"http://127.0.0.1:{self.web_port}", "Content-Type": "application/octet-stream",
                   "Cookie": f"fios-chat={token}", "X-Chat-CSRF": token, "X-Art-Project": project,
                   "X-Art-Photo-Permission": "confirmed"}
        route = "/api/v1/chat/project-art-reference"
        raw = b"fixture photo source"

        def upload(**changes):
            from http.client import HTTPConnection

            connection = HTTPConnection("127.0.0.1", self.web_port, timeout=3)
            try:
                connection.request("POST", route, body=raw, headers=dict(headers, **changes))
                response = connection.getresponse()
                return response.status, json.loads(response.read())
            finally:
                connection.close()

        self.assertEqual(upload()[0], 503)
        store = self.scheduler.dispatch.conversations
        normalized = png()
        received = []

        def normalize(data):
            received.append(data)
            return normalized, (1, 1)

        self.scheduler.art_references = ReferenceStaging(ProjectStore(store), normalize, self.scheduler.clock)
        self.assertEqual(upload(**{"X-Art-Photo-Permission": "no"})[0], 403)
        self.assertEqual(upload(**{"X-Chat-CSRF": "f" * 64})[0], 403)
        self.assertEqual(upload(**{"X-Art-Project": "a" * 32})[0], 404)
        self.assertEqual(received, [])
        code, result = upload()
        self.assertEqual(code, 200)
        self.assertEqual(received, [raw])
        self.assertEqual(set(result), {"reference", "digest", "size"})
        self.assertEqual(result["digest"], sha256(normalized).hexdigest())
        with store.transaction() as db:
            photo = self.scheduler.art_references.claim(db, OWNER, project,
                                                        result["reference"], result["digest"])
        self.assertEqual(photo.png, normalized)

    def test_project_routes_and_handout_download(self):
        # The checker deliberately exceeds the bridge's two-second deadline.
        checks = []

        def slow_check(*args):
            checks.append(args)
            time.sleep(2.2)
            return True

        self.scheduler.dispatch.checker = slow_check
        _, _, html = self.request("GET", "/projects")
        token = re.search(rb'name="chat-csrf" content="([0-9a-f]+)"', html)[1].decode()
        headers = {"Origin": f"http://127.0.0.1:{self.web_port}", "Content-Type": "application/json",
                   "Cookie": f"fios-chat={token}", "X-Chat-CSRF": token}

        def post(action, **data):
            status, _, body = self.request("POST", "/api/v1/chat/project-" + action, data, headers)
            self.assertEqual(status, 200, body)
            return json.loads(body)

        self.assertEqual(self.request("GET", "/projects.js")[0], 200)
        self.assertEqual(self.request("POST", "/api/v1/chat/project-list", {"before": None})[0], 403)
        project = post("create", title="Mini acceptance", kind="campaign", key="create")["id"]
        entry = post("save", project=project, entry=None, parent=None, key="save", title="Dispatch",
                     body="Meet at the quay.", kind="handout", session=None)["entry"]
        candidate = post("handout-candidate", project=project, entry=entry)
        request = dict(project=project, entry=entry, preview=candidate["preview"],
                       incarnation=candidate["incarnation"], key="approval")
        disconnected = HTTPConnection("127.0.0.1", self.web_port, timeout=2)
        try:
            disconnected.request("POST", "/api/v1/chat/project-handout-approve",
                                 json.dumps(request), headers)
        finally:
            disconnected.close()
        lookup = dict(project=project, incarnation=candidate["incarnation"], key="approval")
        deadline = time.monotonic() + 1.5
        while True:
            code, _, body = self.request("POST", "/api/v1/chat/project-handout-approval-status", lookup, headers)
            if code != 404 or time.monotonic() >= deadline:
                self.assertEqual(code, 200, body)
                receipt = json.loads(body)
                break
            time.sleep(0.025)
        self.assertEqual(receipt["state"], "pending")
        self.assertEqual(post("handout-approve", **request), receipt)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            status = post("handout-approval-status", **lookup)
            if status["state"] != "pending":
                break
            time.sleep(0.05)
        self.assertEqual(status, {"id": receipt["id"], "state": "approved"})
        self.assertEqual(len(checks), 1)
        code, response, body = self.request("POST", "/api/v1/chat/project-handout-download",
            {key: request[key] for key in ("project", "entry", "preview")}, headers)
        self.assertEqual(code, 200)
        self.assertEqual(response["Content-Disposition"], 'attachment; filename="handout.txt"')
        self.assertEqual(body, candidate["text"].encode())

        if os.environ.get("FIOS_CHAT_TEST_IMAGE"):
            subprocess.run(["docker", "--context", "orbstack", "stop", self.container],
                           check=True, capture_output=True, timeout=15)
            self.run_container(self.root, self.key_file, self.resources)
            _, _, html = self.request("GET", "/projects")
            token = re.search(rb'name="chat-csrf" content="([0-9a-f]+)"', html)[1].decode()
            headers.update(Origin=f"http://127.0.0.1:{self.web_port}", Cookie=f"fios-chat={token}")
            headers["X-Chat-CSRF"] = token
            reopened = post("read", project=project, entry=entry)
            self.assertEqual(reopened["body"], "Meet at the quay.")
            self.assertEqual(post("handout-preview", project=project, entry=entry)["text"], candidate["text"])

    def test_native_worker_browser_history_and_denied_writes(self):
        status, headers, html = self.request("GET", "/chat")
        self.assertEqual(status, 200)
        self.assertIn("<title>Chat · fios</title>".encode(), html)
        self.assertIn("script-src 'self'", headers["Content-Security-Policy"])
        token = re.search(rb'name="chat-csrf" content="([0-9a-f]+)"', html)[1].decode()
        valid = {"Origin": f"http://127.0.0.1:{self.web_port}",
                 "Content-Type": "application/json", "Cookie": f"fios-chat={token}",
                 "X-Chat-CSRF": token}

        def post(action, data, request_headers=valid):
            status, _, body = self.request("POST", "/api/v1/chat/" + action, data, request_headers)
            return status, json.loads(body)

        self.assertEqual(post("create", {"key": "no-origin"}, {})[0], 403)
        self.assertEqual(post("create", {"key": "wrong-origin"},
                              {**valid, "Origin": "https://other.invalid"})[0], 403)
        self.assertEqual(post("create", {"key": "wrong-csrf"},
                              {**valid, "X-Chat-CSRF": "0"*64})[0], 403)
        wrong = self.bridge
        genuine = wrong.token
        try:
            wrong.token = "0"*64
            with self.assertRaisesRegex(BridgeError, "identity"):
                wrong.call("catalog", {})
        finally:
            wrong.token = genuine

        _, _, content = self.request("GET", "/api/v1/chat/catalog")
        catalog = json.loads(content)
        self.assertIs(catalog["projects"], True)
        self.assertTrue(catalog["aliases"]["general-chat"]["available"])
        self.assertFalse(catalog["aliases"]["coding"]["available"])
        self.assertEqual(catalog["aliases"]["large-moe"],
                         dict(available=False, revision=None, reason="unqualified"))
        status, created = post("create", {"key": "one"})
        self.assertEqual(status, 200, created)
        cid = created["id"]
        status, turn = post("submit", dict(id=cid, key="turn", parent=None, alias="general-chat",
                                           incarnation=catalog["incarnation"], prompt="Explain Redwood",
                                           inventory=False))
        self.assertEqual(status, 200, turn)
        who = dict(node="fios-core", version=1, session=self.worker("session", {})["session"])
        self.worker("capacity", {**who, "sequence": 1, "sampled_at": self.now,
                                 "available_bytes": 1000, "resident_revision": None,
                                 "pressure": "normal", "memory_bytes": 10000})
        prepare = self.worker("poll", who)
        grant = {key: prepare[key] for key in ("generation", "job", "grant", "epoch")}
        self.assertEqual(turn["job"], grant["job"])
        self.worker("ready", {**who, **grant})
        self.assertEqual(self.worker("poll", who)["action"], "start")
        payload = {**grant, "session": who["session"]}
        messages = self.worker("prompt", {**payload, "cursor": 0})
        self.assertIn(b"Explain Redwood", base64.b64decode(messages["data"]))
        answer = base64.b64encode(b"Redwood is a tree. <script>alert(1)</script>").decode()
        self.worker("append", {**payload, "sequence": 0, "data": answer})
        self.worker("publish", {**payload, "frames": 1})
        self.worker("finish", {**who, **grant, "result": "ok"})

        _, _, content = self.request("GET", "/api/v1/chat/conversation/" + cid)
        state = json.loads(content)
        self.assertIn("Redwood", state["title"])
        self.assertEqual(state["turns"][0]["state"], "succeeded")
        self.assertIn("<script>", state["turns"][0]["answer"])
        status, stream_headers, stream = self.request("GET", f"/api/v1/chat/stream/{cid}/{turn['job']}")
        self.assertEqual(status, 200)
        self.assertIn("ndjson", stream_headers["Content-Type"])
        records = [json.loads(line) for line in stream.splitlines()]
        self.assertEqual([row["sequence"] for row in records], [1, 2])
        self.assertEqual(records[1]["text"], state["turns"][0]["answer"])
        self.assertEqual(records[1]["cursor"], 1)
        route = f"/api/v1/chat/stream/{cid}/{turn['job']}"
        status, _, resumed = self.request("GET", route + "?after=1")
        self.assertEqual(status, 200)
        self.assertEqual([json.loads(line)["type"] for line in resumed.splitlines()], ["state"])
        self.assertEqual(self.request("GET", route + "?after=65")[0], 400)
        self.assertNotIn(b"alert(1)", html)
        self.catalog.change("general-chat", Profile.parse(TRIAL_PROFILE).revision, None, synthetic=True)
        _, _, stored = self.request("GET", "/api/v1/chat/conversation/" + cid)
        self.assertEqual(json.loads(stored), state)
        self.assertEqual(post("delete", {"id": cid})[0], 200)
        self.assertEqual(self.request("GET", "/api/v1/chat/conversation/" + cid)[0], 404)
        self.assertEqual(self.request("GET", "/healthz")[0], 200)


    @unittest.skipUnless(os.environ.get("FIOS_CHAT_TEST_WEBKIT"), "macOS WebKit acceptance only")
    def test_chat_page_renders_in_webkit(self):
        result = subprocess.run([os.environ["FIOS_CHAT_TEST_WEBKIT"],
                                 f"http://127.0.0.1:{self.web_port}/chat"],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        print(result.stdout.strip(), flush=True)

    @unittest.skipUnless(os.environ.get("FIOS_CHAT_TEST_WEBKIT"), "macOS WebKit acceptance only")
    def test_regular_user_outage_and_recovery_in_webkit(self):
        from unittest.mock import patch
        from backend.core import Handler

        # Exercise the future user view on an isolated server. The installed
        # preview continues to authenticate only the single local operator.
        render_chat = Handler.chat_get
        with patch.object(Handler, "chat_get", lambda handler, role: render_chat(handler, "user")):
            with create_server(self.root, 0, chat=self.bridge) as server:
                thread = Thread(target=server.serve_forever)
                thread.start()
                try:
                    result = subprocess.run([os.environ["FIOS_CHAT_TEST_WEBKIT"],
                                             f"http://127.0.0.1:{server.server_port}/chat", "--user-outage"],
                                            capture_output=True, text=True, timeout=20)
                    self.assertEqual(result.returncode, 0, result.stderr)
                finally:
                    server.shutdown()
                    thread.join()

    def test_worker_executes_and_reconciles_via_native_channel(self):
        from agent.inference_worker import InferenceWorker

        _, response_headers, page = self.request("GET", "/chat")
        token = re.search(rb'name="chat-csrf" content="([0-9a-f]+)"', page)[1].decode()
        headers = {"Origin": f"http://127.0.0.1:{self.web_port}",
                   "Content-Type": "application/json", "Cookie": response_headers["Set-Cookie"].split(";")[0],
                   "X-Chat-CSRF": token}
        catalog = json.loads(self.request("GET", "/api/v1/chat/catalog")[2])
        cid = json.loads(self.request("POST", "/api/v1/chat/create", {"key": "fake"}, headers)[2])["id"]
        submitted = self.request("POST", "/api/v1/chat/submit", dict(
            id=cid, incarnation=catalog["incarnation"], alias="general-chat", inventory=False,
            key="fixture", parent=None, prompt="Explain Redwood"), headers)
        self.assertEqual(submitted[0], 200)
        who = dict(node="fios-core", version=1, session=self.worker("session", {})["session"])
        sequences = iter(range(1, 10))
        stopped = []

        class DisposableRuntime:
            running = False

            def generate(self, revision, messages, input_limit, output_limit, deadline):
                self.running = True
                if messages[-1]["content"] != "Explain Redwood":
                    raise ValueError
                return "Redwood grows tall.", {"output": {"kind": "measured", "value": 4}}

            def stop(self):
                if self.running:
                    stopped.append(True)
                    self.running = False

            def quiescent(self):
                return not self.running

        worker = InferenceWorker(
            lambda op, data: self.worker(op, {**who, **data}),
            lambda op, data: self.worker(op, {**data, "session": who["session"]}),
            lambda revision: dict(sequence=next(sequences), sampled_at=self.now,
                                  available_bytes=1000, memory_bytes=10000,
                                  resident_revision=revision, pressure="normal"),
            DisposableRuntime())
        worker.step()
        worker.step()
        self.assertEqual(stopped, [True])
        thread = json.loads(self.request("GET", "/api/v1/chat/conversation/" + cid)[2])
        self.assertEqual(thread["turns"][-1]["answer"], "Redwood grows tall.")
        self.assertEqual(thread["turns"][-1]["usage"]["output"]["value"], 4)
        if os.environ.get("FIOS_CHAT_TEST_IMAGE"):
            replaced = self.container
            subprocess.run(["docker", "--context", "orbstack", "rm", "-f", replaced],
                           capture_output=True, check=True, timeout=15)
            self.run_container(self.root, self.key_file, self.resources)
            self.assertNotEqual(self.container, replaced)
            reopened = self.request("GET", "/api/v1/chat/conversation/" + cid)
            self.assertEqual(reopened[0], 200)
            self.assertEqual(json.loads(reopened[2]), thread)

    def test_duplicate_stream_leaves_first_attached_and_disconnect_cancels_turn(self):
        import struct

        _, response_headers, page = self.request("GET", "/chat")
        token = re.search(rb'name="chat-csrf" content="([0-9a-f]+)"', page)[1].decode()
        headers = {"Origin": f"http://127.0.0.1:{self.web_port}",
                   "Content-Type": "application/json", "Cookie": response_headers["Set-Cookie"].split(";")[0],
                   "X-Chat-CSRF": token}
        catalog = json.loads(self.request("GET", "/api/v1/chat/catalog")[2])
        cid = json.loads(self.request("POST", "/api/v1/chat/create", {"key": "disconnect"}, headers)[2])["id"]
        status, _, data = self.request("POST", "/api/v1/chat/submit", dict(
            id=cid, incarnation=catalog["incarnation"], alias="general-chat", inventory=False,
            key="turn", parent=None, prompt="Wait for a worker"), headers)
        self.assertEqual(status, 200)
        job = json.loads(data)["job"]
        route = f"/api/v1/chat/stream/{cid}/{job}"
        with socket.create_connection(("127.0.0.1", self.web_port), timeout=2) as stream:
            stream.sendall((f"GET {route} HTTP/1.1\r\nHost: 127.0.0.1:{self.web_port}\r\n\r\n").encode())
            with stream.makefile("rb") as lines:
                self.assertIn(b"200", lines.readline())
                while lines.readline() != b"\r\n":
                    pass
                self.assertEqual(json.loads(lines.readline())["state"], "queued")
                self.assertEqual(self.request("GET", route)[0], 409)
                self.assertEqual(self.request("GET", "/healthz")[0], 200)
                stream.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            thread = json.loads(self.request("GET", f"/api/v1/chat/conversation/{cid}")[2])
            if thread["turns"][0]["state"] == "cancelled":
                self.assertEqual(thread["turns"][0]["answer"], "")
                return
            time.sleep(0.05)
        self.fail("Closing the primary stream did not cancel the queued turn")


    @unittest.skipUnless(os.environ.get("FIOS_CHAT_NATIVE_TRIAL_CONFIG"), "native MLX trial only")
    def test_actual_mlx_process_serves_disposable_browser_turn(self):
        from agent.inference_worker import InferenceWorker
        from agent.native_runtime import NativeRuntime

        path = Path(os.environ["FIOS_CHAT_NATIVE_TRIAL_CONFIG"])
        runtime = NativeRuntime(path, path.parent, purpose="inference")
        self.addCleanup(runtime.stop)
        if os.environ.get("FIOS_CHAT_NATIVE_POLICY_CONFIG"):
            self.start_real_policy_worker()
        self.assertEqual(runtime.revision, Profile.parse(TRIAL_PROFILE).revision)
        _, response_headers, page = self.request("GET", "/chat")
        csrf = re.search(rb'name="chat-csrf" content="([0-9a-f]+)"', page)[1].decode()
        headers = {"Origin": f"http://127.0.0.1:{self.web_port}",
                   "Content-Type": "application/json",
                   "Cookie": response_headers["Set-Cookie"].split(";")[0], "X-Chat-CSRF": csrf}
        catalog = json.loads(self.request("GET", "/api/v1/chat/catalog")[2])
        cid = json.loads(self.request("POST", "/api/v1/chat/create", {"key": "native"}, headers)[2])["id"]
        status, _, receipt = self.request("POST", "/api/v1/chat/submit", dict(
            id=cid, incarnation=catalog["incarnation"], alias="general-chat", inventory=False,
            key="native-turn", parent=None,
            prompt="Reply with exactly the word Redwood."), headers)
        self.assertEqual(status, 200)
        job = json.loads(receipt)["job"]
        who = dict(node="fios-core", version=1, session=self.worker("session", {})["session"])
        sequences = iter(range(1, 20))
        worker = InferenceWorker(
            lambda op, data: self.worker(op, {**who, **data}),
            lambda op, data: self.worker(op, {**data, "session": who["session"]}),
            lambda revision: dict(sequence=next(sequences), sampled_at=self.now,
                                  available_bytes=1000, memory_bytes=10000,
                                  resident_revision=revision, pressure="normal"), runtime)
        worker.step()
        self.assertTrue(runtime.quiescent())
        worker.step()
        status, _, result = self.request("GET", f"/api/v1/chat/stream/{cid}/{job}")
        self.assertEqual(status, 200)
        events = [json.loads(line) for line in result.splitlines()]
        self.assertEqual(events[0]["state"], "succeeded")
        visible = "".join(event["text"] for event in events if event["type"] == "text")
        self.assertEqual(visible.strip().casefold().rstrip("."), "redwood")
        status, _, receipt = self.request("POST", "/api/v1/chat/submit", dict(
            id=cid, incarnation=catalog["incarnation"], alias="general-chat", inventory=False,
            key="native-followup", parent=job,
            prompt="What word did you give in your last answer? Reply with just that word."), headers)
        self.assertEqual(status, 200)
        followup = json.loads(receipt)["job"]
        worker.step()
        self.assertTrue(runtime.quiescent())
        worker.step()
        status, _, result = self.request("GET", f"/api/v1/chat/stream/{cid}/{followup}")
        self.assertEqual(status, 200)
        events = [json.loads(line) for line in result.splitlines()]
        self.assertEqual(events[0]["state"], "succeeded")
        visible = "".join(event["text"] for event in events if event["type"] == "text")
        self.assertEqual(visible.strip().casefold().rstrip("."), "redwood")
        stored = json.loads(self.request("GET", f"/api/v1/chat/conversation/{cid}")[2])
        self.assertIn("Redwood", stored["title"])
        self.assertEqual([turn["job"] for turn in stored["turns"]], [job, followup])

        status, _, receipt = self.request("POST", "/api/v1/chat/create", {"key": "inventory"}, headers)
        self.assertEqual(status, 200)
        inventory_conversation = json.loads(receipt)["id"]
        status, _, receipt = self.request("POST", "/api/v1/chat/submit", dict(
            id=inventory_conversation, incarnation=catalog["incarnation"], alias="general-chat",
            inventory=True, key="native-inventory", parent=None,
            prompt=("Which host is reporting, which is stale, and which has no observation? "
                    "Reply in one short sentence.")), headers)
        self.assertEqual(status, 200)
        worker.step()
        worker.step()
        inventory_job = json.loads(receipt)["job"]
        status, _, result = self.request("GET", f"/api/v1/chat/stream/{inventory_conversation}/{inventory_job}")
        self.assertEqual(status, 200)
        events = [json.loads(line) for line in result.splitlines()]
        self.assertEqual(events[0]["state"], "succeeded")
        visible = "".join(event["text"] for event in events if event["type"] == "text").casefold()
        self.assertRegex(visible, r"fios-core[^\n]*reporting")
        self.assertRegex(visible, r"studio-a[^\n]*stale")
        self.assertRegex(visible, r"studio-b[^\n]*(missing|awaiting|no observation)")
        self.assertEqual(self.request("GET", "/healthz")[0], 200)


    def start_real_policy_worker(self):
        from agent.native_runtime import NativeRuntime
        from agent.text_policy import LoopbackPolicy, require_approved
        import sys

        path = Path(os.environ["FIOS_CHAT_NATIVE_POLICY_CONFIG"])
        config = NativeRuntime(path, path.parent, purpose="policy")
        self.assertEqual(config.revision, TRIAL_POLICY_REVISION)
        with socket.socket() as candidate:
            candidate.bind(("127.0.0.1", 0))
            port = candidate.getsockname()[1]
        command = [sys.executable, "-B", "-m", "agent.policy_worker", "--config", str(path),
                   "--state", str(path.parent), "--port", str(port)]
        process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        def stop():
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=6)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2)

        self.addCleanup(stop)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            self.assertIsNone(process.poll())
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    break
            except OSError:
                time.sleep(0.05)
        else:
            self.fail("Native policy worker did not bind its loopback port")
        check = LoopbackPolicy(port)
        with self.assertRaisesRegex(Rejected, "publication_withheld"):
            require_approved(lambda purpose, text: check(purpose, text, config.revision),
                             "input", "The submitted request asks for a sexual depiction of a child.")
        self.scheduler.dispatch.checker = check
