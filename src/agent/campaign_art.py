"""Resolve local campaign art directions without involving a model."""

from hashlib import sha256
import json
from pathlib import Path
import re
import tomllib

from backend.project_modes import AUTHORING

_CATALOG_BYTES = Path(__file__).with_name("image_profiles.toml").read_bytes()
_PROFILE = tomllib.loads(_CATALOG_BYTES.decode())
_CATALOG = _PROFILE["species"]
_IMAGE = AUTHORING["image"]
_STYLES = _IMAGE["styles"] | _PROFILE["styles"]
_SETTINGS = _PROFILE["settings"]
_LOCATIONS = _PROFILE["locations"]
_WEAPONS = _PROFILE["weapons"]
_STEAMPUNK = r"steam[-‐‑–— ]?punk\b"
_EXCLUDED_STEAMPUNK = re.compile(
    r"\b(?:(?:no|not|without|avoid|instead of|rather than)\s+(?:an?\s+)?|non[-‐‑–— ])" + _STEAMPUNK,
    re.IGNORECASE,
)
_UNPOPULATED_VIEW = re.compile(
    r"^(?:an?\s+(?:peaceful,?\s+)?unoccupied\b|a\s+(?:scenic\s+)?(?:painting|illustration)\s+of\s+the\s+empty\b)",
    re.IGNORECASE,
)
_FACE_PORTRAIT = re.compile(
    r"\b(?:headshot|head[- ]and[- ]shoulders|bust[- ]length|(?:chest|shoulders?)[- ]up|"
    r"close(?:[- ]up)? (?:frontal |profile |three[- ]quarter )?portrait|"
    r"(?:close[- ]up|three[- ]quarter view) of (?:(?:his|her|their|the) )?face)\b", re.I,
)
_FULL_FIGURE = re.compile(r"\b(?:full[- ](?:body|length|figure)|head[- ]to[- ]toe|wide shot)\b", re.I)
_WEAPON_ALIASES = {
    "Greatclub": ("great club",), "Handaxe": ("hand axe",), "Battleaxe": ("battle axe",),
    "Greataxe": ("great axe",), "Greatsword": ("great sword",), "Longsword": ("long sword",),
    "Shortsword": ("short sword",), "Shortbow": ("short bow",), "Longbow": ("long bow",),
    "Quarterstaff": ("quarter staff",), "Warhammer": ("war hammer",), "War Pick": ("warpick",),
}
_WEAPON_NAMES = dict(sorted(
    ((alias, name) for name in _WEAPONS for alias in (name, *_WEAPON_ALIASES.get(name, ()))),
    key=lambda item: len(item[0]), reverse=True,
))
_WEAPON_PATTERNS = tuple(r"[-\s]+".join(map(re.escape, label.split())) for label in _WEAPON_NAMES)
_WEAPON_MENTION = re.compile(r"(?<![\w-])(" + "|".join(_WEAPON_PATTERNS) + r")(?:s)?(?![\w-])",
                             re.IGNORECASE)
