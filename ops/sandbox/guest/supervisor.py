"""Guest init supervisor. Submitted code runs as a separate unprivileged child."""

import json
import os
from pathlib import Path
import resource
import subprocess
import time

UID = 65532
ROOT = Path("/tmp")
INPUTS = ROOT / "inputs"
SCRATCH = ROOT / "work"
MEDIA_LIMIT = 256 * 1024
PROFILES = {
    "python": ("/usr/bin/python3", "-I", "-B", "/opt/fios/python_tests.py", "py"),
    "javascript": ("/usr/bin/node", "/opt/fios/node_tests.cjs", "cjs"),
}


def port(name):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        for entry in Path("/sys/class/virtio-ports").glob("vport*"):
            if (entry / "name").read_text().strip() == name:
                return Path("/dev") / entry.name
        time.sleep(0.05)
    raise RuntimeError("missing virtio port")


def read_intent():
    with open("/dev/vdb", "rb") as media:
        size = int.from_bytes(media.read(4), "big")
        if not 0 < size <= MEDIA_LIMIT:
            raise ValueError("invalid input media")
        raw = media.read(size)
    if len(raw) != size:
        raise ValueError("incomplete input media")
    intent = json.loads(raw)
    if intent.keys() != {"operation", "generation", "language", "source", "test"}:
        raise ValueError("invalid intent")
    if not isinstance(intent["operation"], str) or not 1 <= len(intent["operation"]) <= 64:
        raise ValueError("invalid operation")
    if type(intent["generation"]) is not int or intent["generation"] < 1:
        raise ValueError("invalid generation")
    return intent


def stage(intent, extension):
    INPUTS.mkdir(mode=0o755)
    SCRATCH.mkdir(mode=0o700)
    os.chown(SCRATCH, UID, UID)
    for name, field in (("source", "source"), ("test_source", "test")):
        source = intent[field].encode()
        if not 0 < len(source) <= 16_384:
            raise ValueError("invalid source length")
        path = INPUTS / f"{name}.{extension}"
        path.write_bytes(source)
        path.chmod(0o444)
    INPUTS.chmod(0o555)


def limits():
    resource.setrlimit(resource.RLIMIT_NPROC, (64, 64))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (64 << 20, 64 << 20))


def run(intent):
    *command, extension = PROFILES[intent["language"]]
    stage(intent, extension)
    read_fd, write_fd = os.pipe()
    try:
        with port("fios.output").open("wb", buffering=0) as output:
            child = subprocess.Popen(
                [*command, str(write_fd)], stdout=output, stderr=output,
                stdin=subprocess.DEVNULL, pass_fds=(write_fd,), cwd=SCRATCH,
                env={"PATH": "/usr/bin:/bin", "HOME": str(SCRATCH), "TMPDIR": str(SCRATCH)},
                user=UID, group=UID, extra_groups=[], umask=0o077, preexec_fn=limits,
            )
            os.close(write_fd)
            write_fd = None
            try:
                status = child.wait(timeout=30)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=2)
                return {"exit": "deadline", "tests": 0, "failures": 0}
        os.set_blocking(read_fd, False)
        answer = os.read(read_fd, 513)
        if len(answer) > 512:
            raise ValueError("oversized runner summary")
        counts = json.loads(answer)
        if counts.keys() != {"tests", "failures"}:
            raise ValueError("invalid runner summary")
        tests, failures = counts["tests"], counts["failures"]
        if (type(tests) is not int or type(failures) is not int
                or not 0 <= failures <= tests or status != int(failures > 0)):
            raise ValueError("inconsistent runner summary")
        return {"exit": "completed", "tests": tests, "failures": failures}
    finally:
        os.close(read_fd)
        if write_fd is not None:
            os.close(write_fd)


def main():
    try:
        intent = read_intent()
        control_path = port("fios.completion")
        control_path.chmod(0o600)
        try:
            result = run(intent)
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            result = {"exit": "runner_error", "tests": 0, "failures": 0}
        frame = dict(version=1, operation=intent["operation"], generation=intent["generation"], **result)
        with control_path.open("wb", buffering=0) as control:
            control.write(json.dumps(frame).encode() + b"\n")
    finally:
        subprocess.run(["/sbin/poweroff", "-f"], check=False)


if __name__ == "__main__":
    main()
