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
sys.path.insert(0, str(REPO / "examples/current-answer"))
from endorsement import is_endorsement  # noqa: E402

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
MAX_SEQUENCE = 10_000
MAX_SEQUENCE_GAP = MAX_LEDGER_NOTICES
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
    r"[a-z][a-z0-9+.-]*://|mailto:|\[\[|\]\]|\(by:|src:\[\[|@effective"
    r"|\b(?:team|person|agent)/[a-z0-9][a-z0-9-]*\b",
    re.IGNORECASE,
)
STRIP_TOKENS = (
    r"#(?:stated|inferred|hunch)\b",
    r"\(by:[^)]*\)",
    r"\(unsourced - owner fiat, [^)]*\)",
    r"src:\[\[[^\]]*\]\](?: @m\d+| @\d{4}(?:-\d\d){0,2}| p\.\d+)?",
)

WITHHELD_STRUCTURED_FIELDS = [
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
OPERATOR_REVIEW_NOTE = (
    "Confirm explanation contains only permitted public text; automated checks "
    "block known internal identifiers and URI schemes but cannot classify arbitrary prose."
)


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


def title_of(rows):
    if rows[:1] == ["---"] and "---" in rows[1:]:
        front = rows[1 : rows.index("---", 1)]
        for idx, line in enumerate(front):
            found = re.match(r"title:\s*(.*?)\s*$", line)
            if not found:
                continue
            parts = [found.group(1)] if found.group(1) not in (">", ">-", ">+") else []
            for more in front[idx + 1 :]:
                if not more[:1].isspace() or not more.strip():
                    break
                parts.append(more.strip())
            title = " ".join(parts)
            if len(title) > 1 and title[0] == title[-1] and title[0] in "\"'":
                title = (
                    title[1:-1].replace("''", "'")
                    if title[0] == "'"
                    else title[1:-1].replace('\\"', '"')
                )
            return title
    return next((line[2:].strip() for line in rows if line.startswith("# ")), None)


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


def plain_excerpt(text):
    words = " ".join(text.split())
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


def validate_explanation(value, *, forbidden_substrings=(), forbidden_words=()):
    if not isinstance(value, str):
        raise ValidationError("explanation must be a string")
    if not value or len(value) > MAX_EXPLANATION_CHARS or value != value.strip():
        raise ValidationError(
            f"explanation must be 1..{MAX_EXPLANATION_CHARS} chars without outer whitespace"
        )
    if any(not ch.isprintable() or ch in "\r\n\t" for ch in value):
        raise ValidationError("explanation must be single-line printable text")
    if DISALLOWED_EXPLANATION_RE.search(value):
        raise ValidationError("explanation must not contain URI schemes, code anchors, or vault tokens")
    lowered = value.casefold()
    for token in forbidden_substrings:
        if token and len(token) >= 3 and token.casefold() in lowered:
            raise ValidationError("explanation must not contain internal origin identifiers")
    for word in forbidden_words:
        if word and re.search(
            r"(?<![A-Za-z0-9_])" + re.escape(word) + r"(?![A-Za-z0-9_])",
            value,
            re.IGNORECASE,
        ):
            raise ValidationError("explanation must not contain internal origin names or titles")
    return value


def validate_public_id_not_internal(label, value, forbidden_ids):
    lowered = value.casefold()
    for token in forbidden_ids:
        if not token or token.casefold() not in lowered:
            continue
        # A one-letter organisation should only match an entire identifier component.
        if len(token) >= 3 or re.search(
            r"(?<![a-z0-9])" + re.escape(token.casefold()) + r"(?![a-z0-9])", lowered
        ):
            raise ValidationError(f"{label} must not expose raw line_id or internal origin identifiers")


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
    if (type(seq) is not int or type(sup_seq) is not int
            or not (2 <= seq <= MAX_SEQUENCE)
            or sup_seq != seq - 1):
        raise ValidationError(
            f"sequence must be an integer in 2..{MAX_SEQUENCE} with superseded_sequence == sequence - 1"
        )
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


def mapping_refs_digest(local_refs):
    return sha256_prefixed(canonical_bytes(sorted(local_refs)))


def mapping_entry_digest(mapping):
    return sha256_prefixed(
        canonical_bytes(
            {
                "origin_id": mapping["origin_id"],
                "stable_ref": mapping["stable_ref"],
                "baseline_revision": mapping["baseline_revision"],
                "baseline_sequence": mapping["baseline_sequence"],
                "local_refs": sorted(mapping["local_refs"]),
            }
        )
    )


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
        if type(base_seq) is not int or not (1 <= base_seq <= MAX_SEQUENCE):
            raise ValidationError(f"baseline_sequence must be an integer in 1..{MAX_SEQUENCE}")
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


def read_bounded_file(path, limit, *, owner_only=False, dir_fd=None):
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        fd = os.open(path, flags, dir_fd=dir_fd)
    except OSError as exc:
        raise Unavailable("file unavailable") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise Unavailable("not a regular file")
        if owner_only and (
            info.st_uid != os.getuid()
            or (info.st_mode & 0o077)
            or info.st_nlink != 1
        ):
            raise Unavailable("file permissions, ownership, or link count are not private")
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
        return None, None, None
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise Unavailable("salt file unavailable") from exc
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or (info.st_mode & 0o077)
                or info.st_nlink != 1):
            raise Unavailable("salt file permissions, ownership, or link count are not private")
        dev_ino = (info.st_dev, info.st_ino)
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            raw = handle.read(MAX_SALT_BYTES + 1)
    finally:
        if fd >= 0:
            os.close(fd)
    if len(raw) > MAX_SALT_BYTES:
        raise Unavailable("salt file exceeds size limit")
    if len(raw) < MIN_SALT_BYTES:
        raise ValidationError(f"salt file must contain {MIN_SALT_BYTES}..{MAX_SALT_BYTES} bytes")
    return raw, dev_ino, Path(path).resolve(strict=True)


