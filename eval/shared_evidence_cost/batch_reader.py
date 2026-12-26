"""Importable request-local batch reader for Exograph decision checks.

Deduplicates identical visible MCP `read` calls strictly within a compatible
snapshot for a single request/batch. There is no global, module-level, class,
or cross-session cache.

Snapshot compatibility depends on four axes:
  - identity: verified caller chain, readable/writable vaults, identity_trust
  - scope: caller-requested vault, kind, and repository restrictions
  - effective_date: ISO YYYY-MM-DD date used for temporal evaluation / as_of
  - revision: live server status state (vault counts + repo heads) and optional
    explicit caller revision token

Any change on any axis clears the request-local cache before reuse. Failed,
non-visible (`not_found`, `refused`, `ambiguous`, out-of-scope), `truncated`,
or `cut` responses are never cached.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import date
import hashlib
import json
from pathlib import Path
import re
import sys
import threading
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

_EVAL_DIR = str(Path(__file__).resolve().parent.parent)
if _EVAL_DIR not in sys.path:
    sys.path.insert(0, _EVAL_DIR)
import mcp  # noqa: E402

_ISO_DAY_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_PARTIAL_DATE_RE = re.compile(r"^[0-9]{4}(?:-[0-9]{2}){0,2}$")
_LINE_ID_RE = re.compile(r"^[0-9a-f]{12}$")
_CHECKSUM_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_VALID_KINDS = frozenset(("notes", "code"))
_VALID_VERBOSITY = frozenset(("concise", "detailed"))
_VALID_VERIFY_MODES = frozenset(("snapshot", "status"))
_PROVENANCE_RANK = {"stated": 3, "inferred": 2, "hunch": 1, None: 0}
_CONFIDENCE_BY_RANK = {3: "high", 2: "medium", 1: "low", 0: "low"}
_UNSET = object()


def _compact_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _utf8_json_bytes(value: Any) -> int:
    return len(_compact_json(value).encode("utf-8"))


def _sha256_text(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _parse_iso_day(value: str) -> date:
    if not isinstance(value, str) or not _ISO_DAY_RE.fullmatch(value):
        raise ValueError(f"effective_date must be YYYY-MM-DD, got {value!r}")
    return date.fromisoformat(value)


def _parse_note_date(value: str) -> date:
    """Parse contract §4.2 full or partial note date (YYYY, YYYY-MM, YYYY-MM-DD)."""
    if not isinstance(value, str) or not _PARTIAL_DATE_RE.fullmatch(value):
        raise ValueError(f"invalid note date: {value!r}")
    parts = value.count("-")
    return date.fromisoformat(value + "-01" * (2 - parts))


def _validate_vault(vault: str) -> str:
    if not isinstance(vault, str) or not mcp.VAULT.fullmatch(vault):
        raise ValueError(f"invalid vault id: {vault!r}")
    return vault


def _validate_note_path(note: str) -> str:
    if (
        not isinstance(note, str)
        or not note
        or "\\" in note
        or "\0" in note
        or note.startswith("/")
        or not note.endswith(".md")
    ):
        raise ValueError(f"invalid note path: {note!r}")
    segments = note.split("/")
    if any(seg in ("", ".", "..") for seg in segments):
        raise ValueError(f"invalid note path segments: {note!r}")
    if any(seg.startswith(".") for seg in segments[:-1]):
        raise ValueError(f"hidden folder not allowed in note path: {note!r}")
    return note


def _has_cut(value: Any) -> bool:
    """Return True if any nested dict carries the contract's `cut: true` flag."""
    if isinstance(value, dict):
        if value.get("cut") is True:
            return True
        return any(_has_cut(v) for v in value.values())
    if isinstance(value, list):
        return any(_has_cut(item) for item in value)
    return False


class _Tee:
    """Mirror stdout while retaining the last raw JSON-RPC line."""

    def __init__(self, stream: Any) -> None:
        self.stream = stream
        self.last = b""

    def readline(self) -> bytes:
        self.last = self.stream.readline()
        return self.last

    def close(self) -> None:
        self.stream.close()


@dataclass(frozen=True)
class SessionMetrics:
    """Measured MCP call counts and UTF-8 byte volumes for a session slice."""

    calls_total: int
    calls_by_tool: Dict[str, int]
    argument_bytes: int
    returned_bytes: int
    total_payload_bytes: int
    tools_list_bytes: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "calls_total": self.calls_total,
            "calls_by_tool": dict(sorted(self.calls_by_tool.items())),
            "argument_bytes": self.argument_bytes,
            "returned_bytes": self.returned_bytes,
            "total_payload_bytes": self.total_payload_bytes,
            "tools_list_bytes": self.tools_list_bytes,
        }


