"""Exercise the pinned search service against one isolated upstream response."""

from http.client import HTTPConnection
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import time

from backend.conversations import ConversationStore
from backend.job_ledger import JobLedger
from backend.orbstack_recovery import HostSupervisor, RecoveryBudget
from backend.web_search import SearxProvider

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = """
import runpy
from pathlib import Path

from http.client import HTTPSConnection

def replay(self):
    raise AssertionError("The fixture must not dial a real upstream")

HTTPSConnection.connect = replay
module = runpy.run_path("/app/gateway.py")
namespace = module["Upstream"].do_GET.__globals__
original = namespace["relay"]

def relay(connection, method, path, body=None, headers=None):
    if type(connection) is namespace["PublicConnection"]:
        assert path == "/api/v1/search/?s=Public+fixture"
        print("fixture request", flush=True)
        return b'[{"url":"https://example.org/result","title":[{"value":"Public source"}],"extract":[{"value":"A public excerpt."}]}]'
    return original(connection, method, path, body, headers)

namespace["relay"] = relay
with namespace["HTTPServer"](("", 8749), namespace["Upstream"]) as upstream:
    with namespace["HTTPServer"](("", 8748), namespace["Control"]) as control:
        control.token = b"Bearer " + Path("/run/fios/search.key").read_bytes().hex().encode()
        namespace["threading"].Thread(target=upstream.serve_forever, daemon=True).start()
        control.serve_forever()
"""


def run():
    with TemporaryDirectory(prefix="fios-search-container-") as directory:
        root = Path(directory)
        key, wrapper, override = (root / name for name in ("key", "wrapper.py", "compose.json"))
        token = secrets.token_bytes(32)
        key.write_bytes(token)
        key.chmod(0o600)
        wrapper.write_text(FIXTURE)
        override.write_text(json.dumps({
            "services": {"search": {"logging": {"driver": "local"}}, "search-gateway": {"command": ["python", "-I", "-B", "/app/fixture.py"],
                                            "volumes": [f"{wrapper}:/app/fixture.py:ro"]}},
        }))
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        env = {**os.environ, "FIOS_SEARCH_GATEWAY_KEY_FILE": str(key),
               "FIOS_SEARCH_GATEWAY_PORT": str(port), "FIOS_SEARCH_GATEWAY_UID": str(os.getuid()),
               "FIOS_SEARCH_GATEWAY_GID": str(os.getgid())}
        compose = ["docker", "--context", "orbstack", "compose", "-p", "fios-search-" + secrets.token_hex(5),
                   "-f", str(ROOT / "compose.search.yaml"), "-f", str(override)]

        def command(*args):
            return subprocess.run([*compose, *args], env=env, check=True, timeout=90,
                                  capture_output=True, text=True).stdout

        try:
            command("up", "-d")
            # Ask the pinned engine locally for readiness. This endpoint does
            # not exercise any engines or consume the single fixture request.
            ready = ("import urllib.request; "
                     "urllib.request.urlopen('http://127.0.0.1:8080/healthz',timeout=1).read()")
            for _ in range(30):
                try:
                    command("exec", "-T", "search", "python", "-c", ready)
                    break
                except subprocess.CalledProcessError:
                    time.sleep(0.25)
            else:
                raise RuntimeError("Pinned SearXNG never became ready")
            with_connection = HTTPConnection("127.0.0.1", port, timeout=2)
            try:
                with_connection.request("POST", "/search")
                with with_connection.getresponse() as response:
                    assert response.status == 403
            finally:
                with_connection.close()
            evidence = SearxProvider(port, "mwmbl", secret=token.hex()).search("Public fixture")
            assert [(item["url"], item["excerpt"]) for item in evidence] == [
                ("https://example.org/result", "A public excerpt.")]
            assert command("logs", "search-gateway").count("fixture request") == 1
            print("Pinned SearXNG returned one citation from one isolated request.")
            verify_recovery(root, port, command, env)
        except Exception:
            print(command("ps", "--all"))
            print(command("logs", "search-gateway", "search"))
            raise
        finally:
            command("down", "--volumes")


def verify_recovery(root, port, compose, env):
    ledger_path = root / "jobs.sqlite"
    JobLedger.initialize(ledger_path)
    store = ConversationStore(JobLedger(ledger_path), b"x" * 32)
    config = root / "resolved.json"
    config.write_text(compose("config", "--format", "json"))
    # Exercise the real Compose action without giving the test controller an
    # opportunity to restart the running OrbStack engine.
    docker = "docker"

    def execute(*arguments, timeout):
        return subprocess.run(arguments, env=env, timeout=timeout, capture_output=True).returncode

    recovery = SimpleNamespace(check=lambda: "ready", command=execute, docker=docker)
    supervisor = HostSupervisor(recovery, RecoveryBudget(root / "recovery.sqlite", "fixture"),
                                search=config, search_ledger=ledger_path, search_port=port)
    assert supervisor.check()["search"] == "stopped"
    with store.transaction() as db:
        db.execute("INSERT INTO search_qualifications VALUES (?,?,?,?,?,?,?)",
                   ("profile", store.jobs.incarnation(db), "provider", "workflow", "policy", "trial", "report"))
    assert supervisor.check()["search"] == "ready"
    compose("stop", "search")
    assert supervisor.check()["search"] == "recovering"
    for _ in range(20):
        if supervisor.ready("search", port):
            break
        time.sleep(0.25)
    else:
        raise AssertionError("The recovered search engine did not become ready")
    with store.transaction() as db:
        db.execute("DELETE FROM search_qualifications")
    compose("stop", "search")
    assert supervisor.check()["search"] == "stopped"
    assert not supervisor.ready("search", port)
    print("OrbStack search recovery restarted its dependency and respected disabled state.")


if __name__ == "__main__":
    run()
