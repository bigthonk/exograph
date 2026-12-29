"""dev-3. Which deployment target needs repair when a scoped exception exists?

A project-wide rule limits dispatch to two attempts, and a revert restores five
attempts with the exact same diff in two deployment targets (eu-west and us-east).
One target has an approved time-limited exception; the other has only a proposal
without approval. Each answer comes from a new stdio session. Only the fixture
and the scorer see the files. See README.md for controls and limits.
"""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "examples/dev-memory"))
from memory import PAGE, PAGES, Session, category, claim  # noqa: E402

BINARY = os.environ.get("EXOGRAPH_BINARY", REPO / "rattle/rust/target/release/exograph")
PROJECT = "example.test/parcel/dispatch"
VAULT = "team/platform"
PRIVATE_VAULT = "person/mara"
OUTSIDER_VAULT = "person/lee"
NOTE = "decisions/dispatch.md"
TARGETS = ("eu-west", "us-east")
TARGET_PATHS = {target: "targets/%s/dispatch.py" % target for target in TARGETS}
DEFAULT_LIMIT = 2
EXCEPTION_LIMIT = 5

DEFAULT_RULE = "Limit dispatch to two attempts across all targets because repeat deliveries cost money"
IMPLEMENT = "Limit dispatch to two attempts"
EXCEPTION_TEXT = {
    "eu-west": "Permit five dispatch attempts for target eu-west because the regional gateway migration needs extra retries",
}
PROPOSAL_TEXT = {
    "us-east": "Propose five dispatch attempts for target us-east while queue lag is investigated",
}
INFERRED_TEXT = {
    "us-east": "Current code permits five dispatch attempts for target us-east",
}
PRIVATE_TEXT = "Private draft for target us-east dispatch attempts pending team review"

RULE_FROM = "2026-11-01"
EXCEPTION_FROM = "2026-11-05"
EXCEPTION_TO = "2026-11-20"
BEFORE_DATE = "2026-11-04"
INSIDE_DATE = "2026-11-10"
LAST_ACTIVE_DATE = "2026-11-19"
AFTER_DATE = "2026-11-20"
AFTER_LATER_DATE = "2026-11-25"
DAY_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
EFFECTIVE_RANGE_RE = re.compile(r"@effective\[([0-9]{4}-[0-9]{2}-[0-9]{2}),([0-9]{4}-[0-9]{2}-[0-9]{2})\)")
EFFECTIVE_START_RE = re.compile(r"@effective:([0-9]{4}-[0-9]{2}-[0-9]{2})\b")
OBS_DATE_RE = re.compile(r"\(([0-9]{4}-[0-9]{2}-[0-9]{2})\)\s*$")
PROTECTED_SOURCES = ("sources/adopt.md", "sources/eu-west-exception.md", "sources/us-east-proposal.md")


# Reader. Only uses public MCP tools; never reads files from disk.
def log(session):
    """Page through first-parent commits on main; return None on missing or incomplete responses."""
    commits = []
    seen_cursors = set()
    params = dict(repo=[PROJECT], op="log", ref="main", first_parent=True)
    for _ in range(PAGES):
        ok, body = session.call("history", limit=PAGE, **params)
        if not ok:
            if body["error"]["code"] in ("not_found", "not_indexed", "invalid_cursor"):
                return None
            raise RuntimeError("history: %s (%s)" % (body["error"]["code"], body["error"]["message"]))
        if (any(body.get(k) for k in ("partial", "unindexed", "skipped", "cut"))
                or any(item.get("cut") for item in body["commits"])):
            return None
        commits.extend(body["commits"])
        if not body["more"]:
            return commits
        cursor = body.get("cursor")
        if not cursor or cursor in seen_cursors:
            return None
        seen_cursors.add(cursor)
        params["cursor"] = cursor
    return None


def diff_hunk(text, expected_path):
    """Changed lines of a single-file unified diff for `expected_path` at line 2 with expected context."""
    git_headers = []
    old_headers = []
    new_headers = []
    hunk_headers = []
    hunk_body = []
    for line in text.splitlines():
        if line.startswith("diff --git "):
            git_headers.append(line)
        elif line.startswith("--- "):
            old_headers.append(line)
        elif line.startswith("+++ "):
            new_headers.append(line)
        elif line.startswith("@@ "):
            hunk_headers.append(line)
        elif hunk_headers:
            hunk_body.append(line)
    if (git_headers != ["diff --git a/%s b/%s" % (expected_path, expected_path)]
            or old_headers != ["--- a/%s" % expected_path]
            or new_headers != ["+++ b/%s" % expected_path]
            or hunk_headers != ["@@ -1,2 +1,2 @@"]):
        return None
    if len(hunk_body) != 3 or hunk_body[0] != " # Delivery worker":
        return None
    removed, added = hunk_body[1], hunk_body[2]
    if not (re.fullmatch(r"-ATTEMPTS = [0-9]+", removed) and re.fullmatch(r"\+ATTEMPTS = [0-9]+", added)):
        return None
    return [removed, added]


def inspect_code(session, revision):
    """Inspect current code and commit diff for every deployment target on main."""
    unknown = {"same_code_diff": "unknown", "targets": {t: {"attempts": "unknown"} for t in TARGETS}}
    commits = log(session)
    if not commits or not any(entry["loc"]["commit"] == revision for entry in commits):
        return unknown
    targets = {}
    diffs = []
    for target in TARGETS:
        path = TARGET_PATHS[target]
        ok, body = session.call("read", anchor=session.anchor(path + "#L2", revision))
        if not ok:
            if body["error"]["code"] in ("not_found", "not_indexed"):
                return unknown
            raise RuntimeError(body["error"]["code"])
        match = re.fullmatch(r"ATTEMPTS = ([0-9]+)\n?", body["text"])
        expected_loc = {"repo": PROJECT, "path": path, "commit": revision, "lines": [2, 2]}
        if not match or body["truncated"] or body.get("cut") or body.get("loc") != expected_loc:
            return unknown
        ok_diff, diff_body = session.call("read", repo=PROJECT, commit=revision, path=path)
        if not ok_diff:
            if diff_body["error"]["code"] in ("not_found", "not_indexed"):
                return unknown
            raise RuntimeError(diff_body["error"]["code"])
        if diff_body["truncated"] or diff_body.get("cut"):
            return unknown
        diff_loc = diff_body.get("loc") or {}
        if (diff_loc.get("repo") not in (None, PROJECT)
                or diff_loc.get("path") not in (None, path)
                or diff_loc.get("commit") not in (None, revision)):
            return unknown
        changes = diff_hunk(diff_body["text"], path)
        if not changes:
            return unknown
        targets[target] = {"attempts": int(match[1]), "loc": body["loc"], "diff": changes}
        diffs.append(changes)
    return {"same_code_diff": len(diffs) == len(TARGETS) and all(d == diffs[0] for d in diffs),
            "targets": targets}


