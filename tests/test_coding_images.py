import base64
import unittest

from backend.coding_images import MAX_IMAGE_BYTES, decode_image_url, validate_parts
from backend.enrollment import Rejected
from backend.coding_image_transfer import CodingImages


class CodingImageWireTests(unittest.TestCase):
    def test_only_bounded_inline_image_references_are_accepted(self):
        self.assertEqual(decode_image_url("data:image/png;base64,eA=="), ("PNG", b"x"))
        for value in ("file:///tmp/private.png", "https://example.com/image.png",
                      "data:image/svg+xml;base64,eA==", "data:image/png;base64,%"):
            with self.subTest(value=value), self.assertRaisesRegex(Rejected, "invalid_image"):
                decode_image_url(value)
        with self.assertRaisesRegex(Rejected, "image_too_large"):
            decode_image_url("data:image/png;base64," + base64.b64encode(b"x" * (MAX_IMAGE_BYTES + 1)).decode())

    def test_only_user_and_tool_roles_can_carry_images(self):
        image = {"type": "image_url", "image_url": {"url": "data:image/png;base64,eA=="}}
        parts = [{"type": "text", "text": "Inspect this image."}, image]
        self.assertEqual(validate_parts(parts, "user"), 1)
        self.assertEqual(validate_parts(parts, "tool"), 1)
        for role in ("assistant", "system"):
            with self.assertRaisesRegex(Rejected, "invalid_image"):
                validate_parts(parts, role)
        with self.assertRaisesRegex(Rejected, "too_many_images"):
            validate_parts([image] * 13, "user")

    def test_text_reviewer_sees_image_position_without_opaque_transfer_data(self):
        from backend.coding_completion import studio_policy_request, studio_review

        image = {"type": "coding_image", "handle": "a" * 32, "digest": "b" * 64}
        message = {"role": "tool", "tool_call_id": "call-1", "content": [
            {"type": "text", "text": "Read fixture.png"}, image,
        ]}
        request = {"messages": [message], "tools": []}
        projected = studio_policy_request(request)
        self.assertEqual(projected["messages"], [{**message, "content": [
            message["content"][0], {"type": "image"},
        ]}])
        self.assertEqual(request["messages"][0]["content"][1], image)
        receipt = studio_review("reviewer", request, "answer", image_policy="pixel-reviewer")
        changed = {"messages": [{**message, "content": [message["content"][0], {
            **image, "digest": "c" * 64,
        }]}], "tools": []}
        self.assertNotEqual(receipt["input"], studio_review("reviewer", changed, "answer")["input"])

    def test_temporary_image_is_bound_to_its_conversation_and_expires(self):
        now = 100
        store = CodingImages(lambda: now)
        url = "data:image/png;base64," + base64.b64encode(b"x" * (208 * 1024)).decode()
        owner, conversation = "local-inference-api", "a" * 32
        staged = store.stage(owner, conversation, url, lifetime=60)
        handle, digest = staged["handle"], staged["digest"]
        store.verify(owner, conversation, [(handle, digest)])
        first = store.page(owner, conversation, handle, 0)
        second = store.page(owner, conversation, handle, first["cursor"])
        third = store.page(owner, conversation, handle, second["cursor"]) if second["cursor"] else {"data": ""}
        self.assertEqual(first["data"] + second["data"] + third["data"], url)
        for other_owner, other_conversation in (("browser", conversation), (owner, "b" * 32)):
            with self.assertRaisesRegex(Rejected, "unknown_image"):
                store.page(other_owner, other_conversation, handle, 0)
        with self.assertRaisesRegex(Rejected, "unknown_image"):
            store.verify(owner, conversation, [(handle, "c" * 64)])
        now += 61
        with self.assertRaisesRegex(Rejected, "unknown_image"):
            store.page(owner, conversation, handle, 0)

    def test_studio_reviews_exact_normalized_bytes_before_inference(self):
        from hashlib import sha256
        from types import SimpleNamespace
        from unittest.mock import Mock

        from agent.art_policy import ArtAssessment, digest_for
        from agent.inference_worker import InferenceWorker

        owner, conversation = "review", "a" * 32
        store = CodingImages(lambda: 0)
        url = "data:image/jpeg;base64," + base64.b64encode(b"uploaded").decode()
        staged = store.stage(owner, conversation, url, lifetime=60)
        payload = {"messages": [{"role": "tool", "content": [{"type": "coding_image", **staged}]}], "tools": []}
        normalized = b"normalized-fixture"
        verdict = ArtAssessment(minor_present="no", outcome="allow",
                                youth_in_nudity_sexualization_or_violence="no",
                                violence="none", nudity="none")
        reviewer = SimpleNamespace(
            revision="signed-checker", arm=Mock(), stop=Mock(),
            quiescent=Mock(return_value=True),
            renderer=SimpleNamespace(normalize_reference=Mock(return_value=(normalized, (1, 1)))),
            check_pixels=Mock(return_value=(verdict, digest_for("fantasy", normalized))),
        )
        def fetch(operation, fields):
            self.assertEqual(operation, "coding-image")
            self.assertEqual(fields["grant"], "current")
            return store.page(owner, conversation, fields["handle"], fields["cursor"])

        worker = InferenceWorker(None, fetch, None, None, coding_image_runtime=reviewer)
        approved, media = worker.review_coding_images(payload, {"grant": "current"}, reviewer.revision)
        reviewer.renderer.normalize_reference.assert_called_once_with(b"uploaded", coding_format="JPEG")
        reviewer.check_pixels.assert_called_once_with(normalized, "fantasy")
        reviewer.stop.assert_called_once_with()
        digest = approved["messages"][0]["content"][0]["digest"]
        self.assertEqual(digest, sha256(normalized).hexdigest())
        self.assertEqual(decode_image_url(media[staged["handle"]]), ("PNG", normalized))
        self.assertNotEqual(digest, payload["messages"][0]["content"][0]["digest"])
        with self.assertRaisesRegex(Rejected, "publication_unavailable"):
            worker.review_coding_images(payload, {"grant": "current"}, "other-checker")
        reviewer.check_pixels.return_value = (verdict, "stale")
        with self.assertRaisesRegex(Rejected, "publication_withheld"):
            worker.review_coding_images(payload, {"grant": "current"}, reviewer.revision)
