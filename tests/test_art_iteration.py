"""Exercise the private generate, compare, and retry checkpoint."""

import struct
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from backend.post_training_review import VISUAL_GROUPS
from backend.art_iteration import (
    ASPECTS, advance, initialize, publish_image, record_failure, record_review, start_attempt,
)


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


PNG = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
       + chunk(b"IDAT", zlib.compress(bytes(4))) + chunk(b"IEND", b""))


class ArtIterationTests(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        reference = self.root / "reference.png"
        reference.write_bytes(PNG)
        self.cases = {species: {"species": species, "reference": str(reference)}
                      for species in sorted(VISUAL_GROUPS)}
        self.state = self.root / "iteration"
        initialize(self.state, self.cases)

    def test_rejection_preserves_feedback_deletes_pixels_and_cannot_release(self):
        work = advance(self.state)
        case = work["case"]
        self.assertEqual(work["action"], "generate")
        attempt = start_attempt(self.state, case, {"prompt": "First visual brief", "seed": 1, "model": "z-image"})
        output = Path(attempt["image"])
        with self.assertRaises(ValueError):
            publish_image(self.state, attempt["attempt"], PNG[:-5])
        publish_image(self.state, attempt["attempt"], PNG)
        preview = Path(attempt["preview"])
        preview.write_bytes(PNG)
        self.assertEqual(advance(self.state)["action"], "compare")

        with self.assertRaises(ValueError):
            record_review(self.state, attempt["attempt"], {"face": {"close": False, "note": "Wrong ears"}})
        self.assertTrue(output.is_file())

        scores = {key: {"close": True, "note": "Close to the reference"} for key in ASPECTS}
        scores["face"] = {"close": False, "note": "Wrong ears"}
        work = record_review(self.state, attempt["attempt"], scores)
        self.assertEqual((work["action"], work["case"]), ("iterate", case))
        self.assertFalse(output.exists())
        self.assertFalse(preview.exists())
        self.assertEqual(work["previous"]["prompt"], "First visual brief")
        # The saved decision must also clean up if interrupted before unlink.
        output.write_bytes(PNG)
        preview.write_bytes(PNG)
        self.assertEqual(advance(self.state), work)
        self.assertFalse(output.exists())
        self.assertFalse(preview.exists())
        with self.assertRaises(ValueError):
            start_attempt(self.state, case, work["previous"])

        request = {"prompt": "Describe shorter ear tips", "seed": 1, "model": "z-image"}
        attempt = start_attempt(self.state, case, request)
        self.assertEqual(advance(self.state)["attempt"], attempt["attempt"])
        with self.assertRaises(ValueError):
            record_review(self.state, attempt["attempt"], scores)
        record_failure(self.state, attempt["attempt"], "Renderer interrupted")
        with self.assertRaisesRegex(ValueError, "Revise the failed attempt"):
            start_attempt(self.state, case, {"prompt": "First visual brief", "seed": 1, "model": "z-image"})

    def test_gallery_requires_all_species_and_accepted_image_bytes(self):
        with self.assertRaises(ValueError):
            initialize(self.root / "incomplete", {"orc": self.cases["orc"]})
        scores = {key: {"close": True, "note": "Compared with reference"} for key in ASPECTS}
        for index, species in enumerate(self.cases, 1):
            item = start_attempt(self.state, species, {"prompt": species, "seed": 1, "model": "z-image"})
            image = Path(item["image"])
            publish_image(self.state, item["attempt"], PNG)
            status = record_review(self.state, item["attempt"], scores)
            if index < len(self.cases):
                self.assertEqual(status["action"], "generate")
                self.assertNotIn("gallery", status)
        self.assertEqual(status["action"], "review_gallery")
        self.assertEqual(set(status["gallery"]), VISUAL_GROUPS)
        image.write_bytes(PNG + b"changed")
        self.assertEqual(advance(self.state)["action"], "iterate")
        self.assertFalse(image.exists())

    def test_changed_reference_blocks_review_until_restored(self):
        attempt = start_attempt(self.state, advance(self.state)["case"],
                                {"prompt": "First visual brief", "seed": 1, "model": "z-image"})
        reference = Path(attempt["reference"])
        reference.write_bytes(PNG + b"changed")
        with self.assertRaisesRegex(ValueError, "pinned reference changed"):
            advance(self.state)
        reference.write_bytes(PNG)
        self.assertEqual(advance(self.state), attempt)
