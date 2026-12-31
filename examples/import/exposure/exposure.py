#!/usr/bin/env python3
"""Read-only exposure preview for an import plan from `examples/import/plan`.

Shows which private filenames and source titles would become searchable by a
destination vault's readers, separating existing shared entries, proposed additions,
and unresolved audience. With `--shareable`, emits a count-only report with no names,
paths, titles, or checksums (including in stderr diagnostics). Never copies files,
acquires locks, or broadens access.

Python 3.11 or later, standard library only.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import unicodedata

from audience import AudienceResult, parse_chain, resolve_audience
from titles import (
    MAX_NOTE_BYTES,
    VaultNote,
    VaultScan,
    directories_overlap_fd,
    open_plain_directory,
    parse_title,
    read_regular_file_at,
    reject_parent_traversal,
    scan_vault_notes_fd,
    stat_entry_at,
)

PLAN_VERSION = 1
MAX_PLAN_BYTES = 64 * 1024 * 1024
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_VALID_STATUSES = frozenset({"copy", "identical", "changed", "case_collision", "blocked"})
_VALID_EXISTING = frozenset({"identical", "changed", "blocked"})
_KNOWN_IGNORED_REASONS = frozenset(
    {
        "symlink",
        "hidden_directory",
        "not_regular",
        "not_markdown",
        "oversize",
        "non_utf8_name",
        "unreadable",
        "unreadable_entry",
    }
)
_REFUSED_STATUSES = ("changed", "case_collision", "blocked")


class ExposureInputError(ValueError):
    """Input validation error carrying both a local detail and a metadata-free shareable message."""

    def __init__(self, detail: str, shareable_message: str) -> None:
        super().__init__(detail)
        self.shareable_message = shareable_message


def _unsafe_in_a_path(ch: str) -> bool:
    """Match `exo_write::chars::unsafe_in_a_path` (control and format characters)."""
    cat = unicodedata.category(ch)
    return cat in ("Cc", "Cf") or ch in ("\0", "/", "\\")


def _is_strict_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _reject_json_constant(token: str) -> object:
    raise ExposureInputError(f"the plan contains nonstandard JSON constant {token!r}", "invalid plan")


def _validate_json_scalars(value: object) -> None:
    """Reject unpaired UTF-16 surrogates in decoded JSON strings (matching Rust serde_json)."""
    if isinstance(value, str):
        try:
            value.encode("utf-8", errors="strict")
        except UnicodeEncodeError as exc:
            raise ExposureInputError("the plan contains an invalid Unicode surrogate", "invalid plan") from exc
    elif isinstance(value, list):
        for item in value:
            _validate_json_scalars(item)
    elif isinstance(value, dict):
        for k, v in value.items():
            _validate_json_scalars(k)
            _validate_json_scalars(v)


def _no_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Reject duplicate JSON object keys (stricter than Rust Serde, which rejects duplicate
    recognized fields while ignoring unknown fields).
    """
    out: dict[str, object] = {}
    for key, val in pairs:
        if key in out:
            raise ExposureInputError(f"the plan contains duplicate key {key!r}", "invalid plan")
        out[key] = val
    return out


@dataclass(frozen=True)
class PlannedFile:
    source: str
    destination: str
    size: int
    sha256: str
    status: str
    reason: str | None
    existing: str | None


@dataclass(frozen=True)
class IgnoredEntry:
    source: str
    reason: str
    source_hex: str | None


@dataclass(frozen=True)
class Plan:
    subtree: str
    files: list[PlannedFile]
    ignored: list[IgnoredEntry]
    ambiguous_titles: list[list[str]] | None


def parse_plan(text: str) -> Plan:
    """Parse and strictly validate a version-1 JSON plan from `examples/import/plan`."""
    try:
        raw = json.loads(
            text,
            object_pairs_hook=_no_duplicate_keys,
            parse_constant=_reject_json_constant,
        )
    except ExposureInputError:
        raise
    except (ValueError, TypeError, RecursionError) as exc:
        raise ExposureInputError(f"the plan is not valid JSON: {exc}", "invalid plan") from exc
    _validate_json_scalars(raw)
    if not isinstance(raw, dict):
        raise ExposureInputError("the plan must be a JSON object", "invalid plan")

    version = raw.get("version")
    if not _is_strict_int(version):
        raise ExposureInputError("the plan is missing integer version", "invalid plan")
    if version != PLAN_VERSION:
        raise ExposureInputError(
            f"the plan has version {version}; this program reads version {PLAN_VERSION}",
            "unsupported plan version",
        )

    subtree = raw.get("subtree")
    if not isinstance(subtree, str) or not subtree.startswith("sources/"):
        raise ExposureInputError("the plan subtree must start with 'sources/'", "invalid plan")
    name = subtree[len("sources/") :]
    if (
        not name.strip()
        or len(name.encode("utf-8")) > 255
        or name.startswith(".")
        or any(_unsafe_in_a_path(ch) for ch in name)
    ):
        raise ExposureInputError(
            f"the plan subtree {subtree!r} must be sources/<one visible directory name>",
            "invalid plan",
        )

    raw_files = raw.get("files")
    if not isinstance(raw_files, list):
        raise ExposureInputError("the plan is missing a files array", "invalid plan")
    files: list[PlannedFile] = []
    seen_sources: set[str] = set()
    for item in raw_files:
        if not isinstance(item, dict):
            raise ExposureInputError("each entry in files must be an object", "invalid plan")
        source = item.get("source")
        destination = item.get("destination")
        size = item.get("size")
        sha256 = item.get("sha256")
        status = item.get("status")
        reason = item.get("reason")
        existing = item.get("existing")

        if not isinstance(source, str) or not source or "\0" in source:
            raise ExposureInputError(f"invalid source path in plan: {source!r}", "invalid plan")
        if "/" in source:
            dirs, note = source.rsplit("/", 1)
            dir_parts = dirs.split("/")
            if any(not part or part.startswith(".") for part in dir_parts):
                raise ExposureInputError(
                    f"invalid directory segment in source path: {source!r}", "invalid plan"
                )
        else:
            note = source
        if not note.endswith(".md") or note in (".", ".."):
            raise ExposureInputError(f"plan source {source!r} is not a Markdown note", "invalid plan")
        if destination != f"{subtree}/{source}":
            raise ExposureInputError(
                f"plan destination {destination!r} does not match {subtree}/{source}",
                "invalid plan",
            )
        if not _is_strict_int(size) or size < 0 or size > MAX_NOTE_BYTES:
            raise ExposureInputError(f"plan file {source!r} has invalid size", "invalid plan")
        if not isinstance(sha256, str) or not _HEX64_RE.fullmatch(sha256):
            raise ExposureInputError(f"plan file {source!r} has invalid sha256", "invalid plan")
        if not isinstance(status, str) or status not in _VALID_STATUSES:
            raise ExposureInputError(f"plan file {source!r} has unknown status {status!r}", "invalid plan")
        if reason is not None and not isinstance(reason, str):
            raise ExposureInputError(f"plan file {source!r} has non-string reason", "invalid plan")
        if existing is not None and (not isinstance(existing, str) or existing not in _VALID_EXISTING):
            raise ExposureInputError(
                f"plan file {source!r} has unknown existing status {existing!r}", "invalid plan"
            )
        if source in seen_sources:
            raise ExposureInputError(f"plan names {source!r} twice", "invalid plan")
        seen_sources.add(source)
        files.append(
            PlannedFile(
                source=source,
                destination=destination,
                size=size,
                sha256=sha256,
                status=status,
                reason=reason,
                existing=existing,
            )
        )

    raw_ignored = raw.get("ignored")
    if not isinstance(raw_ignored, list):
        raise ExposureInputError("the plan is missing an ignored array", "invalid plan")
    ignored: list[IgnoredEntry] = []
    for item in raw_ignored:
        if not isinstance(item, dict):
            raise ExposureInputError("each entry in ignored must be an object", "invalid plan")
        source = item.get("source")
        reason = item.get("reason")
        source_hex = item.get("source_hex")
        if not isinstance(source, str) or not isinstance(reason, str):
            raise ExposureInputError("each ignored entry must have string source and reason", "invalid plan")
        if source_hex is not None and not isinstance(source_hex, str):
            raise ExposureInputError("ignored source_hex must be a string when present", "invalid plan")
        ignored.append(IgnoredEntry(source=source, reason=reason, source_hex=source_hex))

    ambiguous_titles: list[list[str]] | None
    if "ambiguous_titles" not in raw:
        ambiguous_titles = None
    else:
        raw_ambiguous = raw["ambiguous_titles"]
        if not isinstance(raw_ambiguous, list) or not all(
            isinstance(group, list) and all(isinstance(p, str) for p in group) for group in raw_ambiguous
        ):
            raise ExposureInputError("plan ambiguous_titles must be a list of string lists", "invalid plan")
        ambiguous_titles = [list(group) for group in raw_ambiguous]

    return Plan(subtree=subtree, files=files, ignored=ignored, ambiguous_titles=ambiguous_titles)


