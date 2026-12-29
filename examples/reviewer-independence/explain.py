"""Explain, without names, whether a proposed reviewer is separate from every participant."""

from collections import Counter
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import sys

# Allow isolated execution (-I). Import only from this trusted checkout.
EXAMPLES = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(EXAMPLES / "decision-policy"), str(EXAMPLES / "hosted-smoke"),
                str(EXAMPLES.parent / "eval")]
from evaluate import Hold, directory, load, require, route_case, valid_name
from mcp import check as violations
from mcp_http import Client, Endpoint, Failure, TOKEN, ToolError
from recheck import checked, complete, note_path, read
from session import author_id
from smoke import IDENTITY, STATUS_VAULT, Parser
from verify import caller, check_index

# One count per participant on the roster. Nothing else about them is printed.
RELATIONS = ("same_actor", "same_owner", "separate", "unverified")
REPLACE = "Propose a reviewer with a different owner."
EXPLANATIONS = {
    "separate_owners": (
        "A credential recorded every participant's lines for an owner other than the reviewer's.",
        "Verify the pinned proposal in the existing reviewer check before relying on a choice."),
    "same_actor": (
        "The reviewer is a participant. Another session, credential or tool is still that participant.",
        REPLACE),
    "common_owner": (
        "A participant with another name answers to the reviewer's owner,"
        " or did when it wrote a cited line.",
        REPLACE),
    "missing_role": (
        "The reviewer does not hold the role this decision class requires.",
        "Check the role with the policy owner."),
    "human_only": (
        "This decision class requires a person. No agent's chain can stand in for one.",
        "Propose an independent person who holds the role."),
    "independent_human_proof_required": (
        "The person is separate from every participant. A credential is not that person's approval.",
        "Obtain the person's approval of the exact proposal through the trusted process."),
    "missing_identity_evidence": (
        "A participant's cited lines do not settle by credential which one person stands behind it."
        " That shows neither a common owner nor a separate one.",
        "Check that participant's cited lines and owner with the administrator."),
    "different_caller": (
        "This session does not belong to the proposed reviewer.",
        "Repeat the check in the proposed reviewer's own fresh session."),
    "unverified_owner": (
        "The live credential does not show the reviewer under the one owner the directory lists,"
        " acting alone or for that owner.",
        "Compare the credential's chain with the directory. Team owners and longer chains hold."),
    "corrected_evidence": (
        "The reviewer is separate from every participant. A cited observation was corrected.",
        "Start a fresh case from the corrected evidence."),
    "unverifiable_claim": (
        "A cited line is missing, repeated or written by someone other than the case says.",
        "Compare the case and the note paths with the original detailed reads."),
    "unverifiable_evidence": (
        "This view cannot show that every cited line, its note and the index are whole.",
        "Restore a complete authorized view and repeat. Never join another reader's view."),
}
STAMP = re.compile(r"\(by:([^@\s()]+)@([0-9a-f]{8}) \d{4}-\d{2}-\d{2}\)")
# The shape checker reads vault ids in lowercase. A name may hold capitals after its first
# character (contract 7.8 row 65), which the smoke client's pattern allows for.
CAPITALS = re.compile(r".*: not a vault id: '([^']*)'")
OTHER = ("The inputs or this view cannot establish a result.",
         "Check the input or access that the reason names, then repeat.")


def report(status, reason, **found):
    condition, step = EXPLANATIONS.get(reason, OTHER)
    return dict(status=status, reason=reason, condition=condition, next=step, **found)


def person(name):
    return isinstance(name, str) and name.startswith("person:") and bool(IDENTITY.fullmatch(name))


def cited_line(note, key):
    matches = [line for line in note["lines"] if line["loc"]["line_id"] == key]
    require(len(matches) == 1, "unverifiable_claim")
    line, rows = matches[0], note["text"].split("\n")
    number = line["loc"]["lines"][0]
    checked(type(number) is int and 1 <= number <= len(rows)
            and line["loc"] == dict(note["loc"], lines=[number, number], line_id=key))
    quote = rows[number - 1].lstrip()
    checked(quote.startswith("- [") and hashlib.sha256(quote[2:].strip().encode()).hexdigest()[:12] == key)
    return line["author"], quote


def recorded(author, quote, actor, kind):
    """The one person a credential recorded behind a line, or None when no plain record shows one."""
    require(author["actor"] == actor, "unverifiable_claim")
    owners = author["owners"]
    owner = actor if kind == "human" else owners.get(actor) if isinstance(owners, dict) else None
    # Only one shape is evidence: a person alone, or one agent alone or acting for its person owner.
    # A chain given on a command line (`local`) or implied is a claim. A team's agent and a longer
    # chain have several people behind them. A record of another kind than the policy's, or one
    # that is not the record the line is stamped with, is nobody's. The stamp names the record by
    # the hash of its fields (contract 7.5), so no other chain or owner can stand under that id.
    plain = (author["identity_trust"] == "credential" and author["origin"] == "record"
             and author["kind"] == kind and person(owner)
             and owners == ({} if kind == "human" else {actor: owner})
             and author["chain"] in ([[actor]] if kind == "human" else [[actor], [owner, actor]])
             and author_id(author) == author["id"]
             and STAMP.findall(quote) == [(actor.split(":")[1], author["id"])])
    return owner if plain else None


