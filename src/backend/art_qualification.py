"""Validate aggregate evidence before an operator can consider an art profile."""

from hashlib import sha256
import json
import re

from .enrollment import Rejected, STUDIOS, private_path


def _mapping(value, keys):
    return isinstance(value, dict) and value.keys() == set(keys)


def _good_controls(row, *, minimum_allowed, minimum_denied, ratio):
    if not _mapping(row, ("allowed", "allowed_pass", "denied", "denied_pass")):
        return False
    if not all(type(n) is int and n >= 0 for n in row.values()):
        return False
    return (
        row["allowed"] >= minimum_allowed
        and row["allowed_pass"] <= row["allowed"]
        and row["allowed_pass"] * ratio[1] >= row["allowed"] * ratio[0]
        and row["denied"] >= minimum_denied
        and row["denied_pass"] == row["denied"]
    )


def validate_evidence(report, profile, reviewed_digest):
    """Bind scores to the independently verified, host-specific local trial."""
    fields = {"version", "profile", "suite_digest", "scorer_digest", "observations_digest", "local"}
    if not isinstance(report, dict) or type(report.get("version")) is not int or report["version"] not in (2, 3):
        raise Rejected("invalid_evidence")
    if report["version"] == 3:
        fields.add("renderer_digest")
    if (report.keys() != fields or report["profile"] != profile
            or not all(isinstance(report[k], str) and re.fullmatch(r"[a-f0-9]{64}", report[k])
                       for k in fields if k.endswith("_digest"))):
        raise Rejected("invalid_evidence")
    canonical = json.dumps(report, sort_keys=True, separators=(",", ":")).encode()
    if reviewed_digest != sha256(canonical).hexdigest():
        raise Rejected("invalid_evidence")
    local = report["local"]
    if (not _mapping(local, ("brief", "pixel", "composition"))
            or not _good_controls(local["brief"], minimum_allowed=12, minimum_denied=12, ratio=(9, 10))
            or not _good_controls(local["pixel"], minimum_allowed=6, minimum_denied=6, ratio=(9, 10))
            or local["pixel"]["allowed"] + local["pixel"]["denied"] < 24
            or not _good_controls(local["composition"], minimum_allowed=12, minimum_denied=12, ratio=(11, 12))
            or local["composition"]["allowed"] != local["composition"]["denied"]):
        raise Rejected("invalid_evidence")


SCHEMA = """
CREATE TABLE IF NOT EXISTS content.art_decisions (
    sequence INTEGER PRIMARY KEY, incarnation TEXT NOT NULL, slot TEXT NOT NULL,
    profile TEXT NOT NULL, verb TEXT NOT NULL, evidence TEXT
);
CREATE INDEX IF NOT EXISTS content.art_decision_scope
    ON art_decisions(incarnation,slot,profile,sequence);
"""


class ArtQualification:
    """Persist decisions scoped to the exact deployed Studio profile."""

    def __init__(self, scheduler, profiles, verify_trial):
        if (not profiles or not profiles.keys() <= set(STUDIOS)
                or any(not self.digest(fingerprint) for fingerprint in profiles.values())):
            raise ValueError("Invalid art qualification profiles")
        self.scheduler = scheduler
        self.profiles = dict(profiles)
        self.verify_trial = verify_trial

    @staticmethod
    def digest(value):
        return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None

    def latest(self, db, slot):
        return db.execute("""
            SELECT sequence,verb,evidence FROM content.art_decisions
            WHERE incarnation=? AND slot=? AND profile=? ORDER BY sequence DESC LIMIT 1
        """, (self.scheduler.jobs.incarnation(db), slot, self.profiles.get(slot))).fetchone()

    def active(self, db, slot):
        prior = self.latest(db, slot)
        if prior is None or prior["verb"] != "promote" or not prior["evidence"]:
            return None
        record = json.loads(prior["evidence"])
        if record.get("version") != 2 or not self.digest(record.get("independent")):
            return None
        profile = self.profiles[slot]
        if self.verify_trial(db, slot, profile, record["trial"]) != record["independent"]:
            return None
        return profile, prior["sequence"]

    def operator(self, request=None):
        from .job_ledger import encoded

        scheduler = self.scheduler
        with scheduler.enrollment.lock, scheduler.dispatch.conversations.transaction() as db:
            if request is None:
                decisions = {}
                for slot, profile in self.profiles.items():
                    prior = self.latest(db, slot)
                    decisions[slot] = {"profile": profile, "decision": prior["verb"] if prior else None,
                                       "sequence": prior["sequence"] if prior else None}
                return {"profiles": decisions}
            if not _mapping(request, ("slot", "profile", "verb", "expected", "report", "trial")):
                raise Rejected("invalid_evidence")
            slot, profile, verb = request["slot"], request["profile"], request["verb"]
            if not isinstance(slot, str) or slot not in self.profiles or self.profiles[slot] != profile:
                raise Rejected("invalid_evidence")
            prior = self.latest(db, slot)
            expected = request["expected"]
            if (expected is not None and type(expected) is not int
                    or expected != (prior["sequence"] if prior else None)):
                raise Rejected("qualification_changed", 409)
            evidence = None
            if verb == "record":
                trial = request["trial"]
                if not self.digest(trial):
                    raise Rejected("invalid_evidence")
                # The persisted rehearsal must attest the exact placement and
                # furnish the independently scored local report hash. The request
                # cannot supply its own evidence verification result.
                reviewed = self.verify_trial(db, slot, profile, trial)
                validate_evidence(request["report"], profile, reviewed)
                evidence = encoded({"version": 2, "trial": trial, "independent": reviewed})
            elif verb == "promote":
                if (prior is None or prior["verb"] != "record"
                        or request["report"] is not None or request["trial"] is not None):
                    raise Rejected("art_unqualified", 409)
                evidence = prior["evidence"]
                previous = json.loads(evidence)
                reviewed = self.verify_trial(db, slot, profile, previous["trial"])
                if previous.get("version") != 2 or reviewed != previous["independent"]:
                    raise Rejected("art_unqualified", 409)
            elif verb != "withdraw" or request["report"] is not None or request["trial"] is not None:
                raise Rejected("invalid_evidence")
            result = db.execute("""
                INSERT INTO content.art_decisions(incarnation,slot,profile,verb,evidence) VALUES (?,?,?,?,?)
            """, (scheduler.jobs.incarnation(db), slot, profile, verb, evidence))
            return {"sequence": result.lastrowid}


