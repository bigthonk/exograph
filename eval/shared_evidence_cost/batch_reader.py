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

from contextlib import contextmanager
import copy
from dataclasses import dataclass, field
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple
import uuid

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)
from eval import mcp  # noqa: E402

_ISO_DAY_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_PARTIAL_DATE_RE = re.compile(r"^[0-9]{4}(?:-[0-9]{2}){0,2}$")
_LINE_ID_RE = re.compile(r"^[0-9a-f]{12}$")
_CHECKSUM_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_ANCHOR_RE = re.compile(r"^code://\S+$")
_FRONTMATTER_TITLE_RE = re.compile(r"(?m)^title:\s*(.+?)\s*$")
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


def isolated_subprocess_env(home_dir: Path) -> Dict[str, str]:
    """Build an isolated subprocess environment rooted at `home_dir`.

    Prevents `exograph sync` / `exograph serve` from reading or writing the
    invoking user's real HOME or XDG configuration/cache directories.
    """
    home_dir.mkdir(parents=True, exist_ok=True)
    xdg_config = home_dir / ".config"
    xdg_cache = home_dir / ".cache"
    xdg_data = home_dir / ".local" / "share"
    xdg_state = home_dir / ".local" / "state"
    for folder in (xdg_config, xdg_cache, xdg_data, xdg_state):
        folder.mkdir(parents=True, exist_ok=True)
    env: Dict[str, str] = {}
    for key in ("PATH", "LANG", "LC_ALL", "TZ", "TMPDIR", "SYSTEMROOT"):
        val = os.environ.get(key)
        if val is not None:
            env[key] = val
    env.update(
        {
            "HOME": str(home_dir),
            "XDG_CONFIG_HOME": str(xdg_config),
            "XDG_CACHE_HOME": str(xdg_cache),
            "XDG_DATA_HOME": str(xdg_data),
            "XDG_STATE_HOME": str(xdg_state),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": str(home_dir / ".gitconfig"),
        }
    )
    return env


class _IsolatedMcpServer(mcp.Server):
    """Subclass of `mcp.Server` supporting an isolated subprocess environment."""

    def __init__(
        self,
        binary: str,
        root: str,
        caller: Optional[Sequence[str]] = None,
        *,
        check_shapes: bool = False,
        env: Optional[Dict[str, str]] = None,
    ) -> None:
        argv = [binary, "serve", "--root", root]
        if caller:
            argv += list(caller)
        self.proc = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
        )
        self.next_id = 1
        self.calls = 0
        self.check_shapes = check_shapes
        self.violations = []


