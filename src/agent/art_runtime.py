"""Run pinned art stages natively with bounded process lifetimes."""

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock
import time

from backend.art_handout_renderer import HandoutRenderer
from backend.art_png import valid_png
from backend.art_storage import ART_LIMIT, require_art_space
from backend.enrollment import Rejected, private_path

from .art_policy import assess_brief
from .art_vision import LocalVisionChecker
from .native_runtime import digest_file, environment_root, manifest_digest

OFFLINE = ("(version 1)(allow default)(deny network-outbound (remote ip))"
           "(deny network-inbound (local ip))")
PATHS = {"brief_engine", "image_engine", "brief_model", "image_model", "renderer", "vision_engine",
         "vision_model", "vision_processor"}
TREES = {"brief_engine", "image_engine", "brief_model", "image_model", "vision_engine"}
VISION_PATHS = {"brief_engine", "renderer", "vision_engine", "vision_model", "vision_processor"}


def artifact_identities(paths):
    """Inventory the exact reviewed runtime and model files for an operator declaration."""
    identities = {}
    for key, path in paths.items():
        if not path.is_absolute() or path.is_symlink():
            raise ValueError("Expected absolute local art artifact")
        if key not in TREES:
            identities[key] = digest_file(path)
            continue
        root = environment_root(path) if key.endswith("_engine") and key != "vision_engine" else path
        if key == "vision_engine":
            root = path.parent
        if not root.is_dir():
            raise ValueError("Art artifact tree is missing")
        files = {}
        for member in sorted(root.rglob("*")):
            if member.is_symlink():
                raise ValueError("Art artifact contains a symbolic link")
            if member.is_file():
                files[member.relative_to(root).as_posix()] = digest_file(member)
        if key.endswith("_engine"):
            files["/executable"] = digest_file(path)
            if key != "vision_engine":
                files["/pyvenv.cfg"] = digest_file(path.parent.parent / "pyvenv.cfg")
        identities[key] = files
    return identities


