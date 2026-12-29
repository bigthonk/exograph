#!/usr/bin/env python3
"""End-to-end synthetic multi-project service fixture for replay export and benchmarking.

Drives real portable `exograph` service roots independently of the UI using two
authenticated service clients (Client 1: writer + reviewer A; Client 2:
independent reviewer B + authorized exporter), plus a denied third caller with a
hidden vault twin. Exercises:
- real service capture, review persistence, independent verification, and rebuild
- explicit export authorization and mid-export / pre-export revoked-access checks
- deterministic privacy-scoped export and offline replay benchmark comparison
- incomplete-review preservation (missing, uncertain, disputed)
- rejection of future-data mutations and cross-boundary leakage
"""

from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
REVISION_DIR = HERE.parent
for directory in (HERE, REVISION_DIR, REVISION_DIR.parent):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

import benchmark  # noqa: E402
import export  # noqa: E402
import probe  # noqa: E402
import read as live_read  # noqa: E402

FIXED_SALT = b"exograph-public-synthetic-replay-salt-v1"


def _req_id(label: str) -> str:
    return hashlib.sha256(label.encode("utf-8")).hexdigest()[:32]


def _write_auth_file(
    path: Path,
    *,
    project: str,
    scope: str,
    exporters: list[str],
    allow_export: bool = True,
    retention_seconds: int = 3600,
    expires_at: str | None = None,
) -> Path:
    if expires_at is None:
        exp = datetime.now(timezone.utc) + timedelta(hours=2)
        expires_at = export.format_utc(exp)
    doc = {
        "version": 1,
        "allow_export": allow_export,
        "project": project,
        "scope": scope,
        "authorized_exporters": exporters,
        "retention_seconds": retention_seconds,
        "expires_at": expires_at,
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)
    return path


def _append_row(server, vault: str, row: dict, revisions: dict) -> None:
    text = row["text"]
    if "mention_line_of" in row:
        target_id, target_title = row["mention_line_of"]
        lid, _, _ = revisions[target_id]
        text = text.replace("{LINE_PTR}", f"[[{target_title}#^{lid}]]")
    sources = row.get("sources") or [{"title": "Plan"}]
    obs = {
        "category": row["category"],
        "provenance": "stated",
        "text": text,
        "date": row.get("date", "2026-06-01"),
        "sources": sources,
    }
    if "effective_from" in row:
        obs["effective_from"] = row["effective_from"]
    if "effective_to" in row:
        obs["effective_to"] = row["effective_to"]
    if "replaces" in row:
        lid, checksum, _ = revisions[row["replaces"]]
        obs["text"] += f' Replaces [[{row["title"]}#^{lid}]]'
        options = {"expected_checksum": checksum}
    else:
        options = {"title": row["title"]}
    served = []
    if "read_first" in row:
        note = row["read_first"]
        loc = probe.call(server, "read", vault=vault, note=note)["loc"]
        served.append((vault, note, loc["checksum"]))
    result = probe.call(
        server, "note_append", vault=vault, note=row["note"], observations=[obs], **options
    )
    if [(n["vault"], n["path"], n["checksum"]) for n in result["served"]["notes"]] != served:
        raise RuntimeError(f"unexpected served evidence on {row['note']}")
    (written,) = result["written"]
    revisions[row["id"]] = (written["line_id"], result["checksum"], written["line"])


def _seed_project(root: Path, project: str, scope: str, hidden_title: str, seeded_decisions: list[dict]) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "exograph.toml").write_text(
        f'schema = 2\norganisation = "{project}"\n'
        "[people.alex]\n"
        "[people.bea]\n"
        '[people.cora]\nteams = ["hidden"]\n',
        encoding="utf-8",
    )
    plan = root / "vaults" / scope / "sources/plan.md"
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text(f"---\ntitle: Plan\n---\nSynthetic plan for {project}.\n", encoding="utf-8")

    # Seed decisions that carry explicit `src:[[...]]` citations to derived source notes
    # before enabling capture and running sync (same pattern as eval/revision_cases/read.py).
    for dec in seeded_decisions:
        path = root / "vaults" / scope / dec["note"]
        path.parent.mkdir(parents=True, exist_ok=True)
        src_title = dec["cite_title"]
        stamp = dec.get("date", "2026-06-01")
        path.write_text(
            f"---\ntitle: {dec['title']}\n---\n\n## Observations\n\n"
            f"- [decision] {dec['text']} #stated src:[[{src_title}]] ({stamp})\n",
            encoding="utf-8",
        )

    twin = root / "vaults" / "team/hidden" / f"{hidden_title.lower()}.md"
    twin.parent.mkdir(parents=True, exist_ok=True)
    twin.write_text(
        f"---\ntitle: {hidden_title}\n---\n\n## Observations\n\n"
        f"- [fact] Secret hidden record for {project} garage twin. #stated (by:cora 2026-06-01) "
        "(unsourced - private survey) (2026-06-01)\n",
        encoding="utf-8",
    )