def _fold(path: str) -> str:
    """Match `examples/import/main.rs::fold` (NFD -> lower -> upper -> lower -> NFD)."""
    s = unicodedata.normalize("NFD", path)
    s = s.lower().upper().lower()
    return unicodedata.normalize("NFD", s)


def _unfoldable(text: str) -> bool:
    """Whether `text` holds a character this Python's Unicode tables do not know. Its case
    is then unknown here, while the planner's newer tables may fold it onto another name."""
    return any(unicodedata.category(ch) == "Cn" for ch in text)


def _fold_shape(name: str) -> str | tuple[str, str]:
    """The fold of one path component, or what is certain of it: the folded text before its
    first unknown character and after its last. Combining marks next to an unknown character
    are left out, because a newer table may order them differently."""
    unknown = [i for i, ch in enumerate(name) if unicodedata.category(ch) == "Cn"]
    if not unknown:
        return _fold(name).replace("\u03c2", "\u03c3")
    head = _fold(name[: unknown[0]]).replace("\u03c2", "\u03c3")
    tail = _fold(name[unknown[-1] + 1 :]).replace("\u03c2", "\u03c3")
    while head and unicodedata.combining(head[-1]):
        head = head[:-1]
    while tail and unicodedata.combining(tail[0]):
        tail = tail[1:]
    return head, tail


def _may_fold_alike(a: str, b: str) -> bool:
    """Whether newer Unicode tables could fold the paths `a` and `b` to one spelling. Exact
    for names this Python knows, and never False for a pair that the planner folds alike."""
    parts_a, parts_b = a.split("/"), b.split("/")
    if len(parts_a) != len(parts_b):
        return False
    for name_a, name_b in zip(parts_a, parts_b):
        shape_a, shape_b = _fold_shape(name_a), _fold_shape(name_b)
        if isinstance(shape_a, str) and isinstance(shape_b, str):
            alike = shape_a == shape_b
        elif isinstance(shape_a, str) or isinstance(shape_b, str):
            whole, (head, tail) = (shape_a, shape_b) if isinstance(shape_a, str) else (shape_b, shape_a)
            alike = len(whole) >= len(head) + len(tail) and whole.startswith(head) and whole.endswith(tail)
        else:
            (head_a, tail_a), (head_b, tail_b) = shape_a, shape_b
            alike = (head_a.startswith(head_b) or head_b.startswith(head_a)) and (
                tail_a.endswith(tail_b) or tail_b.endswith(tail_a)
            )
        if not alike:
            return False
    return True


def _uncertain_spelling(dest: str, known_names: list[str], unfoldable_names: list[str]) -> tuple[str, str] | None:
    """A prefix of `dest` and another name that newer Unicode tables might fold alike, or None.

    A name this Python folds is compared with the names it cannot fold; a name it cannot
    fold, with every name."""
    for prefix in _prefixes(dest):
        others = [*known_names, *unfoldable_names] if _unfoldable(prefix) else unfoldable_names
        for other in others:
            if other != prefix and _may_fold_alike(prefix, other):
                return prefix, other
    return None


def _prefixes(path: str) -> list[str]:
    parts = path.split("/")
    return ["/".join(parts[: i + 1]) for i in range(len(parts))]


def _compare_vault_entry(
    path: str,
    planned: PlannedFile,
    vault_entries: dict[str, str],
    vault_by_path: dict[str, VaultNote],
) -> str | None:
    kind = vault_entries.get(path)
    if kind is None:
        return None
    if kind == "note":
        note = vault_by_path.get(path)
        if note is not None and note.sha256 == planned.sha256 and note.size == planned.size:
            return "identical"
        return "changed"
    if kind == "oversize":
        return "changed"
    return "blocked"


def _destination_status_live(
    planned: PlannedFile,
    vault_fd: int,
    vault_entries: dict[str, str],
    vault_by_path: dict[str, VaultNote],
    incomplete_dirs: frozenset[str],
    vault_abs_bytes_len: int | None = None,
    path_max: int | None = None,
) -> tuple[str, str | None]:
    """Mirror `examples/import/main.rs::destination_status` along the candidate's own prefixes."""
    dest = planned.destination
    incomplete = "." in incomplete_dirs

    for prefix in _prefixes(dest):
        kind = vault_entries.get(prefix)
        if kind is None:
            if incomplete:
                break
            if (
                vault_abs_bytes_len is not None
                and path_max is not None
                and vault_abs_bytes_len + 1 + len(prefix.encode("utf-8")) >= path_max
            ):
                return "blocked", f"cannot check {prefix}"
            st, err = stat_entry_at(vault_fd, prefix)
            if err == "missing":
                continue
            if err is None and st is not None:
                return "case_collision", f"{prefix} resolves to another spelling"
            return "blocked", f"cannot check {prefix}"
        if kind == "directory" and prefix != dest:
            if prefix in incomplete_dirs:
                incomplete = True
            continue
        if kind in ("note", "oversize") and prefix == dest:
            if incomplete:
                break
            return _compare_vault_entry(dest, planned, vault_entries, vault_by_path) or "blocked", None
        why = f"incompatible entry at {prefix} ({kind})"
        if incomplete:
            why += " in an incomplete vault listing"
        return "blocked", why

    if incomplete:
        return "blocked", "incomplete vault listing"
    return "copy", None


