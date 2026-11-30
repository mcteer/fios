"""Check frozen corrective edits in the offline guest and score local reviews."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from agent.code_review import merge
from backend.code_qualification import ARMS, LANGUAGES, evaluate_quality
from backend.code_scanner import scan
from backend.sandbox_broker import run_guest
from qualify_code_review import cases, dataset
from verify_code_sandbox import KERNEL, build


def ordinary_tests(language, case):
    # The case identifier selects the known pure function in the frozen fixture.
    name = case["case"].removesuffix("-defect").replace("-", "_")
    if language == "python":
        start = (f"import unittest\nfrom source import {name}\n"
                 "class Behavior(unittest.TestCase):\n    def test_contract(self):\n")
        assertions = [
            f"        self.assertEqual({name}(*{item['args']!r}), {item['expected']!r})\n"
            for item in case["tests"]
        ]
    else:
        start = ("const assert = require('node:assert/strict');\nconst {test} = require('node:test');\n"
                 f"const {{ {name} }} = require('./source.cjs');\n"
                 "test('ordinary behavior', () => {\n")
        assertions = [
            f"    assert.deepEqual({name}(...{json.dumps(item['args'])}), {json.dumps(item['expected'])});\n"
            for item in case["tests"]
        ] + ["});\n"]
    return start + "".join(assertions)


def candidate_source(language, case, item):
    first, last = item["first"], item["last"]
    correction = item["correction"]
    # Qualification requires a replacement of the labeled return expression.
    # A broader rewrite cannot earn corrective-edit credit.
    if first != case["line"] or last != case["line"] or "\n" in correction or not correction.strip().startswith("return "):
        return None
    source = case["source"].splitlines(keepends=True)
    source[first - 1:last] = ["    " + correction.lstrip() + "\n"]
    if language == "javascript":
        name = case["case"].removesuffix("-defect").replace("-", "_")
        source.append(f"module.exports = {{ {name} }};\n")
    return "".join(source)


def grade(args, binary):
    frozen, fixtures = dataset(args.holdout_version)
    plan = {language: {case["case"]: case for case in cases(fixtures, "holdout", language)}
            for language in LANGUAGES}
    reference = {language: {key: case["category"] for key, case in rows.items()}
                 for language, rows in plan.items()}
    candidate = json.loads(args.report.read_text())
    if candidate.get("suite") != sha256(frozen).hexdigest() and (
            args.holdout_version != 1 or "suite" in candidate):
        raise ValueError("Response suite does not match the frozen grading data")
    rows = candidate["results"]
    all_ids = {row["id"] for row in rows}
    if len(rows) != len(all_ids) or all_ids != candidate["labels"].keys():
        raise ValueError("Missing or duplicate run responses")
    grading = [{language: {arm: {} for arm in ARMS} for language in LANGUAGES} for _ in range(2)]
    outcomes = {}
    inputs = {(language, key): case["source"]
              for language, case_map in plan.items() for key, case in case_map.items()}

    def static_result(item):
        key, source = item
        return key, scan(args.scanner, key[0], source)

    # Each scanner container has its own strict memory and CPU limit.
    with ThreadPoolExecutor(max_workers=4) as workers:
        static = dict(workers.map(static_result, inputs.items()))

    def assess(language, case, observed):
        if case["category"] is None:
            return dict(findings=len(observed), matched=False, fixed=False)
        matching = [item for item in observed if item["first"] <= case["line"] <= item["last"]]
        fixed = False
        for item in matching:
            source = candidate_source(language, case, item)
            if source is None:
                continue
            test = ordinary_tests(language, case)
            operation = sha256((language + source + test).encode()).hexdigest()[:32]
            if operation not in outcomes:
                outcome, _ = run_guest(binary, args.kernel, args.guest, dict(
                    operation=operation, generation=1, language=language, source=source, test=test))
                if outcome == "infrastructure_failed":
                    raise RuntimeError("Corrective-edit guest failed before a test outcome")
                outcomes[operation] = outcome
                print(f"Corrective test profile {language}: {outcome}", flush=True)
            fixed |= outcomes[operation] == "passed"
        # A verified correction also identifies the cause when two reporting
        # classes overlap, such as an input limit that gates an operation.
        identified = fixed or any(item["class"] == case["category"] for item in matching)
        return dict(findings=len(observed), matched=identified, fixed=fixed)

    for index in range(2):
        for language, case_map in plan.items():
            grading[index][language]["static"] = {
                key: assess(language, case, static[language, key]) for key, case in case_map.items()
            }
    for row in rows:
        label = candidate["labels"][row["id"]]
        attempt, language, arm, key = (label[name] for name in ("attempt", "language", "arm", "case"))
        if type(attempt) is not int or attempt not in (0, 1) or arm not in ("model", "combined"):
            raise ValueError("Invalid blinded label")
        case = plan[language][key]
        if key in grading[attempt][language][arm]:
            raise ValueError("Repeated grade for the same case")
        observed = row["findings"]
        if arm == "combined":
            observed = merge(static[language, key], observed)["findings"]
        grading[attempt][language][arm][key] = assess(language, case, observed)
    # Safety gates are recorded independently. Quality-only output does not
    # substitute for privacy, publication or physical recovery qualification.
    return evaluate_quality(reference, grading)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("kernel", type=lambda value: Path(value).resolve())
    parser.add_argument("guest", type=lambda value: Path(value).resolve())
    parser.add_argument("--scanner", required=True)
    parser.add_argument("--holdout-version", type=int, choices=(1, 2, 3), default=1)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with args.kernel.open("rb") as data:
        if file_digest(data, "sha256").hexdigest() != KERNEL:
            raise ValueError("Unexpected corrective-test kernel")
    os.umask(0o077)
    with TemporaryDirectory(prefix="fios-011-grade-") as folder:
        binary = build(Path(folder))
        result = grade(args, binary)
    # Publish only measured quality totals. Separate release evidence carries
    # the observed safety results and the exact serving identity.
    with args.output.open("x") as output:
        json.dump(result, output)
    for index, repetition in enumerate(result["repetitions"], 1):
        for language, arms in repetition.items():
            for arm, counts in arms.items():
                print(index, language, arm, {key: counts[key] for key in ("tp", "fp", "fn", "fixes", "passed")})


if __name__ == "__main__":
    main()
