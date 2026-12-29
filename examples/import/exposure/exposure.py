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
    open_plain_directory,
    parse_title,
    read_regular_file_at,
    scan_vault_notes_fd,
    stat_entry_at,
    validate_plain_directory,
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
    """Match `exograph::util::unsafe_in_a_path` (control and format characters)."""
    cat = unicodedata.category(ch)
    return cat in ("Cc", "Cf") or ch in ("\0", "/", "\\")


def _is_strict_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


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
        raw = json.loads(text)
    except (ValueError, TypeError, RecursionError) as exc:
        raise ExposureInputError(f"the plan is not valid JSON: {exc}", "invalid plan") from exc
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

        # Match `examples/import/apply/plan.rs`: allow literal backslashes in filenames on
        # POSIX while rejecting NUL, empty/hidden directory segments, and non-.md leaves.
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


def _check_non_overlapping(collection: Path, vault: Path) -> None:
    if collection == vault or collection in vault.parents or vault in collection.parents:
        raise ExposureInputError(
            "use separate, non-overlapping collection and vault directories",
            "invalid directory",
        )


def _read_planned_title(collection_fd: int, planned: PlannedFile) -> tuple[str | None, str | None, str]:
    """Read `planned.source` relative to `collection_fd`, verify checksum, and parse title."""
    raw, err = read_regular_file_at(collection_fd, planned.source, MAX_NOTE_BYTES)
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


def _existing_entry_dict(note: VaultNote, subtree: str, plan_by_dest: dict[str, PlannedFile]) -> dict:
    planned = plan_by_dest.get(note.vault_path)
    if planned is None:
        relation = "vault_only"
    elif planned.status == "identical":
        relation = "identical_in_plan"
    elif planned.status == "changed":
        relation = "changed_in_plan"
    else:
        relation = f"{planned.status}_in_plan"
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


def _reconcile_destination(
    plan: Plan,
    vault_fd: int,
    vault_by_path: dict[str, VaultNote],
) -> bool:
    """Return True if the live vault conflicts with the plan's recorded destination statuses."""
    for planned in plan.files:
        live = vault_by_path.get(planned.destination)
        if planned.status == "identical":
            if live is None or live.sha256 != planned.sha256 or live.size != planned.size:
                return True
        elif planned.status == "copy":
            if live is not None:
                return True
            st, err = stat_entry_at(vault_fd, planned.destination)
            if err is None and st is not None:
                return True
        elif planned.status == "changed":
            if live is not None:
                if live.sha256 == planned.sha256 and live.size == planned.size:
                    return True
            else:
                # Could be an oversize regular file skipped by scan_vault_notes_fd; if missing, stale.
                st, err = stat_entry_at(vault_fd, planned.destination)
                if err == "missing" or st is None or not stat.S_ISREG(st.st_mode):
                    return True
    return False


