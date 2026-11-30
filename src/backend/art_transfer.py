"""Bound staged media to one authenticated, current worker grant."""

import base64
import binascii
from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
import re

from .enrollment import Rejected, STUDIOS

CHUNK_LIMIT = 64 * 1024
_MEDIA_LIMIT = {"generated-art": 4 * 1024 * 1024, "composition-check": 8 * 1024 * 1024,
                "reference-edit": 4 * 1024 * 1024}


@dataclass(frozen=True, slots=True)
class ArtGrant:
    session: str
    project: str
    job: str
    lease: str
    stage: str
    decision: str


class ArtTransfer:
    """One transfer in an authenticated worker session.

    The caller serializes access and supplies the current-grant check from the
    scheduler. The bytes stay private until complete and hash-verified.
    """

    def __init__(self, grant, length, digest):
        limit = _MEDIA_LIMIT.get(grant.stage, 0)
        if (type(length) is not int or not 1 <= length <= limit
                or not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest)):
            raise Rejected("invalid_media")
        self.grant = grant
        self.length = length
        self.digest = digest
        self._received = bytearray()
        self._hash = sha256()
        self._closed = False

    def abort(self):
        self._closed = True
        self._received.clear()

    def accept(self, grant, offset, data, *, final, current):
        if grant != self.grant or self._closed:
            raise Rejected("stale_transfer", 409)
        end = len(self._received) + (len(data) if isinstance(data, bytes) else 0)
        if (type(offset) is not int or offset != len(self._received)
                or not isinstance(data, bytes) or not 0 < len(data) <= CHUNK_LIMIT
                or type(final) is not bool or end > self.length or final != (end == self.length)):
            self.abort()
            raise Rejected("invalid_media")
        try:
            current(grant)
            self._hash.update(data)
            self._received.extend(data)
            if not final:
                return None
            if not compare_digest(self.digest, self._hash.hexdigest()):
                raise Rejected("invalid_media")
            # Recheck before handing the completed bytes to settlement.
            current(grant)
            result = bytes(self._received)
        except Exception:
            self.abort()
            raise
        self.abort()
        return result


# Keep art frames under the existing 4 KiB machine HTTP body limit after
# encoding. This route does not raise the limit on any machine request.
ART_META_CHUNK = 2048
WIRE_CHUNK = 48 * 1024
ART_FRAME_LIMIT = 66 * 1024
CURSOR_FIELDS = {"job", "generation", "grant", "epoch", "offset"}
UPLOAD_FIELDS = CURSOR_FIELDS | {"data", "final"}
INPUT_STAGES = {"art-composition-input": "composition-check", "art-reference-input": "reference-edit"}
OPERATIONS = ("art-upload", *INPUT_STAGES)


@dataclass(slots=True)
class StagedInput:
    grant: ArtGrant
    content: bytes
    offset: int = 0


