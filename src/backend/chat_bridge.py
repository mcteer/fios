"""Container-side client for the native loopback chat service."""

from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path

from .coding_images import MAX_IMAGE_BYTES

REQUEST_LIMIT = 112 * 1024
INFERENCE_REQUEST_LIMIT = 384 * 1024
CODING_IMAGE_UPLOAD_LIMIT = 4096 + 4 * ((MAX_IMAGE_BYTES + 2) // 3)
RESPONSE_LIMIT = 5 * 1024 * 1024
REFERENCE_LIMIT = 12 * 1024 * 1024
ART_MEDIA_ACTIONS = frozenset({"project-art-image", "project-chat-art-image", "project-art-player-image",
                               "project-art-illustration-preview", "project-art-illustration-download"})


class BridgeError(ValueError):
    def __init__(self, reason, status):
        super().__init__(reason)
        self.status = status


class ChatBridge:
    def __init__(self, port, secret_file, *, route="/v1/chat"):
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("Invalid chat bridge port")
        self.port = port
        self.route = route
        with Path(secret_file).open("rb") as stream:
            self.token = stream.read(33).hex()
        if len(self.token) != 64:
            raise ValueError("Chat bridge key requires 32 bytes")

    def call(self, action, data):
        body = json.dumps({"action": action, "data": data}, ensure_ascii=True).encode("ascii")
        limit = {"inference-api-submit": INFERENCE_REQUEST_LIMIT,
                 "inference-api-image": CODING_IMAGE_UPLOAD_LIMIT}.get(action, REQUEST_LIMIT)
        if len(body) > limit:
            raise BridgeError("too_large", 413)
        png = action in ART_MEDIA_ACTIONS
        return self._post(self.route, body, {"Content-Type": "application/json"}, 30 if png else 15 if action == "project-art-illustrate" else 2, png=png)

    def upload_reference(self, project, photo):
        if not isinstance(photo, bytes) or not 1 <= len(photo) <= REFERENCE_LIMIT:
            raise BridgeError("too_large", 413)
        return self._post(self.route + "/reference", photo,
                          {"Content-Type": "application/octet-stream", "X-Art-Project": project}, 15)

    def _post(self, route, body, headers, deadline, *, png=False):
        client = HTTPConnection("127.0.0.1", self.port, timeout=deadline)
        try:
            client.request("POST", route, body, {**headers, "Authorization": "Bearer " + self.token})
            with client.getresponse() as response:
                limit = 8 * 1024**2 if png and response.status == 200 else RESPONSE_LIMIT
                wire = response.read(limit + 1)
                if len(wire) > limit:
                    raise BridgeError("unavailable", 503)
                if png and response.status == 200:
                    if response.headers.get_all("Content-Type") != ["image/png"]:
                        raise BridgeError("unavailable", 503)
                    return wire
                reply = json.loads(wire)
                if response.status != 200:
                    raise BridgeError(reply.get("reason", "unavailable"), response.status)
                return reply
        except BridgeError:
            raise
        except (OSError, HTTPException, UnicodeError, ValueError):
            raise BridgeError("unavailable", 503) from None
        finally:
            client.close()
