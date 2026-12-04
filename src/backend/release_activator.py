"""Verify signed releases and persist host-owned activation and rollback state."""

from contextlib import closing, nullcontext
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
from tempfile import NamedTemporaryFile, TemporaryDirectory
import time

from .enrollment import Rejected, STUDIOS, elapsed, private_path
from .heartbeat import json_object
from .job_ledger import identifier, integer, encoded
from .job_protocol import service_lock

DIGEST = re.compile(r"[a-f0-9]{64}")
HOSTS = {
    "management-agent": ("fios-core", *STUDIOS),
    "native-supervisor": ("fios-core", *STUDIOS),
    "native-controller": ("fios-core",),
    "native-worker": ("fios-core", *STUDIOS),
    "mlx-runtime": ("fios-core", *STUDIOS),
}
ACTIVE = ("switching", "verifying", "reverting")
MAX_ARTIFACT = 16 * 1024**3
MANAGEMENT_OVERRIDE = "management-image.json"
WATCHDOG_LOCK = "watchdog.lock"


@dataclass(frozen=True)
class Release:
    revision: str
    component: str
    host: str
    artifact: str
    predecessor: str
    health_seconds: int


def verify_manifest(body, signature, public_key, key_digest, *, host, architecture, state_schema):
    if not 0 < len(body) <= 16_384 or not 0 < len(signature) <= 1024:
        raise Rejected("invalid_release")
    key = Path(public_key)
    if key.is_symlink() or not key.is_file():
        raise Rejected("release_key_unavailable", 503)
    with key.open("rb") as stream:
        trusted = stream.read(8193)
    if len(trusted) > 8192 or sha256(trusted).hexdigest() != key_digest:
        raise Rejected("release_key_changed", 403)
    with TemporaryDirectory(prefix="fios-release-signature-") as directory:
        root = Path(directory)
        data, sig, pub = (root / name for name in ("manifest", "signature", "public.pem"))
        data.write_bytes(body)
        sig.write_bytes(signature)
        pub.write_bytes(trusted)
        result = subprocess.run(["/usr/bin/openssl", "dgst", "-sha256", "-verify", pub,
                                 "-signature", sig, data], stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        if result.returncode:
            raise Rejected("invalid_signature", 403)
    manifest = json_object(body)
    keys = {"version", "component", "host", "architecture", "state_schema", "artifact",
            "predecessor", "health_seconds"}
    if (manifest.keys() != keys or type(manifest["version"]) is not int or manifest["version"] != 1
            or manifest["host"] != host or manifest["architecture"] != architecture
            or type(manifest["state_schema"]) is not int or manifest["state_schema"] != state_schema
            or not isinstance(manifest["component"], str) or host not in HOSTS.get(manifest["component"], ())
            or any(not isinstance(manifest[name], str) or not DIGEST.fullmatch(manifest[name])
                   for name in ("artifact", "predecessor"))):
        raise Rejected("incompatible_release", 409)
    health = integer(manifest["health_seconds"], 1, 180)
    return Release(sha256(body).hexdigest(), manifest["component"], host,
                   manifest["artifact"], manifest["predecessor"], health)


def digest_tree(root, *, deadline=None):
    """Hash a bounded unpacked tree with only regular files and directories."""
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise Rejected("unsafe_artifact", 409)
    files = {}
    size = 0
    seen = 0
    for path in root.rglob("*"):
        seen += 1
        info = path.lstat()
        if seen > 50_000 or info.st_mode & (stat.S_ISUID | stat.S_ISGID | 0o022):
            raise Rejected("unsafe_artifact", 409)
        if stat.S_ISDIR(info.st_mode):
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise Rejected("unsafe_artifact", 409)
        size += info.st_size
        if size > MAX_ARTIFACT:
            raise Rejected("artifact_limit", 413)
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as payload:
            opened = os.fstat(payload.fileno())
            if (opened.st_ino, opened.st_dev, opened.st_size, opened.st_mode, opened.st_nlink) != (
                    info.st_ino, info.st_dev, info.st_size, info.st_mode, 1):
                raise Rejected("artifact_changed", 409)
            checksum = sha256()
            while True:
                if deadline is not None and elapsed() >= deadline:
                    raise Rejected("activation_expired", 409)
                chunk = payload.read(1024 * 1024)
                if not chunk:
                    break
                checksum.update(chunk)
            verified = os.fstat(payload.fileno())
            if (verified.st_size, verified.st_mtime_ns, verified.st_ctime_ns) != (
                    opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns):
                raise Rejected("artifact_changed", 409)
        files[path.relative_to(root).as_posix()] = (info.st_size, info.st_mode & 0o777, checksum.hexdigest())
    if not files:
        raise Rejected("empty_artifact", 409)
    return sha256(encoded(files).encode("ascii")).hexdigest()


class Activator:
    """A host can recover without controller contact or a fresh lease."""

    def __init__(self, directory, boot, adapters, *, clock=elapsed):
        self.directory = Path(directory).absolute()
        self.boot, self.adapters, self.clock = boot, adapters, clock
        self.path = self.directory / "activation.sqlite"
        private_path(self.directory, directory=True)
        try:
            self.path.touch(mode=0o600, exist_ok=False)
        except FileExistsError:
            pass
        private_path(self.path)
        with closing(self.connect()) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS activation (
                    operation TEXT PRIMARY KEY, revision TEXT NOT NULL, component TEXT NOT NULL,
                    candidate TEXT NOT NULL, previous TEXT NOT NULL, phase TEXT NOT NULL,
                    boot TEXT NOT NULL, deadline REAL NOT NULL, fallback_boot TEXT, fallback_deadline REAL
                )
            """)

    def connect(self):
        db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=1)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA synchronous=FULL")
        return db

    def record_phase(self, operation, phase):
        with closing(self.connect()) as db, db:
            db.execute("UPDATE activation SET phase=? WHERE operation=?", (phase, operation))
            return self.record(db, operation)

    @staticmethod
    def record(db, operation):
        row = db.execute("SELECT * FROM activation WHERE operation=?", (operation,)).fetchone()
        if row is None:
            raise Rejected("unknown_operation", 404)
        return dict(row)

    def stage(self, candidate, previous):
        if (candidate.component != previous.component or candidate.host != previous.host
                or candidate.predecessor != previous.artifact
                or candidate.artifact == previous.artifact
                or candidate.component not in self.adapters):
            raise Rejected("fallback_mismatch", 409)
        integer(candidate.health_seconds, 1, 180)
        adapter = self.adapters[candidate.component]
        if adapter.current() != previous.artifact:
            raise Rejected("fallback_mismatch", 409)
        adapter.verify(previous.artifact)
        adapter.verify(candidate.artifact)
        return adapter

    def apply(self, operation, candidate, previous, *, rollback=False):
        operation = identifier(operation)
        with service_lock(self.directory):
            with closing(self.connect()) as db, db:
                row = db.execute("SELECT * FROM activation WHERE operation=?", (operation,)).fetchone()
                if row:
                    if row["revision"] != candidate.revision or row["previous"] != previous.artifact:
                        raise Rejected("idempotency_conflict", 409)
                    return dict(row)
                if db.execute("SELECT 1 FROM activation WHERE phase IN (?,?,?)", ACTIVE).fetchone():
                    raise Rejected("activation_in_progress", 409)
                if db.execute("SELECT 1 FROM activation WHERE phase='failed-held'").fetchone():
                    raise Rejected("reconciliation_required", 409)
                if rollback:
                    prior = db.execute("SELECT candidate,previous FROM activation WHERE component=? "
                                       "AND phase='succeeded' ORDER BY rowid DESC LIMIT 1",
                                       (candidate.component,)).fetchone()
                    if not prior or tuple(prior) != (previous.artifact, candidate.artifact):
                        raise Rejected("rollback_target_mismatch", 409)
                adapter = self.stage(candidate, previous)
                seconds = integer(candidate.health_seconds, 1, 180)
                deadline = self.clock() + seconds
                db.execute("INSERT INTO activation VALUES (?,?,?,?,?,'switching',?,?,NULL,NULL)",
                           (operation, candidate.revision, candidate.component, candidate.artifact,
                            previous.artifact, self.boot, deadline))
            # Commit the safety deadline before the first service interruption.
            try:
                adapter.switch(candidate.artifact, max(0, deadline - self.clock()))
            except (OSError, ValueError, subprocess.SubprocessError):
                return self.fallback(operation, adapter)
            return self.record_phase(operation, "verifying")

    def fallback(self, operation, adapter):
        with closing(self.connect()) as db, db:
            row = self.record(db, operation)
            if row["phase"] != "reverting":
                db.execute("UPDATE activation SET phase='reverting',fallback_boot=?,fallback_deadline=? "
                           "WHERE operation=?", (self.boot, self.clock() + 60, operation))
                row = self.record(db, operation)
        remaining = row["fallback_deadline"] - self.clock()
        if row["fallback_boot"] != self.boot or remaining <= 0:
            return self.record_phase(operation, "failed-held")
        try:
            adapter.verify(row["previous"], remaining=remaining)
            adapter.switch(row["previous"], max(0, row["fallback_deadline"] - self.clock()))
            ready = (adapter.current() == row["previous"]
                     and adapter.ready(row["previous"], max(0, row["fallback_deadline"] - self.clock())))
        except (OSError, ValueError, subprocess.SubprocessError):
            ready = False
        return self.record_phase(operation, "reverted" if ready else "failed-held")

    def reconcile(self, operation, *, confirmed=False):
        operation = identifier(operation)
        with service_lock(self.directory), closing(self.connect()) as db:
            row = self.record(db, operation)
            if row["phase"] not in ACTIVE:
                return row
            adapter = self.adapters[row["component"]]
            remaining = row["deadline"] - self.clock()
            if row["boot"] != self.boot or remaining <= 0 or row["phase"] == "reverting":
                return self.fallback(operation, adapter)
            if confirmed:
                try:
                    ready = adapter.current() == row["candidate"] and adapter.ready(row["candidate"], remaining)
                except (OSError, ValueError, subprocess.SubprocessError):
                    ready = False
                if self.clock() >= row["deadline"]:
                    return self.fallback(operation, adapter)
                if ready:
                    return self.record_phase(operation, "succeeded")
            return row

    def recover(self):
        """Service pending rollback deadlines independently of the controller."""
        with closing(self.connect()) as db:
            pending = db.execute("SELECT operation FROM activation WHERE phase IN (?,?,?)", ACTIVE).fetchall()
        results = []
        for (operation,) in pending:
            try:
                results.append(self.reconcile(operation))
            except BlockingIOError:
                # The process switching the service already owns the journal.
                # Its service calls are bounded by the same recorded deadline.
                continue
        return results

    def watch(self, dispatch=None):
        with service_lock(self.directory, WATCHDOG_LOCK):
            while True:
                self.recover()
                if dispatch:
                    dispatch()
                time.sleep(0.25)

    def require_watchdog(self):
        try:
            with service_lock(self.directory, WATCHDOG_LOCK):
                raise Rejected("watchdog_unavailable", 503)
        except BlockingIOError:
            return

    def status(self, operation):
        with closing(self.connect()) as db:
            return self.record(db, identifier(operation))


class ReleaseCatalog:
    """Read only preprovisioned manifests and their pinned local artifacts."""

    def __init__(self, directory, public_key, key_digest, host, architecture, state_schema):
        self.directory = Path(directory).absolute()
        self.public_key, self.key_digest = Path(public_key), key_digest
        self.host, self.architecture, self.state_schema = host, architecture, state_schema
        private_path(self.directory, directory=True)
        private_path(self.directory / "catalog", directory=True)
        private_path(self.directory / "artifacts", directory=True)

    def load(self, revision):
        if not isinstance(revision, str) or not DIGEST.fullmatch(revision):
            raise Rejected("invalid_release")
        contents = []
        for extension, limit in ((".json", 16_384), (".sig", 1024)):
            path = self.directory / "catalog" / f"{revision}{extension}"
            private_path(path)
            with path.open("rb") as stream:
                contents.append(stream.read(limit + 1))
        release = verify_manifest(*contents, self.public_key, self.key_digest, host=self.host,
                                  architecture=self.architecture, state_schema=self.state_schema)
        if release.revision != revision:
            raise Rejected("release_revision_changed", 409)
        return release

    def verify_tree(self, artifact, *, deadline=None):
        if not isinstance(artifact, str) or not DIGEST.fullmatch(artifact):
            raise Rejected("invalid_artifact")
        target = self.directory / "artifacts" / artifact
        private_path(target, directory=True)
        if digest_tree(target, deadline=deadline) != artifact:
            raise Rejected("artifact_changed", 409)
        return target

    def options(self, components):
        manifests = []
        for index, path in enumerate((self.directory / "catalog").iterdir()):
            if index >= 128:
                raise ValueError("Release catalog exceeds the installed entry limit")
            if path.suffix != ".json" or not DIGEST.fullmatch(path.stem):
                continue
            try:
                release = self.load(path.stem)
            except (OSError, ValueError, subprocess.SubprocessError):
                continue
            if release.component in components:
                manifests.append(release)
        return [dict(revision=candidate.revision, previous=baseline.revision, component=candidate.component,
                     artifact=candidate.artifact, predecessor=baseline.artifact)
                for candidate in sorted(manifests, key=lambda item: item.revision)
                for baseline in manifests
                if candidate.component == baseline.component and baseline.artifact == candidate.predecessor]


class NativeTreeAdapter:
    """Use stable installed-service hooks with an atomic, host-owned revision pointer."""

    def __init__(self, catalog, component, restart, probe):
        if component not in HOSTS or catalog.host not in HOSTS[component] or component == "management-agent":
            raise ValueError("Expected an installed native component")
        self.catalog, self.component = catalog, component
        self.restart, self.probe = restart, probe
        self.directory = catalog.directory / "active"
        private_path(self.directory, directory=True)
        self.path = self.directory / component

    def current(self):
        link = os.readlink(self.path)
        match = re.fullmatch(r"\.\./artifacts/([a-f0-9]{64})", link)
        if not match:
            raise Rejected("active_release_invalid", 409)
        return match[1]

    def verify(self, artifact, *, remaining=60):
        return self.catalog.verify_tree(artifact, deadline=elapsed() + remaining)

    def switch(self, artifact, remaining):
        if remaining <= 0 or not DIGEST.fullmatch(artifact):
            raise Rejected("activation_expired", 409)
        deadline = elapsed() + remaining
        temporary = self.directory / (self.component + ".next")
        # Independent activation is serialized with the native service lock.
        # Remove only the temporary link from a previously interrupted switch.
        if temporary.is_symlink():
            temporary.unlink()
        os.symlink(f"../artifacts/{artifact}", temporary)
        try:
            # macOS checks the link's own permissions when the service user
            # reads it. A root operator may run activation under umask 077.
            if os.chmod in os.supports_follow_symlinks:
                os.chmod(temporary, 0o755, follow_symlinks=False)
            os.replace(temporary, self.path)
            descriptor = os.open(self.directory, os.O_RDONLY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        finally:
            temporary.unlink(missing_ok=True)
        self.restart(artifact, max(0, deadline - elapsed()))

    def ready(self, artifact, remaining):
        return remaining > 0 and self.current() == artifact and self.probe(artifact, remaining)


class ManagementImageAdapter:
    """Switch one Compose service to a verified, already-present Docker image."""

    def __init__(self, directory, compose_path, *, node="fios-core", port=8745, run=subprocess.run, probe=None):
        from .orbstack_recovery import HostSupervisor

        self.directory = Path(directory).absolute()
        private_path(self.directory, directory=True)
        self.compose_path = Path(compose_path).absolute()
        info = self.compose_path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o022:
            raise ValueError("Expected the approved management Compose file")
        self.run, self.probe = run, probe or (lambda: HostSupervisor.management_ready(node, port))
        self.docker = ("/usr/local/bin/docker", "--context", "orbstack")

    def command(self, *arguments, seconds=5):
        if seconds <= 0:
            raise Rejected("activation_expired", 409)
        result = self.run([*self.docker, *arguments], check=True, capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=min(seconds, 20))
        return result.stdout.strip()

    def current(self, *, seconds=5):
        deadline = elapsed() + seconds
        container = self.command("compose", "-f", self.compose_path, "ps", "--all", "--quiet",
                                 "agent", seconds=seconds)
        if not re.fullmatch(r"[a-f0-9]{64}", container):
            raise Rejected("management_identity_unavailable", 409)
        result = self.command("inspect", "--format", "{{.Image}}", container, seconds=deadline - elapsed())
        match = re.fullmatch(r"sha256:([a-f0-9]{64})", result)
        if not match:
            raise Rejected("active_release_invalid", 409)
        return match[1]

    def verify(self, artifact, *, remaining=5):
        if not DIGEST.fullmatch(artifact):
            raise Rejected("invalid_artifact")
        reference = "sha256:" + artifact
        if self.command("image", "inspect", "--format", "{{.Id}}", reference, seconds=remaining) != reference:
            raise Rejected("artifact_changed", 409)

    def switch(self, artifact, remaining):
        if remaining <= 0 or not DIGEST.fullmatch(artifact):
            raise Rejected("activation_expired", 409)
        deadline = elapsed() + remaining
        override = self.directory / MANAGEMENT_OVERRIDE
        with NamedTemporaryFile(dir=self.directory, mode="w", prefix=".management-", delete=False) as stream:
            temporary = Path(stream.name)
            try:
                stream.write(encoded({"services": {"agent": {"image": "sha256:" + artifact}}}))
                stream.flush()
                os.fsync(stream.fileno())
                os.replace(temporary, override)
                descriptor = os.open(self.directory, os.O_RDONLY)
                try:
                    os.fsync(descriptor)
                finally:
                    os.close(descriptor)
            finally:
                temporary.unlink(missing_ok=True)
        # Persist the desired image before replacement. Recovery after a crash
        # uses the same file, including when rollback selects the prior image.
        self.command("compose", "-f", self.compose_path, "-f", override, "up", "--detach",
                     "--no-deps", "--no-build", "--pull", "never", "agent", seconds=deadline - elapsed())

    def ready(self, artifact, remaining):
        if remaining <= 3:
            return False
        # Docker returns from a detached start before Python binds the port.
        end = elapsed() + min(remaining - 2, 5)
        if self.current(seconds=remaining - 2) != artifact:
            return False
        while elapsed() < end:
            if self.probe():
                return True
            time.sleep(0.1)
        return False


class LocalReleases:
    """Connect the Mini controller's durable operation to its host-side watchdog."""

    def __init__(self, catalog, activator):
        self.providers = {}
        self.options = []
        self.add(catalog, activator)

    def add(self, catalog, activator):
        options = catalog.options(getattr(activator, "adapters", ()))
        if len(self.options) + len(options) > 16:
            raise ValueError("Install at most 16 signed release pairs in the active catalog")
        for item in options:
            key = (item["revision"], item["previous"])
            if key in self.providers:
                raise ValueError("Install each signed release pair under exactly one activator")
            self.providers[key] = (catalog, activator)
        self.options.extend(options)

    def service(self, operations, *, fresh, invalidate=None):
        pending = operations.next_release()
        if pending is None:
            return
        operation, request = pending["id"], pending["request"]
        reason = pending["reason"]
        provider = self.providers.get((request["revision"], request["previous"]))
        if provider is None:
            state = "failed" if reason == "stage_pending" else "failed-held"
            operations.finish_release(operation, state, "release_provider_unavailable")
            return
        catalog, activator = provider
        try:
            if reason == "activation_verifying":
                component = activator.status(operation)["component"]
                state = activator.reconcile(
                    operation, confirmed=fresh(pending["host"], pending["changed_at"], component))
            elif reason == "stage_pending":
                if operations.jobs.wall() >= pending["created_at"] + 180:
                    operations.finish_release(operation, "expired", "release_request_expired")
                    return
                candidate = catalog.load(request["revision"])
                previous = catalog.load(request["previous"])
                activator.stage(candidate, previous)
                operations.finish_release(operation, "succeeded", "release_staged",
                                          staged=(candidate.revision, previous.revision, candidate.component))
                return
            else:
                try:
                    state = activator.status(operation)
                except Rejected as missing:
                    if missing.reason != "unknown_operation":
                        return
                    if operations.jobs.wall() >= pending["created_at"] + 180:
                        operations.finish_release(operation, "expired", "release_request_expired")
                        return
                    candidate = catalog.load(request["revision"])
                    previous = catalog.load(request["previous"])
                    activator.require_watchdog()
                    state = activator.apply(operation, candidate, previous, rollback=request["verb"] == "rollback")
        except BlockingIOError:
            return
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            if reason == "activation_pending":
                # A crash can occur after journaling and before the controller
                # records acceptance. Recover the host-owned outcome first.
                try:
                    state = activator.status(operation)
                except Rejected as missing:
                    if missing.reason != "unknown_operation":
                        return
                    operations.finish_release(operation, "failed", getattr(error, "reason", "release_unavailable"))
                    return
                except (OSError, ValueError, subprocess.SubprocessError):
                    return
            elif reason == "stage_pending":
                operations.finish_release(operation, "failed", getattr(error, "reason", "release_unavailable"))
                return
            else:
                # The independent watchdog continues during a transport
                # interruption. Keep all reservations until it reports.
                return
        phase = state["phase"]
        if phase == "succeeded":
            changed_runtime = state["component"] in ("native-worker", "mlx-runtime")
            operations.finish_release(operation, "succeeded", "release_activated",
                                      invalidate=invalidate if changed_runtime else None)
        elif phase == "reverted":
            operations.finish_release(operation, "reverted", "release_reverted")
        elif phase == "failed-held":
            operations.finish_release(operation, "failed-held", "rollback_failed")
        elif reason != "activation_verifying":
            operations.finish_release(operation, "executing", "activation_verifying")


def main():
    import argparse
    import platform

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--public-key", type=Path, required=True)
    parser.add_argument("--key-digest", required=True)
    parser.add_argument("--host", choices=("fios-core", *STUDIOS), required=True)
    parser.add_argument("--state-schema", type=int, default=2)
    parser.add_argument("--management-compose", type=Path)
    parser.add_argument("--management-port", type=int, default=8745)
    parser.add_argument("--native", action="append", default=[], metavar="ROLE=LAUNCHD_DOMAIN")
    parser.add_argument("--operator-socket", type=Path)
    parser.add_argument("--operator-uid", type=int)
    parser.add_argument("--operator-group", type=int)
    parser.add_argument("--relay-key", type=Path)
    parser.add_argument("--relay-requests", type=Path)
    parser.add_argument("--relay-receipts", type=Path)
    parser.add_argument("--relay-native-activator", type=Path)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("watch")
    commands.add_parser("verify").add_argument("revision")
    stage = commands.add_parser("stage")
    stage.add_argument("revision")
    stage.add_argument("previous")
    for verb in ("apply", "rollback"):
        command = commands.add_parser(verb)
        for field in ("operation", "revision", "previous"):
            command.add_argument(field)
    commands.add_parser("confirm").add_argument("operation")
    args = parser.parse_args()
    if not 1 <= args.management_port <= 65535:
        parser.error("Use a valid loopback management port")
    endpoint = (args.operator_socket, args.operator_uid, args.operator_group)
    if any(value is not None for value in endpoint):
        if args.action != "watch" or any(value is None for value in endpoint):
            parser.error("The watchdog socket needs a configured peer UID and group")
    relay = (args.relay_key, args.relay_requests, args.relay_receipts)
    if any(relay) and (args.action != "watch" or args.host not in STUDIOS or not all(relay)
                       or not args.relay_requests.is_dir() or not args.relay_receipts.is_dir()
                       or args.relay_requests.resolve() == args.relay_receipts.resolve()):
        parser.error("The Studio watchdog relay requires an independent key and installed directions")
    if args.relay_native_activator and (not all(relay) or any(value is not None for value in endpoint)):
        parser.error("Native release forwarding requires a separate Studio relay and system watchdog")
    catalog = ReleaseCatalog(args.directory, args.public_key, args.key_digest, args.host,
                             platform.machine(), args.state_schema)
    adapter = (ManagementImageAdapter(args.directory, args.management_compose, node=args.host,
                                      port=args.management_port)
               if args.management_compose else None)
    adapters = {"management-agent": adapter} if adapter else {}
    for item in args.native:
        from .native_release import LaunchdAdapter

        role, separator, domain = item.partition("=")
        if not separator or role in adapters:
            parser.error("Expected one independent adapter per native role")
        adapters[role] = LaunchdAdapter(catalog, role, domain)
    if args.action == "verify":
        release = catalog.load(args.revision)
        if release.component == "management-agent":
            if not adapter:
                parser.error("The management release requires the approved Compose configuration")
            adapter.verify(release.artifact)
        else:
            catalog.verify_tree(release.artifact)
        result = {"revision": release.revision, "component": release.component, "host": release.host}
    else:
        if not adapters:
            parser.error("Configure at least one installed host adapter")
        boot = subprocess.check_output(["/usr/sbin/sysctl", "-n", "kern.bootsessionuuid"],
                                       timeout=3, text=True).strip()
        activator = Activator(args.directory, boot, adapters)
        if args.action == "watch":
            daemon = nullcontext()
            dispatch = None
            if args.relay_key:
                from .operation_mailbox import load_key
                from .release_mailbox import service

                key = load_key(args.relay_key)
                providers = None
                if args.relay_native_activator:
                    from .release_ipc import ReleaseClient

                    native = ReleaseClient(args.relay_native_activator)
                    routes = LocalReleases(catalog, activator)
                    routes.add(native, native)
                    providers = routes.providers

                def dispatch():
                    service(catalog, activator, args.relay_requests, args.relay_receipts, key, providers=providers)

            if args.operator_socket:
                from .release_ipc import listen

                daemon = listen(args.operator_socket, catalog, activator, args.operator_uid, args.operator_group)
            with daemon:
                activator.watch(dispatch)
        if args.action in ("apply", "rollback"):
            activator.require_watchdog()
            result = activator.apply(args.operation, catalog.load(args.revision), catalog.load(args.previous),
                                     rollback=args.action == "rollback")
        elif args.action == "stage":
            candidate = catalog.load(args.revision)
            activator.stage(candidate, catalog.load(args.previous))
            result = {"revision": candidate.revision, "component": candidate.component, "state": "staged"}
        else:
            result = activator.reconcile(args.operation, confirmed=True)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