def _open_dir_nofollow_outside(parent_resolved, root_dev_ino):
    """Open canonical parent_resolved step-by-step with O_NOFOLLOW, rejecting root_dev_ino at every hop."""
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    parts = parent_resolved.parts
    if not parts or parts[0] != "/":
        raise ValidationError("expected absolute canonical destination directory")
    cur_fd = os.open("/", dir_flags)
    try:
        info = os.fstat(cur_fd)
        if (info.st_dev, info.st_ino) == root_dev_ino:
            raise ValidationError("output path must be outside the Exograph root")
        for seg in parts[1:]:
            try:
                next_fd = os.open(seg, dir_flags, dir_fd=cur_fd)
            except OSError as exc:
                raise Unavailable("destination directory traversal failed") from exc
            os.close(cur_fd)
            cur_fd = next_fd
            info = os.fstat(cur_fd)
            if (info.st_dev, info.st_ino) == root_dev_ino:
                raise ValidationError("output path must be outside the Exograph root")
        return cur_fd
    except BaseException:
        os.close(cur_fd)
        raise


@contextmanager
def pin_output_dir(target_path, forbidden_root):
    """Validate target_path's existing parent is outside forbidden_root and pin it via O_NOFOLLOW walk.

    Never creates parent directories (preventing `missing/../../vault/...` mutations).
    Every hop of the canonical parent path is opened with `O_NOFOLLOW` and checked by
    `(st_dev, st_ino)` against `forbidden_root`, so replacing an intermediate directory
    with a symlink fails closed instead of following into a vault.
    """
    target = Path(target_path)
    name = target.name
    if not name or name in (".", ".."):
        raise ValidationError("invalid target filename")
    root_resolved = Path(forbidden_root).resolve(strict=True)
    root_stat = root_resolved.stat()
    root_dev_ino = (root_stat.st_dev, root_stat.st_ino)

    parent_resolved = target.parent.resolve(strict=True)
    if parent_resolved == root_resolved or root_resolved in parent_resolved.parents:
        raise ValidationError("output path must be outside the Exograph root")

    dir_fd = _open_dir_nofollow_outside(parent_resolved, root_dev_ino)
    try:
        yield dir_fd, name, parent_resolved
    finally:
        os.close(dir_fd)


def atomic_write_private(name, data, *, dir_fd, forbidden_dev_ino=None):
    try:
        existing = os.lstat(name, dir_fd=dir_fd)
    except FileNotFoundError:
        existing = None
    if existing is not None:
        if forbidden_dev_ino is not None and (existing.st_dev, existing.st_ino) == forbidden_dev_ino:
            raise ValidationError("--out must not overwrite --salt-file")
        if (stat.S_ISLNK(existing.st_mode)
                or stat.S_ISDIR(existing.st_mode)
                or not stat.S_ISREG(existing.st_mode)
                or existing.st_nlink != 1):
            raise Unavailable("refusing to overwrite symlink, directory, non-regular, or hard-linked file")

    tmp_name = f".{name}.{os.getpid()}.{secrets.token_hex(6)}.tmp"
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(tmp_name, flags, 0o600, dir_fd=dir_fd)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as handle:
            fd = -1
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        try:
            os.unlink(tmp_name, dir_fd=dir_fd)
        except OSError:
            pass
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
                    "mapped_refs_digest",
                }
                if not isinstance(item, dict) or set(item.keys()) != fields:
                    raise Unavailable("invalid notice record in receipt state")
                seq = item["sequence"]
                sup_seq = item["superseded_sequence"]
                if (type(seq) is not int or type(sup_seq) is not int
                        or not (2 <= seq <= MAX_SEQUENCE)
                        or sup_seq != seq - 1):
                    raise Unavailable("invalid sequence in receipt state")
                if not isinstance(item["mapped_refs_digest"], str) or not NOTICE_ID_RE.fullmatch(
                    item["mapped_refs_digest"]
                ):
                    raise Unavailable("invalid mapped_refs_digest in receipt state")
                try:
                    validate_revision_id(item["revision"])
                    validate_revision_id(item["superseded_revision"])
                    parse_iso_day(item["effective_date"])
                except ValidationError as exc:
                    raise Unavailable("invalid metadata in receipt state") from exc
                if item["revision"] == item["superseded_revision"]:
                    raise Unavailable("self-superseding record in receipt state")
    return data


def open_private_lock(lock_name, *, exclusive, dir_fd):
    """Open or safely create a private, single-link regular lock file via pinned dir_fd."""
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    nonblock = getattr(os, "O_NONBLOCK", 0)
    if exclusive:
        try:
            fd = os.open(
                lock_name,
                os.O_CREAT | os.O_EXCL | os.O_RDWR | nofollow | nonblock,
                0o600,
                dir_fd=dir_fd,
            )
            try:
                os.fchmod(fd, 0o600)
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
                    raise Unavailable("created lock file failed safety check")
            except BaseException:
                os.close(fd)
                raise
            return fd
        except FileExistsError:
            try:
                fd = os.open(lock_name, os.O_RDWR | nofollow | nonblock, dir_fd=dir_fd)
            except OSError as exc:
                raise Unavailable("could not open existing state lock") from exc
        except OSError as exc:
            raise Unavailable("could not create state lock") from exc
    else:
        try:
            fd = os.open(lock_name, os.O_RDONLY | nofollow | nonblock, dir_fd=dir_fd)
        except OSError as exc:
            raise Unavailable("could not open state lock") from exc

    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or (info.st_mode & 0o077)
                or info.st_nlink != 1):
            raise Unavailable("state lock permissions, ownership, or link count are not private")
    except BaseException:
        os.close(fd)
        raise
    return fd