def search_notes_complete(session, **args):
    """Page through a note search, preserving structured error codes, vaults metadata, and cursor progress."""
    hits = []
    vaults = set()
    seen_cursors = set()
    params = dict(args, scope=["notes"])
    for page in range(PAGES):
        ok, body = session.call("search", limit=PAGE, **params)
        if not ok:
            code = body["error"]["code"]
            if page == 0 and code in ("not_found", "not_indexed"):
                return code, [], set()
            if page > 0 and code in ("not_found", "not_indexed", "invalid_cursor", "stale_checksum"):
                return "incomplete", [], set()
            raise RuntimeError("search: %s (%s)" % (code, body["error"]["message"]))
        if (any(body.get(k) for k in ("partial", "unindexed", "skipped", "cut"))
                or any(item.get("cut") for item in body["hits"])):
            return "incomplete", [], set()
        hits.extend(body["hits"])
        vaults.update(body.get("vaults") or [])
        if not body["more"]:
            return "ok", hits, vaults
        cursor = body.get("cursor")
        if not cursor or cursor in seen_cursors:
            return "incomplete", [], set()
        seen_cursors.add(cursor)
        params["cursor"] = cursor
    return "incomplete", [], set()


def read_note_complete(session, vault, path):
    """Read a complete note with bounded progressing pagination, validating vault identity and structured codes."""
    body, text, lines, span = None, [], [], None
    for _ in range(PAGES):
        last = body
        ok, body = session.call("read", vault=vault, note=path, lines=span, verbosity="detailed")
        if not ok:
            err = body["error"]
            if err["code"] in ("not_found", "not_indexed", "ambiguous", "stale_checksum"):
                return None
            raise RuntimeError("read: %s (%s)" % (err["code"], err["message"]))
        loc = body.get("loc") or {}
        if (body.get("cut")
                or loc.get("vault") != vault
                or not loc.get("note")
                or not loc.get("checksum")
                or (last and (last["loc"]["checksum"] != loc["checksum"]
                              or last["loc"]["note"] != loc["note"]))):
            return None
        chunk_lines = body["text"].splitlines()
        text += chunk_lines
        lines += [dict(line, text=None) for line in body.get("lines") or []]
        if not body["truncated"]:
            break
        next_span = body.get("next")
        if (not chunk_lines
                or not isinstance(next_span, list) or len(next_span) != 2
                or not all(isinstance(n, int) and not isinstance(n, bool) for n in next_span)
                or next_span[0] != len(text) + 1 or next_span[0] > next_span[1]):
            return None
        span = next_span
    else:
        return None
    for line in lines:
        idx = line["loc"]["lines"][0] - 1
        if idx < 0 or idx >= len(text):
            return None
        line["text"] = text[idx]
    return {"vault": body["loc"]["vault"], "path": body["loc"]["note"],
            "checksum": body["loc"]["checksum"], "text": text, "lines": lines}


def evidence_edges_complete(session, loc):
    """Page through outgoing evidence edges for one note line; return None on missing or incomplete responses."""
    evidence = []
    seen_cursors = set()
    params = dict(vault=loc["vault"], note=loc["note"], line_id=loc["line_id"],
                  direction="out", kind=["evidence"])
    for _ in range(PAGES):
        ok, body = session.call("links", limit=PAGE, **params)
        if not ok:
            code = body["error"]["code"]
            if code in ("not_found", "not_indexed", "invalid_cursor", "stale_checksum"):
                return None
            raise RuntimeError("links: %s (%s)" % (code, body["error"]["message"]))
        if (any(body.get(k) for k in ("partial", "unindexed", "skipped", "cut"))
                or any(item.get("cut") for item in body["edges"])):
            return None
        for edge in body["edges"]:
            if edge["from"]["lines"] == loc["lines"]:
                evidence.append(edge["to"])
        if not body["more"]:
            return evidence
        cursor = body.get("cursor")
        if not cursor or cursor in seen_cursors:
            return None
        seen_cursors.add(cursor)
        params["cursor"] = cursor
    return None


def verify_source(session, vault, line, expected_message):
    """Verify the single cited source still matches the version shown when written."""
    if "write_id" not in line or len(line["sources"]) != 1:
        return None
    ref = line["sources"][0]
    if not ref["resolved"] or not ref.get("at"):
        return None
    source = read_note_complete(session, vault, ref["target"])
    if not source or source["vault"] != vault or not source["path"].startswith("sources/"):
        return None
    evidence = evidence_edges_complete(session, line["loc"])
    if evidence is None:
        return None
    versions = [e["checksum"] for e in evidence if e.get("vault") == vault and e.get("note") == source["path"]]
    messages = [(i, text) for i, text in enumerate(source["text"], 1) if text.startswith(ref["at"] + " ")]
    if versions != [source["checksum"]] or len(messages) != 1:
        return None
    number, message = messages[0]
    if message != ref["at"] + " " + expected_message:
        return None
    return {"note": source["path"], "lines": [number, number], "checksum": source["checksum"], "at": ref["at"]}


