#!/usr/bin/env python3
"""Audit authenticated vault access, or compare two private observations offline."""
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "examples/hosted-smoke"))
import smoke  # noqa: E402
from mcp_http import Client, Failure, is_service_refusal  # noqa: E402

VAULT = re.compile(r"org|(?:person|agent|team)/[a-z0-9][A-Za-z0-9-]*")
FIELDS = {"organisation", "chain", "required_reads", "allowed_writes"}
ADAPTERS = ("read-only", "read-write")
SCHEMA = "access-audit/1"
EVIDENCE = ("principal", "chain", "agent", "identity_trust", "vaults", "write_vaults")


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


def valid_policy(policy):
    return (isinstance(policy, dict) and policy.keys() == FIELDS
            and identity(policy["organisation"], policy["chain"])
            and names(policy["required_reads"], VAULT)
            and names(policy["allowed_writes"], VAULT))


def policy_file(path):
    try:
        with open(path, encoding="utf-8") as source:
            policy = json.load(source, object_pairs_hook=unique_fields)
        if valid_policy(policy):
            return policy
    except (OSError, ValueError, RecursionError):
        pass
    raise Failure("configuration", "invalid_policy", "check the policy file")


def compare(report, policy, body):
    """Return the exit code and, only for complete checks, private evidence."""
    warn = report["warnings"].append
    server = body.get("server")
    if (not isinstance(server, dict) or "error" in body or "cut" in body
            or "cut" in server or "config_error" in server):
        warn("incomplete_status")
        return 3, None
    trust = server.get("identity_trust")
    if trust in ("credential", "local"):
        report["identity_trust"] = trust
    principal, chain = server.get("principal"), server.get("chain")
    if (trust != "credential" or not identity(principal, chain)
            or server.get("agent") != chain[-1].split(":")[1]):
        warn("unverified_identity")
        return 3, None
    if principal != policy["organisation"] or chain != policy["chain"]:
        warn("identity_mismatch")
        return 1, None

    reads, writes = server.get("vaults"), server.get("write_vaults")
    reads = set(reads) if names(reads, VAULT) else None
    writes = set(writes) if names(writes, VAULT) else None
    if reads is not None and writes is not None and not writes <= reads:
        warn("inconsistent_reach")
        return 3, None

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
        return 3, None
    code = 1 if report["missing_reads"] or report["unexpected_writes"] else 0
    return code, {k: server[k] for k in EVIDENCE}


