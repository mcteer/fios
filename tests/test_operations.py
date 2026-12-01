"""Durable operator actions are fenced by role, incarnation and host generation."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from backend.enrollment import Rejected
from backend.job_ledger import JobLedger
from backend.operations import Operations


class OperationsTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.path = self.root / "jobs.sqlite"
        JobLedger.initialize(self.path)
        self.jobs = JobLedger(self.path)
        self.jobs.migrate()
        self.operations = Operations(self.jobs)
        self.request = dict(incarnation=self.jobs.context(), key="drain-once",
                            host="studio-a", generation=0, verb="drain")

    def submit(self, request=None, *, role="admin"):
        return self.operations.submit(role, "local-operator", request or self.request)

    def test_denied_or_spoofed_actions_create_no_state(self):
        for role in ("user", "model", "worker", None):
            with self.assertRaisesRegex(Rejected, "forbidden"):
                self.submit(role=role)
        with self.assertRaisesRegex(Rejected, "invalid"):
            self.submit(self.request | {"role": "admin"})
        self.assertEqual(self.operations.snapshot("admin")["hosts"]["studio-a"]["generation"], 0)

    def test_core_history_uses_the_live_measurement_source(self):
        import json

        from backend.enrollment import Ledger
        from backend.host_agent import publish
        from backend.scheduler import Scheduler, installed_core_observations

        enroll = self.root / "enrollment"
        Ledger.initialize(enroll)
        now = int(self.jobs.wall())
        scheduler = Scheduler(self.jobs, Ledger(enroll, clock=lambda: now, wall=lambda: now))
        scheduler.operations_directory = self.root / "supervisor"
        source = self.root / "inventory"
        artifact = "a" * 64
        release = self.root / artifact
        release.mkdir()
        (release / "operations-observations.json").write_text(json.dumps({"core_observations": str(source)}))
        scheduler.core_observations_directory = installed_core_observations(release, artifact)
        sample = dict(version=1, node="fios-core", sampled_at=now,
                      memory_bytes=24, memory_used_bytes=12, logical_cpus=10, load_1m=1.5, cpu_busy_pct=32)
        publish(source, sample)
        publish(scheduler.operations_directory, {key: value for key, value in sample.items()
                                                  if key not in {"cpu_busy_pct", "memory_used_bytes"}})
        scheduler.reconcile_operations()
        core, = [row for row in self.operations.host_history("admin", "1h")["samples"] if row["host"] == "fios-core"]
        self.assertEqual((core["cpu"], core["ram"]), (32, 50))

    def test_admin_history_is_bounded_and_preserves_missing_metrics(self):
        now = 100_000
        self.jobs.wall = lambda: now
        self.operations.sample_hosts(now - 86430, {"studio-b": {"cpu_busy_pct": 80}})
        self.operations.sample_hosts(now - 90, {"fios-core": {"cpu_busy_pct": 20, "memory_bytes": 24,
                                                             "memory_used_bytes": 12}})
        self.operations.sample_hosts(now - 90, {"fios-core": {"cpu_busy_pct": 90}})
        self.operations.sample_hosts(now - 30, {"studio-a": {"load_1m": 5}})
        result = self.submit()
        for method, args in ((self.operations.host_history, ("1h",)), (self.operations.maintenance, ()),
                             (self.operations.usage_report, ("1h", "user"))):
            with self.subTest(method=method.__name__), self.assertRaisesRegex(Rejected, "forbidden"):
                method("user", *args)
        history = self.operations.host_history("admin", "24h")
        hosts = {sample["host"]: sample for sample in history["samples"]}
        self.assertEqual(set(hosts), {"cluster", "fios-core", "studio-a"})
        self.assertEqual((hosts["fios-core"]["cpu"], hosts["fios-core"]["ram"]), (20, 50))
        self.assertEqual((hosts["studio-a"]["cpu"], hosts["studio-a"]["load"]), (None, 5))
        self.assertEqual(history["events"][0]["action"], "drain")
        item, = self.operations.maintenance("admin")["history"]
        self.assertEqual((item["id"], item["events"][0]["state"]), (result["id"], "succeeded"))

    def test_parallel_retry_returns_one_operation_and_one_audit_transition(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = list(pool.map(lambda _: self.submit(), range(2)))
        self.assertEqual(first, second)
        self.assertEqual(first["state"], "succeeded")
        with self.jobs.transaction(write=False) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM operation_events").fetchone()[0], 1)
        with self.assertRaisesRegex(Rejected, "idempotency_conflict"):
            self.submit(self.request | {"host": "studio-b"})
        with self.assertRaisesRegex(Rejected, "stale_generation"):
            self.submit(self.request | {"key": "another-operation"})

    def test_drain_waits_without_releasing_the_worker_hold(self):
        with self.jobs.transaction() as db:
            db.execute("INSERT INTO holds(slot,kind) VALUES ('studio-a','cleanup')")
        operation = self.submit()
        self.assertEqual(operation["state"], "waiting")
        with self.jobs.transaction() as db:
            self.operations.reconcile_drains(db)
            self.assertEqual(db.execute("SELECT kind FROM holds WHERE slot='studio-a'").fetchone()[0],
                             "cleanup")
            self.assertEqual(self.operations.draining(db), {"studio-a"})
            db.execute("DELETE FROM holds WHERE slot='studio-a'")
            self.operations.reconcile_drains(db)
        reopened = Operations(JobLedger(self.path))
        self.assertEqual(reopened.lookup("admin", operation["id"])["state"], "succeeded")

    def test_older_backup_cannot_erase_a_newer_drain_or_replay_its_command(self):
        snapshot = self.root / "before.sqlite"
        self.jobs.backup(snapshot)
        self.submit()
        self.jobs.restore(snapshot)
        current = self.operations.snapshot("admin")
        self.assertTrue(current["hosts"]["studio-a"]["draining"])
        self.assertFalse(current["hosts"]["studio-b"]["draining"])
        with self.assertRaisesRegex(Rejected, "stale_incarnation"):
            self.submit()

    def test_resume_requires_post_drain_capacity_and_no_hold(self):
        first = self.submit()
        resume = self.request | {"verb": "resume", "generation": first["generation"], "key": "resume"}
        with self.assertRaisesRegex(Rejected, "readiness_required"):
            self.submit(resume)
        with self.jobs.transaction() as db:
            db.execute("INSERT INTO holds(slot,kind) VALUES ('studio-a','cleanup')")
        with self.assertRaisesRegex(Rejected, "waiting_for_cleanup"):
            self.operations.submit("admin", "local-operator", resume, ready_at=self.jobs.wall() + 1)
        with self.jobs.transaction() as db:
            db.execute("DELETE FROM holds")
        outcome = self.operations.submit("admin", "local-operator", resume, ready_at=self.jobs.wall() + 1)
        self.assertEqual(outcome["state"], "succeeded")
        self.assertFalse(self.operations.snapshot("admin")["hosts"]["studio-a"]["draining"])

    def test_ops_only_mini_can_resume_from_fresh_supervisor_report(self):
        import json

        from backend.enrollment import Ledger
        from backend.scheduler import Scheduler

        path = self.root / "enrollment"
        Ledger.initialize(path)
        now = [1000]
        scheduler = Scheduler(self.jobs, Ledger(path, clock=lambda: now[0], wall=lambda: now[0]))
        scheduler.operations_directory = self.root
        request = self.request | {"host": "fios-core"}
        drain = scheduler.operate("admin", "local-operator", request)
        resume = request | {"verb": "resume", "generation": drain["generation"], "key": "resume"}
        services = self.root / "services-fios-core.json"
        report = dict(version=1, node="fios-core", sampled_at=now[0], services={
            "orbstack": "ready", "management-agent": "ready", "preview": "ready"})
        services.write_text(json.dumps(report))
        with self.assertRaisesRegex(Rejected, "readiness_required"):
            scheduler.operate("admin", "local-operator", resume)
        now[0] += 12
        self.assertFalse(scheduler.operations_status()["hosts"]["fios-core"]["resume_ready"])
        report["sampled_at"] = now[0]
        services.write_text(json.dumps(report))
        scheduler.dispatch = object()
        with self.assertRaisesRegex(Rejected, "readiness_required"):
            scheduler.operate("admin", "local-operator", resume)
        scheduler.dispatch = None
        status = scheduler.operations_status()["hosts"]["fios-core"]
        self.assertTrue(status["resume_ready"])
        self.assertFalse(status["dispatch_ready"])
        self.assertEqual(scheduler.operate("admin", "local-operator", resume)["state"], "succeeded")

    def test_bridge_and_browser_keep_authority_separate(self):
        from contextlib import ExitStack
        from http.client import HTTPConnection
        import json
        from threading import Thread

        from backend.chat_bridge import BridgeError, ChatBridge
        from backend.core import create_server
        from backend.enrollment import Ledger
        from backend.heartbeat import Listener
        from backend.native_chat import operations_handler
        from backend.scheduler import Scheduler

        path = self.root / "enrollment"
        Ledger.initialize(path)
        scheduler = Scheduler(self.jobs, Ledger(path))
        secret = b"x" * 32
        key = self.root / "operations.key"
        key.write_bytes(secret)
        other_key = self.root / "chat.key"
        other_key.write_bytes(b"y" * 32)
        with ExitStack() as resources:
            native = Listener(("127.0.0.1", 0), operations_handler(scheduler, secret)).start()
            resources.callback(native.close)
            wrong = ChatBridge(native.address[1], other_key, route="/v1/operations")
            with self.assertRaisesRegex(BridgeError, "identity"):
                wrong.call("submit", self.request)
            with self.assertRaisesRegex(BridgeError, "identity"):
                wrong.call("status", {"report": "maintenance"})
            bridge = ChatBridge(native.address[1], key, route="/v1/operations")
            self.assertEqual(bridge.call("status", {"report": "maintenance"}), {"history": [], "staged": []})
            with self.assertRaisesRegex(BridgeError, "invalid"):
                bridge.call("status", {"report": "maintenance", "verb": "drain"})
            with create_server(self.root, 0, operations=bridge) as server:
                worker = Thread(target=server.serve_forever)
                worker.start()
                self.addCleanup(worker.join, 2)
                try:
                    client = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                    self.addCleanup(client.close)
                    client.request("GET", "/api/v1/operations/session")
                    response = client.getresponse()
                    csrf = json.loads(response.read())["csrf"]
                    cookie = response.getheader("Set-Cookie").split(";", 1)[0]
                    headers = {"Origin": f"http://127.0.0.1:{server.server_port}",
                               "Content-Type": "application/json", "Cookie": cookie,
                               "X-Chat-CSRF": csrf}

                    def submit(extra, request=None):
                        client.request("POST", "/api/v1/operations/submit",
                                       json.dumps(request or self.request), headers | extra)
                        response = client.getresponse()
                        return response.status, json.loads(response.read())

                    self.assertEqual(submit({"X-Role": "admin"})[0], 403)
                    self.assertEqual(submit({"Origin": "http://localhost:1"})[0], 403)
                    self.assertEqual(submit({"X-Chat-CSRF": "0" * 64})[0], 403)
                    self.assertEqual(submit({}, self.request | {"role": "admin"})[0], 400)
                    self.assertFalse(bridge.call("status", {})["hosts"]["studio-a"]["draining"])
                    first = submit({})
                    self.assertEqual(first[0], 200)
                    self.assertEqual(submit({}), first)
                    self.assertTrue(bridge.call("status", {})["hosts"]["studio-a"]["draining"])
                finally:
                    server.shutdown()

    def test_unload_reserves_exact_resident_and_survives_duplicate_submit(self):
        first = self.submit()
        request = self.request | {"verb": "unload", "generation": first["generation"],
                                  "key": "unload", "revision": "a" * 64}
        lease = ("session", "grant", "epoch", 60.0, "a" * 64)
        with self.assertRaisesRegex(Rejected, "resident_changed"):
            self.operations.submit("admin", "local-operator", request, ready_at=self.jobs.wall() + 1,
                                   unload=(*lease[:-1], "b" * 64))
        action = self.operations.submit("admin", "local-operator", request,
                                        ready_at=self.jobs.wall() + 1, unload=lease)
        self.assertEqual(action, self.submit(request))
        with self.jobs.transaction() as db:
            hold = db.execute("SELECT kind,revision FROM holds WHERE slot='studio-a'").fetchone()
            self.assertEqual(tuple(hold), ("unload", "a" * 64))
            self.operations.settle_unload(db, "studio-a", succeeded=False)
        self.assertEqual(self.operations.lookup("admin", action["id"])["state"], "failed-held")
        with self.jobs.transaction(write=False) as db:
            self.assertEqual(self.operations.draining(db), {"studio-a"})

    def test_dependency_retry_is_bound_to_the_mini_generation_and_deadline(self):
        from backend.orbstack_recovery import RecoveryBudget

        current = [1000]
        self.jobs.wall = lambda: current[0]
        budget = RecoveryBudget(self.root / "recovery.sqlite", "test-boot", clock=lambda: current[0])
        request = self.request | dict(host="fios-core", verb="retry-dependency", service="orbstack")
        pending = self.operations.submit("admin", "local-operator", request, retry_state="recovery_exhausted")
        self.assertEqual(pending["state"], "executing")
        self.assertEqual(self.submit(request), pending)
        self.operations.retry_dependency(budget.retry)
        self.assertEqual(self.operations.lookup("admin", pending["id"])["state"], "succeeded")
        self.assertEqual(budget.reserve("orbstack"), "allowed")
        self.operations.retry_dependency(budget.retry)
        self.assertEqual(budget.reserve("orbstack"), "cooldown")
        expired = self.operations.submit("admin", "local-operator", request | dict(
            generation=pending["generation"], key="expired"), retry_state="recovery_exhausted")
        current[0] += 31
        self.operations.retry_dependency(budget.retry)
        self.assertEqual(self.operations.lookup("admin", expired["id"])["state"], "expired")
        self.assertEqual(budget.reserve("orbstack"), "cooldown")