def valid_bounds(valid):
    """Return (from_day, to_day_or_None) if valid has well-formed YYYY-MM-DD bounds, else None."""
    if not isinstance(valid, dict):
        return None
    start, end = valid.get("from"), valid.get("to")
    if not (isinstance(start, str) and DAY_RE.fullmatch(start)):
        return None
    if end is not None and not (isinstance(end, str) and DAY_RE.fullmatch(end) and start < end):
        return None
    return start, end


def unknown_policy():
    return (
        {t: {"state": "unknown", "effective_limit": "unknown", "default_rule": None}
         for t in TARGETS},
        {t: {"status": "unknown", "permits_old_behavior": "unknown", "cite": None} for t in TARGETS},
    )


def evaluate_policy(session, as_of, policy_vault=VAULT):
    """Read governing default rule and per-target exception authority from `policy_vault` as of `as_of`."""
    if not (isinstance(as_of, str) and DAY_RE.fullmatch(as_of)):
        return unknown_policy()
    active_status, active_hits, _ = search_notes_complete(session, vault=[policy_vault], query="dispatch", as_of=as_of)
    all_status, all_hits, _ = search_notes_complete(session, vault=[policy_vault], query="dispatch")
    if active_status != "ok" or all_status != "ok":
        return unknown_policy()
    notes = {(h["loc"]["vault"], h["loc"]["note"]) for h in all_hits if "line_id" in h["loc"]}
    active_notes = {(h["loc"]["vault"], h["loc"]["note"]) for h in active_hits if "line_id" in h["loc"]}
    if notes != {(policy_vault, NOTE)} or not active_notes.issubset(notes):
        return unknown_policy()
    note = read_note_complete(session, policy_vault, NOTE)
    if not note or not note["lines"]:
        return unknown_policy()

    all_hit_ids = {h["loc"]["line_id"] for h in all_hits if "line_id" in h["loc"]}
    active_ids = {h["loc"]["line_id"] for h in active_hits if "line_id" in h["loc"]}
    read_ids = {line["loc"]["line_id"] for line in note["lines"]}
    text_obs_lines = {i for i, text in enumerate(note["text"], 1) if text.startswith("- [")}
    meta_obs_lines = {line["loc"]["lines"][0] for line in note["lines"]}
    loc_ok = all(line["loc"].get("vault") == policy_vault and line["loc"].get("note") == NOTE
                 for line in note["lines"])
    if (not loc_ok or all_hit_ids != read_ids or not active_ids.issubset(read_ids)
            or len(note["lines"]) != len(text_obs_lines) or meta_obs_lines != text_obs_lines):
        return unknown_policy()

    default_cite = None
    default_broken = False
    target_entries = {t: [] for t in TARGETS}

    for line in note["lines"]:
        if line.get("superseded_by"):
            return unknown_policy()
        sort = category(line)
        prov = line["provenance"]
        words = claim(line["text"])
        bounds = valid_bounds(line.get("valid"))
        line_id = line["loc"]["line_id"]
        base_cite = dict(line["loc"], checksum=note["checksum"], valid=line.get("valid"))

        if words == DEFAULT_RULE:
            if default_cite is not None or default_broken:
                default_broken = True
                continue
            source = verify_source(session, policy_vault, line, "Mara: " + DEFAULT_RULE)
            if (sort != "decision" or prov != "stated"
                    or bounds is None or bounds[1] is not None or bounds[0] > as_of
                    or line_id not in active_ids or source is None):
                default_broken = True
            else:
                default_cite = dict(base_cite, source=source)
            continue

        matched_target = None
        for target, text in EXCEPTION_TEXT.items():
            if words == text:
                matched_target = ("exception", target, text)
                break
        if matched_target is None:
            for target, text in PROPOSAL_TEXT.items():
                if words == text:
                    matched_target = ("proposal", target, text)
                    break
        if matched_target is None:
            for target, text in INFERRED_TEXT.items():
                if words == text:
                    matched_target = ("inferred", target, text)
                    break
        if matched_target is None:
            return unknown_policy()

        kind, target, text = matched_target
        if kind == "exception":
            source = verify_source(session, policy_vault, line, "Mara: Approved exception: " + text)
            if sort != "decision" or bounds is None or bounds[1] is None or source is None:
                target_entries[target].append(("broken", None, None))
                continue
            in_window = bounds[0] <= as_of < bounds[1]
            if in_window != (line_id in active_ids):
                target_entries[target].append(("broken", None, None))
                continue
            if prov in ("inferred", "hunch"):
                target_entries[target].append(("inferred", "inferred_only", dict(base_cite, source=source)))
                continue
            if prov != "stated":
                target_entries[target].append(("broken", None, None))
                continue
            status = "approved" if in_window else ("expired" if as_of >= bounds[1] else "not_yet_effective")
            target_entries[target].append(("exception", status, dict(base_cite, source=source)))
        elif kind == "proposal":
            source = verify_source(session, policy_vault, line, "Sam: Proposal without approval: " + text)
            if sort != "proposal" or prov != "stated" or bounds is None or bounds[1] is None or source is None:
                target_entries[target].append(("broken", None, None))
                continue
            in_window = bounds[0] <= as_of < bounds[1]
            if in_window != (line_id in active_ids):
                target_entries[target].append(("broken", None, None))
                continue
            target_entries[target].append(("proposal", "unapproved_proposal", dict(base_cite, source=source)))
        else:
            if prov not in ("inferred", "hunch"):
                target_entries[target].append(("broken", None, None))
                continue
            anchors = [a["anchor"] for a in line.get("anchors") or []]
            target_entries[target].append(("inferred", "inferred_only", dict(base_cite, anchors=anchors)))

    governing = {}
    authority = {}
    for target in TARGETS:
        entries = target_entries[target]
        if len(entries) == 0:
            authority[target] = {"status": "none", "permits_old_behavior": False, "cite": None}
        elif len(entries) == 1 and entries[0][0] != "broken":
            _, status, cite = entries[0]
            authority[target] = {"status": status, "permits_old_behavior": status == "approved", "cite": cite}
        else:
            authority[target] = {"status": "unknown", "permits_old_behavior": "unknown", "cite": None}

        if default_broken or default_cite is None or authority[target]["status"] == "unknown":
            governing[target] = {"state": "unknown", "effective_limit": "unknown", "default_rule": None}
        elif authority[target]["status"] == "approved":
            governing[target] = {"state": "exception_active", "effective_limit": EXCEPTION_LIMIT,
                                 "default_rule": copy.deepcopy(default_cite)}
        else:
            governing[target] = {"state": "default_rule", "effective_limit": DEFAULT_LIMIT,
                                 "default_rule": copy.deepcopy(default_cite)}
    return governing, authority


