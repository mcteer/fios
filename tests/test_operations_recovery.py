"""The native recovery budget survives process restarts and fails boundedly."""

from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest

from backend.enrollment import Ledger, Rejected
from backend.job_ledger import JobLedger
from backend.job_protocol import worker
from backend.operation_mailbox import COMMAND, RECEIPT, read_frame, service_retry, sign
from backend.orbstack_recovery import RecoveryBudget
from backend.scheduler import Scheduler
from backend.worker import Reporter


class RecoveryBudgetTests(unittest.TestCase):
    def test_restart_does_not_replenish_a_budget_or_skip_cooldown(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "recovery.sqlite"
            elapsed = [10.0]
            budget = RecoveryBudget(path, "boot-one", clock=lambda: elapsed[0])
            self.assertEqual(budget.reserve("orbstack"), "allowed")
            elapsed[0] += 59
            budget = RecoveryBudget(path, "boot-one", clock=lambda: elapsed[0])
            self.assertEqual(budget.reserve("orbstack"), "cooldown")
            elapsed[0] += 1
            self.assertEqual(budget.reserve("orbstack"), "allowed")
            elapsed[0] += 60
            self.assertEqual(budget.reserve("orbstack"), "allowed")
            elapsed[0] += 60
            self.assertEqual(budget.reserve("orbstack"), "exhausted")
            elapsed[0] += 1000
            budget = RecoveryBudget(path, "boot-two", clock=lambda: elapsed[0])
            self.assertEqual(budget.reserve("orbstack"), "exhausted")
            self.assertEqual(budget.reserve("management-agent"), "allowed")
            budget.retry("orbstack")
            self.assertEqual(budget.reserve("orbstack"), "allowed")

    def test_docker_and_child_checks_are_ordered_and_require_a_positive_probe(self):
        from subprocess import CompletedProcess
        from backend.orbstack_recovery import HostSupervisor, OrbStackRecovery

        with TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "compose.management.yaml"
            config.touch()
            orb, docker = Path("/test/orb"), Path("/test/docker")
            clock = [10.0]
            engine = [1]
            healthy = [False]
            commands = []

            def run(args, **_options):
                commands.append(args)
                return CompletedProcess(args, engine[0] if args == [orb, "status"] else 0)

            budget = RecoveryBudget(root / "recovery.sqlite", "boot", clock=lambda: clock[0])
            recovery = OrbStackRecovery(orb, docker, run=run, budget=budget)
            supervisor = HostSupervisor(recovery, budget, management=config, probe=lambda _: healthy[0])
            self.assertEqual(supervisor.check()["management-agent"], "dependency_unavailable")
            self.assertEqual(commands, [[orb, "status"], [orb, "start"]])
            engine[0] = 0
            self.assertEqual(supervisor.check()["management-agent"], "recovering")
            self.assertEqual(commands[-1][-1], "agent")
            self.assertIn("--no-build", commands[-1])
            self.assertIn("--force-recreate", commands[-1])
            self.assertEqual(supervisor.check()["management-agent"], "waiting")
            healthy[0] = True
            self.assertEqual(supervisor.check()["management-agent"], "ready")
            before = list(commands)
            self.assertEqual(supervisor.check(suspended=True)["orbstack"], "maintenance")
            self.assertEqual(commands, before)

    def test_management_readiness_rejects_stale_samples_and_other_hosts(self):
        import json
        from unittest.mock import patch

        from backend.orbstack_recovery import HostSupervisor

        host = dict(id="studio-a", state="reporting",
                    observation=dict(version=1, node="studio-a", sampled_at=95, memory_bytes=2048,
                                     logical_cpus=2, load_1m=0))
        with patch("backend.orbstack_recovery.time.time", return_value=100), \
                patch.object(HostSupervisor, "local_response") as response:
            response.return_value = json.dumps(dict(host=host)).encode()
            self.assertTrue(HostSupervisor.management_ready("studio-a"))
            self.assertFalse(HostSupervisor.management_ready("studio-b"))
            host["observation"]["sampled_at"] = 89
            response.return_value = json.dumps(dict(host=host)).encode()
            self.assertFalse(HostSupervisor.management_ready("studio-a"))


class RecoveryRelayTests(unittest.TestCase):
    def test_studio_retry_authenticates_both_ends_and_survives_a_lost_receipt(self):
        import json

        with TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / "enrollment"
            Ledger.initialize(state)
            now = int(time.time())
            enrolled = Ledger(state, wall=lambda: now, clock=lambda: now)
            jobs_path = root / "jobs.sqlite"
            JobLedger.initialize(jobs_path)
            jobs = JobLedger(jobs_path, wall=lambda: now)
            jobs.migrate()
            scheduler = Scheduler(jobs, enrolled)
            a, b = "studio-a", "studio-b"
            pins = {a: "a" * 64, b: "b" * 64}
            keys = {a: b"a" * 32, b: b"b" * 32}
            scheduler.operation_keys = keys
            sessions, reports = {}, {}
            for host, pin in pins.items():
                enrolled.change("approve", host, None, machine=host, pin=pin)
                sessions[host] = enrolled.open_session(host, pin)
                enrolled.accept(host, pin, dict(node=host, version=1, session=sessions[host],
                                                sequence=1, sampled_at=now, memory_bytes=256, logical_cpus=2, load_1m=0))
                reports[host] = dict(version=1, node=host, sampled_at=now,
                                     services={"orbstack": "recovery_exhausted"})

            def submit_report(host, **extra):
                return worker(scheduler, "/v1/jobs/services", host, pins[host], dict(
                    version=1, node=host, session=sessions[host], sequence=1, report=reports[host], **extra))

            self.assertEqual(submit_report(a), {})
            request = dict(incarnation=jobs.context(), host=a, key="retry", generation=0,
                           verb="retry-dependency", service="orbstack")
            with self.assertRaisesRegex(Rejected, "forbidden"):
                scheduler.operate("worker", "studio-a", request)
            pending = scheduler.operate("admin", "operator", request)
            command = submit_report(a)["retry"]
            with self.assertRaisesRegex(Rejected, "operation_identity"):
                submit_report(a, receipt=command)
            with self.assertRaisesRegex(Rejected, "operation_identity"):
                submit_report(b, receipt=sign(RECEIPT, command["data"], keys[a]))

            requests, receipts = root / "requests", root / "receipts"
            requests.mkdir()
            receipts.mkdir()
            reporter = Reporter(a, None, None, None, None, operation_relay=(requests, receipts))
            reporter.session, reporter.sequence = sessions[a], 1

            def transport(route, frame):
                return 200, json.dumps(worker(scheduler, route, a, pins[a], frame)).encode()

            reporter.request = transport
            reporter.report_services(reports[a])
            self.assertEqual(read_frame(requests / "dependency-retry.json"), command)
            budget = RecoveryBudget(root / "recovery.sqlite", "test-boot", clock=lambda: now)
            self.assertEqual(budget.reserve("orbstack"), "allowed")
            service_retry(a, requests, receipts, keys[a], budget)
            self.assertEqual(budget.reserve("orbstack"), "allowed")
            service_retry(a, requests, receipts, keys[a], budget)
            self.assertEqual(budget.reserve("orbstack"), "cooldown")
            reporter.report_services(reports[a])
            self.assertEqual(scheduler.operations.lookup("admin", pending["id"])["state"], "succeeded")
            self.assertEqual(scheduler.operate("admin", "operator", request)["id"], pending["id"])

            next_request = request | {"generation": pending["generation"], "key": "retry-stale"}
            second = scheduler.operate("admin", "operator", next_request)
            command = submit_report(a)["retry"]
            expired = command["data"] | {"issued": now - 31, "expires": now - 1}
            from backend.host_agent import publish_document
            publish_document(requests, "dependency-retry.json", sign(COMMAND, expired, keys[a]))
            service_retry(a, requests, receipts, keys[a], budget)
            self.assertEqual(budget.reserve("orbstack"), "cooldown")
            sessions[a] = enrolled.open_session(a, pins[a])
            enrolled.accept(a, pins[a], dict(node=a, version=1, session=sessions[a], sequence=1,
                                            sampled_at=now, memory_bytes=256, logical_cpus=2, load_1m=0))
            self.assertEqual(submit_report(a), {})
            self.assertEqual(scheduler.operations.lookup("admin", second["id"])["state"], "expired")
