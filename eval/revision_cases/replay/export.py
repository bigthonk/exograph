#!/usr/bin/env python3
"""Local, explicitly invoked, privacy-scoped replay exporter for Exograph revision cases.

Consumes only authorized HTTP service operations (/api/session, /api/cases,
/api/cases/reviews). Requires an explicit administrator export authorization
file, live credentialed scope verification, and explicit export confirmation
before writing any file.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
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
HEX64 = re.compile(r"^[0-9a-f]{64}$")
CHECKSUM_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
ALLOWED_EDGE_KINDS = frozenset({"mentions", "src", "served"})
ALLOWED_VERDICTS = frozenset({"revise", "retain", "uncertain"})
ALLOWED_PROVENANCE = frozenset({"human", "agent_reported", "independently_verified"})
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


def parse_json_unique(raw: bytes | str) -> object:
    """Parse JSON while rejecting duplicate object keys."""

    def unique(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(f"duplicate key: {key!r}")
            obj[key] = value
        return obj

    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    return json.loads(raw, object_pairs_hook=unique)


def parse_utc(text: str) -> datetime:
    if not isinstance(text, str) or not RFC3339_UTC.fullmatch(text):
        raise ValueError(f"invalid RFC3339 UTC timestamp: {text!r}")
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def format_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_regular_file(path: Path, max_bytes: int, label: str) -> bytes:
    """Read a regular non-symlink file with a strict byte bound."""
    try:
        st = os.lstat(path)
    except OSError as exc:
        raise ExportAuthorizationError(f"{label} unreadable: {exc.strerror or exc}") from None
    if not stat.S_ISREG(st.st_mode):
        raise ExportAuthorizationError(f"{label} must be a regular file (not a symlink or directory)")
    if st.st_size > max_bytes:
        raise ExportAuthorizationError(f"{label} exceeds {max_bytes} bytes")
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as exc:
        raise ExportAuthorizationError(f"{label} cannot be opened: {exc.strerror or exc}") from None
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
    """Load and validate an explicit export authorization document."""
    raw = read_regular_file(path, AUTH_MAX_BYTES, "export authorization file")
    digest = "sha256:" + hashlib.sha256(raw).hexdigest()
    try:
        doc = parse_json_unique(raw)
    except (UnicodeError, ValueError) as exc:
        raise ExportAuthorizationError(f"invalid export authorization JSON: {exc}") from None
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
    except ValueError as exc:
        raise ExportAuthorizationError(str(exc)) from None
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
        raise ExportAuthorizationError(f"salt file unreadable: {exc.strerror or exc}") from None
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
            raise ExportAuthorizationError(f"token file unreadable: {exc.strerror or exc}") from None
        if not stat.S_ISREG(st.st_mode):
            raise ExportAuthorizationError("token file must be a regular file")
        if st.st_mode & 0o077 != 0:
            raise ExportAuthorizationError("token file must not be accessible to group or others (use 0600)")
        token = read_regular_file(token_file, 4096, "token file").decode("utf-8").strip()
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
        except OSError as exc:
            raise ExportProtocolError(f"service request failed: {exc}") from None
        finally:
            conn.close()
        try:
            body = parse_json_unique(raw)
        except (UnicodeError, ValueError) as exc:
            raise ExportProtocolError(f"service returned non-JSON response ({resp.status}): {exc}") from None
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

    def project_id(self) -> str:
        return self._tag("proj", self._project)

    def scope_id(self) -> str:
        return self._tag("scope", self._project, self._scope)

    def source_lineage_id(self, note_path: str) -> str:
        return self._tag("src", self._project, self._scope, note_path)

    def content_lineage_id(self, note_checksum: str) -> str:
        """Project-independent content lineage under the shared study salt."""
        return self._tag("csrc", note_checksum)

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
        code = body.get("error", {}).get("code") if isinstance(body, dict) else None
        raise ExportProtocolError(f"{context}: expired ({code or 'HTTP 410'})")
    if status != 200 or not isinstance(body, dict):
        code = body.get("error", {}).get("code") if isinstance(body, dict) else None
        raise ExportProtocolError(f"{context}: unexpected HTTP {status} ({code or 'error'})")
    return body


def _validate_in_scope_revision(
    rev: object, scope: str, label: str, *, require_kind: str | None = None
) -> dict:
    """Validate that an individual service revision belongs strictly to the authorized scope."""
    if not isinstance(rev, dict):
        raise ExportProtocolError(f"{label}: expected revision object")
    kind = rev.get("kind")
    if kind not in ALLOWED_NODE_KINDS or (require_kind is not None and kind != require_kind):
        raise ExportProtocolError(f"{label}: invalid revision kind {kind!r}")
    if rev.get("vault") != scope:
        raise ExportAuthorizationError(
            f"{label}: out-of-scope vault reference rejected before export"
        )
    handle = rev.get("handle")
    note = rev.get("note")
    checksum = rev.get("checksum")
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
        line_no = rev.get("line")
        line_id = rev.get("line_id")
        if type(line_no) is not int or line_no < 1 or (line_id is not None and not isinstance(line_id, str)):
            raise ExportProtocolError(f"{label}: malformed line revision metadata")
    return rev


def verify_live_session(
    client: ServiceClient,
    auth_doc: dict,
    *,
    allow_local: bool = False,
) -> str:
    """Verify authenticated caller identity, trust, export grant, and current vault read scope."""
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
        if page.get("version") != 1:
            raise ExportProtocolError("unsupported cases API version")
        if (
            page.get("project") != project
            or page.get("scope") != scope
            or page.get("reader") != caller_chain
        ):
            raise ExportAuthorizationError("service case list scope or reader mismatch")
        if page.get("complete") is not True:
            store_complete = False
        raw_reasons = page.get("incomplete_reasons")
        if raw_reasons is not None:
            if not isinstance(raw_reasons, list):
                raise ExportProtocolError("malformed store incomplete_reasons")
            for reason in raw_reasons:
                if reason not in ALLOWED_STORE_INCOMPLETE_REASONS:
                    raise ExportProtocolError(f"unsupported store incomplete reason: {reason!r}")
                reasons.add(reason)
        page_cases = page.get("cases")
        if not isinstance(page_cases, list):
            raise ExportProtocolError("malformed cases array")
        for item in page_cases:
            ev = item.get("event") if isinstance(item, dict) else None
            if not isinstance(ev, str) or not HEX64.fullmatch(ev) or ev in seen_events:
                raise ExportProtocolError("invalid or duplicate event ID in case list")
            seen_events.add(ev)
            cases.append(item)
        more = page.get("more")
        if more is False:
            if "cursor" in page:
                raise ExportProtocolError("terminal list page unexpectedly included a cursor")
            if store_complete and reasons:
                raise ExportProtocolError("complete case list carried incomplete_reasons")
            if not store_complete and not reasons:
                raise ExportProtocolError("incomplete case list missing incomplete_reasons")
            return cases, store_complete, sorted(reasons)
        if more is not True:
            raise ExportProtocolError("invalid 'more' flag in case list")
        nxt = page.get("cursor")
        if not isinstance(nxt, str) or not nxt or nxt in seen_cursors:
            raise ExportProtocolError("invalid or repeated pagination cursor in case list")
        seen_cursors.add(nxt)
        cursor = nxt
    raise ExportProtocolError("case list exceeded maximum page count")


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

    for _ in range(MAX_PAGES):
        params = {"event": event_id, "limit": str(limit)}
        if cursor is not None:
            params["cursor"] = cursor
        status, body = client.get_json("/api/cases", params)
        page = _check_status_or_raise(status, body, "GET /api/cases?event=...")
        if page.get("version") != 1:
            raise ExportProtocolError("unsupported case detail version")
        case_meta = page.get("case")
        before = page.get("before")
        correction = page.get("correction")
        if not (isinstance(case_meta, dict) and isinstance(before, dict) and isinstance(correction, dict)):
            raise ExportProtocolError("malformed case detail envelope")
        if (
            case_meta.get("project") != project
            or case_meta.get("scope") != scope
            or case_meta.get("event") != event_id
            or case_meta.get("reader") != caller_chain
        ):
            raise ExportAuthorizationError("case detail scope, event, or reader mismatch")
        page_meta = {"case": case_meta, "before": before, "correction": correction}
        if first_meta is None:
            first_meta = page_meta
        elif page_meta != first_meta:
            raise ExportProtocolError("inconsistent case boundary metadata across pages")
        raw_reasons = page.get("incomplete_reasons")
        if raw_reasons is not None:
            if not isinstance(raw_reasons, list):
                raise ExportProtocolError("malformed detail incomplete_reasons")
            for reason in raw_reasons:
                if reason not in ALLOWED_DETAIL_INCOMPLETE_REASONS:
                    raise ExportProtocolError(f"unsupported detail incomplete reason: {reason!r}")
                reasons.add(reason)
        page_items = page.get("items")
        if not isinstance(page_items, list):
            raise ExportProtocolError("malformed case detail items")
        items.extend(page_items)
        more = page.get("more")
        if more is False:
            if "cursor" in page:
                raise ExportProtocolError("terminal detail page unexpectedly included a cursor")
            page_status = page.get("status")
            if page_status not in ("complete", "incomplete"):
                raise ExportProtocolError(f"invalid terminal detail page status: {page_status!r}")
            if page_status == "complete" and (reasons or before.get("complete") is not True):
                raise ExportProtocolError("complete detail page carried incomplete_reasons or incomplete capture")
            if page_status == "incomplete" and not reasons:
                raise ExportProtocolError("incomplete detail page missing incomplete_reasons")
            return first_meta, items, page_status, sorted(reasons)
        if more is not True:
            raise ExportProtocolError("invalid 'more' flag in case detail")
        nxt = page.get("cursor")
        if not isinstance(nxt, str) or not nxt or nxt in seen_cursors:
            raise ExportProtocolError("invalid or repeated pagination cursor in case detail")
        seen_cursors.add(nxt)
        cursor = nxt
    raise ExportProtocolError("case detail exceeded maximum page count")


def _fetch_reviews(client: ServiceClient, event_id: str) -> list[dict]:
    status, body = client.get_json("/api/cases/reviews", {"event": event_id})
    doc = _check_status_or_raise(status, body, "GET /api/cases/reviews")
    if doc.get("event") != event_id or not isinstance(doc.get("reviews"), list):
        raise ExportProtocolError("malformed review history response")
    return doc["reviews"]


def _sanitize_outcomes(
    pseudo: Pseudonymizer,
    scope: str,
    event_id: str,
    candidates: list[dict],
    raw_reviews: list[dict],
    correction_handle: str,
    case_complete: bool,
    page_status: str,
) -> dict:
    """Summarize review history into privacy-scoped per-candidate outcomes and coverage.

    Enforces exact scope, event, and same-candidate independent verification checks.
    Missing, uncertain, disputed, and single-reviewer unverified cases are all
    preserved explicitly. Missing reviews are NEVER turned into negatives.
    """
    handle_to_cand = {
        item["candidate"]["revision"]["handle"]: pseudo.candidate_id(item["candidate"]["revision"]["handle"])
        for item in candidates
    }
    by_cand_all: dict[str, list[dict]] = {cid: [] for cid in handle_to_cand.values()}
    latest_review_ts: str | None = None

    for rec in raw_reviews:
        if not isinstance(rec, dict):
            raise ExportProtocolError("malformed review record from service")
        if rec.get("event") != event_id:
            raise ExportAuthorizationError("review record event does not match requested case event")
        cand_handle = rec.get("candidate")
        if cand_handle not in handle_to_cand:
            raise ExportProtocolError("review references unknown candidate handle")
        verdict = rec.get("verdict")
        prov = rec.get("provenance")
        trust = rec.get("identity_trust")
        reviewer = rec.get("reviewer")
        rec_id = rec.get("id")
        recorded_at = rec.get("recorded_at")
        evidence = _validate_in_scope_revision(rec.get("evidence"), scope, "review.evidence")
        if (
            verdict not in ALLOWED_VERDICTS
            or prov not in ALLOWED_PROVENANCE
            or trust not in ALLOWED_TRUST
            or not isinstance(reviewer, str)
            or not reviewer
            or not isinstance(rec_id, str)
            or not HEX64.fullmatch(rec_id)
        ):
            raise ExportProtocolError("malformed review record from service")
        parse_utc(recorded_at)
        if latest_review_ts is None or parse_utc(recorded_at) > parse_utc(latest_review_ts):
            latest_review_ts = recorded_at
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
        "unverified_single_reviewer_candidates": 0,
    }

    for cid in sorted(by_cand_all):
        recs = by_cand_all[cid]
        # For each (reviewer, identity_trust), the last record in commit order is current.
        latest_by_actor: dict[tuple[str, str], list[dict]] = {}
        for rec in recs:
            actor_key = (rec["reviewer"], rec["identity_trust"])
            latest_by_actor.setdefault(actor_key, []).append(rec)

        # Build same-candidate current-review lookup to validate `verifies` strictly.
        current_by_id: dict[str, dict] = {
            chain_recs[-1]["id"]: chain_recs[-1] for chain_recs in latest_by_actor.values()
        }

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
            verifies_id = latest.get("verifies")
            if latest["provenance"] == "independently_verified":
                if not isinstance(verifies_id, str) or verifies_id not in current_by_id:
                    raise ExportProtocolError(
                        "independently_verified review must reference a current same-candidate review"
                    )
                target = current_by_id[verifies_id]
                if (
                    latest["identity_trust"] != "credential"
                    or target["identity_trust"] != "credential"
                    or target["reviewer"] == latest["reviewer"]
                    or target["verdict"] != latest["verdict"]
                    or target["evidence"] != latest["evidence"]
                    or parse_utc(target["recorded_at"]) > parse_utc(latest["recorded_at"])
                ):
                    raise ExportProtocolError("invalid same-candidate independent verification proof")
                entry["verifies_reviewer_id"] = pseudo.reviewer_id(
                    target["reviewer"], target["identity_trust"]
                )
            elif verifies_id is not None:
                raise ExportProtocolError("non-verified review unexpectedly included 'verifies'")
            current_entries.append(entry)
        current_entries.sort(key=lambda e: (e["recorded_at"], e["reviewer_id"]))

        distinct_verdicts = {e["verdict"] for e in current_entries}
        has_verified = any(e["provenance"] == "independently_verified" for e in current_entries)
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
                counts["unverified_single_reviewer_candidates"] += 1

        cand_outcomes[cid] = {
            "status": status,
            "current_verdicts": current_entries,
            "history_length": len(recs),
            "has_dispute": has_dispute,
            "has_independent_verification": has_verified,
            "verified_verdict": verified_verdict,
        }

    any_truncated = any(bool(item.get("paths_truncated")) for item in candidates)
    exhaustive = (
        case_complete
        and page_status == "complete"
        and not any_truncated
        and counts["total_candidates"] > 0
        and counts["missing_candidates"] == 0
        and counts["uncertain_candidates"] == 0
        and counts["disputed_candidates"] == 0
        and counts["unverified_single_reviewer_candidates"] == 0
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
) -> tuple[dict, datetime, set[str]]:
    case_meta = meta["case"]
    before = meta["before"]
    correction = meta["correction"]
    event_id = case_meta["event"]
    prior = _validate_in_scope_revision(before.get("prior"), scope, "before.prior", require_kind="line")
    corr_rev = _validate_in_scope_revision(
        correction.get("revision"), scope, "correction.revision", require_kind="line"
    )

    expires_dt = parse_utc(case_meta["expires_at"])
    parse_utc(correction["recorded_at"])

    raw_secrets: set[str] = {
        event_id,
        prior["note"],
        prior["checksum"],
        prior["handle"],
        corr_rev["note"],
        corr_rev["checksum"],
        corr_rev["handle"],
    }
    if prior.get("line_id"):
        raw_secrets.add(prior["line_id"])
    if corr_rev.get("line_id"):
        raw_secrets.add(corr_rev["line_id"])

    sanitized_candidates = []
    seen_cands: set[str] = set()
    any_paths_truncated = False

    for item in items:
        cand = item["candidate"]
        rev = _validate_in_scope_revision(cand.get("revision"), scope, "candidate.revision", require_kind="line")
        handle = rev["handle"]
        raw_secrets.update((rev["note"], rev["checksum"], handle))
        if rev.get("line_id"):
            raw_secrets.add(rev["line_id"])
        cid = pseudo.candidate_id(handle)
        if cid in seen_cands:
            raise ExportProtocolError("duplicate candidate handle in case detail")
        seen_cands.add(cid)
        if bool(item["paths_truncated"]):
            any_paths_truncated = True

        sanitized_paths = []
        for path in item["paths"]:
            sanitized_hops = []
            for hop in path:
                edge_kind = hop["kind"]
                if edge_kind not in ALLOWED_EDGE_KINDS:
                    raise ExportProtocolError(f"unsupported pre-correction edge kind: {edge_kind!r}")
                src_rev = _validate_in_scope_revision(hop.get("from"), scope, "hop.from", require_kind="line")
                dst_rev = _validate_in_scope_revision(hop.get("to"), scope, "hop.to")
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
                        "from_kind": src_rev["kind"],
                        "edge_kind": edge_kind,
                        "to_id": pseudo.node_id(dst_rev["handle"]),
                        "to_doc_id": pseudo.doc_id(dst_rev["note"]),
                        "to_doc_rev_id": pseudo.doc_rev_id(dst_rev["note"], dst_rev["checksum"]),
                        "to_kind": dst_rev["kind"],
                    }
                )
            sanitized_paths.append(sanitized_hops)

        sanitized_candidates.append(
            {
                "candidate_id": cid,
                "node_id": pseudo.node_id(handle),
                "doc_id": pseudo.doc_id(rev["note"]),
                "doc_rev_id": pseudo.doc_rev_id(rev["note"], rev["checksum"]),
                "reason": cand["reason"],
                "observed": cand["observed"],
                "valid": list(cand["valid"]),
                "paths": sanitized_paths,
            }
        )

    sanitized_candidates.sort(key=lambda c: c["candidate_id"])

    for rec in raw_reviews:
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
        items,
        raw_reviews,
        corr_rev["handle"],
        bool(before["complete"]),
        page_status,
    )

    exported_case = {
        "case_id": pseudo.case_id(event_id),
        "project_id": pseudo.project_id(),
        "scope_id": pseudo.scope_id(),
        "source_lineage_id": pseudo.source_lineage_id(prior["note"]),
        "content_lineage_id": pseudo.content_lineage_id(prior["checksum"]),
        "timeline": {
            "recorded_at": correction["recorded_at"],
            "commit_order": correction["commit"],
            "before_through": before["through"],
            "correction_observed": correction["observed"],
            "correction_valid": list(correction["valid"]),
        },
        "delivery": {
            "before_complete": bool(before["complete"]),
            "page_status": page_status,
            "incomplete_reasons": list(incomplete_reasons),
            "any_paths_truncated": any_paths_truncated,
        },
        "pre_correction": {
            "prior_node": {
                "node_id": pseudo.node_id(prior["handle"]),
                "doc_id": pseudo.doc_id(prior["note"]),
                "doc_rev_id": pseudo.doc_rev_id(prior["note"], prior["checksum"]),
                "kind": prior["kind"],
            },
            "candidates": sanitized_candidates,
        },
        "outcomes": outcomes,
    }
    return exported_case, expires_dt, raw_secrets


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
) -> dict:
    """Export privacy-scoped replay cases from one authorized Exograph service."""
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
        raw_reviews = _fetch_reviews(client, event_id)
        exported_case, case_exp, case_secrets = _sanitize_case(
            pseudo, scope, meta, items, page_status, detail_reasons, raw_reviews
        )
        exported_cases.append(exported_case)
        raw_secrets.update(case_secrets)
        expiry_candidates.append(case_exp)

    if recheck_hook is not None:
        recheck_hook()

    # Recheck export authorization, live session scope, and service case access
    # AFTER fetching all pages and reviews, before returning or writing anything.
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
    status, body = client.get_json("/api/cases", {"limit": "1"})
    probe_page = _check_status_or_raise(status, body, "final scope recheck GET /api/cases")
    if (
        probe_page.get("project") != project
        or probe_page.get("scope") != scope
        or probe_page.get("reader") != caller_chain
    ):
        raise ExportAuthorizationError("service scope changed during export; aborting")

    effective_expiry = min(expiry_candidates)
    exported_cases.sort(
        key=lambda c: (
            c["timeline"]["recorded_at"],
            c["timeline"]["commit_order"],
            c["case_id"],
        )
    )

    bundle = {
        "format": FORMAT_NAME,
        "version": FORMAT_VERSION,
        "export_metadata": {
            "exported_at": format_utc(start_now),
            "expires_at": format_utc(effective_expiry),
            "export_policy_digest": auth_digest,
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

    # Check current time again immediately before committing output so network or
    # validation latency cannot emit an already-expired bundle.
    commit_now = current_utc()
    if effective_expiry <= commit_now or parse_utc(rechecked_doc["expires_at"]) <= commit_now:
        raise ExportProtocolError("effective export expiry elapsed before commit")

    return bundle


def write_private_json(path: Path, payload: dict) -> None:
    """Atomically write an owner-only (0600) JSON file, refusing symlinks."""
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
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="Authorized Exograph HTTP origin, e.g. http://127.0.0.1:8080")
    parser.add_argument("--auth-file", type=Path, required=True, help="Explicit export authorization JSON file")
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
        bundle = export_cases(
            base_url=args.url,
            auth_file=args.auth_file,
            token=token,
            salt=salt,
            page_limit=args.page_limit,
            allow_local=args.allow_local,
            synthetic=args.synthetic,
        )
        if args.out is not None:
            write_private_json(args.out, bundle)
            meta = bundle["export_metadata"]
            print(
                f"EXPORTED {meta['case_count']} cases (expires_at={meta['expires_at']}, "
                f"namespace={meta['identity_namespace']}, store_complete={meta['store_complete']})"
            )
        else:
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
