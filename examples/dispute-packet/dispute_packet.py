#!/usr/bin/env python3
"""Carry an unresolved Exograph disagreement into a bounded human review packet.

Reads existing Exograph records through `exograph call` (read-only: `status`, `read`,
`links`). Never calls `note_append`, never publishes automatically, and preserves
caller access boundaries. Python 3.9+ standard library only.

Subcommands:
  build   Generate a bounded Markdown and JSON review packet (preview by default).
  check   Verify freshness of a saved review packet against the root before reuse.
"""

import argparse
import copy
import datetime
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import unicodedata

if __name__ == "__main__":
    sys.dont_write_bytecode = True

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
PROVENANCE_RANK = {"stated": 3, "inferred": 2, "hunch": 1, None: 0}
EVIDENCE_RANK = {"resolved": 3, "unsourced_fiat": 2, "unresolved_source": 1, "no_evidence": 0}


class PacketError(Exception):
    """Unavailable data, invalid input, or inconsistent server response (exit 2)."""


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
    safe = sanitize_inline(text)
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
    # Remove trailing/inline Exograph metadata tokens deterministically.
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


def write_new_file(path, data):
    """Write a brand-new 0600 file; never overwrite an existing path."""
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise PacketError(f"{path} already exists; nothing was written.") from None
    try:
        try:
            handle = os.fdopen(fd, "wb")
        except BaseException:
            os.close(fd)
            raise
        with handle:
            handle.write(data)
    except BaseException:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise


