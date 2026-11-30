import json
import unittest

from backend.sandbox_broker import settle


class CompletionTests(unittest.TestCase):
    def frame(self, **updates):
        return json.dumps(dict({
            "version": 1, "operation": "run", "generation": 2,
            "exit": "completed", "tests": 1, "failures": 0,
        }, **updates)).encode() + b"\n"

    def test_valid_supervisor_results(self):
        for updates, expected in [
            ({}, "passed"),
            ({"failures": 1}, "tests_failed"),
            ({"tests": 0}, "no_tests"),
            ({"exit": "runner_error"}, "infrastructure_failed"),
            ({"exit": "deadline", "tests": 0}, "timed_out"),
            ({"exit": "deadline"}, "infrastructure_failed"),
        ]:
            with self.subTest(updates=updates):
                self.assertEqual(settle(self.frame(**updates), "run", 2, "running"), expected)

    def test_absent_invalid_and_duplicate_frames_fail_closed(self):
        for frame in (b"", b"passed\n", self.frame()[:-1], self.frame() * 2,
                      self.frame(generation=1), self.frame(generation=True),
                      self.frame(operation="other"), self.frame(failures=2),
                      self.frame(tests=True), self.frame(extra=""), b"x" * 4097):
            with self.subTest(frame=frame[:40]):
                self.assertEqual(settle(frame, "run", 2, "running"), "infrastructure_failed")

    def test_late_results_cannot_change_a_terminal_state(self):
        for state in ("timed_out", "cancelled", "stale"):
            self.assertEqual(settle(self.frame(), "run", 2, state), state)


class ConsoleTests(unittest.TestCase):
    def test_combined_console_limit_and_safe_text(self):
        from backend.sandbox_broker import Console

        console = Console()
        console.append(b"\x1b[31mFailed\x1b[0m\r\nAuthorization: Bearer dummy-token\n")
        console.append(b"A" * (16 * 1024))
        console.append(b"end marker")
        text = console.text()
        self.assertTrue(text.startswith("Failed\nAuthorization: [redacted]\n"))
        self.assertTrue(text.endswith("\n[output truncated]"))
        self.assertNotIn("dummy-token", text)
        self.assertNotIn("end marker", text)
        self.assertLessEqual(len(text.encode()), 16 * 1024)

    def test_multibyte_output_at_cap_remains_valid(self):
        from backend.sandbox_broker import Console

        console = Console()
        console.append(("✓" * 8000).encode())
        text = console.text()
        self.assertTrue(text.endswith("[output truncated]"))
        self.assertNotIn("\ufffd", text)
        self.assertLessEqual(len(text.encode()), 16 * 1024)


class BrokerAdmissionTests(unittest.TestCase):
    def test_prelaunch_cancellation_has_no_spawn(self):
        from unittest.mock import patch
        from backend.sandbox_broker import run_guest

        intent = dict(operation="cancel", generation=1, language="python",
                      source="value = 2", test="assert 2 == 2")
        with patch("backend.sandbox_broker.subprocess.Popen") as spawn:
            self.assertEqual(run_guest("vm", "kernel", "guest", intent, cancelled=lambda: True),
                             ("cancelled", ""))
            spawn.assert_not_called()
            with self.assertRaisesRegex(ValueError, "invalid sandbox intent"):
                run_guest("vm", "kernel", "guest", dict(intent, command="/bin/sh"))
            spawn.assert_not_called()


class LaunchJournalTests(unittest.TestCase):
    def test_reopened_journal_fences_replay_until_absence_is_recorded(self):
        from tempfile import TemporaryDirectory
        from backend.sandbox_journal import LaunchJournal
        from backend.enrollment import Rejected

        with TemporaryDirectory() as stage:
            operation, incarnation = "a" * 32, "b" * 32
            self.assertTrue(LaunchJournal(stage).reserve(operation, incarnation, 1))
            journal = LaunchJournal(stage)
            self.assertFalse(journal.reserve(operation, incarnation, 1))
            with self.assertRaisesRegex(Rejected, "sandbox_claim_changed"):
                journal.reserve(operation, incarnation, 2)
            self.assertEqual(journal.uncertain(), [operation])
            self.assertFalse(journal.record_disposal(operation, incarnation, 1, absent=False))
            self.assertEqual(journal.uncertain(), [operation])
            self.assertTrue(journal.record_disposal(operation, incarnation, 1, absent=True))
            self.assertEqual(journal.uncertain(), [])
            self.assertFalse(journal.reserve(operation, incarnation, 1))
