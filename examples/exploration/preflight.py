"""Check a proposed retry closure against one reader's register. Never copy it."""

import argparse
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import collect
import explore
from explore import require

UNAVAILABLE = dict(status="insufficient visibility", citations=[],
                   reason="Cannot verify the complete, current register and reservation.")
INVALID = (AttributeError, IndexError, KeyError, TypeError, ValueError, RecursionError)


def parse(data):
    return json.loads(data, object_pairs_hook=explore.unique_object)


def snapshot(call, vault, chain, projects, reservation_vault):
    """Retain the dated lines behind the collector's normalized history."""
    replies = {}

    def read(tool, params):
        key = tool, json.dumps(params, sort_keys=True)
        if key not in replies:
            replies[key] = call(tool, params)
        return replies[key]

    revisions, data = collect._snapshot(read, vault, chain, dict(projects=projects))
    roots, _, groups = explore.observations(data, set(projects))
    explore.history(data, roots, groups)
    for entry in data["history"]:
        conditions = entry.get("recovery", {}).get("conditions", {})
        require(all(c["status"] != "unverified" for c in conditions.values()))

    # These read_note calls reuse this pass's exact search and read replies.
    _, register = collect.read_note(read, vault, "history")
    requests, closures, events = {}, {}, []
    full = {"history"} if len(register) == 100 else set()
    for loc, kind, body, line in register:
        ref = collect.reference(loc)
        if kind == "request":
            requests[parse(body)["id"]] = (ref, line["date"])
        elif kind == "closed":
            closed = parse(body)
            closures[ref] = closed
            events.append((closed["closed_seq"], ref))
    for project in projects:
        _, entries = collect.read_note(read, vault, project)
        if len(entries) == 100:
            full.add(project)
        for loc, kind, body, _ in entries:
            if kind in ("finding", "premise", "supersedes"):
                events.append((int(body.split()[0]), collect.reference(loc)))

    require(reservation_vault in read("status", {})["server"]["vaults"])
    revision, lines = collect.read_note(read, reservation_vault, "_reservations")
    collect.check_links(read, reservation_vault, ["exploration/_reservations.md"], {}, {}, {})
    reservations = {}
    for loc, kind, body, line in lines:
        require(kind == "reservation" and line["pointers"] == [])
        item = parse(body)
        require(item.keys() == {"scope_ref", "request_id", "request_ref", "project",
                                "attempt_id", "result_ref"})
        for value in item.values():
            explore.text(value)
        for key in ("attempt_id", "result_ref"):
            require(re.fullmatch("[a-f0-9]{32}", item[key]))
        ref = collect.reference(loc)
        require(ref not in reservations)
        reservations[ref] = dict(item, date=line["date"])
    return dict(revisions=[*revisions, revision], history=data["history"], events=events, full=full,
                scope=collect.reference(register[0][0]), requests=requests,
                closures=closures, reservations=reservations)


