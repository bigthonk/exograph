"""Check a handoff from scratch over Exograph's local MCP interface."""

import argparse
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "eval"))
import mcp

NAME = r"[a-z0-9]+(?:-[a-z0-9]+)*"
PIN = {
    "vault": mcp.VAULT,
    "note": r"(?:[\w-]+/)*[\w-]+\.md",
    "checksum": r"sha256:[0-9a-f]{64}",
    "line_id": r"[0-9a-f]{12}",
}


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate field")
    return result


def matches(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value)


def day(value):
    if not matches(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("expected a full day")
    return date.fromisoformat(value)


def validate(data):
    keys = {"version", "action", "expires", "requirement", "evidence", "approvals", "questions"}
    if (not isinstance(data, dict) or data.keys() != keys
            or type(data["version"]) is not int or data["version"] != 1
            or not matches(NAME, data["action"])):
        raise ValueError("invalid manifest")
    day(data["expires"])
    questions = data["questions"]
    if not isinstance(questions, list) or not all(
            isinstance(q, str) and q.strip() for q in questions):
        raise ValueError("invalid questions")

    def pin(item, **extra):
        fields = {**PIN, **extra}
        if (not isinstance(item, dict) or item.keys() != fields.keys()
                or not all(matches(pattern, item[key]) for key, pattern in fields.items())):
            raise ValueError("invalid reference")

    pin(data["requirement"])
    for group, field, pattern in (("evidence", "name", NAME),
                                  ("approvals", "person", r"person:[a-z0-9][A-Za-z0-9-]*")):
        items = data[group]
        if not isinstance(items, list) or not items:
            raise ValueError("missing prerequisites")
        for item in items:
            pin(item, **{field: pattern})
        if len({item[field] for item in items}) != len(items):
            raise ValueError("duplicate prerequisite")


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def cut(value):
    """Any object in a tool reply can carry the contract's cut flag."""
    if isinstance(value, dict):
        return value.get("cut") is True or any(cut(v) for v in value.values())
    if isinstance(value, list):
        return any(cut(v) for v in value)
    return False


def read(server, pin):
    args = dict(vault=pin["vault"], note=pin["note"], verbosity="detailed", max_lines=2000)
    ok, body, _ = server.call("read", args)
    if not ok:
        return "unavailable", None
    if (mcp.check("read", args, ok, body) or body["truncated"] or cut(body)
            or body["vaults"] != [pin["vault"]] or body["loc"].get("note") != pin["note"]
            or body["loc"].get("vault") != pin["vault"]
            or "sha256:" + digest(body["text"]) != body["loc"]["checksum"]
            or "lines" not in body):
        return "incomplete", None
    if body["loc"]["checksum"] != pin["checksum"]:
        return "changed", None
    matches = [obs for obs in body["lines"] if obs["loc"].get("line_id") == pin["line_id"]]
    if len(matches) != 1:
        return "unavailable", None
    obs = matches[0]
    loc = obs["loc"]
    number, last = loc["lines"]
    lines = body["text"].replace("\r\n", "\n").split("\n")
    if (any(loc[key] != pin[key] for key in PIN) or not 1 <= number == last <= len(lines)
            or not lines[number - 1].startswith("- ")
            or digest(lines[number - 1][2:])[:12] != pin["line_id"]):
        return "incomplete", None
    if obs.get("superseded_by") or any(s["line"] == number for s in body.get("superseded", [])):
        return "superseded", None
    return "ok", (obs, lines[number - 1])


def suffix(obs):
    """Rebuild the entire note_append suffix (contract 4.2) from detailed fields."""
    author = obs["author"]
    actor = author["actor"].partition(":")[2]
    parts = [f" #stated (by:{actor}@{author['id']} {obs['written']})"]
    for source in obs["sources"]:
        parts.append(f" src:[[{source['target']}]]")
        at = source.get("at")
        if at:
            parts.append((" " if at.startswith("p.") else " @") + at)
    if "unsourced" in obs:
        parts.append(f" (unsourced - owner fiat, {obs['unsourced']})")
    parts.append(f" ({obs['date']})")
    return "".join(parts)


def verdict(kind, pin, line, action, rule, today):
    obs, raw = line
    if kind == "approvals":
        author = obs["author"]
        if (obs["category"] != "approval" or obs["provenance"] != "stated"
                or author["kind"] != "human" or author["origin"] != "record"
                or author["actor"] != pin["person"] or author["chain"] != [pin["person"]]):
            return "not_approved"
    if obs["provenance"] != "stated" or any(not s["resolved"] for s in obs["sources"]):
        return "unconfirmed"
    if any(anchor["drift"] != "none" for anchor in obs["anchors"]):
        return "unconfirmed"
    valid = obs.get("valid", {})
    if ("from" not in valid or len(obs.get("date", "")) != 10
            or any(len(value) != 10 for value in valid.values())):
        return "undated"
    if today < day(valid["from"]):
        return "upcoming"
    if "to" in valid and today >= day(valid["to"]):
        return "expired"
    if kind == "requirement":
        return "ok" if obs["category"] == "requirement" else "unconfirmed"

    # A hand-edited line may contain conditions even after the stamp.
    if not obs.get("written") or not (obs["sources"] or obs.get("unsourced")):
        return "unconfirmed"
    statement = raw.removesuffix(suffix(obs))
    if statement == raw:
        return "unconfirmed"
    if kind == "approvals":
        if "to" not in valid:
            return "not_approved"
        prefix = f"- [approval] @effective[{valid['from']},{valid['to']}) "
        if statement == f"{prefix}Reject {action} for {rule}":
            return "rejected"
        if statement == f"{prefix}Approve {action} for {rule}":
            return "ok"
        return "not_approved"
    target = f"{pin['name']} for {action} {rule}"
    if obs["category"] in ("test", "evidence") and obs["sources"]:
        prefix = f"- [{obs['category']}]"
        if statement == f"{prefix} Pass {target}":
            return "ok"
        if statement == f"{prefix} Fail {target}":
            return "failed"
    return "unconfirmed"


def evaluate(server, data):
    rule = data["requirement"]["line_id"]
    items = [("requirement", "requirement", data["requirement"])]
    for group in ("evidence", "approvals"):
        items.extend((f"{group}[{i}]", group, pin) for i, pin in enumerate(data[group]))
    reads = []
    for key, kind, pin in items:
        try:
            state, line = read(server, pin)
        except (OSError, RuntimeError, ValueError, TypeError, KeyError, IndexError):
            state, line = "incomplete", None
        reads.append((key, kind, pin, state, line))

    today = datetime.now(timezone.utc).date()
    checks = {"expires": "ok" if today < day(data["expires"]) else "expired"}
    for key, kind, pin, state, line in reads:
        if line is not None:
            try:
                state = verdict(kind, pin, line, data["action"], rule, today)
            except (ValueError, TypeError, KeyError):
                state = "incomplete"
        checks[key] = state
    for i in range(len(data["questions"])):
        checks[f"questions[{i}]"] = "unresolved"
    return checks


def receive(args):
    with open(args.manifest, encoding="utf-8") as file:
        data = json.load(file, object_pairs_hook=unique_object)
    validate(data)
    caller = ["--as", args.actor]
    if args.owner:
        caller.extend(["--for", args.owner])
    server = mcp.Server(args.binary, args.root, caller)
    try:
        server.handshake("handoff-acceptance", "1")
        ok, status, _ = server.call("status", {})
        expected = [args.owner, args.actor] if args.owner else [args.actor]
        if not ok or status["server"]["chain"] != expected:
            raise RuntimeError("unverified identity")
        return evaluate(server, data)
    finally:
        server.close()
        server.proc.stdout.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest")
    parser.add_argument("--root", required=True)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="owner")
    args = parser.parse_args()
    try:
        checks = receive(args)
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, RecursionError):
        # No raw server errors, manifest strings or note contents in the report.
        print(json.dumps({"accepted": False, "error": "invalid_manifest_or_session"}))
        return 2
    accepted = all(value == "ok" for value in checks.values())
    print(json.dumps({"accepted": accepted, "checks": checks}))
    return 0 if accepted else 1


if __name__ == "__main__":
    sys.exit(main())
