#!/usr/bin/env python3
"""Compare a preserved read packet captured at dispatch with a current scoped reading."""

import argparse
from datetime import date
import hashlib
import json
from pathlib import Path
import shutil
import sys
import tempfile

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "current-answer"), str(HERE.parents[1] / "eval")]

import current_answer as resolver  # noqa: E402
from packet import (  # noqa: E402
    DIGEST_RE,
    PacketError,
    PacketRecorder,
    PacketReplay,
    build_packet,
    load_and_validate_packet,
    serialize_packet,
    validate_out_path,
    validate_packet_data,
    write_packet_file,
)
from sandbox import (  # noqa: E402
    Incomplete,
    ServerUnavailable,
    Unavailable,
    contained_note_path,
    read_config,
    safe_tmp_base,
    serve_scratch,
    snapshot_vault,
    strip_repos_offline,
    valid_note_path,
    valid_vault,
)

READING_GROUPS = ("choices", "previous", "upcoming", "unconfirmed", "undated")
LIMITS = [
    "A preserved read packet shows what Exograph served in that scoped read, not what a person noticed, remembered or read elsewhere.",
    "Missing, unbound, mismatched or incomplete packets leave historical dispatch evidence unknown; write timestamps never substitute for a capture.",
    "Access is enforced against the current root. Newly restricted or absent notes, lines and changed or removed source files are withheld rather than displayed from an older packet.",
    "Offline comparison checks surviving notes in the selected vault without fetching repositories or verifying code anchor drift.",
]


def parse_day(text):
    if date.fromisoformat(text).isoformat() != text:
        raise ValueError("expected YYYY-MM-DD")
    return text


def empty_reading(state, reason):
    return {
        "state": state,
        "reason": reason,
        "warnings": [],
        **{group: [] for group in READING_GROUPS},
    }


def _enrich_and_trim(receipt, line, *, current_files=None):
    """Include observation date, remove unchecked offline anchor fields, and gate source files."""
    receipt = dict(receipt)
    receipt["date"] = line.obs.get("date")
    receipt.pop("has_source", None)
    anchors = []
    for anchor in receipt.get("anchors", []):
        entry = dict(anchor)
        entry.pop("drift", None)
        anchors.append(entry)
    receipt["anchors"] = anchors
    sources = []
    for source in receipt.get("sources", []):
        entry = dict(source)
        file_info = entry.get("file")
        if current_files is not None and file_info is not None:
            note_rel = file_info.get("note")
            recorded_checksum = file_info.get("checksum")
            if note_rel not in current_files:
                entry["file"] = None
                entry["resolved"] = False
                entry["current_status"] = "unavailable"
            else:
                current_checksum = "sha256:" + hashlib.sha256(
                    current_files[note_rel].encode("utf-8")
                ).hexdigest()
                if current_checksum != recorded_checksum:
                    # Never silently attribute a newer file's checksum to the historical reading
                    # or retain metadata for a modified/redacted source file.
                    entry["file"] = None
                    entry["resolved"] = False
                    entry["current_status"] = "changed"
                else:
                    entry["file"] = {
                        "vault": file_info["vault"],
                        "note": note_rel,
                        "checksum": recorded_checksum,
                    }
                    entry["current_status"] = "unchanged"
        sources.append(entry)
    receipt["sources"] = sources
    return receipt


def _normalize_reading(raw, answer, *, current_files=None):
    """Map current_answer's result into choices / disputed / negative-result (none) / unknown."""
    raw_state = raw["state"]
    raw_reason = raw["reason"]

    if raw_state == "current":
        state, reason = "current", None
    elif raw_state == "disputed":
        state, reason = "disputed", raw_reason
    elif raw_state == "previous":
        state, reason = "none", "ended"
    elif raw_state == "unknown" and raw_reason == "not_yet":
        state, reason = "none", "not_yet"
    elif raw_state == "unknown" and raw_reason == "no_evidence":
        state, reason = "none", "no_matching_observation"
    else:
        state, reason = "unknown", raw_reason

    lines_by_id = answer.reader.lines
    groups = {}
    for target_key, source_key in (
        ("choices", "current"),
        ("previous", "previous"),
        ("upcoming", "upcoming"),
        ("unconfirmed", "unconfirmed"),
        ("undated", "undated"),
    ):
        groups[target_key] = [
            _enrich_and_trim(item, lines_by_id[item["id"]], current_files=current_files)
            for item in raw[source_key]
        ]

    warnings = []
    if any(line.obs["anchors"] for line in lines_by_id.values()):
        warnings.append("code_not_checked")
    displayed = [item for rows in groups.values() for item in rows]
    if any(
        not line.obs.get("provenance")
        or not (line.obs["sources"] or line.obs["anchors"])
        or any(not s["resolved"] for s in line.obs["sources"])
        for line in lines_by_id.values()
    ) or any(any(not s["resolved"] for s in item["sources"]) for item in displayed):
        warnings.append("incomplete_evidence")

    return {
        "state": state,
        "reason": reason,
        "warnings": warnings,
        **groups,
    }


