"""Run a pinned, network-isolated post-training attempt on an enrolled Studio."""

import argparse
import json
from math import prod
import os
from pathlib import Path
import resource
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from zipfile import ZipFile

from backend.enrollment import Rejected, elapsed, private_path
from backend.job_ledger import encoded, identifier
from backend.post_training import digest, exact, prepare, private_write, read_private, valid_digest

from .macos_memory import footprint, headroom
from .moe_watchdog import swap_used
from .native_executor import watch_parent
from .native_runtime import digest_file, environment_root

SOURCE = Path(__file__).resolve().parents[1]
CONFIG_LIMIT = 8 * 1024**2
ART_ASSISTANT_LIMIT = 512 * 1024**2


def identity(root):
    """Digest approved files, rejecting redirects and executable model code."""
    files = {}
    for entry in sorted(root.rglob("*")):
        if entry.is_symlink() or not (entry.is_dir() or entry.is_file()):
            raise ValueError("Unexpected artifact filesystem entry")
        if entry.is_file():
            files[entry.relative_to(root).as_posix()] = digest_file(entry)
    if not files:
        raise ValueError("Empty artifact")
    return digest(encoded(files).encode())


def artifact_receipts(engine, model):
    runtime = digest(encoded({
        "executable": digest_file(engine),
        "environment": identity(environment_root(engine)),
        "launcher": digest_file(Path(__file__)),
        "manifest": digest_file(SOURCE / "backend" / "post_training.py"),
    }).encode())
    return {"runtime": runtime, "base": identity(model)}


def sandbox(workspace, engine, model):
    # Deny file reads outside the system runtime and the explicitly staged inputs.
    readable = ("/Library/Apple", "/private/etc", "/opt/homebrew/Cellar", "/opt/homebrew/opt",
                str(engine.parent.parent.resolve()), str(engine.resolve().parent.parent),
                str(workspace), str(model), str(SOURCE))
    allowed = set(readable)
    allowed.update("/System/Volumes/Data" + path for path in readable if not path.startswith("/System/"))
    selectors = " ".join("(subpath " + json.dumps(path) + ")" for path in sorted(allowed))
    return ('(version 1)(allow default)(deny network*)'
            '(deny file-read-data (subpath "/Users") (subpath "/private") (subpath "/Volumes")'
            ' (subpath "/Library") (subpath "/opt") (subpath "/System/Volumes/Data"))'
            f"(allow file-read-data {selectors})(deny file-write*)"
            f"(allow file-write* (subpath {json.dumps(str(workspace))}) (literal \"/dev/null\"))")


