#!/usr/bin/env python3
"""Compare a pre-backup receipt inventory against an isolated backup or restored root."""

import argparse
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
from urllib.parse import quote

UNKNOWN = "unverifiable"
INTERRUPTS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
NAME_RE = r"[a-z0-9][A-Za-z0-9-]*"
VAULT_RE = re.compile(rf"org|(?:team|person|agent)/{NAME_RE}")
IDENTITY_RE = re.compile(rf"(?:person|agent):{NAME_RE}")
OWNER_RE = re.compile(rf"(?:person|team):{NAME_RE}")
AGENT_RE = re.compile(rf"agent:{NAME_RE}")
SHA256_RE = re.compile(r"sha256:[a-f0-9]{64}")
LINE_ID_RE = re.compile(r"[a-f0-9]{12}")
AUTHOR_ID_RE = re.compile(r"[a-f0-9]{8}")
WRITE_ID_RE = re.compile(r"[a-f0-9]{12}\.[1-9][0-9]*")
COMMIT_RE = re.compile(r"[a-f0-9]{40}|[a-f0-9]{64}")
RELATION_LINE_RE = re.compile(r"^[ \t]*-[ \t]+[a-z][a-z0-9_]*[ \t]+\[\[[^\]]+\]\][ \t]*$")
TIMESTAMP_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[Tt](\d{2}):(\d{2}):(\d{2})"
    r"(?:\.(\d{1,9}))?([Zz]|([+-])(\d{2}):(\d{2}))$", re.ASCII
)
AUTHOR_REQUIRED = frozenset({"id", "kind", "actor", "chain", "owners", "identity_trust", "origin"})
AUTHOR_ALLOWED = AUTHOR_REQUIRED | {"model", "model_trust", "harness", "harness_trust"}
RECEIPT_REQUIRED = frozenset({
    "acknowledged_at", "vault", "note", "write_id", "author", "written", "evidence",
})
RECEIPT_ALLOWED = RECEIPT_REQUIRED | {"checksum", "before_checksum"}
READ_CHUNK = 200
MAX_LINKS_PAGES = 1000


def require(condition):
    if not condition:
        raise ValueError


def diagnostic(message):
    if sys.stderr is not None:
        print(message, file=sys.stderr, flush=True)


def unique_pairs(pairs):
    out = dict(pairs)
    if len(out) != len(pairs):
        raise ValueError
    return out


def load_json(raw):
    return json.loads(raw, object_pairs_hook=unique_pairs)


def parse_timestamp(value):
    """Parse strict RFC 3339 timestamps with explicit timezone to UTC (sec, nsec)."""
    require(isinstance(value, str))
    match = TIMESTAMP_RE.fullmatch(value)
    require(match is not None)
    year, month, day, hour, minute, second = (int(match.group(i)) for i in range(1, 7))
    frac = match.group(7) or ""
    nsec = int(frac.ljust(9, "0"))
    tz_raw = match.group(8)
    if tz_raw in ("Z", "z"):
        offset_sec = 0
    else:
        sign = 1 if match.group(9) == "+" else -1
        tz_h, tz_m = int(match.group(10)), int(match.group(11))
        require(0 <= tz_h <= 23 and 0 <= tz_m <= 59)
        offset_sec = sign * (tz_h * 3600 + tz_m * 60)
    dt_utc = datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    delta = dt_utc - epoch
    sec = delta.days * 86400 + delta.seconds - offset_sec
    return sec, nsec


def checked_path(path):
    """Reject aliases before following any component. Inputs must be stopped."""
    require(".." not in path.parts)
    path = path.absolute()
    require(".." not in path.parts and path.anchor == "/")
    for component in reversed(path.parents):
        require(stat.S_ISDIR(component.lstat().st_mode))
    require(not stat.S_ISLNK(path.lstat().st_mode))
    return path