def compare(view, request_id, proposal):
    import investigate

    request_ref, requested = view["requests"][request_id]
    entry, = [row for row in view["history"] if row["request"]["id"] == request_id]
    request = entry["request"]
    reservations = view["reservations"]
    # Either pin identifies a relevant line. Both must agree before use.
    matching = [ref for ref, item in reservations.items()
                if item["request_id"] == request_id or item["request_ref"] == request_ref]
    require(matching)
    reserved = reservations[matching[0]]
    citations = [view["scope"], request_ref, *matching, *request["evidence_refs"]]
    if "recovery" in entry:
        citations.extend([entry["recovery"]["closed_ref"], *entry["result"]["result_refs"]])

    def answer(status, reason, *refs):
        visible = list(dict.fromkeys([*citations, *refs]))
        return dict(status=status, reason=reason, citations=visible)

    if len(matching) > 1:
        return answer("conflict", "Multiple reservations identify this request.")
    if reserved["request_id"] != request_id or reserved["request_ref"] != request_ref:
        return answer("conflict", "The reservation and scheduled request disagree on ID or line.")
    for ref, other in reservations.items():
        if ref != matching[0] and any(other[k] == reserved[k] for k in ("attempt_id", "result_ref")):
            return answer("conflict", "Another reservation uses this attempt or result.", ref)

    recorded = None
    for ref, closed in view["closures"].items():
        result = closed["result"]
        if result["request_id"] == request_id:
            citations.append(ref)
            recorded = closed
        elif (result["attempt_id"] == reserved["attempt_id"]
              or reserved["result_ref"] in result["result_refs"]):
            return answer("conflict", "Another closure uses the reserved attempt or result.", ref)

    reason = "Malformed proposal. Check the required keys and input size."
    try:
        require(proposal.keys() == {"scope_ref", "project", "date", "request", "receipt", "closed"})
        if proposal["scope_ref"] != view["scope"] or reserved["scope_ref"] != view["scope"]:
            return answer("conflict", "The scope differs from the register.")
        if proposal["project"] != reserved["project"] or reserved["project"] not in view["projects"]:
            return answer("conflict", "The receipt project is outside the reservation or scope.")
        if proposal["request"].get("evidence_refs") != request["evidence_refs"]:
            return answer("conflict", "The proposed evidence differs from the scheduled evidence.")
        if investigate.canonical(proposal["request"]) != investigate.canonical(request):
            return answer("conflict", "The request differs from the scheduled request.")
        reason = "Invalid receipt or attempt identity."
        receipt, closed = proposal["receipt"], proposal["closed"]
        if receipt["request_ref"] != request_ref:
            return answer("conflict", "The receipt cites a different request line.")
        attempt = receipt["attempt"]
        if attempt["id"] != reserved["attempt_id"] or attempt["ref"] != reserved["result_ref"]:
            return answer("conflict", "The attempt or result ID differs from the reservation.")
        reason = "Invalid closure fields, event sequence or receipt date."
        require(closed.keys() == {"closed_seq", "receipt_ref", "result"})
        seq = explore.count(closed["closed_seq"])
        day = date.fromisoformat(proposal["date"])
        require(day <= date.today() and day.isoformat() == proposal["date"])
        if proposal["date"] < max(requested, reserved["date"]):
            return answer("conflict", "The receipt predates the request or reservation.")
        # A pointer inside free text would change how the note is indexed.
        reason = "Invalid retry error text."
        if attempt["error"] is not None:
            require(re.fullmatch(r"[A-Za-z0-9 .,?!:_/-]{1,256}", attempt["error"]))
        line = f"[receipt] {json.dumps(receipt)} #stated ({day})"
        digest = sha256(line.encode()).hexdigest()[:12]
        path = f'{view["vault"]}/exploration/{reserved["project"]}.md'
        if closed["receipt_ref"] != f"{path}#^{digest}":
            return answer("conflict", "The closure does not cite the proposed dated receipt.")
        result = closed["result"]
        reason = "Invalid result identity or evidence reference."
        require(result["request_id"] == request_id and result["attempt_id"] == attempt["id"])
        require(result["result_refs"] == [attempt["ref"]])
        reason = "The retry procedure, counts, outcome or limitations are inconsistent."
        collect.recover(request, request_ref, receipt, result)
    except INVALID:
        return answer("conflict", reason)

    if recorded is not None:
        if (investigate.canonical(recorded) == investigate.canonical(closed)
                and entry["recovery"]["counts"] == attempt["counts"]):
            return answer("already recorded", "The same receipt and closure are present.")
        return answer("conflict", "The scheduled request already has a different closure.")
    if view["full"] & {"history", reserved["project"]}:
        return answer("conflict", "The copy would exceed the collector's 100-entry limit.")
    latest, ref = max(view["events"])
    if seq <= latest:
        return answer("conflict", "The closure must follow the latest visible event.", ref)
    return answer("ready", "Matches the pending request and reservation. Review sharing separately.")


def preflight(call, vault, chain, projects, reservation_vault, request_id, proposal,
              *, allow_cross_project=False):
    try:
        require(0 < len(explore.strings(projects)) == len(projects) <= 8)
        require(len(projects) == 1 or allow_cross_project is True)
        require(all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", p)
                    and p.lower() != "history" for p in projects))
        for name in (vault, reservation_vault):
            require(re.fullmatch(r"org|(?:person|agent|team)/[a-z0-9][a-z0-9-]*", name))
        view = snapshot(call, vault, chain, projects, reservation_vault)
        require(view == snapshot(call, vault, chain, projects, reservation_vault))
        return compare(dict(view, vault=vault, projects=projects), request_id, proposal)
    except INVALID + (ImportError, OSError, subprocess.SubprocessError):
        return UNAVAILABLE


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="chain", action="append", default=[])
    parser.add_argument("--vault", required=True)
    parser.add_argument("--reservation-vault")
    parser.add_argument("--project", action="append", required=True)
    parser.add_argument("--allow-cross-project", action="store_true")
    parser.add_argument("--request-id", required=True)
    args = parser.parse_args()
    command = [args.binary, "call", "--root", args.root, "--as", args.actor]
    for identity in args.chain:
        command.extend(["--for", identity])

    def call(tool, params):
        try:
            run = subprocess.run([*command, tool, json.dumps(params)], stdin=subprocess.DEVNULL,
                                 capture_output=True, timeout=10, check=True)
        except OSError:
            print("Cannot start Exograph. Check --binary.", file=sys.stderr)
            raise
        except subprocess.SubprocessError:
            print("Exograph call failed. Check the root and caller.", file=sys.stderr)
            raise
        return parse(run.stdout)

    try:
        raw = sys.stdin.buffer.read(65537)
        require(len(raw) <= 65536)
        proposal = parse(raw)
    except OSError:
        print(json.dumps(UNAVAILABLE, indent=2))
        return 1
    except INVALID:
        proposal = None
    reservations = args.vault if args.reservation_vault is None else args.reservation_vault
    report = preflight(call, args.vault, args.chain + [args.actor], args.project,
                       reservations, args.request_id, proposal,
                       allow_cross_project=args.allow_cross_project)
    print(json.dumps(report, indent=2))
    return 0 if report["status"] in ("ready", "already recorded") else 1


if __name__ == "__main__":
    sys.exit(main())