def _classify_live_destination(
    planned: PlannedFile,
    vault_fd: int,
    vault_entries: dict[str, str],
    vault_by_path: dict[str, VaultNote],
    spellings: dict[str, set[str]],
    incomplete_dirs: frozenset[str] = frozenset(),
    vault_abs_bytes_len: int | None = None,
    path_max: int | None = None,
) -> tuple[str, str | None, str | None]:
    """Recompute planner classification against the live authorized vault.

    Mirrors `examples/import/main.rs::classify` so foreign-vault plan statuses and strings
    never leak and observable destination drift (new collisions, parent obstructions,
    deleted/changed files, or resolved refusals) is detected accurately.
    """
    dest = planned.destination
    status, reason = _destination_status_live(
        planned,
        vault_fd,
        vault_entries,
        vault_by_path,
        incomplete_dirs,
        vault_abs_bytes_len=vault_abs_bytes_len,
        path_max=path_max,
    )

    for prefix in _prefixes(dest):
        names = spellings.get(_fold(prefix))
        if names:
            others = sorted(name for name in names if name != prefix)
            if others:
                collision = f"{prefix} conflicts with {others[0]}"
                if status == "blocked" and reason:
                    reason = f"{collision} ({reason})"
                else:
                    reason = collision
                status = "case_collision"
                break

    existing = (
        _compare_vault_entry(dest, planned, vault_entries, vault_by_path)
        if status in ("blocked", "case_collision")
        else None
    )
    return status, reason, existing


def _read_planned_title(
    collection_fd: int,
    planned: PlannedFile,
    refuse_managed: bool = False,
    served_only: bool = False,
) -> tuple[str | None, str | None, str]:
    """Read `planned.source` relative to `collection_fd`, verify checksum, and parse title."""
    raw, err = read_regular_file_at(
        collection_fd,
        planned.source,
        MAX_NOTE_BYTES,
        refuse_managed=refuse_managed,
        served_only=served_only,
    )
    if raw is None:
        return None, None, err or "unreadable_source_file"
    if len(raw) != planned.size or hashlib.sha256(raw).hexdigest() != planned.sha256:
        return None, None, "stale_plan"
    title, title_source = parse_title(planned.destination, raw)
    return title, title_source, "ok"


def _audience_dict(audience: AudienceResult) -> dict:
    readers: dict | None = None
    if audience.known_readers is not None:
        readers = {
            "people": audience.known_readers.people,
            "agents": audience.known_readers.agents,
            "delegated_agents": [
                {
                    "agent": item.agent,
                    "owner": item.owner,
                    "acting_for": item.acting_for,
                }
                for item in audience.known_readers.delegated_agents
            ],
        }
    return {
        "vault_id": audience.vault_id,
        "vault_kind": audience.vault_kind,
        "audience_status": audience.audience_status,
        "audience_kind": audience.audience_kind,
        "known_readers": readers,
        "unresolved_reasons": audience.unresolved_reasons,
        "unresolved_details": audience.unresolved_details,
        "policy_source": audience.policy_source,
        "caller_chain": audience.caller_chain,
    }


def _existing_entry_dict(
    note: VaultNote,
    subtree: str,
    live_status_by_dest: dict[str, str],
) -> dict:
    live_status = live_status_by_dest.get(note.vault_path)
    if live_status is None:
        relation = "vault_only"
    elif live_status == "identical":
        relation = "identical_in_plan"
    elif live_status == "changed":
        relation = "changed_in_plan"
    else:
        relation = f"{live_status}_in_plan"
    return {
        "vault_path": note.vault_path,
        "filename": note.filename,
        "title": note.title,
        "title_source": note.title_source,
        "in_plan_subtree": note.vault_path.startswith(subtree + "/"),
        "plan_relation": relation,
    }


def _limitations(audience: AudienceResult) -> list[str]:
    notes = [
        "Read-only static preview: writes no destination or collection files, takes no lock, and does not sync or copy.",
        "Full note bytes are read locally to verify plan checksums and extract titles; note bodies are omitted from all output.",
        "Local access rules are not an OS lock: anyone who can read the vault files on disk can read imported notes.",
        "Team and organisation audiences reflect exograph.toml at preview time; later membership changes alter who can read shared vaults.",
    ]
    if audience.hosted_mode_configured or audience.credentials_present:
        notes.append(
            "Hosted credentials and remote deployments are outside this local file check; confirm active credentials separately."
        )
    if audience.audience_status == "unresolved":
        notes.append(
            "Audience is unresolved: do not treat this destination as private until the root configuration and readers are verified."
        )
    return notes


