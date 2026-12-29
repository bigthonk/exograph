"""Check a handoff from scratch over Exograph's local MCP interface."""

import argparse
from collections import defaultdict, deque
from datetime import date, datetime, timezone
import hashlib
import json
import os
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


def fingerprint(value):
    return digest(json.dumps(value, sort_keys=True, separators=(",", ":")))


def terms(data, root, session):
    # Treat vault names returned by status as opaque, including mixed-case person ids.
    reads, writes = session["vaults"], session["write_vaults"]
    if (session["identity_trust"] != "local" or "config_error" in session
            or not isinstance(session["principal"], str) or not session["principal"]
            or not isinstance(reads, list) or not reads or not isinstance(writes, list)
            or not all(isinstance(v, str) and v for v in reads + writes)
            or not set(writes).issubset(reads)):
        raise RuntimeError("unverified scope")
    # Only version 1 with no questions can pass. Preserve list positions, not JSON key order.
    return {
        "version": 1,
        "caller": fingerprint([session["chain"], session["identity_trust"]]),
        "scope": fingerprint([str(root), session["principal"], reads, writes]),
        "action": fingerprint(data["action"]),
        "expires": fingerprint(data["expires"]),
        "requirement": fingerprint(data["requirement"]),
        "evidence": [fingerprint(pin) for pin in data["evidence"]],
        "approvals": [fingerprint(pin) for pin in data["approvals"]],
    }


def positions(receipt):
    """Only generate report keys locally, never echo fields from a receipt."""
    single = ("caller", "scope", "action", "expires", "requirement")
    groups = ("evidence", "approvals")
    if (not isinstance(receipt, dict) or receipt.keys() != {"version", *single, *groups}
            or type(receipt["version"]) is not int or receipt["version"] != 1):
        raise ValueError("invalid receipt")
    result = {key: receipt[key] for key in single}
    for group in groups:
        items = receipt[group]
        if not isinstance(items, list) or not items:
            raise ValueError("invalid receipt")
        result.update((f"{group}[{i}]", item) for i, item in enumerate(items))
    if not all(matches(r"[0-9a-f]{64}", value) for value in result.values()):
        raise ValueError("invalid fingerprint")
    return result


def compare(previous, current, checks):
    # Receipt creation requires every previous check to have passed.
    before, after = positions(previous), positions(current)
    changes = {}
    for key in sorted(before.keys() | after.keys() | checks.keys()):
        change = {}
        if key not in before:
            change["term"] = "added"
        elif key not in after:
            change["term"] = "removed"
        elif before[key] != after[key]:
            change["term"] = "changed"
        if key in checks and (change or checks[key] != "ok"):
            change["now"] = checks[key]
        if change:
            changes[key] = change
    return changes


def obligations(data):
    """Match the obligation independently of where its proof appears."""
    rule = data["requirement"]
    target = (rule["vault"], rule["note"], rule["line_id"])
    yield "expires", ("expires", data["expires"]), None
    yield "requirement", ("requirement", target), rule
    for group, field in (("evidence", "name"), ("approvals", "person")):
        for i, pin in enumerate(data[group]):
            yield f"{group}[{i}]", (group, target, pin[field]), pin
    for i, question in enumerate(data["questions"]):
        yield f"questions[{i}]", ("questions", question), None


def refusal(data, current, blocked):
    return {"version": 1, "withheld_for": "sha256:" + fingerprint(data),
            "caller": current["caller"], "scope": current["scope"], "blocked": blocked}


def revision(receipt, original, data, current, checks):
    # Rebuild the prior positions from the receiver's copy, never from receipt text.
    before = {}
    available = defaultdict(deque)
    for key, identity, pin in obligations(original):
        before[key] = pin
        available[identity].append(key)
    if (type(receipt["version"]) is not int or not isinstance(receipt["blocked"], list)
            or original["action"] != data["action"]):
        raise ValueError("wrong predecessor or receiver")
    blocked = set(receipt["blocked"])
    expected = [key for key in before if key in blocked or key.startswith("questions[")]
    if not blocked or receipt != refusal(original, current, expected):
        raise ValueError("invalid refusal")

    result = dict(resolved={}, unchanged={}, regressed={}, introduced=[], repinned=[])
    for key, identity, pin in obligations(data):
        if not available[identity]:
            result["introduced"].append(key)
            continue
        old = available[identity].popleft()
        if before.pop(old) != pin:
            result["repinned"].append(key)
        state = "unchanged"
        if old in blocked and checks[key] == "ok":
            state = "resolved"
        elif old not in blocked and checks[key] != "ok":
            state = "regressed"
        result[state][key] = old
    result["removed"] = list(before)
    return result


