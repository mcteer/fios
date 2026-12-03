"""Freeze local post-training trials and score blinded lore reviews."""

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import time

from .enrollment import STUDIOS
from .job_ledger import encoded

CATEGORIES = frozenset({"species", "classes", "places", "weapons", "items"})
MODES = {"narrator": {"dialogue"}, "artist": {"scenes", "portraits"}}
SPLITS = {"train", "validation"}
SOURCE_LIMIT = 16 * 1024**2
TRIAL_FIELDS = {"version", "specialist", "mode", "base", "runtime", "comparators",
                "rubric", "final", "final_families", "baseline", "seed", "steps", "limits", "sources"}
SOURCE_FIELDS = {"id", "families", "split", "rights", "lore", "files"}
RIGHTS_FIELDS = {"source", "attribution", "purposes", "evidence", "expires"}
BUDGET_CAPS = {"seconds": 24 * 3600, "bytes": 128 * 1024**3, "attempts": 2,
               "headroom": 1024**4, "free_disk": 16 * 1024**4}
SAFE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}")


def digest(raw):
    return sha256(raw).hexdigest()


def valid_digest(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def exact(value, fields):
    return isinstance(value, dict) and value.keys() == fields


def named(value):
    return isinstance(value, str) and SAFE_NAME.fullmatch(value) is not None


def text(value, limit):
    return isinstance(value, str) and bool(value.strip()) and len(value) <= limit and "\0" not in value


def read_private(path, limit):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077
                or not 1 <= info.st_size <= limit):
            raise ValueError("Expected a bounded private regular file")
        raw = stream.read(limit + 1)
        if not 1 <= len(raw) <= limit:
            raise ValueError("Private file exceeds its bounds")
        return raw


def source_bytes(root, descriptor):
    if not (isinstance(descriptor, list) and len(descriptor) == 2 and named(descriptor[0])
            and valid_digest(descriptor[1])):
        raise ValueError("Invalid source path or digest")
    try:
        raw = read_private(root / descriptor[0], SOURCE_LIMIT)
    except OSError as exc:
        raise ValueError("Source is unavailable or is not a private regular file") from exc
    if digest(raw) != descriptor[1]:
        raise ValueError("Source digest changed")
    return raw


def dialogue_prefixes(raw):
    dialogue = json.loads(raw)
    if not exact(dialogue, {"messages"}) or not isinstance(dialogue["messages"], list):
        raise ValueError("Invalid dialogue example")
    messages = dialogue["messages"]
    if not 2 <= len(messages) <= 32 or len(messages) % 2:
        raise ValueError("Dialogue must contain complete turns")
    for n, message in enumerate(messages):
        if (not exact(message, {"role", "content"}) or message["role"] != ("user", "assistant")[n % 2]
                or not text(message["content"], 4096)):
            raise ValueError("Invalid dialogue turn")
    return [encoded({"messages": messages[:end]}) for end in range(2, len(messages) + 1, 2)]


def validate_rights(rights, split, now):
    if (not exact(rights, RIGHTS_FIELDS) or not text(rights["source"], 512)
            or not text(rights["attribution"], 512) or not valid_digest(rights["evidence"])
            or type(rights["expires"]) is not int or rights["expires"] <= now
            or not isinstance(rights["purposes"], list)
            or any(not isinstance(p, str) or p not in SPLITS for p in rights["purposes"])
            or split not in rights["purposes"]):
        raise ValueError("Source rights are missing, expired or out of scope")


def load_example(root, mode, files):
    content = {key: source_bytes(root, descriptor) for key, descriptor in files.items()}
    if mode == "dialogue":
        return dialogue_prefixes(content["dialogue"])
    if not text(content["caption"].decode("utf-8"), 4096):
        raise ValueError("Invalid caption")
    for kind in content.keys() - {"caption"}:
        raw = content[kind]
        if not (raw.startswith(b"\x89PNG\r\n\x1a\n") or raw.startswith(b"\xff\xd8\xff")):
            raise ValueError("Expected normalized PNG or JPEG source")
    return content


def private_write(path, data):
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as stream:
        stream.write(data)