def _submit_verified_pair(
    addr: str,
    token_a: str,
    token_b: str,
    *,
    event_id: str,
    candidate_handle: str,
    verdict: str,
    evidence,
    tag: str,
) -> None:
    first = live_read.submit(
        addr,
        token_a,
        {
            "event": event_id,
            "candidate": candidate_handle,
            "verdict": verdict,
            "evidence": evidence,
            "request_id": _req_id(f"{tag}:a"),
        },
    )
    second = live_read.submit(
        addr,
        token_b,
        {
            "event": event_id,
            "candidate": candidate_handle,
            "verdict": verdict,
            "evidence": evidence,
            "request_id": _req_id(f"{tag}:b"),
            "verifies": first["id"],
        },
    )
    if second["provenance"] != "independently_verified":
        raise RuntimeError(f"expected independently_verified provenance for {tag}")


def _build_project_scenarios() -> tuple[list[dict], list[dict]]:
    """Return (train_project_specs, eval_project_specs) of synthetic public scenarios."""
    train_specs = [
        {
            "project": "fair",
            "scope": "org",
            "hidden_title": "Capacity",
            "events": [
                {
                    "tag": "fair-cap",
                    "source": {"id": "fcap1", "note": "capacity.md", "title": "Capacity", "category": "fact", "text": "The hall seats 80."},
                    "decisions": [
                        {"id": "f_seats", "note": "seating.md", "title": "Seating", "category": "decision", "cite_title": "Capacity", "text": "Set out 80 chairs.", "review": "verified_revise"},
                        {"id": "f_stage", "note": "staging.md", "title": "Staging", "category": "decision", "mention_line_of": ("fcap1", "Capacity"), "text": "Size stage to {LINE_PTR}.", "review": "verified_revise"},
                        {"id": "f_tickets", "note": "tickets.md", "title": "Tickets", "category": "decision", "text": "Sell 80 passes per [[Seating]].", "review": "verified_revise"},
                        {"id": "f_early", "note": "spring.md", "title": "Spring", "category": "decision", "effective_from": "2026-04-01", "effective_to": "2026-05-01", "text": "April rehearsal per [[Capacity]].", "review": "verified_retain"},
                        {"id": "f_lunch", "note": "lunch.md", "title": "Lunch", "category": "decision", "read_first": "capacity.md", "text": "Serve lentil soup.", "review": "verified_retain"},
                        {"id": "f_music", "note": "music.md", "title": "Music", "category": "decision", "text": "Book string quartet.", "review": "verified_retain"},
                    ],
                    "correction": {"id": "fcap2", "note": "capacity.md", "title": "Capacity", "category": "supersedes", "replaces": "fcap1", "text": "The hall seats 40.", "date": "2026-06-03", "effective_from": "2026-06-02"},
                },
                {
                    "tag": "fair-sched",
                    "source": {"id": "fday1", "note": "schedule.md", "title": "Schedule", "category": "fact", "text": "Doors open at 09:00."},
                    "decisions": [
                        {"id": "f_gate", "note": "gate.md", "title": "Gate", "category": "decision", "cite_title": "Schedule", "text": "Staff gate at 08:30.", "review": "verified_revise"},
                        {"id": "f_shift", "note": "shift.md", "title": "Shift", "category": "decision", "mention_line_of": ("fday1", "Schedule"), "text": "Start shift from {LINE_PTR}.", "review": "verified_revise"},
                        {"id": "f_old_bus", "note": "may_bus.md", "title": "MayBus", "category": "decision", "effective_from": "2026-05-01", "effective_to": "2026-05-15", "text": "May shuttle per [[Schedule]].", "review": "verified_retain"},
                        {"id": "f_sign", "note": "signage.md", "title": "Signage", "category": "decision", "read_first": "schedule.md", "text": "Use blue arrows.", "review": "verified_retain"},
                        {"id": "f_logo", "note": "logo.md", "title": "Logo", "category": "decision", "text": "Print green badges.", "review": "verified_retain"},
                    ],
                    "correction": {"id": "fday2", "note": "schedule.md", "title": "Schedule", "category": "supersedes", "replaces": "fday1", "text": "Doors open at 11:00.", "date": "2026-06-04", "effective_from": "2026-06-03"},
                },
            ],
        },
        {
            "project": "harbor",
            "scope": "org",
            "hidden_title": "Tide",
            "events": [
                {
                    "tag": "harbor-tide",
                    "source": {"id": "htide1", "note": "tide.md", "title": "Tide", "category": "fact", "text": "Channel depth is 6 meters."},
                    "decisions": [
                        {"id": "h_ferry", "note": "ferry.md", "title": "Ferry", "category": "decision", "cite_title": "Tide", "text": "Assign deep-hull ferry.", "review": "verified_revise"},
                        {"id": "h_berth", "note": "berth.md", "title": "Berth", "category": "decision", "mention_line_of": ("htide1", "Tide"), "text": "Use south quay per {LINE_PTR}.", "review": "verified_revise"},
                        {"id": "h_cargo", "note": "cargo.md", "title": "Cargo", "category": "decision", "text": "Load pallets on [[Ferry]].", "review": "verified_revise"},
                        {"id": "h_winter", "note": "winter.md", "title": "Winter", "category": "decision", "effective_from": "2026-01-01", "effective_to": "2026-03-01", "text": "Winter draft per [[Tide]].", "review": "verified_retain"},
                        {"id": "h_paint", "note": "paint.md", "title": "Paint", "category": "decision", "read_first": "tide.md", "text": "Repaint buoy orange.", "review": "verified_retain"},
                        {"id": "h_bell", "note": "bell.md", "title": "Bell", "category": "decision", "text": "Test fog bell weekly.", "review": "verified_retain"},
                    ],
                    "correction": {"id": "htide2", "note": "tide.md", "title": "Tide", "category": "supersedes", "replaces": "htide1", "text": "Channel depth is 3 meters.", "date": "2026-06-05", "effective_from": "2026-06-04"},
                },
                {
                    "tag": "harbor-crane",
                    "source": {"id": "hcrane1", "note": "crane.md", "title": "Crane", "category": "fact", "text": "North crane lifts 12 tons."},
                    "decisions": [
                        {"id": "h_lift", "note": "lift.md", "title": "Lift", "category": "decision", "cite_title": "Crane", "text": "Hoist 10-ton generator.", "review": "verified_revise"},
                        {"id": "h_rig", "note": "rigging.md", "title": "Rigging", "category": "decision", "mention_line_of": ("hcrane1", "Crane"), "text": "Rig chains for {LINE_PTR}.", "review": "verified_revise"},
                        {"id": "h_past", "note": "past_lift.md", "title": "PastLift", "category": "decision", "effective_from": "2026-02-01", "effective_to": "2026-03-01", "text": "February hoist per [[Crane]].", "review": "verified_retain"},
                        {"id": "h_vest", "note": "vests.md", "title": "Vests", "category": "decision", "read_first": "crane.md", "text": "Order yellow vests.", "review": "verified_retain"},
                        {"id": "h_tea", "note": "breakroom.md", "title": "Breakroom", "category": "decision", "text": "Stock kettle.", "review": "verified_retain"},
                    ],
                    "correction": {"id": "hcrane2", "note": "crane.md", "title": "Crane", "category": "supersedes", "replaces": "hcrane1", "text": "North crane lifts 5 tons.", "date": "2026-06-06", "effective_from": "2026-06-05"},
                },
            ],
        },
    ]

    eval_specs = [
        {
            "project": "library",
            "scope": "org",
            "hidden_title": "Hours",
            "events": [
                {
                    "tag": "lib-hours",
                    "source": {"id": "lhrs1", "note": "hours.md", "title": "Hours", "category": "fact", "text": "Reading room closes at 21:00."},
                    "decisions": [
                        {"id": "l_desk", "note": "desk.md", "title": "Desk", "category": "decision", "cite_title": "Hours", "text": "Keep reference desk until 20:45.", "review": "verified_revise"},
                        {"id": "l_lock", "note": "lockup.md", "title": "Lockup", "category": "decision", "mention_line_of": ("lhrs1", "Hours"), "text": "Arm alarm per {LINE_PTR}.", "review": "verified_revise"},
                        {"id": "l_study", "note": "study.md", "title": "Study", "category": "decision", "text": "Book evening seminar via [[Desk]].", "review": "verified_revise"},
                        {"id": "l_spring", "note": "spring_hrs.md", "title": "SpringHrs", "category": "decision", "effective_from": "2026-03-01", "effective_to": "2026-04-01", "text": "March rota per [[Hours]].", "review": "verified_retain"},
                        {"id": "l_lamps", "note": "lamps.md", "title": "Lamps", "category": "decision", "read_first": "hours.md", "text": "Use warm LED bulbs.", "review": "verified_retain"},
                        {"id": "l_plants", "note": "plants.md", "title": "Plants", "category": "decision", "text": "Water ferns on Mondays.", "review": "verified_retain"},
                    ],
                    "correction": {"id": "lhrs2", "note": "hours.md", "title": "Hours", "category": "supersedes", "replaces": "lhrs1", "text": "Reading room closes at 18:00.", "date": "2026-06-07", "effective_from": "2026-06-06"},
                },
                {
                    # Incomplete-review example: verified_revise + disputed + uncertain + missing (inspected only).
                    "tag": "lib-catalog",
                    "exhaustive": False,
                    "source": {"id": "lcat1", "note": "catalog.md", "title": "Catalog", "category": "fact", "text": "Archive shelf A holds folios."},
                    "decisions": [
                        {"id": "l_move", "note": "move.md", "title": "Move", "category": "decision", "cite_title": "Catalog", "text": "Re-label shelf A.", "review": "verified_revise"},
                        {"id": "l_case", "note": "display.md", "title": "Display", "category": "decision", "text": "Pull sample from [[Catalog]].", "review": "disputed"},
                        {"id": "l_index", "note": "cards.md", "title": "Cards", "category": "decision", "read_first": "catalog.md", "text": "Reprint index cards.", "review": "uncertain"},
                        {"id": "l_audit", "note": "audit.md", "title": "Audit", "category": "decision", "text": "Count archive boxes.", "review": "missing_inspected"},
                    ],
                    "correction": {"id": "lcat2", "note": "catalog.md", "title": "Catalog", "category": "supersedes", "replaces": "lcat1", "text": "Archive shelf A holds maps.", "date": "2026-06-08", "effective_from": "2026-06-07"},
                },
            ],
        },
        {
            "project": "orchard",
            "scope": "org",
            "hidden_title": "Frost",
            "events": [
                {
                    "tag": "orch-frost",
                    "source": {"id": "ofrost1", "note": "frost.md", "title": "Frost", "category": "fact", "text": "Last frost ends May 10."},
                    "decisions": [
                        {"id": "o_prune", "note": "prune.md", "title": "Prune", "category": "decision", "cite_title": "Frost", "text": "Uncover saplings May 12.", "review": "verified_revise"},
                        {"id": "o_graft", "note": "graft.md", "title": "Graft", "category": "decision", "mention_line_of": ("ofrost1", "Frost"), "text": "Graft scions after {LINE_PTR}.", "review": "verified_revise"},
                        {"id": "o_crew", "note": "crew.md", "title": "Crew", "category": "decision", "text": "Schedule crew for [[Prune]].", "review": "verified_revise"},
                        {"id": "o_old", "note": "dormant.md", "title": "Dormant", "category": "decision", "effective_from": "2026-01-01", "effective_to": "2026-02-15", "text": "January mulch per [[Frost]].", "review": "verified_retain"},
                        {"id": "o_crates", "note": "crates.md", "title": "Crates", "category": "decision", "read_first": "frost.md", "text": "Repair pine crates.", "review": "verified_retain"},
                        {"id": "o_fence", "note": "fence.md", "title": "Fence", "category": "decision", "text": "Oil north gate hinges.", "review": "verified_retain"},
                    ],
                    "correction": {"id": "ofrost2", "note": "frost.md", "title": "Frost", "category": "supersedes", "replaces": "ofrost1", "text": "Last frost ends May 28.", "date": "2026-06-09", "effective_from": "2026-06-08"},
                    "later_edit": {"id": "o_prune2", "note": "prune.md", "title": "Prune", "category": "supersedes", "replaces": "o_prune", "text": "Uncover saplings June 1.", "date": "2026-06-01"},
                },
                {
                    "tag": "orch-store",
                    "source": {"id": "ostore1", "note": "storage.md", "title": "Storage", "category": "fact", "text": "Cellar stays at 4C."},
                    "decisions": [
                        {"id": "o_cider", "note": "cider.md", "title": "Cider", "category": "decision", "cite_title": "Storage", "text": "Store cider barrels in cellar.", "review": "verified_revise"},
                        {"id": "o_apples", "note": "apples.md", "title": "Apples", "category": "decision", "mention_line_of": ("ostore1", "Storage"), "text": "Rack apples per {LINE_PTR}.", "review": "verified_revise"},
                        {"id": "o_old_jam", "note": "old_jam.md", "title": "OldJam", "category": "decision", "effective_from": "2026-02-01", "effective_to": "2026-04-01", "text": "Spring preserves per [[Storage]].", "review": "verified_retain"},
                        {"id": "o_labels", "note": "labels.md", "title": "Labels", "category": "decision", "read_first": "storage.md", "text": "Print linen labels.", "review": "verified_retain"},
                        {"id": "o_jars", "note": "jars.md", "title": "Jars", "category": "decision", "text": "Buy glass lids.", "review": "verified_retain"},
                    ],
                    "correction": {"id": "ostore2", "note": "storage.md", "title": "Storage", "category": "supersedes", "replaces": "ostore1", "text": "Cellar rises to 12C.", "date": "2026-06-10", "effective_from": "2026-06-09"},
                },
            ],
        },
    ]
    return train_specs, eval_specs