class InstrumentedMcpSession:
    """One live portable `exograph serve` MCP stdio session with payload metering.

    Measures:
      - calls per tool (`status`, `read`, `note_append`, etc.)
      - normalized UTF-8 argument bytes (`json.dumps(..., separators=(",", ":"),
        ensure_ascii=False)`) sent on `tools/call` (excluding JSON-RPC framing)
      - UTF-8 bytes of the `content[0]["text"]` payload returned by `tools/call`
      - optional `tools/list` schema bytes and contract validation

    When `home_dir` is provided (or `isolate_home=True`), spawns `exograph serve`
    with an isolated `HOME` and XDG directories instead of inheriting the user's.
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
        home_dir: Optional[str | Path] = None,
        isolate_home: bool = True,
    ) -> None:
        self.binary = str(binary)
        self.root = str(root)
        self.caller = list(caller)
        self.check_shapes = check_shapes
        self.verify_tools = verify_tools
        self.timeout_seconds = timeout_seconds
        self.client_name = client_name
        self.client_version = client_version
        self._explicit_home = Path(home_dir) if home_dir is not None else None
        self._isolate_home = isolate_home
        self._temp_home: Optional[tempfile.TemporaryDirectory[str]] = None

        self.server: Optional[mcp.Server] = None
        self._wire: Optional[_Tee] = None
        self._timer: Optional[threading.Timer] = None
        self.session_token: Optional[str] = None
        self.tools_list_bytes = 0
        self.call_log: List[Dict[str, Any]] = []

    def __enter__(self) -> "InstrumentedMcpSession":
        if self.server is not None:
            raise RuntimeError("InstrumentedMcpSession is already open")
        self.call_log = []
        self.tools_list_bytes = 0
        env: Optional[Dict[str, str]] = None
        if self._explicit_home is not None:
            env = isolated_subprocess_env(self._explicit_home)
        elif self._isolate_home:
            self._temp_home = tempfile.TemporaryDirectory(prefix="exo-mcp-home-")
            env = isolated_subprocess_env(Path(self._temp_home.name))

        # Rotate session_token on every session opening so reopening the same
        # wrapper can never reuse a prior process's cached entries.
        self.session_token = uuid.uuid4().hex
        self.server = _IsolatedMcpServer(
            self.binary,
            self.root,
            self.caller,
            check_shapes=self.check_shapes,
            env=env,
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
        violations = list(self.server.violations) if self.server is not None else []
        code = self.close()
        if exc_type is not None:
            return
        if code != 0:
            raise RuntimeError(f"exograph serve exited with status {code}")
        if violations:
            raise RuntimeError(f"MCP contract violations: {violations}")

    def close(self) -> Optional[int]:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        code: Optional[int] = None
        if self.server is not None:
            code = self.server.close()
            self.server = None
        if self._wire is not None:
            try:
                self._wire.close()
            except OSError:
                pass
            self._wire = None
        if self._temp_home is not None:
            self._temp_home.cleanup()
            self._temp_home = None
        self.session_token = None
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
    """One evidence or decision reference read through Exograph's `read` tool.

    For `kind="note"`, this API intentionally accepts canonical vault-relative
    Markdown paths (`*.md`, no `..`, no backslashes, no hidden folders) rather
    than free-form titles so cache keys remain unambiguous across vaults.
    """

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
            if any(v is not None for v in (self.anchor, self.repo, self.path, self.symbol, self.ref)):
                raise ValueError("note ref cannot set anchor/repo/path/symbol/ref")
        elif self.kind == "anchor":
            if not isinstance(self.anchor, str) or not _ANCHOR_RE.fullmatch(self.anchor):
                raise ValueError(f"invalid anchor: {self.anchor!r}")
            if any(
                v is not None
                for v in (self.vault, self.note, self.line_id, self.repo, self.path, self.symbol, self.ref, self.as_of)
            ):
                raise ValueError("anchor ref cannot set note/code parameters")
        elif self.kind == "code":
            if not isinstance(self.repo, str) or not self.repo:
                raise ValueError("code ref requires non-empty `repo`")
            if not isinstance(self.path, str) or not self.path:
                raise ValueError("code ref requires non-empty `path`")
            if self.symbol is not None and (not isinstance(self.symbol, str) or not self.symbol):
                raise ValueError("code ref `symbol` must be a non-empty string")
            if self.ref is not None and (not isinstance(self.ref, str) or not self.ref):
                raise ValueError("code ref `ref` must be a non-empty string")
            if self.as_of is not None and (not isinstance(self.as_of, str) or not self.as_of):
                raise ValueError("code ref `as_of` must be a non-empty string")
            if any(v is not None for v in (self.vault, self.note, self.line_id, self.anchor)):
                raise ValueError("code ref cannot set vault/note/line_id/anchor")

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
    """Caller identity, principal, vault reach, and session token from MCP `status`."""

    chain: Tuple[str, ...]
    readable_vaults: Tuple[str, ...]
    writable_vaults: Tuple[str, ...]
    identity_trust: str
    principal: str = ""
    session_token: Optional[str] = None

    @classmethod
    def from_status(
        cls,
        status_body: Dict[str, Any],
        *,
        session_token: Optional[str] = None,
    ) -> "IdentitySnapshot":
        server = status_body["server"]
        readable = server.get("vaults") or []
        writable = server.get("write_vaults") or []
        return cls(
            chain=tuple(server.get("chain") or ()),
            readable_vaults=tuple(sorted(readable)),
            writable_vaults=tuple(sorted(writable)),
            identity_trust=str(server.get("identity_trust", "")),
            principal=str(server.get("principal", "")),
            session_token=session_token,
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
    """Validate that a successful MCP `read` response is complete and visible.

    Checks vault/repo scope BEFORE completeness (`truncated`/`cut`) so excluded
    notes never leak their existence via `"incomplete"` vs `"unavailable"`.
    """
    if not isinstance(body, dict):
        return "incomplete"
    loc = body.get("loc")
    if not isinstance(loc, dict):
        return "incomplete"

    if ref.kind == "note":
        vault = loc.get("vault")
        if isinstance(vault, str) and vault not in snapshot.effective_vaults():
            # Uniform reason so excluded truncated/cut notes match nonexistent notes.
            return "unavailable"
        if body.get("truncated") is not False or _has_cut(body):
            return "incomplete"
        note = loc.get("note")
        checksum = loc.get("checksum")
        if (
            not isinstance(vault, str)
            or not isinstance(note, str)
            or not isinstance(checksum, str)
            or not _CHECKSUM_RE.fullmatch(checksum)
        ):
            return "incomplete"
        if ref.vault is not None:
            if vault != ref.vault or body.get("vaults") != [ref.vault]:
                return "incomplete"
        if note != ref.note:
            return "incomplete"
        if ref.lines is None and _sha256_text(body.get("text", "")) != checksum:
            return "incomplete"
        if "lines" in body:
            if not isinstance(body["lines"], list):
                return "incomplete"
            for obs in body["lines"]:
                if not isinstance(obs, dict):
                    return "incomplete"
                obs_loc = obs.get("loc")
                if (
                    not isinstance(obs_loc, dict)
                    or obs_loc.get("vault") != vault
                    or obs_loc.get("note") != note
                    or obs_loc.get("checksum") != checksum
                ):
                    return "incomplete"
    elif ref.kind == "code":
        repo = loc.get("repo")
        if isinstance(repo, str) and snapshot.scope.repos is not None and repo not in snapshot.scope.repos:
            return "unavailable"
        if body.get("truncated") is not False or _has_cut(body):
            return "incomplete"
        path = loc.get("path")
        if repo != ref.repo or path != ref.path or "text" not in body:
            return "incomplete"
    elif ref.kind == "anchor":
        repo = loc.get("repo")
        if isinstance(repo, str) and snapshot.scope.repos is not None and repo not in snapshot.scope.repos:
            return "unavailable"
        if body.get("truncated") is not False or _has_cut(body):
            return "incomplete"
        if not isinstance(repo, str) or not repo or "text" not in body:
            return "incomplete"
    return None


def _sanitize_body_for_scope(
    ref: EvidenceRef,
    body: Dict[str, Any],
    snapshot: SnapshotContext,
) -> Dict[str, Any]:
    """Strip any nested locations outside `snapshot.effective_vaults()` or `scope.kinds`."""
    effective = snapshot.effective_vaults()
    notes_allowed = "notes" in snapshot.scope.kinds
    clean = copy.deepcopy(body)
    if ref.kind == "note":
        if "vaults" in clean and isinstance(clean["vaults"], list):
            clean["vaults"] = [v for v in clean["vaults"] if v in effective]
        if "superseded" in clean and isinstance(clean["superseded"], list):
            kept_sup = []
            for entry in clean["superseded"]:
                by = [
                    loc
                    for loc in entry.get("by", [])
                    if isinstance(loc, dict) and loc.get("vault") in effective
                ]
                if by:
                    updated = dict(entry)
                    updated["by"] = by
                    kept_sup.append(updated)
            if kept_sup:
                clean["superseded"] = kept_sup
            else:
                clean.pop("superseded", None)
        if "lines" in clean and isinstance(clean["lines"], list):
            for obs in clean["lines"]:
                if isinstance(obs, dict) and "superseded_by" in obs:
                    by = [
                        loc
                        for loc in obs.get("superseded_by") or []
                        if isinstance(loc, dict) and loc.get("vault") in effective
                    ]
                    if by:
                        obs["superseded_by"] = by
                    else:
                        obs.pop("superseded_by", None)
    else:
        if not notes_allowed:
            if "vaults" in clean and isinstance(clean["vaults"], list):
                clean["vaults"] = []
            if "cited_by" in clean and isinstance(clean["cited_by"], list):
                clean["cited_by"] = []
        else:
            if "vaults" in clean and isinstance(clean["vaults"], list):
                clean["vaults"] = [v for v in clean["vaults"] if v in effective]
            if "cited_by" in clean and isinstance(clean["cited_by"], list):
                clean["cited_by"] = [
                    loc
                    for loc in clean["cited_by"]
                    if isinstance(loc, dict) and loc.get("vault") in effective
                ]
    return clean


def _intersect_scopes(caller_scope: ScopeSpec, spec_scope: Optional[ScopeSpec]) -> ScopeSpec:
    """Narrow `caller_scope` by `spec_scope` without ever widening caller restrictions."""
    if spec_scope is None:
        return caller_scope
    if caller_scope.vaults is None:
        vaults = spec_scope.vaults
    elif spec_scope.vaults is None:
        vaults = caller_scope.vaults
    else:
        vaults = tuple(sorted(set(caller_scope.vaults) & set(spec_scope.vaults)))

    kinds = tuple(sorted(set(caller_scope.kinds) & set(spec_scope.kinds)))
    if not kinds:
        raise ValueError(
            f"spec scope kinds {spec_scope.kinds!r} do not intersect caller scope kinds {caller_scope.kinds!r}"
        )

    if caller_scope.repos is None:
        repos = spec_scope.repos
    elif spec_scope.repos is None:
        repos = caller_scope.repos
    else:
        repos = tuple(sorted(set(caller_scope.repos) & set(spec_scope.repos)))

    return ScopeSpec(vaults=vaults, kinds=kinds, repos=repos)


def _client_session_token(client: Any) -> Optional[str]:
    token = getattr(client, "session_token", None)
    if token is not None:
        return str(token)
    proc = getattr(client, "proc", None)
    pid = getattr(proc, "pid", None)
    if pid is not None:
        return f"pid:{pid}"
    return None


def _fetch_status(client: Any) -> Dict[str, Any]:
    ok, body, _ = client.call("status", {"verbosity": "detailed"})
    if (
        not ok
        or not isinstance(body, dict)
        or _has_cut(body)
        or not isinstance(body.get("server"), dict)
        or not isinstance(body.get("vault"), dict)
    ):
        raise RuntimeError(f"incomplete or failed status response: {body}")
    return body


class DirectEvidenceReader:
    """Uncached baseline reader: every reference issues a fresh MCP `read`.

    Enforces the exact same identity verification, ScopeSpec, response
    completeness, and scope-sanitization checks as `RequestBatchReader`, with
    zero deduplication.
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
        self._caller_scope = scope if scope is not None else ScopeSpec()
        self._scope = self._caller_scope
        if effective_date is not None:
            _parse_iso_day(effective_date)
        self._effective_date = effective_date
        self._caller_revision = revision
        self._revision = revision
        self._expected_chain = (
            tuple(expected_chain) if expected_chain is not None else None
        )
        self._verified = False
        self._snapshot = self._probe_status()

    def _probe_status(self) -> SnapshotContext:
        self._verified = False
        token_before = _client_session_token(self._client)
        status_body = _fetch_status(self._client)
        token_after = _client_session_token(self._client)
        if token_before != token_after:
            raise PermissionError("transport session changed during status verification")
        identity = IdentitySnapshot.from_status(
            status_body, session_token=token_after
        )
        if self._expected_chain is not None and identity.chain != self._expected_chain:
            raise PermissionError(
                f"identity mismatch: expected {list(self._expected_chain)}, "
                f"got {list(identity.chain)}"
            )
        revision = RevisionSnapshot.from_status(
            status_body, caller_revision=self._revision
        )
        snap = SnapshotContext(
            identity=identity,
            scope=self._scope,
            effective_date=self._effective_date,
            revision=revision,
        )
        self._verified = True
        return snap

    def _require_verified(self) -> None:
        if not self._verified:
            raise PermissionError(
                "DirectEvidenceReader snapshot verification failed; refresh required"
            )

    @property
    def snapshot(self) -> SnapshotContext:
        self._require_verified()
        return self._snapshot

    @property
    def caller_scope(self) -> ScopeSpec:
        return self._caller_scope

    @property
    def caller_revision(self) -> Optional[str]:
        return self._caller_revision

    @property
    def is_verified(self) -> bool:
        return self._verified

    def reset_temporary_context(self) -> None:
        self._scope = self._caller_scope
        self._revision = self._caller_revision

    def update_context(
        self,
        *,
        scope: Any = _UNSET,
        effective_date: Any = _UNSET,
        revision: Any = _UNSET,
        probe_status: bool = False,
        _temporary: bool = False,
    ) -> Tuple[str, ...]:
        if not probe_status:
            self._require_verified()
        old = self._snapshot
        # Validate all proposed inputs before mutating reader state.
        new_scope = self._scope
        if scope is not _UNSET:
            new_scope = scope if scope is not None else ScopeSpec()
            if not isinstance(new_scope, ScopeSpec):
                raise TypeError(f"scope must be ScopeSpec or None, got {type(new_scope).__name__}")
        new_effective_date = self._effective_date
        if effective_date is not _UNSET:
            if effective_date is not None:
                _parse_iso_day(effective_date)
            new_effective_date = effective_date
        new_revision = self._revision if revision is _UNSET else revision

        self._scope = new_scope
        self._effective_date = new_effective_date
        self._revision = new_revision
        if not _temporary:
            self._caller_scope = new_scope
            self._caller_revision = new_revision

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
                    caller_revision=self._revision,
                ),
            )
        return old.diff_reasons(self._snapshot)

    def read_ref(self, ref: EvidenceRef) -> ReadOutcome:
        self._require_verified()
        token_before = _client_session_token(self._client)
        if token_before is None or token_before != self._snapshot.identity.session_token:
            self._snapshot = self._probe_status()
            token_before = self._snapshot.identity.session_token
        scope_err = _check_scope(ref, self._snapshot)
        if scope_err is not None:
            return ReadOutcome(visible=False, from_cache=False, body=None, reason="unavailable")
        args = ref.tool_args(effective_date=self._snapshot.effective_date)
        ok, body, _ = self._client.call("read", args)
        if _client_session_token(self._client) != token_before:
            self._verified = False
            raise PermissionError("transport session changed during read")
        if not ok:
            return ReadOutcome(visible=False, from_cache=False, body=None, reason="unavailable")
        err = _validate_read_body(ref, body, self._snapshot)
        if err is not None:
            return ReadOutcome(visible=False, from_cache=False, body=None, reason=err)
        sanitized = _sanitize_body_for_scope(ref, body, self._snapshot)
        return ReadOutcome(visible=True, from_cache=False, body=sanitized)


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
      - `"status"`: brackets each `evaluate_decision` check with live `status`
        verification so writes or identity changes occurring before or during a
        decision invalidate the cache and trigger a clean retry.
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
        self._caller_scope = scope if scope is not None else ScopeSpec()
        self._scope = self._caller_scope
        self._effective_date = effective_date
        self._caller_revision = revision
        self._revision = revision
        self._verify_revision = verify_revision
        self._expected_chain = (
            tuple(expected_chain) if expected_chain is not None else None
        )

        # Strictly instance-local state (never module/class/global).
        self._cache: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
        self._note_checksums: Dict[Tuple[str, str], str] = {}
        self._closed = False
        self._verified = False
        self._dirty = False
        self._dirty_reasons: Tuple[str, ...] = ()
        self._generation = 0
        self._in_decision_bracket = False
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
        self._verified = False
        self._closed = True

    def _require_open(self) -> None:
        if self._closed:
            raise RuntimeError("RequestBatchReader is closed")

    def _require_usable(self) -> None:
        self._require_open()
        if not self._verified:
            raise PermissionError(
                "RequestBatchReader snapshot verification failed; call refresh_snapshot() to reauthenticate"
            )

    def _probe_status(self) -> SnapshotContext:
        # Fail closed before probing: any probe failure, cut response, transport
        # swap during the probe, or identity mismatch clears cached entries and
        # blocks reads until a later probe succeeds.
        self._verified = False
        self._cache.clear()
        self._note_checksums.clear()
        self.stats.status_probes += 1
        token_before = _client_session_token(self._client)
        status_body = _fetch_status(self._client)
        token_after = _client_session_token(self._client)
        if token_before != token_after:
            raise PermissionError("transport session changed during status verification")
        identity = IdentitySnapshot.from_status(
            status_body, session_token=token_after
        )
        if self._expected_chain is not None and identity.chain != self._expected_chain:
            raise PermissionError(
                f"identity mismatch: expected {list(self._expected_chain)}, "
                f"got {list(identity.chain)}"
            )
        revision = RevisionSnapshot.from_status(
            status_body, caller_revision=self._revision
        )
        snap = SnapshotContext(
            identity=identity,
            scope=self._scope,
            effective_date=self._effective_date,
            revision=revision,
        )
        self._verified = True
        return snap

    @property
    def snapshot(self) -> SnapshotContext:
        self._require_usable()
        return self._snapshot

    @property
    def caller_scope(self) -> ScopeSpec:
        return self._caller_scope

    @property
    def caller_revision(self) -> Optional[str]:
        return self._caller_revision

    @property
    def is_verified(self) -> bool:
        return self._verified

    def reset_temporary_context(self) -> None:
        self._scope = self._caller_scope
        self._revision = self._caller_revision

    @property
    def verify_revision(self) -> str:
        return self._verify_revision

    @property
    def cached_count(self) -> int:
        return len(self._cache)

    @property
    def generation(self) -> int:
        """Monotonic counter incremented on every cache invalidation."""
        return self._generation

    @contextmanager
    def _decision_bracket(self) -> Iterator[None]:
        prev = self._in_decision_bracket
        self._in_decision_bracket = True
        try:
            yield
        finally:
            self._in_decision_bracket = prev

    def _token_changed(self) -> bool:
        return _client_session_token(self._client) != self._snapshot.identity.session_token

    def _is_tokenless(self) -> bool:
        return _client_session_token(self._client) is None

    def invalidate(self, reason: str = "revision") -> None:
        """Immediately clear the request-local cache and require a fresh snapshot."""
        self._require_open()
        self._cache.clear()
        self._note_checksums.clear()
        self._dirty = True
        self._dirty_reasons = tuple(sorted(set(self._dirty_reasons) | {reason}))
        self._generation += 1
        self.stats.record_invalidation((reason,))

    def update_context(
        self,
        *,
        scope: Any = _UNSET,
        effective_date: Any = _UNSET,
        revision: Any = _UNSET,
        probe_status: bool = False,
        _temporary: bool = False,
    ) -> Tuple[str, ...]:
        """Update request context atomically; invalidates cache if any snapshot axis changed."""
        self._require_open()
        if not probe_status and not self._dirty:
            self._require_usable()
        old = self._snapshot
        was_dirty_reasons = self._dirty_reasons if self._dirty else ()

        # Validate all proposed inputs before mutating reader state.
        new_scope = self._scope
        if scope is not _UNSET:
            new_scope = scope if scope is not None else ScopeSpec()
            if not isinstance(new_scope, ScopeSpec):
                raise TypeError(f"scope must be ScopeSpec or None, got {type(new_scope).__name__}")
        new_effective_date = self._effective_date
        if effective_date is not _UNSET:
            if effective_date is not None:
                _parse_iso_day(effective_date)
            new_effective_date = effective_date
        new_revision = self._revision if revision is _UNSET else revision

        self._scope = new_scope
        self._effective_date = new_effective_date
        self._revision = new_revision
        if not _temporary:
            self._caller_scope = new_scope
            self._caller_revision = new_revision

        # Detect any session/transport token transition, including token <-> None.
        token_changed = _client_session_token(self._client) != old.identity.session_token

        if probe_status or self._dirty or not self._verified or token_changed:
            saved_cache = self._cache
            saved_checksums = self._note_checksums
            self._cache = {}
            self._note_checksums = {}
            try:
                new_snapshot = self._probe_status()
            except BaseException:
                saved_cache.clear()
                saved_checksums.clear()
                self._dirty = True
                self._generation += 1
                raise
            self._dirty = False
            self._dirty_reasons = ()
            reasons = old.diff_reasons(new_snapshot)
            # Tokenless clients cannot establish session continuity, so never restore cache.
            if reasons or new_snapshot.identity.session_token is None:
                saved_cache.clear()
                saved_checksums.clear()
                if reasons:
                    self._generation += 1
                    unrecorded = tuple(r for r in reasons if r not in was_dirty_reasons)
                    if unrecorded:
                        self.stats.record_invalidation(unrecorded)
            else:
                self._cache = saved_cache
                self._note_checksums = saved_checksums
        else:
            new_snapshot = SnapshotContext(
                identity=old.identity,
                scope=self._scope,
                effective_date=self._effective_date,
                revision=RevisionSnapshot(
                    vault_counts=old.revision.vault_counts,
                    repo_heads=old.revision.repo_heads,
                    caller_revision=self._revision,
                ),
            )
            reasons = old.diff_reasons(new_snapshot)
            if reasons or new_snapshot.identity.session_token is None:
                self._cache.clear()
                self._note_checksums.clear()
                if reasons:
                    self._generation += 1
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
        probe_status: Optional[bool] = None,
        _temporary: bool = False,
    ) -> Tuple[str, ...]:
        """Prepare snapshot for one decision check."""
        should_probe = (
            (self._verify_revision == "status") if probe_status is None else probe_status
        )
        return self.update_context(
            scope=scope,
            effective_date=effective_date,
            revision=revision,
            probe_status=should_probe,
            _temporary=_temporary,
        )

    def _note_drift_from_body(self, ref: EvidenceRef, body: Any) -> bool:
        """Return True if a visible note response carries a checksum differing from cache."""
        if ref.kind != "note" or not isinstance(body, dict):
            return False
        loc = body.get("loc")
        if not isinstance(loc, dict):
            return False
        vault = loc.get("vault")
        note = loc.get("note")
        checksum = loc.get("checksum")
        if (
            not isinstance(vault, str)
            or vault not in self._snapshot.effective_vaults()
            or note != ref.note
            or not isinstance(checksum, str)
            or not _CHECKSUM_RE.fullmatch(checksum)
        ):
            return False
        previous = self._note_checksums.get((vault, note))
        return previous is not None and previous != checksum

    def read_ref(
        self,
        ref: EvidenceRef,
        *,
        probe_status: Optional[bool] = None,
    ) -> ReadOutcome:
        """Read one reference, reusing only identical visible entries in this snapshot.

        In `verify_revision="status"` mode, standalone `read_ref()` calls probe
        `status` automatically before reusing cached entries; `evaluate_decision()`
        uses an internal post-check bracket with retry across the refs of one decision.
        Clients without a stable `session_token` (or process PID) cannot establish
        session continuity, so they always verify `status` and bypass caching
        regardless of `probe_status`.
        """
        self._require_usable()
        self.stats.requests += 1
        tokenless = self._is_tokenless()
        auto_probe = (
            self._verify_revision == "status" and not self._in_decision_bracket
            if probe_status is None
            else probe_status
        )
        if tokenless or auto_probe or self._dirty or self._token_changed():
            self.refresh_snapshot()
            tokenless = self._is_tokenless()

        scope_err = _check_scope(ref, self._snapshot)
        if scope_err is not None:
            self.stats.out_of_scope_blocks += 1
            return ReadOutcome(visible=False, from_cache=False, body=None, reason="unavailable")

        key = ref.cache_key(effective_date=self._snapshot.effective_date)
        if not tokenless:
            cached = self._cache.get(key)
            if cached is not None:
                self.stats.cache_hits += 1
                return ReadOutcome(visible=True, from_cache=True, body=copy.deepcopy(cached))

        self.stats.cache_misses += 1
        token_before = _client_session_token(self._client)
        args = ref.tool_args(effective_date=self._snapshot.effective_date)
        ok, body, _ = self._client.call("read", args)
        if _client_session_token(self._client) != token_before:
            self._cache.clear()
            self._note_checksums.clear()
            self._verified = False
            self._dirty = True
            self._generation += 1
            raise PermissionError("transport session changed during read")
        if not ok:
            # Never cache non-visible or failed reads (access boundaries + freshness).
            self.stats.uncacheable_reads += 1
            return ReadOutcome(visible=False, from_cache=False, body=None, reason="unavailable")

        # Detect checksum drift even on incomplete (e.g. truncated) visible responses
        # so demonstrably stale cache entries are never left behind.
        drifted = self._note_drift_from_body(ref, body)
        err = _validate_read_body(ref, body, self._snapshot)
        if err is not None:
            if drifted:
                self._cache.clear()
                self._note_checksums.clear()
                self._generation += 1
                self._dirty = True
                self._dirty_reasons = tuple(sorted(set(self._dirty_reasons) | {"revision"}))
                self.stats.record_invalidation(("revision",))
            self.stats.uncacheable_reads += 1
            return ReadOutcome(visible=False, from_cache=False, body=None, reason=err)

        if drifted:
            # Discard the pre-refresh response, establish the refreshed snapshot,
            # and perform a fresh read strictly under the new snapshot so stale
            # pre-refresh bytes can never be associated with a newer revision.
            self._cache.clear()
            self._note_checksums.clear()
            self._generation += 1
            self.stats.record_invalidation(("revision",))
            self._snapshot = self._probe_status()
            self._dirty = False
            self._dirty_reasons = ()
            tokenless = self._is_tokenless()
            if _check_scope(ref, self._snapshot) is not None:
                self.stats.out_of_scope_blocks += 1
                return ReadOutcome(visible=False, from_cache=False, body=None, reason="unavailable")
            self.stats.cache_misses += 1
            token_before = _client_session_token(self._client)
            args = ref.tool_args(effective_date=self._snapshot.effective_date)
            ok, body, _ = self._client.call("read", args)
            if _client_session_token(self._client) != token_before:
                self._cache.clear()
                self._note_checksums.clear()
                self._verified = False
                self._dirty = True
                self._generation += 1
                raise PermissionError("transport session changed during read")
            if not ok:
                self.stats.uncacheable_reads += 1
                return ReadOutcome(visible=False, from_cache=False, body=None, reason="unavailable")
            recheck_err = _validate_read_body(ref, body, self._snapshot)
            if recheck_err is not None:
                self.stats.uncacheable_reads += 1
                return ReadOutcome(
                    visible=False, from_cache=False, body=None, reason=recheck_err
                )
            key = ref.cache_key(effective_date=self._snapshot.effective_date)

        sanitized = _sanitize_body_for_scope(ref, body, self._snapshot)
        if not tokenless:
            if ref.kind == "note":
                loc = body["loc"]
                self._note_checksums[(loc["vault"], loc["note"])] = loc["checksum"]
            self._cache[key] = copy.deepcopy(sanitized)
        return ReadOutcome(visible=True, from_cache=False, body=sanitized)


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
        if self.decision_ref.verbosity != "detailed" or self.decision_ref.lines is not None:
            raise ValueError(
                "decision_ref must request a complete detailed note (verbosity='detailed', lines=None)"
            )
        for ev_ref in self.evidence_refs:
            if ev_ref.kind == "note" and ev_ref.line_id is not None:
                if ev_ref.verbosity != "detailed" or ev_ref.lines is not None:
                    raise ValueError(
                        "observation evidence_ref must request a complete detailed note "
                        "(verbosity='detailed', lines=None)"
                    )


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


