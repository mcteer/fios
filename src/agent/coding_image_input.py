"""Decode image inputs in the pinned Studio vision environment."""

import json
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from backend.coding_images import (
    MAX_IMAGE_BYTES,
    MAX_IMAGE_DIMENSION,
    MAX_IMAGE_PIXELS,
    decode_image_url,
    staged_image_refs,
)
from backend.enrollment import Rejected


def receive_image_url(fetch, handle, digest):
    """Read and verify an inline image over the grant-bound controller route."""
    cursor = 0
    chunks = []
    size = 0
    while cursor is not None:
        page = fetch(handle, cursor)
        chunk = page.get("data")
        if page.get("digest") != digest or not isinstance(chunk, str) or not chunk:
            raise Rejected("invalid_image")
        size += len(chunk)
        if size > 64 + 4 * ((MAX_IMAGE_BYTES + 2) // 3):
            raise Rejected("image_too_large", 413)
        chunks.append(chunk)
        cursor = page.get("cursor")
        if cursor is not None and (type(cursor) is not int or cursor != size):
            raise Rejected("invalid_image")
    url = "".join(chunks)
    _, content = decode_image_url(url)
    if sha256(content).hexdigest() != digest:
        raise Rejected("invalid_image")
    return url


def decode(url):
    """Decode a single bounded frame and verify the declared image format."""
    from PIL import Image, UnidentifiedImageError

    fmt, raw = decode_image_url(url)
    try:
        with Image.open(BytesIO(raw), formats=[fmt]) as image:
            width, height = image.size
            if (not 1 <= width <= MAX_IMAGE_DIMENSION or not 1 <= height <= MAX_IMAGE_DIMENSION
                    or width * height > MAX_IMAGE_PIXELS):
                raise Rejected("image_dimensions", 413)
            if getattr(image, "n_frames", 1) != 1:
                raise Rejected("invalid_image")
            image.load()
            return image.convert("RGB")
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError):
        raise Rejected("invalid_image") from None


def load_flash_processor(model, *, eos_token_ids=None):
    """Use the verified local Qwen image processor without a Torch dependency."""
    from mlx_vlm.models.qwen3_vl.processing_qwen3_vl import Qwen3VLImageProcessor, Qwen3VLProcessor
    from mlx_vlm.utils import StoppingCriteria, load_tokenizer
    from transformers import AutoTokenizer

    model = Path(model)
    options = json.loads((model / "preprocessor_config.json").read_text())
    size = options.get("size", {})
    options["min_pixels"] = size.get("shortest_edge", 65536)
    options["max_pixels"] = min(size.get("longest_edge", MAX_IMAGE_PIXELS), MAX_IMAGE_PIXELS)
    processor = Qwen3VLProcessor(
        image_processor=Qwen3VLImageProcessor(**options),
        tokenizer=AutoTokenizer.from_pretrained(model, local_files_only=True, trust_remote_code=False),
        chat_template=(model / "chat_template.jinja").read_text(),
    )
    processor.detokenizer = load_tokenizer(model, return_tokenizer=False)(processor.tokenizer)
    processor.tokenizer.stopping_criteria = StoppingCriteria(
        eos_token_ids, processor.tokenizer,
        additional_eos_token_ids=getattr(processor.tokenizer, "additional_eos_token_ids", ()),
    )
    return processor


def prepare_flash_prompt(processor, messages, tools, fetch):
    """Render the local template with decoded images in their original turns."""
    staged_image_refs(messages)
    images = []
    history = []
    for message in messages:
        copied = dict(message)
        if isinstance(message["content"], list):
            parts = []
            for part in message["content"]:
                if part["type"] == "coding_image":
                    images.append(decode(receive_image_url(fetch, part["handle"], part["digest"])))
                    parts.append({"type": "image"})
                else:
                    parts.append(part)
            copied["content"] = parts
        if "tool_calls" in message:
            copied["tool_calls"] = [
                {**call, "function": {**call["function"], "arguments": json.loads(call["function"]["arguments"])}}
                for call in message["tool_calls"]
            ]
        history.append(copied)
    prompt = processor.tokenizer.apply_chat_template(
        history, chat_template=processor.chat_template, tools=tools or None, tokenize=False,
        add_generation_prompt=True, enable_thinking=False,
    )
    return prompt, images


def generate_flash_vision(model_path, payload, fetch, *, input_limit, output_limit):
    """Generate from the exact multimodal template after measured context admission."""
    from mlx_vlm import generate
    from mlx_vlm.utils import load_config, load_model, prepare_inputs

    from backend.coding_completion import request

    definitions = request(payload, staged_images=True)
    config = load_config(model_path, trust_remote_code=False)
    processor = load_flash_processor(model_path)
    prompt, images = prepare_flash_prompt(processor, payload["messages"], payload["tools"], fetch)
    if not images:
        raise Rejected("invalid_image")
    inputs = prepare_inputs(processor, images=images, prompts=prompt,
                            image_token_index=config.get("image_token_index"))
    count = int(inputs["input_ids"].shape[-1])
    if not 0 < count <= input_limit:
        raise Rejected("context_limit", 413)
    model = load_model(Path(model_path))
    tensors = dict(inputs)
    tensors["mask"] = tensors.pop("attention_mask", None)
    # A bad tool encoding is still private here. Resample once before giving
    # up so a malformed proposal cannot end an otherwise valid agent turn.
    # The worker reviews the accepted proposal once, after schema validation.
    for attempt in range(2):
        output = generate(model, processor, prompt, **tensors, max_tokens=output_limit,
                          temperature=0.7, top_p=0.8, top_k=20, min_p=0.0,
                          presence_penalty=1.5, repetition_penalty=1.0)
        if output.prompt_tokens != count or not 0 < output.generation_tokens <= output_limit:
            raise Rejected("invalid_usage")
        try:
            validated = parse_vision_result(output, output_limit, definitions, payload["tools"])
            break
        except Rejected as error:
            if attempt or error.reason not in ("invalid_tool_calls", "invalid_tool_arguments"):
                raise
    usage = {"input": {"kind": "measured", "value": output.prompt_tokens},
             "output": {"kind": "measured", "value": output.generation_tokens}}
    return validated, usage


def parse_vision_result(output, output_limit, definitions, tools):
    from mlx_vlm.tools import load_tool_module, process_tool_calls

    from backend.coding_completion import result

    text = output.text
    if any(tag in text.casefold() for tag in ("<think>", "</think>", "<reasoning>", "</reasoning>")):
        raise Rejected("runtime_reasoning_channel", 502)
    call_region = "<tool_call>" in text or "</tool_call>" in text
    calls = []
    if call_region:
        if not definitions:
            raise Rejected("invalid_tool_calls")
        parsed = process_tool_calls(text, load_tool_module("qwen3_coder"), tools)
        if parsed.errors or not parsed.calls:
            raise Rejected("invalid_tool_calls")
        calls = [{key: call[key] for key in ("id", "type", "function")} for call in parsed.calls]
        text = parsed.remaining_text
    finish = "length" if output.generation_tokens == output_limit else "tool_calls" if calls else "stop"
    return result({"content": text, "finish_reason": finish, "tool_calls": calls}, definitions)