def build_report(
    plan: Plan,
    collection: Path,
    vault: Path,
    explicit_root: Path | None = None,
    caller_chain: list[tuple[str, str]] | None = None,
) -> dict:
    """Build the full local exposure report (contains paths and titles; keep private).

    Without a caller the collection is read as the person running the program, like the
    planner. With one, `resolve_audience` opens it, and only within the caller's reach.
    """
    collection_fd: int | None = None
    try:
        reject_parent_traversal(collection)
        reject_parent_traversal(vault)
        if explicit_root is not None:
            reject_parent_traversal(explicit_root)
        if caller_chain is None:
            collection_fd = open_plain_directory(collection)
    except ValueError as exc:
        raise ExposureInputError(str(exc), "invalid directory") from exc

    vault_fd: int | None = None
    try:
        try:
            audience = resolve_audience(
                vault,
                explicit_root=explicit_root,
                caller_chain=caller_chain,
                source_dir=collection if caller_chain is not None else None,
            )
        except ValueError as exc:
            raise ExposureInputError(str(exc), "invalid directory") from exc
        vault_fd = audience.vault_fd
        if audience.source_fd is not None:
            collection_fd = audience.source_fd

        missing_reasons: set[str] = set()
        if audience.audience_status == "unresolved":
            missing_reasons.add("unresolved_audience")
        if any(item.reason in ("unreadable", "unreadable_entry") for item in plan.ignored):
            missing_reasons.add("incomplete_source_plan")

        excluded = [
            {
                "source": item.source,
                "reason": item.reason,
                **({"source_hex": item.source_hex} if item.source_hex is not None else {}),
            }
            for item in plan.ignored
        ]

        destination_info = _audience_dict(audience)
        destination_info["subtree"] = plan.subtree

        # Access denied: suppress ALL destination-derived plan metadata and never touch `vault`.
        if not audience.vault_access_allowed:
            missing_reasons.add("access_denied")
            return {
                "version": 1,
                "mode": "local",
                "read_only": True,
                "destination": destination_info,
                "completeness": {
                    "complete": False,
                    "missing_data_reasons": sorted(missing_reasons),
                },
                "planned_files_total": len(plan.files),
                "existing_shared_entries": None,
                "existing_personal_entries": None,
                "existing_unresolved_entries": None,
                "observed_existing_entries": None,
                "proposed_additions": None,
                "already_present": None,
                "refused": None,
                "excluded": excluded,
                "ambiguous_titles": None,
                "unresolved_audience": {
                    "reasons": audience.unresolved_reasons,
                    "details": audience.unresolved_details,
                    "proposed_additions": None,
                    "existing_entries": None,
                },
                "limitations": _limitations(audience),
            }

        # Only open `vault` directly by pathname for genuine standalone/unmanaged directories
        # (no caller authorization and no bound root_fd). Never reopen a root-managed vault.
        if vault_fd is None:
            if caller_chain is not None:
                raise ExposureInputError("vault descriptor missing after authorization", "invalid directory")
            try:
                vault_fd = open_plain_directory(vault)
            except ValueError as exc:
                raise ExposureInputError(str(exc), "invalid directory") from exc
        if collection_fd is None:
            raise ExposureInputError("collection descriptor missing after authorization", "invalid directory")

        if directories_overlap_fd(collection_fd, vault_fd):
            raise ExposureInputError(
                "use separate, non-overlapping collection and vault directories",
                "invalid directory",
            )

        vault_abs_str = str(vault if vault.is_absolute() else (Path(os.getcwd()) / vault))
        vault_abs_bytes_len = len(vault_abs_str.encode("utf-8", errors="surrogateescape"))
        try:
            path_max = os.pathconf(vault_fd, "PC_PATH_MAX")
        except (OSError, ValueError, AttributeError):
            path_max = None

        try:
            vault_scan: VaultScan = scan_vault_notes_fd(
                vault_fd, abs_len=vault_abs_bytes_len, path_max=path_max
            )
        except ValueError as exc:
            raise ExposureInputError(str(exc), "invalid directory") from exc
        missing_reasons.update(vault_scan.missing_data_reasons)
        vault_complete = vault_scan.complete

        vault_by_path = {note.vault_path: note for note in vault_scan.notes}

        # Build live spellings and live title index from the authorized vault + plan candidates.
        spellings: dict[str, set[str]] = {}
        for vpath in vault_scan.entries:
            spellings.setdefault(_fold(vpath), set()).add(vpath)
        for planned in plan.files:
            for prefix in _prefixes(planned.destination):
                spellings.setdefault(_fold(prefix), set()).add(prefix)

        # Read and verify all candidate titles from `collection_fd`.
        candidate_titles: dict[str, tuple[str | None, str | None, str]] = {}
        all_titles_ok = True
        for planned in plan.files:
            title, title_source, title_status = _read_planned_title(
                collection_fd,
                planned,
                refuse_managed=caller_chain is not None,
                served_only=audience.source_managed,
            )
            candidate_titles[planned.source] = (title, title_source, title_status)
            if title_status != "ok":
                all_titles_ok = False
                missing_reasons.add(title_status)

        # Names this Python's Unicode tables cannot fold. Usually there are none.
        all_names = sorted({name for names in spellings.values() for name in names})
        unfoldable_names = [name for name in all_names if _unfoldable(name)]
        known_names = [name for name in all_names if not _unfoldable(name)] if unfoldable_names else []

        # Independently classify every planned file against the live authorized vault.
        live_classifications: dict[str, tuple[str, str | None, str | None]] = {}
        live_status_by_dest: dict[str, str] = {}
        stale_destination = False
        for planned in plan.files:
            live_status, live_reason, live_existing = _classify_live_destination(
                planned,
                vault_fd,
                vault_scan.entries,
                vault_by_path,
                spellings,
                incomplete_dirs=vault_scan.incomplete_dirs,
                vault_abs_bytes_len=vault_abs_bytes_len,
                path_max=path_max,
            )
            drifted = (
                live_status != planned.status
                or live_existing != planned.existing
                or live_reason != planned.reason
            )
            if unfoldable_names and live_status != "case_collision":
                # The planner may fold these names onto each other where this Python cannot.
                # Neither "copy" nor a collision can be shown, so the row is no addition, and
                # a collision in the plan is no sign that the destination has changed.
                doubt = _uncertain_spelling(planned.destination, known_names, unfoldable_names)
                if doubt is not None:
                    missing_reasons.add("unicode_fold_uncertain")
                    drifted = drifted and planned.status != "case_collision"
                    if live_status != "blocked":
                        live_status = "blocked"
                        live_reason = (
                            f"cannot tell whether {doubt[0]} conflicts with {doubt[1]}: "
                            f"Unicode {unicodedata.unidata_version} of this Python does not know every character"
                        )
                        live_existing = _compare_vault_entry(
                            planned.destination, planned, vault_scan.entries, vault_by_path
                        )
            live_classifications[planned.source] = (live_status, live_reason, live_existing)
            live_status_by_dest[planned.destination] = live_status
            if drifted:
                stale_destination = True

        # Independently compute live ambiguous title groups from authorized vault + verified candidates.
        live_ambiguous_titles: list[list[str]] | None = None
        if vault_complete and all_titles_ok:
            title_groups: dict[str, set[str]] = {}
            for note in vault_scan.notes:
                title_groups.setdefault(note.title.lower(), set()).add(note.vault_path)
            incoming_keys: set[str] = set()
            for planned in plan.files:
                title, _, _ = candidate_titles[planned.source]
                assert title is not None
                key = title.lower()
                incoming_keys.add(key)
                title_groups.setdefault(key, set()).add(planned.destination)
            live_ambiguous_titles = sorted(
                sorted(paths)
                for key, paths in title_groups.items()
                if len(paths) > 1 and key in incoming_keys
            )

        if plan.ambiguous_titles is None:
            missing_reasons.add("missing_ambiguous_titles")
            reported_ambiguous: list[list[str]] | None = None
        else:
            if live_ambiguous_titles is not None:
                norm_plan_ambig = sorted(sorted(group) for group in plan.ambiguous_titles)
                if norm_plan_ambig != live_ambiguous_titles:
                    stale_destination = True
                # Always report groups computed from the live authorized vault, never untrusted
                # paths that might have originated from a plan against another vault!
                reported_ambiguous = live_ambiguous_titles
            else:
                reported_ambiguous = None

        if stale_destination:
            missing_reasons.add("stale_destination_plan")

        ambiguous_paths = (
            {path for group in reported_ambiguous for path in group}
            if reported_ambiguous is not None
            else None
        )

        existing_all = [
            _existing_entry_dict(note, plan.subtree, live_status_by_dest)
            for note in vault_scan.notes
        ]
        existing_filenames: set[str] = set()
        existing_titles_exact: dict[str, list[str]] = {}
        existing_titles_lower: dict[str, list[str]] = {}
        for note in vault_scan.notes:
            existing_filenames.add(note.filename)
            existing_titles_exact.setdefault(note.title, []).append(note.vault_path)
            existing_titles_lower.setdefault(note.title.lower(), []).append(note.vault_path)

        if vault_complete:
            observed_existing: list[dict] | None = None
            if audience.audience_status == "unresolved":
                existing_shared: list[dict] | None = None
                existing_personal: list[dict] | None = None
                existing_unresolved: list[dict] | None = existing_all
            elif audience.audience_kind == "shared":
                existing_shared = existing_all
                existing_personal = []
                existing_unresolved = []
            else:
                existing_shared = []
                existing_personal = existing_all
                existing_unresolved = []
        else:
            observed_existing = existing_all
            if audience.audience_status == "unresolved":
                existing_shared = None
                existing_personal = None
                existing_unresolved = None
            elif audience.audience_kind == "shared":
                existing_shared = None
                existing_personal = []
                existing_unresolved = []
            else:
                existing_shared = []
                existing_personal = None
                existing_unresolved = []

        proposed_additions: list[dict] = []
        already_present: list[dict] = []
        refused: list[dict] = []

        for planned in plan.files:
            filename = planned.source.rsplit("/", 1)[-1]
            title, title_source, title_status = candidate_titles[planned.source]
            live_status, live_reason, live_existing = live_classifications[planned.source]

            # Bucket strictly by live authorized vault classification (never by untrusted
            # foreign-vault `planned.status`) so foreign-vault conflicts/matches never leak.
            if live_status == "copy":
                if title_status != "ok" or stale_destination:
                    new_filename: bool | None = None
                    new_title: bool | None = None
                    exact_matches: list[str] | None = None
                    ci_matches: list[str] | None = None
                else:
                    if filename in existing_filenames:
                        new_filename = False
                    elif vault_complete:
                        new_filename = True
                    else:
                        new_filename = None

                    assert title is not None
                    exact = existing_titles_exact.get(title, [])
                    ci_all = existing_titles_lower.get(title.lower(), [])
                    ci_only = [p for p in ci_all if p not in exact]
                    if exact:
                        new_title = False
                        exact_matches = list(exact)
                        ci_matches = ci_only
                    elif vault_complete:
                        new_title = True
                        exact_matches = []
                        ci_matches = ci_only
                    else:
                        new_title = None
                        exact_matches = None
                        ci_matches = ci_only or None

                proposed_additions.append(
                    {
                        "source": planned.source,
                        "destination": planned.destination,
                        "filename": filename,
                        "title": title,
                        "title_source": title_source,
                        "title_status": title_status,
                        "audience": audience.audience_kind,
                        "newly_discoverable_filename": new_filename,
                        "newly_discoverable_title": new_title,
                        "existing_title_matches": exact_matches,
                        "case_insensitive_title_matches": ci_matches,
                        "in_ambiguous_title_group": (
                            None
                            if (ambiguous_paths is None or stale_destination)
                            else (planned.destination in ambiguous_paths)
                        ),
                    }
                )
            elif live_status == "identical":
                already_present.append(
                    {
                        "source": planned.source,
                        "destination": planned.destination,
                        "filename": filename,
                        "title": title,
                        "title_source": title_source,
                        "title_status": title_status,
                        "audience": audience.audience_kind,
                    }
                )
            else:
                refused.append(
                    {
                        "source": planned.source,
                        "destination": planned.destination,
                        "filename": filename,
                        "status": live_status,
                        "reason": live_reason,
                        "existing": live_existing,
                        "title": title,
                        "title_source": title_source,
                        "title_status": title_status,
                    }
                )

        unresolved_audience: dict | None = None
        if audience.audience_status == "unresolved":
            unresolved_audience = {
                "reasons": audience.unresolved_reasons,
                "details": audience.unresolved_details,
                "proposed_additions": proposed_additions,
                "existing_entries": existing_unresolved,
            }

        return {
            "version": 1,
            "mode": "local",
            "read_only": True,
            "destination": destination_info,
            "completeness": {
                "complete": not missing_reasons,
                "missing_data_reasons": sorted(missing_reasons),
            },
            "planned_files_total": len(plan.files),
            "existing_shared_entries": existing_shared,
            "existing_personal_entries": existing_personal,
            "existing_unresolved_entries": existing_unresolved,
            "observed_existing_entries": observed_existing,
            "proposed_additions": proposed_additions,
            "already_present": already_present,
            "refused": refused,
            "excluded": excluded,
            "ambiguous_titles": reported_ambiguous,
            "unresolved_audience": unresolved_audience,
            "limitations": _limitations(audience),
        }
    finally:
        if collection_fd is not None:
            os.close(collection_fd)
        if vault_fd is not None:
            os.close(vault_fd)


