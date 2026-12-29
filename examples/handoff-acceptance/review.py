"""Check a withheld handoff response offline against the manifest you sent."""

import argparse
import json
import sys

import check


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest")
    parser.add_argument("response")
    args = parser.parse_args()
    try:
        data = check.load_manifest(args.manifest)
        with open(args.response, encoding="utf-8") as file:
            reply = json.load(file, object_pairs_hook=check.unique_object)
        if not isinstance(reply["issues"], dict):
            raise ValueError("invalid issues")
        reasons = {key: item["reason"] for key, item in reply["issues"].items()}
        expected = check.response(data, reasons)
        if reply != expected:
            raise ValueError("wrong manifest or unexpected details")
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        print(json.dumps({"error": "invalid_manifest_or_response"}))
        return 2
    print(json.dumps(expected))
    return 1  # A valid response still withholds the handoff.


if __name__ == "__main__":
    sys.exit(main())