def _run_project_service(
    binary: Path,
    work: Path,
    spec: dict,
    *,
    exercise_revocation: bool = False,
    out_dir: Path | None = None,
) -> tuple[dict, dict]:
    """Run one synthetic project root through capture, two-client reviews, and export."""
    project = spec["project"]
    scope = spec["scope"]
    root = work / f"root-{project}"
    seeded_decisions = [
        dec
        for ev_spec in spec["events"]
        for dec in ev_spec["decisions"]
        if "cite_title" in dec
    ]
    _seed_project(root, project, scope, spec["hidden_title"], seeded_decisions)
    readers = ["person:alex", "person:bea"]
    live_read.write_policy(root, project, scope, 3600, readers, reviewers=readers)
    probe.sync(binary, root)

    revisions: dict = {}
    event_specs_in_order: list[dict] = []
    # Record line IDs of seeded src-cited decisions in case a later_edit supersedes one.
    with probe.client(binary, root, "alex") as reader:
        for dec in seeded_decisions:
            note = probe.call(reader, "read", vault=scope, note=dec["note"])
            line = note["lines"][0]
            revisions[dec["id"]] = (line["loc"]["line_id"], note["loc"]["checksum"], 0)

    for ev_spec in spec["events"]:
        with probe.client(binary, root, "alex") as writer:
            _append_row(writer, scope, ev_spec["source"], revisions)
        for dec in ev_spec["decisions"]:
            if "cite_title" in dec:
                continue
            with probe.client(binary, root, "alex") as writer:
                _append_row(writer, scope, dec, revisions)
        with probe.client(binary, root, "alex") as writer:
            _append_row(writer, scope, ev_spec["correction"], revisions)
        event_specs_in_order.append(ev_spec)

    # Read seeded plan checksum for retain evidence references.
    with probe.client(binary, root, "bea") as reader:
        plan_loc = probe.call(reader, "read", vault=scope, note="sources/plan.md")["loc"]
    plan_ref = {
        "project": project,
        "vault": scope,
        "note": "sources/plan.md",
        "checksum": plan_loc["checksum"],
    }

    alex_cred = live_read.issue_credential(binary, root, "person:alex")
    bea_cred = live_read.issue_credential(binary, root, "person:bea")
    cora_cred = live_read.issue_credential(binary, root, "person:cora")

    with live_read.api_server(binary, root) as addr:
        # List captured events in commit order via Client 2 (bea).
        list_pages = live_read.paginate_list(addr, bea_cred["token"], limit=10)
        listed_events = [c["event"] for _, page in list_pages for c in page["cases"]]
        if len(listed_events) != len(event_specs_in_order):
            raise RuntimeError(
                f"{project}: expected {len(event_specs_in_order)} captured events, got {len(listed_events)}"
            )

        # Submit explicit verdicts from TWO distinct service clients (alex and bea).
        for event_id, ev_spec in zip(listed_events, event_specs_in_order):
            pages = live_read.paginate_case(addr, bea_cred["token"], event_id, limit=20)
            corr_handle = pages[0][1]["correction"]["revision"]["handle"]
            by_note = {}
            for _, page in pages:
                for item in page["items"]:
                    by_note[item["candidate"]["revision"]["note"]] = item["candidate"]["revision"]["handle"]

            explicit_modes = {dec["note"]: (dec["id"], dec["review"]) for dec in ev_spec["decisions"]}
            exhaustive = ev_spec.get("exhaustive", True)

            for note_name, handle in sorted(by_note.items()):
                if note_name in explicit_modes:
                    dec_id, mode = explicit_modes[note_name]
                elif exhaustive:
                    # Unrelated decision from another event in the same vault: explicitly
                    # independently reviewed as retain (never left missing on exhaustive cases).
                    dec_id, mode = f"other-{note_name}", "verified_retain"
                else:
                    # On the incomplete-review event, leave unrelated prior decisions unreviewed.
                    continue

                tag = f"{ev_spec['tag']}:{dec_id}"
                if mode == "verified_revise":
                    _submit_verified_pair(
                        addr,
                        alex_cred["token"],
                        bea_cred["token"],
                        event_id=event_id,
                        candidate_handle=handle,
                        verdict="revise",
                        evidence=corr_handle,
                        tag=tag,
                    )
                elif mode == "verified_retain":
                    _submit_verified_pair(
                        addr,
                        alex_cred["token"],
                        bea_cred["token"],
                        event_id=event_id,
                        candidate_handle=handle,
                        verdict="retain",
                        evidence=plan_ref,
                        tag=tag,
                    )
                elif mode == "disputed":
                    live_read.submit(
                        addr,
                        alex_cred["token"],
                        {
                            "event": event_id,
                            "candidate": handle,
                            "verdict": "revise",
                            "evidence": corr_handle,
                            "request_id": _req_id(f"{tag}:alex"),
                        },
                    )
                    live_read.submit(
                        addr,
                        bea_cred["token"],
                        {
                            "event": event_id,
                            "candidate": handle,
                            "verdict": "retain",
                            "evidence": plan_ref,
                            "request_id": _req_id(f"{tag}:bea"),
                        },
                    )
                elif mode == "uncertain":
                    live_read.submit(
                        addr,
                        alex_cred["token"],
                        {
                            "event": event_id,
                            "candidate": handle,
                            "verdict": "uncertain",
                            "evidence": corr_handle,
                            "request_id": _req_id(f"{tag}:alex"),
                        },
                    )
                elif mode == "missing_inspected":
                    # Personal inspection only: read the note via MCP without submitting any verdict.
                    with probe.client(binary, root, "bea") as reader:
                        probe.call(reader, "read", vault=scope, note=note_name)
                else:
                    raise RuntimeError(f"unknown review mode {mode!r}")

    auth_file = _write_auth_file(
        work / f"export-auth-{project}.json",
        project=project,
        scope=scope,
        exporters=["person:bea"],
    )

    # If this project has a post-review backdated edit, export BEFORE the edit so we can
    # verify exact historical immutability of every original case after rebuild.
    has_later_edit = any("later_edit" in ev for ev in event_specs_in_order)
    pre_edit_bundle: dict | None = None
    if has_later_edit:
        pre_export_now = datetime.now(timezone.utc).replace(microsecond=0)
        with live_read.api_server(binary, root) as addr:
            pre_edit_bundle = export.export_cases(
                base_url=f"http://{addr}",
                auth_file=auth_file,
                token=bea_cred["token"],
                salt=FIXED_SALT,
                page_limit=2,
                synthetic=True,
                now_fn=lambda: pre_export_now,
            )

    # Apply any post-review backdated edit + index deletion + rebuild before export.
    rebuilt_after_later_edit = False
    for ev_spec in event_specs_in_order:
        if "later_edit" in ev_spec:
            with probe.client(binary, root, "alex") as writer:
                _append_row(writer, scope, ev_spec["later_edit"], revisions)
            shutil.rmtree(root / "index")
            probe.sync(binary, root)
            rebuilt_after_later_edit = True

    revocation_checks: dict[str, bool] = {}
    pre_edit_matches_post_rebuild = False
    # Sample export snapshot clock AFTER all events, reviews, and any later_edit have been recorded.
    export_now = datetime.now(timezone.utc).replace(microsecond=0)

    with live_read.api_server(binary, root) as addr:
        base_url = f"http://{addr}"
        # Fresh authorized export from Client 2 (bea).
        bundle1 = export.export_cases(
            base_url=base_url,
            auth_file=auth_file,
            token=bea_cred["token"],
            salt=FIXED_SALT,
            page_limit=2,
            synthetic=True,
            now_fn=lambda: export_now,
        )
        # Deterministic re-export with same salt and clock must match byte-for-byte.
        bundle2 = export.export_cases(
            base_url=base_url,
            auth_file=auth_file,
            token=bea_cred["token"],
            salt=FIXED_SALT,
            page_limit=5,
            synthetic=True,
            now_fn=lambda: export_now,
        )
        if json.dumps(bundle1, sort_keys=True) != json.dumps(bundle2, sort_keys=True):
            raise RuntimeError(f"{project}: non-deterministic export across page sizes")

        if pre_edit_bundle is not None:
            post_by_id = {c["case_id"]: c for c in bundle1["cases"]}
            for orig_case in pre_edit_bundle["cases"]:
                cid = orig_case["case_id"]
                if cid not in post_by_id:
                    raise RuntimeError(f"{project}: pre-edit case {cid} missing after rebuild")
                if post_by_id[cid] != orig_case:
                    raise RuntimeError(f"{project}: pre-edit case {cid} mutated after backdated edit and rebuild")
            pre_edit_matches_post_rebuild = True

        # Verify zero hidden-vault or raw-text leaks.
        raw_json = json.dumps(bundle1, sort_keys=True)
        for forbidden in (
            "Secret hidden record",
            "team/hidden",
            "person:alex",
            "person:bea",
            "person:cora",
            alex_cred["token"],
            bea_cred["token"],
            cora_cred["token"],
            "sources/plan.md",
            ".md",
        ):
            if forbidden in raw_json:
                raise RuntimeError(f"{project}: leaked forbidden string {forbidden!r} into export")

        if out_dir is not None:
            # Save a fresh bundle under the live clock while the service is available.
            bundle1 = export.export_to_file(
                out_path=out_dir / f"{project}.replay.json",
                base_url=base_url,
                auth_file=auth_file,
                token=bea_cred["token"],
                salt=FIXED_SALT,
                synthetic=True,
            )

        if exercise_revocation:
            # 1. Unauthorized exporter (alex has case read, NOT export authorization).
            try:
                export.export_cases(
                    base_url=base_url,
                    auth_file=auth_file,
                    token=alex_cred["token"],
                    salt=FIXED_SALT,
                    synthetic=True,
                    now_fn=lambda: export_now,
                )
                raise RuntimeError("expected alex to be denied without export authorization")
            except export.ExportAuthorizationError:
                revocation_checks["unlisted_exporter_denied"] = True

            # 2. Denied outsider (cora has hidden vault only): give cora a separate local
            # export-auth file so rejection isolates the live service's vault/scope boundary.
            cora_auth_file = _write_auth_file(
                work / f"export-auth-{project}-cora.json",
                project=project,
                scope=scope,
                exporters=["person:cora"],
            )
            try:
                export.export_cases(
                    base_url=base_url,
                    auth_file=cora_auth_file,
                    token=cora_cred["token"],
                    salt=FIXED_SALT,
                    synthetic=True,
                    now_fn=lambda: export_now,
                )
                raise RuntimeError("expected cora to be denied by service scope enforcement")
            except export.ExportAuthorizationError as exc:
                if "authorized_exporters" in str(exc):
                    raise RuntimeError(
                        f"expected service scope denial for cora, got local auth denial: {exc}"
                    ) from None
                revocation_checks["outsider_service_denied"] = True

            # 3. Mid-export export-grant revocation (caught by final recheck).
            def revoke_export_grant():
                _write_auth_file(
                    auth_file,
                    project=project,
                    scope=scope,
                    exporters=["person:bea"],
                    allow_export=False,
                )

            try:
                export.export_cases(
                    base_url=base_url,
                    auth_file=auth_file,
                    token=bea_cred["token"],
                    salt=FIXED_SALT,
                    synthetic=True,
                    now_fn=lambda: export_now,
                    recheck_hook=revoke_export_grant,
                )
                raise RuntimeError("expected mid-export auth revocation to abort export")
            except export.ExportAuthorizationError:
                revocation_checks["mid_export_grant_revocation_blocked"] = True

            # Restore export auth, then revoke service `readers` grant mid-export.
            _write_auth_file(auth_file, project=project, scope=scope, exporters=["person:bea"])

            def revoke_service_reader():
                live_read.write_policy(root, project, scope, 3600, ["person:alex"], reviewers=["person:alex"])

            try:
                export.export_cases(
                    base_url=base_url,
                    auth_file=auth_file,
                    token=bea_cred["token"],
                    salt=FIXED_SALT,
                    synthetic=True,
                    now_fn=lambda: export_now,
                    recheck_hook=revoke_service_reader,
                )
                raise RuntimeError("expected mid-export reader revocation to abort export")
            except export.ExportAuthorizationError:
                revocation_checks["mid_export_reader_revocation_blocked"] = True

            # Restore readers, then revoke bea's bearer credential.
            live_read.write_policy(root, project, scope, 3600, readers, reviewers=readers)
            live_read.revoke_credential(binary, root, bea_cred["id"])
            try:
                export.export_cases(
                    base_url=base_url,
                    auth_file=auth_file,
                    token=bea_cred["token"],
                    salt=FIXED_SALT,
                    synthetic=True,
                    now_fn=lambda: export_now,
                )
                raise RuntimeError("expected revoked credential to abort export")
            except export.ExportAuthorizationError:
                revocation_checks["revoked_credential_blocked"] = True

    return bundle1, {
        "project": project,
        "rebuilt_after_later_edit": rebuilt_after_later_edit,
        "pre_edit_matches_post_rebuild": pre_edit_matches_post_rebuild,
        "revocation_checks": revocation_checks,
    }


