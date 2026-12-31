#!/usr/bin/env python3
"""Carry an unresolved Exograph disagreement into a bounded human review packet.

Reads existing Exograph records through `exograph call` (read-only: `status`, `read`,
`links`). Never calls `note_append`, guards packet output outside the supplied root, never
publishes automatically, and preserves caller access boundaries. Python 3.9+ standard
library only.

Subcommands:
  build   Generate a bounded Markdown and JSON review packet (preview by default).
  check   Verify freshness of a saved review packet against the root before reuse.
"""

import argparse
from collections import deque
import copy
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import unicodedata

if __name__ == "__main__":
    sys.dont_write_bytecode = True

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "current-answer"))
from endorsement import is_endorsement, review_history

PACKET_VERSION = 1
DEFAULT_MD_BUDGET = 8192
DEFAULT_JSON_BUDGET = 32768
MIN_BUDGET = 256
MAX_BUDGET = 65536
CALL_TIMEOUT = 30
READ_PAGE = 400
MAX_READ_PAGES = 200
LINK_LIMIT = 50
MAX_LINK_PAGES = 10
MAX_NOTES = 40
MAX_LINEAGE_DEPTH = 6
MAX_LINEAGE_VISITS = 128
MAX_PACKET_FILE_BYTES = 2 * MAX_BUDGET

DATE_RE = re.compile(r"^\d{4}(?:-\d{2}(?:-\d{2})?)?$")
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
VAULT_RE = re.compile(r"^(?:org|(?:team|person|agent)/[a-z0-9][a-z0-9-]*)$")
SHA256_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
LINE_ID_RE = re.compile(r"^[0-9a-f]{12}$")

OWN_END_RE = re.compile(r"@effective\[\d{4}(?:-\d\d){0,2},[ \t]*(\d{4}(?:-\d\d){0,2})\)")
STRIP_TOKENS_RE = re.compile(
    r"(?:^\s*-\s*)?"
    r"(?:\[[^\]]+\]\s*)?"
    r"(?:@effective(?::\d{4}(?:-\d\d){0,2}|\[\d{4}(?:-\d\d){0,2},[ \t]*(?:\d{4}(?:-\d\d){0,2})?\))\s*)?"
)
TRAILING_META_RE = re.compile(
    r"(?:"
    r"#(?:stated|inferred|hunch)"
    r"|\(by:[a-z0-9][a-z0-9-]*(?:@[0-9a-f]{8})?\s+\d{4}(?:-\d\d){0,2}\)"
    r"|src:\[\[[^\[\]]+\]\](?:\s*(?:@m\d+|@\d{4}(?:-\d\d){0,2}|p\.\d+))?"
    r"|\(unsourced\s*-\s*owner fiat,[^)]*\)"
    r"|\[\[[^\[\]#]+#\^[0-9a-f]{12}\]\]"
    r"|code://\S+"
    r"|\(\d{4}(?:-\d\d){0,2}\)\s*$"
    r")"
)

# Rust `str::trim` whitespace characters (contract §4.4).
RUST_SPACE = (
    "\t\n\x0b\x0c\r \x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005"
    "\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
)
# Line breaks that cannot sit verbatim inside a single Markdown line.
LINE_BREAKS = "\r\n\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"
# Default-ignorable and blank code points spelled out in terminal previews.
IGNORABLE_RANGES = (
    (0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160),
    (0x17B4, 0x17B5), (0x180B, 0x180F), (0x200B, 0x200F), (0x202A, 0x202E),
    (0x2060, 0x206F), (0x2800, 0x2800), (0x3164, 0x3164), (0xFE00, 0xFE0F),
    (0xFEFF, 0xFEFF), (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8), (0x1BCA0, 0x1BCA3),
    (0x1D173, 0x1D17A), (0xE0000, 0xE0FFF),
)

QUESTION_CATEGORIES = frozenset({"question"})
AUTHORITY_CATEGORIES = frozenset({"authority", "approval", "governance", "policy", "rule"})
ACTION_CATEGORIES = frozenset({"next", "todo", "follow-up", "action", "alternative", "option"})
CHALLENGE_CATEGORIES = frozenset({"warning", "caveat", "defect", "flaw", "erratum", "retraction"})
MEASUREMENT_CATEGORIES = frozenset({"measurement", "observation", "metric", "reading", "telemetry"})
COMPETING_DECISION_CATEGORIES = frozenset({"decision"})
CONTEXT_CATEGORIES = QUESTION_CATEGORIES | AUTHORITY_CATEGORIES | ACTION_CATEGORIES
DRIFT_SEVERITY = {"gone": 4, "changed": 3, "moved": 2, "unresolved": 1, "none": 0}
PROVENANCE_RANK = {"stated": 3, "inferred": 2, "hunch": 1, None: 0}
EVIDENCE_RANK = {
    "resolved": 4,
    "partially_resolved": 3,
    "unsourced_fiat": 2,
    "unresolved_source": 1,
    "unverifiable_source": 1,
    "no_evidence": 0,
}

STATUS_HEADINGS = {
    "unresolved": "Unresolved Disagreement",
    "partially_withdrawn": "Partially Withdrawn Disagreement",
    "resolved_by_supersession": "Superseded Disagreement",
    "all_claims_withdrawn": "Withdrawn Disagreement",
    "no_disagreement_found": "No Visible Disagreement Found",
    "incomplete_cannot_determine": "Incomplete Coverage — Disagreement Status Unknown",
}

STATUS_NOTICES = {
    "unresolved": "Factual disagreement remains open until explicitly superseded in Exograph.",
    "partially_withdrawn": "Earlier claim(s) withdrawn or ended; no joint confirmation recorded.",
    "resolved_by_supersession": "Disagreement was superseded by a confirmed replacement; prior claims remain in history.",
    "all_claims_withdrawn": "All recorded competing claims were withdrawn or ended; no active resolution holds.",
    "no_disagreement_found": "No competing records found in visible scope; hidden vaults were not inspected.",
    "incomplete_cannot_determine": "Coverage is incomplete; disagreement status cannot be determined.",
}

COMPACT_STATUS_NOTICES = {
    "unresolved": "Factual dispute open until superseded.",
    "partially_withdrawn": "Claim(s) withdrawn; no joint settlement.",
    "resolved_by_supersession": "Superseded by confirmed replacement.",
    "all_claims_withdrawn": "All claims withdrawn; none active.",
    "no_disagreement_found": "No visible disagreement; hidden vaults omitted.",
    "incomplete_cannot_determine": "Incomplete coverage; status unknown.",
}


class PacketError(Exception):
    """Unavailable data, invalid input, or inconsistent server response (exit 2)."""


class IncompleteVerification(PacketError):
    """A live rebuild could not verify all the required evidence."""


class BudgetError(Exception):
    """Requested byte budget cannot hold the minimal safe review packet (exit 1)."""


