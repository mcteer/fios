"""Offline catalog signing and host-owned rollback deadlines."""

from contextlib import closing
import errno
import os
from pathlib import Path
import socket
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from backend.enrollment import Rejected
from backend.job_ledger import JobLedger
from backend.operations import Operations
from backend.release_activator import Activator, LocalReleases, ManagementImageAdapter, NativeTreeAdapter, Release, digest_tree


class ReleaseTests(unittest.TestCase):
    def test_runtime_configuration_follows_signed_worker_artifact(self):
        from backend.host_agent import inference_release_config

        with TemporaryDirectory() as directory:
            baseline = Path(directory) / "runtime.json"
            candidate = baseline.with_name(f"runtime.release-{'e' * 64}.json")
            candidate.write_text("{}")
            candidate.chmod(0o600)
            self.assertEqual(inference_release_config(baseline, "e" * 64), candidate)
            self.assertEqual(inference_release_config(baseline, "b" * 64), baseline)
            candidate.chmod(0o644)
            with self.assertRaisesRegex(ValueError, "private"):
                inference_release_config(baseline, "e" * 64)

    def test_coding_policy_defaults_bind_to_the_installed_controller_artifact(self):
        from types import SimpleNamespace
        from backend.enroll import installed_coding_defaults

        with TemporaryDirectory() as directory:
            active = Path(directory) / ("e" * 64)
            active.mkdir()
            (active / "coding-policy.json").write_text(
                '{"policy_port":8774,"policy_revision":"' + "f" * 64 + '"}'
            )
            config = SimpleNamespace(inference_key=Path("unused"), coding_policy_port=None,
                                     coding_policy_revision=None)
            installed_coding_defaults(config, active, "a" * 64)
            self.assertIsNone(config.coding_policy_port)
            installed_coding_defaults(config, active, "e" * 64)
            self.assertEqual((config.coding_policy_port, config.coding_policy_revision),
                             (8774, "f" * 64))

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.old = Release("a" * 64, "native-worker", "studio-a", "b" * 64, "c" * 64, 30)
        self.new = Release("d" * 64, "native-worker", "studio-a", "e" * 64, self.old.artifact, 30)
        self.now = 20
        self.installed = self.old.artifact
        self.adapter = Mock()
        self.adapter.current.side_effect = lambda: self.installed
        self.adapter.switch.side_effect = self.switch
        self.adapter.ready.side_effect = lambda artifact, _: artifact == self.old.artifact

    def switch(self, artifact, _):
        self.installed = artifact

    def activator(self, boot="same-boot"):
        return Activator(self.root, boot, {"native-worker": self.adapter}, clock=lambda: self.now)

    def test_unhealthy_release_rolls_back_at_original_deadline_after_restart(self):
        operation = "1" * 32
        state = self.activator().apply(operation, self.new, self.old)
        self.assertEqual(state["phase"], "verifying")
        self.assertEqual(state["deadline"], 50)
        self.now = 50
        outcome = self.activator().reconcile(operation)
        self.assertEqual(outcome["phase"], "reverted")
        self.assertEqual(self.installed, self.old.artifact)
        self.assertEqual(self.adapter.switch.call_count, 2)

    def test_unverifiable_elapsed_time_on_reboot_rolls_back(self):
        operation = "1" * 32
        self.activator().apply(operation, self.new, self.old)
        self.now = 2
        self.assertEqual(self.activator("different-boot").reconcile(operation)["phase"], "reverted")

    def test_release_identity_cannot_be_changed_after_submission(self):
        operation = "1" * 32
        self.activator().apply(operation, self.new, self.old)
        with self.assertRaisesRegex(Rejected, "idempotency_conflict"):
            self.activator().apply(operation, self.old, self.new)
        self.assertEqual(self.adapter.switch.call_count, 1)

    def test_payload_digest_refuses_symbolic_links(self):
        tree = self.root / "artifact"
        tree.mkdir()
        (tree / "worker.py").write_text("content\n")
        first = digest_tree(tree)
        (tree / "worker.py").write_text("second content\n")
        self.assertNotEqual(first, digest_tree(tree))
        (tree / "outside").symlink_to("/private")
        with self.assertRaisesRegex(Rejected, "unsafe_artifact"):
            digest_tree(tree)

    def test_stage_refuses_an_unverified_fallback_before_switching(self):
        self.adapter.verify.side_effect = Rejected("artifact_changed", 409)
        operation = "1" * 32
        with self.assertRaisesRegex(Rejected, "artifact_changed"):
            self.activator().apply(operation, self.new, self.old)
        self.assertEqual(self.activator().recover(), [])
        self.adapter.switch.assert_not_called()

    def test_full_activation_journal_refuses_to_switch_the_installed_version(self):
        activator = self.activator()
        connect = activator.connect
        with closing(connect()) as db:
            page_limit = db.execute("PRAGMA page_count").fetchone()[0]
            db.execute(f"PRAGMA max_page_count={page_limit}")
            with self.assertRaisesRegex(sqlite3.OperationalError, "disk is full"):
                for index in range(100):
                    with db:
                        db.execute("INSERT INTO activation VALUES (?,?,?,?,?,'succeeded',?,30,NULL,NULL)",
                                   (f"{index:032x}", self.old.revision, self.old.component, self.old.artifact,
                                    self.old.predecessor, "same-boot"))

        def constrained_connection():
            db = connect()
            db.execute(f"PRAGMA max_page_count={page_limit}")
            return db

        with patch.object(activator, "connect", side_effect=constrained_connection):
            with self.assertRaisesRegex(sqlite3.OperationalError, "disk is full"):
                activator.apply("f" * 32, self.new, self.old)
        self.assertEqual(self.installed, self.old.artifact)
        self.assertEqual(activator.recover(), [])

    def test_activation_interrupted_during_switch_reconciles_after_restart(self):
        operation = "1" * 32

        def lose_process(artifact, seconds):
            self.switch(artifact, seconds)
            raise SystemExit(1)

        self.adapter.switch.side_effect = lose_process
        with self.assertRaises(SystemExit):
            self.activator().apply(operation, self.new, self.old)
        self.assertEqual(self.installed, self.new.artifact)
        self.adapter.switch.side_effect = self.switch
        self.now = 51
        self.assertEqual(self.activator().recover()[0]["phase"], "reverted")
        self.assertEqual(self.installed, self.old.artifact)

    def test_interrupted_fallback_keeps_its_original_deadline_after_restart(self):
        operation = "1" * 32
        self.activator().apply(operation, self.new, self.old)
        self.now = 50

        def interrupted(artifact, seconds):
            self.switch(artifact, seconds)
            raise SystemExit(1)

        self.adapter.switch.side_effect = interrupted
        with self.assertRaises(SystemExit):
            self.activator().recover()
        before = self.activator().status(operation)
        self.assertEqual((before["phase"], before["fallback_deadline"]), ("reverting", 110))
        self.now = 55
        self.adapter.switch.side_effect = self.switch
        recovered, = self.activator().recover()
        self.assertEqual((recovered["phase"], recovered["fallback_deadline"]), ("reverted", 110))
        self.assertEqual(self.installed, self.old.artifact)

    def test_signed_manifest_ceiling_and_tamper_rejection(self):
        from hashlib import sha256
        import json
        import subprocess

        from backend.release_activator import verify_manifest

        signing = self.root / "signing.pem"
        public = self.root / "public.pem"
        data = self.root / "release.json"
        signature = self.root / "release.sig"
        openssl = "/usr/bin/openssl"
        subprocess.run([openssl, "ecparam", "-genkey", "-name", "prime256v1", "-out", signing],
                       check=True, capture_output=True, timeout=5)
        subprocess.run([openssl, "pkey", "-in", signing, "-pubout", "-out", public],
                       check=True, capture_output=True, timeout=5)

        def check(window):
            payload = dict(version=1, host="studio-a", architecture="arm64", state_schema=2,
                           component="native-worker", artifact=self.new.artifact,
                           predecessor=self.old.artifact, health_seconds=window)
            body = json.dumps(payload).encode("ascii")
            data.write_bytes(body)
            subprocess.run([openssl, "dgst", "-sha256", "-sign", signing, "-out", signature, data],
                           check=True, capture_output=True, timeout=5)
            args = dict(host="studio-a", architecture="arm64", state_schema=2)
            pins = (signature.read_bytes(), public, sha256(public.read_bytes()).hexdigest())
            with self.assertRaisesRegex(Rejected, "invalid_signature"):
                verify_manifest(body + b" ", *pins, **args)
            if type(window) is int and 1 <= window <= 180:
                for mismatch in ({"host": "studio-b"}, {"architecture": "x86_64"}, {"state_schema": 1}):
                    with self.subTest(mismatch=mismatch), self.assertRaisesRegex(Rejected, "incompatible_release"):
                        verify_manifest(body, *pins, **(args | mismatch))
            return verify_manifest(body, *pins, **args)

        for window in (1, 180):
            self.assertEqual(check(window).health_seconds, window)
        for invalid in (0, 181, 1.5, True):
            with self.subTest(invalid=invalid), self.assertRaises(Rejected):
                check(invalid)

    def test_failed_fallback_keeps_the_host_held(self):
        operation = "1" * 32
        self.activator().apply(operation, self.new, self.old)
        self.adapter.ready.return_value = False
        self.adapter.ready.side_effect = None
        self.now = 50
        self.assertEqual(self.activator().reconcile(operation)["phase"], "failed-held")
        with self.assertRaisesRegex(Rejected, "reconciliation_required"):
            self.activator().apply("2" * 32, self.new, self.old)

    def test_confirmation_at_original_expiry_cannot_keep_the_candidate(self):
        operation = "1" * 32
        self.activator().apply(operation, self.new, self.old)
        self.adapter.ready.side_effect = lambda artifact, _: artifact == self.installed
        self.now = 50
        outcome = self.activator().reconcile(operation, confirmed=True)
        self.assertEqual(outcome["phase"], "reverted")
        self.assertEqual(self.installed, self.old.artifact)

    def test_manual_rollback_requires_the_actual_previous_successful_artifact(self):
        reverse = Release("f" * 64, self.old.component, self.old.host, self.old.artifact, self.new.artifact, 30)
        activator = self.activator()
        with self.assertRaisesRegex(Rejected, "rollback_target_mismatch"):
            activator.apply("1" * 32, reverse, self.new, rollback=True)
        self.adapter.ready.side_effect = lambda artifact, _: artifact == self.installed
        activator.apply("2" * 32, self.new, self.old)
        self.assertEqual(activator.reconcile("2" * 32, confirmed=True)["phase"], "succeeded")
        activator.apply("3" * 32, reverse, self.new, rollback=True)
        self.assertEqual(activator.reconcile("3" * 32, confirmed=True)["phase"], "succeeded")
        self.assertEqual(self.installed, self.old.artifact)

    def test_watchdog_reverts_overdue_jobs_without_a_controller(self):
        operation = "1" * 32
        self.activator().apply(operation, self.new, self.old)
        self.now = 51
        self.assertEqual(self.activator().recover()[0]["phase"], "reverted")
        self.assertEqual(self.activator().recover(), [])

    @unittest.skipUnless(os.chmod in os.supports_follow_symlinks, "symlinks have independent modes")
    def test_native_role_pointer_is_readable_under_private_umask(self):
        from types import SimpleNamespace

        (self.root / "active").mkdir(mode=0o700)
        catalog = SimpleNamespace(directory=self.root, host="studio-a")
        adapter = NativeTreeAdapter(catalog, "native-worker", Mock(), Mock())
        previous_umask = os.umask(0o077)
        try:
            adapter.switch(self.new.artifact, 5)
        finally:
            os.umask(previous_umask)
        self.assertEqual(adapter.current(), self.new.artifact)
        self.assertEqual(adapter.path.lstat().st_mode & 0o777, 0o755)

    def test_management_recovery_uses_the_selected_release_after_restart(self):
        from backend.orbstack_recovery import HostSupervisor

        compose = self.root / "compose.yml"
        compose.write_text("services: {}\n")
        run = Mock()
        recovery = Mock()
        recovery.check.return_value = "ready"
        recovery.command.return_value = 0
        budget = Mock()
        budget.reserve.return_value = "allowed"
        adapter = ManagementImageAdapter(self.root, compose, run=run)
        adapter.switch(self.new.artifact, 10)

        supervisor = HostSupervisor(recovery, budget, management=compose, probe=lambda _: False,
                                    management_release=self.root)
        self.assertEqual(supervisor.check()["management-agent"], "recovering")
        override = self.root / "management-image.json"
        self.assertIn("sha256:" + self.new.artifact, override.read_text())
        self.assertIn(override, recovery.command.call_args.args)
        self.assertIn(override, run.call_args.args[0])

    def test_management_supervisor_defers_to_active_release_watchdog(self):
        from backend.orbstack_recovery import HostSupervisor

        compose = self.root / "compose.yml"
        compose.touch()
        recovery = Mock()
        recovery.check.return_value = "ready"
        budget = Mock()
        self.activator().apply("1" * 32, self.new, self.old)
        supervisor = HostSupervisor(recovery, budget, management=compose, probe=lambda _: False,
                                    management_release=self.root)
        self.assertEqual(supervisor.check()["management-agent"], "waiting")
        recovery.command.assert_not_called()
        budget.reserve.assert_not_called()

    def test_controller_release_waits_for_all_hosts_and_survives_older_restore(self):
        path = self.root / "jobs.sqlite"
        JobLedger.initialize(path)
        jobs = JobLedger(path, wall=lambda: self.now)
        jobs.migrate()
        operations = Operations(jobs)
        backup = self.root / "before.sqlite"
        jobs.backup(backup)
        request = dict(incarnation=jobs.context(), key="stage", host="fios-core", generation=0,
                       verb="stage", revision=self.new.revision, previous=self.old.revision)
        local_old = Release(self.old.revision, "native-controller", "fios-core", self.old.artifact,
                            self.old.predecessor, 30)
        local_new = Release(self.new.revision, "native-controller", "fios-core", self.new.artifact,
                            self.new.predecessor, 30)
        catalog = Mock()
        catalog.options.return_value = [{"revision": local_new.revision, "previous": local_old.revision}]
        catalog.load.side_effect = {self.old.revision: local_old, self.new.revision: local_new}.__getitem__
        activator = Activator(self.root, "test-boot", {"native-controller": self.adapter}, clock=lambda: self.now)
        release_service = LocalReleases(catalog, activator)

        def submit(**changes):
            return operations.submit("admin", "operator", request | changes, release_enabled=True,
                                     ready_at=10000)

        stage = submit()
        release_service.service(operations, fresh=lambda *_: False)
        self.assertEqual(operations.lookup("admin", stage["id"])["reason"], "release_staged")
        basic = {key: request[key] for key in ("incarnation", "host")}
        operations.submit("admin", "operator", basic | dict(verb="drain", key="core", generation=1))
        with self.assertRaisesRegex(Rejected, "release_requires_drained_hosts"):
            submit(verb="apply", generation=2, key="apply")
        for host in ("studio-a", "studio-b"):
            operations.submit("admin", "operator", basic | dict(verb="drain", key=host, generation=0, host=host))
        pending = submit(verb="apply", generation=2, key="apply")
        with self.assertRaisesRegex(Rejected, "release_reconciliation_required"):
            operations.submit("admin", "operator", basic | dict(verb="resume", key="resume-studio",
                              generation=1, host="studio-a"), ready_at=10000)

        jobs.restore(backup)
        self.assertEqual(operations.lookup("admin", pending["id"])["state"], "failed-held")
        for node in operations.snapshot("admin")["hosts"].values():
            self.assertEqual(node["reservation"], "release")
            self.assertTrue(node["draining"])

    def test_native_socket_rechecks_peer_identity_and_uses_the_signed_catalog(self):
        from backend.release_ipc import ReleaseClient, listen
        from backend.release_activator import WATCHDOG_LOCK
        from backend.job_protocol import service_lock

        catalog = Mock()
        catalog.load.side_effect = {self.new.revision: self.new, self.old.revision: self.old}.__getitem__
        activator = self.activator()
        socket = self.root / "native.sock"
        uid, group = os.geteuid(), self.root.stat().st_gid
        with listen(socket, catalog, activator, uid + 1, group):
            client = ReleaseClient(socket, expected_uid=uid)
            with self.assertRaisesRegex(Rejected, "release_peer"):
                client.load(self.new.revision)
        with listen(socket, catalog, activator, uid, group):
            wrong_server = ReleaseClient(socket, expected_uid=uid + 1)
            with self.assertRaisesRegex(Rejected, "release_peer"):
                wrong_server.load(self.new.revision)
            client = ReleaseClient(socket, expected_uid=uid)
            candidate = client.load(self.new.revision)
            self.assertEqual(candidate, self.new)
            operation = "4" * 32
            with self.assertRaisesRegex(Rejected, "watchdog_unavailable"):
                client.apply(operation, self.new, self.old)
            with service_lock(self.root, WATCHDOG_LOCK):
                self.assertEqual(client.apply(operation, self.new, self.old)["phase"], "verifying")
            self.now += 31
            self.assertEqual(client.reconcile(operation)["phase"], "reverted")

    def test_early_peer_close_can_report_only_a_denial(self):
        from backend.release_ipc import ReleaseClient

        with patch("backend.release_ipc.socket.socket") as transport, \
                patch("backend.release_ipc.peer_uid", return_value=0), \
                patch("backend.release_ipc.read_until") as read:
            connection = transport.return_value.__enter__.return_value
            connection.sendall.side_effect = OSError(errno.ENOTCONN, "Peer closed")
            client = ReleaseClient(self.root / "activation.sock")
            read.return_value = (b'{"reason":"release_peer"}', b"")
            with self.assertRaisesRegex(Rejected, "release_peer"):
                client.load(self.new.revision)
            read.return_value = (b'{"result":{}}', b"")
            with self.assertRaises(OSError) as closed:
                client.load(self.new.revision)
            self.assertEqual(closed.exception.errno, errno.ENOTCONN)

    def test_native_listener_accepts_after_system_python_idle_timeout(self):
        from backend.heartbeat import Listener

        class LegacySocketTimeout(OSError):
            pass

        request, response = socket.socketpair()
        with request, response:
            listener = Listener(("127.0.0.1", 0), lambda conn, *_: conn.sendall(b"ready"))
            bound_socket = listener.socket

            def shutdown():
                listener.stop.set()
                raise OSError("listener stopped")

            transport = Mock()
            pending = iter((LegacySocketTimeout(), (response, None)))

            def accept():
                item = next(pending, None)
                if item is None:
                    shutdown()
                if isinstance(item, OSError):
                    raise item
                return item

            transport.accept.side_effect = accept
            try:
                with patch.object(listener, "socket", transport), patch.object(socket, "timeout", LegacySocketTimeout):
                    listener.serve()
                request.settimeout(1)
                self.assertEqual(request.recv(5), b"ready")
            finally:
                listener.close()
                bound_socket.close()

    def test_studio_mailbox_routes_a_signed_release_to_the_native_activator(self):
        from backend.host_agent import publish_document
        from backend.operation_mailbox import read_frame, sign
        from backend.release_ipc import ReleaseClient, listen
        from backend.release_mailbox import COMMAND, service

        native = Mock(host="studio-a")
        native.load.side_effect = {self.new.revision: self.new, self.old.revision: self.old}.__getitem__
        native.options.return_value = [dict(revision=self.new.revision, previous=self.old.revision)]
        management = Mock(host="studio-a")
        login_activator = Mock()
        requests, receipts = self.root / "requests", self.root / "receipts"
        requests.mkdir()
        receipts.mkdir()
        key = b"a" * 32
        command = dict(host="studio-a", operation="1" * 32, incarnation="2" * 32, session="3" * 32,
                       generation=1, verb="stage", revision=self.new.revision, previous=self.old.revision,
                       issued=1000, expires=1030, confirm=False)
        publish_document(requests, "release-command.json", sign(COMMAND, command, key))
        uid, group = os.geteuid(), self.root.stat().st_gid
        socket = self.root / "native.sock"
        with listen(socket, native, self.activator(), uid, group):
            client = ReleaseClient(socket, expected_uid=uid)
            management.options.return_value = []
            providers = LocalReleases(management, login_activator)
            providers.add(client, client)
            with patch("backend.release_mailbox.time.time", return_value=1000):
                service(management, login_activator, requests, receipts, key, providers=providers.providers)
        receipt = read_frame(receipts / "release-receipt.json")["data"]
        self.assertEqual((receipt["phase"], receipt["component"]), ("staged", "native-worker"))
        management.load.assert_not_called()
        login_activator.stage.assert_not_called()

    def test_studio_release_requires_live_controller_confirmation_and_falls_back_offline(self):
        from backend.host_agent import publish_document
        from backend.operation_mailbox import read_frame, sign
        from backend.release_mailbox import COMMAND, RECEIPT, service

        self.now = 1000
        path = self.root / "jobs.sqlite"
        JobLedger.initialize(path)
        jobs = JobLedger(path, wall=lambda: self.now)
        jobs.migrate()
        ops = Operations(jobs)
        key, session = b"a" * 32, "5" * 32
        catalog = Mock(host="studio-a")
        catalog.load.side_effect = {self.new.revision: self.new, self.old.revision: self.old}.__getitem__
        requests, receipts = self.root / "requests", self.root / "receipts"
        requests.mkdir()
        receipts.mkdir()
        activator = self.activator()

        def report(receipt=None):
            return ops.remote_release("studio-a", session, key, receipt, ready_at=self.now, invalidate=None)

        def host(frame):
            publish_document(requests, "release-command.json", frame)
            with patch("backend.release_mailbox.time.time", return_value=self.now):
                service(catalog, activator, requests, receipts, key)
            return read_frame(receipts / "release-receipt.json")

        action = dict(incarnation=jobs.context(), host="studio-a", key="stage", generation=0, verb="stage",
                      revision=self.new.revision, previous=self.old.revision)
        staged = ops.submit("admin", "operator", action, release_enabled=True, session=session)
        command = report()["release"]
        wrong_host = command["data"] | {"host": "studio-b"}
        self.assertIsNone(host(sign(COMMAND, wrong_host, key)))
        report(host(command))
        self.assertEqual(ops.lookup("admin", staged["id"])["reason"], "release_staged")
        ops.submit("admin", "operator", dict(incarnation=jobs.context(), host="studio-a", key="drain",
                                             generation=1, verb="drain"))
        pending = ops.submit("admin", "operator", action | dict(key="apply", generation=2, verb="apply"),
                             release_enabled=True, session=session)
        offer = report()["release"]
        verifying = host(offer)
        self.assertEqual(verifying["data"]["phase"], "verifying")
        report(verifying)
        forged = verifying["data"] | dict(phase="succeeded", confirm=True, issued=self.now, expires=self.now + 6)
        with self.assertRaisesRegex(Rejected, "release_confirmation_required"):
            report(sign(RECEIPT, forged, key))
        self.now += 31
        self.assertEqual(activator.recover()[0]["phase"], "reverted")
        report(host(offer))
        self.assertEqual(ops.lookup("admin", pending["id"])["state"], "reverted")
        self.assertEqual(self.installed, self.old.artifact)
        # The initial stage is still valid for the exact fallback and next candidate.
        second = ops.submit("admin", "operator", action | dict(key="apply-again", generation=3, verb="apply"),
                            release_enabled=True, session=session)
        verifying = host(report()["release"])
        report(verifying)
        self.adapter.ready.side_effect = lambda artifact, _: artifact == self.installed
        self.now += 1
        confirmation = report(verifying)["release"]
        self.assertTrue(confirmation["data"]["confirm"])
        report(host(confirmation))
        self.assertEqual(ops.lookup("admin", second["id"])["state"], "succeeded")
        self.assertEqual(self.installed, self.new.artifact)
