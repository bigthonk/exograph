"""Preserved read packets captured at dispatch and replayed strictly offline."""

import copy
import hashlib
import json
import os
from pathlib import Path
import re
import stat

from sandbox import contained_note_path, valid_note_path, valid_vault
import mcp

PACKET_VERSION = 1
PACKET_KIND = "exograph.dispatch_read_packet"
MAX_PACKET_BYTES = 2 << 20
MAX_JSON_DEPTH = 64
ALLOWED_TOOLS = frozenset({"search", "read", "links"})
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
IDENTITY_RE = re.compile(r"^(person|agent):[a-z0-9][A-Za-z0-9-]*$")


class PacketError(Exception):
    """Structured failure classifying why a dispatch packet cannot be trusted."""

    def __init__(self, reason, message=""):
        super().__init__(message or reason)
        self.reason = reason


def canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_digest(body):
    return "sha256:" + hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()


def call_key(tool, args):
    return tool + " " + canonical_json(args)


def _no_duplicate_keys(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise PacketError("invalid_packet", f"duplicate key {key!r}")
        obj[key] = value
    return obj


def _reject_constant(token):
    raise PacketError("invalid_packet", f"invalid JSON constant {token!r}")


def _check_depth_and_cut(value):
    """Iteratively verify nesting depth <= MAX_JSON_DEPTH and detect any 'cut' marker."""
    stack = [(value, 0)]
    saw_cut = False
    while stack:
        current, depth = stack.pop()
        if depth > MAX_JSON_DEPTH:
            raise PacketError("invalid_packet", "packet exceeds maximum nesting depth")
        if isinstance(current, dict):
            if "cut" in current:
                saw_cut = True
            for val in current.values():
                if isinstance(val, (dict, list)):
                    stack.append((val, depth + 1))
        elif isinstance(current, list):
            for item in current:
                if isinstance(item, (dict, list)):
                    stack.append((item, depth + 1))
    return saw_cut


class PacketRecorder:
    """Wraps a live Exograph client and records each read-only MCP response once."""

    def __init__(self, client):
        self.client = client
        self.responses = {}

    def call(self, tool, args):
        if tool not in ALLOWED_TOOLS:
            raise ValueError(f"unsupported tool {tool!r}")
        ok, body = self.client.call(tool, args)
        row = {
            "tool": tool,
            "args": copy.deepcopy(args),
            "ok": bool(ok),
            "body": copy.deepcopy(body),
        }
        key = call_key(tool, args)
        existing = self.responses.get(key)
        if existing is not None and existing != row:
            raise RuntimeError(f"inconsistent response for {key}")
        self.responses[key] = row
        return ok, body

    def rows(self):
        return [self.responses[key] for key in sorted(self.responses)]


class PacketReplay:
    """Replays verified responses from a preserved dispatch packet without a server."""

    def __init__(self, responses):
        self._responses = {call_key(row["tool"], row["args"]): row for row in responses}
        self._used = set()

    def call(self, tool, args):
        key = call_key(tool, args)
        row = self._responses.get(key)
        if row is None:
            raise PacketError("incomplete_packet", f"missing recorded response for {tool}")
        self._used.add(key)
        return row["ok"], copy.deepcopy(row["body"])

    def unused_keys(self):
        return sorted(set(self._responses) - self._used)


def build_packet(scope, caller, responses):
    body = {
        "version": PACKET_VERSION,
        "kind": PACKET_KIND,
        "scope": {
            "vault": scope["vault"],
            "note": scope["note"],
            "effective": scope["effective"],
            "query": scope["query"],
        },
        "caller": {
            "actor": caller["actor"],
            "chain": list(caller["chain"]),
        },
        "responses": list(responses),
    }
    return {**body, "digest": compute_digest(body)}


def serialize_packet(packet):
    """Serialize packet JSON bytes and enforce the same size limit that replay enforces."""
    payload = (json.dumps(packet, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    if len(payload) > MAX_PACKET_BYTES:
        raise PacketError("packet_too_large", "captured packet exceeds 2 MiB limit")
    return payload


def _stat_id(path: Path):
    try:
        info = os.stat(path)
    except OSError:
        return None
    return (info.st_dev, info.st_ino)


_MAX_ROOT_DIRS = 1000
_MAX_ROOT_DEPTH = 64


def _root_dir_ids(root: Path):
    """Collect (st_dev, st_ino) of root and every non-symlink subdirectory under root.

    Fails closed (raises ValueError) if root exists and cannot be enumerated completely
    within depth/directory bounds or encounters filesystem errors.
    """
    try:
        root_info = os.stat(root)
    except FileNotFoundError:
        return None
    except OSError as error:
        raise ValueError(f"cannot inspect --root for output containment: {error}") from error
    if not stat.S_ISDIR(root_info.st_mode):
        raise ValueError("--root is not a directory")

    ids = {(root_info.st_dev, root_info.st_ino)}

    def walk(fd, depth):
        if depth >= _MAX_ROOT_DEPTH:
            raise ValueError("cannot verify --out is outside --root: directory depth limit exceeded")
        try:
            names = os.listdir(fd)
        except OSError as error:
            raise ValueError(f"cannot enumerate --root subdirectories: {error}") from error
        for name in names:
            try:
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except OSError as error:
                raise ValueError(f"cannot inspect --root entry {name!r}: {error}") from error
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                continue
            ids.add((info.st_dev, info.st_ino))
            if len(ids) > _MAX_ROOT_DIRS:
                raise ValueError("cannot verify --out is outside --root: directory count limit exceeded")
            try:
                child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            except OSError as error:
                raise ValueError(f"cannot open --root subdirectory {name!r}: {error}") from error
            try:
                walk(child, depth + 1)
            finally:
                os.close(child)

    try:
        root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as error:
        raise ValueError(f"cannot open --root safely: {error}") from error
    try:
        walk(root_fd, 0)
    finally:
        os.close(root_fd)
    return ids


def validate_out_path(path: Path, root: Path):
    """Refuse output paths inside root, including via symlinks or filesystem aliases."""
    resolved_root = root.resolve()
    root_ids = _root_dir_ids(root)
    parent = path.parent
    try:
        resolved_parent = parent.resolve(strict=True)
    except OSError as error:
        raise ValueError(f"output parent directory does not exist: {parent}") from error
    if not resolved_parent.is_dir():
        raise ValueError(f"output parent is not a directory: {parent}")
    if resolved_parent == resolved_root or resolved_parent.is_relative_to(resolved_root):
        raise ValueError("output path must be outside --root")
    if root_ids:
        # Check (st_dev, st_ino) on parent and every ancestor against root and all its
        # subdirectories to catch case-insensitive aliases and descendant bind mounts.
        for ancestor in (resolved_parent, *resolved_parent.parents):
            ancestor_id = _stat_id(ancestor)
            if ancestor_id is None:
                raise ValueError(f"cannot inspect output ancestor {ancestor}")
            if ancestor_id in root_ids:
                raise ValueError("output path must be outside --root")
    if path.name in ("", ".", ".."):
        raise ValueError("output path must name a file")
    candidate = resolved_parent / path.name
    if candidate == resolved_root or candidate.is_relative_to(resolved_root):
        raise ValueError("output path must be outside --root")
    if root_ids and _stat_id(candidate) in root_ids:
        raise ValueError("output path must be outside --root")


def write_packet_file(path: Path, packet, *, root: Path | None = None):
    """Create a new owner-only packet file without following symlinks or overwriting."""
    if root is not None:
        validate_out_path(path, root)
    payload = serialize_packet(packet)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    fd = os.open(path, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
    except BaseException:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise


def read_packet_file(path: Path):
    """Read a bounded regular packet file without following a final-component symlink."""
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open(path, flags)
    except FileNotFoundError as error:
        raise PacketError("missing_packet", "packet file not found") from error
    except OSError as error:
        raise PacketError("invalid_packet", "packet file could not be opened safely") from error
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise PacketError("invalid_packet", "packet path is not a regular file")
    except BaseException:
        os.close(fd)
        raise
    try:
        with os.fdopen(fd, "rb") as handle:
            raw = handle.read(MAX_PACKET_BYTES + 1)
    except OSError as error:
        raise PacketError("invalid_packet", "packet file could not be read") from error
    if len(raw) > MAX_PACKET_BYTES:
        raise PacketError("invalid_packet", "packet exceeds 2 MiB limit")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise PacketError("invalid_packet", "packet is not valid UTF-8") from error


def _validate_response(row, expected_vault, expected_effective):
    if not isinstance(row, dict) or set(row) != {"tool", "args", "ok", "body"}:
        raise PacketError("invalid_packet", "malformed response entry")
    tool, args, ok, body = row["tool"], row["args"], row["ok"], row["body"]
    if tool not in ALLOWED_TOOLS or not isinstance(args, dict) or type(ok) is not bool or not isinstance(body, dict):
        raise PacketError("invalid_packet", "invalid response types")
    if not ok:
        raise PacketError("incomplete_packet", "packet contains an error response")
    if _check_depth_and_cut(body):
        raise PacketError("incomplete_packet", "packet contains a cut response")
    _check_depth_and_cut(args)

    # Enforce Contract v2 shapes strictly on every recorded response.
    shape_errors = mcp.check(tool, args, ok, body)
    if shape_errors:
        raise PacketError("invalid_packet", shape_errors[0])

    # Every recorded response must stay strictly inside the expected vault and scope.
    if tool == "search":
        if args.get("vault") != [expected_vault] or args.get("scope") != ["notes"]:
            raise PacketError("invalid_packet", "search response outside scope")
        if "as_of" in args and args["as_of"] != expected_effective:
            raise PacketError("mismatched_packet", "search as_of does not match effective day")
        if any(key in body for key in ("skipped", "unindexed", "partial")):
            raise PacketError("incomplete_packet", "search response was skipped, unindexed or partial")
    else:
        if args.get("vault") != expected_vault:
            raise PacketError("invalid_packet", f"{tool} response outside vault")

    if tool in ("search", "read"):
        if body.get("vaults") != [expected_vault]:
            raise PacketError("invalid_packet", "response vaults do not match requested vault")
    else:
        vaults = body.get("vaults")
        if not isinstance(vaults, list) or expected_vault not in vaults:
            raise PacketError("invalid_packet", "links response vaults do not include requested vault")
    for loc in mcp.note_locs(body):
        if loc.get("vault") != expected_vault:
            raise PacketError("invalid_packet", "response cites another vault")
        # A note is a Markdown file inside its vault. No other path is ever read or written.
        if not contained_note_path(loc.get("note")):
            raise PacketError("invalid_packet", "response names a note outside its vault")


def validate_packet_data(data, expected_scope, expected_digest=None):
    """Verify packet schema, digest, scope match, depth, and Contract v2 response integrity."""
    _check_depth_and_cut({"scope": data.get("scope"), "caller": data.get("caller")} if isinstance(data, dict) else data)
    required_top = {"version", "kind", "scope", "caller", "responses", "digest"}
    if not isinstance(data, dict) or set(data) != required_top:
        raise PacketError("invalid_packet", "unexpected top-level packet fields")
    if type(data["version"]) is not int or data["version"] != PACKET_VERSION:
        raise PacketError("invalid_packet", "unsupported packet version")
    if data["kind"] != PACKET_KIND:
        raise PacketError("invalid_packet", "unexpected packet kind")

    digest = data["digest"]
    if not isinstance(digest, str) or not DIGEST_RE.fullmatch(digest):
        raise PacketError("invalid_packet", "invalid packet digest")
    body = {k: v for k, v in data.items() if k != "digest"}
    # Check nesting depth on responses before canonical JSON serialization or shape checks.
    responses = data["responses"]
    if not isinstance(responses, list) or not responses:
        raise PacketError("incomplete_packet", "packet contains no recorded responses")
    for row in responses:
        if not isinstance(row, dict):
            raise PacketError("invalid_packet", "malformed response entry")
        _check_depth_and_cut(row)

    if compute_digest(body) != digest:
        raise PacketError("invalid_packet", "packet digest mismatch")
    if expected_digest is not None and digest != expected_digest:
        raise PacketError("mismatched_packet", "packet digest does not match expected digest")

    scope = data["scope"]
    if not isinstance(scope, dict) or set(scope) != {"vault", "note", "effective", "query"}:
        raise PacketError("invalid_packet", "malformed packet scope")
    if not (
        valid_vault(scope["vault"])
        and valid_note_path(scope["note"])
        and isinstance(scope["effective"], str)
        and DAY_RE.fullmatch(scope["effective"])
        and isinstance(scope["query"], str)
        and scope["query"]
    ):
        raise PacketError("invalid_packet", "invalid scope values")
    if scope != expected_scope:
        raise PacketError("mismatched_packet", "packet scope does not match requested comparison")

    caller = data["caller"]
    if not isinstance(caller, dict) or set(caller) != {"actor", "chain"}:
        raise PacketError("invalid_packet", "malformed packet caller")
    actor, chain = caller["actor"], caller["chain"]
    if (
        not isinstance(actor, str)
        or not IDENTITY_RE.fullmatch(actor)
        or not isinstance(chain, list)
        or not chain
        or not all(isinstance(x, str) and IDENTITY_RE.fullmatch(x) for x in chain)
        or chain[-1] != actor
        or len(set(chain)) != len(chain)
    ):
        raise PacketError("invalid_packet", "invalid caller chain")

    seen = set()
    for row in responses:
        _validate_response(row, expected_scope["vault"], expected_scope["effective"])
        key = call_key(row["tool"], row["args"])
        if key in seen:
            raise PacketError("invalid_packet", "duplicate recorded response")
        seen.add(key)

    return data


def load_and_validate_packet(path: Path, expected_scope, expected_digest=None):
    """Load and validate a preserved dispatch packet from disk."""
    text = read_packet_file(path)
    try:
        data = json.loads(
            text,
            object_pairs_hook=_no_duplicate_keys,
            parse_constant=_reject_constant,
        )
    except PacketError:
        raise
    except (ValueError, RecursionError) as error:
        raise PacketError("invalid_packet", "malformed JSON") from error
    return validate_packet_data(data, expected_scope, expected_digest=expected_digest)
