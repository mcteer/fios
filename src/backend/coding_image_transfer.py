"""Short-lived coding images keyed by the inference conversation that supplied them."""

from dataclasses import dataclass
from hashlib import sha256
from threading import RLock
import secrets

from .coding_images import MAX_IMAGES, decode_image_url
from .enrollment import Rejected
from .job_ledger import identifier, integer

# Four maximum-size images fit in the worker's 128-frame media lane.
IMAGE_PAGE_BYTES = 256 * 1024
CACHE_BYTES = 64 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class CodingImage:
    url: str
    digest: str
    expires: float


class CodingImages:
    """Retain inline images separately from the persistent text transcript."""

    def __init__(self, clock):
        self.clock = clock
        self.lock = RLock()
        self.images = {}

    def expire(self):
        now = self.clock()
        for key, image in tuple(self.images.items()):
            if image.expires <= now:
                del self.images[key]

    def stage(self, owner, conversation, url, *, lifetime):
        identifier(conversation)
        _, data = decode_image_url(url)
        with self.lock:
            self.expire()
            if sum(key[:2] == (owner, conversation) for key in self.images) >= MAX_IMAGES:
                raise Rejected("too_many_images", 413)
            if sum(len(image.url) for image in self.images.values()) + len(url) > CACHE_BYTES:
                raise Rejected("image_capacity", 429)
            handle = secrets.token_hex(16)
            digest = sha256(data).hexdigest()
            self.images[owner, conversation, handle] = CodingImage(url, digest, self.clock() + lifetime)
            return {"handle": handle, "digest": digest}

    def page(self, owner, conversation, handle, cursor):
        identifier(handle)
        with self.lock:
            self.expire()
            image = self.images.get((owner, conversation, handle))
            if image is None:
                raise Rejected("unknown_image", 404)
            cursor = integer(cursor, 0, len(image.url) - 1)
            end = min(cursor + IMAGE_PAGE_BYTES, len(image.url))
            return {"data": image.url[cursor:end], "digest": image.digest,
                    "cursor": end if end < len(image.url) else None}

    def verify(self, owner, conversation, refs):
        with self.lock:
            self.expire()
            for handle, digest in refs:
                image = self.images.get((owner, conversation, handle))
                if image is None or image.digest != digest:
                    raise Rejected("unknown_image", 404)

    def discard(self, owner, conversation):
        with self.lock:
            for key in tuple(self.images):
                if key[:2] == (owner, conversation):
                    del self.images[key]
