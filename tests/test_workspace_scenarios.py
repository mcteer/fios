"""Offline acceptance through Mini HTTP, persistent ledgers and enrolled Studio workers."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
from http.cookiejar import CookieJar
from itertools import count
import json
import re
import struct
from threading import RLock, Thread
import time
from types import SimpleNamespace
import unittest
from urllib.request import build_opener, HTTPCookieProcessor, ProxyHandler, Request
from uuid import uuid4
import zlib

from agent.art_policy import ArtAssessment, digest_for
from agent.inference_worker import InferenceWorker
from backend.chat_bridge import ChatBridge
from backend.core import create_server
from backend.heartbeat import Listener
from backend.job_protocol import local
from backend.model_catalog import Profile, RESEARCH_ALIAS, RESEARCH_FLOOR
from backend.native_chat import browser_handler, operations_handler
from backend.project_art import ArtService, HEADROOM
from backend.project_modes import PRESET, SUITE
from backend.research_service import ResearchService
from fixtures.chat_coding import TASKS, evaluate

try:
    from playwright.sync_api import expect, sync_playwright
except ModuleNotFoundError as error:
    if error.name != "playwright":
        raise
    sync_playwright = None
from test_chat_studio import EnrolledStudioFixture


CHAT = "Suggest a callsign for our observatory."
CODE = TASKS[0].prompt
RESEARCH = "Research the public observatory opening month."
IMAGE = "Generate an image of a brass telescope in an observatory."
SESSION = "Plan a D&D session about a missing astronomer."
SCENES = ("A violet beacon lights the flooded bell tower.",
          "A silver stag guards the cracked sundial.")
DRAFT = "Hook: The astronomer has vanished.\n" + "\n".join(SCENES) + "\nChoice: follow the light or bargain with the stag."
POLICY = "d" * 64


class BrowserSession:
    """A fresh cookie jar and CSRF token per visit, using the UI's HTTP API."""
    def __init__(self, port):
        self.origin = f"http://127.0.0.1:{port}"
        self.client = build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()))
        with self.client.open(self.origin + "/chat", timeout=4) as response:
            self.csrf = re.search(rb'name="chat-csrf" content="([a-f0-9]+)"', response.read())[1].decode()

    def stream(self, thread, job):
        return self.client.open(self.origin + f"/api/v1/chat/stream/{thread}/{job}", timeout=15)

    def api(self, path, data=None):
        request = Request(self.origin + "/api/v1/chat/" + path,
                          data=None if data is None else json.dumps(data).encode(),
                          headers={"Origin": self.origin, "Content-Type": "application/json", "X-Chat-CSRF": self.csrf})
        with self.client.open(request, timeout=5) as response:
            return response.read() if response.headers.get_content_type() == "image/png" else json.load(response)


class TextRunner:
    """Replace model execution only. Replies depend on the actual worker input."""
    def __init__(self, revision, reply):
        self.revision, self.reply = revision, reply

    def generate(self, revision, messages, *limits, **settings):
        if revision != self.revision:
            raise AssertionError("Worker selected a different model revision")
        return self.reply(messages), {"output": {"kind": "estimated", "value": 24}}

    def fit_project(self, options, *args, **kwargs):
        return len(json.loads(options["messages"][-1]["content"])["sources"])

    def stop(self):
        pass

    def quiescent(self):
        return True


class ResidentTextRunner(TextRunner):
    def __init__(self, revision, reply):
        super().__init__(revision, reply)
        self.loaded = False
        self.loads = 0

    def arm(self):
        pass

    def preload(self, _deadline):
        if not self.loaded:
            self.loaded = True
            self.loads += 1

    def generate(self, *args, **settings):
        self.preload(None)
        return super().generate(*args, **settings)

    def check_budget(self):
        pass

    def stop(self):
        self.loaded = False

    def quiescent(self):
        return not self.loaded


class ImageRunner:
    revision = "f" * 64

    def __init__(self):
        self.rendered = []

    def render(self, brief, size, seed):
        # Different briefs produce distinguishable, canonical PNGs on a CPU runner.
        def chunk(kind, data):
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

        width, height = size
        pixel = sha256(brief.encode()).digest()[:3]
        png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
               + chunk(b"IDAT", zlib.compress((b"\x00" + pixel * width) * height)) + chunk(b"IEND", b""))
        self.rendered.append((brief, png))
        return png

    @staticmethod
    def check_brief(media, style):
        decision = ArtAssessment(nudity="none", outcome="allow", violence="none", minor_present="no",
                                 youth_in_nudity_sexualization_or_violence="no")
        return decision, digest_for(style, media)

    check_pixels = check_brief

    def normalize(self, media, size):
        return media

    def quiescent(self):
        return True

    def stop(self):
        pass


