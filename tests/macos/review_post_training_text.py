"""Generate a private comparison sample from a frozen text adapter."""

import argparse
from contextlib import redirect_stdout
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib

from agent.native_executor import watch_parent
from agent.post_training import artifact_receipts, sandbox, verify_candidate
from backend.enrollment import private_path
from backend.post_training import exact, private_write, read_private, text

SOURCE = Path(__file__).resolve().parents[2] / "src"
MAXIMUM = 64 * 1024


def child(parent, model, adapter):
    if os.getppid() != int(parent) or os.getpgrp() != os.getpid():
        raise SystemExit(1)
    watch_parent(int(parent))
    import mlx.core as mx
    from mlx_lm import generate, load

    data = json.loads(sys.stdin.buffer.read(MAXIMUM + 1))
    mx.random.seed(data["seed"])
    with redirect_stdout(sys.stderr):
        model, tokenizer = load(model, adapter_path=adapter or None)
        prompt = tokenizer.apply_chat_template(data["messages"], tokenize=False,
                                               add_generation_prompt=True, enable_thinking=False)
        answer = generate(model, tokenizer, prompt=prompt, max_tokens=1024, verbose=False)
    print(answer, end="")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("config", "case", "output"):
        cli.add_argument("--" + name, required=True, type=Path)
    args = cli.parse_args()
    private_path(args.output.parent, directory=True)
    config = json.loads(read_private(args.config, MAXIMUM))
    if not exact(config, {"engine", "model", "runtime", "base", "candidate"}):
        cli.error("Invalid text review deployment")
    case = json.loads(read_private(args.case, MAXIMUM))
    if (not exact(case, {"seed", "messages"}) or type(case["seed"]) is not int
            or not 0 <= case["seed"] < 2**32 or not isinstance(case["messages"], list)
            or not 1 <= len(case["messages"]) <= 25 or len(case["messages"]) % 2 == 0):
        cli.error("Invalid frozen text case")
    for index, message in enumerate(case["messages"]):
        if (not exact(message, {"role", "content"}) or message["role"] != ("user", "assistant")[index % 2]
                or not text(message["content"], 8192)):
            cli.error("Invalid review dialogue")
    engine, model = Path(config["engine"]).absolute(), Path(config["model"]).resolve(strict=True)
    if artifact_receipts(engine, model) != {key: config[key] for key in ("base", "runtime")}:
        cli.error("Review artifacts changed")
    adapter = Path(config["candidate"]).resolve(strict=True) if config["candidate"] else None
    candidate = verify_candidate(adapter, "narrator", config["base"]) if adapter is not None else None
    preset = SOURCE / "agent" / "dm_conversation.toml"
    system = tomllib.loads(preset.read_text())["instruction"]
    case["messages"].insert(0, {"role": "system", "content": system})
    with TemporaryDirectory(prefix="fios-text-review-") as temp:
        workspace = Path(temp).resolve()
        # Copy only the verified adapter pair into the child's private view.
        adapter_path = ""
        if adapter is not None:
            for name, limit in (("adapter_config.json", MAXIMUM), ("adapters.safetensors", 256 * 1024**2)):
                private_write(workspace / name, read_private(adapter / name, limit))
            adapter_path = str(workspace)
        script = workspace / "review.py"
        private_write(script, Path(__file__).read_bytes())
        process = subprocess.Popen(
            ["/usr/bin/sandbox-exec", "-p", sandbox(workspace, engine, model), str(engine), "-B", str(script),
             "child", str(os.getpid()), str(model), adapter_path],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            cwd=workspace, start_new_session=True, env={"HOME": str(workspace), "PATH": "/usr/bin:/bin",
                "PYTHONPATH": str(SOURCE), "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"},
        )
        try:
            import signal

            output, _ = process.communicate(json.dumps(case).encode(), timeout=120)
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait(timeout=5)
        if process.returncode or not 1 <= len(output) <= MAXIMUM:
            raise ValueError("Native comparison failed")
        private_write(args.output, output)
    print(json.dumps({"candidate": candidate, "base": config["base"], "state": "private_evaluation_only"}))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "child":
        child(*sys.argv[2:])
    else:
        main()