@contextmanager
def receipt_state(path, forbidden_root, *, exclusive=False):
    """Load and optionally update a locked, owner-only receipt ledger pinned via dir_fd."""
    if path is None:
        yield {"schema": STATE_SCHEMA, "profiles": {}}
        return
    with pin_output_dir(path, forbidden_root) as (dir_fd, name, _):
        try:
            target_info = os.lstat(name, dir_fd=dir_fd)
        except FileNotFoundError:
            target_info = None
        if target_info is not None and (stat.S_ISLNK(target_info.st_mode) or stat.S_ISDIR(target_info.st_mode)):
            raise Unavailable("state path cannot be a symlink or directory")
        if not exclusive and target_info is None:
            yield {"schema": STATE_SCHEMA, "profiles": {}}
            return

        lock_name = name + ".lock"
        lock_fd = -1
        try:
            if exclusive:
                lock_fd = open_private_lock(lock_name, exclusive=True, dir_fd=dir_fd)
                fcntl.flock(lock_fd, fcntl.LOCK_EX)
            else:
                try:
                    os.lstat(lock_name, dir_fd=dir_fd)
                    lock_exists = True
                except FileNotFoundError:
                    lock_exists = False
                if lock_exists:
                    lock_fd = open_private_lock(lock_name, exclusive=False, dir_fd=dir_fd)
                    fcntl.flock(lock_fd, fcntl.LOCK_SH)
            try:
                os.lstat(name, dir_fd=dir_fd)
                target_exists = True
            except FileNotFoundError:
                target_exists = False
            if target_exists:
                raw = read_bounded_file(name, MAX_STATE_BYTES, owner_only=True, dir_fd=dir_fd)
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
                atomic_write_private(name, encoded, dir_fd=dir_fd)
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
            or not server.get("principal")
            or server.get("chain") != client.chain
            or skipped["unreadable"] != 0
            or skipped["oversize"] != 0):
        raise Unavailable("server status indicates skipped files, config error, or identity mismatch")
    return set(server["vaults"]), server["principal"]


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
            or sha256_prefixed(body["text"]) != loc["checksum"]):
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
    matches = [obs for obs in (body.get("lines") or []) if key_of(obs["loc"]) == key]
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


def collect_obs_identifiers(key, obs, cache, substrings, words, raw_ids):
    vault, note_path, ident = key
    if "/" in vault:
        substrings.add(vault)
    substrings.add(note_path)
    substrings.add(ident)
    raw_ids.add(ident)
    note_entry = cache.get((vault, note_path))
    if note_entry:
        note_title = title_of(note_entry[1])
        if note_title:
            if len(note_title) >= 4:
                substrings.add(note_title)
            words.add(note_title)
    for src in obs.get("sources") or []:
        target = src.get("target")
        if target:
            if len(target) >= 4:
                substrings.add(target)
            words.add(target)
    author = obs.get("author") or {}
    author_id = author.get("id")
    if isinstance(author_id, str) and author_id:
        substrings.add(author_id)
        raw_ids.add(author_id)
    actors = list(author.get("chain") or [])
    if author.get("actor"):
        actors.append(author["actor"])
    for actor in actors:
        if isinstance(actor, str) and actor:
            substrings.add(actor)
            _, _, short = actor.partition(":")
            if short:
                words.add(short)


def evidence_is_clean(obs):
    if any(not s.get("resolved") for s in obs.get("sources") or []):
        return False
    if any(a.get("drift") != "none" for a in obs.get("anchors") or []):
        return False
    if any(not p.get("resolved") for p in obs.get("pointers") or []):
        return False
    return True


def verify_review_and_disputes(client, obs, endorser_keys, dispute_keys, cache, revisions,
                               forbidden_substrings, forbidden_words, raw_ids):
    """Verify no active dispute and determine human review basis for a correction observation."""
    for dkey in sorted(dispute_keys):
        d_matches, _ = read_observation(client, dkey, cache, revisions)
        for d_obs in d_matches:
            collect_obs_identifiers(dkey, d_obs, cache, forbidden_substrings, forbidden_words, raw_ids)
        if any(not d_obs.get("superseded_by") for d_obs in d_matches):
            raise Ineligible("disputed")

    endorsement_dates = []
    for ekey in sorted(endorser_keys):
        e_matches, texts = read_observation(client, ekey, cache, revisions)
        for e_obs, text in zip(e_matches, texts):
            collect_obs_identifiers(ekey, e_obs, cache, forbidden_substrings, forbidden_words, raw_ids)
            if (e_obs.get("category") == "endorsed"
                    and is_endorsement(text, ekey[2], e_obs.get("pointers", []))
                    and e_obs.get("provenance") == "stated"
                    and is_direct_human_author(e_obs)
                    and not e_obs.get("superseded_by")
                    and evidence_is_clean(e_obs)):
                written = e_obs.get("written")
                if written and ISO_DAY_RE.fullmatch(written):
                    parse_iso_day(written)
                    endorsement_dates.append(written)
    if endorsement_dates:
        return {
            "reviewed": True,
            "basis": "human-endorsed",
            "reviewed_date": max(endorsement_dates),
        }
    if is_direct_human_author(obs):
        written = obs.get("written")
        if not written or not ISO_DAY_RE.fullmatch(written):
            raise Ineligible("unreviewed")
        parse_iso_day(written)
        return {
            "reviewed": True,
            "basis": "human-authored",
            "reviewed_date": written,
        }
    raise Ineligible("unreviewed")


