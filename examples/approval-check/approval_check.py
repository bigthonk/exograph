#!/usr/bin/env python3
"""Read-only check that a human approval covers an exact cited decision revision.

Consumes Exograph's local stdio MCP interface (`status`, `read`, `links` only)
and never writes to a vault or grants permissions.
"""

import argparse
from contextlib import contextmanager
from datetime import date
import hashlib
import json
from pathlib import Path
import re
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "eval"))
import mcp  # noqa: E402

READ_MAX_LINES = 500
MAX_READ_PAGES = 40
MAX_LINKS_PAGES = 16
LINKS_LIMIT = 100
SESSION_TIMEOUT = 60
START_WAIT = 10.0

READ_ONLY_TOOLS = frozenset({"status", "read", "links"})
VAULT_RE = re.compile(r"^(org|(team|person|agent)/[a-z0-9][a-z0-9-]*)$")
IDENTITY_RE = re.compile(r"^(person|agent):[a-z0-9][A-Za-z0-9-]*$")
PERSON_RE = re.compile(r"^person:[a-z0-9][A-Za-z0-9-]*$")
LINE_ID_RE = re.compile(r"^[0-9a-f]{12}$")
CHECKSUM_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
EXACT_DAY_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
PARTIAL_DATE_RE = re.compile(r"^[0-9]{4}(?:-[0-9]{2}){0,2}$")
POINTER_RE = re.compile(r"\[\[([^\[\]|#]+)#\^([0-9a-f]{12})\]\]")
PROVENANCE_TOKEN_RE = re.compile(r"(?:^|\s)#(stated|inferred|hunch)(?=$|\s)")
OBSERVATION_PREFIX_RE = re.compile(r"^\s*-\s+\[[^\]]+\]\s+")
DATE_TOKEN = r"[0-9]{4}(?:-[0-9]{2}){0,2}"
EFFECTIVE_PREFIX_RE = re.compile(
    rf"^@effective(?::{DATE_TOKEN}|\[{DATE_TOKEN},(?:{DATE_TOKEN})?\))\s+"
)
STAMP_TOKEN_RE = re.compile(r"\(by:[a-z0-9][A-Za-z0-9-]*(?:@[0-9a-f]{8})?\s+\d{4}(?:-\d{2}){0,2}\)")
EFFECTIVE_TOKEN_RE = re.compile(r"@effective(?::\S+|\[[^)\s]*\))")
UNSOURCED_TOKEN_RE = re.compile(r"\(unsourced - owner fiat, [^)]*\)")

DECISION_CATEGORIES = frozenset({"decision", "rule", "requirement", "policy", "supersedes"})
APPROVAL_CATEGORIES = frozenset({"endorsed", "approval"})
AUTOMATED_CATEGORIES = frozenset({
    "test", "result", "check", "checks", "ci", "build", "evidence",
    "run", "metric", "metrics", "lint", "telemetry",
})

# Explicit rejection detection (distinguishes explicit rejection from generic non-approval).
REJECTION_RE = re.compile(
    r"\b(?:reject(?:s|ed|ing|ion)?|deny|denies|denied|denying|revoke[sd]?|revoking|"
    r"withdrawn|withdraws?|veto(?:es|ed|ing)?|disapprove[sd]?|declin(?:e[sd]?|ing)|"
    r"refus(?:e[sd]?|ing)|unapproved|object(?:s|ed|ing)?|"
    r"(?:not|never|do\s+not|don't|cannot|can't|will\s+not|won't)(?:\s+\w+){0,2}\s+"
    r"(?:approve[sd]?|approving|endorse[sd]?|endorsing|"
    r"sign(?:s|ed|ing)?[\s-]+off|ratif(?:y|ies|ied)|confirm(?:s|ed|ing)?|authorize[sd]?))\b",
    re.IGNORECASE,
)

# Closed affirmative grammar binding an unconditional approval/endorsement verb directly
# to the single decision pointer. Unrecognized prose constructions are refused.
CLOSED_APPROVAL_STATEMENT_RE = re.compile(
    r"^(?:approved?|endorsed?|i\s+approve|i\s+endorse)"
    r"(?::|\s+(?:this\s+)?(?:decision|revision))?\s+"
    + POINTER_RE.pattern + r"\.?$",
    re.IGNORECASE | re.ASCII,
)
OWNER_FIAT_RE = re.compile(r"(?:review|direct owner sign-off) ([0-9]{4}-[0-9]{2}-[0-9]{2})")

# Automated/CI metadata indicators in YAML frontmatter, titles, or unsourced rationales.
AUTOMATED_TYPES = frozenset({
    "ci", "ci log", "ci-log", "ci run", "ci-run", "ci check", "ci-check",
    "github actions", "github-actions", "gitlab ci", "gitlab-ci",
    "build", "build log", "build-log", "test", "test log", "test-log",
    "test run", "test-run", "check", "checks", "check run", "check-run",
    "workflow", "workflow run", "workflow-run", "pipeline", "pipeline log",
    "pipeline-log", "automation", "automated", "bot", "jenkins", "circleci",
    "buildkite", "travis", "rehearsal log", "rehearsal-log", "lint", "monitor",
    "alert", "cron", "telemetry", "metrics",
})
AUTOMATED_FM_BOOL_KEYS = frozenset({"automated", "bot", "ci"})
AUTOMATED_FM_PRESENCE_KEYS = frozenset({
    "workflow", "workflow_run", "pipeline", "run_id", "job", "job_id",
    "check_run", "check_suite", "ci_provider", "runner", "generator",
})
AUTOMATED_TITLE_RE = re.compile(
    r"\b(?:github[\s-]+actions|gitlab[\s-]+ci|ci[\s-]+(?:log|run|check|report|status|dashboard)|"
    r"build[\s-]+log|test[\s-]+(?:log|run|suite|results?)|rehearsal[\s-]+log|workflow[\s-]+run|"
    r"check[\s-]+(?:run|suite)|pipeline[\s-]+(?:log|run)|automated[\s-]+(?:check|test|report))\b",
    re.IGNORECASE,
)
AUTOMATED_UNSOURCED_RE = re.compile(
    r"(?:(?:agent|bot|ci|system):[a-z0-9._-]+|"
    r"\b(?:agent|ci|github[\s-]+actions|gitlab[\s-]+ci|jenkins|circleci|buildkite|travis|"
    r"bot|automated|automation|pipeline|workflow|test[\s-]+(?:suite|run|results?)|"
    r"checks?\s+passed|build\s+(?:green|passed))\b)",
    re.IGNORECASE,
)

# Message, page, date, and speaker parsing.
MESSAGE_LINE_RE = re.compile(r"^m([0-9]+)(?:\s+(.*))?$")
PAGE_LINE_RE = re.compile(r"^p\.([0-9]+)(?=\s|$|[:.,;])(.*)$")
DATE_PREFIX_RE = re.compile(
    r"^(?:(?:date|day|when|timestamp|created|updated)\s*[:=-]\s*)?[(\[*#]*\s*"
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]+)?)?"
    r"(?:Z|[+-][0-9]{2}:[0-9]{2})?)?"
    r"(?=$|[\s:.,;)\]*])[)\]*]*",
    re.IGNORECASE,
)
MESSAGE_SPEAKER_RE = re.compile(
    r"^((?:agent|person|bot|ci|system):[A-Za-z0-9._-]+|[^:\n]{1,80}):\s*(.*)$"
)
AUTOMATED_SPEAKER_TOKENS = frozenset({
    "agent", "ci", "bot", "cibot", "ci-bot", "github-actions", "github actions",
    "gitlab-ci", "gitlab ci", "buildkite", "circleci", "jenkins", "travis",
    "workflow", "pipeline", "runner", "test-runner", "linter", "scanner",
    "automation", "automated", "auto-check", "check-bot", "merge-bot",
    "release-bot", "dependabot", "renovate", "actions", "system",
})
BOT_SUFFIX_RE = re.compile(r"\[bot\]$|[-_]bot$", re.IGNORECASE)

# Document-level or standalone CI/automated markers in source bodies (even beyond line 2000).
DOC_AUTOMATED_MARKER_RE = re.compile(
    r"(?:^::(?:notice|warning|error|debug|group|endgroup)::|"
    r"^##\[(?:group|endgroup|section|command|error|warning)\]|"
    r"^\s*(?:GITHUB_RUN_ID|GITHUB_WORKFLOW|GITHUB_ACTIONS|CI)\s*=|"
    r"^\s*(?:runner\s+name|workflow\s+run|check\s+suite|check\s+run|"
    r"job\s+status|ci[-\s]marker|ci[-\s]status|ci[-\s]check)\s*:|"
    r"^\s*(?:source|generator|generated\s+by|produced\s+by)\s*:\s*.*?"
    r"\b(?:github[\s-]+actions|gitlab[\s-]+ci|ci|bot|buildkite|circleci|jenkins|workflow|pipeline|automated)\b|"
    r"\b(?:generated\s+by\s+(?:github[\s-]+actions|gitlab[\s-]+ci|ci|automation|workflow|pipeline)|"
    r"auto-generated\s+by\s+(?:ci|github[\s-]+actions|bot|workflow))\b|"
    r"^\s*\[(?:ci|bot|github[\s-]+actions|automated|workflow|pipeline)\]\s+|"
    r"^\s*(?:github[\s-]+actions|gitlab[\s-]+ci|ci|automated\s+check)\s*:)",
    re.IGNORECASE,
)
UNATTRIBUTED_TEST_OUTPUT_RE = re.compile(
    r"\b(?:\d+\s+of\s+\d+\s+(?:passed|failed)|all\s+\d*\s*(?:checks|tests)\s+passed|"
    r"exit\s+code\s+\d+|(?:tests?|checks?|build|pipeline)\s+(?:passed|succeeded|green))\b",
    re.IGNORECASE,
)

# A title written as a line with `===` or `---` directly under it.
UNDERLINE_RE = re.compile(r"^(?:=+|-+)$")
# Markup that can make a title, a quotation or a code block in a way this checker
# does not read. A source with such a line is not classified.
HTML_TAG_RE = re.compile(r"<(?:[!?/]|[A-Za-z][A-Za-z0-9-]*(?=[\s/>]|$))")
CONTAINER_RE = re.compile(r"^(?:>|(?:[-*+]|[0-9]+[.)])(?=\s))\s*")
UNREAD_BLOCK_RE = re.compile(
    r"^(?:`{3,}|~{3,}"                      # code fence
    r"|(?:(?:[^\w\s]|_)\s*){3,}$"          # rule, underline or table line: symbols only
    r"|=+\s+\S"                             # `= Title`
    r"|(\*{1,3}|_{1,3})[^*_]+\1$)"          # a line that is only emphasis
)

# The plain forms. A source is classified only if every line of it is made of tabs and
# printable ASCII, and the text of each line (see `line_text`) is made of the
# characters below. Then the text the checker compares is, character for character,
# the text a person sees. Whatever may be inline markup is left out: `*`, a `_` at the
# edge of a word, a backquote, `[`, `]`, `\`, `|`, `~`, `^`, `$`, `{`, `}`, a doubled
# `=` or `%`, and a `<`, `>` or `&` that touches other text.
RAW_LINE_RE = re.compile(r"[\t\x20-\x7e]*")
PLAIN_TEXT_RE = re.compile(
    r"(?:[A-Za-z0-9 \t.,;:?!'\"()/+@#-]"
    r"|(?<=[A-Za-z0-9])_(?=[A-Za-z0-9])"   # `_` inside a word
    r"|(?<!=)=(?!=)|(?<!%)%(?!%)"           # a single `=` or `%`
    r"|(?<![^ \t])[<>&](?![^ \t]))*"       # `<`, `>` or `&` standing alone
)

