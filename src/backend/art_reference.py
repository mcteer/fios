"""Short-lived photos for one private Project edit."""

from dataclasses import dataclass
from hashlib import sha256
import secrets
from threading import RLock

from .art_png import valid_png
from .art_storage import ART_LIMIT
from .enrollment import Rejected
from .job_ledger import identifier

# A global memory budget keeps transient photos out of checkpoints and prevents
# multiple owners or campaigns from filling the controller's working memory.
CACHE_LIMIT = 64 * 1024 * 1024
UPLOAD_LIFETIME = 300


@dataclass(frozen=True, slots=True)
class Reference:
    png: bytes
    size: tuple[int, int]
    digest: str
    expires: float


class ReferenceStaging:
    def __init__(self, projects, normalize, clock):
        self.projects = projects
        self.normalize = normalize
        self.clock = clock
        self._photos = {}
        self._lock = RLock()

    def _owned_campaign(self, db, owner, project):
        row = self.projects.owned(db, owner, project)
        if row["kind"] not in ("campaign", "general"):
            raise Rejected("unknown_project", 404)

    def stage(self, owner, project, raw):
        with self.projects.chats.transaction(write=False) as db:
            self._owned_campaign(db, owner, project)
            incarnation = self.projects.chats.jobs.incarnation(db)
        png, size = self.normalize(raw)
        if max(size) > 1024 or not valid_png(png, size, ART_LIMIT):
            raise Rejected("invalid_media")
        digest = sha256(png).hexdigest()
        with self.projects.chats.transaction(write=False) as db, self._lock:
            self._owned_campaign(db, owner, project)
            if incarnation != self.projects.chats.jobs.incarnation(db):
                raise Rejected("ledger_changed", 409)
            self.expire()
            if sum(len(photo.png) for photo in self._photos.values()) + len(png) > CACHE_LIMIT:
                raise Rejected("quota", 429)
            reference = secrets.token_hex(16)
            self._photos[(incarnation, owner, project, reference)] = Reference(
                png, tuple(size), digest, self.clock() + UPLOAD_LIFETIME)
            return {"reference": reference, "digest": digest, "size": list(size)}

    def verify(self, db, owner, project, reference, expected_digest):
        self._owned_campaign(db, owner, project)
        scope = (self.projects.chats.jobs.incarnation(db), owner, project, identifier(reference))
        with self._lock:
            self.expire()
            photo = self._photos.get(scope)
            if photo is None or photo.digest != expected_digest:
                raise Rejected("unknown_reference", 404)

            return photo.size

    def claim(self, db, owner, project, reference, expected_digest):
        """Consume once inside the caller's already verified edit authority.

        The caller checks current Project, job and Studio lease before claim.
        The returned photo passes directly to grant-bound transport.
        """
        self._owned_campaign(db, owner, project)
        scope = (self.projects.chats.jobs.incarnation(db), owner, project, identifier(reference))
        with self._lock:
            self.expire()
            photo = self._photos.get(scope)
            if photo is None or photo.digest != expected_digest:
                raise Rejected("unknown_reference", 404)
            del self._photos[scope]
            return photo

    def discard_project(self, project):
        with self._lock:
            for key in tuple(self._photos):
                if key[2] == project:
                    del self._photos[key]

    def expire(self):
        with self._lock:
            now = self.clock()
            for key, photo in tuple(self._photos.items()):
                if photo.expires <= now:
                    del self._photos[key]
