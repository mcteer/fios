"""Exercise the candidate guest and signed launcher on the Mini with ordinary tests."""

import argparse
import json
from hashlib import file_digest
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic

from backend.sandbox_broker import run_guest

ROOT = Path(__file__).resolve().parents[2]
KERNEL = "fb2cfb79eb1ae19447a85d75682d7fa5cfec97e24beb2609a492b806e8072c8d"
CASES = {
    "python": (
        "def value(): return 2\n",
        "import unittest\nfrom source import value\nclass Test(unittest.TestCase):\n"
        "    def test_value(self):\n        print('success record')\n        self.assertEqual(value(), EXPECTED)\n",
        "# No tests in this input.\n",
    ),
    "javascript": (
        "exports.value = () => 2;\n",
        "const assert = require('node:assert/strict');\nconst {test} = require('node:test');\n"
        "const {value} = require('./source.cjs');\ntest('value', () => { console.log('success record'); "
        "assert.equal(value(), EXPECTED); });\n",
        "// No tests in this input.\n",
    ),
}


CONTAINMENT_TEST = """import os
import resource
from pathlib import Path
import unittest

class Containment(unittest.TestCase):
    def test_fixed_guest_boundary(self):
        self.assertEqual(os.getuid(), 65532)
        self.assertEqual(os.cpu_count(), 1)
        memory = int(Path('/proc/meminfo').read_text().splitlines()[0].split()[1])
        self.assertLessEqual(memory, 512 * 1024)
        self.assertEqual({p.name for p in Path('/sys/class/net').iterdir()}, {'lo'})
        self.assertFalse(os.access('/dev/vdb', os.R_OK))
        self.assertFalse(os.access('/tmp/inputs/source.py', os.W_OK))
        self.assertFalse(os.access('/opt/fios/supervisor.py', os.W_OK))
        ports = list(Path('/dev').glob('vport*'))
        self.assertGreaterEqual(len(ports), 2)
        self.assertTrue(all(not os.access(port, os.W_OK) for port in ports))
        self.assertEqual(resource.getrlimit(resource.RLIMIT_NPROC), (64, 64))
        fs = os.statvfs('/tmp/work')
        self.assertLessEqual(fs.f_blocks * fs.f_frsize, 64 * 1024**2)
        Path('/tmp/work/test-output.txt').write_text('scratch works')
"""

FRESH_GUEST_TEST = """from pathlib import Path
import unittest

class FreshGuest(unittest.TestCase):
    def test_previous_scratch_is_gone(self):
        self.assertFalse(Path('/tmp/work/test-output.txt').exists())
        print('output limit fixture ' * 8192)
"""


def build(directory):
    path = directory / "launch"
    native = ROOT / "ops" / "sandbox"
    subprocess.run(["/usr/bin/xcrun", "swiftc", "-module-cache-path", directory / "modules",
                    native / "launch.swift", "-o", path], check=True, timeout=90)
    subprocess.run(["/usr/bin/codesign", "-s", "-", "--entitlements",
                    native / "virtualization.entitlements", path], check=True, timeout=10)
    subprocess.run(["/usr/bin/codesign", "--verify", "--strict", path], check=True, timeout=10)
    return path




def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=lambda value: Path(value).resolve())
    parser.add_argument("guest", type=lambda value: Path(value).resolve())
    parser.add_argument("--recovery-only", action="store_true")
    args = parser.parse_args()
    with args.kernel.open("rb") as b:
        if file_digest(b, "sha256").hexdigest() != KERNEL:
            raise ValueError("Unexpected kernel digest")
    with TemporaryDirectory(prefix="fios-011-guest-") as temp:
        directory = Path(temp)
        binary = build(directory)
        if args.recovery_only:
            from verify_code_recovery import check

            paths = {"binary": binary, "kernel": args.kernel, "guest": args.guest}
            digests = {}
            for name, path in paths.items():
                with path.open("rb") as artifact:
                    digests[name] = file_digest(artifact, "sha256").hexdigest()
            config = directory / "runtime.json"
            config.touch(mode=0o600)
            config.write_text(json.dumps({**{name: str(path) for name, path in paths.items()}, "digests": digests}))
            check(config)
            return
        for language, (source, test, empty) in CASES.items():
            outcomes = [("passed", test.replace("EXPECTED", "2")),
                        ("tests_failed", test.replace("EXPECTED", "3")), ("no_tests", empty)]
            for expected, tests in outcomes:
                intent = dict(operation=f"{language}-{expected.replace('_', '-')}", generation=1,
                              language=language, source=source, test=tests)
                state, output = run_guest(binary, args.kernel, args.guest, intent, diagnostics=True)
                if state != expected:
                    raise RuntimeError(f"{intent['operation']}: expected {expected}, got {state}. {output[:1500]}")
                if expected == "tests_failed" and "success record" not in output:
                    raise RuntimeError("The failure fixture did not emit misleading console text")
                print(f"{language} {state}", flush=True)
        intent = dict(operation="containment", generation=1, language="python",
                      source="value = 2", test=CONTAINMENT_TEST)
        state, output = run_guest(binary, args.kernel, args.guest, intent, diagnostics=True)
        if state != "passed":
            raise RuntimeError(f"containment: expected passed, got {state}. {output[:1500]}")
        print("guest read-only inputs, privilege, CPU, RAM, devices and scratch passed", flush=True)
        state, output = run_guest(binary, args.kernel, args.guest, {
            **intent, "operation": "fresh-guest", "test": FRESH_GUEST_TEST,
        })
        if state != "passed" or "[output truncated]" not in output:
            raise RuntimeError("fresh scratch or output cap check failed")
        print("guest cross-run scratch and bounded output passed", flush=True)

        waiting = ("import time, unittest\nclass Test(unittest.TestCase):\n"
                   "    def test_wait(self): time.sleep(45)\n")
        intent = dict(operation="cancel", generation=1, language="python",
                      source="value = 2", test=waiting)
        start = monotonic()
        state, _ = run_guest(binary, args.kernel, args.guest, intent,
                             cancelled=lambda: monotonic() - start >= 8)
        if state != "cancelled" or monotonic() - start > 14:
            raise RuntimeError("guest cancellation did not settle within its bound")
        print("guest cancellation passed", flush=True)
        intent["operation"] = "deadline"
        marker = b"fios-deadline-fixture-started"
        intent["test"] = ("import time, unittest\nclass Test(unittest.TestCase):\n"
                          "    def test_wait(self):\n"
                          f"        print({marker.decode()!r}, flush=True)\n"
                          "        time.sleep(45)\n")
        test_started = None
        tail = b""

        def observe(chunk):
            nonlocal test_started, tail
            if test_started is None and marker in tail + chunk:
                test_started = monotonic()
            tail = (tail + chunk)[-len(marker):]

        start = monotonic()
        state, _ = run_guest(binary, args.kernel, args.guest, intent, diagnostics=True, observe_output=observe)
        end = monotonic()
        elapsed = end - test_started if test_started is not None else 0
        if state != "timed_out" or end - start > 45 or not 29 <= elapsed <= 35:
            raise RuntimeError(f"guest deadline: {state}, {elapsed:.2f}s from test start, {end - start:.2f}s from launch")
        print(f"guest deadline passed in {elapsed:.2f}s from test start and {end - start:.2f}s from launch", flush=True)


if __name__ == "__main__":
    main()
