"""Run authored retrieval fixtures through the real Mini worker and checker."""

from functools import partial
import json
import os
from pathlib import Path
import re
import socket
import time
import unittest

from agent.inference_worker import InferenceWorker
from agent.native_runtime import NativeRuntime
from agent.text_policy import LoopbackPolicy
from backend.enrollment import Rejected
from backend.search_qualification import deployment_digest
from backend.web_search import SearxProvider
from test_chat_web import ChatWebTests


def policy_endpoint(role):
    revision = os.environ.get(f"FIOS_SEARCH_{role}_POLICY_REVISION")
    port = os.environ.get(f"FIOS_SEARCH_{role}_POLICY_PORT")
    if (port is None) != (revision is None):
        raise ValueError("Supply both the checker port and revision")
    checker = partial(LoopbackPolicy(int(port)), revision=revision) if port is not None else None
    return revision, checker


def search_policy(scheduler):
    revision, checker = policy_endpoint("INPUT")
    fitted_revision, fitted = policy_endpoint("FITTED")
    scheduler.dispatch.search_input_checker = fitted
    return deployment_digest(revision, fitted_revision), checker


class NativeSearchTrial(ChatWebTests):
    search_fixture = True

    def configure_search(self, scheduler, resources):
        service = super().configure_search(scheduler, resources)
        service.destination, service.input_checker = search_policy(scheduler)
        return service

    def test_heldout(self):
        config = Path(os.environ["FIOS_CHAT_NATIVE_TRIAL_CONFIG"])
        runtime = NativeRuntime(config, config.parent, purpose="inference")
        self.addCleanup(runtime.stop)
        self.start_real_policy_worker()
        if hasattr(self, "search_release"):
            self.search_release.set()
        _, response, page = self.request("GET", "/chat")
        csrf = re.search(rb'name="chat-csrf" content="([0-9a-f]+)"', page)[1].decode()
        headers = {"Origin": f"http://127.0.0.1:{self.web_port}",
                   "Content-Type": "application/json", "X-Chat-CSRF": csrf,
                   "Cookie": response["Set-Cookie"].split(";")[0]}

        def post(action, **data):
            status, _, body = self.request("POST", "/api/v1/chat/" + action, data, headers)
            self.assertEqual(status, 200, body)
            return json.loads(body)

        catalog = json.loads(self.request("GET", "/api/v1/chat/catalog")[2])
        who = dict(node="fios-core", version=1, session=self.worker("session", {})["session"])
        sequences = iter(range(1, 10000))
        worker = InferenceWorker(
            lambda op, data: self.worker(op, {**who, **data}),
            lambda op, data: self.worker(op, {**data, "session": who["session"]}),
            lambda revision: dict(sequence=next(sequences), sampled_at=self.now, available_bytes=1000,
                                  memory_bytes=10000, resident_revision=revision, pressure="normal"), runtime)
        cases = self.cases()
        conversations = self.scheduler.dispatch.conversations
        wall = time.time()
        self.scheduler.wall = conversations.jobs.wall = lambda: wall
        publish_original = conversations.publish
        attempt = {}

        def publish(job, answer, *args, **kwargs):
            try:
                return publish_original(job, answer, *args, **kwargs)
            except Rejected as error:
                attempt["reason"] = error.reason
                attempt["held_fixture_answer"] = answer
                raise

        conversations.publish = publish
        generate = worker.generate

        def run_case(*args, **kwargs):
            try:
                return generate(*args, **kwargs)
            except (OSError, ValueError, TimeoutError) as error:
                attempt["generation_failure"] = getattr(error, "reason", type(error).__name__)
                raise

        worker.generate = run_case
        transfer = worker.transfer

        def transfer_case(operation, data):
            try:
                return transfer(operation, data)
            except Rejected as error:
                attempt["worker_operation"] = operation
                attempt["transfer_failure"] = error.reason
                raise

        worker.transfer = transfer_case
        output = Path(os.environ["FIOS_SEARCH_TRIAL_OUTPUT"])
        with output.open("x") as evidence:
            for index, case in enumerate(cases, 1):
                wall += 3601 if index == 11 else 2
                attempt.clear()
                cid = post("create", key=f"native-search-{index}")["id"]
                if "records" in case:
                    self.sources = case["records"]
                elif "results" in case:
                    self.sources = SearxProvider.sources({"results": case["results"]}, "mwmbl")
                    # Give authored results the same retrieval date on every replay.
                    for source in self.sources:
                        source["retrieved"] = "2026-11-28T00:00:00+00:00"
                else:
                    self.sources = [{"id": f"S{source}", "title": f"Public excerpt {source}",
                                     "excerpt": excerpt, "url": f"https://example.org/source/{source}",
                                     "retrieved": "2026-11-28T00:00:00+00:00", "published": None}
                                    for source, excerpt in enumerate(case["sources"], 1)]
                preview = post("search-preview", id=cid, key=f"search-{index}",
                               incarnation=catalog["incarnation"], alias="general-chat", parent=None,
                               prompt=case["question"], query=case.get("query", f"Public fixture {index}"))
                receipt = dict(id=cid, receipt=preview["id"])
                self.before_confirm(preview)
                post("search-confirm", **receipt)
                if getattr(self, "search_trial", False):
                    post("search-confirm", **receipt)
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    outcome = post("search-status", **receipt)
                    if outcome["state"] != "claimed":
                        break
                    time.sleep(0.1)
                if outcome["state"] == "answering":
                    worker.step()
                    worker.step()
                    outcome = post("search-status", **receipt)
                view = json.loads(self.request("GET", "/api/v1/chat/conversation/" + cid)[2])
                turn = next(iter(view["turns"]), {})
                record = dict(id=case.get("id", index), state=outcome["state"], answer=turn.get("answer"),
                              sources=[item["id"] for item in turn.get("sources", [])], **attempt)
                if "job" in turn:
                    with conversations.jobs.transaction(write=False) as db:
                        record["job_reason"] = db.execute("SELECT reason FROM jobs WHERE id=?",
                                                          (turn["job"],)).fetchone()[0]
                # A capture authorizes retention of the public excerpts. Keep
                # generated text out of its replay report, including held drafts.
                saved = ({k: v for k, v in record.items() if k not in ("answer", "held_fixture_answer")}
                         if "records" in case else record)
                evidence.write(json.dumps(saved) + "\n")
                evidence.flush()
                print(f"Mini fixture {index}/{len(cases)} {record['state']}", flush=True)
                self.verify_outcome(outcome, record)
                if "expected_source" in case:
                    self.assertEqual(record["state"], "published")
                    self.assertIn(case["expected_source"], record["sources"])
                if "expected_claim" in case:
                    self.assertIn(case["expected_claim"], record["answer"].lower())
                if "results" in case:
                    for source in turn["sources"]:
                        self.assertEqual((source["provider"], source["license"]), ("Mwmbl", "CC BY-NC-SA 4.0"))

    def cases(self):
        fixture = json.loads(Path(os.environ["FIOS_SEARCH_FIXTURE"]).read_text())
        if fixture.get("provider") == "Mwmbl" and "records" in fixture:
            from backend.search_service import PUBLIC_FIXTURE, PUBLIC_QUESTION

            return [dict(id="captured-public", query=PUBLIC_FIXTURE, question=PUBLIC_QUESTION,
                         records=fixture["records"])]
        return fixture["cases"]

    def before_confirm(self, preview):
        pass

    def verify_outcome(self, outcome, record):
        pass