class InstrumentedMcpSession:
    """One live portable `exograph serve` MCP stdio session with exact metering.

    Measures:
      - calls per tool (`status`, `read`, `note_append`, etc.)
      - compact UTF-8 argument bytes sent on `tools/call`
      - UTF-8 bytes of the text payload returned by `tools/call`
      - optional `tools/list` schema bytes and contract validation
    """

    def __init__(
        self,
        binary: str | Path,
        root: str | Path,
        caller: Sequence[str],
        *,
        check_shapes: bool = True,
        verify_tools: bool = False,
        timeout_seconds: float = 120.0,
        client_name: str = "shared-evidence-cost",
        client_version: str = "1",
    ) -> None:
        self.binary = str(binary)
        self.root = str(root)
        self.caller = list(caller)
        self.check_shapes = check_shapes
        self.verify_tools = verify_tools
        self.timeout_seconds = timeout_seconds
        self.client_name = client_name
        self.client_version = client_version

        self.server: Optional[mcp.Server] = None
        self._wire: Optional[_Tee] = None
        self._timer: Optional[threading.Timer] = None
        self.tools_list_bytes = 0
        self.call_log: List[Dict[str, Any]] = []

    def __enter__(self) -> "InstrumentedMcpSession":
        self.server = mcp.Server(
            self.binary,
            self.root,
            self.caller,
            check_shapes=self.check_shapes,
        )
        self._wire = _Tee(self.server.proc.stdout)
        self.server.proc.stdout = self._wire
        if self.timeout_seconds > 0:
            self._timer = threading.Timer(self.timeout_seconds, self.server.proc.kill)
            self._timer.start()
        try:
            self.server.handshake(self.client_name, self.client_version)
            if self.verify_tools:
                listed = self.server.tools()
                problems = mcp.tools_problems(listed)
                if len(listed) != len(mcp.TOOLS):
                    problems.append(
                        f"tools/list has {len(listed)} tools, expected {len(mcp.TOOLS)}"
                    )
                if problems:
                    raise RuntimeError("; ".join(problems))
                self.tools_list_bytes = _utf8_json_bytes(listed)
        except BaseException:
            self.close()
            raise
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        code = self.close()
        if exc_type is not None:
            return
        if code != 0:
            raise RuntimeError(f"exograph serve exited with status {code}")
        if self.server is not None and self.server.violations:
            raise RuntimeError(
                f"MCP contract violations: {self.server.violations}"
            )

    def close(self) -> Optional[int]:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if self.server is None:
            return None
        code = self.server.close()
        if self._wire is not None:
            try:
                self._wire.close()
            except OSError:
                pass
        return code

    def call(self, tool: str, args: Dict[str, Any]) -> Tuple[bool, Dict[str, Any], float]:
        if self.server is None or self._wire is None:
            raise RuntimeError("session is not open")
        ok, body, elapsed = self.server.call(tool, args)
        frame = json.loads(self._wire.last)
        text = frame["result"]["content"][0]["text"]
        arg_bytes = _utf8_json_bytes(args)
        ret_bytes = len(text.encode("utf-8"))
        self.call_log.append(
            {
                "tool": tool,
                "ok": ok,
                "argument_bytes": arg_bytes,
                "returned_bytes": ret_bytes,
                "seconds": elapsed,
            }
        )
        return ok, body, elapsed

    def metrics(self, *, start_index: int = 0) -> SessionMetrics:
        entries = self.call_log[start_index:]
        by_tool: Dict[str, int] = {}
        arg_bytes = 0
        ret_bytes = 0
        for entry in entries:
            tool = entry["tool"]
            by_tool[tool] = by_tool.get(tool, 0) + 1
            arg_bytes += entry["argument_bytes"]
            ret_bytes += entry["returned_bytes"]
        return SessionMetrics(
            calls_total=len(entries),
            calls_by_tool=by_tool,
            argument_bytes=arg_bytes,
            returned_bytes=ret_bytes,
            total_payload_bytes=arg_bytes + ret_bytes,
            tools_list_bytes=self.tools_list_bytes if start_index == 0 else 0,
        )


@dataclass(frozen=True)
class EvidenceRef:
    """One evidence or decision reference read through Exograph's `read` tool."""

    kind: str = "note"
    vault: Optional[str] = None
    note: Optional[str] = None
    line_id: Optional[str] = None
    lines: Optional[Tuple[int, int]] = None
    max_lines: int = 400
    verbosity: str = "detailed"
    anchor: Optional[str] = None
    repo: Optional[str] = None
    path: Optional[str] = None
    symbol: Optional[str] = None
    ref: Optional[str] = None
    as_of: Optional[str] = None
    role: str = "evidence"

    def __post_init__(self) -> None:
        if self.kind not in ("note", "anchor", "code"):
            raise ValueError(f"unsupported ref kind: {self.kind!r}")
        if self.verbosity not in _VALID_VERBOSITY:
            raise ValueError(f"unsupported verbosity: {self.verbosity!r}")
        if type(self.max_lines) is not int or not (1 <= self.max_lines <= 2000):
            raise ValueError(f"max_lines must be 1..2000, got {self.max_lines!r}")
        if self.lines is not None:
            if (
                not isinstance(self.lines, tuple)
                or len(self.lines) != 2
                or type(self.lines[0]) is not int
                or type(self.lines[1]) is not int
                or self.lines[0] < 1
                or self.lines[1] < self.lines[0]
            ):
                raise ValueError(f"invalid lines range: {self.lines!r}")
        if self.line_id is not None and not _LINE_ID_RE.fullmatch(self.line_id):
            raise ValueError(f"invalid line_id: {self.line_id!r}")

        if self.kind == "note":
            if self.vault is not None:
                _validate_vault(self.vault)
            if self.note is None:
                raise ValueError("note ref requires `note`")
            _validate_note_path(self.note)
            if self.as_of is not None:
                raise ValueError("Exograph `read` refuses `as_of` on notes")
        elif self.kind == "anchor":
            if not isinstance(self.anchor, str) or not self.anchor.startswith("code://"):
                raise ValueError(f"invalid anchor: {self.anchor!r}")
        elif self.kind == "code":
            if not isinstance(self.repo, str) or not self.repo:
                raise ValueError("code ref requires `repo`")
            if not isinstance(self.path, str) or not self.path:
                raise ValueError("code ref requires `path`")

    def tool_args(self, *, effective_date: Optional[str] = None) -> Dict[str, Any]:
        """Build the exact MCP `read` arguments for this reference."""
        args: Dict[str, Any] = {
            "max_lines": self.max_lines,
            "verbosity": self.verbosity,
        }
        if self.kind == "note":
            if self.vault is not None:
                args["vault"] = self.vault
            args["note"] = self.note
        elif self.kind == "anchor":
            args["anchor"] = self.anchor
        else:
            args["repo"] = self.repo
            args["path"] = self.path
            if self.symbol is not None:
                args["symbol"] = self.symbol
            if self.ref is not None:
                args["ref"] = self.ref
            effective_as_of = self.as_of if self.as_of is not None else effective_date
            if effective_as_of is not None:
                args["as_of"] = effective_as_of
        if self.lines is not None:
            args["lines"] = [self.lines[0], self.lines[1]]
        return args

    def cache_key(self, *, effective_date: Optional[str] = None) -> Tuple[Any, ...]:
        """Canonical dedup key derived purely from the MCP `read` arguments.

        Note that `line_id` and `role` are intentionally excluded when reading a
        full note, so two checks reading different observation lines from the
        same visible note share one MCP `read` call.
        """
        args = self.tool_args(effective_date=effective_date)
        return tuple(
            (k, tuple(v) if isinstance(v, list) else v)
            for k, v in sorted(args.items())
        )

    def canonical_label(self) -> Dict[str, Any]:
        """Sanitized reference descriptor safe for reports and missing_refs."""
        if self.kind == "note":
            out: Dict[str, Any] = {"vault": self.vault, "note": self.note}
            if self.line_id is not None:
                out["line_id"] = self.line_id
            return out
        if self.kind == "anchor":
            return {"anchor": self.anchor}
        return {"repo": self.repo, "path": self.path, "symbol": self.symbol}