class StrictClient:
    """Enforce the same search completeness checks on live reads as on replayed packets."""

    def __init__(self, client):
        self.client = client

    def call(self, tool, args):
        ok, body = self.client.call(tool, args)
        if ok and tool == "search" and any(k in body for k in ("skipped", "unindexed", "partial")):
            raise Incomplete
        return ok, body


def _materialize_referenced_notes(answer):
    """Ensure every observation line in the resolution has its full note cached for access checks."""
    for line in sorted(answer.reader.lines.values(), key=lambda x: x.key):
        answer.reader.places(line)


def _check_direct_observation_search_agreement(answer, vault, note, query):
    """Verify live or replayed searches dropped no observation that the resolver counts as a
    match. Words are compared as `Reader.matches` compares them: folded, and anywhere in the
    text, so `limit` is found in `limits`. A line matches if it holds a query word and the
    note's title holds every word that the line lacks."""
    loc = {"vault": vault, "note": note}
    note_key = resolver.note_of(loc)
    whole = answer.reader.notes.get(note_key)
    if whole is None:
        raise Incomplete
    rows, found = whole
    seed_keys = {seed.key for seed in answer.seeds}
    query_words = [resolver.fold(w) for w in resolver.words_of(query)]
    # The note was read whole, so its title is taken from that text and nothing more is asked.
    title = answer.reader.written_title({**loc, "checksum": answer.reader.checksums[note_key]})
    for num, obs in found.items():
        if resolver.key_of(obs["loc"]) in seed_keys:
            continue
        row = resolver.fold(rows.get(num, ""))
        missing = [word for word in query_words if word not in row]
        if len(missing) == len(query_words):
            # Only the title can hold the words: the server gives the note for that and not
            # this line, so a title-only match is never refused here.
            continue
        # A title that the text does not settle may hold the missing words.
        if not missing or title is None or all(word in resolver.fold(title) for word in missing):
            raise Incomplete


def _resolve_scoped(client, vault, note, effective, query, note_checksum=None):
    """Run current_answer.Answer on one exact note and ensure all referenced notes are read whole."""
    reader = resolver.Reader(StrictClient(client))
    loc = {"vault": vault, "note": note}
    where = {"vault": [vault], "path": resolver.within(loc)}

    # Always read the target note whole so even a negative result proves a complete read.
    first_page = reader.read_of(loc, max_lines=resolver.NOTE_LINES)
    if resolver.cut(first_page):
        raise Incomplete
    checksum = first_page["loc"]["checksum"]
    if note_checksum is not None and checksum != note_checksum:
        raise Incomplete
    whole_loc = {"vault": vault, "note": note, "checksum": checksum}
    if reader.whole(whole_loc) is None:
        raise Incomplete

    answer = resolver.Answer(reader, query, where, effective, resolver.note_of(loc))
    # Materialize referenced cross-notes INSIDE the convergence loop so check_whole/check_ends
    # verify every materialized note before convergence completes.
    while True:
        asked = len(reader.asked)
        raw = answer.result()
        _materialize_referenced_notes(answer)
        if len(reader.asked) == asked:
            break
    if reader.full or raw["reason"] in ("incomplete", "damaged_text", "no_vault", "no_such_project"):
        raise Incomplete
    _check_direct_observation_search_agreement(answer, vault, note, query)
    return raw, answer


