"""Compare requested workflows for reviewed local Exograph launch paths."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile

import check

sys.path.insert(0, str(Path(__file__).resolve().parent / "reconcile-append"))
import probe as recovery

DEFAULTS = {case.name: case for case in check.CASES}
WORKFLOWS = (*DEFAULTS, check.CODEX.name, recovery.COMMAND)


def identity(path):
    """Follow the supplied launch path each time, including symlink aliases.

    The path is the text the client would launch. pathlib would drop a final
    "/" or "/." that makes the system refuse to run a file (ENOTDIR).
    """
    try:
        before = os.stat(path)
        if not stat.S_ISREG(before.st_mode) or not os.access(path, os.X_OK):
            return None
        with open(path, "rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        after = os.stat(path)
        if os.path.samestat(before, after) and before.st_ctime_ns == after.st_ctime_ns:
            return digest, after.st_dev, after.st_ino, after.st_ctime_ns
    except OSError:
        pass
    return None


def failure(names, status, step):
    return {name: dict(workflow=name, status=status, step=step) for name in names}


def exercise(binary, names):
    # One version and at most one top-level help call. A broken top-level
    # help must not hide either of the separately dispatched Cargo commands.
    rows = {}
    try:
        version = check.version_of(binary, isolated=True)
    except check.Stop as problem:
        # The standalone recovery probe treats the version as informational.
        version = None
        rows.update(failure(names - {recovery.COMMAND}, problem.status, problem.step))

    commands = ()
    standard = (names & DEFAULTS.keys()) - rows.keys()
    if standard:
        try:
            commands = check.advertised_commands(binary)
        except check.Stop as problem:
            rows.update(failure(standard, problem.status, problem.step))
        except OSError:
            rows.update(failure(standard, "missing_prerequisite", "help setup"))

    for name in WORKFLOWS:
        if name not in names or name in rows:
            continue
        try:
            if name == check.CODEX.name:
                check.probe_codex(binary)
                check.smoke(check.CODEX, binary, ())
            elif name == recovery.COMMAND:
                recovery.exercise(binary)
            else:
                check.smoke(DEFAULTS[name], binary, commands)
            rows[name] = dict(workflow=name, status="pass")
        except check.Stop as problem:
            rows.update(failure([name], problem.status, problem.step))
        except (OSError, RuntimeError):
            rows.update(failure([name], "missing_prerequisite", "smoke setup"))
    return version, rows


def copy_verified(paths, digest, binary):
    # An earlier group may have finished after one of these paths moved.
    # Try another reviewed source before giving up on the whole group.
    for path in paths:
        try:
            if not os.path.isfile(path) or not os.access(path, os.X_OK):
                continue
            binary.unlink(missing_ok=True)
            shutil.copyfile(path, binary)
            binary.chmod(0o500)
            snapshot = identity(binary)
            if snapshot and snapshot[0] == digest:
                return snapshot
        except OSError:
            continue
    return None


def probe(paths, digest, names):
    # Never follow a changing launch path from one invocation to the next.
    # Test a private copy of the reviewed bytes, then check it too.
    try:
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp).resolve() / "exograph"
            snapshot = copy_verified(paths, digest, binary)
            if not snapshot:
                return None, failure(names, "missing_prerequisite", "executable copy")
            result = exercise(binary, names)
            if identity(binary) == snapshot:
                return result
    except (OSError, RuntimeError):
        return None, failure(names, "missing_prerequisite", "probe setup")
    return None, failure(names, "inconclusive", "binary changed")


def guidance(row, passing):
    if row["workflow"] in (check.CODEX.name, "installed-handoff"):
        row["simulated_recall"] = "pass" if row["status"] == "pass" else "unknown"
    if row["status"] == "pass":
        return
    if row["status"] == "unavailable_command":
        row["passing_binary_labels"] = passing.get(row["workflow"], [])
        if row["workflow"] == check.CODEX.name:
            row["fallback"] = ("Keep registration unchanged. After verifying the connection, "
                               "use manual ask-first guidance in examples/memory-workflow/WORKFLOW.md.")
        elif row["workflow"] == recovery.COMMAND:
            row["fallback"] = "Stop for manual review of uncertain writes. Never retry automatically."
        else:
            row["fallback"] = "Build the portable checkout and repeat this check before switching."
    else:
        row["next_step"] = "Check the reported step and rerun with a stable launch and the same access."


def compare(entries):
    head = check.checkout_head()
    paths = {path for _, path, _ in entries}
    initial = {path: identity(path) for path in paths}
    groups = {}
    for _, path, names in entries:
        if key := initial[path]:
            sources, requested = groups.setdefault(key[0], ([], set()))
            if path not in sources:
                sources.append(path)
            requested.update(names)
    reports = {digest: probe(sources, digest, names) for digest, (sources, names) in groups.items()}

    current = {path: identity(path) for path in paths if initial[path]}
    clients = []
    passing = {}
    for label, path, names in entries:
        key = initial[path]
        version = digest = None
        if key is None:
            rows = failure(names, "missing_prerequisite", "binary")
        elif current[path] != key:
            rows = failure(names, "inconclusive", "binary changed")
        else:
            digest = key[0]
            version, rows = reports[digest]
        results = [rows[name].copy() for name in names]
        for row in results:
            if row["status"] == "pass":
                passing.setdefault(row["workflow"], []).append(label)
        clients.append(dict(label=label, binary_sha256=digest, version=version, results=results,
                            connection="unverified", observed_client_behavior="unverified"))
    for client in clients:
        for row in client["results"]:
            guidance(row, passing)
    return dict(checkout_head=head, clients=clients)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--client", nargs=3, action="append", required=True,
                        metavar=("LABEL", "ABSOLUTE_PATH", "WORKFLOWS"),
                        help="repeat with unique labels and comma-separated names from "
                             + ", ".join(WORKFLOWS))
    args = parser.parse_args()
    if os.name != "posix" or sys.version_info < (3, 11):
        parser.error("requires POSIX and Python 3.11+")
    entries = []
    labels = set()
    for label, path, requested in args.client:
        if label in labels or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", label):
            parser.error("use unique short client labels, e.g. codex-local")
        labels.add(label)
        if not os.path.isabs(path):
            parser.error("give an absolute path to a trusted local executable")
        names = [name.strip() for name in requested.split(",")]
        if len(set(names)) != len(names) or not set(names).issubset(WORKFLOWS):
            parser.error("select distinct workflows from " + ", ".join(WORKFLOWS))
        # Keep the launch path as given for every file check.
        entries.append((label, path, names))
    report = compare(entries)
    print(json.dumps(report, indent=2))
    return int(any(row["status"] != "pass" for client in report["clients"] for row in client["results"]))


if __name__ == "__main__":
    sys.exit(main())
