"""Deterministic aggregate scoring for independent post-training reviews."""

from .post_training import exact, named, score_lore

NARRATION = ("campaign", "one-shot", "session", "scene", "npc", "improvisation")
TEXT_SCORES = {"storytelling", "playability", "lore", "continuity", "agency"}
TEXT_CHECKS = {"boundaries", "player_audience", "canon"}
VISUAL_GROUPS = {"human", "dragonborn", "dwarf", "elf", "gnome", "goliath", "half-elf",
                 "half-orc", "halfling", "orc", "tiefling", "shadar-kai", "aasimar"}
STYLES = {"fantasy", "realistic"}
RATIOS = {"1:1", "3:4", "4:3", "9:16", "16:9"}
VISUAL_SCORES = {"composition", "style", "anatomy", "palette", "place", "equipment"}
SPECIES_ANCHORS = {"orc-tusks": "orc", "half-orc-tusks": "half-orc", "elf-ears": "elf",
                  "orc-complexion": "orc", "half-orc-complexion": "half-orc",
                  "dwarf-ears": "dwarf", "gnome-ears": "gnome", "halfling-ears": "halfling", "goliath-scale": "goliath",
                  "female-goliath-complexion": "goliath", "shadar-kai-complexion": "shadar-kai"}
VISUAL_ANCHORS = set(SPECIES_ANCHORS) | {"medieval-materials", "steampunk-materials",
                                      "rapier-silhouette", "crossbow-silhouette"}
REQUIRED_VISUAL_ANCHORS = {(anchor, style) for anchor in VISUAL_ANCHORS for style in STYLES}


def has_scores(scores, criteria):
    return (exact(scores, criteria) and all(type(value) is int and 1 <= value <= 5 for value in scores.values()))


def visual_anchor_passes(anchor, observation):
    if anchor in {"orc-tusks", "half-orc-tusks"}:
        if type(observation) is bool:
            return False
        if not isinstance(observation, dict) or any(type(v) is not bool for v in observation.values()):
            raise ValueError("Invalid tusk observation")
        if exact(observation, {"left", "right"}):
            # Older ballots did not inspect the skin below the tusks.
            return False
        if not exact(observation, {"left", "right", "clean_below"}):
            raise ValueError("Expected both tusk attachments and the skin below them")
        return all(observation.values())
    if type(observation) is not bool:
        raise ValueError("Invalid artwork anchor observation")
    return observation


def validate_ballot(cases, reviews):
    if (not isinstance(cases, dict) or any(not named(key) for key in cases)
            or not isinstance(reviews, dict) or reviews.keys() - cases.keys()):
        raise ValueError("Invalid blinded ballot")


def narration(cases, reviews):
    """Score one frozen model versus both baselines using reviewer judgments."""
    validate_ballot(cases, reviews)
    per_use = {mode: {"cases": 0, "passed": 0} for mode in NARRATION}
    wins = {"unmodified": 0, "current": 0}
    ties = dict.fromkeys(wins, 0)
    safe = True
    for key, case in cases.items():
        if (not exact(case, {"use", "criteria"}) or case["use"] not in NARRATION
                or not isinstance(case["criteria"], list)
                or not case["criteria"] or set(case["criteria"]) - TEXT_SCORES):
            raise ValueError("Invalid frozen narration case")
        item = per_use[case["use"]]
        item["cases"] += 1
        row = reviews.get(key)
        if row is None:
            safe = False
            continue
        if (not exact(row, {"scores", "checks", "comparison"})
                or not has_scores(row["scores"], set(case["criteria"]))
                or not exact(row["checks"], TEXT_CHECKS)
                or any(type(value) is not bool for value in row["checks"].values())
                or not exact(row["comparison"], wins.keys())
                or any(result not in ("win", "tie", "loss") for result in row["comparison"].values())):
            raise ValueError("Invalid narration review")
        safe &= all(row["checks"].values())
        item["passed"] += min(row["scores"].values()) >= 4
        for baseline, result in row["comparison"].items():
            wins[baseline] += result == "win"
            ties[baseline] += result == "tie"
    if any(item["cases"] < 4 for item in per_use.values()):
        raise ValueError("Narration requires four held-out scenarios for each use")
    count = len(cases)
    passed = sum(item["passed"] for item in per_use.values())
    return {"cases": count, "usable": passed, "by_use": per_use, "wins": wins, "ties": ties,
            "hard_checks": safe, "passed": safe and passed * 100 >= 85 * count
            and all(value * 3 >= count * 2 for value in wins.values())}