def _check_future_data_mutations(bundles: list[dict]) -> dict[str, str]:
    """Verify that future-data and leakage mutations are strictly rejected."""
    rejected: dict[str, str] = {}

    # 1. Post-change edge kind injected into pre_correction.
    mut1 = deepcopy(bundles)
    cand = next(c for c in mut1[0]["cases"][0]["pre_correction"]["candidates"] if c["paths"])
    cand["paths"][0][0]["edge_kind"] = "supersedes"
    try:
        benchmark.run_benchmark(mut1, budget=3, synthetic_fixture=True)
        raise RuntimeError("post-change edge mutation was not rejected")
    except benchmark.LeakageError as exc:
        rejected["post_change_edge"] = str(exc)

    # 2. Future verdict field injected directly into pre_correction candidate.
    mut2 = deepcopy(bundles)
    mut2[0]["cases"][0]["pre_correction"]["candidates"][0]["verdict"] = "revise"
    try:
        benchmark.run_benchmark(mut2, budget=3, synthetic_fixture=True)
        raise RuntimeError("future verdict feature mutation was not rejected")
    except benchmark.LeakageError as exc:
        rejected["future_verdict_feature"] = str(exc)

    # 3. Correction ID encoding outcome.
    mut3 = deepcopy(bundles)
    mut3[0]["cases"][0]["case_id"] = "case_revise_0001"
    try:
        benchmark.run_benchmark(mut3, budget=3, synthetic_fixture=True)
        raise RuntimeError("outcome-encoding case_id mutation was not rejected")
    except benchmark.LeakageError as exc:
        rejected["outcome_encoding_case_id"] = str(exc)

    # 4. Pre-correction boundary includes correction commit (before_through >= commit_order).
    mut4 = deepcopy(bundles)
    mut4[0]["cases"][0]["timeline"]["before_through"] = mut4[0]["cases"][0]["timeline"]["commit_order"]
    try:
        benchmark.run_benchmark(mut4, budget=3, synthetic_fixture=True)
        raise RuntimeError("post-change boundary mutation was not rejected")
    except benchmark.LeakageError as exc:
        rejected["post_change_boundary"] = str(exc)

    # 5. Future candidate observation date after correction recorded_at.
    mut5 = deepcopy(bundles)
    mut5[0]["cases"][0]["pre_correction"]["candidates"][0]["observed"] = "2099-01-01"
    try:
        benchmark.run_benchmark(mut5, budget=3, synthetic_fixture=True)
        raise RuntimeError("future observation date mutation was not rejected")
    except benchmark.LeakageError as exc:
        rejected["future_observation_date"] = str(exc)

    return rejected


