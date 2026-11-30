"""Score an independent observer's four-way choices against a sealed 12-subject run."""

import argparse
from hashlib import sha256
import json
import re
from pathlib import Path


def score(rows, answers):
    choices = ''.join(answers.split()).upper()
    if len(rows) != 12 or len(choices) != 12 or set(choices) - set('ABCDX'):
        raise ValueError('Expected twelve answers, one A–D or X per case')
    if [row['case'] for row in rows] != [f'case-{i:02}' for i in range(1, 13)]:
        raise ValueError('Incomplete or unordered trial')
    profile = rows[0]["profile"]
    if not re.fullmatch(r"[0-9a-f]{64}", profile) or any(row["profile"] != profile for row in rows):
        raise ValueError("Recognition test spans different model profiles")
    correct = sum(row['state'] == 'published' and row['correct'] == answer
                  for row, answer in zip(rows, choices))
    return {'profile': profile, 'cases': len(rows), 'correct': correct, 'passed': correct >= 11}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('sealed_results', type=Path)
    cli.add_argument('answers', help='Twelve choices in review order')
    args = cli.parse_args()
    raw = args.sealed_results.read_bytes()
    results = score(json.loads(raw), args.answers)
    print(json.dumps(dict(results, trial_sha256=sha256(raw).hexdigest())))
    return 0 if results['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
