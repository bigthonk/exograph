"""Recheck a local handoff immediately before acting on its evidence."""

import argparse
from datetime import date
import json
import re
import subprocess
import sys
import time

MAX_REFS = 8
MAX_INPUT = 32 * 1024
SECONDS = 10


def require(condition):
    if not condition:
        raise ValueError("incomplete evidence")


def day(value):
    """Contract §4.2. A partial note date starts on its first day."""
    require(re.fullmatch(r"[0-9]{4}(-[0-9]{2}){0,2}", value))
    return date.fromisoformat(value + "-01" * (2 - value.count("-")))


def validate(ref, vault):
    require(ref["vault"] == vault and re.fullmatch(r"sha256:[0-9a-f]{64}", ref["checksum"]))
    path = ref["note"]
    require(path.endswith(".md") and "\\" not in path and "\0" not in path)
    # Exograph accepts dot-prefixed Markdown files, but skips hidden folders.
    require(all(part and not part.startswith(".") for part in path.split("/")[:-1]))
    if path.startswith("sources/"):
        require(set(ref) == {"vault", "note", "checksum"})
    else:
        require(set(ref) == {"vault", "note", "checksum", "lines", "line_id"})
        first, last = ref["lines"]
        require(type(first) is int and type(last) is int and 0 < first == last)
        require(re.fullmatch(r"[0-9a-f]{12}", ref["line_id"]))


def complete(obj):
    # The byte cap can mark an individual object inside the answer.
    require(not obj.get("cut"))
    return obj


def arguments(ref):
    return dict(vault=ref["vault"], note=ref["note"], lines=ref.get("lines", [1, 1]),
                verbosity="detailed")


def read(command, ref, deadline):
    remaining = deadline - time.monotonic()
    require(remaining > 0)
    result = subprocess.run([*command, "read", json.dumps(arguments(ref))], check=True, timeout=remaining,
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return validate_read(ref, json.loads(result.stdout, object_hook=complete))


def validate_read(ref, body):
    span = ref.get("lines", [1, 1])
    require(body["truncated"] is False and "next" not in body)
    require(body["vaults"] == [ref["vault"]])
    checksum = body["loc"]["checksum"]
    require(re.fullmatch(r"sha256:[0-9a-f]{64}", checksum))
    require(body["loc"] == dict(vault=ref["vault"], note=ref["note"], lines=span, checksum=checksum))
    return body


def compare(ref, body, today):
    checksum = body["loc"]["checksum"]
    reasons = []
    change = dict(ref=ref, reasons=reasons)
    if checksum != ref["checksum"]:
        reasons.append("revision")
        change["checksum"] = checksum
    if "line_id" not in ref:
        return change

    # The bytes can stay identical while another note supersedes this line.
    # If the pinned line itself moved or disappeared, don't attribute the
    # occupant's dates or links to it.
    lines = body["lines"]
    if checksum != ref["checksum"] and (not lines or lines[0]["loc"]["line_id"] != ref["line_id"]):
        return change
    line, = lines
    require(line["loc"] == dict(ref, checksum=checksum))
    by = line.get("superseded_by", [])
    require(isinstance(by, list) and len(by) <= MAX_REFS)
    expected = [dict(line=ref["lines"][0], by=by)] if by else []
    require(body.get("superseded", []) == expected)
    if by:
        for loc in by:
            validate(loc, ref["vault"])
            require("line_id" in loc)
        reasons.append("superseded")
        change["superseded_by"] = by

    valid = line["valid"]
    start = day(valid["from"])
    end = day(valid["to"]) if "to" in valid else None
    if end and end < start:
        reasons.append("withdrawn")
    elif today < start:
        reasons.append("not_yet_valid")
    elif end and today >= end:
        reasons.append("expired")
    if not all(link["resolved"] is True for link in line["sources"] + line["pointers"]):
        reasons.append("unresolved")
    if any(anchor["drift"] != "none" for anchor in line["anchors"]):
        reasons.append("drift")
    return change


def unavailable():
    # Don't disclose partial results or distinguish denial from absence.
    return {"status": "unavailable", "changes": []}


def evaluate(handoff, vault, scope, read_all):
    """Validate all pins before reading and withhold partial answers on failure."""
    try:
        require(set(handoff) <= {"scope", "evidence", "expires"})
        require(scope.strip() and handoff["scope"] == scope and vault.strip())
        expires = day(handoff["expires"]) if "expires" in handoff else None
        refs = handoff["evidence"]
        require(isinstance(refs, list) and 1 <= len(refs) <= MAX_REFS)
        require(len(json.dumps(handoff)) <= MAX_INPUT)
        for ref in refs:
            validate(ref, vault)
        require(any("line_id" in ref for ref in refs))
        deadline = time.monotonic() + SECONDS
        bodies = read_all(refs, deadline)
        require(len(bodies) == len(refs))
        today = date.today()
        changes = []
        if expires and today >= expires:
            changes.append({"reasons": ["handoff_expired"]})
        for ref, body in zip(refs, bodies):
            change = compare(ref, body, today)
            if change["reasons"]:
                changes.append(change)
        require(time.monotonic() <= deadline)
        return {"status": "review" if changes else "proceed", "changes": changes}
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError,
            TypeError, AttributeError, RecursionError):
        return unavailable()


def check(handoff, *, root, actor, vault, scope, principals=(), binary="exograph"):
    """Supply the receiver's trusted settings separately from the saved handoff."""
    def local(refs, deadline):
        require(actor.strip())
        command = [binary, "call", "--root", root, "--as", actor]
        for principal in principals:
            command.extend(["--for", principal])
        return [read(command, ref, deadline) for ref in refs]

    return evaluate(handoff, vault, scope, local)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="principals", action="append", default=[])
    parser.add_argument("--vault", required=True)
    parser.add_argument("--scope", required=True)
    args = parser.parse_args()
    try:
        data = sys.stdin.buffer.read(MAX_INPUT + 1)
        require(len(data) <= MAX_INPUT)
        result = check(json.loads(data), **vars(args))
    except (OSError, ValueError, RecursionError):
        result = unavailable()
    print(json.dumps(result))
    return {"proceed": 0, "review": 1, "unavailable": 2}[result["status"]]


if __name__ == "__main__":
    sys.exit(main())
