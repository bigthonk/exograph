#!/usr/bin/env python3
"""Watch a few decision lines with local, one-shot MCP reads. See README.md."""
import argparse
from collections import Counter
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "decision-record"))
import record  # noqa: E402

MAX_WATCHES = 32
MAX_STATE = 512 * 1024
MAX_LINES = 64
MAX_CHANGES = 128
REFERENCE = re.compile(r"(org|(?:team|person|agent)/[a-z0-9][a-z0-9-]*):(.+\.md)#\^([a-f0-9]{12})")
POINTER = re.compile(r"\[\[([^\[\]|]+?)#\^([a-f0-9]{12})\s*(?:\|[^\[\]]*)?\]\]")


def require(complete):
    if not complete:
        raise record.Stop("unavailable")


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def ref(key):
    return "%s:%s#^%s" % key


def parse(value):
    match = REFERENCE.fullmatch(value)
    require(match and len(value.encode()) <= 1024 and "\ufffd" not in value)
    return match.groups()


def readable_vaults(client):
    status = client.must("status")
    server = status["server"]
    skipped = status["vault"]["skipped"]
    require(not record.was_cut(status) and not server.get("config_error")
            and server["chain"] == client.chain
            and skipped["unreadable"] == skipped["oversize"] == 0)
    return server["vaults"]


def relations(client, key):
    vault, path, ident = key
    args = dict(vault=vault, note=path, line_id=ident, direction="both",
                kind=["relation"], limit=100)
    for _ in range(8):
        page = client.must("links", **args)
        require(not record.was_cut(page) and vault in page["vaults"])
        yield from page["edges"]
        if page["more"] is False:
            return
        args["cursor"] = page["cursor"]
        require(args["cursor"])
    raise record.Stop("too many pages")


def read_line(client, key, notes):
    vault, path, ident = key
    if path not in notes:
        body = client.must("read", vault=vault, note=path, verbosity="detailed", max_lines=2000)
        loc = body["loc"]
        require(vault in body["vaults"] and body["truncated"] is False and not record.was_cut(body)
                and (loc["vault"], loc["note"]) == (vault, path))
        notes[path] = body
    body = notes[path]
    obs = next((o for o in body.get("lines", []) if record.key_of(o["loc"]) == key), None)
    require(obs and obs["loc"]["checksum"] == body["loc"]["checksum"])
    number = obs["loc"]["lines"][0]
    rows = record.lines_of(body["text"])
    require(1 <= number <= len(rows))
    text = rows[number - 1]
    require("\ufffd" not in text and record.line_id(text) == ident)
    return obs, text


def snapshot(client, start):
    """Walk dependencies outwards and reviews inwards, including reviews of reviews."""
    notes, lines, edges = {}, {}, set()
    revisions = {}

    def check_revision(loc):
        require(revisions.setdefault(loc["note"], loc["checksum"]) == loc["checksum"])

    todo = [start]
    while todo:
        key = todo.pop()
        if key in lines:
            continue
        require(len(lines) < MAX_LINES)
        obs, text = read_line(client, key, notes)
        check_revision(obs["loc"])
        lines[key] = obs, text
        replaced_by, outgoing = set(), set()
        for edge in relations(client, key):
            a, b = edge["from"], edge["to"]
            if "line_id" not in b:
                continue
            require(a["vault"] == b["vault"] == start[0])
            name = edge["name"]
            if "line_id" not in a:
                # A plain relation has no observation we can follow or attribute.
                require(name not in ("supersedes", "contradicts"))
                continue
            source, target = record.key_of(a), record.key_of(b)
            require(key in (source, target))
            if source == key:
                check_revision(a)
                outgoing.add(target)
                if name == "mentions":
                    check_revision(b)
                    edges.add(("dependency", target, key))
                    todo.append(target)
            if target == key and name in ("supersedes", "contradicts"):
                check_revision(a)
                check_revision(b)
                if name == "supersedes":
                    replaced_by.add(source)
                edges.add((name, source, key))
                todo.append(source)
            require(len(edges) <= MAX_CHANGES)
        # links coalesces repeated pointers and omits unresolved ones. Two different
        # names for the same ID still need separate evidence of resolution.
        pointers = set(POINTER.findall(text))
        require(Counter(ident for _, ident in pointers) <= Counter(t[2] for t in outgoing))
        require(replaced_by == {record.key_of(x) for x in obs.get("superseded_by", [])})

    changes = [describe("watch", start, None, lines)]
    for name, source, target in sorted(edges):
        changes.append(describe(name, source, target, lines))
    return changes


def describe(kind, key, target, lines):
    obs, text = lines[key]
    start = obs.get("valid", {}).get("from")
    words = record.body_of(text)
    if kind == "supersedes":
        require(obs["category"] == "supersedes")
        old_start = lines[target][0].get("valid", {}).get("from")
        withdrawn = words.casefold().startswith("withdrawn:") or (start and old_start and start < old_start)
        kind = "withdrawal" if withdrawn else "replacement"
    elif kind == "contradicts":
        require(obs["category"] == "contradiction")
        kind = "dispute"
    return {"kind": kind, "ref": ref(key), "target": ref(target) if target else None,
            "by": obs["author"]["actor"], "provenance": obs["provenance"],
            "written": obs.get("written"), "from": start,
            "excerpt": words[:157] + "..." if len(words) > 160 else words}