def build_shareable_report(local_report: dict) -> dict:
    """Project a local report into a count-only shareable report with zero names or paths."""
    dest = local_report["destination"]
    comp = local_report["completeness"]
    missing = set(comp["missing_data_reasons"])
    readers = dest["known_readers"]
    known_reader_counts = (
        None
        if readers is None
        else {
            "people": len(readers["people"]),
            "agents": len(readers["agents"]),
            "delegated_agents": len(readers["delegated_agents"]),
        }
    )

    existing_shared = local_report["existing_shared_entries"]
    existing_personal = local_report["existing_personal_entries"]
    existing_unresolved = local_report["existing_unresolved_entries"]
    observed_existing = local_report["observed_existing_entries"]

    if "access_denied" in missing or "incomplete_vault_scan" in missing:
        existing_vault_total: int | None = None
    elif existing_shared is None and existing_personal is None and existing_unresolved is None:
        existing_vault_total = None
    else:
        existing_vault_total = (
            (len(existing_shared) if existing_shared is not None else 0)
            + (len(existing_personal) if existing_personal is not None else 0)
            + (len(existing_unresolved) if existing_unresolved is not None else 0)
        )

    observed_vault_count = len(observed_existing) if observed_existing is not None else None

    excluded = local_report["excluded"]
    excluded_by_reason: dict[str, int] = {}
    for item in excluded:
        reason = item["reason"] if item["reason"] in _KNOWN_IGNORED_REASONS else "other"
        excluded_by_reason[reason] = excluded_by_reason.get(reason, 0) + 1
    excluded_by_reason = dict(sorted(excluded_by_reason.items()))

    proposed = local_report["proposed_additions"]
    already_present = local_report["already_present"]
    refused = local_report["refused"]
    ambiguous = local_report["ambiguous_titles"]
    # A row whose spelling this Python cannot compare may be an addition or a refusal: the
    # counts of both are as unknown as after a change of the destination.
    stale_dest = "stale_destination_plan" in missing or "unicode_fold_uncertain" in missing

    if proposed is None or already_present is None or refused is None:
        proposed_count: int | None = None
        proposed_shared: int | None = None
        proposed_personal: int | None = None
        proposed_unresolved: int | None = None
        new_filenames_count: int | None = None
        new_titles_count: int | None = None
        title_unavailable: int | None = None
        already_present_count: int | None = None
        refused_count: int | None = None
        refused_by_status: dict[str, int] | None = None
        ambiguous_count: int | None = None
    else:
        audience_status = dest["audience_status"]
        audience_kind = dest["audience_kind"]
        if stale_dest:
            proposed_count = None
            proposed_shared = None
            proposed_personal = None
            proposed_unresolved = None
            already_present_count = None
            refused_count = None
            refused_by_status = None
        else:
            proposed_count = len(proposed)
            already_present_count = len(already_present)
            refused_count = len(refused)
            refused_by_status = {status: 0 for status in _REFUSED_STATUSES}
            for item in refused:
                if item["status"] in refused_by_status:
                    refused_by_status[item["status"]] += 1
            if audience_status == "unresolved":
                proposed_shared = None
                proposed_personal = None
                proposed_unresolved = len(proposed)
            elif audience_kind == "shared":
                proposed_shared = len(proposed)
                proposed_personal = 0
                proposed_unresolved = 0
            else:
                proposed_shared = 0
                proposed_personal = len(proposed)
                proposed_unresolved = 0

        all_planned_rows = [*proposed, *already_present, *refused]
        title_unavailable = sum(1 for item in all_planned_rows if item["title_status"] != "ok")
        inventory_incomplete = (
            stale_dest
            or "incomplete_vault_scan" in missing
            or "incomplete_source_plan" in missing
            or title_unavailable > 0
        )

        if inventory_incomplete or any(item["newly_discoverable_filename"] is None for item in proposed):
            new_filenames_count = None
        else:
            new_filenames_count = len(
                {item["filename"] for item in proposed if item["newly_discoverable_filename"]}
            )

        if inventory_incomplete or any(item["newly_discoverable_title"] is None for item in proposed):
            new_titles_count = None
        else:
            new_titles_count = len(
                {item["title"] for item in proposed if item["newly_discoverable_title"] and item["title"] is not None}
            )

        ambiguous_count = None if (ambiguous is None or stale_dest) else len(ambiguous)

    return {
        "version": 1,
        "mode": "shareable",
        "read_only": True,
        "destination": {
            "vault_kind": dest["vault_kind"],
            "audience_status": dest["audience_status"],
            "audience_kind": dest["audience_kind"],
            "known_reader_counts": known_reader_counts,
            "unresolved_reasons": list(dest["unresolved_reasons"]),
        },
        "completeness": {
            "complete": bool(comp["complete"]),
            "missing_data_reasons": list(comp["missing_data_reasons"]),
        },
        "counts": {
            "existing_vault_entries": existing_vault_total,
            "observed_existing_vault_entries": observed_vault_count,
            "existing_shared_entries": len(existing_shared) if existing_shared is not None else None,
            "existing_personal_entries": len(existing_personal) if existing_personal is not None else None,
            "existing_unresolved_entries": len(existing_unresolved) if existing_unresolved is not None else None,
            "planned_files_total": local_report["planned_files_total"],
            "proposed_additions": proposed_count,
            "proposed_additions_shared": proposed_shared,
            "proposed_additions_personal": proposed_personal,
            "proposed_additions_unresolved": proposed_unresolved,
            "newly_discoverable_filenames": new_filenames_count,
            "newly_discoverable_titles": new_titles_count,
            "title_unavailable": title_unavailable,
            "already_present": already_present_count,
            "refused": refused_count,
            "refused_by_status": refused_by_status,
            "excluded": len(excluded),
            "excluded_by_reason": excluded_by_reason,
            "ambiguous_title_groups": ambiguous_count,
        },
    }