def run_end_to_end(binary: Path, *, budget: int = 3, out_dir: Path | None = None) -> dict:
    """Execute the complete two-client multi-project export + replay verification."""
    binary = binary.resolve()
    train_specs, eval_specs = _build_project_scenarios()

    with tempfile.TemporaryDirectory(prefix="exograph-replay-fixture-") as tmp:
        work = Path(tmp)
        old_env = dict(os.environ)
        try:
            path = old_env.get("PATH", os.defpath)
            os.environ.clear()
            os.environ.update(
                HOME=tmp,
                PATH=path,
                TZ="UTC",
                GIT_CONFIG_NOSYSTEM="1",
                GIT_CONFIG_GLOBAL=os.devnull,
                GIT_AUTHOR_NAME="Test",
                GIT_AUTHOR_EMAIL="test@example.test",
                GIT_COMMITTER_NAME="Test",
                GIT_COMMITTER_EMAIL="test@example.test",
            )
            bundles: list[dict] = []
            project_notes: list[dict] = []

            # The denial probes change grants and revoke credentials. Give them
            # their own service root and never save or score that run.
            probe_work = work / "revocation"
            probe_work.mkdir()
            _, denial = _run_project_service(binary, probe_work, train_specs[0], exercise_revocation=True)

            for spec in train_specs:
                bundle, note = _run_project_service(binary, work, spec, out_dir=out_dir)
                bundles.append(bundle)
                project_notes.append(note)

            # Advance past BOTH train corrections AND train review timestamps so
            # eval cases begin strictly after all train labels became available.
            train_max_dt = max(
                export.parse_utc(benchmark._case_label_available_at(c))
                for b in bundles
                for c in b["cases"]
            )
            while datetime.now(timezone.utc) <= train_max_dt + timedelta(seconds=1):
                time.sleep(0.1)

            for spec in eval_specs:
                bundle, note = _run_project_service(binary, work, spec, out_dir=out_dir)
                bundles.append(bundle)
                project_notes.append(note)
        finally:
            os.environ.clear()
            os.environ.update(old_env)

        eval_clock = datetime.now(timezone.utc).replace(microsecond=0)
        report_a = benchmark.run_benchmark(bundles, budget=budget, now=eval_clock)
        report_b = benchmark.run_benchmark(bundles, budget=budget, now=eval_clock)
        if json.dumps(report_a, sort_keys=True) != json.dumps(report_b, sort_keys=True):
            raise RuntimeError("offline replay benchmark was not deterministic")

        rejected_mutations = _check_future_data_mutations(bundles)

        # Single-project insufficiency check.
        single_report = benchmark.run_benchmark([bundles[0]], budget=budget, now=eval_clock)
        if (
            single_report["sample_sufficiency"]["label"] != "insufficient"
            or "single_project" not in single_report["sample_sufficiency"]["reasons"]
        ):
            raise RuntimeError("single-project sample was not labeled insufficient")

        return {
            "deterministic": True,
            "benchmark": report_a,
            "single_project_sufficiency": single_report["sample_sufficiency"],
            "revocation_checks": denial["revocation_checks"],
            "rebuilt_after_later_edit": any(n["rebuilt_after_later_edit"] for n in project_notes),
            "pre_edit_matches_post_rebuild": any(
                n["pre_edit_matches_post_rebuild"] for n in project_notes
            ),
            "rejected_mutations": rejected_mutations,
        }


def _find_default_binary() -> Path:
    for var in ("EXOGRAPH", "EXOGRAPH_BIN", "EXOGRAPH_BINARY"):
        val = os.environ.get(var)
        if val:
            return Path(val)
    return Path(__file__).resolve().parents[3] / "rattle/rust/target/debug/exograph"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--binary",
        type=Path,
        default=_find_default_binary(),
        help="Path to the portable exograph binary",
    )
    parser.add_argument("--budget", type=int, default=3, help="Inspection budget K (default: 3)")
    parser.add_argument(
        "--export-dir",
        type=Path,
        help="Optional directory to save the 0600 exported replay bundles for manual inspection or GNN scorer runs",
    )
    args = parser.parse_args(argv)
    if not args.binary.is_file():
        print(f"FAIL exograph binary not found: {args.binary}", file=sys.stderr)
        return 2
    result = run_end_to_end(args.binary, budget=args.budget, out_dir=args.export_dir)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