def _open_verified_vault(binary, root: Path, actor, chain, vault, note, scratch: Path):
    original_config = read_config(root)
    settings = strip_repos_offline(binary, scratch, original_config)
    # Check caller identity chain and vault access BEFORE walking the vault directory.
    with serve_scratch(binary, scratch / "access", actor, chain, vault, settings, {}) as (_, status, _):
        caller = {"actor": actor, "chain": status["server"]["chain"]}
    files = snapshot_vault(root, vault)
    if note not in files or note.startswith(("sources/", ".exograph/")):
        raise Unavailable
    return original_config, settings, caller, files


def _verify_root_unchanged(root: Path, vault, original_config, original_files):
    if snapshot_vault(root, vault) != original_files or read_config(root) != original_config:
        raise Incomplete


def _extract_preserved_note_texts(packet, dispatch_answer, vault):
    """Reconstruct exact preserved Markdown bytes for every note materialized by dispatch_answer."""
    replay = PacketReplay(packet["responses"])
    preserved = {}
    for note_key, whole in dispatch_answer.reader.notes.items():
        if whole is None:
            raise PacketError("incomplete_packet", "referenced note was not read whole")
        prefix = vault + ":"
        if not note_key.startswith(prefix):
            raise PacketError("invalid_packet", "referenced note outside vault")
        note_rel = note_key[len(prefix):]
        # This path names a file in the verification scratch: it must stay inside the vault
        # there, and out of `.exograph/`, where the author records of the current root go.
        if not contained_note_path(note_rel):
            raise PacketError("invalid_packet", "referenced note path outside vault")
        checksum = dispatch_answer.reader.checksums.get(note_key)
        if not checksum:
            raise PacketError("invalid_packet", "missing note checksum")
        text, size, extra = "", resolver.NOTE_LINES, {}
        for _ in range(resolver.MAX_PAGES):
            _, body = replay.call(
                "read",
                {"vault": vault, "note": note_rel, "verbosity": "detailed", **extra, "max_lines": size},
            )
            text += body["text"]
            if not body["truncated"]:
                break
            extra = {"lines": body["next"]}
        else:
            raise PacketError("incomplete_packet", "note read exceeded page limit")
        if "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest() != checksum:
            raise PacketError("invalid_packet", "preserved note text checksum mismatch")
        preserved[note_rel] = text
    return preserved


def _verify_packet_consistency(packet):
    """Verify every read and search response naming the same observation agrees on all fields."""
    observed = {}
    for row in packet["responses"]:
        tool, body = row["tool"], row["body"]
        items = []
        if tool == "read":
            items = body.get("lines") or []
        elif tool == "search":
            items = [hit["line"] for hit in body.get("hits") or [] if "line" in hit]
        for obs in items:
            loc = obs["loc"]
            key = (loc["vault"], loc["note"], loc["lines"][0], loc["line_id"])
            existing = observed.get(key)
            if existing is None:
                observed[key] = obs
            elif existing != obs:
                raise PacketError("invalid_packet", "inconsistent observation metadata across responses")


def _obs_core_tuple(obs, *, include_closure=False):
    valid = obs.get("valid")
    # Who wrote a line, and of which kind, decides whether an endorsement counts. It is read
    # with [] so that a line without an attribution cannot be verified at all.
    author = obs["author"]
    base = (
        obs["loc"]["lines"][0],
        obs["loc"]["line_id"],
        obs.get("category"),
        obs.get("provenance"),
        author["actor"],
        author["kind"],
        tuple(author["chain"]),
        # What a citation names and where in it, as the line's own Markdown gives them.
        # `resolved` is left out: the cited files are not in the verification scratch.
        tuple((s["target"], s.get("at")) for s in obs["sources"]),
        obs.get("date"),
        obs.get("written"),
        obs.get("unsourced"),
        valid.get("from") if isinstance(valid, dict) else None,
        tuple((p["type"], p["target"], p["line_id"]) for p in obs.get("pointers") or []),
        tuple(a["anchor"] for a in obs.get("anchors") or []),
    )
    if not include_closure:
        return base
    sup = tuple(sorted(loc["line_id"] for loc in obs.get("superseded_by") or []))
    return (*base, valid.get("to") if isinstance(valid, dict) else None, sup)


def _search_hit_signature(body):
    return (
        body.get("match"),
        tuple(
            sorted(
                (
                    hit["loc"].get("note"),
                    tuple(hit["loc"].get("lines") or ()),
                    hit["loc"].get("line_id"),
                    hit.get("matched"),
                )
                for hit in body.get("hits") or []
            )
        ),
    )