def training_arguments(document, dataset, model, work):
    output = work / "output"
    steps = document["steps"]
    seed = document["seed"]
    if document["mode"] == "dialogue":
        return ["dialogue", "--train", "--mask-prompt", "--grad-checkpoint", "--batch-size", "1",
                "--max-seq-length", "2048", "--num-layers", "8", "--iters", str(steps),
                "--steps-per-eval", str(steps), "--save-every", str(steps), "--seed", str(seed),
                "--model", str(model), "--data", str(dataset), "--adapter-path", str(output)]
    size = sum(row["split"] == "train" for row in document["sources"])
    if steps % size:
        raise ValueError("Visual training steps must cover complete single-item epochs")
    config = {
        "model": "flux2-klein-base-4b", "model_path": str(model),
        "data": str(dataset / "train"), "seed": seed, "steps": 28, "guidance": 1.0,
        "max_resolution": 768, "gradient_checkpointing": True,
        "training_loop": {"num_epochs": steps // size, "batch_size": 1},
        "optimizer": {"name": "AdamW", "learning_rate": 0.0001},
        "checkpoint": {"output_path": str(output), "save_frequency": steps},
        "lora_layers": {"targets": [
            {"module_path": f"transformer_blocks.{{block}}.attn.{layer}",
             "blocks": {"start": 0, "end": 2}, "rank": 8}
            for layer in ("to_q", "to_k", "to_v", "to_out")]},
    }
    if "z_image_assistant" in document:
        config.update(model="z-image-turbo", steps=9, guidance=0.0)
        config["training_loop"].update(timestep_low=4, timestep_high=9)
        config["lora_layers"]["targets"] = [
            {"module_path": f"layers.{{block}}.attention.{layer}",
             "blocks": {"start": 6, "end": 20}, "rank": 8}
            for layer in ("to_q", "to_k", "to_v", "to_out.0")]
    config_path = work / "training.json"
    private_write(config_path, encoded(config).encode())
    return ["artist-z-image" if "z_image_assistant" in document else "artist", "--config", str(config_path)]


def export_weights(document, work):
    output = work / "output"
    if document["mode"] == "dialogue":
        config = json.loads(read_private(output / "adapter_config.json", 64 * 1024))
        expected = {"fine_tune_type": "lora", "num_layers": 8,
                    "lora_parameters": {"rank": 8, "dropout": 0.0, "scale": 20.0}}
        if not isinstance(config, dict) or any(config.get(key) != value for key, value in expected.items()):
            raise ValueError("Unexpected MLX-LM adapter configuration")
        return {"adapters.safetensors": read_private(output / "adapters.safetensors", 256 * 1024**2),
                "adapter_config.json": encoded(expected).encode()}
    number = f"{document['steps']:07d}"
    checkpoint = output / "checkpoints" / (number + "_checkpoint.zip")
    private_path(checkpoint)
    with ZipFile(checkpoint) as archive:
        name = number + "_adapter.safetensors"
        info = archive.getinfo(name)
        if not 8 < info.file_size <= 256 * 1024**2:
            raise ValueError("Invalid visual adapter size")
        # Never unpack optimizer, examples, cached data, configs or archive paths.
        return {"adapter.safetensors": archive.read(info)}


def check_weights(files):
    for name, raw in files.items():
        if not name.endswith(".safetensors"):
            continue
        length = int.from_bytes(raw[:8], "little")
        if not 2 <= length <= min(1024 * 1024, len(raw) - 8):
            raise ValueError("Invalid adapter header")
        header = json.loads(raw[8:8 + length])
        if not isinstance(header, dict):
            raise ValueError("Invalid tensor header")
        tensors = {key: value for key, value in header.items() if key != "__metadata__"}
        sizes = {"F16": 2, "BF16": 2, "F32": 4, "F64": 8, "I32": 4, "I64": 8}
        offsets = []
        for tensor in tensors.values():
            if not exact(tensor, {"dtype", "shape", "data_offsets"}):
                raise ValueError("Invalid tensor")
            dtype, shape, bounds = tensor["dtype"], tensor["shape"], tensor["data_offsets"]
            if (not isinstance(dtype, str) or dtype not in sizes or not isinstance(shape, list)
                    or len(shape) > 4 or any(type(n) is not int or not 1 <= n <= 1_000_000 for n in shape)
                    or not isinstance(bounds, list) or len(bounds) != 2
                    or any(type(n) is not int for n in bounds)
                    or bounds[1] - bounds[0] != prod(shape) * sizes[dtype]):
                raise ValueError("Invalid adapter tensor shape or byte count")
            offsets.append(bounds)
        offsets.sort()
        end = 0
        for start, stop in offsets:
            if type(start) is not int or type(stop) is not int or start != end or stop <= start:
                raise ValueError("Invalid adapter tensor offsets")
            end = stop
        if not tensors or end != len(raw) - 8 - length or any(
                not name.endswith((".lora_a", ".lora_b", ".lora_A.weight", ".lora_B.weight", ".alpha"))
                for name in tensors):
            raise ValueError("Expected adapter-only tensors")


def verify_candidate(directory, specialist, model_digest):
    """Verify the candidate file set and bind it to the exact base."""
    private_path(directory, directory=True)
    raw = read_private(directory / "manifest.json", 8192)
    candidate = digest(raw)
    manifest = json.loads(raw)
    files = {"adapter.safetensors"} if specialist == "artist" else {"adapters.safetensors", "adapter_config.json"}
    if (directory.name != candidate or not exact(manifest, {"trial", "job", "base", "specialist", "files"})
            or manifest["specialist"] != specialist or manifest["base"] != model_digest
            or not valid_digest(manifest["trial"]) or not exact(manifest["files"], files)
            or {path.name for path in directory.iterdir()} != files | {"manifest.json"}):
        raise ValueError("Adapter does not match the frozen candidate")
    weights = {name: read_private(directory / name, 256 * 1024**2 if name.endswith(".safetensors") else 65536)
               for name in files}
    if {name: digest(data) for name, data in weights.items()} != manifest["files"]:
        raise ValueError("Candidate files changed")
    check_weights(weights)
    return candidate


class TrainingRuntime:
    """A single immutable training configuration staged on one Studio."""

    def __init__(self, configuration, state, slot, memory):
        config = json.loads(read_private(configuration, CONFIG_LIMIT))
        fields = {"trial", "sources", "engine", "model"}
        if not (exact(config, fields) or exact(config, fields | {"z_image_assistant"})):
            raise ValueError("Invalid training configuration")
        self.trial = prepare(config["sources"], config["trial"])
        self.document = json.loads(self.trial.frozen)
        expected_assistant = self.document.get("z_image_assistant")
        self.assistant = None
        if "z_image_assistant" in config:
            self.assistant = Path(config["z_image_assistant"])
            if not self.assistant.is_absolute() or not expected_assistant:
                raise ValueError("Unbound Z-Image training assistant")
            self.verify_assistant()
        elif expected_assistant:
            raise ValueError("Missing Z-Image training assistant")
        self.revision = self.trial.revision
        self.budget = self.document["limits"]
        sources = sorted({row["rights"]["evidence"] for row in self.document["sources"]})
        self.lineage = digest(encoded({"sources": sources, "expires": self.trial.expires}).encode())
        if slot != self.budget["slot"]:
            raise ValueError("Training placement does not match the staged trial")
        self.engine = Path(config["engine"])
        self.model = Path(config["model"]).resolve(strict=True)
        if not self.engine.is_absolute() or not self.engine.is_file():
            raise ValueError("Expected a local Python runtime")
        self.memory = memory
        self.state = Path(state).resolve(strict=True) / "post-training"
        self.state.mkdir(mode=0o700, exist_ok=True)
        private_path(self.state, directory=True)
        self.process = None
        self.scratch = None
        self.verify_runtime()

    def verify_runtime(self):
        if artifact_receipts(self.engine, self.model) != {key: self.document[key] for key in ("runtime", "base")}:
            raise ValueError("Staged runtime or base digest changed")

    def verify_assistant(self):
        assistant = read_private(self.assistant, ART_ASSISTANT_LIMIT)
        if digest(assistant) != self.document["z_image_assistant"]:
            raise ValueError("Staged Z-Image training assistant changed")
        return assistant

    def check_budget(self, work=None):
        available, pressure = headroom(self.memory)
        if (pressure != "normal" or available < self.budget["headroom"]
                or shutil.disk_usage(self.state).free < self.budget["free_disk"]
                or time.time() >= self.trial.expires):
            raise Rejected("training_budget", 409)
        if work is not None:
            used = sum(path.lstat().st_size for path in work.rglob("*") if path.is_file())
            if used > self.budget["bytes"]:
                raise Rejected("training_budget", 409)

    def eligible(self, offer):
        return (self.revision == offer["profile"] and self.quiescent()
                and offer["training"] == {"seconds": self.budget["seconds"], "headroom": self.budget["headroom"]})

    def fit(self, offer, current):
        job = identifier(offer["job"])
        deadline = elapsed() + self.budget["seconds"]
        baseline_swap = swap_used()
        self.check_budget()
        peak = 0
        started = elapsed()
        # Intentionally one attempt per frozen manifest even after an older
        # controller snapshot is restored. A failed attempt needs a new freeze.
        receipt = self.state / (self.revision + ".attempt")
        private_write(receipt, job.encode())
        self.scratch = TemporaryDirectory(dir=self.state, prefix="trial-")
        work = Path(self.scratch.name)
        try:
            dataset = work / "data"
            self.trial.materialize(dataset, checkpoint=current)
            if self.assistant is not None:
                private_write(work / "z-image-assistant.safetensors", self.verify_assistant())
            command = training_arguments(self.document, dataset, self.model, work)
            current()
            self.check_budget(work)
            self.process = subprocess.Popen(
                ["/usr/bin/sandbox-exec", "-p", sandbox(work, self.engine, self.model),
                 str(self.engine), "-B", "-m", "agent.post_training", "child",
                 str(os.getpid()), str(self.budget["bytes"]), *command],
                cwd=work, start_new_session=True, umask=0o077,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env={"PATH": "/usr/bin:/bin", "HOME": str(work), "TMPDIR": str(work),
                     "HF_HOME": str(work / "hf"), "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
                     "PYTHONPATH": str(SOURCE), "PYTHONNOUSERSITE": "1", "WANDB_MODE": "disabled"})
            while True:
                try:
                    result = self.process.wait(timeout=1)
                    break
                except subprocess.TimeoutExpired:
                    if elapsed() >= deadline:
                        raise TimeoutError("Training deadline")
                    current()
                    if swap_used() > baseline_swap:
                        raise Rejected("training_swap_growth", 409)
                    peak = max(peak, footprint(self.process.pid)[1])
                    self.check_budget(work)
            current()
            self.check_budget(work)
            if result != 0 or elapsed() >= deadline:
                raise ValueError("Native trainer failed or exceeded its deadline")
            if swap_used() > baseline_swap:
                raise Rejected("training_swap_growth", 409)
            weights = export_weights(self.document, work)
            check_weights(weights)
            manifest = dict(trial=self.revision, job=job, base=self.document["base"],
                            specialist=self.document["specialist"], files={k: digest(v) for k, v in weights.items()})
            candidate = digest(encoded(manifest).encode())
        finally:
            self.stop()
        current()
        self.check_budget()
        # The serving path has no access to this private evaluation directory.
        with TemporaryDirectory(dir=self.state, prefix="export-") as staging:
            path = Path(staging) / "candidate"
            path.mkdir(mode=0o700)
            for name, raw in weights.items():
                private_write(path / name, raw)
            private_write(path / "manifest.json", encoded(manifest).encode())
            observations = {"peak_bytes": peak or None, "seconds": round(elapsed() - started, 3),
                            "minimum_disk_bytes": self.budget["free_disk"],
                            "maximum_seconds": self.budget["seconds"]}
            # Metrics summarize the attempt without changing the candidate identity.
            path.rename(self.state / candidate)
            private_write(self.state / (candidate + ".observations"), encoded(observations).encode())
        return candidate

    def stop(self):
        if self.process is not None:
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            self.process.wait(timeout=5)
            self.process = None
        if self.scratch is not None:
            self.scratch.cleanup()
            self.scratch = None

    def quiescent(self):
        return self.process is None and self.scratch is None


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "child":
        parent, maximum, kind, *arguments = sys.argv[2:]
        if os.getppid() != int(parent) or os.getpgrp() != os.getpid():
            raise SystemExit(1)
        watch_parent(int(parent))
        resource.setrlimit(resource.RLIMIT_FSIZE, (int(maximum), int(maximum)))
        if kind == "dialogue":
            from mlx_lm.lora import main as train
        elif kind in ("artist", "artist-z-image"):
            from mflux.models.common.cli.train import main as train
            if kind == "artist-z-image":
                from mflux.models.common.training.runner import TrainingRunner

                TrainingRunner.ZIMAGE_TURBO_TRAINING_ADAPTER = str(Path.cwd() / "z-image-assistant.safetensors")
        else:
            raise ValueError("Invalid native trainer")
        sys.argv[1:] = arguments
        train()
        return
    cli = argparse.ArgumentParser(description="Validate a private post-training trial without starting it")
    commands = cli.add_subparsers(dest="action", required=True)
    artifacts = commands.add_parser("fingerprint")
    artifacts.add_argument("engine", type=Path)
    artifacts.add_argument("model", type=Path)
    preflight = commands.add_parser("preflight")
    preflight.add_argument("configuration", type=Path)
    args = cli.parse_args()
    if args.action == "fingerprint":
        print(encoded(artifact_receipts(args.engine.absolute(), args.model.resolve(strict=True))))
        return
    config = json.loads(read_private(args.configuration, CONFIG_LIMIT))
    slot = config["trial"]["limits"]["slot"]
    with TemporaryDirectory(prefix="fios-training-preflight-") as temporary:
        runtime = TrainingRuntime(args.configuration, Path(temporary), slot, 0)
        print(encoded({"trial": runtime.revision, **runtime.budget}))


if __name__ == "__main__":
    main()
