#!/usr/bin/env python3
"""Scoped read-only report prioritizing expiring assumptions by downstream decisions.

Consumes only Exograph's existing read-only MCP tools (`status`, `search`, `read`,
`links`) over stdio. Never writes to the vault, syncs, fetches, or invalidates
observations automatically. See README.md.
"""

import argparse
from collections import deque
import datetime
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import threading
import time

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO / "eval"))
import mcp  # noqa: E402

SESSION_TIMEOUT_SECONDS = 120
START_WAIT_SECONDS = 10

DEFAULT_WINDOW_DAYS = 30
DEFAULT_ASSUMPTION_KINDS = ("assumption", "estimate")
DEFAULT_MAX_CANDIDATES = 200
DEFAULT_MAX_SEARCH_PAGES = 20
DEFAULT_SEARCH_PAGE_SIZE = 100
DEFAULT_MAX_DEPTH = 5
DEFAULT_MAX_VISITS = 64
DEFAULT_MAX_TOTAL_VISITS = 500
DEFAULT_MAX_READS = 256
DEFAULT_MAX_LINK_PAGES = 4
DEFAULT_LINK_PAGE_SIZE = 100
DEFAULT_MAX_READ_PAGES = 4
DEFAULT_READ_PAGE_LINES = 2000
MAX_SUPERSESSION_DEPTH = 16
MAX_SUPERSESSION_EXPAND = 200