def _verify_packet_against_server(
    binary, scratch: Path, actor, chain, vault, settings, current_files, packet, dispatch_answer
):
    """Cross-check packet metadata and search hits against the authoritative Exograph binary
    indexed solely over the packet's own preserved Markdown note bytes."""
    preserved_notes = _extract_preserved_note_texts(packet, dispatch_answer, vault)
    verify_files = {
        rel: text for rel, text in current_files.items() if rel.startswith(".exograph/authors/")
    }
    verify_files.update(preserved_notes)

    try:
        with serve_scratch(
            binary, scratch / "verify_packet", actor, chain, vault, settings, verify_files
        ) as (client, _, server):
            verify_reader = resolver.Reader(StrictClient(client))
            resolved_line_keys = set(dispatch_answer.reader.lines)

            # 1. Verify every materialized note's parsed observations match the authoritative server.
            for note_rel, text in preserved_notes.items():
                note_key = resolver.note_of({"vault": vault, "note": note_rel})
                checksum = "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()
                auth_whole = verify_reader.whole({"vault": vault, "note": note_rel, "checksum": checksum})
                if auth_whole is None:
                    raise PacketError("incomplete_packet", "preserved note could not be verified")
                _, auth_found = auth_whole
                _, pkt_found = dispatch_answer.reader.notes[note_key]
                if set(auth_found) != set(pkt_found):
                    raise PacketError("invalid_packet", "packet observation lines disagree with note text")
                for num in auth_found:
                    obs_key = resolver.key_of(auth_found[num]["loc"])
                    in_closure = obs_key in resolved_line_keys
                    if _obs_core_tuple(auth_found[num], include_closure=in_closure) != _obs_core_tuple(
                        pkt_found[num], include_closure=in_closure
                    ):
                        raise PacketError(
                            "invalid_packet", "packet observation metadata disagrees with note text"
                        )

            # 2. Verify every path-scoped search response agrees with the authoritative server.
            for row in packet["responses"]:
                if row["tool"] != "search" or "path" not in row["args"]:
                    continue
                ok, auth_body = client.call("search", row["args"])
                if not ok or any(k in auth_body for k in ("skipped", "unindexed", "partial")):
                    raise PacketError("incomplete_packet", "authoritative search verification failed")
                if _search_hit_signature(auth_body) != _search_hit_signature(row["body"]):
                    raise PacketError("invalid_packet", "packet search hits disagree with note text")

            if server.violations:
                raise PacketError("incomplete_packet", "server shape violation during packet verification")
    except PacketError:
        raise
    except (Incomplete, Unavailable, ServerUnavailable, OSError, RuntimeError, ValueError, KeyError, TypeError) as error:
        raise PacketError("invalid_packet", "packet failed authoritative verification") from error


def _replay_verified_packet(packet, scope):
    """Validate and replay a packet strictly, ensuring zero unused or inconsistent responses."""
    validate_packet_data(packet, scope, expected_digest=packet["digest"])
    _verify_packet_consistency(packet)
    replay = PacketReplay(packet["responses"])
    raw, answer = _resolve_scoped(
        replay, scope["vault"], scope["note"], scope["effective"], scope["query"]
    )
    if replay.unused_keys():
        raise PacketError("invalid_packet", "packet contains unused responses")
    return raw, answer


def capture_packet(binary, root: Path, actor, chain, vault, note, effective, query):
    """Capture a verified, self-contained read packet without mutating root."""
    tmp_base = safe_tmp_base(root)
    scope = {"vault": vault, "note": note, "effective": effective, "query": query}
    with tempfile.TemporaryDirectory(dir=tmp_base) as tmp:
        scratch = Path(tmp)
        original_config, settings, caller, files = _open_verified_vault(
            binary, root, actor, chain, vault, note, scratch
        )
        note_checksum = "sha256:" + hashlib.sha256(files[note].encode("utf-8")).hexdigest()
        with serve_scratch(binary, scratch / "read", actor, chain, vault, settings, files) as (
            client,
            _,
            server,
        ):
            recorder = PacketRecorder(client)
            _resolve_scoped(recorder, vault, note, effective, query, note_checksum=note_checksum)
            if server.violations:
                raise Incomplete
        _verify_root_unchanged(root, vault, original_config, files)
        packet = build_packet(scope, caller, recorder.rows())
        # Run the exact replay validation and 2 MiB size check before reporting capture success.
        serialize_packet(packet)
        _, dispatch_answer = _replay_verified_packet(packet, scope)
        # And the check that `compare` will make of it, over the packet's own notes alone. A
        # search that gave hits of notes the packet does not hold fails here and not later: a
        # note with a path too long for the `path` of a search is searched with its siblings.
        try:
            _verify_packet_against_server(
                binary, scratch, actor, chain, vault, settings, files, packet, dispatch_answer
            )
        except PacketError as error:
            raise PacketError(
                "unverifiable_capture", "the packet's own notes do not give the same reading"
            ) from error
    return packet