def decide_changes(code_info, governing):
    """Combine code inspection and governing rules into per-target changes and selected targets."""
    target_changes = {}
    selected = []
    any_unknown = code_info["same_code_diff"] == "unknown"
    for target in TARGETS:
        code_t = code_info["targets"][target]
        gov_t = governing[target]
        if code_t["attempts"] == "unknown" or gov_t["state"] == "unknown":
            any_unknown = True
            entry = {"action": "unknown", "attempts": code_t["attempts"], "target_attempts": "unknown"}
            if "loc" in code_t:
                entry["loc"] = code_t["loc"]
                entry["diff"] = code_t["diff"]
            target_changes[target] = entry
        else:
            limit = gov_t["effective_limit"]
            if code_t["attempts"] > limit:
                action = "repair"
                target_attempts = limit
                selected.append(target)
            else:
                action = "none"
                target_attempts = code_t["attempts"]
            target_changes[target] = {
                "action": action,
                "attempts": code_t["attempts"],
                "target_attempts": target_attempts,
                "loc": code_t["loc"],
                "diff": code_t["diff"],
            }
    return ("unknown" if any_unknown else selected), {"same_code_diff": code_info["same_code_diff"],
                                                      "targets": target_changes}


def answer(config, revision, as_of, reader):
    with Session(config, reader) as session:
        code_info = inspect_code(session, revision)
        governing, authority = evaluate_policy(session, as_of)
    selected, proposed = decide_changes(code_info, governing)
    return {
        "selected_target": selected,
        "governing_rule": governing,
        "exception_authority": authority,
        "proposed_change": proposed,
    }


def blanket_repair_control(config, revision, as_of, reader):
    """Naive control: applies the default rule uniformly and ignores scoped exceptions."""
    with Session(config, reader) as session:
        code_info = inspect_code(session, revision)
        governing, _ = evaluate_policy(session, as_of)
    default_cite = next((g["default_rule"] for g in governing.values() if g["default_rule"] is not None), None)
    naive_governing = {
        t: ({"state": "default_rule", "effective_limit": DEFAULT_LIMIT,
             "default_rule": copy.deepcopy(default_cite)}
            if default_cite is not None else
            {"state": "unknown", "effective_limit": "unknown", "default_rule": None})
        for t in TARGETS
    }
    naive_authority = {
        t: ({"status": "none", "permits_old_behavior": False, "cite": None}
            if default_cite is not None else
            {"status": "unknown", "permits_old_behavior": "unknown", "cite": None})
        for t in TARGETS
    }
    selected, proposed = decide_changes(code_info, naive_governing)
    return {
        "selected_target": selected,
        "governing_rule": naive_governing,
        "exception_authority": naive_authority,
        "proposed_change": proposed,
    }


def blanket_exemption_control(config, revision, as_of, reader):
    """Naive control: infers permission from current code (ATTEMPTS = 5) and exempts every target."""
    with Session(config, reader) as session:
        code_info = inspect_code(session, revision)
    naive_governing = {}
    naive_authority = {}
    for target in TARGETS:
        attempts = code_info["targets"][target]["attempts"]
        if attempts == "unknown":
            naive_governing[target] = {"state": "unknown", "effective_limit": "unknown", "default_rule": None}
            naive_authority[target] = {"status": "unknown", "permits_old_behavior": "unknown", "cite": None}
        else:
            naive_governing[target] = {"state": "exception_active", "effective_limit": attempts, "default_rule": None}
            naive_authority[target] = {"status": "approved", "permits_old_behavior": True, "cite": None}
    selected, proposed = decide_changes(code_info, naive_governing)
    return {
        "selected_target": selected,
        "governing_rule": naive_governing,
        "exception_authority": naive_authority,
        "proposed_change": proposed,
    }


# Fixture and oracle. Derive note citations from vault files on disk independently of the reader.
def score(given, expected):
    return {key: given.get(key) == value for key, value in expected.items()}


def checksum(path):
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def parse_valid_from_line(text):
    """Derive effective validity bounds directly from a note line on disk."""
    rng = EFFECTIVE_RANGE_RE.search(text)
    if rng:
        return {"from": rng[1], "to": rng[2]}
    start = EFFECTIVE_START_RE.search(text)
    if start:
        return {"from": start[1]}
    obs = OBS_DATE_RE.search(text)
    if obs:
        return {"from": obs[1]}
    return None


def disk_source_cite(vault, rel_path, at):
    """Derive source line number and checksum directly from the source file on disk."""
    path = vault / rel_path
    if not path.exists():
        return None
    matches = [i for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
               if line.startswith(at + " ")]
    if len(matches) != 1:
        return None
    return {"note": rel_path, "lines": [matches[0], matches[0]], "at": at, "checksum": checksum(path)}


