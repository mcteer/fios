"""Boot the pinned kernel before building and qualifying the sandbox guest."""

import argparse
import hashlib
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "ops" / "sandbox"
ARCHIVE = "8736c054d9223974735394f822000823baef509e1c33405ec798240fa9b6e4b5"
KERNEL = "fb2cfb79eb1ae19447a85d75682d7fa5cfec97e24beb2609a492b806e8072c8d"
MEMBER = "opt/kata/share/kata-containers/vmlinux-6.18.35-197-debug"


def verify(path, expected):
    with path.open("rb") as data:
        if hashlib.file_digest(data, "sha256").hexdigest() != expected:
            raise ValueError("Unexpected sandbox artifact digest")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    verify(args.archive, ARCHIVE)

    with TemporaryDirectory(prefix="fios-sandbox-probe-") as temp:
        work = Path(temp)
        kernel, probe = work / "kernel", work / "probe"
        with kernel.open("wb") as extracted:
            subprocess.run(["/usr/bin/tar", "-xOf", args.archive, MEMBER], stdout=extracted,
                           timeout=30, check=True)
        verify(kernel, KERNEL)
        subprocess.run(["/usr/bin/xcrun", "swiftc", "-module-cache-path", work / "modules",
                        SOURCE / "probe.swift", "-o", probe], timeout=90, check=True)
        subprocess.run(["/usr/bin/codesign", "-s", "-", "--entitlements",
                        SOURCE / "virtualization.entitlements", probe], timeout=10, check=True)
        subprocess.run(["/usr/bin/codesign", "--verify", "--strict", probe], timeout=10, check=True)
        trial = subprocess.run([probe, kernel], capture_output=True, timeout=20, check=True)
        # The virtio console comes up during boot and may miss the Linux banner.
        if b"VM started\n" not in trial.stderr or b"Kernel panic - not syncing: VFS" not in trial.stdout:
            raise RuntimeError("The guest did not reach the expected diskless boot stop")
    print("Signed probe booted the pinned kernel and stopped successfully")


if __name__ == "__main__":
    main()
