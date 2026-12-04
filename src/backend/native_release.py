"""Fixed launchd service roles for signed native release trees."""

import argparse
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time

from .enrollment import Rejected, elapsed
from .release_activator import DIGEST, HOSTS, NativeTreeAdapter

MODULES = {
    "native-controller": ("local.fios.enrollment", "backend.enroll"),
    "native-worker": ("local.fios.worker", "backend.host_agent"),
    "native-supervisor": ("local.fios.supervisor", "backend.host_agent"),
}
LAUNCHCTL = "/bin/launchctl"


def selected(root, component):
    # Both the immutable tree and the role pointer live outside a managed tree.
    active = root / "active" / component
    target = os.readlink(active)
    match = re.fullmatch(r"\.\./artifacts/([a-f0-9]{64})", target)
    if not match:
        raise Rejected("active_release_invalid", 409)
    artifacts = root / "artifacts"
    tree = artifacts / match[1]
    for directory in (root, active.parent, artifacts, tree):
        mode = directory.lstat().st_mode
        if not stat.S_ISDIR(mode) or mode & 0o022:
            raise Rejected("active_release_invalid", 409)
    return tree, match[1]


class LaunchdAdapter(NativeTreeAdapter):
    def __init__(self, catalog, component, domain):
        if component not in (*MODULES, "mlx-runtime") or not re.fullmatch(r"(system|gui/[0-9]{1,10})", domain):
            raise ValueError("Expected a known native release role and launchd domain")
        if component == "native-supervisor" and domain == "system":
            raise ValueError("The OrbStack supervisor requires the owner's login domain")
        self.component = component
        self.domain = domain
        owner = "native-worker" if component == "mlx-runtime" else component
        self.service = domain + "/" + MODULES[owner][0]
        self.attestation = catalog.directory / "readiness" / owner / "process.json"
        if not self.attestation.parent.is_dir():
            raise ValueError("Configure the native service's readiness directory")
        super().__init__(catalog, component, self.restart_service, self.verify_readiness)

    def verify(self, artifact, *, remaining=60):
        if self.domain == "system" and os.geteuid() != 0:
            raise Rejected("native_activator_authority_required", 403)
        root = super().verify(artifact, remaining=remaining)
        if self.component == "mlx-runtime":
            python = root / "bin" / "python3"
            if not python.is_file() or not os.access(python, os.X_OK):
                raise Rejected("native_runtime_unavailable", 409)
        else:
            _, module = MODULES[self.component]
            source = root / "src" / Path(*module.split(".")).with_suffix(".py")
            if not source.is_file():
                raise Rejected("native_release_entry_missing", 409)
        return root

    def restart_service(self, _artifact, remaining):
        self.attestation.unlink(missing_ok=True)
        subprocess.run([LAUNCHCTL, "kickstart", "-k", self.service], stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=min(8, remaining))

    def verify_readiness(self, artifact, remaining):
        # MLX/VLM workers may spend tens of seconds loading a resident model
        # before publishing their readiness attestation. The signed release
        # manifest already bounds the total activation health window; use a
        # bounded slice of that window here instead of failing at 10 seconds.
        deadline = elapsed() + min(remaining, 90)
        while elapsed() < deadline:
            try:
                state = subprocess.run([LAUNCHCTL, "print", self.service], text=True, capture_output=True,
                                       check=True, timeout=min(2, max(0, deadline - elapsed()))).stdout
                pid = re.search(r"^\s*pid = (\d+)$", state, re.M)
                record = self.readiness()
                if pid and record and record.get("pid") == int(pid[1]):
                    key = "runtime" if self.component == "mlx-runtime" else "artifact"
                    if record.get(key) == artifact:
                        return True
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
            time.sleep(0.1)
        return False

    def readiness(self):
        fd = os.open(self.attestation, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return None
            size = stream.read(2049)
        if len(size) <= 2048:
            result = json.loads(size)
            sampled = result.get("sampled_at") if isinstance(result, dict) else None
            if type(sampled) is int and 0 <= time.time() - sampled <= 10:
                return result
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--host", required=True)
    parser.add_argument("--component", choices=MODULES, required=True)
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.host not in HOSTS[args.component]:
        parser.error("This native role does not run on the configured host")
    root = args.root.absolute()
    tree, artifact = selected(root, args.component)
    _, module = MODULES[args.component]
    python = sys.executable
    environment = dict(os.environ, PYTHONPATH=str(tree / "src"), PYTHONDONTWRITEBYTECODE="1",
                       FIOS_ACTIVE_ARTIFACT=artifact,
                       FIOS_NATIVE_READY=str(root / "readiness" / args.component / "process.json"))
    rest = args.arguments[1:] if args.arguments[:1] == ["--"] else args.arguments
    if args.component == "native-worker":
        runtime = root / "active" / "mlx-runtime"
        if runtime.is_symlink():
            package, revision = selected(root, "mlx-runtime")
            python = str(package / "bin" / "python3")
            environment["FIOS_ACTIVE_MLX"] = revision
    os.execve(python, [python, "-B", "-P", "-s", "-m", module, *rest], environment)


if __name__ == "__main__":
    main()
