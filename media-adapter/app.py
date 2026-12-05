import base64
import json
import os
import subprocess
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STUDIOS = ["192.168.4.11:11234", "192.168.4.12:11234"]
VIDEO_MODEL = os.environ.get("FIOS_VIDEO_MODEL", "ddalcu/FastH3-Omni-MLX-Serve-8bit")
MAX_CONCURRENT_JOBS = max(1, int(os.environ.get("FIOS_MAX_CONCURRENT_JOBS", "1")))
INTERPOLATE_VIDEO = os.environ.get("FIOS_INTERPOLATE_VIDEO", "1").lower() not in {"0", "false", "no"}
TEMPORAL_SMOOTHING = os.environ.get("FIOS_TEMPORAL_SMOOTHING", "1").lower() not in {"0", "false", "no"}
VIDEO_OUTPUT_FPS = max(1, int(os.environ.get("FIOS_VIDEO_OUTPUT_FPS", "48")))
_jobs = threading.BoundedSemaphore(MAX_CONCURRENT_JOBS)
_next = 0


def studio_url():
    global _next
    host = STUDIOS[_next % len(STUDIOS)]
    _next += 1
    return f"http://{host}/v1/video/generations"


def authorize(request_handler, payload):
    model = payload.get("model")
    if model != VIDEO_MODEL:
        raise PermissionError("Video generation is not enabled for this model")
    authorization = request_handler.headers.get("Authorization")
    if not authorization:
        raise PermissionError("A LiteLLM API key is required")
    if authorization == f"Bearer {os.environ.get('LITELLM_MASTER_KEY', '')}":
        return
    req = urllib.request.Request(
        "http://litellm:4000/key/info",
        headers={"Authorization": authorization},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=10) as response:
        if response.status != 200:
            raise PermissionError("The LiteLLM API key is not authorized")


def request_studio(payload):
    req = urllib.request.Request(
        studio_url(),
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=3600) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as error:
        try:
            body = json.loads(error.read())
            detail = body.get("message") or body.get("error", {}).get("message")
        except (json.JSONDecodeError, UnicodeDecodeError):
            detail = None
        raise RuntimeError(detail or f"Studio video request failed ({error.code})") from error


def mux_video(payload):
    frames = payload.get("frames") or payload.get("video_frames")
    audio = payload.get("audio") or payload.get("audio_b64")
    frame_data = payload.get("data")
    if not frames:
        return payload
    with tempfile.TemporaryDirectory() as directory:
        frame_path = os.path.join(directory, "frames.rgb")
        with open(frame_path, "wb") as output:
            if isinstance(frames, int) and isinstance(frame_data, str):
                output.write(base64.b64decode(frame_data))
            else:
                for frame in frames:
                    raw = base64.b64decode(frame.get("data", frame) if isinstance(frame, dict) else frame)
                    output.write(raw)
        audio_path = None
        if audio:
            audio_path = os.path.join(directory, "audio.pcm")
            with open(audio_path, "wb") as output:
                output.write(base64.b64decode(audio.get("data", audio) if isinstance(audio, dict) else audio))
        output_path = os.path.join(directory, "output.mp4")
        width = str(payload.get("width", 512))
        height = str(payload.get("height", 512))
        fps = str(payload.get("fps", 25))
        ffmpeg_command = [
            "ffmpeg",
            "-y",
            "-f",
            "rawvideo",
            "-pixel_format",
            "rgb24",
            "-video_size",
            f"{width}x{height}",
            "-framerate",
            fps,
            "-i",
            frame_path,
        ]
        if audio_path:
            ffmpeg_command.extend(["-f", "s16le", "-ar", "44100", "-ac", "2", "-i", audio_path])
        frame_count = frames if isinstance(frames, int) else len(frames)
        video_filters = []
        if INTERPOLATE_VIDEO and frame_count >= 3 and float(fps) < VIDEO_OUTPUT_FPS:
            video_filters.append(f"minterpolate=fps={VIDEO_OUTPUT_FPS}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1")
        if TEMPORAL_SMOOTHING and frame_count >= 3:
            video_filters.append("tmix=frames=3:weights='1 2 1'")
        if video_filters:
            ffmpeg_command.extend(["-vf", ",".join(video_filters)])
        ffmpeg_command.extend(["-c:v", "libx264", "-pix_fmt", "yuv420p"])
        if audio_path:
            ffmpeg_command.extend(["-c:a", "aac", "-shortest"])
        else:
            ffmpeg_command.append("-an")
        ffmpeg_command.append(output_path)
        subprocess.run(ffmpeg_command, check=True, capture_output=True)
        with open(output_path, "rb") as source:
            return {"data": [{"b64_json": base64.b64encode(source.read()).decode()}]}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/v1/video/generations":
            self.send_error(404)
            return
        if not _jobs.acquire(blocking=False):
            body = json.dumps({"error": {"message": "A video generation is already in progress"}}).encode()
            self.send_response(429)
            self.send_header("Retry-After", "30")
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        try:
            self._do_post()
        finally:
            _jobs.release()

    def _do_post(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 64 * 1024 * 1024:
                raise ValueError("Video request body must be between 1 byte and 64 MiB")
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError("Video request body must be a JSON object")
            authorize(self, payload)
            result = mux_video(request_studio(payload))
            body = json.dumps(result).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except PermissionError as error:
            body = json.dumps({"error": {"message": str(error)}}).encode()
            self.send_response(403)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except Exception as error:
            body = json.dumps({"error": {"message": str(error)}}).encode()
            self.send_response(502)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    def log_message(self, *_):
        return


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8090), Handler).serve_forever()