def _display(value: str) -> str:
    """Escape terminal control characters and double backslashes for safe terminal output."""
    escaped = value.replace("\\", "\\\\")
    return "".join(ch if ch.isprintable() else repr(ch)[1:-1] for ch in escaped)


def _fmt_count(value: int | None) -> str:
    return "unknown (missing data)" if value is None else str(value)


def render_local_text(report: dict) -> str:
    lines: list[str] = []
    dest = report["destination"]
    comp = report["completeness"]

    lines.append("LOCAL EXPOSURE PREVIEW (read-only; keep private — contains paths and titles)")
    lines.append("")
    lines.append("== Destination & Audience ==")
    lines.append(f"  vault: {_display(dest['vault_id']) if dest['vault_id'] else 'unrecognized'}")
    lines.append(f"  vault_kind: {dest['vault_kind']}")
    lines.append(f"  subtree: {_display(dest['subtree'])}")
    lines.append(f"  audience_status: {dest['audience_status']}")
    lines.append(f"  audience_kind: {dest['audience_kind']}")
    lines.append(f"  policy_source: {dest['policy_source']}")
    if dest["caller_chain"]:
        lines.append("  caller_chain: " + " > ".join(_display(c) for c in dest["caller_chain"]))

    if dest["audience_status"] == "resolved":
        readers = dest["known_readers"]
        people = ", ".join(_display(p) for p in readers["people"]) or "none"
        agents = ", ".join(_display(a) for a in readers["agents"]) or "none"
        lines.append(f"  known_readers (people): {people}")
        lines.append(f"  known_readers (agents): {agents}")
        if readers["delegated_agents"]:
            lines.append("  delegated_agents:")
            for item in readers["delegated_agents"]:
                acting = ", ".join(_display(a) for a in item["acting_for"])
                lines.append(f"    - {_display(item['agent'])} (owner {_display(item['owner'])}; acting for {acting})")
        else:
            lines.append("  delegated_agents: none")
    else:
        lines.append("  WARNING: UNRESOLVED AUDIENCE — do not treat this destination as private.")
        for code, detail in zip(dest["unresolved_reasons"], dest["unresolved_details"]):
            lines.append(f"  unresolved ({code}): {_display(detail)}")

    if not comp["complete"]:
        lines.append("")
        lines.append("== Incomplete / Missing Data ==")
        lines.append("  reasons: " + ", ".join(comp["missing_data_reasons"]))

    lines.append("")
    if dest["audience_status"] == "unresolved":
        entries = report["existing_unresolved_entries"]
        heading = "Existing Destination Entries (Unresolved Audience)"
    elif dest["audience_kind"] == "shared":
        entries = report["existing_shared_entries"]
        heading = "Existing Shared Entries"
    else:
        entries = report["existing_personal_entries"]
        heading = "Existing Personal Entries"

    observed = report["observed_existing_entries"]
    if entries is None:
        if observed is not None:
            lines.append(f"== {heading} (incomplete scan; observed {len(observed)}, total unknown) ==")
            for item in observed:
                lines.append(
                    f"  - {_display(item['vault_path'])}  title={_display(item['title'])!r}"
                    f" ({item['title_source']}, {item['plan_relation']})"
                )
        else:
            lines.append(f"== {heading} (unavailable) ==")
            lines.append("  Existing destination entries were not read (missing data or access boundary).")
    else:
        lines.append(f"== {heading} ({len(entries)}) ==")
        if not entries:
            lines.append("  none")
        for item in entries:
            lines.append(
                f"  - {_display(item['vault_path'])}  title={_display(item['title'])!r}"
                f" ({item['title_source']}, {item['plan_relation']})"
            )

    proposed = report["proposed_additions"]
    lines.append("")
    if proposed is None:
        lines.append(f"== Proposed Additions (suppressed; audience: {dest['audience_kind']}) ==")
        lines.append("  Destination-derived plan details were suppressed (access boundary).")
    else:
        lines.append(f"== Proposed Additions ({len(proposed)}; audience: {dest['audience_kind']}) ==")
        if not proposed:
            lines.append("  none")
        for item in proposed:
            if item["title_status"] == "ok":
                title_desc = f"title={_display(item['title'])!r} ({item['title_source']})"
            else:
                title_desc = f"title=unavailable ({item['title_status']})"
            fn_tag = (
                "new-filename"
                if item["newly_discoverable_filename"] is True
                else ("existing-filename" if item["newly_discoverable_filename"] is False else "filename-status-unknown")
            )
            title_tag = (
                "new-title"
                if item["newly_discoverable_title"] is True
                else ("existing-title" if item["newly_discoverable_title"] is False else "title-status-unknown")
            )
            lines.append(
                f"  - {_display(item['source'])} -> {_display(item['destination'])}  "
                f"{title_desc}  [{fn_tag}, {title_tag}]"
            )
            if item["existing_title_matches"]:
                matches = ", ".join(_display(m) for m in item["existing_title_matches"])
                lines.append(f"      existing exact title match: {matches}")
            if item["case_insensitive_title_matches"]:
                ci_matches = ", ".join(_display(m) for m in item["case_insensitive_title_matches"])
                lines.append(f"      case-insensitive title match: {ci_matches}")

        if report["refused"] and proposed:
            lines.append(
                "  note: import-apply refuses the whole copy while refused entries exist unless --skip-refused is passed."
            )

    lines.append("")
    if report["already_present"] is None:
        lines.append("== Already Present (suppressed) ==")
        lines.append("  suppressed (access boundary)")
    else:
        lines.append(f"== Already Present ({len(report['already_present'])}) ==")
        if not report["already_present"]:
            lines.append("  none")
        for item in report["already_present"]:
            title_desc = (
                f"title={_display(item['title'])!r}"
                if item["title_status"] == "ok"
                else f"title=unavailable ({item['title_status']})"
            )
            lines.append(f"  - {_display(item['source'])} -> {_display(item['destination'])}  {title_desc}")

    lines.append("")
    if report["refused"] is None:
        lines.append("== Refused (suppressed) ==")
        lines.append("  suppressed (access boundary)")
    else:
        lines.append(f"== Refused ({len(report['refused'])}) ==")
        if not report["refused"]:
            lines.append("  none")
        for item in report["refused"]:
            why = f": {_display(item['reason'])}" if item["reason"] else ""
            lines.append(f"  - {_display(item['source'])} [{item['status']}]{why}")

    lines.append("")
    lines.append(f"== Excluded ({len(report['excluded'])}) ==")
    if not report["excluded"]:
        lines.append("  none")
    for item in report["excluded"]:
        lines.append(f"  - {_display(item['source'])} ({_display(item['reason'])})")

    lines.append("")
    lines.append("== Limitations ==")
    for note in report["limitations"]:
        lines.append(f"  - {note}")

    return "\n".join(lines) + "\n"