class ArtRuntime:
    def __init__(self, configuration, state, *, vision_only=False):
        private_path(configuration)
        private_path(state, directory=True)
        with configuration.open("rb") as stream:
            raw = stream.read(16 * 1024 * 1024 + 1)
        if len(raw) > 16 * 1024 * 1024:
            raise ValueError("Art declaration exceeds its size limit")
        config = json.loads(raw)
        expected = VISION_PATHS if vision_only else PATHS
        if (not isinstance(config, dict) or config.keys() != {"paths", "files"}
                or any(not isinstance(config[key], dict) or config[key].keys() != expected
                       for key in ("paths", "files"))):
            raise ValueError("Invalid art runtime declaration")
        self.paths = {name: Path(path) for name, path in config["paths"].items()}
        identities = artifact_identities(self.paths)
        if identities != config["files"]:
            raise ValueError("Art artifacts changed")
        sources = {name: digest_file(Path(__file__).with_name(name)) for name in (
            "art_runtime.py", "art_engine.py", "art_policy.py", "art_vision.py", "art_workflow.py",
            "campaign_art.py", "image_profiles.toml", "head_swap.py", "harness.py", "native_executor.py",
            "z_image_edit.py", "inference_worker.py")}
        self.revision = manifest_digest({"files": identities, "source": sources})
        self.vision_only = vision_only
        self.renderer = HandoutRenderer(self.paths["renderer"], identities["renderer"])
        self.state = state
        self.lock = Lock()
        self.stopped = True
        self.processes = set()
        self.scratch = None
        self.source = Path(__file__).resolve().parents[1]

    def arm(self):
        with self.lock:
            if self.processes or self.scratch:
                raise Rejected("runtime_busy", 409)
            # Budget both input portraits, the result and the optional person mask.
            require_art_space(self.state, 3 * ART_LIMIT + 1024**2)
            self.scratch = TemporaryDirectory(prefix="a-", dir=self.state)
            self.stopped = False
            self.vision = None

    def spawn(self, args, *, pipes=False):
        with self.lock:
            if self.stopped:
                raise Rejected("fenced", 409)
            process = subprocess.Popen(
                ["/usr/bin/sandbox-exec", "-p", OFFLINE, *args], start_new_session=True,
                stdin=subprocess.PIPE if pipes else subprocess.DEVNULL,
                stdout=subprocess.PIPE if pipes else subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                cwd=self.scratch.name,
                env={"PATH": "/usr/bin:/bin", "HOME": self.scratch.name, "HF_HUB_OFFLINE": "1",
                     "PYTHONNOUSERSITE": "1", "PYTHONPATH": str(self.source), "TMPDIR": self.scratch.name})
            self.processes.add(process)
            return process

    @staticmethod
    def terminate(process):
        if process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        process.wait(timeout=5)

    def stop(self):
        with self.lock:
            self.stopped = True
            for process in tuple(self.processes):
                self.terminate(process)
            self.processes.clear()
            if self.scratch:
                self.scratch.cleanup()
                self.scratch = None

    def quiescent(self):
        with self.lock:
            return self.stopped and not self.processes and self.scratch is None

    def stage(self, operation, request, media=b""):
        if self.vision_only:
            raise Rejected("invalid_media")
        with self.lock:
            if self.stopped:
                raise Rejected("fenced", 409)
            state = self.scratch.name
        kind = "brief" if operation in {"brief", "swap"} else "image"
        encoded = json.dumps(request, ensure_ascii=True).encode()
        process = self.spawn([self.paths[kind + "_engine"], "-B", "-m", "agent.art_engine",
                              str(os.getpid()), operation, self.paths[kind + "_model"], state],
                             pipes=True)
        try:
            output, _ = process.communicate(len(encoded).to_bytes(4, "big") + encoded + media, timeout=150)
            if process.returncode or len(output) > ART_LIMIT:
                raise ValueError("Native art stage failed")
            return output
        finally:
            self.terminate(process)
            with self.lock:
                self.processes.discard(process)

    def check_brief(self, raw, style):
        return assess_brief(raw, lambda messages: (self.stage("brief", messages).decode(), None), style=style)

    def get_vision(self):
        if self.vision is None:
            with self.lock:
                if self.stopped:
                    raise Rejected("fenced", 409)
                # llama.cpp selects AF_UNIX only for a hostname ending in .sock.
                socket = Path(self.scratch.name) / "v.sock"
            if len(os.fsencode(socket)) >= 104:
                raise ValueError("Art runtime state path is too long for the vision socket")
            worker = self.spawn([self.paths["brief_engine"], "-B", "-m", "agent.art_engine",
                                 str(os.getpid()), "vision", self.paths["vision_engine"], "--host", socket, "--offline", "--cache-ram", "0",
                                 "--no-webui", "-c", "8192", "-np", "1", "-m", self.paths["vision_model"],
                                 "--mmproj", self.paths["vision_processor"]])
            checker = LocalVisionChecker(socket)
            deadline = time.monotonic() + 45
            while not checker.ready():
                if worker.poll() is not None or time.monotonic() >= deadline:
                    raise ValueError("Native vision checker failed to start")
                time.sleep(0.1)
            self.vision = checker
        return self.vision

    def check_context(self, context, style):
        return self.get_vision().check_context(context, style)

    def check_pixels(self, png, style):
        return self.get_vision().check_pixels(png, style)

    def check_reference(self, png, context, style):
        return self.get_vision().check_joint(png, context, style)

    def person_mask(self, png):
        return self.renderer.person_mask(png)

    def swap(self, portrait, character, selection, *, person_mask=None):
        mask = person_mask or b""
        request = dict(selection=selection, lengths=[len(portrait), len(character), len(mask)])
        return self.stage("swap", request, portrait + character + mask)

    def render(self, brief, size, seed):
        return self.stage("render", dict(brief=brief, size=size, seed=seed))

    def edit(self, reference, brief, size, seed):
        return self.stage("edit", dict(brief=brief, size=size, seed=seed), reference)

    @staticmethod
    def normalize(png, size):
        if not valid_png(png, size, ART_LIMIT):
            raise ValueError("Native renderer returned invalid pixels")
        return png



if __name__ == "__main__":
    import argparse

    cli = argparse.ArgumentParser(description="Inventory previously reviewed local art artifacts")
    cli.add_argument("--output", required=True, type=Path)
    for name in sorted(PATHS):
        cli.add_argument("--" + name.replace("_", "-"), required=True, type=Path)
    arguments = cli.parse_args()
    paths = {name: getattr(arguments, name) for name in sorted(PATHS)}
    files = artifact_identities(paths)
    fd = os.open(arguments.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump({"paths": {name: str(path) for name, path in paths.items()}, "files": files}, stream)
    print(f"Created private art declaration at {arguments.output}", file=sys.stderr)