def regular(info):
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def stage(source, dest, device):
    # Copy bytes only. Never reproduce links, permissions or xattrs.
    info = source.lstat()
    require(info.st_dev == device)
    if stat.S_ISDIR(info.st_mode):
        dest.mkdir(mode=0o700)
        for child in source.iterdir():
            stage(child, dest / child.name, device)
    else:
        require(regular(info))
        # Git can refer to another directory even without a filesystem symlink.
        require(source.name != ".git")
        if source.parent.name.endswith(".git"):
            require(source.name != "commondir")
        if (source.parent.parts[-2:] == ("objects", "info")
                and source.parents[2].name.endswith(".git")):
            require(source.name not in {"alternates", "http-alternates"})
        shutil.copyfile(source, dest)


def relative(name):
    require(isinstance(name, str) and bool(name))
    require("\\" not in name and "\0" not in name)
    require(all(part not in ("", ".", "..") for part in name.split("/")))


def validate_vault(name):
    require(isinstance(name, str) and VAULT_RE.fullmatch(name) is not None)


def validate_checksum(value):
    require(isinstance(value, str) and SHA256_RE.fullmatch(value) is not None)


def validate_span(lines):
    require(isinstance(lines, list) and len(lines) == 2)
    first, last = lines
    require(type(first) is int and type(last) is int and 1 <= first <= last)


def validate_note_target(target):
    require(isinstance(target, dict) and target.keys() == {"vault", "note", "checksum"})
    validate_vault(target["vault"])
    relative(target["note"])
    validate_checksum(target["checksum"])


def validate_evidence_target(target):
    require(isinstance(target, dict))
    if "note" in target:
        validate_note_target(target)
        return
    relative(target.get("repo"))
    commit = target.get("commit")
    require(isinstance(commit, str) and COMMIT_RE.fullmatch(commit) is not None)
    if "path" in target:
        relative(target["path"])
        require(target.keys() <= {"repo", "path", "commit", "lines", "symbol"})
        if "lines" in target:
            validate_span(target["lines"])
            require("symbol" not in target)
        if "symbol" in target:
            require(isinstance(target["symbol"], str) and bool(target["symbol"]))
    else:
        require(target.keys() == {"repo", "commit"})


def validate_author(author):
    require(isinstance(author, dict))
    require(AUTHOR_REQUIRED <= author.keys() <= AUTHOR_ALLOWED)
    require(author["origin"] == "record")
    require(isinstance(author["id"], str) and AUTHOR_ID_RE.fullmatch(author["id"]) is not None)
    require(author["kind"] in {"human", "ai", "mixed", "unknown"})
    require(isinstance(author["actor"], str) and IDENTITY_RE.fullmatch(author["actor"]) is not None)
    chain = author["chain"]
    require(isinstance(chain, list) and 1 <= len(chain) <= 8)
    require(all(isinstance(item, str) and IDENTITY_RE.fullmatch(item) is not None for item in chain))
    require(len(set(chain)) == len(chain) and chain[-1] == author["actor"])
    owners = author["owners"]
    require(isinstance(owners, dict))
    require(all(
        isinstance(k, str) and AGENT_RE.fullmatch(k) is not None
        and isinstance(v, str) and OWNER_RE.fullmatch(v) is not None
        for k, v in owners.items()
    ))
    require(author["identity_trust"] in {"local", "credential"})
    require(("model" in author) == ("model_trust" in author))
    require(("harness" in author) == ("harness_trust" in author))
    for field in ("model", "harness"):
        if field in author:
            require(isinstance(author[field], str) and bool(author[field]))
    for field in ("model_trust", "harness_trust"):
        if field in author:
            require(author[field] in {"configured", "client-reported"})


