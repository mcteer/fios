"""Recover the local OrbStack engine from an opted-in native supervisor."""

from contextlib import closing
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import time

from .enrollment import elapsed, private_path
from .inventory import valid_sample

RECOVERY_SERVICES = ("orbstack", "management-agent", "preview", "search", "research-reader")


class RecoveryBudget:
    """Reserve an attempt durably before issuing any host command."""

    def __init__(self, path, boot, *, clock=elapsed):
        self.path = Path(path).absolute()
        self.boot, self.clock = boot, clock
        private_path(self.path.parent, directory=True)
        try:
            self.path.touch(mode=0o600, exist_ok=False)
        except FileExistsError:
            pass
        private_path(self.path)
        with closing(self.connect()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS starts(service TEXT,boot TEXT,at REAL)")
            db.execute("CREATE TABLE IF NOT EXISTS exhausted(service TEXT PRIMARY KEY)")
            db.execute("CREATE TABLE IF NOT EXISTS retry_receipts(operation TEXT PRIMARY KEY, service TEXT)")

    def connect(self):
        return sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=0.5)

    def reserve(self, service):
        now = self.clock()
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM exhausted WHERE service=?", (service,)).fetchone():
                return "exhausted"
            db.execute("DELETE FROM starts WHERE service=? AND boot=? AND at<=?",
                       (service, self.boot, now - 600))
            rows = db.execute("SELECT boot,at FROM starts WHERE service=? ORDER BY at DESC",
                              (service,)).fetchall()
            if len(rows) >= 3 or any(boot != self.boot for boot, _ in rows):
                # Across an unproven boot boundary the previous elapsed time
                # cannot authorize a fresh automatic attempt.
                db.execute("INSERT INTO exhausted VALUES (?)", (service,))
                return "exhausted"
            if rows and now - rows[0][1] < 60:
                return "cooldown"
            db.execute("INSERT INTO starts VALUES (?,?,?)", (service, self.boot, now))
            return "allowed"

    def retry(self, service, *, operation=None):
        if service not in RECOVERY_SERVICES:
            raise ValueError("Unknown recovery service")
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if operation:
                prior = db.execute("SELECT service FROM retry_receipts WHERE operation=?", (operation,)).fetchone()
                if prior:
                    if prior[0] != service:
                        raise ValueError("Retry identity is already bound to another service")
                    return
                db.execute("INSERT INTO retry_receipts VALUES (?,?)", (operation, service))
            db.execute("DELETE FROM exhausted WHERE service=?", (service,))
            db.execute("DELETE FROM starts WHERE service=?", (service,))


class OrbStackRecovery:
    def __init__(self, orb, docker, *, run=subprocess.run, clock=time.monotonic, budget=None):
        self.orb = orb
        self.docker = docker
        self.run = run
        self.clock = clock
        self.next_recovery = 0
        self.docker_failures = 0
        self.budget = budget

    def command(self, *arguments, timeout):
        try:
            return self.run(list(arguments), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, timeout=timeout).returncode
        except (OSError, subprocess.SubprocessError):
            return None

    def recover(self, *arguments, pending, unavailable):
        if self.budget:
            decision = self.budget.reserve("orbstack")
            if decision != "allowed":
                return "recovery_exhausted" if decision == "exhausted" else unavailable
        elif self.clock() < self.next_recovery:
            return unavailable
        # Allocate the cooldown before attempting recovery, even if the command times out.
        self.next_recovery = self.clock() + 60
        return pending if self.command(self.orb, *arguments, timeout=12) == 0 else "recovery_failed"

    def check(self):
        status = self.command(self.orb, "status", timeout=3)
        if status != 0:
            self.docker_failures = 0
            if status == 1:
                return self.recover("start", pending="starting", unavailable="stopped")
            return "starting" if status == 2 else "unknown"
        if self.command(self.docker, "--context", "orbstack", "info", "--format",
                        "{{.ServerVersion}}", timeout=3) == 0:
            self.docker_failures = 0
            return "ready"
        self.docker_failures += 1
        if self.docker_failures < 2:
            return "docker_unavailable"
        return self.recover("restart", "docker", pending="restarting_docker",
                            unavailable="docker_unavailable")


