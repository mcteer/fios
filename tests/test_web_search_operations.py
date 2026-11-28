from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from backend.conversations import ConversationStore
from backend.job_ledger import JobLedger
from backend.orbstack_recovery import HostSupervisor
import test_orbstack_recovery


class SearchRecoveryTests(unittest.TestCase):
    def test_recovery_follows_durable_search_enablement(self):
        base = test_orbstack_recovery.OrbStackRecoveryTests()
        base.setUp()
        root = Path(self.enterContext(TemporaryDirectory()))
        compose = root / "search.yaml"
        compose.write_text("services: {}")
        path = root / "jobs.sqlite"
        JobLedger.initialize(path)
        store = ConversationStore(JobLedger(path), b"x" * 32)

        class Budget:
            def reserve(self, service):
                if service != "search":
                    raise AssertionError(service)
                return "allowed"

        def supervisor():
            return HostSupervisor(base.recovery, Budget(), search=compose, search_ledger=path,
                                  probe=lambda _port: False)

        self.assertEqual(supervisor().check()["search"], "stopped")
        self.assertFalse(any("compose" in call for call in base.calls))
        with store.transaction() as db:
            db.execute("INSERT INTO search_qualifications VALUES (?,?,?,?,?,?,?)",
                       ("profile", store.jobs.incarnation(db), "provider", "workflow", "policy", "trial", "report"))
        self.assertEqual(supervisor().check()["search"], "recovering")
        command, = [call for call in base.calls if "compose" in call]
        self.assertEqual(command[-2:], ("search", "search-gateway"))
        with store.transaction() as db:
            db.execute("DELETE FROM search_qualifications")
        self.assertEqual(supervisor().check()["search"], "stopped")
        self.assertEqual(sum("compose" in call for call in base.calls), 1)

    def test_ordinary_enablement_requires_matching_passed_canary(self):
        from types import SimpleNamespace
        from backend.enrollment import Rejected
        from backend.search_qualification import CHECKS, SUITE, WORKFLOW, SearchQualification

        root = Path(self.enterContext(TemporaryDirectory()))
        ledger = root / "jobs.sqlite"
        JobLedger.initialize(ledger)
        policy, profile, config, receipt = "a" * 64, "b" * 64, "c" * 64, "d" * 32
        catalog = SimpleNamespace(qualified=lambda _db, revision, _synthetic:
                                  {"policy": policy} if revision == profile else None)
        chats = ConversationStore(JobLedger(ledger), b"x" * 32, catalog=catalog)
        authority = SearchQualification(chats, config)
        report = dict(profile=profile, policy=policy, configuration=config, trial=receipt,
                      suite=SUITE, workflow=WORKFLOW, cases=[True] * 14, checks=dict.fromkeys(CHECKS, True))
        with chats.transaction() as db:
            with self.assertRaisesRegex(Rejected, "search_unqualified"):
                authority.record(db, report)
            db.execute("INSERT INTO search_trials VALUES (?,?,?,?,?,'passed')",
                       (receipt, chats.jobs.incarnation(db), config, profile, 0))
            authority.record(db, report)
            self.assertTrue(authority(db, {"revision": profile, "policy": policy}, config))
            self.assertFalse(authority(db, {"revision": profile, "policy": "e" * 64}, config))
            self.assertFalse(authority(db, {"revision": profile, "policy": policy}, "f" * 64))

    def test_search_operator_cli_uses_the_protected_native_socket(self):
        import json
        import os
        import socket
        import subprocess
        import sys
        from types import SimpleNamespace

        from backend.enroll import admin_handler
        from backend.heartbeat import Listener

        root = Path(self.enterContext(TemporaryDirectory(dir="/tmp")))
        path = root / "admin.sock"
        service = SimpleNamespace(operator=lambda action, data: {"enabled_profiles": 0, "action": action})
        scheduler = SimpleNamespace(search=service)
        listener = Listener(str(path), admin_handler(None, None, None, os.geteuid(), scheduler),
                            family=socket.AF_UNIX)
        self.addCleanup(listener.close)
        listener.start()
        reply = subprocess.run([sys.executable, "-B", "-m", "backend.enroll", "--socket", path,
                                "search-operator-status"], capture_output=True, check=True, timeout=8)
        self.assertEqual(json.loads(reply.stdout), {"ok": True, "enabled_profiles": 0,
                                                   "action": "search-operator-status"})
