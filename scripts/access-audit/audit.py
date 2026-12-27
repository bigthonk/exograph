#!/usr/bin/env python3
"""Compare one worker's expected vault access with its authenticated MCP status."""
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples/hosted-smoke"))
import smoke  # noqa: E402
from mcp_http import Client, Failure, is_service_refusal  # noqa: E402

VAULT = re.compile(r"org|(?:person|agent|team)/[a-z0-9][A-Za-z0-9-]*")
FIELDS = {"organisation", "chain", "required_reads", "allowed_writes"}


def names(items, pattern):
    return (isinstance(items, list)
            and all(isinstance(item, str) and pattern.fullmatch(item) for item in items)
            and len(items) == len(set(items)))


def identity(organisation, chain):
    return (isinstance(organisation, str) and organisation.strip() and "\n" not in organisation
            and names(chain, smoke.IDENTITY) and chain
            and all(actor.startswith("agent:") for actor in chain[1:]))


def unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def policy_file(path):
    try:
        with open(path, encoding="utf-8") as source:
            policy = json.load(source, object_pairs_hook=unique_fields)
        if (isinstance(policy, dict) and policy.keys() == FIELDS
                and identity(policy["organisation"], policy["chain"])
                and names(policy["required_reads"], VAULT)
                and names(policy["allowed_writes"], VAULT)):
            return policy
    except (OSError, ValueError, RecursionError):
        pass
    raise Failure("configuration", "invalid_policy", "check the policy file")


def compare(report, policy, body):
    """Return the exit code. Never copy server text, even on an error."""
    warn = report["warnings"].append
    server = body.get("server")
    if (not isinstance(server, dict) or "error" in body or "cut" in body
            or "cut" in server or "config_error" in server):
        warn("incomplete_status")
        return 3
    trust = server.get("identity_trust")
    if trust in ("credential", "local"):
        report["identity_trust"] = trust
    principal, chain = server.get("principal"), server.get("chain")
    if trust != "credential" or not identity(principal, chain):
        warn("unverified_identity")
        return 3
    if principal != policy["organisation"] or chain != policy["chain"]:
        warn("identity_mismatch")
        return 1

    reads, writes = server.get("vaults"), server.get("write_vaults")
    reads = set(reads) if names(reads, VAULT) else None
    writes = set(writes) if names(writes, VAULT) else None
    if reads is not None and writes is not None and not writes <= reads:
        warn("inconsistent_reach")
        return 3

    required = policy["required_reads"]
    if reads is None:
        warn("unverified_reads")
    else:
        report["missing_reads"] = [i for i, vault in enumerate(required, 1) if vault not in reads]
        if report["missing_reads"]:
            warn("missing_read_access")
    if writes is None:
        warn("unverified_writes")
    else:
        report["write_count"] = len(writes)
        report["writable_reads"] = [i for i, vault in enumerate(required, 1) if vault in writes]
        report["unexpected_writes"] = len(writes.difference(policy["allowed_writes"]))
        if report["unexpected_writes"]:
            warn("unexpected_write_access")
        if writes and report["adapter_intent"] == "read-only":
            warn("credential_writable_despite_adapter_intent")
    if reads is None or writes is None:
        return 3
    return 1 if report["missing_reads"] or report["unexpected_writes"] else 0


def audit(report):
    parser = smoke.Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--policy", required=True, help="expected access JSON file")
    parser.add_argument("--adapter", required=True, choices=("read-only", "read-write"),
                        help="declared adapter intent only")
    parser.add_argument("--url", required=True, help="trusted HTTPS MCP endpoint")
    parser.add_argument("--ca-file", help="trusted CA bundle")
    parser.add_argument("--token", required=True, help="env:NAME or file:PATH, never the token")
    args = parser.parse_args()
    report["adapter_intent"] = args.adapter
    policy = policy_file(args.policy)
    endpoint = smoke.endpoint(args.url, args.ca_file)
    token = smoke.token(args.token, "--token")
    # Same preflight as hosted-smoke. Never forward a credential on a redirect.
    with endpoint.post(smoke.PING, 10) as answer:
        if not is_service_refusal(answer):
            report["warnings"].append("unauthenticated_check_failed")
            return 3
    client = Client("access-audit", endpoint, token, 10)
    try:
        client.initialize()
        code = compare(report, policy, client.tool("status", {}))
    finally:
        if client.session:
            try:
                client.close()
            except Failure:
                report["warnings"].append("session_cleanup_failed")
                code = 3
    return code


def main():
    report = dict(adapter_intent=None, adapter_enforcement="unverified", identity_trust=None,
                  missing_reads=None, writable_reads=None, write_count=None, unexpected_writes=None,
                  warnings=[])
    try:
        code = audit(report)
    except KeyboardInterrupt:
        report["warnings"].append("interrupted")
        code = 3
    except Failure as error:
        report["warnings"].append(error.reason)
        code = 2 if error.kind == "configuration" else 3
    except Exception:
        # A traceback could expose paths, input or service data.
        report["warnings"].append("audit_failed")
        code = 3
    report["result"] = ("match", "mismatch", "invalid_input", "unverified")[code]
    print(json.dumps(report))
    return code


if __name__ == "__main__":
    sys.exit(main())