class HostSupervisor:
    """Check host-local dependencies in their fixed startup order."""

    def __init__(self, recovery, budget, *, management=None, preview=None, probe=None, management_release=None,
                 node="fios-core", management_port=8745, search=None, search_ledger=None, search_port=8748,
                 research_reader=None, research_port=8751):
        self.recovery, self.budget = recovery, budget
        self.node = node
        self.search_ledger = Path(search_ledger).absolute() if search_ledger else None
        if (search or research_reader) and (node != "fios-core" or self.search_ledger is None):
            raise ValueError("Search recovery requires the Mini search ledger")
        if self.search_ledger:
            private_path(self.search_ledger)
        self.management_release = Path(management_release).absolute() if management_release else None
        if self.management_release:
            private_path(self.management_release, directory=True)
        self.services = tuple((name, Path(path).absolute(), unit, port)
                              for name, path, unit, port in (
                                  ("management-agent", management, "agent", management_port),
                                  ("preview", preview, "core", 8741),
                                  ("search", search, "search search-gateway", search_port),
                                  ("research-reader", research_reader, "research-reader", research_port),
                              ) if path is not None)
        self.probe = probe
        for _, path, _, _ in self.services:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
                raise ValueError("Use an operator-owned, non-writable Compose configuration")

    @staticmethod
    def probe_http(port):
        return HostSupervisor.local_response(port, "/healthz") is not None

    @staticmethod
    def local_response(port, route):
        client = HTTPConnection("127.0.0.1", port, timeout=2)
        try:
            client.request("GET", route)
            with client.getresponse() as response:
                body = response.read(2049)
                return body if response.status == 200 and len(body) <= 2048 else None
        except (OSError, HTTPException):
            return None
        finally:
            client.close()

    @staticmethod
    def management_ready(node, port=8745):
        body = HostSupervisor.local_response(port, "/v1/host")
        if body is None:
            return False
        try:
            host = json.loads(body)["host"]
            sample = host["observation"]
            now = int(time.time())
            return (host["id"] == node and host["state"] == "reporting"
                    and valid_sample(sample, node, now) and now - sample["sampled_at"] < 10)
        except (KeyError, ValueError, TypeError, RecursionError):
            return False

    def ready(self, name, port):
        if self.probe:
            return self.probe(port)
        if name == "management-agent":
            return self.management_ready(self.node, port)
        return self.probe_http(port)

    def search_enabled(self):
        try:
            with closing(sqlite3.connect(self.search_ledger.as_uri() + "?mode=ro", uri=True, timeout=0.2)) as db:
                return db.execute("""SELECT 1 FROM search_qualifications q
                                     JOIN metadata m ON q.incarnation=m.incarnation
                                     WHERE m.restoring=0 LIMIT 1""").fetchone() is not None
        except sqlite3.Error:
            return False

    def research_enabled(self):
        if not self.search_enabled():
            return False
        try:
            with closing(sqlite3.connect(self.search_ledger.as_uri() + "?mode=ro", uri=True, timeout=0.2)) as db:
                return db.execute("""SELECT 1 FROM research_qualification q
                                     JOIN metadata m ON q.incarnation=m.incarnation
                                     WHERE m.restoring=0 LIMIT 1""").fetchone() is not None
        except sqlite3.Error:
            return False

    def check(self, *, suspended=False):
        states = {"orbstack": "maintenance" if suspended else self.recovery.check()}
        for name, path, unit, port in self.services:
            if name == "search" and not self.search_enabled():
                states[name] = "stopped"
            elif name == "research-reader" and not self.research_enabled():
                states[name] = "stopped"
            elif states["orbstack"] != "ready":
                states[name] = "dependency_unavailable"
            elif self.ready(name, port):
                states[name] = "ready"
            else:
                states[name] = self.recover_service(name, path, unit)
        return states

    def recover_service(self, name, path, unit):
        if name == "management-agent" and self.management_release:
            from .job_protocol import service_lock
            from .release_activator import ACTIVE, MANAGEMENT_OVERRIDE

            # Serialize automatic Compose recovery with a signed image switch.
            try:
                with service_lock(self.management_release):
                    journal = self.management_release / "activation.sqlite"
                    try:
                        private_path(journal)
                    except FileNotFoundError:
                        pass
                    else:
                        with closing(sqlite3.connect(journal.as_uri() + "?mode=ro", uri=True, timeout=0.5)) as db:
                            if db.execute("SELECT 1 FROM activation WHERE phase IN (?,?,?)", ACTIVE).fetchone():
                                # The release watchdog owns recovery until it
                                # proves candidate health or restores the prior
                                # version. An engine restart cannot replace it.
                                return "waiting"
                    override = self.management_release / MANAGEMENT_OVERRIDE
                    try:
                        private_path(override)
                    except FileNotFoundError:
                        return self.compose_up(name, unit, "-f", path)
                    return self.compose_up(name, unit, "-f", path, "-f", override)
            except BlockingIOError:
                return "waiting"
        return self.compose_up(name, unit, "-f", path)

    def compose_up(self, name, unit, *files):
        decision = self.budget.reserve(name)
        if decision != "allowed":
            return "recovery_exhausted" if decision == "exhausted" else "waiting"
        replacement = ("--force-recreate",) if name == "management-agent" else ()
        status = self.recovery.command(self.recovery.docker, "--context", "orbstack", "compose",
                                       *files, "up", "--detach", "--no-deps", "--no-build",
                                       "--pull", "never", *replacement, *unit.split(), timeout=12)
        return "recovering" if status == 0 else "recovery_failed"