@dataclass(frozen=True)
class ScopeSpec:
    """Caller-side scope restriction within a session's authorized reach.

    A ScopeSpec can only narrow (never widen) the caller's server-enforced
    `readable_vaults`.
    """

    vaults: Optional[Tuple[str, ...]] = None
    kinds: Tuple[str, ...] = ("notes",)
    repos: Optional[Tuple[str, ...]] = None

    def __post_init__(self) -> None:
        if self.vaults is not None:
            normalized_vaults = tuple(sorted({_validate_vault(v) for v in self.vaults}))
            object.__setattr__(self, "vaults", normalized_vaults)
        normalized_kinds = tuple(sorted(set(self.kinds)))
        if not normalized_kinds or not set(normalized_kinds) <= _VALID_KINDS:
            raise ValueError(f"invalid scope kinds: {self.kinds!r}")
        object.__setattr__(self, "kinds", normalized_kinds)
        if self.repos is not None:
            if not all(isinstance(r, str) and r for r in self.repos):
                raise ValueError(f"invalid scope repos: {self.repos!r}")
            object.__setattr__(self, "repos", tuple(sorted(set(self.repos))))


@dataclass(frozen=True)
class IdentitySnapshot:
    """Caller identity and vault reach verified directly from MCP `status`."""

    chain: Tuple[str, ...]
    readable_vaults: Tuple[str, ...]
    writable_vaults: Tuple[str, ...]
    identity_trust: str

    @classmethod
    def from_status(cls, status_body: Dict[str, Any]) -> "IdentitySnapshot":
        server = status_body["server"]
        readable = server.get("vaults") or []
        writable = server.get("write_vaults") or []
        return cls(
            chain=tuple(server.get("chain") or ()),
            readable_vaults=tuple(sorted(readable)),
            writable_vaults=tuple(sorted(writable)),
            identity_trust=str(server.get("identity_trust", "")),
        )


@dataclass(frozen=True)
class RevisionSnapshot:
    """Live revision fingerprint from MCP `status` plus optional caller token."""

    vault_counts: Tuple[int, ...]
    repo_heads: Tuple[Tuple[str, str, Optional[str]], ...]
    caller_revision: Optional[str] = None

    @classmethod
    def from_status(
        cls,
        status_body: Dict[str, Any],
        *,
        caller_revision: Optional[str] = None,
    ) -> "RevisionSnapshot":
        vault = status_body["vault"]
        skipped = vault.get("skipped", {})
        counts = (
            int(vault["notes"]),
            int(vault["lines"]),
            int(vault["defects"]),
            int(vault["drifted"]),
            int(vault["rejected_authors"]),
            int(skipped.get("oversize", 0)),
            int(skipped.get("unreadable", 0)),
            int(vault.get("failed_commits", 0)),
        )
        heads = tuple(
            sorted(
                (str(r["repo"]), str(r["ref"]), r.get("indexed"))
                for r in status_body.get("repos", [])
            )
        )
        return cls(
            vault_counts=counts,
            repo_heads=heads,
            caller_revision=caller_revision,
        )


@dataclass(frozen=True)
class SnapshotContext:
    """Complete compatibility key for request-local evidence deduplication."""

    identity: IdentitySnapshot
    scope: ScopeSpec
    effective_date: Optional[str]
    revision: RevisionSnapshot

    def __post_init__(self) -> None:
        if self.effective_date is not None:
            _parse_iso_day(self.effective_date)

    def effective_vaults(self) -> frozenset[str]:
        readable = frozenset(self.identity.readable_vaults)
        if self.scope.vaults is None:
            return readable
        return readable & frozenset(self.scope.vaults)

    def diff_reasons(self, other: "SnapshotContext") -> Tuple[str, ...]:
        reasons: List[str] = []
        if self.identity != other.identity:
            reasons.append("identity")
        if self.scope != other.scope:
            reasons.append("scope")
        if self.effective_date != other.effective_date:
            reasons.append("effective_date")
        if self.revision != other.revision:
            reasons.append("revision")
        return tuple(reasons)


@dataclass(frozen=True)
class ReadOutcome:
    """Result of reading one EvidenceRef through a reader."""

    visible: bool
    from_cache: bool
    body: Optional[Dict[str, Any]]
    reason: Optional[str] = None


@dataclass
class BatchStats:
    """Request-local deduplication and invalidation telemetry."""

    requests: int = 0
    cache_hits: int = 0
    cache_misses: int = 0
    uncacheable_reads: int = 0
    out_of_scope_blocks: int = 0
    status_probes: int = 0
    invalidations_total: int = 0
    invalidations_by_reason: Dict[str, int] = field(
        default_factory=lambda: {
            "identity": 0,
            "scope": 0,
            "effective_date": 0,
            "revision": 0,
        }
    )

    def record_invalidation(self, reasons: Sequence[str]) -> None:
        self.invalidations_total += 1
        for reason in reasons:
            self.invalidations_by_reason[reason] = (
                self.invalidations_by_reason.get(reason, 0) + 1
            )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "requests": self.requests,
            "cache_hits": self.cache_hits,
            "cache_misses": self.cache_misses,
            "uncacheable_reads": self.uncacheable_reads,
            "out_of_scope_blocks": self.out_of_scope_blocks,
            "status_probes": self.status_probes,
            "invalidations_total": self.invalidations_total,
            "invalidations_by_reason": dict(self.invalidations_by_reason),
        }