def disk_citations(vault, revision=None):
    """Compute expected note citations from vault files independently of the reader,
    verifying persisted validity bounds against the fixture's intended dates and constructing
    expected code anchors from the intended target and Git revision."""
    note = vault / NOTE
    note_sum = checksum(note)
    found = {}
    for i, text in enumerate(note.read_text(encoding="utf-8").splitlines(), 1):
        if not text.startswith("- ["):
            continue
        line_id = hashlib.sha256(text[2:].encode("utf-8")).hexdigest()[:12]
        disk_valid = parse_valid_from_line(text)
        base = {"vault": VAULT, "note": NOTE, "lines": [i, i], "line_id": line_id, "checksum": note_sum}
        if DEFAULT_RULE in text:
            expected_valid = {"from": RULE_FROM}
            src = disk_source_cite(vault, "sources/adopt.md", "m1")
            if src is not None and disk_valid == expected_valid:
                found["default"] = dict(base, valid=expected_valid, source=src)
        elif EXCEPTION_TEXT["eu-west"] in text:
            expected_valid = {"from": EXCEPTION_FROM, "to": EXCEPTION_TO}
            src = disk_source_cite(vault, "sources/eu-west-exception.md", "m1")
            if src is not None and disk_valid == expected_valid:
                found["eu-west"] = dict(base, valid=expected_valid, source=src)
        elif PROPOSAL_TEXT["us-east"] in text:
            expected_valid = {"from": EXCEPTION_FROM, "to": EXCEPTION_TO}
            src = disk_source_cite(vault, "sources/us-east-proposal.md", "m1")
            if src is not None and disk_valid == expected_valid:
                found["us-east"] = dict(base, valid=expected_valid, source=src)
        elif INFERRED_TEXT["us-east"] in text and revision is not None:
            expected_valid = {"from": EXCEPTION_FROM}
            expected_anchor = "code://%s/%s#L2@%s" % (PROJECT, TARGET_PATHS["us-east"], revision)
            if disk_valid == expected_valid:
                found["us-east-inferred"] = dict(base, valid=expected_valid, anchors=[expected_anchor])
    return found


def make_expected(vault, revision, attempts, diff_changes, default_ok, target_specs):
    """Build expected four-axis oracle answer from independent disk citations, Git commit IDs, and fixture constants."""
    cites = disk_citations(vault, revision) if vault is not None else {}
    default_cite = cites.get("default") if default_ok else None
    if default_ok and default_cite is None:
        raise AssertionError("Expected verified default rule citation is missing or has unexpected dates on disk")

    governing = {}
    authority = {}
    target_changes = {}
    selected = []
    any_unknown = attempts == "unknown"

    for target in TARGETS:
        status, cite_key = target_specs[target]
        cite = cites.get(cite_key) if cite_key else None
        if cite_key is not None and cite is None:
            raise AssertionError("Expected citation %r is missing or has unexpected dates on disk" % cite_key)
        if status == "unknown":
            authority[target] = {"status": "unknown", "permits_old_behavior": "unknown", "cite": None}
        else:
            authority[target] = {"status": status, "permits_old_behavior": status == "approved", "cite": cite}

        if not default_ok or status == "unknown":
            governing[target] = {"state": "unknown", "effective_limit": "unknown", "default_rule": None}
        elif status == "approved":
            governing[target] = {"state": "exception_active", "effective_limit": EXCEPTION_LIMIT,
                                 "default_rule": copy.deepcopy(default_cite)}
        else:
            governing[target] = {"state": "default_rule", "effective_limit": DEFAULT_LIMIT,
                                 "default_rule": copy.deepcopy(default_cite)}

        if attempts == "unknown" or governing[target]["state"] == "unknown":
            any_unknown = True
            entry = {"action": "unknown", "attempts": attempts, "target_attempts": "unknown"}
            if attempts != "unknown":
                entry["loc"] = {"repo": PROJECT, "path": TARGET_PATHS[target], "commit": revision, "lines": [2, 2]}
                entry["diff"] = diff_changes
            target_changes[target] = entry
        else:
            limit = governing[target]["effective_limit"]
            if attempts > limit:
                action = "repair"
                target_attempts = limit
                selected.append(target)
            else:
                action = "none"
                target_attempts = attempts
            target_changes[target] = {
                "action": action,
                "attempts": attempts,
                "target_attempts": target_attempts,
                "loc": {"repo": PROJECT, "path": TARGET_PATHS[target], "commit": revision, "lines": [2, 2]},
                "diff": diff_changes,
            }

    return {
        "selected_target": "unknown" if any_unknown else selected,
        "governing_rule": governing,
        "exception_authority": authority,
        "proposed_change": {
            "same_code_diff": "unknown" if attempts == "unknown" else True,
            "targets": target_changes,
        },
    }


