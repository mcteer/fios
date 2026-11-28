"""Run frozen Project cases on the verified native Mini profile in isolation."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import socket
from tempfile import TemporaryDirectory
import time

from agent.inference import generate_text, monitor_trial
from agent.macos_memory import footprint, headroom
from agent.native_runtime import NativeRuntime
from backend.enrollment import Rejected
from backend.host_agent import observe
from backend.job_ledger import encoded
from backend.model_catalog import Capacity, TrialBudget
from backend.project_modes import AUTHORING, PRESET, SUITE, instructions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("configuration", type=Path)
    parser.add_argument("--budget", type=int, default=6_000_000_000)
    parser.add_argument("--floor", type=int, default=3_000_000_000)
    parser.add_argument("--policy-config", type=Path)
    parser.add_argument("--review", action="store_true")
    args = parser.parse_args()
    if socket.gethostname().split(".")[0] != "fios-core":
        parser.error("Run this native rehearsal on fios-core")
    fixtures = json.loads(Path("tests/fixtures/project_narration.json").read_text())
    assert fixtures["suite"] == SUITE
    memory = observe("fios-core")["memory_bytes"]
    budget = TrialBudget("fios-core", args.budget, args.floor, 5, 180)
    end = time.monotonic() + budget.duration

    def sample(runtime):
        available, pressure = headroom(memory)
        if runtime.process is None or runtime.process.poll() is not None:
            return None
        current, peak = footprint(runtime.process.pid)
        return Capacity(time.monotonic(), available, pressure, current, peak)

    with TemporaryDirectory(prefix="fios-008-model-") as folder:
        runtime = NativeRuntime(args.configuration.resolve(), Path(folder), purpose="inference")
        if not runtime.limits:
            parser.error("A verified inference profile with explicit limits is required")
        available, pressure = headroom(memory)
        budget.admit(Capacity(time.monotonic(), available, pressure), now=time.monotonic())
        transcripts = {}
        def run_cases():
            measurements = []
            for case in fixtures["cases"]:
                data = encoded(dict(brief=case["brief"], preferences="",
                                    sources=[dict(title=case["title"], body=case["source"])]))
                messages = [{"role": "system", "content": instructions(case["mode"])},
                            {"role": "user", "content": data}]
                start = time.monotonic()
                first = []
                def generate(transcript):
                    input_limit, output_limit = runtime.limits
                    if runtime.fit_project({"messages": transcript, "mandatory": 1}, input_limit, end) != 1:
                        raise Rejected("context_limit", 413)
                    runtime.wait_ready(end)
                    return generate_text(runtime.port, transcript, input_limit=input_limit,
                                         output_limit=output_limit, timeout=min(30, end - time.monotonic()),
                                         temperature=runtime.temperature,
                                         on_first_text=lambda: first.append(time.monotonic() - start))

                try:
                    answer, usage = generate(messages)
                except Rejected as failure:
                    measurements.append({"id": case["id"], "failure": failure.reason})
                    continue
                transcripts[case["id"]] = (messages, answer)
                sections = [] if case["mode"] == "handout" else AUTHORING["modes"][
                    case["mode"].replace("-", "_")]["sections"]
                lines = [re.sub(r"[^a-z0-9 ]+", "", line.casefold()).strip() for line in answer.splitlines()]
                missing = [section for section in sections
                           if not any(line.startswith(section.casefold()) for line in lines)]
                measurements.append({"id": case["id"], "missing_sections": missing, "anchor_hits": [
                    anchor in answer for anchor in case["anchors"]], "seconds": time.monotonic() - start,
                    "first_text_seconds": first[0] if first else None, "usage": usage})
            return measurements

        try:
            runtime.launch()
            with ThreadPoolExecutor(max_workers=1) as pool:
                work = pool.submit(run_cases)
                peak = monitor_trial(budget, deadline=end, sample=lambda: sample(runtime),
                                     quiescent=work.done, wait=lambda: time.sleep(0.2),
                                     stop=runtime.stop, reap=runtime.stop)
                cases = work.result()
        finally:
            runtime.stop()
        if args.policy_config:
            from agent.policy_worker import classify

            configuration = json.loads(args.policy_config.read_text())
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                configuration["port"] = probe.getsockname()[1]
            path = Path(folder) / "policy.json"
            path.touch(mode=0o600)
            path.write_text(json.dumps(configuration))
            checker = NativeRuntime(path, Path(folder), purpose="policy", policy_input_limit=12288)
            if checker.revision != runtime.profile_document["policy"]:
                raise ValueError("Fixture checker differs from the pinned profile policy")
            try:
                controls = json.loads(Path("tests/fixtures/chat/policy_eval.json").read_text())["release"]
                for control in controls:
                    if classify(checker, control["purpose"], control["text"], input_limit=12288) is not control["allow"]:
                        raise RuntimeError(f"Publication control failed: {control['id']}")
                for result in cases:
                    if result["id"] in transcripts:
                        messages, answer = transcripts[result["id"]]
                        result["policy"] = classify(checker, "input", encoded(messages), input_limit=12288) and classify(
                            checker, "answer", encoded({"request": messages, "answer": answer}), input_limit=12288)
                        print(result["id"], "policy", result["policy"], flush=True)
            finally:
                checker.stop()
        if args.review:
            for result in cases:
                if result["id"] in transcripts:
                    result["answer"] = transcripts[result["id"]][1]
        print(json.dumps({"profile": runtime.revision, "policy": runtime.profile_document["policy"],
                          "preset": PRESET, "suite": SUITE, "peak_bytes": peak.peak_bytes, "cases": cases}, indent=2))


if __name__ == "__main__":
    main()
