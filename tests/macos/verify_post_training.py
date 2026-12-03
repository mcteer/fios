"""Rehearse the native child sandbox on the Mini with disposable data."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from agent.post_training import TrainingRuntime, artifact_receipts, sandbox
from agent.native_runtime import environment_root
from backend.post_training import private_write


FAKE_TRAINER = """
import json
from pathlib import Path
import sys

args = sys.argv
data = Path(args[args.index("--data") + 1])
assert {path.name for path in data.iterdir()} == {"train.jsonl", "valid.jsonl"}
assert "sealed" not in (data / "train.jsonl").read_text()
output = Path(args[args.index("--adapter-path") + 1])
output.mkdir()
header = json.dumps({"example.lora_a": {"dtype": "F32", "shape": [1, 1], "data_offsets": [0, 4]},
                     "example.lora_b": {"dtype": "F32", "shape": [1, 1], "data_offsets": [4, 8]}}).encode()
(output / "adapters.safetensors").write_bytes(len(header).to_bytes(8, "little") + header + b"\\0" * 8)
(output / "adapter_config.json").write_text(json.dumps({
    "fine_tune_type": "lora", "num_layers": 8,
    "lora_parameters": {"rank": 8, "dropout": 0.0, "scale": 20.0},
    "model": "/private/fixture/model"
}))

def main():
    return None
"""


def adapter_rehearsal(workspace):
    # This exercises the actual process, data path, sandbox and exporter using
    # a tiny substitute for the expensive native optimizer.
    python = workspace / "engine" / "bin" / "python"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(workspace / "engine")],
                   check=True, timeout=15)
    package = environment_root(python) / "mlx_lm"
    package.mkdir()
    (package / "lora.py").write_text(FAKE_TRAINER)
    model, data = workspace / "model", workspace / "data"
    model.mkdir(mode=0o700)
    private_write(model / "config.json", b"{}")
    data.mkdir(mode=0o700)
    rows = []
    for split in ("train", "validation"):
        sample = json.dumps({"messages": [{"role": "user", "content": f"Describe a {split} gate."},
                                         {"role": "assistant", "content": "The gate opens onto a wooded road."}]}).encode()
        filename = split + ".json"
        private_write(data / filename, sample)
        rows.append(dict(id=split, families=[split], split=split, lore=["places"],
                         rights=dict(source="Original synthetic rehearsal", attribution="fios fixture",
                                     purposes=[split], evidence="d" * 64, expires=2**31),
                         files={"dialogue": [filename, sha256(sample).hexdigest()]}))
    identity = artifact_receipts(python, model)
    trial = dict(version=1, specialist="narrator", mode="dialogue", **identity,
                 comparators={"base": identity["base"], "current": "e" * 64},
                 rubric="c" * 64, final="a" * 64, final_families=["b" * 64],
                 baseline="e" * 64, seed=1, steps=1, sources=rows,
                 limits=dict(seconds=30, bytes=1024**2, attempts=1, headroom=128 * 1024**2,
                             free_disk=1024**3, slot="studio-a"))
    configuration = workspace / "reviewed.json"
    private_write(configuration, json.dumps(dict(trial=trial, sources=str(data),
                                                   engine=str(python), model=str(model))).encode())
    memory = int(subprocess.check_output(["/usr/sbin/sysctl", "-n", "hw.memsize"], timeout=2))
    runtime = TrainingRuntime(configuration, workspace, "studio-a", memory)
    candidate = runtime.fit({"job": "e" * 32}, lambda: None)
    candidate_root = runtime.state / candidate
    assert (candidate_root / "adapters.safetensors").is_file()
    assert "model" not in json.loads((candidate_root / "adapter_config.json").read_text())
    assert runtime.quiescent() and not list(runtime.state.glob("trial-*"))
    try:
        runtime.fit({"job": "b" * 32}, lambda: None)
    except FileExistsError:
        return
    raise RuntimeError("The staged revision executed twice")


def main():
    if sys.platform != "darwin":
        raise SystemExit("This rehearsal requires macOS")
    with TemporaryDirectory(prefix="fios-fit-") as trial, TemporaryDirectory(prefix="fios-eval-") as final:
        workspace = Path(trial).resolve()
        sentinel = Path(final).resolve() / "sealed-case.json"
        sentinel.write_text("separate evaluator")
        engine = Path(sys.executable)
        child = """
from pathlib import Path
import socket, sys
workspace, sentinel = map(Path, sys.argv[1:])
(workspace / 'adapter-probe').write_text('work is writable')
for action in (sentinel.read_text, lambda: sentinel.write_text('changed'),
               lambda: socket.create_connection(('127.0.0.1', 1), timeout=1)):
    try:
        action()
    except PermissionError:
        continue
    raise SystemExit(3)
"""
        subprocess.run(
            ["/usr/bin/sandbox-exec", "-p", sandbox(workspace, engine, workspace),
             sys.executable, "-B", "-c", child, str(workspace), str(sentinel)], check=True,
            cwd=workspace, env={"HOME": str(workspace), "PATH": "/usr/bin:/bin"},
            stdin=subprocess.DEVNULL, timeout=10,
        )
        if not (workspace / "adapter-probe").is_file() or sentinel.read_text() != "separate evaluator":
            raise RuntimeError("Unexpected sandbox side effects")
    print("Native sandbox denied sealed-suite reads, external writes and outbound connections.")
    with TemporaryDirectory(prefix="fios-training-probe-") as workspace:
        adapter_rehearsal(Path(workspace).resolve())
    print("The native rehearsal exported only the adapter, cleaned scratch and rejected replay.")


if __name__ == "__main__":
    main()
