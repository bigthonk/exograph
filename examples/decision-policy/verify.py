"""Check eligibility for one pinned proposal over a fresh loopback MCP session."""

import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import sys

# Allow isolated execution (-I). Import only from this trusted checkout.
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "hosted-smoke")]
from evaluate import Hold, check_choice, digest, directory, load, names, require, route_case, valid_name
from mcp_http import Client, Endpoint, Failure, TOKEN
from recheck import recheck
from smoke import IDENTITY, STATUS_VAULT, Parser


def caller(status, organisation, vault):
    server, author = status["server"], status["author"]
    require(all("cut" not in part for part in (status, server, author))
            and "config_error" not in server and server["principal"] == organisation
            and names(server["vaults"]) and vault in server["vaults"], "unavailable")
    chain = server["chain"]
    require(server["identity_trust"] == author["identity_trust"] == "credential"
            and names(chain) and chain and chain == author["chain"]
            and all(IDENTITY.fullmatch(name) for name in chain)
            and all(name.startswith("agent:") for name in chain[1:])
            and author["actor"] == chain[-1]
            and server["agent"] == chain[-1].split(":")[1], "unverified_caller")
    return author


def check_index(status):
    skipped = status["vault"]["skipped"]
    require("cut" not in status["vault"] and "cut" not in skipped
            and skipped["unreadable"] == skipped["oversize"] == 0, "unverifiable_evidence")


def verify(policy, case, decision, expected, port, organisation, history=None):
    aliases = directory(policy)
    require(STATUS_VAULT.fullmatch(policy["vault"]), "invalid_policy")
    require(all(IDENTITY.fullmatch(name) and IDENTITY.fullmatch(row["owner"])
                for name, row in policy["principals"].items()), "invalid_identity")
    require(re.fullmatch("[0-9a-f]{64}", expected), "invalid_pin")

    token = os.environ.get("EXOGRAPH_TOKEN", "")
    require(TOKEN.fullmatch(token), "missing_credential")
    require(0 < port <= 65535 and valid_name(organisation), "invalid_target")
    host = str(ipaddress.IPv4Address(socket.INADDR_LOOPBACK))
    client = Client("decision-policy", Endpoint(host, port, "/mcp", None), token, 5)
    try:
        client.initialize()
        status = client.tool("status", {"verbosity": "detailed"})
        author = caller(status, organisation, policy["vault"])
        result = assess(policy, case, decision, expected, aliases, author)
        if history is None or result["status"] != "eligible":
            return result
        check_index(status)
        result = recheck(client, policy, case, aliases, result, history)
        status = client.tool("status", {"verbosity": "detailed"})
        require(caller(status, organisation, policy["vault"]) == author, "unverified_caller")
        check_index(status)
        return result
    finally:
        if client.session:
            client.close()


def assess(policy, case, decision, expected, aliases, author):
    route = route_case(policy, case, aliases)
    actor = route["reviewer"]
    if author["actor"] != actor:
        return dict(status="ineligible", reason="different_caller")

    owner = policy["principals"][actor]["owner"]
    owners = {actor: owner} if route["kind"] == "ai" else {}
    # Support a direct caller or one agent acting for its person owner.
    # Team ownership and longer chains need more information about control.
    require(author["kind"] == route["kind"] and author["owners"] == owners
            and (author["chain"] == [actor] or
                 (owners and author["chain"] == [owner, actor])), "unverified_owner")

    if route["status"] != "eligible":
        return dict(status=route["status"], reason=route["reason"])
    check_choice(route, decision)
    require(digest(policy, case, decision) == expected, "changed_proposal")
    if route["human_only"]:
        return dict(status="human_required", reason="independent_human_proof_required")
    return dict(status="eligible", identity_trust="credential", proposal=expected,
                reason="verified_delegation" if len(author["chain"]) == 2 else "verified_caller")


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--trusted-policy", type=Path, required=True)
    parser.add_argument("--case", type=Path, required=True)
    parser.add_argument("--decision", type=Path, required=True)
    parser.add_argument("--expected", required=True, help="independently pinned proposal digest")
    parser.add_argument("--recheck", type=Path, help="protected prior assessment and claim locations")
    parser.add_argument("--organisation", required=True)
    parser.add_argument("--port", type=int, required=True, help="trusted loopback service port")
    try:
        args = parser.parse_args()
    except Failure:
        parser.print_usage(sys.stderr)
        return 2
    try:
        result = verify(load(args.trusted_policy, "policy"), load(args.case, "case"),
                        load(args.decision, "decision"), args.expected, args.port, args.organisation,
                        load(args.recheck, "history") if args.recheck else None)
    except Hold as exc:
        result = dict(status="hold", reason=str(exc))
    except (Failure, OSError, ValueError, KeyError, TypeError, RecursionError):
        result = dict(status="hold", reason="unavailable")
    print(json.dumps(result, sort_keys=True))
    return int(result["status"] not in ("eligible", "current"))


if __name__ == "__main__":
    raise SystemExit(main())
