"""Run one already authorized coding vision request in an owned native process."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

from backend.coding_images import MAX_IMAGES, MAX_IMAGE_BYTES, staged_image_refs
from backend.enrollment import Rejected
from backend.pair_trial import GIB

from .coding_image_input import generate_flash_vision
from .moe_watchdog import RankWatchdog, swap_used
from .native_executor import watch_parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--parent", type=int, required=True)
    parser.add_argument("model", type=Path)
    parser.add_argument("input_limit", type=int)
    parser.add_argument("output_limit", type=int)
    args = parser.parse_args()
    if os.getppid() != args.parent or os.getpgrp() != os.getpid():
        raise Rejected("fenced", 409)
    watch_parent(args.parent)
    if not 0 < args.input_limit <= 30720 or not 0 < args.output_limit <= 2048:
        raise Rejected("invalid_profile")
    limit = MAX_IMAGES * (64 + 4 * ((MAX_IMAGE_BYTES + 2) // 3)) + 256 * 1024
    raw = sys.stdin.buffer.read(limit + 1)
    if len(raw) > limit:
        raise Rejected("image_too_large", 413)
    packet = json.loads(raw)
    if not isinstance(packet, dict) or packet.keys() != {"request", "images"}:
        raise Rejected("invalid_image")
    refs = dict(staged_image_refs(packet["request"]["messages"]))
    images = packet["images"]
    if not isinstance(images, dict) or images.keys() != refs.keys() or not refs:
        raise Rejected("invalid_image")
    if any(not isinstance(url, str) for url in images.values()):
        raise Rejected("invalid_image")

    def fetch(handle, cursor):
        url = images[handle]
        return {"data": url[cursor:], "digest": refs[handle], "cursor": None}

    memory = int(subprocess.check_output(["/usr/sbin/sysctl", "-n", "hw.memsize"], timeout=2))
    guard = RankWatchdog(memory=memory, floor=16 * GIB, ceiling=168 * GIB, baseline=swap_used())
    with guard.monitoring():
        guard.phase("prefill")
        guard.phase("decode")
        answer, usage = generate_flash_vision(args.model, packet["request"], fetch,
                                              input_limit=args.input_limit, output_limit=args.output_limit)
    print(json.dumps({"answer": answer, "usage": usage}, allow_nan=False), flush=True)


if __name__ == "__main__":
    try:
        main()
    except Rejected as error:
        print(json.dumps({"error": error.reason}), flush=True)
        raise SystemExit(1) from None
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        print('{"error":"runtime_unavailable"}', flush=True)
        raise SystemExit(1) from None