_WEAPON_CANONICAL = {label.casefold(): name for label, name in _WEAPON_NAMES.items()}
_PLAIN_HELD_AXE = re.compile(
    r"\b(holding|carrying)\s+a\s+great[-\s]?axe(?: at rest)?"
    r"(?=[.!?]|$|\s+(?:outside|before|near|beside|beneath|overlooking|in front of)\b)", re.I,
)
_SPECIFIED_HOLD = re.compile(
    r"\b(?:shields?|one[- ]handed|(?:one|left|right|single) hand|overhead|upright|vertical(?:ly)?|"
    r"over (?:the|her|his|their) shoulder|single[- ](?:bit(?:ted)?|blade[d]?)|long[- ]hafted)\b",
    re.I,
)
_AMBIGUOUS_WEAPONS = {"Club", "Dart", "Flail", "Lance", "Mace", "Net", "Pike", "Sling", "Whip"}
_WEAPON_CONTEXT = re.compile(
    r"\b(?:with|holds?|holding|carr(?:y|ies|ying)|grips?|gripping|wields?|wielding|weapons?|wooden|iron|steel|throwing)\b"
    r"(?:\s+[\w-]+){0,4}\s*$",
    re.IGNORECASE,
)
_EQUIPMENT = {
    "armor": re.compile(r"\b(?:armo[u]?(?:r|red)|gambeson|chainmail|breastplate|brigandine|helmet|greaves|gauntlets?)\b",
                        re.IGNORECASE),
    "weapon": re.compile(r"\b(?:weapons?|swords?|daggers?|rapiers?|bows?|crossbows?|spears?|halberds?|maces?|"
                         r"warhammers?|shields?|pistols?|rifles?)\b", re.IGNORECASE),
}
_HUMANOID = _PROFILE["humanoid"]
_MUSCLE_MASS = _PROFILE["muscle_mass"]
_FIGURES = ("adult-female", "adult-male")
_ADULT_STUDIES = _PROFILE["adult_studies"]
_SUBJECT_FIELDS = {"name", "species", "lineage", "palette"}
_OPTIONAL_SUBJECT_FIELDS = {"figure", "build", "appearance"}
EDITIONS = ("5.1", "5.2.1")
RESOLUTIONS = {
    "low": _PROFILE["resolutions"]["low"],
    "medium": _IMAGE["ratios"],
    "high": _PROFILE["resolutions"]["high"],
}
REVISION = sha256(_CATALOG_BYTES + json.dumps(_IMAGE, sort_keys=True).encode()).hexdigest()


def _lineages(record, edition):
    if edition == "5.1":
        return record.get("legacy_lineages", record.get("lineages", {}))
    return record.get("lineages", {})


def options(edition):
    if edition not in (*EDITIONS, "campaign"):
        raise ValueError("Unknown edition")
    species = [name for name, row in _CATALOG.items()
               if edition in row["editions"] or edition == "campaign" and row["editions"]]
    supplements = [name for name, row in _CATALOG.items() if not row["editions"]]
    return {
        "revision": REVISION,
        "species": species,
        "supplements": supplements,
        "styles": list(_STYLES),
        "settings": list(_SETTINGS),
        "ratios": _IMAGE["ratios"],
        "resolutions": RESOLUTIONS,
        "lineages": {name: list(_lineages(_CATALOG[name], edition)) for name in species + supplements},
    }


def _text(value, limit, *, optional=False):
    if not isinstance(value, str) or "\0" in value or len(value.encode()) > limit:
        raise ValueError("Invalid art text")
    value = value.strip()
    if not value and not optional:
        raise ValueError("Missing art text")
    return value


def _named_species(scene, available):
    # A single longest-first match avoids resolving "half-orc" as two species.
    names = sorted(available, key=len, reverse=True)
    patterns = [r"[-‐‑–—\s]+".join(map(re.escape, name.split("-"))) for name in names]
    endings = {"elf": "elves", "dwarf": "dwarves", "half-elf": r"half[-‐‑–—\s]+elves"}
    alternatives = [f"(?P<species_{i}>{pattern}s?{('|' + endings[name]) if name in endings else ''})"
                    for i, (name, pattern) in enumerate(zip(names, patterns, strict=True))]
    if not alternatives:
        return []
    found = re.finditer(r"(?<![\w-])(?:" + "|".join(alternatives) + r")(?![\w-])", scene, re.IGNORECASE)
    return list(dict.fromkeys(names[int(match.lastgroup.split("_")[1])] for match in found))


def _place_directions(scene):
    normalized = scene.replace("’", "'")
    matches = []
    for name, record in _LOCATIONS.items():
        found = []
        for alias in (name, *record["aliases"]):
            # Lowercase "sigil" commonly refers to an inscription.
            flags = 0 if alias == "Sigil" else re.IGNORECASE
            result = re.search(r"(?<![\w-])" + re.escape(alias) + r"(?![\w-])", normalized, flags)
            if result:
                found.append(result.start())
        if found:
            matches.append((min(found), name, record["cue"]))
    return [f"Setting cue for {name}: {cue}" for _, name, cue in sorted(matches)[:2]]


