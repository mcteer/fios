"""Run an operator-approved, single-query live SearXNG qualification."""

import argparse
from http.client import HTTPConnection, HTTPException
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from backend.search_service import PUBLIC_FIXTURE


def run(report, evidence, result):
    with TemporaryDirectory(prefix="fios-search-live-") as temp:
        key = Path(temp) / "gateway.key"
        key.touch(mode=0o600)
        key.write_bytes(secrets.token_bytes(32))
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        env = {**os.environ, "FIOS_SEARCH_GATEWAY_KEY_FILE": str(key),
               "FIOS_SEARCH_GATEWAY_PORT": str(port), "FIOS_SEARCH_GATEWAY_UID": str(os.getuid()),
               "FIOS_SEARCH_GATEWAY_GID": str(os.getgid()), "FIOS_SEARCH_CANARY_PORT": str(port),
               "FIOS_SEARCH_CANARY_KEY_FILE": str(key), "FIOS_SEARCH_CANARY_REPORT": str(report),
               "FIOS_SEARCH_TRIAL_OUTPUT": str(evidence)}
        if result:
            env["FIOS_SEARCH_CANARY_RESULT"] = str(result)
        compose = ["docker", "--context", "orbstack", "compose", "-p", "fios-live-search-" + secrets.token_hex(5),
                   "-f", "compose.search.yaml"]
        try:
            subprocess.run([*compose, "up", "-d"], env=env, check=True, timeout=120)
            for _ in range(40):
                conn = HTTPConnection("127.0.0.1", port, timeout=1)
                try:
                    conn.request("GET", "/healthz")
                    with conn.getresponse() as response:
                        if response.status == 200:
                            break
                except (OSError, HTTPException):
                    pass
                finally:
                    conn.close()
                time.sleep(0.25)
            else:
                raise RuntimeError("Pinned search service did not become ready")
            subprocess.run([sys.executable, "-B", "tests/macos/verify_web_search_native.py"],
                           env=env, check=True, timeout=150)
        finally:
            subprocess.run([*compose, "down", "--volumes"], env=env, check=True, timeout=30)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--confirm-query", required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--result", type=Path, help="Write the redacted release verdict to a new file")
    args = parser.parse_args()
    if args.confirm_query != PUBLIC_FIXTURE or args.evidence.exists() or (args.result and args.result.exists()):
        parser.error("Confirm the exact public fixture and use a new evidence path")
    run(args.report, args.evidence, args.result)