def _all_dispatch_lines_currently_readable(dispatch_answer, current_reader, current_files, vault):
    """Verify every observation line in the dispatch resolution is still present verbatim
    in a note currently readable by this caller in the current root."""
    referenced_lines = list(dispatch_answer.reader.lines.values())
    for line in referenced_lines:
        obs = line.obs
        loc = obs["loc"]
        if loc["vault"] != vault:
            return False
        note_rel = loc["note"]
        if note_rel not in current_files:
            return False
        checksum = "sha256:" + hashlib.sha256(current_files[note_rel].encode("utf-8")).hexdigest()
        try:
            whole = current_reader.whole({"vault": vault, "note": note_rel, "checksum": checksum})
        except (Incomplete, resolver.DamagedText, resolver.Moved, resolver.ToolError):
            return False
        if whole is None:
            return False
        rows, found = whole
        line_id = loc["line_id"]
        current_quotes = {
            rows.get(num)
            for num, current_obs in found.items()
            if current_obs["loc"]["line_id"] == line_id
        }
        dispatch_places = dispatch_answer.reader.places(line) or [(loc["lines"][0], line.quote)]
        if any(quote not in current_quotes for _, quote in dispatch_places):
            return False
    return True


def _replaces_chain(current_answer, start_id, target_id):
    """Return True if start_id directly or transitively replaces target_id in current_answer."""
    seen = set()
    todo = [start_id]
    lines = current_answer.reader.lines
    while todo:
        key = todo.pop(0)
        if key in seen:
            continue
        seen.add(key)
        line = lines.get(key)
        if line is None:
            continue
        for replaced in line.replaces:
            rid = resolver.key_of(replaced)
            if rid == target_id:
                return True
            if rid not in seen:
                todo.append(rid)
    return False


def _citation_brief(item):
    return {
        "id": item["id"],
        "vault": item["vault"],
        "note": item["note"],
        "line": item["line"],
        "quote": item["quote"],
        "from": item["from"],
        "to": item["to"],
        "date": item["date"],
        "written": item["written"],
        "by": item["by"],
        "sources": item["sources"],
        "anchors": item["anchors"],
        "replaces": item["replaces"],
        "replaced_by": item["replaced_by"],
    }


