"""Score an independent observer's four-way choices and resemblance ratings."""

import argparse
from hashlib import sha256
import json
import re
from pathlib import Path


def score(rows, answers, resemblance=None):
    choices = ''.join(answers.split()).upper()
    count = len(rows)
    if count < 12 or len(choices) != count or set(choices) - set('ABCDX'):
        raise ValueError('Expected at least twelve cases with one A–D or X choice each')
    if [row['case'] for row in rows] != [f'case-{i:02}' for i in range(1, count + 1)]:
        raise ValueError('Incomplete or unordered trial')
    profile = rows[0]["profile"]
    if not re.fullmatch(r"[0-9a-f]{64}", profile) or any(row["profile"] != profile for row in rows):
        raise ValueError("Recognition test spans different model profiles")
    for row in rows:
        if row["correct"] not in ("A", "B", "C", "D") or row["state"] not in ("published", "withheld", "failed"):
            raise ValueError("Invalid trial result")
    correct = sum(row['state'] == 'published' and row['correct'] == answer
                  for row, answer in zip(rows, choices))
    result = {'profile': profile, 'cases': count, 'correct': correct, 'passed': 10 * correct >= 9 * count}
    # Existing Spec 012 consumers record recognition alone.
    if resemblance is None:
        return result
    if (not isinstance(resemblance, list) or len(resemblance) != count
            or any(type(grade) is not int or not 0 <= grade <= 5 for grade in resemblance)
            or any(row["state"] == "published" and grade == 0 for row, grade in zip(rows, resemblance))):
        raise ValueError("Expected a 1–5 grade per released portrait and 0 for an omitted grade on a withheld case")
    histogram = [0] * 6
    for row, grade in zip(rows, resemblance):
        histogram[grade if row["state"] == "published" else 0] += 1
    close = histogram[4] + histogram[5]
    return dict(result, close=close, resemblance=histogram, none=choices.count("X"),
                passed=result["passed"] and 10 * close >= 9 * count)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('sealed_results', type=Path)
    cli.add_argument('answers', help='Choices in review order')
    cli.add_argument('--resemblance', type=Path, help='JSON array of grades in review order')
    args = cli.parse_args()
    raw = args.sealed_results.read_bytes()
    ratings = json.loads(args.resemblance.read_bytes()) if args.resemblance else None
    results = score(json.loads(raw), args.answers, ratings)
    print(json.dumps(dict(results, trial_sha256=sha256(raw).hexdigest())))
    return 0 if results['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