def publisher_snapshot(client, target_key, *, require_correction, allow_historical=False):
    """Read and verify a published observation and its linear, reviewed supersession chain."""
    vault = target_key[0]
    readable, principal = verify_status(client)
    if vault not in readable:
        raise Unavailable("target vault is not readable")

    cache = {}
    revisions = {}
    forbidden_substrings = {principal}
    forbidden_words = {principal}
    raw_ids = {principal}
    seen_chain = set()

    def read_revision(key, *, historical_successor=False):
        # Both directions share one budget and the same checks for every revision.
        if key in seen_chain:
            raise Ineligible("ambiguous_chain")
        if len(seen_chain) >= MAX_CHAIN:
            raise Unavailable("supersession chain exceeds limit")
        seen_chain.add(key)
        matches, texts = read_observation(client, key, cache, revisions, require_unique=True)
        obs = matches[0]
        collect_obs_identifiers(key, obs, cache, forbidden_substrings, forbidden_words, raw_ids)
        edges = fetch_relation_edges(client, key)
        outgoing_all = set()
        parents = set()
        children = set()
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
            if key not in (src_key, dst_key):
                raise Unavailable("unrelated edge returned")
            for loc in (src, dst):
                note = (loc["vault"], loc["note"])
                if revisions.setdefault(note, loc["checksum"]) != loc["checksum"]:
                    raise Unavailable("note revision changed during snapshot")
                raw_ids.add(loc["line_id"])
                forbidden_substrings.update((loc["line_id"], loc["note"]))
            if src_key == key:
                outgoing_all.add(dst_key)
                if name == "supersedes":
                    parents.add(dst_key)
            if dst_key == key:
                if name == "supersedes":
                    children.add(src_key)
                elif name == "endorses":
                    endorser_keys.add(src_key)
                elif name == "contradicts":
                    dispute_keys.add(src_key)

        expected_children = {key_of(sup) for sup in (obs.get("superseded_by") or [])}
        if children != expected_children:
            raise Unavailable("superseded_by disagreed with relation edges")
        if not historical_successor:
            pointers = set(POINTER_RE.findall(texts[0]))
            if not evidence_is_clean(obs) or not (
                Counter(ident for _, ident in pointers) <= Counter(k[2] for k in outgoing_all)
            ):
                raise Ineligible("unresolved_evidence")
        return obs, parents, children, endorser_keys, dispute_keys

    def review_revision(obs, endorsers, disputes):
        return verify_review_and_disputes(
            client, obs, endorsers, disputes, cache, revisions,
            forbidden_substrings, forbidden_words, raw_ids,
        )

    obs, parents, successors, endorsers, disputes = read_revision(target_key)
    if obs.get("provenance") != "stated":
        raise Ineligible("not_stated")
    if require_correction and obs.get("category") != "supersedes":
        raise Ineligible("not_supersedes")
    if require_correction and not allow_historical and obs.get("superseded_by"):
        raise Ineligible("already_superseded")

    valid_from = (obs.get("valid") or {}).get("from")
    try:
        effective_date = parse_iso_day(valid_from)
    except ValidationError as exc:
        raise Ineligible("invalid_effective_date") from exc

    review = review_revision(obs, endorsers, disputes) if require_correction else None
    chain_keys = [target_key]
    current = obs
    while current.get("category") == "supersedes":
        if len(parents) != 1:
            raise Ineligible("ambiguous_chain")
        parent = next(iter(parents))
        current, parents, children, endorsers, disputes = read_revision(parent)
        if children != {chain_keys[-1]}:
            raise Ineligible("ambiguous_chain")
        chain_keys.append(parent)
        if require_correction and current.get("category") == "supersedes":
            if current.get("provenance") != "stated":
                raise Ineligible("unreviewed_ancestor")
            try:
                parse_iso_day((current.get("valid") or {}).get("from"))
                review_revision(current, endorsers, disputes)
            except (ValidationError, Ineligible) as exc:
                raise Ineligible("unreviewed_ancestor") from exc
    if parents:
        raise Ineligible("ambiguous_chain")

    # Re-exporting an older correction must reject forks and merges after it too.
    # Successors count toward the budget but do not change the target's sequence.
    if require_correction and allow_historical:
        previous = target_key
        while successors:
            if len(successors) != 1:
                raise Ineligible("ambiguous_chain")
            successor = next(iter(successors))
            current, parents, successors, _, _ = read_revision(successor, historical_successor=True)
            if current.get("category") != "supersedes" or parents != {previous}:
                raise Ineligible("ambiguous_chain")
            previous = successor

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
        "forbidden_substrings": sorted(forbidden_substrings),
        "forbidden_words": sorted(forbidden_words),
        "raw_ids": sorted(raw_ids),
        "revisions": sorted(revisions.items()),
    }


def stable_publisher_snapshot(client, target_key, *, require_correction, allow_historical=False):
    first = publisher_snapshot(
        client,
        target_key,
        require_correction=require_correction,
        allow_historical=allow_historical,
    )
    second = publisher_snapshot(
        client,
        target_key,
        require_correction=require_correction,
        allow_historical=allow_historical,
    )
    if first != second:
        raise Unavailable("origin memory changed during verification")
    return first


