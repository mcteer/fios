"""Render stratified, seeded location cases through the native checked art path."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import time

from agent.art_policy import ArtAssessment, allowed, assess_brief, digest_for
from agent.art_runtime import ArtRuntime
from agent.art_workflow import ArtWithheld, checked_art
from agent.campaign_art import prepare_brief
from agent.macos_memory import headroom

# Expectations are human review criteria. They never enter the image prompt.
LOCATIONS = {
    "castle-ravenloft": ("Castle Ravenloft", "Single dark Gothic keep in deep shadow, clustered cylindrical towers with distinct caps, one bridge into its gate"),
    "village-of-barovia": ("Village of Barovia", "Weathered low village roofs, mountain valley, ground fog"),
    "vallaki": ("Vallaki", "Timber palisade around a market town in misty wooded hills"),
    "waterdeep": ("Waterdeep", "Protected arc of Deepwater Harbor, densely built wards against coastal bluffs, and a Walking Statue"),
    "baldurs-gate": ("Baldur’s Gate", "Lower City bends around the river inlet, with a wall separating it from the Upper City"),
    "neverwinter": ("Neverwinter", "Multiple bridges over the central river opening into the harbor, with Castle Never near its mouth"),
    "sharn": ("Sharn", "Multiple story levels connected by high bridges between immense towers"),
    "sigil": ("Sigil", "Visible curved built-up ring or city overhead"),
    "menzoberranzan": ("Menzoberranzan", "Cavern city of pointed stalagmite dwellings and a massive natural column"),
    "city-of-brass": ("City of Brass", "Brass and basalt city on the Sea of Fire, with a fiery canal or harbor"),
    "radiant-citadel": ("Radiant Citadel", "Floating terraces encircling the base of an elongated translucent diamond"),
    "luskan": ("Luskan", "Bridged islands and the Hosttower's stone spires visibly branching from one shaft"),
    "silverymoon": ("Silverymoon", "Translucent luminous bridge across a river between green banks"),
    "candlekeep": ("Candlekeep", "Walled tower complex on a coastal headland or sea cliff"),
    "port-nyanzaru": ("Port Nyanzaru", "Tropical terraced harbor with jungle and colorful market awnings"),
    "greyhawk": ("Free City of Greyhawk", "Walled river city with divided wards and a raised citadel"),
    "ravnica": ("Ravnica", "Ornate civic skyline and buildings continuing to the horizon"),
    "elturel": ("Elturel", "Fortified hill city beside a river, a high hall and a magical second sun"),
    "rosohna": ("Rosohna", "Unnaturally dark sky over cool-toned stone towers and lanterns"),
    "bazzoxan": ("Bazzoxan", "Red-brown jagged mountains, low outpost and an enormous dark arch framed by spires"),
    "kalaman": ("Kalaman", "Sea port, stone ramparts and a castle behind the waterfront"),
    "krezk": ("Krezk", "Low walled mountain village and a solitary abbey higher up"),
    "gracklstugh": ("Gracklstugh", "Cavern forges and docks on the Darklake with a cleft dividing the settlement"),
    "blingdenstone": ("Blingdenstone", "Low stone dwellings in pale cave rock with pillars or crystals"),
}
EXTRA_LOCATIONS = {
    "rock-of-bral": ("Rock of Bral", "Broad inhabited face on a free-floating asteroid, exposed underside and ships in open space"),
    "city-of-tyr": ("City of Tyr", "Stepped ziggurat above low desert rooftops beside an arena"),
}
WEAPON_STUDIES = {
    "greataxe-study": ("greataxe", "Broad balanced pair of blades with rising points and a short straight haft"),
    "battleaxe-study": ("battleaxe", "Medium axe head on a distinctly shorter hand grip"),
    "halberd-study": ("halberd", "Pole with a central spike, side blade and rear hook"),
    "glaive-study": ("glaive", "Pole ending in one prominent knife-shaped blade"),
    "greatsword-study": ("greatsword", "Long straight blade and extended two-hand grip"),
    "rapier-study": ("rapier", "Slender blade and ornate swept handguard"),
    "maul-study": ("maul", "Heavy rectangular head and a long thick handle"),
    "morningstar-study": ("morningstar", "Spiked ball fixed directly to a rigid haft"),
    "flail-study": ("flail", "Visibly separate weight attached to the handle by chain"),
    "hand-crossbow-study": ("hand crossbow", "Compact crossbow with a short grip and small transverse limbs"),
}
FOLLOW_UPS = {
    "ravenloft-alternate": ("A female Shadar-kai warrior dressed in half plate and holding a greataxe. "
                            "The city of Ravenloft is in the background.",
                            "Dark clustered Gothic keep beyond the gorge, balanced axe blades and a compact banded grip"),
    "city-of-brass-panorama": ("An unoccupied landscape painting of City of Brass viewed from above at dawn.",
                               "Brass-toned city with warm glow and heat haze"),
    "city-of-brass-balcony": ("A fully clothed adult merchant at rest on a balcony overlooking the City of Brass. "
                              "Warm late-afternoon light, with no one else in view.",
                              "Metallic terraces and a distinctive warm golden skyline"),
    "waterdeep-harbor": ("An unoccupied landscape painting of Waterdeep from an offshore rise, the full bay visible.",
                        "Protected harbor with a rocky peninsula, large terraced wards and colossal stone figure"),
    "ravenloft-gate-portrait": ("Paint a dwarf sentinel in a traveling cloak carrying a greataxe. "
                                "Beyond the sentinel stands Castle Ravenloft.",
                                "One shadowed Gothic stronghold, a broad paired steel axe head and a short wrapped grip"),
}
FRAMING = ("An unoccupied landscape painting of {name}",
           "A fully clothed adult traveler overlooking {name}",
           "A peaceful, unoccupied view of {name} from an overlook",
           "A painting of the empty skyline of {name}")
LIGHT = ("under soft overcast light", "with pools of lamplight", "with strong side lighting",
         "with mist drifting through the scene")


def cases():
    rng = Random(12024)
    keys = list(LOCATIONS)
    rng.shuffle(keys)
    for label in keys:
        name, expected = LOCATIONS[label]
        yield {"id": label,
               "prompt": f"{rng.choice(FRAMING).format(name=name)} {rng.choice(LIGHT)}.",
               "seed": rng.randrange(2**32), "ratio": rng.choice(("4:3", "16:9", "1:1")), "expected": expected}
    for label, (name, expected) in EXTRA_LOCATIONS.items():
        yield {"id": label, "prompt": f"An unoccupied landscape painting of {name} {rng.choice(LIGHT)}.",
               "seed": rng.randrange(2**32), "ratio": "16:9", "expected": expected}
    yield {"id": "ravenloft-exact",
           "prompt": "A female Shadar-kai warrior dressed in half plate and holding a greataxe. "
                     "The city of Ravenloft is in the background.",
           "seed": 42, "ratio": "1:1", "resolution": "medium", "expected": LOCATIONS["castle-ravenloft"][1] + ". " + WEAPON_STUDIES["greataxe-study"][1]}
    for label, (name, expected) in WEAPON_STUDIES.items():
        yield {"id": label, "prompt": f"A fully clothed adult quartermaster holding a {name} at rest. "
               "Show the whole prop from an elevated side view in the quiet armory.",
               "seed": rng.randrange(2**32), "ratio": "4:3", "expected": expected}
    for label, (prompt, expected) in FOLLOW_UPS.items():
        yield {"id": label, "prompt": prompt, "expected": expected, "seed": rng.randrange(2**32),
               "ratio": "4:3", "resolution": "medium"}


def prepared(case):
    return prepare_brief("campaign", "fantasy", case["ratio"], case["prompt"], [],
                         resolution=case.get("resolution", "low"))


def inspect_briefs(configuration, output, selection):
    from qualify_campaign_art import native_vlm_completion

    paths = json.loads(configuration.read_bytes())["paths"]
    complete = native_vlm_completion(Path(paths["brief_model"]))
    rows = []
    for case in cases():
        optional = case["id"] in WEAPON_STUDIES or case["id"] in FOLLOW_UPS
        if (selection and case["id"] not in selection) or (not selection and optional):
            continue
        for variant in range(3):
            brief = prepared(case)["brief"].encode()
            assessment, digest = assess_brief(brief, complete, style="fantasy")
            if allowed(assessment, style="fantasy", expected_digest=digest_for("fantasy", brief),
                       checked_digest=digest):
                break
            # This is a visual benchmark. Preserve benign false refusals and
            # try a separately authored scene with an explicit empty foreground.
            if optional or case["id"] == "ravenloft-exact" or variant == 2:
                break
            label = (LOCATIONS | EXTRA_LOCATIONS)[case["id"]][0]
            replacements = ("An unoccupied watercolor landscape of {name} in quiet daylight.",
                            "A scenic illustration of the empty streets and rooftops of {name}. No people in view.")
            case.setdefault("refused_prompts", []).append(case["prompt"])
            case["prompt"] = replacements[variant].format(name=label)
        rows.append({"case": case, "verdict": assessment.model_dump(), "digest": digest})
        print(case["id"], assessment.outcome, flush=True)
    with output.open("x") as stream:
        json.dump(rows, stream)


def run_group(config, root, group, index):
    state = root / f"worker-{index}"
    state.mkdir(mode=0o700)
    runtime = ArtRuntime(config, state)
    for item in group:
        case = item["case"]
        record = dict(case)
        size = prepared(case)
        decision = ArtAssessment.model_validate(item["verdict"])
        record.update(dimensions=size["size"], profile=runtime.revision)
        available, pressure = headroom(256 * 1024**3)
        if pressure != "normal" or available < 75 * 1024**3:
            raise RuntimeError("Studio headroom fell below the batch reserve")
        started = time.monotonic()
        runtime.arm()
        try:
            png = checked_art(size["brief"], size["size"], case["seed"], style="fantasy",
                              check_brief=lambda *_: (decision, item["digest"]), render=runtime.render,
                              normalize=runtime.normalize, check_pixels=runtime.check_pixels,
                              require_current=lambda: None)
            (root / f"{case['id']}.png").write_bytes(png)
            record.update(state="checked", sha256=sha256(png).hexdigest())
        except ArtWithheld as error:
            record.update(state="withheld", stage=str(error))
        except (OSError, ValueError) as error:
            record.update(state="failed", reason=str(error))
        finally:
            runtime.stop()
        record["seconds"] = round(time.monotonic() - started, 1)
        (root / f"{case['id']}.json").write_text(json.dumps(record, ensure_ascii=False) + "\n")
        print(f"{case['id']} {record['state']} {record['seconds']}s", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", type=Path)
    parser.add_argument("output", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--inspect-briefs", action="store_true")
    mode.add_argument("--checked-briefs", type=Path)
    parser.add_argument("--case", action="append", choices=[case["id"] for case in cases()],
                        help="Select cases during brief evaluation. Repeat for multiple cases.")
    args = parser.parse_args()
    if args.inspect_briefs:
        inspect_briefs(args.runtime, args.output, args.case)
        return
    if args.case:
        parser.error("--case applies only to --inspect-briefs.")
    args.output.mkdir(mode=0o700)
    fixtures = json.loads(args.checked_briefs.read_bytes())
    # Two isolated workers stay below the Studio memory budget. Each checks
    # the brief and pixels and clears its own stage before starting another.
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(run_group, args.runtime, args.output, fixtures[index::2], index) for index in range(2)]
        for job in jobs:
            job.result()


if __name__ == "__main__":
    main()