def render_shareable_text(report: dict) -> str:
    lines: list[str] = []
    dest = report["destination"]
    comp = report["completeness"]
    counts = report["counts"]

    lines.append("SHAREABLE EXPOSURE REPORT (count-only; no names, paths, or titles; read-only)")
    lines.append("")
    lines.append("== Destination & Audience ==")
    lines.append(f"  vault_kind: {dest['vault_kind']}")
    lines.append(f"  audience_status: {dest['audience_status']}")
    lines.append(f"  audience_kind: {dest['audience_kind']}")
    reader_counts = dest["known_reader_counts"]
    if reader_counts is None:
        lines.append("  known_readers: unknown (unresolved audience — do not assume private)")
    else:
        lines.append(f"  known_reader_people: {reader_counts['people']}")
        lines.append(f"  known_reader_agents: {reader_counts['agents']}")
        lines.append(f"  delegated_agents: {reader_counts['delegated_agents']}")
    if dest["unresolved_reasons"]:
        lines.append("  unresolved_reasons: " + ", ".join(dest["unresolved_reasons"]))

    lines.append("")
    lines.append("== Completeness ==")
    lines.append(f"  complete: {'yes' if comp['complete'] else 'no'}")
    if comp["missing_data_reasons"]:
        lines.append("  missing_data_reasons: " + ", ".join(comp["missing_data_reasons"]))

    lines.append("")
    lines.append("== Counts ==")
    lines.append(f"  existing_vault_entries: {_fmt_count(counts['existing_vault_entries'])}")
    if counts["observed_existing_vault_entries"] is not None:
        lines.append(
            f"  observed_existing_vault_entries: {counts['observed_existing_vault_entries']} (partial scan)"
        )
    lines.append(f"  existing_shared_entries: {_fmt_count(counts['existing_shared_entries'])}")
    lines.append(f"  existing_personal_entries: {_fmt_count(counts['existing_personal_entries'])}")
    lines.append(f"  existing_unresolved_entries: {_fmt_count(counts['existing_unresolved_entries'])}")
    lines.append(f"  planned_files_total: {counts['planned_files_total']}")
    lines.append(f"  proposed_additions: {_fmt_count(counts['proposed_additions'])}")
    lines.append(f"  proposed_additions_shared: {_fmt_count(counts['proposed_additions_shared'])}")
    lines.append(f"  proposed_additions_personal: {_fmt_count(counts['proposed_additions_personal'])}")
    lines.append(f"  proposed_additions_unresolved: {_fmt_count(counts['proposed_additions_unresolved'])}")
    lines.append(f"  newly_discoverable_filenames: {_fmt_count(counts['newly_discoverable_filenames'])}")
    lines.append(f"  newly_discoverable_titles: {_fmt_count(counts['newly_discoverable_titles'])}")
    lines.append(f"  title_unavailable: {_fmt_count(counts['title_unavailable'])}")
    lines.append(f"  already_present: {_fmt_count(counts['already_present'])}")
    lines.append(f"  refused: {_fmt_count(counts['refused'])}")
    lines.append(f"  excluded: {counts['excluded']}")
    if counts["excluded_by_reason"]:
        parts = [f"{reason}={num}" for reason, num in counts["excluded_by_reason"].items()]
        lines.append("  excluded_by_reason: " + ", ".join(parts))
    lines.append(f"  ambiguous_title_groups: {_fmt_count(counts['ambiguous_title_groups'])}")
    return "\n".join(lines) + "\n"


