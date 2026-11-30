"""Collect local-only review evaluation responses on a staged Studio."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import socket
import sys
import time

from agent.code_review import ReviewOutputError, findings, messages
from agent.macos_memory import footprint, headroom
from agent.inference import generate_text
from agent.native_runtime import NativeRuntime, digest_file, environment_root, manifest_digest, verify_environment
from backend.enrollment import Rejected
from backend.model_catalog import Profile

FLASH = "2b879488493abdbcdc5f80ee549e643669cfa61ad842db7df79eecf3d6be1bcc"
ENGINE = "mlx_vlm.server"
FLOOR = 32 * 1024**3
CEILING = 160 * 1024**3


def local_config(state, pack, policy, suite):
    model = pack / "model"
    files = json.loads((pack / "model-files.json").read_text())
    if manifest_digest(files) != FLASH:
        raise ValueError("Expected the verified Flash Next pack")
    engine = Path(sys.executable)
    modules = environment_root(engine)
    package_manifest = state / "engine-files.json"
    package_manifest.write_text(json.dumps({
        file.relative_to(modules).as_posix(): digest_file(file)
        for file in modules.rglob("*") if file.is_file()
    }))
    executable = digest_file(engine)
    environment = verify_environment(engine, package_manifest, ENGINE, executable)
    profile = dict(alias="coding", host_class="m3-ultra-studio", artifact=FLASH, engine=environment,
                   template=files.get("chat_template.jinja", files.get("tokenizer_config.json")),
                   policy=policy, evaluation=suite, license="Qwen Community License 1.0",
                   context=8192, output=1024, settings={"temperature": 0})
    parsed = Profile.parse(profile)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    path = state / "review-runtime.json"
    path.write_text(json.dumps(dict(revision=parsed.revision, model=str(model), engine=str(engine), port=port,
                                    executable_sha256=executable, entry=ENGINE, model_files=files,
                                    environment_manifest=str(package_manifest), profile=profile)))
    return parsed, path


def collect(runtime, records, memory, profile, instructions):
    output = []
    peak = 0
    lowest = memory
    before, pressure = headroom(memory)
    if pressure != "normal" or before < CEILING + FLOOR:
        raise RuntimeError("Insufficient Studio headroom for isolated model trial")
    try:
        runtime.arm()

        def request(row, deadline):
            transcript = messages(row["language"], row["source"], row["static"], instructions=instructions)
            fitted = runtime.check_prompt(transcript, 7168, deadline)
            if fitted != transcript:
                raise RuntimeError("Fixture context did not fit without truncation")
            if runtime.process is None:
                runtime.launch()
            runtime.wait_ready(deadline)
            return generate_text(runtime.port, fitted, input_limit=7168, output_limit=1024,
                                 timeout=deadline - time.monotonic(), temperature=0,
                                 reject_truncated=True, local_model=str(runtime.model))

        with ThreadPoolExecutor(max_workers=1) as pool:
            for row in records:
                start = time.monotonic()
                deadline = start + 100
                task = pool.submit(request, row, deadline)
                usage = None
                try:
                    while not task.done():
                        available, pressure = headroom(memory)
                        lowest = min(available, lowest)
                        proc = runtime.process
                        if proc is not None and proc.poll() is None:
                            _, observed = footprint(proc.pid)
                            peak = max(peak, observed)
                        if (pressure != "normal" or available < FLOOR or peak > CEILING
                                or time.monotonic() >= deadline):
                            raise RuntimeError("Studio trial exceeded its measured envelope")
                        time.sleep(0.25)
                    text, usage = task.result()
                    observations = findings(text, row["source"], "model")
                except ReviewOutputError:
                    observations = []
                except Rejected as error:
                    if error.reason not in ("publication_withheld", "context_limit"):
                        runtime.stop()
                        raise
                    # Withheld or over-limit responses count as abstentions.
                    # Continue collecting the other frozen cases independently.
                    observations = []
                except BaseException:
                    runtime.stop()
                    raise
                output.append(dict(id=row["id"], elapsed_ms=int((time.monotonic() - start) * 1000),
                                   findings=observations, usage=usage))
                print("Finished local review fixture", flush=True)
    finally:
        runtime.stop()
        if not runtime.quiescent():
            raise RuntimeError("Native model process is still active")
    return {"results": output, "peak_bytes": peak, "lowest_headroom": lowest, "profile": profile.revision}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("state", type=Path)
    parser.add_argument("pack", type=Path)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--policy", required=True)
    parser.add_argument("--suite", required=True)
    parser.add_argument("--experiment-prompt", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    wire = args.input.read_bytes()
    specification = json.loads(wire)
    if not isinstance(specification, list) or not 1 <= len(specification) <= 192:
        raise ValueError("Unexpected review fixture input")
    for item in specification:
        if item.keys() != {"id", "language", "source", "static"}:
            raise ValueError("Fixture input contains grading or instruction fields")
    profile, config = local_config(args.state, args.pack, args.policy, args.suite)
    memory = int(subprocess_value("/usr/sbin/sysctl", "-n", "hw.memsize"))
    runtime = NativeRuntime(config, args.state, purpose="inference")
    instructions = args.experiment_prompt.read_text() if args.experiment_prompt else None
    result = collect(runtime, specification, memory, profile, instructions)
    with args.output.open("x", encoding="utf-8") as report:
        json.dump(result, report)


def subprocess_value(*args):
    import subprocess

    return subprocess.check_output(args, text=True, timeout=3).strip()


if __name__ == "__main__":
    main()
