"""Keep private visual iteration resumable until every species has a match."""

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import stat
import struct
from tempfile import NamedTemporaryFile

from .art_png import valid_png
from .art_storage import ART_LIMIT
from .enrollment import private_path
from .post_training import digest, exact, named, private_write, read_private
from .post_training_review import VISUAL_GROUPS

ASPECTS = (
    "species", "face", "complexion", "proportions", "scale", "pose", "expression",
    "hands", "clothing", "equipment", "setting", "composition", "lighting",
    "color", "materials",
)


def _reference_digest(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or not 1 <= info.st_size <= ART_LIMIT:
            raise ValueError("Expected a bounded reference image file")
        raw = stream.read(ART_LIMIT + 1)
        if not 1 <= len(raw) <= ART_LIMIT:
            raise ValueError("Reference exceeds its bounds")
        return digest(raw)


def initialize(root, cases):
    """Pin the reference bytes and create a new private checkpoint."""
    if not isinstance(cases, dict) or any(
        not named(key) or not exact(case, {"species", "reference"})
        or case["species"] not in VISUAL_GROUPS or not isinstance(case["reference"], str)
        for key, case in cases.items()
    ):
        raise ValueError("Expected named species cases with reference paths")
    if {case["species"] for case in cases.values()} != VISUAL_GROUPS:
        raise ValueError("The review must cover every catalog species")
    pinned = {}
    for key, case in cases.items():
        ref = Path(case["reference"]).resolve(strict=True)
        pinned[key] = {**case, "reference": str(ref), "sha256": _reference_digest(ref)}
    root.mkdir(mode=0o700)
    private_write(root / "lock", b"")
    private_write(root / "checkpoint.json", json.dumps({"cases": pinned, "attempts": []}).encode())


def _replace(destination, data):
    with NamedTemporaryFile(dir=destination.parent, prefix=".iteration-", delete=False) as stream:
        path = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
            os.replace(path, destination)
        finally:
            path.unlink(missing_ok=True)


def _save(root, state):
    # Write the decision before unlinking failed output so cleanup can resume.
    _replace(root / "checkpoint.json", json.dumps(state).encode())


def _checked_png(data):
    if len(data) < 24 or not valid_png(data, struct.unpack_from(">II", data, 16), ART_LIMIT):
        raise ValueError("Expected a valid normalized RGB PNG")
    return data


def publish_image(root, number, png):
    """Atomically make one checked renderer result available for comparison."""
    _checked_png(png)
    with _checkpoint(root) as state:
        work = _work(root, state)
        if type(number) is not int or work["action"] != "render" or work["attempt"] != number:
            raise ValueError("Expected an unpublished current attempt")
        _replace(_paths(root, number)[0], png)
        return _work(root, state)


def _paths(root, number):
    return root / f"attempt-{number}.png", root / f"attempt-{number}-preview.jpg"


@contextmanager
def _checkpoint(root):
    private_path(root, directory=True)
    private_path(root / "lock")
    with (root / "lock").open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = root / "checkpoint.json"
        private_path(path)
        state = json.loads(path.read_bytes())
        changed = False
        for number, attempt in enumerate(state["attempts"], 1):
            if attempt["state"] != "accepted":
                continue
            try:
                valid = digest(read_private(_paths(root, number)[0], ART_LIMIT)) == attempt["image_digest"]
            except (OSError, ValueError):
                valid = False
            if not valid:
                attempt.update(state="rejected", failure="Accepted image was missing or its bytes changed")
                changed = True
        if changed:
            _save(root, state)
        for number, attempt in enumerate(state["attempts"], 1):
            image, preview = _paths(root, number)
            if attempt["state"] == "rejected":
                image.unlink(missing_ok=True)
            if attempt["state"] != "pending":
                preview.unlink(missing_ok=True)
        for reference in state["cases"].values():
            if _reference_digest(reference["reference"]) != reference["sha256"]:
                raise ValueError("The pinned reference changed. Restore its original bytes to resume.")
        yield state


def _work(root, state):
    gallery, latest = {}, {}
    for number, attempt in enumerate(state["attempts"], 1):
        case = attempt["case"]
        reference = state["cases"][case]
        image, preview = _paths(root, number)
        work = {"case": case, "attempt": number, "image": str(image), "preview": str(preview),
                "reference": reference["reference"], "previous": attempt["request"]}
        if attempt["state"] == "pending":
            return {**work, "action": "compare" if image.is_file() else "render"}
        latest[case] = attempt
        if attempt["state"] == "accepted":
            gallery[case] = str(image)
    for case, reference in state["cases"].items():
        if case in gallery:
            continue
        work = {"case": case, "reference": reference["reference"]}
        if case not in latest:
            return {**work, "action": "generate"}
        previous = latest[case]
        return {**work, "action": "iterate", "previous": previous["request"],
                "feedback": previous.get("failure") or previous["review"]}
    return {"action": "review_gallery", "gallery": gallery}


def advance(root):
    """Return the next operation, recovering rejected-image cleanup after interruption."""
    with _checkpoint(root) as state:
        return _work(root, state)


def start_attempt(root, case, request):
    """Reserve private paths and retain the prompt before rendering can start."""
    if (not isinstance(request, dict) or not {"prompt", "seed", "model"} <= request.keys()
            or len(json.dumps(request).encode()) > 32768
            or not isinstance(request["prompt"], str) or not request["prompt"].strip()
            or not isinstance(request["model"], str) or not request["model"].strip()
            or type(request["seed"]) is not int or not 0 <= request["seed"] < 2**32):
        raise ValueError("Expected a prompt, seed, and model")
    with _checkpoint(root) as state:
        work = _work(root, state)
        if work["action"] not in {"generate", "iterate"} or work["case"] != case:
            raise ValueError("Resume the work returned by next")
        if any(item["case"] == case and item["request"] == request for item in state["attempts"]):
            raise ValueError("Revise the failed attempt using the recorded comparison")
        state["attempts"].append({"case": case, "request": request, "state": "pending"})
        _save(root, state)
        return _work(root, state)


def record_review(root, number, review):
    """Compare every aspect, and retain pixels only when each aspect passes."""
    if not exact(review, set(ASPECTS)) or any(
        not exact(row, {"close", "note"}) or type(row["close"]) is not bool
        or not isinstance(row["note"], str) or not row["note"].strip() or len(row["note"]) > 4096
        for row in review.values()
    ):
        raise ValueError("Record a judgment and observation for every comparison aspect")
    return _finish(root, number, review=review)


def record_failure(root, number, reason):
    """Record a renderer error or withheld output without fabricating a comparison."""
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 4096:
        raise ValueError("Expected a concrete render failure")
    return _finish(root, number, failure=reason)


def _finish(root, number, *, review=None, failure=None):
    with _checkpoint(root) as state:
        work = _work(root, state)
        if type(number) is not int or work["action"] not in {"render", "compare"} or work["attempt"] != number:
            raise ValueError("Expected the current attempt")
        image, preview = _paths(root, number)
        attempt = state["attempts"][number - 1]
        if review is not None:
            if work["action"] != "compare":
                raise ValueError("The current attempt has no image to compare")
            attempt["image_digest"] = digest(_checked_png(read_private(image, ART_LIMIT)))
            attempt["review"] = review
        else:
            attempt["failure"] = failure
        passed = review is not None and all(row["close"] for row in review.values())
        attempt["state"] = "accepted" if passed else "rejected"
        _save(root, state)
        if not passed:
            image.unlink(missing_ok=True)
        preview.unlink(missing_ok=True)
        return _work(root, state)
