"""Check one transfer from the departure workflow as a returning team member or agent."""

import argparse
from datetime import date
import json
import re
import sys

from departure import CATEGORIES, ID, PERSON, VERBS, WORK, checked_lines, statement, work_owner
from run import Session

IDENTITY = PERSON + r"|agent:[a-z0-9][a-z0-9-]*"


class MissingGrant(ValueError):
    """The observed transfer cannot be confirmed under the supplied policy."""


def validity(line, change_at, today):
    """Check full-day bounds before matching the original departure convention."""
    obs, raw, replaced = line
    valid = obs["valid"]
    start = date.fromisoformat(valid["from"])
    end = date.fromisoformat(valid["to"]) if "to" in valid else None
    prefix = f"- [{obs['category']}] "
    text = raw.removeprefix(prefix)
    if text.startswith("@effective"):
        qualifier, _, text = text.partition(" ")
        if qualifier == f"@effective:{start}":
            if end and not replaced:
                raise ValueError
        elif not end or qualifier != f"@effective[{start},{end})" or end <= start:
            raise ValueError
        raw = prefix + text
    elif valid["from"] != obs["date"] or (end and not replaced):
        raise ValueError
    if replaced:
        # An explicit interval keeps its original valid.to even after a
        # withdrawal. Check when the supersession takes effect.
        if not end or not obs.get("superseded_by"):
            raise ValueError
        for loc in obs["superseded_by"]:
            change = change_at(loc)
            if (loc["vault"] != obs["loc"]["vault"] or change["loc"] != loc
                    or change["category"] != "supersedes"
                    or not any(p["resolved"] and p["type"] == "supersedes"
                               and p["line_id"] == obs["loc"]["line_id"]
                               for p in change["pointers"])):
                raise ValueError
            end = min(end, date.fromisoformat(change["valid"]["from"]))
    if start > today:
        return raw, "future"
    return raw, "ended" if end and end <= today else "current"


def resolve(body, args, work, allowed, today):
    lines = checked_lines(body, args, (*CATEGORIES, "supersedes"))
    by_id = {line[0]["loc"]["line_id"]: line for line in lines}
    if work not in by_id or by_id[work][0]["category"] not in WORK:
        return {"status": "missing"}
    item = by_id[work][0]

    def change_at(loc):
        return by_id[loc["line_id"]][0]

    raw, state = validity(by_id[work], change_at, today)
    owner = work_owner(item, raw)
    if not allowed or owner in allowed or state == "future":
        raise ValueError

    if state == "ended":
        ref = citation(item["loc"])
        return dict(owner=owner, work=ref, status="revoked", revoked_work=ref)
    return transfer(by_id, work, owner, allowed, today, change_at)


def citation(loc):
    return f"{loc['vault']}/{loc['note']}#^{loc['line_id']}"


def transfer(by_id, work, owner, allowed, today, change_at):
    """Resolve claims in the work note only, even when a withdrawal is elsewhere."""
    def cite(ident):
        return citation(by_id[ident][0]["loc"])

    item = by_id[work][0]
    result = dict(owner=owner, work=cite(work))

    # Append order binds consent to an already seen, live Take. A later Take
    # cannot settle a conflict on its own, even if it has its own approval.
    active = {}
    approvals = {}
    ended = None
    for ident, line in by_id.items():
        obs = line[0]
        kind = obs["category"]
        if kind not in VERBS or obs["loc"]["lines"][0] <= item["loc"]["lines"][0]:
            continue
        raw, state = validity(line, change_at, today)
        if state == "future":
            continue
        author = obs["author"]
        if author["origin"] != "record":
            raise ValueError
        actor = author["actor"]
        if actor.startswith("agent:"):
            continue
        if not re.fullmatch(PERSON, actor) or author["kind"] != "human":
            raise ValueError
        target = statement(obs, raw, actor)
        if kind == "assignment" and target == work:
            if state == "ended":
                ended = ident, actor
            elif actor not in allowed:
                # One claimant's grant cannot rule out an unverified rival.
                raise MissingGrant
            else:
                active[ident] = actor
        elif kind == "approval" and active.get(target) == actor:
            approvals[target] = (state, ident)

    if len(active) > 1:
        return dict(result, status="disputed", assignments=[cite(i) for i in active])
    if not active:
        if ended:
            ident, actor = ended
            if actor not in allowed:
                raise MissingGrant
            return dict(result, status="revoked", revoked_assignment=cite(ident))
        return dict(result, status="pending")

    take, actor = active.popitem()
    result.update(assignee=actor, assignment=cite(take))
    if item["category"] == "approval-request":
        if take not in approvals:
            return dict(result, status="pending")
        state, approval = approvals[take]
        if state == "ended":
            return dict(result, status="revoked", revoked_approval=cite(approval))
        result["approval"] = cite(approval)
    return dict(result, status="accepted")


def lookup(session, vault, note, chain, work, allowed):
    server = session.must("status")["server"]
    if (not vault.startswith("team/") or server["chain"] != chain
            or server["identity_trust"] != "local" or "config_error" in server
            or vault not in server["vaults"]):
        return {"status": "unavailable"}
    args = dict(vault=vault, note=note, verbosity="detailed", max_lines=2000)
    ok, body = session.call("read", **args)
    if not ok:
        return {"status": "unavailable"}
    try:
        return resolve(body, args, work, allowed, date.today())
    except (ValueError, KeyError, IndexError, TypeError):
        return {"status": "incomplete"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="earlier", metavar="IDENTITY", action="append", default=[])
    parser.add_argument("--vault", required=True)
    parser.add_argument("--note", required=True)
    parser.add_argument("--work", required=True)
    parser.add_argument("--allow", metavar="PERSON=WORK_ID", action="append", default=[])
    args = parser.parse_args()
    chain = args.earlier + [args.actor]
    if (not all(re.fullmatch(IDENTITY, who) for who in chain)
            or not re.fullmatch(r"team/[a-z0-9][a-z0-9-]*", args.vault)
            or not re.fullmatch(r"(?:[\w-]+/)*[\w-]+\.md", args.note)
            or not re.fullmatch(ID, args.work)):
        parser.error("expected a caller, team vault, relative Markdown note and work line id")
    allowed = set()
    for grant in args.allow:
        person, _, ident = grant.partition("=")
        if not re.fullmatch(PERSON, person) or ident != args.work or person in allowed:
            parser.error("expected distinct people granted this exact work line")
        allowed.add(person)
    try:
        with Session(args.binary, args.root, " > ".join(chain)) as session:
            result = lookup(session, args.vault, args.note, chain, args.work, allowed)
    except (OSError, RuntimeError, ValueError, KeyError, IndexError, TypeError):
        result = {"status": "unavailable"}
    print(json.dumps(result))
    return int(result["status"] in {"unavailable", "incomplete", "missing"})


if __name__ == "__main__":
    sys.exit(main())
