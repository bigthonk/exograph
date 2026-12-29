#!/usr/bin/env python3
"""Compare one exported Codex policy and its client's inventory group to a verified baseline."""

import hashlib
import json
import os
from pathlib import Path
import re
import sys

# Isolated Python omits even this script's own directory.
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from inventory import (INVALID, Parser, directory, fingerprint, is_digest, parse, path_key,
                       read_snapshot, read_text, require)

TEMPLATE = HERE.parents[1] / "rattle/rust/crates/exograph/cargo/workflow.md"
START = "<!-- exograph-workflow"
END = "<!-- /exograph-workflow"
POLICIES = (
    "Show the exact draft and destination. Wait for explicit permission before each write. Silence means skip.",
    "Standing consent covers only these private project changes. Skip on request without asking again.",
)


def workflow(path, person):
    """Recognize only the current managed block, including workflow.rs's separator and tag."""
    text = read_text(None, path)
    if START not in text and END not in text:
        return None
    require(text.count(START) == text.count(END) == 1)
    _, separator, rest = text.partition("\n" + START + " ")
    header, marker, rest = rest.partition(" -->\n")
    body, end, _ = rest.partition(END + " -->")
    require(separator and marker and end)
    tag = "new " if header.startswith("new ") else ""
    require(header == tag + hashlib.sha256((tag + body).encode()).hexdigest())
    scope, _, instructions = body.partition("\n")
    require(re.fullmatch(r"Only when starting in the exact directory /[a-zA-Z0-9/\\:._ -]*"
                         r"\. Ignore this section elsewhere\.", scope))
    verify = re.search(r"codex-workflow verify ([a-f0-9]{64}) ([a-z0-9-]{1,64})`", instructions)
    require(verify)
    # Check the entire destination and policy against the shipped workflow.
    # Never interpret instructions or open any of the paths they name.
    template = read_text(None, TEMPLATE)
    template = (template.replace("{binding}", verify[1]).replace("{project}", verify[2])
                .replace("{person}", person))
    require(any(instructions == template.replace("{policy}", policy) for policy in POLICIES))
    return fingerprint("workflow", body)


def profile_identity(path):
    path_key(path)
    with directory(path) as folder:
        info = os.fstat(folder)
        require(info.st_ino)
        return fingerprint("profile", (info.st_dev, info.st_ino))


def approved(path, vault):
    data = parse(read_text(None, path))
    require(set(data) == {"version", "vault", "capture", "memory", "profile", "workflow"})
    require(type(data["version"]) is int and data["version"] == 1)
    require(data["vault"] == fingerprint("vault", vault))
    require(isinstance(data["capture"], str) and re.fullmatch("[a-f0-9]{32}", data["capture"]))
    require(all(is_digest(data[k]) for k in ("memory", "profile", "workflow")))
    return data


def compare(args):
    # Keep independently observable differences even if another input is missing.
    result = dict(client=args.client, roots=None, memory="unknown", profile="unknown",
                  workflow="unknown", review=True)
    current = {}
    try:
        snapshot = read_snapshot(args.inventory, args.vault)
        current["capture"] = snapshot["capture"]
        for group in snapshot["groups"]:
            if args.client in group["clients"]:
                result["roots"] = group["roots"]
                if group["directory"]:
                    current["memory"] = group["directory"]
        for item in snapshot["unmatched"]:
            if item["client"] == args.client:
                result["memory"] = item["state"]
    except INVALID:
        pass
    try:
        current["profile"] = profile_identity(args.profile)
    except INVALID:
        pass
    try:
        policy = workflow(args.workflow, args.vault.removeprefix("person/"))
        if policy is None:
            result["workflow"] = "absent"
        else:
            current["workflow"] = policy
    except INVALID:
        pass

    fields = ("memory", "profile", "workflow")
    if args.capture is not None:
        if args.capture in (result["roots"] or []) and all(k in current for k in fields):
            return dict(version=1, vault=fingerprint("vault", args.vault), **current), 0
        return result, 1

    try:
        original = approved(args.approved, args.vault)
    except INVALID:
        return result, 1
    if current.get("capture") == original["capture"]:
        current.pop("memory", None)  # Replaying the baseline provides no current observation.
    for key in fields:
        if key in current:
            result[key] = "same" if current[key] == original[key] else "different"
    result["review"] = any(result[key] != "same" for key in fields)
    return result, int(result["review"])


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--vault", action="append", required=True, help="one authorized person vault")
    parser.add_argument("--inventory", required=True, help="private inventory snapshot")
    parser.add_argument("--client", required=True, type=int, help="client number in this snapshot")
    parser.add_argument("--profile", required=True, help="absolute original profile directory")
    parser.add_argument("--workflow", required=True, help="exported profile AGENTS.md")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--capture", type=int, metavar="ROOT",
                      help="export a private baseline for a verified root number")
    mode.add_argument("--approved", metavar="FILE", help="compare with a private baseline")
    args = parser.parse_args()
    if (len(args.vault) != 1 or not re.fullmatch(r"person/[a-z0-9][a-z0-9-]{0,63}", args.vault[0])
            or args.client < 1 or (args.capture is not None and args.capture < 1)):
        parser.error("scope")
    args.vault = args.vault[0]
    report, code = compare(args)
    print(json.dumps(report, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