def _check_scope(ref: EvidenceRef, snapshot: SnapshotContext) -> Optional[str]:
    """Enforce ScopeSpec before touching cache or MCP.

    Returns None if the reference is permitted by ScopeSpec, or "out_of_scope"
    if caller scope explicitly excludes it. Note that vaults absent from
    `identity.readable_vaults` are NOT distinguished from nonexistent vaults:
    only explicit `ScopeSpec` exclusions short-circuit here unless we are
    verifying visibility of a returned location.
    """
    if ref.kind == "note":
        if "notes" not in snapshot.scope.kinds:
            return "out_of_scope"
        if (
            ref.vault is not None
            and snapshot.scope.vaults is not None
            and ref.vault not in snapshot.scope.vaults
        ):
            return "out_of_scope"
    else:
        if "code" not in snapshot.scope.kinds:
            return "out_of_scope"
        if ref.kind == "code" and snapshot.scope.repos is not None:
            if ref.repo not in snapshot.scope.repos:
                return "out_of_scope"
        elif ref.kind == "anchor" and snapshot.scope.repos is not None:
            # code://<repo>/<path>@...
            remainder = (ref.anchor or "")[len("code://") :]
            if not any(
                remainder == r or remainder.startswith(r + "/")
                for r in snapshot.scope.repos
            ):
                return "out_of_scope"
    return None


def _validate_read_body(
    ref: EvidenceRef,
    body: Dict[str, Any],
    snapshot: SnapshotContext,
) -> Optional[str]:
    """Validate that a successful MCP `read` response is complete and visible."""
    if not isinstance(body, dict) or body.get("truncated") is not False or _has_cut(body):
        return "incomplete"
    loc = body.get("loc")
    if not isinstance(loc, dict):
        return "incomplete"
    if ref.kind == "note":
        vault = loc.get("vault")
        note = loc.get("note")
        checksum = loc.get("checksum")
        if (
            not isinstance(vault, str)
            or not isinstance(note, str)
            or not isinstance(checksum, str)
            or not _CHECKSUM_RE.fullmatch(checksum)
        ):
            return "incomplete"
        if vault not in snapshot.effective_vaults():
            return "out_of_scope"
        if ref.vault is not None:
            if vault != ref.vault or body.get("vaults") != [ref.vault]:
                return "incomplete"
        if note != ref.note:
            return "incomplete"
        if ref.lines is None and _sha256_text(body.get("text", "")) != checksum:
            return "incomplete"
    elif ref.kind == "code":
        repo = loc.get("repo")
        path = loc.get("path")
        if repo != ref.repo or path != ref.path or "text" not in body:
            return "incomplete"
        if snapshot.scope.repos is not None and repo not in snapshot.scope.repos:
            return "out_of_scope"
    elif ref.kind == "anchor":
        repo = loc.get("repo")
        if not isinstance(repo, str) or not repo or "text" not in body:
            return "incomplete"
        if snapshot.scope.repos is not None and repo not in snapshot.scope.repos:
            return "out_of_scope"
    return None


def _fetch_status(client: Any) -> Dict[str, Any]:
    ok, body, _ = client.call("status", {"verbosity": "detailed"})
    if not ok:
        raise RuntimeError(f"status failed: {body}")
    return body


class DirectEvidenceReader:
    """Uncached baseline reader: every reference issues a fresh MCP `read`.

    Enforces the exact same identity verification, ScopeSpec, and response
    completeness checks as `RequestBatchReader`, with zero deduplication.
    """

    def __init__(
        self,
        client: Any,
        *,
        scope: Optional[ScopeSpec] = None,
        effective_date: Optional[str] = None,
        revision: Optional[str] = None,
        expected_chain: Optional[Sequence[str]] = None,
    ) -> None:
        self._client = client
        self._default_scope = scope if scope is not None else ScopeSpec()
        self._scope = self._default_scope
        if effective_date is not None:
            _parse_iso_day(effective_date)
        self._effective_date = effective_date
        self._default_revision = revision
        self._caller_revision = revision
        self._expected_chain = (
            tuple(expected_chain) if expected_chain is not None else None
        )
        self._snapshot = self._probe_status()

    def _probe_status(self) -> SnapshotContext:
        status_body = _fetch_status(self._client)
        identity = IdentitySnapshot.from_status(status_body)
        if self._expected_chain is not None and identity.chain != self._expected_chain:
            raise PermissionError(
                f"identity mismatch: expected {list(self._expected_chain)}, "
                f"got {list(identity.chain)}"
            )
        revision = RevisionSnapshot.from_status(
            status_body, caller_revision=self._caller_revision
        )
        return SnapshotContext(
            identity=identity,
            scope=self._scope,
            effective_date=self._effective_date,
            revision=revision,
        )

    @property
    def snapshot(self) -> SnapshotContext:
        return self._snapshot

    @property
    def default_scope(self) -> ScopeSpec:
        return self._default_scope

    @property
    def default_revision(self) -> Optional[str]:
        return self._default_revision

    def update_context(
        self,
        *,
        scope: Any = _UNSET,
        effective_date: Any = _UNSET,
        revision: Any = _UNSET,
        probe_status: bool = False,
    ) -> Tuple[str, ...]:
        old = self._snapshot
        if scope is not _UNSET:
            self._scope = scope if scope is not None else ScopeSpec()
        if effective_date is not _UNSET:
            if effective_date is not None:
                _parse_iso_day(effective_date)
            self._effective_date = effective_date
        if revision is not _UNSET:
            self._caller_revision = revision
        if probe_status:
            self._snapshot = self._probe_status()
        else:
            self._snapshot = SnapshotContext(
                identity=old.identity,
                scope=self._scope,
                effective_date=self._effective_date,
                revision=RevisionSnapshot(
                    vault_counts=old.revision.vault_counts,
                    repo_heads=old.revision.repo_heads,
                    caller_revision=self._caller_revision,
                ),
            )
        return old.diff_reasons(self._snapshot)

    def read_ref(self, ref: EvidenceRef) -> ReadOutcome:
        scope_err = _check_scope(ref, self._snapshot)
        if scope_err is not None:
            return ReadOutcome(visible=False, from_cache=False, body=None, reason="unavailable")
        args = ref.tool_args(effective_date=self._snapshot.effective_date)
        ok, body, _ = self._client.call("read", args)
        if not ok:
            return ReadOutcome(visible=False, from_cache=False, body=None, reason="unavailable")
        err = _validate_read_body(ref, body, self._snapshot)
        if err is not None:
            return ReadOutcome(visible=False, from_cache=False, body=None, reason=err)
        return ReadOutcome(visible=True, from_cache=False, body=copy.deepcopy(body))


