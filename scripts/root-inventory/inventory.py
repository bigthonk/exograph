#!/usr/bin/env python3
"""Compare logged write metadata in one explicitly selected vault across local roots."""

import argparse
from contextlib import contextmanager, ExitStack
from datetime import datetime
import hashlib
from itertools import combinations
import json
import os
import re
import stat
import sys
import tomllib
from typing import NamedTuple

LIMIT = 16 << 20  # Per export, log record or snapshot.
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


def history(root, vault, details=None):
    # Snapshot ordinals follow the first occurrence in month/file/line order.
    writes = {}
    with ExitStack() as stack:
        folder = root
        for part in ("vaults", *vault.split("/"), ".exograph", "writes"):
            # Exact spelling matters even on case-insensitive filesystems (7.2).
            require(part in os.listdir(folder))
            folder = stack.enter_context(directory(part, folder))
        for month in sorted(os.listdir(folder)):
            require(re.fullmatch(r"[0-9]{4}-(?:0[1-9]|1[0-2])", month))
            with directory(month, folder) as sessions:
                for name in sorted(os.listdir(sessions)):
                    require(re.fullmatch(r"[a-f0-9]{12}\.jsonl", name))
                    with regular(name, sessions) as log:
                        while line := log.readline(LIMIT + 1):
                            require(len(line) <= LIMIT)
                            obj = parse(line.decode("utf-8"))
                            entry = record(obj, vault, name[:12])
                            if entry:
                                writes[entry] = None
                                if details is not None:
                                    payload = (obj.get("order"), obj.get("lines"))
                                    require(details.setdefault(entry, payload) == payload)
    return writes.keys()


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


def fingerprint(*fields):
    encoded = json.dumps(fields, separators=(",", ":")).encode("ascii")
    return hashlib.sha256(encoded).hexdigest()


def read_text(folder, name):
    with regular(name, folder) as stream:
        raw = stream.read(LIMIT + 1)
    require(len(raw) <= LIMIT)
    return raw.decode("utf-8")


def derived_notes(folder, prefix=""):
    # Walk the selected vault, never a path supplied by a log or a wiki link.
    for name in sorted(os.listdir(folder)):
        if not prefix and name == "sources":
            continue
        info = os.stat(name, dir_fd=folder, follow_symlinks=False)
        require(not stat.S_ISLNK(info.st_mode))
        if stat.S_ISDIR(info.st_mode):
            if name.startswith("."):
                continue
            require("\\" not in name)
            with directory(name, folder) as child:
                yield from derived_notes(child, prefix + name + "/")
        elif name.endswith(".md"):
            require("\\" not in name)
            yield prefix + name, read_text(folder, name)


class Evidence(NamedTuple):
    writes: dict
    notes: dict
    authors: dict

    def digest(self):
        return fingerprint("evidence", list(self.writes.items()),
                           [(path, fingerprint(text)) for path, text in self.notes.items()],
                           self.authors)


