"""Operator decisions over independently reviewed, local specialist artifacts."""

from hashlib import sha256
import json
import re

from .enrollment import Rejected, STUDIOS
from .job_ledger import encoded, identifier
from .post_training import CATEGORIES, OWNER, RESOURCE, exact, read_private, valid_digest
from .post_training_review import NARRATION, RATIOS, REQUIRED_VISUAL_ANCHORS, STYLES, VISUAL_GROUPS

NARRATOR = "narrator"
SCENES = "scenes"
PORTRAITS = "portraits"
CAPABILITIES = (NARRATOR, SCENES, PORTRAITS)
SCHEMA = """
CREATE TABLE IF NOT EXISTS specialist_decisions (
    sequence INTEGER PRIMARY KEY, incarnation TEXT NOT NULL, capability TEXT NOT NULL,
    slot TEXT NOT NULL, evidence TEXT NOT NULL, enabled INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS specialist_current
    ON specialist_decisions(incarnation,capability,slot,sequence);
CREATE TABLE IF NOT EXISTS specialist_withdrawals (source TEXT PRIMARY KEY);
"""


def hash_document(value):
    return sha256(encoded(value).encode()).hexdigest()


def count(value, low, high):
    return type(value) is int and low <= value <= high


def minimum(row, key, total, numerator, denominator):
    return count(row.get(key), 0, total) and row[key] * denominator >= total * numerator


def lore_pass(lore):
    if not exact(lore, {"cases", "correct", "categories", "passed"}):
        return False
    groups = lore["categories"]
    return (lore["passed"] is True and exact(groups, CATEGORIES)
            and all(exact(row, {"cases", "passed"}) and count(row["cases"], 2, 10000)
                    and count(row["passed"], 1, row["cases"]) for row in groups.values())
            and lore["cases"] == sum(row["cases"] for row in groups.values())
            and lore["correct"] == sum(row["passed"] for row in groups.values())
            and minimum(lore, "correct", lore["cases"], 9, 10))


def quality_pass(capability, report, candidate, profile):
    if not isinstance(report, dict) or report.get("passed") is not True:
        return False
    total = report.get("cases")
    if capability == PORTRAITS:
        return (report.get("profile") == profile and valid_digest(report.get("trial_sha256"))
                and count(total, 12, 10000) and minimum(report, "correct", total, 9, 10)
                and minimum(report, "close", total, 9, 10))
    if (report.get("candidate") != candidate or not valid_digest(report.get("suite"))
            or report.get("hard_checks") is not True or not lore_pass(report.get("lore"))):
        return False
    if capability == NARRATOR:
        uses, wins = report.get("by_use"), report.get("wins")
        return (count(total, 24, 10000) and minimum(report, "usable", total, 85, 100)
                and exact(wins, {"current", "unmodified"})
                and all(minimum(wins, key, total, 2, 3) for key in wins)
                and exact(uses, NARRATION)
                and all(exact(row, {"cases", "passed"}) and count(row["cases"], 4, total)
                        and count(row["passed"], 0, row["cases"]) for row in uses.values())
                and total == sum(row["cases"] for row in uses.values())
                and report["usable"] == sum(row["passed"] for row in uses.values()))
    return (count(total, 52, 20000) and minimum(report, "usable", total, 9, 10)
            and report.get("passed_anchors") == [list(pair) for pair in sorted(REQUIRED_VISUAL_ANCHORS)]
            and report.get("passed_groups") == [list(pair) for pair in sorted(
                (style, species) for style in STYLES for species in VISUAL_GROUPS)]
            and report.get("passed_framings") == [list(pair) for pair in sorted(
                (style, ratio) for style in STYLES for ratio in RATIOS)])


def adult_anatomy_pass(report, candidate, profile):
    fields = {"candidate", "profile", "base", "suite", "cases", "base_passed", "candidate_passed"}
    return (exact(report, fields) and report["candidate"] == candidate and report["profile"] == profile
            and valid_digest(report["base"]) and valid_digest(report["suite"])
            and count(report["cases"], 4, 10000)
            and all(count(report[key], report["cases"], report["cases"])
                    for key in ("base_passed", "candidate_passed")))