class CallClient:
    """Read-only client backed by `exograph call` (starts no background server or event log)."""

    ALLOWED_TOOLS = frozenset({"status", "read", "links", "search"})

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
        raw = json.loads(read_regular_file(path, 8 * 1024 * 1024).decode("utf-8"))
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

    def record_gap(self, code, detail):
        entry = {"code": code, "detail": detail}
        if entry not in self.gaps:
            self.gaps.append(entry)

    def read_status(self):
        ok, body = self.client.call("status", {})
        if not ok:
            code = body.get("error", {}).get("code", "error")
            raise PacketError(f"status failed ({code}): check --root, --binary, and --as/--for")
        server = body.get("server") or {}
        vaults = sorted(server.get("vaults") or [])
        chain = server.get("chain") or self.client.caller_chain
        return {"chain": chain, "vaults": vaults, "identity_trust": server.get("identity_trust", "unknown")}

    def read_source_meta(self, vault, note):
        key = (vault, note)
        if key in self.sources:
            return self.sources[key]
        ok, body = self.client.call("read", {"vault": vault, "note": note, "max_lines": 1})
        if not ok:
            return None
        loc = body.get("loc") or {}
        if loc.get("vault") != vault or loc.get("note") != note or not SHA256_RE.fullmatch(loc.get("checksum", "")):
            self.record_gap("inconsistent_source", f"{vault}:{note}")
            return None
        meta = {"vault": vault, "note": note, "checksum": loc["checksum"]}
        self.sources[key] = meta
        return meta

    def read_note(self, note_arg, vault=None):
        if vault is not None and (vault, note_arg) in self.notes:
            return self.notes[(vault, note_arg)]
        if len(self.notes) >= MAX_NOTES:
            self.record_gap("note_limit", f"reached limit of {MAX_NOTES} notes")
            return None
        page_size = READ_PAGE
        while True:
            result = self._read_note_paged(note_arg, vault, page_size)
            if result == "CUT":
                if page_size == 1:
                    self.record_gap("cut_response", f"{vault or ''}:{note_arg}")
                    return None
                page_size = max(1, page_size // 4)
                continue
            return result

    def _read_note_paged(self, note_arg, vault, page_size):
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
                return None
            if is_cut(body):
                return "CUT"
            loc = body.get("loc") or {}
            if "vault" not in loc or "note" not in loc or not SHA256_RE.fullmatch(loc.get("checksum", "")):
                self.record_gap("invalid_read_loc", f"{vault or ''}:{note_arg}")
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
            ok, body = self.client.call("links", args)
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
            # Try by (vault, note, line_id) if loaded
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
            # Superseding line wasn't loaded/verified; treat conservatively as unverified.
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


def trace_origins(reader, rec):
    """Trace visible direct and transitive origins (sources/ notes and code:// anchors)."""
    origins = {}       # origin_key -> dict
    direct_sources = []
    anchors = []
    lineage_gaps = []
    visits = 0

    out_edges = reader.links(rec.vault, rec.note, rec.line_id, direction="out", kinds=("relation", "anchor"))

    # Map resolved src edges to source targets
    src_edge_targets = []
    for edge in out_edges:
        if edge.get("kind") == "relation" and edge.get("name") == "src":
            to = edge.get("to") or {}
            if "vault" in to and "note" in to:
                src_edge_targets.append(to)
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
            if entry["drift"] != "unresolved" and entry.get("repo") and entry.get("commit"):
                okey = ("code", entry["repo"], entry.get("path") or "", "" if entry.get("path") else entry["commit"])
                origins[okey] = {
                    "kind": "code",
                    "repo": entry["repo"],
                    "path": entry.get("path"),
                    "commit": entry["commit"],
                    "anchor": entry["anchor"],
                    "drift": entry["drift"],
                    "head": entry.get("head"),
                }

    # Preserve every declared src: citation on the line (including unresolved ones).
    resolved_src_count = 0
    for src in rec.obs.get("sources") or []:
        item = {
            "target": src["target"],
            "at": src.get("at"),
            "resolved": bool(src.get("resolved")),
        }
        if item["resolved"]:
            resolved_src_count += 1
        direct_sources.append(item)

    # Also capture any anchors from obs["anchors"] that lacked an edge
    seen_anchors = {a["anchor"] for a in anchors}
    for anc in rec.obs.get("anchors") or []:
        if anc["anchor"] not in seen_anchors:
            anchors.append({
                "anchor": anc["anchor"],
                "drift": anc.get("drift", "unresolved"),
                "basis": anc.get("basis", "blob"),
                "head": anc.get("head"),
            })

    # Attach resolved target locations when unambiguous or walk derived reports
    def walk_source_target(target_loc, depth, seen_nodes):
        nonlocal visits
        if visits >= MAX_LINEAGE_VISITS:
            lineage_gaps.append("lineage_visit_limit")
            return
        if depth > MAX_LINEAGE_DEPTH:
            lineage_gaps.append("lineage_depth_limit")
            return
        visits += 1
        tv, tn = target_loc["vault"], target_loc["note"]
        node_key = (tv, tn, target_loc.get("line_id"))
        if node_key in seen_nodes:
            lineage_gaps.append("lineage_cycle")
            return
        seen_nodes = seen_nodes | {node_key}
        if tn.startswith("sources/"):
            meta = reader.read_source_meta(tv, tn)
            checksum = meta["checksum"] if meta else target_loc.get("checksum")
            if meta is None:
                lineage_gaps.append(f"source_unreadable:{tv}:{tn}")
            okey = ("note", tv, tn)
            origins[okey] = {
                "kind": "note",
                "vault": tv,
                "note": tn,
                "checksum": checksum,
            }
            return
        # Derived intermediate note (e.g. a digest/report citing an underlying source).
        loaded = reader.read_note(tn, tv)
        if loaded is None:
            lineage_gaps.append(f"intermediate_unreadable:{tv}:{tn}")
            okey = ("note", tv, tn)
            origins[okey] = {"kind": "note", "vault": tv, "note": tn, "checksum": target_loc.get("checksum")}
            return
        target_lid = target_loc.get("line_id")
        candidates = loaded.by_id.get(target_lid, []) if target_lid else loaded.lines
        if len(candidates) != 1:
            # Ambiguous or multi-observation derived note; stop cleanly without guessing.
            lineage_gaps.append(f"intermediate_ambiguous:{tv}:{tn}")
            okey = ("note", tv, tn)
            origins[okey] = {"kind": "note", "vault": tv, "note": tn, "checksum": loaded.checksum}
            return
        child_rec = candidates[0]
        child_edges = reader.links(tv, tn, child_rec.line_id, direction="out", kinds=("relation", "anchor"))
        followed = False
        for ce in child_edges:
            if ce.get("kind") == "relation" and ce.get("name") == "src":
                walk_source_target(ce["to"], depth + 1, seen_nodes)
                followed = True
            elif ce.get("kind") == "anchor":
                drift = ce.get("drift") or {}
                to = ce.get("to") or {}
                if drift.get("drift") != "unresolved" and to.get("repo") and to.get("commit"):
                    okey = ("code", to["repo"], to.get("path") or "", "" if to.get("path") else to["commit"])
                    origins[okey] = {
                        "kind": "code",
                        "repo": to["repo"],
                        "path": to.get("path"),
                        "commit": to["commit"],
                        "anchor": drift.get("anchor", ""),
                        "drift": drift.get("drift", "unresolved"),
                        "head": drift.get("head"),
                    }
                    followed = True
        if not followed:
            # Intermediate report had no resolved further source.
            if any(not s.get("resolved") for s in child_rec.obs.get("sources") or []):
                lineage_gaps.append(f"intermediate_missing_source:{tv}:{tn}")
            okey = ("note", tv, tn)
            origins[okey] = {"kind": "note", "vault": tv, "note": tn, "checksum": loaded.checksum}

    for tgt in src_edge_targets:
        walk_source_target(tgt, 1, {(rec.vault, rec.note, rec.line_id)})

    if resolved_src_count and not src_edge_targets:
        lineage_gaps.append("resolved_source_edge_missing")

    # Classify evidence quality honestly.
    has_resolved_origin = bool(origins)
    has_unresolved_src = any(not s["resolved"] for s in direct_sources)
    has_unresolved_anchor = any(a["drift"] in ("unresolved", "gone") for a in anchors)
    unsourced = rec.obs.get("unsourced")
    if has_resolved_origin:
        evidence_status = "resolved"
    elif unsourced:
        evidence_status = "unsourced_fiat"
    elif has_unresolved_src or has_unresolved_anchor:
        evidence_status = "unresolved_source"
    else:
        evidence_status = "no_evidence"

    # Attach resolved target list for direct sources
    resolved_targets = [
        {"vault": t["vault"], "note": t["note"], "checksum": t.get("checksum")}
        for t in sorted(src_edge_targets, key=lambda x: (x["vault"], x["note"]))
    ]
    origin_list = [origins[k] for k in sorted(origins)]
    return {
        "direct_sources": direct_sources,
        "resolved_direct_targets": resolved_targets,
        "anchors": sorted(anchors, key=lambda a: a["anchor"]),
        "unsourced": unsourced,
        "origins": origin_list,
        "evidence_status": evidence_status,
        "has_unresolved_source": has_unresolved_src,
        "has_unresolved_anchor": has_unresolved_anchor,
        "lineage_gaps": sorted(set(lineage_gaps)),
    }


def origin_identity(origin):
    if origin["kind"] == "note":
        return ("note", origin["vault"], origin["note"])
    return ("code", origin["repo"], origin.get("path") or "", "" if origin.get("path") else origin.get("commit", ""))


def discover_shared_source_challenges(reader, origins_by_key, day, dispute_claim_keys):
    """Find visible observations challenging any cited/shared source or measurement citing it."""
    challenges = {}  # origin_key -> list[ObsRecord]
    for okey, origin in sorted(origins_by_key.items()):
        if origin["kind"] != "note":
            continue
        vault, note = origin["vault"], origin["note"]
        in_edges = reader.links(vault, note, None, direction="in", kinds=("relation",))
        found = {}
        for edge in in_edges:
            if edge.get("kind") != "relation" or edge.get("name") != "src":
                continue
            frm = edge.get("from") or {}
            fv, fn, flid = frm.get("vault"), frm.get("note"), frm.get("line_id")
            if not (fv and fn and flid):
                continue
            loaded = reader.read_note(fn, fv)
            if loaded is None:
                continue
            for rec in loaded.by_id.get(flid, []):
                # Case 1: observation itself is a caveat/warning/defect/flaw/retraction/contradiction citing this source
                # (and is not one of the competing claims themselves).
                if rec.key not in dispute_claim_keys and (
                    rec.category in CHALLENGE_CATEGORIES
                    or (rec.category == "contradiction" and not rec.obs.get("pointers"))
                ):
                    found[rec.key] = rec
                # Case 2: observation cites this source (e.g. a measurement line) and another visible line contradicts it.
                if rec.key not in dispute_claim_keys:
                    rev_edges = reader.links(fv, fn, flid, direction="in", kinds=("relation",))
                    for re_edge in rev_edges:
                        if re_edge.get("kind") == "relation" and re_edge.get("name") == "contradicts":
                            cf = re_edge.get("from") or {}
                            cloaded = reader.read_note(cf.get("note", ""), cf.get("vault"))
                            if cloaded is None:
                                continue
                            for crec in cloaded.by_id.get(cf.get("line_id"), []):
                                if crec.key not in dispute_claim_keys:
                                    found[crec.key] = crec
        if found:
            challenges[okey] = [found[k] for k in sorted(found)]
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
    # Return tuple suitable for sorting strongest-first (negate numeric scores; date desc via custom)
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

    primary = reader.read_note(note_arg, vault)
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

    # 1. Discover connected dispute records within the same vault via links(direction="both").
    visited_ids = set()
    queue = []
    if line_id is not None:
        for rec in primary.by_id[line_id]:
            queue.append(rec)
    else:
        for rec in primary.lines:
            queue.append(rec)

    all_records = {}  # (vault, note, line, line_id) -> ObsRecord
    records_by_id = {}  # (vault, note, line_id) -> list[ObsRecord]

    def register_note_records(loaded):
        for r in loaded.lines:
            all_records[r.key] = r
            bucket = records_by_id.setdefault(r.id_key, [])
            if all(existing.key != r.key for existing in bucket):
                bucket.append(r)

    register_note_records(primary)

    # Walk pointer graph (contradicts, supersedes, endorses) in both directions.
    pointer_edges = []  # (from_key, rel_type, to_key)
    while queue:
        rec = queue.pop(0)
        if rec.id_key in visited_ids:
            continue
        visited_ids.add(rec.id_key)
        edges = reader.links(rec.vault, rec.note, rec.line_id, direction="both", kinds=("relation",))
        for edge in edges:
            name = edge.get("name")
            if name not in ("contradicts", "supersedes", "endorses"):
                continue
            for side_name in ("from", "to"):
                loc = edge.get(side_name) or {}
                ev_v, ev_n, ev_lid = loc.get("vault"), loc.get("note"), loc.get("line_id")
                if not (ev_v and ev_n and ev_lid):
                    continue
                if ev_v != primary.vault:
                    continue
                loaded = reader.read_note(ev_n, ev_v)
                if loaded is None:
                    continue
                register_note_records(loaded)
                for linked_rec in loaded.by_id.get(ev_lid, []):
                    if linked_rec.id_key not in visited_ids:
                        queue.append(linked_rec)
            f_loc, t_loc = edge.get("from") or {}, edge.get("to") or {}
            f_recs = records_by_id.get((f_loc.get("vault"), f_loc.get("note"), f_loc.get("line_id")), [])
            t_recs = records_by_id.get((t_loc.get("vault"), t_loc.get("note"), t_loc.get("line_id")), [])
            for fr in f_recs:
                for tr in t_recs:
                    pointer_edges.append((fr.key, name, tr.key))

    # Deduplicate pointer edges and also add same-note pointer matches from obs["pointers"].
    edge_set = set(pointer_edges)
    for rec in list(all_records.values()):
        for p in rec.obs.get("pointers") or []:
            if not p.get("resolved"):
                continue
            ptype = p["type"]
            if ptype not in ("contradicts", "supersedes", "endorses"):
                continue
            # Only add if not already covered by resolved links
            for cand_note in reader.notes.values():
                if cand_note.vault != rec.vault:
                    continue
                for tr in cand_note.by_id.get(p["line_id"], []):
                    if ptype == "supersedes":
                        # Verify server confirms superseded_by on target
                        confirmed = any(
                            sb.get("vault") == rec.vault
                            and sb.get("note") == rec.note
                            and sb.get("line_id") == rec.line_id
                            for sb in (tr.obs.get("superseded_by") or [])
                        )
                        if confirmed:
                            edge_set.add((rec.key, ptype, tr.key))
                    else:
                        edge_set.add((rec.key, ptype, tr.key))

    # If --line-id was given, restrict scope to the connected component around it
    # (plus contextual authority/question/action lines from the same primary note).
    if line_id is not None:
        adj = {}
        for fk, rel, tk in edge_set:
            adj.setdefault(fk, set()).add(tk)
            adj.setdefault(tk, set()).add(fk)
        comp = {r.key for r in primary.by_id[line_id]}
        todo = list(comp)
        while todo:
            cur = todo.pop()
            for nxt in adj.get(cur, ()):
                if nxt not in comp:
                    comp.add(nxt)
                    todo.append(nxt)
        # Also include identical core_text repetitions in loaded notes of the same vault
        comp_cores = {all_records[k].core for k in comp if all_records[k].core}
        for rec in all_records.values():
            if rec.key not in comp and rec.core and rec.core in comp_cores:
                if rec.category not in (QUESTION_CATEGORIES | AUTHORITY_CATEGORIES | ACTION_CATEGORIES | {"endorsed"}):
                    comp.add(rec.key)
                    # Also pull in pointers from/to this repetition
                    for fk, rel, tk in edge_set:
                        if fk == rec.key:
                            comp.add(tk)
                        elif tk == rec.key:
                            comp.add(fk)
        scoped_keys = comp
    else:
        scoped_keys = set(all_records.keys())

    # 2. Identify human-stated endorsements in force on `day` (needed before evaluating superseded state).
    # First pass: endorsements that are themselves not ended/upcoming and not superseded.
    endorsements_by_target = {}  # target_key -> list[ObsRecord]
    for fk, rel, tk in sorted(edge_set):
        if rel == "endorses" and fk in all_records and tk in scoped_keys:
            erec = all_records[fk]
            if erec.start is not None and erec.start > day:
                continue
            if erec.own_end and erec.valid_to is not None and erec.valid_to <= day:
                continue
            endorsements_by_target.setdefault(tk, []).append(erec)

    human_endorsed_ids = set()
    for tk, erecs in endorsements_by_target.items():
        if any(e.provenance == "stated" and e.author.get("kind") == "human" for e in erecs):
            human_endorsed_ids.add(all_records[tk].id_key)

    # 3. Evaluate temporal/supersession state for every record in scope.
    states = {}
    state_info = {}
    for key in sorted(all_records):
        rec = all_records[key]
        st, info = line_state_on(rec, day, all_records, records_by_id, human_endorsed_ids)
        states[key] = st
        state_info[key] = info

    # Filter endorsements to only active/unverified_replacement endorsements.
    active_endorsements = {}
    for tk, erecs in endorsements_by_target.items():
        live_e = [e for e in erecs if states.get(e.key) in ("active", "unverified_replacement")]
        if live_e:
            active_endorsements[tk] = live_e

    # Build supersession graph for dispute settlement check.
    supersedes_out = {}  # newer_key -> set[older_key]
    supersedes_in = {}   # older_key -> set[newer_key]
    contradicts_pairs = set()  # (from_key, to_key)
    for fk, rel, tk in edge_set:
        if fk not in all_records or tk not in all_records:
            continue
        if rel == "supersedes":
            supersedes_out.setdefault(fk, set()).add(tk)
            supersedes_in.setdefault(tk, set()).add(fk)
        elif rel == "contradicts":
            contradicts_pairs.add((fk, tk))

    def settled_successors(start_keys):
        """Keys reachable via confirmed (stated or human-endorsed) replacements in force on `day`."""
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

    # Separate contextual lines (questions, authority requirements, operational actions)
    # from factual competing claims.
    in_contradiction = {k for pair in contradicts_pairs for k in pair}
    recorded_questions = []
    authority_requirements = []
    related_actions = []
    candidate_claim_keys = set()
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
        # Contextual lines in primary note or scoped component (unless directly contradicted).
        if key not in in_contradiction:
            if rec.category in QUESTION_CATEGORIES:
                if st in ("active", "unverified_replacement"):
                    recorded_questions.append(rec)
                continue
            if rec.category in AUTHORITY_CATEGORIES:
                if st in ("active", "unverified_replacement"):
                    authority_requirements.append(rec)
                continue
            if rec.category in ACTION_CATEGORIES:
                if st in ("active", "unverified_replacement"):
                    related_actions.append(rec)
                continue
            if rec.category == "endorsed":
                continue
            if rec.category in CHALLENGE_CATEGORIES:
                continue
        candidate_claim_keys.add(key)

    # When --line-id narrowed scoped_keys, still collect active questions/authority/actions from primary note.
    if line_id is not None:
        for rec in primary.lines:
            if rec.key in scoped_keys:
                continue
            if states[rec.key] not in ("active", "unverified_replacement") or rec.has_line_break:
                continue
            if rec.category in QUESTION_CATEGORIES:
                recorded_questions.append(rec)
            elif rec.category in AUTHORITY_CATEGORIES:
                authority_requirements.append(rec)
            elif rec.category in ACTION_CATEGORIES:
                related_actions.append(rec)

    # Identify active vs withdrawn/superseded factual claims.
    live_states = ("active", "unverified_replacement")
    active_keys = sorted(k for k in candidate_claim_keys if states[k] in live_states)
    withdrawn_keys = sorted(k for k in candidate_claim_keys if states[k] in ("superseded", "ended"))

    # Determine whether any contradiction was jointly settled by a single confirmed supersession.
    unsettled_contradictions = []
    settled_contradictions = []
    withdrawn_contradictions = []
    for fk, tk in sorted(contradicts_pairs):
        if fk not in candidate_claim_keys and tk not in candidate_claim_keys:
            continue
        joint = settled_successors({fk}) & settled_successors({tk})
        if joint:
            settled_contradictions.append((fk, tk, sorted(joint)))
            continue
        f_live = any_successors({fk}) & set(active_keys)
        t_live = any_successors({tk}) & set(active_keys)
        if f_live and t_live:
            unsettled_contradictions.append((fk, tk, sorted(f_live), sorted(t_live)))
        elif f_live or t_live:
            # One side ended/withdrawn without a joint supersession of both sides.
            withdrawn_contradictions.append((fk, tk))
        else:
            withdrawn_contradictions.append((fk, tk))

    # Also detect supersession forks (2+ active lines superseding the same target).
    fork_targets = {}
    for old_k, new_ks in supersedes_in.items():
        live_new = sorted(k for k in new_ks if k in active_keys)
        if len(live_new) >= 2:
            fork_targets[old_k] = live_new

    # Identify active claims that participate in an unresolved disagreement vs standalone.
    # If there are multiple distinct active core statements in the dispute note, keep all active claims.
    # Trace origins for every active claim, withdrawn claim, question, and authority requirement.
    claim_details = {}
    all_origins_by_key = {}
    for k in active_keys:
        rec = all_records[k]
        ev = trace_origins(reader, rec)
        for o in ev["origins"]:
            all_origins_by_key[origin_identity(o)] = o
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

    # Group active claims into sides:
    # Two active claims with identical normalized `core` and NO contradiction between them
    # belong to the same side (handling "one side repeated five times" deterministically!).
    # Claims with different `core` stay separate sides (never guessing prose equivalence).
    direct_conflict = set()
    for fk, tk, f_live, t_live in unsettled_contradictions:
        for a in f_live:
            for b in t_live:
                if a != b:
                    direct_conflict.add((a, b))
                    direct_conflict.add((b, a))
    for live_new in fork_targets.values():
        for i, a in enumerate(live_new):
            for b in live_new[i + 1 :]:
                direct_conflict.add((a, b))
                direct_conflict.add((b, a))

    side_groups = []  # list[list[key]]
    for k in active_keys:
        rec = all_records[k]
        placed = False
        if rec.core:
            for grp in side_groups:
                if all_records[grp[0]].core == rec.core and all((k, m) not in direct_conflict for m in grp):
                    grp.append(k)
                    placed = True
                    break
        if not placed:
            side_groups.append([k])

    # Order claims within each side strongest-first, tie-broken by location.
    sides = []
    for idx, grp in enumerate(side_groups, 1):
        ordered = sorted(
            grp,
            key=lambda k: (
                -claim_strength_key(claim_details[k])[0],
                -claim_strength_key(claim_details[k])[1],
                -claim_strength_key(claim_details[k])[2],
                -claim_strength_key(claim_details[k])[3],
                # Reverse date string for descending comparison using inverted code points
                tuple(-ord(c) for c in claim_strength_key(claim_details[k])[4]),
                k,
            ),
        )
        rep_key = ordered[0]
        rep_rec = all_records[rep_key]
        side_origins = {}
        missing_sources = []
        no_evidence_claims = []
        unverified_replacement_claims = []
        unresolved_pointers = []
        for k in ordered:
            cd = claim_details[k]
            for o in cd["evidence"]["origins"]:
                side_origins[origin_identity(o)] = o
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
        # Check if this side replaces an objection without settling the dispute
        replaces_objection = any(
            any(all_records[old_k].category == "contradiction" for old_k in supersedes_out.get(k, ()))
            for k in ordered
        )
        # Collect unique authors across this side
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
            "_origin_keys": set(side_origins.keys()),
            "_keys": ordered,
        })

    # Determine dispute_status cleanly without inventing consensus.
    has_unverified = any(states[k] == "unverified_replacement" for k in active_keys)
    has_unresolved_contradiction_pointer = any(
        any(p["type"] == "contradicts" and not p.get("resolved") for p in all_records[k].obs.get("pointers") or [])
        for k in active_keys
    )
    if (
        len(sides) >= 2
        or unsettled_contradictions
        or fork_targets
        or has_unverified
        or has_unresolved_contradiction_pointer
    ):
        dispute_status = "unresolved"
    elif settled_contradictions and len(sides) == 1:
        dispute_status = "resolved_by_supersession"
    elif (withdrawn_contradictions or withdrawn_keys) and len(sides) == 1:
        dispute_status = "partially_withdrawn"
    elif len(sides) == 0 and withdrawn_keys:
        dispute_status = "all_claims_withdrawn"
    else:
        dispute_status = "no_disagreement_found"

    # 4. Identify shared sources (cited directly or transitively by 2+ sides)
    #    AND discover visible challenges/flaws against cited/shared sources!
    side_ids_by_origin = {}
    for side in sides:
        for okey in side["_origin_keys"]:
            side_ids_by_origin.setdefault(okey, []).append(side["side_id"])

    # Also inspect origins for any visible challenges/flaws (shared sources first, plus any cited source).
    dispute_claim_keys = set(active_keys) | set(withdrawn_keys)
    challenges_by_origin = discover_shared_source_challenges(
        reader, all_origins_by_key, day, dispute_claim_keys
    )
    # Register any newly loaded challenge notes so line_state_on evaluates their supersessions accurately.
    for loaded in reader.notes.values():
        register_note_records(loaded)

    shared_sources = []
    for okey, sids in sorted(side_ids_by_origin.items()):
        if len(sids) < 2:
            continue
        origin = dict(all_origins_by_key[okey])
        ch_recs = [
            r for r in challenges_by_origin.get(okey, [])
            if line_state_on(r, day, all_records, records_by_id, human_endorsed_ids)[0] in live_states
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
        origin["cited_by_sides"] = sids
        origin["challenges"] = challenges
        origin["flaw_flagged"] = bool(challenges) or (origin["kind"] == "code" and origin.get("drift") not in (None, "none"))
        shared_sources.append(origin)

    # Also capture any challenges on single-side sources so nothing visible is silently dropped.
    source_caveats = []
    for okey, ch_recs in sorted(challenges_by_origin.items()):
        if len(side_ids_by_origin.get(okey, [])) >= 2:
            continue
        live_ch = [
            r for r in ch_recs
            if line_state_on(r, day, all_records, records_by_id, human_endorsed_ids)[0] in live_states
        ]
        if not live_ch:
            continue
        origin = dict(all_origins_by_key[okey])
        source_caveats.append({
            "source": origin,
            "cited_by_sides": side_ids_by_origin.get(okey, []),
            "challenges": [
                {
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
                }
                for r in live_ch
            ],
        })

    # 5. Serialize withdrawn / superseded claims.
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
        })

    # 6. Serialize recorded questions, authority requirements, and operational choice.
    def serialize_context_line(rec):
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
            "unsourced": ev["unsourced"],
            "evidence_status": ev["evidence_status"],
        }

    rec_questions_ser = [serialize_context_line(r) for r in recorded_questions]
    auth_reqs_ser = [serialize_context_line(r) for r in authority_requirements]
    actions_ser = [serialize_context_line(r) for r in related_actions]

    # Precise open question (keep origin explicit: recorded vs caller_supplied vs derived).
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
            "text": f"Which competing claim holds on {day} ({refs}), and what evidence resolves the disagreement?",
            "origin": "derived_from_conflict",
            "recorded_questions": [],
        }
    else:
        open_question = {
            "text": f"No [question] observation recorded in {primary.vault}:{primary.note} as of {day}.",
            "origin": "not_recorded",
            "recorded_questions": [],
        }

    # Operational choice kept strictly separate from factual resolution.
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

    # Authority requirements (distinguish recorded vs not_recorded).
    if auth_reqs_ser:
        has_stated_auth = any(a["provenance"] == "stated" for a in auth_reqs_ser)
        authority = {
            "status": "recorded" if has_stated_auth else "recorded_unconfirmed",
            "requirements": auth_reqs_ser,
            "notice": (
                "Follow recorded authority rules before settling this disagreement."
                if has_stated_auth
                else "Only unconfirmed (#inferred/#hunch) authority notes were found; verify who is authorized."
            ),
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

    # Collect missing data / defect summary (distinguishing missing data from negative results).
    missing_sources_all = [m for s in sides for m in s["missing_sources"]]
    no_evidence_all = [x for s in sides for x in s["no_evidence_claims"]]
    unresolved_pointers_all = [p for s in sides for p in s["unresolved_pointers"]]
    unverified_repl_all = [x for s in sides for x in s["unverified_replacement_claims"]]

    # Build freshness manifest covering every read derived note, source note, active claim, and code anchor.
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
    for k in active_keys:
        for anc in claim_details[k]["evidence"]["anchors"]:
            tracked_anchors[anc["anchor"]] = {
                "anchor": anc["anchor"],
                "drift": anc["drift"],
                "basis": anc["basis"],
                "head": anc.get("head"),
            }

    tracked_claims = []
    for side in sides:
        for c in [side["representative"]] + side["repetitions"]:
            tracked_claims.append({
                "vault": c["vault"],
                "note": c["note"],
                "line": c["line"],
                "line_id": c["line_id"],
                "checksum": c["checksum"],
                "side_id": side["side_id"],
                "valid_to": c["valid"]["to"],
                "state": c["state"],
                "resolved_source_count": sum(1 for s in c["sources"] if s["resolved"]),
                "unresolved_source_count": sum(1 for s in c["sources"] if not s["resolved"]),
            })

    # Clean internal keys from sides before returning.
    clean_sides = []
    for s in sides:
        cs = {k: v for k, v in s.items() if not k.startswith("_")}
        clean_sides.append(cs)

    coverage = "complete" if not reader.gaps else "incomplete"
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
            "notice": "Factual disagreement remains open until explicitly superseded in Exograph.",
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
            "shared_source_notes": [
                {"vault": ss["vault"], "note": ss["note"], "checksum": ss.get("checksum")}
                for ss in shared_sources if ss["kind"] == "note"
            ],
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
        f"`{claim['short_ref']}`",
        f"{prov}",
        f"{kind} `{sanitize_inline(who)}`",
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


def render_markdown_stage(packet, stage, quote_cap=None):
    """Render Markdown at progressive compaction stages 0..5.

    Every stage preserves:
      - non-publication & freshness notice
      - operational choice SEPARATE from factual resolution
      - precise open question
      - authority requirement status
      - EVERY competing side's strongest inspectable claim reference
      - shared sources & flaw/challenge warnings
      - omission/truncation counts (never inventing consensus)
    """
    fr = packet["factual_resolution"]
    op = packet["operational_choice"]
    auth = packet["authority"]
    tgt = packet["target"]
    cov = packet["coverage"]
    sides = fr["sides"]
    shared = fr["shared_sources"]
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

    if minimal:
        lines.append(f"# Dispute Packet ({tgt['as_of']}) — {fr['status']}")
        lines.append(
            f"Target: `{tgt['vault']}:{tgt['note']}` `{tgt['checksum'][:19]}` | "
            f"Local only (unpublished); run `check` before reuse | "
            f"Coverage: `{cov['status']}`"
        )
    else:
        lines.append(f"# Human Review Packet: Unresolved Disagreement ({tgt['as_of']})")
        lines.append("")
        lines.append(
            f"> **Local review packet only (not published).** Target: `{tgt['vault']}:{tgt['note']}` "
            f"(revision `{tgt['checksum']}`). Caller: `{ ' > '.join(packet['access']['caller']) }`. "
            f"Coverage: `{cov['status']}`. Hidden vaults are omitted without count and never imply "
            f"consensus. Run `dispute_packet.py check` before reuse."
        )
        lines.append("")

    # 1. Operational choice (explicitly separate from factual resolution)
    lines.append("## Operational Choice (Separate from Factual)" if minimal else "## Requested Operational Choice (Separate from Factual Resolution)")
    if op["requested"]:
        req_text = op["requested"]
        if minimal:
            req_text, cut = truncate_text(req_text, 72)
            quotes_trimmed += int(cut)
        elif qcap and qcap > 0:
            req_text, cut = truncate_text(req_text, max(qcap, 60))
            quotes_trimmed += int(cut)
        lines.append(f"- Choice (`{op['origin']}`): {md_code(req_text)}")
    else:
        lines.append(f"- Choice (`{op['origin']}`): none specified")
    if op["options"] and not minimal:
        lines.append("- Options: " + "; ".join(md_code(o) for o in op["options"]))
    if not compact and op["related_actions"]:
        for act in op["related_actions"][:4]:
            atxt = act["text"]
            if qcap and qcap > 0:
                atxt, cut = truncate_text(atxt, qcap)
                quotes_trimmed += int(cut)
            lines.append(f"- Recorded action `{act['vault']}:{act['note']}:{act['line']} #^{act['line_id']}`: {md_code(atxt)}")
    if not minimal:
        lines.append("- Note: Operational choice does not settle the factual disagreement.")
    lines.append("")

    # 2. Authority requirements
    lines.append("## Authority" if minimal else "## Authority Requirements")
    lines.append(f"- Status: `{auth['status']}`")
    if auth["requirements"]:
        for req in auth["requirements"]:
            ref = f"`{req['vault']}:{req['note']}:{req['line']} #^{req['line_id']}`"
            if minimal:
                lines.append(f"- {ref} ({req['provenance'] or 'no-provenance'})")
            else:
                rtxt = req["text"]
                if qcap and qcap > 0:
                    rtxt, cut = truncate_text(rtxt, max(qcap, 80))
                    quotes_trimmed += int(cut)
                lines.append(f"- {ref} ({req['provenance'] or 'no-provenance'}): {md_code(rtxt)}")
    else:
        lines.append("- Not recorded in visible notes; do not assume authority to settle.")
    lines.append("")

    # 3. Factual resolution & precise open question
    lines.append("## Factual Resolution (Separate)" if minimal else "## Factual Resolution (Separate from Operational Choice)")
    lines.append(f"- Status: `{fr['status']}`" if minimal else f"- Dispute status: `{fr['status']}`")
    oq = fr["open_question"]
    oq_text = oq["text"]
    if minimal:
        oq_text, cut = truncate_text(oq_text, 72)
        quotes_trimmed += int(cut)
    elif qcap and qcap > 0:
        oq_text, cut = truncate_text(oq_text, max(qcap, 80))
        quotes_trimmed += int(cut)
    lines.append(f"- Question (`{oq['origin']}`): {md_code(oq_text)}" if minimal else f"- Open question (`{oq['origin']}`): {md_code(oq_text)}")
    if not compact and oq.get("recorded_questions"):
        for rq in oq["recorded_questions"]:
            lines.append(
                f"  - Recorded `{rq['vault']}:{rq['note']}:{rq['line']} #^{rq['line_id']}` "
                f"({rq['provenance'] or 'no-provenance'})"
            )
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
            lines.append(
                f"- **{side['label']}** ({side['claim_count']}c/{side['distinct_visible_origins']}orig): "
                f"`{rep['short_ref']}` {rep['provenance'] or 'none'} "
                f"{rep['author'].get('kind', 'unknown')} `{sanitize_inline(rep['author'].get('actor', 'unknown'))}` "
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
        if reps:
            if stage == 0:
                lines.append(f"- Repeated occurrences ({len(reps)} additional):")
                for r in reps:
                    lines.append("  " + _claim_md_line(r, max_quote=qcap, include_sources=True))
            elif stage in (1, 2):
                refs = ", ".join(f"`{r['short_ref']}`" for r in reps)
                lines.append(f"- +{len(reps)} repeated claim(s) collapsed: {refs}")
                omitted_reps += len(reps)
            else:
                lines.append(f"- +{len(reps)} repeated claim(s) omitted for budget (same core claim)")
                omitted_reps += len(reps)
        if side["origins"]:
            orig_strs = []
            for o in side["origins"]:
                if o["kind"] == "note":
                    orig_strs.append(f"`{o['vault']}:{o['note']}`")
                else:
                    orig_strs.append(f"`{o.get('anchor') or o['repo']}` (drift:{o.get('drift')})")
            lines.append("- Origins: " + ", ".join(orig_strs))
    lines.append("")

    # 5. Shared sources & flaws
    if shared or fr["source_caveats"]:
        lines.append("## Shared Sources" if minimal else "## Shared Sources and Source Caveats")
        for ss in shared:
            label = f"`{ss['vault']}:{ss['note']}`" if ss["kind"] == "note" else f"`{ss.get('anchor') or ss['repo']}`"
            flag = " **CHALLENGED/FLAWED**" if ss["flaw_flagged"] else ""
            lines.append(f"- Shared by {', '.join(ss['cited_by_sides'])}: {label}{flag}")
            for ch in ss["challenges"]:
                cref = f"`{ch['vault']}:{ch['note']}:{ch['line']} #^{ch['line_id']}`"
                if minimal:
                    lines.append(f"  - Flaw {cref} ({ch['category']})")
                    quotes_trimmed += 1
                else:
                    ctxt = ch["text"]
                    if qcap and qcap > 0:
                        ctxt, cut = truncate_text(ctxt, max(qcap, 72))
                        quotes_trimmed += int(cut)
                    lines.append(f"  - Challenge {cref} ({ch['category']}, {ch['provenance'] or 'no-provenance'}): {md_code(ctxt)}")
        if not minimal:
            for sc in fr["source_caveats"]:
                src = sc["source"]
                slabel = f"`{src['vault']}:{src['note']}`" if src["kind"] == "note" else f"`{src.get('anchor') or src['repo']}`"
                for ch in sc["challenges"]:
                    cref = f"`{ch['vault']}:{ch['note']}:{ch['line']} #^{ch['line_id']}`"
                    ctxt = ch["text"]
                    if qcap and qcap > 0:
                        ctxt, cut = truncate_text(ctxt, max(qcap, 72))
                        quotes_trimmed += int(cut)
                    lines.append(f"- Caveat on {slabel} at {cref}: {md_code(ctxt)}")
        lines.append("")

    # 6. Withdrawn / superseded claims
    if withdrawn:
        lines.append("## Withdrawn" if minimal else "## Withdrawn or Superseded Claims")
        for w in withdrawn:
            wref = f"`{w['vault']}:{w['note']}:{w['line']} #^{w['line_id']}`"
            extra = f"ended {w['ended_on']}" if w.get("ended_on") else (
                "superseded by " + ", ".join(f"`#^{b['line_id']}`" for b in w.get("superseded_by") or [])
                if w.get("superseded_by") else w["reason"]
            )
            if compact:
                lines.append(f"- {wref} ({extra})")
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
        lines.append("- Gaps: " + ", ".join(f"`{g['code']}`" for g in cov["gaps"]))
    if cov["missing_or_inaccessible_sources"]:
        if minimal:
            lines.append(f"- Missing/inaccessible sources: {len(cov['missing_or_inaccessible_sources'])}")
        else:
            ms = ", ".join(
                f"{md_code(m['target'])} (cited by `{m['cited_by']}`)"
                for m in cov["missing_or_inaccessible_sources"]
            )
            lines.append(f"- Missing/inaccessible sources (distinct from negative result): {ms}")
    if cov["no_evidence_claims"]:
        lines.append("- Claims with no recorded evidence: " + ", ".join(f"`{c}`" for c in cov["no_evidence_claims"]))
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
            lines.append(f"  - `{n['vault']}:{n['note']}` ({n['kind']}) `{n['checksum']}`")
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
        # Compact sources to essential fields
        c["sources"] = [
            {"target": s["target"], "resolved": s["resolved"], **({"at": s["at"]} if s.get("at") else {})}
            for s in c.get("sources") or []
        ]
        c["author"] = {"actor": c["author"]["actor"], "kind": c["author"]["kind"]}
    if level >= 4:
        # Minimal inspectable reference (note checksum lives in freshness.notes)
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
        return ref
    return c


def fit_json(packet, md_digest, md_bytes, md_meta, json_budget):
    """Serialize JSON strictly within `json_budget` UTF-8 bytes or raise BudgetError."""
    if not MIN_BUDGET <= json_budget <= MAX_BUDGET:
        raise PacketError(f"JSON budget must be between {MIN_BUDGET} and {MAX_BUDGET} bytes")

    def build_candidate(level, compact_fmt):
        p = copy.deepcopy(packet)
        p["freshness"]["markdown_digest"] = md_digest
        p["budget"] = {
            "markdown_limit_bytes": None,
            "markdown_used_bytes": md_bytes,
            "json_limit_bytes": json_budget,
        }
        omitted_reps = 0
        quotes_trimmed = 0
        details_trimmed = level > 0

        if level >= 1:
            # Collapse repetitions beyond each side's strongest representative into compact refs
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

            # Compact shared sources, withdrawn, questions, authority, actions
            for ss in p["factual_resolution"]["shared_sources"]:
                if level >= 2:
                    for ch in ss["challenges"]:
                        if level >= 4:
                            ch.pop("text", None)
                            ch.pop("sources", None)
                            ch.pop("anchors", None)
                            ch["text_omitted_for_budget"] = True
                        else:
                            ch["text"], cut = truncate_text(ch["text"], 96 if level == 2 else 48)
                            quotes_trimmed += int(cut)
                            ch["author"] = {"actor": ch["author"]["actor"], "kind": ch["author"]["kind"]}
            if level >= 2:
                p["factual_resolution"]["source_caveats"] = []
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
                    {"vault": a["vault"], "note": a["note"], "line": a["line"], "line_id": a["line_id"]}
                    for a in p["operational_choice"]["related_actions"]
                ]
                p["authority"]["requirements"] = [
                    {
                        "vault": a["vault"],
                        "note": a["note"],
                        "line": a["line"],
                        "line_id": a["line_id"],
                        "provenance": a["provenance"],
                        **({} if level >= 4 else {"text": truncate_text(a["text"], 96 if level == 2 else 48)[0]}),
                    }
                    for a in p["authority"]["requirements"]
                ]
            if level >= 3:
                p["access"].pop("boundary_notice", None)
                p["publication"].pop("notice", None)
                p["factual_resolution"].pop("notice", None)
                p["operational_choice"].pop("separation_notice", None)
                p["authority"].pop("notice", None)
                # Keep freshness.active_claims compact while retaining every needed verification field
                for ac in p["freshness"]["active_claims"]:
                    ac.pop("checksum", None)
                    ac.pop("side_id", None)
            if level >= 4:
                # Minimal open_question/choice text if very long
                oq = p["factual_resolution"]["open_question"]
                oq["text"], cut = truncate_text(oq["text"], 80)
                quotes_trimmed += int(cut)
                if p["operational_choice"].get("requested"):
                    p["operational_choice"]["requested"], cut = truncate_text(
                        p["operational_choice"]["requested"], 80
                    )
                    quotes_trimmed += int(cut)
                # Keep only representative active_claims in freshness if repetitions were omitted
                if omitted_reps:
                    rep_ids = {
                        (s["representative"]["vault"], s["representative"]["note"], s["representative"]["line_id"])
                        for s in p["factual_resolution"]["sides"]
                    }
                    p["freshness"]["active_claims"] = [
                        ac for ac in p["freshness"]["active_claims"]
                        if (ac["vault"], ac["note"], ac["line_id"]) in rep_ids
                    ]
            if level >= 5:
                # Ultra-compact JSON tier: drop empty optional keys while preserving
                # every required invariant and full freshness verification metadata.
                for side in p["factual_resolution"]["sides"]:
                    for drop_k in ("label", "endorsement_count", "replaces_objection", "repetitions"):
                        side.pop(drop_k, None)
                    if not side.get("missing_sources"):
                        side.pop("missing_sources", None)
                for ac in p["freshness"]["active_claims"]:
                    ac.pop("valid_to", None)
                    ac.pop("state", None)
                    if ac.get("unresolved_source_count", 0) == 0:
                        ac.pop("resolved_source_count", None)
                        ac.pop("unresolved_source_count", None)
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
                if not p["freshness"].get("shared_source_notes"):
                    p["freshness"].pop("shared_source_notes", None)
                p["target"].pop("checksum", None)
                if p["target"].get("line_id") is None:
                    p["target"].pop("line_id", None)
                p["access"].pop("identity_trust", None)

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
    json_obj, json_text, json_bytes = fit_json(raw_packet, md_digest, md_bytes, md_meta, json_budget)
    # Re-stamp markdown_limit_bytes cleanly if space allows (already reserved as None -> int)
    if json_obj.get("budget") is not None:
        trial = copy.deepcopy(json_obj)
        trial["budget"]["markdown_limit_bytes"] = md_budget
        compact = not json_text.startswith("{\n")
        trial_text = (
            json.dumps(trial, sort_keys=True, separators=(",", ":")) + "\n"
            if compact else json.dumps(trial, sort_keys=True, indent=2) + "\n"
        )
        if len(trial_text.encode("utf-8")) <= json_budget:
            json_obj, json_text, json_bytes = trial, trial_text, len(trial_text.encode("utf-8"))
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


def validate_saved_packet(packet_path, markdown_path=None):
    """Strictly validate a saved JSON packet (and optional Markdown companion)."""
    try:
        raw = read_regular_file(packet_path, MAX_PACKET_FILE_BYTES)
        data = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None, "packet_invalid_or_unreadable"

    if not isinstance(data, dict) or data.get("version") != PACKET_VERSION:
        return None, "unsupported_packet_version"
    fresh = data.get("freshness")
    if not isinstance(fresh, dict):
        return None, "missing_freshness_manifest"
    gen_on = fresh.get("generated_on")
    if not isinstance(gen_on, str) or not DAY_RE.fullmatch(gen_on):
        return None, "invalid_generated_on"
    md_digest = fresh.get("markdown_digest")
    if md_digest is not None and not SHA256_RE.fullmatch(md_digest):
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
            or not SHA256_RE.fullmatch(n.get("checksum", ""))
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
            or not LINE_ID_RE.fullmatch(ac.get("line_id", ""))
        ):
            return None, "invalid_active_claim_entry"

    if markdown_path is not None:
        if md_digest is None:
            return None, "packet_missing_markdown_digest"
        try:
            md_raw = read_regular_file(markdown_path, MAX_BUDGET)
        except (OSError, ValueError):
            return None, "markdown_unreadable"
        if sha256_digest(md_raw) != md_digest:
            return None, "markdown_digest_mismatch"

    return data, None