def evidence(root, vault):
    details = {}
    history(root, vault, details)
    with ExitStack() as stack:
        folder = root
        for part in ("vaults", *vault.split("/")):
            require(part in os.listdir(folder))
            folder = stack.enter_context(directory(part, folder))
        notes = dict(derived_notes(folder))
        authors = {}
        with directory(".exograph", folder) as meta:
            if "authors" in os.listdir(meta):
                with directory("authors", meta) as records:
                    for name in sorted(os.listdir(records)):
                        if re.fullmatch(r"[a-f0-9]{8}\.md", name):
                            authors[name[:8]] = read_text(records, name)
    return Evidence(details, notes, authors)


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
        identity = None
        writes = None
        digest = None
        try:
            with directory(path) as root:
                info = os.fstat(root)
                identity = (info.st_dev, info.st_ino)
                first = identities.setdefault(identity, n)
                if first != n:
                    selected[key] = first
                    groups[first]["roots"].append(n)
                    continue
                state = "unknown"
                if args.with_notes:
                    captured = evidence(root, args.vault)
                    digest = captured.digest()
                    writes = captured.writes
                else:
                    writes = history(root, args.vault)
                state = "observed"
        except INVALID:
            pass
        selected[key] = n
        group = groups[n] = dict(roots=[n], clients=[], state=state)
        if args.snapshot:
            if args.with_notes:
                group["evidence"] = digest
            group["directory"] = fingerprint("directory", identity) if identity else None
            group["attempts"] = (None if writes is None else
                                 [fingerprint("write", args.vault, w) for w in writes])
        else:
            histories[n] = writes
            group.update(writes=len(writes) if writes is not None else None,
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

    report = dict(groups=list(groups.values()), unmatched=unmatched)
    if args.snapshot:
        report.update(version=2 if args.with_notes else 1, vault=fingerprint("vault", args.vault),
                      capture=os.urandom(16).hex())
    else:
        report["comparisons"] = [compare(i, j, histories[i], histories[j])
                                 for i, j in combinations(groups, 2)]
    return report


def is_digest(value):
    return isinstance(value, str) and re.fullmatch("[a-f0-9]{64}", value)


def read_snapshot(path, vault):
    """Validate the complete input before using any positions or returning fields."""
    with regular(path) as stream:
        raw = stream.read(LIMIT + 1)
    require(len(raw) <= LIMIT)
    data = parse(raw.decode("utf-8"))
    require(set(data) == {"version", "vault", "capture", "groups", "unmatched"})
    require(type(data["version"]) is int and data["version"] in (1, 2))
    require(data["vault"] == fingerprint("vault", vault))
    require(isinstance(data["capture"], str) and re.fullmatch("[a-f0-9]{32}", data["capture"]))
    require(isinstance(data["groups"], list) and data["groups"])
    require(isinstance(data["unmatched"], list))
    roots, clients, directories = [], [], set()
    for group in data["groups"]:
        fields = {"roots", "clients", "state", "directory", "attempts"}
        if data["version"] == 2:
            fields.add("evidence")
        require(isinstance(group, dict) and set(group) == fields)
        require(isinstance(group["roots"], list) and group["roots"])
        require(isinstance(group["clients"], list))
        roots.extend(group["roots"])
        clients.extend(group["clients"])
        state, key, attempts = group["state"], group["directory"], group["attempts"]
        require(state in ("observed", "unavailable", "unknown"))
        if data["version"] == 2:
            require(is_digest(group["evidence"]) if state == "observed"
                    else group["evidence"] is None)
        if state == "unavailable":
            require(key is None)
        else:
            require(is_digest(key) and key not in directories)
            directories.add(key)
        if state == "observed":
            require(isinstance(attempts, list) and all(map(is_digest, attempts)))
            require(len(set(attempts)) == len(attempts))
        else:
            require(attempts is None)
    for item in data["unmatched"]:
        require(isinstance(item, dict) and set(item) == {"client", "state"})
        require(item["state"] in ("unknown", "unselected", "no_named_entry"))
        clients.append(item["client"])
    for numbers in (roots, clients):
        require(all(type(n) is int for n in numbers))
        require(sorted(numbers) == list(range(1, len(numbers) + 1)))
    return data


def changes(args):
    before, after = (read_snapshot(path, args.vault) for path in args.compare)
    require(before["capture"] != after["capture"])
    baseline = {g["directory"]: g for g in before["groups"] if g["directory"]}
    selected = {n: g for g in after["groups"] for n in g["roots"]}
    require(args.old in selected and args.current in selected and args.old != args.current)
    old, current = selected[args.old], selected[args.current]
    relation = "unknown"
    if old["directory"] and current["directory"]:
        relation = "alias" if old is current else "distinct"
    report = dict(relation=relation, unmatched=after["unmatched"])
    has_exports = bool(after["unmatched"] or any(g["clients"] for g in after["groups"]))
    incomplete = any(c["state"] != "no_named_entry" for c in after["unmatched"])
    for role, here, peer in (("old", old, current), ("current", current, old)):
        prior = baseline.get(here["directory"], {})
        other = baseline.get(peer["directory"], {})
        side = dict(roots=here["roots"], state=here["state"],
                    clients=here["clients"] if has_exports else None,
                    before_roots=prior.get("roots"), before_state=prior.get("state", "unmatched"),
                    new_only=None, missing_from_peer=None)
        report[role] = side
        if any(g.get("state") != "observed" for g in (here, peer, prior, other)):
            incomplete = True
            continue
        # Partition newly one-sided identities. Losing a shared log on the
        # peer must not be presented as a new write here.
        exclusive = set(here["attempts"]) - set(peer["attempts"])
        lost = exclusive.intersection(other["attempts"])
        new = exclusive.difference(prior["attempts"], lost)
        for name, ids in (("new_only", new), ("missing_from_peer", lost)):
            side[name] = [n for n, key in enumerate(here["attempts"], 1) if key in ids]
    return report, incomplete


def save_plan(path, groups, plan):
    parent, name = os.path.split(path_key(path))
    parent = os.path.realpath(parent, strict=True)
    # Check identities, including aliases and case-insensitive directory names.
    excluded = {group["directory"] for group in groups}
    ancestor = parent
    while True:
        info = os.stat(ancestor)
        require(fingerprint("directory", (info.st_dev, info.st_ino)) not in excluded)
        if ancestor == "/":
            break
        ancestor = os.path.dirname(ancestor)
    with directory(parent) as folder:
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=folder)
        with os.fdopen(fd, "w", encoding="ascii") as stream:
            print(json.dumps(plan, indent=2), file=stream)