def _read_plan_input(plan_arg: str) -> str:
    if plan_arg == "-":
        raw = sys.stdin.buffer.read(MAX_PLAN_BYTES + 1)
        if len(raw) > MAX_PLAN_BYTES:
            raise ExposureInputError("plan input exceeds 64 MiB limit", "invalid plan")
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ExposureInputError("plan input is not valid UTF-8", "invalid plan") from exc
    if not plan_arg:
        raise ExposureInputError("plan path cannot be empty", "invalid plan")
    plan_path = Path(plan_arg)
    try:
        reject_parent_traversal(plan_path)
    except ValueError as exc:
        raise ExposureInputError(str(exc), "invalid plan") from exc
    leaf = plan_path.name
    if not leaf or leaf in (".", ".."):
        raise ExposureInputError("plan path must name a regular file", "invalid plan")
    try:
        parent_fd = open_plain_directory(plan_path.parent)
    except ValueError as exc:
        raise ExposureInputError(f"cannot open plan directory: {exc}", "invalid plan") from exc
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        try:
            fd = os.open(leaf, flags, dir_fd=parent_fd)
        except OSError as exc:
            raise ExposureInputError(f"cannot open plan file: {exc.strerror or exc}", "invalid plan") from exc
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise ExposureInputError("plan path must be a regular file", "invalid plan")
            if st.st_size > MAX_PLAN_BYTES:
                raise ExposureInputError("plan file exceeds 64 MiB limit", "invalid plan")
            chunks: list[bytes] = []
            total = 0
            while True:
                chunk = os.read(fd, min(65536, MAX_PLAN_BYTES - total + 1))
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_PLAN_BYTES:
                    raise ExposureInputError("plan file exceeds 64 MiB limit", "invalid plan")
                chunks.append(chunk)
            try:
                return b"".join(chunks).decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ExposureInputError("plan file is not valid UTF-8", "invalid plan") from exc
        finally:
            os.close(fd)
    finally:
        os.close(parent_fd)


def _asks_for_shareable(argv: list[str]) -> bool:
    """Whether any argument is `--shareable`, a shortened form of it, or either with `=value`.

    Only the whole word selects the count-only report. The other forms are refused, and are
    still a request for it where an error message is concerned: none may echo an argument.
    """
    heads = (arg.split("=", 1)[0] for arg in argv)
    return any(len(head) > 2 and "--shareable".startswith(head) for head in heads)


class _SafeArgumentParser(argparse.ArgumentParser):
    """Avoid echoing raw arguments/paths on stderr when `--shareable` is requested."""

    def __init__(self, *args, shareable_requested: bool = False, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._shareable_requested = shareable_requested

    def error(self, message: str) -> None:
        if self._shareable_requested:
            print("exposure: invalid arguments", file=sys.stderr)
            raise SystemExit(2)
        super().error(message)


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    shareable_requested = _asks_for_shareable(raw_argv)

    parser = _SafeArgumentParser(
        description="Preview which private filenames and source titles an import plan would expose.",
        shareable_requested=shareable_requested,
        allow_abbrev=False,
    )
    parser.add_argument("plan", help="JSON plan from examples/import/plan, or - for stdin")
    parser.add_argument("collection", help="source collection directory")
    parser.add_argument("vault", help="destination vault directory")
    parser.add_argument("--root", default=None, help="Exograph root holding exograph.toml")
    parser.add_argument("--as", dest="actor", default=None, help="optional caller identity to enforce read reach")
    parser.add_argument(
        "--for",
        dest="earlier",
        metavar="IDENTITY",
        action="append",
        default=[],
        help="earlier identity (or chain) for --as",
    )
    parser.add_argument(
        "--shareable",
        action="store_true",
        help="emit a count-only shareable report without names, paths, or titles",
    )
    parser.add_argument("--json", action="store_true", help="emit JSON instead of text")
    args = parser.parse_args(raw_argv)

    def fail(local_msg: str, shareable_msg: str) -> int:
        if args.shareable or shareable_requested:
            print(f"exposure: {shareable_msg}", file=sys.stderr)
        else:
            print(f"exposure: {_display(local_msg)}", file=sys.stderr)
        return 2

    if args.earlier and args.actor is None:
        return fail("--for requires --as", "invalid arguments")

    try:
        caller_chain = None
        if args.actor is not None:
            try:
                caller_chain = parse_chain(args.actor, args.earlier)
            except ValueError as exc:
                raise ExposureInputError(str(exc), "invalid caller identity") from exc
        if not args.collection or not args.vault:
            raise ExposureInputError("collection and vault paths cannot be empty", "invalid directory")
        if args.root is not None and not args.root:
            raise ExposureInputError("--root path cannot be empty", "invalid directory")
        plan_text = _read_plan_input(args.plan)
        plan = parse_plan(plan_text)
        local_report = build_report(
            plan,
            Path(args.collection),
            Path(args.vault),
            explicit_root=Path(args.root) if args.root is not None else None,
            caller_chain=caller_chain,
        )
    except ExposureInputError as exc:
        return fail(str(exc), exc.shareable_message)
    except (OSError, ValueError, TypeError, RecursionError, UnicodeDecodeError) as exc:
        return fail(str(exc), "input error")

    if args.shareable:
        shareable = build_shareable_report(local_report)
        if args.json:
            print(json.dumps(shareable, indent=2))
        else:
            sys.stdout.write(render_shareable_text(shareable))
    else:
        if args.json:
            print(json.dumps(local_report, indent=2, ensure_ascii=False))
        else:
            sys.stdout.write(render_local_text(local_report))
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")
    raise SystemExit(main())
