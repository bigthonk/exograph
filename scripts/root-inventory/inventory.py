#!/usr/bin/env python3
"""Compare logged write metadata in one explicitly selected vault across local roots."""

import argparse
from contextlib import contextmanager, ExitStack
from datetime import datetime
from itertools import combinations
import json
import os
import re
import stat
import sys
import tomllib
from typing import NamedTuple

LIMIT = 16 << 20  # Per export or log record.
INVALID = (OSError, ValueError, RecursionError, OverflowError)
VAULT = re.compile(r"org|(?:team|person|agent)/[a-z0-9][a-zA-Z0-9-]*")
CHECKSUM = re.compile(r"sha256:[a-f0-9]{64}")
WRITE_ID = re.compile(r"[a-f0-9]{12}\.[1-9][0-9]*")


def require(condition):
    if not condition:
        raise ValueError


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def parse(text):
    obj = json.loads(text, object_pairs_hook=unique)
    require(isinstance(obj, dict))
    return obj


@contextmanager
def directory(name, parent=None):
    # Only the root itself is an operator-selected alias. Open each subsequent
    # component relative to an already open directory and never follow links.
    flags = os.O_RDONLY | os.O_DIRECTORY
    if parent is not None:
        flags |= os.O_NOFOLLOW
    fd = os.open(name, flags, dir_fd=parent)
    try:
        if parent is not None:
            require(os.fstat(fd).st_dev == os.fstat(parent).st_dev)
        yield fd
    finally:
        os.close(fd)


@contextmanager
def regular(name, parent=None):
    info = os.stat(name, dir_fd=parent, follow_symlinks=False)
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    if parent is not None:
        require(info.st_dev == os.fstat(parent).st_dev)
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    with os.fdopen(fd, "rb") as stream:
        opened = os.fstat(fd)
        require(os.path.samestat(info, opened) and opened.st_nlink == 1)
        yield stream


class Write(NamedTuple):
    id: str
    time: str
    author: str
    note: str
    before: str | None
    after: str