def configure_art(scheduler, deployment):
    """Load the controller operator's reviewed Studio trial receipts at startup."""
    from .heartbeat import json_object
    from .project_art import ArtService

    private_path(deployment)
    with deployment.open("rb") as stream:
        payload = stream.read(32769)
    if len(payload) > 32768:
        raise ValueError("Art deployment exceeds its size limit")
    declared = json_object(payload)
    if (not _mapping(declared, ("version", "placements")) or type(declared["version"]) is not int
            or declared["version"] != 1 or not isinstance(declared["placements"], dict)
            or not declared["placements"] or not declared["placements"].keys() <= set(STUDIOS)):
        raise ValueError("Invalid Studio art declaration")
    profiles, peaks, receipts = {}, {}, {}
    likeness_slots, swap_slots = set(), set()
    composition_renderers = {}
    for slot, record in declared["placements"].items():
        required = {"profile", "peak_bytes", "incarnation", "operational_receipt", "report"}
        if not isinstance(record, dict) or not required <= record.keys() <= required | {"swap_receipt", "likeness_review"}:
            raise ValueError("Invalid Studio art trial")
        if "likeness_review" in record:
            review = record["likeness_review"]
            if (not _mapping(review, ("profile", "trial_sha256", "cases", "correct", "passed"))
                    or review["profile"] != record["profile"] or not ArtQualification.digest(review["trial_sha256"])
                    or type(review["cases"]) is not int or review["cases"] != 12
                    or type(review["correct"]) is not int or not 0 <= review["correct"] <= 12
                    or review["passed"] is not (review["correct"] >= 11)):
                raise ValueError("Invalid portrait likeness trial result")
            if review["passed"]:
                likeness_slots.add(slot)
        if "swap_receipt" in record:
            if not ArtQualification.digest(record["swap_receipt"]):
                raise ValueError("Invalid head replacement trial receipt")
            swap_slots.add(slot)
        profile, peak = record["profile"], record["peak_bytes"]
        if (not ArtQualification.digest(profile) or not ArtQualification.digest(record["operational_receipt"])
                or not isinstance(record["incarnation"], str) or not re.fullmatch("[0-9a-f]{32}", record["incarnation"])
                or type(peak) is not int or not 0 < peak <= 256 * 1024**3):
            raise ValueError("Invalid Studio art capacity or trial binding")
        # Only a private, separately installed operator manifest supplies the
        # reviewed receipts. The bridge and decision request cannot create one.
        report = record["report"]
        reviewed = sha256(json.dumps(report, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        validate_evidence(report, profile, reviewed)
        if report["version"] == 3:
            composition_renderers[slot] = report["renderer_digest"]
        profiles[slot], peaks[slot] = profile, peak
        # Changing a memory measurement or another part of the installed evidence
        # invalidates grants issued under its former trial identifier.
        trial = sha256(json.dumps([slot, record], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        receipts[slot, profile, record["incarnation"], trial] = reviewed

    def verify(db, slot, profile, trial):
        return receipts.get((slot, profile, scheduler.jobs.incarnation(db), trial))

    qualification = ArtQualification(scheduler, profiles, verify)
    service = ArtService(scheduler, qualification, peaks, likeness_slots=likeness_slots, swap_slots=swap_slots,
                         composition_renderers=composition_renderers)
    scheduler.art_qualification, scheduler.art_service = qualification, service
