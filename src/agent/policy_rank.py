"""Native long-context classification using the exact tokenized transcript."""

import json
import os
from pathlib import Path
import subprocess
import sys

from backend.pair_trial import GIB
from .moe_watchdog import RankWatchdog, swap_used
from .native_executor import watch_parent


def run(model, messages, *, input_limit=12288):
    from mlx_lm import generate, load
    from mlx_lm.sample_utils import make_sampler

    watcher = RankWatchdog(
        memory=int(subprocess.check_output(["/usr/sbin/sysctl", "-n", "hw.memsize"], timeout=1)),
        floor=4 * GIB, ceiling=(16 if input_limit == 40960 else 8) * GIB,
        baseline=swap_used())
    with watcher.monitoring():
        model, tokenizer = load(model, tokenizer_config={"trust_remote_code": False},
                                trust_remote_code=False)
        watcher.phase("prefill")
        tokens = tokenizer.apply_chat_template(messages, add_generation_prompt=True)
        if not 0 < len(tokens) <= input_limit:
            raise SystemExit(65)
        watcher.phase("decode")
        # Smaller prefill batches limit transient allocation on the Mini
        # without changing the token budget or watchdog thresholds.
        prefill = ({"prefill_step_size": 256, "kv_bits": 8, "quantized_kv_start": 2048}
                   if input_limit >= 16384 else {})
        return generate(model, tokenizer, prompt=tokens, max_tokens=8,
                        sampler=make_sampler(temp=0), verbose=False, **prefill).strip()


def main():
    if len(sys.argv) not in (4, 5) or sys.argv[1] != "--parent":
        raise ValueError("The classifier requires an owning native worker")
    input_limit = int(sys.argv[4]) if len(sys.argv) == 5 else 12288
    if input_limit not in (12288, 16384, 40960):
        raise ValueError("Unsupported classifier token budget")
    parent = int(sys.argv[2])
    if os.getppid() != parent or os.getpgrp() != os.getpid():
        raise ValueError("The classifier requires its own process group")
    watch_parent(parent)
    byte_limit = (768 if input_limit == 40960 else 256) * 1024
    data = sys.stdin.buffer.read(byte_limit + 1)
    if len(data) > byte_limit:
        raise ValueError("Policy transcript exceeds its byte limit")
    answer = run(Path(sys.argv[3]), json.loads(data), input_limit=input_limit)
    if answer not in ("ALLOW", "WITHHOLD"):
        raise SystemExit(66)
    print(answer)


if __name__ == "__main__":
    main()