class RequestBatchReader:
    """Request-local batch reader deduplicating visible reads within a snapshot.

    Lifetime:
      Create one instance per decision-check request (preferably via `with
      RequestBatchReader(...) as reader:`). All cached entries live strictly on
      the instance and are discarded on invalidation or `close()`. There is no
      global or cross-session cache.

    Verification modes (`verify_revision`):
      - `"snapshot"`: captures `status` once on start and whenever
        `refresh_snapshot()`, `update_context(..., probe_status=True)`, or
        `invalidate()` is called. Lowest call count for a single request.
      - `"status"`: probes `status(verbosity="detailed")` before each decision
        check (or `begin_check()`), automatically detecting external mid-batch
        `note_append` corrections, repo head updates, or identity/team changes.
    """

    def __init__(
        self,
        client: Any,
        *,
        scope: Optional[ScopeSpec] = None,
        effective_date: Optional[str] = None,
        revision: Optional[str] = None,
        verify_revision: str = "snapshot",
        expected_chain: Optional[Sequence[str]] = None,
    ) -> None:
        if verify_revision not in _VALID_VERIFY_MODES:
            raise ValueError(
                f"verify_revision must be one of {sorted(_VALID_VERIFY_MODES)}, "
                f"got {verify_revision!r}"
            )
        if effective_date is not None:
            _parse_iso_day(effective_date)

        self._client = client
        self._default_scope = scope if scope is not None else ScopeSpec()
        self._scope = self._default_scope
        self._effective_date = effective_date
        self._default_revision = revision
        self._caller_revision = revision
        self._verify_revision = verify_revision
        self._expected_chain = (
            tuple(expected_chain) if expected_chain is not None else None
        )

        # Strictly instance-local state (never module/class/global).
        self._cache: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
        self._note_checksums: Dict[Tuple[str, str], str] = {}
        self._closed = False
        self._dirty = False
        self._dirty_reasons: Tuple[str, ...] = ()
        self.stats = BatchStats()
        self._snapshot = self._probe_status()

    def __enter__(self) -> "RequestBatchReader":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def close(self) -> None:
        """Drop all request-local cached reads and mark this reader closed."""
        self._cache.clear()
        self._note_checksums.clear()
        self._closed = True

    def _require_open(self) -> None:
        if self._closed:
            raise RuntimeError("RequestBatchReader is closed")

    def _probe_status(self) -> SnapshotContext:
        self.stats.status_probes += 1
        status_body = _fetch_status(self._client)
        identity = IdentitySnapshot.from_status(status_body)
        if self._expected_chain is not None and identity.chain != self._expected_chain:
            self._cache.clear()
            self._note_checksums.clear()
            raise PermissionError(
                f"identity mismatch: expected {list(self._expected_chain)}, "
                f"got {list(identity.chain)}"
            )
        revision = RevisionSnapshot.from_status(
            status_body, caller_revision=self._caller_revision
        )
        return SnapshotContext(
            identity=identity,
            scope=self._scope,
            effective_date=self._effective_date,
            revision=revision,
        )

    @property
    def snapshot(self) -> SnapshotContext:
        self._require_open()
        return self._snapshot

    @property
    def default_scope(self) -> ScopeSpec:
        return self._default_scope

    @property
    def default_revision(self) -> Optional[str]:
        return self._default_revision

    @property
    def verify_revision(self) -> str:
        return self._verify_revision

    @property
    def cached_count(self) -> int:
        return len(self._cache)

    def invalidate(self, reason: str = "revision") -> None:
        """Immediately clear the request-local cache and require a fresh snapshot."""
        self._require_open()
        self._cache.clear()
        self._note_checksums.clear()
        self._dirty = True
        self._dirty_reasons = tuple(sorted(set(self._dirty_reasons) | {reason}))
        self.stats.record_invalidation((reason,))

    def update_context(
        self,
        *,
        scope: Any = _UNSET,
        effective_date: Any = _UNSET,
        revision: Any = _UNSET,
        probe_status: bool = False,
    ) -> Tuple[str, ...]:
        """Update request context; invalidates cache if any snapshot axis changed."""
        self._require_open()
        old = self._snapshot
        was_dirty_reasons = self._dirty_reasons if self._dirty else ()
        if scope is not _UNSET:
            self._scope = scope if scope is not None else ScopeSpec()
        if effective_date is not _UNSET:
            if effective_date is not None:
                _parse_iso_day(effective_date)
            self._effective_date = effective_date
        if revision is not _UNSET:
            self._caller_revision = revision

        if probe_status or self._dirty:
            new_snapshot = self._probe_status()
            self._dirty = False
            self._dirty_reasons = ()
        else:
            new_snapshot = SnapshotContext(
                identity=old.identity,
                scope=self._scope,
                effective_date=self._effective_date,
                revision=RevisionSnapshot(
                    vault_counts=old.revision.vault_counts,
                    repo_heads=old.revision.repo_heads,
                    caller_revision=self._caller_revision,
                ),
            )

        reasons = old.diff_reasons(new_snapshot)
        if reasons:
            self._cache.clear()
            self._note_checksums.clear()
            unrecorded = tuple(r for r in reasons if r not in was_dirty_reasons)
            if unrecorded:
                self.stats.record_invalidation(unrecorded)
        self._snapshot = new_snapshot
        return reasons

    def refresh_snapshot(self) -> Tuple[str, ...]:
        """Query live MCP `status` and invalidate cache on identity or revision drift."""
        return self.update_context(probe_status=True)

    def begin_check(
        self,
        *,
        scope: Any = _UNSET,
        effective_date: Any = _UNSET,
        revision: Any = _UNSET,
    ) -> Tuple[str, ...]:
        """Prepare snapshot for one decision check, probing status in `status` mode."""
        return self.update_context(
            scope=scope,
            effective_date=effective_date,
            revision=revision,
            probe_status=(self._verify_revision == "status"),
        )

    def note_append(self, **args: Any) -> Tuple[bool, Dict[str, Any]]:
        """Perform a write through the bound session and invalidate cached reads."""
        self._require_open()
        ok, body, _ = self._client.call("note_append", args)
        error_code = None if ok else (body.get("error") or {}).get("code")
        if ok or error_code == "internal":
            self.invalidate(reason="revision")
        return ok, body

    def read_ref(
        self,
        ref: EvidenceRef,
        *,
        probe_status: bool = False,
    ) -> ReadOutcome:
        """Read one reference, reusing only identical visible entries in this snapshot."""
        self._require_open()
        self.stats.requests += 1
        if probe_status or self._dirty:
            self.refresh_snapshot()

        scope_err = _check_scope(ref, self._snapshot)
        if scope_err is not None:
            self.stats.out_of_scope_blocks += 1
            return ReadOutcome(visible=False, from_cache=False, body=None, reason="unavailable")

        key = ref.cache_key(effective_date=self._snapshot.effective_date)
        cached = self._cache.get(key)
        if cached is not None:
            self.stats.cache_hits += 1
            return ReadOutcome(visible=True, from_cache=True, body=copy.deepcopy(cached))

        self.stats.cache_misses += 1
        args = ref.tool_args(effective_date=self._snapshot.effective_date)
        ok, body, _ = self._client.call("read", args)
        if not ok:
            # Never cache non-visible or failed reads (access boundaries + freshness).
            self.stats.uncacheable_reads += 1
            return ReadOutcome(visible=False, from_cache=False, body=None, reason="unavailable")

        err = _validate_read_body(ref, body, self._snapshot)
        if err is not None:
            self.stats.uncacheable_reads += 1
            return ReadOutcome(visible=False, from_cache=False, body=None, reason=err)

        if ref.kind == "note":
            loc = body["loc"]
            note_id = (loc["vault"], loc["note"])
            checksum = loc["checksum"]
            previous = self._note_checksums.get(note_id)
            if previous is not None and previous != checksum:
                # Out-of-band edit changed a note's bytes during the open snapshot.
                self._cache.clear()
                self._note_checksums.clear()
                self.stats.record_invalidation(("revision",))
                self._snapshot = self._probe_status()
                self._dirty = False
                recheck_err = _validate_read_body(ref, body, self._snapshot)
                if recheck_err is not None:
                    self.stats.uncacheable_reads += 1
                    return ReadOutcome(
                        visible=False, from_cache=False, body=None, reason=recheck_err
                    )
            self._note_checksums[note_id] = checksum

        self._cache[key] = copy.deepcopy(body)
        return ReadOutcome(visible=True, from_cache=False, body=copy.deepcopy(body))