class ArtMedia:
    def __init__(self, scheduler, validate, settle):
        self.scheduler = scheduler
        self.validate = validate
        self.settle = settle
        self.transfers = {}
        self.inputs = {}

    def open(self, slot, transfer):
        """Install a transfer from a controller-issued art grant."""
        if slot not in STUDIOS or transfer.grant.stage != "generated-art":
            raise Rejected("invalid_media")
        with self.scheduler.enrollment.lock:
            prior = self.transfers.get(slot)
            if prior is not None:
                if prior.grant == transfer.grant:
                    raise Rejected("conflict", 409)
                prior.abort()
            self.transfers[slot] = transfer

    def close(self, slot, grant):
        with self.scheduler.enrollment.lock:
            transfer = self.transfers.get(slot)
            if transfer is not None and transfer.grant == grant:
                transfer.abort()
                del self.transfers[slot]

    def stage_input(self, slot, grant, png):
        if (slot not in STUDIOS or grant.stage not in INPUT_STAGES.values() or not isinstance(png, bytes)
                or not 1 <= len(png) <= _MEDIA_LIMIT[grant.stage]):
            raise Rejected("invalid_media")
        digest = sha256(png).hexdigest()
        with self.scheduler.enrollment.lock:
            prior = self.inputs.get(slot)
            if prior is not None and prior.grant == grant:
                raise Rejected("conflict", 409)
            self.inputs[slot] = StagedInput(grant, png)
        return {"size": len(png), "digest": digest}

    def bind_reference(self, slot, grant, lease_fields, reference_id, expected_digest):
        """Move one owner-scoped photo into the current Studio's edit lease."""
        scheduler = self.scheduler
        staging = scheduler.art_references
        if (staging is None or grant.stage != "reference-edit"
                or (lease_fields.get("job"), lease_fields.get("grant")) != (grant.job, grant.lease)):
            raise Rejected("stale_transfer", 409)
        with scheduler.enrollment.lock, scheduler.dispatch.conversations.transaction(write=False) as db:
            row = scheduler.authorize_slot(db, slot, grant.session, lease_fields)
            self.validate(db, slot, row, grant)
            previous = self.inputs.get(slot)
            if previous is not None:
                raise Rejected("conflict", 409)
            photo = staging.claim(db, row["owner"], grant.project, reference_id, expected_digest)
            staged = self.stage_input(slot, grant, photo.png)
            return {**staged, "dimensions": photo.size}

    def discard(self, *, job=None, project=None):
        with self.scheduler.enrollment.lock:
            for records in (self.transfers, self.inputs):
                for slot, entry in tuple(records.items()):
                    if (job is not None and entry.grant.job == job
                            or project is not None and entry.grant.project == project):
                        if records is self.transfers:
                            entry.abort()
                        del records[slot]

    def authorize(self, db, slot, session, data, grant, authorize_peer):
        if (session, data["job"], data["grant"]) != (grant.session, grant.job, grant.lease):
            raise Rejected("stale_transfer", 409)
        authorize_peer()
        row = self.scheduler.authorize_slot(db, slot, session, data)
        self.validate(db, slot, row, grant)

    def read_input(self, operation, slot, session, data, authorize_peer):
        if data.keys() != CURSOR_FIELDS or type(data["offset"]) is not int:
            raise Rejected("invalid_media")
        scheduler = self.scheduler
        with scheduler.enrollment.lock, scheduler.dispatch.conversations.transaction(write=False) as db:
            pending = self.inputs.get(slot)
            if pending is None or pending.grant.stage != INPUT_STAGES[operation]:
                raise Rejected("stale_transfer", 409)
            self.authorize(db, slot, session, data, pending.grant, authorize_peer)
            if data["offset"] != pending.offset:
                raise Rejected("invalid_media")
            end = min(pending.offset + WIRE_CHUNK, len(pending.content))
            part = base64.b64encode(pending.content[pending.offset:end]).decode()
            pending.offset = end
            complete = end == len(pending.content)
            if complete:
                del self.inputs[slot]
            return {"data": part, "offset": end, "complete": complete}

    def receive(self, slot, session, data, authorize_peer):
        if data.keys() != UPLOAD_FIELDS or not isinstance(data["data"], str):
            raise Rejected("invalid_media")
        try:
            part = base64.b64decode(data["data"], validate=True)
        except (ValueError, TypeError, binascii.Error):
            raise Rejected("invalid_media") from None
        if len(part) > WIRE_CHUNK:
            raise Rejected("invalid_media")
        scheduler = self.scheduler
        with scheduler.enrollment.lock, scheduler.dispatch.conversations.transaction(write=data["final"] is True) as db:
            transfer = self.transfers.get(slot)
            if transfer is None:
                raise Rejected("stale_transfer", 409)
            grant = transfer.grant
            if (session, data["job"], data["grant"]) != (grant.session, grant.job, grant.lease):
                raise Rejected("stale_transfer", 409)

            def current(_grant):
                self.authorize(db, slot, session, data, grant, authorize_peer)

            try:
                content = transfer.accept(grant, data["offset"], part, final=data["final"], current=current)
                if content is not None:
                    # Settlement shares the scheduler and Project transaction.
                    # Releasing the transfer never releases the Studio hold.
                    self.settle(db, slot, grant, content)
                    self.transfers.pop(slot, None)
            except Exception:
                self.close(slot, grant)
                raise
            return {"offset": data["offset"] + len(part), "complete": content is not None}
