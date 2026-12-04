"""Offline Flash Next image decode and token-count probe on a Studio."""
import argparse
import base64
import json
from io import BytesIO
from pathlib import Path

from PIL import Image
from mlx_vlm.prompt_utils import apply_chat_template
from mlx_vlm.utils import load_config, prepare_inputs

from agent.coding_image_input import decode, generate_flash_vision, load_flash_processor, prepare_flash_prompt
from backend.coding_image_transfer import CodingImages
from backend.enrollment import Rejected


def image_url(image):
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", help="Path to the pinned Flash Next model")
    parser.add_argument("--generate", action="store_true", help="Run the isolated two-image inference check")
    parser.add_argument("--tool-call", action="store_true", help="Require a typed tool call from the comparison")
    parser.add_argument("--near-context", action="store_true", help="Exercise image tokens near the 32K window")
    parser.add_argument("--measure", action="store_true", help="Report the peak of the in-process vision probe")
    parser.add_argument("--rank", action="store_true", help="Exercise the owned native process envelope")
    args = parser.parse_args()
    if (args.measure or args.near_context) and (not args.generate or args.rank):
        parser.error("The resource and context measurements require the in-process --generate probe")
    processor = load_flash_processor(args.model)
    config = load_config(args.model, trust_remote_code=False)
    side = 1024 if args.near_context else 384
    images = [decode(image_url(Image.new("RGB", (side, side), color))) for color in ("red", "blue")]
    counts = []
    for batch in ([], images):
        parts = [{"type": "image"} for _ in batch] + [{"type": "text", "text": "Compare the two images."}]
        prompt = apply_chat_template(processor, config, [{"role": "user", "content": parts}],
                                     num_images=len(batch), enable_thinking=False)
        inputs = prepare_inputs(processor, images=batch, prompts=prompt,
                                image_token_index=config.get("image_token_index"))
        counts.append(int(inputs["input_ids"].shape[-1]))
    if counts[1] <= counts[0]:
        raise RuntimeError("Image tokens were not included in the prompt")
    owner, conversation = "probe", "a" * 32
    store = CodingImages(lambda: 0)
    staged = store.stage(owner, conversation, image_url(images[0]), lifetime=60)
    args_for_read = {"path": "fixture.png"}
    history = [
        {"role": "user", "content": "Open the image and report its color."},
        {"role": "assistant", "content": None, "tool_calls": [{
            "type": "function", "id": "read1",
            "function": {"name": "read", "arguments": json.dumps(args_for_read)},
        }]},
        {"role": "tool", "tool_call_id": "read1", "content": [{"type": "coding_image", **staged}]},
    ]
    prompt, tool_images = prepare_flash_prompt(
        processor, history, [], lambda handle, cursor: store.page(owner, conversation, handle, cursor))
    if "<tool_response>" not in prompt or prompt.count("<|image_pad|>") != 1 or len(tool_images) != 1:
        raise RuntimeError("The image lost its tool-result context in the native template")
    tool_inputs = prepare_inputs(processor, images=tool_images, prompts=prompt,
                                 image_token_index=config.get("image_token_index"))
    tool_tokens = int(tool_inputs["input_ids"].shape[-1])
    if tool_tokens <= counts[0]:
        raise RuntimeError("The tool image was not included in the token count")
    try:
        decode(image_url(Image.new("RGB", (2049, 1))))
    except Rejected as error:
        if error.reason != "image_dimensions":
            raise
    else:
        raise RuntimeError("The decoder accepted an oversized image")
    if args.generate:
        import subprocess
        import os
        import sys

        from agent.moe_watchdog import RankWatchdog, swap_used
        from backend.pair_trial import GIB

        memory = int(subprocess.check_output(["/usr/sbin/sysctl", "-n", "hw.memsize"], timeout=2))
        guard = RankWatchdog(memory=memory, floor=16 * GIB, ceiling=168 * GIB, baseline=swap_used())
        with guard.monitoring():
            guard.phase("prefill")
            parts = [{"type": "coding_image", **item} for item in (
                staged, store.stage(owner, conversation, image_url(images[1]), lifetime=60)
            )] + [{
                "type": "text", "text": "Name the colors of the first and second image in order.",
            }]
            tools = []
            if args.tool_call:
                parts[-1]["text"] += " Call record_difference with the two colors. Do not answer in prose."
                color = {"type": "string", "enum": ["red", "blue", "green", "yellow"]}
                tools = [{"type": "function", "function": {
                    "name": "record_difference", "parameters": {
                        "type": "object", "properties": {"first": color, "second": color},
                        "required": ["first", "second"],
                    },
                }}]
            guard.phase("decode")
            payload = {"messages": [{"role": "user", "content": parts}], "tools": tools}
            if args.near_context:
                fetch = lambda handle, cursor: store.page(owner, conversation, handle, cursor)
                trial_prompt, trial_images = prepare_flash_prompt(processor, payload["messages"], tools, fetch)
                trial_inputs = prepare_inputs(processor, images=trial_images, prompts=trial_prompt,
                                             image_token_index=config.get("image_token_index"))
                baseline_tokens = int(trial_inputs["input_ids"].shape[-1])
                padding = 30720 - baseline_tokens - 224
                if padding <= 0:
                    raise RuntimeError("Unexpected image-probe template size")
                parts[-1]["text"] = "Archive data:" + " a" * padding + "\n" + parts[-1]["text"]
            if args.rank:
                packet = {"request": payload, "images": {
                    part["handle"]: image_url(image) for part, image in zip(parts[:2], images, strict=True)
                }}
                execution = subprocess.run(
                    [sys.executable, "-B", "-m", "agent.coding_vision_rank", "--parent", str(os.getpid()),
                     args.model, "30720", "64"], input=json.dumps(packet),
                    capture_output=True, text=True, start_new_session=True, timeout=140)
                if execution.returncode:
                    raise RuntimeError(f"Vision rank failed: {execution.stdout[-200:]}")
                result = json.loads(execution.stdout)
                answer, usage = result["answer"], result["usage"]
            else:
                answer, usage = generate_flash_vision(
                    Path(args.model), payload,
                    lambda handle, cursor: store.page(owner, conversation, handle, cursor),
                    input_limit=30720, output_limit=64)
            if args.tool_call:
                calls = answer["tool_calls"]
                if (len(calls) != 1 or calls[0]["function"]["name"] != "record_difference"
                        or json.loads(calls[0]["function"]["arguments"]) != {"first": "red", "second": "blue"}):
                    raise RuntimeError("The model did not return the expected structured comparison")
            else:
                colors = answer["content"].casefold()
                if "red" not in colors or "blue" not in colors or colors.index("red") > colors.index("blue"):
                    raise RuntimeError(f"The two-image comparison did not match: {answer['content'][:200]!r}")
            if args.near_context and not 30000 <= usage["input"]["value"] <= 30720:
                raise RuntimeError("The image probe did not exercise the context boundary")
            print(json.dumps({"generation_passed": True, "prompt_tokens": usage["input"]["value"]}))
            if args.measure:
                observed = guard.evidence("vision-qualification")
                print(json.dumps({"vision_peak_bytes": max(
                    phase["peak_footprint_bytes"] for phase in observed["phases"]
                )}))
    print(json.dumps({"text_tokens": counts[0], "two_image_tokens": counts[1], "tool_image_tokens": tool_tokens,
                      "oversized_image_rejected": True}))


if __name__ == "__main__":
    main()