def sha256_digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def compute_line_id(text):
    """Contract §4.4 line ID over trimmed line bytes without the list marker."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def is_cut(value):
    if isinstance(value, dict):
        return value.get("cut") is True or any(is_cut(v) for v in value.values())
    if isinstance(value, list):
        return any(is_cut(v) for v in value)
    return False


def valid_day(text):
    if not isinstance(text, str) or not DAY_RE.fullmatch(text):
        raise argparse.ArgumentTypeError(f"{text!r} is not a day in YYYY-MM-DD format")
    try:
        return datetime.date.fromisoformat(text).isoformat()
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a valid calendar date") from None


def expand_date(text):
    """Expand YYYY or YYYY-MM to its first calendar day (contract §4.2)."""
    if not text or not isinstance(text, str) or not DATE_RE.fullmatch(text):
        return None
    if len(text) == 4:
        full = text + "-01-01"
    elif len(text) == 7:
        full = text + "-01"
    else:
        full = text
    try:
        return datetime.date.fromisoformat(full).isoformat()
    except ValueError:
        return None


def valid_note_path(path):
    if not isinstance(path, str) or not path or len(path) > 1024:
        return False
    if "\\" in path or any(ord(c) < 0x20 or ord(c) == 0x7F for c in path):
        return False
    parts = path.split("/")
    if len(parts) > 64:
        return False
    if any(not p or p in (".", "..") or p.startswith((".", "-")) for p in parts):
        return False
    return path.endswith(".md")


def valid_vault(vault):
    return isinstance(vault, str) and bool(VAULT_RE.fullmatch(vault))


def valid_sha256(value):
    return isinstance(value, str) and bool(SHA256_RE.fullmatch(value))


def valid_line_id(value):
    return isinstance(value, str) and bool(LINE_ID_RE.fullmatch(value))


def unseen_char(ch):
    if ch == " ":
        return False
    if unicodedata.category(ch)[0] in ("C", "Z"):
        return True
    cp = ord(ch)
    return any(lo <= cp <= hi for lo, hi in IGNORABLE_RANGES)


def terminal_safe(text):
    """Spell out control, format, bidi, and ignorable characters for terminal previews."""
    hidden = [ch for ch in text if ch != "\n" and unseen_char(ch)]
    for ch in set(hidden):
        text = text.replace(ch, f"\\u{{{ord(ch):x}}}")
    return text, len(hidden)


def sanitize_inline(text):
    """Keep untrusted text inert on one Markdown line without line breaks."""
    cleaned = "".join(" " if ch in LINE_BREAKS else ch for ch in text)
    cleaned = "".join(ch if ch.isprintable() else f"\\u{{{ord(ch):x}}}" for ch in cleaned)
    return cleaned


def md_code(text):
    """Render untrusted text inside a dynamically-sized inline backtick span."""
    safe = sanitize_inline(str(text))
    fence = "`"
    for run in re.findall(r"`+", safe):
        if len(run) >= len(fence):
            fence = run + "`"
    if safe.startswith("`") or safe.endswith("`") or safe.startswith(" ") or safe.endswith(" "):
        return f"{fence} {safe} {fence}"
    return f"{fence}{safe}{fence}"


def truncate_text(text, max_chars):
    if len(text) <= max_chars:
        return text, False
    if max_chars <= 16:
        return text[:max_chars], True
    return text[: max_chars - 14].rstrip() + " ...[trimmed]", True


def core_statement(raw_text):
    """Strip Exograph syntax tokens to compare identical repeated statements."""
    text = STRIP_TOKENS_RE.sub("", raw_text, count=1)
    prev = None
    while prev != text:
        prev = text
        text = TRAILING_META_RE.sub(" ", text).strip()
    return " ".join(text.casefold().split())


def read_regular_file(path, limit):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags | getattr(os, "O_BINARY", 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("not a regular file")
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            data = handle.read(limit + 1)
            if len(data) > limit:
                raise ValueError("file exceeds maximum allowed size")
            return data
    finally:
        if fd >= 0:
            os.close(fd)


def _split_and_open_parent(out_path):
    """Split `out_path` into (dir_fd, real_dir_path, basename) without lexical `..` collapse."""
    if not isinstance(out_path, str) or not out_path or out_path.endswith(os.sep):
        raise PacketError(f"invalid output file path: {terminal_safe(str(out_path))[0]}")
    raw_dir, basename = os.path.split(out_path)
    if not basename or basename in (".", ".."):
        raise PacketError(f"invalid output file name: {terminal_safe(out_path)[0]}")
    parent = raw_dir or "."
    dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    try:
        dir_fd = os.open(parent, dir_flags)
    except OSError as exc:
        raise PacketError(f"cannot open output directory for {terminal_safe(out_path)[0]}: {exc}") from None
    try:
        proc_fd = f"/proc/self/fd/{dir_fd}"
        real_parent = os.path.realpath(proc_fd) if os.path.exists(proc_fd) else os.path.realpath(parent)
    except OSError:
        real_parent = os.path.realpath(parent)
    try:
        if not os.path.samestat(os.fstat(dir_fd), os.stat(real_parent)):
            raise PacketError("output directory changed while opening it")
    except BaseException:
        os.close(dir_fd)
        raise
    return dir_fd, real_parent, basename


def _is_within_root(real_root, candidate):
    try:
        return os.path.commonpath([real_root, candidate]) == real_root
    except ValueError:
        return False


def ensure_outside_root(out_path, root_dir):
    """Refuse writing packet files inside the managed Exograph root (without lexical `..` collapse)."""
    if not out_path:
        return None
    if not root_dir:
        raise PacketError("refusing to write packet files without a validated --root boundary.")
    dir_fd, real_parent, basename = _split_and_open_parent(out_path)
    try:
        real_target = os.path.join(real_parent, basename)
        real_root = os.path.realpath(root_dir)
        if _is_within_root(real_root, real_parent) or _is_within_root(real_root, real_target):
            raise PacketError(
                f"refusing to write packet file inside Exograph root ({terminal_safe(out_path)[0]}). "
                "Choose a local path outside the root."
            )
        return real_target
    finally:
        os.close(dir_fd)


def write_new_files(file_specs, root_dir, expected_targets=None):
    """Preflight all names and create exclusively. Never unlink a public name.

    A late failure may leave a partial result. The caller must report that
    possibility because a destination can be replaced after creation.
    """
    if not root_dir:
        raise PacketError("refusing to write packet files without a validated --root boundary.")
    real_root = os.path.realpath(root_dir)
    opened_dirs = []   # (dir_fd, real_parent, basename, display_path, data)
    try:
        seen_real_targets = set()
        for path, data in file_specs:
            dir_fd, real_parent, basename = _split_and_open_parent(path)
            opened_dirs.append((dir_fd, real_parent, basename, path, data))
            real_target = os.path.join(real_parent, basename)
            if _is_within_root(real_root, real_parent) or _is_within_root(real_root, real_target):
                raise PacketError(
                    f"refusing to write packet file inside Exograph root ({terminal_safe(path)[0]}). "
                    "Choose a local path outside the root."
                )
            if expected_targets is not None and real_target != expected_targets[len(opened_dirs) - 1]:
                raise PacketError("output destination changed during confirmation")
            try:
                os.lstat(basename, dir_fd=dir_fd)
            except FileNotFoundError:
                pass
            else:
                raise PacketError(f"{terminal_safe(path)[0]} already exists.")
            if real_target in seen_real_targets:
                raise PacketError("output files must resolve to distinct paths.")
            seen_real_targets.add(real_target)

        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        for dir_fd, _, basename, path, data in opened_dirs:
            try:
                fd = os.open(basename, flags, 0o600, dir_fd=dir_fd)
            except FileExistsError:
                raise PacketError(f"{terminal_safe(path)[0]} already exists.") from None
            try:
                handle = os.fdopen(fd, "wb")
            except BaseException:
                os.close(fd)
                raise
            with handle:
                handle.write(data)
        return [path for _, _, _, path, _ in opened_dirs]
    finally:
        for dir_fd, _, _, _, _ in opened_dirs:
            try:
                os.close(dir_fd)
            except OSError:
                pass


class CallClient:
    """Read-only client backed by `exograph call` (starts no background server or event log)."""

    ALLOWED_TOOLS = frozenset({"status", "read", "links"})

    def __init__(self, binary, root, actor, parents=None, timeout=CALL_TIMEOUT):
        self.binary = binary
        self.root = root
        self.actor = actor
        self.parents = list(parents or [])
        self.timeout = timeout
        self.caller_chain = self.parents + [self.actor]
        self.base_cmd = [binary, "call", "--root", root, "--as", actor]
        for parent in self.parents:
            self.base_cmd += ["--for", parent]

    def call(self, tool, args):
        if tool not in self.ALLOWED_TOOLS:
            raise PacketError(f"disallowed tool {tool!r}; this tool is strictly read-only")
        try:
            proc = subprocess.run(
                self.base_cmd + [tool, json.dumps(args, separators=(",", ":"))],
                capture_output=True,
                stdin=subprocess.DEVNULL,
                timeout=self.timeout,
            )
        except subprocess.TimeoutExpired:
            return False, {"error": {"code": "timeout", "message": f"{tool} timed out"}}
        except OSError as exc:
            return False, {"error": {"code": "transport", "message": str(exc)}}
        stdout = proc.stdout.decode("utf-8", errors="replace").strip()
        if stdout:
            try:
                body = json.loads(stdout)
            except json.JSONDecodeError:
                body = None
            if isinstance(body, dict):
                if "error" in body and proc.returncode != 0:
                    return False, body
                if proc.returncode == 0 and "error" not in body:
                    return True, body
                return False, body
        stderr = proc.stderr.decode("utf-8", errors="replace").strip()
        return False, {"error": {"code": "server_error", "message": stderr or "tool failed"}}


class ReplayClient:
    """Deterministic offline replay client over recorded Exograph tool calls."""

    def __init__(self, path):
        try:
            raw = json.loads(read_regular_file(path, 8 * 1024 * 1024).decode("utf-8"))
            if (not isinstance(raw, dict) or not isinstance(raw.get("calls"), list)
                    or not isinstance(raw.get("parents", []), list)
                    or any(not isinstance(row, dict) or not isinstance(row.get("body"), dict)
                           or "tool" not in row or "args" not in row for row in raw["calls"])):
                raise ValueError
        except (OSError, ValueError, RecursionError):
            raise PacketError("invalid or unreadable replay recording") from None
        self.actor = raw.get("caller", "replay")
        self.parents = list(raw.get("parents", []))
        self.caller_chain = self.parents + [self.actor]
        self.rows = raw["calls"]

    def call(self, tool, args):
        if tool not in CallClient.ALLOWED_TOOLS:
            raise PacketError(f"disallowed tool {tool!r}")
        for entry in self.rows:
            if entry["tool"] == tool and entry["args"] == args:
                return bool(entry.get("ok", True)), copy.deepcopy(entry["body"])
        return False, {"error": {"code": "not_found", "message": "not in recording"}}


class ObsRecord:
    """One verified observation line read from an Exograph note."""

    def is_endorsement(self):
        return is_endorsement(self.raw_line, self.line_id, self.obs.get("pointers", []))

    def __init__(self, vault, note, checksum, obs, raw_line, text):
        self.vault = vault
        self.note = note
        self.checksum = checksum
        self.obs = obs
        self.raw_line = raw_line
        self.text = text
        self.line = obs["loc"]["lines"][0]
        self.line_id = obs["loc"]["line_id"]
        self.key = (vault, note, self.line, self.line_id)
        self.id_key = (vault, note, self.line_id)
        self.category = obs["category"]
        self.provenance = obs.get("provenance")
        self.author = obs["author"]
        self.date = obs.get("date")
        self.written = obs.get("written")
        valid = obs.get("valid") or {}
        self.valid_from = expand_date(valid.get("from"))
        self.valid_to = expand_date(valid.get("to"))
        self.dated = self.valid_from is not None
        self.start = self.valid_from or (expand_date(self.written) if obs.get("pointers") else None)
        ends = OWN_END_RE.findall(text)
        self.own_end = bool(ends) and expand_date(ends[-1]) == self.valid_to
        self.core = core_statement(text)
        self.has_line_break = any(ch in LINE_BREAKS for ch in text)
        self.has_replacement_char = "\ufffd" in text

    def location_dict(self):
        return {
            "vault": self.vault,
            "note": self.note,
            "line": self.line,
            "line_id": self.line_id,
            "checksum": self.checksum,
        }

    def short_ref(self):
        return f"{self.vault}:{self.note}:{self.line} #^{self.line_id}"


class LoadedNote:
    """A whole derived note read and verified against its SHA-256 checksum."""

    def __init__(self, vault, note, checksum, lines, full_text):
        self.vault = vault
        self.note = note
        self.checksum = checksum
        self.lines = lines
        self.full_text = full_text
        self.by_line = {rec.line: rec for rec in lines}
        self.by_id = {}
        for rec in lines:
            self.by_id.setdefault(rec.line_id, []).append(rec)


class NoteReader:
    """Verified, cached, read-only reader over Exograph `read` and `links`."""

    def __init__(self, client):
        self.client = client
        self.notes = {}          # (vault, note) -> LoadedNote
        self.sources = {}        # (vault, note) -> {"vault", "note", "checksum"}
        self.gaps = []           # explicit incomplete-coverage records
        self._links_cache = {}
        self._citation_cache = {}
        self._failed_reads = set()

    def record_gap(self, code, detail):
        entry = {"code": code, "detail": detail}
        if entry not in self.gaps:
            self.gaps.append(entry)

    def endpoint(self, loaded, line_id):
        records = loaded.by_id.get(line_id, [])
        if not records:
            self.record_gap("missing_link_endpoint", f"{loaded.vault}:{loaded.note}#^{line_id}")
        return records

    def read_status(self):
        ok, body = self.client.call("status", {})
        if not ok:
            code = body.get("error", {}).get("code", "error")
            raise PacketError(f"status failed ({code}): check --root, --binary, and --as/--for")
        server = body.get("server") or {}
        vaults = sorted(server.get("vaults") or [])
        chain = server.get("chain") or self.client.caller_chain
        return {"chain": chain, "vaults": vaults, "identity_trust": server.get("identity_trust", "unknown")}

    def citation_path(self, vault, title):
        """Resolve a recorded citation to its canonical note via the caller's read tool."""
        key = (vault, title)
        if key not in self._citation_cache:
            ok, body = self.client.call("read", {"vault": vault, "note": title, "max_lines": 1})
            loc = body.get("loc") or {}
            path = None
            if ok and not is_cut(body) and loc.get("vault") == vault and valid_note_path(loc.get("note")):
                path = loc["note"]
            self._citation_cache[key] = path
        return self._citation_cache[key]

    def read_source_meta(self, vault, note):
        key = (vault, note)
        if key in self.sources:
            return self.sources[key]
        ok, body = self.client.call("read", {"vault": vault, "note": note, "max_lines": 1})
        if not ok:
            code = (body.get("error") or {}).get("code", "error")
            self.record_gap(f"source_read_failed:{code}", f"{vault}:{note}")
            return None
        if is_cut(body):
            self.record_gap("source_read_cut", f"{vault}:{note}")
            return None
        loc = body.get("loc") or {}
        if loc.get("vault") != vault or loc.get("note") != note or not valid_sha256(loc.get("checksum")):
            self.record_gap("inconsistent_source", f"{vault}:{note}")
            return None
        meta = {"vault": vault, "note": note, "checksum": loc["checksum"]}
        self.sources[key] = meta
        return meta

    def read_note(self, note_arg, vault=None, *, primary=False):
        if vault is not None and (vault, note_arg) in self.notes:
            return self.notes[(vault, note_arg)]
        if vault is not None and (vault, note_arg) in self._failed_reads:
            return None
        if len(self.notes) >= MAX_NOTES:
            self.record_gap("note_limit", f"reached limit of {MAX_NOTES} notes")
            return None
        page_size = READ_PAGE
        while True:
            result = self._read_note_paged(note_arg, vault, page_size, primary=primary)
            if result == "CUT":
                if page_size == 1:
                    self.record_gap("cut_response", f"{vault or ''}:{note_arg}")
                    if vault is not None:
                        self._failed_reads.add((vault, note_arg))
                    return None
                page_size = max(1, page_size // 4)
                continue
            if result is None and vault is not None:
                self._failed_reads.add((vault, note_arg))
            return result

    def _read_note_paged(self, note_arg, vault, page_size, *, primary=False):
        args = {"note": note_arg, "verbosity": "detailed", "max_lines": page_size}
        if vault is not None:
            args["vault"] = vault
        first_loc = None
        chunks = []
        raw_by_line = {}
        observations = []
        expected_start = 1
        for _ in range(MAX_READ_PAGES):
            ok, body = self.client.call("read", args)
            if not ok:
                err = body.get("error") or {}
                code = err.get("code", "error")
                if code == "ambiguous":
                    cands = [f"{c.get('vault')}:{c.get('note')}" for c in err.get("candidates", [])]
                    raise PacketError(
                        f"note {note_arg!r} is ambiguous across readable vaults: {', '.join(cands)}. "
                        "Specify --vault and exact path."
                    )
                if not primary:
                    self.record_gap(f"read_failed:{code}", f"{vault or ''}:{note_arg}")
                return None
            if is_cut(body):
                return "CUT"
            loc = body.get("loc") or {}
            if "vault" not in loc or "note" not in loc or not valid_sha256(loc.get("checksum")):
                self.record_gap("invalid_read_loc", f"{vault or ''}:{note_arg}")
                return None
            if (vault is not None and vault != loc["vault"]) or (not primary and loc["note"] != note_arg):
                self.record_gap("inconsistent_linked_note", f"{vault}:{note_arg}")
                return None
            if first_loc is None:
                first_loc = loc
            elif (loc["vault"], loc["note"], loc["checksum"]) != (
                first_loc["vault"], first_loc["note"], first_loc["checksum"]
            ):
                self.record_gap("note_changed_during_read", f"{first_loc['vault']}:{first_loc['note']}")
                return None
            text = body.get("text")
            if not isinstance(text, str) or type(body.get("truncated")) is not bool:
                self.record_gap("malformed_read", f"{first_loc['vault']}:{first_loc['note']}")
                return None
            chunks.append(text)
            span = loc.get("lines")
            start = span[0] if isinstance(span, list) and len(span) == 2 else expected_start
            if start != expected_start:
                self.record_gap("noncontiguous_read", f"{first_loc['vault']}:{first_loc['note']}")
                return None
            lines_in_chunk = text.removesuffix("\n").split("\n") if text else []
            for offset, row in enumerate(lines_in_chunk):
                raw_by_line[start + offset] = row
            observations.extend(body.get("lines") or [])
            if not body["truncated"]:
                full_text = "".join(chunks)
                if sha256_digest(full_text.encode("utf-8")) != first_loc["checksum"]:
                    self.record_gap("checksum_mismatch", f"{first_loc['vault']}:{first_loc['note']}")
                    return None
                records = []
                for obs in observations:
                    obs_loc = obs.get("loc") or {}
                    lines_range = obs_loc.get("lines") or [0, -1]
                    if len(lines_range) != 2 or lines_range[0] != lines_range[1]:
                        self.record_gap("invalid_obs_span", f"{first_loc['vault']}:{first_loc['note']}")
                        return None
                    ln = lines_range[0]
                    raw_line = raw_by_line.get(ln, "")
                    trimmed = raw_line.lstrip(RUST_SPACE)
                    if trimmed.startswith("- "):
                        trimmed = trimmed[2:]
                    trimmed = trimmed.rstrip(RUST_SPACE)
                    if (
                        obs_loc.get("vault") != first_loc["vault"]
                        or obs_loc.get("note") != first_loc["note"]
                        or obs_loc.get("checksum") != first_loc["checksum"]
                        or compute_line_id(trimmed) != obs_loc.get("line_id")
                    ):
                        self.record_gap("line_id_mismatch", f"{first_loc['vault']}:{first_loc['note']}:{ln}")
                        return None
                    records.append(ObsRecord(
                        first_loc["vault"], first_loc["note"], first_loc["checksum"],
                        obs, raw_line, trimmed,
                    ))
                loaded = LoadedNote(first_loc["vault"], first_loc["note"], first_loc["checksum"], records, full_text)
                self.notes[(loaded.vault, loaded.note)] = loaded
                return loaded
            nxt = body.get("next")
            if not isinstance(nxt, list) or len(nxt) != 2 or nxt[0] <= start + len(lines_in_chunk) - 1:
                self.record_gap("invalid_next_span", f"{first_loc['vault']}:{first_loc['note']}")
                return None
            expected_start = nxt[0]
            args = {
                "vault": first_loc["vault"],
                "note": first_loc["note"],
                "verbosity": "detailed",
                "max_lines": page_size,
                "lines": nxt,
            }
        self.record_gap("read_page_limit", f"{vault or ''}:{note_arg}")
        return None

    def links(self, vault, note, line_id=None, direction="both", kinds=("relation", "anchor")):
        cache_key = (vault, note, line_id, direction, tuple(kinds))
        if cache_key in self._links_cache:
            return self._links_cache[cache_key]
        args = {
            "vault": vault,
            "note": note,
            "direction": direction,
            "kind": list(kinds),
            "depth": 1,
            "limit": LINK_LIMIT,
        }
        if line_id is not None:
            args["line_id"] = line_id
        edges = []
        seen_edges = set()
        cursors = set()
        for _ in range(MAX_LINK_PAGES):
            ok, body = self.client.call("links", dict(args))
            if not ok:
                self.record_gap("links_failed", f"{vault}:{note}" + (f"#^{line_id}" if line_id else ""))
                break
            if is_cut(body):
                self.record_gap("links_cut", f"{vault}:{note}" + (f"#^{line_id}" if line_id else ""))
                break
            for edge in body.get("edges") or []:
                ekey = json.dumps(edge, sort_keys=True)
                if ekey not in seen_edges:
                    seen_edges.add(ekey)
                    edges.append(edge)
            if not body.get("more"):
                break
            cursor = body.get("cursor")
            if not cursor or cursor in cursors:
                self.record_gap("links_cursor", f"{vault}:{note}")
                break
            cursors.add(cursor)
            args["cursor"] = cursor
        else:
            self.record_gap("links_page_limit", f"{vault}:{note}" + (f"#^{line_id}" if line_id else ""))
        self._links_cache[cache_key] = edges
        return edges


def format_author(author):
    out = {
        "actor": author.get("actor", "unknown"),
        "kind": author.get("kind", "unknown"),
        "chain": list(author.get("chain") or []),
        "origin": author.get("origin", "implicit"),
    }
    if author.get("model"):
        out["model"] = author["model"]
    if author.get("identity_trust"):
        out["identity_trust"] = author["identity_trust"]
    return out


def line_state_on(rec, day, records_by_key, records_by_id, human_endorsed_ids):
    """Evaluate an observation line's status on `day` without inventing consensus.

    Returns (state, info) where state is one of:
      'active', 'unverified_replacement', 'superseded', 'ended', 'upcoming'
    """
    if rec.start is not None and rec.start > day:
        return "upcoming", {"starts_on": rec.start}
    if rec.own_end and rec.valid_to is not None and rec.valid_to <= day:
        return "ended", {"ended_on": rec.valid_to}

    confirmed_by = []
    unconfirmed_by = []
    for loc in rec.obs.get("superseded_by") or []:
        ln = (loc.get("lines") or [0])[0]
        target_key = (loc.get("vault"), loc.get("note"), ln, loc.get("line_id"))
        newer = records_by_key.get(target_key)
        if newer is None:
            cands = records_by_id.get((loc.get("vault"), loc.get("note"), loc.get("line_id")), [])
            newer = cands[0] if len(cands) == 1 else None
        if newer is not None:
            start = newer.start
            if start is not None and start > day:
                continue
            is_confirmed = (
                newer.provenance == "stated"
                or (newer.provenance in ("inferred", "hunch") and newer.id_key in human_endorsed_ids)
            )
            if is_confirmed and start is not None and start <= day:
                confirmed_by.append(newer.location_dict())
            else:
                unconfirmed_by.append(newer.location_dict())
        else:
            if not rec.own_end and rec.valid_to is not None and rec.valid_to > day:
                continue
            unconfirmed_by.append({
                "vault": loc.get("vault"),
                "note": loc.get("note"),
                "line": ln,
                "line_id": loc.get("line_id"),
                "checksum": loc.get("checksum"),
            })

    if confirmed_by:
        withdrawn_before_start = bool(rec.start and all(
            (records_by_key.get((b["vault"], b["note"], b["line"], b["line_id"])) is not None
             and (records_by_key[(b["vault"], b["note"], b["line"], b["line_id"])].start or "") <= rec.start)
            for b in confirmed_by
        ))
        return "superseded", {
            "superseded_by": confirmed_by,
            "withdrawn_before_start": withdrawn_before_start,
        }
    if unconfirmed_by:
        return "unverified_replacement", {"unconfirmed_superseded_by": unconfirmed_by}
    if rec.valid_to is not None and rec.valid_to <= day:
        return "ended", {"ended_on": rec.valid_to}
    return "active", {}


def evaluate_all_states(all_records, records_by_id, edge_set, day):
    """Evaluate endorsement validity BEFORE using endorsements to confirm replacements (fixed point)."""
    endorse_edges = {}  # target_key -> list[endorser_key]
    for fk, rel, tk in sorted(edge_set):
        if (rel == "endorses" and fk in all_records and tk in all_records
                and all_records[fk].is_endorsement()):
            endorse_edges.setdefault(tk, []).append(fk)

    # Start with no confirmed human endorsements; iteratively compute active endorsements
    # and record states until stable (eliminating withdrawn/superseded endorsements).
    human_endorsed_ids = set()
    states = {}
    state_info = {}
    for _ in range(len(all_records) + 2):
        new_states = {}
        new_info = {}
        for key in sorted(all_records):
            st, info = line_state_on(all_records[key], day, all_records, records_by_id, human_endorsed_ids)
            new_states[key] = st
            new_info[key] = info
        new_human_endorsed = set()
        for tk, ekeys in endorse_edges.items():
            for ek in ekeys:
                if new_states.get(ek) in ("active", "unverified_replacement"):
                    erec = all_records[ek]
                    if erec.provenance == "stated" and erec.author.get("kind") == "human":
                        new_human_endorsed.add(all_records[tk].id_key)
        states, state_info = new_states, new_info
        if new_human_endorsed == human_endorsed_ids:
            break
        human_endorsed_ids = new_human_endorsed

    active_endorsements = {}
    for tk, ekeys in endorse_edges.items():
        live_e = [
            all_records[ek] for ek in ekeys
            if states.get(ek) in ("active", "unverified_replacement")
        ]
        if live_e:
            active_endorsements[tk] = live_e
    return states, state_info, human_endorsed_ids, active_endorsements


def origin_identity(origin):
    if origin["kind"] == "note":
        return ("note", origin["vault"], origin["note"])
    # Preserve commit identity so distinct code revisions of the same path are never conflated (Finding #10).
    return ("code", origin["repo"], origin.get("path") or "", origin.get("commit") or "")


def _merge_origin_meta(existing, incoming):
    """Merge duplicate origin metadata without letting a clean entry overwrite a drifted code anchor."""
    if existing is None or incoming["kind"] != "code":
        return incoming
    ex_sev = DRIFT_SEVERITY.get(existing.get("drift"), 0)
    in_sev = DRIFT_SEVERITY.get(incoming.get("drift"), 0)
    return incoming if in_sev > ex_sev else existing


def trace_origins(reader, rec):
    """Trace visible direct and transitive verified origins and intermediate dependencies.

    Unreadable or unverifiable targets are NEVER classified as verified origins;
    every lineage failure is propagated into `reader.gaps`.
    """
    verified_origins = {}         # origin_key -> dict (terminal sources/ notes & verified code anchors)
    intermediates = {}            # origin_key -> dict (derived reports traversed on the way)
    unverified_references = []    # targets that could not be verified
    direct_sources = []
    anchors = []
    lineage_gaps = []
    visits = 0

    def add_lineage_gap(code, detail):
        lineage_gaps.append(f"{code}:{detail}" if detail else code)
        reader.record_gap(code, detail or rec.short_ref())

    out_edges = reader.links(rec.vault, rec.note, rec.line_id, direction="out", kinds=("relation", "anchor"))

    src_edge_targets = []
    for edge in out_edges:
        if edge.get("kind") == "relation" and edge.get("name") == "src":
            to = edge.get("to") or {}
            if to.get("vault") == rec.vault and to.get("note"):
                src_edge_targets.append(to)
            else:
                add_lineage_gap("invalid_source_endpoint", rec.short_ref())
        elif edge.get("kind") == "anchor":
            drift = edge.get("drift") or {}
            to = edge.get("to") or {}
            entry = {
                "anchor": drift.get("anchor", ""),
                "drift": drift.get("drift", "unresolved"),
                "basis": drift.get("basis", "blob"),
                "head": drift.get("head"),
                "repo": to.get("repo"),
                "path": to.get("path"),
                "commit": to.get("commit"),
            }
            anchors.append(entry)
            if entry["drift"] not in ("unresolved", "gone") and entry.get("repo") and entry.get("commit"):
                okey = ("code", entry["repo"], entry.get("path") or "", entry["commit"])
                verified_origins[okey] = _merge_origin_meta(verified_origins.get(okey), {
                    "kind": "code",
                    "repo": entry["repo"],
                    "path": entry.get("path"),
                    "commit": entry["commit"],
                    "anchor": entry["anchor"],
                    "drift": entry["drift"],
                    "head": entry.get("head"),
                })

    def check_citations(record, edges):
        paths = {
            (edge.get("to") or {}).get("note") for edge in edges
            if edge.get("kind") == "relation" and edge.get("name") == "src"
            and (edge.get("to") or {}).get("vault") == record.vault
        }
        for citation in record.obs.get("sources") or []:
            if citation.get("resolved"):
                path = reader.citation_path(record.vault, citation["target"])
                if not path or path not in paths:
                    add_lineage_gap("resolved_source_edge_missing", record.short_ref())
                    unverified_references.append({
                        "vault": record.vault, "note": citation["target"], "reason": "resolved_source_edge_missing",
                    })

    check_citations(rec, out_edges)
    for src in rec.obs.get("sources") or []:
        item = {
            "target": src["target"],
            "at": src.get("at"),
            "resolved": bool(src.get("resolved")),
        }
        direct_sources.append(item)

    seen_anchors = {a["anchor"] for a in anchors}
    for anc in rec.obs.get("anchors") or []:
        if anc["anchor"] not in seen_anchors:
            anchors.append({
                "anchor": anc["anchor"],
                "drift": anc.get("drift", "unresolved"),
                "basis": anc.get("basis", "blob"),
                "head": anc.get("head"),
            })

    def walk_source_target(target_loc, depth, seen_nodes):
        nonlocal visits
        tv, tn = target_loc["vault"], target_loc["note"]
        if visits >= MAX_LINEAGE_VISITS:
            add_lineage_gap("lineage_visit_limit", f"{tv}:{tn}")
            unverified_references.append({"vault": tv, "note": tn, "reason": "lineage_visit_limit"})
            return
        if depth > MAX_LINEAGE_DEPTH:
            add_lineage_gap("lineage_depth_limit", f"{tv}:{tn}")
            unverified_references.append({"vault": tv, "note": tn, "reason": "lineage_depth_limit"})
            return
        visits += 1
        node_key = (tv, tn, target_loc.get("line_id"))
        if node_key in seen_nodes:
            add_lineage_gap("lineage_cycle", f"{tv}:{tn}")
            unverified_references.append({"vault": tv, "note": tn, "reason": "lineage_cycle"})
            return
        seen_nodes = seen_nodes | {node_key}
        if tn.startswith("sources/"):
            meta = reader.read_source_meta(tv, tn)
            if meta is None:
                add_lineage_gap("source_unreadable", f"{tv}:{tn}")
                unverified_references.append({"vault": tv, "note": tn, "reason": "source_unreadable"})
                return
            okey = ("note", tv, tn)
            verified_origins[okey] = {
                "kind": "note",
                "vault": tv,
                "note": tn,
                "checksum": meta["checksum"],
            }
            return

        # Derived intermediate note (e.g., digest/report citing an underlying source).
        loaded = reader.read_note(tn, tv)
        if loaded is None:
            add_lineage_gap("intermediate_unreadable", f"{tv}:{tn}")
            unverified_references.append({"vault": tv, "note": tn, "reason": "intermediate_unreadable"})
            return

        # Preserve this intermediate report as a tracked dependency so challenges attached
        # directly to it (e.g., transcription warnings) are always inspected!
        ikey = ("note", tv, tn)
        intermediates[ikey] = {
            "kind": "note",
            "vault": tv,
            "note": tn,
            "checksum": loaded.checksum,
        }

        target_lid = target_loc.get("line_id")
        candidates = loaded.by_id.get(target_lid, []) if target_lid else loaded.lines
        if len(candidates) != 1:
            add_lineage_gap("intermediate_ambiguous", f"{tv}:{tn}")
            unverified_references.append({"vault": tv, "note": tn, "reason": "intermediate_ambiguous"})
            return
        child_rec = candidates[0]
        child_edges = reader.links(tv, tn, child_rec.line_id, direction="out", kinds=("relation", "anchor"))
        check_citations(child_rec, child_edges)
        followed = False
        # Inspect every citation on the intermediate report independently of sibling traversals (Finding #9).
        if any(not s.get("resolved") for s in child_rec.obs.get("sources") or []):
            add_lineage_gap("intermediate_missing_source", f"{tv}:{tn}")
            unverified_references.append({"vault": tv, "note": tn, "reason": "intermediate_missing_source"})
        for canc in child_rec.obs.get("anchors") or []:
            if canc["anchor"] not in seen_anchors:
                seen_anchors.add(canc["anchor"])
                anchors.append({
                    "anchor": canc["anchor"],
                    "drift": canc.get("drift", "unresolved"),
                    "basis": canc.get("basis", "blob"),
                    "head": canc.get("head"),
                })
            if canc.get("drift") in ("unresolved", "gone"):
                add_lineage_gap("intermediate_unresolved_anchor", f"{tv}:{tn}")
                unverified_references.append({"vault": tv, "note": tn, "reason": "intermediate_unresolved_anchor"})
        for ce in child_edges:
            if ce.get("kind") == "relation" and ce.get("name") == "src":
                child_target = ce.get("to") or {}
                if child_target.get("vault") != tv or not child_target.get("note"):
                    add_lineage_gap("invalid_source_endpoint", child_rec.short_ref())
                    continue
                walk_source_target(child_target, depth + 1, seen_nodes)
                followed = True
            elif ce.get("kind") == "anchor":
                drift = ce.get("drift") or {}
                to = ce.get("to") or {}
                anc_str = drift.get("anchor", "")
                if anc_str and anc_str not in seen_anchors:
                    seen_anchors.add(anc_str)
                    anchors.append({
                        "anchor": anc_str,
                        "drift": drift.get("drift", "unresolved"),
                        "basis": drift.get("basis", "blob"),
                        "head": drift.get("head"),
                        "repo": to.get("repo"),
                        "path": to.get("path"),
                        "commit": to.get("commit"),
                    })
                if drift.get("drift") not in ("unresolved", "gone") and to.get("repo") and to.get("commit"):
                    okey = ("code", to["repo"], to.get("path") or "", to["commit"])
                    verified_origins[okey] = _merge_origin_meta(verified_origins.get(okey), {
                        "kind": "code",
                        "repo": to["repo"],
                        "path": to.get("path"),
                        "commit": to["commit"],
                        "anchor": anc_str,
                        "drift": drift.get("drift", "unresolved"),
                        "head": drift.get("head"),
                    })
                    followed = True
        if not followed:
            if child_rec.obs.get("unsourced"):
                # Derived report itself is an owner-fiat terminal note
                verified_origins[ikey] = intermediates[ikey]
            elif not any(not s.get("resolved") for s in child_rec.obs.get("sources") or []):
                add_lineage_gap("intermediate_no_origin", f"{tv}:{tn}")
                unverified_references.append({"vault": tv, "note": tn, "reason": "intermediate_no_origin"})

    for tgt in src_edge_targets:
        walk_source_target(tgt, 1, {(rec.vault, rec.note, rec.line_id)})

    has_verified_origin = bool(verified_origins)
    has_unverified_ref = bool(unverified_references)
    has_unresolved_src = any(not s["resolved"] for s in direct_sources)
    has_unresolved_anchor = any(a["drift"] in ("unresolved", "gone") for a in anchors)
    unsourced = rec.obs.get("unsourced")
    if has_verified_origin:
        # One verified origin does not vouch for a citation beside it that is
        # missing or could not be verified.
        mixed = has_unverified_ref or has_unresolved_src or has_unresolved_anchor
        evidence_status = "partially_resolved" if mixed else "resolved"
    elif unsourced:
        evidence_status = "unsourced_fiat"
    elif has_unverified_ref:
        evidence_status = "unverifiable_source"
    elif has_unresolved_src or has_unresolved_anchor:
        evidence_status = "unresolved_source"
    else:
        evidence_status = "no_evidence"

    resolved_targets = [
        {"vault": t["vault"], "note": t["note"], "checksum": t.get("checksum")}
        for t in sorted(src_edge_targets, key=lambda x: (x["vault"], x["note"]))
    ]
    return {
        "direct_sources": direct_sources,
        "resolved_direct_targets": resolved_targets,
        "anchors": sorted(anchors, key=lambda a: a["anchor"]),
        "unsourced": unsourced,
        "origins": [verified_origins[k] for k in sorted(verified_origins)],
        "intermediates": [intermediates[k] for k in sorted(intermediates)],
        "unverified_references": unverified_references,
        "evidence_status": evidence_status,
        "has_unresolved_source": has_unresolved_src,
        "has_unresolved_anchor": has_unresolved_anchor,
        "lineage_gaps": sorted(set(lineage_gaps)),
    }


def discover_source_challenges(
    reader, deps_by_key, report_keys, dispute_claim_keys, register_note_records, records_by_id, edge_set
):
    """Find visible observations challenging any cited origin or intermediate dependency.

    `report_keys` names the dependencies that are derived reports. A report can be
    contradicted directly, also when it is unsourced and so counts as an origin.

    Also loads incoming `supersedes` and `endorses` chains on discovered challenges so
    cross-note withdrawals of source warnings are evaluated accurately.
    """
    challenges = {}  # dep_key -> list[ObsRecord]
    review_queue = deque()
    seen_review_ids = set()

    for dkey, dep in sorted(deps_by_key.items()):
        if dep["kind"] != "note":
            continue
        vault, note = dep["vault"], dep["note"]
        in_edges = reader.links(vault, note, None, direction="in", kinds=("relation",))
        found = {}
        for edge in in_edges:
            if edge.get("kind") != "relation" or edge.get("name") not in ("src", "contradicts"):
                continue
            direct_objection = edge["name"] == "contradicts"
            if direct_objection and dkey not in report_keys:
                continue
            frm = edge.get("from") or {}
            fv, fn, flid = frm.get("vault"), frm.get("note"), frm.get("line_id")
            if fv != vault or not (fn and flid):
                reader.record_gap("missing_link_endpoint", f"{vault}:{note}")
                continue
            loaded = reader.read_note(fn, fv)
            if loaded is None:
                continue
            register_note_records(loaded)
            for rec in reader.endpoint(loaded, flid):
                if rec.key not in dispute_claim_keys and (
                    direct_objection or rec.category in CHALLENGE_CATEGORIES
                    or (rec.category == "contradiction" and not rec.obs.get("pointers"))
                ):
                    found[rec.key] = rec
                    review_queue.append(rec)
                # Only treat an incoming contradiction as a source flaw when the contradicted record
                # is itself a measurement/observation/fact about the source, NOT an unrelated policy decision (Finding #9).
                if rec.key not in dispute_claim_keys and rec.category in MEASUREMENT_CATEGORIES:
                    rev_edges = reader.links(fv, fn, flid, direction="in", kinds=("relation",))
                    for re_edge in rev_edges:
                        if re_edge.get("kind") == "relation" and re_edge.get("name") == "contradicts":
                            cf = re_edge.get("from") or {}
                            if cf.get("vault") != vault or not cf.get("note"):
                                reader.record_gap("missing_link_endpoint", f"{vault}:{note}")
                                continue
                            cloaded = reader.read_note(cf["note"], vault)
                            if cloaded is None:
                                continue
                            register_note_records(cloaded)
                            for crec in reader.endpoint(cloaded, cf.get("line_id")):
                                if crec.key not in dispute_claim_keys:
                                    found[crec.key] = crec
                                    review_queue.append(crec)
        if found:
            challenges[dkey] = [found[k] for k in sorted(found)]

    # Walk incoming supersedes/endorses chains on all discovered challenges (including cross-note withdrawals!).
    while review_queue:
        crec = review_queue.popleft()
        if crec.id_key in seen_review_ids:
            continue
        seen_review_ids.add(crec.id_key)
        # Also honor server-reported superseded_by directly
        for sb in crec.obs.get("superseded_by") or []:
            sb_v, sb_n, sb_lid = sb.get("vault"), sb.get("note"), sb.get("line_id")
            if sb_v == crec.vault and sb_n and sb_lid:
                sb_loaded = reader.read_note(sb_n, sb_v)
                if sb_loaded is not None:
                    register_note_records(sb_loaded)
                    for sr in reader.endpoint(sb_loaded, sb_lid):
                        edge_set.add((sr.key, "supersedes", crec.key))
                        if sr.id_key not in seen_review_ids:
                            review_queue.append(sr)
        in_rel = reader.links(crec.vault, crec.note, crec.line_id, direction="in", kinds=("relation",))
        for edge in in_rel:
            name = edge.get("name")
            if name not in ("supersedes", "endorses"):
                continue
            frm = edge.get("from") or {}
            fv, fn, flid = frm.get("vault"), frm.get("note"), frm.get("line_id")
            if fv != crec.vault or not (fn and flid):
                continue
            floaded = reader.read_note(fn, fv)
            if floaded is None:
                continue
            register_note_records(floaded)
            for fr in reader.endpoint(floaded, flid):
                edge_set.add((fr.key, name, crec.key))
                if fr.id_key not in seen_review_ids:
                    review_queue.append(fr)

    return challenges


def claim_strength_key(claim_info):
    """Deterministic strength ordering within one side (higher is stronger, tie-break by location)."""
    rec = claim_info["rec"]
    ev = claim_info["evidence"]
    prov = PROVENANCE_RANK.get(rec.provenance, 0)
    ev_rank = EVIDENCE_RANK.get(ev["evidence_status"], 0)
    human_backed = 1 if (
        rec.author.get("kind") == "human"
        or any(e["provenance"] == "stated" and e["author"].get("kind") == "human"
               for e in claim_info["endorsements"])
    ) else 0
    origin_count = len(ev["origins"])
    date_str = rec.start or rec.date or rec.written or ""
    return (prov, ev_rank, human_backed, origin_count, date_str)


def build_packet_data(
    client,
    note_arg,
    vault=None,
    line_id=None,
    day=None,
    question=None,
    choice=None,
    options=None,
):
    """Gather competing records, shared sources, authority, and freshness metadata."""
    day = day or datetime.date.today().isoformat()
    options = list(options or [])
    reader = NoteReader(client)
    status_info = reader.read_status()

    primary = reader.read_note(note_arg, vault, primary=True)
    if primary is None:
        raise PacketError(
            f"target note {note_arg!r} is unavailable to this caller "
            "(missing, unreadable, or outside visible vaults)."
        )

    if line_id is not None and line_id not in primary.by_id:
        raise PacketError(
            f"observation #^{line_id} is unavailable in {primary.vault}:{primary.note} "
            "(missing or edited)."
        )

    all_records = {}     # (vault, note, line, line_id) -> ObsRecord
    records_by_id = {}   # (vault, note, line_id) -> list[ObsRecord]
    records_by_core = {} # normalized core_text -> list[ObsRecord] (for O(1) repetition lookup, Finding #15)
    non_rep_cats = CONTEXT_CATEGORIES | {"endorsed"} | CHALLENGE_CATEGORIES

    visited_ids = set()
    queued_ids = set()
    queue = deque()
    seen_cores = set()
    registered_notes = set()
    primary_decisions = {
        r.key for r in primary.lines if r.category in COMPETING_DECISION_CATEGORIES
    }

    def enqueue(rec):
        if rec.id_key not in visited_ids and rec.id_key not in queued_ids:
            queued_ids.add(rec.id_key)
            queue.append(rec)

    def register_note_records(loaded, enqueue_context=False):
        if (loaded.vault, loaded.note) in registered_notes:
            return
        registered_notes.add((loaded.vault, loaded.note))
        for r in loaded.lines:
            if r.key not in all_records:
                all_records[r.key] = r
                records_by_id.setdefault(r.id_key, []).append(r)
                if r.core and r.category not in non_rep_cats:
                    records_by_core.setdefault(r.core, []).append(r)
                    if r.core in seen_cores:
                        enqueue(r)
            if enqueue_context and r.category in CONTEXT_CATEGORIES:
                enqueue(r)

    register_note_records(primary)

    # Focus follows both explicit relations and implicit competition among
    # primary decisions, including their replacement chains.
    primary_context_keys = {r.key for r in primary.lines if r.category in CONTEXT_CATEGORIES}
    for rec in primary.lines:
        if line_id is None or rec.line_id == line_id or rec.key in primary_context_keys:
            enqueue(rec)
    decisions_queued = False
    edge_set = set()  # (from_key, rel_type, to_key)
    while queue:
        rec = queue.popleft()
        if rec.id_key in visited_ids:
            continue
        visited_ids.add(rec.id_key)
        if rec.key in primary_decisions and not decisions_queued:
            decisions_queued = True
            for k in sorted(primary_decisions):
                enqueue(all_records[k])
        if rec.core and rec.category not in non_rep_cats and rec.core not in seen_cores:
            seen_cores.add(rec.core)
            for repetition in records_by_core[rec.core]:
                enqueue(repetition)
        edges = reader.links(rec.vault, rec.note, rec.line_id, direction="both", kinds=("relation",))
        for edge in edges:
            name = edge.get("name")
            if name not in ("contradicts", "supersedes", "endorses"):
                continue
            for side_name in ("from", "to"):
                loc = edge.get(side_name) or {}
                ev_v, ev_n, ev_lid = loc.get("vault"), loc.get("note"), loc.get("line_id")
                if not (ev_v and ev_n and ev_lid) or ev_v != primary.vault:
                    reader.record_gap("missing_link_endpoint", rec.short_ref())
                    continue
                loaded = reader.read_note(ev_n, ev_v)
                if loaded is None:
                    continue
                # A linked note's question, authority and action lines belong to the
                # dispute whether or not the build is focused on one line.
                register_note_records(loaded, enqueue_context=True)
                for linked_rec in reader.endpoint(loaded, ev_lid):
                    enqueue(linked_rec)
            f_loc, t_loc = edge.get("from") or {}, edge.get("to") or {}
            f_recs = records_by_id.get((f_loc.get("vault"), f_loc.get("note"), f_loc.get("line_id")), [])
            t_recs = records_by_id.get((t_loc.get("vault"), t_loc.get("note"), t_loc.get("line_id")), [])
            for fr in f_recs:
                for tr in t_recs:
                    edge_set.add((fr.key, name, tr.key))
    # Only the links response can corroborate a resolved pointer.
    edge_lookup = {(fk, rel, all_records[tk].line_id) for fk, rel, tk in edge_set}

    # Reconstruct `supersedes` from exact server-confirmed `superseded_by` (which carries exact vault+note+line_id).
    for rec in list(all_records.values()):
        for sb in rec.obs.get("superseded_by") or []:
            sb_recs = records_by_id.get((sb.get("vault"), sb.get("note"), sb.get("line_id")), [])
            if rec.id_key in visited_ids and not any((sr.key, "supersedes", rec.key) in edge_set for sr in sb_recs):
                reader.record_gap("inconsistent_pointer_links", rec.short_ref())
            for sr in sb_recs:
                edge_set.add((sr.key, "supersedes", rec.key))

    # Determine scoped_keys, keeping focused factual component separate from contextual component (Finding #5):
    if line_id is not None:
        adj = {}
        for fk, rel, tk in edge_set:
            # Keep the edge in the record without joining claims through a dismissal.
            if rel == "endorses" and not all_records[fk].is_endorsement():
                continue
            adj.setdefault(fk, set()).add(tk)
            adj.setdefault(tk, set()).add(fk)

        def expand_component(seed_keys, expand_reps):
            comp = set(seed_keys)
            todo = deque(comp)
            done_cores = set()
            decisions_added = False
            while todo:
                cur = todo.popleft()
                neighbors = set(adj.get(cur, ()))
                if expand_reps:
                    if cur in primary_decisions and not decisions_added:
                        decisions_added = True
                        neighbors.update(primary_decisions)
                    record = all_records[cur]
                    if record.core and record.category not in non_rep_cats and record.core not in done_cores:
                        done_cores.add(record.core)
                        neighbors.update(r.key for r in records_by_core[record.core])
                for nxt in neighbors - comp:
                    comp.add(nxt)
                    todo.append(nxt)
            return comp

        dispute_comp = expand_component({r.key for r in primary.by_id[line_id]}, expand_reps=True)
        # Context comes from every note the walk reached, as in an unfocused build, so
        # an objection to a linked note's authority is followed too.
        context_keys = {k for k, r in all_records.items() if r.category in CONTEXT_CATEGORIES}
        context_comp = expand_component(context_keys, expand_reps=False)
        scoped_keys = dispute_comp | context_comp
    else:
        dispute_comp = set(all_records.keys())
        context_comp = set(all_records.keys())
        scoped_keys = set(all_records.keys())

    # Verify every resolved pointer on scoped records has a matching authoritative edge in edge_set (Finding #7).
    for key in sorted(scoped_keys):
        rec = all_records[key]
        for p in rec.obs.get("pointers") or []:
            if p.get("resolved") and p.get("type") in ("contradicts", "supersedes", "endorses"):
                if (key, p["type"], p.get("line_id")) not in edge_lookup:
                    reader.record_gap("inconsistent_pointer_links", f"{rec.short_ref()}->{p['type']}:#^{p.get('line_id')}")

    # 2. Evaluate endorsement validity and record states via fixed-point (withdrawn endorsements never confirm!).
    states, state_info, human_endorsed_ids, active_endorsements = evaluate_all_states(
        all_records, records_by_id, edge_set, day
    )

    supersedes_out = {}
    supersedes_in = {}
    contradicts_pairs = set()
    for fk, rel, tk in edge_set:
        if fk not in all_records or tk not in all_records:
            continue
        if rel == "supersedes":
            supersedes_out.setdefault(fk, set()).add(tk)
            supersedes_in.setdefault(tk, set()).add(fk)
        elif rel == "contradicts":
            contradicts_pairs.add((fk, tk))

    def settled_successors(start_keys):
        seen = set(start_keys)
        todo = list(start_keys)
        while todo:
            cur = todo.pop()
            for nxt in supersedes_in.get(cur, ()):
                nrec = all_records[nxt]
                confirmed = (
                    nrec.provenance == "stated"
                    or (nrec.provenance in ("inferred", "hunch") and nrec.id_key in human_endorsed_ids)
                )
                if confirmed and nrec.start is not None and nrec.start <= day and nxt not in seen:
                    seen.add(nxt)
                    todo.append(nxt)
        return seen

    def any_successors(start_keys):
        seen = set(start_keys)
        todo = list(start_keys)
        while todo:
            cur = todo.pop()
            for nxt in supersedes_in.get(cur, ()):
                if nxt not in seen:
                    seen.add(nxt)
                    todo.append(nxt)
        return seen

    # 3. Compute effective (live on `day`) contradiction status BEFORE classifying contextual lines
    #    so upcoming (future) or expired objections NEVER mark an authority rule as disputed (Finding #6)!
    live_states = ("active", "unverified_replacement")
    live_scoped = {k for k in scoped_keys if states[k] in live_states and not all_records[k].has_line_break}
    live_contradiction_keys = set()
    for fk, tk in sorted(contradicts_pairs):
        if fk not in scoped_keys or tk not in scoped_keys:
            continue
        if settled_successors({fk}) & settled_successors({tk}):
            continue
        f_live = any_successors({fk}) & live_scoped
        t_live = any_successors({tk}) & live_scoped
        if f_live and t_live:
            live_contradiction_keys.update(f_live)
            live_contradiction_keys.update(t_live)

    recorded_questions = []
    authority_requirements = []
    related_actions = []
    reviews = review_history(
        (k for k, rec in all_records.items()
         if rec.category == "endorsed" and not rec.is_endorsement()),
        supersedes_out)
    raw_claim_pool = set()
    upcoming_count = 0
    unsafe_line_break_count = 0

    for key in sorted(scoped_keys):
        rec = all_records[key]
        st = states[key]
        if st == "upcoming":
            upcoming_count += 1
            continue
        if rec.has_line_break:
            unsafe_line_break_count += 1
            reader.record_gap("unsafe_line_break", rec.short_ref())
            continue
        if rec.has_replacement_char:
            reader.record_gap("damaged_utf8", rec.short_ref())

        is_disputed_ctx = key in live_contradiction_keys
        if rec.category in QUESTION_CATEGORIES:
            if st in live_states:
                recorded_questions.append((rec, is_disputed_ctx))
            if not is_disputed_ctx:
                continue
        elif rec.category in AUTHORITY_CATEGORIES:
            if st in live_states:
                authority_requirements.append((rec, is_disputed_ctx))
            if not is_disputed_ctx:
                continue
        elif rec.category in ACTION_CATEGORIES:
            if st in live_states:
                related_actions.append((rec, is_disputed_ctx))
            if not is_disputed_ctx:
                continue
        elif (rec.category == "endorsed" or key in reviews) and not is_disputed_ctx:
            continue
        elif rec.category in CHALLENGE_CATEGORIES and not is_disputed_ctx:
            continue
        # In focused mode, keep contextual-only withdrawals (e.g. [supersedes] of an [action])
        # out of factual claims unless the record belongs to dispute_comp or live_contradiction_keys (Finding #5)!
        if line_id is not None and key not in dispute_comp and not is_disputed_ctx:
            continue
        raw_claim_pool.add(key)

    # 4. Identify genuine competing / conflict-participating claims without turning unrelated
    #    compatible facts (e.g., [decision] port 9100 + [fact] metrics every 60s) into fake sides!
    # A fork remains inspectable after either or both successors change.
    # Otherwise a later joint settlement would erase the entire history.
    competing_sets = []
    for successors in supersedes_in.values():
        branches = successors & raw_claim_pool
        if len(branches) >= 2:
            competing_sets.append(branches)
    decision_roots = {k for k in primary_decisions & raw_claim_pool if states[k] != "ended"}
    if len({all_records[k].core for k in decision_roots if all_records[k].core}) >= 2:
        competing_sets.append(decision_roots)
    for olds in supersedes_out.values():
        decisions = {k for k in olds & raw_claim_pool if all_records[k].category in COMPETING_DECISION_CATEGORIES}
        if len({all_records[k].core for k in decisions if all_records[k].core}) >= 2:
            competing_sets.append(decisions)

    if line_id is not None:
        candidate_claim_keys = set(raw_claim_pool)
    else:
        conflict_seeds = set()
        # Any non-upcoming contradiction edge or contradiction category line (plus its supersession chain)
        for fk, tk in contradicts_pairs:
            if states.get(fk) == "upcoming" or states.get(tk) == "upcoming":
                continue
            if fk in raw_claim_pool or tk in raw_claim_pool:
                conflict_seeds.add(fk)
                conflict_seeds.add(tk)
        for k in raw_claim_pool:
            rec = all_records[k]
            if rec.category == "contradiction" or any(p["type"] == "contradicts" for p in rec.obs.get("pointers") or []):
                conflict_seeds.add(k)
            if states[k] == "unverified_replacement":
                conflict_seeds.add(k)
                for sb in rec.obs.get("superseded_by") or []:
                    for sr in records_by_id.get((sb.get("vault"), sb.get("note"), sb.get("line_id")), []):
                        conflict_seeds.add(sr.key)
        for competitors in competing_sets:
            conflict_seeds.update(competitors)

        # Expand conflict_seeds through supersession chains and identical normalized core statements.
        candidate_claim_keys = set(conflict_seeds) & raw_claim_pool
        todo = deque(candidate_claim_keys)
        done_seed_cores = set()
        while todo:
            cur = todo.popleft()
            neighbors = set(supersedes_in.get(cur, ())) | set(supersedes_out.get(cur, ()))
            core = all_records[cur].core
            if core and core not in done_seed_cores:
                done_seed_cores.add(core)
                neighbors.update(r.key for r in records_by_core.get(core, ()))
            for nxt in neighbors:
                if nxt in raw_claim_pool and nxt not in candidate_claim_keys:
                    candidate_claim_keys.add(nxt)
                    todo.append(nxt)

    active_keys = sorted(k for k in candidate_claim_keys if states[k] in live_states)
    active_set = set(active_keys)
    withdrawn_keys = sorted(k for k in candidate_claim_keys if states[k] in ("superseded", "ended"))

    # A replacement must actually join the competing chains. Partial
    # settlements leave surviving alternatives in the active pool.
    joint_settlement = False
    if len(active_keys) == 1:
        for competitors in competing_sets:
            if all(active_keys[0] in settled_successors({k}) for k in competitors):
                joint_settlement = True
                break

    # Determine whether any contradiction was jointly settled by a single confirmed supersession.
    unsettled_contradictions = []
    settled_contradictions = []
    withdrawn_contradictions = []
    for fk, tk in sorted(contradicts_pairs):
        if fk not in candidate_claim_keys and tk not in candidate_claim_keys:
            continue
        if states.get(fk) == "upcoming" or states.get(tk) == "upcoming":
            continue
        joint = settled_successors({fk}) & settled_successors({tk})
        if joint:
            settled_contradictions.append((fk, tk, sorted(joint)))
            continue
        f_live = any_successors({fk}) & active_set
        t_live = any_successors({tk}) & active_set
        if f_live and t_live:
            unsettled_contradictions.append((fk, tk, sorted(f_live), sorted(t_live)))
        elif states.get(fk) in ("superseded", "ended") or states.get(tk) in ("superseded", "ended"):
            withdrawn_contradictions.append((fk, tk))

    # Keep explicit concurrent replacements separate even if the prose matches.
    active_fork_targets = {
        old_k: sorted(k for k in new_ks if k in active_set)
        for old_k, new_ks in supersedes_in.items()
        if len([k for k in new_ks if k in active_set]) >= 2
    }

    # 5. Trace verified origins AND intermediate dependencies for every active claim.
    claim_details = {}
    all_origins_by_key = {}
    all_deps_by_key = {}  # both terminal origins AND intermediate reports (for shared-source & challenge discovery)
    report_dep_keys = set()  # derived reports, including an owner-fiat report that is also the origin
    for k in active_keys:
        rec = all_records[k]
        ev = trace_origins(reader, rec)
        for o in ev["origins"]:
            ok = origin_identity(o)
            merged_o = _merge_origin_meta(all_origins_by_key.get(ok), o)
            all_origins_by_key[ok] = merged_o
            all_deps_by_key[ok] = dict(merged_o, dependency_kind="origin")
        for im in ev["intermediates"]:
            ik = origin_identity(im)
            report_dep_keys.add(ik)
            if ik not in all_deps_by_key:
                all_deps_by_key[ik] = dict(im, dependency_kind="intermediate_report")
        endorse_list = [
            {
                "vault": e.vault,
                "note": e.note,
                "line": e.line,
                "line_id": e.line_id,
                "checksum": e.checksum,
                "provenance": e.provenance,
                "author": format_author(e.author),
                "date": e.date or e.written,
            }
            for e in active_endorsements.get(k, [])
        ]
        claim_details[k] = {
            "rec": rec,
            "state": states[k],
            "state_info": state_info[k],
            "evidence": ev,
            "endorsements": endorse_list,
        }

    # Group active claims into sides (identical normalized core without conflict -> same side).
    direct_conflict = set()
    for fk, tk, f_live, t_live in unsettled_contradictions:
        for a in f_live:
            for b in t_live:
                if a != b:
                    direct_conflict.add((a, b))
                    direct_conflict.add((b, a))
    for live_new in active_fork_targets.values():
        for i, a in enumerate(live_new):
            for b in live_new[i + 1 :]:
                direct_conflict.add((a, b))
                direct_conflict.add((b, a))

    side_groups = []
    groups_by_core = {}
    for k in active_keys:
        core = all_records[k].core
        groups = groups_by_core.setdefault(core, []) if core else []
        for group in groups:
            if not direct_conflict or all((k, member) not in direct_conflict for member in group):
                group.append(k)
                break
        else:
            group = [k]
            groups.append(group)
            side_groups.append(group)

    sides = []
    for idx, grp in enumerate(side_groups, 1):
        ordered = sorted(
            grp,
            key=lambda k: (
                -claim_strength_key(claim_details[k])[0],
                -claim_strength_key(claim_details[k])[1],
                -claim_strength_key(claim_details[k])[2],
                -claim_strength_key(claim_details[k])[3],
                tuple(-ord(c) for c in claim_strength_key(claim_details[k])[4]),
                k,
            ),
        )
        rep_key = ordered[0]
        side_origins = {}
        side_deps = {}
        missing_sources = []
        no_evidence_claims = []
        unverified_replacement_claims = []
        unresolved_pointers = []
        for k in ordered:
            cd = claim_details[k]
            for o in cd["evidence"]["origins"]:
                ok = origin_identity(o)
                merged_o = _merge_origin_meta(side_origins.get(ok), o)
                side_origins[ok] = merged_o
                side_deps[ok] = dict(merged_o, dependency_kind="origin")
            for im in cd["evidence"]["intermediates"]:
                ik = origin_identity(im)
                if ik not in side_deps:
                    side_deps[ik] = dict(im, dependency_kind="intermediate_report")
            for s in cd["evidence"]["direct_sources"]:
                if not s["resolved"]:
                    missing_sources.append({
                        "target": s["target"],
                        "at": s.get("at"),
                        "cited_by": all_records[k].short_ref(),
                    })
            if cd["evidence"]["evidence_status"] == "no_evidence":
                no_evidence_claims.append(all_records[k].short_ref())
            if cd["state"] == "unverified_replacement":
                unverified_replacement_claims.append(all_records[k].short_ref())
            for p in all_records[k].obs.get("pointers") or []:
                if not p.get("resolved"):
                    unresolved_pointers.append({
                        "type": p["type"],
                        "target": p.get("target"),
                        "line_id": p.get("line_id"),
                        "from": all_records[k].short_ref(),
                    })
        replaces_objection = any(
            any(all_records[old_k].category == "contradiction" for old_k in supersedes_out.get(k, ()))
            for k in ordered
        )
        authors_on_side = sorted({all_records[k].author.get("actor", "unknown") for k in ordered})
        total_endorsements = sum(len(claim_details[k]["endorsements"]) for k in ordered)
        sides.append({
            "side_id": f"side-{idx}",
            "label": f"Side {idx}",
            "claim_count": len(ordered),
            "repetition_count": len(ordered),
            "endorsement_count": total_endorsements,
            "distinct_visible_origins": len(side_origins),
            "authors": authors_on_side,
            "replaces_objection": replaces_objection,
            "origins": [side_origins[ok] for ok in sorted(side_origins)],
            "missing_sources": missing_sources,
            "no_evidence_claims": no_evidence_claims,
            "unverified_replacement_claims": unverified_replacement_claims,
            "unresolved_pointers": unresolved_pointers,
            "representative": _serialize_claim(claim_details[rep_key]),
            "repetitions": [_serialize_claim(claim_details[k]) for k in ordered[1:]],
            "_dep_keys": set(side_deps.keys()),
            "_keys": ordered,
        })

    # 6. Identify shared sources (terminal origins AND shared intermediate reports cited by 2+ sides)
    #    AND discover visible challenges/flaws against ALL cited origins & intermediates!
    side_ids_by_dep = {}
    for side in sides:
        for dkey in side["_dep_keys"]:
            side_ids_by_dep.setdefault(dkey, []).append(side["side_id"])

    dispute_claim_keys = set(active_keys) | set(withdrawn_keys)
    challenges_by_dep = discover_source_challenges(
        reader, all_deps_by_key, report_dep_keys, dispute_claim_keys, register_note_records, records_by_id, edge_set
    )
    for loaded in reader.notes.values():
        register_note_records(loaded)
    # Re-evaluate states including newly loaded challenge & withdrawal notes so withdrawn warnings are excluded!
    ch_states, _, _, _ = evaluate_all_states(all_records, records_by_id, edge_set, day)

    shared_sources = []
    for dkey, sids in sorted(side_ids_by_dep.items()):
        if len(sids) < 2:
            continue
        dep = dict(all_deps_by_key[dkey])
        ch_recs = [
            r for r in challenges_by_dep.get(dkey, [])
            if ch_states.get(r.key) in live_states and not r.has_line_break
        ]
        challenges = []
        for crec in ch_recs:
            cev = trace_origins(reader, crec)
            challenges.append({
                "vault": crec.vault,
                "note": crec.note,
                "line": crec.line,
                "line_id": crec.line_id,
                "checksum": crec.checksum,
                "category": crec.category,
                "provenance": crec.provenance,
                "author": format_author(crec.author),
                "date": crec.date or crec.written,
                "text": crec.text,
                "sources": cev["direct_sources"],
                "anchors": cev["anchors"],
            })
        dep["cited_by_sides"] = sids
        dep["challenges"] = challenges
        dep["flaw_flagged"] = bool(challenges) or (dep["kind"] == "code" and dep.get("drift") not in (None, "none"))
        shared_sources.append(dep)

    source_caveats = []
    for dkey, ch_recs in sorted(challenges_by_dep.items()):
        if len(side_ids_by_dep.get(dkey, [])) >= 2:
            continue
        live_ch = [
            r for r in ch_recs
            if ch_states.get(r.key) in live_states and not r.has_line_break
        ]
        if not live_ch:
            continue
        dep = dict(all_deps_by_key[dkey])
        caveat_challenges = []
        for r in live_ch:
            rev = trace_origins(reader, r)
            caveat_challenges.append({
                "vault": r.vault,
                "note": r.note,
                "line": r.line,
                "line_id": r.line_id,
                "checksum": r.checksum,
                "category": r.category,
                "provenance": r.provenance,
                "author": format_author(r.author),
                "date": r.date or r.written,
                "text": r.text,
                "anchors": rev["anchors"],
            })
        source_caveats.append({
            "source": dep,
            "cited_by_sides": side_ids_by_dep.get(dkey, []),
            "challenges": caveat_challenges,
        })

    # 7. Serialize withdrawn / superseded claims.
    withdrawn = []
    for k in withdrawn_keys:
        rec = all_records[k]
        ev = trace_origins(reader, rec)
        info = state_info[k]
        withdrawn.append({
            "vault": rec.vault,
            "note": rec.note,
            "line": rec.line,
            "line_id": rec.line_id,
            "checksum": rec.checksum,
            "category": rec.category,
            "provenance": rec.provenance,
            "author": format_author(rec.author),
            "date": rec.date or rec.written,
            "reason": states[k],
            "ended_on": info.get("ended_on"),
            "superseded_by": info.get("superseded_by", []),
            "withdrawn_before_start": info.get("withdrawn_before_start", False),
            "text": rec.text,
            "sources": ev["direct_sources"],
            "anchors": ev["anchors"],
        })

    # 8. Serialize contextual lines before finalizing coverage & dispute_status so any gaps
    #    found during context/withdrawn/challenge tracing prevent definitive resolution claims (Finding #4)!
    def serialize_context_line(rec, disputed=False):
        ev = trace_origins(reader, rec)
        return {
            "vault": rec.vault,
            "note": rec.note,
            "line": rec.line,
            "line_id": rec.line_id,
            "checksum": rec.checksum,
            "category": rec.category,
            "provenance": rec.provenance,
            "author": format_author(rec.author),
            "date": rec.date or rec.written,
            "text": rec.text,
            "sources": ev["direct_sources"],
            "anchors": ev["anchors"],
            "unsourced": ev["unsourced"],
            "evidence_status": ev["evidence_status"],
            "disputed": disputed,
        }

    rec_questions_ser = [serialize_context_line(r, d) for r, d in recorded_questions]
    auth_reqs_ser = [serialize_context_line(r, d) for r, d in authority_requirements]
    actions_ser = [serialize_context_line(r, d) for r, d in related_actions]

    # Determine dispute_status cleanly: never return a definitive resolution, withdrawal,
    # or negative result when discovery/coverage is incomplete (Finding #4)!
    has_unverified = any(states[k] == "unverified_replacement" for k in active_keys)
    has_unresolved_contradiction_pointer = any(
        any(p["type"] == "contradicts" and not p.get("resolved") for p in all_records[k].obs.get("pointers") or [])
        for k in active_keys
    )
    coverage = "complete" if not reader.gaps else "incomplete"
    if (
        len(sides) >= 2
        or unsettled_contradictions
        or active_fork_targets
        or has_unverified
        or has_unresolved_contradiction_pointer
    ):
        dispute_status = "unresolved"
    elif coverage == "incomplete":
        dispute_status = "incomplete_cannot_determine"
    elif (settled_contradictions or joint_settlement) and len(sides) == 1:
        dispute_status = "resolved_by_supersession"
    elif (withdrawn_contradictions or withdrawn_keys) and len(sides) == 1:
        dispute_status = "partially_withdrawn"
    elif len(sides) == 0 and withdrawn_keys:
        dispute_status = "all_claims_withdrawn"
    else:
        dispute_status = "no_disagreement_found"

    if question:
        open_question = {
            "text": question,
            "origin": "caller_supplied",
            "recorded_questions": rec_questions_ser,
        }
    elif rec_questions_ser:
        open_question = {
            "text": rec_questions_ser[0]["text"],
            "origin": "recorded_observation",
            "source_line": {
                "vault": rec_questions_ser[0]["vault"],
                "note": rec_questions_ser[0]["note"],
                "line": rec_questions_ser[0]["line"],
                "line_id": rec_questions_ser[0]["line_id"],
            },
            "recorded_questions": rec_questions_ser,
        }
    elif len(sides) >= 2:
        refs = ", ".join(s["representative"]["short_ref"] for s in sides[:4])
        open_question = {
            "text": f"Which competing claim holds ({refs}), and what evidence resolves the disagreement?",
            "origin": "derived_from_conflict",
            "recorded_questions": [],
        }
    else:
        open_question = {
            "text": f"No [question] observation recorded in {primary.vault}:{primary.note}.",
            "origin": "not_recorded",
            "recorded_questions": [],
        }

    if choice:
        op_choice = {
            "origin": "caller_supplied",
            "requested": choice,
            "options": options,
            "related_actions": actions_ser,
            "separation_notice": "Choosing an operational action does not settle the underlying factual disagreement.",
        }
    elif actions_ser:
        op_choice = {
            "origin": "recorded_action",
            "requested": actions_ser[0]["text"],
            "options": options,
            "related_actions": actions_ser,
            "separation_notice": "Choosing an operational action does not settle the underlying factual disagreement.",
        }
    else:
        op_choice = {
            "origin": "not_specified",
            "requested": None,
            "options": options,
            "related_actions": [],
            "separation_notice": (
                "No operational choice was specified or recorded; clarify what interim action is requested. "
                "Any operational choice remains separate from factual resolution."
            ),
        }

    if auth_reqs_ser:
        any_disputed_auth = any(a["disputed"] for a in auth_reqs_ser)
        has_stated_auth = any(a["provenance"] == "stated" for a in auth_reqs_ser)
        if any_disputed_auth:
            auth_status = "disputed"
            auth_notice = "A recorded authority requirement is itself disputed; resolve authority before settling."
        elif has_stated_auth:
            auth_status = "recorded"
            auth_notice = "Follow recorded authority rules before settling this disagreement."
        else:
            auth_status = "recorded_unconfirmed"
            auth_notice = "Only unconfirmed (#inferred/#hunch) authority notes were found; verify who is authorized."
        authority = {
            "status": auth_status,
            "requirements": auth_reqs_ser,
            "notice": auth_notice,
        }
    else:
        authority = {
            "status": "not_recorded",
            "requirements": [],
            "notice": (
                "No authority requirement recorded in visible notes; do not assume any caller "
                "or agent is authorized to settle this disagreement."
            ),
        }

    missing_sources_all = [m for s in sides for m in s["missing_sources"]]
    no_evidence_all = [x for s in sides for x in s["no_evidence_claims"]]
    unresolved_pointers_all = [p for s in sides for p in s["unresolved_pointers"]]
    unverified_repl_all = [x for s in sides for x in s["unverified_replacement_claims"]]

    # Freshness manifest: ALL read derived notes, ALL read source notes, ALL code anchors, ALL active claims.
    freshness_notes = []
    for (nv, nn), loaded in sorted(reader.notes.items()):
        freshness_notes.append({
            "vault": nv,
            "note": nn,
            "kind": "derived",
            "checksum": loaded.checksum,
        })
    for (sv, sn), meta in sorted(reader.sources.items()):
        if (sv, sn) not in reader.notes:
            freshness_notes.append({
                "vault": sv,
                "note": sn,
                "kind": "source",
                "checksum": meta["checksum"],
            })

    tracked_anchors = {}

    def record_anchor_list(anc_list):
        for anc in anc_list or []:
            if not anc.get("anchor"):
                continue
            tracked_anchors[anc["anchor"]] = {
                "anchor": anc["anchor"],
                "drift": anc["drift"],
                "basis": anc.get("basis", "blob"),
                "head": anc.get("head"),
            }

    for k in active_keys:
        record_anchor_list(claim_details[k]["evidence"]["anchors"])
    for item in withdrawn + rec_questions_ser + auth_reqs_ser + actions_ser:
        record_anchor_list(item.get("anchors"))
    for ss in shared_sources:
        for ch in ss.get("challenges") or []:
            record_anchor_list(ch.get("anchors"))
    for sc in source_caveats:
        for ch in sc.get("challenges") or []:
            record_anchor_list(ch.get("anchors"))

    tracked_claims = []
    for side in sides:
        for c in [side["representative"]] + side["repetitions"]:
            tracked_claims.append({
                "vault": c["vault"],
                "note": c["note"],
                "line": c["line"],
                "line_id": c["line_id"],
                "state": c["state"],
                "valid_to": c["valid"]["to"],
                **({"endorsements": [
                    {k: endorsement[k] for k in ("vault", "note", "line", "line_id")}
                    for endorsement in c["endorsements"]
                ]} if c["endorsements"] else {}),
            })

    # Track contextual & challenge records independently of display compaction (Finding #11).
    tracked_context = []
    for item in rec_questions_ser + auth_reqs_ser + actions_ser:
        tracked_context.append({
            "vault": item["vault"],
            "note": item["note"],
            "line": item["line"],
            "line_id": item["line_id"],
            "category": item["category"],
        })
    for ss in shared_sources:
        for ch in ss.get("challenges") or []:
            tracked_context.append({
                "vault": ch["vault"],
                "note": ch["note"],
                "line": ch["line"],
                "line_id": ch["line_id"],
                "category": ch["category"],
            })
    for sc in source_caveats:
        for ch in sc.get("challenges") or []:
            tracked_context.append({
                "vault": ch["vault"],
                "note": ch["note"],
                "line": ch["line"],
                "line_id": ch["line_id"],
                "category": ch["category"],
            })
    tracked_context.sort(key=lambda x: (x["vault"], x["note"], x["line"], x["line_id"]))

    clean_sides = [{k: v for k, v in s.items() if not k.startswith("_")} for s in sides]

    packet = {
        "version": PACKET_VERSION,
        "publication": {
            "published": False,
            "mode": "local_review_packet_only",
            "notice": "Not published to Exograph or any external system. Run `check` before reuse.",
        },
        "target": {
            "vault": primary.vault,
            "note": primary.note,
            "checksum": primary.checksum,
            "line_id": line_id,
            "as_of": day,
        },
        "inputs": {
            "question": question,
            "choice": choice,
            "options": options,
        },
        "access": {
            "caller": status_info["chain"],
            "identity_trust": status_info["identity_trust"],
            "visible_vaults": status_info["vaults"],
            "boundary_notice": (
                "Contains only records visible to this caller. Hidden or restricted vaults are "
                "omitted without count and never imply agreement."
            ),
        },
        "coverage": {
            "status": coverage,
            "gaps": reader.gaps,
            "missing_or_inaccessible_sources": missing_sources_all,
            "no_evidence_claims": no_evidence_all,
            "unresolved_pointers": unresolved_pointers_all,
            "unverified_replacements": unverified_repl_all,
        },
        "dispute_status": dispute_status,
        "factual_resolution": {
            "status": dispute_status,
            "open_question": open_question,
            "sides": clean_sides,
            "shared_sources": shared_sources,
            "source_caveats": source_caveats,
            "withdrawn": withdrawn,
            "notice": STATUS_NOTICES.get(dispute_status, STATUS_NOTICES["unresolved"]),
        },
        "operational_choice": op_choice,
        "authority": authority,
        "excluded": {
            "upcoming": upcoming_count,
            "unsafe_line_break": unsafe_line_break_count,
        },
        "omitted": {
            "repetitions_collapsed": 0,
            "claims_dropped_for_budget": 0,
            "quotes_trimmed": 0,
            "details_trimmed": False,
        },
        "truncated": False,
        "freshness": {
            "generated_on": day,
            "notes": freshness_notes,
            "active_claims": tracked_claims,
            "context_records": tracked_context,
            "code_anchors": [tracked_anchors[k] for k in sorted(tracked_anchors)],
            "markdown_digest": None,
        },
    }
    return packet


def _serialize_claim(claim_info):
    rec = claim_info["rec"]
    ev = claim_info["evidence"]
    return {
        "vault": rec.vault,
        "note": rec.note,
        "line": rec.line,
        "line_id": rec.line_id,
        "checksum": rec.checksum,
        "short_ref": rec.short_ref(),
        "category": rec.category,
        "provenance": rec.provenance,
        "author": format_author(rec.author),
        "date": rec.date,
        "written": rec.written,
        "valid": {"from": rec.valid_from, "to": rec.valid_to},
        "state": claim_info["state"],
        "text": rec.text,
        "sources": ev["direct_sources"],
        "resolved_direct_targets": ev["resolved_direct_targets"],
        "origins": ev["origins"],
        "unverified_references": ev["unverified_references"],
        "anchors": ev["anchors"],
        "unsourced": ev["unsourced"],
        "evidence_status": ev["evidence_status"],
        "pointers": list(rec.obs.get("pointers") or []),
        "endorsements": claim_info["endorsements"],
        "lineage_gaps": ev["lineage_gaps"],
    }


def _claim_md_line(claim, max_quote=None, include_sources=True):
    prov = claim["provenance"] or "no-provenance"
    who = " > ".join(claim["author"].get("chain") or [claim["author"].get("actor", "unknown")])
    kind = claim["author"].get("kind", "unknown")
    ev = claim["evidence_status"]
    parts = [
        md_code(claim["short_ref"]),
        prov,
        f"{kind} {md_code(who)}",
        f"evidence:{ev}",
    ]
    if claim.get("date") or claim.get("written"):
        parts.append(f"date:{claim.get('date') or claim.get('written')}")
    if claim.get("state") == "unverified_replacement":
        parts.append("unverified-replacement")
    if include_sources:
        unresolved = [s["target"] for s in claim.get("sources") or [] if not s["resolved"]]
        if unresolved:
            parts.append("missing-source:" + ",".join(md_code(u) for u in unresolved))
        drifted = [f"{a['anchor']}({a['drift']})" for a in claim.get("anchors") or [] if a["drift"] != "none"]
        if drifted:
            parts.append("code-drift:" + ",".join(md_code(d) for d in drifted))
    header = " | ".join(parts)
    if max_quote == 0:
        return f"- {header}"
    quote = claim["text"]
    if max_quote is not None:
        quote, _ = truncate_text(quote, max_quote)
    return f"- {header}\n  {md_code(quote)}"


def _obs_md_ref(item):
    return md_code(f"{item['vault']}:{item['note']}:{item['line']} #^{item['line_id']}")


def render_markdown_stage(packet, stage, quote_cap=None):
    """Render Markdown at progressive compaction stages 0..5.

    Every stage preserves:
      - status-accurate heading, non-publication & freshness notice
      - operational choice SEPARATE from factual resolution (complete if caller-supplied!)
      - precise open question (complete if caller-supplied!)
      - authority requirement status and references (including disputed authority!)
      - EVERY competing side's strongest inspectable claim reference
      - shared sources, intermediate warnings, AND single-side source caveats
      - dynamic backtick escaping on EVERY externally supplied path/text/reference
      - omission/truncation counts (never inventing consensus)
    """
    fr = packet["factual_resolution"]
    op = packet["operational_choice"]
    auth = packet["authority"]
    tgt = packet["target"]
    cov = packet["coverage"]
    sides = fr["sides"]
    shared = fr["shared_sources"]
    caveats = fr["source_caveats"]
    withdrawn = fr["withdrawn"]

    compact = stage >= 3
    minimal = stage >= 5
    qcap = quote_cap
    if stage == 3 and qcap is None:
        qcap = 160
    elif stage == 4 and qcap is None:
        qcap = 72
    elif stage >= 5:
        qcap = 0

    omitted_reps = 0
    quotes_trimmed = 0
    lines = []

    heading_title = STATUS_HEADINGS.get(fr["status"], fr["status"])
    target_ref = md_code(f"{tgt['vault']}:{tgt['note']}")
    caller_ref = md_code(" > ".join(packet["access"]["caller"]))

    if minimal:
        lines.append(f"# Dispute Packet ({tgt['as_of']}) — {heading_title}")
        lines.append(
            f"Target: {target_ref} {md_code(tgt['checksum'][:19])} | "
            f"Local only (unpublished); run `check` before reuse | "
            f"Coverage: `{cov['status']}`"
        )
    else:
        lines.append(f"# Human Review Packet: {heading_title} ({tgt['as_of']})")
        lines.append("")
        lines.append(
            f"> **Local review packet only (not published).** Target: {target_ref} "
            f"(revision {md_code(tgt['checksum'])}). Caller: {caller_ref}. "
            f"Coverage: `{cov['status']}`. Hidden vaults are omitted without count and never imply "
            f"consensus. Run `dispute_packet.py check` before reuse."
        )
        lines.append("")

    # 1. Operational choice (explicitly separate from factual resolution; never truncate caller-supplied choice!)
    lines.append("## Operational Choice (Separate from Factual)" if minimal else "## Requested Operational Choice (Separate from Factual Resolution)")
    if op["requested"]:
        req_text = op["requested"]
        if op["origin"] == "recorded_action":
            if minimal:
                req_text, cut = truncate_text(req_text, 72)
                quotes_trimmed += int(cut)
            elif qcap and qcap > 0:
                req_text, cut = truncate_text(req_text, max(qcap, 60))
                quotes_trimmed += int(cut)
            act0 = op["related_actions"][0]
            lines.append(f"- Choice (`{op['origin']}` {_obs_md_ref(act0)}): {md_code(req_text)}")
        else:
            # Caller-supplied choice has no backing note line: preserve verbatim!
            lines.append(f"- Choice (`{op['origin']}`): {md_code(req_text)}")
    else:
        lines.append(f"- Choice (`{op['origin']}`): none specified")
    if op["options"]:
        lines.append("- Options: " + "; ".join(md_code(o) for o in op["options"]))
    if op["related_actions"]:
        if not compact:
            for act in op["related_actions"]:
                atxt = act["text"]
                if qcap and qcap > 0:
                    atxt, cut = truncate_text(atxt, qcap)
                    quotes_trimmed += int(cut)
                dtag = " [disputed]" if act.get("disputed") else ""
                lines.append(f"- Recorded action {_obs_md_ref(act)}{dtag}: {md_code(atxt)}")
        else:
            extra_acts = op["related_actions"][1:] if op["origin"] == "recorded_action" else op["related_actions"]
            if extra_acts:
                refs = ", ".join(_obs_md_ref(a) for a in extra_acts)
                lines.append(f"- Recorded action(s): {refs}")
                quotes_trimmed += len(extra_acts)
    if not minimal:
        lines.append("- Note: Operational choice does not settle the factual disagreement.")
    lines.append("")

    # 2. Authority requirements
    lines.append("## Authority" if minimal else "## Authority Requirements")
    lines.append(f"- Status: `{auth['status']}`")
    if auth["requirements"]:
        for req in auth["requirements"]:
            ref = _obs_md_ref(req)
            dtag = " [disputed]" if req.get("disputed") else ""
            if minimal:
                lines.append(f"- {ref} ({req['provenance'] or 'no-provenance'}){dtag}")
                quotes_trimmed += 1
            else:
                rtxt = req["text"]
                if qcap and qcap > 0:
                    rtxt, cut = truncate_text(rtxt, max(qcap, 80))
                    quotes_trimmed += int(cut)
                lines.append(f"- {ref} ({req['provenance'] or 'no-provenance'}){dtag}: {md_code(rtxt)}")
    else:
        lines.append("- Not recorded in visible notes; do not assume authority to settle.")
    lines.append("")

    # 3. Factual resolution & precise open question (never truncate caller-supplied question!)
    lines.append("## Factual Resolution (Separate)" if minimal else "## Factual Resolution (Separate from Operational Choice)")
    lines.append(f"- Status: `{fr['status']}`" if minimal else f"- Dispute status: `{fr['status']}`")
    oq = fr["open_question"]
    oq_text = oq["text"]
    if oq["origin"] != "caller_supplied":
        if minimal:
            oq_text, cut = truncate_text(oq_text, 72)
            quotes_trimmed += int(cut)
        elif qcap and qcap > 0:
            oq_text, cut = truncate_text(oq_text, max(qcap, 80))
            quotes_trimmed += int(cut)
    q_ref = ""
    if oq.get("source_line"):
        q_ref = " " + _obs_md_ref(oq["source_line"])
    lines.append(
        (f"- Question (`{oq['origin']}`{q_ref}): {md_code(oq_text)}")
        if minimal else (f"- Open question (`{oq['origin']}`{q_ref}): {md_code(oq_text)}")
    )
    if not compact and oq.get("recorded_questions"):
        for rq in oq["recorded_questions"]:
            lines.append(f"  - Recorded {_obs_md_ref(rq)} ({rq['provenance'] or 'no-provenance'})")
    lines.append("")

    # 4. Competing sides (fair across sides; never drop a side for repetitions of another)
    lines.append("## Competing Sides")
    if not sides:
        lines.append("- No active competing claims found on this date in visible records.")
    for side in sides:
        rep = side["representative"]
        reps = side["repetitions"]
        extra_note = " | replaces-objection" if side.get("replaces_objection") else ""
        endorse_note = f", {side['endorsement_count']} endorsement(s)" if side["endorsement_count"] else ""
        if minimal:
            actor_md = md_code(rep["author"].get("actor", "unknown"))
            lines.append(
                f"- **{side['label']}** ({side['claim_count']}c/{side['distinct_visible_origins']}orig): "
                f"{md_code(rep['short_ref'])} {rep['provenance'] or 'none'} "
                f"{rep['author'].get('kind', 'unknown')} {actor_md} "
                f"ev:{rep['evidence_status']}"
                + (f" (+{len(reps)} reps omitted)" if reps else "")
            )
            quotes_trimmed += 1
            if reps:
                omitted_reps += len(reps)
            continue
        lines.append(
            f"### {side['label']} ({side['claim_count']} claim{'s' if side['claim_count'] != 1 else ''}, "
            f"{side['distinct_visible_origins']} distinct visible origin"
            f"{'s' if side['distinct_visible_origins'] != 1 else ''}"
            f"{endorse_note}"
            f"{extra_note})"
        )
        if qcap == 0 or (qcap is not None and len(rep["text"]) > qcap):
            quotes_trimmed += 1
        lines.append(_claim_md_line(rep, max_quote=qcap, include_sources=True))
        if rep.get("endorsements"):
            erefs = ", ".join(f"{_obs_md_ref(e)} ({e['provenance'] or 'none'})" for e in rep["endorsements"])
            lines.append(f"- Endorsed by: {erefs}")
        if reps:
            if stage == 0:
                lines.append(f"- Repeated occurrences ({len(reps)} additional):")
                for r in reps:
                    lines.append("  " + _claim_md_line(r, max_quote=qcap, include_sources=True))
            elif stage in (1, 2):
                refs = ", ".join(md_code(r["short_ref"]) for r in reps)
                lines.append(f"- +{len(reps)} repeated claim(s) collapsed: {refs}")
                omitted_reps += len(reps)
            else:
                lines.append(f"- +{len(reps)} repeated claim(s) omitted for budget (same core claim)")
                omitted_reps += len(reps)
        if side["origins"]:
            orig_strs = []
            for o in side["origins"]:
                if o["kind"] == "note":
                    orig_strs.append(md_code(f"{o['vault']}:{o['note']}"))
                else:
                    orig_strs.append(f"{md_code(o.get('anchor') or o['repo'])} (drift:{o.get('drift')})")
            lines.append("- Origins: " + ", ".join(orig_strs))
    lines.append("")

    # 5. Shared sources AND single-side source caveats (preserved even in minimal tier!)
    if shared or caveats:
        lines.append("## Shared Sources & Caveats" if minimal else "## Shared Sources and Source Caveats")
        for ss in shared:
            label = md_code(f"{ss['vault']}:{ss['note']}") if ss["kind"] == "note" else md_code(ss.get("anchor") or ss["repo"])
            dep_tag = " [intermediate]" if ss.get("dependency_kind") == "intermediate_report" else ""
            flag = " **CHALLENGED/FLAWED**" if ss["flaw_flagged"] else ""
            lines.append(f"- Shared by {', '.join(ss['cited_by_sides'])}: {label}{dep_tag}{flag}")
            for ch in ss["challenges"]:
                cref = _obs_md_ref(ch)
                if minimal:
                    lines.append(f"  - Flaw {cref} ({ch['category']})")
                    quotes_trimmed += 1
                else:
                    ctxt = ch["text"]
                    if qcap and qcap > 0:
                        ctxt, cut = truncate_text(ctxt, max(qcap, 72))
                        quotes_trimmed += int(cut)
                    lines.append(f"  - Challenge {cref} ({ch['category']}, {ch['provenance'] or 'no-provenance'}): {md_code(ctxt)}")
        for sc in caveats:
            src = sc["source"]
            slabel = md_code(f"{src['vault']}:{src['note']}") if src["kind"] == "note" else md_code(src.get("anchor") or src["repo"])
            for ch in sc["challenges"]:
                cref = _obs_md_ref(ch)
                if minimal:
                    lines.append(f"- Caveat on {slabel} at {cref} ({ch['category']})")
                    quotes_trimmed += 1
                else:
                    ctxt = ch["text"]
                    if qcap and qcap > 0:
                        ctxt, cut = truncate_text(ctxt, max(qcap, 72))
                        quotes_trimmed += int(cut)
                    lines.append(f"- Caveat on {slabel} at {cref} ({ch['category']}): {md_code(ctxt)}")
        lines.append("")

    # 6. Withdrawn / superseded claims
    if withdrawn:
        lines.append("## Withdrawn" if minimal else "## Withdrawn or Superseded Claims")
        for w in withdrawn:
            wref = _obs_md_ref(w)
            extra = f"ended {w['ended_on']}" if w.get("ended_on") else (
                "superseded by " + ", ".join(md_code(f"#^{b['line_id']}") for b in w.get("superseded_by") or [])
                if w.get("superseded_by") else w["reason"]
            )
            if compact:
                lines.append(f"- {wref} ({extra})")
                quotes_trimmed += 1
            else:
                wtxt = w["text"]
                if qcap and qcap > 0:
                    wtxt, cut = truncate_text(wtxt, qcap)
                    quotes_trimmed += int(cut)
                lines.append(f"- {wref} ({extra}): {md_code(wtxt)}")
        lines.append("")

    # 7. Coverage, missing data, inspection & freshness footer
    lines.append("## Freshness & Omissions" if minimal else "## Coverage, Inspection, and Freshness")
    if cov["gaps"]:
        lines.append("- Gaps: " + ", ".join(md_code(g["code"]) for g in cov["gaps"]))
    if cov["missing_or_inaccessible_sources"]:
        if minimal:
            lines.append(f"- Missing/inaccessible sources: {len(cov['missing_or_inaccessible_sources'])}")
        else:
            ms = ", ".join(
                f"{md_code(m['target'])} (cited by {md_code(m['cited_by'])})"
                for m in cov["missing_or_inaccessible_sources"]
            )
            lines.append(f"- Missing/inaccessible sources (distinct from negative result): {ms}")
    if cov["no_evidence_claims"]:
        lines.append("- Claims with no recorded evidence: " + ", ".join(md_code(c) for c in cov["no_evidence_claims"]))
    if cov["unresolved_pointers"]:
        lines.append(f"- Unresolved pointers: {len(cov['unresolved_pointers'])}")
    lines.append(
        f"- Excluded: upcoming={packet['excluded']['upcoming']}, "
        f"unsafe_line_break={packet['excluded']['unsafe_line_break']}; "
        f"Omitted: reps={omitted_reps}, quotes={quotes_trimmed}, "
        f"truncated={'true' if (stage > 0 and (omitted_reps or quotes_trimmed or compact)) else 'false'}"
    )
    if not minimal:
        lines.append(
            "- Inspect any visible claim: "
            "`exograph call --root <root> --as <caller> read "
            "'{\"vault\":\"<v>\",\"note\":\"<n>\",\"lines\":[<L>,<L>],\"verbosity\":\"detailed\"}'` "
            "or `python3 examples/why/why.py --root <root> --as <caller> --vault <v> --note <n> --line-id <id>`"
        )
        lines.append("- Tracked note revisions:")
        for n in packet["freshness"]["notes"]:
            lines.append(f"  - {md_code(n['vault'] + ':' + n['note'])} ({n['kind']}) {md_code(n['checksum'])}")
    else:
        lines.append(f"- Tracked notes: {len(packet['freshness']['notes'])} (run `check` before reuse)")

    md_text = "\n".join(lines).rstrip() + "\n"
    meta = {
        "stage": stage,
        "repetitions_collapsed": omitted_reps,
        "quotes_trimmed": quotes_trimmed,
        "truncated": bool(omitted_reps or quotes_trimmed or stage >= 3),
    }
    return md_text, meta


def fit_markdown(packet, md_budget):
    """Render Markdown strictly within `md_budget` UTF-8 bytes or raise BudgetError."""
    if not MIN_BUDGET <= md_budget <= MAX_BUDGET:
        raise PacketError(f"Markdown budget must be between {MIN_BUDGET} and {MAX_BUDGET} bytes")
    attempts = [
        (0, None),
        (1, None),
        (2, 200),
        (3, 140),
        (4, 64),
        (4, 32),
        (5, 0),
    ]
    smallest = None
    for stage, qcap in attempts:
        md_text, meta = render_markdown_stage(packet, stage, qcap)
        size = len(md_text.encode("utf-8"))
        smallest = size if smallest is None else min(smallest, size)
        if size <= md_budget:
            return md_text, size, meta
    raise BudgetError(
        f"Markdown budget of {md_budget} bytes is too small; minimal safe packet requires {smallest} bytes."
    )


def _compact_claim_for_json(claim, level):
    """Progressively compact one claim dict while preserving inspectable location fields."""
    c = copy.deepcopy(claim)
    if level >= 1:
        c.pop("resolved_direct_targets", None)
        c.pop("lineage_gaps", None)
        c.pop("pointers", None)
    if level >= 2:
        max_len = 120 if level == 2 else (48 if level == 3 else 0)
        if max_len == 0:
            c.pop("text", None)
            c["text_omitted_for_budget"] = True
        else:
            c["text"], trimmed = truncate_text(c["text"], max_len)
            if trimmed:
                c["text_truncated"] = True
        c["sources"] = [
            {"target": s["target"], "resolved": s["resolved"], **({"at": s["at"]} if s.get("at") else {})}
            for s in c.get("sources") or []
        ]
        c["author"] = {"actor": c["author"]["actor"], "kind": c["author"]["kind"]}
    if level >= 4:
        ref = {
            "vault": claim["vault"],
            "note": claim["note"],
            "line": claim["line"],
            "line_id": claim["line_id"],
            "provenance": claim["provenance"],
            "author": {"actor": claim["author"]["actor"], "kind": claim["author"]["kind"]},
            "evidence_status": claim["evidence_status"],
            "text_omitted_for_budget": True,
        }
        if level == 4:
            ref["checksum"] = claim["checksum"]
        if claim.get("endorsements"):
            ref["endorsements"] = [
                {"vault": e["vault"], "note": e["note"], "line": e["line"], "line_id": e["line_id"], "provenance": e["provenance"]}
                for e in claim["endorsements"]
            ]
        return ref
    return c


def _scope_digest(access):
    # Detect accidental edits across callers. Only a separately kept pair
    # digest can bind this metadata to the packet someone actually approved.
    scope = [access["caller"], access["visible_vaults"]]
    return sha256_digest(json.dumps(scope, separators=(",", ":")).encode("utf-8"))


def fit_json(packet, md_digest, md_bytes, md_budget, md_meta, json_budget):
    """Serialize JSON strictly within `json_budget` UTF-8 bytes or raise BudgetError.

    NEVER drops caller-supplied questions/choices, single-side source caveats,
    freshness note checksums, freshness active_claims, or code_anchors!
    """
    if not MIN_BUDGET <= json_budget <= MAX_BUDGET:
        raise PacketError(f"JSON budget must be between {MIN_BUDGET} and {MAX_BUDGET} bytes")

    def build_candidate(level, compact_fmt):
        p = copy.deepcopy(packet)
        p["freshness"]["markdown_digest"] = md_digest
        p["freshness"]["scope_digest"] = _scope_digest(p["access"])
        p["budget"] = {
            "markdown_limit_bytes": md_budget,
            "markdown_used_bytes": md_bytes,
            "json_limit_bytes": json_budget,
        }
        omitted_reps = 0
        quotes_trimmed = 0
        details_trimmed = level > 0

        if level >= 1:
            for side in p["factual_resolution"]["sides"]:
                if side["repetitions"]:
                    if level == 1:
                        side["repetitions"] = [
                            {
                                "vault": r["vault"],
                                "note": r["note"],
                                "line": r["line"],
                                "line_id": r["line_id"],
                                "checksum": r["checksum"],
                                "provenance": r["provenance"],
                                "author": {"actor": r["author"]["actor"], "kind": r["author"]["kind"]},
                            }
                            for r in side["repetitions"]
                        ]
                    else:
                        omitted_reps += len(side["repetitions"])
                        side["repetitions"] = []
                side["representative"] = _compact_claim_for_json(side["representative"], level)
                if side["representative"].get("text_truncated") or side["representative"].get("text_omitted_for_budget"):
                    quotes_trimmed += 1
                if level >= 3:
                    side.pop("origins", None)
                    side.pop("authors", None)
                    side.pop("no_evidence_claims", None)
                    side.pop("unresolved_pointers", None)
                    side.pop("unverified_replacement_claims", None)

            for ss in p["factual_resolution"]["shared_sources"]:
                if level >= 2:
                    for ch in ss["challenges"]:
                        if level >= 4:
                            ch.pop("text", None)
                            ch.pop("sources", None)
                            ch.pop("anchors", None)
                            ch["text_omitted_for_budget"] = True
                            quotes_trimmed += 1
                        else:
                            ch["text"], cut = truncate_text(ch["text"], 96 if level == 2 else 48)
                            quotes_trimmed += int(cut)
                            ch["author"] = {"actor": ch["author"]["actor"], "kind": ch["author"]["kind"]}

            # Compact single-side source_caveats without ever dropping them!
            if level >= 2 and p["factual_resolution"]["source_caveats"]:
                compacted_caveats = []
                for sc in p["factual_resolution"]["source_caveats"]:
                    compacted_caveats.append({
                        "source": {k: v for k, v in sc["source"].items() if k in ("kind", "vault", "note", "repo", "path", "anchor")},
                        "cited_by_sides": sc["cited_by_sides"],
                        "challenges": [
                            {
                                "vault": ch["vault"],
                                "note": ch["note"],
                                "line": ch["line"],
                                "line_id": ch["line_id"],
                                "category": ch["category"],
                                "provenance": ch["provenance"],
                                **({} if level >= 4 else {"text": truncate_text(ch["text"], 96 if level == 2 else 48)[0]}),
                            }
                            for ch in sc["challenges"]
                        ],
                    })
                p["factual_resolution"]["source_caveats"] = compacted_caveats

            if level >= 2:
                p["factual_resolution"]["withdrawn"] = [
                    {
                        "vault": w["vault"],
                        "note": w["note"],
                        "line": w["line"],
                        "line_id": w["line_id"],
                        "reason": w["reason"],
                        **({"ended_on": w["ended_on"]} if w.get("ended_on") else {}),
                        **({"superseded_by": [b["line_id"] for b in w["superseded_by"]]} if w.get("superseded_by") else {}),
                    }
                    for w in p["factual_resolution"]["withdrawn"]
                ]
                p["factual_resolution"]["open_question"].pop("recorded_questions", None)
                p["operational_choice"]["related_actions"] = [
                    {
                        "vault": a["vault"],
                        "note": a["note"],
                        "line": a["line"],
                        "line_id": a["line_id"],
                        **({"disputed": True} if a.get("disputed") else {}),
                    }
                    for a in p["operational_choice"]["related_actions"]
                ]
                p["authority"]["requirements"] = [
                    {
                        "vault": a["vault"],
                        "note": a["note"],
                        "line": a["line"],
                        "line_id": a["line_id"],
                        "provenance": a["provenance"],
                        **({"disputed": True} if a.get("disputed") else {}),
                        **({} if level >= 4 else {"text": truncate_text(a["text"], 96 if level == 2 else 48)[0]}),
                    }
                    for a in p["authority"]["requirements"]
                ]
            if level >= 3:
                # Preserve status-accurate compact safety notices even at the tightest JSON tier (Findings #14 & #16).
                p["access"]["boundary_notice"] = "Hidden vaults omitted; never implies consensus."
                p["publication"]["notice"] = "Local only; unpublished. Run check before reuse."
                p["factual_resolution"]["notice"] = COMPACT_STATUS_NOTICES.get(
                    p["dispute_status"], COMPACT_STATUS_NOTICES["unresolved"]
                )
                p["operational_choice"]["separation_notice"] = "Operational choice does not settle fact."
                auth_st = p["authority"]["status"]
                if auth_st == "not_recorded":
                    p["authority"]["notice"] = "Authority not recorded; do not assume authority to settle."
                elif auth_st == "disputed":
                    p["authority"]["notice"] = "Authority rule is disputed; resolve before settling."
                elif auth_st == "recorded_unconfirmed":
                    p["authority"]["notice"] = "Unconfirmed authority rule; verify who may settle."
                else:
                    p["authority"]["notice"] = "Follow recorded authority rules before settling."
            if level >= 4:
                # Only trim recorded/derived question/choice text; NEVER truncate caller-supplied text!
                oq = p["factual_resolution"]["open_question"]
                if oq["origin"] != "caller_supplied":
                    oq["text"], cut = truncate_text(oq["text"], 80)
                    quotes_trimmed += int(cut)
                if p["operational_choice"].get("requested") and p["operational_choice"]["origin"] != "caller_supplied":
                    p["operational_choice"]["requested"], cut = truncate_text(
                        p["operational_choice"]["requested"], 80
                    )
                    quotes_trimmed += int(cut)
            if level >= 5:
                for claim in p["freshness"]["active_claims"]:
                    if claim["valid_to"] is None:
                        claim.pop("valid_to")
                for side in p["factual_resolution"]["sides"]:
                    for drop_k in ("label", "endorsement_count", "replaces_objection", "repetitions"):
                        side.pop(drop_k, None)
                    if not side.get("missing_sources"):
                        side.pop("missing_sources", None)
                for k in ("gaps", "missing_or_inaccessible_sources", "no_evidence_claims",
                          "unresolved_pointers", "unverified_replacements"):
                    if not p["coverage"].get(k):
                        p["coverage"].pop(k, None)
                if not p["factual_resolution"].get("source_caveats"):
                    p["factual_resolution"].pop("source_caveats", None)
                if not p["factual_resolution"].get("withdrawn"):
                    p["factual_resolution"].pop("withdrawn", None)
                if not p["operational_choice"].get("options"):
                    p["operational_choice"].pop("options", None)
                if not p["operational_choice"].get("related_actions"):
                    p["operational_choice"].pop("related_actions", None)
                if not p["freshness"].get("code_anchors"):
                    p["freshness"].pop("code_anchors", None)

        p["omitted"] = {
            "repetitions_collapsed": omitted_reps,
            "claims_dropped_for_budget": 0,
            "quotes_trimmed": quotes_trimmed,
            "details_trimmed": details_trimmed,
        }
        p["truncated"] = bool(
            omitted_reps or quotes_trimmed or details_trimmed or md_meta["truncated"]
        )
        if compact_fmt:
            text = json.dumps(p, sort_keys=True, separators=(",", ":")) + "\n"
        else:
            text = json.dumps(p, sort_keys=True, indent=2) + "\n"
        return p, text

    plan = [
        (0, False),
        (0, True),
        (1, True),
        (2, True),
        (3, True),
        (4, True),
        (5, True),
    ]
    smallest = None
    for level, compact_fmt in plan:
        obj, text = build_candidate(level, compact_fmt)
        size = len(text.encode("utf-8"))
        smallest = size if smallest is None else min(smallest, size)
        if size <= json_budget:
            return obj, text, size
    raise BudgetError(
        f"JSON budget of {json_budget} bytes is too small; minimal safe packet requires {smallest} bytes."
    )


def build_bounded_packet(
    client,
    note_arg,
    vault=None,
    line_id=None,
    day=None,
    question=None,
    choice=None,
    options=None,
    md_budget=DEFAULT_MD_BUDGET,
    json_budget=DEFAULT_JSON_BUDGET,
):
    """Build both bounded Markdown and bounded JSON packets with linked digests."""
    raw_packet = build_packet_data(
        client,
        note_arg,
        vault=vault,
        line_id=line_id,
        day=day,
        question=question,
        choice=choice,
        options=options,
    )
    md_text, md_bytes, md_meta = fit_markdown(raw_packet, md_budget)
    md_digest = sha256_digest(md_text.encode("utf-8"))
    json_obj, json_text, json_bytes = fit_json(
        raw_packet, md_digest, md_bytes, md_budget, md_meta, json_budget
    )
    pair_digest = sha256_digest(json_text.encode("utf-8"))
    return {
        "markdown": md_text,
        "markdown_bytes": md_bytes,
        "markdown_digest": md_digest,
        "json_obj": json_obj,
        "json_text": json_text,
        "json_bytes": json_bytes,
        "pair_digest": pair_digest,
    }


def _valid_calendar_day(value):
    if not isinstance(value, str) or not DAY_RE.fullmatch(value):
        return False
    try:
        datetime.date.fromisoformat(value)
        return True
    except ValueError:
        return False


def _unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON key")
    return result


def _reject_number(value):
    raise ValueError("packet numbers must be integers")


def _check_tree(value, depth=0):
    if depth > 64:
        raise ValueError("excessive JSON nesting")
    if isinstance(value, str):
        value.encode("utf-8")
    elif isinstance(value, (list, dict)):
        for item in (value.values() if isinstance(value, dict) else value):
            _check_tree(item, depth + 1)


def validate_saved_packet(packet_path, markdown_path=None, approved_digest=None):
    """Strictly validate every consumed field and mandatory section of a saved packet."""
    try:
        raw = read_regular_file(packet_path, MAX_PACKET_FILE_BYTES)
    except (OSError, ValueError):
        return None, "packet_invalid_or_unreadable"

    if approved_digest is not None:
        if not valid_sha256(approved_digest) or sha256_digest(raw) != approved_digest:
            return None, "approved_digest_mismatch"

    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object,
                          parse_constant=_reject_number, parse_float=_reject_number)
        _check_tree(data)
    except (ValueError, RecursionError):
        return None, "packet_invalid_or_unreadable"

    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != PACKET_VERSION:
        return None, "unsupported_packet_version"

    # Mandatory top-level sections
    required_dicts = ("publication", "target", "inputs", "access", "coverage",
                      "factual_resolution", "operational_choice", "authority",
                      "excluded", "omitted", "freshness", "budget")
    for sec in required_dicts:
        if not isinstance(data.get(sec), dict):
            return None, f"missing_or_invalid_{sec}"
    if not isinstance(data.get("dispute_status"), str) or type(data.get("truncated")) is not bool:
        return None, "invalid_top_level_fields"

    pub = data["publication"]
    if (
        type(pub.get("published")) is not bool
        or not isinstance(pub.get("mode"), str)
        or not isinstance(pub.get("notice"), str)
        or not pub["notice"]
    ):
        return None, "invalid_publication"

    acc = data["access"]
    if (
        not isinstance(acc.get("caller"), list)
        or not acc["caller"]
        or any(not isinstance(c, str) or not c or any(ch in LINE_BREAKS for ch in c) for c in acc["caller"])
        or not isinstance(acc.get("visible_vaults"), list)
        or any(not valid_vault(v) for v in acc["visible_vaults"])
        or not isinstance(acc.get("identity_trust"), str)
        or not acc["identity_trust"]
        or not isinstance(acc.get("boundary_notice"), str)
        or not acc["boundary_notice"]
        or data["freshness"].get("scope_digest") != _scope_digest(acc)
    ):
        return None, "invalid_access"

    cov = data["coverage"]
    if cov.get("status") not in ("complete", "incomplete"):
        return None, "invalid_coverage"

    tgt = data["target"]
    if (
        not valid_vault(tgt.get("vault"))
        or not valid_note_path(tgt.get("note"))
        or not valid_sha256(tgt.get("checksum"))
        or (tgt.get("line_id") is not None and not valid_line_id(tgt.get("line_id")))
        or not _valid_calendar_day(tgt.get("as_of"))
    ):
        return None, "invalid_target"

    inp = data["inputs"]
    if (
        (inp.get("question") is not None and not isinstance(inp["question"], str))
        or (inp.get("choice") is not None and not isinstance(inp["choice"], str))
        or not isinstance(inp.get("options"), list)
        or any(not isinstance(o, str) for o in inp["options"])
    ):
        return None, "invalid_inputs"

    bgt = data["budget"]
    if (
        type(bgt.get("markdown_limit_bytes")) is not int
        or type(bgt.get("json_limit_bytes")) is not int
        or type(bgt.get("markdown_used_bytes")) is not int
        or not (MIN_BUDGET <= bgt["markdown_limit_bytes"] <= MAX_BUDGET)
        or not (MIN_BUDGET <= bgt["json_limit_bytes"] <= MAX_BUDGET)
        or not (0 < bgt["markdown_used_bytes"] <= bgt["markdown_limit_bytes"])
    ):
        return None, "invalid_budget"

    fr = data["factual_resolution"]
    oq = fr.get("open_question")
    if (
        not isinstance(fr.get("status"), str)
        or not isinstance(fr.get("notice"), str)
        or not fr["notice"]
        or not isinstance(oq, dict)
        or not isinstance(oq.get("text"), str)
        or not isinstance(oq.get("origin"), str)
        or not isinstance(fr.get("sides"), list)
        or not isinstance(fr.get("shared_sources"), list)
    ):
        return None, "invalid_factual_resolution"

    op = data["operational_choice"]
    if (
        not isinstance(op.get("origin"), str)
        or not isinstance(op.get("separation_notice"), str)
        or not op["separation_notice"]
    ):
        return None, "invalid_operational_choice"

    auth = data["authority"]
    if (
        not isinstance(auth.get("status"), str)
        or not isinstance(auth.get("requirements"), list)
        or not isinstance(auth.get("notice"), str)
        or not auth["notice"]
    ):
        return None, "invalid_authority"

    exc = data["excluded"]
    if (
        type(exc.get("upcoming")) is not int or exc["upcoming"] < 0
        or type(exc.get("unsafe_line_break")) is not int or exc["unsafe_line_break"] < 0
    ):
        return None, "invalid_excluded"

    om = data["omitted"]
    if (
        type(om.get("repetitions_collapsed")) is not int or om["repetitions_collapsed"] < 0
        or type(om.get("claims_dropped_for_budget")) is not int or om["claims_dropped_for_budget"] < 0
        or type(om.get("quotes_trimmed")) is not int or om["quotes_trimmed"] < 0
        or type(om.get("details_trimmed")) is not bool
    ):
        return None, "invalid_omitted"

    fresh = data["freshness"]
    gen_on = fresh.get("generated_on")
    if not _valid_calendar_day(gen_on) or gen_on != tgt["as_of"]:
        return None, "invalid_generated_on"
    md_digest = fresh.get("markdown_digest")
    if not valid_sha256(md_digest):
        return None, "invalid_markdown_digest"
    notes = fresh.get("notes")
    if not isinstance(notes, list) or not notes:
        return None, "missing_tracked_notes"
    for n in notes:
        if (
            not isinstance(n, dict)
            or not valid_vault(n.get("vault"))
            or not valid_note_path(n.get("note"))
            or n.get("kind") not in ("derived", "source")
            or not valid_sha256(n.get("checksum"))
        ):
            return None, "invalid_note_entry"
    active_claims = fresh.get("active_claims")
    if not isinstance(active_claims, list):
        return None, "invalid_active_claims"
    for ac in active_claims:
        if (
            not isinstance(ac, dict)
            or not valid_vault(ac.get("vault"))
            or not valid_note_path(ac.get("note"))
            or type(ac.get("line")) is not int
            or ac["line"] <= 0
            or not valid_line_id(ac.get("line_id"))
        ):
            return None, "invalid_active_claim_entry"
    context_records = fresh.get("context_records")
    if not isinstance(context_records, list):
        return None, "invalid_context_records"
    for cr in context_records:
        if (
            not isinstance(cr, dict)
            or not valid_vault(cr.get("vault"))
            or not valid_note_path(cr.get("note"))
            or type(cr.get("line")) is not int
            or cr["line"] <= 0
            or not valid_line_id(cr.get("line_id"))
            or not isinstance(cr.get("category"), str)
        ):
            return None, "invalid_context_record_entry"
    code_anchors = fresh.get("code_anchors")
    if code_anchors is not None:
        if not isinstance(code_anchors, list):
            return None, "invalid_code_anchors"
        for ca in code_anchors:
            if (
                not isinstance(ca, dict)
                or not isinstance(ca.get("anchor"), str)
                or not ca["anchor"]
                or not isinstance(ca.get("drift"), str)
            ):
                return None, "invalid_code_anchor_entry"

    if markdown_path is not None:
        try:
            md_raw = read_regular_file(markdown_path, MAX_BUDGET)
        except (OSError, ValueError):
            return None, "markdown_unreadable"
        if sha256_digest(md_raw) != md_digest:
            return None, "markdown_digest_mismatch"

    return data, None