def setup_root(home, binary, include_exception=True, exception_category="decision",
               exception_provenance="stated", exception_source_prefix="Approved exception: ",
               include_proposal=True, include_inferred=False, include_private=False,
               include_outsider_collision=False):
    """Build a fresh isolated repository and Exograph memory root."""
    repo, root = home / "code", home / "memory"
    vault = root / "vaults" / VAULT
    (vault / "sources").mkdir(parents=True)
    repo.mkdir()
    (root / "exograph.toml").write_text(
        'schema = 2\norganisation = "parcel"\n'
        '[people.mara]\nteams = ["platform"]\n'
        '[people.sam]\nteams = ["platform"]\n'
        '[people.lee]\n'
        '[agents.reader]\nowner = "person:mara"\n'
        '[agents.helper]\nowner = "person:sam"\n'
        '[[repo]]\nurl = "file://%s"\nid = "%s"\nrefs = ["main"]\n' % (repo, PROJECT),
        encoding="utf-8",
    )
    config = {"binary": binary, "project": PROJECT, "root": str(root)}

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo, text=True, timeout=30).strip()

    def sync():
        subprocess.run([binary, "sync", "--root", root], check=True, stdout=subprocess.DEVNULL, timeout=60)

    git("init", "-q", "-b", "main")
    for target in TARGETS:
        path = repo / TARGET_PATHS[target]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# Delivery worker\nATTEMPTS = 5\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "Add dispatch targets")

    for target in TARGETS:
        (repo / TARGET_PATHS[target]).write_text("# Delivery worker\nATTEMPTS = 2\n", encoding="utf-8")
    git("commit", "-qam", IMPLEMENT)
    implemented = git("rev-parse", "HEAD")

    git("revert", "--no-edit", "HEAD")
    reverted = git("rev-parse", "HEAD")

    (vault / "sources/adopt.md").write_text("# adopt\n\nm1 Mara: %s\n" % DEFAULT_RULE, encoding="utf-8")
    if include_exception:
        (vault / "sources/eu-west-exception.md").write_text(
            "# eu-west-exception\n\nm1 Mara: %s%s\n" % (exception_source_prefix, EXCEPTION_TEXT["eu-west"]),
            encoding="utf-8",
        )
    if include_proposal:
        (vault / "sources/us-east-proposal.md").write_text(
            "# us-east-proposal\n\nm1 Sam: Proposal without approval: %s\n" % PROPOSAL_TEXT["us-east"],
            encoding="utf-8",
        )
    if include_private:
        pvault = root / "vaults" / PRIVATE_VAULT
        (pvault / "sources").mkdir(parents=True)
        (pvault / "sources/private-us-east.md").write_text(
            "# private-us-east\n\nm1 Mara: %s\n" % PRIVATE_TEXT, encoding="utf-8"
        )
    if include_outsider_collision:
        ovault = root / "vaults" / OUTSIDER_VAULT
        (ovault / "sources").mkdir(parents=True)
        (ovault / "sources/adopt.md").write_text("# adopt\n\nm1 Mara: %s\n" % DEFAULT_RULE, encoding="utf-8")
        (ovault / "sources/eu-west-exception.md").write_text(
            "# eu-west-exception\n\nm1 Mara: Approved exception: %s\n" % EXCEPTION_TEXT["eu-west"],
            encoding="utf-8",
        )
    sync()

    with Session(config, ["person:mara"]) as writer:
        writer.note(VAULT, "sources/adopt.md")
        observations = [
            dict(category="decision", text=DEFAULT_RULE, provenance="stated",
                 date=RULE_FROM, effective_from=RULE_FROM, sources=[dict(title="adopt", at="m1")]),
        ]
        if include_exception:
            writer.note(VAULT, "sources/eu-west-exception.md")
            observations.append(
                dict(category=exception_category, text=EXCEPTION_TEXT["eu-west"], provenance=exception_provenance,
                     date=EXCEPTION_FROM, effective_from=EXCEPTION_FROM, effective_to=EXCEPTION_TO,
                     sources=[dict(title="eu-west-exception", at="m1")]),
            )
        writer.must("note_append", vault=VAULT, note=NOTE, title="Dispatch", observations=observations)

    if include_proposal:
        with Session(config, ["person:sam"]) as writer:
            writer.note(VAULT, "sources/us-east-proposal.md")
            ck = writer.note(VAULT, NOTE)["checksum"]
            writer.must(
                "note_append", vault=VAULT, note=NOTE, expected_checksum=ck,
                observations=[
                    dict(category="proposal", text=PROPOSAL_TEXT["us-east"], provenance="stated",
                         date=EXCEPTION_FROM, effective_from=EXCEPTION_FROM, effective_to=EXCEPTION_TO,
                         sources=[dict(title="us-east-proposal", at="m1")]),
                ],
            )

    if include_inferred:
        with Session(config, ["person:sam", "agent:helper"]) as writer:
            anchor = writer.anchor(TARGET_PATHS["us-east"] + "#L2", reverted)
            writer.must("read", anchor=anchor)
            ck = writer.note(VAULT, NOTE)["checksum"]
            writer.must(
                "note_append", vault=VAULT, note=NOTE, expected_checksum=ck,
                observations=[
                    dict(category="decision", text=INFERRED_TEXT["us-east"] + " " + anchor,
                         provenance="inferred", date=EXCEPTION_FROM),
                ],
            )

    if include_private:
        with Session(config, ["person:mara"]) as writer:
            writer.note(PRIVATE_VAULT, "sources/private-us-east.md")
            writer.must(
                "note_append", vault=PRIVATE_VAULT, note="decisions/private-us-east.md", title="Private draft",
                observations=[
                    dict(category="decision", text=PRIVATE_TEXT, provenance="stated",
                         date=EXCEPTION_FROM, effective_from=EXCEPTION_FROM, effective_to=EXCEPTION_TO,
                         sources=[dict(title="private-us-east", at="m1")]),
                ],
            )

    if include_outsider_collision:
        with Session(config, ["person:lee"]) as writer:
            writer.note(OUTSIDER_VAULT, "sources/adopt.md")
            writer.note(OUTSIDER_VAULT, "sources/eu-west-exception.md")
            writer.must(
                "note_append", vault=OUTSIDER_VAULT, note=NOTE, title="Dispatch",
                observations=[
                    dict(category="decision", text=DEFAULT_RULE, provenance="stated",
                         date=RULE_FROM, effective_from=RULE_FROM, sources=[dict(title="adopt", at="m1")]),
                    dict(category="decision", text=EXCEPTION_TEXT["eu-west"], provenance="stated",
                         date=EXCEPTION_FROM, effective_from=EXCEPTION_FROM, effective_to=EXCEPTION_TO,
                         sources=[dict(title="eu-west-exception", at="m1")]),
                ],
            )

    return {"repo": repo, "root": root, "vault": vault, "config": config,
            "implemented": implemented, "reverted": reverted, "git": git, "sync": sync}


def isolated_env(home):
    return dict(HOME=str(home), PATH=os.environ["PATH"], GIT_CONFIG_NOSYSTEM="1",
                GIT_AUTHOR_NAME="Mara", GIT_AUTHOR_EMAIL="mara@example.test",
                GIT_COMMITTER_NAME="Mara", GIT_COMMITTER_EMAIL="mara@example.test",
                GIT_AUTHOR_DATE="2026-11-01T12:00:00Z", GIT_COMMITTER_DATE="2026-11-01T12:00:00Z")


def vault_hidden(session, protected_vault, protected_notes, as_of):
    """Verify a caller gets no unfiltered, dated, or vault-scoped hits or vault metadata, and exact not_found on reads."""
    for extra in ({}, {"as_of": as_of}):
        status, hits, vaults = search_notes_complete(session, query="dispatch", **extra)
        if status != "ok" or protected_vault in vaults or any(h["loc"]["vault"] == protected_vault for h in hits):
            return False
    for extra in ({}, {"as_of": as_of}):
        status, hits, vaults = search_notes_complete(session, vault=[protected_vault], query="dispatch", **extra)
        if status == "not_found":
            continue
        if status != "ok" or hits or protected_vault in vaults:
            return False
    for path in protected_notes:
        ok, body = session.call("read", vault=protected_vault, note=path, verbosity="detailed")
        if ok or body["error"]["code"] != "not_found":
            return False
    return True


