#!/usr/bin/env python3
"""Watch a few decision lines with local, one-shot MCP reads. See README.md."""
import argparse
from collections import Counter
from contextlib import contextmanager, suppress
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "decision-record"))
import record  # noqa: E402

MAX_WATCHES = 32
MAX_STATE = 512 * 1024
MAX_TRANSFER = 4096
MAX_LINES = 64
MAX_CHANGES = 128
TRANSFER_VERSION = 1
TRANSFER_KIND = "exograph-decision-watch-definition"
TRANSFER_KEYS = frozenset({"version", "kind", "principal", "vault", "note", "line_id"})
EXCLUDED_FIELDS = ("acknowledgements", "local_id", "machine_paths", "note_bodies", "secrets")
OK_STATUSES = frozenset({"added", "removed", "ok", "empty", "acknowledged",
                         "preview", "bound", "exported", "imported", "unchanged"})
WATCH_ID = re.compile(r"[0-9a-f]{16}")
REFERENCE = re.compile(r"(org|(?:team|person|agent)/[a-z0-9][a-z0-9-]*):(.+\.md)#\^([a-f0-9]{12})")
POINTER = re.compile(r"\[\[([^\[\]|]+?)#\^([a-f0-9]{12})\s*(?:\|[^\[\]]*)?\]\]")


def require(complete):
    if not complete:
        raise record.Stop("unavailable")


def valid_watch_id(value):
    return isinstance(value, str) and bool(WATCH_ID.fullmatch(value))


def unique_object(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs))
    return result


def valid_principal(value):
    # Match the local server's non-empty, single-line organisation.
    return isinstance(value, str) and bool(value.strip()) and "\n" not in value


def portable_principal(value):
    return (valid_principal(value) and len(value.encode()) <= 256
            and "\ufffd" not in value and value == value.strip()
            and not any(ch in value for ch in ("/", "\\", ":"))
            and all(ord(c) >= 0x20 and ord(c) != 0x7f for c in value))


def valid_note_path(path):
    if not (isinstance(path, str) and path and "\ufffd" not in path
            and not path.startswith("/") and "\\" not in path and ":" not in path
            and all(ord(c) >= 0x20 and ord(c) != 0x7f for c in path)):
        return False
    return all(part not in ("", ".", "..") for part in path.split("/"))


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def ref(key):
    return "%s:%s#^%s" % key


def parse(value):
    match = REFERENCE.fullmatch(value)
    require(match and len(value.encode()) <= 1024 and "\ufffd" not in value)
    return match.groups()


def validate_definition(data):
    require(isinstance(data, dict) and data.keys() == TRANSFER_KEYS)
    require(type(data["version"]) is int and data["version"] == TRANSFER_VERSION)
    require(data["kind"] == TRANSFER_KIND)
    principal, vault, note, ident = data["principal"], data["vault"], data["note"], data["line_id"]
    require(portable_principal(principal)
            and isinstance(vault, str) and isinstance(note, str) and isinstance(ident, str)
            and valid_note_path(note))
    require(parse(ref((vault, note, ident))) == (vault, note, ident))
    return {
        "version": TRANSFER_VERSION,
        "kind": TRANSFER_KIND,
        "principal": principal,
        "vault": vault,
        "note": note,
        "line_id": ident,
    }


def make_definition(principal, key):
    vault, note, ident = key
    return validate_definition({
        "version": TRANSFER_VERSION,
        "kind": TRANSFER_KIND,
        "principal": principal,
        "vault": vault,
        "note": note,
        "line_id": ident,
    })


def split_transfer_path(path_arg):
    require(isinstance(path_arg, str) and bool(path_arg)
            and not path_arg.endswith("/") and "\x00" not in path_arg)
    parent_str, sep, name = path_arg.rpartition("/")
    require(name not in ("", ".", ".."))
    if not sep:
        parent = Path(".")
    elif parent_str == "":
        parent = Path("/")
    else:
        parent = Path(parent_str)
    return parent, name


def open_no_symlink_dir(path):
    parts = path.parts
    if path.is_absolute():
        fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
        parts = parts[1:]
    else:
        fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in parts:
            if part == ".":
                continue
            require(part != "")
            nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = nxt
        return fd
    except BaseException:
        os.close(fd)
        raise