def validate_inventory(inventory):
    require(isinstance(inventory, dict) and inventory.keys() == {"cutoff", "receipts"})
    cutoff_ts = parse_timestamp(inventory["cutoff"])
    receipts = inventory["receipts"]
    require(isinstance(receipts, list) and len(receipts) > 0)
    seen_writes = set()
    parsed = []
    for receipt in receipts:
        require(isinstance(receipt, dict))
        require(RECEIPT_REQUIRED <= receipt.keys() <= RECEIPT_ALLOWED)
        ack_ts = parse_timestamp(receipt["acknowledged_at"])
        validate_vault(receipt["vault"])
        relative(receipt["note"])
        write_id = receipt["write_id"]
        require(isinstance(write_id, str) and WRITE_ID_RE.fullmatch(write_id) is not None)
        key = (receipt["vault"], write_id)
        require(key not in seen_writes)
        seen_writes.add(key)
        validate_author(receipt["author"])
        written = receipt["written"]
        require(isinstance(written, list) and len(written) > 0)
        seen_lines = set()
        for entry in written:
            require(isinstance(entry, dict) and entry.keys() == {"line", "line_id"})
            line_no = entry["line"]
            line_id = entry["line_id"]
            require(type(line_no) is int and line_no >= 1)
            require(line_no not in seen_lines)
            seen_lines.add(line_no)
            require(isinstance(line_id, str) and LINE_ID_RE.fullmatch(line_id) is not None)
        if "checksum" in receipt:
            validate_checksum(receipt["checksum"])
        if "before_checksum" in receipt and receipt["before_checksum"] is not None:
            validate_checksum(receipt["before_checksum"])
            if "checksum" in receipt:
                require(receipt["before_checksum"] != receipt["checksum"])
        evidence = receipt["evidence"]
        require(isinstance(evidence, list))
        for target in evidence:
            validate_evidence_target(target)
        parsed.append((ack_ts, receipt))
    return cutoff_ts, parsed


def evidence_kind(target):
    if "note" in target:
        return "note"
    if "path" in target:
        return "code"
    return "commit"


def read_args(loc):
    if "note" in loc:
        return {"vault": loc["vault"], "note": loc["note"]}
    if "symbol" in loc:
        symbol = quote(loc["symbol"])
        if re.fullmatch(r"L[0-9]+(-L[0-9]+)?", symbol):
            symbol = "%4C" + symbol[1:]
        path = quote(loc["repo"] + "/" + loc["path"])
        return {"anchor": f"code://{path}#{symbol}@{loc['commit']}"}
    if "path" in loc:
        args = loc.copy()
        args["as_of"] = args.pop("commit")
        return args
    return loc


def split_raw_lines(text):
    if not text:
        return []
    lines = text.split("\n")
    if text.endswith("\n"):
        lines.pop()
    return lines


def relations_start(raw_lines):
    """First separator line of a trailing Relations section, or past EOF."""
    for idx in range(len(raw_lines) - 1, -1, -1):
        text = raw_lines[idx].strip()
        if text == "## Relations":
            while idx > 0 and not raw_lines[idx - 1].strip():
                idx -= 1
            return idx + 1
        if text and not RELATION_LINE_RE.fullmatch(text):
            break
    return len(raw_lines) + 1


def result(match, complete=True):
    if match:
        return "retained"
    return "missing" if complete else UNKNOWN


