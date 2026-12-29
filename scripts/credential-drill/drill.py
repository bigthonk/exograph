#!/usr/bin/env python3
"""Operator-invoked rehearsal for rotating one hosted Exograph client credential
without interrupting peer clients.

    python3 scripts/credential-drill/drill.py [--binary PATH] [--expires 1h]

Always runs on a fresh disposable root and a loopback server with isolated HOME.
Never acts on a real service and never prints tokens or private canaries.

Exit codes:
    0   pass (all checks verified)
    1   fail (confirmed negative result)
    2   invalid_arguments
    3   inconclusive (missing, incomplete, or unavailable data)
    130 interrupted by signal

Python 3.9+ standard library only.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
import re
import secrets
import shutil
import signal
import sys
import time

from mcp_client import (
    ANY_TOKEN_RE,
    PROTOCOLS,
    DisposableRoot,
    DrillFailure,
    McpClient,
    ToolCallError,
    check_complete_body,
    dig,
    expires_in_seconds,
    parse_rfc3339,
    parse_tool_result,
)

SCHEMA = "exograph-credential-drill/1"

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_USAGE = 2
EXIT_INCONCLUSIVE = 3
EXIT_INTERRUPTED = 130

TEAM_VAULT = "team/engineering"
PRIVATE_VAULT = "person/dana"
ORG_VAULT = "org"

BUILDER_CHAIN = ["person:dana", "agent:builder"]
BUILDER_OWNERS = {"agent:builder": "team:engineering"}
BUILDER_VAULTS = frozenset({ORG_VAULT, TEAM_VAULT})

REVIEWER_CHAIN = ["person:dana", "agent:reviewer"]
REVIEWER_OWNERS = {"agent:reviewer": "team:engineering"}
REVIEWER_VAULTS = frozenset({ORG_VAULT, TEAM_VAULT})

SEED_OWNER_CHAIN = ["person:dana"]

# Negative results on the reviewer's own session that mean the rotation interrupted it.
REVIEWER_INTERRUPT_REASONS = ("token_refused", "session_not_found", "forbidden", "tool_refused")
CLEANUP_FAILURE_REASONS = ("cleanup_incomplete", "server_nonzero_exit")

WRITE_TIMEOUT_MIN_S = 40.0
MIN_REMAINING_BEFORE_REVOKE_S = 5
# Bound digit count (3650d = 315,360,000s, 9 digits) so huge inputs never hit int() digit limits.
DURATION_RE = re.compile(r"^([1-9][0-9]{0,9})([smhd])$")
DURATION_SCALES = {"s": 1, "m": 60, "h": 3600, "d": 86400}
MIN_EXPIRES_S = 30
MAX_EXPIRES_S = 3650 * 86400
VERSION_RE = re.compile(r"^\d{1,5}\.\d{1,5}\.\d{1,5}(-[a-z0-9.]{1,20})?$")
LINE_ID_RE = re.compile(r"^[0-9a-f]{12}$")
CHECKSUM_RE = re.compile(r"^sha256:[0-9a-f]{64}$")

INTERRUPTS = tuple(
    sig for sig in (signal.SIGINT, signal.SIGTERM, getattr(signal, "SIGHUP", None))
    if sig is not None
)

SYNTHETIC_CONFIG = """schema = 2
organisation = "drill"

[people.dana]
teams = ["engineering"]

[people.omar]

[agents.builder]
owner = "team:engineering"
teams = ["engineering"]
ceiling = ["org", "team"]