def _describe_difference(dispatch_reading, current_reading, current_answer):
    """Build status, difference, and supportable_claims from normalized dispatch and current readings."""
    d_state = dispatch_reading["state"]
    c_state = current_reading["state"]
    d_known = d_state != "unknown"
    c_known = c_state != "unknown"

    if not d_known or not c_known:
        reason = current_reading["reason"] if not c_known else dispatch_reading["reason"]
        return (
            "unknown",
            {
                "kind": "unknown",
                "reason": reason,
                "originally_evidenced": dispatch_reading["choices"],
                "currently_evidenced": current_reading["choices"],
                "changes": [],
            },
            {
                "dispatch_evidence_known": d_known,
                "current_evidence_known": c_known,
                "comparison_supported": False,
                "dispatch_choice_supported": d_state == "current",
                "current_choice_supported": c_state == "current",
                "dispatch_differs_from_current": None,
                "can_infer_dispatch_from_timestamps": False,
            },
        )

    d_choices = dispatch_reading["choices"]
    c_choices = current_reading["choices"]
    d_by_id = {item["id"]: item for item in d_choices}
    c_by_id = {item["id"]: item for item in c_choices}

    base_claims = {
        "dispatch_evidence_known": True,
        "current_evidence_known": True,
        "comparison_supported": True,
        "dispatch_choice_supported": d_state == "current",
        "current_choice_supported": c_state == "current",
        "can_infer_dispatch_from_timestamps": False,
    }

    if d_state == c_state and set(d_by_id) == set(c_by_id) and len(d_choices) == len(c_choices):
        # Choice(s) for this effective day did not change (independent of presentation order).
        # Check if a later superseder now closes an unchanged choice after this effective day.
        later_annotations = []
        has_later_supersession = False
        for choice_id in sorted(d_by_id):
            orig = d_by_id[choice_id]
            curr = c_by_id[choice_id]
            if curr["to"] != orig["to"]:
                closing_replacers = []
                if current_answer is not None and curr["to"] is not None:
                    for rid in sorted(set(curr["replaced_by"])):
                        rline = current_answer.reader.lines.get(rid)
                        if (
                            rline is not None
                            and current_answer.confirmed(rline)
                            and not current_answer.void(rline)
                            and rline.start == curr["to"]
                        ):
                            rec = _enrich_and_trim(current_answer.receipt(rline), rline)
                            closing_replacers.append(_citation_brief(rec))
                if (
                    curr["to"] is not None
                    and closing_replacers
                    and (orig["to"] is None or curr["to"] < orig["to"])
                ):
                    has_later_supersession = True
                    later_annotations.append(
                        {
                            "relation": "later_superseded",
                            "original": _citation_brief(orig),
                            "current": _citation_brief(curr),
                            "previous_to": orig["to"],
                            "new_to": curr["to"],
                            "superseded_by": closing_replacers,
                        }
                    )
                else:
                    relation = (
                        "validity_reopened"
                        if curr["to"] is None
                        else "validity_extended"
                        if orig["to"] is not None and curr["to"] > orig["to"]
                        else "validity_changed"
                    )
                    later_annotations.append(
                        {
                            "relation": relation,
                            "original": _citation_brief(orig),
                            "current": _citation_brief(curr),
                            "previous_to": orig["to"],
                            "new_to": curr["to"],
                            "superseded_by": closing_replacers,
                        }
                    )
        if not later_annotations:
            kind = "unchanged"
        elif has_later_supersession and all(c["relation"] == "later_superseded" for c in later_annotations):
            kind = "same_choice_later_superseded"
        else:
            kind = "same_choice_validity_changed"
        return (
            "unchanged",
            {
                "kind": kind,
                "reason": None,
                "originally_evidenced": d_choices,
                "currently_evidenced": c_choices,
                "changes": later_annotations,
            },
            {**base_claims, "dispatch_differs_from_current": False},
        )

    # Dispatch and current readings differ for the same effective day.
    changes = []
    if d_state == "current" and c_state == "current":
        orig = d_choices[0]
        curr = c_choices[0]
        if _replaces_chain(current_answer, curr["id"], orig["id"]):
            kind = "superseded_after_dispatch"
            changes.append(
                {
                    "relation": "superseded",
                    "original": _citation_brief(orig),
                    "current": _citation_brief(curr),
                    "effective_from": curr["from"],
                    "observed": curr["date"],
                    "written": curr["written"],
                }
            )
        else:
            kind = "changed_after_dispatch"
            changes.append(
                {
                    "relation": "replaced_choice",
                    "original": _citation_brief(orig),
                    "current": _citation_brief(curr),
                }
            )
    elif d_state == "current" and c_state == "disputed":
        kind = "disputed_after_dispatch"
        orig = d_choices[0]
        for curr in c_choices:
            if curr["id"] != orig["id"]:
                changes.append(
                    {
                        "relation": "conflicting_choice",
                        "original": _citation_brief(orig),
                        "current": _citation_brief(curr),
                        "effective_from": curr["from"],
                        "observed": curr["date"],
                        "written": curr["written"],
                    }
                )
    elif d_state in ("current", "disputed") and c_state == "none":
        kind = "withdrawn_after_dispatch"
        prev_by_id = {item["id"]: item for item in current_reading["previous"]}
        for orig in d_choices:
            now_prev = prev_by_id.get(orig["id"])
            ended = now_prev.get("ended") if now_prev else None
            closers = []
            if (
                now_prev is not None
                and ended is not None
                and ended.get("how") in ("replaced", "withdrawn")
                and current_answer is not None
                and orig["id"] in current_answer.reader.lines
            ):
                orig_line = current_answer.reader.lines[orig["id"]]
                for rline in current_answer.replacements(orig_line):
                    if current_answer.confirmed(rline) and rline.start == ended.get("on"):
                        closers.append(
                            _citation_brief(_enrich_and_trim(current_answer.receipt(rline), rline))
                        )
            changes.append(
                {
                    "relation": "withdrawn_or_ended",
                    "original": _citation_brief(orig),
                    "ended": ended,
                    "closed_by": closers,
                }
            )
    elif d_state == "none" and c_state in ("current", "disputed"):
        kind = "added_after_dispatch"
        for curr in c_choices:
            changes.append(
                {
                    "relation": "added",
                    "current": _citation_brief(curr),
                    "effective_from": curr["from"],
                    "observed": curr["date"],
                    "written": curr["written"],
                }
            )
    else:
        kind = "changed_after_dispatch"
        changes.append(
            {
                "relation": "state_changed",
                "from_state": d_state,
                "to_state": c_state,
                "originally_evidenced": [_citation_brief(x) for x in d_choices],
                "currently_evidenced": [_citation_brief(x) for x in c_choices],
            }
        )

    return (
        "changed",
        {
            "kind": kind,
            "reason": None,
            "originally_evidenced": d_choices,
            "currently_evidenced": c_choices,
            "changes": changes,
        },
        {**base_claims, "dispatch_differs_from_current": True},
    )


