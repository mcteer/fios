"""Settlement rules for a sandbox supervisor's dedicated control stream."""

import json
import os
from pathlib import Path
import re
import selectors
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from unicodedata import category

COMPLETION_LIMIT = 4096
CONSOLE_LIMIT = 16 * 1024
TRUNCATED = b"\n[output truncated]"
FIELDS = {"version", "operation", "generation", "exit", "tests", "failures"}
ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\|$))")
CREDENTIAL = re.compile(
    r"(?im)(\b(?:authorization|(?:api[_ -]?key|password|access[_ -]?token))\s*[:=]\s*)[^\n]+"
)


class Console:
    """Retain bounded display text from a combined stdout/stderr stream."""

    def __init__(self):
        self.data = bytearray()
        self.truncated = False

    def append(self, chunk):
        room = CONSOLE_LIMIT - len(self.data)
        self.data.extend(chunk[:room])
        self.truncated |= len(chunk) > room

    def text(self):
        # Ignore an incomplete UTF-8 sequence at the byte ceiling. Normalize
        # line endings before detecting credentials and dropping controls.
        literal = self.data.decode("utf-8", errors="ignore").replace("\r\n", "\n")
        literal = ANSI.sub("", literal)
        literal = "".join(char for char in literal if char in "\n\t" or category(char) not in ("Cc", "Cf"))
        literal = CREDENTIAL.sub(r"\1[redacted]", literal)
        data = literal.encode()
        if self.truncated or len(data) > CONSOLE_LIMIT:
            return data[:CONSOLE_LIMIT - len(TRUNCATED)].decode("utf-8", errors="ignore") + TRUNCATED.decode()
        return literal


def unique_fields(items):
    frame = dict(items)
    if len(frame) != len(items):
        raise ValueError("duplicate completion field")
    return frame


def settle(control, operation, generation, state):
    """Translate a complete control stream after EOF, under the active lease.

    The broker must supply the supervisor-only channel, never the console stream.
    Disposal is independently required before releasing the reservation.
    """
    if state != "running":
        return state
    if len(control) > COMPLETION_LIMIT or control.count(b"\n") != 1 or not control.endswith(b"\n"):
        return "infrastructure_failed"
    try:
        frame = json.loads(control[:-1].decode("utf-8"), object_pairs_hook=unique_fields)
    except (ValueError, RecursionError):
        return "infrastructure_failed"
    if not isinstance(frame, dict) or frame.keys() != FIELDS:
        return "infrastructure_failed"
    if (type(frame["version"]) is not int or frame["version"] != 1
            or type(frame["generation"]) is not int or frame["generation"] != generation
            or frame["operation"] != operation):
        return "infrastructure_failed"
    tests, failures = frame["tests"], frame["failures"]
    if type(tests) is not int or type(failures) is not int or not 0 <= failures <= tests:
        return "infrastructure_failed"
    if frame["exit"] == "deadline" and tests == failures == 0:
        return "timed_out"
    if frame["exit"] != "completed":
        return "infrastructure_failed"
    if failures:
        return "tests_failed"
    return "passed" if tests else "no_tests"


def run_guest(binary, kernel, guest, intent, *, cancelled=lambda: False, diagnostics=False,
              directory=None, lock_fd=None, observe_output=None):
    """Run one VM after the worker grants and verifies these three pinned artifacts.

    Each run owns its input disk and process. The caller must still confirm
    the VM inventory before releasing the native scheduler reservation.
    """
    if not isinstance(intent, dict) or intent.keys() != {"operation", "generation", "language", "source", "test"}:
        raise ValueError("invalid sandbox intent")
    if (not isinstance(intent["operation"], str)
            or not re.fullmatch(r"[a-zA-Z0-9-]{1,64}", intent["operation"])
            or type(intent["generation"]) is not int or intent["generation"] < 1
            or intent["language"] not in ("python", "javascript")
            or any(not isinstance(intent[name], str) or not 0 < len(intent[name].encode()) <= 16_384
                   for name in ("source", "test"))):
        raise ValueError("invalid sandbox intent")
    if cancelled():
        return "cancelled", ""
    with TemporaryDirectory(prefix=f"fios-sandbox-{intent['operation']}-", dir=directory) as run:
        return _run_guest(binary, kernel, guest, Path(run) / "inputs.raw", intent,
                          cancelled, diagnostics, lock_fd, observe_output)


def _run_guest(binary, kernel, guest, media, intent, cancelled, diagnostics, lock_fd, observe_output):
    body = json.dumps(intent).encode()
    with media.open("wb") as handle:
        os.fchmod(handle.fileno(), 0o600)
        handle.write(len(body).to_bytes(4, "big") + body)
        handle.truncate((handle.tell() + 511) // 512 * 512)
    read_fd, write_fd = os.pipe()
    child = None
    try:
        # Map the dedicated descriptor in a fresh process before the signed launcher opens it.
        # The signed launcher inherits the lifetime lock so a replacement
        # worker cannot confirm disposal while the old launcher is alive.
        inherited = (write_fd,) if lock_fd is None else (write_fd, lock_fd)
        child = subprocess.Popen([sys.executable, "-I", "-B", "-c",
                                  "import os,sys; w=int(sys.argv[1]); os.dup2(w,3); "
                                  "os.close(w) if w != 3 else None; os.execv(sys.argv[2],sys.argv[2:])",
                                  str(write_fd), binary, kernel, guest, media],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 pass_fds=inherited, env={"PATH": "/usr/bin:/bin"})
    finally:
        os.close(write_fd)
        if child is None:
            os.close(read_fd)
    control, diagnostic = bytearray(), bytearray()
    output = Console()
    try:
        with os.fdopen(read_fd, "rb", buffering=0) as stream, selectors.DefaultSelector() as selector:
            for entry, kind in ((child.stdout, "output"), (child.stderr, "diagnostic"), (stream, "control")):
                selector.register(entry, selectors.EVENT_READ, kind)
            deadline = time.monotonic() + 70
            while selector.get_map():
                remaining = deadline - time.monotonic()
                if cancelled():
                    return "cancelled", ""
                if remaining <= 0:
                    return "timed_out", ""
                for entry, _ in selector.select(min(remaining, 0.25)):
                    chunk = os.read(entry.fd, 4096)
                    if not chunk:
                        selector.unregister(entry.fileobj)
                    elif entry.data == "control":
                        room = COMPLETION_LIMIT + 1 - len(control)
                        control.extend(chunk[:room])
                    elif entry.data == "output":
                        output.append(chunk)
                        if observe_output is not None:
                            observe_output(chunk)
                    elif diagnostics:
                        diagnostic.extend(chunk)
                        del diagnostic[:-16_384]
        status = child.wait(timeout=max(0.1, deadline - time.monotonic()))
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=6)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)
        child.stdout.close()
        child.stderr.close()
    if status:
        if status == 124:
            return "timed_out", ""
        if diagnostics:
            trail = diagnostic.decode("utf-8", errors="replace").splitlines()[-22:]
            raise RuntimeError(f"launcher failed with {status}: " + "\n".join(trail))
        return "infrastructure_failed", ""
    return settle(control, intent["operation"], intent["generation"], "running"), output.text()