def inside_dir(dir_fd, target_info):
    cur = os.dup(dir_fd)
    try:
        while True:
            info = os.fstat(cur)
            if (info.st_dev, info.st_ino) == (target_info.st_dev, target_info.st_ino):
                return True
            nxt = os.open("..", os.O_RDONLY | os.O_DIRECTORY, dir_fd=cur)
            nxt_info = os.fstat(nxt)
            os.close(cur)
            cur = nxt
            if (nxt_info.st_dev, nxt_info.st_ino) == (info.st_dev, info.st_ino):
                return False
    finally:
        os.close(cur)


def read_transfer(path_arg):
    parent, name = split_transfer_path(path_arg)
    dir_fd = open_no_symlink_dir(parent)
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
    finally:
        os.close(dir_fd)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode))
        with os.fdopen(fd, "rb") as f:
            fd = None
            data = f.read(MAX_TRANSFER + 1)
    finally:
        if fd is not None:
            os.close(fd)
    require(len(data) <= MAX_TRANSFER)
    return validate_definition(json.loads(data.decode("utf-8"), object_pairs_hook=unique_object))


def write_transfer(path_arg, definition, state_dir):
    parent, name = split_transfer_path(path_arg)
    payload = (json.dumps(definition, sort_keys=True, indent=2) + "\n").encode("utf-8")
    require(len(payload) <= MAX_TRANSFER)
    state_fd = os.open(state_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        state_info = os.fstat(state_fd)
    finally:
        os.close(state_fd)
    dir_fd = open_no_symlink_dir(parent)
    try:
        require(not inside_dir(dir_fd, state_info))
        # Linux keeps the inode anonymous until linkat publishes it. There is
        # no temporary name to replace or clean up, even on a failed write.
        fd = os.open(".", os.O_TMPFILE | os.O_WRONLY, 0o600, dir_fd=dir_fd)
        try:
            require(os.write(fd, payload) == len(payload))
            os.fsync(fd)
            os.link(f"/proc/self/fd/{fd}", name, dst_dir_fd=dir_fd, follow_symlinks=True)
        finally:
            # Once link succeeds the caller owns a complete, synced file.
            with suppress(OSError):
                os.close(fd)
    finally:
        with suppress(OSError):
            os.close(dir_fd)


def server_status(client):
    status = client.must("status")
    server = status["server"]
    skipped = status["vault"]["skipped"]
    require(not record.was_cut(status) and not server.get("config_error")
            and server["chain"] == client.chain
            and skipped["unreadable"] == skipped["oversize"] == 0)
    return server


def readable_vaults(client):
    return server_status(client)["vaults"]


def server_scope(client):
    server = server_status(client)
    principal = server.get("principal")
    vaults = server.get("vaults")
    require(valid_principal(principal)
            and isinstance(vaults, list) and all(isinstance(v, str) for v in vaults))
    return principal, vaults


def find_watch(watches, principal, ref_str):
    require(isinstance(watches, dict))
    matches = []
    for ident, entry in watches.items():
        require(valid_watch_id(ident) and isinstance(entry, dict)
                and isinstance(entry.get("ref"), str))
        parse(entry["ref"])
        if entry["ref"] != ref_str:
            continue
        require(valid_principal(entry.get("principal")))
        if entry["principal"] == principal:
            matches.append((ident, entry))
    require(len(matches) <= 1)
    return matches[0] if matches else (None, None)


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


def poll(client, watch_id, watch, profile=""):
    require(valid_watch_id(watch_id) and isinstance(watch, dict) and isinstance(watch.get("ref"), str))
    key = parse(watch["ref"])
    expected_principal = watch.get("principal")
    seen = watch.get("seen")
    require(valid_principal(expected_principal)
            and isinstance(seen, list) and all(isinstance(value, str) for value in seen))
    principal, vaults = server_scope(client)
    require(principal == expected_principal and key[0] in vaults)
    changes = snapshot(client, key)
    # MCP has no snapshot transaction. Check the graph again before showing or accepting it.
    require(snapshot(client, key) == changes)
    principal_after, vaults_after = server_scope(client)
    require(principal_after == expected_principal and key[0] in vaults_after)
    current = {digest([item["kind"], item["ref"], item["target"]]): item for item in changes}
    # The workflow is append-only. A vanished link may be missing from the index.
    require(set(seen) <= current.keys())
    diff = [item for fingerprint, item in current.items() if fingerprint not in seen]
    result = {"id": watch_id, "ref": watch["ref"], "status": "quiet"}
    if diff:
        token = watch_id + "." + digest([profile, expected_principal, watch_id, seen, changes])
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
        try:
            state_fd = os.open("watches.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        except FileNotFoundError:
            state = {}
        else:
            try:
                st = os.fstat(state_fd)
                require(stat.S_ISREG(st.st_mode))
                with os.fdopen(state_fd, "rb") as f:
                    state_fd = None
                    data = f.read(MAX_STATE + 1)
            finally:
                if state_fd is not None:
                    os.close(state_fd)
            require(len(data) <= MAX_STATE)
            state = json.loads(data.decode("utf-8"), object_pairs_hook=unique_object)
        original = digest(state)
        yield state
        if digest(state) != original:
            data = json.dumps(state, sort_keys=True).encode()
            require(len(data) <= MAX_STATE)
            tmp = "watches.tmp"
            try:
                os.unlink(tmp, dir_fd=fd)
            except FileNotFoundError:
                pass
            try:
                tmp_fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
                                 0o600, dir_fd=fd)
                try:
                    with os.fdopen(tmp_fd, "wb") as f:
                        tmp_fd = None
                        f.write(data)
                        f.flush()
                        os.fsync(f.fileno())
                finally:
                    if tmp_fd is not None:
                        os.close(tmp_fd)
                os.replace(tmp, "watches.json", src_dir_fd=fd, dst_dir_fd=fd)
            finally:
                try:
                    os.unlink(tmp, dir_fd=fd)
                except FileNotFoundError:
                    pass
    finally:
        os.close(fd)


def run(args, state):
    require(isinstance(state, dict))
    root = Path(args.root).resolve(strict=True)
    info = root.stat()
    chain = args.owners + [args.actor]
    profile = digest([str(root), info.st_dev, info.st_ino, chain])
    if profile in state:
        watches = state[profile]
        require(isinstance(watches, dict))
    else:
        watches = {}
    if args.command == "remove":
        del watches[args.id]
        if not watches:
            del state[profile]
        return {"status": "removed"}
    if args.command == "export":
        require((args.out is None) == (args.approve is None))
        entry = watches[args.id]
        require(isinstance(entry, dict) and isinstance(entry.get("ref"), str)
                and valid_principal(entry.get("principal")))
        key = parse(entry["ref"])
        principal = entry["principal"]
        with record.Client(args.binary, str(root), chain, name="decision-watch") as client:
            poll(client, args.id, entry, profile=profile)
        definition = make_definition(principal, key)
        token = digest(definition)
        if args.out is None:
            return {"status": "preview", "id": args.id, "definition": definition,
                    "digest": token, "excluded": list(EXCLUDED_FIELDS)}
        if args.approve != token:
            return {"status": "stale"}
        write_transfer(args.out, definition, Path.home() / ".exograph-decision-watch")
        return {"status": "exported", "id": args.id, "definition": definition, "digest": token}
    if args.command == "import":
        require(all(isinstance(v, dict) for v in state.values()))
        definition = read_transfer(args.file)
        token = digest(definition)
        if args.approve is not None and args.approve != token:
            return {"status": "stale"}
        key = (definition["vault"], definition["note"], definition["line_id"])
        ref_str = ref(key)
        existing_id, existing_entry = find_watch(watches, definition["principal"], ref_str)
        check_id = existing_id if existing_id is not None else "0" * 16
        check_entry = (existing_entry if existing_entry is not None
                       else {"principal": definition["principal"], "ref": ref_str, "seen": []})
        with record.Client(args.binary, str(root), chain, name="decision-watch") as client:
            principal, vaults = server_scope(client)
            if principal != definition["principal"]:
                return {"status": "scope_mismatch"}
            require(key[0] in vaults)
            live_item, _ = poll(client, check_id, check_entry, profile=profile)
            principal_after, vaults_after = server_scope(client)
            if principal_after != definition["principal"]:
                return {"status": "scope_mismatch"}
            require(key[0] in vaults_after)
        if existing_id is None:
            require(sum(map(len, state.values())) < MAX_WATCHES)
        needs_poll = live_item["status"] != "quiet"
        if args.approve is None:
            return {"status": "preview", "action": "keep" if existing_id is not None else "add",
                    "definition": definition, "digest": token, "ref": ref_str,
                    "existing_id": existing_id, "transfers_ack": False,
                    "requires_poll": needs_poll}
        if existing_id is not None:
            return {"status": "unchanged", "id": existing_id, "ref": ref_str,
                    "digest": token, "transfers_ack": False, "requires_poll": needs_poll}
        ident = secrets.token_hex(8)
        while ident in watches:
            ident = secrets.token_hex(8)
        state.setdefault(profile, {})[ident] = {
            "principal": definition["principal"], "ref": ref_str, "seen": [],
        }
        return {"status": "imported", "id": ident, "ref": ref_str,
                "digest": token, "transfers_ack": False, "requires_poll": True}
    if args.command == "poll" and not watches:
        return {"status": "empty", "watches": []}

    with record.Client(args.binary, str(root), chain, name="decision-watch") as client:
        if args.command == "bind":
            entry = watches[args.id]
            require(isinstance(entry, dict) and entry.keys() == {"ref", "seen"})
            principal, _ = server_scope(client)
            candidate = dict(entry, principal=principal)
            poll(client, args.id, candidate, profile=profile)
            others = {i: w for i, w in watches.items() if i != args.id}
            existing_id, _ = find_watch(others, principal, entry["ref"])
            require(existing_id is None)
            token = digest(["bind", profile, args.id, candidate])
            if args.approve is None:
                return {"status": "preview", "id": args.id, "ref": entry["ref"],
                        "principal": principal, "digest": token}
            if args.approve != token:
                return {"status": "stale"}
            entry["principal"] = principal
            return {"status": "bound", "id": args.id}
        if args.command == "add":
            require(all(isinstance(v, dict) for v in state.values()))
            principal, _ = server_scope(client)
            ident = secrets.token_hex(8)
            while ident in watches:
                ident = secrets.token_hex(8)
            entry = {"principal": principal, "ref": args.ref, "seen": []}
            poll(client, ident, entry, profile=profile)
            existing_id, _ = find_watch(watches, principal, args.ref)
            if existing_id is not None:
                return {"status": "duplicate"}
            require(sum(map(len, state.values())) < MAX_WATCHES)
            state.setdefault(profile, {})[ident] = entry
            return {"status": "added", "id": ident}
        if args.command == "ack":
            ident = args.token.partition(".")[0]
            entry = watches[ident]
            item, current = poll(client, ident, entry, profile=profile)
            if item.get("ack") != args.token:
                return {"status": "stale"}
            entry["seen"] = current
            return {"status": "acknowledged", "id": ident}

        items = []
        for ident, entry in watches.items():
            try:
                item, _ = poll(client, ident, entry, profile=profile)
            except (record.Stop, LookupError, TypeError, ValueError, AttributeError):
                item = ({"id": ident, "status": "unavailable"} if valid_watch_id(ident)
                        else {"status": "unavailable"})
            items.append(item)
        # Access can change while later watches are being checked.
        principal_end, available = server_scope(client)
        for i, item in enumerate(items):
            if "ref" in item:
                entry = watches.get(item["id"])
                if (not isinstance(entry, dict) or entry.get("principal") != principal_end
                        or parse(item["ref"])[0] not in available):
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
    bind = sub.add_parser("bind")
    bind.add_argument("id")
    bind.add_argument("--approve")
    exp = sub.add_parser("export")
    exp.add_argument("id")
    exp.add_argument("--out")
    exp.add_argument("--approve")
    imp = sub.add_parser("import")
    imp.add_argument("file")
    imp.add_argument("--approve")
    args = parser.parse_args()
    if args.command == "export" and (args.out is None) != (args.approve is None):
        parser.error("export requires --out and --approve together; omit both to preview")
    try:
        with local_state() as state:
            result = run(args, state)
    except (record.Stop, OSError, RuntimeError, LookupError, ValueError, TypeError, AttributeError):
        # Server errors can include note paths, text or the identity. Never replay them.
        result = {"status": "unavailable"}
    print(json.dumps(result))
    return int(result["status"] not in OK_STATUSES)


if __name__ == "__main__":
    sys.exit(main())