def _substantive_view(packet_obj):
    """Compare canonical JSON so true and 1 remain distinct."""
    view = copy.deepcopy(packet_obj)
    if isinstance(view.get("target"), dict):
        view["target"].pop("as_of", None)
    if isinstance(view.get("freshness"), dict):
        view["freshness"].pop("generated_on", None)
        view["freshness"].pop("markdown_digest", None)
    return json.dumps(view, sort_keys=True)


def _render_packet_with_access(raw_packet, saved_access, md_budget, json_budget):
    """Render raw Exograph data using saved caller/vaults strictly to match compaction & MD rendering."""
    raw_copy = copy.deepcopy(raw_packet)
    raw_copy["access"] = {
        "caller": list(saved_access["caller"]),
        "identity_trust": raw_packet["access"]["identity_trust"],
        "visible_vaults": list(saved_access["visible_vaults"]),
        "boundary_notice": raw_packet["access"]["boundary_notice"],
    }
    md_text, md_bytes, md_meta = fit_markdown(raw_copy, md_budget)
    md_digest = sha256_digest(md_text.encode("utf-8"))
    json_obj, json_text, json_bytes = fit_json(
        raw_copy, md_digest, md_bytes, md_budget, md_meta, json_budget
    )
    return {
        "markdown": md_text,
        "markdown_bytes": md_bytes,
        "markdown_digest": md_digest,
        "json_obj": json_obj,
        "json_text": json_text,
        "json_bytes": json_bytes,
    }