@dataclass(frozen=True)
class DecisionCheckSpec:
    """One decision check: a decision observation plus its cited evidence refs."""

    decision_id: str
    decision_ref: EvidenceRef
    evidence_refs: Tuple[EvidenceRef, ...]
    effective_date: str
    scope: Optional[ScopeSpec] = None
    revision: Optional[str] = None

    def __post_init__(self) -> None:
        if not isinstance(self.decision_id, str) or not self.decision_id.strip():
            raise ValueError("decision_id must be non-empty")
        _parse_iso_day(self.effective_date)
        if self.decision_ref.kind != "note" or self.decision_ref.line_id is None:
            raise ValueError("decision_ref must be a note ref with line_id")


@dataclass(frozen=True)
class DecisionOutcome:
    """Normalized semantic outcome of one decision check.

    Outcomes strictly distinguish:
      - `"supported"`: all required evidence is visible, resolved, active on
        `effective_date`, and neither superseded nor contradicted.
      - `"negative"`: all required evidence is visible and affirmatively shows
        a negative ruling (superseded, contradicted, withdrawn, expired, or
        not_yet_effective on `effective_date`).
      - `"missing_data"`: at least one required decision/evidence reference is
        unavailable (`not_found`, restricted vault, out of scope, truncated,
        cut, or unresolved source). Missing data is never reported as negative.
    """

    decision_id: str
    outcome: str
    confidence: str
    reasons: Tuple[str, ...]
    citations: Tuple[Dict[str, Any], ...]
    superseded_by: Tuple[Dict[str, Any], ...]
    missing_refs: Tuple[Dict[str, Any], ...]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "decision_id": self.decision_id,
            "outcome": self.outcome,
            "confidence": self.confidence,
            "reasons": list(self.reasons),
            "citations": [dict(c) for c in self.citations],
            "superseded_by": [dict(s) for s in self.superseded_by],
            "missing_refs": [dict(m) for m in self.missing_refs],
        }