def _note_target_aliases(body: Dict[str, Any]) -> frozenset[str]:
    """Return canonical lowercase aliases (title, path, stem) for a note."""
    aliases = set()
    note_path = body.get("loc", {}).get("note", "")
    if isinstance(note_path, str) and note_path:
        aliases.add(note_path.lower())
        if note_path.endswith(".md"):
            aliases.add(note_path[:-3].lower())
        aliases.add(Path(note_path).stem.lower())
    text = body.get("text", "")
    if isinstance(text, str) and text.startswith("---\n"):
        end_fm = text.find("\n---", 4)
        if end_fm != -1:
            fm = text[4:end_fm]
            match = _FRONTMATTER_TITLE_RE.search(fm)
            if match:
                title = match.group(1).strip().strip('"').strip("'")
                if title:
                    aliases.add(title.lower())
    return frozenset(aliases)


def _validate_superseding_lines(
    body: Dict[str, Any],
    loc: Dict[str, Any],
    sup_list: Sequence[Dict[str, Any]],
    effective_day: date,
    *,
    reader: Optional[RequestBatchReader | DirectEvidenceReader] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Optional[int], bool]:
    """Validate visible superseding observation lines at `effective_day`.

    Verifies:
      - cross-note superseder checksum matches the fetched target note (invalidating
        the batch reader on mismatch so mixed-checksum outcomes are never returned)
      - superseding observation has temporal validity (`valid.from`); undated
        superseders yield `missing_data` (`missing_validity`)
      - future-dated superseders (`effective_day < valid.from`) are excluded from
        today's ruling so they do not pollute citations, provenance, or completeness
      - active superseders' sources, anchor drift, and provenance are folded in
    """
    active_cites: List[Dict[str, Any]] = []
    unresolved: List[Dict[str, Any]] = []
    min_rank: Optional[int] = None
    any_drift = False

    for sup in sup_list:
        sup_vault = sup.get("vault")
        sup_note = sup.get("note")
        sup_line_id = sup.get("line_id")
        sup_checksum = sup.get("checksum")
        if not (
            isinstance(sup_vault, str)
            and isinstance(sup_note, str)
            and isinstance(sup_line_id, str)
            and _LINE_ID_RE.fullmatch(sup_line_id)
            and isinstance(sup_checksum, str)
            and _CHECKSUM_RE.fullmatch(sup_checksum)
        ):
            unresolved.append(
                {
                    "vault": loc["vault"],
                    "note": loc["note"],
                    "line_id": loc["line_id"],
                    "unverified_superseder": True,
                }
            )
            continue

        sup_obs: Optional[Dict[str, Any]] = None
        if sup_vault == loc["vault"] and sup_note == loc["note"]:
            if sup_checksum != loc.get("checksum"):
                if isinstance(reader, RequestBatchReader):
                    reader.invalidate(reason="revision")
                unresolved.append(
                    {
                        "vault": sup_vault,
                        "note": sup_note,
                        "line_id": sup_line_id,
                        "checksum_mismatch": True,
                    }
                )
                continue
            sup_obs = _find_obs_line(body, sup_line_id)
        elif reader is not None:
            sup_ref = EvidenceRef(vault=sup_vault, note=sup_note, line_id=sup_line_id)
            sup_read = reader.read_ref(sup_ref)
            if sup_read.visible and sup_read.body is not None:
                fetched_cs = sup_read.body.get("loc", {}).get("checksum")
                if fetched_cs != sup_checksum:
                    # Target note changed relative to the supersession pointer:
                    # invalidate batch reader (bumping generation for retry) and
                    # flag mismatch so mixed checksums are never returned.
                    if isinstance(reader, RequestBatchReader):
                        reader.invalidate(reason="revision")
                    unresolved.append(
                        {
                            "vault": sup_vault,
                            "note": sup_note,
                            "line_id": sup_line_id,
                            "checksum_mismatch": True,
                        }
                    )
                    continue
                sup_obs = _find_obs_line(sup_read.body, sup_line_id)

        if sup_obs is None:
            unresolved.append(
                {
                    "vault": sup_vault,
                    "note": sup_note,
                    "line_id": sup_line_id,
                    "unverified_superseder": True,
                }
            )
            continue

        sup_valid = sup_obs.get("valid")
        if not (isinstance(sup_valid, dict) and "from" in sup_valid):
            unresolved.append(
                {
                    "vault": sup_vault,
                    "note": sup_note,
                    "line_id": sup_line_id,
                    "missing_validity": True,
                }
            )
            continue
        sup_start = _parse_note_date(sup_valid["from"])
        sup_end = _parse_note_date(sup_valid["to"]) if "to" in sup_valid else None
        if sup_end is not None and sup_end < sup_start:
            # Withdrawn superseder does not apply.
            continue
        if effective_day < sup_start:
            # Future-dated replacement does not apply on `effective_day`.
            continue
        if sup_end is not None and effective_day >= sup_end:
            # Expired replacement does not apply on `effective_day`.
            continue

        active_cites.append(_citation_of_loc(sup_obs["loc"]))
        for src in sup_obs.get("sources", []):
            if src.get("resolved") is not True:
                unresolved.append(
                    {
                        "vault": sup_vault,
                        "note": sup_note,
                        "line_id": sup_line_id,
                        "unresolved_source": src.get("target"),
                    }
                )
        if any(anchor.get("drift") != "none" for anchor in sup_obs.get("anchors", [])):
            any_drift = True
        sup_rank = _PROVENANCE_RANK.get(sup_obs.get("provenance"), 0)
        min_rank = sup_rank if min_rank is None else min(min_rank, sup_rank)

    return active_cites, unresolved, min_rank, any_drift


