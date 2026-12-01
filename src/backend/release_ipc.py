"""Peer-bound controller channel to the independent native release activator."""

from contextlib import contextmanager
from dataclasses import asdict
import errno
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import time

from .enrollment import Rejected
from .heartbeat import Listener, json_object
from .job_ledger import identifier
from .release_activator import DIGEST, Release
from .wire import peer_uid, read_until, timeout

MAX_REQUEST = 4096
MAX_REPLY = 16 * 1024


def handler(catalog, activator, operator_uid):
    def serve(connection, _peer, deadline):
        try:
            if peer_uid(connection) != operator_uid:
                raise Rejected("release_peer", 403)
            frame, trailing = read_until(connection, b"\n", MAX_REQUEST, deadline)
            body = json_object(frame)
            if trailing:
                raise Rejected("invalid_release_request", 400)
            action = body.pop("action", None)
            if action == "options" and not body:
                result = {"releases": catalog.options(activator.adapters)}
            elif action == "load" and body.keys() == {"revision"}:
                release = catalog.load(body["revision"])
                if release.component not in activator.adapters:
                    raise Rejected("release_role_unavailable", 409)
                result = asdict(release)
            elif action in ("stage", "apply", "rollback") and body.keys() == {"revision", "previous", "operation"}:
                candidate = catalog.load(body["revision"])
                previous = catalog.load(body["previous"])
                operation = identifier(body["operation"])
                if action == "stage":
                    activator.stage(candidate, previous)
                    result = {}
                else:
                    activator.require_watchdog()
                    result = activator.apply(operation, candidate, previous, rollback=action == "rollback")
            elif (action in ("status", "reconcile") and body.keys() == {"operation", "confirm"}
                  and type(body["confirm"]) is bool):
                operation = identifier(body["operation"])
                result = (activator.status(operation) if action == "status"
                          else activator.reconcile(operation, confirmed=body["confirm"]))
            else:
                raise Rejected("invalid_release_request", 400)
            reply = {"result": result}
        except BlockingIOError:
            reply = {"reason": "activator_busy"}
        except Rejected as error:
            reply = {"reason": error.reason}
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            reply = {"reason": "native_activator_unavailable"}
        payload = json.dumps(reply, allow_nan=False).encode("ascii") + b"\n"
        if len(payload) > MAX_REPLY:
            payload = b'{"reason":"release_catalog_limit"}\n'
        timeout(connection, time.monotonic() + 1)
        connection.sendall(payload)
    return serve


@contextmanager
def listen(path, catalog, activator, operator_uid, operator_group):
    path = Path(path).absolute()
    parent = path.parent.lstat()
    if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.geteuid()
            or parent.st_mode & 0o022 or parent.st_gid != operator_group):
        raise ValueError("Use the installer's non-writable native activation socket directory")
    if path.exists() or path.is_symlink():
        prior = path.lstat()
        if not stat.S_ISSOCK(prior.st_mode) or prior.st_uid != os.geteuid():
            raise ValueError("Use the installed activation socket path")
        path.unlink()
    listener = Listener(str(path), handler(catalog, activator, operator_uid), capacity=2, family=socket.AF_UNIX)
    try:
        os.chown(path, -1, operator_group)
        path.chmod(0o660)
        listener.start()
        yield
    finally:
        listener.close()
        path.unlink(missing_ok=True)


class ReleaseClient:
    def __init__(self, path, expected_uid=0):
        self.path = Path(path).absolute()
        self.expected_uid = expected_uid

    def call(self, action, *, wait=3, **parameters):
        request = json.dumps({"action": action, **parameters}, allow_nan=False).encode("ascii") + b"\n"
        deadline = time.monotonic() + wait
        early_denial = None
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            timeout(connection, deadline)
            connection.connect(str(self.path))
            if peer_uid(connection) != self.expected_uid:
                raise Rejected("release_peer", 403)
            try:
                connection.sendall(request)
            except OSError as error:
                # Darwin can report ENOTCONN when the peer sends its denial and closes first.
                if error.errno not in (errno.EPIPE, errno.ENOTCONN):
                    raise
                early_denial = error
            raw, trailing = read_until(connection, b"\n", MAX_REPLY, deadline)
        result = json_object(raw)
        if trailing:
            raise Rejected("invalid_release_reply", 503)
        if early_denial and result != {"reason": "release_peer"}:
            raise early_denial
        if "reason" in result:
            if result["reason"] == "activator_busy":
                raise BlockingIOError("The native activator is reconciling its journal")
            raise Rejected(result["reason"], 409)
        return result["result"]

    def options(self, _components=None):
        return self.call("options", wait=30)["releases"]

    def load(self, revision):
        if not isinstance(revision, str) or not DIGEST.fullmatch(revision):
            raise Rejected("invalid_release")
        return Release(**self.call("load", wait=15, revision=revision))

    def stage(self, candidate, previous):
        return self.call("stage", wait=135, revision=candidate.revision, previous=previous.revision,
                         operation="0" * 32)

    def require_watchdog(self):
        # The native listener shares lifecycle with the independent watchdog.
        # It checks the watchdog lock again in the same invocation as apply.
        return

    def apply(self, operation, candidate, previous, *, rollback=False):
        return self.call("rollback" if rollback else "apply", wait=150, operation=operation,
                         revision=candidate.revision, previous=previous.revision)

    def status(self, operation):
        return self.call("status", operation=operation, confirm=False)

    def reconcile(self, operation, *, confirmed=False):
        return self.call("reconcile", wait=70, operation=operation, confirm=bool(confirmed))
