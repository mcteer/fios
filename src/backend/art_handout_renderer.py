"""Render a private handout candidate with the reviewed native compositor."""

import base64
from hashlib import file_digest
import json
from pathlib import Path
from struct import unpack_from
import subprocess

from .art_png import valid_png
from .art_storage import ART_LIMIT
from .enrollment import Rejected

SIZE = (1600, 1200)
LIMIT = 8 * 1024 * 1024


class HandoutRenderer:
    def __init__(self, executable, expected_digest):
        path = Path(executable)
        if not path.is_absolute() or path.is_symlink() or not path.is_file():
            raise ValueError("Expected a reviewed native compositor")
        with path.open("rb") as stream:
            if file_digest(stream, "sha256").hexdigest() != expected_digest:
                raise ValueError("Handout compositor digest changed")
        self.path = path
        # A signed release supplies a private immutable binary. A changed
        # deployment must open a new renderer and checker profile.
        self.revision = expected_digest
        self.identity = path.stat()

    def _run(self, payload, *arguments):
        try:
            current = self.path.stat(follow_symlinks=False)
            if (current.st_dev, current.st_ino, current.st_ctime_ns) != (
                    self.identity.st_dev, self.identity.st_ino, self.identity.st_ctime_ns):
                raise Rejected("renderer_changed", 503)
            process = subprocess.run([self.path, *arguments], input=payload, capture_output=True, timeout=10,
                                     env={"PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8"})
        except (OSError, subprocess.TimeoutExpired):
            raise Rejected("renderer_unavailable", 503) from None
        return process

    def normalize_reference(self, raw, *, coding_format=None):
        if not isinstance(raw, bytes) or not 1 <= len(raw) <= 12 * 1024 * 1024:
            raise Rejected("invalid_media")
        arguments = ("--normalize-reference",) if coding_format is None else (
            "--normalize-coding-image", coding_format)
        process = self._run(raw, *arguments)
        png = process.stdout
        if process.returncode or len(png) < 24:
            raise Rejected("invalid_media")
        size = unpack_from(">II", png, 16)
        if max(size) > 1024 or not valid_png(png, size, ART_LIMIT):
            raise Rejected("invalid_media")
        return png, size

    def person_mask(self, png):
        if len(png) < 24:
            raise Rejected("invalid_media")
        size = unpack_from(">II", png, 16)
        if max(size) > 1024 or not valid_png(png, size, ART_LIMIT):
            raise Rejected("invalid_media")
        process = self._run(png, "--person-mask")
        if process.returncode or len(process.stdout) != size[0] * size[1]:
            raise Rejected("invalid_media")
        return process.stdout

    def render(self, title, clue, description, artwork, size):
        for value, limit in ((title, 320), (clue, 16384), (description, 512)):
            if not isinstance(value, str) or not value.strip() or "\0" in value or len(value.encode()) > limit:
                raise Rejected("invalid_handout")
        if not valid_png(artwork, size, ART_LIMIT):
            raise Rejected("invalid_media")
        request = json.dumps({"title": title, "clue": clue, "artwork": base64.b64encode(artwork).decode()})
        process = self._run(request.encode())
        if process.returncode != 0:
            if process.stderr in (b"overflow\n", b"missingGlyph\n"):
                raise Rejected("handout_text_does_not_fit", 422)
            raise Rejected("renderer_failed", 503)
        if not valid_png(process.stdout, SIZE, LIMIT):
            raise Rejected("invalid_media")

        # The checker receives the literal rendered wording, the checked
        # accessible equivalent and the renderer identity beside the PNG.
        context = json.dumps({"title": title, "clue": clue, "description": description,
                              "renderer": self.revision}, ensure_ascii=False, sort_keys=True).encode()
        return process.stdout, context
