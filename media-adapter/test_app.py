import base64
import shutil
import unittest
from unittest.mock import patch

from app import authorize, mux_video, request_studio


class Request:
    def __init__(self, authorization=None):
        self.headers = {} if authorization is None else {"Authorization": authorization}


class MediaAdapterTests(unittest.TestCase):
    def test_authorize_requires_the_installed_video_model(self):
        with self.assertRaises(PermissionError):
            authorize(Request("Bearer test"), {"model": "unapproved-model"})

    @patch("app.VIDEO_MODEL", "replacement-video-model")
    def test_authorize_uses_the_configured_video_model(self):
        with patch("app.urllib.request.urlopen") as urlopen:
            urlopen.return_value.__enter__.return_value.status = 200
            authorize(Request("Bearer test"), {"model": "replacement-video-model"})
            urlopen.assert_called_once()

    def test_authorize_requires_a_bearer_key(self):
        with self.assertRaises(PermissionError):
            authorize(Request(), {"model": "ddalcu/FastH3-Omni-MLX-Serve-8bit"})

    @patch("app.urllib.request.urlopen")
    def test_authorize_checks_litellm_key_info(self, urlopen):
        response = urlopen.return_value.__enter__.return_value
        response.status = 200
        authorize(Request("Bearer test"), {"model": "ddalcu/FastH3-Omni-MLX-Serve-8bit"})
        urlopen.assert_called_once()

    @patch.dict("app.os.environ", {"LITELLM_MASTER_KEY": "master"})
    @patch("app.urllib.request.urlopen")
    def test_authorize_accepts_the_litellm_master_key(self, urlopen):
        authorize(Request("Bearer master"), {"model": "ddalcu/FastH3-Omni-MLX-Serve-8bit"})
        urlopen.assert_not_called()

    @patch("app.urllib.request.urlopen")
    def test_studio_errors_preserve_the_provider_message(self, urlopen):
        error = __import__("urllib.error", fromlist=["HTTPError"]).HTTPError(
            "http://studio/v1/video/generations",
            500,
            "failed",
            {},
            __import__("io").BytesIO(b'{"message":"text encoder is not installed"}'),
        )
        urlopen.side_effect = error
        with self.assertRaisesRegex(RuntimeError, "text encoder is not installed"):
            request_studio({"model": "ddalcu/FastH3-Omni-MLX-Serve-8bit"})

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is required for the mux integration test")
    def test_frames_without_audio_are_muxed_into_silent_mp4(self):
        frame = base64.b64encode(bytes([255, 0, 0] * 4)).decode()
        result = mux_video({"frames": [frame], "width": 2, "height": 2, "fps": 1})
        encoded = result["data"][0]["b64_json"]
        self.assertEqual(base64.b64decode(encoded)[4:8], b"ftyp")

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is required for the mux integration test")
    def test_fast_h3_raw_frame_stream_is_muxed_into_silent_mp4(self):
        stream = base64.b64encode(bytes([255, 0, 0] * 4)).decode()
        result = mux_video({"frames": 1, "data": stream, "width": 2, "height": 2, "fps": 1})
        encoded = result["data"][0]["b64_json"]
        self.assertEqual(base64.b64decode(encoded)[4:8], b"ftyp")

    def test_raw_payload_without_frames_is_not_mislabeled_as_mp4(self):
        payload = {"audio": "AA=="}
        self.assertEqual(mux_video(payload), payload)

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is required for the mux integration test")
    def test_frames_and_pcm_audio_are_muxed_into_mp4(self):
        frame = base64.b64encode(bytes([255, 0, 0] * 4)).decode()
        pcm = base64.b64encode(bytes(4410 * 2 * 2)).decode()
        result = mux_video(
            {
                "frames": [frame],
                "audio": pcm,
                "width": 2,
                "height": 2,
                "fps": 1,
            }
        )
        encoded = result["data"][0]["b64_json"]
        self.assertEqual(base64.b64decode(encoded)[4:8], b"ftyp")


if __name__ == "__main__":
    unittest.main()