def record(obj, vault, session):
    """Keep only the fields used to identify and compare logged attempts."""
    require(type(obj.get("v")) is int and obj["v"] == 1)
    identifier = obj.get("write", obj.get("id"))
    require(isinstance(identifier, str) and WRITE_ID.fullmatch(identifier)
            and identifier[:12] == session and int(identifier[13:]) < 2**64)
    if "write" in obj:
        # Cross-vault read-set continuation (contract 5.2), never a write.
        require("id" not in obj and "note" not in obj and isinstance(obj.get("notes"), list))
        return None
    require(obj.get("vault") == vault and obj.get("session") == session)
    if "order" in obj:
        require(type(obj["order"]) is int and 1 <= obj["order"] <= 2**53)
    for key in ("time", "author", "note", "after"):
        require(isinstance(obj.get(key), str) and obj[key])
    require(re.fullmatch(r"[a-f0-9]{8}", obj["author"]))
    require(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", obj["time"]))
    datetime.fromisoformat(obj["time"])
    require(CHECKSUM.fullmatch(obj["after"]) and "before" in obj)
    before = obj["before"]
    require(before is None or isinstance(before, str) and CHECKSUM.fullmatch(before))
    return Write(obj["id"], obj["time"], obj["author"], obj["note"], before, obj["after"])


def history(root, vault):
    writes = set()
    with ExitStack() as stack:
        folder = root
        for part in ("vaults", *vault.split("/"), ".exograph", "writes"):
            # Exact spelling matters even on case-insensitive filesystems (7.2).
            require(part in os.listdir(folder))
            folder = stack.enter_context(directory(part, folder))
        for month in os.listdir(folder):
            require(re.fullmatch(r"[0-9]{4}-(?:0[1-9]|1[0-2])", month))
            with directory(month, folder) as sessions:
                for name in os.listdir(sessions):
                    require(re.fullmatch(r"[a-f0-9]{12}\.jsonl", name))
                    with regular(name, sessions) as log:
                        while line := log.readline(LIMIT + 1):
                            require(len(line) <= LIMIT)
                            entry = record(parse(line.decode("utf-8")), vault, name[:12])
                            if entry:
                                writes.add(entry)
    return writes


def path_key(path):
    # No stat, resolve, expansion or probing of paths from an export.
    require(isinstance(path, str) and path.startswith("/") and not path.startswith("//")
            and ".." not in path.split("/") and "\0" not in path)
    return os.path.normpath(path)


def client(path):
    """One exported registration per file. None means a known absent named entry."""
    with regular(path) as stream:
        raw = stream.read(LIMIT + 1)
    require(len(raw) <= LIMIT)
    text = raw.decode("utf-8")
    if path.endswith(".toml"):
        servers = tomllib.loads(text).get("mcp_servers")
    else:
        obj = parse(text)
        servers = obj["mcpServers"] if "mcpServers" in obj else {"exograph": obj}
    require(isinstance(servers, dict))
    if "exograph" not in servers:
        return None
    server = servers["exograph"]
    require(isinstance(server, dict) and server.get("enabled", True) is True)
    server = server.get("transport", server)
    require(isinstance(server, dict) and "url" not in server
            and server.get("type", "stdio") == "stdio")
    command = server.get("command")
    args = server.get("args")
    require(isinstance(command, str) and os.path.basename(command) == "exograph")
    require(isinstance(args, list) and args and all(isinstance(a, str) for a in args))
    require(args[0] in ("serve", "ui", "call"))
    roots = []
    # Like exo_cli::parse_args, consume values even when they resemble flags.
    tokens = iter(args[1:])
    for token in tokens:
        flag, inline, value = token.partition("=")
        if flag == "--":
            break
        require(flag not in ("--help", "-h"))
        if flag in ("--root", "--as", "--agent", "--for", "--allowed-host", "--http", "--port"):
            if not inline:
                value = next(tokens, None)
                require(value is not None)
            if flag == "--root":
                roots.append(value)
    if roots:
        require(len(roots) == 1)
        return path_key(roots[0])
    env = server.get("env")
    require(isinstance(env, dict))
    return path_key(env.get("EXOGRAPH_ROOT"))


def compare(left, right, a, b):
    result = dict(left=left, right=right, shared_notes=None, shared_writes=None,
                  left_only=None, right_only=None, divergent_notes=None)
    if a is not None and b is not None:
        shared = {w.note for w in a} & {w.note for w in b}
        # Different logged outcomes on both sides for the same note. A copy
        # with extra writes on only one side is a one-sided difference.
        outcomes_a = {(w.note, w.after) for w in a}
        outcomes_b = {(w.note, w.after) for w in b}
        forks = ({note for note, _ in outcomes_a - outcomes_b}
                 & {note for note, _ in outcomes_b - outcomes_a})
        result.update(shared_notes=len(shared), shared_writes=len(a & b),
                      left_only=len(a - b), right_only=len(b - a), divergent_notes=len(forks))
    return result


def inventory(args):
    groups = {}
    histories = {}
    identities = {}
    selected = {}
    unmatched = []
    paths = [(path, path_key(path)) for path in args.root]
    for n, (path, key) in enumerate(paths, 1):
        if key in selected:
            groups[selected[key]]["roots"].append(n)
            continue
        state = "unavailable"
        writes = None
        try:
            with directory(path) as root:
                info = os.fstat(root)
                first = identities.setdefault((info.st_dev, info.st_ino), n)
                if first != n:
                    selected[key] = first
                    groups[first]["roots"].append(n)
                    continue
                state = "unknown"
                writes = history(root, args.vault)
                state = "observed"
        except INVALID:
            pass
        selected[key] = n
        histories[n] = writes
        groups[n] = dict(roots=[n], clients=[], state=state,
                         writes=len(writes) if writes is not None else None,
                         last_logged_utc=max(w.time for w in writes) if writes else None)

    for n, path in enumerate(args.client, 1):
        try:
            key = client(path)
            if key in selected:
                groups[selected[key]]["clients"].append(n)
                continue
            state = "no_named_entry" if key is None else "unselected"
        except INVALID:
            state = "unknown"
        unmatched.append(dict(client=n, state=state))

    pairs = [compare(i, j, histories[i], histories[j]) for i, j in combinations(groups, 2)]
    return dict(groups=list(groups.values()), unmatched=unmatched, comparisons=pairs)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's default message can quote the offending value.
        self.exit(2, "Invalid arguments. See --help.\n")


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", action="append", required=True, help="absolute local path, repeatable")
    parser.add_argument("--vault", action="append", required=True, help="one authorized vault ID, e.g. org")
    parser.add_argument("--client", action="append", default=[], help="JSON or TOML export, repeatable")
    args = parser.parse_args()
    if len(args.vault) != 1 or not VAULT.fullmatch(args.vault[0]):
        parser.error("vault")
    args.vault = args.vault[0]
    try:
        report = inventory(args)
    except INVALID:
        parser.error("input")
    print(json.dumps(report, indent=2))
    return int(any(g["state"] != "observed" for g in report["groups"]) or
               any(c["state"] != "no_named_entry" for c in report["unmatched"]))


if __name__ == "__main__":
    sys.exit(main())
