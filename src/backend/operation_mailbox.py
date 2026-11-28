"""Authenticate bounded host maintenance commands across the enrolled worker relay."""

from hashlib import sha256
import hmac
import os
from pathlib import Path
import re
import stat
import time

from .enrollment import Rejected, private_path, STUDIOS
from .heartbeat import json_object
from .job_ledger import encoded, identifier, integer
from .orbstack_recovery import RECOVERY_SERVICES

FIELDS = {"host", "session", "incarnation", "operation", "generation", "service", "issued", "expires"}
COMMAND = "dependency-retry"
RECEIPT = "dependency-retry-complete"
LIFETIME = 30


def load_key(path):
    path = Path(path)
    private_path(path)
    with path.open("rb") as stream:
        key = stream.read(33)
    if len(key) != 32:
        raise ValueError("Expected a private 32-byte host operations key")
    return key


def sign(label, fields, key):
    data = encoded(fields).encode("ascii")
    signature = hmac.new(key, label.encode("ascii") + b"\0" + data, sha256).hexdigest()
    return {"data": fields, "signature": signature}


def verify(frame, key, label, host, now):
    if (not isinstance(frame, dict) or frame.keys() != {"data", "signature"}
            or not isinstance(frame["data"], dict) or frame["data"].keys() != FIELDS
            or not isinstance(frame["signature"], str) or not re.fullmatch(r"[a-f0-9]{64}", frame["signature"])):
        raise Rejected("invalid_operation_frame", 400)
    fields = frame["data"]
    if not hmac.compare_digest(frame["signature"], sign(label, fields, key)["signature"]):
        raise Rejected("operation_identity", 403)
    if fields["host"] != host or host not in STUDIOS:
        raise Rejected("operation_identity", 403)
    for name in ("incarnation", "session", "operation"):
        identifier(fields[name])
    integer(fields["generation"], 1, 2**63 - 1)
    issued, expires = (integer(fields[name], 1, 2**53 - 1) for name in ("issued", "expires"))
    if expires != issued + LIFETIME or not issued - 2 <= now < expires or fields["service"] not in RECOVERY_SERVICES[:2]:
        raise Rejected("operation_expired", 409)
    return fields


def read_frame(path):
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as stream:
            if stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                data = stream.read(2049)
                if 0 < len(data) <= 2048:
                    return json_object(data)
    except (OSError, ValueError, RecursionError):
        pass
    return None


def service_retry(node, directory, output, key, budget):
    from .host_agent import publish_document

    frame = read_frame(directory / "dependency-retry.json")
    if frame is None:
        return
    try:
        fields = verify(frame, key, COMMAND, node, int(time.time()))
    except Rejected:
        # A rejected relay frame has no authority over the supervisor loop.
        return
    budget.retry(fields["service"], operation=fields["operation"])
    try:
        publish_document(output, "dependency-receipt.json", sign(RECEIPT, fields, key))
    except OSError:
        # Recovery continues if the unprivileged relay cannot read an
        # acknowledgement. A repeated command cannot reset the budget twice.
        return
