#!/usr/bin/env python3
"""Read-only exposure preview for an import plan from `examples/import/plan`.

Shows which private filenames and source titles would become searchable by a
destination vault's readers, separating existing shared entries, proposed additions,
and unresolved audience. With `--shareable`, emits a count-only report with no names,
paths, titles, or checksums. Never writes files, acquires locks, or broadens access.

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
    parse_title,
    read_regular_file_bounded,
    scan_vault_notes,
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
    ambiguous_titles: list[list[str]]


def parse_plan(text: str) -> Plan:
    """Parse and strictly validate a version-1 JSON plan from `examples/import/plan`."""
    try:
        raw = json.loads(text)
    except ValueError as exc:
        raise ValueError(f"the plan is not valid JSON: {exc}") from exc
    if not isinstance(raw, dict):
        raise ValueError("the plan must be a JSON object")

    version = raw.get("version")
    if not _is_strict_int(version):
        raise ValueError("the plan is missing integer version")
    if version != PLAN_VERSION:
        raise ValueError(f"the plan has version {version}; this program reads version {PLAN_VERSION}")

    subtree = raw.get("subtree")
    if not isinstance(subtree, str) or not subtree.startswith("sources/"):
        raise ValueError("the plan subtree must start with 'sources/'")
    name = subtree[len("sources/") :]
    if (
        not name.strip()
        or len(name.encode("utf-8")) > 255
        or name.startswith(".")
        or any(_unsafe_in_a_path(ch) for ch in name)
    ):
        raise ValueError(f"the plan subtree {subtree!r} must be sources/<one visible directory name>")

    raw_files = raw.get("files")
    if not isinstance(raw_files, list):
        raise ValueError("the plan is missing a files array")
    files: list[PlannedFile] = []
    seen_sources: set[str] = set()
    for item in raw_files:
        if not isinstance(item, dict):
            raise ValueError("each entry in files must be an object")
        source = item.get("source")
        destination = item.get("destination")
        size = item.get("size")
        sha256 = item.get("sha256")
        status = item.get("status")
        reason = item.get("reason")
        existing = item.get("existing")

        if not isinstance(source, str) or not source or "\0" in source or "\\" in source:
            raise ValueError(f"invalid source path in plan: {source!r}")
        if "/" in source:
            dirs, note = source.rsplit("/", 1)
            dir_parts = dirs.split("/")
            if any(not part or part.startswith(".") for part in dir_parts):
                raise ValueError(f"invalid directory segment in source path: {source!r}")
        else:
            note = source
        if not note.endswith(".md") or note in (".", ".."):
            raise ValueError(f"plan source {source!r} is not a Markdown note")
        if destination != f"{subtree}/{source}":
            raise ValueError(f"plan destination {destination!r} does not match {subtree}/{source}")
        if not _is_strict_int(size) or size < 0 or size > MAX_NOTE_BYTES:
            raise ValueError(f"plan file {source!r} has invalid size")
        if not isinstance(sha256, str) or not _HEX64_RE.fullmatch(sha256):
            raise ValueError(f"plan file {source!r} has invalid sha256")
        if status not in _VALID_STATUSES:
            raise ValueError(f"plan file {source!r} has unknown status {status!r}")
        if reason is not None and not isinstance(reason, str):
            raise ValueError(f"plan file {source!r} has non-string reason")
        if existing is not None and existing not in _VALID_EXISTING:
            raise ValueError(f"plan file {source!r} has unknown existing status {existing!r}")
        if source in seen_sources:
            raise ValueError(f"plan names {source!r} twice")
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
        raise ValueError("the plan is missing an ignored array")
    ignored: list[IgnoredEntry] = []
    for item in raw_ignored:
        if not isinstance(item, dict):
            raise ValueError("each entry in ignored must be an object")
        source = item.get("source")
        reason = item.get("reason")
        source_hex = item.get("source_hex")
        if not isinstance(source, str) or not isinstance(reason, str):
            raise ValueError("each ignored entry must have string source and reason")
        if source_hex is not None and not isinstance(source_hex, str):
            raise ValueError("ignored source_hex must be a string when present")
        ignored.append(IgnoredEntry(source=source, reason=reason, source_hex=source_hex))

    raw_ambiguous = raw.get("ambiguous_titles", [])
    if not isinstance(raw_ambiguous, list) or not all(
        isinstance(group, list) and all(isinstance(p, str) for p in group) for group in raw_ambiguous
    ):
        raise ValueError("plan ambiguous_titles must be a list of string lists")
    ambiguous_titles = [list(group) for group in raw_ambiguous]

    return Plan(subtree=subtree, files=files, ignored=ignored, ambiguous_titles=ambiguous_titles)


def _check_non_overlapping(collection: Path, vault: Path) -> None:
    if collection == vault or collection in vault.parents or vault in collection.parents:
        raise ValueError("use separate, non-overlapping collection and vault directories")


def _read_planned_title(collection: Path, planned: PlannedFile) -> tuple[str | None, str | None, str]:
    """Read `planned.source` from `collection`, verify checksum, and parse its title.

    Returns `(title, title_source, title_status)` where `title_status` is `"ok"` or a
    fixed missing-data reason code.
    """
    raw, err = read_regular_file_bounded(collection, planned.source, MAX_NOTE_BYTES)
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
        "Read-only static preview: writes nothing, takes no lock, and does not sync or copy files.",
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
    """Build the full local exposure report (contains paths and titles; keep private)."""
    audience = resolve_audience(vault, explicit_root=explicit_root, caller_chain=caller_chain)

    missing_reasons: set[str] = set()
    vault_scan: VaultScan | None = None
    if audience.vault_access_allowed:
        vault_scan = scan_vault_notes(vault)
        missing_reasons.update(vault_scan.missing_data_reasons)
    else:
        missing_reasons.add("access_denied")

    plan_by_dest = {entry.destination: entry for entry in plan.files}
    ambiguous_paths = {path for group in plan.ambiguous_titles for path in group}

    existing_filenames: set[str] = set()
    existing_titles_lower: dict[str, list[str]] = {}
    existing_all: list[dict] | None = None
    if vault_scan is not None:
        existing_all = [
            _existing_entry_dict(note, plan.subtree, plan_by_dest)
            for note in vault_scan.notes
        ]
        for note in vault_scan.notes:
            existing_filenames.add(note.filename)
            existing_titles_lower.setdefault(note.title.lower(), []).append(note.vault_path)

    vault_complete = vault_scan is not None and vault_scan.complete

    if existing_all is None:
        existing_shared: list[dict] | None = None
        existing_personal: list[dict] | None = None
        existing_unresolved: list[dict] | None = None
    elif audience.audience_status == "unresolved":
        existing_shared = None
        existing_personal = None
        existing_unresolved = existing_all
    elif audience.audience_kind == "shared":
        existing_shared = existing_all
        existing_personal = []
        existing_unresolved = []
    else:
        existing_shared = []
        existing_personal = existing_all
        existing_unresolved = []

    proposed_additions: list[dict] = []
    already_present: list[dict] = []
    refused: list[dict] = []

    for planned in plan.files:
        filename = planned.source.rsplit("/", 1)[-1]
        title, title_source, title_status = _read_planned_title(collection, planned)
        if title_status != "ok":
            missing_reasons.add(title_status)

        if planned.status == "copy":
            if vault_scan is None:
                new_filename: bool | None = None
                new_title: bool | None = None
                title_matches: list[str] | None = None
            else:
                if filename in existing_filenames:
                    new_filename = False
                elif vault_complete:
                    new_filename = True
                else:
                    new_filename = None

                if title is None:
                    new_title = None
                    title_matches = None
                else:
                    matches = existing_titles_lower.get(title.lower(), [])
                    if matches:
                        new_title = False
                        title_matches = list(matches)
                    elif vault_complete:
                        new_title = True
                        title_matches = []
                    else:
                        new_title = None
                        title_matches = None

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
                    "existing_title_matches": title_matches,
                    "in_ambiguous_title_group": planned.destination in ambiguous_paths,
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

    excluded = [
        {
            "source": item.source,
            "reason": item.reason,
            **({"source_hex": item.source_hex} if item.source_hex is not None else {}),
        }
        for item in plan.ignored
    ]
    if any(item.reason in ("unreadable", "unreadable_entry") for item in plan.ignored):
        missing_reasons.add("incomplete_source_plan")

    unresolved_audience: dict | None = None
    if audience.audience_status == "unresolved":
        unresolved_audience = {
            "reasons": audience.unresolved_reasons,
            "details": audience.unresolved_details,
            "proposed_additions": proposed_additions,
            "existing_entries": existing_unresolved,
        }

    destination_info = _audience_dict(audience)
    destination_info["subtree"] = plan.subtree

    return {
        "version": 1,
        "mode": "local",
        "read_only": True,
        "destination": destination_info,
        "completeness": {
            "complete": not missing_reasons,
            "missing_data_reasons": sorted(missing_reasons),
        },
        "existing_shared_entries": existing_shared,
        "existing_personal_entries": existing_personal,
        "existing_unresolved_entries": existing_unresolved,
        "proposed_additions": proposed_additions,
        "already_present": already_present,
        "refused": refused,
        "excluded": excluded,
        "ambiguous_titles": plan.ambiguous_titles,
        "unresolved_audience": unresolved_audience,
        "limitations": _limitations(audience),
    }


def build_shareable_report(local_report: dict) -> dict:
    """Project a local report into a count-only shareable report with zero names or paths.

    Every value in the returned object is an integer, boolean, null, or fixed vocabulary
    string. No filenames, paths, titles, vault names, identity names, subtree names, or
    checksums can pass through.
    """
    dest = local_report["destination"]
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

    existing_vault_total: int | None
    if existing_shared is None and existing_personal is None and existing_unresolved is None:
        existing_vault_total = None
    else:
        existing_vault_total = (
            (len(existing_shared) if existing_shared is not None else 0)
            + (len(existing_personal) if existing_personal is not None else 0)
            + (len(existing_unresolved) if existing_unresolved is not None else 0)
        )

    proposed = local_report["proposed_additions"]
    already_present = local_report["already_present"]
    refused = local_report["refused"]
    excluded = local_report["excluded"]

    audience_status = dest["audience_status"]
    audience_kind = dest["audience_kind"]
    if audience_status == "unresolved":
        proposed_shared: int | None = None
        proposed_personal: int | None = None
        proposed_unresolved = len(proposed)
    elif audience_kind == "shared":
        proposed_shared = len(proposed)
        proposed_personal = 0
        proposed_unresolved = 0
    else:
        proposed_shared = 0
        proposed_personal = len(proposed)
        proposed_unresolved = 0

    if any(item["newly_discoverable_filename"] is None for item in proposed):
        new_filenames_count: int | None = None
    else:
        new_filenames_count = len(
            {item["filename"] for item in proposed if item["newly_discoverable_filename"]}
        )

    if any(item["newly_discoverable_title"] is None for item in proposed):
        new_titles_count: int | None = None
    else:
        new_titles_count = len(
            {item["title"].lower() for item in proposed if item["newly_discoverable_title"] and item["title"] is not None}
        )

    title_unavailable = sum(1 for item in proposed if item["title_status"] != "ok")

    refused_by_status = {status: 0 for status in _REFUSED_STATUSES}
    for item in refused:
        if item["status"] in refused_by_status:
            refused_by_status[item["status"]] += 1

    excluded_by_reason: dict[str, int] = {}
    for item in excluded:
        reason = item["reason"] if item["reason"] in _KNOWN_IGNORED_REASONS else "other"
        excluded_by_reason[reason] = excluded_by_reason.get(reason, 0) + 1
    excluded_by_reason = dict(sorted(excluded_by_reason.items()))

    return {
        "version": 1,
        "mode": "shareable",
        "read_only": True,
        "destination": {
            "vault_kind": dest["vault_kind"],
            "audience_status": audience_status,
            "audience_kind": audience_kind,
            "known_reader_counts": known_reader_counts,
            "unresolved_reasons": list(dest["unresolved_reasons"]),
        },
        "completeness": {
            "complete": bool(local_report["completeness"]["complete"]),
            "missing_data_reasons": list(local_report["completeness"]["missing_data_reasons"]),
        },
        "counts": {
            "existing_vault_entries": existing_vault_total,
            "existing_shared_entries": len(existing_shared) if existing_shared is not None else None,
            "existing_personal_entries": len(existing_personal) if existing_personal is not None else None,
            "existing_unresolved_entries": len(existing_unresolved) if existing_unresolved is not None else None,
            "planned_files_total": len(proposed) + len(already_present) + len(refused),
            "proposed_additions": len(proposed),
            "proposed_additions_shared": proposed_shared,
            "proposed_additions_personal": proposed_personal,
            "proposed_additions_unresolved": proposed_unresolved,
            "newly_discoverable_filenames": new_filenames_count,
            "newly_discoverable_titles": new_titles_count,
            "title_unavailable": title_unavailable,
            "already_present": len(already_present),
            "refused": len(refused),
            "refused_by_status": refused_by_status,
            "excluded": len(excluded),
            "excluded_by_reason": excluded_by_reason,
            "ambiguous_title_groups": len(local_report["ambiguous_titles"]),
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

    if entries is None:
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
            lines.append(f"      existing title match: {matches}")

    if report["refused"] and proposed:
        lines.append(
            "  note: import-apply refuses the whole copy while refused entries exist unless --skip-refused is passed."
        )

    lines.append("")
    lines.append(f"== Already Present ({len(report['already_present'])}) ==")
    if not report["already_present"]:
        lines.append("  none")
    for item in report["already_present"]:
        title_desc = (
            f"title={_display(item['title'])!r}" if item["title_status"] == "ok" else f"title=unavailable ({item['title_status']})"
        )
        lines.append(f"  - {_display(item['source'])} -> {_display(item['destination'])}  {title_desc}")

    lines.append("")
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
        lines.append(f"  - {_display(item['source'])} ({item['reason']})")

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
    lines.append(f"  existing_shared_entries: {_fmt_count(counts['existing_shared_entries'])}")
    lines.append(f"  existing_personal_entries: {_fmt_count(counts['existing_personal_entries'])}")
    lines.append(f"  existing_unresolved_entries: {_fmt_count(counts['existing_unresolved_entries'])}")
    lines.append(f"  planned_files_total: {counts['planned_files_total']}")
    lines.append(f"  proposed_additions: {counts['proposed_additions']}")
    lines.append(f"  proposed_additions_shared: {_fmt_count(counts['proposed_additions_shared'])}")
    lines.append(f"  proposed_additions_personal: {_fmt_count(counts['proposed_additions_personal'])}")
    lines.append(f"  proposed_additions_unresolved: {counts['proposed_additions_unresolved']}")
    lines.append(f"  newly_discoverable_filenames: {_fmt_count(counts['newly_discoverable_filenames'])}")
    lines.append(f"  newly_discoverable_titles: {_fmt_count(counts['newly_discoverable_titles'])}")
    lines.append(f"  title_unavailable: {counts['title_unavailable']}")
    lines.append(f"  already_present: {counts['already_present']}")
    lines.append(f"  refused: {counts['refused']}")
    lines.append(f"  excluded: {counts['excluded']}")
    if counts["excluded_by_reason"]:
        parts = [f"{reason}={num}" for reason, num in counts["excluded_by_reason"].items()]
        lines.append("  excluded_by_reason: " + ", ".join(parts))
    lines.append(f"  ambiguous_title_groups: {counts['ambiguous_title_groups']}")
    return "\n".join(lines) + "\n"


def _read_plan_input(plan_arg: str) -> str:
    if plan_arg == "-":
        raw = sys.stdin.buffer.read(MAX_PLAN_BYTES + 1)
        if len(raw) > MAX_PLAN_BYTES:
            raise ValueError("plan input exceeds 64 MiB limit")
        return raw.decode("utf-8")
    plan_path = Path(plan_arg)
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(plan_path, flags)
    except OSError as exc:
        raise ValueError(f"cannot open plan file: {exc.strerror or exc}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("plan path must be a regular file")
        if st.st_size > MAX_PLAN_BYTES:
            raise ValueError("plan file exceeds 64 MiB limit")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, min(65536, MAX_PLAN_BYTES - total + 1))
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_PLAN_BYTES:
                raise ValueError("plan file exceeds 64 MiB limit")
            chunks.append(chunk)
        return b"".join(chunks).decode("utf-8")
    finally:
        os.close(fd)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Preview which private filenames and source titles an import plan would expose."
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
    args = parser.parse_args(argv)

    if args.earlier and not args.actor:
        print("exposure: --for requires --as", file=sys.stderr)
        return 2

    try:
        caller_chain = parse_chain(args.actor, args.earlier) if args.actor else None
        plan_text = _read_plan_input(args.plan)
        plan = parse_plan(plan_text)
        collection = validate_plain_directory(args.collection)
        vault = validate_plain_directory(args.vault)
        _check_non_overlapping(collection, vault)
        explicit_root = validate_plain_directory(args.root) if args.root is not None else None
        local_report = build_report(
            plan,
            collection,
            vault,
            explicit_root=explicit_root,
            caller_chain=caller_chain,
        )
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        print(f"exposure: {_display(str(exc))}", file=sys.stderr)
        return 2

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
