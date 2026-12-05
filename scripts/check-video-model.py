#!/usr/bin/env python3
"""Verify that a candidate video model is advertised and usable on both Studios."""
import argparse
import json
import sys
import urllib.request

STUDIOS = ("192.168.4.11:11234", "192.168.4.12:11234")


def fetch_models(studio):
    request = urllib.request.Request(f"http://{studio}/v1/models")
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response).get("data", [])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("model", help="exact model id to verify")
    args = parser.parse_args()
    failed = False
    for studio in STUDIOS:
        try:
            match = next((item for item in fetch_models(studio) if item.get("id") == args.model), None)
        except Exception as error:  # pragma: no cover - network-specific failure
            print(f"{studio}: unavailable: {error}", file=sys.stderr)
            failed = True
            continue
        if match is None:
            print(f"{studio}: missing {args.model}", file=sys.stderr)
            failed = True
            continue
        capabilities = match.get("capabilities", [])
        state = match.get("state")
        error = match.get("error")
        print(f"{studio}: state={state} capabilities={','.join(capabilities)}")
        if "video" not in capabilities or state == "error" or error:
            print(f"{studio}: unusable: {error or 'video capability/state check failed'}", file=sys.stderr)
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
