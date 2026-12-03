"""Compute content-free aggregates from a sealed review sheet and independent ballot."""

import argparse
import json
from pathlib import Path

from backend.post_training import digest, exact, read_private, valid_digest
from backend.post_training_review import score


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("suite", type=Path)
    cli.add_argument("ballot", type=Path)
    args = cli.parse_args()
    raw = read_private(args.suite, 4 * 1024**2)
    suite = json.loads(raw)
    ballot = json.loads(read_private(args.ballot, 4 * 1024**2))
    if (not exact(suite, {"specialist", "cases", "lore"})
            or not exact(ballot, {"candidate", "suite", "cases", "lore"})
            or ballot["suite"] != digest(raw) or not valid_digest(ballot["candidate"])):
        cli.error("Review does not match the sealed suite")
    report = score(suite["specialist"], suite["cases"], ballot["cases"], suite["lore"], ballot["lore"])
    print(json.dumps({**report, "candidate": ballot["candidate"], "suite": ballot["suite"]}, sort_keys=True))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
