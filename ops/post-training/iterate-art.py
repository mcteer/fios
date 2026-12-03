"""Manage a private full-image comparison run and report its next action."""

import argparse
import json
from pathlib import Path

from backend.art_iteration import advance, initialize, publish_image, record_failure, record_review, start_attempt
from backend.art_storage import ART_LIMIT
from backend.post_training import read_private


def read_json(path):
    return json.loads(read_private(path, 1024 * 1024))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("state", type=Path)
    commands = cli.add_subparsers(dest="command", required=True)
    commands.add_parser("init").add_argument("cases", type=Path)
    commands.add_parser("next")
    start = commands.add_parser("start")
    start.add_argument("case")
    start.add_argument("request", type=Path)
    publish = commands.add_parser("publish")
    publish.add_argument("attempt", type=int)
    publish.add_argument("image", type=Path)
    compare = commands.add_parser("compare")
    compare.add_argument("attempt", type=int)
    compare.add_argument("observations", type=Path)
    failure = commands.add_parser("failure")
    failure.add_argument("attempt", type=int)
    failure.add_argument("reason")
    args = cli.parse_args()
    root = args.state.absolute()
    try:
        if args.command == "init":
            initialize(root, read_json(args.cases))
            work = advance(root)
        elif args.command == "start":
            work = start_attempt(root, args.case, read_json(args.request))
        elif args.command == "publish":
            work = publish_image(root, args.attempt, read_private(args.image, ART_LIMIT))
        elif args.command == "compare":
            work = record_review(root, args.attempt, read_json(args.observations))
        elif args.command == "failure":
            work = record_failure(root, args.attempt, args.reason)
        else:
            work = advance(root)
    except (ValueError, OSError) as error:
        cli.error(str(error))
    print(json.dumps(work))


if __name__ == "__main__":
    main()
