"""Run authored retrieval fixtures through the real Mini worker and checker."""

import json
import os
from pathlib import Path
import re
import socket
import time
import unittest

from agent.inference_worker import InferenceWorker
from agent.native_runtime import NativeRuntime
from backend.enrollment import Rejected
from test_chat_web import ChatWebTests


class NativeSearchTrial(ChatWebTests):
    search_fixture = True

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
                evidence.write(json.dumps(record) + "\n")
                evidence.flush()
                print(f"Mini fixture {index}/{len(cases)} {record['state']}", flush=True)
                self.verify_outcome(outcome, record)

    def cases(self):
        return json.loads(Path(os.environ["FIOS_SEARCH_FIXTURE"]).read_text())["cases"]

    def before_confirm(self, preview):
        pass

    def verify_outcome(self, outcome, record):
        pass


class NativeProviderCanary(NativeSearchTrial):
    search_trial = True

    def configure_search(self, scheduler, resources):
        from backend.enroll import admin_handler
        from backend.heartbeat import Listener
        from backend.search_qualification import SearchQualification, deployment_digest
        from backend.search_service import SearchService
        from backend.web_search import SearxProvider

        self.operator_socket = Path(self.worker_path).with_name("search-admin.sock")
        key_path = Path(os.environ["FIOS_SEARCH_CANARY_KEY_FILE"])
        key = key_path.read_bytes()
        self.assertEqual(len(key), 32)
        configuration = deployment_digest()
        store = scheduler.dispatch.conversations
        self.provider_results = []

        class WitnessedProvider(SearxProvider):
            def search(provider, query, **options):
                sources = super().search(query, **options)
                self.provider_results.append(len(sources))
                return sources

        provider = WitnessedProvider(int(os.environ["FIOS_SEARCH_CANARY_PORT"]), "mwmbl", secret=key.hex())
        service = SearchService(scheduler, provider, configuration, ["SearXNG on fios-core", "api.mwmbl.org"],
                                SearchQualification(store, configuration))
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


if __name__ == "__main__":
    test = ("NativeProviderCanary.test_heldout" if os.environ.get("FIOS_SEARCH_CANARY_REPORT")
            else "NativeSearchTrial.test_heldout")
    unittest.main(defaultTest=test)