def _diff_packets(saved, rebuilt):
    """Produce structured, human-readable change records comparing saved vs rebuilt packets."""
    changes = []
    s_notes = {(n["vault"], n["note"]): n for n in saved["freshness"]["notes"]}
    r_notes = {(n["vault"], n["note"]): n for n in rebuilt["freshness"]["notes"]}
    for key in sorted(set(s_notes) | set(r_notes)):
        sn = s_notes.get(key)
        rn = r_notes.get(key)
        if sn is None:
            changes.append({"kind": "new_linked_note", "vault": key[0], "note": key[1], "checksum": rn["checksum"]})
        elif rn is None:
            changes.append({"kind": "note_no_longer_linked", "vault": key[0], "note": key[1]})
        elif sn["checksum"] != rn["checksum"]:
            changes.append({
                "kind": "source_changed" if sn["kind"] == "source" else "note_checksum_changed",
                "vault": key[0], "note": key[1], "before": sn["checksum"], "after": rn["checksum"],
            })

    s_anchors = {a["anchor"]: a for a in saved["freshness"].get("code_anchors") or []}
    r_anchors = {a["anchor"]: a for a in rebuilt["freshness"].get("code_anchors") or []}
    for anc in sorted(set(s_anchors) | set(r_anchors)):
        sa, ra = s_anchors.get(anc), r_anchors.get(anc)
        if sa != ra:
            changes.append({
                "kind": "anchor_drifted",
                "anchor": anc,
                "before": sa.get("drift") if sa else None,
                "after": ra.get("drift") if ra else None,
            })

    s_claims = {(c["vault"], c["note"], c["line_id"]): c for c in saved["freshness"]["active_claims"]}
    r_claims = {(c["vault"], c["note"], c["line_id"]): c for c in rebuilt["freshness"]["active_claims"]}
    r_withdrawn = {
        (w["vault"], w["note"], w["line_id"]): w
        for w in rebuilt["factual_resolution"].get("withdrawn") or []
    }
    for ck in sorted(set(s_claims) | set(r_claims)):
        sc, rc = s_claims.get(ck), r_claims.get(ck)
        if sc is not None and rc is None:
            w = r_withdrawn.get(ck)
            if w and w.get("reason") == "ended":
                changes.append({"kind": "claim_ended", "vault": ck[0], "note": ck[1], "line_id": ck[2], "ended_on": w.get("ended_on")})
            elif w and w.get("reason") == "superseded":
                changes.append({"kind": "claim_superseded", "vault": ck[0], "note": ck[1], "line_id": ck[2]})
            else:
                changes.append({"kind": "claim_removed", "vault": ck[0], "note": ck[1], "line_id": ck[2]})
        elif sc is None and rc is not None:
            changes.append({"kind": "claim_added", "vault": ck[0], "note": ck[1], "line_id": ck[2]})
        elif sc.get("state") != rc.get("state"):
            changes.append({"kind": "claim_state_changed", "vault": ck[0], "note": ck[1], "line_id": ck[2],
                            "before": sc.get("state"), "after": rc.get("state")})
        elif sc.get("endorsements") != rc.get("endorsements"):
            changes.append({"kind": "endorsements_changed", "vault": ck[0], "note": ck[1], "line_id": ck[2]})

    s_ctx = {
        (c["vault"], c["note"], c["line"], c["line_id"]): c
        for c in saved["freshness"].get("context_records") or []
    }
    r_ctx = {
        (c["vault"], c["note"], c["line"], c["line_id"]): c
        for c in rebuilt["freshness"].get("context_records") or []
    }
    for ck in sorted(set(s_ctx) | set(r_ctx)):
        if ck in s_ctx and ck not in r_ctx:
            changes.append({
                "kind": "context_record_removed",
                "vault": ck[0], "note": ck[1], "line_id": ck[3], "category": s_ctx[ck]["category"],
            })
        elif ck not in s_ctx and ck in r_ctx:
            changes.append({
                "kind": "context_record_added",
                "vault": ck[0], "note": ck[1], "line_id": ck[3], "category": r_ctx[ck]["category"],
            })

    if saved["dispute_status"] != rebuilt["dispute_status"]:
        changes.append({"kind": "dispute_status_changed", "before": saved["dispute_status"], "after": rebuilt["dispute_status"]})
    if saved["authority"] != rebuilt["authority"]:
        changes.append({"kind": "authority_changed"})
    if saved["factual_resolution"].get("shared_sources") != rebuilt["factual_resolution"].get("shared_sources"):
        changes.append({"kind": "shared_sources_changed"})
    if saved["factual_resolution"].get("source_caveats", []) != rebuilt["factual_resolution"].get("source_caveats", []):
        changes.append({"kind": "source_caveats_changed"})
    if saved["operational_choice"] != rebuilt["operational_choice"]:
        changes.append({"kind": "operational_choice_changed"})
    if saved["coverage"] != rebuilt["coverage"]:
        changes.append({"kind": "coverage_changed"})
    return changes