def match_lines(state, receipts):
    """Match attributed lines first. Without a log, do not guess which write moved."""
    matches = {}
    ambiguous = set()
    by_id = defaultdict(list)
    for obs in state["obs_lines"]:
        by_id[obs["loc"]["line_id"]].append(obs)
    claims = defaultdict(list)
    exact_versions = set()
    for index, receipt in receipts:
        if receipt.get("checksum") == state["checksum"]:
            exact_versions.add(index)
        if receipt.get("before_checksum") == state["checksum"]:
            continue
        for entry in receipt["written"]:
            claims[entry["line_id"]].append((index, entry["line"], receipt["write_id"]))

    for line_id, expected in claims.items():
        remaining = {obs["loc"]["lines"][0]: obs for obs in by_id[line_id]}
        pending = set(expected)

        def assign(claim, pos):
            index, line, _ = claim
            matches[index, line] = remaining.pop(pos)
            pending.remove(claim)

        # An actual write ID resolves duplicate text even after line numbers shifted.
        for claim in expected:
            _, line, write_id = claim
            if remaining.get(line, {}).get("write_id") == write_id:
                assign(claim, line)
        for claim in sorted(pending):
            pos = next((p for p, obs in remaining.items() if obs.get("write_id") == claim[2]), None)
            if pos is not None:
                assign(claim, pos)

        # The receipt's post-write checksum can identify an intact snapshot
        # even when another write would put the same text one line later.
        for claim in sorted(pending):
            index, line, _ = claim
            if len(exact_versions) == 1 and index in exact_versions and line in remaining:
                assign(claim, line)

        # A position alone cannot choose between identical writes after an edit.
        # A lone unowned line elsewhere might predate the entire receipt window.
        if len({c[0] for c in pending}) == 1:
            for claim in sorted(pending):
                if claim[1] in remaining:
                    assign(claim, claim[1])
        if any(not obs.get("write_id") for obs in remaining.values()):
            ambiguous.update(c[0] for c in pending)
    return matches, ambiguous


