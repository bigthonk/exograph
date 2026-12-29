#!/usr/bin/env python3
"""Local, explicitly invoked, privacy-scoped replay exporter for Exograph revision cases.

Consumes only authorized HTTP service operations (/api/session, /api/cases,
/api/cases/reviews). Enforces live server-authenticated case-read and vault
read scope alongside a local operator-attested export authorization file, full
cases-v1 schema and value-domain validation, pre-change graph integrity checks,
and explicit confirmation before atomic file commitment.
"""

from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
import hashlib
import hmac
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import tempfile
from urllib.parse import urlencode, urlparse

FORMAT_NAME = "exograph-replay-v1"
FORMAT_VERSION = 1
AUTH_MAX_BYTES = 4096
SALT_MAX_BYTES = 256
MAX_PAGE_LIMIT = 200
MAX_PAGES = 1000
RFC3339_UTC = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
ISO_DATE = re.compile(r"^[0-9]{4}(?:-[0-9]{2}(?:-[0-9]{2})?)?$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
CHECKSUM_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
ALLOWED_EDGE_KINDS = frozenset({"mentions", "src", "served"})
ALLOWED_VERDICTS = frozenset({"revise", "retain", "uncertain"})
ALLOWED_PROVENANCE = frozenset({"human", "agent_reported", "independently_verified"})
ALLOWED_ORIGINAL_PROVENANCE = frozenset({"human", "agent_reported"})
ALLOWED_TRUST = frozenset({"credential", "local"})
ALLOWED_NODE_KINDS = frozenset({"line", "note"})
ALLOWED_STORE_INCOMPLETE_REASONS = frozenset({"store_gap", "missing_or_damaged_boundary"})
ALLOWED_DETAIL_INCOMPLETE_REASONS = frozenset(
    {"incomplete_capture", "graph_limit", "path_limit", "response_cut"}
)
AUTH_KEYS = frozenset(
    {
        "version",
        "allow_export",
        "project",
        "scope",
        "authorized_exporters",
        "retention_seconds",
        "expires_at",
    }
)
NOTE_REV_KEYS = frozenset({"kind", "handle", "vault", "note", "checksum"})
LINE_REV_KEYS = frozenset({"kind", "handle", "vault", "note", "checksum", "line", "line_id"})
LIST_PAGE_REQ_KEYS = frozenset(
    {"version", "status", "complete", "project", "scope", "reader", "cases", "more"}
)
LIST_PAGE_OPT_KEYS = frozenset({"cursor", "gap", "incomplete_reasons"})
LIST_ITEM_KEYS = frozenset(
    {"event", "commit", "through", "recorded_at", "expires_at", "complete", "prior", "correction"}
)
LIST_CORR_KEYS = frozenset({"revision", "observed", "valid"})
DETAIL_PAGE_REQ_KEYS = frozenset(
    {"version", "status", "case", "before", "correction", "items", "more"}
)
DETAIL_PAGE_OPT_KEYS = frozenset({"cursor", "cut", "incomplete_reasons"})
DETAIL_CASE_KEYS = frozenset({"project", "scope", "event", "reader", "expires_at"})
DETAIL_BEFORE_KEYS = frozenset({"through", "prior", "complete"})
DETAIL_CORR_KEYS = frozenset({"commit", "revision", "recorded_at", "observed", "valid"})
CAND_PROJ_KEYS = frozenset({"candidate", "paths", "paths_truncated"})
CAND_OBJ_KEYS = frozenset({"revision", "reason", "observed", "valid"})
PATH_HOP_KEYS = frozenset({"from", "kind", "to"})
REVIEW_HIST_KEYS = frozenset({"event", "reviews"})
REVIEW_REQ_KEYS = frozenset(
    {
        "id",
        "event",
        "candidate",
        "verdict",
        "evidence",
        "reviewer",
        "identity_trust",
        "provenance",
        "recorded_at",
    }
)
REVIEW_OPT_KEYS = frozenset({"amends", "verifies"})
FORBIDDEN_EXPORT_KEYS = frozenset(
    {
        "text",
        "body",
        "prompt",
        "transcript",
        "note",
        "vault",
        "reviewer",
        "reader",
        "line_id",
        "checksum",
        "token",
        "authorization",
        "path",
        "file",
    }
)
SENSITIVE_VALUE_PATTERNS = (
    re.compile(r"(?:^|[^A-Za-z0-9_])(person|agent|team):[A-Za-z0-9_.-]+"),
    re.compile(r"Bearer\s+\S+"),
    re.compile(r"(?:^|/)vaults/"),
    re.compile(r"(?:^|/)sources/"),
    re.compile(r"\.md(?:\b|$)"),
    re.compile(r"/home/|/Users/|/tmp/|/var/"),
)


class ExportError(Exception):
    """Base error for replay export failures."""


class ExportAuthorizationError(ExportError):
    """Raised when export authorization or live service scope fails."""


class ExportProtocolError(ExportError):
    """Raised when the service returns an invalid, expired, or unavailable response."""


class PrivacyViolationError(ExportError):
    """Raised when exported output fails strict privacy verification."""


def exact_json_equal(a: object, b: object) -> bool:
    """Recursive JSON equality distinguishing bool from int (True != 1, False != 0)."""
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        if a.keys() != b.keys():
            return False
        return all(exact_json_equal(a[k], b[k]) for k in a)
    if isinstance(a, list):
        if len(a) != len(b):
            return False
        return all(exact_json_equal(x, y) for x, y in zip(a, b))
    return a == b


def parse_json_unique(raw: bytes | str) -> object:
    """Parse JSON while rejecting duplicate object keys (without echoing values)."""

    def unique(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("duplicate JSON object key")
            obj[key] = value
        return obj

    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    return json.loads(raw, object_pairs_hook=unique)


def parse_utc(text: object) -> datetime:
    if not isinstance(text, str) or not RFC3339_UTC.fullmatch(text):
        raise ValueError("invalid RFC3339 UTC timestamp")
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _parse_service_utc(text: object, label: str) -> datetime:
    try:
        return parse_utc(text)
    except ValueError:
        raise ExportProtocolError(f"{label}: invalid RFC3339 UTC timestamp") from None


def format_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _require_closed_object(
    obj: object,
    required: frozenset[str],
    label: str,
    *,
    optional: frozenset[str] = frozenset(),
) -> dict:
    if not isinstance(obj, dict):
        raise ExportProtocolError(f"{label}: expected JSON object")
    keys = set(obj.keys())
    allowed = required | optional
    if not (required <= keys <= allowed):
        raise ExportProtocolError(f"{label}: schema field-set mismatch")
    return obj


def parse_optional_iso_date(value: object, label: str) -> date | None:
    """Validate an optional YYYY[-MM[-DD]] date string without echoing supplied values."""
    if value is None:
        return None
    if not isinstance(value, str) or not ISO_DATE.fullmatch(value):
        raise ExportProtocolError(f"{label}: expected ISO date YYYY[-MM[-DD]] or null")
    parts = value.split("-")
    normalized = (
        value
        if len(parts) == 3
        else f"{parts[0]}-{parts[1]}-01"
        if len(parts) == 2
        else f"{parts[0]}-01-01"
    )
    try:
        return date.fromisoformat(normalized)
    except ValueError:
        raise ExportProtocolError(f"{label}: invalid calendar date") from None


def validate_valid_interval(value: object, label: str) -> list[str | None]:
    """Validate a 2-element [from, to) date interval before exporting."""
    if not isinstance(value, list) or len(value) != 2:
        raise ExportProtocolError(f"{label}: expected 2-element valid interval")
    start = parse_optional_iso_date(value[0], f"{label}[0]")
    end = parse_optional_iso_date(value[1], f"{label}[1]")
    if start is not None and end is not None and end < start:
        raise ExportProtocolError(f"{label}: interval end precedes start")
    return [value[0], value[1]]


def read_regular_file(path: Path, max_bytes: int, label: str) -> bytes:
    """Read a regular non-symlink file with a strict byte bound."""
    try:
        st = os.lstat(path)
    except OSError as exc:
        raise ExportAuthorizationError(f"{label} unreadable: {exc.strerror or 'os error'}") from None
    if not stat.S_ISREG(st.st_mode):
        raise ExportAuthorizationError(f"{label} must be a regular file (not a symlink or directory)")
    if st.st_size > max_bytes:
        raise ExportAuthorizationError(f"{label} exceeds {max_bytes} bytes")
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as exc:
        raise ExportAuthorizationError(f"{label} cannot be opened: {exc.strerror or 'os error'}") from None
    try:
        fstat = os.fstat(fd)
        if not stat.S_ISREG(fstat.st_mode) or fstat.st_size > max_bytes:
            raise ExportAuthorizationError(f"{label} failed regular-file or size check")
        chunks = []
        remaining = max_bytes + 1
        while remaining > 0:
            chunk = os.read(fd, min(4096, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        data = b"".join(chunks)
        if len(data) > max_bytes:
            raise ExportAuthorizationError(f"{label} exceeds {max_bytes} bytes")
        return data
    finally:
        os.close(fd)


def load_export_authorization(path: Path, now: datetime) -> tuple[dict, str]:
    """Load and validate an explicit local export authorization document."""
    raw = read_regular_file(path, AUTH_MAX_BYTES, "export authorization file")
    digest = "sha256:" + hashlib.sha256(raw).hexdigest()
    try:
        doc = parse_json_unique(raw)
    except (UnicodeError, ValueError):
        raise ExportAuthorizationError("invalid export authorization JSON") from None
    if not isinstance(doc, dict) or set(doc.keys()) != AUTH_KEYS:
        raise ExportAuthorizationError("export authorization must have exact v1 fields")
    if type(doc["version"]) is not int or doc["version"] != 1:
        raise ExportAuthorizationError("export authorization version must be 1")
    if doc["allow_export"] is not True:
        raise ExportAuthorizationError("export authorization does not allow export")
    for field in ("project", "scope"):
        val = doc[field]
        if not isinstance(val, str) or not val.strip():
            raise ExportAuthorizationError(f"export authorization {field} must be a non-empty string")
    exporters = doc["authorized_exporters"]
    if (
        not isinstance(exporters, list)
        or not exporters
        or not all(isinstance(item, str) and item.strip() for item in exporters)
        or len(set(exporters)) != len(exporters)
    ):
        raise ExportAuthorizationError("authorized_exporters must be a non-empty list of unique caller chains")
    retention = doc["retention_seconds"]
    if type(retention) is not int or not (1 <= retention <= 31_536_000):
        raise ExportAuthorizationError("retention_seconds must be an integer in 1..=31536000")
    try:
        expires_dt = parse_utc(doc["expires_at"])
    except ValueError:
        raise ExportAuthorizationError("export authorization expires_at is invalid RFC3339 UTC") from None
    if expires_dt <= now:
        raise ExportAuthorizationError("export authorization has expired")
    return doc, digest


def load_salt(salt_file: Path | None) -> bytes:
    """Load a private export salt from a 0600 file or generate a fresh CSPRNG salt."""
    if salt_file is None:
        return secrets.token_bytes(32)
    try:
        st = os.lstat(salt_file)
    except OSError as exc:
        raise ExportAuthorizationError(f"salt file unreadable: {exc.strerror or 'os error'}") from None
    if not stat.S_ISREG(st.st_mode):
        raise ExportAuthorizationError("salt file must be a regular file")
    if st.st_mode & 0o077 != 0:
        raise ExportAuthorizationError("salt file must not be accessible to group or others (use 0600)")
    raw = read_regular_file(salt_file, SALT_MAX_BYTES, "salt file").strip()
    if len(raw) < 16:
        raise ExportAuthorizationError("salt file must contain at least 16 bytes")
    return raw


def load_token(token_file: Path | None, token_env: str | None) -> str:
    """Load bearer token from a private file or environment variable."""
    if token_file is not None and token_env is not None:
        raise ExportAuthorizationError("specify at most one of --token-file or --token-env")
    if token_file is not None:
        try:
            st = os.lstat(token_file)
        except OSError as exc:
            raise ExportAuthorizationError(f"token file unreadable: {exc.strerror or 'os error'}") from None
        if not stat.S_ISREG(st.st_mode):
            raise ExportAuthorizationError("token file must be a regular file")
        if st.st_mode & 0o077 != 0:
            raise ExportAuthorizationError("token file must not be accessible to group or others (use 0600)")
        try:
            token = read_regular_file(token_file, 4096, "token file").decode("utf-8").strip()
        except UnicodeError:
            raise ExportAuthorizationError("token file is not valid UTF-8") from None
    else:
        env_name = token_env or "EXOGRAPH_TOKEN"
        token = os.environ.get(env_name, "").strip()
    if not token or any(ch.isspace() for ch in token):
        raise ExportAuthorizationError("missing or malformed bearer token")
    return token


class ServiceClient:
    """Minimal authorized HTTP client for Exograph's cases and session endpoints."""

    def __init__(self, base_url: str, token: str, timeout: float = 15.0):
        parsed = urlparse(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ExportAuthorizationError("service URL must be http(s)://host[:port]")
        if parsed.username or parsed.password:
            raise ExportAuthorizationError("service URL must not embed credentials")
        if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
            raise ExportAuthorizationError("service URL must be an origin without path or query")
        self.scheme = parsed.scheme
        self.host = parsed.hostname
        self.port = parsed.port or (443 if parsed.scheme == "https" else 80)
        self.host_header = f"{self.host}:{self.port}" if parsed.port else self.host
        self._token = token
        self.timeout = timeout

    def get_json(self, path: str, params: dict[str, str] | None = None) -> tuple[int, object]:
        target = f"{path}?{urlencode(params)}" if params else path
        conn_cls = http.client.HTTPSConnection if self.scheme == "https" else http.client.HTTPConnection
        conn = conn_cls(self.host, self.port, timeout=self.timeout)
        try:
            conn.request(
                "GET",
                target,
                headers={
                    "Host": self.host_header,
                    "Authorization": f"Bearer {self._token}",
                },
            )
            resp = conn.getresponse()
            raw = resp.read()
        except OSError:
            raise ExportProtocolError("service HTTP request failed") from None
        finally:
            conn.close()
        try:
            body = parse_json_unique(raw)
        except (UnicodeError, ValueError):
            raise ExportProtocolError(f"service returned non-JSON response (HTTP {resp.status})") from None
        return resp.status, body


class Pseudonymizer:
    """Keyed opaque identifier generator (HMAC-SHA256) with study-level identity namespace."""

    def __init__(self, salt: bytes, project: str, scope: str):
        self._salt = salt
        self._project = project
        self._scope = scope

    def namespace_id(self) -> str:
        """Non-secret fingerprint of the study salt so multi-bundle runs enforce comparability."""
        mac = hmac.new(self._salt, b"exograph-replay-namespace-v1", hashlib.sha256)
        return f"ns_{mac.hexdigest()[:16]}"

    def _tag(self, prefix: str, *parts: str) -> str:
        mac = hmac.new(self._salt, digestmod=hashlib.sha256)
        mac.update(prefix.encode("utf-8"))
        for part in parts:
            mac.update(b"\x00")
            mac.update(part.encode("utf-8"))
        return f"{prefix}_{mac.hexdigest()[:16]}"

    def policy_digest(self, auth_digest: str) -> str:
        """Keep the grant fingerprint comparable only within this study."""
        message = b"exograph-replay-policy-v1\x00" + auth_digest.encode("ascii")
        return "sha256:" + hmac.new(self._salt, message, hashlib.sha256).hexdigest()

    def project_id(self) -> str:
        return self._tag("proj", self._project)

    def scope_id(self) -> str:
        return self._tag("scope", self._project, self._scope)

    def source_lineage_id(self, note_path: str) -> str:
        return self._tag("src", self._project, self._scope, note_path)

    def content_lineage_id(self, note_checksum: str) -> str:
        """Project-independent source content lineage under the shared study salt."""
        return self._tag("csrc", note_checksum)

    def content_rev_id(self, note_checksum: str) -> str:
        """Project-independent graph revision identity under the shared study salt."""
        return self._tag("crev", note_checksum)

    def case_id(self, event_id: str) -> str:
        return self._tag("case", self._project, self._scope, event_id)

    def candidate_id(self, handle: str) -> str:
        return self._tag("cand", self._project, self._scope, handle)

    def node_id(self, handle: str) -> str:
        return self._tag("node", self._project, self._scope, handle)

    def doc_id(self, note_path: str) -> str:
        return self._tag("doc", self._project, self._scope, note_path)

    def doc_rev_id(self, note_path: str, checksum: str) -> str:
        return self._tag("drev", self._project, self._scope, note_path, checksum)

    def reviewer_id(self, reviewer_chain: str, identity_trust: str) -> str:
        return self._tag("rev", self._project, reviewer_chain, identity_trust)


def _check_status_or_raise(status: int, body: object, context: str) -> dict:
    if status in (401, 403, 404):
        raise ExportAuthorizationError(f"{context}: access denied or revoked (HTTP {status})")
    if status == 410:
        raise ExportProtocolError(f"{context}: expired (HTTP 410)")
    if status != 200 or not isinstance(body, dict):
        raise ExportProtocolError(f"{context}: unexpected HTTP {status}")
    return body


def _revision_tuple(rev: dict) -> tuple:
    if rev["kind"] == "line":
        return (
            "line",
            rev["handle"],
            rev["vault"],
            rev["note"],
            rev["checksum"],
            rev["line"],
            rev["line_id"],
        )
    return ("note", rev["handle"], rev["vault"], rev["note"], rev["checksum"])


def _validate_in_scope_revision(
    rev: object,
    scope: str,
    label: str,
    *,
    require_kind: str | None = None,
    handle_bindings: dict[str, tuple] | None = None,
) -> dict:
    """Validate closed cases-v1 Revision schema, exact vault scope, and complete handle binding."""
    if not isinstance(rev, dict):
        raise ExportProtocolError(f"{label}: expected revision object")
    kind = rev.get("kind")
    if kind not in ALLOWED_NODE_KINDS or (require_kind is not None and kind != require_kind):
        raise ExportProtocolError(f"{label}: invalid revision kind")
    expected_keys = LINE_REV_KEYS if kind == "line" else NOTE_REV_KEYS
    _require_closed_object(rev, expected_keys, label)
    if rev["vault"] != scope:
        raise ExportAuthorizationError(f"{label}: out-of-scope vault reference rejected before export")
    handle = rev["handle"]
    note = rev["note"]
    checksum = rev["checksum"]
    if (
        not isinstance(handle, str)
        or not HEX64.fullmatch(handle)
        or not isinstance(note, str)
        or not note
        or not isinstance(checksum, str)
        or not CHECKSUM_RE.fullmatch(checksum)
    ):
        raise ExportProtocolError(f"{label}: malformed revision handle, note, or checksum")
    if kind == "line":
        line_no = rev["line"]
        line_id = rev["line_id"]
        if type(line_no) is not int or line_no < 1 or (line_id is not None and not isinstance(line_id, str)):
            raise ExportProtocolError(f"{label}: malformed line revision metadata")
    if handle_bindings is not None:
        occ = _revision_tuple(rev)
        if handle in handle_bindings and handle_bindings[handle] != occ:
            raise ExportProtocolError(f"{label}: handle bound to conflicting revision occurrence")
        handle_bindings[handle] = occ
    return rev


def _chain_identities(chain: str) -> list[str]:
    parts = [p.strip() for p in chain.split(" > ")]
    if not parts or any(not p or ":" not in p for p in parts):
        raise ExportProtocolError("malformed reviewer identity chain")
    return parts


def verify_live_session(
    client: ServiceClient,
    auth_doc: dict,
    *,
    allow_local: bool = False,
) -> str:
    """Verify authenticated caller identity, trust, local export grant, and current vault read scope."""
    status, body = client.get_json("/api/session")
    session = _check_status_or_raise(status, body, "GET /api/session")
    caller = session.get("caller")
    vaults = session.get("vaults")
    if not isinstance(caller, dict) or not isinstance(vaults, dict):
        raise ExportProtocolError("malformed /api/session response")
    chain_list = caller.get("chain")
    trust = caller.get("identity_trust")
    readable = vaults.get("read")
    if (
        not isinstance(chain_list, list)
        or not chain_list
        or not all(isinstance(part, str) and part for part in chain_list)
        or trust not in ALLOWED_TRUST
        or not isinstance(readable, list)
    ):
        raise ExportProtocolError("malformed caller or vault scope in /api/session")
    if not allow_local and trust != "credential":
        raise ExportAuthorizationError("export requires credentialed authentication")
    caller_chain = " > ".join(chain_list)
    if caller_chain not in auth_doc["authorized_exporters"]:
        raise ExportAuthorizationError("authenticated caller is not listed in authorized_exporters")
    if auth_doc["scope"] not in readable:
        raise ExportAuthorizationError("authenticated caller no longer holds read access to scope vault")
    return caller_chain


def _validate_list_page(page: dict, project: str, scope: str, caller_chain: str) -> list[str]:
    """Validate one CaseListPage against closed cases-v1.json invariants."""
    _require_closed_object(page, LIST_PAGE_REQ_KEYS, "list_page", optional=LIST_PAGE_OPT_KEYS)
    if type(page["version"]) is not int or page["version"] != 1:
        raise ExportProtocolError("unsupported cases API version")
    if (
        page["project"] != project
        or page["scope"] != scope
        or page["reader"] != caller_chain
    ):
        raise ExportAuthorizationError("service case list scope or reader mismatch")
    complete = page["complete"]
    more = page["more"]
    status = page["status"]
    if type(complete) is not bool or type(more) is not bool:
        raise ExportProtocolError("malformed complete/more flags in case list")
    if status not in ("partial", "complete", "incomplete"):
        raise ExportProtocolError("invalid case list status")
    if more:
        if "cursor" not in page or not isinstance(page["cursor"], str) or not page["cursor"]:
            raise ExportProtocolError("non-terminal list page missing valid cursor")
    elif "cursor" in page:
        raise ExportProtocolError("terminal list page unexpectedly included cursor")

    if "gap" in page and not isinstance(page["gap"], str):
        raise ExportProtocolError("list_page.gap must be a string when present")

    page_reasons: list[str] = []
    if "incomplete_reasons" in page:
        raw_reasons = page["incomplete_reasons"]
        if not isinstance(raw_reasons, list) or not raw_reasons:
            raise ExportProtocolError("list_page.incomplete_reasons must be a non-empty list")
        for reason in raw_reasons:
            if reason not in ALLOWED_STORE_INCOMPLETE_REASONS:
                raise ExportProtocolError("unsupported store incomplete reason")
            page_reasons.append(reason)

    if complete:
        if "incomplete_reasons" in page or "gap" in page:
            raise ExportProtocolError("complete case list cannot carry incomplete_reasons or gap")
        expected_status = "partial" if more else "complete"
        if status != expected_status:
            raise ExportProtocolError("complete case list had contradictory status")
    else:
        if status != "incomplete" or not page_reasons:
            raise ExportProtocolError("incomplete case list must have status='incomplete' and reasons")
    return page_reasons


def _validate_list_item(item: object, scope: str) -> dict:
    obj = _require_closed_object(item, LIST_ITEM_KEYS, "list_item")
    ev = obj["event"]
    commit = obj["commit"]
    through = obj["through"]
    if (
        not isinstance(ev, str)
        or not HEX64.fullmatch(ev)
        or type(commit) is not int
        or commit < 1
        or type(through) is not int
        or through < 0
        or through >= commit
        or type(obj["complete"]) is not bool
    ):
        raise ExportProtocolError("malformed case list item boundary metadata")
    _parse_service_utc(obj["recorded_at"], "list_item.recorded_at")
    _parse_service_utc(obj["expires_at"], "list_item.expires_at")
    _validate_in_scope_revision(obj["prior"], scope, "list_item.prior", require_kind="line")
    corr = _require_closed_object(obj["correction"], LIST_CORR_KEYS, "list_item.correction")
    _validate_in_scope_revision(corr["revision"], scope, "list_item.correction.revision", require_kind="line")
    parse_optional_iso_date(corr["observed"], "list_item.correction.observed")
    validate_valid_interval(corr["valid"], "list_item.correction.valid")
    return obj


def _fetch_all_case_list(
    client: ServiceClient,
    project: str,
    scope: str,
    caller_chain: str,
    limit: int,
) -> tuple[list[dict], bool, list[str]]:
    cases = []
    seen_events: set[str] = set()
    seen_cursors: set[str] = set()
    cursor: str | None = None
    store_complete = True
    reasons: set[str] = set()

    for _ in range(MAX_PAGES):
        params = {"limit": str(limit)}
        if cursor is not None:
            params["cursor"] = cursor
        status, body = client.get_json("/api/cases", params)
        page = _check_status_or_raise(status, body, "GET /api/cases")
        page_reasons = _validate_list_page(page, project, scope, caller_chain)
        if not page["complete"]:
            store_complete = False
        reasons.update(page_reasons)
        page_cases = page["cases"]
        if not isinstance(page_cases, list):
            raise ExportProtocolError("malformed cases array")
        for raw_item in page_cases:
            item = _validate_list_item(raw_item, scope)
            ev = item["event"]
            if ev in seen_events:
                raise ExportProtocolError("duplicate event ID in case list")
            seen_events.add(ev)
            cases.append(item)
        if not page["more"]:
            return cases, store_complete, sorted(reasons)
        nxt = page["cursor"]
        if nxt in seen_cursors:
            raise ExportProtocolError("repeated pagination cursor in case list")
        seen_cursors.add(nxt)
        cursor = nxt
    raise ExportProtocolError("case list exceeded maximum page count")


def _validate_detail_page(
    page: dict, project: str, scope: str, caller_chain: str, event_id: str, saw_incomplete: bool
) -> tuple[dict, list[dict], list[str], str]:
    """Validate one CaseDetailPage (including nested boundary exact types) against cases-v1.json."""
    _require_closed_object(page, DETAIL_PAGE_REQ_KEYS, "detail_page", optional=DETAIL_PAGE_OPT_KEYS)
    if type(page["version"]) is not int or page["version"] != 1:
        raise ExportProtocolError("unsupported case detail version")
    case_meta = _require_closed_object(page["case"], DETAIL_CASE_KEYS, "detail_page.case")
    before = _require_closed_object(page["before"], DETAIL_BEFORE_KEYS, "detail_page.before")
    correction = _require_closed_object(page["correction"], DETAIL_CORR_KEYS, "detail_page.correction")
    if (
        case_meta["project"] != project
        or case_meta["scope"] != scope
        or case_meta["event"] != event_id
        or case_meta["reader"] != caller_chain
    ):
        raise ExportAuthorizationError("case detail scope, event, or reader mismatch")
    if (
        type(before["complete"]) is not bool
        or type(before["through"]) is not int
        or before["through"] < 0
        or type(correction["commit"]) is not int
        or correction["commit"] < 1
        or before["through"] >= correction["commit"]
        or type(page["more"]) is not bool
    ):
        raise ExportProtocolError("malformed boundary integer/bool types in case detail")
    _parse_service_utc(case_meta["expires_at"], "detail_page.case.expires_at")
    _parse_service_utc(correction["recorded_at"], "detail_page.correction.recorded_at")
    _validate_in_scope_revision(before["prior"], scope, "detail_page.before.prior", require_kind="line")
    _validate_in_scope_revision(
        correction["revision"], scope, "detail_page.correction.revision", require_kind="line"
    )
    parse_optional_iso_date(correction["observed"], "detail_page.correction.observed")
    validate_valid_interval(correction["valid"], "detail_page.correction.valid")

    status = page["status"]
    if status not in ("partial", "complete", "incomplete"):
        raise ExportProtocolError("invalid detail page status")
    more = page["more"]
    if more:
        if "cursor" not in page or not isinstance(page["cursor"], str) or not page["cursor"]:
            raise ExportProtocolError("non-terminal detail page missing valid cursor")
    elif "cursor" in page:
        raise ExportProtocolError("terminal detail page unexpectedly included cursor")

    page_reasons: list[str] = []
    if "incomplete_reasons" in page:
        raw_reasons = page["incomplete_reasons"]
        if not isinstance(raw_reasons, list) or not raw_reasons:
            raise ExportProtocolError("detail_page.incomplete_reasons must be a non-empty list")
        for reason in raw_reasons:
            if reason not in ALLOWED_DETAIL_INCOMPLETE_REASONS:
                raise ExportProtocolError("unsupported detail incomplete reason")
            page_reasons.append(reason)

    cut_present = "cut" in page
    if cut_present and page["cut"] is not True:
        raise ExportProtocolError("detail page 'cut' field must be true when present")

    page_items = page["items"]
    if not isinstance(page_items, list):
        raise ExportProtocolError("malformed case detail items")
    any_trunc_on_page = False
    for it in page_items:
        it_obj = _require_closed_object(it, CAND_PROJ_KEYS, "detail_page.item")
        if type(it_obj["paths_truncated"]) is not bool:
            raise ExportProtocolError("detail_page.item.paths_truncated must be bool")
        if it_obj["paths_truncated"]:
            any_trunc_on_page = True

    if cut_present:
        if status != "incomplete" or "response_cut" not in page_reasons:
            raise ExportProtocolError("cut detail page must have status='incomplete' and 'response_cut'")
    if status == "complete":
        if more or not before["complete"] or any_trunc_on_page or cut_present or "incomplete_reasons" in page or saw_incomplete:
            raise ExportProtocolError("contradictory status='complete' on detail page")
    elif status == "partial":
        if not more or not before["complete"] or any_trunc_on_page or cut_present or "incomplete_reasons" in page or saw_incomplete:
            raise ExportProtocolError("contradictory status='partial' on detail page")
    else:
        if not page_reasons:
            raise ExportProtocolError("incomplete detail page missing incomplete_reasons")

    return {"case": case_meta, "before": before, "correction": correction}, page_items, page_reasons, status


def _fetch_case_detail(
    client: ServiceClient,
    project: str,
    scope: str,
    caller_chain: str,
    event_id: str,
    limit: int,
) -> tuple[dict, list[dict], str, list[str]]:
    first_meta: dict | None = None
    items: list[dict] = []
    seen_cursors: set[str] = set()
    cursor: str | None = None
    reasons: set[str] = set()
    saw_incomplete = False

    for _ in range(MAX_PAGES):
        params = {"event": event_id, "limit": str(limit)}
        if cursor is not None:
            params["cursor"] = cursor
        status, body = client.get_json("/api/cases", params)
        page = _check_status_or_raise(status, body, "GET /api/cases?event=...")
        page_meta, page_items, page_reasons, page_status = _validate_detail_page(
            page, project, scope, caller_chain, event_id, saw_incomplete
        )
        if page_status == "incomplete":
            saw_incomplete = True
        reasons.update(page_reasons)
        if first_meta is None:
            first_meta = page_meta
        elif not exact_json_equal(page_meta, first_meta):
            raise ExportProtocolError("inconsistent case boundary metadata across pages")
        items.extend(page_items)
        if not page["more"]:
            return first_meta, items, page_status, sorted(reasons)
        nxt = page["cursor"]
        if nxt in seen_cursors:
            raise ExportProtocolError("repeated pagination cursor in case detail")
        seen_cursors.add(nxt)
        cursor = nxt
    raise ExportProtocolError("case detail exceeded maximum page count")


def _reconcile_list_and_detail(summary: dict, meta: dict) -> datetime:
    """Verify exact type-sensitive agreement of shared immutable fields between list and detail."""
    before = meta["before"]
    corr = meta["correction"]
    case_meta = meta["case"]
    if (
        not exact_json_equal(summary["event"], case_meta["event"])
        or not exact_json_equal(summary["commit"], corr["commit"])
        or not exact_json_equal(summary["through"], before["through"])
        or not exact_json_equal(summary["recorded_at"], corr["recorded_at"])
        or not exact_json_equal(summary["complete"], before["complete"])
        or not exact_json_equal(summary["prior"], before["prior"])
        or not exact_json_equal(summary["correction"]["revision"], corr["revision"])
        or not exact_json_equal(summary["correction"]["observed"], corr["observed"])
        or not exact_json_equal(summary["correction"]["valid"], corr["valid"])
    ):
        raise ExportProtocolError("case list summary disagreed with case detail boundary")
    return min(
        _parse_service_utc(summary["expires_at"], "list_item.expires_at"),
        _parse_service_utc(case_meta["expires_at"], "detail_page.case.expires_at"),
    )


def _fetch_reviews(client: ServiceClient, event_id: str) -> list[dict]:
    status, body = client.get_json("/api/cases/reviews", {"event": event_id})
    doc = _check_status_or_raise(status, body, "GET /api/cases/reviews")
    _require_closed_object(doc, REVIEW_HIST_KEYS, "review_history")
    if doc["event"] != event_id or not isinstance(doc["reviews"], list):
        raise ExportProtocolError("malformed review history response")
    return doc["reviews"]


def _sanitize_outcomes(
    pseudo: Pseudonymizer,
    scope: str,
    event_id: str,
    case_recorded_dt: datetime,
    candidates: list[dict],
    raw_reviews: list[dict],
    correction_handle: str,
    case_complete: bool,
    page_status: str,
    handle_bindings: dict[str, tuple],
) -> dict:
    """Summarize review history into privacy-scoped per-candidate outcomes and coverage.

    Matches Rust service (`reviews.rs`) amendment and verification semantics:
    - Validates every historical record at its commit position (including person
      actor requirement and identity-chain disjointness on `independently_verified`).
    - When an originally verified judgment is later amended by its author, the
      history remains valid to export; the verifier's stale verification is marked
      `verification_active: false` and does NOT count as active verification.
    """
    handle_to_cand = {
        item["candidate"]["revision"]["handle"]: pseudo.candidate_id(item["candidate"]["revision"]["handle"])
        for item in candidates
    }
    by_cand_all: dict[str, list[dict]] = {cid: [] for cid in handle_to_cand.values()}
    seen_review_ids: set[str] = set()
    latest_review_ts: str | None = None
    latest_review_dt: datetime | None = None

    for raw_rec in raw_reviews:
        rec = _require_closed_object(raw_rec, REVIEW_REQ_KEYS, "review", optional=REVIEW_OPT_KEYS)
        if rec["event"] != event_id:
            raise ExportAuthorizationError("review record event does not match requested case event")
        cand_handle = rec["candidate"]
        if cand_handle not in handle_to_cand:
            raise ExportProtocolError("review references unknown candidate handle")
        verdict = rec["verdict"]
        prov = rec["provenance"]
        trust = rec["identity_trust"]
        reviewer = rec["reviewer"]
        rec_id = rec["id"]
        _validate_in_scope_revision(
            rec["evidence"], scope, "review.evidence", handle_bindings=handle_bindings
        )
        if (
            verdict not in ALLOWED_VERDICTS
            or prov not in ALLOWED_PROVENANCE
            or trust not in ALLOWED_TRUST
            or not isinstance(reviewer, str)
            or not reviewer
            or not isinstance(rec_id, str)
            or not HEX64.fullmatch(rec_id)
        ):
            raise ExportProtocolError("malformed review record fields")
        _chain_identities(reviewer)
        if "amends" in rec and (not isinstance(rec["amends"], str) or not HEX64.fullmatch(rec["amends"])):
            raise ExportProtocolError("review.amends must be a 64-hex review ID when present")
        if "verifies" in rec and (not isinstance(rec["verifies"], str) or not HEX64.fullmatch(rec["verifies"])):
            raise ExportProtocolError("review.verifies must be a 64-hex review ID when present")
        if rec_id in seen_review_ids:
            raise ExportProtocolError("duplicate review ID in review history")
        seen_review_ids.add(rec_id)
        rev_dt = _parse_service_utc(rec["recorded_at"], "review.recorded_at")
        if rev_dt < case_recorded_dt:
            raise ExportProtocolError("review timestamp precedes correction recorded_at")
        if latest_review_dt is None or rev_dt > latest_review_dt:
            latest_review_dt = rev_dt
            latest_review_ts = rec["recorded_at"]
        by_cand_all[handle_to_cand[cand_handle]].append(rec)

    cand_outcomes: dict[str, dict] = {}
    counts = {
        "total_candidates": len(candidates),
        "reviewed_candidates": 0,
        "missing_candidates": 0,
        "uncertain_candidates": 0,
        "disputed_candidates": 0,
        "verified_revise_candidates": 0,
        "verified_retain_candidates": 0,
        "unverified_candidates": 0,
    }

    for cid in sorted(by_cand_all):
        recs = by_cand_all[cid]
        latest_by_actor: dict[tuple[str, str], list[dict]] = {}
        active_by_id: dict[str, dict] = {}
        all_by_id: dict[str, dict] = {}
        index_by_id: dict[str, int] = {}

        # Validate every historical record in commit order (matching reviews.rs check_proof).
        for pos, rec in enumerate(recs):
            actor_key = (rec["reviewer"], rec["identity_trust"])
            chain_recs = latest_by_actor.setdefault(actor_key, [])
            if not chain_recs:
                if "amends" in rec:
                    raise ExportProtocolError("initial review for actor cannot specify 'amends'")
            else:
                prev = chain_recs[-1]
                if rec.get("amends") != prev["id"]:
                    raise ExportProtocolError("broken amendment chain: 'amends' must match actor's prior review ID")
                if _parse_service_utc(rec["recorded_at"], "review.recorded_at") < _parse_service_utc(
                    prev["recorded_at"], "review.recorded_at"
                ):
                    raise ExportProtocolError("amendment timestamp precedes prior review timestamp")
                active_by_id.pop(prev["id"], None)

            if rec["provenance"] == "independently_verified":
                verifies_id = rec.get("verifies")
                verifier_chain = _chain_identities(rec["reviewer"])
                # Rust reviews.rs requires credential trust, person actor, and disjoint identity chains.
                if (
                    rec["identity_trust"] != "credential"
                    or not verifier_chain[-1].startswith("person:")
                    or not isinstance(verifies_id, str)
                    or verifies_id not in active_by_id
                ):
                    raise ExportProtocolError(
                        "independently_verified review must be a credentialed person referencing an active review"
                    )
                target = active_by_id[verifies_id]
                target_chain = _chain_identities(target["reviewer"])
                if (
                    target["identity_trust"] != "credential"
                    or bool(set(verifier_chain) & set(target_chain))
                    or target["verdict"] != rec["verdict"]
                    or not exact_json_equal(target["evidence"], rec["evidence"])
                    or _parse_service_utc(target["recorded_at"], "review.recorded_at")
                    > _parse_service_utc(rec["recorded_at"], "review.recorded_at")
                ):
                    raise ExportProtocolError("invalid historical independent verification proof")
                # Walk strictly backward in history to confirm acyclic root in original provenance.
                visited: set[str] = {rec["id"]}
                cur = target
                while True:
                    if cur["id"] in visited:
                        raise ExportProtocolError("circular independent verification cycle detected")
                    visited.add(cur["id"])
                    if cur["provenance"] in ALLOWED_ORIGINAL_PROVENANCE:
                        break
                    nxt_id = cur.get("verifies")
                    if not isinstance(nxt_id, str) or nxt_id not in all_by_id:
                        raise ExportProtocolError("verification chain does not terminate at an original judgment")
                    if index_by_id[nxt_id] >= index_by_id[cur["id"]]:
                        raise ExportProtocolError("verification must reference an earlier commit-order judgment")
                    cur = all_by_id[nxt_id]
            elif "verifies" in rec:
                raise ExportProtocolError("non-verified review unexpectedly included 'verifies'")

            chain_recs.append(rec)
            active_by_id[rec["id"]] = rec
            all_by_id[rec["id"]] = rec
            index_by_id[rec["id"]] = pos

        def has_active_original_root(start_id: str) -> bool:
            visited: set[str] = set()
            cur_id = start_id
            while True:
                if cur_id in visited or cur_id not in active_by_id:
                    return False
                visited.add(cur_id)
                cur = active_by_id[cur_id]
                if cur["provenance"] in ALLOWED_ORIGINAL_PROVENANCE:
                    return True
                nxt = cur.get("verifies")
                if not isinstance(nxt, str) or nxt not in active_by_id:
                    return False
                cur_id = nxt

        current_entries = []
        for actor_key in sorted(latest_by_actor):
            chain_recs = latest_by_actor[actor_key]
            latest = chain_recs[-1]
            rev_opaque = pseudo.reviewer_id(latest["reviewer"], latest["identity_trust"])
            ev_rev = latest["evidence"]
            entry = {
                "reviewer_id": rev_opaque,
                "identity_trust": latest["identity_trust"],
                "provenance": latest["provenance"],
                "verdict": latest["verdict"],
                "evidence_id": pseudo.node_id(ev_rev["handle"]),
                "evidence_kind": ev_rev["kind"],
                "evidence_is_correction": ev_rev["handle"] == correction_handle,
                "recorded_at": latest["recorded_at"],
                "amendment_count": len(chain_recs) - 1,
            }
            if latest["provenance"] == "independently_verified":
                verifies_id = latest["verifies"]
                target = all_by_id[verifies_id]
                entry["verifies_reviewer_id"] = pseudo.reviewer_id(
                    target["reviewer"], target["identity_trust"]
                )
                entry["verification_active"] = has_active_original_root(latest["id"])
            current_entries.append(entry)
        current_entries.sort(key=lambda e: (e["recorded_at"], e["reviewer_id"]))

        distinct_verdicts = {e["verdict"] for e in current_entries}
        has_verified = any(
            e["provenance"] == "independently_verified" and e.get("verification_active") is True
            for e in current_entries
        )
        has_dispute = len(distinct_verdicts) > 1
        verified_verdict: str | None = None

        if not current_entries:
            status = "missing"
            counts["missing_candidates"] += 1
        elif has_dispute:
            status = "disputed"
            counts["reviewed_candidates"] += 1
            counts["disputed_candidates"] += 1
        else:
            only_verdict = next(iter(distinct_verdicts))
            counts["reviewed_candidates"] += 1
            if only_verdict == "uncertain":
                status = "uncertain"
                counts["uncertain_candidates"] += 1
            elif has_verified:
                status = f"verified_{only_verdict}"
                verified_verdict = only_verdict
                counts[f"verified_{only_verdict}_candidates"] += 1
            else:
                status = f"unverified_{only_verdict}"
                counts["unverified_candidates"] += 1

        cand_outcomes[cid] = {
            "status": status,
            "current_verdicts": current_entries,
            "history_length": len(recs),
            "has_dispute": has_dispute,
            "has_independent_verification": has_verified,
            "verified_verdict": verified_verdict,
        }

    any_truncated = any(item["paths_truncated"] for item in candidates)
    exhaustive = (
        case_complete
        and page_status == "complete"
        and not any_truncated
        and counts["total_candidates"] > 0
        and counts["missing_candidates"] == 0
        and counts["uncertain_candidates"] == 0
        and counts["disputed_candidates"] == 0
        and counts["unverified_candidates"] == 0
    )
    counts["exhaustive_independent_review"] = exhaustive
    return {
        "review_count": len(raw_reviews),
        "latest_review_recorded_at": latest_review_ts,
        "candidates": cand_outcomes,
        "coverage": counts,
    }


def _sanitize_case(
    pseudo: Pseudonymizer,
    scope: str,
    meta: dict,
    items: list[dict],
    page_status: str,
    incomplete_reasons: list[str],
    raw_reviews: list[dict],
    *,
    handle_bindings: dict[str, tuple] | None = None,
) -> tuple[dict, datetime, set[str]]:
    case_meta = _require_closed_object(meta.get("case"), DETAIL_CASE_KEYS, "meta.case")
    before = _require_closed_object(meta.get("before"), DETAIL_BEFORE_KEYS, "meta.before")
    correction = _require_closed_object(meta.get("correction"), DETAIL_CORR_KEYS, "meta.correction")
    event_id = case_meta["event"]
    if not isinstance(event_id, str) or not HEX64.fullmatch(event_id):
        raise ExportProtocolError("invalid event ID")

    # Bind every revision handle to its complete validated occurrence across graph and evidence.
    if handle_bindings is None:
        handle_bindings = {}
    prior = _validate_in_scope_revision(
        before["prior"], scope, "before.prior", require_kind="line", handle_bindings=handle_bindings
    )
    corr_rev = _validate_in_scope_revision(
        correction["revision"],
        scope,
        "correction.revision",
        require_kind="line",
        handle_bindings=handle_bindings,
    )
    if corr_rev["handle"] == prior["handle"]:
        raise ExportProtocolError("correction revision handle cannot equal prior revision handle")
    if (corr_rev["note"], corr_rev["checksum"]) == (prior["note"], prior["checksum"]):
        raise ExportProtocolError("correction note revision cannot equal pre-change prior note revision")

    commit_order = correction["commit"]
    before_through = before["through"]
    if (
        type(commit_order) is not int
        or commit_order < 1
        or type(before_through) is not int
        or before_through < 0
        or before_through >= commit_order
        or type(before["complete"]) is not bool
    ):
        raise ExportProtocolError("invalid commit_order, before_through, or before.complete boundary")

    expires_dt = _parse_service_utc(case_meta["expires_at"], "case.expires_at")
    recorded_dt = _parse_service_utc(correction["recorded_at"], "correction.recorded_at")
    recorded_day = recorded_dt.date()

    corr_obs_raw = correction["observed"]
    corr_obs = parse_optional_iso_date(corr_obs_raw, "correction.observed")
    if corr_obs is not None and corr_obs > recorded_day:
        raise ExportProtocolError("correction.observed follows correction recorded_at")
    corr_valid = validate_valid_interval(correction["valid"], "correction.valid")

    corr_handle = corr_rev["handle"]
    corr_note_rev = (corr_rev["note"], corr_rev["checksum"])
    prior_note_rev = (prior["note"], prior["checksum"])
    raw_secrets: set[str] = {
        event_id,
        prior["note"],
        prior["checksum"],
        prior["handle"],
        corr_rev["note"],
        corr_rev["checksum"],
        corr_handle,
    }
    if prior["line_id"]:
        raw_secrets.add(prior["line_id"])
    if corr_rev["line_id"]:
        raw_secrets.add(corr_rev["line_id"])

    sanitized_candidates = []
    seen_cands: set[str] = set()
    any_paths_truncated = False

    for raw_item in items:
        item = _require_closed_object(raw_item, CAND_PROJ_KEYS, "candidate_item")
        if type(item["paths_truncated"]) is not bool or not isinstance(item["paths"], list):
            raise ExportProtocolError("malformed candidate paths metadata")
        cand = _require_closed_object(item["candidate"], CAND_OBJ_KEYS, "candidate_item.candidate")
        if cand["reason"] != "decision":
            raise ExportProtocolError("candidate.reason: unsupported value")
        rev = _validate_in_scope_revision(
            cand["revision"],
            scope,
            "candidate.revision",
            require_kind="line",
            handle_bindings=handle_bindings,
        )
        handle = rev["handle"]
        if handle == prior["handle"] or handle == corr_handle or (rev["note"], rev["checksum"]) == corr_note_rev:
            raise ExportProtocolError(
                "candidate revision cannot equal prior, correction, or sibling line from correction write"
            )
        cand_obs_raw = cand["observed"]
        cand_obs = parse_optional_iso_date(cand_obs_raw, "candidate.observed")
        if cand_obs is not None and cand_obs > recorded_day:
            raise ExportProtocolError("candidate.observed follows correction recorded_at")
        cand_valid = validate_valid_interval(cand["valid"], "candidate.valid")

        raw_secrets.update((rev["note"], rev["checksum"], handle))
        if rev["line_id"]:
            raw_secrets.add(rev["line_id"])
        cid = pseudo.candidate_id(handle)
        if cid in seen_cands:
            raise ExportProtocolError("duplicate candidate handle in case detail")
        seen_cands.add(cid)
        if item["paths_truncated"]:
            any_paths_truncated = True

        sanitized_paths = []
        for path in item["paths"]:
            if not isinstance(path, list) or not path:
                raise ExportProtocolError("malformed candidate path")
            sanitized_hops = []
            prev_dst: dict | None = None
            for raw_hop in path:
                hop = _require_closed_object(raw_hop, PATH_HOP_KEYS, "path.hop")
                edge_kind = hop["kind"]
                if edge_kind not in ALLOWED_EDGE_KINDS:
                    raise ExportProtocolError("unsupported pre-correction edge kind")
                src_rev = _validate_in_scope_revision(
                    hop["from"], scope, "hop.from", require_kind="line", handle_bindings=handle_bindings
                )
                dst_rev = _validate_in_scope_revision(
                    hop["to"], scope, "hop.to", handle_bindings=handle_bindings
                )
                if (
                    src_rev["handle"] == corr_handle
                    or dst_rev["handle"] == corr_handle
                    or (src_rev["note"], src_rev["checksum"]) == corr_note_rev
                    or (dst_rev["note"], dst_rev["checksum"]) == corr_note_rev
                ):
                    raise ExportProtocolError("correction or sibling write revision leaked into pre-correction path")

                if prev_dst is None:
                    if _revision_tuple(src_rev) != _revision_tuple(rev):
                        raise ExportProtocolError("path must originate at exact candidate revision")
                else:
                    if prev_dst["kind"] == "line":
                        if _revision_tuple(src_rev) != _revision_tuple(prev_dst):
                            raise ExportProtocolError("disconnected line-to-line path hop")
                    else:
                        if (src_rev["note"], src_rev["checksum"]) != (prev_dst["note"], prev_dst["checksum"]):
                            raise ExportProtocolError("disconnected note-to-line path hop")
                prev_dst = dst_rev

                raw_secrets.update(
                    (
                        src_rev["note"],
                        src_rev["checksum"],
                        src_rev["handle"],
                        dst_rev["note"],
                        dst_rev["checksum"],
                        dst_rev["handle"],
                    )
                )
                sanitized_hops.append(
                    {
                        "from_id": pseudo.node_id(src_rev["handle"]),
                        "from_doc_id": pseudo.doc_id(src_rev["note"]),
                        "from_doc_rev_id": pseudo.doc_rev_id(src_rev["note"], src_rev["checksum"]),
                        "from_content_rev_id": pseudo.content_rev_id(src_rev["checksum"]),
                        "from_kind": src_rev["kind"],
                        "edge_kind": edge_kind,
                        "to_id": pseudo.node_id(dst_rev["handle"]),
                        "to_doc_id": pseudo.doc_id(dst_rev["note"]),
                        "to_doc_rev_id": pseudo.doc_rev_id(dst_rev["note"], dst_rev["checksum"]),
                        "to_content_rev_id": pseudo.content_rev_id(dst_rev["checksum"]),
                        "to_kind": dst_rev["kind"],
                    }
                )
            assert prev_dst is not None
            if prev_dst["kind"] == "line":
                if _revision_tuple(prev_dst) != _revision_tuple(prior):
                    raise ExportProtocolError("final line hop must target exact prior revision")
            elif (prev_dst["note"], prev_dst["checksum"]) != prior_note_rev:
                raise ExportProtocolError("final note hop must target exact prior note revision")
            sanitized_paths.append(sanitized_hops)

        sanitized_candidates.append(
            {
                "candidate_id": cid,
                "node_id": pseudo.node_id(handle),
                "doc_id": pseudo.doc_id(rev["note"]),
                "doc_rev_id": pseudo.doc_rev_id(rev["note"], rev["checksum"]),
                "content_rev_id": pseudo.content_rev_id(rev["checksum"]),
                "reason": "decision",
                "observed": cand_obs_raw,
                "valid": cand_valid,
                "paths": sanitized_paths,
            }
        )

    sanitized_candidates.sort(key=lambda c: c["candidate_id"])

    for rec in raw_reviews:
        if isinstance(rec, dict):
            if isinstance(rec.get("reviewer"), str):
                raw_secrets.add(rec["reviewer"])
            if isinstance(rec.get("id"), str):
                raw_secrets.add(rec["id"])
            ev = rec.get("evidence")
            if isinstance(ev, dict):
                for field in ("note", "checksum", "handle", "line_id"):
                    val = ev.get(field)
                    if isinstance(val, str) and val:
                        raw_secrets.add(val)

    outcomes = _sanitize_outcomes(
        pseudo,
        scope,
        event_id,
        recorded_dt,
        items,
        raw_reviews,
        corr_handle,
        before["complete"],
        page_status,
        handle_bindings,
    )

    exported_case = {
        "case_id": pseudo.case_id(event_id),
        "project_id": pseudo.project_id(),
        "scope_id": pseudo.scope_id(),
        "source_lineage_id": pseudo.source_lineage_id(prior["note"]),
        "content_lineage_id": pseudo.content_lineage_id(prior["checksum"]),
        "timeline": {
            "recorded_at": correction["recorded_at"],
            "commit_order": commit_order,
            "before_through": before_through,
            "correction_node_id": pseudo.node_id(corr_handle),
            "correction_doc_rev_id": pseudo.doc_rev_id(corr_rev["note"], corr_rev["checksum"]),
            "correction_content_rev_id": pseudo.content_rev_id(corr_rev["checksum"]),
            "correction_observed": corr_obs_raw,
            "correction_valid": corr_valid,
        },
        "delivery": {
            "before_complete": before["complete"],
            "page_status": page_status,
            "incomplete_reasons": list(incomplete_reasons),
            "any_paths_truncated": any_paths_truncated,
        },
        "pre_correction": {
            "prior_node": {
                "node_id": pseudo.node_id(prior["handle"]),
                "doc_id": pseudo.doc_id(prior["note"]),
                "doc_rev_id": pseudo.doc_rev_id(prior["note"], prior["checksum"]),
                "content_rev_id": pseudo.content_rev_id(prior["checksum"]),
                "kind": prior["kind"],
            },
            "candidates": sanitized_candidates,
        },
        "outcomes": outcomes,
    }
    return exported_case, expires_dt, raw_secrets


def _check_cross_case_future_corrections(exported_cases: list[dict]) -> None:
    """Reject any earlier pre_correction graph referencing a later case's correction revision."""
    for idx_a, case_a in enumerate(exported_cases):
        key_a = (case_a["project_id"], case_a["scope_id"])
        before_a = case_a["timeline"]["before_through"]
        future_nodes: set[str] = set()
        future_drevs: set[str] = set()
        for idx_b, case_b in enumerate(exported_cases):
            if idx_a == idx_b:
                continue
            if (case_b["project_id"], case_b["scope_id"]) != key_a:
                continue
            if case_b["timeline"]["commit_order"] > before_a:
                future_nodes.add(case_b["timeline"]["correction_node_id"])
                future_drevs.add(case_b["timeline"]["correction_doc_rev_id"])
        if not future_nodes:
            continue
        pre = case_a["pre_correction"]
        if (
            pre["prior_node"]["node_id"] in future_nodes
            or pre["prior_node"]["doc_rev_id"] in future_drevs
        ):
            raise ExportProtocolError("earlier case prior_node references a future correction revision")
        for cand in pre["candidates"]:
            if cand["node_id"] in future_nodes or cand["doc_rev_id"] in future_drevs:
                raise ExportProtocolError("earlier case candidate references a future correction revision")
            for path in cand["paths"]:
                for hop in path:
                    if (
                        hop["from_id"] in future_nodes
                        or hop["to_id"] in future_nodes
                        or hop["from_doc_rev_id"] in future_drevs
                        or hop["to_doc_rev_id"] in future_drevs
                    ):
                        raise ExportProtocolError("earlier case hop references a future correction revision")


def verify_export_privacy(bundle: dict, forbidden_substrings: tuple[str, ...] = ()) -> None:
    """Recursively verify that an export bundle contains no raw text, paths, tokens, or PII."""
    if not isinstance(bundle, dict):
        raise PrivacyViolationError("export bundle must be a JSON object")

    def walk(node: object, path: str) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key in FORBIDDEN_EXPORT_KEYS:
                    raise PrivacyViolationError(f"forbidden export key at {path}.{key}")
                walk(value, f"{path}.{key}")
        elif isinstance(node, list):
            for idx, item in enumerate(node):
                walk(item, f"{path}[{idx}]")
        elif isinstance(node, str):
            for pattern in SENSITIVE_VALUE_PATTERNS:
                if pattern.search(node):
                    raise PrivacyViolationError(f"sensitive string pattern at {path}")
            for literal in forbidden_substrings:
                if literal and literal in node:
                    raise PrivacyViolationError(f"forbidden secret/identifier leaked at {path}")

    walk(bundle, "$")


def _perform_recheck(
    *,
    client: ServiceClient,
    auth_file: Path,
    auth_digest: str,
    project: str,
    scope: str,
    caller_chain: str,
    page_limit: int,
    allow_local: bool,
    fetched_summaries: dict[str, dict],
    fetched_reviews: dict[str, list[dict]],
    store_complete: bool,
    store_reasons: list[str],
    expiry: datetime,
    current_utc,
    after_network_hook=None,
) -> datetime:
    """Recheck local auth, live session, case availability, reviews, and re-verify local auth after HTTP."""
    recheck_now = current_utc()
    rechecked_doc, rechecked_digest = load_export_authorization(auth_file, recheck_now)
    if (
        rechecked_doc["project"] != project
        or rechecked_doc["scope"] != scope
        or rechecked_digest != auth_digest
    ):
        raise ExportAuthorizationError("export authorization changed during export; aborting")
    rechecked_chain = verify_live_session(client, rechecked_doc, allow_local=allow_local)
    if rechecked_chain != caller_chain:
        raise ExportAuthorizationError("caller identity changed during export; aborting")

    def recheck_list(deadline: datetime) -> datetime:
        listed, complete, reasons = _fetch_all_case_list(client, project, scope, caller_chain, page_limit)
        if complete != store_complete or reasons != store_reasons:
            raise ExportProtocolError("store completeness changed before atomic commit; retry export")
        by_event = {item["event"]: item for item in listed}
        if fetched_summaries.keys() - by_event.keys():
            raise ExportAuthorizationError("exported case was purged or invalidated before export commit; aborting")
        if by_event.keys() != fetched_summaries.keys():
            raise ExportProtocolError("case list changed during export; retry export")
        for event_id, original in fetched_summaries.items():
            current = by_event[event_id]
            for field in ("commit", "through", "recorded_at", "complete", "prior", "correction"):
                if not exact_json_equal(current[field], original[field]):
                    raise ExportProtocolError("exported case boundary changed during export; aborting")
            deadline = min(deadline, _parse_service_utc(current["expires_at"], "recheck.expires_at"))
        return deadline

    # Retain the strictest deadline, including a policy change while reading reviews.
    effective_expiry = recheck_list(expiry)
    for event_id, original_reviews in fetched_reviews.items():
        if not exact_json_equal(_fetch_reviews(client, event_id), original_reviews):
            raise ExportProtocolError("review history changed during export; retry export")
    effective_expiry = recheck_list(effective_expiry)

    if after_network_hook is not None:
        after_network_hook()

    # Revalidate the local authorization file AFTER all network requests complete,
    # immediately before deadline check and atomic file commitment.
    now_after = current_utc()
    final_doc, final_digest = load_export_authorization(auth_file, now_after)
    if (
        final_doc["project"] != project
        or final_doc["scope"] != scope
        or final_digest != auth_digest
    ):
        raise ExportAuthorizationError("local export authorization revoked or changed during recheck; aborting")

    if effective_expiry <= now_after or parse_utc(final_doc["expires_at"]) <= now_after:
        raise ExportProtocolError("effective export expiry elapsed before commit")
    return effective_expiry


def _prepare_export(
    *,
    base_url: str,
    auth_file: Path,
    token: str,
    salt: bytes,
    page_limit: int = 50,
    allow_local: bool = False,
    synthetic: bool = False,
    now_fn=None,
    recheck_hook=None,
    after_network_recheck_hook=None,
) -> tuple[dict, object]:
    """Fetch, validate, recheck, and return (bundle, final_commit_recheck_fn)."""
    if not (1 <= page_limit <= MAX_PAGE_LIMIT):
        raise ExportAuthorizationError(f"page_limit must be in 1..={MAX_PAGE_LIMIT}")

    def current_utc() -> datetime:
        dt = now_fn() if now_fn is not None else datetime.now(timezone.utc)
        return dt.astimezone(timezone.utc)

    start_now = current_utc()
    auth_doc, auth_digest = load_export_authorization(auth_file, start_now)
    project = auth_doc["project"]
    scope = auth_doc["scope"]

    client = ServiceClient(base_url, token)
    caller_chain = verify_live_session(client, auth_doc, allow_local=allow_local)

    listed, store_complete, store_reasons = _fetch_all_case_list(
        client, project, scope, caller_chain, page_limit
    )

    pseudo = Pseudonymizer(salt, project, scope)
    exported_cases = []
    fetched_summaries: dict[str, dict] = {}
    fetched_reviews: dict[str, list[dict]] = {}
    shared_handle_bindings: dict[str, tuple] = {}
    raw_secrets: set[str] = {token, caller_chain}
    expiry_candidates = [
        parse_utc(auth_doc["expires_at"]),
        start_now + timedelta(seconds=auth_doc["retention_seconds"]),
    ]

    for summary in listed:
        event_id = summary["event"]
        meta, items, page_status, detail_reasons = _fetch_case_detail(
            client, project, scope, caller_chain, event_id, page_limit
        )
        reconciled_exp = _reconcile_list_and_detail(summary, meta)
        raw_reviews = _fetch_reviews(client, event_id)
        exported_case, case_exp, case_secrets = _sanitize_case(
            pseudo,
            scope,
            meta,
            items,
            page_status,
            detail_reasons,
            raw_reviews,
            handle_bindings=shared_handle_bindings,
        )
        exported_cases.append(exported_case)
        fetched_summaries[event_id] = summary
        fetched_reviews[event_id] = raw_reviews
        raw_secrets.update(case_secrets)
        expiry_candidates.append(min(reconciled_exp, case_exp))

    _check_cross_case_future_corrections(exported_cases)

    if recheck_hook is not None:
        recheck_hook()

    effective_expiry = _perform_recheck(
        client=client,
        auth_file=auth_file,
        auth_digest=auth_digest,
        project=project,
        scope=scope,
        caller_chain=caller_chain,
        page_limit=page_limit,
        allow_local=allow_local,
        fetched_summaries=fetched_summaries,
        fetched_reviews=fetched_reviews,
        store_complete=store_complete,
        store_reasons=store_reasons,
        expiry=min(expiry_candidates),
        current_utc=current_utc,
        after_network_hook=after_network_recheck_hook,
    )

    exported_cases.sort(
        key=lambda c: (
            c["timeline"]["recorded_at"],
            c["timeline"]["commit_order"],
            c["case_id"],
        )
    )

    commit_now = current_utc()
    if effective_expiry <= commit_now:
        raise ExportProtocolError("effective export expiry elapsed before commit")

    for case in exported_cases:
        if parse_utc(case["timeline"]["recorded_at"]) > commit_now:
            raise ExportProtocolError("service record timestamp lies ahead of local export clock")
        rev_ts = case["outcomes"]["latest_review_recorded_at"]
        if rev_ts is not None and parse_utc(rev_ts) > commit_now:
            raise ExportProtocolError("service review timestamp lies ahead of local export clock")

    bundle = {
        "format": FORMAT_NAME,
        "version": FORMAT_VERSION,
        "export_metadata": {
            "exported_at": format_utc(commit_now),
            "expires_at": format_utc(effective_expiry),
            "export_policy_digest": pseudo.policy_digest(auth_digest),
            "identity_namespace": pseudo.namespace_id(),
            "synthetic": bool(synthetic),
            "case_count": len(exported_cases),
            "projects": [pseudo.project_id()],
            "store_complete": store_complete,
            "store_incomplete_reasons": store_reasons,
        },
        "cases": exported_cases,
    }
    verify_export_privacy(
        bundle,
        forbidden_substrings=tuple(sorted(raw_secrets)),
    )

    def commit_recheck() -> None:
        latest_exp = _perform_recheck(
            client=client,
            auth_file=auth_file,
            auth_digest=auth_digest,
            project=project,
            scope=scope,
            caller_chain=caller_chain,
            page_limit=page_limit,
            allow_local=allow_local,
            fetched_summaries=fetched_summaries,
            fetched_reviews=fetched_reviews,
            store_complete=store_complete,
            store_reasons=store_reasons,
            expiry=effective_expiry,
            current_utc=current_utc,
            after_network_hook=after_network_recheck_hook,
        )
        if latest_exp < effective_expiry:
            raise ExportProtocolError("case expiry shortened before atomic commit; retry export")

    return bundle, commit_recheck


def export_cases(
    *,
    base_url: str,
    auth_file: Path,
    token: str,
    salt: bytes,
    page_limit: int = 50,
    allow_local: bool = False,
    synthetic: bool = False,
    now_fn=None,
    recheck_hook=None,
    after_network_recheck_hook=None,
) -> dict:
    """Export privacy-scoped replay cases from one authorized Exograph service."""
    bundle, _ = _prepare_export(
        base_url=base_url,
        auth_file=auth_file,
        token=token,
        salt=salt,
        page_limit=page_limit,
        allow_local=allow_local,
        synthetic=synthetic,
        now_fn=now_fn,
        recheck_hook=recheck_hook,
        after_network_recheck_hook=after_network_recheck_hook,
    )
    return bundle


def write_private_json(
    path: Path,
    payload: dict,
    *,
    commit_deadline: datetime | None = None,
    now_fn=None,
    before_replace=None,
) -> None:
    """Atomically write an owner-only (0600) JSON file, rechecking immediately before os.replace."""
    if path.exists() and path.is_symlink():
        raise ExportError("refusing to overwrite symlink output path")
    parent = path.parent
    parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=".replay-export-", dir=str(parent))
    tmp_path = Path(tmp_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if before_replace is not None:
            before_replace()
        if commit_deadline is not None:
            now_dt = (now_fn() if now_fn is not None else datetime.now(timezone.utc)).astimezone(timezone.utc)
            if commit_deadline <= now_dt:
                raise ExportProtocolError("effective export expiry elapsed before atomic file commit")
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise


def export_to_file(
    *,
    out_path: Path,
    base_url: str,
    auth_file: Path,
    token: str,
    salt: bytes,
    page_limit: int = 50,
    allow_local: bool = False,
    synthetic: bool = False,
    now_fn=None,
    recheck_hook=None,
    write_stage_hook=None,
    after_network_recheck_hook=None,
) -> dict:
    """Export cases and commit atomically only after a final pre-replace auth/scope/review/expiry check."""
    bundle, commit_recheck = _prepare_export(
        base_url=base_url,
        auth_file=auth_file,
        token=token,
        salt=salt,
        page_limit=page_limit,
        allow_local=allow_local,
        synthetic=synthetic,
        now_fn=now_fn,
        recheck_hook=recheck_hook,
        after_network_recheck_hook=after_network_recheck_hook,
    )
    deadline = parse_utc(bundle["export_metadata"]["expires_at"])

    def pre_replace() -> None:
        if write_stage_hook is not None:
            write_stage_hook()
        commit_recheck()

    write_private_json(
        out_path,
        bundle,
        commit_deadline=deadline,
        now_fn=now_fn,
        before_replace=pre_replace,
    )
    return bundle


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="Authorized Exograph HTTP origin, e.g. http://127.0.0.1:8080")
    parser.add_argument(
        "--auth-file",
        type=Path,
        required=True,
        help="Explicit local export authorization JSON file (operator-attested opt-in)",
    )
    parser.add_argument("--token-file", type=Path, help="Private 0600 file containing the bearer token")
    parser.add_argument("--token-env", help="Environment variable containing the bearer token (default: EXOGRAPH_TOKEN)")
    parser.add_argument(
        "--salt-file",
        type=Path,
        help="Private 0600 study salt file (required across bundles combined in one benchmark study)",
    )
    parser.add_argument("--page-limit", type=int, default=50, help="Cases/candidates per page (1..200)")
    parser.add_argument("--out", type=Path, help="Write the 0600 replay bundle JSON here (requires --confirm-export)")
    parser.add_argument(
        "--confirm-export",
        action="store_true",
        help="Explicitly confirm writing the privacy-scoped export bundle (required with --out)",
    )
    parser.add_argument(
        "--synthetic",
        action="store_true",
        help="Persist synthetic fixture provenance inside export_metadata",
    )
    parser.add_argument(
        "--allow-local",
        action="store_true",
        help="Allow local identity_trust instead of hosted credential (for local testing only)",
    )
    args = parser.parse_args(argv)

    if args.out is not None and not args.confirm_export:
        print(
            "FAIL export refused: --out requires explicit --confirm-export confirmation",
            file=sys.stderr,
        )
        return 2

    try:
        token = load_token(args.token_file, args.token_env)
        salt = load_salt(args.salt_file)
        if args.out is not None:
            bundle = export_to_file(
                out_path=args.out,
                base_url=args.url,
                auth_file=args.auth_file,
                token=token,
                salt=salt,
                page_limit=args.page_limit,
                allow_local=args.allow_local,
                synthetic=args.synthetic,
            )
            meta = bundle["export_metadata"]
            print(
                f"EXPORTED {meta['case_count']} cases (expires_at={meta['expires_at']}, "
                f"namespace={meta['identity_namespace']}, store_complete={meta['store_complete']})"
            )
        else:
            bundle = export_cases(
                base_url=args.url,
                auth_file=args.auth_file,
                token=token,
                salt=salt,
                page_limit=args.page_limit,
                allow_local=args.allow_local,
                synthetic=args.synthetic,
            )
            meta = bundle["export_metadata"]
            print(
                f"PREVIEW ONLY (nothing written; pass --out FILE --confirm-export to write): "
                f"{meta['case_count']} cases, expires_at={meta['expires_at']}, "
                f"namespace={meta['identity_namespace']}, store_complete={meta['store_complete']}"
            )
        return 0
    except ExportError as exc:
        print(f"FAIL {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