ISO_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DATE_PART_RE = re.compile(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$")
EFFECTIVE_VALID_RE = re.compile(
    r"@effective(?::(\d{4}(?:-\d{2}(?:-\d{2})?)?)\b"
    r"|\[(\d{4}(?:-\d{2}(?:-\d{2})?)?),[ \t]*(\d{4}(?:-\d{2}(?:-\d{2})?)?)?\))"
)
EFFECTIVE_ANY_RE = re.compile(r"@effective(?:[\[(][^\s]*?(?:\)|(?=\s|$))|:[^\s.,;)\]]*)")
# Exhaustive discovery superset for malformed colon-form @effective tokens without
# matching valid open-ended @effective:YYYY[-MM[-DD]] lines in high-volume vaults
# (valid Feb 29 leap-day matches are filtered in `_run_search` before charging
# `max_candidates`).
EFFECTIVE_MALFORMED_COLON_SEARCH_RE = (
    r"@effective:(?:[^0-9]|$|[0-9]{1,3}(?:[^0-9]|$)|[0-9]{5}|0000"
    r"|[0-9]{4}[^0-9\s.,;)\]-]"
    r"|[0-9]{4}-(?:[^0-9]|$)|[0-9]{4}-[0-9](?:[^0-9]|$)|[0-9]{4}-[0-9]{3}"
    r"|[0-9]{4}-(?:00|1[3-9]|[2-9][0-9])"
    r"|[0-9]{4}-[0-9]{2}[^0-9\s.,;)\]-]"
    r"|[0-9]{4}-[0-9]{2}-(?:[^0-9]|$)|[0-9]{4}-[0-9]{2}-[0-9](?:[^0-9]|$)|[0-9]{4}-[0-9]{2}-[0-9]{3}"
    r"|[0-9]{4}-[0-9]{2}-(?:00|3[2-9]|[4-9][0-9])"
    r"|[0-9]{4}-02-(?:29|30|31)|[0-9]{4}-(?:04|06|09|11)-31"
    r"|[0-9]{4}-[0-9]{2}-[0-9]{2}[^\s.,;)\]])"
)
# The parser removes metadata and normalizes Unicode whitespace before matching.
# Search the raw line broadly, then apply the same parser before charging a candidate.
# Match the parser's IGNORECASE independently of the server's case_sensitive default.
REVIEW_SEARCH_RE = r"(?i)rev[iİı]ew.*by"
REVIEW_COLON_RE = re.compile(
    r"\breview(?:[-_]|[ \t]+)by:(?:[ \t]*([^\s,;)\]]+))?", re.IGNORECASE
)
REVIEW_SPACE_DATE_RE = re.compile(
    r"\breview(?:[-_]|[ \t]+)by[ \t]+(\d{4}[^\s,;)\]]*)",
    re.IGNORECASE,
)

# Exograph Contract §4.2 metadata tokens stripped before parsing body review markers.
METADATA_TOKENS = (
    re.compile(r"src:\[\[[^\]]*\]\](?: @m\d+| @\d{4}(?:-\d\d){0,2}| p\.\d+)?"),
    re.compile(r"\[\[[^\]]*\]\]"),
    re.compile(r"code://\S+"),
    re.compile(r"\(by:[^)]*\)"),
    re.compile(r"\(unsourced - owner fiat, [^)]*\)"),
    re.compile(r"#(?:stated|inferred|hunch)\b"),
)

RELATION_ORDER = {
    "mentions": 0,
    "endorses": 1,
    "note_mentions": 2,
    "note_src": 3,
    "reason_for": 4,
    "supersedes": 5,
}

DISCLAIMER = (
    "Read-only review report. Approaching deadlines, past end dates, and unknown "
    "validity do not automatically invalidate or supersede any observation or decision."
)


class Unavailable(Exception):
    """The report cannot be produced safely (server, auth, or scope failure)."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def was_cut(value):
    """Whether any object in an MCP response reports `cut: true` (Contract §3.2)."""
    if isinstance(value, dict):
        return value.get("cut") is True or any(was_cut(v) for v in value.values())
    if isinstance(value, list):
        return any(was_cut(v) for v in value)
    return False


def split_lines(text):
    """Split note text the way Exograph counts lines (LF only, stripping trailing CR)."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines = lines[:-1]
    return [line[:-1] if line.endswith("\r") else line for line in lines]


def line_id_of(raw_line):
    """Contract §4.4: first 12 hex digits of SHA-256 without leading `- ` or trailing space."""
    body = re.sub(r"^\s*- ", "", raw_line).rstrip()
    return hashlib.sha256(body.encode("utf-8", "surrogatepass")).hexdigest()[:12]


def ref_of(key):
    return f"{key[0]}:{key[1]}#^{key[2]}"


def key_of(loc):
    return (loc["vault"], loc["note"], loc["line_id"])


def usable_note_loc(loc):
    check = mcp.Check(detailed=True)
    check.note_loc(loc, "loc")
    # Errors can quote untrusted fields. Never include them in report diagnostics.
    return not check.errors and bool(loc["note"].strip())


def checked_sources(sources):
    """Accept only the scalar citation fields of ObsLine.sources (contract §3.2)."""
    if not isinstance(sources, list):
        raise Unavailable("sources_malformed", "invalid observation citations")
    checked = []
    for source in sources:
        if (
            not isinstance(source, dict)
            or source.keys() - {"target", "resolved", "at"}
            or not isinstance(source.get("target"), str)
            or not isinstance(source.get("resolved"), bool)
            or ("at" in source and not isinstance(source["at"], str))
        ):
            raise Unavailable("sources_malformed", "invalid observation citation")
        checked.append(dict(source))
    return checked


def observation_numbers(lines):
    """Find potential missing metadata across page boundaries, excluding fenced examples."""
    start = 0
    if lines and lines[0].lstrip("\ufeff").rstrip() == "---":
        start = next((i + 1 for i in range(1, len(lines)) if lines[i].rstrip() in ("---", "...")), 0)
    fence = None
    for i in range(start, len(lines)):
        line = lines[i].lstrip()
        if fence:
            if line.startswith(fence) and not line.rstrip().strip(fence[0]):
                fence = None
            continue
        marker = re.match(r"`{3,}|~{3,}", line)
        if marker and (line[0] == "~" or "`" not in line[marker.end():]):
            fence = marker.group()
            continue
        if line.startswith("- ["):
            category, _, body = line[3:].partition("]")
            if category.strip() and category not in ("x", "X", "-") and body.startswith(" ") and body.strip():
                yield i + 1


def parse_exact_day(value):
    """Parse a strict YYYY-MM-DD calendar date, returning datetime.date or None."""
    if not isinstance(value, str) or not ISO_DAY_RE.fullmatch(value):
        return None
    try:
        return datetime.date.fromisoformat(value)
    except ValueError:
        return None


def parse_contract_date(value):
    """Parse a Contract §4.2 date (YYYY | YYYY-MM | YYYY-MM-DD) to (first_day, precision).

    Returns (None, None) when invalid.
    """
    if not isinstance(value, str):
        return None, None
    match = DATE_PART_RE.fullmatch(value)
    if not match:
        return None, None
    year = int(match.group(1))
    month = int(match.group(2)) if match.group(2) is not None else 1
    day = int(match.group(3)) if match.group(3) is not None else 1
    precision = "day" if match.group(3) is not None else ("month" if match.group(2) is not None else "year")
    try:
        return datetime.date(year, month, day), precision
    except ValueError:
        return None, None


def strip_for_body(raw_line):
    """Return observation text without category, @effective, metadata tokens, or closing date."""
    text = re.sub(r"^\s*- \[[^\]]*\] ", "", raw_line.strip())
    text = EFFECTIVE_VALID_RE.sub(" ", text)
    text = re.sub(r"\(\d{4}(?:-\d\d){0,2}\)\s*$", "", text)
    for pattern in METADATA_TOKENS:
        text = pattern.sub(" ", text)
    return " ".join(text.split())


def strip_metadata_keep_effective(raw_line):
    """Strip citations, links, anchors, stamps, and closing date, keeping @effective tokens."""
    text = re.sub(r"^\s*- \[[^\]]*\] ", "", raw_line.strip())
    text = re.sub(r"\(\d{4}(?:-\d\d){0,2}\)\s*$", "", text)
    for pattern in METADATA_TOKENS:
        text = pattern.sub(" ", text)
    return text


def excerpt_of(raw_line, limit=160):
    body = strip_for_body(raw_line)
    if len(body) <= limit:
        return body
    return body[: limit - 3] + "..."


def parse_effective_tokens(raw_line):
    """Parse explicit `@effective` syntax from the raw observation text.

    Returns dict with keys:
      - has_token: bool (whether any `@effective` token appeared outside metadata)
      - from_date: datetime.date | None
      - to_date: datetime.date | None (exclusive, only when explicitly written)
      - to_raw: str | None
      - to_precision: str | None
      - malformed: str | None (reason if malformed or inverted)
    """
    cleaned = strip_metadata_keep_effective(raw_line)
    raw_matches = list(EFFECTIVE_ANY_RE.finditer(cleaned))
    if not raw_matches:
        return {
            "has_token": False,
            "from_date": None,
            "to_date": None,
            "to_raw": None,
            "to_precision": None,
            "malformed": None,
        }
    valid_matches = list(EFFECTIVE_VALID_RE.finditer(cleaned))
    # Contract §4.2: the last valid @effective token wins; if any @effective[...] appears
    # after the last valid token or none are valid, flag malformed.
    last_valid = None
    for match in valid_matches:
        start_raw = match.group(1) or match.group(2)
        end_raw = match.group(3)
        from_date, _ = parse_contract_date(start_raw)
        if from_date is None:
            continue
        if end_raw is not None:
            to_date, to_prec = parse_contract_date(end_raw)
            if to_date is None:
                continue
        else:
            to_date, to_prec = None, None
        last_valid = (match.start(), match.end(), from_date, to_date, end_raw, to_prec)

    if last_valid is None:
        return {
            "has_token": True,
            "from_date": None,
            "to_date": None,
            "to_raw": None,
            "to_precision": None,
            "malformed": "malformed_effective_token",
        }

    _, _, from_date, to_date, end_raw, to_prec = last_valid
    # Flag if there is an unparsed @effective[...] or @effective(...) token in the line
    # and no valid @effective superseded it after its span.
    for raw_match in raw_matches:
        if raw_match.start() >= last_valid[1] or (
            raw_match.start() == last_valid[0] and raw_match.end() > last_valid[1]
        ):
            return {
                "has_token": True,
                "from_date": None,
                "to_date": None,
                "to_raw": None,
                "to_precision": None,
                "malformed": "malformed_effective_token",
            }
    if to_date is not None and from_date >= to_date:
        return {
            "has_token": True,
            "from_date": from_date,
            "to_date": to_date,
            "to_raw": end_raw,
            "to_precision": to_prec,
            "malformed": "inverted_effective_range",
        }
    return {
        "has_token": True,
        "from_date": from_date,
        "to_date": to_date,
        "to_raw": end_raw,
        "to_precision": to_prec,
        "malformed": None,
    }


def parse_review_deadlines(raw_line):
    """Parse explicit review deadline markers from observation body text.

    Recognizes:
      - `review-by: <token>`, `review_by: <token>`, `review by: <token>` (case-insensitive)
      - `review by <YYYY[-MM[-DD]]>` / `review-by <YYYY[-MM[-DD]]>` (date-shaped tokens)
    Ignores ordinary prose like "review by Alice" and ignores metadata/citations.

    Returns dict:
      - date: datetime.date | None
      - raw: str | None
      - issue: str | None (reason when a marker exists but is invalid/imprecise/conflicting)
    """
    body = strip_for_body(raw_line)
    # Collect spans from colon-form first, then space-date form outside colon spans.
    colon_spans = []
    tokens = []
    for match in REVIEW_COLON_RE.finditer(body):
        colon_spans.append((match.start(), match.end()))
        raw_val = match.group(1)
        token = raw_val.rstrip(".,;:!?") if raw_val is not None else ""
        tokens.append((match.start(), token))
    for match in REVIEW_SPACE_DATE_RE.finditer(body):
        if any(s <= match.start() < e for s, e in colon_spans):
            continue
        token = match.group(1).rstrip(".,;:!?")
        tokens.append((match.start(), token))
    if not tokens:
        return {"date": None, "raw": None, "issue": None}
    tokens.sort(key=lambda item: item[0])

    valid_dates = []
    bad_raw = None
    bad_reason = None
    for _, raw in tokens:
        parsed = parse_exact_day(raw)
        if parsed is not None:
            valid_dates.append((parsed, raw))
        elif re.fullmatch(r"\d{4}(?:-\d{1,2})?", raw):
            bad_raw = raw
            bad_reason = "imprecise_review_deadline"
        else:
            bad_raw = raw
            bad_reason = "invalid_review_deadline"

    if bad_reason is not None and not valid_dates:
        return {"date": None, "raw": bad_raw, "issue": bad_reason}
    distinct = sorted({d for d, _ in valid_dates})
    if len(distinct) > 1 or (bad_reason is not None and valid_dates):
        raw_parts = [d.isoformat() for d in distinct]
        if bad_raw is not None:
            raw_parts.append(bad_raw or "<empty>")
        return {
            "date": None,
            "raw": ", ".join(raw_parts),
            "issue": "conflicting_review_deadlines",
        }
    chosen_date, chosen_raw = valid_dates[0]
    return {"date": chosen_date, "raw": chosen_raw, "issue": None}


class ReadOnlyClient:
    """One read-only stdio MCP session with `exograph serve`.

    Refuses `note_append` locally so this client can never mutate a vault.
    """

    def __init__(self, binary, root, chain, name="expiry-review", version="1", check_shapes=False):
        self.chain = list(chain)
        flags = ["--as", self.chain[-1]] + [x for owner in self.chain[:-1] for x in ("--for", owner)]
        try:
            self.server = mcp.Server(str(binary), str(root), flags, check_shapes=check_shapes)
        except OSError:
            raise Unavailable("server_unavailable", "exograph binary could not be started") from None
        self.timer = threading.Timer(SESSION_TIMEOUT_SECONDS, self.server.proc.kill)
        self.timer.start()
        self.hello = (name, version)

    def __enter__(self):
        try:
            self.server.handshake(*self.hello)
        except Exception:
            self.__exit__(None, None, None)
            raise Unavailable("server_unavailable", "exograph serve failed to initialize") from None
        return self

    def __exit__(self, *_):
        try:
            self.server.close()
        finally:
            try:
                self.server.proc.stdout.close()
            except Exception:
                pass
            self.timer.cancel()

    def call(self, tool, **args):
        if tool == "note_append":
            raise Unavailable("read_only", "read-only client refuses note_append")
        deadline = time.monotonic() + START_WAIT_SECONDS
        while True:
            try:
                ok, body, _ = self.server.call(tool, args)
            except Exception:
                raise Unavailable("server_unavailable", f"MCP protocol failure on {tool}") from None
            if ok:
                return True, body
            code = (body.get("error") or {}).get("code") if isinstance(body, dict) else None
            if code != "not_indexed" or time.monotonic() > deadline:
                return False, body
            time.sleep(0.2)


def display(value):
    """Escape control characters for safe terminal rendering without altering JSON."""
    text = str(value).replace("\\", "\\\\")
    return "".join(ch if ch.isprintable() else repr(ch)[1:-1] for ch in text)


def check_vault_scope(readable_vaults, requested_vaults):
    """Match optional `--vault` filters against readable vaults without probing disk."""
    if not requested_vaults:
        return list(readable_vaults)
    matched = []
    for pattern in requested_vaults:
        hits = [v for v in readable_vaults if fnmatch.fnmatchcase(v, pattern)]
        if not hits:
            raise Unavailable(
                "scope_not_readable",
                "requested vault scope is not readable by this caller",
            )
        for vault in hits:
            if vault not in matched:
                matched.append(vault)
    return sorted(matched)


def compute_window_end(as_of, window_days):
    try:
        return as_of + datetime.timedelta(days=window_days)
    except OverflowError:
        raise ValueError("as_of plus window_days exceeds maximum supported date") from None


class Inspector:
    """Bounded, read-only expiry review over one MCP session."""

    def __init__(self, client, config):
        self.client = client
        self.config = config
        self.as_of = config["as_of"]
        self.window_days = config["window_days"]
        self.window_end = compute_window_end(self.as_of, self.window_days)
        self.assumption_kinds = tuple(config["assumption_kinds"])

        self.readable_vaults = []
        self.scoped_vaults = []
        self.accessed_vaults = set()
        self.notes = {}          # (vault, note) -> parsed note dict | None
        self.checksums = {}      # (vault, note) -> checksum
        self.note_links = {}     # (vault, note, direction) -> (edges, complete)
        self.line_links = {}     # (vault, note, line_id, direction) -> (edges, complete)
        self.role_cache = {}     # correction key -> (original category, original key)
        self.gaps = []
        self._gap_keys = set()
        self.unattributed_note_links = []
        self._unattributed_keys = set()
        self.total_visits = 0
        self.note_reads = 0
        self.beyond_window_count = 0
        self.superseded_covered_count = 0

    def add_gap(self, reason, detail=None, ref=None):
        gap = {"reason": reason}
        if ref is not None:
            gap["ref"] = ref
        if detail is not None:
            gap["detail"] = detail
        sig = json.dumps(gap, sort_keys=True)
        if sig not in self._gap_keys:
            self._gap_keys.add(sig)
            self.gaps.append(gap)

    @staticmethod
    def _is_non_bool_int(value):
        return isinstance(value, int) and not isinstance(value, bool)

    def check_status(self):
        ok, body = self.client.call("status")
        if not ok or not isinstance(body, dict):
            raise Unavailable("status_failed", "status call failed")
        if was_cut(body):
            raise Unavailable("status_cut", "status response was shortened")
        server = body.get("server")
        vault_info = body.get("vault")
        skipped = vault_info.get("skipped") if isinstance(vault_info, dict) else None
        if (
            not isinstance(server, dict)
            or not isinstance(server.get("chain"), list)
            or not isinstance(server.get("vaults"), list)
            or not all(isinstance(v, str) for v in server["vaults"])
            or not isinstance(skipped, dict)
            or not self._is_non_bool_int(skipped.get("unreadable"))
            or not self._is_non_bool_int(skipped.get("oversize"))
        ):
            raise Unavailable("status_malformed", "status response is missing mandatory fields")
        if server.get("config_error"):
            raise Unavailable("config_error", "root configuration has an active error")
        if server["chain"] != self.client.chain:
            raise Unavailable("identity_mismatch", "server identity chain does not match caller")
        vaults = list(server["vaults"])
        if skipped["unreadable"] > 0 or skipped["oversize"] > 0:
            self.add_gap(
                "vault_skipped_files",
                detail=(
                    f"index skipped unreadable={skipped['unreadable']}, "
                    f"oversize={skipped['oversize']}"
                ),
            )
        return vaults

    def _check_revision(self, loc):
        note_key = (loc["vault"], loc["note"])
        checksum = loc.get("checksum")
        if not checksum:
            return
        previous = self.checksums.get(note_key)
        if previous is None:
            self.checksums[note_key] = checksum
        elif previous != checksum:
            self.add_gap("note_changed_during_scan", ref=f"{loc['vault']}:{loc['note']}")

    def load_note(self, vault, note_path):
        """Read a derived note in bounded pages and verify line IDs against text."""
        cache_key = (vault, note_path)
        if cache_key in self.notes:
            return self.notes[cache_key]
        if vault not in self.readable_vaults:
            self.add_gap("note_outside_readable_vaults")
            self.notes[cache_key] = None
            return None
        if self.note_reads >= self.config["max_reads"]:
            self.add_gap("max_reads_reached", ref=f"{vault}:{note_path}")
            return None
        self.note_reads += 1
        self.accessed_vaults.add(vault)

        args = {
            "vault": vault,
            "note": note_path,
            "verbosity": "detailed",
            "max_lines": DEFAULT_READ_PAGE_LINES,
        }
        loc = None
        all_text = []
        all_obs = []
        truncated = False
        had_invalid_obs = False
        expected_first = 1
        for _ in range(self.config["max_read_pages"]):
            ok, body = self.client.call("read", **args)
            if not ok:
                self.add_gap("note_unavailable", ref=f"{vault}:{note_path}")
                self.notes[cache_key] = None
                return None
            if was_cut(body):
                self.add_gap("note_read_cut", ref=f"{vault}:{note_path}")
                self.notes[cache_key] = None
                return None
            if (
                not isinstance(body, dict)
                or not isinstance(body.get("loc"), dict)
                or not isinstance(body.get("text"), str)
                or not isinstance(body.get("truncated"), bool)
                or not isinstance(body.get("vaults"), list)
                or not isinstance(body.get("lines"), list)
            ):
                self.add_gap("note_read_malformed", ref=f"{vault}:{note_path}")
                self.notes[cache_key] = None
                return None
            if vault not in body["vaults"]:
                self.add_gap("note_vault_mismatch", ref=f"{vault}:{note_path}")
                self.notes[cache_key] = None
                return None
            page_loc = body["loc"]
            if (page_loc.get("vault"), page_loc.get("note")) != (vault, note_path):
                self.add_gap("note_target_mismatch", ref=f"{vault}:{note_path}")
                self.notes[cache_key] = None
                return None
            self._check_revision(page_loc)
            if loc is None:
                loc = page_loc
            elif page_loc.get("checksum") != loc.get("checksum"):
                self.add_gap("note_changed_during_scan", ref=f"{vault}:{note_path}")
                self.notes[cache_key] = None
                return None
            page_lines = split_lines(body["text"])
            span = page_loc.get("lines")
            if span is not None:
                if (
                    not isinstance(span, list)
                    or len(span) != 2
                    or not self._is_non_bool_int(span[0])
                    or not self._is_non_bool_int(span[1])
                    or span[0] != expected_first
                    or span[1] < span[0]
                    or len(page_lines) != span[1] - span[0] + 1
                ):
                    self.add_gap("note_span_mismatch", ref=f"{vault}:{note_path}")
                    self.notes[cache_key] = None
                    return None
                first_line = span[0]
                last_line = span[1]
            else:
                # Contract §3.2: an untruncated whole-note read may omit `loc.lines`.
                if expected_first != 1 or body["truncated"]:
                    self.add_gap("note_span_mismatch", ref=f"{vault}:{note_path}")
                    self.notes[cache_key] = None
                    return None
                first_line = 1
                last_line = len(page_lines)
            for obs in body["lines"]:
                obs_loc = obs.get("loc") if isinstance(obs, dict) else None
                if (
                    not isinstance(obs_loc, dict)
                    or obs_loc.get("vault") != vault
                    or obs_loc.get("note") != note_path
                    or obs_loc.get("checksum") != page_loc.get("checksum")
                ):
                    self.add_gap("note_obs_location_mismatch", ref=f"{vault}:{note_path}")
                    had_invalid_obs = True
                    continue
                obs_lines = obs_loc.get("lines")
                if (
                    not isinstance(obs_lines, list)
                    or len(obs_lines) != 2
                    or obs_lines[0] != obs_lines[1]
                    or not self._is_non_bool_int(obs_lines[0])
                ):
                    self.add_gap("note_line_out_of_range", ref=f"{vault}:{note_path}")
                    had_invalid_obs = True
                    continue
                line_num = obs_lines[0]
                offset = line_num - first_line
                if not (0 <= offset < len(page_lines)):
                    self.add_gap("note_line_out_of_range", ref=f"{vault}:{note_path}")
                    had_invalid_obs = True
                    continue
                raw_text = page_lines[offset]
                if line_id_of(raw_text) != obs_loc.get("line_id"):
                    self.add_gap("note_line_id_mismatch", ref=f"{vault}:{note_path}")
                    had_invalid_obs = True
                    continue
                all_obs.append((obs, raw_text))
            all_text.extend(page_lines)
            if not body["truncated"]:
                truncated = False
                break
            next_span = body.get("next")
            if (
                not isinstance(next_span, list)
                or len(next_span) != 2
                or not self._is_non_bool_int(next_span[0])
                or not self._is_non_bool_int(next_span[1])
                or next_span[0] != last_line + 1
                or next_span[1] < next_span[0]
            ):
                self.add_gap("note_span_mismatch", ref=f"{vault}:{note_path}")
                self.notes[cache_key] = None
                return None
            expected_first = next_span[0]
            args["lines"] = next_span
            truncated = True

        if truncated:
            self.add_gap("note_truncated", ref=f"{vault}:{note_path}")

        represented = {obs["loc"]["lines"][0] for obs, _ in all_obs}
        if any(number not in represented for number in observation_numbers(all_text)):
            self.add_gap("note_obs_missing", ref=f"{vault}:{note_path}")
            had_invalid_obs = True

        by_id = {}
        ordered_obs = []
        for obs, raw_text in all_obs:
            ident = obs["loc"]["line_id"]
            if ident not in by_id:
                record = self._build_obs(obs, raw_text)
                by_id[ident] = record
                ordered_obs.append(record)

        parsed = {
            "vault": vault,
            "note": note_path,
            "checksum": loc["checksum"] if loc else None,
            "by_id": by_id,
            "observations": ordered_obs,
            "complete": (not truncated) and (not had_invalid_obs),
        }
        self.notes[cache_key] = parsed
        return parsed

    def _build_obs(self, obs, raw_text):
        loc = obs["loc"]
        eff = parse_effective_tokens(raw_text)
        review = parse_review_deadlines(raw_text)
        author = obs.get("author") or {}
        valid = obs.get("valid") or {}
        superseded_by = []
        for s_loc in obs.get("superseded_by") or []:
            if "note" in s_loc:
                s_vault = s_loc.get("vault")
                if s_vault not in self.readable_vaults:
                    raise Unavailable(
                        "vault_scope_mismatch",
                        "observation referenced an unreadable vault",
                    )
                self.accessed_vaults.add(s_vault)
                self._check_revision(s_loc)
            superseded_by.append(key_of(s_loc))
        return {
            "key": key_of(loc),
            "ref": ref_of(key_of(loc)),
            "vault": loc["vault"],
            "note": loc["note"],
            "line": loc["lines"][0],
            "line_id": loc["line_id"],
            "checksum": loc["checksum"],
            "category": obs["category"],
            "provenance": obs.get("provenance"),
            "author": {
                "actor": author.get("actor"),
                "kind": author.get("kind"),
                "chain": author.get("chain") or ([author["actor"]] if author.get("actor") else []),
            },
            "written": obs.get("written"),
            "date": obs.get("date"),
            "valid": valid,
            "effective": eff,
            "review_deadline": review,
            "sources": checked_sources(obs.get("sources")),
            "unsourced": obs.get("unsourced"),
            "pointers": list(obs.get("pointers") or []),
            "anchors": [
                {"anchor": a["anchor"], "drift": a["drift"], "basis": a["basis"]}
                for a in (obs.get("anchors") or [])
            ],
            "superseded_by": superseded_by,
            "raw_text": raw_text,
            "excerpt": excerpt_of(raw_text),
        }

    def get_obs(self, key):
        note = self.load_note(key[0], key[1])
        if note is None:
            return None
        return note["by_id"].get(key[2])

    def get_cached_obs(self, key):
        note = self.notes.get((key[0], key[1]))
        if note is None:
            return None
        return note["by_id"].get(key[2])

    def _fetch_links(self, subject_args, direction, label_ref):
        args = dict(subject_args)
        args.update(
            direction=direction,
            kind=["relation"],
            depth=1,
            limit=DEFAULT_LINK_PAGE_SIZE,
        )
        edges = []
        for _ in range(self.config["max_link_pages"]):
            ok, body = self.client.call("links", **args)
            if not ok:
                self.add_gap("links_unavailable", ref=label_ref)
                return edges, False
            if was_cut(body):
                self.add_gap("links_response_cut", ref=label_ref)
                return edges, False
            if (
                not isinstance(body, dict)
                or not isinstance(body.get("more"), bool)
                or not isinstance(body.get("edges"), list)
                or not isinstance(body.get("vaults"), list)
            ):
                raise Unavailable("links_malformed", "links response is missing mandatory fields")
            returned_vaults = set(body["vaults"])
            if not returned_vaults.issubset(set(self.readable_vaults)):
                raise Unavailable("vault_scope_mismatch", "links returned an unreadable vault")
            if not set(self.readable_vaults).issubset(returned_vaults):
                raise Unavailable("links_scope_reduced", "links did not cover all readable vaults")
            for edge in body["edges"]:
                if (
                    not isinstance(edge, dict)
                    or edge.get("kind") != "relation"
                    or not isinstance(edge.get("name"), str) or not edge["name"]
                    or not self._is_non_bool_int(edge.get("depth")) or edge["depth"] != 1
                    or not usable_note_loc(edge.get("from"))
                    or not usable_note_loc(edge.get("to"))
                ):
                    raise Unavailable("links_malformed", "invalid one-hop relation")
                # A note query includes its line edges. A line query must match the exact ID.
                near = edge["to" if direction == "in" else "from"]
                if any(near.get(field) != value for field, value in subject_args.items()):
                    raise Unavailable("links_malformed", "relation does not match requested subject")
                for end in (edge["from"], edge["to"]):
                    if end["vault"] not in self.readable_vaults:
                        raise Unavailable("vault_scope_mismatch", "links returned an unreadable endpoint")
                    self.accessed_vaults.add(end["vault"])
                    self._check_revision(end)
                edges.append(edge)
            if not body["more"]:
                return edges, True
            cursor = body.get("cursor")
            if not isinstance(cursor, str) or not cursor:
                self.add_gap("links_missing_cursor", ref=label_ref)
                return edges, False
            args["cursor"] = cursor
        self.add_gap("links_page_limit", ref=label_ref)
        return edges, False

    def get_line_links(self, key, direction):
        cache_key = (key[0], key[1], key[2], direction)
        if cache_key not in self.line_links:
            subject = {"vault": key[0], "note": key[1], "line_id": key[2]}
            self.line_links[cache_key] = self._fetch_links(subject, direction, ref_of(key))
        return self.line_links[cache_key]

    def get_note_links(self, vault, note_path, direction):
        cache_key = (vault, note_path, direction)
        if cache_key not in self.note_links:
            subject = {"vault": vault, "note": note_path}
            self.note_links[cache_key] = self._fetch_links(subject, direction, f"{vault}:{note_path}")
        return self.note_links[cache_key]

    def _run_search(self, label, query, mode, candidates, kind=None):
        args = {
            "query": query,
            "mode": mode,
            "scope": ["notes"],
            "verbosity": "detailed",
            "limit": DEFAULT_SEARCH_PAGE_SIZE,
        }
        if self.config["vaults"]:
            args["vault"] = list(self.config["vaults"])
        if self.config["path"]:
            args["path"] = self.config["path"]
        if kind:
            args["kind"] = list(kind)

        for _ in range(self.config["max_search_pages"]):
            ok, body = self.client.call("search", **args)
            if not ok:
                code = (body.get("error") or {}).get("code") if isinstance(body, dict) else None
                if code == "not_indexed":
                    raise Unavailable("notes_unindexed", "notes index is not ready")
                self.add_gap("search_failed", detail=label)
                return
            if (
                not isinstance(body, dict)
                or not isinstance(body.get("more"), bool)
                or not isinstance(body.get("hits"), list)
            ):
                raise Unavailable("search_malformed", "search response is missing mandatory fields")
            cut = was_cut(body)
            if cut:
                self.add_gap("search_response_cut", detail=label)
            unindexed = body.get("unindexed") or {}
            if unindexed.get("notes"):
                raise Unavailable("notes_unindexed", "notes index is not ready")
            if body.get("partial"):
                self.add_gap("search_partial", detail=label)
            notes_skipped = False
            for skip in body.get("skipped") or []:
                if skip.get("scope") == "notes":
                    notes_skipped = True
                    self.add_gap("search_skipped_notes", detail=label)
            if not notes_skipped and not isinstance(body.get("vaults"), list):
                raise Unavailable("search_malformed", "search response is missing vaults list")
            returned_vaults = set(body.get("vaults") or [])
            if not returned_vaults.issubset(set(self.readable_vaults)):
                raise Unavailable("vault_scope_mismatch", "search returned an unreadable vault")
            if not notes_skipped and not set(self.scoped_vaults).issubset(returned_vaults):
                raise Unavailable(
                    "search_scope_reduced",
                    "search did not cover every requested readable vault",
                )

            for hit in body["hits"]:
                if not isinstance(hit, dict) or not usable_note_loc(hit.get("loc")):
                    raise Unavailable("search_malformed", "invalid note search hit")
                loc = hit["loc"]
                if loc["vault"] not in self.scoped_vaults:
                    raise Unavailable("vault_scope_mismatch", "search returned an out-of-scope hit")
                if "line_id" not in loc or loc["note"].startswith("sources/"):
                    continue
                hit_lines = hit.get("text", [])
                if not isinstance(hit_lines, list) or not all(isinstance(s, str) for s in hit_lines):
                    raise Unavailable("search_malformed", "invalid note search text")
                if label == "review_deadlines" and hit_lines and not was_cut(hit):
                    if all(parse_review_deadlines(line)["raw"] is None for line in hit_lines):
                        continue
                # Filter out valid leap-day open-ended @effective:YYYY-02-29 hits from the
                # malformed-colon regex before charging the candidate budget.
                if label == "malformed_effective_tokens":
                    if hit_lines and parse_effective_tokens(hit_lines[0])["malformed"] is None:
                        continue
                self._check_revision(loc)
                k = key_of(loc)
                if k not in candidates:
                    if len(candidates) >= self.config["max_candidates"]:
                        self.add_gap("candidate_limit_reached", detail=label)
                        return
                    candidates[k] = loc

            if cut or not body["more"]:
                return
            cursor = body.get("cursor")
            if not isinstance(cursor, str) or not cursor:
                self.add_gap("search_missing_cursor", detail=label)
                return
            args["cursor"] = cursor
        self.add_gap("search_page_limit", detail=label)

    def discover_candidates(self):
        """Find scoped observations with @effective ranges, review deadlines, or assumption kinds."""
        candidates = {}
        self._run_search("effective_ranges", r"@effective[\[(]", "regex", candidates)
        self._run_search(
            "malformed_effective_tokens",
            EFFECTIVE_MALFORMED_COLON_SEARCH_RE,
            "regex",
            candidates,
        )
        self._run_search("review_deadlines", REVIEW_SEARCH_RE, "regex", candidates)
        if self.assumption_kinds:
            self._run_search(
                "assumption_kinds",
                "- [",
                "literal",
                candidates,
                kind=self.assumption_kinds,
            )
        return sorted(candidates.keys())

    def _is_active_on_as_of(self, obs):
        """True when an observation is active on `as_of` per Contract §4.2 (from <= as_of < to).

        Undated lines (no `valid.from`) without an expired `valid.to` remain active.
        Both explicit `@effective[from,to)` end dates and supersession-derived `valid.to`
        boundaries are enforced, as well as future `valid.from` starts.
        """
        valid = obs["valid"]
        start_str = valid.get("from")
        if start_str:
            start_date, _ = parse_contract_date(start_str)
            if start_date is not None and start_date > self.as_of:
                return False
        end_str = valid.get("to")
        if end_str:
            end_date, _ = parse_contract_date(end_str)
            if end_date is not None and end_date <= self.as_of:
                return False
        eff = obs["effective"]
        if not eff["malformed"]:
            if eff["from_date"] is not None and eff["from_date"] > self.as_of:
                return False
            if eff["to_date"] is not None and eff["to_date"] <= self.as_of:
                return False
        return True

    def _established_start_of(self, obs):
        """Single consistent start-date rule across supersession coverage and inheritance.

        Uses the explicit non-malformed `@effective` start date when present, else
        `valid.from`. Never falls back to stamp `written` when `@effective` is present
        or when `valid.from` is absent, keeping coverage and inheritance identical.
        """
        eff = obs["effective"]
        if not eff["malformed"] and eff["from_date"] is not None:
            return eff["from_date"]
        start_str = obs["valid"].get("from")
        if start_str:
            parsed, _ = parse_contract_date(start_str)
            if parsed is not None:
                return parsed
        return None

    def _effective_end_of(self, obs):
        """Return the earliest applicable exclusive end date across @effective and valid.to."""
        ends = []
        eff = obs["effective"]
        if not eff["malformed"] and eff["to_date"] is not None:
            ends.append(eff["to_date"])
        end_str = obs["valid"].get("to")
        if end_str:
            parsed, _ = parse_contract_date(end_str)
            if parsed is not None:
                ends.append(parsed)
        return min(ends) if ends else None

    def _supersession_coverage(self, obs, deadline_date):
        """Inspect `superseded_by` to determine if replacements cleanly cover `obs` at cutoff.

        Checks both start and earliest exclusive end dates of each superseder so
        replacements that ended before the cutoff (even if they overlapped earlier)
        do not falsely conflict at the cutoff, while multiple replacements active at
        the cutoff surface under `unknown_validity`.

        Returns (covered, disputed_fork, superseder_keys, issues).
        """
        if not obs["superseded_by"]:
            return False, False, [], []
        issues = []
        superseders = []
        for s_key in obs["superseded_by"]:
            if s_key[0] not in self.readable_vaults:
                self.add_gap("superseder_unreadable", ref=obs["ref"])
                issues.append("superseder_unreadable")
                continue
            s_obs = self.get_obs(s_key)
            if s_obs is None:
                self.add_gap("superseder_missing", ref=obs["ref"])
                issues.append("superseder_missing")
                continue
            superseders.append(s_obs)
        if not superseders:
            return False, False, [], issues

        cutoff = deadline_date if deadline_date is not None else self.as_of
        dated = []
        for s_obs in superseders:
            if s_obs["effective"]["malformed"]:
                issues.append("malformed_superseder")
            s_start = self._established_start_of(s_obs)
            s_end = self._effective_end_of(s_obs)
            if s_start is None:
                issues.append("undated_superseder")
                continue
            dated.append((s_obs, s_start, s_end))

        # Check which superseders actively cover `cutoff` (s_start <= cutoff < s_end).
        covering_cutoff = [
            (s_obs, s_start, s_end)
            for s_obs, s_start, s_end in dated
            if s_start <= cutoff and (s_end is None or cutoff < s_end)
        ]

        disputed_fork = len(covering_cutoff) > 1
        if disputed_fork:
            issues.append("conflicting_superseders")

        # A single superseder that starts on/before cutoff (including one that shortens
        # the validity window and is evaluated on its own) covers the original cleanly;
        # multiple superseders cover the original when exactly one covers cutoff.
        single_shortening = (
            len(superseders) == 1
            and len(dated) == 1
            and dated[0][1] <= cutoff
            and not issues
        )
        covered = (
            (len(covering_cutoff) == 1 and not disputed_fork and not issues)
            or single_shortening
        )
        return covered, disputed_fork, [s["key"] for s in superseders], issues

    def classify_observation(self, obs):
        """Classify an observation into already_expired, approaching_review, unknown_validity, or None.

        Never infers expiry from observation age alone.
        Returns (bucket, details_dict) or (None, None) when covered/outside-window/not applicable.
        """
        eff = obs["effective"]
        rev = obs["review_deadline"]
        is_assumption_kind = obs["category"] in self.assumption_kinds

        triggers = []
        unknown_reasons = []
        warnings = []

        # 1. Explicit @effective end date (exclusive per Contract §4.2).
        if eff["malformed"]:
            unknown_reasons.append(eff["malformed"])
        elif eff["to_date"] is not None:
            end_date = eff["to_date"]
            if self.as_of >= end_date:
                status = "already_expired"
                delta = (self.as_of - end_date).days
            elif end_date <= self.window_end:
                status = "approaching_review"
                delta = (end_date - self.as_of).days
            else:
                status = "beyond_window"
                delta = (end_date - self.as_of).days
            triggers.append(
                {
                    "kind": "effective_end",
                    "date": end_date.isoformat(),
                    "raw": eff["to_raw"],
                    "precision": eff["to_precision"],
                    "boundary": "exclusive",
                    "status": status,
                    "days_remaining": delta if status != "already_expired" else 0,
                    "days_overdue": delta if status == "already_expired" else 0,
                    "due_today": False,
                }
            )

        # 2. Explicitly recorded review deadline (inclusive: due on that day, overdue the next day).
        if rev["date"] is not None:
            r_date = rev["date"]
            if self.as_of > r_date:
                status = "already_expired"
                delta = (self.as_of - r_date).days
            elif r_date <= self.window_end:
                status = "approaching_review"
                delta = (r_date - self.as_of).days
            else:
                status = "beyond_window"
                delta = (r_date - self.as_of).days
            triggers.append(
                {
                    "kind": "review_deadline",
                    "date": r_date.isoformat(),
                    "raw": rev["raw"],
                    "precision": "day",
                    "boundary": "inclusive",
                    "status": status,
                    "days_remaining": delta if status != "already_expired" else 0,
                    "days_overdue": delta if status == "already_expired" else 0,
                    "due_today": r_date == self.as_of,
                }
            )
            if rev["issue"]:
                warnings.append(rev["issue"])
        elif rev["issue"]:
            unknown_reasons.append(rev["issue"])

        # 3. Determine earliest relevant date for supersession coverage checks.
        earliest_trigger_date = None
        if triggers:
            earliest_trigger_date = min(datetime.date.fromisoformat(t["date"]) for t in triggers)

        disputed_fork = False
        if obs["superseded_by"]:
            covered, disputed_fork, _, sup_issues = self._supersession_coverage(
                obs, earliest_trigger_date
            )
            if covered:
                self.superseded_covered_count += 1
                return None, None
            for issue in sup_issues:
                if issue not in unknown_reasons:
                    unknown_reasons.append(issue)

        # Competing simultaneously-applicable superseders leave the active replacement
        # ambiguous, so surface the observation under unknown_validity instead of
        # suppressing it or guessing which replacement holds.
        if disputed_fork:
            return "unknown_validity", {
                "trigger_date": None,
                "triggers": sorted(triggers, key=lambda t: (t["date"], t["kind"])),
                "unknown_reasons": sorted(set(unknown_reasons)),
                "warnings": warnings,
            }

        # 4. Priority of status: already_expired > approaching_review > unknown_validity > beyond_window.
        expired = [t for t in triggers if t["status"] == "already_expired"]
        if expired:
            earliest = min(expired, key=lambda t: (t["date"], t["kind"]))
            return "already_expired", {
                "trigger_date": earliest["date"],
                "triggers": sorted(triggers, key=lambda t: (t["date"], t["kind"])),
                "unknown_reasons": unknown_reasons,
                "warnings": warnings,
            }

        approaching = [t for t in triggers if t["status"] == "approaching_review"]
        if approaching:
            earliest = min(approaching, key=lambda t: (t["date"], t["kind"]))
            return "approaching_review", {
                "trigger_date": earliest["date"],
                "triggers": sorted(triggers, key=lambda t: (t["date"], t["kind"])),
                "unknown_reasons": unknown_reasons,
                "warnings": warnings,
            }

        if unknown_reasons:
            return "unknown_validity", {
                "trigger_date": None,
                "triggers": sorted(triggers, key=lambda t: (t["date"], t["kind"])),
                "unknown_reasons": sorted(set(unknown_reasons)),
                "warnings": warnings,
            }

        if triggers:
            # All explicit triggers are valid and strictly beyond the lookahead window.
            self.beyond_window_count += 1
            return None, None

        # 5. No explicit effective end date and no explicit review deadline.
        # Never infer expiry from age alone: surface scoped assumption/estimate kinds
        # as unknown_validity instead.
        if is_assumption_kind:
            reason = (
                "undated_observation"
                if not obs["valid"].get("from")
                else "no_end_date_or_review_deadline"
            )
            return "unknown_validity", {
                "trigger_date": None,
                "triggers": [],
                "unknown_reasons": [reason],
                "warnings": warnings,
            }

        return None, None

    def _expand_superseders(self, initial_keys):
        """Include active superseding extensions reachable from scoped candidates.

        If a scoped assumption A1 was extended by A2 in another path of the same
        readable vault, A2 must also be evaluated so extensions are tracked cleanly.
        """
        expanded = set(initial_keys)
        added = 0
        queue = deque((k, 0) for k in initial_keys)
        visited = set(initial_keys)
        while queue:
            key, depth = queue.popleft()
            obs = self.get_obs(key)
            if obs is None:
                self.add_gap("observation_missing", ref=ref_of(key))
                continue
            for s_key in obs["superseded_by"]:
                if s_key[0] not in self.readable_vaults:
                    self.add_gap("superseder_unreadable", ref=obs["ref"])
                    continue
                if depth + 1 > MAX_SUPERSESSION_DEPTH:
                    self.add_gap("supersession_depth_limit", ref=obs["ref"])
                    continue
                if s_key in visited:
                    continue
                if added >= MAX_SUPERSESSION_EXPAND:
                    self.add_gap("supersession_expand_limit", ref=obs["ref"])
                    return sorted(expanded)
                visited.add(s_key)
                expanded.add(s_key)
                added += 1
                queue.append((s_key, depth + 1))
        return sorted(expanded)

    def _is_superseded_and_ended(self, obs):
        if not obs["superseded_by"]:
            return False
        end_str = obs["valid"].get("to")
        if not end_str:
            return False
        end_date, _ = parse_contract_date(end_str)
        return end_date is not None and end_date <= self.as_of

    def _unreplaced_observations_in_note(self, vault, note_path):
        note = self.load_note(vault, note_path)
        if note is None:
            return [], False
        unreplaced = [obs for obs in note["observations"] if not self._is_superseded_and_ended(obs)]
        return unreplaced, note["complete"]

    def _downstream_neighbor_keys(self, obs, is_start_chain):
        """Return deterministically ordered `(relation, target_key)` steps without reading targets."""
        key = obs["key"]
        candidates = []

        # 1. If starting from an active [supersedes] extension (or traversing its
        # replaced chain), include the replaced line(s) so downstream decisions that
        # pointed at the original line remain linked to the extension.
        if is_start_chain and obs["category"] == "supersedes":
            out_edges, _ = self.get_line_links(key, "out")
            for edge in out_edges:
                if edge.get("name") != "supersedes":
                    continue
                target = edge.get("to") or {}
                if "line_id" not in target:
                    continue
                candidates.append(("supersedes", key_of(target)))

        # 2. Incoming line-level support edges (mentions, endorses). Never follow
        # contradicts or incoming supersedes as downstream reliance.
        in_edges, _ = self.get_line_links(key, "in")
        for edge in in_edges:
            name = edge.get("name")
            if name not in ("mentions", "endorses"):
                continue
            src = edge.get("from") or {}
            if "line_id" not in src:
                continue
            candidates.append((name, key_of(src)))

        # 3. Incoming note-level mentions/src edges: follow ONLY when this note has a
        # single active observation; otherwise record unattributed links without guessing.
        # `obs`'s own note is already cached, so this adds no new read calls.
        note_in_edges, _ = self.get_note_links(obs["vault"], obs["note"], "in")
        note_level_refs = [
            edge for edge in note_in_edges
            if "line_id" not in (edge.get("to") or {})
            and edge.get("name") in ("mentions", "src")
            and "line_id" in (edge.get("from") or {})
        ]
        if note_level_refs:
            unreplaced_in_note, note_complete = self._unreplaced_observations_in_note(
                obs["vault"], obs["note"]
            )
            if note_complete and len(unreplaced_in_note) == 1:
                if unreplaced_in_note[0]["key"] == key:
                    for edge in note_level_refs:
                        candidates.append(("note_" + edge["name"], key_of(edge["from"])))
            elif note_complete:
                for edge in note_level_refs:
                    src = edge["from"]
                    item = {
                        "from_ref": ref_of(key_of(src)),
                        "to_note": f"{obs['vault']}:{obs['note']}",
                        "relation": edge["name"],
                    }
                    sig = json.dumps(item, sort_keys=True)
                    if sig not in self._unattributed_keys:
                        self._unattributed_keys.add(sig)
                        self.unattributed_note_links.append(item)

        # 4. Decision-record convention: a `[reason]` line points AT the `[decision]` it
        # explains. Tag outgoing `mentions` as candidates; verified to be `[decision]`
        # only when resolved within traversal budgets.
        role, original = self._record_role(obs)
        if role == "reason":
            # A correction changes the motive, but the original pointer identifies
            # the exact decision version it explains. Do not revive the old motive.
            for reason_key in dict.fromkeys((key, original)):
                out_edges, _ = self.get_line_links(reason_key, "out")
                for edge in out_edges:
                    if edge["name"] == "mentions" and "line_id" in edge["to"]:
                        candidates.append(("reason_for", key_of(edge["to"])))

        # Deterministic sort so BFS shortest-path tie-breaking is reproducible.
        candidates.sort(key=lambda item: (RELATION_ORDER.get(item[0], 99), ref_of(item[1])))
        seen = set()
        unique = []
        for relation, target_key in candidates:
            pair = (relation, target_key)
            if pair not in seen:
                seen.add(pair)
                unique.append(pair)
        return unique

    def _record_role(self, obs):
        """Resolve a correction to its original decision or reason within the chain limits."""
        key = obs["key"]
        if obs["category"] != "supersedes":
            return obs["category"], key
        if key in self.role_cache:
            return self.role_cache[key]

        visited = {key}
        queue = deque([(key, 0)])
        origins = set()
        while queue:
            current, depth = queue.popleft()
            if depth >= MAX_SUPERSESSION_DEPTH:
                self.add_gap("supersession_depth_limit", ref=obs["ref"])
                break
            out_edges, _ = self.get_line_links(current, "out")
            for edge in out_edges:
                if edge["name"] != "supersedes" or "line_id" not in edge["to"]:
                    continue
                target = key_of(edge["to"])
                if target in visited:
                    continue
                if len(visited) > MAX_SUPERSESSION_EXPAND:
                    self.add_gap("supersession_expand_limit", ref=obs["ref"])
                    queue.clear()
                    break
                visited.add(target)
                prior = self.get_obs(target)
                if prior is None:
                    self.add_gap("superseded_target_unavailable", ref=ref_of(target))
                elif prior["category"] == "supersedes":
                    queue.append((target, depth + 1))
                elif prior["category"] in ("decision", "reason"):
                    origins.add((prior["category"], target))

        if len(origins) > 1:
            self.add_gap("ambiguous_record_role", ref=obs["ref"])
        role = next(iter(origins)) if len(origins) == 1 else ("supersedes", key)
        self.role_cache[key] = role
        return role

    def _is_decision_record(self, obs):
        return self._record_role(obs)[0] == "decision"

    def _is_conjectural_intermediate(self, obs):
        role, _ = self._record_role(obs)
        return obs["provenance"] == "hunch" or (
            role in ("reason", "decision") and obs["provenance"] != "stated"
        )

    def _hop_summary(self, obs, relation=None):
        hop = {
            "ref": obs["ref"],
            "vault": obs["vault"],
            "note": obs["note"],
            "line": obs["line"],
            "line_id": obs["line_id"],
            "checksum": obs["checksum"],
            "category": obs["category"],
            "provenance": obs["provenance"],
            "author": obs["author"],
            "excerpt": obs["excerpt"],
        }
        role, original = self._record_role(obs)
        if role == "reason" and original != obs["key"]:
            hop["original_reason"] = ref_of(original)
        if relation is not None:
            hop["relation"] = relation
        if obs["sources"]:
            hop["sources"] = obs["sources"]
        if obs["anchors"]:
            hop["anchors"] = obs["anchors"]
        return hop

    def _has_started_on_as_of(self, obs):
        """True only when `obs` has an established start date on or before `as_of`."""
        start = self._established_start_of(obs)
        return start is not None and start <= self.as_of

    def find_downstream_decisions(self, start_obs):
        """Bounded BFS from `start_obs` to unique active downstream decision records.

        Returns `(established_decisions, conjectural_decisions)`:
          - Requires a genuine downstream path (`hops >= 1`).
          - Recognizes both `[decision]` lines and active `[supersedes]` corrections
            of a `[decision]` record.
          - Keeps paths passing through conjectural intermediates (non-stated reasons
            or decisions, or any `#hunch`) separate from established support so conjecture never inflates
            established decision counts or hides provenance.
          - Charges every attempted unvisited neighbor resolution against visit budgets
            before issuing reads.
        """
        start_key = start_obs["key"]
        max_depth = self.config["max_depth"]
        max_visits = self.config["max_visits"]
        max_total = self.config["max_total_visits"]

        if self.total_visits >= max_total:
            self.add_gap("max_total_visits_reached", ref=start_obs["ref"])
            return [], []

        start_role, _ = self._record_role(start_obs)
        start_can_inherit = (
            start_obs["category"] == "supersedes" and start_role != "reason"
            and self._has_started_on_as_of(start_obs)
        )
        start_path = [self._hop_summary(start_obs)]
        # Track the strength reaching a decision separately from the strength it
        # passes on. A shorter conjectural path must not hide an established one.
        start_conj = self._is_conjectural_intermediate(start_obs)
        queue = deque([(start_obs, 0, start_path, start_can_inherit, start_conj)])
        path_keys = {(start_key, start_conj): (start_key,)}
        multi_path_states = set()
        inspected_here = 1
        self.total_visits += 1
        established = {}          # decision_key -> decision record dict
        conjectural = {}          # decision_key -> decision record dict

        while queue:
            current, depth, path, is_start_chain, is_conjectural = queue.popleft()
            cur_state = (current["key"], is_conjectural)

            if (
                depth >= 1
                and self._is_decision_record(current)
                and self._is_active_on_as_of(current)
            ):
                target_map = conjectural if is_conjectural else established
                if current["key"] not in target_map:
                    target_map[current["key"]] = {
                        "ref": current["ref"],
                        "vault": current["vault"],
                        "note": current["note"],
                        "line": current["line"],
                        "line_id": current["line_id"],
                        "checksum": current["checksum"],
                        "category": current["category"],
                        "excerpt": current["excerpt"],
                        "author": current["author"],
                        "provenance": current["provenance"],
                        "written": current["written"],
                        "valid": current["valid"],
                        "support_strength": "conjectural" if is_conjectural else "established",
                        "hops": depth,
                        "path": path,
                    }

            onward_conj = is_conjectural or self._is_conjectural_intermediate(current)
            for relation, nxt_key in self._downstream_neighbor_keys(current, is_start_chain):
                # Never revisit a node on this path, even if its support strength changed.
                if nxt_key in path_keys[cur_state]:
                    continue
                nxt_state = (nxt_key, onward_conj)
                cached = self.get_cached_obs(nxt_key)
                if relation == "reason_for" and cached is not None:
                    # Avoid extra role-resolution reads at a depth or visit boundary.
                    if cached["category"] != "supersedes" or nxt_key in self.role_cache:
                        if not self._is_decision_record(cached):
                            continue
                if nxt_state in path_keys:
                    multi_path_states.add(nxt_state)
                    continue
                next_is_start_chain = is_start_chain and relation == "supersedes"
                if depth >= max_depth:
                    if cached is None or next_is_start_chain or self._is_active_on_as_of(cached):
                        self.add_gap(
                            "max_depth_reached",
                            ref=start_obs["ref"],
                            detail=f"stopped at depth {max_depth} from {current['ref']}",
                        )
                    continue

                # Charge every attempted unvisited state resolution against visit budgets
                # BEFORE issuing a `read`, so inactive/rejected neighbors cannot bypass it.
                if inspected_here >= max_visits:
                    self.add_gap("max_visits_reached", ref=start_obs["ref"])
                    break
                if self.total_visits >= max_total:
                    self.add_gap("max_total_visits_reached", ref=start_obs["ref"])
                    break
                inspected_here += 1
                self.total_visits += 1

                nxt = self.get_obs(nxt_key)
                if nxt is None:
                    gap_kind = (
                        "superseded_target_unavailable"
                        if relation == "supersedes"
                        else ("reason_target_unavailable" if relation == "reason_for" else "dependent_unavailable")
                    )
                    self.add_gap(gap_kind, ref=ref_of(nxt_key))
                    continue

                if relation == "reason_for" and not self._is_decision_record(nxt):
                    continue

                if next_is_start_chain and nxt["category"] == "supersedes" and not self._has_started_on_as_of(nxt):
                    continue
                if not next_is_start_chain and not self._is_active_on_as_of(nxt):
                    continue

                path_keys[nxt_state] = path_keys[cur_state] + (nxt_key,)
                nxt_path = path + [self._hop_summary(nxt, relation=relation)]
                queue.append((nxt, depth + 1, nxt_path, next_is_start_chain, onward_conj))

        def finalize(mapping, is_conj):
            out = []
            for d_key, item in mapping.items():
                p_keys = path_keys[(d_key, is_conj)]
                item["has_alternate_paths"] = any(
                    (node_key, is_conj) in multi_path_states or (node_key, False) in multi_path_states
                    for node_key in p_keys[1:]
                )
                out.append(item)
            out.sort(key=lambda d: (d["hops"], d["ref"]))
            return out

        est_out = finalize(established, False)
        conj_only = {k: v for k, v in conjectural.items() if k not in established}
        conj_out = finalize(conj_only, True)
        return est_out, conj_out

    def build_report(self):
        self.readable_vaults = self.check_status()
        self.scoped_vaults = check_vault_scope(self.readable_vaults, self.config["vaults"])
        self.accessed_vaults.update(self.scoped_vaults)

        initial_candidates = self.discover_candidates()
        all_candidates = self._expand_superseders(initial_candidates)

        buckets = {
            "already_expired": [],
            "approaching_review": [],
            "unknown_validity": [],
        }

        for key in all_candidates:
            obs = self.get_obs(key)
            if obs is None:
                self.add_gap("observation_missing", ref=ref_of(key))
                continue
            bucket, details = self.classify_observation(obs)
            if bucket is None:
                continue
            decisions, conjectural_decisions = self.find_downstream_decisions(obs)
            shortest_hops = min(
                (group[0]["hops"] for group in (decisions, conjectural_decisions) if group),
                default=None,
            )
            entry = {
                "status": bucket,
                "ref": obs["ref"],
                "vault": obs["vault"],
                "note": obs["note"],
                "line": obs["line"],
                "line_id": obs["line_id"],
                "checksum": obs["checksum"],
                "category": obs["category"],
                "is_decision": self._is_decision_record(obs),
                "provenance": obs["provenance"],
                "author": obs["author"],
                "written": obs["written"],
                "date": obs["date"],
                "valid": obs["valid"],
                "excerpt": obs["excerpt"],
                "sources": obs["sources"],
                "anchors": obs["anchors"],
                "trigger_date": details["trigger_date"],
                "triggers": details["triggers"],
                "unknown_reasons": details["unknown_reasons"],
                "warnings": details["warnings"],
                "decision_count": len(decisions),
                "conjectural_decision_count": len(conjectural_decisions),
                "shortest_hops": shortest_hops,
                "decisions": decisions,
                "conjectural_decisions": conjectural_decisions,
            }
            buckets[bucket].append(entry)

        # Revalidate access and skipped-file health at the end of the run.
        # Fail closed if any initially readable or accessed vault was revoked mid-run.
        final_vaults = self.check_status()
        final_set = set(final_vaults)
        if not (set(self.readable_vaults) <= final_set and self.accessed_vaults <= final_set):
            raise Unavailable("access_revoked", "vault access changed during review")

        # Prioritize each bucket: established unique downstream decisions desc,
        # conjectural-only decisions desc, earliest trigger date asc, shortest hops asc, ref asc.
        def sort_key(entry):
            hops_rank = entry["shortest_hops"] if entry["shortest_hops"] is not None else 10**9
            date_rank = entry["trigger_date"] or "9999-99-99"
            return (
                -entry["decision_count"],
                -entry["conjectural_decision_count"],
                date_rank,
                hops_rank,
                entry["ref"],
            )

        for bucket_name in buckets:
            buckets[bucket_name].sort(key=sort_key)

        # Group by unique downstream decisions, separating established support from
        # conjectural-only paths and linking the shortest relevant evidence path for each.
        decision_groups = {}

        def ensure_group(dec):
            group = decision_groups.get(dec["ref"])
            if group is None:
                group = {
                    "decision": {
                        "ref": dec["ref"],
                        "vault": dec["vault"],
                        "note": dec["note"],
                        "line": dec["line"],
                        "line_id": dec["line_id"],
                        "checksum": dec["checksum"],
                        "category": dec["category"],
                        "excerpt": dec["excerpt"],
                        "author": dec["author"],
                        "provenance": dec["provenance"],
                        "written": dec["written"],
                        "valid": dec["valid"],
                    },
                    "already_expired": [],
                    "approaching_review": [],
                    "unknown_validity": [],
                    "conjectural": [],
                }
                decision_groups[dec["ref"]] = group
            return group

        for bucket_name in ("already_expired", "approaching_review", "unknown_validity"):
            for entry in buckets[bucket_name]:
                for dec in entry["decisions"]:
                    group = ensure_group(dec)
                    group[bucket_name].append(
                        {
                            "assumption_ref": entry["ref"],
                            "category": entry["category"],
                            "excerpt": entry["excerpt"],
                            "trigger_date": entry["trigger_date"],
                            "triggers": entry["triggers"],
                            "unknown_reasons": entry["unknown_reasons"],
                            "support_strength": "established",
                            "hops": dec["hops"],
                            "has_alternate_paths": dec["has_alternate_paths"],
                            "path": dec["path"],
                        }
                    )
                for dec in entry["conjectural_decisions"]:
                    group = ensure_group(dec)
                    group["conjectural"].append(
                        {
                            "status": bucket_name,
                            "assumption_ref": entry["ref"],
                            "category": entry["category"],
                            "excerpt": entry["excerpt"],
                            "trigger_date": entry["trigger_date"],
                            "triggers": entry["triggers"],
                            "unknown_reasons": entry["unknown_reasons"],
                            "support_strength": "conjectural",
                            "hops": dec["hops"],
                            "has_alternate_paths": dec["has_alternate_paths"],
                            "path": dec["path"],
                        }
                    )

        by_decision = []
        for group in decision_groups.values():
            for bucket_name in ("already_expired", "approaching_review", "unknown_validity"):
                group[bucket_name].sort(
                    key=lambda item: (
                        item["trigger_date"] or "9999-99-99",
                        item["hops"],
                        item["assumption_ref"],
                    )
                )
            group["conjectural"].sort(
                key=lambda item: (
                    item["trigger_date"] or "9999-99-99",
                    item["hops"],
                    item["assumption_ref"],
                )
            )
            group["counts"] = {
                "already_expired": len(group["already_expired"]),
                "approaching_review": len(group["approaching_review"]),
                "unknown_validity": len(group["unknown_validity"]),
                "conjectural": len(group["conjectural"]),
            }
            by_decision.append(group)

        def decision_sort_key(group):
            urgent_dates = [
                item["trigger_date"]
                for item in group["already_expired"] + group["approaching_review"]
                if item["trigger_date"]
            ]
            earliest = min(urgent_dates) if urgent_dates else "9999-99-99"
            counts = group["counts"]
            return (
                -counts["already_expired"],
                -counts["approaching_review"],
                earliest,
                -counts["unknown_validity"],
                -counts["conjectural"],
                group["decision"]["ref"],
            )

        by_decision.sort(key=decision_sort_key)

        established_decisions_count = sum(
            1 for g in by_decision
            if (g["counts"]["already_expired"] + g["counts"]["approaching_review"] + g["counts"]["unknown_validity"]) > 0
        )
        conjectural_only_decisions_count = len(by_decision) - established_decisions_count
        complete = len(self.gaps) == 0
        return {
            "status": "complete" if complete else "incomplete",
            "complete": complete,
            "as_of": self.as_of.isoformat(),
            "window_days": self.window_days,
            "window_end": self.window_end.isoformat(),
            "scope": {
                "requested_vaults": list(self.config["vaults"]),
                "searched_vaults": self.scoped_vaults,
                "path": self.config["path"],
                "assumption_kinds": list(self.assumption_kinds),
            },
            "limits": {
                "max_candidates": self.config["max_candidates"],
                "max_search_pages": self.config["max_search_pages"],
                "max_depth": self.config["max_depth"],
                "max_visits": self.config["max_visits"],
                "max_total_visits": self.config["max_total_visits"],
                "max_reads": self.config["max_reads"],
                "max_link_pages": self.config["max_link_pages"],
                "max_read_pages": self.config["max_read_pages"],
            },
            "summary": {
                "already_expired": len(buckets["already_expired"]),
                "approaching_review": len(buckets["approaching_review"]),
                "unknown_validity": len(buckets["unknown_validity"]),
                "unique_decisions_affected": established_decisions_count,
                "conjectural_only_decisions": conjectural_only_decisions_count,
                "beyond_window": self.beyond_window_count,
                "superseded_covered": self.superseded_covered_count,
                "candidates_inspected": len(all_candidates),
                "total_visits": self.total_visits,
                "note_reads": self.note_reads,
            },
            "already_expired": buckets["already_expired"],
            "approaching_review": buckets["approaching_review"],
            "unknown_validity": buckets["unknown_validity"],
            "by_decision": by_decision,
            "coverage": {
                "complete": complete,
                "gaps": self.gaps,
                "unattributed_note_links": sorted(
                    self.unattributed_note_links,
                    key=lambda x: (x["to_note"], x["from_ref"], x["relation"]),
                ),
            },
            "disclaimer": DISCLAIMER,
        }


def format_path(path):
    parts = []
    for hop in path:
        prefix = f"--({hop['relation']})--> " if "relation" in hop else ""
        prov = hop.get("provenance") or "unlabeled"
        actor = (hop.get("author") or {}).get("actor")
        who = f" by {actor}" if actor else ""
        original = f" (corrects {hop['original_reason']})" if "original_reason" in hop else ""
        parts.append(f"{prefix}[{hop['category']} #{prov}{who}] {hop['ref']}{original}")
    return " ".join(parts)


def render_text(report):
    lines = []
    header = (
        f"Expiry review ({report['status'].upper()})  as_of={report['as_of']}  "
        f"window={report['window_days']}d (through {report['window_end']})"
    )
    lines.append(display(header))
    if report["status"] == "unavailable":
        lines.append("UNAVAILABLE — " + display(report.get("error", {}).get("message", "unable to inspect")))
        lines.append(report["disclaimer"])
        return "\n".join(lines)

    vaults_text = ", ".join(report["scope"]["searched_vaults"]) or "(none)"
    scope_line = f"Scope: vaults=[{vaults_text}]"
    if report["scope"]["path"]:
        scope_line += f"  path={report['scope']['path']}"
    lines.append(display(scope_line))

    if not report["complete"]:
        lines.append("INCOMPLETE COVERAGE — missing data may hide additional expiring assumptions or decisions:")
        for gap in report["coverage"]["gaps"]:
            extra = []
            if "ref" in gap:
                extra.append(gap["ref"])
            if "detail" in gap:
                extra.append(gap["detail"])
            suffix = f" ({'; '.join(extra)})" if extra else ""
            lines.append("  - " + display(gap["reason"] + suffix))
    unattributed = report["coverage"].get("unattributed_note_links") or []
    if unattributed:
        lines.append(
            f"Note: {len(unattributed)} whole-note link(s) to multi-observation notes were not "
            "attributed; use [[Note#^line_id]] pointers for exact lineage."
        )

    summary = report["summary"]
    lines.append(
        f"Summary: {summary['already_expired']} already expired, "
        f"{summary['approaching_review']} approaching review, "
        f"{summary['unknown_validity']} unknown validity, "
        f"{summary['unique_decisions_affected']} unique decisions affected, "
        f"{summary['beyond_window']} beyond window"
    )

    sections = (
        ("ALREADY EXPIRED", report["already_expired"]),
        ("APPROACHING REVIEW", report["approaching_review"]),
        ("UNKNOWN VALIDITY", report["unknown_validity"]),
    )
    for title, items in sections:
        lines.append(f"\n{title} ({len(items)})")
        if not items:
            lines.append("  None.")
            continue
        for item in items:
            dec_label = "decision" if item["decision_count"] == 1 else "decisions"
            if item["trigger_date"]:
                when = ", ".join(
                    f"{t['kind']}={t['date']} ({t['boundary']})"
                    for t in item["triggers"]
                )
            else:
                when = "unknown (" + ", ".join(item["unknown_reasons"]) + ")"
            lines.append(
                display(
                    f"  * [{item['category']}] {item['ref']}  "
                    f"({item['decision_count']} unique {dec_label})  {when}"
                )
            )
            lines.append("    " + display(item["excerpt"]))
            for dec in item["decisions"]:
                hop_word = "hop" if dec["hops"] == 1 else "hops"
                lines.append(
                    display(
                        f"    -> decision {dec['ref']} ({dec['hops']} {hop_word}): {dec['excerpt']}"
                    )
                )
                lines.append("       path: " + display(format_path(dec["path"])))
            for dec in item.get("conjectural_decisions") or []:
                hop_word = "hop" if dec["hops"] == 1 else "hops"
                lines.append(
                    display(
                        f"    -> decision [CONJECTURAL] {dec['ref']} ({dec['hops']} {hop_word}): {dec['excerpt']}"
                    )
                )
                lines.append("       path: " + display(format_path(dec["path"])))

    lines.append(f"\nBY UNIQUE DOWNSTREAM DECISION ({len(report['by_decision'])})")
    if not report["by_decision"]:
        lines.append("  None.")
    else:
        for group in report["by_decision"]:
            dec = group["decision"]
            c = group["counts"]
            lines.append(
                display(
                    f"  * {dec['ref']}  "
                    f"[expired={c['already_expired']}, approaching={c['approaching_review']}, "
                    f"unknown={c['unknown_validity']}, conjectural={c.get('conjectural', 0)}]"
                )
            )
            lines.append("    " + display(dec["excerpt"]))
            for label, bucket_key in (
                ("expired", "already_expired"),
                ("approaching", "approaching_review"),
                ("unknown", "unknown_validity"),
            ):
                for support in group[bucket_key]:
                    when = support["trigger_date"] or ", ".join(support["unknown_reasons"])
                    lines.append(
                        display(
                            f"    - ({label}: {when}, {support['hops']} hops) "
                            + format_path(support["path"])
                        )
                    )
            for support in group.get("conjectural") or []:
                when = support["trigger_date"] or ", ".join(support["unknown_reasons"])
                lines.append(
                    display(
                        f"    - (CONJECTURAL {support['status']}: {when}, {support['hops']} hops) "
                        + format_path(support["path"])
                    )
                )

    lines.append("\n" + report["disclaimer"])
    return "\n".join(lines)


def run_review(config, check_shapes=False):
    """Run one read-only expiry review and return the structured report dict."""
    try:
        root = Path(config["root"]).resolve(strict=True)
    except OSError:
        return unavailable_report(config, "root_unavailable", "root path does not exist")

    try:
        with ReadOnlyClient(
            config["binary"], root, config["chain"], check_shapes=check_shapes
        ) as client:
            inspector = Inspector(client, config)
            return inspector.build_report()
    except Unavailable as exc:
        return unavailable_report(config, exc.code, exc.message)
    except (OSError, RuntimeError, LookupError, ValueError, TypeError):
        return unavailable_report(config, "unavailable", "review could not be completed")


def unavailable_report(config, code, message):
    as_of = config["as_of"]
    window_days = config["window_days"]
    try:
        window_end = compute_window_end(as_of, window_days).isoformat()
    except ValueError:
        window_end = None
    return {
        "status": "unavailable",
        "complete": False,
        "as_of": as_of.isoformat(),
        "window_days": window_days,
        "window_end": window_end,
        "scope": {
            "requested_vaults": list(config["vaults"]),
            "searched_vaults": [],
            "path": config["path"],
            "assumption_kinds": list(config["assumption_kinds"]),
        },
        "error": {"code": code, "message": message},
        "already_expired": [],
        "approaching_review": [],
        "unknown_validity": [],
        "by_decision": [],
        "coverage": {
            "complete": False,
            "gaps": [{"reason": code, "detail": message}],
            "unattributed_note_links": [],
        },
        "disclaimer": DISCLAIMER,
    }


def positive_int(value):
    parsed = int(value)
    if parsed < 1:
        raise argparse.ArgumentTypeError("must be >= 1")
    return parsed


def non_negative_int(value):
    parsed = int(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("must be >= 0")
    return parsed


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, help="Exograph root directory")
    parser.add_argument("--as", dest="actor", required=True, help="caller identity, e.g. person:alice")
    parser.add_argument("--for", dest="owners", action="append", default=[],
                        help="owner identity in caller chain (repeatable)")
    parser.add_argument("--binary", default=os.environ.get("EXOGRAPH", "exograph"),
                        help="path to exograph executable")
    parser.add_argument("--vault", dest="vaults", action="append", default=[],
                        help="restrict scan to vault id or glob (repeatable)")
    parser.add_argument("--path", default=None, help="restrict scan to note path or glob")
    parser.add_argument("--as-of", dest="as_of", default=None,
                        help="fixed review date YYYY-MM-DD (default: today)")
    parser.add_argument("--window-days", type=non_negative_int, default=DEFAULT_WINDOW_DAYS,
                        help=f"lookahead days for approaching review (default: {DEFAULT_WINDOW_DAYS})")
    parser.add_argument("--assumption-kind", dest="assumption_kinds", action="append", default=None,
                        help="observation category checked for unknown validity (repeatable; "
                             "default: assumption, estimate)")
    parser.add_argument("--max-candidates", type=positive_int, default=DEFAULT_MAX_CANDIDATES)
    parser.add_argument("--max-search-pages", type=positive_int, default=DEFAULT_MAX_SEARCH_PAGES)
    parser.add_argument("--max-depth", type=non_negative_int, default=DEFAULT_MAX_DEPTH)
    parser.add_argument("--max-visits", type=positive_int, default=DEFAULT_MAX_VISITS)
    parser.add_argument("--max-total-visits", type=positive_int, default=DEFAULT_MAX_TOTAL_VISITS)
    parser.add_argument("--max-reads", type=positive_int, default=DEFAULT_MAX_READS)
    parser.add_argument("--max-link-pages", type=positive_int, default=DEFAULT_MAX_LINK_PAGES)
    parser.add_argument("--max-read-pages", type=positive_int, default=DEFAULT_MAX_READ_PAGES)
    parser.add_argument("--json", action="store_true", help="output structured JSON")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    for flag, value in (("root", args.root), ("as", args.actor), ("binary", args.binary)):
        if value == "":
            parser.error(f"--{flag} cannot be empty")
    if args.path == "":
        parser.error("--path cannot be empty")
    for vault in args.vaults:
        if vault == "":
            parser.error("--vault cannot be empty")
    if args.as_of is not None:
        as_of = parse_exact_day(args.as_of)
        if as_of is None:
            parser.error("--as-of requires a valid YYYY-MM-DD calendar date")
    else:
        as_of = datetime.date.today()
    try:
        compute_window_end(as_of, args.window_days)
    except ValueError:
        parser.error("--as-of plus --window-days exceeds the maximum supported date")

    kinds = tuple(args.assumption_kinds) if args.assumption_kinds is not None else DEFAULT_ASSUMPTION_KINDS
    for kind in kinds:
        if kind == "":
            parser.error("--assumption-kind cannot be empty")

    config = {
        "root": args.root,
        "chain": list(args.owners) + [args.actor],
        "binary": args.binary,
        "vaults": list(args.vaults),
        "path": args.path,
        "as_of": as_of,
        "window_days": args.window_days,
        "assumption_kinds": kinds,
        "max_candidates": args.max_candidates,
        "max_search_pages": args.max_search_pages,
        "max_depth": args.max_depth,
        "max_visits": args.max_visits,
        "max_total_visits": args.max_total_visits,
        "max_reads": args.max_reads,
        "max_link_pages": args.max_link_pages,
        "max_read_pages": args.max_read_pages,
    }
    report = run_review(config)
    if args.json:
        print(json.dumps(report, sort_keys=True, indent=2))
    else:
        print(render_text(report))
    return 0 if report["status"] == "complete" else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")
    sys.exit(main())