def inspect_copy(binary, root, caller_args, expected_chain, cutoff_str, cutoff_ts, parsed_receipts):
    home = str(root.parent)
    env = dict(HOME=home, XDG_CONFIG_HOME=home, TMPDIR=home, PATH=home,
               GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="")

    def invoke(command, *args):
        proc = subprocess.run([binary, command, "--root", root, *args], cwd=home, env=env,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=600)
        require(proc.returncode in (0, 1))
        return proc.returncode, load_json(proc.stdout.decode("utf-8"))

    def call(tool, args):
        code, body = invoke("call", *caller_args, tool, json.dumps(args))
        require(isinstance(body, dict))
        require((code == 0) == ("error" not in body))
        return body

    code, sync = invoke("sync", "--no-fetch")
    require(isinstance(sync, dict) and isinstance(sync.get("repos"), list))
    require(isinstance(sync.get("vault"), dict) and isinstance(sync["vault"].get("skipped"), dict))
    require(all(r["cloned"] is False and r["fetched"] is False for r in sync["repos"]))
    ready = {r["repo"] for r in sync["repos"] if not r["error"] and not r["missing_refs"]}
    skipped_vals = list(sync["vault"]["skipped"].values())
    require(all(type(v) is int and v >= 0 for v in skipped_vals))
    vault_ok = not sync["vault"].get("error") and not any(skipped_vals)
    complete = not code and sync["ok"] is True and vault_ok and len(ready) == len(sync["repos"])

    status_body = call("status", {})
    require("error" not in status_body)
    require(status_body.get("cut", False) is False)
    server = status_body["server"]
    require(isinstance(server, dict) and server.get("cut", False) is False)
    require(server.get("config_error") is None)
    require(server["chain"] == expected_chain and server["identity_trust"] == "local")
    visible = set(server["vaults"])

    note_cache = {}
    evidence_target_cache = {}
    links_cache = {}

    def read_note_full(vault, note):
        key = (vault, note)
        if key in note_cache:
            return note_cache[key]
        if vault not in visible:
            state = {"status": UNKNOWN}
            note_cache[key] = state
            return state
        probe = call("read", {"vault": vault, "note": note, "max_lines": 1})
        if "error" in probe:
            if vault_ok and probe["error"]["code"] == "not_found":
                state = {"status": "missing"}
            else:
                state = {"status": UNKNOWN}
            note_cache[key] = state
            return state
        if probe.get("cut"):
            state = {"status": UNKNOWN}
            note_cache[key] = state
            return state
        actual = probe["loc"]
        if actual["vault"] != vault or actual["note"] != note:
            state = {"status": "missing" if vault_ok else UNKNOWN}
            note_cache[key] = state
            return state
        checksum = actual["checksum"]
        if probe["truncated"]:
            nxt = probe.get("next")
            if not (isinstance(nxt, list) and len(nxt) == 2
                    and type(nxt[0]) is int and type(nxt[1]) is int and nxt[1] >= 1):
                state = {"status": UNKNOWN}
                note_cache[key] = state
                return state
            total_lines = nxt[1]
        else:
            total_lines = len(split_raw_lines(probe["text"]))
        if total_lines == 0:
            state = {"status": "present", "checksum": checksum,
                     "obs_lines": [], "raw_lines": []}
            note_cache[key] = state
            return state

        obs_lines = []
        raw_lines = []
        pos = 1
        chunk = READ_CHUNK
        while pos <= total_lines:
            end = min(total_lines, pos + chunk - 1)
            page = call("read", {"vault": vault, "note": note, "lines": [pos, end],
                                 "max_lines": chunk, "verbosity": "detailed"})
            if "error" in page:
                state = {"status": UNKNOWN}
                note_cache[key] = state
                return state
            if page.get("cut") or any(line.get("cut") for line in page.get("lines", [])):
                if chunk == 1:
                    state = {"status": UNKNOWN}
                    note_cache[key] = state
                    return state
                chunk = max(1, chunk // 2)
                continue
            if page["loc"]["checksum"] != checksum:
                state = {"status": UNKNOWN}
                note_cache[key] = state
                return state
            chunk_raw = split_raw_lines(page["text"])
            expected_count = end - pos + 1
            if len(chunk_raw) != expected_count or page["truncated"]:
                state = {"status": UNKNOWN}
                note_cache[key] = state
                return state
            raw_lines.extend(chunk_raw)
            obs_lines.extend(page.get("lines", []))
            pos = end + 1

        state = {"status": "present", "checksum": checksum,
                 "obs_lines": obs_lines, "raw_lines": raw_lines}
        note_cache[key] = state
        return state

    def fetch_links(loc):
        key = (loc["vault"], loc["note"], loc["line_id"], tuple(loc["lines"]), loc["checksum"])
        if key in links_cache:
            return links_cache[key]
        args = {"vault": loc["vault"], "note": loc["note"], "line_id": loc["line_id"],
                "kind": ["evidence"], "direction": "out"}
        targets = []
        seen_cursors = set()
        pages = 0
        while True:
            pages += 1
            if pages > MAX_LINKS_PAGES:
                links_cache[key] = None
                return None
            page = call("links", args)
            if "error" in page or page.get("cut"):
                links_cache[key] = None
                return None
            for edge in page["edges"]:
                if edge.get("cut"):
                    links_cache[key] = None
                    return None
                if edge["kind"] == "evidence" and edge["from"] == loc:
                    targets.append(edge["to"])
            if not page["more"]:
                links_cache[key] = targets
                return targets
            cursor = page.get("cursor")
            if not isinstance(cursor, str) or not cursor or cursor in seen_cursors:
                links_cache[key] = None
                return None
            seen_cursors.add(cursor)
            args["cursor"] = cursor

    def read_evidence_target(target):
        cache_key = json.dumps(target, sort_keys=True)
        if cache_key in evidence_target_cache:
            return evidence_target_cache[cache_key]
        if "note" in target:
            if target["vault"] not in visible:
                evidence_target_cache[cache_key] = UNKNOWN
                return UNKNOWN
            body = call("read", {"vault": target["vault"], "note": target["note"], "max_lines": 1})
            if "error" in body:
                outcome = "missing" if vault_ok and body["error"]["code"] == "not_found" else UNKNOWN
                evidence_target_cache[cache_key] = outcome
                return outcome
            if body.get("cut"):
                evidence_target_cache[cache_key] = UNKNOWN
                return UNKNOWN
            actual = body["loc"]
            if actual["vault"] != target["vault"] or actual["note"] != target["note"]:
                outcome = result(False, vault_ok)
            elif actual["checksum"] != target["checksum"]:
                outcome = "changed"
            else:
                outcome = "retained"
            evidence_target_cache[cache_key] = outcome
            return outcome

        body = call("read", dict(read_args(target), max_lines=2000))
        if "error" in body:
            reliable = target["repo"] in ready
            outcome = "missing" if reliable and body["error"]["code"] == "not_found" else UNKNOWN
            evidence_target_cache[cache_key] = outcome
            return outcome
        if body.get("cut") or body["truncated"]:
            evidence_target_cache[cache_key] = UNKNOWN
            return UNKNOWN
        actual = body["loc"].copy()
        if "symbol" in target:
            actual.pop("lines", None)
        outcome = result(actual == target, target["repo"] in ready)
        evidence_target_cache[cache_key] = outcome
        return outcome

    # A restored observation can account for at most one acknowledged line,
    # even when two writes on the same note rendered identical text.
    by_note = defaultdict(list)
    for idx, (ack_ts, receipt) in enumerate(parsed_receipts):
        if ack_ts <= cutoff_ts and receipt["vault"] in visible:
            by_note[receipt["vault"], receipt["note"]].append((idx, receipt))

    for (vault, note), receipts in by_note.items():
        state = read_note_full(vault, note)
        if state["status"] == "present":
            state["matches"], state["ambiguous"] = match_lines(state, receipts)
            state["occupied"] = {obs["loc"]["lines"][0] for obs in state["matches"].values()}
            state["relations_start"] = relations_start(state["raw_lines"])

    def evaluate_receipt(index, ack_ts, receipt):
        evidence = receipt["evidence"]
        if ack_ts > cutoff_ts:
            return {
                "index": index,
                "acknowledged_at": receipt["acknowledged_at"],
                "status": "after_cutoff",
                "checks": None,
            }

        vault = receipt["vault"]
        note = receipt["note"]
        if vault not in visible:
            return {
                "index": index,
                "acknowledged_at": receipt["acknowledged_at"],
                "status": UNKNOWN,
                "checks": {
                    "note": UNKNOWN,
                    "lines": UNKNOWN,
                    "author": UNKNOWN,
                    "write_id": UNKNOWN,
                    "evidence": [
                        {"kind": evidence_kind(t), "link": UNKNOWN, "target": UNKNOWN}
                        for t in evidence
                    ],
                },
            }

        note_state = read_note_full(vault, note)
        note_status = note_state["status"]
        checks = {
            "note": note_status,
            "lines": UNKNOWN,
            "author": UNKNOWN,
            "write_id": UNKNOWN,
            "evidence": [],
        }

        if note_status == "missing":
            checks["lines"] = "missing"
            for target in evidence:
                checks["evidence"].append({
                    "kind": evidence_kind(target),
                    "link": UNKNOWN,
                    "target": read_evidence_target(target),
                })
            return {
                "index": index,
                "acknowledged_at": receipt["acknowledged_at"],
                "status": "absent",
                "checks": checks,
            }

        if note_status != "present":
            for target in evidence:
                checks["evidence"].append({
                    "kind": evidence_kind(target),
                    "link": UNKNOWN,
                    "target": read_evidence_target(target),
                })
            return {
                "index": index,
                "acknowledged_at": receipt["acknowledged_at"],
                "status": UNKNOWN,
                "checks": checks,
            }

        created_note = "before_checksum" in receipt and receipt["before_checksum"] is None
        exact_pre_write = receipt.get("before_checksum") == note_state["checksum"]
        matches = note_state["matches"]
        matched = []
        unmatched = []
        for expected in receipt["written"]:
            obs = matches.get((index, expected["line"]))
            if obs is None:
                unmatched.append(expected)
            else:
                matched.append((expected, obs))
        relocated = any(entry["line"] != obs["loc"]["lines"][0] for entry, obs in matched)

        if index in note_state["ambiguous"]:
            checks["evidence"] = [
                {"kind": evidence_kind(t), "link": UNKNOWN, "target": read_evidence_target(t)}
                for t in evidence
            ]
            return {"index": index, "acknowledged_at": receipt["acknowledged_at"],
                    "status": UNKNOWN, "checks": checks}
        if not unmatched:
            checks["lines"] = "retained" if not relocated else "relocated"
        else:
            rewritten = False
            if not exact_pre_write:
                if created_note and not matched:
                    rewritten = True
                else:
                    for expected in unmatched:
                        line_no = expected["line"]
                        if (line_no < note_state["relations_start"]
                                and line_no not in note_state["occupied"]):
                            rewritten = True
                            break
            if rewritten:
                checks["lines"] = "rewritten"
            elif matched:
                checks["lines"] = "partial"
            else:
                checks["lines"] = "missing" if vault_ok else UNKNOWN

        # Check authorship, write IDs, and evidence on matched lines.
        if matched:
            author_ok = all(obs.get("author") == receipt["author"] for _, obs in matched)
            write_ok = all(obs.get("write_id") == receipt["write_id"] for _, obs in matched)
            all_lines_matched = not unmatched
            if all_lines_matched:
                checks["author"] = result(author_ok, vault_ok)
                checks["write_id"] = result(write_ok, vault_ok)
            else:
                checks["author"] = "partial" if author_ok else ("missing" if vault_ok else UNKNOWN)
                checks["write_id"] = "partial" if write_ok else ("missing" if vault_ok else UNKNOWN)

            line_targets = []
            links_ok = False
            if evidence:
                links_ok = True
                for _, obs in matched:
                    targets = fetch_links(obs["loc"])
                    if targets is None:
                        links_ok = False
                        break
                    line_targets.append(targets)
        else:
            links_ok = False
            line_targets = []

        for target in evidence:
            kind = evidence_kind(target)
            link_status = UNKNOWN
            if matched and links_ok and (kind != "note" or target["vault"] in visible):
                present_on_all = all(target in targets for targets in line_targets)
                if not unmatched:
                    link_status = result(present_on_all, vault_ok)
                else:
                    link_status = "partial" if present_on_all else ("missing" if vault_ok else UNKNOWN)
            target_status = read_evidence_target(target)
            checks["evidence"].append({"kind": kind, "link": link_status, "target": target_status})

        # Classify overall receipt status.
        if checks["lines"] == "rewritten":
            status = "rewritten"
        elif checks["lines"] == "missing":
            status = "absent"
        elif checks["lines"] == UNKNOWN:
            # Damage to an evidence target cannot establish whether the write survived.
            status = UNKNOWN
        else:
            ev_values = []
            for item in checks["evidence"]:
                ev_values.extend((item["link"], item["target"]))
            all_values = [checks["lines"], checks["author"], checks["write_id"], *ev_values]
            if any(v in {"missing", "changed", "partial", "relocated"} for v in all_values):
                status = "partial"
            elif any(v == UNKNOWN for v in all_values):
                status = UNKNOWN
            else:
                status = "covered"

        return {
            "index": index,
            "acknowledged_at": receipt["acknowledged_at"],
            "status": status,
            "checks": checks,
        }

    receipt_reports = []
    counts = {
        "total": len(parsed_receipts),
        "in_window": 0,
        "after_cutoff": 0,
        "covered": 0,
        "absent": 0,
        "partial": 0,
        "rewritten": 0,
        "unverifiable": 0,
        "unrecovered": 0,
    }
    oldest_key = None
    oldest_unrecovered = None

    for idx, (ack_ts, receipt) in enumerate(parsed_receipts):
        item = evaluate_receipt(idx, ack_ts, receipt)
        receipt_reports.append(item)
        st = item["status"]
        counts[st] += 1
        if st != "after_cutoff":
            counts["in_window"] += 1
        if st in {"absent", "partial", "rewritten"}:
            counts["unrecovered"] += 1
            key = (ack_ts, idx)
            if oldest_key is None or key < oldest_key:
                oldest_key = key
                oldest_unrecovered = {
                    "index": idx,
                    "acknowledged_at": receipt["acknowledged_at"],
                    "status": st,
                }

    return {
        "cutoff": cutoff_str,
        "rebuild": "retained" if complete else UNKNOWN,
        "counts": counts,
        "oldest_unrecovered": oldest_unrecovered,
        "receipts": receipt_reports,
    }


def ignore_interrupts():
    for sig in INTERRUPTS:
        signal.signal(sig, signal.SIG_IGN)


@contextmanager
def private_copy(scratch):
    with tempfile.TemporaryDirectory(dir=scratch, prefix="backup-coverage-") as work:
        try:
            yield Path(work) / "root"
        finally:
            ignore_interrupts()


class Parser(argparse.ArgumentParser):
    def error(self, message):
        diagnostic("Invalid arguments. See --help.")
        self.exit(2)


class Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error("repeated option")
        setattr(namespace, self.dest, values)


def run(args):
    backup = checked_path(args.backup)
    binary = checked_path(args.binary)
    inventory_path = checked_path(args.inventory)
    scratch = checked_path(Path("/tmp"))
    require(backup != scratch and backup not in scratch.parents and backup.is_dir())
    require(backup not in binary.parents and binary.is_file())
    require(backup not in inventory_path.parents and regular(inventory_path.lstat()))

    require(IDENTITY_RE.fullmatch(args.actor) is not None)
    delegators = args.for_identities or []
    for ident in delegators:
        require(IDENTITY_RE.fullmatch(ident) is not None)
    expected_chain = [*delegators, args.actor]
    require(1 <= len(expected_chain) <= 8 and len(set(expected_chain)) == len(expected_chain))
    caller_args = ["--as", args.actor]
    for ident in delegators:
        caller_args.extend(["--for", ident])

    inventory = load_json(inventory_path.read_bytes().decode("utf-8"))
    cutoff_ts, parsed_receipts = validate_inventory(inventory)

    device = backup.stat().st_dev
    require(regular((backup / "exograph.toml").lstat()))
    with private_copy(scratch) as root:
        root.mkdir(mode=0o700)
        stage(backup / "exograph.toml", root / "exograph.toml", device)
        for name in ("vaults", "mirrors"):
            source = backup / name
            try:
                info = source.lstat()
            except FileNotFoundError:
                continue
            require(stat.S_ISDIR(info.st_mode))
            stage(source, root / name, device)
        return inspect_copy(
            binary, root, caller_args, expected_chain,
            inventory["cutoff"], cutoff_ts, parsed_receipts,
        )


def interrupt(signum, frame):
    ignore_interrupts()
    raise KeyboardInterrupt


def main():
    parser = Parser(prog="coverage.py", description=__doc__, allow_abbrev=False)
    parser.add_argument("backup", type=Path)
    parser.add_argument("--binary", type=Path, required=True, action=Once)
    parser.add_argument("--inventory", type=Path, required=True, action=Once)
    parser.add_argument("--as", dest="actor", required=True, action=Once)
    parser.add_argument("--for", dest="for_identities", action="append")
    args = parser.parse_args()
    for sig in INTERRUPTS:
        if signal.getsignal(sig) != signal.SIG_IGN:
            signal.signal(sig, interrupt)
    try:
        report = run(args)
    except KeyboardInterrupt:
        diagnostic("Coverage check interrupted.")
        return 130
    except (OSError, ValueError, TypeError, LookupError, AttributeError, RecursionError,
            OverflowError, UnicodeDecodeError, subprocess.TimeoutExpired):
        diagnostic("Cannot verify. Check paths, backup, inventory, binary and local identity.")
        return 2
    if sys.stdout is None:
        diagnostic("Report output unavailable.")
        return 2
    print(json.dumps(report, indent=2))
    counts = report["counts"]
    ok = (
        report["rebuild"] == "retained"
        and counts["in_window"] > 0
        and counts["unrecovered"] == 0
        and counts["unverifiable"] == 0
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
