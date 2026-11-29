"""Exercise reader startup, local readiness and kernel egress policy on the Mini."""

import os
from pathlib import Path
import secrets
import socket
import subprocess
import time
from types import SimpleNamespace
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from backend.conversations import ConversationStore
from backend.job_ledger import JobLedger
from backend.orbstack_recovery import HostSupervisor, RecoveryBudget

ROOT = Path(__file__).resolve().parents[2]


def run():
    with TemporaryDirectory(prefix="fios-reader-") as directory:
        credential = Path(directory) / "key"
        credential.write_bytes(secrets.token_bytes(32))
        credential.chmod(0o600)
        with socket.socket() as port:
            port.bind(("127.0.0.1", 0))
            gateway_port = port.getsockname()[1]
        env = {**os.environ, "FIOS_READER_KEY_FILE": str(credential),
               "FIOS_READER_UID": str(os.getuid()), "FIOS_READER_GID": str(os.getgid()),
               "FIOS_READER_PORT": str(gateway_port)}
        project = "fios-reader-check-" + secrets.token_hex(5)
        prefix = ["docker", "--context", "orbstack", "compose", "-p", project,
                  "-f", str(ROOT / "compose.research.yaml")]

        def command(*args):
            return subprocess.run([*prefix, *args], env=env, check=True, timeout=120,
                                  capture_output=True, text=True).stdout

        try:
            command("up", "--build", "--detach", "--wait", "--wait-timeout", "30")
            with urlopen(f"http://127.0.0.1:{gateway_port}/healthz", timeout=2) as response:
                assert response.status == 200
            status = command("exec", "-T", "research-reader", "cat", "/proc/1/status")
            assert "Uid:\t0" not in status
            for field in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb"):
                assert f"{field}:\t0000000000000000" in status
            # Start a local private listener on the reader's only permitted
            # internet port. The kernel must still reject a local connection.
            probe = """
import socket
with socket.socket() as listener:
    listener.bind(('127.0.0.1', 443))
    listener.listen()
    try:
        connection = socket.create_connection(('127.0.0.1', 443), timeout=.5)
    except TimeoutError:
        pass
    else:
        connection.close()
        raise SystemExit('private HTTPS crossed firewall')
# Resolve a Compose-local service name through the embedded Docker DNS stub.
assert socket.gethostbyname('research-reader')
"""
            command("exec", "-T", "research-reader", "python", "-I", "-B", "-c", probe)
            disabled = command("exec", "-T", "research-reader", "cat",
                               "/proc/sys/net/ipv6/conf/all/disable_ipv6")
            assert disabled.strip() == "1"
            path = Path(directory) / "jobs.sqlite"
            JobLedger.initialize(path)
            ledger = JobLedger(path)
            store = ConversationStore(ledger, b"r" * 32)
            with store.transaction() as db:
                incarnation = ledger.incarnation(db)
                db.execute("INSERT INTO research_qualification VALUES (1,?,?,?,'fixture')",
                           ("reader", "research-profile", incarnation))
                db.execute("INSERT INTO search_qualifications VALUES (?,?,?,?,?,?,?)",
                           ("ordinary-profile", incarnation, "config", "workflow", "policy", "trial", "report"))

            def supervised(docker, *arguments, timeout):
                # Target exactly this rehearsal project when recovering its service.
                return subprocess.run([docker, *arguments[:3], "-p", project, *arguments[3:]],
                                      env=env, capture_output=True, timeout=timeout).returncode

            recovery = SimpleNamespace(docker="docker", command=supervised, check=lambda: "ready")
            budget = RecoveryBudget(Path(directory) / "reader-recovery.sqlite", "fixture")
            supervisor = HostSupervisor(recovery, budget, research_reader=ROOT / "compose.research.yaml",
                                        research_port=gateway_port, search_ledger=path)
            command("stop", "research-reader")
            assert supervisor.check()["research-reader"] == "recovering"
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                if supervisor.check()["research-reader"] == "ready":
                    break
                time.sleep(0.25)
            else:
                raise RuntimeError("Reader recovery did not restore readiness")
            with store.transaction() as db:
                db.execute("DELETE FROM research_qualification")
            command("stop", "research-reader")
            assert supervisor.check()["research-reader"] == "stopped"
            print("Reader containment, readiness and recovery passed. Withdrawal kept the reader stopped.")
        except subprocess.CalledProcessError as error:
            raise SystemExit(error.stderr) from None
        finally:
            command("down", "--remove-orphans", "--rmi", "local")


if __name__ == "__main__":
    run()
