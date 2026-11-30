"""Native sandbox runtime bound to a local verified artifact manifest."""

import base64
from contextlib import contextmanager
import fcntl
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
import subprocess

from backend.code_service import PAGE
from backend.enrollment import Rejected, private_path
from backend.job_ledger import encoded
from backend.sandbox_broker import run_guest
from backend.sandbox_journal import LaunchJournal


class SandboxRuntime:
    def __init__(self, configuration, state):
        configuration = Path(configuration)
        private_path(configuration)
        with configuration.open("rb") as stream:
            document = json.loads(stream.read(8193))
        if document.keys() != {"binary", "kernel", "guest", "digests"} or document["digests"].keys() != {
                "binary", "kernel", "guest"}:
            raise ValueError("Invalid sandbox runtime configuration")
        self.paths = {name: Path(document[name]) for name in ("binary", "kernel", "guest")}
        if not all(path.is_absolute() for path in self.paths.values()):
            raise ValueError("Sandbox artifacts require absolute local paths")
        self.digests = document["digests"]
        self.revision = sha256(encoded(self.digests).encode()).hexdigest()
        self.journal = LaunchJournal(state)
        self.verify()

    def verify(self):
        for name, path in self.paths.items():
            if not path.is_file() or path.is_symlink():
                raise Rejected("sandbox_artifact_changed", 409)
            with path.open("rb") as data:
                if file_digest(data, "sha256").hexdigest() != self.digests[name]:
                    raise Rejected("sandbox_artifact_changed", 409)
        subprocess.run(["/usr/bin/codesign", "--verify", "--strict", self.paths["binary"]],
                       capture_output=True, check=True, timeout=10)

    def quiescent(self):
        return not self.journal.uncertain()

    @contextmanager
    def lifetime_lock(self):
        path = self.journal.directory / "sandbox.lock"
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        try:
            private_path(path)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            # The exec adapter uses descriptor 3 for the completion stream.
            elevated = fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 10)
            try:
                yield elevated
            finally:
                os.close(elevated)
        finally:
            os.close(fd)

    def reconcile(self):
        # A live launcher retains this lock across the worker process lifetime.
        # A dead launcher has released its associated Virtualization.framework VM.
        with self.lifetime_lock():
            for operation, incarnation, generation in self.journal.unresolved():
                for run in self.journal.directory.glob(f"fios-sandbox-{operation}-*"):
                    private_path(run, directory=True)
                    media = run / "inputs.raw"
                    if media.exists():
                        private_path(media)
                        media.unlink()
                    run.rmdir()
                self.journal.record_disposal(operation, incarnation, generation, absent=True)

    def execute(self, offer, grant, transfer, cancelled):
        if offer["sandbox"]["artifact"] != self.revision:
            raise Rejected("sandbox_artifact_changed", 409)
        intent = fetch_input(grant, transfer)
        self.verify()
        if cancelled():
            raise Rejected("fenced", 409)
        journal_key = (grant["job"], offer["sandbox"]["incarnation"], grant["generation"])
        with self.lifetime_lock() as lock:
            if not self.journal.reserve(*journal_key):
                raise Rejected("sandbox_already_claimed", 409)
            state, console = run_guest(self.paths["binary"], self.paths["kernel"], self.paths["guest"],
                                       intent, cancelled=cancelled, directory=self.journal.directory, lock_fd=lock)
            # The broker waited for the launcher and disposed of its disk.
            self.journal.record_disposal(*journal_key, absent=True)
        if cancelled() or state == "cancelled":
            raise Rejected("fenced", 409)
        return state, console


def fetch_input(grant, transfer):
    data = bytearray()
    expected = None
    cursor = 0
    while cursor is not None:
        page = transfer("sandbox-input", {**grant, "cursor": cursor})
        part = base64.b64decode(page["data"], validate=True)
        cursor = page["cursor"]
        data.extend(part)
        if (not 0 < len(part) <= PAGE or len(data) > 220 * 1024
                or (cursor is not None and cursor != len(data))
                or (expected is not None and page["digest"] != expected)):
            raise Rejected("invalid_sandbox_payload")
        expected = page["digest"]
    if sha256(data).hexdigest() != expected:
        raise Rejected("invalid_sandbox_payload")
    intent = json.loads(data)
    if (intent.get("operation"), intent.get("generation")) != (grant["job"], grant["generation"]):
        raise Rejected("fenced", 409)
    return intent