# Supported YAML frontmatter grammar (fail closed on unsupported constructs or duplicate keys).
FM_KEY_RE = re.compile(
    r"""^(?:"([^"\n]+)"|'([^'\n]+)'|([A-Za-z0-9_-]+))\s*:(.*)$"""
)
FM_END_MARKER_RE = re.compile(r"^(?:---|\.\.\.)[ \t]*$")
FM_BLOCK_HEADER_RE = re.compile(r"^[>|](?:[+-][1-9]?|[1-9][+-]?)?(?:\s+#.*)?$")
FM_UNSUPPORTED_VALUE_RE = re.compile(r"^(?:[&*!{?]|<<\s*:)")
# Frontmatter keys whose values decide the classification of a source.
FM_SPEAKER_KEYS = ("author", "authors", "sender", "actor", "actors")
FM_TAG_KEYS = ("tags", "labels", "categories")
FM_READ_KEYS = (frozenset({"title", "type"}) | frozenset(FM_SPEAKER_KEYS) | frozenset(FM_TAG_KEYS)
                | AUTOMATED_FM_BOOL_KEYS)


class InputError(Exception):
    """Caller supplied malformed CLI arguments."""


class MissingData(Exception):
    """Required vault, note, or line is unavailable or inaccessible."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class CoverageError(Exception):
    """Read or link traversal was truncated, cut, or inconsistent."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def sha256_text(text):
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def compute_line_id(raw_line):
    stripped = raw_line.lstrip()
    if stripped.startswith("- "):
        stripped = stripped[2:]
    return hashlib.sha256(stripped.rstrip().encode("utf-8")).hexdigest()[:12]


def was_cut(value):
    """Contract §3.2: any object in a tool answer may carry `cut: true`."""
    if isinstance(value, dict):
        return value.get("cut") is True or any(was_cut(v) for v in value.values())
    if isinstance(value, list):
        return any(was_cut(v) for v in value)
    return False