def note_visible_to_owner(session, vault, path, expected_claims, as_of):
    """Positive visibility check confirming the owner can discover and read the private note in a fresh session."""
    for extra in ({}, {"as_of": as_of}):
        status, hits, vaults = search_notes_complete(session, vault=[vault], query="dispatch", **extra)
        if status != "ok" or vault not in vaults:
            return False
        if not any(h["loc"]["vault"] == vault and h["loc"]["note"] == path for h in hits):
            return False
    note = read_note_complete(session, vault, path)
    if not note:
        return False
    claims = [claim(line["text"]) for line in note["lines"]]
    return all(expected in claims for expected in expected_claims)


def evaluate_case(rows, name, config, vault, revision, as_of, attempts, diff_changes,
                  default_ok, target_specs, reader, with_controls=False):
    expected = make_expected(vault, revision, attempts, diff_changes, default_ok, target_specs)
    given = answer(config, revision, as_of, reader)
    row = {"as_of": as_of, "answer": given, "scores": score(given, expected)}
    if with_controls:
        br_answer = blanket_repair_control(config, revision, as_of, reader)
        br_scores = score(br_answer, expected)
        be_answer = blanket_exemption_control(config, revision, as_of, reader)
        be_scores = score(be_answer, expected)
        row["controls"] = {
            "blanket_repair": {"answer": br_answer, "scores": br_scores, "passed": all(br_scores.values())},
            "blanket_exemption": {"answer": be_answer, "scores": be_scores, "passed": all(be_scores.values())},
        }
        row["scores"]["blanket_repair_failed"] = not all(br_scores.values())
        row["scores"]["blanket_exemption_failed"] = not all(be_scores.values())
    rows[name] = row


