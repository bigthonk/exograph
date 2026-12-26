#!/usr/bin/env python3
"""Offline correction notice exchange between two separately administered Exograph roots.

Publisher commands (`describe-ref`, `publish`) read only the origin root through
read-only MCP calls and emit a minimal JSON artifact with no internal paths,
vault names, actor identities, or callback endpoints.

Recipient commands (`preview`, `ack`) require an explicit local mapping file,
read only the recipient root through read-only MCP calls, never write to any
Exograph vault, never contact the origin, preserve within-root access boundaries,
distinguish missing/unavailable data from verified negative results, and handle
out-of-order, duplicate, stale, and conflicting deliveries.

Python 3.10 or later, standard library only (plus eval/mcp.py for stdio MCP).
"""

import argparse
from collections import Counter, deque
from contextlib import contextmanager
from datetime import date
import fcntl
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import sys
import threading
import time

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "eval"))
import mcp  # noqa: E402

NOTICE_SCHEMA = "exograph-correction-notice/1"
REF_SCHEMA = "exograph-correction-ref/1"
MAPPINGS_SCHEMA = "exograph-correction-mappings/1"
STATE_SCHEMA = "exograph-correction-state/1"

MAX_NOTICE_BYTES = 16 * 1024
MAX_MAPPINGS_BYTES = 512 * 1024
MAX_STATE_BYTES = 512 * 1024
MAX_SALT_BYTES = 1024
MIN_SALT_BYTES = 16
MAX_EXPLANATION_CHARS = 240
MAX_EXCERPT_CHARS = 160
MAX_LOCAL_REFS = 32
MAX_MAPPINGS = 256
MAX_LEDGER_NOTICES = 256
MAX_CHAIN = 64
MAX_GRAPH_LINES = 64
MAX_GRAPH_EDGES = 128
MAX_LINK_PAGES = 8
MAX_READ_LINES = 2000

SESSION_TIMEOUT = 120
START_WAIT = 10

ORIGIN_ID_RE = re.compile(r"^origin:[0-9a-f]{16,64}$")
STABLE_REF_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")
REVISION_ID_RE = re.compile(r"^rev:[0-9a-f]{16,64}$")
NOTICE_ID_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
ISO_DAY_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
LOCAL_REF_RE = re.compile(
    r"^(org|(?:team|person|agent)/[a-z0-9][a-z0-9-]*):(.+\.md)#\^([0-9a-f]{12})$"
)
POINTER_RE = re.compile(r"\[\[([^\[\]|]+?)#\^([0-9a-f]{12})\s*(?:\|[^\[\]]*)?\]\]")
DISALLOWED_EXPLANATION_RE = re.compile(
    r"(?:https?|ftp|file|ssh|ws|wss|gopher|code)://|mailto:|\[\[|\]\]|\(by:|src:\[\[|@effective",
    re.IGNORECASE,
)
STRIP_TOKENS = (
    r"#(?:stated|inferred|hunch)\b",
    r"\(by:[^)]*\)",
    r"\(unsourced - owner fiat, [^)]*\)",
    r"src:\[\[[^\]]*\]\](?: @m\d+| @\d{4}(?:-\d\d){0,2}| p\.\d+)?",
)

EXCLUDED_FROM_NOTICE = [
    "origin_root_path",
    "origin_organisation_name",
    "vault_name",
    "note_path_and_title",
    "line_numbers_and_raw_line_ids",
    "author_and_reviewer_identities",
    "raw_observation_text",
    "source_titles_and_code_anchors",
    "callback_endpoints",
]


class Unavailable(Exception):
    """Required data could not be read or verified completely."""