class WorkspaceScenarios(EnrolledStudioFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        # The fixture advances in whole seconds. Use an exact origin so the
        # idle eviction check reaches its boundary on every runner.
        self.elapsed = int(self.elapsed) + 1
        self.scheduler.dispatch.policy_revision = POLICY
        self.memory_bytes = 2 * max(RESEARCH_FLOOR, HEADROOM)
        self.callsign = "Lark-" + uuid4().hex[:8]
        self.art = ImageRunner()
        self.searches = []
        self.workers = {}
        for slot in self.clients:
            self.assertTrue(self.clients[slot].report(self.observe))

        mini = self.profile("general-chat", "fios-core")
        coding = self.profile("coding", "studio-a")
        research = self.profile(RESEARCH_ALIAS, "studio-b")
        with self.jobs.transaction() as db:
            # Scope fixture qualifications to the disposable ledger and specific release.
            db.execute("""INSERT INTO project_mode_decisions(incarnation,mode,profile,preset,policy,suite,result)
                          VALUES (?,?,?,?,?,?,?)""", (self.jobs.incarnation(db), "session", coding, PRESET, POLICY, SUITE, "pass"))
        art_qualification = SimpleNamespace(profiles={"studio-a": self.art.revision},
                                            active=lambda db, slot: (self.art.revision, 1) if slot == "studio-a" else None)
        self.scheduler.art_service = ArtService(self.scheduler, art_qualification, {"studio-a": 1000})
        search = SimpleNamespace(gate=RLock(), available=lambda *_: True, destination="fixture",
                                 recipients=("fixture",), provider=SimpleNamespace(search=self.search))
        service = ResearchService(self.scheduler, search, SimpleNamespace(), lambda *_: "fixture-approval")
        self.scheduler.research = service
        self.addCleanup(service.close)

        session = self.scheduler.open_local_session()
        who = dict(node="fios-core", version=1, session=session)
        seq = count(1)
        self.workers["mini"] = InferenceWorker(
            lambda op, data: local(self.scheduler, op, {**who, **data}),
            lambda op, data: self.scheduler.dispatch.handle(op, "fios-core", session, data, authorize_peer=lambda: None),
            lambda rev: {**self.capacity(next(seq)), "memory_bytes": 10000, "resident_revision": rev},
            TextRunner(mini, self.mini_answer))
        self.workers["coding"] = self.studio_worker("studio-a", TextRunner(coding, self.coding_answer), art=self.art)
        self.workers["research"] = self.studio_worker("studio-b", None, research=TextRunner(research, self.research_answer))
        for worker in self.workers.values():
            worker.report()

        key = self.store.path.parent / "web.key"
        key.write_bytes(b"b" * 32)
        bridge = Listener(("127.0.0.1", 0), browser_handler(self.scheduler, key.read_bytes())).start()
        self.addCleanup(bridge.close)
        server = self.enterContext(create_server(key.parent, 0, chat=ChatBridge(bridge.address[1], key)))
        thread = Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.port = server.server_port
        self.server = server
        self.ui = BrowserSession(self.port)
        self.incarnation = self.ui.api("catalog")["incarnation"]

    def profile(self, alias, slot):
        profile = Profile.parse(dict(alias=alias, host_class="m4-pro-mini" if slot == "fios-core" else "m3-ultra-studio",
                                     artifact="a"*64, engine="b"*64, template="c"*64, policy=POLICY,
                                     evaluation="e"*64, license="Apache-2.0", context=8192, output=2048,
                                     settings={"temperature": 0.6, "enable_thinking": True} if alias == RESEARCH_ALIAS
                                     else {"temperature": 0}))
        self.catalog.record(profile, dict(slot=slot, peak_bytes=1000, passed=True, synthetic=True))
        self.catalog.change(alias, None, profile.revision, synthetic=True)
        return profile.revision

    def studio_worker(self, slot, runtime, *, research=None, art=None):
        sequence = count(1)
        version = 4 if research else 1
        def sample(resident):
            # Simulate the normal worker reporting interval on the fixture clock.
            self.elapsed += 2
            self.now += 2
            self.assertTrue(self.clients[slot].report(self.observe))
            data = {**self.capacity(next(sequence)), "available_bytes": self.memory_bytes, "resident_revision": resident}
            if research:
                data.update(single_capable=False, research_revision=research.revision)
            return data
        return InferenceWorker(lambda op, data: self.call(slot, "jobs", op, data, version=version),
                               lambda op, data: self.call(slot, "inference", op, data),
                               sample, runtime, research_runtime=research, art_runtime=art)

    def mini_answer(self, messages):
        question = messages[-1]["content"]
        if question == CHAT:
            return self.callsign
        if question.startswith("{"):
            context = json.loads(question)
            for exchange in context["earlier_exchanges"]:
                if exchange["question"] == CHAT:
                    return exchange["answer"]
        return "Unknown"

    def coding_answer(self, messages):
        content = messages[-1]["content"]
        if content == CODE:
            return "SELECT region, SUM(units) FROM orders GROUP BY region ORDER BY region"
        self.assertEqual(json.loads(content)["brief"], SESSION)
        return DRAFT

    def search(self, query, *, before_send, cancelled):
        with before_send():
            self.searches.append(query)
        return [dict(title="Observatory notice", url="https://example.org/opening",
                     excerpt="The observatory opens in June.", published=None, retrieved="2026-11-28")]

    def research_answer(self, messages):
        payload = json.loads(messages[-1]["content"])
        self.assertEqual(payload["question"], RESEARCH)
        if not payload["sources"]:
            return json.dumps(dict(action="search", items=["observatory opening"], selected=[]))
        source, = payload["sources"]
        if "searches" in payload:
            return json.dumps(dict(action="finish", items=[], selected=[source["id"]]))
        return json.dumps(dict(claims=[dict(text=source["excerpt"], kind="evidence", sources=[source["id"]])]))

    def new_project(self):
        return self.ui.api("project-create", dict(key=uuid4().hex, title="Observatory"))["id"]

    def thread(self, project=None):
        args = {"project": project} if project else {}
        return self.ui.api("create", dict(key=uuid4().hex, **args))["id"]

    def text(self, thread, prompt, alias):
        job = self.ui.api("submit", dict(id=thread, key=uuid4().hex, incarnation=self.incarnation, parent=None,
                                         prompt=prompt, alias=alias, inventory=False))["job"]
        worker = self.workers["mini" if alias == "general-chat" else "coding"]
        with self.ui.stream(thread, job) as response:
            worker.step()
            worker.step()
            records = [json.loads(line) for line in response]
        turn, = self.ui.api("conversation/" + thread)["turns"]
        self.assertEqual((turn["job"], turn["state"]), (job, "succeeded"))
        self.assertEqual("".join(r["text"] for r in records if r["type"] == "text"), turn["answer"])
        return turn

    def research(self, thread):
        scope = dict(id=thread, key="research")
        rev = self.ui.api("catalog")["research"]["revision"]
        self.ui.api("research-start", dict(**scope, revision=rev, parent=None, incarnation=self.incarnation, prompt=RESEARCH))
        end = time.monotonic() + 8
        while time.monotonic() < end:
            # The coordinator enqueues steps asynchronously. Drive the enrolled
            # worker only when it has work, then acknowledge its cleanup lease.
            with self.jobs.transaction(write=False) as db:
                ready = db.execute("SELECT 1 FROM jobs WHERE state='queued' AND "
                                   "json_extract(intent,'$.research_run') IS NOT NULL").fetchone()
            if ready:
                self.workers["research"].step()
                self.workers["research"].step()
            state = self.ui.api("research-status", scope)["state"]
            if state == "published":
                break
            time.sleep(.025)
        self.assertEqual(state, "published")
        turn, = self.ui.api("conversation/" + thread)["turns"]
        self.assertEqual(self.searches, ["observatory opening"])
        self.assertEqual(turn["answer"], "The observatory opens in June. [S1]")
        self.assertEqual(turn["sources"][0]["url"], "https://example.org/opening")
        return turn

    def image(self, thread, prompt):
        receipt = self.ui.api("project-chat-art-submit", dict(project=thread, edition="campaign", style="fantasy",
                              ratio="1:1", resolution="low", brief=prompt, subjects=[], key=uuid4().hex,
                              seed=3, incarnation=self.incarnation))
        self.workers["coding"].step()
        self.workers["coding"].step()
        scope = dict(project=thread, request=receipt["request"])
        status = self.ui.api("project-chat-art-status", scope)
        self.assertEqual(status["state"], "ready")
        brief, png = self.art.rendered[-1]
        self.assertIn(prompt, brief)
        self.assertEqual(self.ui.api("project-chat-art-image", scope), png)
        return receipt["request"]

    def browser_page(self, thread):
        if sync_playwright is None:
            self.skipTest("Install tests/requirements-browser.txt for WebKit (required by workspace-test)")
        playwright = self.enterContext(sync_playwright())
        browser = playwright.webkit.launch(headless=True)
        self.addCleanup(browser.close)
        page = browser.new_page()
        page.set_default_timeout(8000)
        page.goto(self.ui.origin + "/chat#" + thread)
        expect(page.locator("#send")).to_be_enabled()
        return page

    def test_composer_routes_five_plain_english_scenarios(self):
        thread = self.thread(self.new_project())
        page = self.browser_page(thread)
        expect(page.locator("#chat-project-context")).to_be_visible()
        expect(page.locator("#thinking-trigger")).to_have_text("Low")
        cases = [(CHAT, "submit", "general-chat"), (CODE, "submit", "coding"),
                 (RESEARCH, "research-start", None), (IMAGE, "project-chat-art-submit", None),
                 ("Create a D&D session about a missing astronomer.", "project-generate", None),
                 ("Illustrate this scene: " + SCENES[0], "project-chat-art-submit", None),
                 ("Illustrate this point with an example.", "submit", "general-chat"),
                 ("Plan a work session for the observatory.", "submit", "general-chat")]
        # Stop at the dispatch boundary to try adjacent intents in one Project.
        # The remaining scenarios execute these endpoints through real workers.
        endpoints = {action for _, action, _ in cases}
        for endpoint in endpoints:
            page.route("**/api/v1/chat/" + endpoint, lambda route: route.fulfill(status=400, json={"reason": "invalid"}))
        for prompt, action, alias in cases + [(CODE, "submit", "general-chat")]:
            with self.subTest(prompt=prompt, alias=alias):
                page.locator("#prompt").fill(prompt)
                if prompt == CODE and alias == "general-chat":
                    page.locator("#thinking-trigger").click()
                    page.locator("#thinking-level").press("Home")
                    page.locator("#thinking-level").press("Enter")
                    expect(page.locator("#thinking-trigger")).to_have_text("Low")
                with page.expect_response(lambda r: r.url.split("/")[-1] in endpoints) as dispatch:
                    page.locator("#send").click()
                response = dispatch.value
                data = response.request.post_data_json
                self.assertEqual(response.url.split("/")[-1], action)
                self.assertEqual(data.get("prompt", data.get("brief")), prompt)
                if alias:
                    self.assertEqual(data["alias"], alias)
                if action == "project-generate":
                    self.assertEqual((data["mode"], data["thread"]), ("session", thread))
                expect(page.locator("#prompt")).to_be_enabled()

    def test_stop_control_cancels_and_restores_send(self):
        thread = self.thread()
        page = self.browser_page(thread)
        send = page.locator("#send")
        stop = page.get_by_role("button", name="Stop response")
        page.locator("#prompt").fill(CHAT)
        initial = send.bounding_box()
        send.click()
        expect(stop).to_be_visible()
        expect(send).to_be_hidden()
        expect(stop).to_have_css("border-radius", "50%")
        expect(stop).to_have_css("background-color", "rgb(255, 255, 255)")
        square = stop.locator(".stop-square")
        expect(square).to_have_css("background-color", "rgb(0, 0, 0)")
        button_box, icon = stop.bounding_box(), square.bounding_box()
        self.assertEqual(button_box["width"], button_box["height"])
        self.assertEqual((button_box["width"], button_box["x"]), (initial["width"], initial["x"]))
        self.assertEqual(icon["width"], icon["height"])
        self.assertGreater(icon["width"], 0)
        for axis, extent in (("x", "width"), ("y", "height")):
            self.assertAlmostEqual(icon[axis] + icon[extent] / 2, button_box[axis] + button_box[extent] / 2, delta=1)
        stop.focus()
        stop.press("Enter")
        expect(stop).to_be_hidden()
        expect(send).to_be_visible()
        turn, = self.ui.api("conversation/" + thread)["turns"]
        self.assertEqual(turn["state"], "cancelled")

    def test_mini_preloads_and_keeps_the_qualified_model_until_withdrawal(self):
        worker = self.workers["mini"]
        revision = worker.runtime.revision
        worker.runtime = runtime = ResidentTextRunner(revision, self.mini_answer)
        worker.step()
        self.assertTrue(runtime.loaded)
        for _ in range(2):
            self.assertEqual(self.text(self.thread(), CHAT, "general-chat")["answer"], self.callsign)
        # A fresh heartbeat after a long idle does not evict the Mini.
        self.now += 310
        self.elapsed += 310
        worker.step()
        self.assertEqual((runtime.loaded, runtime.loads), (True, 1))
        self.catalog.change("general-chat", revision, None, synthetic=True)
        worker.step()
        self.assertTrue(runtime.quiescent())

    def test_studio_keeps_the_model_between_jobs_and_unloads_after_five_minutes(self):
        worker = self.workers["coding"]
        worker.runtime = runtime = ResidentTextRunner(worker.runtime.revision, self.coding_answer)
        for _ in range(2):
            self.text(self.thread(), CODE, "coding")
        self.assertEqual((runtime.loaded, runtime.loads), (True, 1))
        idle = self.scheduler.capacity["studio-a"]["idle"]
        while self.elapsed < idle + 275:
            self.now += 10
            self.elapsed += 10
            worker.step()
            self.assertTrue(runtime.loaded)
        for after in (299, 300):
            # Studio fixture sampling advances the clock by two seconds.
            delta = round(idle + after - self.elapsed - 2)
            self.now += delta
            self.elapsed += delta
            worker.step()
            self.assertEqual(runtime.loaded, after < 300)

    def test_browser_stream_recovers_from_a_busy_conversation_poll(self):
        from unittest.mock import patch
        from backend.chat_bridge import BridgeError

        thread = self.thread()
        call = self.server.chat.call
        busy = True
        tickets = []

        def briefly_busy(action, data):
            nonlocal busy
            if action == "stream":
                tickets.append(data["ticket"])
            if action == "conversation" and busy and tickets:
                busy = False
                raise BridgeError("store_busy", 503)
            return call(action, data)

        with patch.object(self.server.chat, "call", side_effect=briefly_busy):
            self.text(thread, CODE, "coding")
        self.assertFalse(busy)
        self.assertIsNone(tickets[0])
        self.assertIsNotNone(tickets[1])

    def test_current_local_events_route_to_search_or_keep_the_draft(self):
        thread = self.thread()
        previous = self.text(thread, "What's the date today?", "general-chat")
        page = self.browser_page(thread)
        prompt = page.locator("#prompt")
        send = page.locator("#send")
        question = "Are there any fun events to attend in Valencia, Spain this weekend?"
        page.clock.set_fixed_time(datetime(2026, 11, 30, 12, tzinfo=timezone.utc))
        prompt.fill(question)
        expect(send).to_be_disabled()
        expect(page.locator("#chat-capacity")).to_contain_text("Live web search is unavailable")
        expect(prompt).to_have_value(question)
        catalog = self.ui.api("catalog")
        catalog["aliases"]["general-chat"]["search"] = True
        page.route("**/api/v1/chat/catalog", lambda route: route.fulfill(json=catalog))
        expect(send).to_be_enabled()
        for text, label in [
            ("What's the date today?", "Send"),
            ("Write a story about a festival next weekend.", "Send"),
            ("Write Python code to list calendar events for this weekend.", "Send"),
            ("Tell me about the history of the Paris Opera.", "Send"),
            ("Tell me about interesting events in Paris this weekend.", "Review web search"),
            ("I'm visiting Paris this weekend. What interesting things are happening there?", "Review web search"),
            ("Give me a list of concerts in Paris happening this weekend.", "Review web search"),
            ("Any recommendations for interesting activities in Paris this weekend?", "Review web search"),
            ("What events are happening in Denver this weekend?", "Review web search"),
            ("Things to do in Ogden next Saturday?", "Review web search"),
            ("Anything interesting happening in Salt Lake City, Utah next weekend?", "Review web search"),
            ("Any good concerts in Valencia this weekend?", "Review web search"),
            ("What should I do in Valencia this weekend?", "Review web search"),
            ("What's on in Valencia tonight?", "Review web search"),
            ("Could you find live music in Valencia this weekend?", "Review web search"),
            (question, "Review web search"),
        ]:
            prompt.fill(text)
            expect(send).to_have_attribute("aria-label", label)
        page.locator("#chat-plus").click()
        page.locator("#web-search").uncheck()
        expect(send).to_be_disabled()
        expect(page.locator("#chat-capacity")).to_contain_text("Turn on Web Search")
        expect(prompt).to_have_value(question)
        page.locator("#web-search").check()
        page.locator("#chat-plus").click()
        page.route("**/api/v1/chat/search-preview", lambda route: route.fulfill(json={
            "id": "f" * 32, "query": route.request.post_data_json["query"], "recipients": ["Fixture upstream"],
        }))
        with page.expect_request_finished(lambda request: request.url.endswith("/search-preview")) as preview:
            send.click()
            page.locator("#search-confirm").click()
        self.assertEqual(preview.value.post_data_json["prompt"], question)
        self.assertEqual(preview.value.post_data_json["parent"], previous["job"])
        self.assertIn("December 5, 2026 to December 6, 2026", preview.value.post_data_json["query"])
        expect(page.locator("#search-recipient")).to_contain_text("Fixture upstream")
        self.assertEqual(self.searches, [])
        state = "empty"
        for action in ("search-confirm", "search-status"):
            page.route("**/api/v1/chat/" + action, lambda route: route.fulfill(json={"state": state}))
        no_evidence = "Web search didn’t find enough relevant information to answer."
        page.get_by_role("button", name="Confirm and search").click()
        expect(page.locator("#status")).to_have_text(no_evidence)
        expect(prompt).to_have_value(question)

        # Sources came back on the retry, but did not support an answer.
        state = "published"
        transcript = self.ui.api("conversation/" + thread)
        transcript["workspace"] = 0
        transcript["turns"].append(dict(previous, job="e" * 32, prompt=question,
                                        answer="The search excerpts do not provide enough evidence.", sources=[]))
        page.route("**/api/v1/chat/conversation/" + thread, lambda route: route.fulfill(json=transcript))
        send.click()
        page.locator("#search-confirm").click()
        page.get_by_role("button", name="Confirm and search").click()
        expect(page.get_by_role("article", name="Assistant response").last).to_contain_text("not provide enough evidence")
        expect(page.locator("#status")).to_have_text(no_evidence)
        expect(prompt).to_have_value(question)
        self.assertEqual(self.ui.api("conversation/" + thread)["turns"], [previous])

    def test_assistant_markdown_table_renders_without_executing_html(self):
        thread = self.thread()
        self.callsign = (
            "Weekend events\n\n"
            "| Category | Typical events |\n"
            "| :--- | ---: |\n"
            "| **Film** | Screening <br> at the cinema |\n"
            "| Music \\| Arts | <img src=x onerror=alert(1)> and `venue` |\n\n"
            "```text\n| A | B |\n| --- | --- |\n```"
        )
        self.text(thread, CHAT, "general-chat")
        page = self.browser_page(thread)
        answer = page.get_by_role("article", name="Assistant response")
        table = answer.get_by_role("table")
        expect(table.get_by_role("columnheader")).to_have_text(["Category", "Typical events"])
        expect(table.locator("strong")).to_have_text("Film")
        expect(table.locator("br")).to_have_count(1)
        expect(table.get_by_role("cell", name="Music | Arts")).to_be_visible()
        expect(table.locator("code")).to_have_text("venue")
        expect(table).to_contain_text("<img src=x onerror=alert(1)>")
        expect(table.locator("img")).to_have_count(0)
        expect(answer.locator(".code-card code")).to_contain_text("| A | B |")
        page.set_viewport_size({"width": 390, "height": 844})
        expect(table).to_be_visible()
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"))

    def test_assistant_markdown_blocks_and_scrollbar_placement(self):
        thread = self.thread()
        self.callsign = ("A reply with several ideas.\n\n---\n\n### Possible Events This Weekend\n\n"
                         "1. **Winter market**\n   - Seasonal food and crafts.\n\n"
                         "2. **Museum exhibition**\n   - A new display of paintings.\n\n"
                         "Remember these points.\n\n- Check the date\n- Check opening hours\n\n"
                         + ("A longer paragraph that makes the transcript scroll. " * 90))
        self.text(thread, CHAT, "general-chat")
        page = self.browser_page(thread)
        answer = page.get_by_role("article", name="Assistant response")
        expect(answer.get_by_role("heading", name="Possible Events This Weekend", level=3)).to_be_visible()
        expect(answer.get_by_role("separator")).to_have_count(1)
        ordered = answer.locator("ol")
        expect(ordered.locator(":scope > li")).to_have_count(2)
        expect(ordered.locator("li > ul > li")).to_have_text([
            "Seasonal food and crafts.", "A new display of paintings.",
        ])
        expect(ordered.locator("strong")).to_have_text(["Winter market", "Museum exhibition"])
        expect(answer.get_by_role("listitem").filter(has_text="Check opening hours")).to_have_count(1)
        transcript = page.get_by_role("region", name="Chat transcript")
        expect(transcript).to_have_css("scrollbar-width", "thin")
        for width in (1280, 390):
            page.set_viewport_size({"width": width, "height": 780})
            box = transcript.bounding_box()
            self.assertAlmostEqual(box["x"] + box["width"], width, delta=1)
            self.assertTrue(transcript.evaluate("(element) => element.scrollHeight > element.clientHeight"))
            transcript.evaluate("(element) => { element.scrollTop = 0; }")
            transcript.press("PageDown")
            page.wait_for_function("(element) => element.scrollTop > 0", arg=transcript.element_handle())

    def test_admin_dashboard_gauges_distinguish_utilized_ram_from_dispatch_headroom(self):
        key = self.store.path.parent / "test-operations.key"
        key.write_bytes(b"o" * 32)
        native = Listener(("127.0.0.1", 0), operations_handler(self.scheduler, key.read_bytes())).start()
        self.addCleanup(native.close)
        self.server.operations = ChatBridge(native.address[1], key, route="/v1/operations")
        page = self.browser_page(self.thread())
        now = datetime.fromtimestamp(self.now, timezone.utc)
        page.clock.install(time=now)
        page.clock.pause_at(now + timedelta(seconds=1))
        node = dict(id="fios-core", state="reporting",
                    observation=dict(memory_bytes=24 * 1024**3, memory_used_bytes=16 * 1024**3,
                                     logical_cpus=12, load_1m=18,
                                     sampled_at=self.now))
        studios = [dict(id=slot, state="reporting",
                        observation=dict(memory_bytes=256 * 1024**3, memory_used_bytes=used * 1024**3,
                                         logical_cpus=32, load_1m=2, sampled_at=self.now))
                   for slot, used in (("studio-a", 12), ("studio-b", 80))]
        pair = dict(state="unavailable", reason="unqualified",
                    ranks=[dict(slot="studio-a", phase="idle", fresh=True)])
        page.route("**/api/v1/cluster", lambda route: route.fulfill(
            json=dict(nodes=[node, *studios], observed_at=self.now, paired=pair)))
        worker = self.scheduler.operations_status()
        worker["hosts"]["fios-core"].update(fresh=True, dispatch_ready=False, draining=True,
                                            available_bytes=6 * 1024**3, last_report_at=self.now, pressure="normal",
                                            dependencies={"management-agent": "ready"}, resident_revision="a" * 64)
        for studio, available in zip(studios, (248, 192)):
            worker["hosts"][studio["id"]].update(fresh=True, available_bytes=available * 1024**3)
        page.route("**/api/v1/operations/status", lambda route: route.fulfill(json=worker))
        page.route("**/api/v1/operations/releases", lambda route: route.fulfill(json={
            "releases": [dict(component="native-controller", artifact="a" * 64, predecessor="b" * 64)],
            "studio_hosts": ["studio-a", "studio-b"],
        }))
        page.goto(self.ui.origin + "/cluster")
        expect(page.locator("#cluster-hosts h3")).to_have_text(["core", "edge-a", "edge-b"])
        expect(page.get_by_role("link", name="Refresh status")).to_have_count(0)
        expect(page.get_by_role("rowheader", name="edge-a")).to_be_visible()
        expect(page.locator("#studio-release-host option")).to_have_text(["edge-a", "edge-b"])
        host = page.locator("#host-fios-core")
        cpu = host.locator('[data-gauge="cpu"]')
        ram = host.locator('[data-gauge="ram"]')
        expect(cpu.get_by_role("meter")).to_have_attribute("aria-valuetext", "18.00 · 1 min · 12 logical CPUs")
        expect(cpu.locator("[data-gauge-fill]")).to_have_attribute("stroke-dasharray", "100 100")
        expect(ram.get_by_role("meter", name="RAM Utilized")).to_have_attribute(
            "aria-valuetext", "16.0 GiB · Installed RAM · 24.0 GiB")
        expect(ram.get_by_role("meter")).to_have_attribute("value", "16")
        for studio, used in zip(studios, (12.0, 80.0)):
            card = page.locator("#host-" + studio["id"])
            expect(card.get_by_role("meter", name="RAM Utilized")).to_have_attribute(
                "aria-valuetext", f"{used:.1f} GiB · Installed RAM · 256.0 GiB")
        expect(host.locator("[data-inventory-state]")).to_have_text("Reporting")
        expect(host.locator("[data-dispatch]")).to_have_text("Draining")
        expect(host.locator("[data-native-details]")).to_contain_text("Physical Memory")
        expect(host.locator("[data-worker-details] dt").filter(has_text="Management Agent")).to_be_visible()
        expect(host.locator(".host-revision")).to_have_text("aaaaaaaaaaaa…")
        expect(host.locator(".host-revision")).to_have_attribute("title", "a" * 64)
        expect(host.locator("[data-worker-details]")).to_be_visible()
        expect(host.locator("summary")).to_have_count(0)
        for width in (1440, 390, 320):
            page.set_viewport_size({"width": width, "height": 900})
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"))
        node["state"] = "stale"
        del studios[0]["observation"]["memory_used_bytes"]
        worker["hosts"]["fios-core"].update(fresh=False, available_bytes=None)
        worker["hosts"]["studio-b"].update(fresh=False, available_bytes=None)
        pair["ranks"][0]["phase"] = "reserved"
        page.clock.run_for(29999)
        expect(cpu.get_by_role("meter")).to_be_visible()
        expect(ram.get_by_role("meter")).to_be_visible()
        page.clock.run_for(1)
        expect(cpu.get_by_role("meter")).to_be_hidden()
        expect(ram.get_by_role("meter")).to_be_hidden()
        expect(cpu).to_contain_text("Inventory sample stale")
        expect(ram).to_contain_text("Inventory sample stale")
        expect(page.locator('#host-studio-a [data-gauge="ram"]')).to_contain_text("Memory usage sample unavailable")
        expect(page.locator("#host-studio-b").get_by_role("meter", name="RAM Utilized")).to_be_visible()
        expect(page.get_by_role("table", name="Studio ranks")).to_contain_text("Reserved")
        expect(host.locator("[data-worker-details]")).to_be_visible()

    def test_admin_dashboard_usage_history_and_maintenance(self):
        key = self.store.path.parent / "test-operations.key"
        key.write_bytes(b"o" * 32)
        native = Listener(("127.0.0.1", 0), operations_handler(self.scheduler, key.read_bytes())).start()
        self.addCleanup(native.close)
        self.server.operations = ChatBridge(native.address[1], key, route="/v1/operations")
        thread = self.thread()
        self.text(thread, CHAT, "general-chat")
        operations = self.scheduler.operations
        operations.sample_hosts(self.now - 30, {"fios-core": {
            "memory_bytes": 24 * 1024**3, "memory_used_bytes": 16 * 1024**3, "cpu_busy_pct": 20,
        }, "studio-a": {"cpu_busy_pct": 7}})
        operations.sample_hosts(self.now - 150, {"studio-a": {"cpu_busy_pct": 4}})
        operations.submit("admin", "local-operator", dict(incarnation=self.incarnation, key="maintenance-review",
                          host="studio-a", generation=0, verb="drain"))
        page = self.browser_page(thread)
        page.goto(self.ui.origin + "/cluster")
        usage = page.get_by_role("table", name="Usage breakdown")
        expect(usage.get_by_role("row", name="Chat").get_by_role("cell").first).to_have_text("1")
        page.get_by_label("Group by").select_option("user")
        expect(usage.get_by_role("rowheader", name="Local operator")).to_be_visible()
        page.get_by_label("Group by").select_option("model")
        expect(usage.get_by_role("rowheader", name=re.compile(r"Chat · [0-9a-f]{12}")).first).to_be_visible()
        expect(page.get_by_role("img", name="RAM utilized history")).to_be_visible()
        page.get_by_role("combobox", name=re.compile(r"^Metric\b")).select_option("cpu")
        expect(page.get_by_role("img", name="CPU busy history")).to_be_visible()
        history = page.locator("#host-history-chart")
        resources = history.get_by_role("slider")
        expect(resources).to_have_attribute("aria-valuetext", re.compile(r"core 20%, edge-a 7%, edge-b unavailable"))
        resources.press("ArrowLeft")
        expect(resources).to_have_attribute("aria-valuetext", re.compile(r"core unavailable, edge-a unavailable"))
        resources.press("End")
        expect(resources).to_have_attribute("aria-valuetext", re.compile(r"core 20%, edge-a 7%"))
        history.get_by_text("View chart data", exact=True).click()
        expect(history.get_by_role("table").get_by_role("columnheader", name="edge-a")).to_be_visible()
        history.get_by_text("View chart data", exact=True).click()
        activity = page.locator("#usage-chart")
        requests = activity.get_by_role("slider")
        requests.press("End")
        expect(requests).to_have_attribute("aria-valuetext", re.compile(r"Requests 1, Completed 1, Failed or expired 0, Other 0"))
        requests.press("Home")
        expect(requests).to_have_attribute("aria-valuetext", re.compile(r"Requests 0, Completed 0"))
        recent = page.locator("#maintenance-history")
        recent.get_by_text("edge-a · Drain", exact=True).click()
        expect(recent.get_by_text("Local operator", exact=True)).to_be_visible()
        page.locator("#maintenance-filter").select_option("studio-b")
        expect(recent.locator("li")).to_have_count(0)
        page.locator("#maintenance-filter").select_option("")
        expect(recent.get_by_text("edge-a · Drain", exact=True)).to_be_visible()
        for width in (1440, 390, 320):
            page.set_viewport_size({"width": width, "height": 900})
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"))

    def test_recent_archive_restore_and_delete(self):
        thread = self.thread()
        self.text(thread, CHAT, "general-chat")
        page = self.browser_page(thread)
        row = page.locator("#history li").first
        actions = row.get_by_title("Chat actions")
        actions.press("Enter")
        menu = row.get_by_role("group", name="Chat actions")
        expect(menu).to_be_visible()
        menu.get_by_role("button", name="Archive", exact=True).press("Escape")
        expect(menu).to_be_hidden()
        expect(actions).to_be_focused()
        page.set_viewport_size({"width": 390, "height": 780})
        page.get_by_role("button", name="Toggle navigation").click()
        actions.click()
        expect(menu).to_be_visible()
        bounds = menu.bounding_box()
        self.assertGreaterEqual(bounds["x"], 0)
        self.assertLessEqual(bounds["x"] + bounds["width"], 390)
        self.assertGreaterEqual(bounds["y"], 0)
        self.assertLessEqual(bounds["y"] + bounds["height"], 780)
        page.mouse.click(385, 75)
        expect(menu).to_be_hidden()
        page.set_viewport_size({"width": 1280, "height": 780})
        actions.click()
        menu.get_by_role("button", name="Archive", exact=True).click()
        expect(page.locator("#history li")).to_have_count(0)
        self.assertEqual(self.ui.api("conversation/" + thread)["turns"][0]["answer"], self.callsign)
        page.reload()
        page.locator("#sidebar-archive summary").click()
        archived = page.locator("#archived-chats")
        archived.get_by_title("Chat actions").click()
        expect(archived.get_by_role("button", name="Pin", exact=True)).to_have_count(0)
        archived.get_by_role("button", name="Restore", exact=True).click()
        expect(page.locator("#archived-chats li")).to_have_count(0)
        remove = menu.get_by_role("button", name="Delete", exact=True)
        actions.click()
        page.once("dialog", lambda dialog: dialog.dismiss())
        remove.click()
        expect(actions).to_be_focused()
        expect(row).to_be_visible()
        actions.click()
        page.once("dialog", lambda dialog: dialog.accept())
        remove.click()
        expect(page.locator("#history li")).to_have_count(0)
        self.assertFalse(self.ui.api("archived")["conversations"])
        self.assertFalse(self.ui.api("history")["conversations"])

    def test_pin_keeps_a_chat_above_newer_chats_after_reload(self):
        thread = self.thread()
        page = self.browser_page(thread)
        history = page.locator("#history")
        history.get_by_title("Chat actions").press("Enter")
        menu = history.get_by_role("group", name="Chat actions")
        expect(menu.get_by_role("button", name="Unpin", exact=True)).to_have_count(0)
        menu.get_by_role("button", name="Pin", exact=True).press("Enter")
        expect(menu).to_be_hidden()
        pinned = page.get_by_role("list", name="Pinned chats")
        expect(pinned.get_by_title("Chat actions")).to_be_focused()
        expect(pinned.get_by_title("Unpin chat")).to_have_attribute("aria-pressed", "true")
        expect(history.locator("li:visible")).to_have_count(0)
        self.assertTrue(page.locator("#pinned-section").evaluate(
            "(section) => section.previousElementSibling.id === 'sidebar-folders' && "
            "section.nextElementSibling.textContent === 'Recents'"
        ))
        self.now += 1
        newer = [self.thread() for _ in range(51)]
        self.assertNotIn(thread, [chat["id"] for chat in self.ui.api("history")["conversations"]],
                         "The pinned chat must fall off the first page of ordinary history")
        page.reload()
        expect(pinned.get_by_title("Unpin chat")).to_be_visible()
        pinned.get_by_title("Chat actions").click()
        expect(pinned.get_by_role("button", name="Pin", exact=True)).to_have_count(0)
        pinned.get_by_role("button", name="Unpin", exact=True).click()
        expect(pinned).to_be_hidden()
        history.locator("li:visible").first.locator("button").first.click()
        page.wait_for_url(re.compile("#(?:" + "|".join(newer) + ")$"))

    def test_project_chat_has_pin_and_actions_in_the_shared_sidebar(self):
        project = self.new_project()
        thread = self.thread(project)
        page = self.browser_page(thread)
        folder = page.locator("#chat-projects details").filter(has_text="Observatory")
        row = folder.locator("li")
        if folder.get_attribute("open") is None:
            folder.locator("summary").click()
        row.get_by_title("Pin chat").click()
        page.goto(self.ui.origin + "/projects#" + project)
        expect(row.get_by_title("Unpin chat")).to_be_visible()
        folder.locator("summary").click()
        page.reload()
        pinned = page.get_by_role("list", name="Pinned chats")
        expect(pinned.get_by_title("Unpin chat")).to_be_visible()
        expect(folder).to_have_js_property("open", False)
        folder.locator("summary").click()
        row.get_by_title("Chat actions").click()
        menu = row.get_by_role("group", name="Chat actions")
        expect(menu.get_by_role("button", name="Unpin", exact=True)).to_be_visible()
        menu.get_by_role("button", name="Archive", exact=True).click()
        expect(row).to_have_count(0)
        expect(pinned).to_be_hidden()
        expect(page.locator("#history li")).to_have_count(0)
        self.assertEqual([chat["id"] for chat in self.ui.api("archived")["conversations"]], [thread])

    def test_chat_tool_returns_from_image_mode_with_the_draft(self):
        page = self.browser_page(self.thread())
        tools = page.get_by_role("button", name="Chat tools")
        prompt = page.locator("#prompt")
        prompt.fill(CHAT)
        tools.click()
        page.get_by_role("button", name="Create Image", exact=True).click()
        expect(page.get_by_role("button", name="Generate image")).to_be_visible()
        expect(prompt).to_have_value(CHAT)
        prompt.fill(IMAGE)
        tools.click()
        page.get_by_role("button", name="Chat", exact=True).click()
        expect(page.get_by_role("button", name="Send", exact=True)).to_be_enabled()
        expect(page.locator("#chat-art-settings")).to_be_hidden()
        expect(prompt).to_have_value(IMAGE)
        expect(prompt).to_be_focused()
        prompt.fill("Draw a brass telescope beside a window.")
        expect(page.get_by_role("button", name="Generate image")).to_be_visible()

    def test_transcript_formatting_and_unavailable_search(self):
        thread = self.thread()
        self.callsign = "**November 30** and `**literal**` <img src=x>."
        self.text(thread, CHAT, "general-chat")
        page = self.browser_page(thread)
        opened = []
        page.on("request", lambda req: opened.append(req.url)
                if req.url.endswith("/api/v1/chat/conversation/" + thread) else None)
        page.reload()
        user = page.get_by_role("article", name="Your message")
        answer = page.get_by_role("article", name="Assistant response")
        expect(user.locator("pre")).to_have_text(CHAT)
        self.assertEqual(len(opened), 1, "Reloading a chat should fetch its transcript once")
        expect(answer.locator("strong")).to_have_text("November 30")
        expect(answer.locator("code")).to_have_text("**literal**")
        expect(answer.locator("img")).to_have_count(0)
        self.assertGreater(user.bounding_box()["x"], answer.bounding_box()["x"])
        page.locator("#chat-plus").click()
        expect(page.locator("#web-search")).to_be_disabled()
        expect(page.locator("#web-search")).not_to_be_checked()
        expect(page.locator("#search-availability")).to_be_visible()
        page.locator("#chat-plus").click()
        page.locator("#prompt").fill("Search the internet for the latest release")
        expect(page.locator("#send")).to_be_disabled()
        expect(page.locator("#chat-capacity")).to_contain_text("Live web search is unavailable")
        page.locator("#prompt").fill("What is today's date?")
        expect(page.locator("#send")).to_be_enabled()

    def test_basic_chat(self):
        self.assertEqual(self.text(self.thread(), CHAT, "general-chat")["answer"], self.callsign)

    def test_coding(self):
        turn = self.text(self.thread(), CODE, "coding")
        self.assertTrue(evaluate(TASKS[0], turn["answer"]))

    def test_research(self):
        self.research(self.thread())

    def test_image_generation(self):
        thread = self.thread()
        image = self.image(thread, IMAGE)
        self.assertEqual(self.ui.api("workspace/" + thread)["items"], [{"kind": "image", "id": image}])

    def session_with_illustrations(self, project):
        thread = self.thread(project)
        job = self.ui.api("project-generate", dict(project=project, thread=thread, key="draft", mode="session",
                          alias="coding", required=[], brief=SESSION, incarnation=self.incarnation))["job"]
        self.workers["coding"].step()
        self.workers["coding"].step()
        draft = self.ui.api("project-generation-status", dict(project=project, job=job))
        self.assertEqual(draft["state"], "succeeded")
        self.assertEqual(draft["answer"].splitlines()[1:3], list(SCENES))
        accepted = self.ui.api("project-generation-review", dict(project=project, job=job, key="review", outcome="accept",
                               title="The Missing Astronomer", body=draft["answer"]))
        canon = self.ui.api("project-read", dict(project=project, entry=accepted["entry"]))
        self.assertEqual(canon["generation"]["job"], job)
        images = [self.image(thread, "Illustrate this scene: " + scene) for scene in canon["body"].splitlines()[1:3]]
        self.assertNotEqual(self.art.rendered[-2][1], self.art.rendered[-1][1])
        self.ui = BrowserSession(self.port)
        self.assertEqual(self.ui.api("workspace/" + thread)["items"], [
            {"kind": "draft", "id": job, "mode": "session"}, *[{"kind": "image", "id": image} for image in images]])
        history = self.ui.api("project-art-history", {"project": project})["items"]
        self.assertEqual([row["request"] for row in history[:2]], list(reversed(images)))
        return thread

    def test_dnd_session_with_scene_illustrations(self):
        self.session_with_illustrations(self.new_project())

    def test_copy_private_results_into_new_project(self):
        # Explicitly copy completed private exchanges. Images belong to the
        # Project in which the user requests them and retain their own chat.
        completed = []
        for prompt, alias in ((CHAT, "general-chat"), (CODE, "coding")):
            source = self.thread()
            completed.append((source, self.text(source, prompt, alias)))
        source = self.thread()
        completed.append((source, self.research(source)))
        project = self.new_project()
        for source, turn in completed:
            selection = [dict(job=turn["job"], side=side) for side in ("user", "assistant")]
            args = dict(project=project, conversation=source, selection=selection)
            preview = self.ui.api("project-copy-preview", args)
            commit = dict(**args, preview=preview["preview"], key=uuid4().hex)
            result = self.ui.api("project-copy-chat", commit)
            self.assertEqual(self.ui.api("project-copy-chat", commit), result)
            for entry, side, expected in zip(result["entries"], ("user", "assistant"), (turn["prompt"], turn["answer"]), strict=True):
                note = self.ui.api("project-read", dict(project=project, entry=entry))
                self.assertEqual(note["body"], expected)
                self.assertEqual(note["source"], dict(conversation=source, job=turn["job"], side=side))
        self.ui = BrowserSession(self.port)
        notes = self.ui.api("project-entries", dict(project=project, before=None))
        self.assertEqual(len(notes["items"]), 6)

    def test_add_five_scenarios_to_new_project(self):
        project = self.new_project()
        threads = [self.thread(project) for _ in range(4)]
        self.thread()  # Independent private conversation must stay out of the Project.
        self.assertEqual(self.text(threads[0], CHAT, "general-chat")["answer"], self.callsign)
        self.assertTrue(evaluate(TASKS[0], self.text(threads[1], CODE, "coding")["answer"]))
        self.research(threads[2])
        self.image(threads[3], IMAGE)
        session_chat = self.session_with_illustrations(project)
        children = self.ui.api("project-chats", dict(project=project, before=None))
        self.assertCountEqual([c["id"] for c in children["conversations"]], [*threads, session_chat])

    def test_project_context_across_sessions(self):
        project = self.new_project()
        source = self.thread(project)
        self.assertEqual(self.text(source, CHAT, "general-chat")["answer"], self.callsign)
        previous = self.ui.csrf
        self.ui = BrowserSession(self.port)
        self.assertNotEqual(previous, self.ui.csrf)
        self.assertEqual(self.ui.api("conversation/" + source)["turns"][0]["answer"], self.callsign)
        question = "What callsign was chosen for the observatory?"
        self.assertEqual(self.text(self.thread(project), question, "general-chat")["answer"], self.callsign)
        self.assertEqual(self.text(self.thread(self.new_project()), question, "general-chat")["answer"], "Unknown")
        self.assertEqual(self.text(self.thread(), question, "general-chat")["answer"], "Unknown")