def preview(args):
    # -I omits even the script's own directory. Load only our sibling module.
    sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
    import recovery

    snapshot = read_snapshot(args.preview, args.vault)
    groups = {n: g for g in snapshot["groups"] for n in g["roots"]}
    require(snapshot["version"] == 2 and args.old in groups and args.current in groups)
    old, current = groups[args.old], groups[args.current]
    require(old is not current and args.root and len(args.root) == 2 and not args.client)
    require(args.attempt and args.attempt > 0 and args.plan)
    if old["attempts"] is not None:
        require(args.attempt <= len(old["attempts"]))
    live = []
    for path, group in zip(args.root, (old, current)):
        path_key(path)
        if group["state"] != "observed":
            return dict(state="unknown", plan=False), True
        try:
            with directory(path) as root:
                info = os.fstat(root)
                if group["directory"] != fingerprint("directory", (info.st_dev, info.st_ino)):
                    return dict(state="drift", plan=False), True
                data = evidence(root, args.vault)
                attempts = [fingerprint("write", args.vault, w) for w in data.writes]
                if group["evidence"] != data.digest() or group["attempts"] != attempts:
                    return dict(state="drift", plan=False), True
                live.append(data)
        except INVALID:
            return dict(state="unknown", plan=False), True
    state, plan = recovery.compare(*live, args.attempt)
    if plan:
        plan.update(vault=args.vault, capture=snapshot["capture"], old=args.old,
                    current=args.current, attempt=args.attempt, evidence=current["evidence"])
        save_plan(args.plan, snapshot["groups"], plan)
    return dict(state=state, plan=bool(plan)), state in ("unknown", "incomplete_provenance")


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # argparse's default message can quote the offending value.
        self.exit(2, "Invalid arguments. See --help.\n")


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--snapshot", action="store_true", help="emit a private comparison snapshot")
    parser.add_argument("--with-notes", action="store_true",
                        help="also fingerprint derived notes, authors and log lines for preview")
    modes.add_argument("--preview", metavar="AFTER",
                       help="verify one attempt using two --root paths, old then current")
    parser.add_argument("--attempt", type=int, help="one old attempt number for preview")
    parser.add_argument("--plan", help="fresh absolute private review file for missing observations")
    modes.add_argument("--compare", nargs=2, metavar=("BEFORE", "AFTER"),
                       help="read only these two snapshots")
    parser.add_argument("--old", type=int, help="previous root number in AFTER")
    parser.add_argument("--current", type=int, help="intended root number in AFTER")
    parser.add_argument("--root", action="append", help="absolute local path, repeatable")
    parser.add_argument("--vault", action="append", required=True, help="one authorized vault ID, e.g. org")
    parser.add_argument("--client", action="append", default=[], help="JSON or TOML export, repeatable")
    args = parser.parse_args()
    if len(args.vault) != 1 or not VAULT.fullmatch(args.vault[0]):
        parser.error("vault")
    args.vault = args.vault[0]
    try:
        require(not args.with_notes or args.snapshot)
        require(args.preview or (args.attempt is None and args.plan is None))
        if args.preview is not None:
            report, incomplete = preview(args)
        elif args.compare:
            require(not args.root and not args.client and args.old and args.current)
            report, incomplete = changes(args)
        else:
            require(args.root and args.old is None and args.current is None)
            report = inventory(args)
            incomplete = (any(g["state"] != "observed" for g in report["groups"]) or
                          any(c["state"] != "no_named_entry" for c in report["unmatched"]))
        output = json.dumps(report, indent=2)
        require(not args.snapshot or len(output) + 1 <= LIMIT)
    except INVALID:
        parser.error("input")
    print(output)
    return int(incomplete)


if __name__ == "__main__":
    sys.exit(main())
