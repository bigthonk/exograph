"""Review one team work note as the person who might take responsibility."""

import argparse
from datetime import date
import hashlib
import json
import re
import sys

from run import Session, mcp

PERSON = r"person:[a-z0-9][a-z0-9-]*"
WORK = ("question", "approval-request")
VERBS = {"assignment": "Take", "approval": "Approve"}
CATEGORIES = (*WORK, *VERBS)
ID = r"[0-9a-f]{12}"


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def cut(value):
    if isinstance(value, dict):
        return value.get("cut") or any(cut(v) for v in value.values())
    if isinstance(value, list):
        return any(cut(v) for v in value)
    return False


def checked_lines(body, args, categories=CATEGORIES):
    """Pair each observation, including history, with its line in the complete read."""
    loc = body["loc"]
    if (mcp.check("read", args, True, body) or body["truncated"] or cut(body)
            or body["vaults"] != [args["vault"]] or loc["vault"] != args["vault"]
            or loc["note"] != args["note"] or loc["checksum"] != "sha256:" + digest(body["text"])):
        raise ValueError
    lines = body["text"].replace("\r\n", "\n").split("\n")
    # A missing observation must not turn a partial response into an empty queue.
    observations = [o for o in body["lines"] if o["category"] in categories]
    prefixes = tuple(f"- [{kind}]" for kind in categories)
    positions = [i for i, line in enumerate(lines, 1) if line.startswith(prefixes)]
    if positions != [o["loc"]["lines"][0] for o in observations]:
        raise ValueError
    replaced = {s["line"] for s in body.get("superseded", [])}
    seen = set()
    for obs in observations:
        place = obs["loc"]
        first, last = place["lines"]
        ident = place["line_id"]
        if (any(place[k] != loc[k] for k in ("vault", "note", "checksum"))
                or not 1 <= first == last <= len(lines) or ident in seen):
            raise ValueError
        raw = lines[first - 1]
        if not raw.startswith(f"- [{obs['category']}] ") or ident != digest(raw[2:])[:12]:
            raise ValueError
        seen.add(ident)
        yield obs, raw, first in replaced or bool(obs.get("superseded_by"))


def records(body, args, today):
    """Review current observations only."""
    for obs, raw, replaced in checked_lines(body, args):
        if replaced:
            if date.fromisoformat(obs["valid"]["to"]) > today:
                raise ValueError
            continue
        if date.fromisoformat(obs["valid"]["from"]) > today or "to" in obs["valid"]:
            raise ValueError
        yield obs, raw


def work_owner(obs, raw):
    owner = re.match(r"- \[" + obs["category"] + r"\] Owner (" + PERSON + r") \S.* #stated ", raw)
    if not owner or obs["provenance"] != "stated":
        raise ValueError
    return owner[1]


def statement(obs, raw, caller):
    """Only a direct, unqualified owner statement can take work or give consent."""
    author = obs["author"]
    if (author["origin"] != "record" or author["kind"] != "human"
            or author["chain"] != [caller] or author["actor"] != caller
            or obs["provenance"] != "stated" or not obs.get("written")
            or obs.get("date") != obs["written"]):
        return None
    # Match the complete canonical stamp and marker so conditions cannot trail the verb.
    suffix = (f" #stated (by:{caller.split(':')[1]}@{author['id']} {obs['written']})"
              f" (unsourced - owner fiat, team review) ({obs['written']})")
    prefix = f"- [{obs['category']}] {VERBS[obs['category']]} "
    target = raw.removeprefix(prefix).removesuffix(suffix)
    return target if re.fullmatch(ID, target) else None


def review(session, vault, note, caller, departing, allowed):
    server = session.must("status")["server"]
    if (not vault.startswith("team/") or server["chain"] != [caller] or server["identity_trust"] != "local"
            or "config_error" in server or vault not in server["vaults"]):
        return {"status": "unavailable"}
    args = dict(vault=vault, note=note, verbosity="detailed", max_lines=2000)
    ok, body = session.call("read", **args)
    if not ok:
        return {"status": "unavailable"}

    items, taken = {}, {}
    try:
        for obs, raw in records(body, args, date.today()):
            kind, ident = obs["category"], obs["loc"]["line_id"]
            if kind in WORK:
                if work_owner(obs, raw) != departing:
                    continue
                item = items[ident] = {"kind": kind, "line_id": ident}
                if ident not in allowed:
                    item["authority"] = "missing"
                elif caller == departing or vault not in server["write_vaults"] or allowed[ident] != caller:
                    item["authority"] = "ineligible"
                else:
                    item["candidate"] = caller
                if kind == "approval-request":
                    item["approval"] = "required"
                continue

            target = statement(obs, raw, caller)
            if kind == "assignment" and "candidate" in items.get(target, {}):
                item = items[target]
                if "assignment" in item:
                    raise ValueError
                item["assignment"] = ident
                taken[ident] = item
            if kind == "approval" and target in taken:
                item = taken[target]
                if item["kind"] == "approval-request":
                    item.update(approval="recorded", approval_line=ident)
        if allowed.keys() - items.keys():
            raise ValueError
    except (ValueError, KeyError, IndexError, TypeError):
        return {"status": "incomplete"}
    return {"status": "reviewed", "items": list(items.values())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="caller", required=True)
    parser.add_argument("--departing", required=True)
    parser.add_argument("--vault", required=True)
    parser.add_argument("--note", required=True)
    parser.add_argument("--allow", metavar="PERSON=LINE_ID", action="append", default=[])
    args = parser.parse_args()
    if (not re.fullmatch(PERSON, args.caller) or not re.fullmatch(PERSON, args.departing)
            or not re.fullmatch(r"team/[a-z0-9][a-z0-9-]*", args.vault)
            or not re.fullmatch(r"(?:[\w-]+/)*[\w-]+\.md", args.note)):
        parser.error("expected people, a team vault and a relative Markdown note")
    allowed = {}
    for grant in args.allow:
        person, _, ident = grant.partition("=")
        if not re.fullmatch(PERSON, person) or not re.fullmatch(ID, ident) or ident in allowed:
            parser.error("expected one person per allowed work line")
        allowed[ident] = person
    try:
        with Session(args.binary, args.root, args.caller) as session:
            result = review(session, args.vault, args.note, args.caller, args.departing, allowed)
    except (OSError, RuntimeError, ValueError, KeyError, IndexError, TypeError):
        result = {"status": "unavailable"}
    print(json.dumps(result))
    return 0 if result["status"] == "reviewed" else 1


if __name__ == "__main__":
    sys.exit(main())