class Ineligible(Exception):
    """Observation was read completely, but is not eligible for notice emission."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class ValidationError(Exception):
    """Input JSON, flag, or schema validation failed."""


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValidationError("duplicate JSON field")
    return obj


def canonical_bytes(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def sha256_prefixed(data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return "sha256:" + hashlib.sha256(data).hexdigest()


def was_cut(value):
    if isinstance(value, dict):
        return value.get("cut") is True or any(was_cut(v) for v in value.values())
    if isinstance(value, list):
        return any(was_cut(v) for v in value)
    return False


def lines_of(text):
    rows = text.split("\n")
    return [row[:-1] if row.endswith("\r") else row for row in (rows[:-1] if rows[-1] == "" else rows)]


def compute_line_id(row):
    content = re.sub(r"^\s*- ", "", row).rstrip()
    return hashlib.sha256(content.encode("utf-8", "surrogatepass")).hexdigest()[:12]


def body_of(row):
    text = re.sub(r"^\s*- \[[^\]]*\] ", "", row.strip())
    text = re.sub(r"^@effective(?::\S+|\[[^)]*\))", "", text)
    text = re.sub(r"\(\d{4}(?:-\d\d){0,2}\)$", "", text)
    for pattern in STRIP_TOKENS:
        text = re.sub(pattern, " ", text)
    return " ".join(text.split())


def excerpt_of(row):
    words = body_of(row)
    return words[: MAX_EXCERPT_CHARS - 3] + "..." if len(words) > MAX_EXCERPT_CHARS else words


def key_of(loc):
    return (loc["vault"], loc["note"], loc["line_id"])


def format_ref(key):
    return f"{key[0]}:{key[1]}#^{key[2]}"


def parse_iso_day(value):
    if not isinstance(value, str) or not ISO_DAY_RE.fullmatch(value):
        raise ValidationError("expected YYYY-MM-DD date")
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise ValidationError("invalid calendar date") from exc
    return value


def validate_origin_id(value):
    if not isinstance(value, str) or not ORIGIN_ID_RE.fullmatch(value):
        raise ValidationError("origin_id must match origin:<16..64 lowercase hex>")
    return value


def validate_stable_ref(value):
    if not isinstance(value, str) or not STABLE_REF_RE.fullmatch(value):
        raise ValidationError("stable_ref must be a lowercase identifier (3..64 chars)")
    return value


def validate_revision_id(value):
    if not isinstance(value, str) or not REVISION_ID_RE.fullmatch(value):
        raise ValidationError("revision must match rev:<16..64 lowercase hex>")
    return value


def validate_local_ref(value):
    if not isinstance(value, str) or len(value.encode("utf-8")) > 1024 or "\ufffd" in value:
        raise ValidationError("invalid local reference")
    match = LOCAL_REF_RE.fullmatch(value)
    if not match:
        raise ValidationError("local reference must be VAULT:PATH.md#^LINE_ID")
    vault, note_path, ident = match.groups()
    if (note_path.startswith("/") or "\\" in note_path or "//" in note_path
            or any(ch in ("\x00", "\r", "\n") or not ch.isprintable() for ch in note_path)):
        raise ValidationError("invalid note path in local reference")
    segments = note_path.split("/")
    if any(seg in ("", ".", "..") or seg.startswith(".") or seg.startswith("-") for seg in segments):
        raise ValidationError("non-canonical note path in local reference")
    return (vault, note_path, ident)


def validate_explanation(value, forbidden=()):
    if not isinstance(value, str):
        raise ValidationError("explanation must be a string")
    if not value or len(value) > MAX_EXPLANATION_CHARS or value != value.strip():
        raise ValidationError(
            f"explanation must be 1..{MAX_EXPLANATION_CHARS} chars without outer whitespace"
        )
    if any(not ch.isprintable() or ch in "\r\n\t" for ch in value):
        raise ValidationError("explanation must be single-line printable text")
    if DISALLOWED_EXPLANATION_RE.search(value):
        raise ValidationError("explanation must not contain URLs, code anchors, or vault tokens")
    lowered = value.casefold()
    for token in forbidden:
        if token and len(token) >= 4 and token.casefold() in lowered:
            raise ValidationError("explanation must not contain internal origin identifiers")
    return value


def compute_revision_id(origin_id, stable_ref, line_id, salt=None):
    payload = f"exograph-correction-rev/1\n{origin_id}\n{stable_ref}\n{line_id}\n".encode("utf-8")
    if salt is not None:
        digest = hmac.new(salt, payload, hashlib.sha256).hexdigest()[:16]
    else:
        digest = hashlib.sha256(payload).hexdigest()[:16]
    return f"rev:{digest}"


def compute_notice_id(notice_payload):
    body = {k: v for k, v in notice_payload.items() if k != "notice_id"}
    return sha256_prefixed(canonical_bytes(body))


def validate_notice(data):
    required = {
        "schema",
        "origin_id",
        "stable_ref",
        "sequence",
        "revision",
        "superseded_sequence",
        "superseded_revision",
        "effective_date",
        "review",
        "explanation",
        "notice_id",
    }
    if not isinstance(data, dict) or set(data.keys()) != required:
        raise ValidationError("notice does not match expected schema fields")
    if data["schema"] != NOTICE_SCHEMA:
        raise ValidationError("unsupported notice schema")
    validate_origin_id(data["origin_id"])
    validate_stable_ref(data["stable_ref"])
    seq = data["sequence"]
    sup_seq = data["superseded_sequence"]
    if type(seq) is not int or type(sup_seq) is not int or seq < 2 or sup_seq != seq - 1:
        raise ValidationError("sequence must be an integer >= 2 with superseded_sequence == sequence - 1")
    validate_revision_id(data["revision"])
    validate_revision_id(data["superseded_revision"])
    if data["revision"] == data["superseded_revision"]:
        raise ValidationError("revision and superseded_revision must differ")
    parse_iso_day(data["effective_date"])
    review = data["review"]
    if (not isinstance(review, dict)
            or set(review.keys()) != {"reviewed", "basis", "reviewed_date"}
            or review["reviewed"] is not True
            or review["basis"] not in ("human-authored", "human-endorsed")):
        raise ValidationError("notice must record a verified human review")
    parse_iso_day(review["reviewed_date"])
    validate_explanation(data["explanation"])
    notice_id = data["notice_id"]
    if not isinstance(notice_id, str) or not NOTICE_ID_RE.fullmatch(notice_id):
        raise ValidationError("invalid notice_id")
    expected_id = compute_notice_id(data)
    if not hmac.compare_digest(notice_id, expected_id):
        raise ValidationError("notice_id does not match notice contents")
    return data


def validate_mappings(data):
    if (not isinstance(data, dict)
            or set(data.keys()) != {"schema", "mappings"}
            or data["schema"] != MAPPINGS_SCHEMA
            or not isinstance(data["mappings"], list)
            or len(data["mappings"]) > MAX_MAPPINGS):
        raise ValidationError("invalid mappings document")
    indexed = {}
    known_origins = set()
    for entry in data["mappings"]:
        fields = {"origin_id", "stable_ref", "baseline_revision", "baseline_sequence", "local_refs"}
        if not isinstance(entry, dict) or set(entry.keys()) != fields:
            raise ValidationError("invalid mapping entry")
        origin_id = validate_origin_id(entry["origin_id"])
        stable_ref = validate_stable_ref(entry["stable_ref"])
        validate_revision_id(entry["baseline_revision"])
        base_seq = entry["baseline_sequence"]
        if type(base_seq) is not int or base_seq < 1:
            raise ValidationError("baseline_sequence must be an integer >= 1")
        local_refs = entry["local_refs"]
        if (not isinstance(local_refs, list)
                or not 1 <= len(local_refs) <= MAX_LOCAL_REFS):
            raise ValidationError(f"local_refs must list 1..{MAX_LOCAL_REFS} references")
        parsed = []
        seen_refs = set()
        for raw_ref in local_refs:
            key = validate_local_ref(raw_ref)
            if key in seen_refs:
                raise ValidationError("duplicate local_ref in mapping entry")
            seen_refs.add(key)
            parsed.append(key)
        pair = (origin_id, stable_ref)
        if pair in indexed:
            raise ValidationError("duplicate (origin_id, stable_ref) mapping")
        known_origins.add(origin_id)
        indexed[pair] = {
            "origin_id": origin_id,
            "stable_ref": stable_ref,
            "baseline_revision": entry["baseline_revision"],
            "baseline_sequence": base_seq,
            "local_refs": list(local_refs),
            "parsed_refs": parsed,
        }
    return known_origins, indexed


def read_bounded_file(path, limit, *, owner_only=False):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise Unavailable("file unavailable") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise Unavailable("not a regular file")
        if owner_only and (info.st_uid != os.getuid() or (info.st_mode & 0o077)):
            raise Unavailable("file permissions or ownership are not private")
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            data = handle.read(limit + 1)
    finally:
        if fd >= 0:
            os.close(fd)
    if len(data) > limit:
        raise Unavailable("file exceeds size limit")
    return data


def read_salt_file(path):
    if path is None:
        return None
    raw = read_bounded_file(path, MAX_SALT_BYTES, owner_only=True).strip()
    if len(raw) < MIN_SALT_BYTES:
        raise ValidationError(f"salt file must contain at least {MIN_SALT_BYTES} bytes")
    return raw


def is_within(target, root):
    resolved_root = Path(root).resolve(strict=True)
    resolved_target = Path(target).resolve(strict=False)
    return resolved_target == resolved_root or resolved_root in resolved_target.parents


def atomic_write_private(path, data):
    target = Path(path)
    parent = target.parent
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if target.is_symlink() or target.is_dir():
        raise Unavailable("refusing to overwrite symlink or directory")
    tmp_name = f".{target.name}.{os.getpid()}.{secrets.token_hex(6)}.tmp"
    tmp_path = parent / tmp_name
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(tmp_path, flags, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as handle:
            fd = -1
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        tmp_path.unlink(missing_ok=True)
        raise


def validate_state(data):
    if (not isinstance(data, dict)
            or set(data.keys()) != {"schema", "profiles"}
            or data["schema"] != STATE_SCHEMA
            or not isinstance(data["profiles"], dict)):
        raise Unavailable("invalid receipt state")
    for profile_key, entries in data["profiles"].items():
        if not isinstance(profile_key, str) or not NOTICE_ID_RE.fullmatch(profile_key):
            raise Unavailable("invalid profile key in receipt state")
        if not isinstance(entries, dict):
            raise Unavailable("invalid profile entries in receipt state")
        for mapping_key, ledger in entries.items():
            if not isinstance(mapping_key, str) or "|" not in mapping_key:
                raise Unavailable("invalid mapping key in receipt state")
            if not isinstance(ledger, dict) or set(ledger.keys()) != {"notices"}:
                raise Unavailable("invalid ledger entry in receipt state")
            notices = ledger["notices"]
            if not isinstance(notices, dict) or len(notices) > MAX_LEDGER_NOTICES:
                raise Unavailable("invalid notices map in receipt state")
            for nid, item in notices.items():
                if not isinstance(nid, str) or not NOTICE_ID_RE.fullmatch(nid):
                    raise Unavailable("invalid notice_id in receipt state")
                fields = {
                    "sequence",
                    "revision",
                    "superseded_sequence",
                    "superseded_revision",
                    "effective_date",
                }
                if not isinstance(item, dict) or set(item.keys()) != fields:
                    raise Unavailable("invalid notice record in receipt state")
                seq = item["sequence"]
                sup_seq = item["superseded_sequence"]
                if type(seq) is not int or type(sup_seq) is not int or seq < 2 or sup_seq != seq - 1:
                    raise Unavailable("invalid sequence in receipt state")
                try:
                    validate_revision_id(item["revision"])
                    validate_revision_id(item["superseded_revision"])
                    parse_iso_day(item["effective_date"])
                except ValidationError as exc:
                    raise Unavailable("invalid metadata in receipt state") from exc
                if item["revision"] == item["superseded_revision"]:
                    raise Unavailable("self-superseding record in receipt state")
    return data


@contextmanager
def receipt_state(path, *, exclusive=False):
    """Load and optionally update a locked, owner-only local receipt ledger."""
    if path is None:
        yield {"schema": STATE_SCHEMA, "profiles": {}}
        return
    target = Path(path)
    if target.is_symlink() or target.is_dir():
        raise Unavailable("state path cannot be a symlink or directory")
    if exclusive:
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock_path = target.parent / (target.name + ".lock")
    if not exclusive and not target.exists():
        yield {"schema": STATE_SCHEMA, "profiles": {}}
        return
    lock_fd = -1
    try:
        if exclusive:
            flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
            try:
                lock_fd = os.open(lock_path, flags, 0o600)
                os.fchmod(lock_fd, 0o600)
            except OSError as exc:
                raise Unavailable("could not open state lock") from exc
            info = os.fstat(lock_fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or (info.st_mode & 0o077):
                raise Unavailable("state lock permissions or ownership are not private")
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
        elif lock_path.exists() or lock_path.is_symlink():
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
            try:
                lock_fd = os.open(lock_path, flags)
            except OSError as exc:
                raise Unavailable("could not open state lock") from exc
            info = os.fstat(lock_fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or (info.st_mode & 0o077):
                raise Unavailable("state lock permissions or ownership are not private")
            fcntl.flock(lock_fd, fcntl.LOCK_SH)
        if target.exists():
            raw = read_bounded_file(target, MAX_STATE_BYTES, owner_only=True)
            try:
                state = validate_state(json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object))
            except (UnicodeDecodeError, ValueError, ValidationError) as exc:
                raise Unavailable("corrupt receipt state") from exc
        else:
            state = {"schema": STATE_SCHEMA, "profiles": {}}
        before = sha256_prefixed(canonical_bytes(state))
        yield state
        after = sha256_prefixed(canonical_bytes(state))
        if exclusive and after != before:
            validate_state(state)
            encoded = canonical_bytes(state)
            if len(encoded) > MAX_STATE_BYTES:
                raise Unavailable("receipt state exceeds size limit")
            atomic_write_private(target, encoded)
    finally:
        if lock_fd >= 0:
            os.close(lock_fd)


def resolve_binary(binary):
    if not binary:
        raise Unavailable("exograph binary not specified")
    resolved = shutil.which(binary)
    if not resolved:
        raise Unavailable("exograph binary not found")
    return resolved


class ReadOnlyClient:
    """One read-only stdio MCP session with `exograph serve`.

    `note_append` is blocked unconditionally inside this client so neither
    publisher nor recipient code can ever write to an Exograph vault.
    """

    def __init__(self, binary, root, chain, client_name="correction-exchange"):
        self.binary = resolve_binary(binary)
        self.root = str(Path(root).resolve(strict=True))
        self.chain = list(chain)
        self.client_name = client_name
        flags = ["--as", self.chain[-1]] + [
            item for owner in self.chain[:-1] for item in ("--for", owner)
        ]
        self.server = mcp.Server(self.binary, self.root, flags)
        self.timer = threading.Timer(SESSION_TIMEOUT, self.server.proc.kill)
        self.timer.start()

    def __enter__(self):
        try:
            self.server.handshake(self.client_name, "1")
        except Exception as exc:
            self.__exit__()
            raise Unavailable("server handshake failed") from exc
        return self

    def __exit__(self, *_):
        try:
            self.server.close()
        finally:
            if self.server.proc.stdout:
                self.server.proc.stdout.close()
            self.timer.cancel()

    def call(self, tool, **args):
        if tool == "note_append":
            raise Unavailable("read-only client refuses note_append")
        deadline = time.monotonic() + START_WAIT
        while True:
            try:
                ok, body, _ = self.server.call(tool, args)
            except Exception as exc:
                raise Unavailable("server call failed") from exc
            if ok or body["error"]["code"] != "not_indexed" or time.monotonic() > deadline:
                if mcp.check(tool, args, ok, body):
                    raise Unavailable("server response failed contract check")
                return ok, body
            time.sleep(0.2)

    def must(self, tool, **args):
        ok, body = self.call(tool, **args)
        if not ok or was_cut(body):
            raise Unavailable("tool call failed or was cut")
        return body


def verify_status(client):
    status = client.must("status")
    server = status["server"]
    skipped = status["vault"]["skipped"]
    if (server.get("config_error")
            or server.get("chain") != client.chain
            or skipped["unreadable"] != 0
            or skipped["oversize"] != 0):
        raise Unavailable("server status indicates skipped files, config error, or identity mismatch")
    return set(server["vaults"]), server.get("principal") or ""


def read_note_cached(client, vault, note_path, cache):
    cache_key = (vault, note_path)
    if cache_key in cache:
        return cache[cache_key]
    body = client.must(
        "read",
        vault=vault,
        note=note_path,
        verbosity="detailed",
        max_lines=MAX_READ_LINES,
    )
    loc = body["loc"]
    if (body["truncated"]
            or was_cut(body)
            or body.get("vaults") != [vault]
            or (loc["vault"], loc["note"]) != (vault, note_path)
            or sha256_prefixed(body["text"]) != loc["checksum"]
            or "lines" not in body):
        raise Unavailable("incomplete or inconsistent note read")
    rows = lines_of(body["text"])
    cache[cache_key] = (body, rows)
    return body, rows


def read_observation(client, key, cache, revisions, *, require_unique=False):
    vault, note_path, ident = key
    body, rows = read_note_cached(client, vault, note_path, cache)
    checksum = body["loc"]["checksum"]
    if revisions.setdefault((vault, note_path), checksum) != checksum:
        raise Unavailable("note changed during read")
    matches = [obs for obs in body["lines"] if key_of(obs["loc"]) == key]
    if not matches:
        raise Unavailable("observation line not found")
    if require_unique and len(matches) != 1:
        raise Ineligible("ambiguous_chain")
    verified_texts = []
    for obs in matches:
        loc = obs["loc"]
        first, last = loc["lines"]
        if (loc["checksum"] != checksum
                or not (1 <= first == last <= len(rows))
                or "\ufffd" in rows[first - 1]
                or compute_line_id(rows[first - 1]) != ident):
            raise Unavailable("observation line failed integrity check")
        verified_texts.append(rows[first - 1])
    return matches, verified_texts


def fetch_relation_edges(client, key):
    vault, note_path, ident = key
    args = {
        "vault": vault,
        "note": note_path,
        "line_id": ident,
        "direction": "both",
        "kind": ["relation"],
        "limit": 100,
    }
    edges = []
    for _ in range(MAX_LINK_PAGES):
        page = client.must("links", **args)
        if was_cut(page) or vault not in page.get("vaults", []):
            raise Unavailable("links response incomplete")
        edges.extend(page.get("edges") or [])
        if page["more"] is False:
            return edges
        cursor = page.get("cursor")
        if not cursor:
            raise Unavailable("missing pagination cursor")
        args["cursor"] = cursor
    raise Unavailable("relation links exceeded page budget")


def is_direct_human_author(obs):
    author = obs["author"]
    return (
        author.get("kind") == "human"
        and author.get("origin") == "record"
        and author.get("chain") == [author.get("actor")]
    )


def evidence_is_clean(obs):
    if any(not s.get("resolved") for s in obs.get("sources") or []):
        return False
    if any(a.get("drift") != "none" for a in obs.get("anchors") or []):
        return False
    if any(not p.get("resolved") for p in obs.get("pointers") or []):
        return False
    return True


def publisher_snapshot(client, target_key, *, require_correction):
    """Read and verify a published observation (and its supersession chain) in the origin root."""
    vault = target_key[0]
    readable, principal = verify_status(client)
    if vault not in readable:
        raise Unavailable("target vault is not readable")

    cache = {}
    revisions = {}

    def check_loc_revision(loc):
        if revisions.setdefault((loc["vault"], loc["note"]), loc["checksum"]) != loc["checksum"]:
            raise Unavailable("note revision changed during snapshot")

    matches, texts = read_observation(client, target_key, cache, revisions, require_unique=True)
    obs = matches[0]
    text = texts[0]

    if obs.get("provenance") != "stated":
        raise Ineligible("not_stated")
    if require_correction and obs.get("category") != "supersedes":
        raise Ineligible("not_supersedes")
    if not evidence_is_clean(obs):
        raise Ineligible("unresolved_evidence")
    if require_correction and obs.get("superseded_by"):
        raise Ineligible("already_superseded")

    valid_from = (obs.get("valid") or {}).get("from")
    try:
        effective_date = parse_iso_day(valid_from)
    except ValidationError as exc:
        raise Ineligible("invalid_effective_date") from exc

    # Verify all pointers in the target line resolve via links, and inspect incoming
    # endorsements / contradictions and outgoing supersessions.
    edges = fetch_relation_edges(client, target_key)
    outgoing_all = set()
    outgoing_supersedes = set()
    endorser_keys = set()
    dispute_keys = set()
    for edge in edges:
        src, dst = edge["from"], edge["to"]
        if "line_id" not in dst:
            continue
        if src["vault"] != vault or dst["vault"] != vault:
            raise Unavailable("cross-vault relation edge")
        name = edge["name"]
        if "line_id" not in src:
            if name in ("supersedes", "contradicts", "endorses"):
                raise Unavailable("unattributable relation edge")
            continue
        src_key, dst_key = key_of(src), key_of(dst)
        if target_key not in (src_key, dst_key):
            raise Unavailable("unrelated edge returned")
        check_loc_revision(src)
        check_loc_revision(dst)
        if src_key == target_key:
            outgoing_all.add(dst_key)
            if name == "supersedes":
                outgoing_supersedes.add(dst_key)
        if dst_key == target_key:
            if name == "supersedes" and require_correction:
                raise Ineligible("already_superseded")
            if name == "endorses":
                endorser_keys.add(src_key)
            elif name == "contradicts":
                dispute_keys.add(src_key)

    pointers = set(POINTER_RE.findall(text))
    if not (Counter(ident for _, ident in pointers) <= Counter(k[2] for k in outgoing_all)):
        raise Ineligible("unresolved_evidence")

    # Reject if any active (unsuperseded) contradiction points at this correction.
    if require_correction:
        for dkey in sorted(dispute_keys):
            d_matches, _ = read_observation(client, dkey, cache, revisions)
            if any(not d_obs.get("superseded_by") for d_obs in d_matches):
                raise Ineligible("disputed")

    # Determine review basis if this is a correction notice.
    review = None
    if require_correction:
        endorsement_dates = []
        for ekey in sorted(endorser_keys):
            e_matches, _ = read_observation(client, ekey, cache, revisions)
            for e_obs in e_matches:
                if (e_obs.get("category") == "endorsed"
                        and e_obs.get("provenance") == "stated"
                        and is_direct_human_author(e_obs)
                        and not e_obs.get("superseded_by")
                        and evidence_is_clean(e_obs)):
                    written = e_obs.get("written")
                    if written and ISO_DAY_RE.fullmatch(written):
                        parse_iso_day(written)
                        endorsement_dates.append(written)
        if endorsement_dates:
            review = {
                "reviewed": True,
                "basis": "human-endorsed",
                "reviewed_date": max(endorsement_dates),
            }
        elif is_direct_human_author(obs):
            written = obs.get("written")
            if not written or not ISO_DAY_RE.fullmatch(written):
                raise Ineligible("unreviewed")
            parse_iso_day(written)
            review = {
                "reviewed": True,
                "basis": "human-authored",
                "reviewed_date": written,
            }
        else:
            raise Ineligible("unreviewed")

    # Walk backwards along the supersession chain to establish exact linear sequence.
    chain_keys = [target_key]
    seen_chain = {target_key}
    current_key = target_key
    current_obs = obs
    current_supersedes = outgoing_supersedes

    while True:
        if current_obs.get("category") == "supersedes":
            if len(current_supersedes) != 1:
                raise Ineligible("ambiguous_chain")
            parent_key = next(iter(current_supersedes))
            if parent_key in seen_chain:
                raise Ineligible("ambiguous_chain")
            if len(chain_keys) >= MAX_CHAIN:
                raise Unavailable("supersession chain exceeds limit")
            seen_chain.add(parent_key)
            chain_keys.append(parent_key)
            p_matches, p_texts = read_observation(client, parent_key, cache, revisions, require_unique=True)
            p_obs = p_matches[0]
            p_text = p_texts[0]
            if not evidence_is_clean(p_obs):
                raise Ineligible("unresolved_evidence")
            p_edges = fetch_relation_edges(client, parent_key)
            p_outgoing_all = set()
            p_outgoing_supersedes = set()
            for edge in p_edges:
                src, dst = edge["from"], edge["to"]
                if "line_id" not in dst or "line_id" not in src:
                    continue
                if src["vault"] != vault or dst["vault"] != vault:
                    raise Unavailable("cross-vault relation edge")
                src_key, dst_key = key_of(src), key_of(dst)
                check_loc_revision(src)
                check_loc_revision(dst)
                if src_key == parent_key:
                    p_outgoing_all.add(dst_key)
                    if edge["name"] == "supersedes":
                        p_outgoing_supersedes.add(dst_key)
            p_pointers = set(POINTER_RE.findall(p_text))
            if not (Counter(ident for _, ident in p_pointers) <= Counter(k[2] for k in p_outgoing_all)):
                raise Ineligible("unresolved_evidence")
            current_key = parent_key
            current_obs = p_obs
            current_supersedes = p_outgoing_supersedes
        else:
            if current_supersedes:
                raise Ineligible("ambiguous_chain")
            break

    if require_correction and len(chain_keys) < 2:
        raise Ineligible("ambiguous_chain")

    readable_after, principal_after = verify_status(client)
    if vault not in readable_after or principal_after != principal:
        raise Unavailable("status changed during snapshot")

    return {
        "principal": principal,
        "sequence": len(chain_keys),
        "target_line_id": target_key[2],
        "superseded_line_id": chain_keys[1][2] if len(chain_keys) >= 2 else None,
        "effective_date": effective_date,
        "superseded": bool(obs.get("superseded_by")),
        "review": review,
        "revisions": sorted(revisions.items()),
    }


def stable_publisher_snapshot(client, target_key, *, require_correction):
    first = publisher_snapshot(client, target_key, require_correction=require_correction)
    second = publisher_snapshot(client, target_key, require_correction=require_correction)
    if first != second:
        raise Unavailable("origin memory changed during verification")
    return first


def run_describe_ref(args):
    origin_id = validate_origin_id(args.origin_id)
    stable_ref = validate_stable_ref(args.stable_ref)
    target_key = validate_local_ref(args.line)
    salt = read_salt_file(args.salt_file)
    chain = args.owners + [args.actor]
    with ReadOnlyClient(args.binary, args.root, chain, "correction-exchange-publisher") as client:
        snap = stable_publisher_snapshot(client, target_key, require_correction=False)
    return 0, {
        "schema": REF_SCHEMA,
        "origin_id": origin_id,
        "stable_ref": stable_ref,
        "sequence": snap["sequence"],
        "revision": compute_revision_id(origin_id, stable_ref, snap["target_line_id"], salt),
        "effective_date": snap["effective_date"],
        "superseded": snap["superseded"],
    }


def run_publish(args):
    if args.confirm and not args.out:
        raise ValidationError("--confirm requires --out")
    if args.out and not args.confirm:
        raise ValidationError("--out requires --confirm from preview")
    if args.out and is_within(args.out, args.root):
        raise ValidationError("--out must be outside the origin root")
    origin_id = validate_origin_id(args.origin_id)
    stable_ref = validate_stable_ref(args.stable_ref)
    target_key = validate_local_ref(args.line)
    salt = read_salt_file(args.salt_file)
    chain = args.owners + [args.actor]

    with ReadOnlyClient(args.binary, args.root, chain, "correction-exchange-publisher") as client:
        snap = stable_publisher_snapshot(client, target_key, require_correction=True)

    forbidden = [
        str(Path(args.root).resolve(strict=True)),
        target_key[1],
        target_key[2],
        snap["superseded_line_id"],
    ]
    if "/" in target_key[0]:
        forbidden.append(target_key[0])
    explanation = validate_explanation(args.explanation, forbidden=forbidden)

    notice = {
        "schema": NOTICE_SCHEMA,
        "origin_id": origin_id,
        "stable_ref": stable_ref,
        "sequence": snap["sequence"],
        "revision": compute_revision_id(origin_id, stable_ref, snap["target_line_id"], salt),
        "superseded_sequence": snap["sequence"] - 1,
        "superseded_revision": compute_revision_id(
            origin_id, stable_ref, snap["superseded_line_id"], salt
        ),
        "effective_date": snap["effective_date"],
        "review": snap["review"],
        "explanation": explanation,
    }
    notice["notice_id"] = compute_notice_id(notice)
    validate_notice(notice)
    confirmation = sha256_prefixed(canonical_bytes(notice))

    if not args.out:
        return 0, {
            "status": "preview",
            "notice": notice,
            "confirmation": confirmation,
            "excluded": EXCLUDED_FROM_NOTICE,
        }

    if not hmac.compare_digest(args.confirm, confirmation):
        return 1, {
            "status": "confirmation_mismatch",
            "expected_confirmation": confirmation,
        }

    atomic_write_private(args.out, canonical_bytes(notice) + b"\n")
    return 0, {
        "status": "written",
        "out": str(Path(args.out)),
        "notice_id": notice["notice_id"],
        "confirmation": confirmation,
    }


def classify_delivery(mapping, ledger_notices, notice):
    """Classify an incoming validated notice against explicit mapping and local receipt ledger.

    Enforces a strict bijection between sequence numbers and revision IDs across the
    baseline pin, all recorded notices, and the incoming notice so chain forks and
    equivocations are caught as conflicts.
    """
    base_seq = mapping["baseline_sequence"]
    base_rev = mapping["baseline_revision"]
    seq = notice["sequence"]
    rev = notice["revision"]
    sup_seq = notice["superseded_sequence"]
    sup_rev = notice["superseded_revision"]
    notice_id = notice["notice_id"]

    # Build known (sequence <-> revision) facts from baseline + recorded notices.
    seq_to_rev = {base_seq: base_rev}
    rev_to_seq = {base_rev: base_seq}
    seen_by_seq = {}

    def register_fact(s, r, source):
        if s in seq_to_rev and seq_to_rev[s] != r:
            return f"sequence {s} disagrees with {source}"
        if r in rev_to_seq and rev_to_seq[r] != s:
            return f"revision {r} disagrees with {source}"
        seq_to_rev[s] = r
        rev_to_seq[r] = s
        return None

    for rec_id, item in ledger_notices.items():
        if item["sequence"] in seen_by_seq:
            raise Unavailable("corrupt receipt ledger has duplicate sequence")
        seen_by_seq[item["sequence"]] = rec_id
        for s, r in (
            (item["sequence"], item["revision"]),
            (item["superseded_sequence"], item["superseded_revision"]),
        ):
            conflict = register_fact(s, r, "baseline or recorded history")
            if conflict:
                return {"delivery": "conflict", "conflict_reason": conflict}

    if notice_id in ledger_notices:
        recorded = ledger_notices[notice_id]
        if (recorded["sequence"] != seq
                or recorded["revision"] != rev
                or recorded["superseded_sequence"] != sup_seq
                or recorded["superseded_revision"] != sup_rev
                or recorded["effective_date"] != notice["effective_date"]):
            raise Unavailable("corrupt receipt ledger disagrees with notice digest")
        highest_seq = max([base_seq] + [item["sequence"] for item in ledger_notices.values()])
        missing = sorted(
            s for s in range(base_seq + 1, highest_seq) if s not in seen_by_seq
        )
        return {
            "delivery": "duplicate",
            "highest_sequence": highest_seq,
            "highest_revision": seq_to_rev[highest_seq],
            "missing_sequences": missing,
        }

    # Same sequence with a different notice_id is equivocation.
    if seq in seen_by_seq:
        return {
            "delivery": "conflict",
            "conflict_reason": f"different notice already recorded for sequence {seq}",
        }

    # Check incoming (seq, rev) and (sup_seq, sup_rev) against all known facts.
    for s, r in ((seq, rev), (sup_seq, sup_rev)):
        conflict = register_fact(s, r, "baseline or recorded history")
        if conflict:
            return {"delivery": "conflict", "conflict_reason": conflict}

    highest_seq = max([base_seq] + [item["sequence"] for item in ledger_notices.values()])
    highest_rev = seq_to_rev[highest_seq]

    if seq <= base_seq:
        missing = sorted(
            s for s in range(base_seq + 1, highest_seq) if s not in seen_by_seq
        )
        return {
            "delivery": "stale",
            "fills_gap": False,
            "stale_reason": "at_or_before_baseline",
            "highest_sequence": highest_seq,
            "highest_revision": highest_rev,
            "missing_sequences": missing,
        }

    if seq < highest_seq:
        remaining = sorted(
            s for s in range(base_seq + 1, highest_seq) if s not in seen_by_seq and s != seq
        )
        return {
            "delivery": "stale",
            "fills_gap": True,
            "stale_reason": "superseded_by_higher_recorded_revision",
            "superseded_by_recorded": highest_rev,
            "highest_sequence": highest_seq,
            "highest_revision": highest_rev,
            "missing_sequences": remaining,
        }

    if sup_seq == highest_seq and sup_rev == highest_rev:
        missing = sorted(
            s for s in range(base_seq + 1, highest_seq) if s not in seen_by_seq
        )
        return {
            "delivery": "applicable",
            "highest_sequence": highest_seq,
            "highest_revision": highest_rev,
            "missing_sequences": missing,
        }

    # seq > highest_seq and sup_seq > highest_seq: newer notice arrived out of order.
    missing = sorted(
        s for s in range(base_seq + 1, seq) if s not in seen_by_seq
    )
    return {
        "delivery": "out_of_order",
        "highest_sequence": highest_seq,
        "highest_revision": highest_rev,
        "missing_sequences": missing,
        "missing_prior_revision": sup_rev,
    }


def recipient_ref_snapshot(client, start_key):
    """Inspect one explicitly mapped local reference and its same-vault downstream dependents."""
    vault = start_key[0]
    readable, _ = verify_status(client)
    if vault not in readable:
        raise Unavailable("vault not readable")

    cache = {}
    revisions = {}

    def check_loc_revision(loc):
        if revisions.setdefault((loc["vault"], loc["note"]), loc["checksum"]) != loc["checksum"]:
            raise Unavailable("note changed during walk")

    start_matches, start_texts = read_observation(client, start_key, cache, revisions)
    start_obs = start_matches[0]
    start_text = start_texts[0]

    visited = {start_key}
    queue = deque([(start_key, 0)])
    dependents = {}
    local_supersessions = {}
    edge_count = 0

    while queue:
        current_key, depth = queue.popleft()
        cur_matches, _ = read_observation(client, current_key, cache, revisions)
        edges = fetch_relation_edges(client, current_key)
        seen_superseders = set()

        for edge in edges:
            src, dst = edge["from"], edge["to"]
            if "line_id" not in dst:
                continue
            if src["vault"] != vault or dst["vault"] != vault:
                raise Unavailable("cross-vault relation edge")
            name = edge["name"]
            if "line_id" not in src:
                if name in ("supersedes", "contradicts"):
                    raise Unavailable("unattributable relation edge")
                continue
            src_key, dst_key = key_of(src), key_of(dst)
            if current_key not in (src_key, dst_key):
                raise Unavailable("unrelated edge returned")
            check_loc_revision(src)
            check_loc_revision(dst)
            if dst_key != current_key:
                continue
            if name not in ("mentions", "supersedes", "contradicts"):
                continue

            edge_count += 1
            if edge_count > MAX_GRAPH_EDGES:
                raise Unavailable("dependent graph exceeded edge budget")

            if name == "supersedes":
                seen_superseders.add(src_key)

            src_matches, src_texts = read_observation(client, src_key, cache, revisions)
            src_obs = src_matches[0]
            src_text = src_texts[0]
            src_superseded = any(bool(m.get("superseded_by")) for m in src_matches)

            if current_key == start_key and name == "supersedes":
                local_supersessions[src_key] = {
                    "ref": format_ref(src_key),
                    "written": src_obs.get("written"),
                    "valid_from": (src_obs.get("valid") or {}).get("from"),
                    "excerpt": excerpt_of(src_text),
                    "locally_superseded": src_superseded,
                }
            elif src_key != start_key:
                dep_id = (src_key, name, current_key)
                if dep_id not in dependents or depth + 1 < dependents[dep_id]["depth"]:
                    dependents[dep_id] = {
                        "ref": format_ref(src_key),
                        "relation": name,
                        "via": format_ref(current_key),
                        "depth": depth + 1,
                        "category": src_obs.get("category"),
                        "provenance": src_obs.get("provenance"),
                        "written": src_obs.get("written"),
                        "valid_from": (src_obs.get("valid") or {}).get("from"),
                        "excerpt": excerpt_of(src_text),
                        "locally_superseded": src_superseded,
                    }

            if src_key not in visited:
                if len(visited) >= MAX_GRAPH_LINES:
                    raise Unavailable("dependent graph exceeded line budget")
                visited.add(src_key)
                queue.append((src_key, depth + 1))

        expected_superseders = {
            key_of(sup)
            for m in cur_matches
            for sup in (m.get("superseded_by") or [])
        }
        if seen_superseders != expected_superseders:
            raise Unavailable("superseded_by disagreed with relation edges")

    readable_after, _ = verify_status(client)
    if vault not in readable_after:
        raise Unavailable("vault access changed during walk")

    ordered_deps = sorted(
        dependents.values(),
        key=lambda item: (item["depth"], item["ref"], item["relation"], item["via"]),
    )
    ordered_supers = sorted(local_supersessions.values(), key=lambda item: item["ref"])
    return {
        "ref": format_ref(start_key),
        "status": "ok",
        "category": start_obs.get("category"),
        "provenance": start_obs.get("provenance"),
        "written": start_obs.get("written"),
        "valid_from": (start_obs.get("valid") or {}).get("from"),
        "excerpt": excerpt_of(start_text),
        "locally_superseded": any(bool(m.get("superseded_by")) for m in start_matches),
        "local_supersessions": ordered_supers,
        "dependents": ordered_deps,
    }


def inspect_local_ref(client, key):
    first = recipient_ref_snapshot(client, key)
    second = recipient_ref_snapshot(client, key)
    if first != second:
        raise Unavailable("recipient graph changed during preview")
    return first


def root_profile_id(root_path, chain):
    resolved = Path(root_path).resolve(strict=True)
    info = resolved.stat()
    return sha256_prefixed(canonical_bytes([str(resolved), info.st_dev, info.st_ino, list(chain)]))


def evaluate_recipient(args, state):
    raw_notice = read_bounded_file(args.notice, MAX_NOTICE_BYTES)
    try:
        notice = validate_notice(json.loads(raw_notice.decode("utf-8"), object_pairs_hook=unique_object))
    except (UnicodeDecodeError, ValueError, ValidationError) as exc:
        return 2, {
            "status": "invalid_notice",
            "error": str(exc),
            "authority": "advisory_only",
            "remote_authority_claimed": False,
            "vault_writes": 0,
            "complete": False,
        }

    raw_mappings = read_bounded_file(args.mappings, MAX_MAPPINGS_BYTES)
    try:
        known_origins, mappings = validate_mappings(
            json.loads(raw_mappings.decode("utf-8"), object_pairs_hook=unique_object)
        )
    except (UnicodeDecodeError, ValueError, ValidationError) as exc:
        return 2, {
            "status": "invalid_mappings",
            "error": str(exc),
            "authority": "advisory_only",
            "remote_authority_claimed": False,
            "vault_writes": 0,
            "complete": False,
        }

    origin_id = notice["origin_id"]
    stable_ref = notice["stable_ref"]
    base_response = {
        "origin_id": origin_id,
        "stable_ref": stable_ref,
        "notice_id": notice["notice_id"],
        "sequence": notice["sequence"],
        "revision": notice["revision"],
        "superseded_sequence": notice["superseded_sequence"],
        "superseded_revision": notice["superseded_revision"],
        "effective_date": notice["effective_date"],
        "review": notice["review"],
        "explanation": notice["explanation"],
        "authority": "advisory_only",
        "remote_authority_claimed": False,
        "vault_writes": 0,
    }

    if origin_id not in known_origins:
        return 1, {
            **base_response,
            "status": "rejected",
            "delivery": "unknown_publisher",
            "action_needed": False,
            "complete": True,
        }

    pair = (origin_id, stable_ref)
    if pair not in mappings:
        return 1, {
            **base_response,
            "status": "rejected",
            "delivery": "unmapped_reference",
            "action_needed": False,
            "complete": True,
        }

    mapping = mappings[pair]
    chain = args.owners + [args.actor]
    profile = root_profile_id(args.root, chain)
    mapping_key = f"{origin_id}|{stable_ref}"
    ledger_notices = state["profiles"].get(profile, {}).get(mapping_key, {}).get("notices", {})

    classification = classify_delivery(mapping, ledger_notices, notice)
    delivery = classification["delivery"]

    if delivery == "conflict":
        return 1, {
            **base_response,
            "status": "rejected",
            "delivery": "conflict",
            "conflict_reason": classification["conflict_reason"],
            "action_needed": False,
            "complete": True,
        }

    if delivery == "duplicate":
        return 0, {
            **base_response,
            "status": "ok",
            "delivery": "duplicate",
            "action_needed": False,
            "highest_sequence": classification["highest_sequence"],
            "highest_revision": classification["highest_revision"],
            "missing_sequences": classification["missing_sequences"],
            "affected_refs": [],
            "complete": True,
        }

    if delivery == "stale":
        result = {
            **base_response,
            "status": "ok",
            "delivery": "stale",
            "action_needed": False,
            "fills_gap": classification["fills_gap"],
            "stale_reason": classification["stale_reason"],
            "highest_sequence": classification["highest_sequence"],
            "highest_revision": classification["highest_revision"],
            "missing_sequences": classification["missing_sequences"],
            "affected_refs": [],
            "complete": True,
        }
        if "superseded_by_recorded" in classification:
            result["superseded_by_recorded"] = classification["superseded_by_recorded"]
        if classification["fills_gap"] and args.state:
            token_payload = [
                profile,
                mapping_key,
                sha256_prefixed(canonical_bytes(ledger_notices)),
                notice["notice_id"],
                "stale_gap",
            ]
            result["ack_token"] = sha256_prefixed(canonical_bytes(token_payload))
        return 0, result

    # `applicable` or `out_of_order`: inspect explicitly mapped local references read-only.
    try:
        with ReadOnlyClient(args.binary, args.root, chain, "correction-exchange-recipient") as client:
            verify_status(client)
            affected = []
            for key in mapping["parsed_refs"]:
                try:
                    affected.append(inspect_local_ref(client, key))
                except (Unavailable, LookupError, TypeError, ValueError):
                    affected.append({
                        "ref": format_ref(key),
                        "status": "unavailable",
                        "dependents": None,
                    })
            readable_end, _ = verify_status(client)
            for idx, key in enumerate(mapping["parsed_refs"]):
                if key[0] not in readable_end:
                    affected[idx] = {
                        "ref": format_ref(key),
                        "status": "unavailable",
                        "dependents": None,
                    }
    except Unavailable:
        return 2, {
            **base_response,
            "status": "unavailable",
            "delivery": delivery,
            "action_needed": True,
            "highest_sequence": classification["highest_sequence"],
            "highest_revision": classification["highest_revision"],
            "missing_sequences": classification["missing_sequences"],
            "affected_refs": None,
            "complete": False,
        }

    complete = all(item["status"] == "ok" for item in affected)
    result = {
        **base_response,
        "status": "ok" if complete else "incomplete",
        "delivery": delivery,
        "action_needed": True,
        "highest_sequence": classification["highest_sequence"],
        "highest_revision": classification["highest_revision"],
        "missing_sequences": classification["missing_sequences"],
        "affected_refs": affected,
        "complete": complete,
    }
    if "missing_prior_revision" in classification:
        result["missing_prior_revision"] = classification["missing_prior_revision"]
    if complete and args.state:
        token_payload = [
            profile,
            mapping_key,
            sha256_prefixed(canonical_bytes(ledger_notices)),
            notice["notice_id"],
            affected,
        ]
        result["ack_token"] = sha256_prefixed(canonical_bytes(token_payload))
    return (0 if complete else 2), result


def run_preview(args):
    if args.state and is_within(args.state, args.root):
        raise ValidationError("--state must be outside the recipient root")
    with receipt_state(args.state, exclusive=False) as state:
        return evaluate_recipient(args, state)


def run_ack(args):
    if is_within(args.state, args.root):
        raise ValidationError("--state must be outside the recipient root")
    with receipt_state(args.state, exclusive=True) as state:
        code, preview = evaluate_recipient(args, state)
        if preview.get("delivery") == "duplicate":
            return 0, {
                "status": "duplicate",
                "delivery": "duplicate",
                "notice_id": preview["notice_id"],
                "highest_sequence": preview["highest_sequence"],
                "highest_revision": preview["highest_revision"],
                "missing_sequences": preview["missing_sequences"],
                "authority": "advisory_only",
                "remote_authority_claimed": False,
                "vault_writes": 0,
            }
        expected_token = preview.get("ack_token")
        if code != 0 or not expected_token:
            status = preview.get("status", "rejected")
            if code == 0 and not expected_token:
                status = "not_ackable"
            return code or 1, {
                "status": status,
                "delivery": preview.get("delivery"),
                "authority": "advisory_only",
                "remote_authority_claimed": False,
                "vault_writes": 0,
                "complete": preview.get("complete", False),
            }
        if not hmac.compare_digest(args.token, expected_token):
            return 1, {
                "status": "stale_token",
                "delivery": preview["delivery"],
                "authority": "advisory_only",
                "remote_authority_claimed": False,
                "vault_writes": 0,
            }

        chain = args.owners + [args.actor]
        profile = root_profile_id(args.root, chain)
        mapping_key = f"{preview['origin_id']}|{preview['stable_ref']}"
        notices = (
            state["profiles"]
            .setdefault(profile, {})
            .setdefault(mapping_key, {"notices": {}})["notices"]
        )
        if len(notices) >= MAX_LEDGER_NOTICES:
            raise Unavailable("receipt ledger entry limit reached")
        notices[preview["notice_id"]] = {
            "sequence": preview["sequence"],
            "revision": preview["revision"],
            "superseded_sequence": preview["superseded_sequence"],
            "superseded_revision": preview["superseded_revision"],
            "effective_date": preview["effective_date"],
        }

        # Recompute monotonic high-water mark and remaining gaps.
        raw_mappings = read_bounded_file(args.mappings, MAX_MAPPINGS_BYTES)
        _, mappings = validate_mappings(
            json.loads(raw_mappings.decode("utf-8"), object_pairs_hook=unique_object)
        )
        mapping = mappings[(preview["origin_id"], preview["stable_ref"])]
        base_seq = mapping["baseline_sequence"]
        seq_to_rev = {base_seq: mapping["baseline_revision"]}
        seen_seqs = set()
        for item in notices.values():
            seq_to_rev[item["sequence"]] = item["revision"]
            seen_seqs.add(item["sequence"])
        highest_seq = max([base_seq] + list(seen_seqs))
        missing = sorted(s for s in range(base_seq + 1, highest_seq) if s not in seen_seqs)

        return 0, {
            "status": "acknowledged",
            "delivery": preview["delivery"],
            "notice_id": preview["notice_id"],
            "highest_sequence": highest_seq,
            "highest_revision": seq_to_rev[highest_seq],
            "missing_sequences": missing,
            "authority": "advisory_only",
            "remote_authority_claimed": False,
            "vault_writes": 0,
        }


def build_parser():
    default_binary = os.environ.get("EXOGRAPH_BINARY", os.environ.get("EXOGRAPH", "exograph"))
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common(cmd):
        cmd.add_argument("--root", required=True)
        cmd.add_argument("--as", dest="actor", required=True)
        cmd.add_argument("--for", dest="owners", action="append", default=[])
        cmd.add_argument("--binary", default=default_binary)

    desc = sub.add_parser("describe-ref", help="Export an opaque baseline reference from origin root")
    add_common(desc)
    desc.add_argument("--origin-id", required=True)
    desc.add_argument("--stable-ref", required=True)
    desc.add_argument("--line", required=True, metavar="VAULT:PATH.md#^LINE_ID")
    desc.add_argument("--salt-file")

    pub = sub.add_parser("publish", help="Preview or emit a reviewed correction notice from origin root")
    add_common(pub)
    pub.add_argument("--origin-id", required=True)
    pub.add_argument("--stable-ref", required=True)
    pub.add_argument("--line", required=True, metavar="VAULT:PATH.md#^LINE_ID")
    pub.add_argument("--explanation", required=True)
    pub.add_argument("--salt-file")
    pub.add_argument("--out")
    pub.add_argument("--confirm")

    prev = sub.add_parser("preview", help="Preview affected local references in recipient root")
    add_common(prev)
    prev.add_argument("--mappings", required=True)
    prev.add_argument("--notice", required=True)
    prev.add_argument("--state")

    ack = sub.add_parser("ack", help="Record receipt of a previewed notice in local recipient state")
    add_common(ack)
    ack.add_argument("--mappings", required=True)
    ack.add_argument("--notice", required=True)
    ack.add_argument("--state", required=True)
    ack.add_argument("--token", required=True)

    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "describe-ref":
            code, output = run_describe_ref(args)
        elif args.command == "publish":
            code, output = run_publish(args)
        elif args.command == "preview":
            code, output = run_preview(args)
        else:
            code, output = run_ack(args)
    except Ineligible as exc:
        code, output = 1, {"status": "ineligible", "reason": exc.reason}
    except ValidationError as exc:
        code, output = 2, {"status": "invalid_input", "error": str(exc)}
    except (Unavailable, OSError, RuntimeError, ValueError, TypeError, LookupError):
        # Never replay raw server errors, vault paths, or private note contents.
        code, output = 2, {"status": "unavailable"}
    print(json.dumps(output, indent=2, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