def parse_exact_day(value, label="date"):
    if not isinstance(value, str) or not EXACT_DAY_RE.fullmatch(value):
        raise InputError(f"invalid {label}: expected YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError as err:
        raise InputError(f"invalid {label}: {err}") from None


def parse_contract_day(value):
    """Contract §4.2: YYYY, YYYY-MM, or YYYY-MM-DD; partial dates start on day 1."""
    if not isinstance(value, str) or not PARTIAL_DATE_RE.fullmatch(value):
        raise ValueError(f"invalid date: {value!r}")
    parts = value.split("-")
    while len(parts) < 3:
        parts.append("01")
    return date.fromisoformat("-".join(parts))


def validate_vault(vault):
    if not isinstance(vault, str) or not VAULT_RE.fullmatch(vault):
        raise InputError("invalid vault id")
    return vault


def validate_note_path(path, *, allow_sources=False):
    if (not isinstance(path, str) or not path or len(path.encode("utf-8")) > 1024
            or "\\" in path or "\0" in path or "\n" in path or "\r" in path
            or "\ufffd" in path or not path.endswith(".md")):
        raise InputError("invalid note path")
    parts = path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise InputError("non-canonical note path")
    if any(part.startswith(".") for part in parts[:-1]):
        raise InputError("hidden directory in note path")
    if not allow_sources and parts[0].casefold() == "sources":
        raise InputError("derived note path cannot be under sources/")
    return path


def validate_line_id(value, label="line_id"):
    if not isinstance(value, str) or not LINE_ID_RE.fullmatch(value):
        raise InputError(f"invalid {label}")
    return value


def validate_checksum(value, label="checksum"):
    if not isinstance(value, str) or not CHECKSUM_RE.fullmatch(value):
        raise InputError(f"invalid {label}")
    return value


def validate_identity(value, *, person_only=False, label="identity"):
    pattern = PERSON_RE if person_only else IDENTITY_RE
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise InputError(f"invalid {label}")
    return value


def validate_chain(actor, principals):
    chain = [validate_identity(p, label="--for") for p in principals]
    chain.append(validate_identity(actor, label="--as"))
    if len(set(chain)) != len(chain):
        raise InputError("duplicate identity in caller chain")
    return chain


class ReadOnlyClient:
    """Read-only stdio MCP client over Exograph's `status`, `read`, and `links`."""

    def __init__(self, binary, root, chain):
        self.chain = list(chain)
        flags = ["--as", chain[-1]] + [x for p in chain[:-1] for x in ("--for", p)]
        self.server = mcp.Server(binary, str(root), flags)
        self.timer = threading.Timer(SESSION_TIMEOUT, self.server.proc.kill)
        self.timer.start()

    def __enter__(self):
        try:
            self.server.handshake(client="exograph-approval-check", version="1")
        except Exception as err:
            self.__exit__(None, None, None)
            raise MissingData("session_unavailable") from err
        return self

    def __exit__(self, *_):
        self.timer.cancel()
        self.server.close()
        if self.server.proc.stdout:
            self.server.proc.stdout.close()

    def call(self, tool, args):
        if tool not in READ_ONLY_TOOLS:
            raise RuntimeError(f"read-only client refused tool {tool!r}")
        deadline = time.monotonic() + START_WAIT
        while True:
            ok, body, _ = self.server.call(tool, args)
            if ok:
                return True, body
            code = body.get("error", {}).get("code") if isinstance(body, dict) else None
            if code != "not_indexed" or time.monotonic() >= deadline:
                return False, body
            time.sleep(0.15)


@contextmanager
def connect(binary, root, chain):
    with ReadOnlyClient(binary, root, chain) as client:
        yield client


def check_status(client, expected_chain, vault):
    """Verify caller identity and vault reach before disclosing any vault state."""
    ok, body = client.call("status", {})
    if not ok:
        raise MissingData("session_unavailable")
    if was_cut(body):
        raise CoverageError("status_cut")
    server = body.get("server")
    if not isinstance(server, dict) or server.get("config_error"):
        raise MissingData("session_unavailable")
    if server.get("chain") != expected_chain:
        raise MissingData("session_unavailable")
    vaults = server.get("vaults")
    if not isinstance(vaults, list) or vault not in vaults:
        raise MissingData("vault_unavailable")
    return body


def vault_index_incomplete(status_body):
    """Require both `skipped.oversize` and `skipped.unreadable` to be exact integer 0."""
    vault_info = status_body.get("vault")
    if not isinstance(vault_info, dict):
        return True
    skipped = vault_info.get("skipped")
    if not isinstance(skipped, dict):
        return True
    if "oversize" not in skipped or "unreadable" not in skipped:
        return True
    oversize = skipped["oversize"]
    unreadable = skipped["unreadable"]
    return (type(oversize) is not int or type(unreadable) is not int
            or oversize != 0 or unreadable != 0)


def count_lines(text):
    """Match Exograph's line_starts: empty text has 0 lines; trailing newline ends last line."""
    if not text:
        return 0
    return text.count("\n") + (0 if text.endswith("\n") else 1)


def read_note_complete(client, vault, note, *, detailed, max_pages=MAX_READ_PAGES,
                       max_lines=READ_MAX_LINES, missing_reason="note_missing"):
    """Read an entire note across pagination boundaries, refusing any truncation or cut."""
    args = {
        "vault": vault,
        "note": note,
        "max_lines": max_lines,
        "verbosity": "detailed" if detailed else "concise",
    }
    chunks = []
    all_lines = []
    all_superseded = []
    all_drift = []
    checksum = None
    expected_start = 1
    expected_total = None

    for page_index in range(max_pages):
        ok, body = client.call("read", args)
        if not ok:
            code = body.get("error", {}).get("code") if isinstance(body, dict) else None
            if page_index == 0 and code == "not_found":
                raise MissingData(missing_reason)
            raise CoverageError("read_failed")
        if was_cut(body):
            raise CoverageError("response_cut")
        if body.get("vaults") != [vault]:
            raise CoverageError("unexpected_vaults")
        loc = body.get("loc")
        if not isinstance(loc, dict) or loc.get("vault") != vault or loc.get("note") != note:
            raise CoverageError("location_mismatch")
        page_checksum = loc.get("checksum")
        if not isinstance(page_checksum, str) or not CHECKSUM_RE.fullmatch(page_checksum):
            raise CoverageError("invalid_checksum")
        if checksum is None:
            checksum = page_checksum
        elif page_checksum != checksum:
            raise CoverageError("note_changed_during_read")

        truncated = body.get("truncated")
        if not isinstance(truncated, bool) or truncated != ("next" in body):
            raise CoverageError("inconsistent_truncation")

        text = body.get("text")
        if not isinstance(text, str):
            raise CoverageError("invalid_text")
        line_count = count_lines(text)

        span = loc.get("lines")
        if page_index == 0 and not truncated and span is None:
            first, last = 1, line_count
        else:
            if (not isinstance(span, list) or len(span) != 2
                    or not all(type(n) is int and n >= 1 for n in span)
                    or span[0] > span[1]):
                raise CoverageError("invalid_span")
            first, last = span
            if first != expected_start or (last - first + 1) != line_count:
                raise CoverageError("span_gap_or_overlap")
            if expected_total is not None and last > expected_total:
                raise CoverageError("span_past_end")

        chunks.append(text)
        if detailed:
            if "lines" not in body or not isinstance(body["lines"], list):
                raise CoverageError("missing_detailed_lines")
            all_lines.extend(body["lines"])
        if "superseded" in body and isinstance(body["superseded"], list):
            all_superseded.extend(body["superseded"])
        if "drift" in body and isinstance(body["drift"], list):
            all_drift.extend(body["drift"])

        if not truncated:
            if expected_total is not None and last != expected_total:
                raise CoverageError("truncated_before_end")
            full_text = "".join(chunks)
            if sha256_text(full_text) != checksum:
                raise CoverageError("checksum_mismatch_after_reassembly")
            return {
                "vault": vault,
                "note": note,
                "checksum": checksum,
                "text": full_text,
                "line_count": count_lines(full_text),
                "lines": all_lines,
                "superseded": all_superseded,
                "drift": all_drift,
            }

        nxt = body.get("next")
        if (not isinstance(nxt, list) or len(nxt) != 2
                or not all(type(n) is int and n >= 1 for n in nxt)
                or nxt[0] != last + 1 or nxt[1] < nxt[0]):
            raise CoverageError("invalid_next_span")
        if expected_total is None:
            expected_total = nxt[1]
        elif nxt[1] != expected_total:
            raise CoverageError("inconsistent_total_lines")
        expected_start = nxt[0]
        args = {
            "vault": vault,
            "note": note,
            "lines": nxt,
            "max_lines": max_lines,
            "verbosity": "detailed" if detailed else "concise",
        }

    raise CoverageError("read_page_limit_exceeded")


def read_links_complete(client, vault, note, line_id, *, direction, kinds,
                        max_pages=MAX_LINKS_PAGES):
    """Fetch every link edge for an observation line, refusing cuts or page exhaustion."""
    args = {
        "vault": vault,
        "note": note,
        "line_id": line_id,
        "direction": direction,
        "kind": list(kinds),
        "depth": 1,
        "limit": LINKS_LIMIT,
    }
    edges = []
    cursors = set()
    for _ in range(max_pages):
        ok, body = client.call("links", args)
        if not ok:
            raise CoverageError("links_failed")
        if was_cut(body):
            raise CoverageError("links_cut")
        if not isinstance(body.get("vaults"), list) or vault not in body["vaults"]:
            raise CoverageError("unexpected_links_vaults")
        more = body.get("more")
        if not isinstance(more, bool) or more != ("cursor" in body):
            raise CoverageError("inconsistent_links_pagination")
        page_edges = body.get("edges")
        if not isinstance(page_edges, list):
            raise CoverageError("invalid_links_edges")
        for edge in page_edges:
            if (not isinstance(edge, dict) or type(edge.get("depth")) is not int or edge["depth"] != 1
                    or edge.get("kind") not in kinds):
                raise CoverageError("invalid_links_edges")
        edges.extend(page_edges)
        if not more:
            return edges
        cursor = body.get("cursor")
        if not isinstance(cursor, str) or not cursor or cursor in cursors:
            raise CoverageError("invalid_links_cursor")
        cursors.add(cursor)
        args = dict(args, cursor=cursor)
    raise CoverageError("links_page_limit_exceeded")


def extract_observation(doc, line_id, *, missing_reason, ambiguous_reason):
    """Find a unique observation by line_id and verify it against the full note text."""
    matches = [obs for obs in doc["lines"] if obs.get("loc", {}).get("line_id") == line_id]
    if not matches:
        raise MissingData(missing_reason)
    if len(matches) > 1:
        raise CoverageError(ambiguous_reason)
    obs = matches[0]
    loc = obs["loc"]
    span = loc.get("lines")
    if (loc.get("vault") != doc["vault"] or loc.get("note") != doc["note"]
            or loc.get("checksum") != doc["checksum"]
            or not isinstance(span, list) or len(span) != 2 or span[0] != span[1]):
        raise CoverageError("observation_location_mismatch")
    raw_lines = doc["text"].replace("\r\n", "\n").split("\n")
    number = span[0]
    if not 1 <= number <= len(raw_lines):
        raise CoverageError("observation_line_out_of_range")
    raw_line = raw_lines[number - 1]
    if not raw_line.lstrip().startswith("- ") or compute_line_id(raw_line) != line_id:
        raise CoverageError("observation_text_mismatch")
    return obs, raw_line


def authorship_info(author):
    """Explicitly identify who acted for whom."""
    chain = list(author.get("chain") or [])
    actor = author.get("actor")
    acted_for = chain[0] if len(chain) > 1 else None
    kind = author.get("kind")
    return {
        "actor": actor,
        "acted_for": acted_for,
        "chain": chain,
        "owners": dict(author.get("owners") or {}),
        "kind": kind,
        "origin": author.get("origin"),
        "identity_trust": author.get("identity_trust"),
        "delegated": len(chain) > 1,
    }


def canonical_suffix(obs):
    """Rebuild the Contract §4.2 `note_append` suffix from detailed observation fields."""
    if not obs.get("written") or not obs.get("date") or not obs.get("provenance"):
        return None
    author = obs["author"]
    actor_name = author["actor"].partition(":")[2]
    parts = [f" #{obs['provenance']} (by:{actor_name}@{author['id']} {obs['written']})"]
    for source in obs.get("sources") or []:
        parts.append(f" src:[[{source['target']}]]")
        at = source.get("at")
        if at:
            parts.append((" " if at.startswith("p.") else " @") + at)
    if "unsourced" in obs:
        parts.append(f" (unsourced - owner fiat, {obs['unsourced']})")
    parts.append(f" ({obs['date']})")
    return "".join(parts)


def statement_with_pointers(raw_line, suffix):
    """Remove only the verified suffix, never tokens embedded in the statement."""
    text = OBSERVATION_PREFIX_RE.sub("", raw_line.strip().removesuffix(suffix))
    return EFFECTIVE_PREFIX_RE.sub("", text).strip()


YAML_SIMPLE_ESCAPES = {
    "0": "\0", "a": "\a", "b": "\b", "t": "\t", "\t": "\t",
    "n": "\n", "v": "\v", "f": "\f", "r": "\r", "e": "\x1b",
    " ": " ", '"': '"', "/": "/", "\\": "\\",
}


def decode_double_quoted_yaml(content):
    """Decode YAML 1.2 double-quoted escapes including escaped line breaks; fail closed otherwise."""
    out = []
    i = 0
    n = len(content)
    while i < n:
        ch = content[i]
        if ch == "\n":
            # Unescaped multiline fold: trim surrounding horizontal spaces and fold to one space.
            while out and out[-1] in (" ", "\t"):
                out.pop()
            i += 1
            while i < n and content[i] in (" ", "\t"):
                i += 1
            out.append(" ")
            continue
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        if i + 1 >= n:
            return "", False
        esc = content[i + 1]
        if esc == "\n":
            # YAML 1.2 escaped line break: suppress line break and following indentation.
            i += 2
            while i < n and content[i] in (" ", "\t"):
                i += 1
            continue
        if esc in YAML_SIMPLE_ESCAPES:
            out.append(YAML_SIMPLE_ESCAPES[esc])
            i += 2
        elif esc == "x" and i + 4 <= n:
            hex_part = content[i + 2:i + 4]
            if not re.fullmatch(r"[0-9A-Fa-f]{2}", hex_part):
                return "", False
            out.append(chr(int(hex_part, 16)))
            i += 4
        elif esc == "u" and i + 6 <= n:
            hex_part = content[i + 2:i + 6]
            if not re.fullmatch(r"[0-9A-Fa-f]{4}", hex_part):
                return "", False
            out.append(chr(int(hex_part, 16)))
            i += 6
        elif esc == "U" and i + 10 <= n:
            hex_part = content[i + 2:i + 10]
            if not re.fullmatch(r"[0-9A-Fa-f]{8}", hex_part):
                return "", False
            codepoint = int(hex_part, 16)
            if codepoint > 0x10FFFF:
                return "", False
            out.append(chr(codepoint))
            i += 10
        else:
            return "", False
    return "".join(out), True


def unquote_yaml_scalar(value):
    """Decode a YAML single/double-quoted or plain scalar; fail closed on unsupported forms."""
    stripped = value.strip()
    if not stripped:
        return "", True
    if stripped[0] == "'":
        out = []
        i = 1
        while i < len(stripped):
            if stripped[i] == "'":
                if i + 1 < len(stripped) and stripped[i + 1] == "'":
                    out.append("'")
                    i += 2
                    continue
                trailing = stripped[i + 1:].strip()
                if trailing and not trailing.startswith("#"):
                    return "", False
                return " ".join("".join(out).split()), True
            out.append(stripped[i])
            i += 1
        return "", False
    if stripped[0] == '"':
        i = 1
        while i < len(stripped):
            if stripped[i] == "\\" and i + 1 < len(stripped):
                i += 2
                continue
            if stripped[i] == '"':
                trailing = stripped[i + 1:].strip()
                if trailing and not trailing.startswith("#"):
                    return "", False
                return decode_double_quoted_yaml(stripped[1:i])
            i += 1
        return "", False
    if FM_UNSUPPORTED_VALUE_RE.match(stripped) or stripped.startswith("#"):
        return "", False
    if "\n" in stripped:
        stripped = " ".join(part.strip() for part in stripped.split("\n") if part.strip())
    cleaned = re.sub(r"\s+#.*$", "", stripped).strip()
    if ": " in cleaned or cleaned.endswith(":"):
        return "", False
    return cleaned, True


def parse_yaml_value(raw_lines):
    """Parse an inline or indented YAML value (flow list or scalar) uniformly."""
    if not raw_lines:
        return "", True
    first_stripped = raw_lines[0].strip()
    if first_stripped.startswith("["):
        joined = "\n".join(raw_lines).strip()
        bracket = re.fullmatch(r"\[(.*?)\](?:[ \t]+#[^\n]*)?", joined, re.DOTALL)
        if not bracket:
            return None, False
        inner = bracket.group(1).strip()
        if not inner:
            return [], True
        if any(ch in inner for ch in "[]{}#"):
            return None, False
        items = []
        for elem in inner.split(","):
            val, ok = unquote_yaml_scalar(elem)
            if not ok:
                return None, False
            items.append(val)
        return items, True
    if FM_BLOCK_HEADER_RE.fullmatch(first_stripped):
        joiner = "\n" if first_stripped.startswith("|") else " "
        return joiner.join(line.strip() for line in raw_lines[1:]), True
    # Preserve physical line boundaries so double-quoted escaped line breaks decode accurately.
    raw_text = "\n".join(raw_lines)
    return unquote_yaml_scalar(raw_text)


def parse_frontmatter(text):
    """Parse a strict flat YAML frontmatter subset; fail closed on unsupported/duplicate syntax."""
    normalized = text.removeprefix("\ufeff").replace("\r\n", "\n")
    lines = normalized.split("\n")
    if not lines or not FM_END_MARKER_RE.fullmatch(lines[0]) or not lines[0].startswith("---"):
        return {}, lines, 1, bool(re.match(r"^\s*---(?:\s|$)", normalized))
    # Closing `---` / `...` must be at column 0 (never indented inside a block scalar).
    end_idx = None
    for idx in range(1, len(lines)):
        if FM_END_MARKER_RE.fullmatch(lines[idx]):
            end_idx = idx
            break
    if end_idx is None:
        return {}, lines, 1, True

    fm_lines = lines[1:end_idx]
    data = {}
    i = 0
    while i < len(fm_lines):
        line = fm_lines[i]
        if not line.strip() or line.lstrip().startswith("#"):
            i += 1
            continue
        if line.startswith((" ", "\t")):
            return data, lines[end_idx + 1:], end_idx + 2, True
        match = FM_KEY_RE.match(line)
        if not match:
            return data, lines[end_idx + 1:], end_idx + 2, True
        if match.group(1) is not None:
            raw_key, ok_k = decode_double_quoted_yaml(match.group(1))
            if not ok_k:
                return data, lines[end_idx + 1:], end_idx + 2, True
        else:
            raw_key = match.group(2) if match.group(2) is not None else match.group(3)
        key = raw_key.strip().lower()
        if key in data:
            return data, lines[end_idx + 1:], end_idx + 2, True
        rest = match.group(4).strip()
        if rest.startswith("#"):
            rest = ""
        i += 1

        if FM_BLOCK_HEADER_RE.fullmatch(rest):
            block_parts = []
            while i < len(fm_lines) and (fm_lines[i].startswith((" ", "\t")) or not fm_lines[i].strip()):
                block_parts.append(fm_lines[i].strip())
                i += 1
            joiner = "\n" if rest.startswith("|") else " "
            data[key] = joiner.join(p for p in block_parts if p).strip()
            continue

        if rest == "":
            items = []
            value_lines = []
            while i < len(fm_lines):
                nxt = fm_lines[i]
                if not nxt.strip() or nxt.lstrip().startswith("#"):
                    i += 1
                    continue
                if not nxt.startswith((" ", "\t")):
                    break
                list_match = re.match(r"^\s*-\s+(.*)$", nxt)
                if list_match:
                    if value_lines:
                        return data, lines[end_idx + 1:], end_idx + 2, True
                    item_raw = list_match.group(1).strip()
                    if FM_KEY_RE.match(item_raw):
                        return data, lines[end_idx + 1:], end_idx + 2, True
                    val, ok = unquote_yaml_scalar(item_raw)
                    if not ok:
                        return data, lines[end_idx + 1:], end_idx + 2, True
                    items.append(val)
                    i += 1
                else:
                    if items or FM_KEY_RE.match(nxt.strip()):
                        return data, lines[end_idx + 1:], end_idx + 2, True
                    value_lines.append(nxt)
                    i += 1
            if items:
                data[key] = items
            elif value_lines:
                val, ok = parse_yaml_value(value_lines)
                if not ok:
                    return data, lines[end_idx + 1:], end_idx + 2, True
                data[key] = val
            else:
                data[key] = ""
            continue

        # Value starts on the key line and may continue on indented lines.
        value_lines = [rest]
        while i < len(fm_lines):
            nxt = fm_lines[i]
            if nxt.startswith((" ", "\t")) and nxt.strip() and not nxt.lstrip().startswith("#"):
                value_lines.append(nxt)
                i += 1
            else:
                break
        val, ok = parse_yaml_value(value_lines)
        if not ok:
            return data, lines[end_idx + 1:], end_idx + 2, True
        data[key] = val

    return data, lines[end_idx + 1:], end_idx + 2, False


def note_title(text, path):
    fm, body_lines, _, _ = parse_frontmatter(text)
    title = fm.get("title")
    if isinstance(title, str) and title.strip():
        return title.strip()
    for line in body_lines:
        if line.startswith("# "):
            return line[2:].strip()
    return Path(path).stem


def note_matches_target(path, title, target):
    """Match Exograph's name resolution: exact path, exact title, or case-folded title."""
    trimmed = target.strip()
    if path in (target, trimmed):
        return True
    if title in (target, trimmed):
        return True
    return title.casefold() == trimmed.casefold()


def normalize_spaces(value):
    return " ".join(str(value).split()).strip().lower()


def text_words(value):
    """The words of a text in lower case: its runs of ASCII letters and digits."""
    return re.findall(r"[a-z0-9]+", str(value).lower())


AUTOMATED_SPEAKER_WORDS = frozenset(tuple(text_words(t)) for t in AUTOMATED_SPEAKER_TOKENS)
AUTOMATED_TYPE_WORDS = frozenset(tuple(text_words(t)) for t in AUTOMATED_TYPES)


def is_automated_type(value):
    """Whether a frontmatter type or tag names automation, whatever punctuation is around it."""
    return (normalize_spaces(value) in AUTOMATED_TYPES
            or tuple(text_words(value)) in AUTOMATED_TYPE_WORDS)


def is_automated_title(text):
    """Whether a title names automation, as written or without its punctuation.

    The second form keeps `_` in a word, as the pattern does: `"GitHub" Actions run`
    is read as `GitHub Actions run`, and `GITHUB_ACTIONS` stays one word.
    """
    return bool(AUTOMATED_TITLE_RE.search(text)
                or AUTOMATED_TITLE_RE.search(" ".join(re.findall(r"[A-Za-z0-9_]+", text))))


def is_automated_speaker(speaker):
    norm = normalize_spaces(speaker)
    if not norm:
        return True
    # The words decide, not the punctuation around them: `"ci-bot"`, `(workflow)`, `CI.`.
    words = text_words(norm)
    if tuple(words) in AUTOMATED_SPEAKER_WORDS:
        return True
    if set(words) & {"bot", "ci", "buildkite", "circleci", "jenkins"}:
        return True
    if ("github", "actions") in zip(words, words[1:]):
        return True
    # An identity anywhere in it, as in `10:30 agent:helper`.
    if re.search(r"(?<![a-z0-9])(?:agent|bot|ci|system):[a-z0-9]", norm):
        return True
    if norm.startswith(("agent:", "bot:", "ci:", "system:")):
        return True
    if BOT_SUFFIX_RE.search(norm):
        return True
    if norm in AUTOMATED_SPEAKER_TOKENS:
        return True
    tokens = set(re.split(r"[\s/()]+", norm))
    if tokens & {"bot", "ci", "github-actions", "gitlab-ci", "buildkite", "circleci", "jenkins"}:
        return True
    subtokens = set(re.split(r"[\s/()_-]+", norm))
    if subtokens & {"bot", "ci"}:
        return True
    return False


def speaker_candidates(content):
    """The texts that may name the speaker of a line.

    They are what stands before the first colon, and what stands before the first
    colon that ends a word (one before a space or the line end). The two differ in
    `10:30 ci-bot: Approved.` and in `https://example.org ci-bot: Approved.`. There
    the name is also taken alone, after the last word that has a colon of its own.
    """
    candidates = []
    first = content.find(":")
    if first > 0:
        candidates.append(content[:first])
    closing = re.search(r":(?=\s|$)", content)
    if closing and closing.start() > 0 and closing.start() != first:
        whole = content[:closing.start()]
        candidates.append(whole)
        words = whole.split()
        last = max(at for at, word in enumerate(words) if ":" in word)
        if words[last + 1:]:
            candidates.append(" ".join(words[last + 1:]))
    return candidates


def heading_text(line):
    """Return the text of a `#` heading line of any level, or None for any other line."""
    stripped = line.strip()
    if not stripped.startswith("#"):
        return None
    return stripped.lstrip("#").rstrip("#").strip()


def underlined_titles(body_lines):
    """Map the index of each line with `===` or `---` directly under it to its title text.

    The underline is the next line. Markdown makes one heading of the whole paragraph
    that ends at the underline, so the title text is that paragraph with its lines joined.
    """
    titles = {}
    paragraph = []
    for idx, line in enumerate(body_lines):
        stripped = line.strip()
        if UNDERLINE_RE.fullmatch(stripped):
            if paragraph:
                titles[idx - 1] = " ".join(paragraph)
            paragraph = []
        elif not stripped or heading_text(line) is not None:
            paragraph = []
        else:
            paragraph.append(stripped)
    return titles


def line_text(line):
    """The text of a body line, the part that is held to the plain forms.

    It is the line without the spaces and tabs at its ends, without the `#` marks of a
    heading, and without the quotation marks `>` and list markers (`-`, `*`, `+`, `1.`
    or `1)` before a space) it begins with. Nothing else is taken off.
    """
    text = heading_text(line)
    if text is None:
        text = line.strip()
    while True:
        container = CONTAINER_RE.match(text)
        if not container:
            return text
        text = text[container.end():]


def reduce_line(line):
    """Reduce a line to what it says, for the speaker and marker checks.

    Taken off the front, as often as they come: spaces and tabs, a quotation mark `>`,
    a list marker and a location prefix (`m<N>`, `p.<N>`, or a date with its label).
    This reads more of a line than `line_text` takes off. It excuses no character.
    """
    text = line.strip()
    while True:
        shorter = strip_location_prefixes(text)
        container = CONTAINER_RE.match(shorter)
        if container:
            shorter = shorter[container.end():]
        if shorter == text:
            return text
        text = shorter


def is_plain_text(text):
    """Whether a text has only characters that are shown as they are written."""
    return PLAIN_TEXT_RE.fullmatch(text) is not None


def has_unsupported_markup(line):
    """Whether a body line is in a form this checker does not read.

    A line is read if it is empty, a `#` heading, a rule of dashes, a line of `=`, or
    plain text, and if the text of it (see `line_text`) is plain (see `PLAIN_TEXT_RE`).
    Not read: a character other than a tab or printable ASCII, any character that may
    be inline markup, HTML tags, code fences, a heading or an underline inside a
    quotation or a list item, a line of three or more symbols that is not a rule of
    dashes, and `= Title`.
    """
    if not RAW_LINE_RE.fullmatch(line):
        return True
    stripped = line.strip()
    if HTML_TAG_RE.search(stripped):
        return True
    if heading_text(line) is not None:
        return not is_plain_text(line_text(line))
    if not stripped.strip("- \t"):
        return False
    inner = strip_location_prefixes(stripped)
    contained = False
    while True:
        if UNREAD_BLOCK_RE.match(inner):
            return True
        if contained and (inner.startswith("#") or UNDERLINE_RE.fullmatch(inner)):
            return True
        container = CONTAINER_RE.match(inner)
        if not container:
            break
        inner = inner[container.end():]
        contained = True
    if UNDERLINE_RE.fullmatch(stripped):
        return False
    return not is_plain_text(line_text(line))


def first_unsupported_markup(body_lines, body_start):
    """Line number of the first body line with unsupported markup, or None."""
    underlines = {idx + 1 for idx in underlined_titles(body_lines)}
    for idx, line in enumerate(body_lines):
        if idx in underlines:
            if not RAW_LINE_RE.fullmatch(line):
                return body_start + idx
        elif has_unsupported_markup(line):
            return body_start + idx
    return None


def first_unread_frontmatter(fm, fm_lines):
    """Line number of the first frontmatter line the checker does not read, or None.

    Every line must be tabs and printable ASCII. Every key, and every value of a key
    that decides the classification (`FM_READ_KEYS`), must be plain text once decoded.
    """
    for idx, line in enumerate(fm_lines):
        if not RAW_LINE_RE.fullmatch(line):
            return idx + 1
    key_lines = [
        idx + 1 for idx, line in enumerate(fm_lines)
        if 0 < idx < len(fm_lines) - 1 and line.strip()
        and not line.startswith((" ", "\t", "#"))
    ]
    if len(key_lines) != len(fm):
        key_lines = [1] * len(fm)
    for (key, value), lineno in zip(fm.items(), key_lines):
        parts = [key]
        if key in FM_READ_KEYS:
            for item in (value if isinstance(value, list) else [value]):
                parts += str(item).split("\n")
        if not all(is_plain_text(part) for part in parts):
            return lineno
    return None


def unsupported_markup_line(text):
    """Line number in a source of the first line the checker does not read, or None."""
    fm, body_lines, body_start, _ = parse_frontmatter(text)
    fm_lines = text.removeprefix("\ufeff").replace("\r\n", "\n").split("\n")[:body_start - 1]
    found = first_unread_frontmatter(fm, fm_lines)
    if found is not None:
        return found
    return first_unsupported_markup(body_lines, body_start)


def frontmatter_automated_reasons(fm, body_lines):
    reasons = []
    fm_type = fm.get("type")
    if isinstance(fm_type, str) and is_automated_type(fm_type):
        reasons.append("automated_source_metadata")
    elif isinstance(fm_type, list):
        if (any(is_automated_type(item) for item in fm_type)
                or is_automated_type(" ".join(str(x) for x in fm_type))):
            reasons.append("automated_source_metadata")
    for key in FM_TAG_KEYS:
        val = fm.get(key)
        items = val if isinstance(val, list) else ([val] if isinstance(val, str) else [])
        if any(is_automated_type(item) for item in items):
            reasons.append("automated_source_metadata")
    for key in AUTOMATED_FM_BOOL_KEYS:
        val = fm.get(key)
        if isinstance(val, str) and (val.strip().lower() in ("true", "yes", "1")
                                     or text_words(val) in (["true"], ["yes"], ["1"])):
            reasons.append("automated_source_metadata")
    for key in AUTOMATED_FM_PRESENCE_KEYS:
        val = fm.get(key)
        if isinstance(val, str) and val.strip():
            reasons.append("automated_source_metadata")
        elif isinstance(val, list) and val:
            reasons.append("automated_source_metadata")
    for key in FM_SPEAKER_KEYS:
        val = fm.get(key)
        items = val if isinstance(val, list) else ([val] if isinstance(val, str) else [])
        if any(str(item).strip() and is_automated_speaker(str(item)) for item in items):
            reasons.append("automated_source_metadata")
    title = fm.get("title")
    if isinstance(title, str) and is_automated_title(title):
        reasons.append("automated_source_metadata")
    # Every heading is a title, not only the first: a neutral one may come before it.
    # It is one whether it starts with `#` or has `===` or `---` under it.
    titles = [heading_text(line) for line in body_lines]
    titles += underlined_titles(body_lines).values()
    if any(text and is_automated_title(text) for text in titles):
        reasons.append("automated_source_metadata")
    return sorted(set(reasons))


def strip_location_prefixes(line):
    """Repeatedly strip all leading `m<N>`, `p.<N>`, and delimited `YYYY-MM-DD` markers."""
    s = line.strip()
    while s:
        m = MESSAGE_LINE_RE.match(s)
        if m:
            s = (m.group(2) or "").strip()
            continue
        p = PAGE_LINE_RE.match(s)
        if p:
            s = p.group(2).lstrip(" \t:.,;-").strip()
            continue
        d = DATE_PREFIX_RE.match(s)
        if d:
            s = s[d.end():].lstrip(" \t:.,;-").strip()
            continue
        break
    return s


def has_doc_marker(line):
    """Whether a document-level CI marker starts the line in any form it can take.

    The forms are the raw line, the line without location prefixes and the reduced
    line (see `reduce_line`), and for a heading also its text in these forms, since
    the marker patterns are anchored at the line start.
    """
    forms = [line, strip_location_prefixes(line), reduce_line(line)]
    text = heading_text(line)
    if text:
        forms += [text, strip_location_prefixes(text), reduce_line(text)]
    return any(form and DOC_AUTOMATED_MARKER_RE.search(form) for form in forms)


def inspect_lines_block(lines_with_no, not_content=frozenset()):
    """Inspect a block of `(lineno, text)` lines uniformly across all citation forms.

    Checks both raw lines and prefix-stripped content for document-level CI markers,
    automated speakers, unattributed test output, and substantive non-empty content.
    The text of a heading is inspected the same way, but is never substantive content.
    Nor is a line whose number is in `not_content`: an underlined title or its underline.
    """
    automated_line = None
    has_substantive = False
    for lineno, raw_line in lines_with_no:
        stripped = raw_line.strip()
        if not stripped or stripped == "---":
            continue
        heading = heading_text(raw_line)
        is_content = heading is None and lineno not in not_content
        if has_doc_marker(raw_line):
            if automated_line is None:
                automated_line = lineno
        content = reduce_line(raw_line if heading is None else heading)
        if not content:
            continue
        if any(is_automated_speaker(candidate) for candidate in speaker_candidates(content)):
            if automated_line is None:
                automated_line = lineno
        speaker_match = MESSAGE_SPEAKER_RE.match(content)
        if speaker_match:
            speaker, spoken = speaker_match.groups()
            if is_automated_speaker(speaker):
                if automated_line is None:
                    automated_line = lineno
            if is_content and spoken.strip(" \t:.,;-()[]"):
                has_substantive = True
        else:
            if UNATTRIBUTED_TEST_OUTPUT_RE.search(content):
                if automated_line is None:
                    automated_line = lineno
            if is_content and content.strip(" \t:.,;-()[]"):
                has_substantive = True
    return automated_line, has_substantive


def parse_messages(body_lines, start_line_no):
    """Extract `m<N> ...` message blocks with `(lineno, text)` lines."""
    messages = []
    current = None
    for offset, line in enumerate(body_lines):
        lineno = start_line_no + offset
        match = MESSAGE_LINE_RE.match(line.strip())
        if match:
            if current is not None:
                messages.append(current)
            current = {
                "id": "m" + match.group(1),
                "start_line": lineno,
                "lines": [(lineno, line)],
            }
        elif current is not None:
            if (line.startswith("#") or line.strip() == "---"
                    or PAGE_LINE_RE.match(line.strip()) or DATE_PREFIX_RE.match(line.strip())):
                messages.append(current)
                current = None
            elif line.strip():
                current["lines"].append((lineno, line))
    if current is not None:
        messages.append(current)
    return messages


def parse_pages(body_lines, start_line_no):
    """Extract `p.<N> ...` page sections with `(lineno, text)` lines."""
    pages = []
    current = None
    for offset, line in enumerate(body_lines):
        lineno = start_line_no + offset
        match = PAGE_LINE_RE.match(line.strip())
        if match:
            if current is not None:
                pages.append(current)
            current = {
                "id": "p." + match.group(1),
                "start_line": lineno,
                "lines": [(lineno, line)],
            }
        elif current is not None:
            current["lines"].append((lineno, line))
    if current is not None:
        pages.append(current)
    return pages


def analyze_source(doc, at):
    """Inspect a completely read source document for automated markers and `at` coverage.

    Returns `(classification, reasons, marker_line, citation_resolved)`.
    """
    fm, body_lines, body_start, fm_unsupported = parse_frontmatter(doc["text"])
    if fm_unsupported:
        return "unknown", ["unsupported_frontmatter"], None, False

    all_body_lines = [(body_start + idx, ln) for idx, ln in enumerate(body_lines)]
    reasons = frontmatter_automated_reasons(fm, body_lines)

    # Document-level automated markers anywhere in the file (including beyond line 2000),
    # checking raw and prefix-stripped lines and the text of every heading.
    marker_line = None
    for lineno, line in all_body_lines:
        if has_doc_marker(line):
            marker_line = lineno
            reasons.append("automated_source_marker")
            break

    # A line with `===` or `---` under it is a title and never the cited content.
    # It still counts as a line of the message, page or dated section it ends.
    not_content = frozenset(
        body_start + idx + step for idx in underlined_titles(body_lines) for step in (0, 1)
    )
    whole_auto_line, body_substantive = inspect_lines_block(all_body_lines, not_content)
    citation_resolved = True
    if not body_substantive:
        reasons.append("empty_source")
        citation_resolved = False
    # No form of the citation is classified unless every line is in a form that is read.
    if unsupported_markup_line(doc["text"]) is not None:
        reasons.append("unsupported_source_markup")
        citation_resolved = False

    if at is None:
        if whole_auto_line is not None:
            if marker_line is None:
                marker_line = whole_auto_line
            reasons.append("automated_source_marker")
    elif at.startswith("m"):
        matched = [m for m in parse_messages(body_lines, body_start) if m["id"] == at]
        if not matched:
            reasons.append("cited_message_missing")
            citation_resolved = False
        elif len(matched) > 1:
            reasons.append("ambiguous_message_number")
            citation_resolved = False
        else:
            found_line, has_content = inspect_lines_block(matched[0]["lines"], not_content)
            if found_line is not None:
                if marker_line is None:
                    marker_line = found_line
                reasons.append("automated_source_marker")
            if not has_content:
                reasons.append("empty_cited_location")
                citation_resolved = False
    elif at.startswith("p."):
        matched = [p for p in parse_pages(body_lines, body_start) if p["id"] == at]
        if not matched:
            reasons.append("cited_page_missing")
            citation_resolved = False
        elif len(matched) > 1:
            reasons.append("ambiguous_page_number")
            citation_resolved = False
        else:
            found_line, has_content = inspect_lines_block(matched[0]["lines"], not_content)
            if found_line is not None:
                if marker_line is None:
                    marker_line = found_line
                reasons.append("automated_source_marker")
            if not has_content:
                reasons.append("empty_cited_location")
                citation_resolved = False
    else:
        date_re = re.compile(
            r"(?<![0-9A-Za-z_-])" + re.escape(at)
            + r"(?=(?:T[0-9]{2}:[0-9]{2}|(?![0-9A-Za-z_-])))"
        )
        in_fm = any(
            isinstance(v, str) and date_re.search(v)
            for k, v in fm.items()
            if k in ("date", "created", "updated", "title")
        )
        matched_indices = [
            idx for idx, line in enumerate(body_lines) if date_re.search(line)
        ]
        if not matched_indices and not in_fm:
            reasons.append("cited_date_missing")
            citation_resolved = False
        elif in_fm:
            if whole_auto_line is not None:
                if marker_line is None:
                    marker_line = whole_auto_line
                reasons.append("automated_source_marker")
            if not body_substantive:
                reasons.append("empty_cited_location")
                citation_resolved = False
        else:
            section_lines = []
            for start_i in matched_indices:
                section_lines.append((body_start + start_i, body_lines[start_i]))
                for j in range(start_i + 1, len(body_lines)):
                    nxt = body_lines[j]
                    nxt_stripped = nxt.strip()
                    if (nxt.startswith("#") or nxt_stripped == "---"
                            or PAGE_LINE_RE.match(nxt_stripped)
                            or re.search(r"(?<!\w)[0-9]{4}-[0-9]{2}-[0-9]{2}(?![0-9])", nxt)
                            or date_re.search(nxt)):
                        break
                    section_lines.append((body_start + j, nxt))
            found_line, has_content = inspect_lines_block(section_lines, not_content)
            if has_content:
                cleaned_section = [
                    (ln_no, date_re.sub("", ln)) for ln_no, ln in section_lines
                ]
                cleaned_auto, has_content = inspect_lines_block(cleaned_section, not_content)
                if found_line is None:
                    found_line = cleaned_auto
            if found_line is not None:
                if marker_line is None:
                    marker_line = found_line
                reasons.append("automated_source_marker")
            if not has_content:
                reasons.append("empty_cited_location")
                citation_resolved = False

    reasons = sorted(set(reasons))
    if any(r in ("automated_source_metadata", "automated_source_marker") for r in reasons):
        return "automated", reasons, marker_line, citation_resolved
    if not citation_resolved or reasons:
        return "unknown", reasons, marker_line, citation_resolved
    return "human", [], None, True


def check_validity(valid, effective_day, *, prefix):
    """Evaluate Contract §4.2 validity interval `[from, to)` on `effective_day`."""
    if not isinstance(valid, dict) or "from" not in valid:
        return [f"{prefix}_undated"]
    try:
        start = parse_contract_day(valid["from"])
        end = parse_contract_day(valid["to"]) if "to" in valid else None
    except ValueError:
        return [f"{prefix}_undated"]
    if end is not None and end < start:
        return [f"{prefix}_withdrawn"]
    if effective_day < start:
        return [f"{prefix}_not_yet_effective"]
    if end is not None and effective_day >= end:
        return ["expired_endorsement" if prefix == "approval" else f"{prefix}_expired"]
    return []


def classify_status(reasons):
    """Map the complete set of detected reasons to a single primary status and exit code."""
    if not reasons:
        return "approved", 0
    rset = set(reasons)

    # Hard coverage failures always return unknown_source_coverage (exit 2).
    hard_coverage = {
        "note_truncated", "source_truncated", "links_truncated",
        "snapshot_changed", "incomplete_vault_index",
        "incomplete_verification_invariant", "ambiguous_decision_revision",
        "ambiguous_source_revision",
    }
    if rset & hard_coverage:
        return "unknown_source_coverage", 2

    if rset & {
        "automated_category", "automated_decision_category",
        "automated_source_metadata", "automated_source_marker",
        "automated_unsourced_rationale",
    }:
        return "automated_evidence", 1
    if rset & {"inferred_approval", "hunch_approval", "duplicate_provenance_token"}:
        return "inferred_approval", 1
    if rset & {
        "contradiction_category", "rejection_statement",
        "approval_contradicted", "decision_contradicted",
    }:
        return "rejected", 1
    if rset & {"missing_pointer", "unresolved_pointer", "self_reference"}:
        return "missing_pointer", 1
    if rset & {
        "decision_revision_mismatch", "decision_line_changed_or_missing",
        "decision_changed_since_approval", "endorsement_covers_other_revision",
        "decision_superseded", "decision_withdrawn", "decision_expired",
        "approval_revision_mismatch",
    }:
        return "wrong_revision", 1
    if "delegated_actor" in rset:
        return "delegated_actor", 1
    if rset & {"expired_endorsement", "approval_withdrawn", "approval_superseded"}:
        return "expired_endorsement", 1
    if rset & {
        "decision_revision_unverified", "cited_source_version_unverified",
        "unsupported_frontmatter", "unsupported_source_markup",
        "unresolved_source", "non_source_citation",
        "source_unavailable", "cited_source_changed_since_write",
        "cited_message_missing", "ambiguous_message_number",
        "cited_page_missing", "ambiguous_page_number", "cited_date_missing",
        "empty_cited_location", "empty_source", "anchor_drift",
        "decision_anchor_drift", "ambiguous_decision_line_id",
        "ambiguous_approval_line_id",
    }:
        return "unknown_source_coverage", 2
    return "not_approved", 1


def inspect_incoming_reviews(client, vault, doc, obs, effective_day, note_cache, *, max_pages):
    """Inspect incoming `supersedes` and `contradicts` links for a line."""
    loc = obs["loc"]
    in_edges = read_links_complete(
        client, vault, loc["note"], loc["line_id"], direction="in", kinds=["relation"]
    )
    superseding = []
    contradicting = []
    for edge in in_edges:
        to_loc = edge.get("to")
        from_loc = edge.get("from")
        if (to_loc != loc or not isinstance(from_loc, dict)
                or from_loc.get("vault") != vault or "line_id" not in from_loc):
            raise CoverageError("links_inconsistent")
        name = edge.get("name")
        if name == "supersedes":
            superseding.append(from_loc)
        elif name == "contradicts":
            contradicting.append(from_loc)

    read_sup = {
        (x["vault"], x["note"], x["line_id"], x["checksum"])
        for x in obs.get("superseded_by", [])
    }
    link_sup = {
        (x["vault"], x["note"], x["line_id"], x["checksum"])
        for x in superseding
    }
    if read_sup != link_sup:
        raise CoverageError("snapshot_changed")

    active_superseded = False
    active_contradicted = False

    def load_obs(target_loc):
        path = target_loc["note"]
        if path not in note_cache:
            note_cache[path] = read_note_complete(
                client, vault, path, detailed=True, max_pages=max_pages,
                missing_reason="note_missing",
            )
        cached = note_cache[path]
        if cached["checksum"] != target_loc["checksum"]:
            raise CoverageError("snapshot_changed")
        found, _ = extract_observation(
            cached, target_loc["line_id"],
            missing_reason="note_missing", ambiguous_reason="ambiguous_related_line_id",
        )
        return found

    for sup_loc in superseding:
        sup_obs = load_obs(sup_loc)
        valid = sup_obs.get("valid") or {}
        if "from" in valid:
            try:
                start = parse_contract_day(valid["from"])
                own_from = obs.get("valid", {}).get("from")
                own_start = parse_contract_day(own_from) if own_from else None
            except ValueError:
                active_superseded = True
                continue
            if start <= effective_day or (own_start is not None and start < own_start):
                active_superseded = True
        else:
            active_superseded = True

    for con_loc in contradicting:
        con_obs = load_obs(con_loc)
        if (con_obs.get("provenance") == "stated"
                and con_obs.get("author", {}).get("kind") == "human"
                and not check_validity(con_obs.get("valid"), effective_day, prefix="contradiction")):
            active_contradicted = True

    return superseding, contradicting, active_superseded, active_contradicted


def resolve_note_title_cached(client, vault, path, expected_checksum, note_cache, *, max_pages):
    """Read a note's title while enforcing checksum stability."""
    if path not in note_cache:
        note_cache[path] = read_note_complete(
            client, vault, path, detailed=True, max_pages=max_pages,
            missing_reason="note_missing",
        )
    doc = note_cache[path]
    if expected_checksum is not None and doc["checksum"] != expected_checksum:
        raise CoverageError("snapshot_changed")
    return note_title(doc["text"], path)


def check_approval(client, *, vault, decision_note, decision_line_id, decision_checksum,
                   approval_note, approval_line_id, expected_actor, effective_date,
                   caller_chain, approval_checksum=None, require_source=False,
                   max_read_pages=MAX_READ_PAGES):
    """Run all authority, revision, validity, and complete-source checks."""
    effective_day = parse_exact_day(effective_date, "effective_date")
    scope = {
        "vault": vault,
        "expected_actor": expected_actor,
        "effective_date": effective_date,
        "caller_chain": list(caller_chain),
    }

    # 1. Verify caller session and vault reach first (Krimto's rule: hidden == absent).
    note_cache = {}
    reasons = []

    def incomplete(reason):
        return {
            "approved": False,
            "status": "unknown_source_coverage",
            "grants_permission": False,
            "reasons": sorted(set(reasons + [reason])),
            "scope": scope,
        }, 2

    try:
        status_body = check_status(client, caller_chain, vault)
    except CoverageError as err:
        return incomplete(err.reason)
    if vault_index_incomplete(status_body):
        reasons.append("incomplete_vault_index")

    # 2. Read decision note completely.
    try:
        dec_doc = read_note_complete(
            client, vault, decision_note, detailed=True, max_pages=max_read_pages,
            missing_reason="decision_note_missing",
        )
    except MissingData as err:
        if "incomplete_vault_index" in reasons:
            return incomplete(err.reason)
        raise
    except CoverageError:
        return incomplete("note_truncated")
    note_cache[decision_note] = dec_doc

    decision_rev_matches = dec_doc["checksum"] == decision_checksum
    if not decision_rev_matches:
        reasons.append("decision_revision_mismatch")

    dec_obs = None
    try:
        dec_obs, _ = extract_observation(
            dec_doc, decision_line_id,
            missing_reason="decision_line_missing",
            ambiguous_reason="ambiguous_decision_line_id",
        )
    except MissingData as err:
        if decision_rev_matches:
            if "incomplete_vault_index" in reasons:
                return incomplete(err.reason)
            raise
        reasons.append("decision_line_changed_or_missing")
    except CoverageError as err:
        reasons.append(err.reason)

    # 3. Read approval note completely (reuse cache if same note).
    if approval_note in note_cache:
        app_doc = note_cache[approval_note]
    else:
        try:
            app_doc = read_note_complete(
                client, vault, approval_note, detailed=True, max_pages=max_read_pages,
                missing_reason="approval_note_missing",
            )
        except MissingData as err:
            if "incomplete_vault_index" in reasons:
                return incomplete(err.reason)
            raise
        except CoverageError:
            return incomplete("note_truncated")
        note_cache[approval_note] = app_doc

    if approval_checksum is not None and app_doc["checksum"] != approval_checksum:
        reasons.append("approval_revision_mismatch")

    app_obs = None
    app_raw = None
    try:
        app_obs, app_raw = extract_observation(
            app_doc, approval_line_id,
            missing_reason="approval_line_missing",
            ambiguous_reason="ambiguous_approval_line_id",
        )
    except MissingData as err:
        if approval_checksum is None or app_doc["checksum"] == approval_checksum:
            if "incomplete_vault_index" in reasons:
                return incomplete(err.reason)
            raise
        reasons.append("approval_revision_mismatch")
    except CoverageError as err:
        reasons.append(err.reason)

    decision_report = {
        "vault": vault,
        "note": decision_note,
        "line_id": decision_line_id,
        "expected_checksum": decision_checksum,
        "observed_checksum": dec_doc["checksum"],
        "revision_matches": decision_rev_matches,
    }
    if dec_obs is not None:
        decision_report.update({
            "category": dec_obs["category"],
            "provenance": dec_obs["provenance"],
            "valid": dec_obs.get("valid"),
            "authorship": authorship_info(dec_obs["author"]),
            "superseded_by": list(dec_obs.get("superseded_by") or []),
        })
        dec_cat = dec_obs.get("category", "")
        if dec_cat in AUTOMATED_CATEGORIES:
            reasons.append("automated_decision_category")
        elif dec_cat not in DECISION_CATEGORIES:
            reasons.append("non_decision_category")

        for anchor in dec_obs.get("anchors") or []:
            if anchor.get("drift") != "none":
                reasons.append("decision_anchor_drift")

        reasons.extend(check_validity(dec_obs.get("valid"), effective_day, prefix="decision"))
        try:
            dec_sup, dec_con, dec_active_sup, dec_active_con = inspect_incoming_reviews(
                client, vault, dec_doc, dec_obs, effective_day, note_cache,
                max_pages=max_read_pages,
            )
            decision_report["superseded_by"] = dec_sup
            if dec_con:
                decision_report["contradicted_by"] = dec_con
            if dec_active_sup:
                reasons.append("decision_superseded")
            if dec_active_con:
                reasons.append("decision_contradicted")
        except (CoverageError, MissingData) as err:
            reasons.append("snapshot_changed" if getattr(err, "reason", None) == "snapshot_changed"
                           else "links_truncated")

    approval_report = {
        "vault": vault,
        "note": approval_note,
        "line_id": approval_line_id,
        "observed_checksum": app_doc["checksum"],
    }
    if approval_checksum is not None:
        approval_report["expected_checksum"] = approval_checksum

    out_relations = []
    out_evidence = []
    if app_obs is not None and app_raw is not None:
        app_auth = authorship_info(app_obs["author"])
        approval_report.update({
            "category": app_obs["category"],
            "provenance": app_obs["provenance"],
            "valid": app_obs.get("valid"),
            "authorship": app_auth,
            "covers_decision_revision": False,
            "decision_revision_bound": False,
            "pointers": [],
            "evidence": {"kind": "none", "complete": False, "unsourced": None, "sources": []},
            "superseded_by": list(app_obs.get("superseded_by") or []),
        })

        # Self-reference check.
        if approval_note == decision_note and approval_line_id == decision_line_id:
            reasons.append("self_reference")

        # Authorship / who acted for whom.
        if app_auth["origin"] != "record":
            reasons.append("implicit_author")
        if app_auth["delegated"]:
            reasons.append("delegated_actor")
        elif app_auth["kind"] != "human":
            reasons.append("non_human_actor")
        elif app_auth["actor"] != expected_actor or app_auth["chain"] != [expected_actor]:
            reasons.append("actor_mismatch")

        # Provenance, single-occurrence tokens, and canonical suffix checks.
        prov_tokens = PROVENANCE_TOKEN_RE.findall(app_raw)
        if len(prov_tokens) > 1:
            reasons.append("duplicate_provenance_token")
        if len(STAMP_TOKEN_RE.findall(app_raw)) > 1:
            reasons.append("duplicate_stamp_token")
        if len(EFFECTIVE_TOKEN_RE.findall(app_raw)) > 1:
            reasons.append("duplicate_effective_token")
        if len(UNSOURCED_TOKEN_RE.findall(app_raw)) > 1:
            reasons.append("duplicate_unsourced_token")
        prov = app_obs.get("provenance")
        if prov == "inferred":
            reasons.append("inferred_approval")
        elif prov == "hunch":
            reasons.append("hunch_approval")
        elif prov != "stated":
            reasons.append("missing_provenance")

        expected_suf = None
        if app_auth["origin"] == "record":
            expected_suf = canonical_suffix(app_obs)
            if expected_suf is None or not app_raw.rstrip().endswith(expected_suf):
                reasons.append("non_canonical_line_format")

        # Category and closed affirmative grammar bound directly to the decision pointer.
        category = app_obs.get("category", "")
        if category in AUTOMATED_CATEGORIES:
            reasons.append("automated_category")
        elif category == "contradiction":
            reasons.append("contradiction_category")
        elif category not in APPROVAL_CATEGORIES:
            reasons.append("wrong_category")

        stmt_text = statement_with_pointers(app_raw, expected_suf or "")
        prose = POINTER_RE.sub(" ", stmt_text).replace("\u2019", "'").replace("\u2018", "'")
        if REJECTION_RE.search(prose):
            reasons.append("rejection_statement")
        elif category in APPROVAL_CATEGORIES and not CLOSED_APPROVAL_STATEMENT_RE.fullmatch(stmt_text):
            reasons.append("non_canonical_approval_statement")

        # Approval validity & incoming supersession/contradiction.
        reasons.extend(check_validity(app_obs.get("valid"), effective_day, prefix="approval"))
        try:
            app_sup, app_con, app_active_sup, app_active_con = inspect_incoming_reviews(
                client, vault, app_doc, app_obs, effective_day, note_cache,
                max_pages=max_read_pages,
            )
            approval_report["superseded_by"] = app_sup
            if app_con:
                approval_report["contradicted_by"] = app_con
            if app_active_sup:
                reasons.append("approval_superseded")
            if app_active_con:
                reasons.append("approval_contradicted")
        except (CoverageError, MissingData) as err:
            reasons.append("snapshot_changed" if getattr(err, "reason", None) == "snapshot_changed"
                           else "links_truncated")

        # Outgoing links from the approval line (relations + served evidence).
        links_ok = True
        try:
            out_relations = read_links_complete(
                client, vault, approval_note, approval_line_id,
                direction="out", kinds=["relation"],
            )
            out_evidence = read_links_complete(
                client, vault, approval_note, approval_line_id,
                direction="out", kinds=["evidence"],
            )
        except CoverageError:
            links_ok = False
            reasons.append("links_truncated")

        expected_by = {"actor": app_obs["author"]["actor"], "kind": app_obs["author"]["kind"]}
        for edge in out_relations + out_evidence:
            if edge.get("from") != app_obs["loc"] or edge.get("by") != expected_by:
                links_ok = False
                reasons.append("snapshot_changed")
                break

        # Build map of note checksums served to the approval writer's session.
        served_checksums = {}
        for edge in out_evidence:
            to_loc = edge.get("to")
            if isinstance(to_loc, dict) and to_loc.get("vault") == vault and "note" in to_loc:
                served_checksums.setdefault(to_loc["note"], set()).add(to_loc.get("checksum"))

        # Bind the approval to the exact decision note checksum via served evidence.
        if links_ok:
            dec_served = served_checksums.get(decision_note, set())
            if dec_served == {decision_checksum}:
                approval_report["decision_revision_bound"] = True
            elif len(dec_served) > 1:
                reasons.append("ambiguous_decision_revision")
            elif dec_served:
                reasons.append("decision_changed_since_approval")
            else:
                reasons.append("decision_revision_unverified")

        # Pointer & exact decision revision coverage (exact single raw pointer required).
        raw_pointers = POINTER_RE.findall(stmt_text)
        obs_pointers = app_obs.get("pointers") or []
        pointer_edges = [
            e for e in out_relations
            if e.get("name") in ("endorses", "mentions")
            and isinstance(e.get("to"), dict)
            and "line_id" in e["to"]
        ]
        expected_edge_name = "endorses" if category == "endorsed" else "mentions"
        matching_edges = [e for e in pointer_edges if e.get("name") == expected_edge_name]

        if not raw_pointers:
            reasons.append("missing_pointer")
        elif len(raw_pointers) > 1 or len(obs_pointers) > 1:
            reasons.append("ambiguous_multiple_pointers")

        if (raw_pointers or obs_pointers) and links_ok:
            edges_by_line_id = {}
            target_titles = {}
            title_load_ok = True
            for e in matching_edges:
                to_loc = e["to"]
                if to_loc.get("vault") != vault:
                    continue
                edges_by_line_id.setdefault(to_loc["line_id"], []).append(to_loc)
                note_path = to_loc["note"]
                if note_path not in target_titles:
                    try:
                        target_titles[note_path] = resolve_note_title_cached(
                            client, vault, note_path, to_loc.get("checksum"),
                            note_cache, max_pages=max_read_pages,
                        )
                    except (CoverageError, MissingData) as err:
                        title_load_ok = False
                        reasons.append("snapshot_changed"
                                       if getattr(err, "reason", None) == "snapshot_changed"
                                       else "note_truncated")
                        break

            if title_load_ok:
                # Both categories need a unique edge for the literal pointer.
                # Only [endorsed] also has a structured pointer in detailed read.
                confirmed = {
                    (ptr["target"], ptr["line_id"]) for ptr in obs_pointers
                    if ptr.get("resolved") is True and ptr.get("type") == "endorses"
                }
                if category == "endorsed" and not obs_pointers:
                    reasons.append("missing_pointer")
                pointer_entries = []
                all_resolved = len(matching_edges) == len(raw_pointers)
                covers_exact = False
                any_resolved_other = False
                for target, line_id in raw_pointers:
                    candidates = [
                        loc for loc in edges_by_line_id.get(line_id, [])
                        if note_matches_target(loc["note"], target_titles[loc["note"]], target)
                    ]
                    resolved = len(candidates) == 1 and (
                        category != "endorsed" or (target, line_id) in confirmed
                    )
                    entry = {"target": target, "line_id": line_id, "resolved": resolved}
                    pointer_entries.append(entry)
                    if not resolved:
                        all_resolved = False
                        continue
                    loc = candidates[0]
                    entry["resolved_note"] = loc["note"]
                    entry["resolved_checksum"] = loc["checksum"]
                    if (loc["note"] == decision_note and line_id == decision_line_id
                            and loc["checksum"] == decision_checksum):
                        covers_exact = True
                    else:
                        any_resolved_other = True

                approval_report["pointers"] = pointer_entries
                single_ptr = len(raw_pointers) == 1 and (category != "endorsed" or len(obs_pointers) == 1)
                approval_report["covers_decision_revision"] = (
                    covers_exact and all_resolved and single_ptr
                    and approval_report["decision_revision_bound"]
                )
                if not all_resolved:
                    reasons.append("unresolved_pointer")
                if not covers_exact and any_resolved_other:
                    reasons.append("endorsement_covers_other_revision")
                elif not covers_exact and all_resolved:
                    reasons.append("missing_pointer")

        # Anchor drift check on the approval line.
        for anchor in app_obs.get("anchors") or []:
            if anchor.get("drift") != "none":
                reasons.append("anchor_drift")

        # Complete evidence & source inspection.
        obs_sources = app_obs.get("sources") or []
        unsourced = app_obs.get("unsourced")
        fiat_ok = False
        if unsourced is not None:
            if not isinstance(unsourced, str) or not unsourced.strip():
                reasons.append("missing_evidence")
            else:
                unsourced_speaker = MESSAGE_SPEAKER_RE.match(unsourced.strip())
                if (AUTOMATED_UNSOURCED_RE.search(unsourced)
                        or AUTOMATED_TITLE_RE.search(unsourced)
                        or DOC_AUTOMATED_MARKER_RE.search(unsourced)
                        or UNATTRIBUTED_TEST_OUTPUT_RE.search(unsourced)
                        or (unsourced_speaker and is_automated_speaker(unsourced_speaker.group(1)))):
                    reasons.append("automated_unsourced_rationale")
                elif REJECTION_RE.search(unsourced):
                    reasons.append("rejection_statement")
                else:
                    fiat = OWNER_FIAT_RE.fullmatch(unsourced)
                    fiat_ok = bool(fiat and fiat[1] == app_obs.get("date"))
                    if not fiat_ok:
                        reasons.append("non_canonical_owner_fiat")

        if not obs_sources and not unsourced:
            reasons.append("missing_evidence")
        elif not obs_sources and unsourced:
            if require_source:
                reasons.append("missing_evidence")
            approval_report["evidence"] = {
                "kind": "unsourced",
                "complete": fiat_ok and not require_source,
                "unsourced": unsourced,
                "sources": [],
            }
        else:
            src_edges = [
                e for e in out_relations
                if e.get("name") == "src" and isinstance(e.get("to"), dict)
            ] if links_ok else []

            loaded_sources = {}
            source_titles = {}
            for edge in src_edges:
                to_loc = edge["to"]
                if to_loc.get("vault") != vault or not isinstance(to_loc.get("note"), str):
                    reasons.append("non_source_citation")
                    continue
                src_path = to_loc["note"]
                if not src_path.startswith("sources/"):
                    reasons.append("non_source_citation")
                    continue
                if src_path in loaded_sources:
                    continue
                try:
                    src_doc = read_note_complete(
                        client, vault, src_path, detailed=False, max_pages=max_read_pages,
                        missing_reason="source_unavailable",
                    )
                except CoverageError:
                    loaded_sources[src_path] = ("truncated", None, to_loc.get("checksum"))
                    reasons.append("source_truncated")
                    continue
                except MissingData:
                    loaded_sources[src_path] = ("unavailable", None, to_loc.get("checksum"))
                    reasons.append("source_unavailable")
                    continue
                if src_doc["checksum"] != to_loc.get("checksum"):
                    loaded_sources[src_path] = ("changed", src_doc, to_loc.get("checksum"))
                    reasons.append("snapshot_changed")
                    continue
                loaded_sources[src_path] = ("ok", src_doc, src_doc["checksum"])
                source_titles[src_path] = note_title(src_doc["text"], src_path)

            source_reports = []
            all_sources_complete = links_ok and (unsourced is None or fiat_ok)
            for cite in obs_sources:
                target = cite.get("target", "")
                at = cite.get("at")
                resolved = cite.get("resolved") is True
                if not resolved:
                    all_sources_complete = False
                    reasons.append("unresolved_source")
                    source_reports.append({
                        "target": target,
                        "at": at,
                        "resolved": False,
                        "file_complete": False,
                        "complete": False,
                        "classification": "unknown",
                    })
                    continue

                if not links_ok:
                    all_sources_complete = False
                    source_reports.append({
                        "target": target,
                        "at": at,
                        "resolved": True,
                        "file_complete": False,
                        "complete": False,
                        "classification": "unknown",
                    })
                    continue

                trimmed = target.strip()
                matched_paths = [p for p in loaded_sources if p == target or p == trimmed]
                if not matched_paths:
                    matched_paths = [
                        p for p in loaded_sources
                        if source_titles.get(p) in (target, trimmed)
                    ]
                if not matched_paths:
                    folded = trimmed.casefold()
                    matched_paths = [
                        p for p in loaded_sources
                        if p in source_titles and source_titles[p].casefold() == folded
                    ]
                if len(matched_paths) != 1:
                    all_sources_complete = False
                    if not any(r in reasons for r in ("source_truncated", "non_source_citation", "snapshot_changed")):
                        reasons.append("source_unavailable")
                    source_reports.append({
                        "target": target,
                        "at": at,
                        "resolved": True,
                        "file_complete": False,
                        "complete": False,
                        "classification": "unknown",
                    })
                    continue

                src_path = matched_paths[0]
                state, src_doc, expected_cs = loaded_sources[src_path]
                if state != "ok" or src_doc is None:
                    all_sources_complete = False
                    source_reports.append({
                        "target": target,
                        "at": at,
                        "resolved": True,
                        "note": src_path,
                        "checksum": expected_cs,
                        "file_complete": False,
                        "complete": False,
                        "classification": "unknown",
                    })
                    continue

                src_served = served_checksums.get(src_path, set())
                version_ok = src_served == {src_doc["checksum"]}
                if not version_ok:
                    all_sources_complete = False
                    if len(src_served) > 1:
                        reasons.append("ambiguous_source_revision")
                    elif src_served:
                        reasons.append("cited_source_changed_since_write")
                    else:
                        reasons.append("cited_source_version_unverified")

                classification, src_reasons, marker_line, cite_resolved = analyze_source(src_doc, at)
                reasons.extend(src_reasons)
                cite_complete = version_ok and cite_resolved
                if not cite_complete:
                    all_sources_complete = False
                src_entry = {
                    "target": target,
                    "at": at,
                    "resolved": True,
                    "note": src_path,
                    "checksum": src_doc["checksum"],
                    "lines_read": src_doc["line_count"],
                    "file_complete": True,
                    "complete": cite_complete,
                    "classification": classification,
                }
                if marker_line is not None:
                    src_entry["automated_marker_line"] = marker_line
                if "unsupported_source_markup" in src_reasons:
                    src_entry["unsupported_markup_line"] = unsupported_markup_line(src_doc["text"])
                source_reports.append(src_entry)

            approval_report["evidence"] = {
                "kind": "sources_and_unsourced" if unsourced else "sources",
                "complete": all_sources_complete,
                "unsourced": unsourced,
                "sources": source_reports,
            }

    # 4. Snapshot consistency and affirmative invariant check before any affirmative result.
    if not reasons:
        evidence_complete = bool((approval_report.get("evidence") or {}).get("complete"))
        if (not decision_report.get("revision_matches")
                or not approval_report.get("decision_revision_bound")
                or not approval_report.get("covers_decision_revision")
                or not evidence_complete):
            reasons.append("incomplete_verification_invariant")

    if not reasons:
        try:
            post_status = check_status(client, caller_chain, vault)
            if vault_index_incomplete(post_status):
                reasons.append("incomplete_vault_index")
            checked_paths = {path: doc["checksum"] for path, doc in note_cache.items()}
            for src in (approval_report.get("evidence") or {}).get("sources") or []:
                if src.get("note") and src.get("checksum"):
                    checked_paths[src["note"]] = src["checksum"]
            for path, expected_cs in checked_paths.items():
                if reasons:
                    break
                # Drift and author records can change without changing the note bytes.
                try:
                    current = read_note_complete(
                        client, vault, path, detailed=path in note_cache, max_pages=max_read_pages,
                    )
                except MissingData:
                    reasons.append("snapshot_changed")
                    break
                if (current["checksum"] != expected_cs
                        or (path in note_cache and current != note_cache[path])):
                    reasons.append("snapshot_changed")
                    break
            if not reasons and dec_obs is not None and app_obs is not None:
                for target_obs, expected_sup, expected_con in (
                    (dec_obs, decision_report.get("superseded_by") or [],
                     decision_report.get("contradicted_by") or []),
                    (app_obs, approval_report.get("superseded_by") or [],
                     approval_report.get("contradicted_by") or []),
                ):
                    cur_in = read_links_complete(
                        client, vault, target_obs["loc"]["note"], target_obs["loc"]["line_id"],
                        direction="in", kinds=["relation"],
                    )
                    if any(e.get("to") != target_obs["loc"] for e in cur_in):
                        reasons.append("snapshot_changed")
                        break
                    cur_sup = [e["from"] for e in cur_in if e.get("name") == "supersedes"]
                    cur_con = [e["from"] for e in cur_in if e.get("name") == "contradicts"]
                    if cur_sup != expected_sup or cur_con != expected_con:
                        reasons.append("snapshot_changed")
                        break
            if not reasons and app_obs is not None:
                cur_out_rel = read_links_complete(
                    client, vault, approval_note, approval_line_id,
                    direction="out", kinds=["relation"],
                )
                cur_out_ev = read_links_complete(
                    client, vault, approval_note, approval_line_id,
                    direction="out", kinds=["evidence"],
                )
                if cur_out_rel != out_relations or cur_out_ev != out_evidence:
                    reasons.append("snapshot_changed")
        except CoverageError:
            reasons.append("snapshot_changed")
        except MissingData:
            return {
                "approved": False,
                "status": "missing_data",
                "grants_permission": False,
                "reasons": ["vault_unavailable"],
                "scope": scope,
            }, 2

    deduped = sorted(set(reasons))
    status, exit_code = classify_status(deduped)
    report = {
        "approved": status == "approved",
        "status": status,
        "grants_permission": False,
        "reasons": deduped,
        "scope": scope,
        "decision": decision_report,
        "approval": approval_report,
    }
    return report, exit_code


def render_text(report):
    lines = [
        f"Status: {report['status']} (approved={str(report['approved']).lower()})",
        "Permissions: read-only check; grants no permissions",
    ]
    scope = report.get("scope") or {}
    if scope:
        lines.append(
            f"Scope: vault={scope.get('vault')} expected_actor={scope.get('expected_actor')} "
            f"effective_date={scope.get('effective_date')} "
            f"caller={' > '.join(scope.get('caller_chain') or [])}"
        )
    if report.get("reasons"):
        lines.append("Reasons: " + ", ".join(report["reasons"]))
    dec = report.get("decision")
    if isinstance(dec, dict):
        lines.append(
            f"Decision: {dec.get('vault')}:{dec.get('note')}#^{dec.get('line_id')} "
            f"(revision_matches={str(dec.get('revision_matches')).lower()})"
        )
        auth = dec.get("authorship")
        if isinstance(auth, dict):
            acted = f" acting for {auth['acted_for']}" if auth.get("acted_for") else ""
            lines.append(
                f"  Written by: {auth.get('actor')}{acted} "
                f"(kind={auth.get('kind')}, origin={auth.get('origin')}, "
                f"trust={auth.get('identity_trust')})"
            )
    app = report.get("approval")
    if isinstance(app, dict):
        lines.append(
            f"Approval: {app.get('vault')}:{app.get('note')}#^{app.get('line_id')} "
            f"(category={app.get('category')}, provenance={app.get('provenance')}, "
            f"covers_decision_revision={str(app.get('covers_decision_revision')).lower()}, "
            f"decision_revision_bound={str(app.get('decision_revision_bound')).lower()})"
        )
        auth = app.get("authorship")
        if isinstance(auth, dict):
            acted = f" acting for {auth['acted_for']}" if auth.get("acted_for") else ""
            lines.append(
                f"  Written by: {auth.get('actor')}{acted} "
                f"(kind={auth.get('kind')}, origin={auth.get('origin')}, "
                f"trust={auth.get('identity_trust')})"
            )
        ev = app.get("evidence") or {}
        for src in ev.get("sources") or []:
            at = f" {src['at']}" if src.get("at") else ""
            marker = "".join(
                f", {key}={src[key]}"
                for key in ("automated_marker_line", "unsupported_markup_line") if key in src
            )
            lines.append(
                f"  Source: {src.get('target')}{at} -> "
                f"classification={src.get('classification')}, complete={str(src.get('complete')).lower()}"
                f"{', lines_read=' + str(src['lines_read']) if 'lines_read' in src else ''}{marker}"
            )
    return "\n".join(lines)


def build_parser():
    parser = argparse.ArgumentParser(
        description="Read-only check that a human approval covers an exact cited decision revision."
    )
    parser.add_argument("--root", required=True, help="Path to the Exograph root directory")
    parser.add_argument("--binary", default="exograph", help="Path to the exograph binary")
    parser.add_argument("--as", dest="actor", required=True, help="Caller actor identity")
    parser.add_argument("--for", dest="principals", action="append", default=[],
                        help="Caller principal(s) in chain order")
    parser.add_argument("--vault", required=True, help="Single scoped vault id")
    parser.add_argument("--decision-note", required=True, help="Vault-relative decision note path")
    parser.add_argument("--decision-line-id", required=True, help="12-hex decision line id")
    parser.add_argument("--decision-checksum", required=True, help="Expected sha256 decision checksum")
    parser.add_argument("--approval-note", required=True, help="Vault-relative approval note path")
    parser.add_argument("--approval-line-id", required=True, help="12-hex approval line id")
    parser.add_argument("--approval-checksum", help="Optional expected sha256 approval note checksum")
    parser.add_argument("--expected-actor", required=True, help="Expected human approver (person:<name>)")
    parser.add_argument("--effective-date", required=True, help="Effective date to check (YYYY-MM-DD)")
    parser.add_argument("--require-source", action="store_true",
                        help="Refuse unsourced owner-fiat approvals; require at least one cited source")
    parser.add_argument("--format", choices=("json", "text"), default="json",
                        help="Output format (default: json)")
    return parser


def run_cli(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    scope = None
    try:
        vault = validate_vault(args.vault)
        decision_note = validate_note_path(args.decision_note, allow_sources=False)
        decision_line_id = validate_line_id(args.decision_line_id, "--decision-line-id")
        decision_checksum = validate_checksum(args.decision_checksum, "--decision-checksum")
        approval_note = validate_note_path(args.approval_note, allow_sources=False)
        approval_line_id = validate_line_id(args.approval_line_id, "--approval-line-id")
        approval_checksum = (validate_checksum(args.approval_checksum, "--approval-checksum")
                             if args.approval_checksum is not None else None)
        expected_actor = validate_identity(args.expected_actor, person_only=True,
                                           label="--expected-actor")
        parse_exact_day(args.effective_date, "--effective-date")
        caller_chain = validate_chain(args.actor, args.principals)
        scope = {
            "vault": vault,
            "expected_actor": expected_actor,
            "effective_date": args.effective_date,
            "caller_chain": caller_chain,
        }
    except InputError:
        report = {
            "approved": False,
            "status": "invalid_input",
            "grants_permission": False,
            "reasons": ["invalid_input"],
        }
        print(render_text(report) if args.format == "text" else json.dumps(report, sort_keys=True))
        return 2

    try:
        with connect(args.binary, args.root, caller_chain) as client:
            report, code = check_approval(
                client,
                vault=vault,
                decision_note=decision_note,
                decision_line_id=decision_line_id,
                decision_checksum=decision_checksum,
                approval_note=approval_note,
                approval_line_id=approval_line_id,
                approval_checksum=approval_checksum,
                expected_actor=expected_actor,
                effective_date=args.effective_date,
                caller_chain=caller_chain,
                require_source=args.require_source,
            )
    except MissingData as err:
        report = {
            "approved": False,
            "status": "missing_data",
            "grants_permission": False,
            "reasons": [err.reason],
            "scope": scope,
        }
        code = 2
    except (OSError, RuntimeError, ValueError, TypeError, KeyError, IndexError, RecursionError):
        report = {
            "approved": False,
            "status": "missing_data",
            "grants_permission": False,
            "reasons": ["session_unavailable"],
            "scope": scope,
        }
        code = 2

    print(render_text(report) if args.format == "text" else json.dumps(report, sort_keys=True))
    return code


if __name__ == "__main__":
    sys.exit(run_cli())
