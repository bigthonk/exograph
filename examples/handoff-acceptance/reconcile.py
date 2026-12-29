"""Privately compare two repairs and optionally check a proposed combination."""

import argparse
import json
from pathlib import Path
import sys

import check


def inspect_revision(args, path):
    """Index fresh checks and pins by the receiver's original positions."""
    data = check.load_manifest(path)
    report = check.receive(args, data)
    delta = report["revision"]
    pins = {key: pin for key, _, pin in check.obligations(data)}
    aligned = {}
    for state in ("resolved", "unchanged", "regressed"):
        for key, old in delta[state].items():
            aligned[old] = (pins[key], report["checks"][key])
    return aligned, report


def reconcile(args):
    original = check.load_manifest(args.predecessor)
    expected = "sha256:" + check.fingerprint(original)
    if args.left[0] != expected or args.right[0] != expected:
        raise ValueError("wrong predecessor")

    left, first = inspect_revision(args, args.left[1])
    right, second = inspect_revision(args, args.right[1])
    result = dict(accepted=False, covered={}, conflicting=[], outstanding=[])
    for side, aligned, report in (("left", left, first), ("right", right, second)):
        result[side] = {
            "checks": {key: state for key, (_, state) in aligned.items()},
            "removed": report["revision"]["removed"],
            "introduced": {key: report["checks"][key] for key in report["revision"]["introduced"]},
        }

    # A single edit wins over the unchanged original. Two different edits
    # require review even if each of the new pins passes on its own.
    selected = {}
    for key, _, old in check.obligations(original):
        if key not in left or key not in right:
            result["conflicting"].append(key)
            continue
        left_pin, left_state = left[key]
        right_pin, right_state = right[key]
        if left[key] == right[key]:
            pin, state, sides = left_pin, left_state, ["left", "right"]
        elif left_pin == old and right_pin != old:
            pin, state, sides = right_pin, right_state, ["right"]
        elif right_pin == old and left_pin != old:
            pin, state, sides = left_pin, left_state, ["left"]
        else:
            result["conflicting"].append(key)
            continue
        selected[key] = pin
        if state == "ok":
            result["covered"][key] = sides
        else:
            result["outstanding"].append(key)

    if args.combined is not None:
        # Check the whole proposal even on conflict. Never return a standalone
        # approval for a candidate that cannot reconcile these two revisions.
        candidate, fresh = inspect_revision(args, args.combined)
        matches = (not result["conflicting"] and not result["left"]["introduced"]
                   and not result["right"]["introduced"]
                   and not fresh["revision"]["introduced"]
                   and {key: pin for key, (pin, _) in candidate.items()} == selected)
        result["combined"] = {"matches": matches, "checks": fresh["checks"]}
        result["accepted"] = matches and not result["outstanding"] and fresh["accepted"]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="owner")
    parser.add_argument("--revision", required=True, type=Path, metavar="REFUSAL")
    parser.add_argument("--predecessor", required=True, type=Path, metavar="ORIGINAL")
    for side in ("--left", "--right"):
        parser.add_argument(side, required=True, nargs=2, metavar=("WITHHELD_FOR", "FILE"))
    parser.add_argument("--combined", type=Path, metavar="FILE")
    parser.set_defaults(save_receipt=None, compare=None, save_refusal=None)
    args = parser.parse_args()
    try:
        report = reconcile(args)
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, RecursionError):
        print(json.dumps({"accepted": False, "error": "invalid_repair_or_session"}))
        return 2
    print(json.dumps(report))
    return 0 if report["accepted"] else 1


if __name__ == "__main__":
    sys.exit(main())
