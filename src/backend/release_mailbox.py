"""Relay signed release instructions and outcomes through an enrolled Studio."""

import hmac
from pathlib import Path
import subprocess
import time

from .enrollment import Rejected, STUDIOS
from .job_ledger import identifier, integer
from .operation_mailbox import read_frame, sign
from .release_activator import DIGEST, HOSTS

COMMAND = "release-command"
RECEIPT = "release-receipt"
FIELDS = {"host", "operation", "incarnation", "session", "generation", "verb", "revision", "previous",
          "issued", "expires", "confirm"}
OUTCOMES = ("staged", "verifying", "succeeded", "reverted", "failed", "failed-held")
# Resident MLX/VLM activation can take longer than the legacy 30-second relay
# window. Keep this bounded and aligned across command validation and dispatch.
RELEASE_REQUEST_SECONDS = 180


def verify(frame, key, label, host):
    required = FIELDS if label == COMMAND else FIELDS | {"phase", "component"}
    if (not isinstance(frame, dict) or frame.keys() != {"data", "signature"}
            or not isinstance(frame["data"], dict) or frame["data"].keys() != required
            or not isinstance(frame["signature"], str) or not DIGEST.fullmatch(frame["signature"])):
        raise Rejected("invalid_release_frame")
    fields = frame["data"]
    if not hmac.compare_digest(frame["signature"], sign(label, fields, key)["signature"]):
        raise Rejected("release_identity", 403)
    if host not in STUDIOS or fields["host"] != host:
        raise Rejected("release_identity", 403)
    for field in ("operation", "session", "incarnation"):
        identifier(fields[field])
    for field in ("revision", "previous"):
        if not isinstance(fields[field], str) or not DIGEST.fullmatch(fields[field]):
            raise Rejected("invalid_release_frame")
    integer(fields["generation"], 1, 2**63 - 1)
    issued, expires = (integer(fields[field], 1, 2**53 - 1) for field in ("issued", "expires"))
    if not 0 < expires - issued <= RELEASE_REQUEST_SECONDS or fields["verb"] not in ("stage", "apply", "rollback"):
        raise Rejected("invalid_release_frame")
    if type(fields["confirm"]) is not bool or (fields["verb"] == "stage" and fields["confirm"]):
        raise Rejected("invalid_release_frame")
    if label == RECEIPT:
        component, phase = fields["component"], fields["phase"]
        if (phase not in OUTCOMES or not isinstance(component, str)
                or (component not in HOSTS and phase != "failed")
                or (component in HOSTS and host not in HOSTS[component])):
            raise Rejected("invalid_release_frame")
    return fields


def service(catalog, activator, requests, receipts, key, *, providers=None):
    from .host_agent import publish_document

    frame = read_frame(Path(requests) / (COMMAND + ".json"))
    if frame is None:
        return
    try:
        fields = verify(frame, key, COMMAND, catalog.host)
    except Rejected:
        return
    operation = fields["operation"]
    output = Path(receipts) / (RECEIPT + ".json")
    existing = read_frame(output)
    prior = existing.get("data", {}) if existing else {}
    if (isinstance(prior, dict) and prior.get("operation") == operation
            and prior.get("phase") in ("staged", "failed", "succeeded", "reverted", "failed-held")):
        return
    if providers:
        # Route only installed, signed manifest pairs. The selected activator
        # still verifies the pair and owns its independent rollback journal.
        catalog, activator = providers.get((fields["revision"], fields["previous"]), (catalog, activator))
    component = ""
    journaled = False
    now = int(time.time())
    live = fields["issued"] - 2 <= now < fields["expires"]
    try:
        if fields["verb"] == "stage":
            if not live:
                return
            candidate = catalog.load(fields["revision"])
            component = candidate.component
            activator.stage(candidate, catalog.load(fields["previous"]))
            phase = "staged"
        else:
            try:
                state = activator.status(operation)
            except Rejected as missing:
                if missing.reason != "unknown_operation" or fields["confirm"]:
                    return
                if not live:
                    raise Rejected("release_request_expired", 409)
                candidate = catalog.load(fields["revision"])
                component = candidate.component
                state = activator.apply(operation, candidate, catalog.load(fields["previous"]),
                                        rollback=fields["verb"] == "rollback")
            else:
                journaled = True
                if state["revision"] != fields["revision"]:
                    raise Rejected("release_identity", 403)
                state = activator.reconcile(operation, confirmed=live and fields["confirm"])
            phase, component = state["phase"], state["component"]
            if phase in ("switching", "reverting"):
                phase = "verifying"
    except BlockingIOError:
        return
    except Rejected:
        if journaled:
            return
        phase = "failed"
    except (OSError, ValueError, subprocess.SubprocessError):
        return
    try:
        publish_document(Path(receipts), output.name, sign(RECEIPT, fields | dict(phase=phase, component=component), key))
    except OSError:
        pass