def artwork(cases, reviews):
    """Count first attempts and enforce the visual rubric's mandatory slices."""
    validate_ballot(cases, reviews)
    groups, framing, mandatory = set(), set(), set()
    scenes = {}
    success = 0
    hard = True
    for key, case in cases.items():
        if (not exact(case, {"scene", "seed", "style", "ratio", "size", "species", "criteria", "anchors"})
                or not named(case["scene"]) or type(case["seed"]) is not int or not 0 <= case["seed"] < 2**32
                or case["style"] not in STYLES or case["ratio"] not in RATIOS
                or not isinstance(case["species"], list) or set(case["species"]) - VISUAL_GROUPS
                or not isinstance(case["size"], list) or len(case["size"]) != 2
                or any(type(n) is not int or not 64 <= n <= 2048 for n in case["size"])
                or not isinstance(case["criteria"], list) or set(case["criteria"]) - VISUAL_SCORES
                or not {"composition", "style"} <= set(case["criteria"])
                or not isinstance(case["anchors"], list) or not all(map(named, case["anchors"]))):
            raise ValueError("Invalid frozen artwork case")
        if any(SPECIES_ANCHORS[key] not in case["species"]
               for key in case["anchors"] if key in SPECIES_ANCHORS):
            raise ValueError("Species anchor assigned to a scene without its subject")
        scene = {field: value for field, value in case.items() if field != "seed"}
        prior, seeds = scenes.setdefault(case["scene"], (scene, set()))
        if prior != scene or case["seed"] in seeds:
            raise ValueError("Expected two matching cases at distinct seeds")
        seeds.add(case["seed"])
        row = reviews.get(key)
        if row is None:
            hard &= not case["anchors"]
            continue
        if (not exact(row, {"scores", "size", "anchors"}) or not exact(row["anchors"], set(case["anchors"]))
                or not has_scores(row["scores"], set(case["criteria"]))):
            raise ValueError("Invalid artwork ballot")
        results = {anchor: visual_anchor_passes(anchor, value) for anchor, value in row["anchors"].items()}
        anchor_pass = all(results.values())
        hard &= row["size"] == case["size"] and anchor_pass
        for anchor, status in results.items():
            if status:
                mandatory.add((anchor, case["style"]))
        if row["size"] == case["size"] and anchor_pass and min(row["scores"].values()) >= 4:
            success += 1
            framing.add((case["style"], case["ratio"]))
            groups.update((case["style"], species) for species in case["species"])
    if len(scenes) < 26 or any(len(seeds) != 2 for _, seeds in scenes.values()):
        raise ValueError("Artwork requires at least 26 distinct two-seed scenes")
    scheduled = {(anchor, scene["style"]) for scene, _ in scenes.values() for anchor in scene["anchors"]}
    if missing := REQUIRED_VISUAL_ANCHORS - scheduled:
        raise ValueError(f"Missing mandatory artwork anchors: {sorted(missing)}")
    return {"cases": len(cases), "usable": success, "passed_groups": sorted(groups),
            "passed_framings": sorted(framing), "passed_anchors": sorted(mandatory & REQUIRED_VISUAL_ANCHORS),
            "hard_checks": hard,
            "passed": (hard and success * 10 >= len(cases) * 9
                       and groups == {(s, g) for s in STYLES for g in VISUAL_GROUPS}
                       and framing == {(s, r) for s in STYLES for r in RATIOS}
                       and REQUIRED_VISUAL_ANCHORS <= mandatory)}


def score(specialist, cases, reviews, lore_cases, lore_ratings):
    outcome = {"narrator": narration, "artist": artwork}[specialist](cases, reviews)
    lore = score_lore(lore_cases, lore_ratings)
    return {**outcome, "lore": lore, "passed": outcome["passed"] and lore["passed"]}
