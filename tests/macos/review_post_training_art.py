"""Render a private, policy-checked first attempt from a frozen visual configuration."""

import argparse
import json
from pathlib import Path
import time

from agent.art_workflow import ArtWithheld, checked_art, checked_character_reference
from agent.campaign_art import prepare_brief
from agent.post_training_preview import SpecialistArtRuntime
from backend.art_iteration import advance, publish_image, record_failure, start_attempt
from backend.art_storage import ART_LIMIT
from backend.enrollment import elapsed, private_path
from backend.post_training import exact, private_write, read_private


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("checker", "state", "config", "case"):
        cli.add_argument("--" + name, required=True, type=Path)
    output = cli.add_mutually_exclusive_group(required=True)
    output.add_argument("--output", type=Path)
    output.add_argument("--iteration", type=Path)
    cli.add_argument("--case-id")
    args = cli.parse_args()
    if bool(args.case_id) != bool(args.iteration):
        cli.error("--iteration and --case-id require one another")
    if args.output:
        private_path(args.output.parent, directory=True)
    config = json.loads(read_private(args.config, 32768))
    if not exact(config, {"engine", "model", "engine_receipt", "base", "candidate", "variant"}):
        cli.error("Invalid art review deployment")
    request = json.loads(read_private(args.case, 32768))
    if not exact(request, {"brief", "style", "ratio", "tier", "seed", "reference"}):
        cli.error("Invalid art review case")
    if type(request["seed"]) is not int or not 0 <= request["seed"] < 2**32:
        cli.error("Invalid frozen seed")
    style = request["style"]
    brief = prepare_brief("campaign", style, request["ratio"], request["brief"], [], resolution=request["tier"])
    runtime = SpecialistArtRuntime(args.checker, args.state, **config)
    end = elapsed() + 300

    def current():
        if elapsed() >= end:
            raise TimeoutError("Checked art review exceeded the serving deadline")

    start = time.monotonic()
    attempt = None
    try:
        if args.iteration:
            planned = {**request, "prompt": brief["brief"], "model": runtime.revision}
            work = advance(args.iteration)
            if work["action"] in {"render", "compare"}:
                if work["case"] != args.case_id or work["previous"] != planned:
                    cli.error("Resume the saved case and renderer configuration")
                if work["action"] == "compare":
                    print(json.dumps(work))
                    return 0
            else:
                work = start_attempt(args.iteration, args.case_id, planned)
            attempt = work["attempt"]
        runtime.arm()
        shared = dict(style=style, check_brief=runtime.check_brief, normalize=runtime.normalize,
                      check_pixels=runtime.check_pixels, require_current=current)
        common = (brief["brief"], brief["size"], request["seed"])
        if request["reference"] is not None:
            raw = read_private(Path(request["reference"]), ART_LIMIT)
            ref, size = runtime.renderer.normalize_reference(raw)
            image = checked_character_reference(*common, reference=ref, reference_size=size,
                                                check_reference=runtime.check_reference, edit=runtime.edit, **shared)
        else:
            image = checked_art(*common, render=runtime.render, **shared)
        current()
    except ArtWithheld:
        image = None
    finally:
        runtime.stop()
    current()
    if args.iteration:
        work = (publish_image(args.iteration, attempt, image) if image is not None else
                record_failure(args.iteration, attempt, "The checked renderer withheld the image"))
        print(json.dumps(work))
        return 0 if image is not None else 1
    if image is not None:
        private_write(args.output, image)
    print(json.dumps(dict(state="published" if image is not None else "withheld",
                          profile=runtime.revision, seconds=round(time.monotonic() - start, 3))))
    return 0 if image is not None else 1


if __name__ == "__main__":
    raise SystemExit(main())
