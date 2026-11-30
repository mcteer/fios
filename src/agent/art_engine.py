"""Offline native art stage entry point. Image bytes and prompts travel over pipes."""

from contextlib import redirect_stdout
from io import BytesIO
import json
from pathlib import Path
import sys

from .native_executor import watch_parent


def main():
    import os

    parent, operation, *arguments = sys.argv[1:]
    if os.getpgrp() != os.getpid() or os.getppid() != int(parent):
        raise ValueError("Art engine requires a dedicated process group")
    watch_parent(int(parent))
    if operation == "vision":
        import subprocess

        # Keep the parent watcher alive while the server runs in our group.
        raise SystemExit(subprocess.call(arguments, stdin=subprocess.DEVNULL))
    model_path, state = arguments
    size = int.from_bytes(sys.stdin.buffer.read(4), "big")
    if not 1 <= size <= 32 * 1024:
        raise ValueError("Invalid art stage input")
    request = json.loads(sys.stdin.buffer.read(size))
    with redirect_stdout(sys.stderr):
        output = execute(operation, model_path, state, request)
    sys.stdout.buffer.write(output)


def execute(operation, model_path, state, request):
    if operation == "brief":
        from mlx_vlm import generate, load

        model, processor = load(model_path)
        prompt = processor.apply_chat_template(request, tokenize=False, add_generation_prompt=True,
                                               enable_thinking=False)
        result = generate(model, processor, prompt=prompt, temperature=0, max_tokens=240, verbose=False)
        output = result.text.strip().encode()
        if len(output) > 512:
            raise ValueError("Invalid verdict")
    elif operation == "swap":
        from .head_swap import swap_pixels

        portrait_length, character_length, mask_length = request["lengths"]
        if (not 1 <= portrait_length <= 4 * 1024**2 or not 1 <= character_length <= 4 * 1024**2
                or not 0 <= mask_length <= 1024**2):
            raise ValueError("Invalid swap media lengths")
        portrait = sys.stdin.buffer.read(portrait_length)
        character = sys.stdin.buffer.read(character_length)
        mask = sys.stdin.buffer.read(mask_length)
        output = swap_pixels(portrait, character, request["selection"], person_mask=mask or None)
    elif operation in ("render", "edit"):
        from mflux.models.z_image.variants.z_image import ZImage

        model = ZImage(model_path=model_path)
        width, height = request["size"]
        if operation == "edit":
            from .z_image_edit import edit_character

            output = edit_character(model, Path(state), sys.stdin.buffer.read(4 * 1024**2 + 1),
                                    request["brief"], request["size"], request["seed"], strength=0.45, steps=9)
        else:
            result = model.generate_image(seed=request["seed"], prompt=request["brief"], width=width,
                                          height=height, num_inference_steps=9)
            image = result.image.convert("RGB")
            image.info.clear()
            buffer = BytesIO()
            image.save(buffer, format="PNG")
            output = buffer.getvalue()
    else:
        raise ValueError("Unknown art stage")
    return output


if __name__ == "__main__":
    main()