def save_observation(report, args, policy, server):
    # Publish only complete private files. Never overwrite a previous review.
    path = args.save_observation
    observation = dict(schema=SCHEMA, id=secrets.token_hex(16), endpoint=args.url,
                       adapter=args.adapter, policy=policy, server=server)
    try:
        fd, temporary = tempfile.mkstemp(dir=Path(path).parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                json.dump(observation, out)
            os.link(temporary, path)
            report["observation_saved"] = True
        finally:
            os.unlink(temporary)
    except OSError:
        if report["observation_saved"]:
            raise Failure("unavailable", "observation_cleanup_failed", "check the private directory") from None
        raise Failure("configuration", "observation_not_saved", "use a new private path") from None


def observation_file(path):
    """Recheck the evidence, never accept a saved summary or a claimed verdict."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, encoding="utf-8") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise ValueError
            obs = json.load(source, object_pairs_hook=unique_fields)
        if (not isinstance(obs, dict)
                or obs.keys() != {"schema", "id", "endpoint", "adapter", "policy", "server"}
                or obs["schema"] != SCHEMA or not isinstance(obs["id"], str)
                or not re.fullmatch("[0-9a-f]{32}", obs["id"])
                or not isinstance(obs["endpoint"], str) or obs["adapter"] not in ADAPTERS
                or not valid_policy(obs["policy"]) or not isinstance(obs["server"], dict)
                or obs["server"].keys() != set(EVIDENCE)):
            raise ValueError
        smoke.endpoint(obs["endpoint"], None)
        report = new_report()
        report["adapter_intent"] = obs["adapter"]
        code, evidence = compare(report, obs["policy"], {"server": obs["server"]})
        if evidence is not None:
            return obs, report, code
    except (OSError, ValueError, RecursionError, Failure):
        pass
    raise Failure("unavailable", "invalid_observation", "check the private observations")


def positions(scope, vaults):
    return [i for i, vault in enumerate(scope, 1) if vault in vaults]


def drift(report, paths):
    report["drift"] = None
    before, _, _ = observation_file(paths[0])
    after, current, code = observation_file(paths[1])
    old, new = before["policy"], after["policy"]
    if before["id"] == after["id"]:
        report["warnings"].append("same_observation")
        return 3
    if before["endpoint"] != after["endpoint"]:
        report["warnings"].append("endpoint_mismatch")
        return 3
    if old["organisation"] != new["organisation"] or old["chain"] != new["chain"]:
        report["warnings"].append("identity_mismatch")
        return 3

    changes = {}
    for field in ("required_reads", "allowed_writes"):
        left, right = old[field], new[field]
        if left == right:
            continue
        common = set(left).intersection(right)
        if [v for v in left if v in common] != [v for v in right if v in common]:
            report["warnings"].append("reordered_scope")
            return 3
        changes[field] = dict(added=positions(right, set(right) - common),
                              removed=positions(left, set(left) - common))
    if before["adapter"] != after["adapter"]:
        changes["adapter_intent"] = True

    # Match actual reach by vault, independently of either policy or list positions.
    earlier, later = before["server"], after["server"]
    reads, writes = set(earlier["vaults"]), set(earlier["write_vaults"])
    gained = set(later["write_vaults"]) - writes
    lost = reads.difference(later["vaults"])
    report.update(current)
    report["drift"] = dict(
        new_writes=len(gained), removed_writes=len(writes.difference(later["write_vaults"])),
        new_writes_outside_policy=len(gained.difference(new["allowed_writes"])),
        new_allowed_writes=positions(new["allowed_writes"], gained),
        new_writable_reads=positions(new["required_reads"], gained),
        lost_required_reads=positions(old["required_reads"], lost),
        lost_current_reads=positions(new["required_reads"], lost),
        added_reads=len(set(later["vaults"]) - reads), removed_reads=len(lost),
        policy_changes=changes,
    )
    return 1 if any(report["drift"].values()) else code


def audit(report):
    parser = smoke.Parser(description=__doc__, allow_abbrev=False, usage=(
        "%(prog)s --policy FILE --adapter MODE --url URL --token REF "
        "[--ca-file FILE] [--save-observation FILE]\n"
        "       %(prog)s --compare BEFORE AFTER"))
    parser.add_argument("--compare", nargs=2, action="append", metavar=("BEFORE", "AFTER"),
                        help="compare two trusted private observations offline")
    parser.add_argument("--save-observation", help="save sensitive evidence to a new private file")
    parser.add_argument("--policy", help="expected access JSON file")
    parser.add_argument("--adapter", choices=ADAPTERS,
                        help="declared adapter intent only")
    parser.add_argument("--url", help="trusted HTTPS MCP endpoint")
    parser.add_argument("--ca-file", help="trusted CA bundle")
    parser.add_argument("--token", help="env:NAME or file:PATH, never the token")
    args = parser.parse_args()
    if args.compare:
        if len(args.compare) != 1 or any(v is not None for k, v in vars(args).items() if k != "compare"):
            parser.error("--compare takes exactly two observations and no live options")
        return drift(report, args.compare[0])
    if None in (args.policy, args.adapter, args.url, args.token):
        parser.error("live audits need a policy, adapter, URL and token reference")
    if args.save_observation is not None:
        report["observation_saved"] = False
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
        code, evidence = compare(report, policy, client.tool("status", {}))
    finally:
        if client.session:
            try:
                client.close()
            except Failure:
                report["warnings"].append("session_cleanup_failed")
                code = 3
    if args.save_observation is not None and code != 3 and evidence is not None:
        save_observation(report, args, policy, evidence)
    return code


def new_report():
    return dict(adapter_intent=None, adapter_enforcement="unverified", identity_trust=None,
                missing_reads=None, writable_reads=None, write_count=None, unexpected_writes=None,
                warnings=[])


def main():
    report = new_report()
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