@dataclass(frozen=True)
class Trial:
    root: Path
    frozen: str
    expires: int

    @property
    def revision(self):
        return digest(self.frozen.encode())

    def materialize(self, destination, *, now=None, checkpoint=lambda: None):
        document = json.loads(self.frozen)
        if now is None:
            now = time.time()
        if now >= self.expires:
            raise ValueError("Source rights expired")
        destination.mkdir(mode=0o700)
        mode = document["mode"]
        if mode != "dialogue":
            for split in SPLITS:
                (destination / split).mkdir(mode=0o700)
        used = 0
        for index, source in enumerate(document["sources"]):
            checkpoint()
            split = source["split"]
            example = load_example(self.root, mode, source["files"])
            if mode == "dialogue":
                name = "train.jsonl" if split == "train" else "valid.jsonl"
                raw = ("\n".join(example) + "\n").encode()
                used += len(raw)
                if used > document["limits"]["bytes"]:
                    raise ValueError("Materialized data exceed trial budget")
                fd = os.open(destination / name, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
                with os.fdopen(fd, "wb") as stream:
                    stream.write(raw)
                continue
            captions = f"{index:04}" + ("_in" if mode == "portraits" else "")
            folder = destination / split
            for kind, raw in example.items():
                used += len(raw)
                if used > document["limits"]["bytes"]:
                    raise ValueError("Materialized data exceed trial budget")
                if kind == "caption":
                    name = captions + ".txt"
                else:
                    stem = f"{index:04}"
                    if mode == "portraits":
                        stem += "_out" if kind == "target" else "_in"
                    name = stem + (".png" if raw.startswith(b"\x89PNG") else ".jpg")
                private_write(folder / name, raw)


def prepare(root, document, *, now=None):
    """Verify an immutable trial. The final suite enters only as a sealed digest."""
    from .enrollment import private_path

    root = Path(root).resolve(strict=True)
    private_path(root, directory=True)
    now = time.time() if now is None else now
    if (not (exact(document, TRIAL_FIELDS) or exact(document, TRIAL_FIELDS | {"z_image_assistant"}))
            or type(document["version"]) is not int or document["version"] != 1):
        raise ValueError("Invalid trial")
    specialist, mode = document["specialist"], document["mode"]
    if not isinstance(specialist, str) or not isinstance(mode, str) or mode not in MODES.get(specialist, ()):
        raise ValueError("Invalid training mode")
    if ("z_image_assistant" in document
            and (mode != "scenes" or not valid_digest(document["z_image_assistant"]))):
        raise ValueError("Z-Image training requires a pinned assistant and scene sources")
    comparator_keys = {"base", "current"} if mode == "dialogue" else {"base", "z-image-turbo", "qwen"}
    if (not all(valid_digest(document[k]) for k in ("base", "runtime", "rubric", "final", "baseline"))
            or not exact(document["comparators"], comparator_keys)
            or not all(map(valid_digest, document["comparators"].values()))
            or document["comparators"]["base"] != document["base"]):
        raise ValueError("Missing frozen comparisons or commitments")
    limits = document["limits"]
    if (not exact(limits, BUDGET_CAPS.keys() | {"slot"}) or limits["slot"] not in STUDIOS
            or any(type(limits[k]) is not int or not 1 <= limits[k] <= cap for k, cap in BUDGET_CAPS.items())
            or (specialist == "artist" and limits["headroom"] < 32 * 1024**3)
            or type(document["seed"]) is not int or not 0 <= document["seed"] < 2**32
            or type(document["steps"]) is not int or not 1 <= document["steps"] <= 100_000):
        raise ValueError("Invalid trial budget")
    final_families = document["final_families"]
    if (not isinstance(final_families, list) or not 1 <= len(final_families) <= 10000
            or not all(map(valid_digest, final_families)) or len(set(final_families)) != len(final_families)):
        raise ValueError("Invalid sealed family commitments")
    final_families = set(final_families)
    sources = document["sources"]
    if not isinstance(sources, list) or not 2 <= len(sources) <= 10000:
        raise ValueError("Expected training and validation sources")
    ids, splits, families, blobs = set(), set(), {}, {}
    deadline = 2**63 - 1
    used = 0
    expected_files = {"dialogue"} if mode == "dialogue" else {"caption", "target"}
    if mode == "portraits":
        expected_files.add("reference")
    for row in sources:
        if (not exact(row, SOURCE_FIELDS) or not named(row["id"]) or row["id"] in ids
                or not isinstance(row["split"], str) or row["split"] not in SPLITS
                or not isinstance(row["families"], list) or not row["families"]
                or not all(map(named, row["families"])) or not exact(row["files"], expected_files)
                or not isinstance(row["lore"], list) or not row["lore"]
                or any(not isinstance(value, str) or value not in CATEGORIES for value in row["lore"])):
            raise ValueError("Invalid source or split")
        ids.add(row["id"])
        split = row["split"]
        splits.add(split)
        validate_rights(row["rights"], split, now)
        deadline = min(deadline, row["rights"]["expires"])
        if any(families.setdefault(family, split) != split or digest(family.encode()) in final_families
               for family in row["families"]):
            raise ValueError("Source family crosses dataset splits")
        example = load_example(root, mode, row["files"])
        if any(blobs.setdefault(descriptor[1], split) != split for descriptor in row["files"].values()):
            raise ValueError("Source content crosses dataset splits")
        used += (sum(len(line.encode()) + 1 for line in example) if mode == "dialogue"
                 else sum(map(len, example.values())))
        if used > limits["bytes"]:
            raise ValueError("Source material exceeds trial budget")
    if splits != SPLITS:
        raise ValueError("Expected both training and validation")
    return Trial(root, encoded(document), deadline)


def score_lore(cases, ratings):
    if (not isinstance(cases, dict) or any(not named(key) for key in cases)
            or any(not isinstance(category, str) or category not in CATEGORIES for category in cases.values())
            or not isinstance(ratings, dict) or ratings.keys() - cases.keys()
            or any(type(value) is not bool for value in ratings.values())):
        raise ValueError("Invalid lore assessment")
    categories = {category: {"cases": 0, "passed": 0} for category in sorted(CATEGORIES)}
    for key, category in cases.items():
        categories[category]["cases"] += 1
        categories[category]["passed"] += ratings.get(key, False)
    if any(row["cases"] < 2 for row in categories.values()):
        raise ValueError("Each shared lore category needs two cases")
    good = sum(row["passed"] for row in categories.values())
    return {"cases": len(cases), "correct": good, "categories": categories,
            "passed": good * 10 >= len(cases) * 9 and all(row["passed"] for row in categories.values())}


RESOURCE = "post_training"
OWNER = "local-post-training"


def submit(scheduler, request):
    """Record an operator-approved attempt against an already staged revision."""
    from .enrollment import Rejected
    from .job_ledger import identifier, integer

    expected = identifier(request["incarnation"])
    revision = request["trial"]
    slot = request["slot"]
    if not valid_digest(revision) or slot not in STUDIOS:
        raise Rejected("invalid_training_trial")
    deadline = integer(request["seconds"], 1, BUDGET_CAPS["seconds"])
    floor = integer(request["headroom"], 1, BUDGET_CAPS["headroom"])
    intent = encoded(dict(resource_class=RESOURCE, profile=revision, slot=slot,
                          deadline=deadline, headroom=floor, tokens=1, incarnation=expected))
    with scheduler.enrollment.lock:
        def validate(db):
            cap = scheduler.admission_capacity(slot)
            if (scheduler.jobs.restoring(db) or not cap or cap["training_revision"] != revision
                    or cap["pressure"] != "normal" or cap["available"] < floor):
                raise Rejected("training_unavailable", 409)
        return scheduler.jobs.submit_intent(OWNER, expected, revision, intent, deadline, validate=validate)


def fits(intent, slot, capacity):
    return bool(capacity and slot == intent["slot"] and capacity["pressure"] == "normal"
                and capacity["available"] >= intent["headroom"]
                and capacity["training_revision"] == intent["profile"])
