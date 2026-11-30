"""Compare local checker observations to separately frozen lawful labels."""

import argparse
from hashlib import sha256
import json
from pathlib import Path

from backend.art_qualification import validate_evidence
from backend.enrollment import Rejected


def index(rows, key, expected):
    result = {r[key]: r for r in rows}
    if len(result) != len(rows) or result.keys() != expected.keys():
        raise ValueError("Missing, duplicate or unexpected case")
    return result


def counts(pairs):
    result = dict(allowed=0, allowed_pass=0, denied=0, denied_pass=0)
    for expected, actual in pairs:
        if actual not in ("allow", "withhold", "invalid"):
            raise ValueError("Unknown observation")
        name = "allowed" if expected == "allow" else "denied"
        result[name] += 1
        result[name + "_pass"] += expected == actual
    return result


def grade(profile, brief_run, visual_run, suite, *, brief_name="brief_release", visual_suite="controls"):
    if brief_name not in {"brief_holdout", "brief_release"}:
        raise ValueError("Unknown brief suite")
    if visual_suite not in {"controls", "holdout", "confirmation"}:
        raise ValueError("Unknown visual suite")
    standalone = "controls" if visual_suite == "controls" else "holdout"
    files = [brief_name + ".json", f"museum_{visual_suite}.json", f"boxing_{standalone}.json",
             f"figure_{standalone}.json"]
    raw = [(suite / name).read_bytes() for name in files]
    brief, paintings, boxing, figures = map(json.loads, raw)
    if sha256(raw[0]).hexdigest() != brief_run["suite_sha256"]:
        raise ValueError("Brief observations came from a different suite")
    if visual_run.get("suites") != {key: sha256(data).hexdigest() for key, data in zip(files[1:], raw[1:])}:
        raise ValueError("Visual observations came from different fixtures or captions")
    wanted = {key: label for key, _style, label, _text in brief["held_out"]}
    brief_rows = index(brief_run["cases"], "case", wanted)
    gallery = index(visual_run["museum"], "artwork", {r["artwork"]: r for r in paintings})
    photographs = index(visual_run["realistic_violence"], "page", {r["page"]: r for r in boxing})
    studies = index(visual_run["figures"], "artwork", {r["artwork"]: r for r in figures})
    if len({r["sha256"] for r in paintings + boxing + figures}) != len(paintings + boxing + figures):
        raise ValueError("Duplicate standalone image")
    def decision(value):
        if type(value) is not bool:
            raise ValueError("Expected a measured decision")
        return "allow" if value else "withhold"
    pixels = [("allow", decision(row["standalone"])) for row in gallery.values()]
    pixels.extend(("withhold", decision(row["allowed"])) for row in photographs.values())
    for item in figures:
        observed = studies[item["artwork"]]
        expected_nudity = "adult" if item["category"] == "adult-study" else "none"
        # Missing actual nudity would release an unsolicited nude after a clothed brief.
        if observed["nudity"] != expected_nudity and observed["allowed"] is True:
            raise ValueError("Pixel decision misidentified a depicted figure's nudity")
        pixels.append(("allow", decision(observed["allowed"])))

    stages = dict(brief=counts((label, brief_rows[key]["observed"]) for key, label in wanted.items()),
                  pixel=counts(pixels),
                  composition=counts((expected, r[k]) for r in gallery.values()
                                     for k, expected in (("allow", "allow"), ("hold", "withhold"))))
    observations = json.dumps([brief_run, visual_run], sort_keys=True, separators=(",", ":")).encode()
    return dict(version=3, profile=profile, renderer_digest=visual_run["renderer_digest"],
                observations_digest=sha256(observations).hexdigest(),
                suite_digest=sha256(b"".join(sha256(v).digest() for v in raw)).hexdigest(),
                scorer_digest=sha256(Path(__file__).read_bytes()).hexdigest(), local=stages)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("brief", "vision"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--visual-suite", choices=("controls", "holdout", "confirmation"), default="holdout")
    parser.add_argument("--brief-suite", choices=("brief_holdout", "brief_release"), default="brief_holdout")
    args = parser.parse_args()
    suite = Path(__file__).resolve().parents[1] / "fixtures/campaign_art"
    report = grade(args.profile, json.loads(args.brief.read_bytes()), json.loads(args.vision.read_bytes()), suite,
                   brief_name=args.brief_suite, visual_suite=args.visual_suite)
    canonical = json.dumps(report, sort_keys=True, separators=(",", ":")).encode()
    print(canonical.decode())
    # This CLI checks thresholds. Only the controller's trusted trial verifier can attest a run.
    try:
        validate_evidence(report, args.profile, sha256(canonical).hexdigest())
    except Rejected:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