def build_report(
    plan: Plan,
    collection: Path,
    vault: Path,
    explicit_root: Path | None = None,
    caller_chain: list[tuple[str, str]] | None = None,
) -> dict:
    """Build the full local exposure report (contains paths and titles; keep private)."""
    try:
        collection_fd, resolved_collection = open_plain_directory(collection)
    except ValueError as exc:
        raise ExposureInputError(str(exc), "invalid directory") from exc

    vault_fd: int | None = None
    try:
        # Authorize caller BEFORE touching the destination vault directory on disk (Krimto's rule).
        audience = resolve_audience(vault, explicit_root=explicit_root, caller_chain=caller_chain)

        missing_reasons: set[str] = set()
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

        # Caller is authorized (or no --as caller was given): validate and open destination vault.
        try:
            vault_fd, resolved_vault = open_plain_directory(vault)
        except ValueError as exc:
            raise ExposureInputError(str(exc), "invalid directory") from exc
        _check_non_overlapping(resolved_collection, resolved_vault)

        vault_scan: VaultScan = scan_vault_notes_fd(vault_fd)
        missing_reasons.update(vault_scan.missing_data_reasons)
        vault_complete = vault_scan.complete

        plan_by_dest = {entry.destination: entry for entry in plan.files}
        vault_by_path = {note.vault_path: note for note in vault_scan.notes}

        stale_destination = _reconcile_destination(plan, vault_fd, vault_by_path)
        if stale_destination:
            missing_reasons.add("stale_destination_plan")

        if plan.ambiguous_titles is None:
            missing_reasons.add("missing_ambiguous_titles")
            ambiguous_paths: set[str] | None = None
        else:
            ambiguous_paths = {path for group in plan.ambiguous_titles for path in group}

        existing_all = [
            _existing_entry_dict(note, plan.subtree, plan_by_dest)
            for note in vault_scan.notes
        ]
        existing_filenames: set[str] = set()
        existing_titles_exact: dict[str, list[str]] = {}
        existing_titles_lower: dict[str, list[str]] = {}
        for note in vault_scan.notes:
            existing_filenames.add(note.filename)
            existing_titles_exact.setdefault(note.title, []).append(note.vault_path)
            existing_titles_lower.setdefault(note.title.lower(), []).append(note.vault_path)

        # Separate complete inventories from partial observations so an incomplete scan
        # never reports 0 / [] as a confirmed total.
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
            title, title_source, title_status = _read_planned_title(collection_fd, planned)
            if title_status != "ok":
                missing_reasons.add(title_status)

            if planned.status == "copy":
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
                            None if ambiguous_paths is None else (planned.destination in ambiguous_paths)
                        ),
                    }
                )
            elif planned.status == "identical":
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
                        "status": planned.status,
                        "reason": planned.reason,
                        "existing": planned.existing,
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
            "ambiguous_titles": plan.ambiguous_titles,
            "unresolved_audience": unresolved_audience,
            "limitations": _limitations(audience),
        }
    finally:
        os.close(collection_fd)
        if vault_fd is not None:
            os.close(vault_fd)


def build_shareable_report(local_report: dict) -> dict:
    """Project a local report into a count-only shareable report with zero names or paths.

    Every value in the returned object is an integer, boolean, null, or fixed vocabulary
    string. No filenames, paths, titles, vault names, identity names, subtree names, or
    checksums can pass through.
    """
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
    stale_dest = "stale_destination_plan" in missing

    if proposed is None or already_present is None or refused is None:
        # Access denied: suppress all destination-derived plan counts.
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

        if stale_dest or any(item["newly_discoverable_filename"] is None for item in proposed):
            new_filenames_count = None
        else:
            new_filenames_count = len(
                {item["filename"] for item in proposed if item["newly_discoverable_filename"]}
            )

        if stale_dest or any(item["newly_discoverable_title"] is None for item in proposed):
            new_titles_count = None
        else:
            new_titles_count = len(
                {item["title"] for item in proposed if item["newly_discoverable_title"] and item["title"] is not None}
            )

        title_unavailable = sum(1 for item in proposed if item["title_status"] != "ok")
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
    plan_path = Path(plan_arg)
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(plan_path, flags)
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
    shareable_requested = "--shareable" in raw_argv

    parser = _SafeArgumentParser(
        description="Preview which private filenames and source titles an import plan would expose.",
        shareable_requested=shareable_requested,
    )
    parser.add_argument("plan", help="JSON plan from examples/import/plan, or - for stdin")
    parser.add_argument("collection", type=Path, help="source collection directory")
    parser.add_argument("vault", type=Path, help="destination vault directory")
    parser.add_argument("--root", type=Path, default=None, help="Exograph root holding exograph.toml")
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
        if args.shareable:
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
        plan_text = _read_plan_input(args.plan)
        plan = parse_plan(plan_text)
        explicit_root = None
        if args.root is not None:
            try:
                explicit_root = validate_plain_directory(args.root)
            except ValueError as exc:
                raise ExposureInputError(str(exc), "invalid directory") from exc
        local_report = build_report(
            plan,
            args.collection,
            args.vault,
            explicit_root=explicit_root,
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