def _evaluate_observation(
    body: Dict[str, Any],
    obs: Dict[str, Any],
    effective_day: date,
    *,
    role_prefix: str,
    effective_vaults: Optional[frozenset[str]] = None,
    reader: Optional[RequestBatchReader | DirectEvidenceReader] = None,
) -> Tuple[List[str], List[Dict[str, Any]], List[Dict[str, Any]], int, bool]:
    """Evaluate one visible observation line at `effective_day`.

    Evaluates temporal validity, server-resolved `superseded_by` pointers
    (filtered to `effective_vaults`, validating active superseders for temporal
    validity, checksum consistency, provenance, sources, and drift), and
    same-note `[contradiction]` lines targeting this note and `line_id`.
    Cross-note `[contradiction]` discovery requires `links(kind=["relation"])`
    and is outside `read`-only batching.

    Returns:
      (negative_reasons, superseded_citations, unresolved_refs, provenance_rank, has_drift)
    """
    negative_reasons: List[str] = []
    superseded_cites: List[Dict[str, Any]] = []
    unresolved_refs: List[Dict[str, Any]] = []

    loc = obs["loc"]
    line_id = loc["line_id"]
    loc_lines = loc.get("lines")
    line_no = loc_lines[0] if isinstance(loc_lines, list) and loc_lines else None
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
    if not raw_sup_list and line_no is not None:
        for entry in body.get("superseded", []):
            if entry.get("line") == line_no:
                raw_sup_list.extend(entry.get("by", []))
    if effective_vaults is not None:
        sup_list = [s for s in raw_sup_list if s.get("vault") in effective_vaults]
    else:
        sup_list = raw_sup_list

    superseded_active = False
    valid = obs.get("valid")
    if isinstance(valid, dict) and "from" in valid:
        start = _parse_note_date(valid["from"])
        end = _parse_note_date(valid["to"]) if "to" in valid else None
        if end is not None and end < start:
            if sup_list:
                superseded_active = True
                negative_reasons.append(f"{role_prefix}_superseded")
            else:
                negative_reasons.append(f"{role_prefix}_withdrawn")
        elif effective_day < start:
            negative_reasons.append(f"{role_prefix}_not_yet_effective")
        elif end is not None and effective_day >= end:
            if sup_list:
                superseded_active = True
                negative_reasons.append(f"{role_prefix}_superseded")
            else:
                negative_reasons.append(f"{role_prefix}_expired")
        elif sup_list and end is None:
            superseded_active = True
            negative_reasons.append(f"{role_prefix}_superseded")
    else:
        # Undated observations lack temporal applicability and are always
        # classified as missing_data rather than an affirmative negative.
        # Do not attach unvalidated superseding pointers as verified citations.
        unresolved_refs.append(
            {
                "vault": loc["vault"],
                "note": loc["note"],
                "line_id": line_id,
                "missing_validity": True,
            }
        )

    if superseded_active:
        active_sup_cites, sup_unres, sup_rank, sup_drift = _validate_superseding_lines(
            body, loc, sup_list, effective_day, reader=reader
        )
        superseded_cites.extend(active_sup_cites)
        unresolved_refs.extend(sup_unres)
        if sup_rank is not None:
            prov_rank = min(prov_rank, sup_rank)
        has_drift = has_drift or sup_drift
        if not active_sup_cites and not sup_unres:
            # All superseders were future-dated or withdrawn; if the line had no
            # active superseder yet, fall back to expired when past `valid.to`.
            negative_reasons = [r for r in negative_reasons if r != f"{role_prefix}_superseded"]
            if isinstance(valid, dict) and "to" in valid:
                end_day = _parse_note_date(valid["to"])
                start_day = _parse_note_date(valid["from"])
                if end_day < start_day:
                    negative_reasons.append(f"{role_prefix}_withdrawn")
                elif effective_day >= end_day:
                    negative_reasons.append(f"{role_prefix}_expired")

    # Check if this observation itself is a contradiction or contradicted by an
    # active, dated, same-note contradiction observation targeting this note.
    if obs.get("category") == "contradiction":
        negative_reasons.append(f"{role_prefix}_contradiction")

    note_aliases = _note_target_aliases(body)
    for other in body.get("lines", []):
        if other.get("category") != "contradiction":
            continue
        other_valid = other.get("valid")
        if not (isinstance(other_valid, dict) and "from" in other_valid):
            # Undated contradictions do not establish an active negative ruling.
            continue
        other_start = _parse_note_date(other_valid["from"])
        other_end = (
            _parse_note_date(other_valid["to"]) if "to" in other_valid else None
        )
        if other_end is not None and other_end < other_start:
            continue
        if effective_day < other_start or (
            other_end is not None and effective_day >= other_end
        ):
            continue
        other_sup = [
            s
            for s in (other.get("superseded_by") or [])
            if effective_vaults is None or s.get("vault") in effective_vaults
        ]
        if other_sup and other_end is None:
            active_other_sup, other_sup_unres, _, _ = _validate_superseding_lines(
                body, other["loc"], other_sup, effective_day, reader=reader
            )
            if other_sup_unres:
                unresolved_refs.extend(other_sup_unres)
                continue
            if active_other_sup:
                continue

        matched_pointer = False
        for ptr in other.get("pointers", []):
            target = ptr.get("target")
            target_matches = (
                isinstance(target, str) and target.lower() in note_aliases
            )
            if (
                ptr.get("type") == "contradicts"
                and ptr.get("resolved") is True
                and ptr.get("line_id") == line_id
                and target_matches
            ):
                matched_pointer = True
                break
        if not matched_pointer:
            continue

        # Validate the contradicting evidence's own sources, anchors, and provenance.
        other_loc = other["loc"]
        other_unresolved = [
            {
                "vault": other_loc["vault"],
                "note": other_loc["note"],
                "line_id": other_loc["line_id"],
                "unresolved_source": src.get("target"),
            }
            for src in other.get("sources", [])
            if src.get("resolved") is not True
        ]
        if other_unresolved:
            unresolved_refs.extend(other_unresolved)
        other_drift = any(
            anchor.get("drift") != "none" for anchor in other.get("anchors", [])
        )
        has_drift = has_drift or other_drift
        other_rank = _PROVENANCE_RANK.get(other.get("provenance"), 0)
        prov_rank = min(prov_rank, other_rank)
        negative_reasons.append(f"{role_prefix}_contradicted")
        superseded_cites.append(_citation_of_loc(other_loc))

    return negative_reasons, superseded_cites, unresolved_refs, prov_rank, has_drift