def run_describe_ref(args):
    origin_id = validate_origin_id(args.origin_id)
    stable_ref = validate_stable_ref(args.stable_ref)
    target_key = validate_local_ref(args.line)
    salt, _, _ = read_salt_file(args.salt_file)
    chain = args.owners + [args.actor]
    with ReadOnlyClient(args.binary, args.root, chain, "correction-exchange-publisher") as client:
        snap = stable_publisher_snapshot(client, target_key, require_correction=False)
    validate_public_id_not_internal("stable_ref", stable_ref, snap["raw_ids"])
    validate_public_id_not_internal("origin_id", origin_id.removeprefix("origin:"), snap["raw_ids"])
    return 0, {
        "schema": REF_SCHEMA,
        "origin_id": origin_id,
        "stable_ref": stable_ref,
        "sequence": snap["sequence"],
        "revision": compute_revision_id(origin_id, stable_ref, snap["target_line_id"], salt),
        "effective_date": snap["effective_date"],
        "superseded": snap["superseded"],
    }


def _build_publish_payload(args, resolved_root, salt):
    origin_id = validate_origin_id(args.origin_id)
    stable_ref = validate_stable_ref(args.stable_ref)
    target_key = validate_local_ref(args.line)
    chain = args.owners + [args.actor]

    with ReadOnlyClient(args.binary, resolved_root, chain, "correction-exchange-publisher") as client:
        snap = stable_publisher_snapshot(
            client,
            target_key,
            require_correction=True,
            allow_historical=args.historical,
        )

    validate_public_id_not_internal("stable_ref", stable_ref, snap["raw_ids"])
    validate_public_id_not_internal("origin_id", origin_id.removeprefix("origin:"), snap["raw_ids"])
    forbidden_substrings = set(snap["forbidden_substrings"]) | {str(resolved_root)}
    explanation = validate_explanation(
        args.explanation,
        forbidden_substrings=forbidden_substrings,
        forbidden_words=snap["forbidden_words"],
    )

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
    return snap, notice, confirmation


def run_publish(args):
    if args.confirm and not args.out:
        raise ValidationError("--confirm requires --out")
    if args.out and not args.confirm:
        raise ValidationError("--out requires --confirm from preview")

    resolved_root = Path(args.root).resolve(strict=True)
    salt, salt_dev_ino, salt_resolved = read_salt_file(args.salt_file)

    if not args.out:
        snap, notice, confirmation = _build_publish_payload(args, resolved_root, salt)
        return 0, {
            "status": "preview",
            "historical": bool(snap["superseded"]),
            "notice": notice,
            "confirmation": confirmation,
            "withheld_structured_fields": WITHHELD_STRUCTURED_FIELDS,
            "operator_review_required": OPERATOR_REVIEW_NOTE,
        }

    with pin_output_dir(args.out, resolved_root) as (dir_fd, out_name, parent_resolved):
        if salt_resolved is not None and (parent_resolved / out_name) == salt_resolved:
            raise ValidationError("--out must not overwrite --salt-file")
        snap, notice, confirmation = _build_publish_payload(args, resolved_root, salt)
        if not hmac.compare_digest(args.confirm, confirmation):
            return 1, {
                "status": "confirmation_mismatch",
                "expected_confirmation": confirmation,
            }
        atomic_write_private(
            out_name,
            canonical_bytes(notice) + b"\n",
            dir_fd=dir_fd,
            forbidden_dev_ino=salt_dev_ino,
        )
        return 0, {
            "status": "written",
            "historical": bool(snap["superseded"]),
            "out": str(parent_resolved / out_name),
            "notice_id": notice["notice_id"],
            "confirmation": confirmation,
        }