def poll(client, watch_id, watch):
    key = parse(watch["ref"])
    seen = watch["seen"]
    require(isinstance(seen, list) and all(isinstance(value, str) for value in seen))
    require(key[0] in readable_vaults(client))
    changes = snapshot(client, key)
    # MCP has no snapshot transaction. Check the graph again before showing or accepting it.
    require(snapshot(client, key) == changes)
    require(key[0] in readable_vaults(client))
    current = {digest([item["kind"], item["ref"], item["target"]]): item for item in changes}
    # The workflow is append-only. A vanished link may be missing from the index.
    require(set(seen) <= current.keys())
    diff = [item for fingerprint, item in current.items() if fingerprint not in seen]
    result = {"id": watch_id, "ref": watch["ref"], "status": "quiet"}
    if diff:
        token = watch_id + "." + digest([seen, changes])
        result.update(status="changed" if seen else "initial", changes=diff, ack=token)
    return result, sorted(current)


@contextmanager
def local_state():
    """One locked, size-limited file across all profiles. No excerpts or history."""
    directory = Path.home() / ".exograph-decision-watch"
    directory.mkdir(mode=0o700, exist_ok=True)
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        require(info.st_uid == os.getuid() and not info.st_mode & 0o077)
        fcntl.flock(fd, fcntl.LOCK_EX)
        path = directory / "watches.json"
        try:
            with path.open("rb") as f:
                data = f.read(MAX_STATE + 1)
            require(len(data) <= MAX_STATE)
            state = json.loads(data)
        except FileNotFoundError:
            state = {}
        original = digest(state)
        yield state
        if digest(state) != original:
            data = json.dumps(state, sort_keys=True).encode()
            require(len(data) <= MAX_STATE)
            tmp = directory / "watches.tmp"
            tmp.unlink(missing_ok=True)
            try:
                with os.fdopen(os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, path)
            finally:
                tmp.unlink(missing_ok=True)
    finally:
        os.close(fd)


def run(args, state):
    root = Path(args.root).resolve(strict=True)
    info = root.stat()
    chain = args.owners + [args.actor]
    profile = digest([str(root), info.st_dev, info.st_ino, chain])
    watches = state.get(profile, {})
    if args.command == "remove":
        del watches[args.id]
        if not watches:
            del state[profile]
        return {"status": "removed"}
    if args.command == "poll" and not watches:
        return {"status": "empty", "watches": []}

    with record.Client(args.binary, str(root), chain, name="decision-watch") as client:
        if args.command == "add":
            ident = secrets.token_hex(8)
            entry = {"ref": args.ref, "seen": []}
            poll(client, ident, entry)
            if any(entry["ref"] == args.ref for entry in watches.values()):
                return {"status": "duplicate"}
            require(sum(map(len, state.values())) < MAX_WATCHES)
            state.setdefault(profile, {})[ident] = entry
            return {"status": "added", "id": ident}
        if args.command == "ack":
            ident = args.token.partition(".")[0]
            entry = watches[ident]
            item, current = poll(client, ident, entry)
            if item.get("ack") != args.token:
                return {"status": "stale"}
            entry["seen"] = current
            return {"status": "acknowledged", "id": ident}

        items = []
        for ident, entry in watches.items():
            try:
                item, _ = poll(client, ident, entry)
            except (record.Stop, LookupError, TypeError, ValueError, AttributeError):
                item = {"id": ident, "status": "unavailable"}
            items.append(item)
        # Access can change while later watches are being checked.
        available = readable_vaults(client)
        for i, item in enumerate(items):
            if "ref" in item and parse(item["ref"])[0] not in available:
                items[i] = {"id": item["id"], "status": "unavailable"}
        incomplete = any(item["status"] == "unavailable" for item in items)
        return {"status": "unavailable" if incomplete else "ok", "watches": items}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="owners", action="append", default=[])
    parser.add_argument("--binary", default="exograph")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("add").add_argument("ref", metavar="VAULT:PATH.md#^LINE_ID")
    sub.add_parser("remove").add_argument("id")
    sub.add_parser("poll")
    sub.add_parser("ack").add_argument("token")
    args = parser.parse_args()
    try:
        with local_state() as state:
            result = run(args, state)
    except (record.Stop, OSError, RuntimeError, LookupError, ValueError, TypeError, AttributeError):
        # Server errors can include note paths, text or the identity. Never replay them.
        result = {"status": "unavailable"}
    print(json.dumps(result))
    return int(result["status"] in ("unavailable", "stale", "duplicate"))


if __name__ == "__main__":
    sys.exit(main())
