"""Transfer bounded media through the enrolled Studio connection."""

import base64
from hashlib import sha256
import json
import re

from backend.art_storage import ART_LIMIT
from backend.art_transfer import WIRE_CHUNK
from backend.enrollment import Rejected


def upload_art(reporter, grant, png, *, require_current):
    if not isinstance(png, bytes) or not 1 <= len(png) <= ART_LIMIT:
        raise Rejected("invalid_media")
    for offset in range(0, len(png), WIRE_CHUNK):
        require_current()
        chunk = png[offset:offset + WIRE_CHUNK]
        end = offset + len(chunk)
        final = end == len(png)
        payload = dict(grant, node=reporter.node, session=reporter.session, version=1,
                       offset=offset, data=base64.b64encode(chunk).decode(), final=final)
        status, body = reporter.request("/v1/inference/art-upload", payload)
        reply = json.loads(body)
        if status != 200:
            raise Rejected(reply.get("reason", "transport"), status)
        if not isinstance(reply, dict) or reply.keys() != {"offset", "complete"} or (
                type(reply["offset"]) is not int or reply["offset"] != end or reply["complete"] is not final):
            raise Rejected("invalid_media")

def fetch_composition(reporter, grant, size, digest, *, require_current):
    return _fetch(reporter, "art-composition-input", grant, size, digest, 8 * 1024 * 1024, require_current)


def fetch_reference(reporter, grant, size, digest, *, require_current):
    return _fetch(reporter, "art-reference-input", grant, size, digest, ART_LIMIT, require_current)


def _fetch(reporter, route, grant, size, digest, limit, require_current):
    if (type(size) is not int or not 1 <= size <= limit
            or not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest)):
        raise Rejected("invalid_media")
    media = bytearray()
    for offset in range(0, size, WIRE_CHUNK):
        require_current()
        payload = dict(grant, node=reporter.node, session=reporter.session, version=1, offset=offset)
        status, body = reporter.request("/v1/inference/" + route, payload)
        reply = json.loads(body)
        if status != 200:
            raise Rejected(reply.get("reason", "transport"), status)
        end = min(offset + WIRE_CHUNK, size)
        if not isinstance(reply, dict) or reply.keys() != {"data", "offset", "complete"} or (
                type(reply["offset"]) is not int or reply["offset"] != end or reply["complete"] is not (end == size)):
            raise Rejected("invalid_media")
        try:
            part = base64.b64decode(reply["data"], validate=True)
        except (ValueError, TypeError):
            raise Rejected("invalid_media") from None
        if len(part) != end - offset:
            raise Rejected("invalid_media")
        media.extend(part)
    require_current()
    if sha256(media).hexdigest() != digest:
        raise Rejected("invalid_media")
    return bytes(media)
