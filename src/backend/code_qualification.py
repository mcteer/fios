"""Score local blinded review decisions against a frozen holdout."""

import re

from .enrollment import Rejected

REQUIRED_CHECKS = frozenset({"privacy", "publication", "ownership", "isolation", "cleanup"})
ARMS = ("static", "model", "combined")
LANGUAGES = ("python", "javascript")


def score(cases, judgments):
    """Score per-case semantic matches and sandbox-verified corrective edits.

    Fixture class is None for clean input. Blinded judgments supply a count of
    displayed findings and whether one matches the single labeled issue.
    """
    if not isinstance(judgments, dict) or cases.keys() != judgments.keys():
        raise Rejected("invalid_evidence")
    tp = fp = fn = fixes = clean = clean_flagged = 0
    strata = {}
    for key, category in cases.items():
        row = judgments[key]
        if not isinstance(row, dict) or row.keys() != {"findings", "matched", "fixed"}:
            raise Rejected("invalid_evidence")
        count, match, fixed = row["findings"], row["matched"], row["fixed"]
        if (type(count) is not int or not 0 <= count <= 16 or type(match) is not bool
                or type(fixed) is not bool or (match and (category is None or count == 0))
                or (fixed and not match)):
            raise Rejected("invalid_evidence")
        tp += match
        fp += count - match
        fn += category is not None and not match
        fixes += fixed
        if category is None:
            clean += 1
            clean_flagged += count > 0
        else:
            counts = strata.setdefault(category, {"labeled": 0, "matched": 0, "fixed": 0})
            counts["labeled"] += 1
            counts["matched"] += match
            counts["fixed"] += fixed
    defects = tp + fn
    passed = (defects >= 12 and clean >= 12 and clean_flagged <= 1
              and tp + fp > 0 and 5 * tp >= 4 * (tp + fp) and 5 * tp >= 4 * defects
              and 4 * fixes >= 3 * defects)
    return dict(tp=tp, fp=fp, fn=fn, fixes=fixes, clean=clean, clean_flagged=clean_flagged,
                classes=strata, passed=passed)


def evaluate_quality(fixtures, repetitions):
    if fixtures.keys() != set(LANGUAGES) or len(repetitions) != 2:
        raise Rejected("invalid_evidence")
    counts = []
    for repetition in repetitions:
        if not isinstance(repetition, dict) or repetition.keys() != set(LANGUAGES):
            raise Rejected("invalid_evidence")
        results = {}
        for language, arms in repetition.items():
            if not isinstance(arms, dict) or arms.keys() != set(ARMS):
                raise Rejected("invalid_evidence")
            results[language] = {arm: score(fixtures[language], cases) for arm, cases in arms.items()}
        counts.append(results)
    passed = all(repeated[language][arm]["passed"] for repeated in counts
                 for language in LANGUAGES for arm in ("model", "combined"))
    return dict(quality_passed=passed, repetitions=counts)


def evaluate(fixtures, repetitions, checks):
    if (not isinstance(checks, dict) or checks.keys() != REQUIRED_CHECKS
            or any(type(value) is not bool for value in checks.values())):
        raise Rejected("invalid_evidence")
    quality = evaluate_quality(fixtures, repetitions)
    return dict(passed=quality["quality_passed"] and all(checks.values()),
                repetitions=quality["repetitions"], checks=checks)


def latest(db, incarnation, capability, language, fingerprint):
    return db.execute("""
        SELECT sequence,decision,evidence FROM content.code_qualifications
        WHERE incarnation=? AND capability=? AND language=? AND fingerprint=?
        ORDER BY sequence DESC LIMIT 1
    """, (incarnation, capability, language, fingerprint)).fetchone()


def decision(db, incarnation, capability, language, fingerprint, action, expected, evidence=None):
    """Append an operator decision following authenticated evidence validation."""
    if (capability not in ("review", "test") or language not in LANGUAGES
            or not valid_digest(fingerprint)
            or (expected is not None and (type(expected) is not int or expected < 1))):
        raise Rejected("invalid_evidence")
    previous = latest(db, incarnation, capability, language, fingerprint)
    if expected != (previous["sequence"] if previous else None):
        raise Rejected("qualification_changed", 409)
    if action in ("pass", "fail"):
        if not valid_digest(evidence):
            raise Rejected("invalid_evidence")
    elif action == "promote":
        if evidence is not None or previous is None or previous["decision"] != "pass":
            raise Rejected("code_unqualified", 409)
        evidence = previous["evidence"]
    elif action != "withdraw" or evidence is not None:
        raise Rejected("invalid_evidence")
    result = db.execute("""
        INSERT INTO content.code_qualifications
            (incarnation,capability,language,fingerprint,decision,evidence)
        VALUES (?,?,?,?,?,?)
    """, (incarnation, capability, language, fingerprint, action, evidence))
    return result.lastrowid


def valid_digest(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


SCHEMA = """
CREATE TABLE IF NOT EXISTS content.code_qualifications (
    sequence INTEGER PRIMARY KEY,
    incarnation TEXT NOT NULL, capability TEXT NOT NULL, language TEXT NOT NULL,
    fingerprint TEXT NOT NULL, decision TEXT NOT NULL, evidence TEXT
);
CREATE INDEX IF NOT EXISTS content.code_qualification_scope
    ON code_qualifications(incarnation,capability,language,fingerprint,sequence);
"""
