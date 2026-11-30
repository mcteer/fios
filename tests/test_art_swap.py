from io import BytesIO
import unittest
from unittest.mock import Mock, patch

from agent.art_policy import ArtAssessment, digest_for
from agent.art_workflow import ArtWithheld
from agent.head_swap import checked_swap, pixel_box, swap_pixels


class HeadSwapTests(unittest.TestCase):
    def test_regions_reject_empty_reversed_oversize_and_nonintegers(self):
        for box in ([0, 0, 1001, 600], [100, 200, 100, 500], [4, 8, 5, 9], [True, 0, 900, 500]):
            with self.assertRaises(ValueError):
                pixel_box(box, (80, 80))

    def test_child_source_and_mature_target_stop_before_edit(self):
        neutral = ArtAssessment(outcome="allow", minor_present="no", violence="none", nudity="none",
                                youth_in_nudity_sexualization_or_violence="no")
        portrait, character = b"portrait fixture", b"character fixture"
        runtime = Mock()
        runtime.check_brief.side_effect = lambda text, style: (neutral, digest_for(style, text))
        def check_pixels(source, style):
            changes = {"minor_present": "yes"} if source == portrait else {"violence": "painted-fantasy"}
            return neutral.model_copy(update=changes), digest_for(style, source)
        runtime.check_pixels.side_effect = check_pixels
        runtime.check_reference.side_effect = lambda data, binding, style: (neutral, digest_for(style, data, binding))
        selection = dict(mode="face", portrait_box=[10, 10, 950, 950], target_box=[200, 100, 600, 500])
        with patch("agent.head_swap.swap_pixels") as edit, self.assertRaises(ArtWithheld):
            checked_swap(portrait, character, selection, "ordinary portrait", "fantasy", runtime, lambda: None)
        edit.assert_not_called()

    def test_native_edit_changes_only_selected_pixels_and_removes_metadata(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Run with the pinned native Studio Pillow wheel")
        def png(color, size):
            stream = BytesIO()
            Image.new("RGB", size, color).save(stream, format="PNG")
            return stream.getvalue()
        portrait = png((180, 40, 20), (90, 80))
        character = png((20, 60, 180), (80, 100))
        shape = [250, 200, 750, 800]
        outputs = []
        for mode in ("head", "face"):
            result = swap_pixels(portrait, character, {"mode": mode, "portrait_box": [0, 0, 1000, 1000],
                                                      "target_box": shape}, person_mask=bytes([255]) * (90 * 80))
            with Image.open(BytesIO(result)) as decoded:
                self.assertEqual(decoded.size, (80, 100))
                self.assertFalse(decoded.info)
                for y in range(100):
                    for x in range(80):
                        if not (20 <= x < 60 and 20 <= y < 80):
                            self.assertEqual(decoded.getpixel((x, y)), (20, 60, 180))
                self.assertGreater(decoded.getpixel((40, 50))[0], 140)
            outputs.append(result)
        self.assertNotEqual(*outputs)
