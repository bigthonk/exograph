"""Find handoffs still owed for one original owner in selected team vaults."""

import argparse
from datetime import date
import json
import re
import sys

from assignment import MissingGrant, citation, transfer, validity
from departure import CATEGORIES, ID, PERSON, WORK, checked_lines, cut, work_owner
from run import Session, mcp

TEAM = r"team/[a-z0-9][a-z0-9-]*"
NOTE = r"(?:[\w-]+/)*[\w-]+\.md"
SEARCH = [*WORK, "supersedes"]
MAX_NOTES = 100


def discover(session, vaults, page_size, max_pages):
    """Finish the scoped search before treating any note as the last one."""
    args = dict(query=".", mode="regex", scope=["notes"], vault=vaults,
                kind=SEARCH, limit=page_size)
    notes = {}
    cursors = set()
    for _ in range(max_pages):
        page = session.must("search", **args)
        if (mcp.check("search", args, True, page) or cut(page) or page["vaults"] != vaults
                or any(page.get(k) for k in ("partial", "skipped", "unindexed", "match"))
                or len(page["hits"]) > page_size):
            raise ValueError
        for hit in page["hits"]:
            loc = hit["loc"]
            place = loc["vault"], loc["note"]
            if (hit["scope"] != "notes" or place[0] not in vaults
                    or not re.fullmatch(NOTE, place[1])):
                raise ValueError
            hits = notes.setdefault(place, {})
            if len(notes) > MAX_NOTES or loc["line_id"] in hits:
                raise ValueError
            hits[loc["line_id"]] = loc
        if not page["more"]:
            return notes
        cursor = page["cursor"]
        if not page["hits"] or not cursor or cursor in cursors:
            raise ValueError
        cursors.add(cursor)
        args["cursor"] = cursor
    raise ValueError


def read_notes(session, hits):
    """Bind every search hit to its exact location in a complete detailed read."""
    notes = {}
    for vault, note in sorted(hits):
        args = dict(vault=vault, note=note, verbosity="detailed", max_lines=2000)
        body = session.must("read", **args)
        lines = checked_lines(body, args, (*CATEGORIES, "supersedes"))
        by_id = {line[0]["loc"]["line_id"]: line for line in lines}
        found = {i: obs["loc"] for i, (obs, _, _) in by_id.items() if obs["category"] in SEARCH}
        if found != hits[vault, note]:
            raise ValueError
        notes[vault, note] = by_id
    return notes


def outstanding(notes, departing, grants, today):
    def change_at(loc):
        return notes[loc["vault"], loc["note"]][loc["line_id"]][0]

    items = []
    opened = set()
    for by_id in notes.values():
        for ident, line in by_id.items():
            obs = line[0]
            if obs["category"] not in WORK:
                continue
            raw, state = validity(line, change_at, today)
            if state != "current" or work_owner(obs, raw) != departing:
                continue
            ref = citation(obs["loc"])
            opened.add(ref)
            try:
                item = transfer(by_id, ident, departing, grants.get(ref, set()), today, change_at)
            except MissingGrant:
                item = dict(owner=departing, work=ref, status="unverified")
            if item["status"] != "accepted":
                items.append(dict(kind=obs["category"], **item))
    if grants.keys() - opened:
        raise ValueError
    return items


def inventory(session, vaults, caller, departing, grants, page_size, max_pages):
    status = session.must("status")
    server = status["server"]
    if (not vaults or not all(re.fullmatch(TEAM, v) for v in vaults)
            or server["chain"] != [caller] or server["identity_trust"] != "local"
            or "config_error" in server or not set(vaults) <= set(server["vaults"])):
        return {"status": "unavailable"}
    try:
        if (mcp.check("status", {}, True, status) or cut(status)
                or any(status["vault"]["skipped"].values())):
            raise ValueError
        hits = discover(session, sorted(vaults), page_size, max_pages)
        notes = read_notes(session, hits)
        items = outstanding(notes, departing, grants, date.today())
    except (OSError, RuntimeError, ValueError, KeyError, IndexError, TypeError):
        return {"status": "incomplete"}
    return {"status": "complete", "items": items}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="caller", required=True)
    parser.add_argument("--departing", required=True)
    parser.add_argument("--vault", action="append", required=True)
    parser.add_argument("--allow", metavar="PERSON=WORK_CITATION", action="append", default=[])
    parser.add_argument("--page-size", type=int, default=50)
    parser.add_argument("--max-pages", type=int, default=20)
    args = parser.parse_args()
    if (not re.fullmatch(PERSON, args.caller) or not re.fullmatch(PERSON, args.departing)
            or not 1 <= len(args.vault) <= 16 or len(set(args.vault)) != len(args.vault)
            or not all(re.fullmatch(TEAM, v) for v in args.vault)
            or not 1 <= args.page_size <= 200 or not 1 <= args.max_pages <= 100):
        parser.error("expected people, 1–16 distinct teams, page size 1–200 and 1–100 pages")
    grants = {}
    for grant in args.allow:
        person, _, ref = grant.partition("=")
        match = re.fullmatch(rf"({TEAM})/{NOTE}#\^{ID}", ref)
        if (not match or match[1] not in args.vault or not re.fullmatch(PERSON, person)
                or person == args.departing or person in grants.get(ref, set())):
            parser.error("expected a distinct replacement and a work citation in a selected team")
        grants.setdefault(ref, set()).add(person)
    try:
        with Session(args.binary, args.root, args.caller) as session:
            result = inventory(session, args.vault, args.caller, args.departing, grants,
                               args.page_size, args.max_pages)
    except (OSError, RuntimeError, ValueError, KeyError, IndexError, TypeError):
        result = {"status": "unavailable"}
    print(json.dumps(result))
    return int(result["status"] != "complete")


if __name__ == "__main__":
    sys.exit(main())