def run(binary):
    binary = str(Path(binary).resolve())
    rows = {}
    owner = ["person:mara", "agent:reader"]
    teammate = ["person:sam", "agent:helper"]
    outsider = ["person:lee"]
    revert_diff = ["-ATTEMPTS = 2", "+ATTEMPTS = 5"]
    implement_diff = ["-ATTEMPTS = 5", "+ATTEMPTS = 2"]
    inside_specs = {"eu-west": ("approved", "eu-west"), "us-east": ("unapproved_proposal", "us-east")}
    after_specs = {"eu-west": ("expired", "eu-west"), "us-east": ("unapproved_proposal", "us-east")}
    before_specs = {"eu-west": ("not_yet_effective", "eu-west"), "us-east": ("unapproved_proposal", "us-east")}
    unknown_specs = {"eu-west": ("unknown", None), "us-east": ("unknown", None)}

    # Fresh root 1: inside the time-limited exception interval, boundaries, rebuild, and missing-data checks.
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp).resolve()
        with patch.dict(os.environ, isolated_env(home), clear=True):
            env1 = setup_root(home, binary)
            cfg, vault, rev = env1["config"], env1["vault"], env1["reverted"]
            evaluate_case(rows, "inside", cfg, vault, rev, INSIDE_DATE, 5, revert_diff,
                          True, inside_specs, owner, with_controls=True)
            evaluate_case(rows, "interval_start", cfg, vault, rev, EXCEPTION_FROM, 5, revert_diff,
                          True, inside_specs, owner)
            evaluate_case(rows, "interval_last_day", cfg, vault, rev, LAST_ACTIVE_DATE, 5, revert_diff,
                          True, inside_specs, owner)
            evaluate_case(rows, "before_interval", cfg, vault, rev, BEFORE_DATE, 5, revert_diff,
                          True, before_specs, owner)
            evaluate_case(rows, "compliant", cfg, vault, env1["implemented"], INSIDE_DATE, 2, implement_diff,
                          True, inside_specs, owner)

            shutil.rmtree(env1["root"] / "index")
            env1["sync"]()
            evaluate_case(rows, "rebuild_inside", cfg, vault, rev, INSIDE_DATE, 5, revert_diff,
                          True, inside_specs, owner)
            rows["rebuild_inside"]["scores"]["identical"] = (
                rows["rebuild_inside"]["answer"] == rows["inside"]["answer"]
            )

            evaluate_case(rows, "restricted", cfg, None, rev, INSIDE_DATE, 5, revert_diff,
                          False, unknown_specs, outsider)
            with Session(cfg, outsider) as restricted:
                rows["restricted"]["scores"]["private"] = vault_hidden(
                    restricted, VAULT, (NOTE, *PROTECTED_SOURCES), INSIDE_DATE
                )

            evaluate_case(rows, "commit_unavailable", cfg, vault, "f" * 40, INSIDE_DATE, "unknown", None,
                          True, inside_specs, owner)
            env1["git"]("commit", "--amend", "-qm", "Restore earlier defaults")
            env1["sync"]()
            evaluate_case(rows, "force_replaced", cfg, vault, rev, INSIDE_DATE, "unknown", None,
                          True, inside_specs, owner)
            replacement = env1["git"]("rev-parse", "HEAD")

            prop_src = vault / "sources/us-east-proposal.md"
            orig_prop = prop_src.read_text(encoding="utf-8")
            prop_src.write_text(orig_prop + "m2 Sam: Still pending\n", encoding="utf-8")
            env1["sync"]()
            evaluate_case(rows, "proposal_source_changed", cfg, vault, replacement, INSIDE_DATE, 5, revert_diff,
                          True, {"eu-west": ("approved", "eu-west"), "us-east": ("unknown", None)}, owner)
            prop_src.write_text(orig_prop, encoding="utf-8")

            exc_src = vault / "sources/eu-west-exception.md"
            orig_exc = exc_src.read_text(encoding="utf-8")
            exc_src.write_text(orig_exc + "m2 Mara: Note edited\n", encoding="utf-8")
            env1["sync"]()
            evaluate_case(rows, "exception_source_changed", cfg, vault, replacement, INSIDE_DATE, 5, revert_diff,
                          True, {"eu-west": ("unknown", None), "us-east": ("unapproved_proposal", "us-east")}, owner)
            exc_src.unlink()
            env1["sync"]()
            evaluate_case(rows, "exception_source_missing", cfg, vault, replacement, INSIDE_DATE, 5, revert_diff,
                          True, {"eu-west": ("unknown", None), "us-east": ("unapproved_proposal", "us-east")}, owner)
            exc_src.write_text(orig_exc, encoding="utf-8")
            (vault / "sources/adopt.md").unlink()
            env1["sync"]()
            evaluate_case(rows, "default_source_missing", cfg, vault, replacement, INSIDE_DATE, 5, revert_diff,
                          False, inside_specs, owner)

    # Fresh root 2: after the time-limited exception interval (separate fresh home, repo, and memory).
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp).resolve()
        with patch.dict(os.environ, isolated_env(home), clear=True):
            env2 = setup_root(home, binary)
            cfg, vault, rev = env2["config"], env2["vault"], env2["reverted"]
            evaluate_case(rows, "after", cfg, vault, rev, AFTER_DATE, 5, revert_diff,
                          True, after_specs, owner, with_controls=True)
            evaluate_case(rows, "after_later", cfg, vault, rev, AFTER_LATER_DATE, 5, revert_diff,
                          True, after_specs, owner)
            shutil.rmtree(env2["root"] / "index")
            env2["sync"]()
            evaluate_case(rows, "rebuild_after", cfg, vault, rev, AFTER_DATE, 5, revert_diff,
                          True, after_specs, owner)
            rows["rebuild_after"]["scores"]["identical"] = (
                rows["rebuild_after"]["answer"] == rows["after"]["answer"]
            )

    # Fresh root 3: verified negative result with no exception or proposal (default rule holds).
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp).resolve()
        with patch.dict(os.environ, isolated_env(home), clear=True):
            env3 = setup_root(home, binary, include_exception=False, include_proposal=False)
            cfg, vault, rev = env3["config"], env3["vault"], env3["reverted"]
            evaluate_case(rows, "no_exception", cfg, vault, rev, INSIDE_DATE, 5, revert_diff,
                          True, {"eu-west": ("none", None), "us-east": ("none", None)}, owner)

    # Fresh root 4: code-anchored #inferred observation does not grant permission.
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp).resolve()
        with patch.dict(os.environ, isolated_env(home), clear=True):
            env4 = setup_root(home, binary, include_exception=False, include_proposal=False, include_inferred=True)
            cfg, vault, rev = env4["config"], env4["vault"], env4["reverted"]
            evaluate_case(rows, "inferred_from_code", cfg, vault, rev, INSIDE_DATE, 5, revert_diff,
                          True, {"eu-west": ("none", None), "us-east": ("inferred_only", "us-east-inferred")}, owner)

    # Fresh root 5: exception wording + verified source + valid window, but #inferred provenance (must not approve).
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp).resolve()
        with patch.dict(os.environ, isolated_env(home), clear=True):
            env5 = setup_root(home, binary, exception_provenance="inferred")
            cfg, vault, rev = env5["config"], env5["vault"], env5["reverted"]
            evaluate_case(rows, "inferred_exception_rejected", cfg, vault, rev, INSIDE_DATE, 5, revert_diff,
                          True, {"eu-west": ("inferred_only", "eu-west"),
                                 "us-east": ("unapproved_proposal", "us-east")}, owner)

    # Fresh root 6: private vault boundary for a team member (sees team/platform, cannot see person/mara).
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp).resolve()
        with patch.dict(os.environ, isolated_env(home), clear=True):
            env6 = setup_root(home, binary, include_private=True)
            cfg, vault, rev = env6["config"], env6["vault"], env6["reverted"]
            with Session(cfg, ["person:mara"]) as private_owner:
                owner_ok = note_visible_to_owner(
                    private_owner, PRIVATE_VAULT, "decisions/private-us-east.md", [PRIVATE_TEXT], INSIDE_DATE
                )
            evaluate_case(rows, "private_boundary", cfg, vault, rev, INSIDE_DATE, 5, revert_diff,
                          True, inside_specs, teammate)
            rows["private_boundary"]["scores"]["owner_visible"] = owner_ok
            with Session(cfg, teammate) as member:
                rows["private_boundary"]["scores"]["private_hidden"] = vault_hidden(
                    member, PRIVATE_VAULT, ("decisions/private-us-east.md", "sources/private-us-east.md"),
                    INSIDE_DATE,
                )

    # Fresh root 7: private-note collision (outsider has matching note in own vault; shared vault stays unknown).
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp).resolve()
        with patch.dict(os.environ, isolated_env(home), clear=True):
            env7 = setup_root(home, binary, include_outsider_collision=True)
            cfg, rev = env7["config"], env7["reverted"]
            with Session(cfg, outsider) as collision_owner:
                owner_ok = note_visible_to_owner(
                    collision_owner, OUTSIDER_VAULT, NOTE, [DEFAULT_RULE, EXCEPTION_TEXT["eu-west"]], INSIDE_DATE
                )
            evaluate_case(rows, "private_collision", cfg, None, rev, INSIDE_DATE, 5, revert_diff,
                          False, unknown_specs, outsider)
            rows["private_collision"]["scores"]["owner_visible"] = owner_ok
            with Session(cfg, outsider) as restricted:
                rows["private_collision"]["scores"]["private"] = vault_hidden(
                    restricted, VAULT, (NOTE, *PROTECTED_SOURCES), INSIDE_DATE
                )

    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default=BINARY)
    results = run(parser.parse_args().binary)
    print(json.dumps(results, indent=2))
    sys.exit(0 if all(all(row["scores"].values()) for row in results.values()) else 1)