def check_freshness(client, packet_path, markdown_path=None, check_day=None, approved_digest=None):
    """Verify whether a saved review packet is still fresh before reuse.

    Uses the exact same build engine (`build_bounded_packet`) so build-time and
    reuse-time rules (confirmations, withdrawals, authority/warning expiry,
    single-side caveats, anchors, compact tiers) cannot diverge, and detects
    tampered JSON contents as `unverifiable`.
    """
    check_day = check_day or datetime.date.today().isoformat()
    if isinstance(client, ReplayClient):
        return {"status": "unverifiable", "checked_on": check_day, "reason": "live_root_required", "changes": []}
    data, err = validate_saved_packet(packet_path, markdown_path, approved_digest=approved_digest)
    if err is not None:
        return {
            "status": "unverifiable",
            "checked_on": check_day,
            "reason": err,
            "changes": [],
        }

    reader = NoteReader(client)
    fresh = data["freshness"]
    note_changes = []
    unverifiable_reasons = []

    # 1. Verify every tracked note is still readable by this caller (preserving access boundaries!).
    for entry in fresh["notes"]:
        vault, note, kind, expected_cs = entry["vault"], entry["note"], entry["kind"], entry["checksum"]
        if kind == "source":
            meta = reader.read_source_meta(vault, note)
            if meta is None:
                unverifiable_reasons.append(f"note_unavailable_or_inaccessible:{vault}:{note}")
                continue
            if meta["checksum"] != expected_cs:
                note_changes.append({
                    "kind": "source_changed", "vault": vault, "note": note,
                    "before": expected_cs, "after": meta["checksum"],
                })
        else:
            loaded = reader.read_note(note, vault)
            if loaded is None:
                unverifiable_reasons.append(f"note_unavailable_or_inaccessible:{vault}:{note}")
                continue
            if loaded.checksum != expected_cs:
                note_changes.append({
                    "kind": "note_checksum_changed", "vault": vault, "note": note,
                    "before": expected_cs, "after": loaded.checksum,
                })

    if reader.gaps or unverifiable_reasons:
        return {
            "status": "unverifiable",
            "checked_on": check_day,
            "reason": "unable_to_verify_all_records",
            "details": sorted(set(unverifiable_reasons + [f"gap:{g['code']}" for g in reader.gaps])),
            "changes": note_changes,
        }

    # 2. Rebuild raw data strictly under THIS reviewer's own client & access boundary,
    #    then render with saved access metadata so compaction tier & Markdown digest match
    #    deterministically across authorized callers (Findings #2 & #13)!
    tgt = data["target"]
    inp = data["inputs"]
    bgt = data["budget"]
    gen_on = fresh["generated_on"]
    saved_access = data["access"]

    def rebuild_for(day_str):
        raw_pkt = build_packet_data(
            client,
            tgt["note"],
            vault=tgt["vault"],
            line_id=tgt.get("line_id"),
            day=day_str,
            question=inp.get("question"),
            choice=inp.get("choice"),
            options=inp.get("options") or [],
        )
        if raw_pkt["coverage"]["status"] != "complete":
            raise IncompleteVerification(", ".join(g["code"] for g in raw_pkt["coverage"]["gaps"]))
        return _render_packet_with_access(
            raw_pkt, saved_access, bgt["markdown_limit_bytes"], bgt["json_limit_bytes"]
        )

    try:
        rebuilt_now = rebuild_for(check_day)
    except BudgetError:
        return {
            "status": "stale",
            "checked_on": check_day,
            "generated_on": gen_on,
            "changes": note_changes + [{"kind": "packet_grew_past_original_budget"}],
            "notice": "Underlying records changed and no longer fit original budget; regenerate packet.",
        }
    except (PacketError, RecursionError) as exc:
        return {
            "status": "unverifiable",
            "checked_on": check_day,
            "reason": "incomplete_verification" if isinstance(exc, IncompleteVerification) else "unable_to_rebuild_target",
            "details": [str(exc)],
            "changes": note_changes,
        }

    now_obj = rebuilt_now["json_obj"]

    # 3. Integrity check: NEVER return `fresh` unless `rebuilt_orig` (at `generated_on`)
    #    reproduces BOTH the exact saved substantive JSON AND the exact saved `markdown_digest` (Finding #1)!
    orig_verified = False
    if not note_changes:
        try:
            rebuilt_orig = rebuilt_now if check_day == gen_on else rebuild_for(gen_on)
        except (PacketError, RecursionError):
            return {"status": "unverifiable", "checked_on": check_day, "reason": "incomplete_verification", "changes": []}
        except BudgetError:
            rebuilt_orig = None
        if rebuilt_orig is not None:
            orig_obj = rebuilt_orig["json_obj"]
            same_exo_files = (
                orig_obj["freshness"]["notes"] == data["freshness"]["notes"]
                and (orig_obj["freshness"].get("code_anchors") or []) == (data["freshness"].get("code_anchors") or [])
            )
            try:
                orig_json_matches = _substantive_view(orig_obj) == _substantive_view(data)
            except RecursionError:
                return {
                    "status": "unverifiable",
                    "checked_on": check_day,
                    "reason": "packet_invalid_or_unreadable",
                    "changes": [],
                }
            orig_md_matches = rebuilt_orig["markdown_digest"] == data["freshness"]["markdown_digest"]
            if orig_json_matches and orig_md_matches:
                orig_verified = True
            elif same_exo_files:
                # Same Exograph files & anchors, yet saved JSON or Markdown digest does not match
                # reconstruction at `generated_on` -> tampered or forged dates/Markdown!
                reason = "markdown_content_mismatch" if orig_json_matches else "packet_content_mismatch"
                return {
                    "status": "unverifiable",
                    "checked_on": check_day,
                    "reason": reason,
                    "details": [f"saved packet does not match reconstruction for recorded date {gen_on}"],
                    "changes": [],
                }

    # 4. Compare date-independent substantive content against rebuilt packet on check_day.
    try:
        matches_now = _substantive_view(now_obj) == _substantive_view(data)
    except RecursionError:
        return {
            "status": "unverifiable",
            "checked_on": check_day,
            "reason": "packet_invalid_or_unreadable",
            "changes": [],
        }
    if matches_now and not note_changes:
        if not orig_verified:
            return {
                "status": "unverifiable",
                "checked_on": check_day,
                "reason": "packet_content_mismatch",
                "details": ["could not verify original snapshot reconstruction against saved packet"],
                "changes": [],
            }
        return {
            "status": "fresh",
            "checked_on": check_day,
            "generated_on": gen_on,
            "notes_verified": len(fresh["notes"]),
            "claims_verified": len(fresh["active_claims"]),
            "changes": [],
            "notice": "Tracked records match within this caller's visible scope.",
        }

    # Deduplicate structured diff
    all_changes = note_changes + _diff_packets(data, now_obj)
    unique_changes = []
    seen_c = set()
    for c in all_changes:
        ck = json.dumps(c, sort_keys=True)
        if ck not in seen_c:
            seen_c.add(ck)
            unique_changes.append(c)
    if not unique_changes:
        unique_changes.append({"kind": "packet_content_changed"})

    return {
        "status": "stale",
        "checked_on": check_day,
        "generated_on": gen_on,
        "changes": unique_changes,
        "notice": "Underlying records changed; regenerate the review packet before acting.",
    }