def check_freshness(client, packet_path, markdown_path=None, check_day=None):
    """Verify whether a saved review packet is still fresh before reuse.

    Returns a dict with `status` in {'fresh', 'stale', 'unverifiable'}.
    Access boundaries are preserved: a missing note and an inaccessible vault both
    yield `unverifiable` with identical wording.
    """
    check_day = check_day or datetime.date.today().isoformat()
    data, err = validate_saved_packet(packet_path, markdown_path)
    if err is not None:
        return {
            "status": "unverifiable",
            "checked_on": check_day,
            "reason": err,
            "changes": [],
        }

    reader = NoteReader(client)
    fresh = data["freshness"]
    changes = []
    unverifiable_reasons = []

    # 1. Verify every tracked note (derived + source) via caller's own Exograph view.
    loaded_derived = {}
    for entry in fresh["notes"]:
        vault, note, kind, expected_cs = entry["vault"], entry["note"], entry["kind"], entry["checksum"]
        if kind == "source":
            meta = reader.read_source_meta(vault, note)
            if meta is None:
                unverifiable_reasons.append(f"note_unavailable_or_inaccessible:{vault}:{note}")
                continue
            if meta["checksum"] != expected_cs:
                changes.append({
                    "kind": "source_changed",
                    "vault": vault,
                    "note": note,
                    "before": expected_cs,
                    "after": meta["checksum"],
                })
        else:
            loaded = reader.read_note(note, vault)
            if loaded is None:
                unverifiable_reasons.append(f"note_unavailable_or_inaccessible:{vault}:{note}")
                continue
            loaded_derived[(vault, note)] = loaded
            if loaded.checksum != expected_cs:
                changes.append({
                    "kind": "note_checksum_changed",
                    "vault": vault,
                    "note": note,
                    "before": expected_cs,
                    "after": loaded.checksum,
                })

    if reader.gaps:
        for g in reader.gaps:
            unverifiable_reasons.append(f"incomplete_read:{g['code']}")

    if unverifiable_reasons:
        return {
            "status": "unverifiable",
            "checked_on": check_day,
            "reason": "unable_to_verify_all_records",
            "details": sorted(set(unverifiable_reasons)),
            "changes": changes,
        }

    # Build quick lookup maps from freshly loaded derived notes.
    all_records = {}
    records_by_id = {}
    for loaded in loaded_derived.values():
        for rec in loaded.lines:
            all_records[rec.key] = rec
            records_by_id.setdefault(rec.id_key, []).append(rec)

    # 2. Check each tracked active claim for withdrawal, supersession, expiry, removal,
    #    cross-note replacements/contradictions, source resolution changes, or anchor drift.
    tracked_anchors = {a["anchor"]: a for a in fresh.get("code_anchors") or []}
    for ac in fresh["active_claims"]:
        vault, note, line_id = ac["vault"], ac["note"], ac["line_id"]
        loaded = loaded_derived.get((vault, note))
        if loaded is None:
            unverifiable_reasons.append(f"note_unavailable_or_inaccessible:{vault}:{note}")
            continue
        matches = loaded.by_id.get(line_id, [])
        if not matches:
            changes.append({
                "kind": "claim_removed",
                "vault": vault,
                "note": note,
                "line_id": line_id,
            })
            continue
        rec = matches[0]

        # Check time-based window on check_day (both ended and not-yet-active)
        if rec.start is not None and rec.start > check_day:
            changes.append({
                "kind": "claim_not_yet_active",
                "vault": vault,
                "note": note,
                "line_id": line_id,
                "starts_on": rec.start,
            })
        if rec.own_end and rec.valid_to is not None and rec.valid_to <= check_day:
            changes.append({
                "kind": "claim_ended",
                "vault": vault,
                "note": note,
                "line_id": line_id,
                "ended_on": rec.valid_to,
            })

        # Check supersession (both same-note and cross-note via obs["superseded_by"] + incoming links!)
        sup_by = rec.obs.get("superseded_by") or []
        if sup_by:
            # Load any cross-note superseding note to verify if a confirmed replacement is in force on check_day.
            active_sup = []
            for sb in sup_by:
                sb_v, sb_n, sb_lid = sb.get("vault"), sb.get("note"), sb.get("line_id")
                sb_loaded = loaded_derived.get((sb_v, sb_n)) or reader.read_note(sb_n, sb_v)
                if sb_loaded is None:
                    active_sup.append(sb_lid)
                    continue
                for srec in sb_loaded.by_id.get(sb_lid, []):
                    is_confirmed = srec.provenance == "stated"
                    if ac.get("state") == "unverified_replacement" and not is_confirmed:
                        continue
                    if srec.start is None or srec.start <= check_day:
                        active_sup.append(sb_lid)
            if active_sup:
                changes.append({
                    "kind": "claim_superseded",
                    "vault": vault,
                    "note": note,
                    "line_id": line_id,
                    "superseded_by": sorted(set(active_sup)),
                })

        # Check incoming links for new cross-note supersedes/contradicts on this claim.
        in_edges = reader.links(vault, note, line_id, direction="in", kinds=("relation",))
        if reader.gaps:
            unverifiable_reasons.extend(f"incomplete_links:{g['code']}" for g in reader.gaps)
        for edge in in_edges:
            if edge.get("name") in ("supersedes", "contradicts"):
                frm = edge.get("from") or {}
                if (frm.get("vault"), frm.get("note")) not in loaded_derived:
                    changes.append({
                        "kind": f"new_cross_note_{edge['name']}",
                        "vault": vault,
                        "note": note,
                        "line_id": line_id,
                        "from": f"{frm.get('vault')}:{frm.get('note')}#^{frm.get('line_id')}",
                    })

    # 2b. Also check note-level incoming links on tracked derived notes (covers any claims omitted for budget).
    for (dv, dn) in sorted(loaded_derived):
        note_in_edges = reader.links(dv, dn, None, direction="in", kinds=("relation",))
        for edge in note_in_edges:
            if edge.get("name") in ("supersedes", "contradicts"):
                frm = edge.get("from") or {}
                if (frm.get("vault"), frm.get("note")) not in loaded_derived:
                    changes.append({
                        "kind": f"new_cross_note_{edge['name']}",
                        "vault": dv,
                        "note": dn,
                        "line_id": (edge.get("to") or {}).get("line_id"),
                        "from": f"{frm.get('vault')}:{frm.get('note')}#^{frm.get('line_id')}",
                    })

        # Check source resolution count change (e.g. previously missing source appeared or vanished).
        res_now = sum(1 for s in rec.obs.get("sources") or [] if s.get("resolved"))
        unres_now = sum(1 for s in rec.obs.get("sources") or [] if not s.get("resolved"))
        if (
            "resolved_source_count" in ac
            and (res_now != ac["resolved_source_count"] or unres_now != ac.get("unresolved_source_count", 0))
        ):
            changes.append({
                "kind": "source_resolution_changed",
                "vault": vault,
                "note": note,
                "line_id": line_id,
            })

        # Check code anchor drift changes
        for anc in rec.obs.get("anchors") or []:
            prev_anc = tracked_anchors.get(anc["anchor"])
            if prev_anc is not None and (
                anc.get("drift") != prev_anc.get("drift") or anc.get("head") != prev_anc.get("head")
            ):
                changes.append({
                    "kind": "anchor_drifted",
                    "anchor": anc["anchor"],
                    "before": prev_anc.get("drift"),
                    "after": anc.get("drift"),
                })

    # 3. Check if any previously upcoming claim in loaded derived notes became active on check_day.
    gen_on = fresh["generated_on"]
    if check_day > gen_on:
        for loaded in loaded_derived.values():
            for rec in loaded.lines:
                if rec.start is not None and gen_on < rec.start <= check_day:
                    changes.append({
                        "kind": "upcoming_became_active",
                        "vault": rec.vault,
                        "note": rec.note,
                        "line_id": rec.line_id,
                        "starts_on": rec.start,
                    })

    # 4. Check shared sources for newly added incoming caveat/warning/contradiction notes.
    for ss in fresh.get("shared_source_notes") or []:
        sv, sn = ss["vault"], ss["note"]
        in_edges = reader.links(sv, sn, None, direction="in", kinds=("relation",))
        for edge in in_edges:
            if edge.get("name") != "src":
                continue
            frm = edge.get("from") or {}
            fv, fn = frm.get("vault"), frm.get("note")
            if fv and fn and (fv, fn) not in loaded_derived:
                floaded = reader.read_note(fn, fv)
                if floaded is None:
                    continue
                for frec in floaded.by_id.get(frm.get("line_id"), []):
                    if frec.category in CHALLENGE_CATEGORIES or frec.category == "contradiction":
                        changes.append({
                            "kind": "new_source_challenge",
                            "source": f"{sv}:{sn}",
                            "by": frec.short_ref(),
                        })

    if unverifiable_reasons or reader.gaps:
        return {
            "status": "unverifiable",
            "checked_on": check_day,
            "reason": "unable_to_verify_all_records",
            "details": sorted(set(unverifiable_reasons + [f"gap:{g['code']}" for g in reader.gaps])),
            "changes": changes,
        }

    # Deduplicate changes deterministically.
    unique_changes = []
    seen_c = set()
    for c in changes:
        ck = json.dumps(c, sort_keys=True)
        if ck not in seen_c:
            seen_c.add(ck)
            unique_changes.append(c)

    if unique_changes:
        return {
            "status": "stale",
            "checked_on": check_day,
            "generated_on": gen_on,
            "changes": unique_changes,
            "notice": "Underlying records changed; regenerate the review packet before acting.",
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


def make_client(args):
    if getattr(args, "replay", None):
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
        "No automatic publication: Exograph is not modified and nothing is sent over the network.",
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

    if args.approve and not (args.out_md or args.out_json):
        print("dispute_packet: --approve requires --out-md and/or --out-json", file=stderr)
        return 2

    for path in (args.out_md, args.out_json):
        if path and os.path.lexists(path):
            print(f"dispute_packet: {path} already exists; nothing was written.", file=stderr)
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
        print(f"dispute_packet: {exc}", file=stderr)
        return 1
    except PacketError as exc:
        print(f"dispute_packet: {exc}", file=stderr)
        return 2

    if not args.out_md and not args.out_json:
        if args.format == "markdown":
            stdout.write(built["markdown"])
        elif args.format == "json":
            stdout.write(built["json_text"])
        else:
            print(render_preview(built), file=stdout)
            print(
                f"To save local files, rerun with --out-md <file.md> --out-json <file.json> "
                f"(or add --approve {built['pair_digest']}).",
                file=stdout,
            )
        return 0

    if args.approve and args.approve != built["pair_digest"]:
        print(
            "Not written. Current packet digest does not match --approve:\n"
            f"  approved: {args.approve}\n"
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

    written_paths = []
    try:
        if args.out_md:
            write_new_file(args.out_md, built["markdown"].encode("utf-8"))
            written_paths.append(args.out_md)
        if args.out_json:
            write_new_file(args.out_json, built["json_text"].encode("utf-8"))
            written_paths.append(args.out_json)
    except BaseException as exc:
        for p in written_paths:
            try:
                os.unlink(p)
            except OSError:
                pass
        print(f"dispute_packet: write failed: {exc}", file=stderr)
        return 2

    print("Wrote local review packet: " + ", ".join(written_paths), file=stdout)
    return 0


def cmd_check(args, stdout=None, stderr=None):
    stdout = stdout or sys.stdout
    stderr = stderr or sys.stderr
    try:
        client = make_client(args)
        report = check_freshness(client, args.packet, args.markdown, args.on)
    except PacketError as exc:
        print(f"dispute_packet: {exc}", file=stderr)
        return 2

    if args.json:
        print(json.dumps(report, sort_keys=True, indent=2), file=stdout)
    else:
        print(f"Freshness: {report['status'].upper()} (checked on {report['checked_on']})", file=stdout)
        if report.get("reason"):
            print(f"Reason: {report['reason']}", file=stdout)
        for detail in report.get("details") or []:
            print(f"  - {detail}", file=stdout)
        for ch in report.get("changes") or []:
            print("  - " + json.dumps(ch, sort_keys=True), file=stdout)
        if report.get("notice"):
            print(report["notice"], file=stdout)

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
    b.add_argument("--vault", help="vault id (e.g. team/harbor, org)")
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
    c.add_argument("--on", type=valid_day, default=datetime.date.today().isoformat(),
                   help="check date YYYY-MM-DD (default: today)")
    c.add_argument("--json", action="store_true", help="emit JSON freshness report")

    args = parser.parse_args(argv)
    if args.root and not args.actor:
        parser.error("--root requires --as")
    if args.replay and (args.actor or args.parents):
        parser.error("--replay has a fixed caller; do not pass --as or --for")
    if args.command == "build":
        if args.vault is not None and not valid_vault(args.vault):
            parser.error(f"invalid --vault {args.vault!r}")
        if args.line_id is not None and not LINE_ID_RE.fullmatch(args.line_id):
            parser.error("--line-id must be 12 lowercase hex digits")
    return args


def main(argv=None, stdin=None, stdout=None, stderr=None):
    args = parse_args(argv)
    if args.command == "build":
        return cmd_build(args, stdin=stdin, stdout=stdout, stderr=stderr)
    return cmd_check(args, stdout=stdout, stderr=stderr)


if __name__ == "__main__":
    sys.exit(main())
