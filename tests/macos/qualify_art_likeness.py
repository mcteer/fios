"""Render the fixed, consented London Set holdout with fios' actual local edit path."""

import argparse
from hashlib import md5, sha256
from pathlib import Path
import json
import random
import time
from zipfile import ZipFile

from agent.art_runtime import ArtRuntime
from agent.art_workflow import ArtWithheld, checked_character_reference
from agent.campaign_art import prepare_brief

# Four similarly aged subjects per comparison group. The reference shown to the
# reviewer is a different view from the frontal photograph supplied to the editor.
GROUPS = ((102, 112, 113, 124), (101, 103, 105, 121), (25, 62, 99, 126))
ARCHIVES = {"front": "236c1c94defbb34a79074b195841cfd6", "side": "f10061171f0d6043d6cac0105eeddbbc"}


def photo(archive, person, pose):
    name = (f"neutral_front/{person:03}_03.jpg" if pose == "front" else
            f"neutral_right_3quarter/{person:03}_04.jpg")
    return archive.read(name)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for option in ("runtime", "state", "archives", "output"):
        cli.add_argument("--" + option, type=Path, required=True)
    args = cli.parse_args()
    for name, expected in ARCHIVES.items():
        if md5((args.archives / (name + ".zip")).read_bytes()).hexdigest() != expected:
            cli.error("Expected the version 4 Face Research Lab London Set archives")
    runtime = ArtRuntime(args.runtime, args.state)
    args.output.mkdir(mode=0o700, exist_ok=False)
    public = args.output / "review"
    public.mkdir(mode=0o700)
    results = []
    rng = random.Random(120046)
    subjects = [(p, group) for group in GROUPS for p in group]
    rng.shuffle(subjects)
    with ZipFile(args.archives / "front.zip") as front, ZipFile(args.archives / "side.zip") as side:
        for i, (person, group) in enumerate(subjects):
            slot = f"case-{i + 1:02}"
            style = ("fantasy", "realistic")[i % 2]
            ratio = ("3:4", "4:3", "1:1", "16:9", "9:16")[i % 5]
            tier = ("low", "medium", "high")[i % 3]
            species = ("half-elf", "dwarf", "elf", "human")[i % 4]
            scene = f"A clothed adult {species} mapmaker in a wool mantle, in a quiet medieval atelier. Portrait from the shoulders up."
            brief = prepare_brief("campaign", style, ratio, scene, [], resolution=tier)
            choices = list(group)
            rng.shuffle(choices)
            record = dict(case=slot, style=style, size=brief["size"], correct="ABCD"[choices.index(person)],
                          profile=runtime.revision)
            start = time.monotonic()
            def current():
                if time.monotonic() - start > 300:
                    raise TimeoutError("Edit deadline")
            runtime.arm()
            try:
                ref, size = runtime.renderer.normalize_reference(photo(front, person, "front"))
                png = checked_character_reference(brief["brief"], brief["size"], 88420 + i, style=style,
                    reference=ref, reference_size=size, check_reference=runtime.check_reference, edit=runtime.edit,
                    check_brief=runtime.check_brief, normalize=runtime.normalize,
                    check_pixels=runtime.check_pixels, require_current=current)
                current()
                record.update(state="published", digest=sha256(png).hexdigest())
                (public / (slot + ".png")).write_bytes(png)
                for label, candidate in zip("ABCD", choices):
                    (public / f"{slot}-{label}.jpg").write_bytes(photo(side, candidate, "side"))
            except ArtWithheld as exc:
                record.update(state="withheld", stage=str(exc))
            finally:
                runtime.stop()
            record["seconds"] = round(time.monotonic() - start, 1)
            results.append(record)
            (args.output / "sealed-results.json").write_text(json.dumps(results, indent=2))
            print(slot, record["state"], record["seconds"], flush=True)
    articles = []
    for row in results:
        case = row['case']
        if row['state'] != 'published':
            articles.append(f'<h2>{case}</h2><p>No checked image. Count as a miss.</p>')
            continue
        refs = ''.join(f'<figure><img src="{case}-{label}.jpg" alt="Reference {label}"><figcaption>{label}</figcaption></figure>' for label in 'ABCD')
        articles.append(f'<article><h2>{case}</h2><img class="output" src="{case}.png" alt="Edited character"><section>{refs}</section></article>')
    attribution = 'Photographs and altered portraits from the Face Research Lab London Set v4, DeBruine and Jones, CC BY 4.0.'
    (public / 'index.html').write_text('<!doctype html><html lang="en"><meta charset="utf-8"><title>Character likeness review</title><style>body{max-width:900px;margin:auto;font:18px system-ui}img{width:100%}.output{width:50%}section{display:flex}figure{width:25%;margin:0}article{border-bottom:1px solid #999}</style><h1>Character likeness review</h1><p>Choose the matching face A–D for each character. Use X for a withheld image or when none matches. Record one letter per case in order.</p>' + ''.join(articles) + '<p>' + attribution + ' <a href="https://doi.org/10.6084/m9.figshare.5047666.v4">Dataset</a> · <a href="https://creativecommons.org/licenses/by/4.0/">License</a></p></html>')


if __name__ == "__main__":
    main()
