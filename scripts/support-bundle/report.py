#!/usr/bin/env python3
"""Preview a local Exograph support report. Never forward a child diagnostic."""

import argparse
import json
import os
import re
import secrets
import subprocess
import sys

NAME = r"[a-z0-9][A-Za-z0-9-]*"
VAULT = re.compile(r"org|(?:team|person|agent)/" + NAME)


def probe(command):
    try:
        return subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None


def release(value):
    # No arbitrary prerelease or build strings.
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,5}(\.[0-9]{1,5}){2}", value):
        return value
    return None


def cli_version(binary):
    result = probe([binary, "--version"])
    if result and result.returncode == 0:
        match = re.fullmatch(rb"exograph ([0-9.]+)\n?", result.stdout)
        if match:
            return release(match[1].decode("ascii"))
    return None


def counts(body):
    vault = body.get("vault")
    skipped = vault.get("skipped") if isinstance(vault, dict) else None
    out = {}
    for source, fields in (
        (body.get("totals"), ("repos", "behind")),
        (vault, ("notes", "lines", "defects", "drifted", "rejected_authors")),
        (skipped, ("oversize", "unreadable")),
    ):
        for field in fields:
            value = source.get(field) if isinstance(source, dict) else None
            out[field] = value if type(value) is int and 0 <= value < 2**64 else None
    return out


def access(server, person):
    read, write = server.get("vaults"), server.get("write_vaults")
    for names in (read, write):
        if not isinstance(names, list):
            return None
        if not all(isinstance(v, str) and VAULT.fullmatch(v) for v in names):
            return None
        if len(names) != len(set(names)):
            return None

    # Keep overlap, not the server's alphabetical ordering or any stable identifiers.
    labels = {name: secrets.token_hex(12) for name in set(read + write)}
    private = person.replace(":", "/", 1)
    return {
        "read": sorted(labels[name] for name in read),
        "write": sorted(labels[name] for name in write),
        "private_writable": private in write,
        "private_default": write[:1] == [private],
    }


def failure(error):
    if isinstance(error, dict):
        code = error.get("code")
        if code in ("refused", "invalid_argument", "not_indexed", "internal"):
            message = error.get("message")
            if code == "internal" and isinstance(message, str) and message.startswith("config:"):
                return "config"
            return code
    return "error"


def unique(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError
    return fields


def status(args, report):
    result = probe([args.binary, "call", "--root", args.root, "--as", args.agent,
                    "--for", args.person, "status", "{}"])
    if result is None or not result.stdout:
        return "unavailable"
    try:
        body = json.loads(result.stdout.decode("utf-8"), object_pairs_hook=unique)
    except (ValueError, RecursionError):
        return "malformed"
    if not isinstance(body, dict):
        return "malformed"
    if "error" in body:
        return failure(body["error"])
    server = body.get("server")
    if result.returncode or not isinstance(server, dict):
        return "malformed"
    config_error = server.get("config_error")
    if config_error is not None:
        return "config" if isinstance(config_error, str) and config_error else "partial"

    # A truncated list cannot establish absence. Never retry with another caller.
    if body.get("cut", False) is not False or server.get("cut", False) is not False:
        return "partial"
    chain, trust = server.get("chain"), server.get("identity_trust")
    if (not isinstance(chain, list) or not chain
            or not all(isinstance(v, str) and v for v in chain)
            or not isinstance(trust, str) or not trust):
        return "partial"
    if chain != [args.person, args.agent] or trust != "local":
        return "mismatch"
    reach = access(server, args.person)
    if reach is None:
        return "partial"
    report["access"] = reach
    report["server_version"] = release(server.get("version"))
    report["counts"] = counts(body)
    if None in report["counts"].values() or report["server_version"] is None:
        return "partial"
    return "ok"


def diagnostic(message):
    # print(file=None) falls back to stdout when the caller closed stderr.
    if sys.stderr is not None:
        print(message, file=sys.stderr, flush=True)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's normal diagnostic can quote any argument.
        diagnostic("Invalid arguments. See --help.")
        self.exit(2)


class Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error("repeated option")
        setattr(namespace, self.dest, values)


def main():
    parser = Parser(prog="report.py", description=__doc__, allow_abbrev=False)
    parser.add_argument("--binary", required=True, action=Once, help="absolute executable path")
    parser.add_argument("--root", required=True, action=Once, help="absolute root path")
    parser.add_argument("--as", dest="agent", required=True, action=Once, metavar="agent:NAME")
    parser.add_argument("--for", dest="person", required=True, action=Once, metavar="person:NAME")
    parser.add_argument("--save", action=Once, metavar="NEW_FILE",
                        help="ask before creating a private file")
    args = parser.parse_args()
    if not (os.path.isabs(args.root) and os.path.isabs(args.binary)
            and re.fullmatch("agent:" + NAME, args.agent)
            and re.fullmatch("person:" + NAME, args.person)):
        parser.error("expected absolute paths and a single local delegation")

    if sys.stdout is None:
        sys.exit("Preview unavailable.")
    report = {"transport": "local-call", "cli_version": cli_version(args.binary),
              "server_version": None, "counts": None, "access": None}
    report["status"] = status(args, report)
    preview_and_save(report, args.save)


def preview_and_save(report, destination):
    preview = (json.dumps(report, indent=2, sort_keys=True) + "\n").encode("ascii")
    sys.stdout.buffer.write(preview)
    sys.stdout.buffer.flush()
    if destination is not None:
        diagnostic("Type save to create the file, or press Return to cancel.")
        if sys.stdin is None or sys.stdin.buffer.readline(6) != b"save\n":
            diagnostic("Cancelled.")
            return
        fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as out:
            out.write(preview)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyboardInterrupt):
        sys.exit("Could not complete the report.")
