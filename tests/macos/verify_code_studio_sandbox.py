"""Rehearse the pinned guest on each Studio after the Mini acceptance gate."""

import argparse
from hashlib import file_digest
from pathlib import Path
import re
import shlex
import subprocess
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
SSH = ("ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6")
NODES = ("mcteer@fios-edge-a.local", "mcteer@fios-edge-b.local")
KERNEL_DIGEST = "fb2cfb79eb1ae19447a85d75682d7fa5cfec97e24beb2609a492b806e8072c8d"


def remote(host, *args, **options):
    return subprocess.run([*SSH, host, shlex.join(map(str, args))], check=True, **options)


def qualify(host, kernel, guest, *, recovery_only=False):
    created = remote(host, "/usr/bin/mktemp", "-d", "/private/tmp/fios-011-studio.XXXXXXXX",
                     capture_output=True, text=True, timeout=15).stdout.strip()
    if not re.fullmatch(r"/private/tmp/fios-011-studio\.[A-Za-z0-9]+", created):
        raise ValueError("Unexpected Studio stage path")
    try:
        with TemporaryDirectory(prefix="fios-011-pack-") as folder:
            pack = Path(folder) / "stage.tar"
            subprocess.run(["/usr/bin/tar", "-cf", pack, "-C", ROOT,
                            "src/agent", "src/backend", "ops/sandbox",
                            "tests/macos/verify_code_sandbox.py", "tests/macos/verify_code_recovery.py",
                            "-C", kernel.parent, kernel.name, "-C", guest.parent, guest.name],
                           check=True, timeout=40)
            with pack.open("rb") as archive:
                remote(host, "/usr/bin/tar", "-xf", "-", "-C", created, stdin=archive, timeout=90)
        print(f"Studio sandbox trial on {host}", flush=True)
        remote(host, "/usr/bin/env", f"PYTHONPATH={created}/src",
               "/opt/homebrew/bin/python3.15", "-B", f"{created}/tests/macos/verify_code_sandbox.py",
               f"{created}/{kernel.name}", f"{created}/{guest.name}",
               *(("--recovery-only",) if recovery_only else ()), timeout=240)
    finally:
        remote(host, "/opt/homebrew/bin/python3.15", "-I", "-c",
               "import shutil,sys; shutil.rmtree(sys.argv[1])", created, timeout=20)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kernel", type=lambda value: Path(value).resolve())
    parser.add_argument("guest", type=lambda value: Path(value).resolve())
    parser.add_argument("--host", choices=NODES, action="append")
    parser.add_argument("--recovery-only", action="store_true")
    args = parser.parse_args()
    with args.kernel.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != KERNEL_DIGEST:
            raise ValueError("Unexpected kernel digest")
    for host in args.host or NODES:
        qualify(host, args.kernel, args.guest, recovery_only=args.recovery_only)


if __name__ == "__main__":
    main()