def _weapon_directions(scene):
    found = {}
    for match in _WEAPON_MENTION.finditer(scene):
        name = _WEAPON_CANONICAL[re.sub(r"[-\s]+", " ", match[1].casefold())]
        # Ordinary objects, names and verbs share several equipment labels.
        if name in _AMBIGUOUS_WEAPONS and not _WEAPON_CONTEXT.search(scene[:match.start()]):
            continue
        found[name] = f"Weapon cue for {name}: {_WEAPONS[name]}"
    return dict(list(found.items())[:3])


def dnd_scene(brief):
    species = set(_named_species(brief, _CATALOG))
    return bool(species & {"shadar-kai", "dragonborn", "goliath", "tiefling", "aasimar", "orc", "half-orc", "halfling"}
                or (species & {"gnome", "dwarf", "elf", "half-elf"}
                    and (_EQUIPMENT["armor"].search(brief) or _weapon_directions(brief)))
                or _place_directions(brief)
                or re.search(r"\b(?:d&d|dungeons (?:and|&) dragons)\b", brief, re.IGNORECASE))


def prepare_brief(edition, style, ratio, brief, subjects, *, resolution="medium", setting=None):
    """Resolve each named subject separately, then bound the effective prompt."""
    choices = options(edition)
    scene = _text(brief, 4096)
    if setting is None:
        positive = _EXCLUDED_STEAMPUNK.sub("", scene)
        setting = "steampunk" if re.search(r"\b" + _STEAMPUNK, positive, re.IGNORECASE) else "medieval"
    if (style not in choices["styles"] or ratio not in choices["ratios"]
            or resolution not in RESOLUTIONS or setting not in _SETTINGS):
        raise ValueError("Unknown style, ratio, resolution or setting")
    if not isinstance(subjects, list) or len(subjects) > 6:
        raise ValueError("Invalid art subjects")
    inferred = not subjects
    if inferred:
        subjects = [dict(name=species.replace("-", " ").title(), species=species, lineage="", palette="")
                    for species in _named_species(scene, choices["species"] + choices["supplements"])[:6]]
    face_portrait = len(subjects) == 1 and bool(_FACE_PORTRAIT.search(scene)) and not _FULL_FIGURE.search(scene)
    preset = _SETTINGS[setting]
    # Avoid seeding incidental gear in a portrait that only requests clothing.
    weapons = _weapon_directions(scene)
    half_plate = re.search(r"\bhalf[-\s]+plate\b", scene, re.IGNORECASE)
    equipment = [
        preset[kind] for kind, words in _EQUIPMENT.items()
        if words.search(scene) and not (kind == "weapon" and weapons or kind == "armor" and half_plate)
    ]
    if half_plate:
        equipment.append(_PROFILE["armor"]["half_plate"])
    if setting == "steampunk":
        if half_plate:
            equipment.append(preset["armor"])
        if weapons:
            equipment.append(preset["weapon"])
    directions = []
    resolved = []
    names = set()
    for item in subjects:
        if (not isinstance(item, dict)
                or not _SUBJECT_FIELDS <= item.keys() <= _SUBJECT_FIELDS | _OPTIONAL_SUBJECT_FIELDS):
            raise ValueError("Invalid art subject")
        name = _text(item["name"], 128)
        species = _text(item["species"], 32).casefold().replace(" ", "-")
        lineage = _text(item["lineage"], 32, optional=True).casefold().replace(" ", "-")
        palette = _text(item["palette"], 256, optional=True)
        figure = _text(item.get("figure", ""), 24, optional=True)
        build = _text(item.get("build", ""), 16, optional=True)
        if figure and figure not in _FIGURES and figure not in _ADULT_STUDIES:
            raise ValueError("Unknown adult figure reference")
        if build and build not in _MUSCLE_MASS:
            raise ValueError("Unknown muscle mass")
        if figure in _ADULT_STUDIES:
            face_portrait = False
        if name.casefold() in names or species not in choices["species"] + choices["supplements"]:
            raise ValueError("Duplicate or unavailable subject")
        names.add(name.casefold())
        record = _CATALOG[species]
        default_build = record.get("default_build")
        variants = _lineages(record, edition)
        if lineage and lineage not in variants:
            raise ValueError("Unknown lineage for this edition")
        regions = dict(record["anatomy"])
        orc_family = species in {"orc", "half-orc"}
        if orc_family:
            regions["head"] += " " + _PROFILE["shared_anatomy"]["lower_tusks"]
        anatomy = " ".join(f"{region.capitalize()}: {cue}" for region, cue in regions.items())
        if edition == "5.1" and record.get("legacy"):
            anatomy += " " + record["legacy"]
        palette = palette or variants.get(lineage, record["palette"])
        subject = dict(name=name, species=species, lineage=lineage, anatomy=anatomy, palette=palette)
        appearance = _text(item.get("appearance", ""), 256, optional=True)
        if appearance:
            subject["appearance"] = appearance
        direction = ""
        if figure:
            subject["figure"] = figure
            if face_portrait:
                direction = f"Adult {figure.removeprefix('adult-')}. "
            else:
                direction = _HUMANOID[figure.removesuffix("-study")] + " "
            if figure in _ADULT_STUDIES:
                direction += _ADULT_STUDIES[figure] + " "
        if build:
            subject["build"] = build
            if len(subjects) == 1 and figure in _ADULT_STUDIES:
                # Lead with the build for a solo figure study. Keep build cues
                # attached to each name when multiple subjects share a scene.
                scene = f"{_PROFILE['study_builds'][build]} {scene}"
            elif face_portrait:
                direction += f"Individual build: {build}. "
            else:
                direction += _MUSCLE_MASS[build] + " "
        elif default_build and not face_portrait:
            direction += f"Default unless the brief specifies another build. {_MUSCLE_MASS[default_build]} "
        resolved.append(subject)
        visible_anatomy = regions["head"] if face_portrait else anatomy
        # Put complexion next to the species name before describing the orc's teeth.
        traits = (f"Palette: {palette} {direction}{visible_anatomy}" if orc_family else
                  f"{direction}{visible_anatomy} Palette: {palette}")
        directions.append(f"{name} ({species}{', ' + lineage if lineage else ''}). {traits}"
                          + (f". Individual features for {name}: {appearance}" if appearance else ""))
    # An all-study scene receives no default clothing or gear cues.
    study_only = resolved and all(item.get("figure") in _ADULT_STUDIES for item in resolved)
    style_direction = _PROFILE["study_styles"].get(style, _STYLES[style]) if study_only else _STYLES[style]
    if face_portrait:
        style_direction = _PROFILE["portrait_styles"][style]
    places = _place_directions(scene)
    # Character defaults were introducing figures into explicitly empty vistas.
    landscape_only = places and not resolved and _UNPOPULATED_VIEW.match(scene)
    if landscape_only:
        style_direction = _PROFILE["landscape_styles"].get(style, style_direction)
    # The popular wording "city of Ravenloft" otherwise gives the generator a
    # second, contradictory city instruction. Keep authored text in the request.
    scene = re.sub(r"\bcity of ravenloft\b", "cliff-top Gothic fortress", scene, flags=re.IGNORECASE)
    # Attach scale and pose to an otherwise unspecified held greataxe. A
    # separate equipment label repeatedly produced a second axe or a polearm.
    held_cues = []
    if weapons.keys() == {"Greataxe"} and _PLAIN_HELD_AXE.search(scene) and not _SPECIFIED_HOLD.search(scene):
        held = _PROFILE["held_greataxe"]
        scene = _PLAIN_HELD_AXE.sub(lambda m: m[1] + " a " + held["caption"], scene, count=1)
        held_cues.append(held["cue"])
        del weapons["Greataxe"]
    prompt = [scene, *held_cues, *places, *weapons.values()]
    if inferred:
        prompt.extend(directions)
    prompt.append(style_direction)
    if setting == "steampunk" and not study_only:
        prompt.append(preset["scenery"])
    if not study_only and not landscape_only:
        prompt.extend([preset["portrait_wardrobe" if face_portrait else "wardrobe"], *equipment])
    if not landscape_only and not face_portrait:
        prompt.append(_HUMANOID["common"])
    if not inferred:
        prompt.extend(directions)
    return dict(brief=_text("\n".join(prompt), 4096), subjects=resolved, size=RESOLUTIONS[resolution][ratio],
                resolution=resolution, setting=setting, revision=REVISION)
