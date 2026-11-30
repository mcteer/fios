"""End-to-end coding dispatch over a disposable two-peer mTLS enrollment."""

import base64
import json
import os
from pathlib import Path
import ssl
import tempfile
import time
import unittest

from agent.inference_worker import InferenceWorker
from backend.chat_dispatch import Dispatch
from backend.conversations import ConversationStore
from backend.enrollment import Ledger, Rejected
from backend.heartbeat import Listener, worker_handler
from backend.job_ledger import JobLedger, encoded
from backend.machine_tls import context, fingerprint
from backend.model_catalog import Catalog, Profile, RESEARCH_ALIAS, RESEARCH_FLOOR
from backend.scheduler import Scheduler
from backend.worker import Reporter
from enrollment_fixtures import Signer
from fixtures.chat_coding import TASKS, evaluate


class StudioChatTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        signer = Signer(root, "chat-studio")
        server = signer.issue("fios-core", server=True)
        leaves = [signer.issue(machine) for machine in ("edge-a", "edge-b")]
        state = root / "state"
        Ledger.initialize(state)
        self.now = int(time.time())
        self.elapsed = time.monotonic()
        self.ledger = Ledger(state, wall=lambda: self.now, clock=lambda: self.elapsed)
        JobLedger.initialize(state / "jobs.sqlite")
        self.jobs = JobLedger(state / "jobs.sqlite")
        self.jobs.migrate()
        self.catalog = Catalog(self.jobs, synthetic=True)
        self.store = ConversationStore(self.jobs, b"c" * 32, catalog=self.catalog)
        self.scheduler = Scheduler(self.jobs, self.ledger, catalog=self.catalog)
        self.runtime_active = False
        self.policy_violation = False

        def policy(purpose, _text, _revision):
            if self.runtime_active and purpose in ("answer", "title"):
                self.policy_violation = True
            return True

        self.scheduler.dispatch = Dispatch(self.scheduler, self.store, policy)
        listener = Listener(("127.0.0.1", 0), worker_handler(
            self.ledger, context(signer.ca, *server, server=True), self.scheduler)).start()
        self.addCleanup(listener.close)
        self.clients = {}
        self.pins = {}
        for slot, machine, leaf in zip(("studio-a", "studio-b"), ("edge-a", "edge-b"), leaves,
                                       strict=True):
            pin = fingerprint(ssl.PEM_cert_to_DER_cert(leaf[0].read_text()))
            self.ledger.change("approve", slot, None, machine=machine, pin=pin)
            reporter = Reporter(slot, "127.0.0.1", listener.address[1], "fios-core",
                                context(signer.ca, *leaf))
            self.assertTrue(reporter.report(self.observe))
            self.clients[slot], self.pins[slot] = reporter, pin
        profile = Profile.parse(dict(alias="coding", host_class="m3-ultra-studio",
                                     artifact="a"*64, engine="b"*64, template="c"*64,
                                     policy="d"*64, evaluation="e"*64, license="Apache-2.0",
                                     context=4096, output=128, settings={"temperature": 0}))
        for slot in self.clients:
            self.catalog.record(profile, dict(slot=slot, peak_bytes=1000, passed=True, synthetic=True))
        self.catalog.change("coding", None, profile.revision, synthetic=True)
        self.cid = self.store.create("owner", "studio-test")
        self.job = self.store.submit("owner", self.cid, self.jobs.context(), "turn", None, "coding",
                                     TASKS[0].prompt, False)["job"]

    def observe(self, slot):
        return dict(version=1, node=slot, sampled_at=self.now, memory_bytes=getattr(self, "memory_bytes", 10000),
                    logical_cpus=16, load_1m=0)

    def request(self, peer, namespace, action, data, *, session=None, version=1):
        client = self.clients[peer]
        status, raw = client.request(f"/v1/{namespace}/{action}", dict(
            data, version=version, node=peer, session=client.session if session is None else session))
        return status, json.loads(raw)

    def call(self, peer, namespace, action, data, *, version=1):
        status, result = self.request(peer, namespace, action, data, version=version)
        if status != 200:
            raise Rejected(result["reason"], status)
        return result

    def capacity(self, sequence):
        return dict(sequence=sequence, sampled_at=self.now, available_bytes=1000,
                    resident_revision=None, pressure="normal")

    def test_sandbox_project_operator_enforces_identity_evidence_and_sequence(self):
        import socket
        from backend.code_service import CodeService
        from backend.enroll import admin_handler, command

        code = self.scheduler.code = CodeService(self.scheduler, {
            "slot": "studio-a", "artifact": "f" * 64, "minimum_bytes": 512 * 1024**2,
        })
        root = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp")))
        for uid, filename in ((os.geteuid(), "operator"), (os.geteuid() + 1, "denied")):
            listener = Listener(str(root / filename),
                                admin_handler(self.ledger, None, None, uid, self.scheduler),
                                family=socket.AF_UNIX).start()
            self.addCleanup(listener.close)

        report = dict(capability="test", profile=code.profile, language="python",
                      verb="pass", expected=None, evidence="a" * 64,
                      checks=dict.fromkeys(("read_only", "offline", "privilege", "separate_completion",
                                            "disk_and_output", "resource_limits", "cancellation",
                                            "deadline", "restart", "disposal"), True))
        request = dict(action="sandbox-operator-decide", report=report)
        self.assertEqual(command(root / "denied", request), {"ok": False, "reason": "identity"})

        def decide(**fields):
            return command(root / "operator", dict(request, report={**report, **fields}))

        self.assertEqual(decide(profile="e" * 64)["reason"], "invalid_evidence")
        self.assertEqual(decide(checks={})["reason"], "invalid_evidence")
        passed = decide()["sequence"]
        self.assertEqual(decide()["reason"], "qualification_changed")
        promoted = decide(verb="promote", expected=passed, evidence=None, checks=None)["sequence"]
        status = command(root / "operator", {"action": "sandbox-operator-status"})
        self.assertEqual(status["decisions"]["test"]["python"]["qualification"], promoted)
        self.assertIsNone(status["decisions"]["test"]["javascript"])
        self.assertTrue(decide(verb="withdraw", expected=promoted, evidence=None, checks=None)["ok"])

    def test_sandbox_project_executes_and_keeps_hold_until_worker_proves_cleanup(self):
        from unittest.mock import patch
        from backend.code_qualification import decision
        from backend.code_service import CodeService, GRANT
        from backend.operations import Operations

        self.scheduler.cancel("owner", self.job)
        self.memory_bytes = 2 * 1024**3
        for reporter in self.clients.values():
            self.assertTrue(reporter.report(self.observe))
        first, second = self.clients
        native = None
        if runtime_config := os.environ.get("FIOS_SANDBOX_NATIVE_TEST"):
            from agent.sandbox_runtime import SandboxRuntime

            journal = Path(self.enterContext(tempfile.TemporaryDirectory()))
            native = SandboxRuntime(runtime_config, journal)
        artifact = native.revision if native else "f" * 64
        service = CodeService(self.scheduler, {"slot": first, "artifact": artifact,
                                               "minimum_bytes": 512 * 1024**2})
        self.scheduler.code = service
        store = service.projects
        project = store.handle("owner", "create", dict(title="Experiment", key="project", kind="coding"), None)["id"]
        source, test = (store.handle("owner", "save", dict(
            project=project, key=f"entry-{i}", entry=None, parent=None, title=f"Entry {i}",
            body=body, kind="source", session=None), None)
            for i, body in enumerate(("value = 2", "assert value == 2") if native is None else (
                "value = 2", "import unittest\nfrom source import value\n"
                "class Test(unittest.TestCase):\n    def test_value(self): self.assertEqual(value, 2)\n")))

        intent = dict(project=project, source=source["entry"], source_head=source["revision"],
                      test=test["entry"], test_head=test["revision"], language="python", action="test")
        with self.assertRaisesRegex(Rejected, "code_unavailable"):
            service.handle("owner", "code-preview", intent)
        with self.store.transaction() as db:
            key = (self.jobs.context(), "test", "python", service.profile)
            passed = decision(db, *key, "pass", None, "a" * 64)
            decision(db, *key, "promote", passed)

        proof = service.handle("owner", "code-preview", intent)
        request = dict(intent=intent, key="try", **{key: proof[key] for key in ("incarnation", "expiry", "preview")})
        job = service.handle("owner", "test-start", request)["job"]
        capacity = dict(self.capacity(1), available_bytes=1024**3, sandbox_ready=True, sandbox_revision=artifact)
        self.call(second, "jobs", "capacity", capacity)
        self.assertEqual(self.call(second, "jobs", "poll", {})["action"], "wait")
        self.assertFalse(service.operator()["worker_ready"]["test"])

        self.call(first, "jobs", "capacity", {**capacity, "sandbox_ready": False})
        self.assertEqual(self.call(first, "jobs", "poll", {})["action"], "wait")
        self.call(first, "jobs", "capacity", {**capacity, "sequence": 2})
        self.assertTrue(service.operator()["worker_ready"]["test"])
        with self.store.transaction() as db:
            assignment = json.loads(self.jobs.owned(db, "owner", job)["intent"])
            with patch.dict(self.scheduler.capacity[first], expires=self.elapsed - 1):
                self.assertEqual(self.scheduler.eligible(db, assignment), [])
            operations = Operations(self.jobs)
            operations.initialize_tables(db)
            with patch.object(self.scheduler, "operations", operations):
                db.execute("INSERT INTO operation_hosts VALUES (?,1,1,?)", (first, self.now))
                self.assertEqual(self.scheduler.eligible(db, assignment), [])
                db.execute("DELETE FROM operation_hosts WHERE host=?", (first,))
            # Paired work uses these same exclusive holds on both Studios.
            db.executemany("INSERT INTO holds(slot,job,kind) VALUES (?,?,'cleanup')",
                           ((slot, self.job) for slot in (first, second)))
            self.assertEqual(self.scheduler.eligible(db, assignment), [])
            db.execute("DELETE FROM holds WHERE job=?", (self.job,))
            self.assertEqual(self.scheduler.eligible(db, assignment), [first])
        offer = self.call(first, "jobs", "poll", {})
        grant = {name: offer[name] for name in GRANT}
        self.assertEqual(offer["job"], job)
        self.call(first, "jobs", "ready", grant)
        with self.assertRaisesRegex(Rejected, "fenced"):
            self.call(second, "inference", "sandbox-input", {**grant, "cursor": 0})
        payload = self.call(first, "inference", "sandbox-input", {**grant, "cursor": 0})
        self.assertIn("assert" if native is None else "assertEqual",
                      json.loads(base64.b64decode(payload["data"]))["test"])
        if native:
            started = self.call(first, "jobs", "poll", {})

            def control(action, data):
                return self.call(first, "jobs", action, data)

            def transfer(action, data):
                return self.call(first, "inference", action, data)

            sequence = 2

            def sample(_resident):
                nonlocal sequence
                sequence += 1
                return {**capacity, "sequence": sequence, "sandbox_ready": native.quiescent()}

            worker = InferenceWorker(control, transfer, sample, None, sandbox_runtime=native)
            worker.execute_code(started, grant)
            query = dict(project=project, job=job, incarnation=request["incarnation"])
            self.assertEqual(service.handle("owner", "code-status", query)["state"], "passed")
            self.assertTrue(native.quiescent())
            self.assertEqual(self.call(first, "jobs", "poll", {})["sandbox_cleanup"], job)
            worker.step()
            self.assertEqual(service.handle("owner", "code-status", query)["cleanup"], "confirmed")
            return
        self.call(first, "inference", "sandbox-output", {
            **grant, "sequence": 0, "data": base64.b64encode(b"password=fixture-secret\nFinished\n").decode()})
        self.call(first, "inference", "sandbox-finish", {**grant, "state": "passed", "frames": 1})
        query = dict(project=project, job=job, incarnation=request["incarnation"])
        status = service.handle("owner", "code-status", query)
        self.assertEqual(status["state"], "passed")
        self.assertEqual(status["cleanup"], "pending")
        self.assertEqual(status["result"]["stdout"], "password=[redacted]\nFinished\n")
        with self.assertRaisesRegex(Rejected, "unknown_project"):
            service.handle("other", "code-status", query)
        with self.assertRaisesRegex(Rejected, "unknown_project"):
            service.handle("other", "code-stop", query)
        receipt = dict(project=project, key=request["key"], incarnation=request["incarnation"])
        self.assertEqual(service.handle("owner", "code-status", receipt)["job"], job)
        with self.assertRaisesRegex(Rejected, "unknown_project"):
            service.handle("other", "code-status", receipt)

        challenge = self.call(first, "jobs", "poll", {})
        self.assertEqual(challenge["sandbox_cleanup"], job)
        self.call(first, "jobs", "capacity", {**capacity, "sequence": 3})
        cleaned = dict(challenge=challenge["challenge"], sequence=3, disposition="quiescent")
        with self.assertRaisesRegex(Rejected, "cleanup_required"):
            self.call(first, "jobs", "cleaned", cleaned)
        self.call(first, "jobs", "cleaned", {**cleaned, "disposition": "sandbox_quiescent"})
        self.assertEqual(service.handle("owner", "code-status", query)["cleanup"], "confirmed")
        self.assertEqual(service.handle("owner", "test-start", request)["job"], job)

        lost = service.handle("owner", "test-start", {**request, "key": "lost-job"})["job"]
        offer = self.call(first, "jobs", "poll", {})
        self.assertEqual(offer["job"], lost)
        grant = {name: offer[name] for name in GRANT}
        self.call(first, "jobs", "ready", grant)
        self.call(first, "inference", "sandbox-input", {**grant, "cursor": 0})
        self.elapsed += 16
        late_status, late = self.request(first, "inference", "sandbox-finish",
                                        {**grant, "state": "passed", "frames": 0})
        self.assertEqual((late_status, late["reason"]), (409, "fenced"))
        changed = service.handle("owner", "code-status", {**query, "job": lost})
        self.assertEqual((changed["state"], changed["cleanup"]), ("stale", "pending"))
        self.assertEqual(self.call(first, "jobs", "poll", {})["sandbox_cleanup"], lost)

    def test_defensive_review_uses_native_model_and_publishes_checked_findings(self):
        from unittest.mock import Mock, patch
        from agent.code_review import ReviewOutputError
        from backend.code_qualification import decision
        from backend.code_service import CodeService

        self.scheduler.cancel("owner", self.job)
        self.scheduler.dispatch.policy_revision = "d" * 64
        self.memory_bytes = 2 * 1024**3
        first = next(iter(self.clients))
        self.assertTrue(self.clients[first].report(self.observe))
        with self.jobs.transaction(write=False) as db:
            revision = self.catalog.active(db, "coding")["revision"]
        service = CodeService(self.scheduler, dict(slot=first, artifact="f" * 64, minimum_bytes=512 * 1024**2,
                                                   review={"model": revision, "scanner": "sha256:" + "b" * 64}))
        self.scheduler.code = service
        store = service.projects
        project = store.handle("owner", "create", dict(title="Review", key="project", kind="coding"), None)["id"]
        source = store.handle("owner", "save", dict(
            project=project, key="source", entry=None, parent=None, title="Source",
            body="value = 2", kind="source", session=None), None)
        intent = dict(project=project, source=source["entry"], source_head=source["revision"],
                      test=None, test_head=None, language="python", action="review")
        with self.store.transaction() as db:
            key = (self.jobs.incarnation(db), "review", "python", service.review_profiles["python"])
            passed = decision(db, *key, "pass", None, "a" * 64)
            decision(db, *key, "promote", passed)
        proof = service.handle("owner", "code-preview", intent)
        job = service.handle("owner", "code-start", dict(intent=intent, key="review", **{
            key: proof[key] for key in ("incarnation", "expiry", "preview")}))["job"]

        test = self
        def control(action, data):
            return test.call(first, "jobs", action, data)

        def transfer(action, data):
            return test.call(first, "inference", action, data)

        seq = 0
        def capacity(_resident):
            nonlocal seq
            seq += 1
            return {**self.capacity(seq), "review_revision": revision}

        class Runtime:
            def generate(self, candidate, messages, input_limit, output_limit, deadline, **settings):
                test.assertEqual(candidate, revision)
                test.assertIn("value = 2", messages[-1]["content"])
                test.assertTrue(settings["preserve_context"])
                return json.dumps([{
                    "class": "input-validation", "severity": "medium", "first": 1, "last": 1,
                    "risk": "Fixture observation", "correction": "Check input", "regression": "Exercise bounds",
                }]), {}

            def stop(self):
                pass

            def quiescent(self):
                return True

        runtime = Runtime()
        runtime.revision = revision
        worker = InferenceWorker(control, transfer, capacity, runtime)
        with patch("backend.code_service.scan", return_value=[]) as scanner:
            worker.step()
        scanner.assert_called_once_with("sha256:" + "b" * 64, "python", "value = 2")
        result = service.handle("owner", "code-status", dict(project=project, job=job,
                                                             incarnation=proof["incarnation"]))
        self.assertEqual(result["state"], "complete")
        self.assertEqual(result["result"]["findings"][0]["origin"], "model")
        self.assertEqual(result["cleanup"], "pending")
        worker.step()
        self.assertFalse(service.operator()["decisions"]["test"]["python"])

        def publish_fixture(key):
            self.elapsed += 11
            self.assertTrue(self.clients[first].report(self.observe))
            proof = service.handle("owner", "code-preview", intent)
            job = service.handle("owner", "code-start", dict(intent=intent, key=key, **{
                field: proof[field] for field in ("incarnation", "expiry", "preview")}))["job"]
            worker.step()
            worker.step()
            return service.handle("owner", "code-status", dict(
                project=project, job=job, incarnation=proof["incarnation"]))

        # Static failures must never dispatch the source to the model.
        with patch("backend.code_service.scan", side_effect=ReviewOutputError()), patch.object(
                runtime, "generate") as decoder:
            self.assertEqual(publish_fixture("unavailable-scanner")["state"], "failed")
            decoder.assert_not_called()

        with patch("backend.code_service.scan", return_value=[]), patch.object(
                runtime, "generate", return_value=("Malformed report", {})):
            good = self.scheduler.dispatch.checker = Mock(return_value=True)
            result = publish_fixture("partial-report")
            self.assertEqual((result["state"], result["result"]),
                             ("partial", {"findings": [], "partial": True}))
            self.assertEqual(json.loads(good.call_args.args[1])["answer"], result["result"])
            good.return_value = False
            result = publish_fixture("withheld-report")
            self.assertEqual((result["state"], result["result"]), ("withheld", None))
            good.side_effect = OSError("checker unavailable")
            result = publish_fixture("checker-unavailable")
            self.assertEqual((result["state"], result["result"]), ("failed", None))

        # The checker runs outside the enrollment lock. A withdrawal that
        # lands during that wait must win over the checked result.
        changed = service.handle("owner", "code-preview", intent)
        second = service.handle("owner", "code-start", dict(intent=intent, key="withdraw-case", **{
            key: changed[key] for key in ("incarnation", "expiry", "preview")}))["job"]

        def revoke(_purpose, _text, _revision):
            with self.scheduler.enrollment.lock, self.store.transaction() as db:
                decision(db, *key, "withdraw", passed + 1)
            self.scheduler.sweep()
            return True

        self.scheduler.dispatch.checker = revoke
        with patch("backend.code_service.scan", return_value=[]), self.assertRaisesRegex(Rejected, "fenced"):
            worker.step()
        result = service.handle("owner", "code-status", dict(project=project, job=second,
                                                             incarnation=proof["incarnation"]))
        self.assertEqual(result["state"], "stale")
        self.assertIsNone(result["result"])
        self.assertEqual(result["cleanup"], "pending")
        worker.step()

    def test_research_requires_exact_native_revision_and_ignores_ordinary_workers(self):
        self.scheduler.cancel("owner", self.job)
        studio_a, studio_b = self.clients
        self.memory_bytes = RESEARCH_FLOOR * 2
        for client in self.clients.values():
            self.assertTrue(client.report(self.observe))
        profile = Profile.parse(dict(alias=RESEARCH_ALIAS, host_class="m3-ultra-studio",
                                     artifact="a"*64, engine="b"*64, template="c"*64,
                                     policy="d"*64, evaluation="e"*64, license="Apache-2.0",
                                     context=8192, output=2048,
                                     settings={"temperature": 0.6, "enable_thinking": True}))
        peak = 1000
        with self.assertRaises(Rejected):
            self.catalog.record(profile, dict(slot="fios-core", peak_bytes=peak, passed=True, synthetic=True))
        for slot in self.clients:
            self.catalog.record(profile, dict(slot=slot, peak_bytes=peak, passed=True, synthetic=True))
        self.catalog.change(RESEARCH_ALIAS, None, profile.revision, synthetic=True)
        receipt = self.jobs.submit_intent("owner", self.jobs.context(), "research-key",
                                          encoded(dict(resource_class="inference", alias=RESEARCH_ALIAS,
                                                       profile=profile.revision, tokens=2048,
                                                       deadline=120, research_run="a"*32)), 120)

        def call(slot, action, data, *, version):
            return self.call(slot, "jobs", action, data, version=version)

        capacity = {**self.capacity(1), "available_bytes": RESEARCH_FLOOR + peak}
        call(studio_a, "capacity", {**capacity, "single_capable": True, "research_revision": "2"*64}, version=5)
        self.assertEqual(call(studio_a, "poll", {}, version=5)["action"], "wait")
        capacity["single_capable"] = False
        for sequence, revision, available in (
                (1, "1"*64, RESEARCH_FLOOR + peak),
                (2, profile.revision, RESEARCH_FLOOR + peak - 1)):
            call(studio_b, "capacity", {**capacity, "sequence": sequence, "available_bytes": available,
                                       "research_revision": revision}, version=4)
            self.assertEqual(call(studio_b, "poll", {}, version=4)["action"], "wait")

        call(studio_b, "capacity", {**capacity, "sequence": 3, "research_revision": profile.revision}, version=4)
        self.assertEqual(call(studio_b, "poll", {}, version=1)["action"], "wait")
        offer = call(studio_b, "poll", {}, version=4)
        self.assertEqual(offer["job"], receipt["id"])
        self.assertTrue(offer["research_context"])
        grant = {key: offer[key] for key in ("job", "generation", "grant", "epoch")}
        with self.assertRaisesRegex(Rejected, "protocol_version"):
            call(studio_b, "ready", grant, version=1)
        call(studio_b, "ready", grant, version=4)
        with self.assertRaisesRegex(Rejected, "unpublished"):
            call(studio_b, "finish", {**grant, "result": "ok"}, version=4)

        call(studio_b, "capacity", {**capacity, "sequence": 4, "available_bytes": RESEARCH_FLOOR - 1,
                                   "research_revision": profile.revision}, version=4)
        with self.assertRaisesRegex(Rejected, "stale_capacity"):
            call(studio_b, "renew", grant, version=4)
        self.elapsed += 16
        with self.assertRaisesRegex(Rejected, "fenced"):
            call(studio_b, "renew", grant, version=4)
        self.assertEqual(call(studio_b, "poll", {}, version=4)["action"], "stop")

    def test_research_private_grants_publish_only_the_final_report(self):
        from threading import RLock
        from types import SimpleNamespace
        from backend.research_service import ResearchService

        self.scheduler.cancel("owner", self.job)
        self.memory_bytes = RESEARCH_FLOOR * 2
        slot = "studio-b"
        self.assertTrue(self.clients[slot].report(self.observe))
        profile = Profile.parse(dict(alias=RESEARCH_ALIAS, host_class="m3-ultra-studio",
                                     artifact="a"*64, engine="b"*64, template="c"*64,
                                     policy="d"*64, evaluation="e"*64, license="Apache-2.0",
                                     context=8192, output=2048,
                                     settings={"temperature": 0.6, "enable_thinking": True}))
        self.catalog.record(profile, dict(slot=slot, peak_bytes=1000, passed=True, synthetic=True))
        self.catalog.change(RESEARCH_ALIAS, None, profile.revision, synthetic=True)
        self.scheduler.dispatch.policy_revision = profile.document()["policy"]

        def retrieve(query, *, before_send, cancelled):
            with before_send():
                self.assertEqual(query, "public release")
            return [dict(title="Public release", url="https://fios-fixture.org/report",
                         excerpt="The release took place in March.", published=None, retrieved="2026-11-28")]

        search = SimpleNamespace(gate=RLock(), destination="fixture", recipients=("fixture",),
                                 available=lambda *_: True, provider=SimpleNamespace(search=retrieve))
        service = ResearchService(self.scheduler, search, SimpleNamespace(), lambda *_: "approval")
        self.scheduler.research = service
        self.addCleanup(service.close)
        conversation = self.store.create("owner", "deep-research")

        def call(action, **data):
            return self.call(slot, "jobs", action, data, version=4)

        def capacity(sequence):
            call("capacity", **{**self.capacity(sequence), "available_bytes": RESEARCH_FLOOR + 1000,
                                "research_revision": profile.revision, "single_capable": False})

        capacity(1)
        with self.store.transaction(write=False) as db:
            revision = service.availability(db)["revision"]
        request = {"id": conversation, "key": "ask"}
        service.handle("owner", "research-start", {**request, "incarnation": self.jobs.context(),
                       "revision": revision, "parent": None, "prompt": "When was the public release"})
        for index, content in enumerate([
            dict(action="search", items=["public release"], selected=[]),
            dict(action="finish", items=[], selected=["S1"]),
            dict(claims=[dict(kind="evidence", text="The release took place in March.", sources=["S1"])]),
        ], 1):
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                offer = call("poll")
                if offer["action"] != "wait":
                    break
                time.sleep(0.025)
            self.assertTrue(offer["research_context"], offer)
            grant = {key: offer[key] for key in ("job", "generation", "grant", "epoch")}
            call("ready", **grant)
            self.call(slot, "inference", "prompt", {**grant, "cursor": 0})
            raw = base64.b64encode(json.dumps(content).encode()).decode()
            self.call(slot, "inference", "append", {**grant, "sequence": 0, "data": raw})
            self.call(slot, "inference", "publish", {**grant, "frames": 1})
            self.assertEqual(self.store.read("owner", conversation, profile.document()["policy"])["turns"], [])
            call("finish", **grant, result="ok")
            challenge = call("poll")["challenge"]
            capacity(index + 1)
            call("cleaned", challenge=challenge, sequence=index + 1, disposition="quiescent")

        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            result = service.handle("owner", "research-status", request)
            if result["state"] == "published":
                break
            time.sleep(0.025)
        self.assertEqual(result["state"], "published", result)
        answer, = self.store.read("owner", conversation, profile.document()["policy"])["turns"]
        self.assertEqual(answer["answer"], "The release took place in March. [S1]")

    def test_paired_publication_waits_for_both_authenticated_receipts(self):
        self.scheduler.cancel("owner", self.job)
        a, b = self.clients
        devices = {a: "a"*64, b: "b"*64}
        profile = Profile.parse(dict(alias="paired-coding", host_class="m3-ultra-pair",
                                     artifact="a"*64, engine="b"*64, template="c"*64,
                                     policy="d"*64, evaluation="e"*64, license="Apache-2.0",
                                     context=4096, output=128, settings={"temperature": 0},
                                     devices=devices))
        self.catalog.record_synthetic_pair(profile, dict.fromkeys(devices, 1000))
        with self.assertRaisesRegex(Rejected, "unqualified"):
            self.catalog.change("paired-coding", None, profile.revision)
        self.catalog.change("paired-coding", None, profile.revision, synthetic=True)

        operations = self.scheduler.operations
        initial = self.now
        initial_elapsed = self.elapsed
        first_rate = dict(profile=profile.revision, version="first", start=initial + 5,
                          currency="USD", input="0.01", output="0")
        second_rate = first_rate | dict(version="second", start=initial + 22, input="0.02")
        operations.import_tariffs("admin", "operator", [first_rate, second_rate])
        for idx, (order, offset) in enumerate((((a, b), 0), ((b, a), 11), ((a, b), 22)), start=1):
            self.now = initial + offset
            self.elapsed = initial_elapsed + offset
            for client in self.clients.values():
                self.assertTrue(client.report(self.observe))
            cid = self.store.create("owner", f"paired-{idx}")
            job = self.store.submit("owner", cid, self.jobs.context(), f"turn-{idx}", None,
                                    "paired-coding", TASKS[0].prompt, False)["job"]

            def jobs(slot, action, data):
                # A Studio with both profiles still participates in paired coding.
                if idx == 2 and slot == a:
                    if action == "capacity":
                        data = {**data, "research_revision": "1" * 64, "single_capable": True}
                    return self.call(slot, "jobs", action, data, version=5)
                return self.call(slot, "jobs", action, data, version=2)

            grants = {}
            for slot in devices:
                jobs(slot, "capacity", self.capacity(idx * 2 - 1))
            for slot in devices:
                offer = jobs(slot, "poll", {})
                grants[slot] = {key: offer[key] for key in ("job", "generation", "grant", "epoch")}
                self.assertEqual(offer["job"], job)
                jobs(slot, "ready", grants[slot])
            with self.assertRaisesRegex(Rejected, "fenced"):
                self.call(b, "inference", "prompt", {**grants[b], "cursor": 0})

            self.call(a, "inference", "prompt", {**grants[a], "cursor": 0})
            answer = "SELECT region, SUM(units) FROM orders GROUP BY region ORDER BY region"
            self.call(a, "inference", "append", {**grants[a], "sequence": 0,
                      "data": base64.b64encode(answer.encode()).decode()})
            self.call(a, "inference", "publish", {**grants[a], "frames": 1})
            for position, slot in enumerate(order):
                direction = "send" if slot == a else "receive"
                receipt = dict(grants[slot], result="ok", transport_evidence={
                    "attempt": job, "candidate": profile.revision, "device": devices[slot],
                    "transfers": [dict(id="forward", count=2, transport="rdma", direction=direction)],
                })
                if slot == a:
                    receipt["usage"] = {"input": {"kind": "measured", "value": 10},
                                        "output": {"kind": "measured", "value": 18}}
                jobs(slot, "finish", receipt)
                jobs(slot, "finish", receipt)
                view = self.store.read("owner", cid, profile.document()["policy"])
                self.assertEqual(view["turns"][0]["answer"], answer if position else "")
                self.assertEqual(self.jobs.get("owner", job)["usage"] is None, position == 0)
                totals = operations.snapshot("admin")["usage"]
                self.assertEqual(totals["tokens"]["input"]["measured"], (idx - int(position == 0)) * 10)
            for slot in devices:
                stop = jobs(slot, "poll", {})
                jobs(slot, "capacity", self.capacity(idx * 2))
                jobs(slot, "cleaned", dict(challenge=stop["challenge"], sequence=idx * 2,
                                           disposition="quiescent"))
        from backend.operations import Operations

        usage = Operations(JobLedger(self.jobs.path, wall=lambda: self.now)).snapshot("admin")["usage"]
        self.assertEqual(usage["attempts"], 3)
        self.assertEqual(usage["unpriced_attempts"], 1)
        self.assertEqual([(cost["version"], cost["currency"], cost["amount"]) for cost in usage["costs"]],
                         [("first", "USD", "0.10"), ("second", "USD", "0.20")])

    def test_runtime_change_withdraws_affected_profiles_and_preserves_unrelated_aliases(self):
        mini = Profile.parse(dict(alias="general-chat", host_class="m4-pro-mini",
                                  artifact="1" * 64, engine="2" * 64, template="3" * 64,
                                  policy="d" * 64, evaluation="e" * 64, license="Apache-2.0",
                                  context=1024, output=64, settings={"temperature": 0}))
        self.catalog.record(mini, dict(slot="fios-core", peak_bytes=512, passed=True, synthetic=True))
        self.catalog.change("general-chat", None, mini.revision, synthetic=True)
        with self.jobs.transaction() as db:
            self.assertIsNotNone(self.catalog.active(db, "coding"))
            self.catalog.invalidate_runtime_promotions(db, "studio-a")
        with self.jobs.transaction(write=False) as db:
            self.assertIsNone(self.catalog.active(db, "coding"))
            self.assertEqual(self.catalog.active(db, "general-chat")["revision"], mini.revision)

    def test_studio_release_commands_and_receipts_cross_the_enrolled_tls_channel(self):
        from backend.host_agent import publish_document
        from backend.operation_mailbox import read_frame, sign
        from backend.release_mailbox import RECEIPT

        host, other = "studio-a", "studio-b"
        self.scheduler.release_keys = {host: b"z" * 32, other: b"w" * 32}
        reporter = self.clients[host]
        request_dir = self.jobs.path.parent / "release-requests"
        receipt_dir = self.jobs.path.parent / "release-receipts"
        request_dir.mkdir(mode=0o700)
        receipt_dir.mkdir(mode=0o700)
        reporter.release_relay = (request_dir, receipt_dir)
        request = dict(incarnation=self.jobs.context(), key="stage", host=host, generation=0,
                       verb="stage", revision="a" * 64, previous="b" * 64)
        operation = self.scheduler.operate("admin", "operator", request)
        report = dict(version=1, node=host, sampled_at=self.now, services=dict(orbstack="ready"))
        reporter.report_services(report)
        frame = read_frame(request_dir / "release-command.json")
        self.assertEqual(frame["data"]["operation"], operation["id"])
        self.assertEqual(frame["data"]["session"], reporter.session)
        signed = sign(RECEIPT, frame["data"] | dict(phase="staged", component="management-agent"),
                      self.scheduler.release_keys[host])
        forged = dict(version=1, node=other, session=self.clients[other].session,
                      sequence=self.clients[other].sequence, release_receipt=signed,
                      report=report | dict(node=other))
        status, reply = self.clients[other].request("/v1/jobs/services", forged)
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(reply)["reason"], "release_identity")
        publish_document(receipt_dir, "release-receipt.json", signed)
        reporter.report_services(report)
        self.assertEqual(self.scheduler.operations.lookup("admin", operation["id"])["reason"], "release_staged")

    def test_native_pair_worker_keeps_chat_content_on_the_reporter_channel(self):
        self.scheduler.cancel("owner", self.job)
        devices = {slot: str(rank) * 64 for rank, slot in enumerate(self.clients)}
        profile = Profile.parse(dict(alias="paired-coding", host_class="m3-ultra-pair",
                                     artifact="a" * 64, engine="b" * 64, template="c" * 64,
                                     policy="d" * 64, evaluation="e" * 64, license="Apache-2.0",
                                     context=4096, output=128, settings={"temperature": 0},
                                     devices=devices))
        self.catalog.record_synthetic_pair(profile, dict.fromkeys(devices, 1000))
        self.catalog.change("paired-coding", None, profile.revision, synthetic=True)
        cid = self.store.create("owner", "native-pair")
        job = self.store.submit("owner", cid, self.jobs.context(), "once", None,
                                "paired-coding", TASKS[0].prompt, False)["job"]
        answer = "SELECT region, SUM(units) FROM orders GROUP BY region ORDER BY region"
        received = {}
        test = self

        class Runtime:
            def check_budget(self):
                pass

            def stop(self):
                pass

            def quiescent(self):
                return True

            def prepare(self, offer):
                test.assertEqual(offer["job"], job)

            def run_chat(self, offer, payload, deadline):
                rank = offer["pair"]["rank"]
                received[rank] = payload
                diagnostics = {"transport_evidence": dict(
                    attempt=job, candidate=offer["profile"], device=offer["pair"]["device"],
                    transfers=[dict(id="forward", count=1, transport="rdma",
                                    direction="send" if rank == 0 else "receive")],
                )}
                return answer if rank == 0 else None, {"output": {"kind": "measured", "value": 18}}, diagnostics

        def worker(slot):
            sequence = iter(range(1, 15))
            runtime = Runtime()
            return InferenceWorker(lambda op, data: self.call(slot, "jobs", op, data, version=2),
                                   lambda op, data: self.call(slot, "inference", op, data),
                                   lambda _: self.capacity(next(sequence)), runtime,
                                   paired_runtime=runtime)

        a, b = map(worker, self.clients)
        a.report()
        b.report()
        a.step()
        b.step()
        self.assertEqual(self.store.read("owner", cid, profile.document()["policy"])["turns"][0]["answer"], "")
        a.step()
        self.assertEqual(received[0][0][-1]["content"], TASKS[0].prompt)
        self.assertIsNone(received[1])
        self.assertEqual(self.store.read("owner", cid, profile.document()["policy"])["turns"][0]["answer"], answer)
        a.step()
        b.step()
        self.assertEqual(self.jobs.get("owner", job)["slots"], [])

    def test_coding_runs_on_one_enrolled_studio_then_reaps_before_publication(self):
        test = self
        answer = "SELECT region, SUM(units) FROM orders GROUP BY region ORDER BY region"

        class Runtime:
            def generate(self, _revision, messages, _input_limit, _output_limit, _deadline):
                test.runtime_active = True
                test.assertEqual(messages[-1]["content"], TASKS[0].prompt)
                return answer, {"output": {"kind": "measured", "value": 18}}

            def stop(self):
                test.runtime_active = False

            def quiescent(self):
                return not test.runtime_active

        self.call("studio-b", "jobs", "capacity", self.capacity(1))
        sequence = iter(range(1, 9))
        worker = InferenceWorker(lambda op, data: self.call("studio-a", "jobs", op, data),
                                 lambda op, data: self.call("studio-a", "inference", op, data),
                                 lambda _revision: self.capacity(next(sequence)), Runtime())
        worker.step()
        state = self.jobs.get("owner", self.job)
        self.assertEqual(state["state"], "succeeded")
        self.assertEqual(state["slots"], ["studio-a"])
        self.assertFalse(self.policy_violation)
        self.assertEqual(self.call("studio-b", "jobs", "poll", {})["action"], "wait")
        thread = self.store.read("owner", self.cid, "d"*64)
        self.assertTrue(evaluate(TASKS[0], thread["turns"][0]["answer"]))
        worker.step()
        self.assertEqual(self.jobs.get("owner", self.job)["slots"], [])

    def test_wrong_peer_old_session_and_revoked_pin_cannot_fetch_prompt(self):
        self.call("studio-a", "jobs", "capacity", self.capacity(1))
        assignment = self.call("studio-a", "jobs", "poll", {})
        grant = {name: assignment[name] for name in ("job", "epoch", "grant", "generation")}
        self.call("studio-a", "jobs", "ready", grant)
        status, payload = self.request("studio-a", "inference", "prompt", {**grant, "cursor": 0})
        self.assertEqual(status, 200)
        self.assertIn(b"SQLite", base64.b64decode(payload["data"]))
        for peer, session in (("studio-b", None), ("studio-a", "0"*32)):
            status, result = self.request(peer, "inference", "prompt", {**grant, "cursor": 0},
                                          session=session)
            self.assertEqual((status, result), (409, {"reason": "fenced"}))
        self.ledger.change("revoke", "studio-a", self.pins["studio-a"])
        status, result = self.request("studio-a", "inference", "prompt", {**grant, "cursor": 0})
        self.assertEqual((status, result), (403, {"reason": "identity"}))
        self.scheduler.sweep()
        self.assertEqual(self.jobs.get("owner", self.job)["state"], "stopping")
        self.assertEqual(self.jobs.get("owner", self.job)["slots"], ["studio-a"])

    def test_policy_denial_has_a_distinct_outcome_and_does_not_call_runtime(self):
        self.scheduler.dispatch.checker = lambda *_: False
        sequence = iter(range(1, 9))

        class Runtime:
            def generate(self, *_):
                raise AssertionError("denied text reached the runtime")

            def stop(self):
                pass

            def quiescent(self):
                return True

        worker = InferenceWorker(lambda op, data: self.call("studio-a", "jobs", op, data),
                                 lambda op, data: self.call("studio-a", "inference", op, data),
                                 lambda _: self.capacity(next(sequence)), Runtime())
        worker.step()
        worker.step()
        state = self.jobs.get("owner", self.job)
        self.assertEqual(state["state"], "denied")
        self.assertEqual(state["reason"], "publication_withheld")
        self.assertEqual(self.store.read("owner", self.cid, "d"*64)["turns"][0]["answer"], "")

    def test_lost_studio_lease_hides_drafts_and_requires_cleanup_before_retry(self):
        slot = "studio-a"
        self.call(slot, "jobs", "capacity", self.capacity(1))
        offer = self.call(slot, "jobs", "poll", {})
        grant = {key: offer[key] for key in ("job", "epoch", "grant", "generation")}
        self.call(slot, "jobs", "ready", grant)
        self.assertEqual(self.call(slot, "jobs", "poll", {})["action"], "start")
        self.call(slot, "inference", "prompt", {**grant, "cursor": 0})
        draft = base64.b64encode(b"SELECT region FROM orders").decode()
        self.call(slot, "inference", "append", {**grant, "sequence": 0, "data": draft})

        # The worker stops reporting and renewing entirely before reconnecting.
        self.elapsed += 16
        self.now += 16
        self.scheduler.sweep()
        stopped = self.jobs.get("owner", self.job)
        self.assertEqual((stopped["state"], stopped["slots"]), ("stopping", [slot]))
        self.assertEqual(self.store.read("owner", self.cid, "d"*64)["turns"][0]["answer"], "")
        self.assertTrue(self.clients[slot].report(self.observe))
        self.call(slot, "jobs", "capacity", self.capacity(2))
        self.assertEqual(self.request(slot, "inference", "publish", {**grant, "frames": 1})[0], 409)
        cleanup = self.call(slot, "jobs", "poll", {})
        self.assertEqual(cleanup["action"], "stop")
        self.call(slot, "jobs", "capacity", self.capacity(3))
        self.call(slot, "jobs", "cleaned", {"challenge": cleanup["challenge"], "sequence": 3,
                                           "disposition": "quiescent"})
        expired = self.jobs.get("owner", self.job)
        self.assertEqual((expired["state"], expired["reason"], expired["slots"]),
                         ("expired", "lease_or_job_deadline", []))
        retry = self.store.submit("owner", self.cid, self.jobs.context(), "retry", self.job,
                                   "coding", TASKS[0].prompt, False)["job"]
        self.assertEqual(self.call(slot, "jobs", "poll", {})["job"], retry)