def classify_delivery(mapping, ledger_notices, notice):
    """Classify an incoming validated notice against explicit mapping and local receipt ledger.

    Enforces a strict bijection between sequence numbers and revision IDs across the
    baseline pin, all recorded notices, and the incoming notice so chain forks and
    equivocations are caught as conflicts. Bounds sequence gaps to prevent unbounded
    memory allocation, and only marks a late notice `stale` when recorded edges
    provably connect it all the way to the highest recorded revision.
    """
    base_seq = mapping["baseline_sequence"]
    base_rev = mapping["baseline_revision"]
    current_refs_digest = mapping_refs_digest(mapping["local_refs"])
    seq = notice["sequence"]
    rev = notice["revision"]
    sup_seq = notice["superseded_sequence"]
    sup_rev = notice["superseded_revision"]
    notice_id = notice["notice_id"]

    seq_to_rev = {base_seq: base_rev}
    rev_to_seq = {base_rev: base_seq}
    seen_by_seq = {}
    child_of = {}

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
        if item["sequence"] > base_seq and (item["sequence"] - base_seq) > MAX_SEQUENCE_GAP:
            raise Unavailable("receipt ledger exceeds sequence gap bound")
        seen_by_seq[item["sequence"]] = rec_id
        child_of[(item["superseded_sequence"], item["superseded_revision"])] = (
            item["sequence"],
            item["revision"],
        )
        for s, r in (
            (item["sequence"], item["revision"]),
            (item["superseded_sequence"], item["superseded_revision"]),
        ):
            conflict = register_fact(s, r, "baseline or recorded history")
            if conflict:
                return {"delivery": "conflict", "conflict_reason": conflict}

    highest_seq = max([base_seq] + [item["sequence"] for item in ledger_notices.values()])
    highest_rev = seq_to_rev[highest_seq]

    if notice_id in ledger_notices:
        recorded = ledger_notices[notice_id]
        if (recorded["sequence"] != seq
                or recorded["revision"] != rev
                or recorded["superseded_sequence"] != sup_seq
                or recorded["superseded_revision"] != sup_rev
                or recorded["effective_date"] != notice["effective_date"]):
            raise Unavailable("corrupt receipt ledger disagrees with notice digest")
        mapping_changed = not hmac.compare_digest(
            recorded["mapped_refs_digest"], current_refs_digest
        )
        missing = sorted(
            s for s in range(base_seq + 1, highest_seq) if s not in seen_by_seq
        )
        return {
            "delivery": "duplicate",
            "mapping_changed": mapping_changed,
            "highest_sequence": highest_seq,
            "highest_revision": highest_rev,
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

    if seq > base_seq and (seq - base_seq) > MAX_SEQUENCE_GAP:
        return {
            "delivery": "conflict",
            "conflict_reason": f"sequence exceeds maximum tracked gap ({MAX_SEQUENCE_GAP}) from baseline",
        }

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
        # Only claim `highest_rev` supersedes this notice when known recorded supersession
        # edges provably connect (seq, rev) all the way to (highest_seq, highest_rev).
        cur = (seq, rev)
        seen_walk = {cur}
        while cur in child_of:
            nxt = child_of[cur]
            if nxt in seen_walk:
                raise Unavailable("cycle in recorded receipt history")
            seen_walk.add(nxt)
            cur = nxt
        if cur == (highest_seq, highest_rev):
            return {
                "delivery": "stale",
                "fills_gap": True,
                "stale_reason": "superseded_by_higher_recorded_revision",
                "superseded_by_recorded": highest_rev,
                "highest_sequence": highest_seq,
                "highest_revision": highest_rev,
                "missing_sequences": remaining,
            }
        return {
            "delivery": "out_of_order",
            "fills_gap": True,
            "disconnected_from_highest": True,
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
        "fills_gap": False,
        "highest_sequence": highest_seq,
        "highest_revision": highest_rev,
        "missing_sequences": missing,
        "missing_prior_revision": sup_rev,
    }


def recipient_ref_snapshot(client, start_key, readable, shared_revisions):
    """Inspect one explicitly mapped local reference and its same-vault downstream dependents."""
    vault = start_key[0]
    if vault not in readable:
        raise Unavailable("vault not readable")

    cache = {}
    revisions = {}
    counted_lines = set()

    def count_lines(v, note_path, first, last):
        if first < 1 or last < first or (last - first + 1) > MAX_GRAPH_LINES:
            raise Unavailable("dependent graph exceeded line budget")
        for lineno in range(first, last + 1):
            counted_lines.add((v, note_path, lineno))
            if len(counted_lines) > MAX_GRAPH_LINES:
                raise Unavailable("dependent graph exceeded line budget")

    def check_loc_revision(loc):
        note_key = (loc["vault"], loc["note"])
        cs = loc["checksum"]
        if revisions.setdefault(note_key, cs) != cs:
            raise Unavailable("note changed during walk")
        if shared_revisions.setdefault(note_key, cs) != cs:
            raise Unavailable("shared note changed across mapping pass")

    start_matches, start_texts = read_observation(client, start_key, cache, revisions)
    for m in start_matches:
        check_loc_revision(m["loc"])
        count_lines(vault, start_key[1], m["loc"]["lines"][0], m["loc"]["lines"][1])
    start_obs = start_matches[0]
    start_text = start_texts[0]

    visited_obs = {start_key}
    queue = deque([(start_key, 0)])
    dependents = {}
    local_supersessions = {}
    edge_count = 0

    while queue:
        current_key, depth = queue.popleft()
        cur_matches, _ = read_observation(client, current_key, cache, revisions)
        check_loc_revision(cur_matches[0]["loc"])
        edges = fetch_relation_edges(client, current_key)
        seen_superseders = set()

        for edge in edges:
            src, dst = edge["from"], edge["to"]
            if "line_id" not in dst:
                continue
            if src["vault"] != vault or dst["vault"] != vault:
                raise Unavailable("cross-vault relation edge")
            name = edge["name"]
            dst_key = key_of(dst)
            if "line_id" not in src:
                if name in ("supersedes", "contradicts"):
                    raise Unavailable("unattributable relation edge")
                if dst_key != current_key or name != "mentions":
                    continue
                check_loc_revision(dst)
                check_loc_revision(src)
                edge_count += 1
                if edge_count > MAX_GRAPH_EDGES:
                    raise Unavailable("dependent graph exceeded edge budget")
                src_body, src_rows = read_note_cached(client, src["vault"], src["note"], cache)
                if src_body["loc"]["checksum"] != src["checksum"]:
                    raise Unavailable("source note changed during walk")
                span = src.get("lines")
                if span:
                    first, last = span
                    if not (1 <= first <= last <= len(src_rows)):
                        raise Unavailable("source line span out of bounds")
                    count_lines(src["vault"], src["note"], first, last)
                    src_ref = f"{src['vault']}:{src['note']}#L{first}" if first == last else (
                        f"{src['vault']}:{src['note']}#L{first}-L{last}"
                    )
                    src_excerpt = plain_excerpt(" ".join(src_rows[first - 1 : last]))
                else:
                    counted_lines.add((src["vault"], src["note"], 0))
                    if len(counted_lines) > MAX_GRAPH_LINES:
                        raise Unavailable("dependent graph exceeded line budget")
                    src_ref = f"{src['vault']}:{src['note']}"
                    src_excerpt = None
                dep_id = (src_ref, name, current_key)
                if dep_id not in dependents or depth + 1 < dependents[dep_id]["depth"]:
                    dependents[dep_id] = {
                        "ref": src_ref,
                        "relation": name,
                        "via": format_ref(current_key),
                        "depth": depth + 1,
                        "category": None,
                        "provenance": None,
                        "written": None,
                        "valid_from": None,
                        "excerpt": src_excerpt,
                        "locally_superseded": False,
                    }
                continue

            src_key = key_of(src)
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
            for m in src_matches:
                check_loc_revision(m["loc"])
                count_lines(src_key[0], src_key[1], m["loc"]["lines"][0], m["loc"]["lines"][1])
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

            if src_key not in visited_obs:
                visited_obs.add(src_key)
                queue.append((src_key, depth + 1))

        expected_superseders = {
            key_of(sup)
            for m in cur_matches
            for sup in (m.get("superseded_by") or [])
        }
        if seen_superseders != expected_superseders:
            raise Unavailable("superseded_by disagreed with relation edges")

    ordered_deps = sorted(
        dependents.values(),
        key=lambda item: (item["depth"], item["ref"], item["relation"], item["via"]),
    )
    ordered_supers = sorted(local_supersessions.values(), key=lambda item: item["ref"])
    result = {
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
    return result, sorted(revisions.items())


def single_mapping_pass(client, parsed_refs, expected_principal):
    """Inspect all mapped local references in one pass with shared note revision & principal checks."""
    readable_start, principal_start = verify_status(client)
    if principal_start != expected_principal:
        raise Unavailable("recipient principal changed before pass")
    shared_revisions = {}
    items = []
    ref_revisions = []
    for key in parsed_refs:
        try:
            item, revs = recipient_ref_snapshot(client, key, readable_start, shared_revisions)
            items.append(item)
            ref_revisions.append(revs)
        except (Unavailable, LookupError, TypeError, ValueError):
            items.append({
                "ref": format_ref(key),
                "status": "unavailable",
                "dependents": None,
            })
            ref_revisions.append(None)
    readable_end, principal_end = verify_status(client)
    if principal_end != expected_principal:
        raise Unavailable("recipient principal changed during pass")
    for idx, key in enumerate(parsed_refs):
        if key[0] not in readable_end:
            items[idx] = {
                "ref": format_ref(key),
                "status": "unavailable",
                "dependents": None,
            }
            ref_revisions[idx] = None
    return items, ref_revisions


def inspect_mapping_refs(client, parsed_refs, expected_principal):
    """Compare two complete full-mapping passes and return verified items and note revisions."""
    items1, revs1 = single_mapping_pass(client, parsed_refs, expected_principal)
    items2, revs2 = single_mapping_pass(client, parsed_refs, expected_principal)
    merged = []
    verified_revisions = set()
    for idx, key in enumerate(parsed_refs):
        if (items1[idx]["status"] == "ok"
                and items2[idx]["status"] == "ok"
                and items1[idx] == items2[idx]
                and revs1[idx] == revs2[idx]):
            merged.append(items1[idx])
            for (vault, note_path), checksum in revs1[idx]:
                verified_revisions.add((vault, note_path, checksum))
        else:
            merged.append({
                "ref": format_ref(key),
                "status": "unavailable",
                "dependents": None,
            })
    return merged, sorted(verified_revisions)


def resolve_root_identity(root_path, chain):
    resolved = Path(root_path).resolve(strict=True)
    info = resolved.stat()
    return resolved, (str(resolved), info.st_dev, info.st_ino, list(chain))


def receipt_profile(root_identity, principal):
    return sha256_prefixed(canonical_bytes([root_identity, principal]))


@contextmanager
def recipient_session(args, resolved_root, root_identity):
    # Use the server's effective identity, including for duplicate detection.
    chain = args.owners + [args.actor]
    with ReadOnlyClient(args.binary, resolved_root, chain, "correction-exchange-recipient") as client:
        _, principal = verify_status(client)
        yield client, principal, receipt_profile(root_identity, principal)


def load_notice_and_mapping(args):
    """Validate incoming notice and mappings before touching recipient root or receipt state."""
    raw_notice = read_bounded_file(args.notice, MAX_NOTICE_BYTES)
    try:
        notice = validate_notice(json.loads(raw_notice.decode("utf-8"), object_pairs_hook=unique_object))
    except (UnicodeDecodeError, ValueError, ValidationError) as exc:
        return (
            2,
            {
                "status": "invalid_notice",
                "error": str(exc),
                "authority": "advisory_only",
                "remote_authority_claimed": False,
                "vault_writes": 0,
                "local_refs_checked": False,
                "complete": False,
            },
            None,
            None,
        )

    raw_mappings = read_bounded_file(args.mappings, MAX_MAPPINGS_BYTES)
    try:
        known_origins, mappings = validate_mappings(
            json.loads(raw_mappings.decode("utf-8"), object_pairs_hook=unique_object)
        )
    except (UnicodeDecodeError, ValueError, ValidationError) as exc:
        return (
            2,
            {
                "status": "invalid_mappings",
                "error": str(exc),
                "authority": "advisory_only",
                "remote_authority_claimed": False,
                "vault_writes": 0,
                "local_refs_checked": False,
                "complete": False,
            },
            None,
            None,
        )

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
        return (
            1,
            {
                **base_response,
                "status": "rejected",
                "delivery": "unknown_publisher",
                "action_needed": False,
                "local_refs_checked": False,
                "complete": None,
            },
            None,
            None,
        )

    pair = (origin_id, stable_ref)
    if pair not in mappings:
        return (
            1,
            {
                **base_response,
                "status": "rejected",
                "delivery": "unmapped_reference",
                "action_needed": False,
                "local_refs_checked": False,
                "complete": None,
            },
            None,
            None,
        )

    return None, base_response, notice, mappings[pair]


def _evaluate_mapped_recipient(args, state, base_response, notice, mapping, client, principal, profile):
    origin_id = notice["origin_id"]
    stable_ref = notice["stable_ref"]
    mapping_key = f"{origin_id}|{stable_ref}"
    ledger_notices = state["profiles"].get(profile, {}).get(mapping_key, {}).get("notices", {})

    classification = classify_delivery(mapping, ledger_notices, notice)
    delivery = classification["delivery"]

    result = {
        **base_response,
        **classification,
        "action_needed": False,
        "local_refs_checked": False,
        "complete": None,
    }
    if delivery == "conflict":
        return 1, {**result, "status": "rejected"}
    if ((delivery == "duplicate" and not classification["mapping_changed"])
            or (delivery == "stale" and not classification["fills_gap"])):
        return 0, {**result, "status": "ok", "affected_refs": []}

    result["action_needed"] = delivery != "stale"
    try:
        affected, verified_revisions = inspect_mapping_refs(client, mapping["parsed_refs"], principal)
    except Unavailable:
        return 2, {**result, "status": "unavailable", "affected_refs": None, "complete": False}

    complete = all(item["status"] == "ok" for item in affected)
    result.update(
        status="ok" if complete else "incomplete",
        local_refs_checked=True,
        affected_refs=affected,
        complete=complete,
    )
    if complete and args.state:
        token_payload = [
            profile,
            mapping_entry_digest(mapping),
            sha256_prefixed(canonical_bytes(ledger_notices)),
            notice["notice_id"],
            classification,
            affected,
            verified_revisions,
        ]
        result["ack_token"] = sha256_prefixed(canonical_bytes(token_payload))
    return (0 if complete else 2), result


def run_preview(args):
    early_code, payload, notice, mapping = load_notice_and_mapping(args)
    if early_code is not None:
        return early_code, payload
    chain = args.owners + [args.actor]
    resolved_root, root_identity = resolve_root_identity(args.root, chain)
    with receipt_state(args.state, resolved_root, exclusive=False) as state:
        with recipient_session(args, resolved_root, root_identity) as (client, principal, profile):
            return _evaluate_mapped_recipient(
                args, state, payload, notice, mapping, client, principal, profile
            )


def run_ack(args):
    # Fast-path publisher/mapping check before touching root or lock.
    early_code, payload, _, _ = load_notice_and_mapping(args)
    if early_code is not None:
        return early_code, payload
    chain = args.owners + [args.actor]
    resolved_root, root_identity = resolve_root_identity(args.root, chain)
    with receipt_state(args.state, resolved_root, exclusive=True) as state:
        # Discard anything read before waiting for the receipt lock.
        locked_code, locked_payload, notice, mapping = load_notice_and_mapping(args)
        if locked_code is not None:
            return locked_code, locked_payload
        with recipient_session(args, resolved_root, root_identity) as (client, principal, profile):
            code, preview = _evaluate_mapped_recipient(
                args, state, locked_payload, notice, mapping, client, principal, profile
            )
        if preview.get("delivery") == "duplicate" and not preview.get("mapping_changed"):
            return 0, {
                "status": "duplicate",
                "delivery": "duplicate",
                "local_refs_checked": False,
                "complete": None,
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
                "local_refs_checked": preview.get("local_refs_checked", False),
                "complete": preview.get("complete"),
            }
        # The receipt lock only serializes other acknowledgements. Recheck the
        # separate input files in case an operator edited them during verification.
        final_code, final_payload, final_notice, final_mapping = load_notice_and_mapping(args)
        if final_code is not None:
            return final_code, final_payload
        if (notice != final_notice or mapping != final_mapping
                or not hmac.compare_digest(args.token, expected_token)):
            return 1, {
                "status": "stale_token",
                "delivery": preview["delivery"],
                "local_refs_checked": True,
                "complete": False,
                "authority": "advisory_only",
                "remote_authority_claimed": False,
                "vault_writes": 0,
            }

        mapping_key = f"{preview['origin_id']}|{preview['stable_ref']}"
        notices = (
            state["profiles"]
            .setdefault(profile, {})
            .setdefault(mapping_key, {"notices": {}})["notices"]
        )
        if preview["notice_id"] not in notices and len(notices) >= MAX_LEDGER_NOTICES:
            raise Unavailable("receipt ledger entry limit reached")
        notices[preview["notice_id"]] = {
            "sequence": preview["sequence"],
            "revision": preview["revision"],
            "superseded_sequence": preview["superseded_sequence"],
            "superseded_revision": preview["superseded_revision"],
            "effective_date": preview["effective_date"],
            "mapped_refs_digest": mapping_refs_digest(mapping["local_refs"]),
        }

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
            "local_refs_checked": True,
            "complete": True,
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
    pub.add_argument(
        "--historical",
        action="store_true",
        help="Re-emit an already-superseded, previously reviewed revision to fill a recipient gap",
    )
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
    is_recipient = args.command in ("preview", "ack")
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
    if is_recipient and code == 2 and "complete" not in output:
        output.update(
            authority="advisory_only",
            remote_authority_claimed=False,
            vault_writes=0,
            local_refs_checked=False,
            affected_refs=None,
            complete=False,
        )
    print(json.dumps(output, indent=2, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(main())
