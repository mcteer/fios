"""Rehearse broker-process loss with one harmless guest and private state."""

import argparse
import base64
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from agent.sandbox_runtime import SandboxRuntime
from backend.code_service import PAGE

OPERATION = "a" * 32
INCARNATION = "b" * 32
BODY = {
    "operation": OPERATION, "generation": 1, "language": "python", "source": "value = 2",
    "test": "import time, unittest\nclass Test(unittest.TestCase):\n"
            "    def test_slow(self): time.sleep(40)\n",
}


def run(config, directory):
    native = SandboxRuntime(config, directory)
    body = json.dumps(BODY).encode()

    def transfer(_operation, frame):
        offset = frame["cursor"]
        end = min(offset + PAGE, len(body))
        return {"data": base64.b64encode(body[offset:end]).decode(), "cursor": end if end < len(body) else None,
                "digest": sha256(body).hexdigest()}

    offer = {"sandbox": {"artifact": native.revision, "incarnation": INCARNATION}}
    native.execute(offer, {"job": OPERATION, "generation": 1}, transfer, lambda: False)


def launcher_for(binary, parent):
    lines = subprocess.check_output(["/bin/ps", "-axo", "pid=,ppid=,comm="], text=True).splitlines()
    for line in lines:
        pid, ppid, path = line.split(None, 2)
        if int(ppid) == parent and path == str(binary):
            return int(pid)
    return None


def check(config):
    with TemporaryDirectory(prefix="fios-sandbox-recovery-") as folder:
        state = Path(folder)
        runtime = SandboxRuntime(config, state)
        with subprocess.Popen([sys.executable, "-B", str(Path(__file__).resolve()),
                               str(config), "--child-state", str(state)]) as worker:
            try:
                deadline = time.monotonic() + 15
                launcher = None
                while worker.poll() is None and time.monotonic() < deadline:
                    launcher = launcher_for(runtime.paths["binary"], worker.pid)
                    if launcher and runtime.journal.uncertain() == [OPERATION]:
                        break
                    time.sleep(0.05)
                if not launcher:
                    raise RuntimeError("No running launcher owned by the recovery fixture")
                try:
                    runtime.reconcile()
                except BlockingIOError:
                    pass
                else:
                    raise RuntimeError("Live launcher was incorrectly marked cleaned")
                worker.kill()
                worker.wait(timeout=5)
                deadline = time.monotonic() + 12
                while True:
                    try:
                        runtime.reconcile()
                    except BlockingIOError:
                        if time.monotonic() >= deadline:
                            raise RuntimeError("Orphan launcher did not release its lifetime lock")
                        time.sleep(0.1)
                    else:
                        break
                if runtime.journal.uncertain() or list(state.glob("fios-sandbox-*")):
                    raise RuntimeError("Orphan VM media or uncertain journal entry remains")
                if runtime.journal.reserve(OPERATION, INCARNATION, 1):
                    raise RuntimeError("A lost operation was allowed to launch again")
            finally:
                if worker.poll() is None:
                    worker.terminate()
                    worker.wait(timeout=10)
    print("Broker loss stopped the launcher, removed its disk and fenced replay")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path)
    parser.add_argument("--child-state", type=Path)
    args = parser.parse_args()
    if args.child_state:
        run(args.config, args.child_state)
    else:
        check(args.config)
