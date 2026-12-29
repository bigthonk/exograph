"""Read the published retry fixture's premises and permission in one local vault."""

from datetime import UTC, datetime
import json
from pathlib import Path
import re
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "exploration"))
try:
    import collect
    from explore import require, unique_object
finally:
    sys.path.pop(0)


class Stale(Exception):
    """Positive evidence against using this approval."""


class Unavailable(Exception):
    """No complete answer for this reader."""


def scope(args):
    require(re.fullmatch(r"org|(?:person|agent|team)/[a-z0-9][a-z0-9-]*", args.vault))
    return dict(root=str(args.current_root.resolve(strict=True)), vault=args.vault,
                chain=args.principals + [args.actor])


def plain(entry):
    """read_note gives each entry's whole line. Only its pointers matter here."""
    _, category, text, line = entry
    return category, text, line["pointers"]


def snapshot(call, vault, view):
    # read_note checks the search and detailed read against each other and
    # the physical lines, including dates, checksums, line IDs and replacements.
    pins = {}
    for row in view["evidence"]:
        project = row["project"]
        _, entries = collect.read_note(call, vault, project)
        if len(entries) != 2:
            raise Stale
        marker, finding = entries
        expected = "{seq} {trigger} {symptom}".format(**row)
        if plain(marker) != ("project", project, []) or plain(finding) != ("finding", expected, []):
            raise Stale
        pins[row["ref"]] = finding[0]

    _, entries = collect.read_note(call, vault, "permission")
    if len(entries) != 1:
        raise Stale
    entry, = entries
    category, text, pointers = plain(entry)
    request = view["request"]
    operation = f"run {request['test_id']} {request['id']}"
    action, _, expires = text.rpartition(" ")
    if category != "allow" or action != operation or pointers != []:
        raise Stale
    return dict(premises=pins, permission=entry[0], operation=operation, expires=expires)


def check_expiry(pins):
    try:
        expires = pins["expires"]
        require(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", expires))
        end = datetime.fromisoformat(expires)
    except ValueError:
        raise Stale from None
    if datetime.now(UTC) >= end:
        raise Stale


def read(binary, reader, view):
    """A completed attempt needs only access to replay its local receipt."""
    vault, chain = reader["vault"], reader["chain"]
    command = [binary.resolve(), "call", "--root", reader["root"], "--as", chain[-1]]
    for principal in chain[:-1]:
        command.extend(["--for", principal])
    deadline = time.monotonic() + 10

    def call(tool, params):
        remaining = deadline - time.monotonic()
        require(remaining > 0)
        run = subprocess.run([*command, tool, json.dumps(params)], stdin=subprocess.DEVNULL,
                             capture_output=True, timeout=remaining, check=True)
        body = collect.checked(json.loads(run.stdout, object_pairs_hook=unique_object))
        # Distinguish a known withdrawal (including one from another note)
        # from an absent, incomplete or denied answer. Never echo either.
        if body.get("superseded") or any(hit.get("superseded_by") for hit in body.get("hits", [])):
            raise Stale
        return body

    def access():
        status = call("status", {})
        server = status["server"]
        require(server["chain"] == chain and "config_error" not in server)
        require(isinstance(server["vaults"], list) and vault in server["vaults"])
        require(status["vault"]["skipped"] == {"oversize": 0, "unreadable": 0})

    try:
        access()
        if view is None:
            return None
        pins = snapshot(call, vault, view)
        require(snapshot(call, vault, view) == pins)
        access()
        require(time.monotonic() <= deadline)
        return pins
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError,
            IndexError, AttributeError, RecursionError):
        raise Unavailable from None