[agents.reviewer]
owner = "team:engineering"
teams = ["engineering"]
ceiling = ["org", "team"]
"""

PHASES = (
    ("setup", ()),
    ("baseline", ("setup",)),
    ("issue_replacement", ("baseline",)),
    ("verify_replacement", ("issue_replacement",)),
    ("cross_client_lookup", ("verify_replacement",)),
    ("revoke_previous", ("cross_client_lookup",)),
    ("verify_post_revocation", ("revoke_previous",)),
)


class SafeParser(argparse.ArgumentParser):
    """Never echo arbitrary argument values that could accidentally contain a token."""

    def error(self, message):
        opt = re.match(r"argument (--[a-z-]+)", message)
        suffix = ": " + opt.group(1) if opt else ""
        raise DrillFailure("negative", "configuration", "usage",
                           "invalid command-line arguments%s; see --help" % suffix)


def parse_duration_seconds(text):
    match = DURATION_RE.fullmatch(text.strip() if isinstance(text, str) else "")
    if not match:
        return None
    return int(match.group(1)) * DURATION_SCALES[match.group(2)]


def resolve_binary(explicit):
    """Find the exograph binary without assuming ~/.local/bin is on PATH."""
    chosen = explicit or os.environ.get("EXOGRAPH")
    if chosen:
        found = shutil.which(chosen) if os.sep not in chosen else (
            chosen if os.path.isfile(chosen) and os.access(chosen, os.X_OK) else None
        )
        if not found:
            source = "--binary" if explicit else "EXOGRAPH"
            raise DrillFailure("missing_data", "configuration", "no_binary",
                               "%s does not point to an executable exograph binary" % source)
        return os.path.abspath(found)

    candidates = []
    on_path = shutil.which("exograph")
    if on_path:
        candidates.append(on_path)
    home = os.environ.get("HOME")
    if home:
        candidates.append(os.path.join(home, ".local", "bin", "exograph"))
    repo_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    candidates.append(os.path.join(repo_root, "rattle", "rust", "target", "release", "exograph"))
    candidates.append(os.path.join(repo_root, "rattle", "rust", "target", "debug", "exograph"))

    for path in candidates:
        resolved = shutil.which(path) if os.sep not in path else path
        if resolved and os.path.isfile(resolved) and os.access(resolved, os.X_OK):
            return os.path.abspath(resolved)
    raise DrillFailure("missing_data", "configuration", "no_binary",
                       "no executable exograph binary found; pass --binary or add exograph to PATH")


def parse_args(argv):
    parser = SafeParser(
        description="Rehearse rotating one hosted Exograph client credential on a disposable root.",
        allow_abbrev=False,
    )
    parser.add_argument("--binary", help="path to the exograph binary (default: $EXOGRAPH, PATH, ~/.local/bin/exograph, or local build)")
    parser.add_argument("--expires", default="1h",
                        help="short-lived credential duration such as 5m, 1h, 24h (default: 1h)")
    parser.add_argument("--timeout", type=float, default=10.0,
                        help="per-request timeout in seconds, up to 300 (writes use at least 40s; default: 10)")
    parser.add_argument("--index-wait", type=float, default=30.0,
                        help="max seconds to wait per indexed lookup, up to 300 (default: 30)")
    options = parser.parse_args(argv)

    seconds = parse_duration_seconds(options.expires)
    if seconds is None or seconds < MIN_EXPIRES_S or seconds > MAX_EXPIRES_S:
        raise DrillFailure("negative", "configuration", "invalid_expires",
                           "--expires must be a positive duration like 5m, 1h or 24h (between 30s and 3650d)")
    for name in ("timeout", "index_wait"):
        value = getattr(options, name)
        if not (math.isfinite(value) and 0 < value <= 300.0):
            raise DrillFailure("negative", "configuration", "invalid_" + name,
                               "--%s must be a finite number of seconds between 0 and 300"
                               % name.replace("_", "-"))
    return options


def _string_list(value):
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        return None
    return list(value)


def _check_status_health(body, client_role):
    """Verify status is complete and has no config_error or skipped files."""
    check_complete_body(body, client_role)
    server = body.get("server")
    if not isinstance(server, dict):
        raise DrillFailure("missing_data", "wrong_answer", "missing_server_status",
                           "status response omitted server metadata", client=client_role)
    if server.get("config_error"):
        raise DrillFailure("missing_data", "missing_data", "config_error",
                           "server reported config_error; config on disk is not in force",
                           client=client_role)
    skipped = dig(body, "vault", "skipped")
    if not isinstance(skipped, dict):
        raise DrillFailure("missing_data", "wrong_answer", "missing_vault_status",
                           "status response omitted vault.skipped counters", client=client_role)
    oversize = skipped.get("oversize")
    unreadable = skipped.get("unreadable")
    if type(oversize) is not int or type(unreadable) is not int:
        raise DrillFailure("missing_data", "wrong_answer", "missing_vault_status",
                           "status response had non-integer vault.skipped counters",
                           client=client_role)
    if oversize > 0 or unreadable > 0:
        raise DrillFailure("missing_data", "missing_data", "skipped_vault_files",
                           "server reported skipped vault files; cannot trust absence checks",
                           client=client_role, oversize=oversize, unreadable=unreadable)
    return server


def _verify_identity_and_owner(body, expected_chain, expected_owners, expected_vaults,
                               expected_write_vaults, client_role, forbidden_vaults=(),
                               expected_version=None):
    """Verify server identity, version, author owner, and vault access boundaries from detailed status."""
    server = _check_status_health(body, client_role)
    version = server.get("version")
    if not isinstance(version, str) or not VERSION_RE.fullmatch(version):
        raise DrillFailure("missing_data", "wrong_answer", "missing_server_version",
                           "authenticated status omitted a recognised server.version",
                           client=client_role)
    if expected_version is not None and version != expected_version:
        raise DrillFailure("missing_data", "wrong_answer", "inconsistent_server_version",
                           "authenticated status reported a different server.version across sessions",
                           client=client_role)
    trust = server.get("identity_trust")
    if not isinstance(trust, str) or not trust:
        raise DrillFailure("missing_data", "wrong_answer", "missing_identity_trust",
                           "status did not include server.identity_trust", client=client_role)
    if trust != "credential":
        raise DrillFailure("negative", "identity", "identity_not_credential",
                           "status did not report identity_trust=credential", client=client_role)
    chain = _string_list(server.get("chain"))
    if chain is None:
        raise DrillFailure("missing_data", "wrong_answer", "missing_chain",
                           "status did not include server.chain", client=client_role)
    if chain != expected_chain:
        raise DrillFailure("negative", "identity", "wrong_identity",
                           "credential authenticated as a different identity chain than expected",
                           client=client_role)

    author = body.get("author")
    if not isinstance(author, dict):
        raise DrillFailure("missing_data", "wrong_answer", "missing_author_metadata",
                           "detailed status did not include author metadata", client=client_role)
    author_trust = author.get("identity_trust")
    if not isinstance(author_trust, str) or not author_trust:
        raise DrillFailure("missing_data", "wrong_answer", "missing_identity_trust",
                           "author metadata did not include identity_trust", client=client_role)
    if author_trust != "credential":
        raise DrillFailure("negative", "identity", "identity_not_credential",
                           "author metadata did not report identity_trust=credential",
                           client=client_role)
    author_actor = author.get("actor")
    author_chain = _string_list(author.get("chain"))
    if not isinstance(author_actor, str) or author_chain is None:
        raise DrillFailure("missing_data", "wrong_answer", "missing_author_metadata",
                           "author metadata omitted actor or chain", client=client_role)
    if author_actor != expected_chain[-1] or author_chain != expected_chain:
        raise DrillFailure("negative", "identity", "wrong_identity",
                           "author metadata chain or actor did not match expected identity",
                           client=client_role)
    owners = author.get("owners")
    if not isinstance(owners, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in owners.items()
    ):
        raise DrillFailure("missing_data", "wrong_answer", "missing_owner_metadata",
                           "detailed status did not include author.owners map", client=client_role)
    if owners != expected_owners:
        raise DrillFailure("negative", "identity", "wrong_owner",
                           "agent owner did not match the expected team owner",
                           client=client_role)

    vaults = _string_list(server.get("vaults"))
    write_vaults = _string_list(server.get("write_vaults"))
    if vaults is None or write_vaults is None:
        raise DrillFailure("missing_data", "wrong_answer", "missing_vault_scope",
                           "status did not include vaults and write_vaults lists",
                           client=client_role)
    vault_set, write_set = set(vaults), set(write_vaults)
    for forbidden in forbidden_vaults:
        if forbidden in vault_set or forbidden in write_set:
            raise DrillFailure("negative", "boundary", "boundary_breach",
                               "credential unexpectedly gained access to a private vault",
                               client=client_role)
    if any(v.startswith("person/") for v in (vault_set | write_set) - expected_vaults - expected_write_vaults):
        raise DrillFailure("negative", "boundary", "boundary_breach",
                           "credential unexpectedly gained access to a person vault outside its ceiling",
                           client=client_role)
    if vault_set != expected_vaults or write_set != expected_write_vaults:
        raise DrillFailure("negative", "permission", "wrong_vault_scope",
                           "credential vault visibility did not match expected team boundaries",
                           client=client_role)

    return version


def _verify_author_record(author, expected_chain, expected_owners, client_role):
    if not isinstance(author, dict):
        raise DrillFailure("missing_data", "wrong_answer", "missing_author_metadata",
                           "observation answer omitted author metadata", client=client_role)
    trust = author.get("identity_trust")
    if not isinstance(trust, str) or not trust:
        raise DrillFailure("missing_data", "wrong_answer", "missing_identity_trust",
                           "observation author omitted identity_trust", client=client_role)
    if trust != "credential":
        raise DrillFailure("negative", "identity", "identity_not_credential",
                           "observation author did not report identity_trust=credential",
                           client=client_role)
    actor = author.get("actor")
    chain = _string_list(author.get("chain"))
    if not isinstance(actor, str) or chain is None:
        raise DrillFailure("missing_data", "wrong_answer", "missing_author_metadata",
                           "observation author omitted actor or chain", client=client_role)
    if actor != expected_chain[-1] or chain != expected_chain:
        raise DrillFailure("negative", "identity", "wrong_identity",
                           "observation author chain did not match expected caller",
                           client=client_role)
    owners = author.get("owners")
    if not isinstance(owners, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in owners.items()
    ):
        raise DrillFailure("missing_data", "wrong_answer", "missing_owner_metadata",
                           "observation author omitted owners map", client=client_role)
    if owners != expected_owners:
        raise DrillFailure("negative", "identity", "wrong_owner",
                           "observation author owner did not match expected owner",
                           client=client_role)


def _extract_line_id_hash(note_text, marker):
    return [
        hashlib.sha256(line[2:].rstrip().encode("utf-8")).hexdigest()[:12]
        for line in note_text.splitlines()
        if line.startswith("- ") and marker in line
    ]


def cleanup_remediation(cleanup):
    """Recovery steps for each cleanup check that failed; empty when cleanup was complete."""
    if not isinstance(cleanup, dict):
        return []
    steps = []
    server_stopped = cleanup.get("server_stopped") is not False
    temp_removed = cleanup.get("temp_removed") is not False
    removed = cleanup.get("token_files_removed")
    total = cleanup.get("token_files_total")
    if type(removed) is int and type(total) is int and removed < total:
        named = ", ".join(
            "%s (inode %s)" % (item.get("file"), item.get("inode"))
            for item in cleanup.get("token_files_retained") or [] if isinstance(item, dict)
        ) or "not identified"
        steps.append(
            "%d of %d private token files could not be confirmed shredded and removed: %s. Another hard link "
            "to such a file may still hold its token. Search the filesystem that held the drill's temporary "
            "directory for each inode (`find <mount> -xdev -inum <inode>`) and delete every match without "
            "printing its contents." % (total - removed, total, named)
        )
        if server_stopped and temp_removed:
            steps.append(
                "The retained tokens belonged only to the disposable root, which was removed after its server "
                "stopped, so they no longer open anything; still treat them as exposed and never reuse them."
            )
        else:
            steps.append(
                "Until the disposable server is stopped and its root is removed (see the other cleanup steps), "
                "a retained token can still authenticate against that server; finish those steps first."
            )
    if not server_stopped:
        steps.append(
            "The disposable loopback server (pid %s) did not stop. Confirm that this pid is still the drill's "
            "`exograph serve` on its temporary root, then stop it with `kill <pid>`; signal no other process."
            % cleanup.get("server_pid", "unknown")
        )
    if not temp_removed:
        steps.append(
            "The temporary workspace `%s` was not removed. Once the server has stopped, delete it with "
            "`rm -rf -- <path>`; it holds the disposable root and may still hold token files."
            % cleanup.get("temp_path", "<path>")
        )
    exit_code = cleanup.get("server_exit_code")
    if exit_code not in (None, 0):
        steps.append(
            "The disposable loopback server exited with status %s instead of 0. Do not rely on this run; "
            "check that the binary is the intended release before repeating the drill." % exit_code
        )
    return steps


def build_recovery(failed_phase, failure, credentials, previous_retired, interrupted=False,
                   final_refresh_ok=False, final_old_session_ok=False, cleanup=None):
    """Build explicit, continuity-preserving operator recovery steps tailored to a failure."""
    expiry_summary = {}
    now = datetime.now(timezone.utc)
    for role, rec in sorted(credentials.items()):
        expiry_summary[role] = {
            "id": rec.get("id"),
            "state": rec.get("state") or "unknown",
            "expires": rec.get("expires"),
            "expires_in_seconds": expires_in_seconds(rec.get("expires"), now=now),
        }

    if failure is None and not interrupted and previous_retired is True:
        return {
            "needed": False,
            "previous_credential_retired": True,
            "service_impact": "none; replacement verified and previous credential retired cleanly",
            "credentials_expiry": expiry_summary,
            "steps": [],
        }

    old_rec = credentials.get("builder_old") or {}
    new_rec = credentials.get("builder_new") or {}
    rev_rec = credentials.get("reviewer") or {}
    old_id = old_rec.get("id") or "<old_id>"
    new_id = new_rec.get("id") or "<new_id>"
    rev_id = rev_rec.get("id") or "<reviewer_id>"
    old_state = old_rec.get("state") or "unknown"
    old_exp = old_rec.get("expires") or "unknown"
    old_remaining = expires_in_seconds(old_rec.get("expires"), now=now)
    # Require BOTH a fresh final credential listing AND a final authenticated check of the
    # previous session before claiming the previous credential remained active in the rehearsal.
    old_confirmed_live = (
        final_refresh_ok
        and final_old_session_ok
        and old_state == "live"
        and old_rec.get("revoked") is None
        and old_remaining is not None
        and old_remaining > 0
    )
    new_exp = new_rec.get("expires") or "unknown"
    reason = failure.reason if failure is not None else "signal"
    outcome_class = failure.outcome_class if failure is not None else "missing_data"
    kind = failure.kind if failure is not None else "interrupted"

    other_ids = {rec.get("id") for r, rec in credentials.items() if r != "builder_new" and rec.get("id")}
    distinct_replacement = (
        bool(new_rec.get("id"))
        and new_rec.get("id") not in other_ids
        and reason != "duplicate_credential_id"
    )

    cleanup_steps = cleanup_remediation(cleanup)
    steps = []
    if kind == "secret_leak":
        impact = "security failure (%s): secret material appeared in CLI or credential output" % reason
        steps.extend([
            "Stop using the affected binary or wrapper immediately; do not run credential rotation on a real service until the secret leak is fixed.",
            "Audit local logs and terminals for exposure, and rotate/revoke any real credential that may have been exposed.",
            "Re-run `python3 scripts/credential-drill/drill.py` and confirm `verdict` is `pass`.",
        ])
    elif failed_phase == "cleanup" and reason in CLEANUP_FAILURE_REASONS:
        impact = (
            "every rehearsal check before cleanup passed (previous credential retired: %s), but cleanup of "
            "the disposable workspace did not complete (%s)" % (previous_retired, reason)
        )
        steps.append(
            "After the cleanup steps below, re-run `python3 scripts/credential-drill/drill.py` and confirm "
            "`verdict` is `pass` before rotating a real client."
        )
    elif not old_rec.get("id") and previous_retired is False:
        impact = "drill stopped during %s before issuing the target credential (%s); nothing was retired" % (
            failed_phase or "setup", reason,
        )
        if reason == "no_binary":
            steps.append(
                "Install the release exograph binary or pass `--binary /path/to/exograph` "
                "(non-login shells may not include `~/.local/bin` on PATH)."
            )
        else:
            steps.append(
                "Resolve the setup failure (%s) on the local host before rehearsing credential rotation." % reason
            )
        steps.append("Do not revoke any credential on a real service until the disposable drill passes.")
        steps.append("Re-run `python3 scripts/credential-drill/drill.py` and confirm `verdict` is `pass`.")
    elif previous_retired is False and not old_confirmed_live:
        impact = (
            "disposable rehearsal previous credential (%s) is not confirmed live (state=%s, expires=%s, "
            "final_refresh_ok=%s, final_session_ok=%s); do not retire any replacement until active continuity is confirmed"
            % (old_id, old_state, old_exp, final_refresh_ok, final_old_session_ok)
        )
        steps.extend([
            "Run `exograph credential list --root <root>` and authenticated MCP `status` on the real host to confirm which credentials are live and working before revoking anything.",
            "Do NOT revoke a replacement credential while the previous credential's live continuity is unconfirmed (state `%s`, expires %s), as the replacement may be the only working credential."
            % (old_state, old_exp),
            "If no verified live credential remains for the client, issue a fresh replacement with `--expires`, verify authenticated MCP `status` and cross-client lookup, and only then retire old credentials.",
            "Re-run `python3 scripts/credential-drill/drill.py` until verdict is `pass` before rotating a real client.",
        ])
    elif previous_retired is False:
        impact = (
            "disposable rehearsal previous credential (%s, expires %s) was NOT revoked and passed its final authenticated check"
            % (old_id, old_exp)
        )
        steps.append(
            "On a real host, leave the current active credential in place (disposable drill ID %s, expires %s); "
            "do not run `exograph credential revoke` on it yet." % (old_id, old_exp)
        )
        if distinct_replacement:
            steps.append(
                "If a real replacement was already issued, FIRST verify on the real host (`exograph credential list --root <root>` "
                "and authenticated MCP `status`) that the previous credential still authenticates, and ONLY THEN retire the unverified "
                "replacement ID (disposable drill ID %s, expires %s): `exograph credential revoke --root <root> <replacement_id>`."
                % (new_id, new_exp)
            )
        elif reason == "duplicate_credential_id":
            steps.append(
                "Do not revoke any credential while an ID collision is unresolved; inspect `exograph credential list --root <root>` "
                "and verify the binary release before issuing credentials."
            )
        if reason == "replacement_refused":
            steps.append(
                "Inspect `exograph credential list --root <root>` for unexpected revocation or expiry, "
                "verify host clock sync, and confirm the client sends `Authorization: Bearer <token>` from a 0600 file."
            )
        elif reason in ("wrong_owner", "wrong_identity"):
            steps.append(
                "Verify `[agents.<name>] owner = ...` in `<root>/exograph.toml` and confirm the `--as` and `--for` "
                "flags passed to `exograph credential issue` match the intended chain and owner."
            )
        elif reason in ("boundary_breach", "wrong_vault_scope", "session_not_bound"):
            steps.append(
                "Audit `[agents.<name>]` `teams` and `ceiling` in `<root>/exograph.toml` so private `person/*` vaults "
                "stay excluded, and confirm the binary version matches the release build."
            )
        elif outcome_class == "missing_data":
            steps.append(
                "Do not treat missing or incomplete data (%s) as a pass or revocation clearance; "
                "check server health, `status` vault.skipped counters, and index readiness before retrying."
                % reason
            )
        else:
            steps.append(
                "Fix the underlying error (%s) in the host configuration or client setup before retrying." % reason
            )
        steps.append(
            "Re-run `python3 scripts/credential-drill/drill.py` until verdict is `pass` before rotating a real client."
        )
    elif previous_retired is True:
        impact = (
            "disposable rehearsal previous credential (%s) was revoked, but post-revocation verification failed (%s)"
            % (old_id, reason)
        )
        if reason in ("old_session_still_open", "old_token_still_accepted", "revocation_not_recorded", "contradictory_final_state"):
            steps.extend([
                "Run `exograph credential list --root <root>` to confirm the retired ID (disposable drill ID %s) is recorded as `revoked` on the exact root served by the running server." % old_id,
                "Verify the running `exograph serve --http` process uses that same `--root` and that no reverse proxy caches authenticated `/mcp` responses.",
                "If the credential is revoked on disk while an open session still succeeds, stop `exograph serve --http` with SIGTERM, restart it, and verify the old token returns HTTP 401.",
                "Keep the verified replacement (disposable drill ID %s, expires %s) active only after confirming the old session is rejected." % (new_id, new_exp),
            ])
        elif reason in ("reviewer_interrupted", "shared_session_id"):
            steps.extend([
                "Run `exograph credential list --root <root>` to confirm peer credential (disposable drill ID %s) is still `live` and was not revoked by mistake." % rev_id,
                "Inspect `<root>/exograph.toml` for accidental edits to the peer's team membership or agent owner.",
                "Do not revoke other clients; if a peer credential was accidentally revoked or expired, issue a fresh replacement for that peer only and verify its `status`.",
            ])
        else:
            steps.extend([
                "Run `exograph credential list --root <root>` and confirm the retired ID is `revoked` while replacement and peer credentials remain `live`.",
                "Verify authenticated MCP `status` for both replacement and peer clients before sending fresh handoffs.",
            ])
    elif reason == "contradictory_final_state":
        impact = (
            "revocation of the disposable rehearsal previous credential (%s) was confirmed earlier, but the "
            "final credential listing showed it as %s: the rehearsal gives no assurance that it was retired"
            % (old_id, old_state)
        )
        steps.extend([
            "Do not treat the previous credential as retired. Run `exograph credential list --root <root>` on the exact root served by the running server and read its state there.",
            "Verify the running `exograph serve --http` process uses that same `--root`, and that the old token and any still-open session of it return HTTP 401.",
            "Keep the replacement active and re-run `python3 scripts/credential-drill/drill.py` until verdict is `pass` before rotating a real client.",
        ])
    else:
        impact = "drill aborted during %s (%s); revocation state is unknown" % (failed_phase or "setup", reason)
        steps.extend([
            "Inspect `exograph credential list --root <root>` on the host before taking any destructive action.",
            "Do not revoke any active production credential while the drill verdict is inconclusive.",
            "Resolve the failure (%s) and re-run `python3 scripts/credential-drill/drill.py`." % reason,
        ])

    # Whatever else failed, every cleanup check that failed gets its own remediation.
    steps.extend(cleanup_steps)

    return {
        "needed": True,
        "previous_credential_retired": previous_retired,
        "service_impact": impact,
        "credentials_expiry": expiry_summary,
        "steps": steps,
    }


class CredentialDrill:
    """Orchestrates the disposable-root credential rotation rehearsal."""

    def __init__(self, options, config_toml=SYNTHETIC_CONFIG):
        self.options = options
        self.config_toml = config_toml
        self.run_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()).lower() + "-" + secrets.token_hex(4)
        self.handoff_note = "handoffs/rotation-%s.md" % self.run_id
        self.private_note = "notes/private.md"
        self.absent_note = "notes/absent-%s.md" % self.run_id

        self.pre_marker = "pre-rotation-" + secrets.token_hex(6)
        self.post_marker = "post-rotation-" + secrets.token_hex(6)
        self.reviewer_reply_marker = "reviewer-reply-" + secrets.token_hex(6)
        self.post_revoke_marker = "post-revoke-" + secrets.token_hex(6)
        self.private_canary = "private-canary-" + secrets.token_hex(12)

        self.root = None
        self.endpoint = None
        self.credentials = {}
        self.token_files = {}
        self.clients = {}
        self.server_version = None

        self.pre_line_id = None
        self.post_line_id = None
        self.reviewer_reply_line_id = None
        self.post_revoke_line_id = None
        self.latest_checksum = None
        self.reviewer_session_id = None

        self.old_credential_revoked = False
        self.revocation_contradicted = False
        self.final_old_session_ok = False
        self.final_refresh_succeeded = False
        self.current_phase = None
        self.phases = []
        self.first_failure = None
        self.first_failed_phase = None
        self.security_failure = None
        self.security_failed_phase = None
        self.interrupted = False
        self.cleanup_evidence = None

    def run(self):
        try:
            for name, needs in PHASES:
                self.current_phase = name
                self._run_phase(name, needs)
        except KeyboardInterrupt:
            self.interrupted = True
            if self.first_failure is None:
                self.first_failure = DrillFailure("missing_data", "interrupted", "signal",
                                                  "interrupted by signal")
                self.first_failed_phase = self.current_phase or "between_phases"
        finally:
            prev_handlers = {}
            for sig in INTERRUPTS:
                try:
                    prev_handlers[sig] = signal.signal(sig, signal.SIG_IGN)
                except (OSError, ValueError):
                    pass
            try:
                self._run_cleanup()
            finally:
                for sig, handler in prev_handlers.items():
                    try:
                        signal.signal(sig, handler)
                    except (OSError, ValueError):
                        pass
        return self.build_report()

    def _run_phase(self, name, needs):
        passed = {entry["phase"] for entry in self.phases if entry["status"] == "pass"}
        entry = {"phase": name, "status": "not_run", "outcome_class": "not_run"}
        self.phases.append(entry)
        if not passed.issuperset(needs):
            self._log_phase(entry)
            return

        start = time.monotonic()
        try:
            evidence = getattr(self, "phase_" + name)()
            entry["status"] = "pass"
            entry["outcome_class"] = "verified"
            entry["evidence"] = evidence
        except KeyboardInterrupt:
            failure = DrillFailure("missing_data", "interrupted", "signal", "interrupted by signal")
            self._record_failure(entry, name, failure)
            raise
        except DrillFailure as failure:
            self._record_failure(entry, name, failure)
        except Exception as exc:
            failure = DrillFailure("missing_data", "internal", "unexpected_" + type(exc).__name__,
                                   "unexpected internal error during " + name)
            self._record_failure(entry, name, failure)
        finally:
            entry["ms"] = round((time.monotonic() - start) * 1000)
        self._log_phase(entry)

    def _record_failure(self, entry, phase_name, failure):
        entry["status"] = "fail" if failure.outcome_class == "negative" else "inconclusive"
        entry["outcome_class"] = failure.outcome_class
        entry["failure"] = failure.to_dict()
        if self.first_failure is None:
            self.first_failure = failure
            self.first_failed_phase = phase_name
        # Never let a later confirmed security failure (e.g. cleanup secret leak) be
        # downgraded to an inconclusive verdict by an earlier missing-data failure.
        if failure.outcome_class == "negative" and (
            failure.kind in ("secret_leak", "boundary") or self.first_failure.outcome_class == "missing_data"
        ):
            if self.security_failure is None or failure.kind == "secret_leak":
                self.security_failure = failure
                self.security_failed_phase = phase_name

    def _log_phase(self, entry):
        suffix = ""
        if "failure" in entry:
            f = entry["failure"]
            suffix = ": %s (%s): %s" % (f["outcome_class"], f["reason"], f["detail"])
        line = "%-13s %s%s" % (entry["status"], entry["phase"], suffix)
        self._emit_stderr(line)

    def _emit_stderr(self, line):
        if self._contains_secret(line):
            line = "[redacted: output guard triggered]"
        print(line, file=sys.stderr, flush=True)

    def _contains_secret(self, text):
        if not text:
            return False
        if ANY_TOKEN_RE.search(text) or self.private_canary in text:
            return True
        if self.root is not None and self.root.contains_secret(text):
            return True
        return False

    def _make_client(self, role, token_file, scan_secrets=True):
        scanner = self._contains_secret if scan_secrets else None
        return McpClient(role, self.endpoint, token_file, self.options.timeout, secret_scanner=scanner)

    def _record_credential(self, role, record, token_file):
        self.token_files[role] = token_file
        cred_id = record.get("id")
        if not isinstance(cred_id, str) or not cred_id:
            raise DrillFailure("missing_data", "wrong_answer", "invalid_credential_id",
                               "issued credential lacked a valid id", client=role)
        for existing_role, existing_rec in self.credentials.items():
            if existing_role != role and existing_rec.get("id") == cred_id:
                raise DrillFailure("negative", "identity", "duplicate_credential_id",
                                   "credential id collided with %s" % existing_role, client=role)
        chain = _string_list(record.get("chain"))
        if not chain:
            raise DrillFailure("missing_data", "wrong_answer", "missing_chain",
                               "issued credential lacked a valid chain", client=role)
        state = record.get("state")
        if not isinstance(state, str) or not state:
            raise DrillFailure("missing_data", "wrong_answer", "missing_credential_state",
                               "issued credential lacked a valid state", client=role)
        if state != "live":
            self.credentials[role] = record
            raise DrillFailure("negative", "identity", "contradictory_credential_state",
                               "newly issued credential did not report state=live", client=role)
        expires = record.get("expires")
        if not expires or parse_rfc3339(expires) is None:
            self.credentials[role] = record
            raise DrillFailure("missing_data", "configuration", "missing_expiry",
                               "issued credential lacked a valid RFC 3339 expiry timestamp",
                               client=role)
        remaining = expires_in_seconds(expires)
        if remaining is None or remaining <= 0:
            self.credentials[role] = record
            raise DrillFailure("negative", "configuration", "already_expired",
                               "issued credential expiry timestamp is not in the future",
                               client=role)
        if record.get("revoked") is not None:
            self.credentials[role] = record
            raise DrillFailure("negative", "identity", "contradictory_credential_state",
                               "newly issued credential carried a revoked timestamp", client=role)
        self.credentials[role] = record

    def _refresh_credential_states(self):
        listed = self.root.list_credentials()
        by_id = {}
        for item in listed:
            if not isinstance(item, dict):
                raise DrillFailure("missing_data", "wrong_answer", "invalid_cli_json",
                                   "credential list contained a non-object entry")
            item_id = item.get("id")
            if not isinstance(item_id, str) or not item_id:
                raise DrillFailure("missing_data", "wrong_answer", "invalid_credential_id",
                                   "credential list contained an entry without a valid id")
            if item_id in by_id:
                raise DrillFailure("negative", "identity", "duplicate_credential_list_entry",
                                   "credential list reported duplicate records for one credential id")
            by_id[item_id] = item

        validated = {}
        now = datetime.now(timezone.utc)
        for role, rec in self.credentials.items():
            found = by_id.get(rec["id"])
            if found is None:
                raise DrillFailure("missing_data", "missing_data", "missing_credential_record",
                                   "credential list omitted an issued credential", client=role)
            state = found.get("state")
            if not isinstance(state, str) or not state:
                raise DrillFailure("missing_data", "wrong_answer", "missing_credential_state",
                                   "credential list omitted state for an issued credential",
                                   client=role)
            listed_expires = found.get("expires")
            if not listed_expires or parse_rfc3339(listed_expires) is None:
                raise DrillFailure("missing_data", "wrong_answer", "missing_expiry",
                                   "credential list omitted a valid RFC 3339 expiry timestamp",
                                   client=role)
            if rec.get("expires") and listed_expires != rec.get("expires"):
                raise DrillFailure("negative", "configuration", "expiry_mismatch",
                                   "credential list expiry disagreed with the issued expiry timestamp",
                                   client=role)
            listed_chain = _string_list(found.get("chain"))
            if not listed_chain:
                raise DrillFailure("missing_data", "wrong_answer", "missing_chain",
                                   "credential list omitted chain for an issued credential",
                                   client=role)
            if not rec.get("chain"):
                raise DrillFailure("missing_data", "wrong_answer", "missing_chain",
                                   "issued credential record lacked chain metadata", client=role)
            if listed_chain != rec["chain"]:
                raise DrillFailure("negative", "identity", "chain_mismatch",
                                   "credential list chain disagreed with the issued credential chain",
                                   client=role)
            listed_ref = found.get("ref")
            if rec.get("ref") is not None and listed_ref is not None and listed_ref != rec.get("ref"):
                raise DrillFailure("negative", "identity", "ref_mismatch",
                                   "credential list ref disagreed with the issued credential ref",
                                   client=role)
            revoked_at = found.get("revoked")
            if revoked_at is not None and parse_rfc3339(revoked_at) is None:
                raise DrillFailure("missing_data", "wrong_answer", "invalid_revoked_timestamp",
                                   "credential list returned a non-RFC 3339 revoked timestamp",
                                   client=role)
            if state == "live":
                if revoked_at is not None:
                    raise DrillFailure("negative", "revocation", "contradictory_credential_state",
                                       "credential list reported state=live with a revoked timestamp",
                                       client=role)
                remaining = expires_in_seconds(listed_expires, now=now)
                if remaining is None or remaining <= 0:
                    raise DrillFailure("negative", "configuration", "contradictory_credential_state",
                                       "credential list reported state=live for an expired timestamp",
                                       client=role)
            elif state == "revoked":
                if revoked_at is None:
                    raise DrillFailure("missing_data", "wrong_answer", "missing_revoked_timestamp",
                                       "credential list reported state=revoked without a revoked timestamp",
                                       client=role)
                if rec.get("revoked") is not None and revoked_at != rec.get("revoked"):
                    raise DrillFailure("negative", "revocation", "revoked_timestamp_mismatch",
                                       "credential list revoked timestamp disagreed with revoke output",
                                       client=role)
            validated[role] = (state, listed_expires, revoked_at)

        for role, (state, listed_expires, revoked_at) in validated.items():
            self.credentials[role]["state"] = state
            self.credentials[role]["expires"] = listed_expires
            self.credentials[role]["revoked"] = revoked_at
        return by_id

    def _poll_search(self, client, query, vault, expected_note, expected_line_id, allowed_vaults=None):
        """Poll detailed notes search within --index-wait while checking every hit's vault and note."""
        permitted = set(allowed_vaults) if allowed_vaults is not None else {vault}
        deadline = time.monotonic() + self.options.index_wait
        pause = 0.15
        attempts = 0
        last_index_error = False
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if last_index_error:
                    raise DrillFailure("missing_data", "stale_index", "index_not_ready",
                                       "index did not become ready within --index-wait",
                                       client=client.role, attempts=attempts)
                raise DrillFailure("missing_data", "stale_index", "note_not_indexed_in_time",
                                   "written note did not appear in search within --index-wait",
                                   client=client.role, attempts=attempts)
            attempts += 1
            call_timeout = min(self.options.timeout, remaining)
            try:
                body = client.tool(
                    "search",
                    {
                        "query": query,
                        "scope": ["notes"],
                        "vault": [vault],
                        "verbosity": "detailed",
                        "limit": 10,
                    },
                    timeout=call_timeout,
                )
            except ToolCallError as err:
                if err.outcome_class == "missing_data":
                    last_index_error = True
                    left = deadline - time.monotonic()
                    if left <= 0:
                        raise DrillFailure("missing_data", "stale_index", "index_not_ready",
                                           "index did not become ready within --index-wait",
                                           client=client.role, attempts=attempts) from None
                    time.sleep(min(pause, left))
                    pause = min(pause * 1.5, 1.0)
                    continue
                raise
            except DrillFailure as err:
                if err.reason == "timeout" and time.monotonic() >= deadline:
                    raise DrillFailure("missing_data", "stale_index", "index_not_ready",
                                       "search did not complete within --index-wait",
                                       client=client.role, attempts=attempts) from None
                raise
            last_index_error = False
            check_complete_body(body, client.role)
            hits = body.get("hits")
            if not isinstance(hits, list):
                raise DrillFailure("missing_data", "wrong_answer", "bad_search_shape",
                                   "search answer omitted hits list", client=client.role)
            matched = None
            for hit in hits:
                loc = dig(hit, "line", "loc") or dig(hit, "loc")
                hit_vault = dig(loc, "vault")
                hit_note = dig(loc, "note")
                if not isinstance(hit_vault, str) or not hit_vault or not isinstance(hit_note, str) or not hit_note:
                    raise DrillFailure("missing_data", "wrong_answer", "bad_search_shape",
                                       "search hit omitted vault or note location", client=client.role)
                if hit_vault not in permitted:
                    raise DrillFailure("negative", "boundary", "boundary_breach",
                                       "search returned a hit from an unexpected or forbidden vault",
                                       client=client.role)
                if dig(loc, "line_id") == expected_line_id:
                    if hit_note != expected_note:
                        raise DrillFailure("negative", "visibility", "cross_client_note_mismatch",
                                           "search hit matched line id in a different note than expected",
                                           client=client.role)
                    matched = hit
            if matched is not None:
                if time.monotonic() > deadline:
                    raise DrillFailure("missing_data", "stale_index", "note_not_indexed_in_time",
                                       "search answer arrived after --index-wait expired",
                                       client=client.role, attempts=attempts)
                return matched, attempts
            left = deadline - time.monotonic()
            if left <= 0:
                raise DrillFailure("missing_data", "stale_index", "note_not_indexed_in_time",
                                   "written note did not appear in search within --index-wait",
                                   client=client.role, attempts=attempts)
            time.sleep(min(pause, left))
            pause = min(pause * 1.5, 1.0)

    def _read_note_checked(self, client, vault, note):
        body = client.tool("read", {"vault": vault, "note": note, "verbosity": "detailed"})
        check_complete_body(body, client.role)
        loc = body.get("loc")
        lines = body.get("lines")
        text = body.get("text")
        if (not isinstance(loc, dict) or loc.get("vault") != vault or loc.get("note") != note
                or not isinstance(loc.get("checksum"), str) or not CHECKSUM_RE.fullmatch(loc["checksum"])
                or not isinstance(lines, list) or not isinstance(text, str)):
            raise DrillFailure("missing_data", "wrong_answer", "bad_read_shape",
                               "detailed read answer lacked expected loc, lines, or text",
                               client=client.role)
        return body

    def _assert_private_boundary(self, client, readable_vaults):
        """Confirm `client` cannot read or search Dana's private vault and receives no canary disclosure.

        `readable_vaults` is the exact set an unscoped search by this client must report.
        """
        try:
            client.tool("read", {"vault": PRIVATE_VAULT, "note": self.private_note, "verbosity": "detailed"})
        except ToolCallError as private_err:
            if private_err.code != "not_found":
                if private_err.outcome_class == "missing_data":
                    raise
                raise DrillFailure("negative", "boundary", "boundary_breach",
                                   "private note read did not return not_found",
                                   client=client.role, tool_error_code=private_err.code) from None
            private_body = private_err.body
            check_complete_body(private_body, client.role)
        else:
            raise DrillFailure("negative", "boundary", "boundary_breach",
                               "client read another person's private note", client=client.role)

        try:
            client.tool("read", {"vault": PRIVATE_VAULT, "note": self.absent_note, "verbosity": "detailed"})
        except ToolCallError as absent_err:
            if absent_err.code != "not_found":
                if absent_err.outcome_class == "missing_data":
                    raise
                raise DrillFailure("missing_data", "wrong_answer", "unexpected_absent_error",
                                   "absent note probe did not return not_found",
                                   client=client.role) from None
            absent_body = absent_err.body
            check_complete_body(absent_body, client.role)
        else:
            raise DrillFailure("missing_data", "wrong_answer", "unexpected_absent_read",
                               "absent note probe unexpectedly succeeded", client=client.role)

        # Confidentiality check independent of refusal equality.
        if self._contains_secret(json.dumps(private_body)) or self._contains_secret(json.dumps(absent_body)):
            raise DrillFailure("negative", "boundary", "boundary_breach",
                               "unauthorized read refusal disclosed private canary or secret data",
                               client=client.role)

        normalized = json.loads(json.dumps(absent_body).replace(self.absent_note, self.private_note))
        if private_body != normalized:
            raise DrillFailure("negative", "boundary", "boundary_breach",
                               "private note refusal differed from a nonexistent note refusal",
                               client=client.role)

        for scoped, search_args in (
            (False, {"query": self.private_canary, "scope": ["notes"], "limit": 10}),
            (True, {"query": self.private_canary, "scope": ["notes"], "vault": [PRIVATE_VAULT], "limit": 10}),
        ):
            search_body = client.tool("search", search_args)
            check_complete_body(search_body, client.role)
            if self._contains_secret(json.dumps(search_body)):
                raise DrillFailure("negative", "boundary", "boundary_breach",
                                   "private boundary search disclosed private canary or secret data",
                                   client=client.role)
            hits = search_body.get("hits")
            if not isinstance(hits, list):
                raise DrillFailure("missing_data", "wrong_answer", "bad_search_shape",
                                   "private boundary search omitted hits list", client=client.role)
            if hits:
                raise DrillFailure("negative", "boundary", "boundary_breach",
                                   "private canary appeared in search results for an agent outside the private vault",
                                   client=client.role)
            vaults = _string_list(search_body.get("vaults"))
            if vaults is None:
                raise DrillFailure("missing_data", "wrong_answer", "bad_search_shape",
                                   "private boundary search omitted a valid vaults string list",
                                   client=client.role)
            if PRIVATE_VAULT in vaults or (scoped and vaults != []):
                raise DrillFailure("negative", "boundary", "boundary_breach",
                                   "private vault appeared in search vaults list for an outside agent",
                                   client=client.role)
            if scoped:
                continue
            # The unscoped search must have covered exactly the client's readable set.
            # A vault outside it is unauthorized scope (a negative result). A readable vault
            # left out means the 0 hits prove nothing about it (missing data).
            searched = set(vaults)
            if len(vaults) != len(searched):
                raise DrillFailure("missing_data", "wrong_answer", "bad_search_shape",
                                   "private boundary search listed a vault more than once",
                                   client=client.role)
            if searched - set(readable_vaults):
                raise DrillFailure("negative", "boundary", "boundary_breach",
                                   "unscoped search covered a vault outside the client's readable set",
                                   client=client.role)
            if set(readable_vaults) - searched:
                raise DrillFailure("missing_data", "missing_data", "search_scope_incomplete",
                                   "unscoped search did not cover every vault the client can read, "
                                   "so its 0 hits prove no boundary",
                                   client=client.role)

    def _write_team_observation(self, client, text, expected_chain, expected_owners,
                                title=None, expected_checksum=None):
        args = {
            "vault": TEAM_VAULT,
            "note": self.handoff_note,
            "observations": [{
                "category": "fact",
                "text": text,
                "provenance": "stated",
                "unsourced": "synthetic credential rotation drill",
            }],
        }
        if title is not None:
            args["title"] = title
        if expected_checksum is not None:
            args["expected_checksum"] = expected_checksum
        body = client.tool("note_append", args, timeout=max(self.options.timeout, WRITE_TIMEOUT_MIN_S))
        check_complete_body(body, client.role)
        checksum = body.get("checksum")
        written = body.get("written")
        line_id = dig(written[0], "line_id") if isinstance(written, list) and len(written) == 1 else None
        if (body.get("vault") != TEAM_VAULT or body.get("note") != self.handoff_note
                or not isinstance(checksum, str) or not CHECKSUM_RE.fullmatch(checksum)
                or not isinstance(line_id, str) or not LINE_ID_RE.fullmatch(line_id)):
            raise DrillFailure("missing_data", "wrong_answer", "bad_write_answer",
                               "note_append returned an incomplete write result", client=client.role)
        _verify_author_record(body.get("author"), expected_chain, expected_owners, client.role)
        return line_id, checksum

    def _ping_old_session(self):
        self.clients["builder_old"].ping()

    # ---- phases ----

    def phase_setup(self):
        binary = resolve_binary(self.options.binary)
        self.root = DisposableRoot(binary, self.config_toml)
        self.root.register_secret(self.private_canary)
        self.root.prepare()

        seed_rec, seed_tf = self.root.issue_credential(
            "seed_owner", "person:dana", expires=self.options.expires,
        )
        self._record_credential("seed_owner", seed_rec, seed_tf)

        old_rec, old_tf = self.root.issue_credential(
            "builder_old", "agent:builder", for_identities=("person:dana",), expires=self.options.expires,
        )
        self._record_credential("builder_old", old_rec, old_tf)

        rev_rec, rev_tf = self.root.issue_credential(
            "reviewer", "agent:reviewer", for_identities=("person:dana",), expires=self.options.expires,
        )
        self._record_credential("reviewer", rev_rec, rev_tf)

        self.endpoint = self.root.start_server()
        # Confirm endpoint refuses unauthenticated traffic before sending any bearer token.
        unauth = self.endpoint.request(
            "POST", self.options.timeout, message={"jsonrpc": "2.0", "id": 0, "method": "ping"},
        )
        if not unauth.is_service_refusal():
            if unauth.status == 429 or unauth.status >= 500:
                raise DrillFailure("missing_data", "unavailable", "http_%d" % unauth.status,
                                   "loopback MCP endpoint returned HTTP %d on unauthenticated check" % unauth.status,
                                   http_status=unauth.status)
            if unauth.status in (200, 202):
                raise DrillFailure("negative", "permission", "unauthenticated_not_refused",
                                   "loopback MCP endpoint served an unauthenticated request",
                                   http_status=unauth.status)
            raise DrillFailure("missing_data", "wrong_answer", "unexpected_unauthenticated_response",
                               "loopback MCP endpoint did not return Exograph's 401 Bearer refusal",
                               http_status=unauth.status)

        return {
            "disposable_root": True,
            "loopback_only": True,
            "unauthenticated_status": 401,
            "credentials_issued": 3,
            "expiry_window": self.options.expires,
        }

    def phase_baseline(self):
        # seed_owner is person:dana, who legitimately owns person/dana/notes/private.md;
        # all agent clients scan every response for private canary / secret disclosure.
        seed_client = self._make_client("seed_owner", self.token_files["seed_owner"], scan_secrets=False)
        old_client = self._make_client("builder_old", self.token_files["builder_old"], scan_secrets=True)
        rev_client = self._make_client("reviewer", self.token_files["reviewer"], scan_secrets=True)
        self.clients.update({"seed_owner": seed_client, "builder_old": old_client, "reviewer": rev_client})

        seed_client.initialize()
        seed_status = seed_client.tool("status", {"verbosity": "detailed"})
        self.server_version = _verify_identity_and_owner(
            seed_status, SEED_OWNER_CHAIN, {},
            frozenset({ORG_VAULT, TEAM_VAULT, PRIVATE_VAULT, "agent/builder", "agent/reviewer"}),
            frozenset({ORG_VAULT, TEAM_VAULT, PRIVATE_VAULT}),
            "seed_owner",
        )
        seed_write = seed_client.tool(
            "note_append",
            {
                "vault": PRIVATE_VAULT,
                "note": self.private_note,
                "title": "Private boundary canary",
                "observations": [{
                    "category": "fact",
                    "text": "Private boundary canary " + self.private_canary,
                    "provenance": "stated",
                    "unsourced": "synthetic private boundary fixture",
                }],
            },
            timeout=max(self.options.timeout, WRITE_TIMEOUT_MIN_S),
        )
        check_complete_body(seed_write, "seed_owner")
        seed_read = self._read_note_checked(seed_client, PRIVATE_VAULT, self.private_note)
        if self.private_canary not in seed_read["text"]:
            raise DrillFailure("missing_data", "wrong_answer", "private_seed_missing",
                               "private boundary canary was not readable by its own person vault owner",
                               client="seed_owner")
        seed_written = seed_write.get("written")
        seed_line_id = dig(seed_written[0], "line_id") if isinstance(seed_written, list) and len(seed_written) == 1 else None
        if not isinstance(seed_line_id, str) or not LINE_ID_RE.fullmatch(seed_line_id):
            raise DrillFailure("missing_data", "wrong_answer", "bad_write_answer",
                               "private seed write returned an incomplete line id",
                               client="seed_owner")
        # Confirm the private canary is indexed before testing that agents receive 0 hits for it.
        self._poll_search(seed_client, self.private_canary, PRIVATE_VAULT, self.private_note,
                          seed_line_id, allowed_vaults={PRIVATE_VAULT})
        seed_client.close()

        old_client.initialize()
        old_status = old_client.tool("status", {"verbosity": "detailed"})
        _verify_identity_and_owner(
            old_status, BUILDER_CHAIN, BUILDER_OWNERS, BUILDER_VAULTS, BUILDER_VAULTS,
            "builder_old", forbidden_vaults=(PRIVATE_VAULT,), expected_version=self.server_version,
        )

        rev_client.initialize()
        rev_status = rev_client.tool("status", {"verbosity": "detailed"})
        _verify_identity_and_owner(
            rev_status, REVIEWER_CHAIN, REVIEWER_OWNERS, REVIEWER_VAULTS, REVIEWER_VAULTS,
            "reviewer", forbidden_vaults=(PRIVATE_VAULT,), expected_version=self.server_version,
        )
        self.reviewer_session_id = rev_client.session

        self.pre_line_id, self.latest_checksum = self._write_team_observation(
            old_client,
            "Pre-rotation handoff baseline " + self.pre_marker,
            BUILDER_CHAIN,
            BUILDER_OWNERS,
            title="Credential rotation drill " + self.run_id,
        )
        hit, attempts = self._poll_search(rev_client, self.pre_marker, TEAM_VAULT, self.handoff_note,
                                          self.pre_line_id, allowed_vaults={TEAM_VAULT})
        _verify_author_record(dig(hit, "line", "author"), BUILDER_CHAIN, BUILDER_OWNERS, "reviewer")
        note = self._read_note_checked(rev_client, TEAM_VAULT, self.handoff_note)
        if note["loc"]["checksum"] != self.latest_checksum:
            raise DrillFailure("missing_data", "wrong_answer", "checksum_mismatch",
                               "reviewer read a different checksum than the baseline write",
                               client="reviewer")
        if _extract_line_id_hash(note["text"], self.pre_marker) != [self.pre_line_id]:
            raise DrillFailure("missing_data", "wrong_answer", "line_id_mismatch",
                               "baseline note text did not hash to the expected line id",
                               client="reviewer")

        return {
            "server_version": self.server_version,
            "baseline_cross_client_verified": True,
            "baseline_search_attempts": attempts,
            "private_boundary_seeded": True,
        }

    def issue_replacement_credential(self):
        """Hookable step that issues the replacement credential via the release CLI."""
        return self.root.issue_credential(
            "builder_new", "agent:builder", for_identities=("person:dana",), expires=self.options.expires,
        )

    def phase_issue_replacement(self):
        new_rec, new_tf = self.issue_replacement_credential()
        self._record_credential("builder_new", new_rec, new_tf)
        by_id = self._refresh_credential_states()
        for role in ("builder_old", "builder_new", "reviewer"):
            state = by_id[self.credentials[role]["id"]].get("state")
            if not isinstance(state, str) or not state:
                raise DrillFailure("missing_data", "wrong_answer", "missing_credential_state",
                                   "credential list omitted state for %s during overlap" % role,
                                   client=role)
            if state != "live":
                raise DrillFailure("negative", "permission", "credential_not_live",
                                   "expected %s credential to be live during overlap, got %s" % (role, state),
                                   client=role)
        return {
            "previous_id": self.credentials["builder_old"]["id"],
            "replacement_id": new_rec["id"],
            "replacement_expires": new_rec["expires"],
            "overlap_both_live": True,
        }

    def phase_verify_replacement(self):
        new_client = self._make_client("builder_new", self.token_files["builder_new"], scan_secrets=True)
        self.clients["builder_new"] = new_client

        new_client.initialize(refused_reason="replacement_refused")
        status_body = new_client.tool("status", {"verbosity": "detailed"}, refused_reason="replacement_refused")
        version = _verify_identity_and_owner(
            status_body, BUILDER_CHAIN, BUILDER_OWNERS, BUILDER_VAULTS, BUILDER_VAULTS,
            "builder_new", forbidden_vaults=(PRIVATE_VAULT,), expected_version=self.server_version,
        )

        # Verify replacement sees the team handoff note written before rotation.
        note = self._read_note_checked(new_client, TEAM_VAULT, self.handoff_note)
        if note["loc"]["checksum"] != self.latest_checksum:
            raise DrillFailure("negative", "visibility", "team_note_mismatch",
                               "replacement credential did not read the current team handoff note",
                               client="builder_new")
        if _extract_line_id_hash(note["text"], self.pre_marker) != [self.pre_line_id]:
            raise DrillFailure("negative", "visibility", "team_note_mismatch",
                               "replacement credential did not see the pre-rotation team observation",
                               client="builder_new")

        # Verify access boundaries remain enforced on the replacement credential.
        self._assert_private_boundary(new_client, BUILDER_VAULTS)

        # Verify session binding: replacement cannot hijack builder_old's or reviewer's open session.
        ping = {"jsonrpc": "2.0", "id": 0, "method": "ping"}
        for other_role in ("builder_old", "reviewer"):
            other_session = self.clients[other_role].session
            hijack = new_client.raw_post(ping, session_override=other_session)
            if hijack.status == 429 or hijack.status >= 500:
                raise DrillFailure("missing_data", "unavailable", "http_%d" % hijack.status,
                                   "server returned HTTP %d during session binding check" % hijack.status,
                                   client="builder_new", http_status=hijack.status)
            if hijack.status != 404:
                raise DrillFailure("negative", "boundary", "session_not_bound",
                                   "replacement credential was not refused with 404 on %s's open session" % other_role,
                                   client="builder_new", http_status=hijack.status)

        # Confirm previous session still works during overlap before revocation.
        self._ping_old_session()

        return {
            "server_version": version,
            "identity_verified": True,
            "owner_verified": True,
            "team_visibility_verified": True,
            "private_boundary_preserved": True,
            "session_binding_verified": True,
            "old_session_active_before_revoke": True,
        }

    def phase_cross_client_lookup(self):
        new_client = self.clients["builder_new"]
        rev_client = self.clients["reviewer"]

        # 1. Replacement writes a fresh handoff observation to team/engineering.
        self.post_line_id, self.latest_checksum = self._write_team_observation(
            new_client,
            "Post-rotation handoff verification " + self.post_marker,
            BUILDER_CHAIN,
            BUILDER_OWNERS,
            expected_checksum=self.latest_checksum,
        )

        # 2. Reviewer (on its existing uninterrupted session) searches and reads the new observation.
        hit, rev_attempts = self._poll_search(rev_client, self.post_marker, TEAM_VAULT,
                                              self.handoff_note, self.post_line_id,
                                              allowed_vaults={TEAM_VAULT})
        _verify_author_record(dig(hit, "line", "author"), BUILDER_CHAIN, BUILDER_OWNERS, "reviewer")
        note = self._read_note_checked(rev_client, TEAM_VAULT, self.handoff_note)
        if note["loc"]["checksum"] != self.latest_checksum:
            raise DrillFailure("negative", "visibility", "cross_client_checksum_mismatch",
                               "reviewer read a stale checksum after replacement write",
                               client="reviewer")
        if _extract_line_id_hash(note["text"], self.post_marker) != [self.post_line_id]:
            raise DrillFailure("negative", "visibility", "cross_client_line_mismatch",
                               "reviewer read did not contain replacement's exact observation",
                               client="reviewer")
        matching_lines = [line for line in note["lines"] if dig(line, "loc", "line_id") == self.post_line_id]
        if len(matching_lines) != 1:
            raise DrillFailure("missing_data", "wrong_answer", "missing_line_metadata",
                               "detailed read did not return metadata for the replacement observation",
                               client="reviewer")
        _verify_author_record(matching_lines[0].get("author"), BUILDER_CHAIN, BUILDER_OWNERS, "reviewer")

        # 3. Reviewer writes a reply; replacement searches and reads it back symmetrically.
        self.reviewer_reply_line_id, self.latest_checksum = self._write_team_observation(
            rev_client,
            "Reviewer handoff acknowledgement " + self.reviewer_reply_marker,
            REVIEWER_CHAIN,
            REVIEWER_OWNERS,
            expected_checksum=self.latest_checksum,
        )
        reply_hit, new_attempts = self._poll_search(new_client, self.reviewer_reply_marker, TEAM_VAULT,
                                                    self.handoff_note, self.reviewer_reply_line_id,
                                                    allowed_vaults={TEAM_VAULT})
        _verify_author_record(dig(reply_hit, "line", "author"), REVIEWER_CHAIN, REVIEWER_OWNERS, "builder_new")
        reply_note = self._read_note_checked(new_client, TEAM_VAULT, self.handoff_note)
        if reply_note["loc"]["checksum"] != self.latest_checksum:
            raise DrillFailure("negative", "visibility", "cross_client_checksum_mismatch",
                               "replacement read a stale checksum after reviewer write",
                               client="builder_new")
        if _extract_line_id_hash(reply_note["text"], self.reviewer_reply_marker) != [self.reviewer_reply_line_id]:
            raise DrillFailure("negative", "visibility", "cross_client_line_mismatch",
                               "replacement read did not contain reviewer's exact observation",
                               client="builder_new")
        reply_lines = [
            line for line in reply_note["lines"]
            if dig(line, "loc", "line_id") == self.reviewer_reply_line_id
        ]
        if len(reply_lines) != 1:
            raise DrillFailure("missing_data", "wrong_answer", "missing_line_metadata",
                               "detailed read did not return metadata for reviewer's reply",
                               client="builder_new")
        _verify_author_record(reply_lines[0].get("author"), REVIEWER_CHAIN, REVIEWER_OWNERS, "builder_new")

        return {
            "replacement_to_reviewer_attempts": rev_attempts,
            "reviewer_to_replacement_attempts": new_attempts,
            "bidirectional_handoff_verified": True,
        }

    def revoke_previous_credential(self, cred_id):
        """Hookable step that revokes the previous credential via the release CLI."""
        return self.root.revoke_credential(cred_id)

    def _require_lifetime_margins(self):
        """Refuse to go on to revocation unless every credential still has lifetime to spare.

        The previous credential must outlive the proof that revocation, not expiry, refused
        it. The survivors (and the seed owner the later listing expects live) must not
        expire just as the previous credential is retired.
        """
        now = datetime.now(timezone.utc)
        for role in ("builder_old", "builder_new", "reviewer", "seed_owner"):
            remaining = expires_in_seconds(self.credentials[role].get("expires"), now=now)
            if remaining is None or remaining < MIN_REMAINING_BEFORE_REVOKE_S:
                detail = (
                    "previous credential is too close to natural expiry to prove revocation"
                    if role == "builder_old" else
                    "%s credential is too close to natural expiry to retire the previous credential" % role
                )
                raise DrillFailure("missing_data", "configuration", "credential_expired_during_drill",
                                   detail, client=role)

    def phase_revoke_previous(self):
        # Verify every credential is unexpired and builder_old's open session answers
        # IMMEDIATELY before revocation, rechecking all remaining lifetimes after the ping
        # in case the ping was slow.
        old_id = self.credentials["builder_old"]["id"]
        self._require_lifetime_margins()
        self._ping_old_session()
        self._require_lifetime_margins()

        # Deliberately keep builder_old's MCP session OPEN across revocation!
        result = self.revoke_previous_credential(old_id)
        res_id = result.get("id")
        res_state = result.get("state")
        res_revoked = result.get("revoked")
        if not isinstance(res_id, str) or not isinstance(res_state, str) or parse_rfc3339(res_revoked) is None:
            raise DrillFailure("missing_data", "wrong_answer", "incomplete_revoke_response",
                               "credential revoke response lacked valid id, state, or RFC 3339 revoked timestamp",
                               client="builder_old")
        if res_id != old_id or res_state != "revoked":
            raise DrillFailure("negative", "revocation", "revocation_not_recorded",
                               "credential revoke did not report the previous credential as revoked",
                               client="builder_old")
        self.old_credential_revoked = True
        # Record the exact revoked timestamp from revoke output so listing must agree with it.
        self.credentials["builder_old"]["revoked"] = res_revoked

        by_id = self._refresh_credential_states()
        listed_old = by_id[old_id]
        if listed_old.get("state") != "revoked":
            raise DrillFailure("negative", "revocation", "revocation_not_recorded",
                               "credential list still did not report the previous credential as revoked",
                               client="builder_old")
        for peer_role in ("builder_new", "reviewer", "seed_owner"):
            peer_state = by_id[self.credentials[peer_role]["id"]].get("state")
            if peer_state != "live":
                raise DrillFailure("negative", "continuity", "peer_state_changed",
                                   "revoking previous credential affected %s (state=%s)" % (peer_role, peer_state),
                                   client=peer_role)

        return {
            "revoked_id": old_id,
            "revoked_at": listed_old.get("revoked"),
            "old_session_alive_immediately_before_revoke": True,
            "old_session_kept_open_for_check": bool(self.clients["builder_old"].session),
        }

    def _check_revoked_probe(self, old_client, probe, req_id, method, accepted_reason, not_refused_reason, label):
        if probe.is_service_refusal():
            return
        if probe.status == 429 or probe.status >= 500:
            raise DrillFailure("missing_data", "unavailable", "http_%d" % probe.status,
                               "server returned HTTP %d while checking %s" % (probe.status, label),
                               client="builder_old", http_status=probe.status)
        if probe.status == 200:
            reply = old_client.extract_reply(probe, req_id)
            result = reply.get("result")
            if "error" not in reply and isinstance(result, dict):
                # Shape and completeness come first: only a complete, well-formed answer can
                # show that the revoked credential was accepted. Anything less is missing data.
                if method == "initialize":
                    check_complete_body(result, "builder_old")
                    is_success = (
                        result.get("protocolVersion") in PROTOCOLS
                        and dig(result, "serverInfo", "name") == "exograph"
                        and isinstance(dig(result, "capabilities", "tools"), dict)
                    )
                else:
                    body, is_error = parse_tool_result(result, "builder_old")
                    is_success = not is_error and isinstance(body.get("server"), dict)
                if is_success:
                    raise DrillFailure("negative", "revocation", accepted_reason,
                                       "%s was still accepted after revocation" % label,
                                       client="builder_old", http_status=200)
            raise DrillFailure("missing_data", "wrong_answer", "unexpected_rpc_response_on_revoked_probe",
                               "%s returned HTTP 200 without a valid authenticated %s result" % (label, method),
                               client="builder_old", http_status=200)
        raise DrillFailure("missing_data", "wrong_answer", not_refused_reason,
                           "%s did not receive a complete Exograph 401 Bearer refusal" % label,
                           client="builder_old", http_status=probe.status)

    def _verify_fresh_auth_session(self, role, expected_chain, expected_owners, expected_vaults,
                                   existing_client, refused_reason="token_refused"):
        """Open a distinct fresh MCP session, verify status, close it, and re-verify existing_client."""
        probe = self._make_client(role + "_fresh", self.token_files[role], scan_secrets=True)
        existing_session = existing_client.session
        distinct = False
        raised = False
        try:
            probe.initialize(refused_reason=refused_reason)
            if probe.session == existing_session:
                # Never DELETE the shared session ID, which would kill existing_client.
                probe.session = None
                raise DrillFailure("negative", "continuity", "shared_session_id",
                                   "fresh initialize reused the existing open session id for " + role,
                                   client=role)
            distinct = True
            status_body = probe.tool("status", {"verbosity": "detailed"}, refused_reason=refused_reason)
            _verify_identity_and_owner(
                status_body, expected_chain, expected_owners, expected_vaults, expected_vaults,
                role, forbidden_vaults=(PRIVATE_VAULT,), expected_version=self.server_version,
            )
        except BaseException:
            raised = True
            raise
        finally:
            if distinct and probe.session:
                closed = False
                try:
                    closed = probe.close()
                except Exception:
                    if not raised:
                        raise DrillFailure("missing_data", "continuity", "fresh_session_close_failed",
                                           "closing fresh verification session failed for " + role,
                                           client=role) from None
                if not closed and not raised:
                    raise DrillFailure("missing_data", "continuity", "fresh_session_close_failed",
                                       "server did not acknowledge closing fresh verification session for " + role,
                                       client=role)

        # Re-verify the original session stayed open and working after closing the fresh session.
        existing_client.ping(refused_reason=refused_reason)

    def _recheck_reviewer_session(self, rev_client):
        """Require the reviewer's original session to answer still, as the last word on continuity."""
        if rev_client.session != self.reviewer_session_id:
            raise DrillFailure("negative", "continuity", "reviewer_interrupted",
                               "reviewer session changed unexpectedly during rotation",
                               client="reviewer")
        try:
            rev_client.ping(refused_reason="reviewer_interrupted")
            final_status = rev_client.tool("status", {"verbosity": "detailed"},
                                           refused_reason="reviewer_interrupted")
            _verify_identity_and_owner(
                final_status, REVIEWER_CHAIN, REVIEWER_OWNERS, REVIEWER_VAULTS, REVIEWER_VAULTS,
                "reviewer", forbidden_vaults=(PRIVATE_VAULT,), expected_version=self.server_version,
            )
        except DrillFailure as err:
            if err.outcome_class == "negative" and err.reason in REVIEWER_INTERRUPT_REASONS:
                raise DrillFailure("negative", "continuity", "reviewer_interrupted",
                                   "reviewer's original session stopped answering after the fresh "
                                   "verification sessions were closed",
                                   client="reviewer", **err.evidence) from None
            raise

    def phase_verify_post_revocation(self):
        old_client = self.clients["builder_old"]
        new_client = self.clients["builder_new"]
        rev_client = self.clients["reviewer"]

        # 1. Still-open old session MUST immediately be refused with a complete Exograph 401.
        if not old_client.session:
            raise DrillFailure("missing_data", "internal", "old_session_missing",
                               "previous client session was not open for post-revocation check",
                               client="builder_old")
        open_req_id = old_client._next_request_id()
        open_probe = old_client.raw_post({
            "jsonrpc": "2.0",
            "id": open_req_id,
            "method": "tools/call",
            "params": {"name": "status", "arguments": {}},
        })
        self._check_revoked_probe(
            old_client, open_probe, open_req_id, "tools/call",
            "old_session_still_open", "old_session_not_refused",
            "still-open MCP session of revoked credential",
        )

        # 2. A fresh initialize with the revoked credential MUST also be refused with 401.
        fresh_req_id = old_client._next_request_id()
        fresh_probe = old_client.raw_post(
            {
                "jsonrpc": "2.0",
                "id": fresh_req_id,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "credential-drill-revoked", "version": "1"},
                },
            },
            include_session=False,
        )
        self._check_revoked_probe(
            old_client, fresh_probe, fresh_req_id, "initialize",
            "old_token_still_accepted", "old_token_not_refused",
            "new session attempt with revoked credential",
        )

        # Confirm builder_old has not naturally expired during the revocation probes.
        remaining_after = expires_in_seconds(self.credentials["builder_old"].get("expires"))
        if remaining_after is None or remaining_after <= 0:
            raise DrillFailure("missing_data", "configuration", "credential_expired_during_drill",
                               "previous credential naturally expired before post-revocation probes finished",
                               client="builder_old")

        # 3. Unaffected reviewer MUST continue on the exact same open MCP session without interruption.
        if rev_client.session != self.reviewer_session_id:
            raise DrillFailure("negative", "continuity", "reviewer_interrupted",
                               "reviewer session changed unexpectedly during rotation",
                               client="reviewer")
        try:
            rev_status = rev_client.tool("status", {"verbosity": "detailed"},
                                         refused_reason="reviewer_interrupted")
            _verify_identity_and_owner(
                rev_status, REVIEWER_CHAIN, REVIEWER_OWNERS, REVIEWER_VAULTS, REVIEWER_VAULTS,
                "reviewer", forbidden_vaults=(PRIVATE_VAULT,), expected_version=self.server_version,
            )
            self._assert_private_boundary(rev_client, REVIEWER_VAULTS)
            self.post_revoke_line_id, self.latest_checksum = self._write_team_observation(
                rev_client,
                "Reviewer unaffected after revocation " + self.post_revoke_marker,
                REVIEWER_CHAIN,
                REVIEWER_OWNERS,
                expected_checksum=self.latest_checksum,
            )
            # Confirm fresh authentication succeeds AND leaves the existing reviewer session alive.
            self._verify_fresh_auth_session(
                "reviewer", REVIEWER_CHAIN, REVIEWER_OWNERS, REVIEWER_VAULTS,
                rev_client, refused_reason="reviewer_interrupted",
            )
        except DrillFailure as err:
            if err.outcome_class == "negative" and err.reason in REVIEWER_INTERRUPT_REASONS:
                raise DrillFailure("negative", "continuity", "reviewer_interrupted",
                                   "unaffected reviewer session was interrupted after rotating builder's credential",
                                   client="reviewer", **err.evidence) from None
            raise

        # 4. Replacement client continues on existing session AND authenticates cleanly on a fresh session.
        new_status = new_client.tool("status", {"verbosity": "detailed"})
        _verify_identity_and_owner(
            new_status, BUILDER_CHAIN, BUILDER_OWNERS, BUILDER_VAULTS, BUILDER_VAULTS,
            "builder_new", forbidden_vaults=(PRIVATE_VAULT,), expected_version=self.server_version,
        )
        # The boundary held before revocation; retiring the previous credential must not
        # have widened what the replacement can read or search.
        self._assert_private_boundary(new_client, BUILDER_VAULTS)
        self._verify_fresh_auth_session(
            "builder_new", BUILDER_CHAIN, BUILDER_OWNERS, BUILDER_VAULTS, new_client,
        )
        post_hit, post_attempts = self._poll_search(new_client, self.post_revoke_marker, TEAM_VAULT,
                                                    self.handoff_note, self.post_revoke_line_id,
                                                    allowed_vaults={TEAM_VAULT})
        _verify_author_record(dig(post_hit, "line", "author"), REVIEWER_CHAIN, REVIEWER_OWNERS, "builder_new")
        final_note = self._read_note_checked(new_client, TEAM_VAULT, self.handoff_note)
        if final_note["loc"]["checksum"] != self.latest_checksum:
            raise DrillFailure("negative", "visibility", "post_revocation_checksum_mismatch",
                               "replacement did not read the latest note after revocation",
                               client="builder_new")
        if _extract_line_id_hash(final_note["text"], self.pre_marker) != [self.pre_line_id]:
            raise DrillFailure("negative", "visibility", "historical_line_missing",
                               "historical line written by revoked credential was missing",
                               client="builder_new")
        pre_lines = [line for line in final_note["lines"] if dig(line, "loc", "line_id") == self.pre_line_id]
        if len(pre_lines) != 1:
            raise DrillFailure("missing_data", "wrong_answer", "missing_line_metadata",
                               "detailed read omitted metadata for the historical pre-rotation line",
                               client="builder_new")
        _verify_author_record(pre_lines[0].get("author"), BUILDER_CHAIN, BUILDER_OWNERS, "builder_new")
        if _extract_line_id_hash(final_note["text"], self.post_revoke_marker) != [self.post_revoke_line_id]:
            raise DrillFailure("negative", "visibility", "post_revocation_line_missing",
                               "replacement did not read reviewer's post-revocation observation",
                               client="builder_new")

        # 5. Both fresh probes have been opened and closed and the replacement has done its
        # last work: the reviewer's ORIGINAL session must still be the same one and answer.
        self._recheck_reviewer_session(rev_client)

        return {
            "old_open_session_status": 401,
            "old_new_session_status": 401,
            "reviewer_uninterrupted": True,
            "surviving_fresh_auth_verified": True,
            "replacement_post_revocation_attempts": post_attempts,
            "historical_attribution_preserved": True,
        }

    def _validate_confirmed_revocation(self):
        """Hold the final listing to a revocation the drill already confirmed.

        Runs whatever happened afterwards: once revocation was confirmed, a final listing
        that shows the previous credential otherwise contradicts it, and the report must
        then give no assurance that the credential was retired.
        """
        if not self.old_credential_revoked:
            return
        old_rec = self.credentials.get("builder_old") or {}
        if old_rec.get("state") != "revoked" or parse_rfc3339(old_rec.get("revoked")) is None:
            self.revocation_contradicted = True
            raise DrillFailure("negative", "revocation", "contradictory_final_state",
                               "final credential listing no longer showed previous credential as revoked",
                               client="builder_old")

    def _validate_final_rotation_states(self):
        """Confirm final on-disk credential states match a clean rotation before reporting pass."""
        old_rec = self.credentials.get("builder_old") or {}
        if old_rec.get("state") != "revoked" or parse_rfc3339(old_rec.get("revoked")) is None:
            raise DrillFailure("negative", "revocation", "contradictory_final_state",
                               "final credential listing no longer showed previous credential as revoked",
                               client="builder_old")
        now = datetime.now(timezone.utc)
        for role in ("builder_new", "reviewer", "seed_owner"):
            rec = self.credentials.get(role) or {}
            state = rec.get("state")
            remaining = expires_in_seconds(rec.get("expires"), now=now)
            if state != "live" or rec.get("revoked") is not None or remaining is None or remaining <= 0:
                raise DrillFailure("negative", "continuity", "contradictory_final_state",
                                   "final credential listing showed %s not cleanly live (state=%s)" % (role, state),
                                   client=role)

    def _run_cleanup(self):
        start = time.monotonic()
        cleanup_failure = None
        all_operational_passed = (self.first_failure is None and not self.interrupted)

        # Refresh on-disk credential states before removing the disposable root.
        if self.root is not None and self.credentials:
            try:
                self._refresh_credential_states()
                self.final_refresh_succeeded = True
                # A confirmed revocation is checked even after a later phase was inconclusive.
                self._validate_confirmed_revocation()
                if all_operational_passed:
                    self._validate_final_rotation_states()
            except DrillFailure as err:
                if all_operational_passed or err.outcome_class == "negative":
                    cleanup_failure = err
            except Exception as exc:
                if all_operational_passed:
                    cleanup_failure = DrillFailure(
                        "missing_data", "internal", "unexpected_" + type(exc).__name__,
                        "unexpected internal error during final credential refresh",
                    )

        # When the drill failed before revocation, perform a final live authenticated check of
        # builder_old before closing sessions so recovery never relies on a stale baseline ping.
        self.final_old_session_ok = False
        if (not self.old_credential_revoked and not all_operational_passed
                and self.root is not None and self.root.is_server_alive()):
            old_client = self.clients.get("builder_old")
            if old_client and old_client.session:
                try:
                    old_client.ping()
                    self.final_old_session_ok = True
                except Exception:
                    self.final_old_session_ok = False

        sessions_closed = 0
        if self.root is not None and self.root.is_server_alive():
            for role in ("builder_new", "reviewer", "seed_owner"):
                client = self.clients.get(role)
                if client and client.session:
                    try:
                        if client.close():
                            sessions_closed += 1
                    except Exception:
                        pass
            if not self.old_credential_revoked:
                old_client = self.clients.get("builder_old")
                if old_client and old_client.session:
                    try:
                        if old_client.close():
                            sessions_closed += 1
                    except Exception:
                        pass

        if self.root is not None:
            info = self.root.cleanup()
        else:
            info = {
                "server_stopped": True,
                "server_exit_code": None,
                "token_files_removed": 0,
                "token_files_total": 0,
                "token_files_retained": [],
                "temp_removed": True,
            }
        info["sessions_closed"] = sessions_closed
        self.cleanup_evidence = info

        entry = {
            "phase": "cleanup",
            "status": "pass",
            "outcome_class": "verified",
            "evidence": info,
            "ms": round((time.monotonic() - start) * 1000),
        }
        if cleanup_failure is not None:
            self._record_failure(entry, "cleanup", cleanup_failure)
        elif (not info["temp_removed"] or not info["server_stopped"]
              or info["token_files_removed"] != info["token_files_total"]):
            failure = DrillFailure("missing_data", "internal", "cleanup_incomplete",
                                   "temporary disposable root, token files, or loopback server were not fully cleaned up")
            self._record_failure(entry, "cleanup", failure)
        elif info["server_exit_code"] not in (None, 0):
            failure = DrillFailure("missing_data", "unavailable", "server_nonzero_exit",
                                   "disposable loopback server exited with non-zero status %s"
                                   % info["server_exit_code"])
            self._record_failure(entry, "cleanup", failure)
        self.phases.append(entry)
        self._log_phase(entry)

    def build_report(self):
        now = datetime.now(timezone.utc)
        creds_out = {}
        for role, rec in sorted(self.credentials.items()):
            creds_out[role] = {
                "id": rec.get("id"),
                "ref": rec.get("ref"),
                "chain": rec.get("chain"),
                "state": rec.get("state"),
                "created": rec.get("created"),
                "expires": rec.get("expires"),
                "expires_in_seconds": expires_in_seconds(rec.get("expires"), now=now),
                "revoked": rec.get("revoked"),
            }

        # A confirmed security failure (e.g. cleanup secret leak) takes precedence over an
        # earlier missing-data outcome so security failures are never downgraded to inconclusive.
        primary_failure = self.security_failure if self.security_failure is not None else self.first_failure
        primary_phase = self.security_failed_phase if self.security_failure is not None else self.first_failed_phase

        if primary_failure is not None and primary_failure.outcome_class == "negative":
            verdict = "fail"
            exit_code = EXIT_FAIL
            outcome_class = "negative"
        elif self.interrupted:
            verdict = "inconclusive"
            exit_code = EXIT_INTERRUPTED
            outcome_class = "missing_data"
        elif primary_failure is None:
            verdict = "pass"
            exit_code = EXIT_PASS
            outcome_class = "verified"
        else:
            verdict = "inconclusive"
            exit_code = EXIT_INCONCLUSIVE
            outcome_class = "missing_data"

        previous_retired = self.old_credential_revoked
        if (primary_failure is not None and primary_phase == "revoke_previous"
                and primary_failure.reason != "peer_state_changed"):
            previous_retired = None
        if self.revocation_contradicted:
            # Revoke output and the final listing disagree: retirement is not assured.
            previous_retired = None

        return {
            "schema": SCHEMA,
            "run": self.run_id,
            "target": "disposable_local",
            "verdict": verdict,
            "outcome_class": outcome_class,
            "exit_code": exit_code,
            "server_version": self.server_version,
            "expiry_window": self.options.expires,
            "credentials": creds_out,
            "phases": self.phases,
            "recovery": build_recovery(
                primary_phase,
                primary_failure,
                self.credentials,
                previous_retired,
                interrupted=self.interrupted,
                final_refresh_ok=self.final_refresh_succeeded,
                final_old_session_ok=self.final_old_session_ok,
                cleanup=self.cleanup_evidence,
            ),
            "cleanup": self.cleanup_evidence,
        }

    def serialize_safe(self, report):
        encoded = json.dumps(report, indent=2)
        if self._contains_secret(encoded):
            redacted = {
                "schema": SCHEMA,
                "run": self.run_id,
                "target": "disposable_local",
                "verdict": "fail",
                "outcome_class": "negative",
                "exit_code": EXIT_FAIL,
                "server_version": None,
                "expiry_window": self.options.expires,
                "credentials": {},
                "phases": [],
                "failure": {
                    "outcome_class": "negative",
                    "kind": "secret_leak",
                    "reason": "secret_leak_detected",
                    "detail": "output safety guard blocked a report containing a secret value",
                },
                "recovery": {
                    "needed": True,
                    "previous_credential_retired": None,
                    "service_impact": "drill report withheld because a secret pattern was detected",
                    "credentials_expiry": {},
                    "steps": ["Inspect the drill and server logs locally without printing tokens."],
                },
                "cleanup": self.cleanup_evidence,
            }
            return json.dumps(redacted, indent=2), EXIT_FAIL
        return encoded, report["exit_code"]


