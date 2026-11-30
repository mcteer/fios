"""Container entry point. The source is input to the parser only."""

import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

EXTENSIONS = {"python": "py", "javascript": "js"}
MAX_SOURCE = 16_384


def main():
    extension = EXTENSIONS[sys.argv[1]]
    source = sys.stdin.buffer.read(MAX_SOURCE + 1)
    if not source or len(source) > MAX_SOURCE:
        raise ValueError("invalid source length")
    with TemporaryDirectory(dir="/tmp") as work:
        path = Path(work) / f"source.{extension}"
        path.write_bytes(source)
        # Rule prefilters can skip parsing unrelated code. Check the complete AST
        # first so malformed input cannot be reported as a clean scan.
        subprocess.run(["semgrep", "scan", "--dump-ast", "--lang", sys.argv[1], str(path)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=5, check=True)
        proc = subprocess.run(["semgrep", "scan", "--config", "/opt/fios/rules.yml",
                               "--metrics=off", "--disable-version-check", "--no-git-ignore",
                               "--strict", "--json", "--jobs", "1", str(path)],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=15, check=True)
        report = json.loads(proc.stdout)
        if report["errors"] or not report["paths"]["scanned"]:
            raise ValueError("scanner reported an error")
        findings = []
        for row in report["results"]:
            detail = row["extra"]
            findings.append({
                "class": "disable-tls-verification", "severity": "high",
                "first": row["start"]["line"], "last": row["end"]["line"],
                "risk": detail["message"], "correction": detail["metadata"]["correction"],
                "regression": detail["metadata"]["regression"],
            })
        result = json.dumps(findings, separators=(",", ":"))
        if len(result.encode()) > 16 * 1024:
            raise ValueError("scanner output too large")
        print(result)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, IndexError, KeyError, subprocess.SubprocessError):
        raise SystemExit("static scan unavailable") from None