def _find_obs_line(body: Dict[str, Any], line_id: str) -> Optional[Dict[str, Any]]:
    matches = [
        obs for obs in body.get("lines", []) if obs.get("loc", {}).get("line_id") == line_id
    ]
    if len(matches) != 1:
        return None
    return matches[0]


def _citation_of_loc(loc: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "vault": loc["vault"],
        "note": loc["note"],
        "checksum": loc["checksum"],
    }
    if "line_id" in loc:
        out["line_id"] = loc["line_id"]
    return out


def _sort_dicts(items: Iterable[Dict[str, Any]]) -> Tuple[Dict[str, Any], ...]:
    unique = {
        json.dumps(item, sort_keys=True, separators=(",", ":")): item for item in items
    }
    return tuple(unique[key] for key in sorted(unique))


def _evaluate_observation(
    body: Dict[str, Any],
    obs: Dict[str, Any],
    effective_day: date,
    *,
    role_prefix: str,
    effective_vaults: Optional[frozenset[str]] = None,
) -> Tuple[List[str], List[Dict[str, Any]], List[Dict[str, Any]], int, bool]:
    """Evaluate one visible observation line at `effective_day`.

    Returns:
      (negative_reasons, superseded_citations, unresolved_refs, provenance_rank, has_drift)
    """
    negative_reasons: List[str] = []
    superseded_cites: List[Dict[str, Any]] = []
    unresolved_refs: List[Dict[str, Any]] = []

    loc = obs["loc"]
    line_id = loc["line_id"]
    line_no = loc["lines"][0]
    prov_rank = _PROVENANCE_RANK.get(obs.get("provenance"), 0)

    for src in obs.get("sources", []):
        if src.get("resolved") is not True:
            unresolved_refs.append(
                {
                    "vault": loc["vault"],
                    "note": loc["note"],
                    "line_id": line_id,
                    "unresolved_source": src.get("target"),
                }
            )

    has_drift = any(
        anchor.get("drift") != "none" for anchor in obs.get("anchors", [])
    )

    raw_sup_list = list(obs.get("superseded_by") or [])
    if not raw_sup_list:
        for entry in body.get("superseded", []):
            if entry.get("line") == line_no:
                raw_sup_list.extend(entry.get("by", []))
    if effective_vaults is not None:
        sup_list = [s for s in raw_sup_list if s.get("vault") in effective_vaults]
    else:
        sup_list = raw_sup_list

    valid = obs.get("valid")
    if isinstance(valid, dict) and "from" in valid:
        start = _parse_note_date(valid["from"])
        end = _parse_note_date(valid["to"]) if "to" in valid else None
        if end is not None and end < start:
            if sup_list:
                negative_reasons.append(f"{role_prefix}_superseded")
                for sup in sup_list:
                    superseded_cites.append(_citation_of_loc(sup))
            else:
                negative_reasons.append(f"{role_prefix}_withdrawn")
        elif effective_day < start:
            negative_reasons.append(f"{role_prefix}_not_yet_effective")
        elif end is not None and effective_day >= end:
            if sup_list:
                negative_reasons.append(f"{role_prefix}_superseded")
                for sup in sup_list:
                    superseded_cites.append(_citation_of_loc(sup))
            else:
                negative_reasons.append(f"{role_prefix}_expired")
        elif sup_list and end is None:
            negative_reasons.append(f"{role_prefix}_superseded")
            for sup in sup_list:
                superseded_cites.append(_citation_of_loc(sup))
    else:
        if sup_list:
            negative_reasons.append(f"{role_prefix}_superseded")
            for sup in sup_list:
                superseded_cites.append(_citation_of_loc(sup))
        else:
            unresolved_refs.append(
                {
                    "vault": loc["vault"],
                    "note": loc["note"],
                    "line_id": line_id,
                    "missing_validity": True,
                }
            )

    # Check if this observation itself is a contradiction or contradicted by an
    # active contradiction observation in the same note.
    if obs.get("category") == "contradiction":
        negative_reasons.append(f"{role_prefix}_contradiction")

    for other in body.get("lines", []):
        if other.get("category") != "contradiction":
            continue
        other_valid = other.get("valid")
        if isinstance(other_valid, dict) and "from" in other_valid:
            other_start = _parse_note_date(other_valid["from"])
            other_end = (
                _parse_note_date(other_valid["to"]) if "to" in other_valid else None
            )
            if effective_day < other_start or (
                other_end is not None and effective_day >= other_end
            ):
                continue
            if other.get("superseded_by") and other_end is None:
                continue
        elif other.get("superseded_by"):
            continue
        for ptr in other.get("pointers", []):
            if (
                ptr.get("type") == "contradicts"
                and ptr.get("resolved") is True
                and ptr.get("line_id") == line_id
            ):
                negative_reasons.append(f"{role_prefix}_contradicted")
                superseded_cites.append(_citation_of_loc(other["loc"]))

    return negative_reasons, superseded_cites, unresolved_refs, prov_rank, has_drift