def _evaluate_once(
    reader: RequestBatchReader | DirectEvidenceReader,
    spec: DecisionCheckSpec,
    effective_day: date,
) -> DecisionOutcome:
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
                reader=reader,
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
                reader=reader,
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
        if any_drift and effective_rank > 2:
            effective_rank = 2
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


def evaluate_decision(
    reader: RequestBatchReader | DirectEvidenceReader,
    spec: DecisionCheckSpec,
    *,
    max_status_retries: int = 2,
    _restore_context: bool = True,
) -> DecisionOutcome:
    """Evaluate one DecisionCheckSpec using RequestBatchReader or DirectEvidenceReader.

    Per-spec `scope` can only narrow (never widen) `reader.caller_scope`, and any
    temporary per-spec `scope` or `revision` override is restored on exit so it
    cannot escape into subsequent direct reads.

    In `verify_revision="status"` mode, brackets the decision's reads with live
    `status` verification and generation tracking: if the snapshot's revision,
    identity, or invalidation generation changes before or during the decision
    check, the cache is invalidated and the decision is retried cleanly (up to
    `max_status_retries`). Even in `verify_revision="snapshot"` mode, detected
    in-flight checksum drift triggers a bounded retry so mixed-checksum results
    are never returned.
    """
    if type(max_status_retries) is not int or max_status_retries < 0:
        raise ValueError(
            f"max_status_retries must be a non-negative integer, got {max_status_retries!r}"
        )
    effective_day = _parse_iso_day(spec.effective_date)
    caller_scope = reader.caller_scope
    caller_revision = reader.caller_revision
    target_scope = _intersect_scopes(caller_scope, spec.scope)
    target_revision = (
        spec.revision if spec.revision is not None else caller_revision
    )
    restore_needed = _restore_context and (
        (target_scope != caller_scope) or (target_revision != caller_revision)
    )

    if isinstance(reader, RequestBatchReader):
        try:
            reader.begin_check(
                scope=target_scope,
                effective_date=spec.effective_date,
                revision=target_revision,
                probe_status=False,
                _temporary=True,
            )
            with reader._decision_bracket():
                for attempt in range(max_status_retries + 1):
                    before_snapshot = reader.snapshot
                    before_gen = reader.generation
                    outcome = _evaluate_once(reader, spec, effective_day)
                    if reader.verify_revision == "status":
                        after_reasons = reader.refresh_snapshot()
                        snapshot_changed = bool(after_reasons) or reader.snapshot != before_snapshot
                        gen_changed = reader.generation != before_gen
                    else:
                        snapshot_changed = False
                        gen_changed = reader.generation != before_gen
                    if not snapshot_changed and not gen_changed:
                        return outcome
                    if attempt == max_status_retries:
                        # Persistent cross-note checksum mismatch with a stable snapshot
                        # converges to the same `missing_data` outcome as DirectEvidenceReader.
                        if not snapshot_changed and outcome.outcome == "missing_data":
                            return outcome
                        raise RuntimeError(
                            f"snapshot changed during decision check {spec.decision_id}"
                        )
        finally:
            if restore_needed:
                if reader.is_verified:
                    reader.update_context(
                        scope=caller_scope,
                        revision=caller_revision,
                        probe_status=False,
                        _temporary=True,
                    )
                else:
                    reader.reset_temporary_context()
        raise AssertionError("unreachable")

    try:
        reader.update_context(
            scope=target_scope,
            effective_date=spec.effective_date,
            revision=target_revision,
            _temporary=True,
        )
        return _evaluate_once(reader, spec, effective_day)
    finally:
        if restore_needed:
            if reader.is_verified:
                reader.update_context(
                    scope=caller_scope,
                    revision=caller_revision,
                    probe_status=False,
                    _temporary=True,
                )
            else:
                reader.reset_temporary_context()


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
    """Run a batch of decision checks through a request-local RequestBatchReader.

    Preserves compatible per-spec scope/revision overrides across consecutive
    specs in the batch (avoiding spurious cache thrashing when every spec shares
    the same narrowed scope) and clears all request-local state on exit.
    """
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
        outcomes = [
            evaluate_decision(reader, spec, _restore_context=False) for spec in specs
        ]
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