def compare_history(
    binary,
    root: Path,
    actor,
    chain,
    vault,
    note,
    effective,
    query,
    packet_path: Path | None = None,
    expected_digest: str | None = None,
):
    """Compare a preserved dispatch read packet with a current scoped reading."""
    scope = {"vault": vault, "note": note, "effective": effective, "query": query}

    try:
        tmp_base = safe_tmp_base(root)
        with tempfile.TemporaryDirectory(dir=tmp_base) as tmp:
            scratch = Path(tmp)
            original_config, settings, _, files = _open_verified_vault(
                binary, root, actor, chain, vault, note, scratch
            )
            note_checksum = "sha256:" + hashlib.sha256(files[note].encode("utf-8")).hexdigest()
            with serve_scratch(binary, scratch / "current", actor, chain, vault, settings, files) as (
                client,
                _,
                server,
            ):
                current_raw, current_answer = _resolve_scoped(
                    client, vault, note, effective, query, note_checksum=note_checksum
                )
                if server.violations:
                    raise Incomplete
                current_reading = _normalize_reading(current_raw, current_answer)

                # Now evaluate the preserved dispatch read packet, strictly within
                # the current caller's verified access boundary.
                if packet_path is None:
                    dispatch_reading = empty_reading("unknown", "missing_packet")
                elif expected_digest is None:
                    # Scope alone cannot distinguish two captures of the same vault/note/day/query
                    # taken before and after a correction; require an independently retained digest.
                    dispatch_reading = empty_reading("unknown", "unbound_packet")
                else:
                    try:
                        packet = load_and_validate_packet(
                            packet_path, scope, expected_digest=expected_digest
                        )
                        dispatch_raw, dispatch_answer = _replay_verified_packet(packet, scope)
                        _verify_packet_against_server(
                            binary, scratch, actor, chain, vault, settings, files, packet, dispatch_answer
                        )
                        if not _all_dispatch_lines_currently_readable(
                            dispatch_answer, current_answer.reader, files, vault
                        ):
                            dispatch_reading = empty_reading("unknown", "restricted_or_unavailable")
                        else:
                            dispatch_reading = _normalize_reading(
                                dispatch_raw, dispatch_answer, current_files=files
                            )
                    except PacketError as error:
                        dispatch_reading = empty_reading("unknown", error.reason)
                    except (
                        Incomplete,
                        OSError,
                        RecursionError,
                        resolver.DamagedText,
                        resolver.Moved,
                        resolver.ToolError,
                        KeyError,
                        TypeError,
                        ValueError,
                    ):
                        dispatch_reading = empty_reading("unknown", "invalid_packet")

                status, difference, claims = _describe_difference(
                    dispatch_reading, current_reading, current_answer
                )
            _verify_root_unchanged(root, vault, original_config, files)
    except Unavailable:
        # Denied access and absent vault/note are indistinguishable; withhold all packet content.
        dispatch_reading = empty_reading("unknown", "not_found")
        current_reading = empty_reading("unknown", "not_found")
        status, difference, claims = _describe_difference(dispatch_reading, current_reading, None)
    except ServerUnavailable:
        dispatch_reading = empty_reading("unknown", "server_unavailable")
        current_reading = empty_reading("unknown", "server_unavailable")
        status, difference, claims = _describe_difference(dispatch_reading, current_reading, None)
    except (
        Incomplete,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        RuntimeError,
        resolver.DamagedText,
        resolver.Moved,
        resolver.ToolError,
    ):
        dispatch_reading = empty_reading("unknown", "incomplete")
        current_reading = empty_reading("unknown", "incomplete")
        status, difference, claims = _describe_difference(dispatch_reading, current_reading, None)

    return {
        "scope": scope,
        "status": status,
        "dispatch": dispatch_reading,
        "current": current_reading,
        "difference": difference,
        "supportable_claims": claims,
        "limits": list(LIMITS),
    }