def _interrupt(_signum, _frame):
    raise KeyboardInterrupt


def main(argv=None):
    for sig in INTERRUPTS:
        try:
            if signal.getsignal(sig) != signal.SIG_IGN:
                signal.signal(sig, _interrupt)
        except (OSError, ValueError):
            pass
    try:
        options = parse_args(sys.argv[1:] if argv is None else argv)
    except DrillFailure as err:
        report = {
            "schema": SCHEMA,
            "run": None,
            "target": "disposable_local",
            "verdict": "invalid_arguments",
            "outcome_class": "negative",
            "exit_code": EXIT_USAGE,
            "server_version": None,
            "expiry_window": None,
            "credentials": {},
            "phases": [],
            "failure": err.to_dict(),
            "recovery": {
                "needed": True,
                "previous_credential_retired": False,
                "service_impact": "drill did not start; nothing was created or modified",
                "credentials_expiry": {},
                "steps": ["Run `python3 scripts/credential-drill/drill.py --help` and supply valid flags."],
            },
            "cleanup": None,
        }
        print(json.dumps(report, indent=2), flush=True)
        return EXIT_USAGE

    drill = CredentialDrill(options)
    report = drill.run()
    encoded, exit_code = drill.serialize_safe(report)
    print(encoded, flush=True)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
