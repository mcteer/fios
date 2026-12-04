"""Envelope validation for local image inputs to coding agents."""

import base64
import binascii
import re

from .enrollment import Rejected

MAX_IMAGES = 4
MAX_IMAGE_REFERENCES = 12
MAX_IMAGE_BYTES = 4 * 1024 * 1024
MAX_IMAGE_DIMENSION = 2048
MAX_IMAGE_PIXELS = 2048 * 2048
FORMATS = {"image/png": "PNG", "image/jpeg": "JPEG", "image/webp": "WEBP"}


def decode_image_url(url):
    """Return bounded inline bytes without resolving paths or making network requests."""
    if not isinstance(url, str):
        raise Rejected("invalid_image")
    prefix, separator, payload = url.partition(",")
    fmt = {f"data:{mime};base64": name for mime, name in FORMATS.items()}.get(prefix)
    if not separator or fmt is None or not payload:
        raise Rejected("invalid_image")
    if len(payload) > 4 * ((MAX_IMAGE_BYTES + 2) // 3):
        raise Rejected("image_too_large", 413)
    try:
        decoded = base64.b64decode(payload, validate=True)
    except (ValueError, binascii.Error):
        raise Rejected("invalid_image") from None
    if not decoded:
        raise Rejected("invalid_image")
    if len(decoded) > MAX_IMAGE_BYTES:
        raise Rejected("image_too_large", 413)
    return fmt, decoded


def validate_parts(parts, role):
    """Validate image-bearing user or tool content and return its image count."""
    if role not in ("user", "tool") or not isinstance(parts, list) or not 1 <= len(parts) <= 32:
        raise Rejected("invalid_image")
    count = 0
    for part in parts:
        if not isinstance(part, dict):
            raise Rejected("invalid_image")
        if (part.keys() == {"type", "text"} and part["type"] == "text"
                and isinstance(part["text"], str) and "\0" not in part["text"]):
            continue
        if (part.keys() != {"type", "image_url"} or part["type"] != "image_url"
                or not isinstance(part["image_url"], dict)
                or part["image_url"].keys() != {"url"}):
            raise Rejected("invalid_image")
        count += 1
        if count > MAX_IMAGE_REFERENCES:
            raise Rejected("too_many_images", 413)
        decode_image_url(part["image_url"]["url"])
    if not count:
        raise Rejected("invalid_image")
    return count


def staged_image_refs(messages):
    """Validate the internal handle representation and retain presentation order."""
    refs = []
    digests = {}
    for message in messages:
        if not isinstance(message, dict) or "content" not in message:
            raise Rejected("invalid_messages")
        parts = message["content"]
        if not isinstance(parts, list):
            continue
        if message.get("role") not in ("user", "tool") or not 1 <= len(parts) <= 32:
            raise Rejected("invalid_image")
        for part in parts:
            if not isinstance(part, dict):
                raise Rejected("invalid_image")
            if (part.keys() == {"type", "text"} and part["type"] == "text"
                    and isinstance(part["text"], str) and "\0" not in part["text"]):
                continue
            if (part.keys() != {"type", "handle", "digest"} or part["type"] != "coding_image"
                    or not isinstance(part["handle"], str) or not re.fullmatch(r"[a-f0-9]{32}", part["handle"])
                    or not isinstance(part["digest"], str) or not re.fullmatch(r"[a-f0-9]{64}", part["digest"])):
                raise Rejected("invalid_image")
            refs.append((part["handle"], part["digest"]))
            digest = digests.setdefault(part["handle"], part["digest"])
            if digest != part["digest"]:
                raise Rejected("invalid_image")
            if len(digests) > MAX_IMAGES or len(refs) > MAX_IMAGE_REFERENCES:
                raise Rejected("too_many_images", 413)
    return refs