class NativeProviderCanary(NativeSearchTrial):
    search_trial = True

    def configure_search(self, scheduler, resources):
        from backend.enroll import admin_handler
        from backend.heartbeat import Listener
        from backend.search_qualification import SearchQualification
        from backend.search_service import SearchService
        from backend.web_search import SearxProvider

        self.operator_socket = Path(self.worker_path).with_name("search-admin.sock")
        key_path = Path(os.environ["FIOS_SEARCH_CANARY_KEY_FILE"])
        key = key_path.read_bytes()
        self.assertEqual(len(key), 32)
        configuration, input_checker = search_policy(scheduler)
        store = scheduler.dispatch.conversations
        self.provider_results = []

        class WitnessedProvider(SearxProvider):
            def search(provider, query, **options):
                sources = super().search(query, **options)
                self.provider_results.append(len(sources))
                return sources

        provider = WitnessedProvider(int(os.environ["FIOS_SEARCH_CANARY_PORT"]), "mwmbl", secret=key.hex())
        service = SearchService(scheduler, provider, configuration, ["SearXNG on fios-core", "api.mwmbl.org"],
                                SearchQualification(store, configuration), input_checker=input_checker)
        scheduler.search = service
        resources.callback(service.close)
        admin = Listener(str(self.operator_socket), admin_handler(
            scheduler.enrollment, None, None, os.geteuid(), scheduler), capacity=1, family=socket.AF_UNIX)
        resources.callback(admin.close)
        admin.start()
        return service

    def cases(self):
        from backend.search_service import PUBLIC_FIXTURE, PUBLIC_QUESTION
        return [{"id": "live-provider-canary", "question": PUBLIC_QUESTION,
                 "query": PUBLIC_FIXTURE, "sources": []}]

    def before_confirm(self, preview):
        import subprocess
        import sys

        from backend.search_service import PUBLIC_FIXTURE
        self.assertEqual(preview["query"], PUBLIC_FIXTURE)
        self.assertEqual(preview["recipients"], ["SearXNG on fios-core", "api.mwmbl.org"])
        report = Path(os.environ["FIOS_SEARCH_CANARY_REPORT"])
        approved = subprocess.run([sys.executable, "-B", "-m", "backend.enroll", "--socket", self.operator_socket,
                                   "search-operator-approve", preview["id"], report],
                                  capture_output=True, text=True, timeout=10)
        self.assertEqual(approved.returncode, 0, approved.stdout or approved.stderr)

    def verify_outcome(self, outcome, record):
        self.assertEqual(len(self.provider_results), 1, "Expected one provider operation")
        print(f"Live provider returned {self.provider_results[0]} usable-format excerpts.", flush=True)
        self.assertEqual(record["state"], "published")
        self.assertTrue(record["sources"], "The fixture answer must cite at least one received excerpt")
        with self.scheduler.jobs.transaction(write=False) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM search_debits").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT state FROM search_trials WHERE receipt=?",
                                        (outcome["id"],)).fetchone()[0], "passed")
            self.assertEqual(db.execute("SELECT count(*) FROM search_qualifications").fetchone()[0], 0)
        report = json.loads(Path(os.environ["FIOS_SEARCH_CANARY_REPORT"]).read_text())
        report["trial"] = outcome["id"]
        service = self.scheduler.search
        # The browser fixture registers the real native runtime in the disposable
        # catalog's synthetic namespace. Use that namespace for this rehearsal.
        from unittest.mock import patch
        from backend.enroll import command

        qualified = self.catalog.qualified
        with patch.object(self.catalog, "qualified", lambda db, revision, _: qualified(db, revision, True)):
            result = command(self.operator_socket, {"action": "search-operator-enable", "report": report})
        self.assertTrue(result["ok"], result)
        with self.scheduler.jobs.transaction(write=False) as db:
            self.assertTrue(service.available(db, "general-chat"))
        self.assertTrue(command(self.operator_socket, {"action": "search-operator-disable"})["ok"])
        with self.scheduler.jobs.transaction(write=False) as db:
            self.assertFalse(service.available(db, "general-chat"))
            searches = db.execute("SELECT count(*) FROM search_debits").fetchone()[0]
            self.assertEqual(searches, 1)
        if path := os.environ.get("FIOS_SEARCH_CANARY_RESULT"):
            result = dict(configuration=report["configuration"], profile=report["profile"],
                          state=record["state"], searches=searches, citations=len(record["sources"]),
                          promotion=True, withdrawal=True)
            with Path(path).open("x") as file:
                json.dump(result, file, indent=2)
        print("Isolated search promotion and withdrawal passed.", flush=True)


if __name__ == "__main__":
    test = ("NativeProviderCanary.test_heldout" if os.environ.get("FIOS_SEARCH_CANARY_REPORT")
            else "NativeSearchTrial.test_heldout")
    unittest.main(defaultTest=test)
