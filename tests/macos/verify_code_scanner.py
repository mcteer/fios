"""Check the pinned local scanner container through the production launcher."""

import argparse

from agent.code_review import ReviewOutputError
from backend.code_scanner import scan

CASES = {
    "python": (
        'import requests\nrequests.get("https://example.invalid", verify={})\n',
        "False", "True", "def :",
    ),
    "javascript": (
        'const https = require("node:https");\nnew https.Agent({{rejectUnauthorized: {}}});\n',
        "false", "true", "const = ;",
    ),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", help="Local scanner image ID including sha256 prefix")
    args = parser.parse_args()
    for language, (template, invalid, valid, malformed) in CASES.items():
        result = scan(args.image, language, template.format(invalid))
        if [(item["class"], item["first"]) for item in result] != [("disable-tls-verification", 2)]:
            raise RuntimeError(f"unexpected {language} finding")
        if scan(args.image, language, template.format(valid)):
            raise RuntimeError(f"{language} clean control was flagged")
        try:
            scan(args.image, language, malformed)
        except ReviewOutputError:
            pass
        else:
            raise RuntimeError(f"malformed {language} input looked like a clean scan")
        print(f"{language} finding, clean control and malformed input passed")


if __name__ == "__main__":
    main()
