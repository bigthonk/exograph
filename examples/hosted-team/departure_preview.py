"""Preview a person's open duties in one team note before removing their account."""
import contextlib
from datetime import date
from functools import partial
import ipaddress
import json
from pathlib import Path
import re
import socket
import sys

# Reuse the work-note convention and the read-only hosted client under python -I.
EXAMPLES = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(EXAMPLES / "team"), str(EXAMPLES / "hosted-smoke")]
from departure import PERSON, WORK, cut, digest, mcp, records
from mcp_http import Client, Endpoint, Failure
from smoke import CHECKSUM, LINE_ID, STATUS_VAULT, TEAM_VAULT, Parser, token

UNAVAILABLE = (Failure, OSError, ValueError, KeyError, IndexError, TypeError, RecursionError)


def require(condition):
    if not condition:
        raise ValueError


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs))
    return result


def people(value):
    require(isinstance(value, list) and all(re.fullmatch(PERSON, p) for p in value))
    return set(value)


def location(ref):
    require(isinstance(ref, dict) and set(ref) == {"vault", "note", "checksum"})
    require(STATUS_VAULT.fullmatch(ref["vault"]) and CHECKSUM.fullmatch(ref["checksum"])
            and re.fullmatch(r"(?:[\w-]+/)*[\w-]+\.md", ref["note"]))
    return ref


def policy(duty, kind):
    """Distinguish a malformed plan from incomplete information about a duty."""
    roles = {"finishers"}
    if kind == "approval-request":
        roles.update(("reviewers", "participants"))
    require(isinstance(duty, dict) and duty.keys() <= roles | {"evidence"})
    refs = duty.get("evidence", [])
    require(isinstance(refs, list))
    return {"evidence": [location(ref) for ref in refs],
            **{role: people(duty[role]) for role in roles if role in duty}}


@contextlib.contextmanager
def session(endpoint, organisation, person, variable):
    client = Client("departure", endpoint, token("env:" + variable, "credential"), 5)
    try:
        client.initialize()
        args = {"verbosity": "detailed"}
        status = client.tool("status", args)
        server, author = status["server"], status["author"]
        require(not mcp.check("status", args, True, status) and not cut(status)
                and "config_error" not in server and server["principal"] == organisation
                and server["identity_trust"] == author["identity_trust"] == "credential"
                and server["chain"] == author["chain"] == [person]
                and author["actor"] == person and author["kind"] == "human")
        yield client, server
    finally:
        if client.session:
            client.close()


def access(reader, refs):
    """Only an explicit vault boundary establishes no access. Missing data is unknown."""
    if not refs:
        return "unknown"
    client, server = reader
    try:
        vaults = {ref["vault"] for ref in refs}
        if not vaults.issubset(server["vaults"]):
            return "no"
        for ref in refs:
            args = dict(vault=ref["vault"], note=ref["note"], max_lines=2000)
            body = client.tool("read", args)
            require(not mcp.check("read", args, True, body) and not cut(body)
                    and not body["truncated"] and body["loc"] == ref
                    and body["vaults"] == [ref["vault"]]
                    and ref["checksum"] == "sha256:" + digest(body["text"]))
    except UNAVAILABLE:
        return "unknown"
    return "yes"


def review_coverage(obs, duty, work, args, reviewers, connect):
    if obs["category"] == "question":
        return "not_required"
    author = obs["author"]
    if (author["origin"] != "record" or author["identity_trust"] != "credential" or author["kind"] != "human"
            or author["chain"] != [author["actor"]] or "participants" not in duty
            or "reviewers" not in duty):
        return "unknown"
    excluded = {args.departing, args.candidate, author["actor"]} | duty["participants"]
    answer = "no"
    for person in sorted(duty["reviewers"] - excluded):
        try:
            with connect(person, reviewers[person]) as reader:
                _, server = reader
                if work["vault"] not in server["write_vaults"]:
                    continue
                refs = duty["evidence"]
                seen = access(reader, [work, *refs]) if refs else "unknown"
            if seen == "yes":
                return "yes"
            if seen == "unknown":
                answer = "unknown"
        except UNAVAILABLE:
            answer = "unknown"
    return answer


def inventory(reader, work, departing):
    client, server = reader
    require(work["vault"] in server["vaults"])
    args = dict(vault=work["vault"], note=work["note"], verbosity="detailed", max_lines=2000)
    body = client.tool("read", args)
    require(body["loc"] == work)
    for obs, raw in records(body, args, date.today()):
        kind = obs["category"]
        if kind in WORK:
            owner = re.match(r"- \[" + kind + r"\] Owner (" + PERSON + r") \S.* #stated ", raw)
            require(owner and obs["provenance"] == "stated")
            if owner[1] == departing:
                yield obs


def preview(args):
    require(0 < args.port <= 65535 and args.candidate != args.departing)
    people([args.departing, args.candidate])
    reviewers = unique(args.reviewer)
    people(list(reviewers))
    plan = json.loads(args.plan.read_text(encoding="utf-8"), object_pairs_hook=unique)
    require(isinstance(plan, dict))
    organisation = plan.pop("organisation")
    duties = plan.pop("duties")
    work = location(plan)
    require(TEAM_VAULT.fullmatch(work["vault"]) and isinstance(duties, dict)
            and all(LINE_ID.fullmatch(key) for key in duties))
    host = str(ipaddress.IPv4Address(socket.INADDR_LOOPBACK))
    connect = partial(session, Endpoint(host, args.port, "/mcp", None), organisation)
    items, checklist = [], []
    with connect(args.candidate, "EXOGRAPH_TOKEN") as reader:
        _, server = reader
        opened = list(inventory(reader, work, args.departing))
        require(duties.keys() <= {obs["loc"]["line_id"] for obs in opened})
        for obs in opened:
            ident = obs["loc"]["line_id"]
            duty = policy(duties.get(ident, {}), obs["category"])
            authority = "unknown"
            if "finishers" in duty:
                allowed = args.candidate in duty["finishers"]
                authority = "yes" if allowed and work["vault"] in server["write_vaults"] else "no"
            checks = dict(evidence=access(reader, duty["evidence"]), authority=authority,
                          independent_review=review_coverage(obs, duty, work, args, reviewers, connect))
            items.append(dict(line_id=ident, kind=obs["category"], **checks))
            uncovered = [key for key, value in checks.items() if value == "no"]
            verify = [key for key, value in checks.items() if value == "unknown"]
            if uncovered or verify:
                checklist.append(dict(line_id=ident, uncovered=uncovered, verify=verify))
    status = "incomplete" if any(row["verify"] for row in checklist) else "reviewed"
    return dict(status=status, scope="one_note", vault=work["vault"], checksum=work["checksum"],
                departing=args.departing, candidate=args.candidate, items=items, checklist=checklist)


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--port", type=int, required=True, help="trusted local hosted service")
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--departing", required=True)
    parser.add_argument("--candidate", required=True, help="direct person using EXOGRAPH_TOKEN")
    parser.add_argument("--reviewer", nargs=2, metavar=("PERSON", "ENV_NAME"), action="append", default=[])
    try:
        args = parser.parse_args()
    except Failure:
        parser.print_usage(sys.stderr)
        return 2
    try:
        report = preview(args)
    except UNAVAILABLE:
        # Do not echo a title, a token, an argument or a server diagnostic.
        report = {"status": "unavailable"}
    print(json.dumps(report))
    return int(report["status"] != "reviewed")


if __name__ == "__main__":
    sys.exit(main())