def evaluate_decision(
    reader: RequestBatchReader | DirectEvidenceReader,
    spec: DecisionCheckSpec,
) -> DecisionOutcome:
    """Evaluate one DecisionCheckSpec using either RequestBatchReader or DirectEvidenceReader."""
    effective_day = _parse_iso_day(spec.effective_date)
    target_scope = spec.scope if spec.scope is not None else reader.default_scope
    target_revision = (
        spec.revision if spec.revision is not None else reader.default_revision
    )
    if isinstance(reader, RequestBatchReader):
        reader.begin_check(
            scope=target_scope,
            effective_date=spec.effective_date,
            revision=target_revision,
        )
    else:
        reader.update_context(
            scope=target_scope,
            effective_date=spec.effective_date,
            revision=target_revision,
        )

    citations: List[Dict[str, Any]] = []
    superseded_cites: List[Dict[str, Any]] = []
    missing_refs: List[Dict[str, Any]] = []
    negative_reasons: List[str] = []
    min_prov_rank: Optional[int] = None
    any_drift = False

    effective_vaults = reader.snapshot.effective_vaults()

    # 1. Read the decision observation itself.
    dec_read = reader.read_ref(spec.decision_ref)
    if not dec_read.visible or dec_read.body is None:
        missing_refs.append(spec.decision_ref.canonical_label())
    else:
        dec_obs = _find_obs_line(dec_read.body, spec.decision_ref.line_id or "")
        if dec_obs is None:
            missing_refs.append(spec.decision_ref.canonical_label())
        else:
            citations.append(_citation_of_loc(dec_obs["loc"]))
            neg, sup, unres, rank, drift = _evaluate_observation(
                dec_read.body,
                dec_obs,
                effective_day,
                role_prefix="decision",
                effective_vaults=effective_vaults,
            )
            negative_reasons.extend(neg)
            superseded_cites.extend(sup)
            missing_refs.extend(unres)
            min_prov_rank = rank if min_prov_rank is None else min(min_prov_rank, rank)
            any_drift = any_drift or drift

    # 2. Read every cited evidence reference.
    for ev_ref in spec.evidence_refs:
        ev_read = reader.read_ref(ev_ref)
        if not ev_read.visible or ev_read.body is None:
            missing_refs.append(ev_ref.canonical_label())
            continue
        body = ev_read.body
        if ev_ref.kind == "note" and ev_ref.line_id is not None:
            obs = _find_obs_line(body, ev_ref.line_id)
            if obs is None:
                missing_refs.append(ev_ref.canonical_label())
                continue
            citations.append(_citation_of_loc(obs["loc"]))
            neg, sup, unres, rank, drift = _evaluate_observation(
                body,
                obs,
                effective_day,
                role_prefix="evidence",
                effective_vaults=effective_vaults,
            )
            negative_reasons.extend(neg)
            superseded_cites.extend(sup)
            missing_refs.extend(unres)
            min_prov_rank = rank if min_prov_rank is None else min(min_prov_rank, rank)
            any_drift = any_drift or drift
        elif ev_ref.kind == "note":
            if not body.get("text"):
                missing_refs.append(ev_ref.canonical_label())
                continue
            citations.append(_citation_of_loc(body["loc"]))
        else:
            citations.append(dict(body["loc"]))

    # 3. Classify outcome cleanly: missing_data != negative.
    sorted_missing = _sort_dicts(missing_refs)
    sorted_citations = _sort_dicts(citations)
    sorted_superseded = _sort_dicts(superseded_cites)
    sorted_reasons = tuple(sorted(set(negative_reasons)))

    if sorted_missing:
        outcome = "missing_data"
        confidence = "none"
        reasons = tuple(sorted(set(sorted_reasons) | {"missing_evidence"}))
    elif sorted_reasons:
        outcome = "negative"
        effective_rank = 0 if min_prov_rank is None else min_prov_rank
        confidence = _CONFIDENCE_BY_RANK[effective_rank]
        reasons = sorted_reasons
    else:
        outcome = "supported"
        effective_rank = 3 if min_prov_rank is None else min_prov_rank
        if any_drift and effective_rank > 2:
            effective_rank = 2
        confidence = _CONFIDENCE_BY_RANK[effective_rank]
        reasons = ("drift",) if any_drift else ()

    return DecisionOutcome(
        decision_id=spec.decision_id,
        outcome=outcome,
        confidence=confidence,
        reasons=reasons,
        citations=sorted_citations,
        superseded_by=sorted_superseded,
        missing_refs=sorted_missing,
    )


def evaluate_batch(
    client: Any,
    specs: Sequence[DecisionCheckSpec],
    *,
    scope: Optional[ScopeSpec] = None,
    effective_date: Optional[str] = None,
    revision: Optional[str] = None,
    verify_revision: str = "snapshot",
    expected_chain: Optional[Sequence[str]] = None,
) -> Tuple[List[DecisionOutcome], BatchStats]:
    """Run a batch of decision checks through a request-local RequestBatchReader."""
    initial_date = effective_date
    if initial_date is None and specs:
        initial_date = specs[0].effective_date
    with RequestBatchReader(
        client,
        scope=scope,
        effective_date=initial_date,
        revision=revision,
        verify_revision=verify_revision,
        expected_chain=expected_chain,
    ) as reader:
        outcomes = [evaluate_decision(reader, spec) for spec in specs]
        stats = copy.deepcopy(reader.stats)
    return outcomes, stats


def evaluate_separate(
    client: Any,
    specs: Sequence[DecisionCheckSpec],
    *,
    scope: Optional[ScopeSpec] = None,
    effective_date: Optional[str] = None,
    revision: Optional[str] = None,
    expected_chain: Optional[Sequence[str]] = None,
) -> List[DecisionOutcome]:
    """Run a batch of decision checks with uncached separate MCP reads."""
    initial_date = effective_date
    if initial_date is None and specs:
        initial_date = specs[0].effective_date
    reader = DirectEvidenceReader(
        client,
        scope=scope,
        effective_date=initial_date,
        revision=revision,
        expected_chain=expected_chain,
    )
    return [evaluate_decision(reader, spec) for spec in specs]


def compare_outcomes(
    separate: Sequence[DecisionOutcome],
    batched: Sequence[DecisionOutcome],
) -> List[str]:
    """Return a list of semantic mismatches between separate and batched outcomes."""
    problems: List[str] = []
    if len(separate) != len(batched):
        problems.append(
            f"outcome count mismatch: separate={len(separate)}, batched={len(batched)}"
        )
        return problems
    for idx, (sep, bat) in enumerate(zip(separate, batched)):
        if sep.to_dict() != bat.to_dict():
            problems.append(
                f"decision[{idx}] {sep.decision_id}: "
                f"separate={_compact_json(sep.to_dict())} != "
                f"batched={_compact_json(bat.to_dict())}"
            )
    return problems