def make_client(args):
    if getattr(args, "replay", None) is not None:
        if args.command == "check":
            raise PacketError("check requires a live --root; replay cannot establish freshness")
        return ReplayClient(args.replay)
    binary = args.binary or shutil.which("exograph")
    if not binary:
        raise PacketError("no exograph binary on PATH; pass --binary")
    return CallClient(binary, args.root, args.actor, args.parents)


def render_preview(built):
    md_shown, md_hidden = terminal_safe(built["markdown"])
    out = [
        "PREVIEW. Nothing has been written, and nothing is published.",
        f"---------- Markdown packet: {built['markdown_bytes']} bytes ----------",
        md_shown.rstrip("\n"),
        "---------- End Markdown packet ----------",
        f"JSON packet: {built['json_bytes']} bytes (valid JSON, linked to Markdown digest)",
        f"Markdown digest: {built['markdown_digest']}",
        f"Pair digest:     {built['pair_digest']}",
        "No automatic publication. No observations are written or sent to a reviewer.",
    ]
    if md_hidden:
        out.append(
            f"Note: {md_hidden} invisible/control character(s) were spelled out as \\u{{...}} in this preview."
        )
    return "\n".join(out)


def cmd_build(args, stdin=None, stdout=None, stderr=None):
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    stderr = stderr or sys.stderr

    md_budget = (
        args.md_budget if args.md_budget is not None
        else (args.budget if args.budget is not None else DEFAULT_MD_BUDGET)
    )
    json_budget = (
        args.json_budget if args.json_budget is not None
        else (args.budget if args.budget is not None else DEFAULT_JSON_BUDGET)
    )

    if args.approve is not None and not (args.out_md or args.out_json):
        print("dispute_packet: --approve requires --out-md and/or --out-json", file=stderr)
        return 2

    if args.replay is not None and (args.out_md or args.out_json):
        print(
            "dispute_packet: --replay is preview-only; use --root to write local packet files outside the root.",
            file=stderr,
        )
        return 2

    root_path = args.root
    if args.out_md or args.out_json:
        try:
            if not root_path:
                raise PacketError("a live --root is required")
            args.root = os.path.realpath(root_path)
            root_stat = os.stat(args.root)
            if not stat.S_ISDIR(root_stat.st_mode):
                raise PacketError("invalid --root directory")
        except (PacketError, OSError) as exc:
            print(f"dispute_packet: {terminal_safe(str(exc))[0]}", file=stderr)
            return 2

    resolved_targets = []
    for path in (args.out_md, args.out_json):
        if path:
            try:
                real_t = ensure_outside_root(path, args.root)
            except (PacketError, OSError) as exc:
                print(f"dispute_packet: {terminal_safe(str(exc))[0]}", file=stderr)
                return 2
            resolved_targets.append(real_t)
            if os.path.lexists(real_t):
                print(f"dispute_packet: {terminal_safe(path)[0]} already exists; nothing was written.", file=stderr)
                return 2
    if len(resolved_targets) == 2 and resolved_targets[0] == resolved_targets[1]:
        print("dispute_packet: --out-md and --out-json must be different files.", file=stderr)
        return 2

    try:
        client = make_client(args)
        built = build_bounded_packet(
            client,
            args.note,
            vault=args.vault,
            line_id=args.line_id,
            day=args.on,
            question=args.question,
            choice=args.choice,
            options=args.option,
            md_budget=md_budget,
            json_budget=json_budget,
        )
    except BudgetError as exc:
        print(f"dispute_packet: {terminal_safe(str(exc))[0]}", file=stderr)
        return 1
    except PacketError as exc:
        print(f"dispute_packet: {terminal_safe(str(exc))[0]}", file=stderr)
        return 2

    if not args.out_md and not args.out_json:
        if args.format in ("markdown", "json"):
            raw_text = built["markdown"] if args.format == "markdown" else built["json_text"]
            if stdout is sys.stdout and hasattr(stdout, "buffer"):
                stdout.buffer.write(raw_text.encode("utf-8"))
                stdout.buffer.flush()
            else:
                stdout.write(raw_text)
        else:
            print(render_preview(built), file=stdout)
            print(
                f"To save local files, rerun with --out-md <file.md> --out-json <file.json> "
                f"(or add --approve {built['pair_digest']}).",
                file=stdout,
            )
        return 0

    if args.approve is not None and args.approve != built["pair_digest"]:
        print(
            "Not written. Current packet digest does not match --approve:\n"
            f"  approved: {terminal_safe(args.approve)[0]}\n"
            f"  current:  {built['pair_digest']}",
            file=stdout,
        )
        return 1

    print(render_preview(built), file=stdout)
    if not args.approve:
        targets = " and ".join(p for p in (args.out_md, args.out_json) if p)
        stdout.write(
            f'Type "write" to save local file(s) ({terminal_safe(targets)[0]}). '
            "Nothing is published. Anything else cancels: "
        )
        stdout.flush()
        try:
            answer = stdin.readline()
        except KeyboardInterrupt:
            answer = ""
        if answer.strip() != "write":
            print("Cancelled. Nothing was written.", file=stdout)
            return 1

    file_specs = []
    if args.out_md:
        file_specs.append((args.out_md, built["markdown"].encode("utf-8")))
    if args.out_json:
        file_specs.append((args.out_json, built["json_text"].encode("utf-8")))
    try:
        if (os.path.realpath(root_path) != args.root
                or not os.path.samestat(root_stat, os.stat(args.root))):
            raise PacketError("Exograph root changed during confirmation")
        written_paths = write_new_files(file_specs, args.root, resolved_targets)
    except (PacketError, OSError, KeyboardInterrupt) as exc:
        print(f"dispute_packet: write failed: {terminal_safe(str(exc))[0]}. "
              "Check for partial output before retrying.", file=stderr)
        return 2

    safe_written = ", ".join(terminal_safe(p)[0] for p in written_paths)
    print("Wrote local review packet: " + safe_written, file=stdout)
    return 0