class SpecialistRelease:
    """An installed evidence file cannot activate itself. The private operator must select it."""

    def __init__(self, scheduler, declaration):
        from .art_qualification import validate_evidence
        from .model_catalog import Profile
        from .project_modes import DM_PRESET

        if scheduler.catalog is None or scheduler.catalog.synthetic or scheduler.dispatch is None:
            raise ValueError("Specialist release requires a production controller")
        self.scheduler = scheduler
        data = json.loads(read_private(declaration, 512 * 1024))
        if not exact(data, {"version", "reviews"}) or data["version"] != 1 or not isinstance(data["reviews"], list):
            raise ValueError("Invalid specialist deployment")
        self.reviews = {}
        for record in data["reviews"]:
            fields = {"capability", "candidate", "slot", "profile", "peak_bytes", "policy", "preset", "fit",
                      "sources", "expires", "quality", "policy_review", "operating_review", "model", "adult_anatomy"}
            if not exact(record, fields):
                raise ValueError("Invalid specialist evidence fields")
            capability, candidate, profile = (record[key] for key in ("capability", "candidate", "profile"))
            if (capability not in CAPABILITIES or record["slot"] not in STUDIOS
                    or any(not valid_digest(record[key]) for key in
                           ("candidate", "profile", "policy", "preset", "operating_review"))
                    or not isinstance(record["fit"], str) or not re.fullmatch(r"[a-f0-9]{32}", record["fit"])
                    or not isinstance(record["sources"], list) or not 1 <= len(record["sources"]) <= 10000
                    or not all(map(valid_digest, record["sources"]))
                    or sorted(set(record["sources"])) != record["sources"]
                    or not count(record["expires"], 1, 2**63 - 1)
                    or not count(record["peak_bytes"], 1, 256 * 1024**3)
                    or not quality_pass(capability, record["quality"], candidate, profile)):
                raise ValueError("Invalid specialist qualification")
            if capability == NARRATOR:
                model = Profile.parse(record["model"])
                doc = model.document()
                if (doc["alias"] != NARRATOR or model.revision != profile or doc["policy"] != record["policy"]
                        or record["preset"] != DM_PRESET or doc["adapter"] != candidate
                        or not valid_digest(record["policy_review"]) or record["adult_anatomy"] is not None):
                    raise ValueError("Narrator profile does not match its evidence")
            else:
                if (record["model"] is not None or record["preset"] != profile
                        or not adult_anatomy_pass(record["adult_anatomy"], candidate, profile)):
                    raise ValueError("Art profile does not match its evidence")
                validate_evidence(record["policy_review"], profile, hash_document(record["policy_review"]))
            evidence = hash_document(record)
            if evidence in self.reviews:
                raise ValueError("Duplicate specialist qualification")
            self.reviews[evidence] = record
        with scheduler.jobs.transaction() as db:
            for statement in SCHEMA.strip().rstrip(";").split(";"):
                db.execute(statement)

    def eligible(self, db, record):
        scheduler = self.scheduler
        if (record["policy"] != scheduler.dispatch.policy_revision or record["expires"] <= scheduler.wall()):
            return False
        job = db.execute("SELECT state, intent, receipts FROM jobs WHERE id=? AND owner=?",
                         (record["fit"], OWNER)).fetchone()
        if not job or job["state"] != "succeeded":
            return False
        intent = json.loads(job["intent"])
        receipt = json.loads(job["receipts"]).get(intent.get("slot"), {})
        lineage = hash_document({"sources": record["sources"], "expires": record["expires"]})
        return (intent["resource_class"] == RESOURCE and intent["incarnation"] == scheduler.jobs.incarnation(db)
                and receipt.get("training_candidate") == record["candidate"]
                and receipt.get("training_lineage") == lineage
                and (record["capability"] == NARRATOR or receipt.get("training_base") == record["adult_anatomy"]["base"])
                and not db.execute("SELECT 1 FROM specialist_withdrawals WHERE source IN "
                                   "(SELECT value FROM json_each(?))", (encoded(record["sources"]),)).fetchone())

    def active(self, db, capability, slot):
        row = db.execute("""
            SELECT sequence,evidence,enabled FROM specialist_decisions
            WHERE incarnation=? AND capability=? AND slot=? ORDER BY sequence DESC LIMIT 1
        """, (self.scheduler.jobs.incarnation(db), capability, slot)).fetchone()
        record = self.reviews.get(row["evidence"]) if row and row["enabled"] else None
        return (record, row["sequence"]) if record and self.eligible(db, record) else None

    def choices(self, db, capability):
        for slot in STUDIOS:
            active = self.active(db, capability, slot)
            if active:
                yield slot, *active

    def narrator(self, db, *, slot=None, sequence=None):
        active = self.choices(db, NARRATOR) if slot is None else (
            (host, record, current) for host, record, current in self.choices(db, NARRATOR)
            if host == slot and current == sequence)
        choices = list(active)
        if not choices:
            return None
        host, record, number = min(choices, key=lambda choice: (
            not bool(self.scheduler.admission_capacity(choice[0])), choice[0]))
        return dict(record["model"], revision=record["profile"], peaks={host: record["peak_bytes"]},
                    slot=host, qualification=number, preset=record["preset"])

    def operator(self, action, data):
        jobs = self.scheduler.jobs
        with self.scheduler.enrollment.lock, jobs.transaction() as db:
            if action == "specialist-status":
                return {"reviews": [{"evidence": key, "capability": row["capability"], "slot": row["slot"],
                                     "profile": row["profile"], "eligible": self.eligible(db, row)}
                                    for key, row in self.reviews.items()],
                        "active": [{"capability": capability, "slot": slot, "sequence": sequence}
                                   for capability in CAPABILITIES
                                   for slot, _, sequence in self.choices(db, capability)]}
            if action == "specialist-withdraw-source":
                if not valid_digest(data["source"]):
                    raise Rejected("invalid_evidence")
                db.execute("INSERT OR IGNORE INTO specialist_withdrawals VALUES (?)", (data["source"],))
                return {}
            evidence = data["evidence"]
            record = self.reviews.get(evidence) if valid_digest(evidence) else None
            verb = data["verb"]
            if record is None or verb not in ("enable", "withdraw"):
                raise Rejected("invalid_evidence")
            capability, slot = record["capability"], record["slot"]
            incarnation = jobs.incarnation(db)
            prior = db.execute("""
                SELECT sequence,evidence FROM specialist_decisions WHERE incarnation=? AND capability=? AND slot=?
                ORDER BY sequence DESC LIMIT 1
            """, (incarnation, capability, slot)).fetchone()
            if (type(data["expected"]) is not int or data["expected"] != (prior["sequence"] if prior else 0)
                    or (verb == "withdraw" and (not prior or prior["evidence"] != evidence))):
                raise Rejected("qualification_changed", 409)
            if verb == "enable":
                if not self.eligible(db, record):
                    raise Rejected("specialist_unqualified", 409)
                # Only one visual candidate may serve across both image modes.
                if capability in (SCENES, PORTRAITS):
                    for mode in (SCENES, PORTRAITS):
                        for host, active, _ in tuple(self.choices(db, mode)):
                            if active["candidate"] != record["candidate"]:
                                db.execute("INSERT INTO specialist_decisions VALUES (NULL,?,?,?,?,0)",
                                           (incarnation, mode, host, hash_document(active)))
            row = db.execute("INSERT INTO specialist_decisions VALUES (NULL,?,?,?,?,?)",
                             (incarnation, capability, slot, evidence, int(verb == "enable")))
            return {"sequence": row.lastrowid}
