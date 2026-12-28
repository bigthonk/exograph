"""Prepare a byte-limited v1 checklist locally, without accepting it."""

import argparse
from graphlib import TopologicalSorter
import json
import sys

import check


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def packet(data, checks, copies, extras, limit):
    """Only explicitly linked, verified repetitions can leave the checklist."""
    evidence = data["evidence"]
    states = {pin["name"]: checks[f"evidence[{i}]"] for i, pin in enumerate(evidence)}
    links = dict(copies + extras)
    if (len(links) != len(copies) + len(extras)
            or any(name not in states or parent not in states for name, parent in links.items())
            or any(parent in links for _, parent in extras)):
        raise ValueError("expected one role per check and a required check for each extra")
    # A cycle would let the last reference to an execution disappear.
    TopologicalSorter({name: [parent] for name, parent in links.items()}).prepare()

    redundant = {name for name, parent in copies
                 if states[name] in ("ok", "failed") and states[name] == states[parent]}
    optional = {name for name, parent in extras if states[name] == states[parent] == "ok"}
    keep = states.keys() - redundant - optional

    def render():
        return encode(dict(data, evidence=[pin for pin in evidence if pin["name"] in keep]))

    minimum = render()
    if len(minimum) > limit:
        return None
    # At least one required pin remains. Each extra costs its exact encoding and a comma.
    left = limit - len(minimum)
    for pin in evidence:
        if pin["name"] in optional:
            cost = len(encode(pin)) + 1
            if cost <= left:
                keep.add(pin["name"])
                left -= cost
    result = render()
    return result if len(result) <= limit else minimum


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest")
    parser.add_argument("--bytes", type=int, required=True)
    parser.add_argument("--copy", nargs=2, action="append", default=[], metavar=("NAME", "SOURCE"),
                        help="another report of the same execution")
    parser.add_argument("--extra", nargs=2, action="append", default=[], metavar=("NAME", "REQUIRED"),
                        help="an optional independent repeat of a required check")
    parser.add_argument("--root", required=True)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="owner")
    # Use only the ordinary read-only check, never a receiver's private receipts.
    parser.set_defaults(save_receipt=None, compare=None, save_refusal=None, revision=None)
    args = parser.parse_args()
    if args.bytes < 0:
        parser.error("expected a nonnegative byte limit")
    try:
        data = check.load_manifest(args.manifest)
        checks = check.receive(args, data)["checks"]
        result = packet(data, checks, args.copy, args.extra, args.bytes)
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, RecursionError):
        print("Invalid checklist, links or session.", file=sys.stderr)
        return 2
    if result is None:
        print("Required checklist exceeds the byte limit.", file=sys.stderr)
        return 1
    sys.stdout.buffer.write(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
