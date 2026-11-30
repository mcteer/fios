"""Exercise a permissioned portrait edit with the installed Studio checkers."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from types import SimpleNamespace

from agent.art_policy import assess_brief
from agent.art_vision import LocalVisionChecker
from agent.head_swap import checked_swap, pixel_box
from backend.art_handout_renderer import HandoutRenderer
from qualify_campaign_art import native_vlm_completion


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("portrait", "character", "renderer", "text-model", "socket", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--scene", required=True)
    parser.add_argument("--renderer-digest", required=True)
    for name in ("portrait-box", "target-box"):
        parser.add_argument("--" + name, required=True, type=int, nargs=4)
    parser.add_argument("--mode", required=True, choices=("head", "face"))
    parser.add_argument("--consent-confirmed", action="store_true", required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Select a new private trial output path")
    renderer = HandoutRenderer(args.renderer, args.renderer_digest)
    def normalized(path):
        with path.open("rb") as stream:
            contents = stream.read(12 * 1024**2 + 1)
        return renderer.normalize_reference(contents)[0]
    portrait, character = normalized(args.portrait), normalized(args.character)
    check = LocalVisionChecker(args.socket)
    text = native_vlm_completion(args.text_model)
    runtime = SimpleNamespace(check_brief=lambda data, style: assess_brief(data, text, style=style),
                              check_reference=check.check_joint, check_pixels=check.check_pixels,
                              person_mask=renderer.person_mask)
    selection = dict(mode=args.mode, portrait_box=args.portrait_box, target_box=args.target_box)
    output = checked_swap(portrait, character, selection, args.scene, "fantasy", runtime, lambda: None)
    from PIL import Image, ImageChops, ImageDraw

    with Image.open(BytesIO(output)) as edited, Image.open(BytesIO(character)) as original:
        if edited.size != original.size:
            raise ValueError("Character canvas size changed")
        diff = ImageChops.difference(edited, original)
        if diff.getbbox() is None:
            raise ValueError("No visible edit")
        x1, y1, x2, y2 = pixel_box(args.target_box, edited.size)
        ImageDraw.Draw(diff).rectangle((x1, y1, x2 - 1, y2 - 1), fill=(0, 0, 0))
        if diff.getbbox() is not None:
            raise ValueError("Changed pixels outside selection")
        size = edited.size
    with args.output.open("xb") as stream:
        stream.write(output)
    print(json.dumps(dict(dimensions=size, mode=args.mode, output_sha256=sha256(output).hexdigest(),
                          outside_pixels_changed=0)))


if __name__ == "__main__":
    main()
