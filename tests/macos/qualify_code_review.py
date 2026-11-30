"""Render the versioned local review fixture inputs and score blinded judgments."""

import argparse
import json
from pathlib import Path
import re

from backend.code_qualification import LANGUAGES, evaluate

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "code_review" / "manifest.json"
OPERATORS = {
    "python": {"OR": "or", "AND": "and", "NOT": "not", "TRUE": "True"},
    "javascript": {"OR": "||", "AND": "&&", "NOT": "!", "TRUE": "true", "==": "===", "!=": "!=="},
}


def dataset(version):
    original = FIXTURES.read_bytes()
    manifest = json.loads(original)
    if version == 1:
        return original, manifest
    manifest["suite"] = f"fios-code-review-v{version}"
    manifest["holdout"] = json.loads(FIXTURES.with_name("holdout-v2.json").read_text())
    if version == 3:
        manifest["python_holdout"] = json.loads(FIXTURES.with_name("holdout-v3-python.json").read_text())
    frozen = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    return frozen, manifest


def cases(manifest, split, language):
    entries = manifest[split]
    if split == "holdout" and language == "python":
        entries = manifest.get("python_holdout", entries)
    for row in entries:
        name = row["case"].replace("-", "_")
        params = ", ".join(row["params"])
        for arm, category in (("defect", row["class"]), ("control", None)):
            operators = OPERATORS[language]
            expression = re.sub(r"\b(?:OR|AND|NOT|TRUE)\b|==|!=",
                                lambda match: operators.get(match[0], match[0]), row[arm])
            # The input shows the expected business behavior. Labels and test data
            # are separate and must never be sent in a model transcript.
            if language == "python":
                source = f"# {row['intent']}\ndef {name}({params}):\n    return {expression}\n"
            else:
                source = f"// {row['intent']}\nfunction {name}({params}) {{\n    return {expression};\n}}\n"
            yield dict(case=f"{row['case']}-{arm}", source=source, category=category,
                       line=3 if category is not None else None, tests=row["tests"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("judgments", type=Path)
    parser.add_argument("--holdout-version", type=int, choices=(1, 2, 3), default=1)
    args = parser.parse_args()
    _, manifest = dataset(args.holdout_version)
    grades = json.loads(args.judgments.read_text())
    labels = {language: {case["case"]: case["category"] for case in cases(manifest, "holdout", language)}
              for language in LANGUAGES}
    result = evaluate(labels, grades["repetitions"], grades["checks"])
    print(json.dumps(result, sort_keys=True))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