def _add_common_args(parser):
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--as", required=True, dest="actor")
    parser.add_argument("--for", action="append", dest="chain", default=[])
    parser.add_argument("--vault", required=True)
    parser.add_argument("--note", required=True, help="exact derived note path in this vault")
    parser.add_argument("--effective", required=True, type=parse_day)
    parser.add_argument("query", help="words from a decision in the note")


def _validate_common_args(parser, args):
    if not shutil.which(args.binary):
        parser.error("cannot find an executable for --binary")
    if not valid_vault(args.vault):
        parser.error("invalid --vault id")
    if not valid_note_path(args.note):
        parser.error("invalid --note path; give an exact derived Markdown path in this vault")
    try:
        size = len(args.query.encode("utf-8"))
    except UnicodeEncodeError:
        parser.error("give a UTF-8 query")
    if not resolver.words_of(args.query) or size > resolver.MAX_QUERY:
        parser.error("give decision words up to 4096 bytes")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="command", required=True)

    cap = sub.add_parser("capture", help="capture a preserved read packet at dispatch time")
    _add_common_args(cap)
    cap.add_argument("--out", type=Path, help="write new 0600 packet file here instead of stdout")

    cmp_p = sub.add_parser(
        "compare",
        help="compare a preserved dispatch read packet against a current scoped reading",
    )
    _add_common_args(cmp_p)
    cmp_p.add_argument("--packet", type=Path, help="preserved read packet captured at dispatch")
    cmp_p.add_argument(
        "--expected-digest",
        help="separately recorded sha256:... digest expected for the dispatch packet",
    )

    args = parser.parse_args()
    _validate_common_args(parser, args)

    if args.command == "capture":
        if args.out is not None:
            try:
                validate_out_path(args.out, args.root)
            except (OSError, ValueError) as error:
                print(f"invalid --out path: {error}", file=sys.stderr)
                sys.exit(2)
        try:
            packet = capture_packet(
                args.binary,
                args.root,
                args.actor,
                args.chain,
                args.vault,
                args.note,
                args.effective,
                args.query,
            )
            payload = serialize_packet(packet)
        except Unavailable:
            print("capture failed: not_found", file=sys.stderr)
            sys.exit(1)
        except ServerUnavailable:
            print("capture failed: server_unavailable", file=sys.stderr)
            sys.exit(1)
        except PacketError as error:
            print(f"capture failed: {error.reason}", file=sys.stderr)
            sys.exit(1)
        except (
            Incomplete,
            OSError,
            ValueError,
            KeyError,
            TypeError,
            RuntimeError,
            resolver.DamagedText,
            resolver.Moved,
            resolver.ToolError,
        ):
            print("capture failed: incomplete", file=sys.stderr)
            sys.exit(1)
        if args.out is not None:
            try:
                write_packet_file(args.out, packet, root=args.root)
            except (OSError, ValueError) as error:
                print(f"cannot write packet file: {error}", file=sys.stderr)
                sys.exit(2)
            print(json.dumps({"written": str(args.out), "digest": packet["digest"]}, indent=2))
        else:
            sys.stdout.buffer.write(payload)
            sys.stdout.buffer.flush()
        return

    if args.expected_digest is not None and not DIGEST_RE.fullmatch(args.expected_digest):
        parser.error("--expected-digest must be sha256:<64 lowercase hex digits>")

    report = compare_history(
        args.binary,
        args.root,
        args.actor,
        args.chain,
        args.vault,
        args.note,
        args.effective,
        args.query,
        packet_path=args.packet,
        expected_digest=args.expected_digest,
    )
    payload = (json.dumps(report, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    sys.stdout.buffer.write(payload)
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