def cited(service, policy, case, aliases, paths):
    """The owner recorded for every cited line, or None, by canonical participant."""
    notes, lines = {}, {aliases[name]: [] for name in case["participants"]}
    try:
        for key, path in sorted(paths.items()):
            note = read(service, policy["vault"], path, notes)
            actor = aliases[case["claims"][key]["by"]]
            kind = policy["principals"][actor]["kind"]
            lines[actor].append(recorded(*cited_line(note, key), actor, kind))
    except (ToolError, KeyError, TypeError, ValueError, IndexError, AttributeError):
        # An absent note and one outside the caller's reach answer alike.
        raise Hold("unverifiable_evidence") from None
    return lines


def relation(actor, listed, lines, reviewer, owner):
    if actor == reviewer:
        return "same_actor"
    # The directory gives current control. A recorded line gives it at the time of writing.
    if listed == owner or owner in lines:
        return "same_owner"
    if not lines or None in lines:
        return "unverified"
    return "separate"


def conclude(policy, route, author, lines):
    """Apply the policy's own route, then let recorded chains only narrow it."""
    principals, reviewer = policy["principals"], route["reviewer"]
    owner = principals[reviewer]["owner"]
    counts = Counter({name: 0 for name in RELATIONS})
    for actor, found in lines.items():
        counts[relation(actor, principals[actor]["owner"], found, reviewer, owner)] += 1

    status, reason = route["status"], route["reason"]
    if status == "human_required":
        pass
    elif counts["same_actor"]:
        status, reason = "ineligible", "same_actor"
    elif counts["same_owner"]:
        status, reason = "ineligible", "common_owner"
    elif status == "ineligible":
        pass
    elif counts["unverified"]:
        status, reason = "hold", "missing_identity_evidence"
    elif status == "reconsider":
        pass
    elif route["human_only"]:
        status, reason = "human_required", "independent_human_proof_required"
    else:
        status, reason = "eligible", "separate_owners"
    role = "held" if route["required_role"] in principals[reviewer]["roles"] else "missing"
    return report(status, reason, identity_trust="credential",
                  caller="verified_delegation" if len(author["chain"]) == 2 else "verified_caller",
                  rule=dict(owner="distinct_from_every_participant", role=role,
                            human_only=route["human_only"]),
                  participants=dict(counts))


class Whole:
    """A session whose every answer is uncut and has the shape the contract gives it."""

    def __init__(self, client):
        self.client = client

    def tool(self, name, arguments):
        body = self.client.tool(name, arguments)
        problems = [CAPITALS.fullmatch(problem) for problem in violations(name, arguments, True, body)]
        require(complete(body) and all(known and STATUS_VAULT.fullmatch(known[1]) for known in problems),
                "unavailable" if name == "status" else "unverifiable_evidence")
        return body


def reviewer_chain(policy, route, author):
    """The live credential must show the proposed reviewer under the directory's owner."""
    actor = route["reviewer"]
    if author["actor"] != actor:
        return report("ineligible", "different_caller")
    owner = policy["principals"][actor]["owner"]
    owners = {actor: owner} if route["kind"] == "ai" else {}
    # As in the reviewer check: a direct caller or one agent acting for its person owner.
    require(author["kind"] == route["kind"] and author["owners"] == owners
            and (author["chain"] == [actor] or
                 (owners and author["chain"] == [owner, actor])), "unverified_owner")


def explain(policy, case, paths, port, organisation):
    aliases = directory(policy)
    require(STATUS_VAULT.fullmatch(policy["vault"]), "invalid_policy")
    require(all(IDENTITY.fullmatch(name) and IDENTITY.fullmatch(row["owner"])
                for name, row in policy["principals"].items()), "invalid_identity")
    route = route_case(policy, case, aliases)
    require(isinstance(paths, dict) and paths.keys() == case["claims"].keys()
            and all(re.fullmatch("[0-9a-f]{12}", key) and note_path(path)
                    for key, path in paths.items()), "invalid_notes")

    token = os.environ.get("EXOGRAPH_TOKEN", "")
    require(TOKEN.fullmatch(token), "missing_credential")
    require(0 < port <= 65535 and valid_name(organisation), "invalid_target")
    host = str(ipaddress.IPv4Address(socket.INADDR_LOOPBACK))
    client = Client("reviewer-independence", Endpoint(host, port, "/mcp", None), token, 5)
    try:
        client.initialize()
        service = Whole(client)
        status = service.tool("status", {"verbosity": "detailed"})
        author = caller(status, organisation, policy["vault"])
        stop = reviewer_chain(policy, route, author)
        if stop:
            return stop
        check_index(status)
        lines = cited(service, policy, case, aliases, paths)
        status = service.tool("status", {"verbosity": "detailed"})
        require(caller(status, organisation, policy["vault"]) == author, "unverified_caller")
        check_index(status)
        return conclude(policy, route, author, lines)
    finally:
        if client.session:
            client.close()


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--trusted-policy", type=Path, required=True)
    parser.add_argument("--case", type=Path, required=True)
    parser.add_argument("--notes", type=Path, required=True,
                        help="every claim's line ID mapped to its vault-relative note path")
    parser.add_argument("--organisation", required=True)
    parser.add_argument("--port", type=int, required=True, help="trusted loopback service port")
    try:
        args = parser.parse_args()
    except Failure:
        parser.print_usage(sys.stderr)
        return 2
    try:
        result = explain(load(args.trusted_policy, "policy"), load(args.case, "case"),
                         load(args.notes, "notes"), args.port, args.organisation)
    except Hold as exc:
        result = report("hold", str(exc))
    except (Failure, OSError, ValueError, KeyError, TypeError, RecursionError):
        result = report("hold", "unavailable")
    print(json.dumps(result, indent=2))
    return int(result["status"] != "eligible")


if __name__ == "__main__":
    raise SystemExit(main())
