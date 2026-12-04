#!/usr/bin/env python3
"""Add resident Studio mode to the active launchd worker, with rollback."""
from pathlib import Path
import os
import plistlib
import subprocess
import sys
import time

if os.geteuid() != 0:
    raise SystemExit("Run this helper through sudo on the Studio host.")

plist = Path("/Library/LaunchDaemons/local.fios.worker.plist")
root = Path("/Library/Application Support/fios/native-releases")
backup = root / "local.fios.worker.before-resident.plist"
original = plist.read_bytes()
data = plistlib.loads(original)
args = data.get("ProgramArguments")
if not isinstance(args, list) or "--inference-config" not in args:
    raise SystemExit("The active worker has no configured inference profile.")
if "--resident-text" in args:
    print("Studio worker already uses the resident runtime.")
    raise SystemExit(0)

args.append("--resident-text")
temporary = plist.with_name(".local.fios.worker.resident-tmp")
if not backup.exists():
    backup.write_bytes(original)
try:
    temporary.write_bytes(plistlib.dumps(data))
    temporary.chmod(plist.stat().st_mode & 0o777)
    os.replace(temporary, plist)
    target = "system/local.fios.worker"
    # The previous failed attempt may already have removed the service.
    subprocess.run(["/bin/launchctl", "bootout", target], check=False)
    for _ in range(20):
        probe = subprocess.run(["/bin/launchctl", "print", target],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if probe.returncode != 0:
            break
        time.sleep(0.25)
    else:
        raise RuntimeError("launchd did not finish stopping the worker")
    last = None
    for _ in range(10):
        result = subprocess.run(["/bin/launchctl", "bootstrap", "system", str(plist)],
                                capture_output=True, text=True)
        if result.returncode == 0:
            break
        last = result.stderr.strip() or result.stdout.strip()
        time.sleep(0.5)
    else:
        raise RuntimeError(f"launchd bootstrap failed: {last}")
    print("Studio worker restarted with resident runtime enabled.")
except BaseException:
    temporary.unlink(missing_ok=True)
    plist.write_bytes(original)
    subprocess.run(["/bin/launchctl", "bootout", "system/local.fios.worker"], check=False)
    for _ in range(10):
        if subprocess.run(["/bin/launchctl", "print", "system/local.fios.worker"],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode != 0:
            break
        time.sleep(0.25)
    subprocess.run(["/bin/launchctl", "bootstrap", "system", str(plist)], check=False)
    raise
