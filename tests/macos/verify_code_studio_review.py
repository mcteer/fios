"""Stage a locked, private native Flash Next trial and collect local results."""

import argparse
from functools import partial
from hashlib import sha256
import json
from pathlib import Path
import re
import shlex
import subprocess
from tempfile import TemporaryDirectory

from qualify_code_review import cases, dataset

ROOT = Path(__file__).resolve().parents[2]
HOST = "mcteer@fios-edge-a.local"
HOSTS = (HOST, "mcteer@fios-edge-b.local")
FLASH = "/Users/mcteer/Library/Application Support/fios/verified/2b879488493abdbcdc5f80ee549e643669cfa61ad842db7df79eecf3d6be1bcc"


def remote(*args, host=HOST, **options):
    return subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=6", host,
                           shlex.join(map(str, args))], check=True, **options)


def collect(args):
    # The Studio receives fixture text with opaque IDs. Labels, expected
    # behaviors and corrections stay on the Mini's grading side.
    frozen, manifest = dataset(args.holdout_version)
    suite = sha256(frozen).hexdigest()
    rows = {}
    labels = {}
    requests = {}
    if args.split == "development-validation":
        splits = ("development", "validation")
    else:
        splits = ("holdout" if args.split == "retired-holdout" else args.split,)
    for language in (args.language,) if args.language else manifest["languages"]:
        selected = (case for split in splits for case in cases(manifest, split, language))
        for case in selected:
            for arm in ("model", "combined") if args.scanner else ("model",):
                from backend.code_scanner import scan

                static = (scan(args.scanner, language, case["source"]) if arm == "combined" else [])
                for attempt in range(2 if args.split == "holdout" else 1):
                    ident = sha256(f"{language}-{case['case']}-{arm}-{attempt}".encode()).hexdigest()[:16]
                    # Within one repetition an empty scanner result yields the same
                    # model transcript as model-only. Reuse just that exact call.
                    trial = arm if static else "model"
                    request = sha256(f"{language}-{case['case']}-{trial}-{attempt}".encode()).hexdigest()[:16]
                    rows.setdefault(request, dict(id=request, language=language, source=case["source"], static=static))
                    requests[ident] = request
                    labels[ident] = {"language": language, "case": case["case"], "arm": arm, "attempt": attempt}
    execute = partial(remote, host=args.host)
    if args.reviewed_env and not re.fullmatch(r"/private/tmp/fios-011-reviewed-env\.[A-Za-z0-9]+", args.reviewed_env):
        raise ValueError("Unexpected reviewed native environment path")
    stage = execute("/usr/bin/mktemp", "-d", "/private/tmp/fios-011-review.XXXXXXXX",
                   capture_output=True, text=True, timeout=20).stdout.strip()
    if not re.fullmatch(r"/private/tmp/fios-011-review\.[A-Za-z0-9]+", stage):
        raise ValueError("Unexpected Studio stage path")
    try:
        with TemporaryDirectory(prefix="fios-011-review-pack-") as folder:
            tmp = Path(folder)
            (tmp / "trial-input.json").write_text(json.dumps(list(rows.values())))
            experiment = []
            if args.experiment_prompt:
                (tmp / "experiment-prompt.txt").write_bytes(args.experiment_prompt.read_bytes())
                experiment = ["experiment-prompt.txt"]
            archive = tmp / "trial.tar"
            dependencies = ([] if args.reviewed_env else [
                "-C", args.wheels.parent, args.wheels.name, "-C", args.lock.parent, args.lock.name,
            ])
            subprocess.run(["/usr/bin/tar", "-cf", archive, "-C", ROOT,
                            "src/agent", "src/backend", "tests/macos/run_code_review_native.py",
                            *dependencies, "-C", tmp, "trial-input.json", *experiment], check=True, timeout=90)
            with archive.open("rb") as stream:
                execute("/usr/bin/tar", "-xf", "-", "-C", stage, stdin=stream, timeout=180)
        python = stage + "/venv/bin/python"
        if args.reviewed_env:
            execute("/bin/cp", "-pR", args.reviewed_env + "/venv", stage + "/venv", timeout=120)
        else:
            execute("/opt/homebrew/bin/python3.15", "-m", "venv", stage + "/venv", timeout=75)
            execute(python, "-m", "pip", "--isolated", "--disable-pip-version-check", "install",
                    "--no-index", "--find-links", stage + "/" + args.wheels.name, "--only-binary=:all:",
                    "--require-hashes", "-r", stage + "/" + args.lock.name,
                    stdout=subprocess.DEVNULL, timeout=180)
        execute(python, "-m", "pip", "check", timeout=15)
        prompt_args = ["--experiment-prompt", stage + "/experiment-prompt.txt"] if args.experiment_prompt else []
        execute("/usr/bin/env", f"PYTHONPATH={stage}/src", "HF_HUB_OFFLINE=1", "TRANSFORMERS_OFFLINE=1",
               python, "-B", stage + "/tests/macos/run_code_review_native.py", stage, FLASH,
               stage + "/trial-input.json", stage + "/trial-output.json", "--policy", args.policy,
               "--suite", suite, *prompt_args, timeout=2400)
        result = json.loads(execute("/bin/cat", stage + "/trial-output.json", capture_output=True,
                                   timeout=15).stdout)
        collected = {row["id"]: row for row in result["results"]}
        if collected.keys() != rows.keys() or len(collected) != len(result["results"]):
            raise ValueError("Missing or duplicate native responses")
        result["results"] = [{**collected[request], "id": logical} for logical, request in requests.items()]
        result["labels"] = labels
        result["suite"] = suite
        result["native_calls"] = len(collected)
        with open(args.output, "x", opener=private_open) as report:
            json.dump(result, report)
        print(f"Collected {len(result['results'])} arm results from {len(collected)} native calls. "
              f"Peak {result['peak_bytes']} bytes.")
    finally:
        execute("/opt/homebrew/bin/python3.15", "-I", "-c", "import shutil,sys; shutil.rmtree(sys.argv[1])",
               stage, timeout=120)


def private_open(path, flags):
    import os

    return os.open(path, flags, 0o600)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("development", "validation", "development-validation", "holdout",
                                            "retired-holdout"),
                        required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--wheels", type=lambda path: Path(path).resolve(), required=True)
    parser.add_argument("--lock", type=lambda path: Path(path).resolve(), required=True)
    parser.add_argument("--policy", required=True)
    parser.add_argument("--scanner")
    parser.add_argument("--host", choices=HOSTS, default=HOST)
    parser.add_argument("--reviewed-env")
    parser.add_argument("--language", choices=("python", "javascript"))
    parser.add_argument("--experiment-prompt", type=Path)
    parser.add_argument("--holdout-version", type=int, choices=(1, 2, 3), default=1)
    args = parser.parse_args()
    if args.split == "holdout" and (args.language or args.experiment_prompt):
        parser.error("A release trial requires the serving prompt and both languages")
    collect(args)


if __name__ == "__main__":
    main()