def cmd_check(args, stdout=None, stderr=None):
    stdout = stdout or sys.stdout
    stderr = stderr or sys.stderr
    try:
        client = make_client(args)
        report = check_freshness(
            client, args.packet, args.markdown, args.on, approved_digest=args.approved
        )
    except PacketError as exc:
        print(f"dispute_packet: {terminal_safe(str(exc))[0]}", file=stderr)
        return 2

    if args.json:
        print(json.dumps(report, sort_keys=True, indent=2), file=stdout)
    else:
        print(f"Freshness: {report['status'].upper()} (checked on {report['checked_on']})", file=stdout)
        if report.get("reason"):
            print(f"Reason: {terminal_safe(str(report['reason']))[0]}", file=stdout)
        for detail in report.get("details") or []:
            print(f"  - {terminal_safe(str(detail))[0]}", file=stdout)
        for ch in report.get("changes") or []:
            print("  - " + terminal_safe(json.dumps(ch, sort_keys=True))[0], file=stdout)
        if report.get("notice"):
            print(terminal_safe(str(report["notice"]))[0], file=stdout)

    return {"fresh": 0, "stale": 1, "unverifiable": 2}[report["status"]]


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    def add_source_args(p):
        src = p.add_mutually_exclusive_group(required=True)
        src.add_argument("--root", help="Exograph root directory")
        src.add_argument("--replay", metavar="FILE", help="offline JSON recording for replay")
        p.add_argument("--as", dest="actor", help="caller identity (person:<name> or agent:<name>)")
        p.add_argument("--for", dest="parents", action="append", default=[], help="earlier chain identities")
        p.add_argument("--binary", help="exograph binary (defaults to exograph on PATH)")

    b = sub.add_parser("build", help="build a bounded Markdown and JSON dispute review packet")
    add_source_args(b)
    b.add_argument("--vault", help="vault id (e.g. team/platform, org)")
    b.add_argument("--note", required=True, help="note path or title holding the disagreement")
    b.add_argument("--line-id", help="optional 12-hex observation line ID to focus one dispute thread")
    b.add_argument("--on", type=valid_day, default=datetime.date.today().isoformat(),
                   help="evaluation date YYYY-MM-DD (default: today)")
    b.add_argument("--question", help="optional caller-supplied factual question (labelled separately)")
    b.add_argument("--choice", help="requested operational choice (kept separate from factual resolution)")
    b.add_argument("--option", action="append", default=[], help="operational option (repeatable)")
    b.add_argument("--budget", type=int, default=None,
                   help=f"UTF-8 byte budget for both outputs ({MIN_BUDGET}..{MAX_BUDGET}; "
                        f"defaults: {DEFAULT_MD_BUDGET} MD, {DEFAULT_JSON_BUDGET} JSON)")
    b.add_argument("--md-budget", type=int, help="override UTF-8 byte budget for Markdown only")
    b.add_argument("--json-budget", type=int, help="override UTF-8 byte budget for JSON only")
    b.add_argument("--out-md", metavar="FILE", help="save Markdown packet here after confirmation")
    b.add_argument("--out-json", metavar="FILE", help="save JSON packet here after confirmation")
    b.add_argument("--approve", metavar="SHA256", help="write without prompting only if pair digest matches")
    b.add_argument("--format", choices=("preview", "markdown", "json"), default="preview",
                   help="stdout format when not writing files (default: preview)")

    c = sub.add_parser("check", help="verify freshness of a saved review packet before reuse")
    add_source_args(c)
    c.add_argument("--packet", required=True, metavar="FILE", help="saved JSON review packet")
    c.add_argument("--markdown", metavar="FILE", help="optional saved Markdown packet to verify against digest")
    c.add_argument("--approved", metavar="SHA256", help="optional approved pair digest kept from the preview")
    c.add_argument("--on", type=valid_day, default=datetime.date.today().isoformat(),
                   help="check date YYYY-MM-DD (default: today)")
    c.add_argument("--json", action="store_true", help="emit JSON freshness report")

    args = parser.parse_args(argv)
    if args.root is not None and (not args.root or not args.actor):
        parser.error("--root requires --as")
    if args.replay is not None and (args.actor or args.parents):
        parser.error("--replay has a fixed caller; do not pass --as or --for")
    if args.command == "build":
        if args.vault is not None and not valid_vault(args.vault):
            parser.error(f"invalid --vault {args.vault!r}")
        if args.line_id is not None and not valid_line_id(args.line_id):
            parser.error("--line-id must be 12 lowercase hex digits")
    return args


def main(argv=None, stdin=None, stdout=None, stderr=None):
    args = parse_args(argv)
    if args.command == "build":
        return cmd_build(args, stdin=stdin, stdout=stdout, stderr=stderr)
    return cmd_check(args, stdout=stdout, stderr=stderr)


if __name__ == "__main__":
    sys.exit(main())