def public_options(data):
    """Allow only positions in the sender's copy and fixed, public wording."""
    yield "expires", {"expired": "Review the deadline.", "changed": "Review the deadline."}
    yield "requirement", {"unverified": "Review the requirement.",
                          "changed": "Review the requirement."}
    for i in range(len(data["evidence"])):
        yield f"evidence[{i}]", {"unverified": "Check the evidence pin.",
                                 "changed": "Check the evidence pin.",
                                 "failed": "Repeat the check after repair."}
    for i in range(len(data["questions"])):
        yield f"questions[{i}]", {"unresolved": "Resolve the question."}


def response(data, reasons):
    # Reconstruct from the same allowlist on both sides. No free text from either party.
    issues = {}
    for key, options in public_options(data):
        if key in reasons:
            reason = reasons[key]
            issues[key] = {"reason": reason, "repair": options[reason]}
    if len(issues) != len(reasons):
        raise ValueError("unknown position")
    return {"withheld_for": "sha256:" + fingerprint(data), "issues": issues}


def preview(data, report):
    reasons = {}
    for key, options in public_options(data):
        state = report["checks"][key]
        if state == "ok":
            if key in report.get("changes", {}):
                reasons[key] = "changed"
        else:
            reasons[key] = state if state in options else "unverified"
    return response(data, reasons)


def load_manifest(path):
    with open(path, encoding="utf-8") as file:
        data = json.load(file, object_pairs_hook=unique_object)
    validate(data)
    return data


def receive(args, data):
    caller = ["--as", args.actor]
    if args.owner:
        caller.extend(["--for", args.owner])
    root = Path(args.root).resolve(strict=True)
    server = mcp.Server(args.binary, root, caller)
    try:
        server.handshake("handoff-acceptance", "1")
        ok, status, _ = server.call("status", {})
        expected = [args.owner, args.actor] if args.owner else [args.actor]
        if not ok or status["server"]["chain"] != expected:
            raise RuntimeError("unverified identity")
        checks = evaluate(server, data)
    finally:
        server.close()
        server.proc.stdout.close()

    blocked = [key for key, value in checks.items() if value != "ok"]
    accepted = not blocked
    report = {"accepted": accepted, "checks": checks}
    path = args.save_receipt or args.compare or args.save_refusal or args.revision
    if path is None:
        return report
    if path.resolve().is_relative_to(root):
        raise ValueError("keep receipts outside the root")
    if cut(status):
        raise RuntimeError("unverified scope")
    current = terms(data, root, status["server"])
    if args.compare or args.revision:
        with path.open(encoding="utf-8") as file:
            previous = json.load(file, object_pairs_hook=unique_object)
        if args.revision:
            original = load_manifest(args.predecessor)
            delta = revision(previous, original, data, current, checks)
            report["revision"] = delta
            report["accepted"] = accepted and not delta["removed"] and not delta["introduced"]
        else:
            report["changes"] = compare(previous, current, checks)
            report["accepted"] = accepted and not report["changes"]
    elif (args.save_receipt and accepted) or (args.save_refusal and not accepted):
        record = refusal(data, current, blocked) if args.save_refusal else current
        with open(path, "x", encoding="utf-8",
                  opener=lambda name, flags: os.open(name, flags, 0o600)) as file:
            json.dump(record, file)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest")
    parser.add_argument("--root", required=True)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="owner")
    parser.add_argument("--preview", action="store_true",
                        help="show only a withheld handoff's sender response")
    receipt = parser.add_mutually_exclusive_group()
    receipt.add_argument("--save-receipt", type=Path, metavar="FILE",
                         help="create a private receipt only on acceptance")
    receipt.add_argument("--compare", type=Path, metavar="FILE",
                         help="require both fresh acceptance and unchanged terms")
    receipt.add_argument("--save-refusal", type=Path, metavar="FILE",
                         help="create a private receipt only on refusal")
    receipt.add_argument("--revision", type=Path, metavar="FILE",
                         help="compare against a private refusal receipt")
    parser.add_argument("--predecessor", type=Path, metavar="MANIFEST",
                        help="original checklist required with --revision")
    args = parser.parse_args()
    if args.preview and args.save_receipt:
        parser.error("--preview cannot save a receipt")
    if bool(args.revision) != bool(args.predecessor):
        parser.error("--revision and --predecessor must be used together")
    try:
        data = load_manifest(args.manifest)
        report = receive(args, data)
        if args.preview:
            if report["accepted"]:
                print(json.dumps({"error": "no_rejection"}))
                return 2
            print(json.dumps(preview(data, report)))
            return 1
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, RecursionError):
        # No raw server errors, manifest strings or note contents in the report.
        error = "invalid_manifest_or_session"
        if args.compare or args.save_receipt or args.save_refusal or args.revision:
            error = "invalid_manifest_session_or_receipt"
        print(json.dumps({"accepted": False, "error": error}))
        return 2
    print(json.dumps(report))
    return 0 if report["accepted"] else 1


if __name__ == "__main__":
    sys.exit(main())
