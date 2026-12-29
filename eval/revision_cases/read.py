#!/usr/bin/env python3
"""Check the authorized paginated case reader for hall-before-v1 against the real portable service."""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import urlencode

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check as oracle  # noqa: E402
import probe  # noqa: E402

sys.path.insert(0, str(HERE.parent))
import mcp  # noqa: E402

POLICY = "revision-cases.json"
STORE = ".revision-cases"
HTTP_ADDR = re.compile(r"over HTTP at http://(127\.0\.0\.1:[0-9]{1,5})/mcp")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
HEX32 = re.compile(r"^[0-9a-f]{32}$")
RFC3339_UTC = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")


def issue_credential(binary, root, identity):
    out = subprocess.check_output(
        [str(binary), "credential", "issue", "--root", str(root), "--as", identity],
        stderr=subprocess.DEVNULL,
        text=True,
        timeout=30,
    )
    return json.loads(out)


def revoke_credential(binary, root, cred_id):
    subprocess.run(
        [str(binary), "credential", "revoke", "--root", str(root), cred_id],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
        timeout=30,
    )


@contextmanager
def api_server(binary, root):
    proc = subprocess.Popen(
        [str(binary), "serve", "--root", str(root), "--http", "127.0.0.1:0", "--ui"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
    )
    ready = queue.Queue()
    lines = []

    def drain():
        for line in proc.stderr:
            lines.append(line)
            match = HTTP_ADDR.search(line)
            if match:
                ready.put(match.group(1))
        ready.put(None)

    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    try:
        try:
            addr = ready.get(timeout=15.0)
        except queue.Empty:
            raise RuntimeError(f"server timed out waiting to bind: {''.join(lines)}") from None
        if addr is None:
            raise RuntimeError(f"server failed to bind: {''.join(lines)}")
        yield addr
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def api_get(addr, path, token, params=None, raw_query=None):
    target = path
    if raw_query is not None:
        target = f"{path}?{raw_query}"
    elif params:
        target = f"{path}?{urlencode(params)}"
    conn = http.client.HTTPConnection(addr, timeout=15)
    try:
        headers = {"Host": addr}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        conn.request("GET", target, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        return resp.status, json.loads(raw), raw
    finally:
        conn.close()


def reviews(addr, token, event, expected=200):
    status, body, _ = api_get(addr, "/api/cases/reviews", token, {"event": event})
    assert status == expected, f"GET case reviews: expected {expected}, got {status} {body}"
    if status == 200:
        assert_matches_cases_schema("ReviewHistory", body)
        assert body["event"] == event
        return body["reviews"]
    return body["error"]["code"]


def submit(addr, token, args, expected=200):
    conn = http.client.HTTPConnection(addr, timeout=15)
    try:
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {token}"}
        conn.request("POST", "/api/cases/review", json.dumps(args), headers=headers)
        resp = conn.getresponse()
        body = json.loads(resp.read())
        assert resp.status == expected, f"POST case review: expected {expected}, got {resp.status} {body}"
        if expected == 200:
            assert_matches_cases_schema("ReviewRequest", args)
            assert_matches_cases_schema("CaseReview", body)
            return body
        assert_matches_cases_schema("CasesErrorBody", body)
        return body["error"]["code"]
    finally:
        conn.close()


def append_with_line(server, vault, row, revisions):
    """Same write semantics as probe.append, also recording the exact 1-based line occurrence."""
    observation = dict(
        category=row["category"],
        provenance="stated",
        text=row["text"],
        date=row.get("date", "2026-06-01"),
        sources=[{"title": "Plan"}],
    )
    if "effective_from" in row:
        observation["effective_from"] = row["effective_from"]
    if "replaces" in row:
        line_id, checksum, _line = revisions[row["replaces"]]
        observation["text"] += f' Replaces [[{row["title"]}#^{line_id}]]'
        options = dict(expected_checksum=checksum)
    else:
        options = dict(title=row["title"])
    served = []
    if "read_first" in row:
        note = row["read_first"]
        loc = probe.call(server, "read", vault=vault, note=note)["loc"]
        served.append((vault, note, loc["checksum"]))
    result = probe.call(
        server, "note_append", vault=vault, note=row["note"], observations=[observation], **options
    )
    if [(n["vault"], n["path"], n["checksum"]) for n in result["served"]["notes"]] != served:
        raise RuntimeError("unexpected served evidence")
    written, = result["written"]
    revisions[row["id"]] = (written["line_id"], result["checksum"], written["line"])


def verify_cursor_structure(cursor, expect_expires):
    """Validate cursor JSON strictly by closed field set and digest syntax (no substring flakes)."""
    padded = cursor + "=" * (-len(cursor) % 4)
    obj = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
    assert isinstance(obj, dict)
    allowed = {"v", "b", "s", "o"}
    if expect_expires:
        allowed.add("e")
    if "c" in obj:
        allowed.add("c")
    if "t" in obj:
        allowed.add("t")
    assert set(obj.keys()) == allowed, f"unexpected cursor fields: {obj}"
    assert type(obj["v"]) is int and obj["v"] == 1
    assert isinstance(obj["b"], str) and HEX32.match(obj["b"])
    assert isinstance(obj["s"], str) and HEX32.match(obj["s"])
    assert type(obj["o"]) is int and obj["o"] >= 1
    if expect_expires:
        assert type(obj["e"]) is int
    if "c" in obj:
        assert obj["c"] is True
    if "t" in obj:
        assert obj["t"] is True


def paginate_case(addr, token, event_id, limit=1):
    pages = []
    cursor = None
    seen_cursors = set()
    while True:
        params = {"event": event_id, "limit": str(limit)}
        if cursor is not None:
            params["cursor"] = cursor
        status, body, raw = api_get(addr, "/api/cases", token, params)
        assert status == 200, f"expected 200, got {status}: {body}"
        for forbidden in (
            b"garage",
            b"Parking",
            b"The hall seats",
            b"Set out 80 chairs",
            b"Serve lentil soup",
            b"Book a string quartet",
            b"verdict",
        ):
            assert forbidden not in raw, f"leaked {forbidden!r}"
        pages.append((cursor, body))
        assert "delivery_complete" not in body
        if not body["more"]:
            assert "cursor" not in body
            assert body["status"] in ("complete", "incomplete")
            break
        assert body["status"] in ("partial", "incomplete")
        nxt = body["cursor"]
        assert nxt not in seen_cursors
        seen_cursors.add(nxt)
        verify_cursor_structure(nxt, expect_expires=True)
        cursor = nxt
    return pages


INDEXER_LEASE = "index/rattle-v1/sync.lock"


@contextmanager
def hold_indexer_lease(root):
    """Hold the indexer lease of the portable build, so that a server started meanwhile serves
    as a reader and runs no maintenance: an expired pin stays in the store until `sync`.

    The file is the one an earlier `sync` of this root made. It is opened, never created:
    a lock on any other file holds nobody off, and that must fail here and not later."""
    fh = open(root / INDEXER_LEASE, "r+b")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        finally:
            fh.close()


def assert_serves_as_reader(addr, token):
    """The server says itself that it does not hold the lease, so it purges nothing."""
    conn = http.client.HTTPConnection(addr, timeout=15)
    try:
        conn.request(
            "POST",
            "/api/status",
            body=b"{}",
            headers={"Host": addr, "Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        body = json.loads(resp.read())
    finally:
        conn.close()
    assert resp.status == 200, f"status: {resp.status} {body}"
    assert body["server"]["role"] == "reader", f"the server holds the indexer lease: {body['server']}"


def paginate_list(addr, token, limit=1):
    pages = []
    cursor = None
    seen_cursors = set()
    while True:
        params = {"limit": str(limit)}
        if cursor is not None:
            params["cursor"] = cursor
        status, body, _ = api_get(addr, "/api/cases", token, params)
        assert status == 200, f"expected 200, got {status}: {body}"
        assert "delivery_complete" not in body
        assert len(body["cases"]) <= limit, f"list page exceeded limit {limit}: {len(body['cases'])}"
        if body["more"]:
            assert len(body["cases"]) >= 1
        pages.append((cursor, body))
        if not body["more"]:
            assert "cursor" not in body
            assert body["status"] in ("complete", "incomplete")
            break
        assert body["status"] in ("partial", "incomplete")
        nxt = body["cursor"]
        assert nxt not in seen_cursors
        seen_cursors.add(nxt)
        verify_cursor_structure(nxt, expect_expires=False)
        cursor = nxt
    return pages


def write_policy(root, project, scope, retention_seconds, readers, **grants):
    payload = dict(
        project=project,
        scope=scope,
        retention_seconds=retention_seconds,
        readers=readers,
        **grants,
    )
    tmp = root / (POLICY + ".tmp")
    tmp.write_text(json.dumps(payload), encoding="utf-8")
    os.replace(tmp, root / POLICY)


CASES_SCHEMA = json.loads(
    (Path(__file__).resolve().parents[2] / "docs/contract/cases-v1.json").read_text(encoding="utf-8")
)


def _match_schema(doc, schema, val, path="$"):
    """Validate `val` against the subset of JSON Schema Draft 2020-12 used in cases-v1.json."""
    if "$ref" in schema:
        ref = schema["$ref"]
        assert ref.startswith("#/$defs/"), f"unsupported ref {ref}"
        return _match_schema(doc, doc["$defs"][ref.split("/", 2)[2]], val, path)
    if "const" in schema:
        if val != schema["const"] or type(val) is not type(schema["const"]):
            return [f"{path}: expected const {schema['const']!r}, got {val!r}"]
    if "enum" in schema:
        if not any(val == e and type(val) is type(e) for e in schema["enum"]):
            return [f"{path}: {val!r} not in enum {schema['enum']!r}"]
    if "type" in schema:
        types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        py_ok = False
        for t in types:
            if t == "object" and isinstance(val, dict):
                py_ok = True
            elif t == "array" and isinstance(val, list):
                py_ok = True
            elif t == "string" and isinstance(val, str):
                py_ok = True
            elif t == "boolean" and isinstance(val, bool):
                py_ok = True
            elif t == "integer" and type(val) is int:
                py_ok = True
            elif t == "null" and val is None:
                py_ok = True
        if not py_ok:
            return [f"{path}: expected type {types}, got {type(val).__name__}"]
    if "pattern" in schema and isinstance(val, str):
        if not re.match(schema["pattern"], val):
            return [f"{path}: {val!r} does not match {schema['pattern']}"]
    if "minimum" in schema and type(val) is int:
        if val < schema["minimum"]:
            return [f"{path}: {val} < minimum {schema['minimum']}"]
    if "minItems" in schema and isinstance(val, list):
        if len(val) < schema["minItems"]:
            return [f"{path}: len {len(val)} < minItems {schema['minItems']}"]
    if "maxItems" in schema and isinstance(val, list):
        if len(val) > schema["maxItems"]:
            return [f"{path}: len {len(val)} > maxItems {schema['maxItems']}"]
    errs = []
    if isinstance(val, dict):
        for req in schema.get("required", []):
            if req not in val:
                errs.append(f"{path}: missing required field {req!r}")
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            extra = set(val.keys()) - set(props.keys())
            if extra:
                errs.append(f"{path}: unexpected fields {sorted(extra)}")
        for k, sub in props.items():
            if k in val:
                errs.extend(_match_schema(doc, sub, val[k], f"{path}.{k}"))
    if isinstance(val, list):
        if "prefixItems" in schema:
            for i, sub in enumerate(schema["prefixItems"]):
                if i < len(val):
                    errs.extend(_match_schema(doc, sub, val[i], f"{path}[{i}]"))
        if "items" in schema:
            for i, item in enumerate(val):
                errs.extend(_match_schema(doc, schema["items"], item, f"{path}[{i}]"))
        if "contains" in schema:
            if not any(not _match_schema(doc, schema["contains"], item, f"{path}[{i}]") for i, item in enumerate(val)):
                errs.append(f"{path}: no element matched 'contains' schema")
    if "oneOf" in schema:
        matches = sum(1 for sub in schema["oneOf"] if not _match_schema(doc, sub, val, path))
        if matches != 1:
            errs.append(f"{path}: expected exactly 1 oneOf match, got {matches}")
    if "anyOf" in schema:
        if not any(not _match_schema(doc, sub, val, path) for sub in schema["anyOf"]):
            errs.append(f"{path}: matched no anyOf branch")
    if "not" in schema:
        if not _match_schema(doc, schema["not"], val, path):
            errs.append(f"{path}: matched forbidden 'not' schema")
    if "if" in schema:
        if not _match_schema(doc, schema["if"], val, path):
            if "then" in schema:
                errs.extend(_match_schema(doc, schema["then"], val, path))
        elif "else" in schema:
            errs.extend(_match_schema(doc, schema["else"], val, path))
    for sub in schema.get("allOf", []):
        errs.extend(_match_schema(doc, sub, val, path))
    return errs


def assert_matches_cases_schema(def_name, val):
    errs = _match_schema(CASES_SCHEMA, {"$ref": f"#/$defs/{def_name}"}, val)
    assert not errs, f"{def_name} schema mismatch: {errs}"


def check_cases_schema_rejects_contradictions(sample_list_page, sample_detail_page, terminal_detail_page):
    """Isolated single-defect negative tests confirming every conditional invariant in cases-v1.json."""
    assert_matches_cases_schema("CaseListPage", sample_list_page)
    assert_matches_cases_schema("CaseDetailPage", sample_detail_page)
    assert_matches_cases_schema("CaseDetailPage", terminal_detail_page)

    # 1. Detail: more=true without cursor (only defect).
    d1 = json.loads(json.dumps(sample_detail_page))
    d1.pop("cursor")
    assert _match_schema(CASES_SCHEMA, {"$ref": "#/$defs/CaseDetailPage"}, d1), "accepted more=true without cursor"

    # 2. Detail: more=false with cursor (only defect).
    d2 = json.loads(json.dumps(terminal_detail_page))
    d2["cursor"] = sample_detail_page["cursor"]
    assert _match_schema(CASES_SCHEMA, {"$ref": "#/$defs/CaseDetailPage"}, d2), "accepted more=false with cursor"

    # 3. Detail: status='complete' with more=true and valid cursor (only defect).
    d3 = json.loads(json.dumps(sample_detail_page))
    d3["status"] = "complete"
    assert _match_schema(CASES_SCHEMA, {"$ref": "#/$defs/CaseDetailPage"}, d3), "accepted complete with more=true"

    # 4. Detail: status='complete' with an item having paths_truncated=true (only defect).
    d4 = json.loads(json.dumps(terminal_detail_page))
    d4["items"][0]["paths_truncated"] = True
    assert _match_schema(CASES_SCHEMA, {"$ref": "#/$defs/CaseDetailPage"}, d4), "accepted complete with paths_truncated=true"

    # 5. Detail: cut=true with status='incomplete' and incomplete_reasons=['graph_limit'] (missing 'response_cut').
    d5 = json.loads(json.dumps(terminal_detail_page))
    d5["status"] = "incomplete"
    d5["cut"] = True
    d5["incomplete_reasons"] = ["graph_limit"]
    assert _match_schema(CASES_SCHEMA, {"$ref": "#/$defs/CaseDetailPage"}, d5), "accepted cut=true without response_cut reason"

    # 6. List: complete=true + status='complete' carrying a `gap` diagnostic (only defect).
    l1 = json.loads(json.dumps(sample_list_page))
    l1["gap"] = "revision case gap: capture limit exceeded"
    assert _match_schema(CASES_SCHEMA, {"$ref": "#/$defs/CaseListPage"}, l1), "accepted complete list with gap"

    # 7. List: more=true without cursor (only defect).
    l2 = json.loads(json.dumps(sample_list_page))
    l2["more"] = True
    l2["status"] = "partial"
    assert _match_schema(CASES_SCHEMA, {"$ref": "#/$defs/CaseListPage"}, l2), "accepted list more=true without cursor"


def captured_event_metadata(root, event_id):
    """Read captured recorded_at and effective expires_at directly from the private store."""
    policy = json.loads((root / POLICY).read_bytes())
    store = root / STORE
    head = json.loads((store / "head.json").read_bytes())
    for pin in head["pins"]:
        batch = json.loads((store / pin["id"]).read_bytes())
        for ev in batch["events"]:
            if ev["event"] == event_id:
                eff_exp = min(pin["expires"], pin["at"] + policy["retention_seconds"])
                exp_iso = datetime.fromtimestamp(eff_exp, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                return batch["recorded_at"], exp_iso
    raise AssertionError(f"event {event_id} not found in store")


def normalize_for_oracle(
    pages, revisions, case, expected_event_id, expected_recorded_at, expected_expires_at, inspected, history, plan
):
    """Verify exact event ID, expires_at, correction metadata, lines, handles and recorded_at."""
    line_aliases = {}
    note_aliases = {}
    for row in case["before"]:
        lid, checksum, line_no = revisions[row["id"]]
        line_aliases[(case["scope"], row["note"], checksum, line_no, lid)] = row["id"]
    corr = case["correction"]
    lid, checksum, line_no = revisions[corr["id"]]
    line_aliases[(case["scope"], corr["note"], checksum, line_no, lid)] = corr["id"]
    note_aliases[(case["scope"], "capacity.md", revisions["hall-1"][1])] = "capacity-note-1"
    note_aliases[(case["scope"], "seating.md", revisions["seats-1"][1])] = "seating-note-1"

    handles_by_alias = {}
    aliases_by_handle = {}

    def alias_rev(rev):
        handle = rev["handle"]
        assert isinstance(handle, str) and HEX64.match(handle), f"invalid handle {handle!r}"
        if rev["kind"] == "line":
            key = (rev["vault"], rev["note"], rev["checksum"], rev["line"], rev["line_id"])
            assert key in line_aliases, f"unexpected line revision {key}"
            alias = line_aliases[key]
        elif rev["kind"] == "note":
            key = (rev["vault"], rev["note"], rev["checksum"])
            assert key in note_aliases, f"unexpected note revision {key}"
            alias = note_aliases[key]
        else:
            raise AssertionError(f"unexpected revision kind {rev}")
        if alias in handles_by_alias:
            assert handles_by_alias[alias] == handle, f"inconsistent handle for {alias}"
        else:
            assert handle not in aliases_by_handle, f"handle collision between {alias} and {aliases_by_handle[handle]}"
            handles_by_alias[alias] = handle
            aliases_by_handle[handle] = alias
        return alias

    first = pages[0][1]
    event_id = first["case"]["event"]
    assert event_id == expected_event_id, (
        f"service returned event {event_id!r}, expected {expected_event_id!r}"
    )
    through = first["before"]["through"]
    commit = first["correction"]["commit"]
    recorded_at = first["correction"]["recorded_at"]
    assert through == 5 and commit == 6
    assert RFC3339_UTC.match(recorded_at), f"invalid recorded_at {recorded_at!r}"
    datetime.fromisoformat(recorded_at.replace("Z", "+00:00"))
    assert recorded_at == expected_recorded_at, (
        f"service recorded_at {recorded_at!r} != captured {expected_recorded_at!r}"
    )

    cursor_map = {None: None}
    norm_pages = []
    for idx, (cur_in, body) in enumerate(pages):
        assert_matches_cases_schema("CaseDetailPage", body)
        assert body["version"] == 1
        is_last = idx == len(pages) - 1
        assert body["status"] == ("complete" if is_last else "partial")
        assert body["case"]["project"] == case["project"]
        assert body["case"]["scope"] == case["scope"]
        assert body["case"]["event"] == expected_event_id
        assert body["case"]["reader"] == f'person:{case["reader"]}'
        assert body["case"]["expires_at"] == expected_expires_at
        assert body["before"]["through"] == through
        assert body["before"]["complete"] is True
        assert body["before"]["prior"] == first["before"]["prior"]
        assert alias_rev(body["before"]["prior"]) == "hall-1"
        assert body["correction"] == first["correction"], (
            f"inconsistent correction metadata on page {idx}: {body['correction']} != {first['correction']}"
        )
        assert body["correction"]["commit"] == commit
        assert body["correction"]["recorded_at"] == recorded_at
        assert alias_rev(body["correction"]["revision"]) == "hall-2"

        item, = body["items"]
        assert item["paths_truncated"] is False
        nxt_raw = body.get("cursor")
        if nxt_raw is not None:
            cursor_map[nxt_raw] = f"p{idx + 2}"
        paths = []
        for path in item["paths"]:
            paths.append([[alias_rev(h["from"]), h["kind"], alias_rev(h["to"])] for h in path])
        cand = item["candidate"]
        norm_pages.append(
            dict(
                cursor=cursor_map[cur_in],
                next=cursor_map[nxt_raw],
                candidate=dict(
                    revision=alias_rev(cand["revision"]),
                    reason=cand["reason"],
                    observed=cand["observed"],
                    valid=cand["valid"],
                ),
                paths=paths,
            )
        )

    # Only the opaque IDs and checked server times are translated to fixture values.
    judgments = []
    for i, record in enumerate(history, 1):
        assert HEX64.fullmatch(record["id"])
        assert RFC3339_UTC.fullmatch(record["recorded_at"])
        assert record["recorded_at"] >= recorded_at
        assert record["reviewer"] == f'person:{case["reader"]}'
        assert record["identity_trust"] == "credential"
        evidence = record["evidence"]
        if evidence["kind"] == "note":
            assert all(evidence[k] == v for k, v in plan.items() if k != "project")
            alias = "plan-1"
        else:
            alias = alias_rev(evidence)
        judgments.append(dict(
            id=f"r{i}", candidate=aliases_by_handle[record["candidate"]],
            evidence=alias, verdict=record["verdict"], provenance=record["provenance"],
            reviewer=record["reviewer"].split(":")[1], recorded_at=f"2026-06-04T09:0{i}:00Z",
        ))
    envelope = dict(
        version=1,
        case=dict(project=case["project"], scope=case["scope"], event="e1", reader=case["reader"]),
        before=dict(through=5, prior="hall-1", complete=True, pages=norm_pages),
        correction=dict(
            commit=6,
            revision="hall-2",
            recorded_at="2026-06-04T09:00:00Z",
            observed=first["correction"]["observed"],
            valid=first["correction"]["valid"],
        ),
        inspected=inspected,
        reviews=judgments,
    )
    oracle.check(envelope)


def check_review_history(root, addr, bea, alex, helper, first, second, history):
    """Fresh identities after restart. Seats has changed, Lunch has not."""
    event = first["event"]
    readers = ["person:bea", "person:alex", "agent:helper"]
    write_policy(root, "fair", "org", 3600, readers, reviewers=readers)
    assert submit(addr, bea, first) == history[0]
    stale = dict(first, request_id="3"*32, amends=history[0]["id"])
    assert submit(addr, bea, stale, 409) == "review_conflict"
    assert submit(addr, alex, first, 409) == "review_conflict"
    assert submit(addr, bea, dict(second, verdict="revise"), 409) == "review_conflict"
    assert submit(addr, alex, dict(second, reviewer="person:bea"), 400) == "invalid_argument"
    assert submit(addr, alex, dict(second, provenance="human"), 400) == "invalid_argument"
    assert submit(addr, alex, dict(second, verdict="skip"), 400) == "invalid_argument"
    assert submit(addr, alex, dict(second, event="f"*64), 404) == "not_found"
    assert submit(addr, alex, dict(second, candidate=first["evidence"]), 404) == "not_found"
    for evidence in ("0"*64, dict(second["evidence"], project="other"),
                     dict(second["evidence"], vault="team/garage"),
                     dict(second["evidence"], checksum="sha256:"+"0"*64)):
        assert submit(addr, alex, dict(second, evidence=evidence), 404) == "not_found"
    # Even a reviewer with garage access cannot attach a real revision outside this capture.
    garage = dict(project="fair", vault="team/garage", note="capacity.md")
    garage["checksum"] = "sha256:" + hashlib.sha256(
        (root / "vaults/team/garage/capacity.md").read_bytes()
    ).hexdigest()
    assert submit(addr, helper, dict(second, evidence=garage), 404) == "not_found"
    assert reviews(addr, alex, event) == history

    # Same request key, different chain. Neither reviewer can amend the other.
    other = dict(second, verdict="revise")
    assert submit(addr, alex, dict(other, amends=history[1]["id"]), 409) == "review_conflict"
    dissent = submit(addr, alex, other)
    assert dissent["reviewer"] == "person:alex" and dissent["verdict"] == "revise"
    assert dissent["id"] != history[1]["id"]
    assert reviews(addr, bea, event) == history + [dissent]
    change = dict(other, request_id="4"*32, amends=dissent["id"], verdict="uncertain")
    assert submit(addr, alex, dict(change, verifies=dissent["id"], verdict="revise"), 409) == "review_conflict"
    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [pool.submit(submit, addr, alex, change) for _ in range(2)]
        amended = attempts[0].result()
        assert attempts[1].result() == amended
    assert amended["amends"] == dissent["id"] and amended["verdict"] == "uncertain"
    assert submit(addr, alex, change) == amended
    assert submit(addr, alex, other) == dissent
    assert submit(addr, alex, dict(change, request_id="5"*32), 409) == "review_conflict"
    assert submit(addr, helper, dict(second, verifies=history[1]["id"]), 409) == "review_conflict"
    report = submit(addr, helper, other)
    assert report["reviewer"] == "agent:helper" and report["provenance"] == "agent_reported"
    confirm = dict(other, request_id="6"*32, amends=history[1]["id"], verifies=report["id"])
    assert submit(addr, bea, dict(confirm, verifies=dissent["id"]), 409) == "review_conflict"
    assert submit(addr, bea, dict(confirm, verdict="retain"), 409) == "review_conflict"
    config = root / "exograph.toml"
    before = config.read_text(encoding="utf-8")
    config.write_text(before.replace('owner = "team:garage"', 'owner = "person:bea"'), encoding="utf-8")
    assert submit(addr, bea, confirm, 409) == "review_conflict"
    config.write_text(before, encoding="utf-8")
    verified = submit(addr, bea, confirm)
    assert verified["provenance"] == "independently_verified" and verified["verifies"] == report["id"]
    expected = history + [dissent, amended, report, verified]
    assert reviews(addr, alex, event) == expected
    path, = (root / STORE).glob("reviews-*")
    data = path.read_bytes()
    assert path.stat().st_mode & 0o077 == 0
    for private in (bea, alex, helper, "Fair planning minutes", "Serve lentil soup", "The hall seats"):
        assert private.encode() not in data
    path.write_bytes(data[:-1])
    assert reviews(addr, bea, event, 503) == "case_unavailable"
    assert submit(addr, alex, other, 503) == "case_unavailable"
    assert path.read_bytes() == data[:-1]
    path.write_bytes(data)
    write_policy(root, "fair", "org", 3600, readers, reviewers=["person:alex"])
    assert submit(addr, bea, confirm, 404) == "not_found"
    assert reviews(addr, bea, event) == expected
    write_policy(root, "fair", "org", 3600, ["person:alex"], reviewers=readers)
    assert reviews(addr, bea, event, 404) == "not_found"
    assert submit(addr, bea, confirm, 404) == "not_found"


def check_hall_lifecycle(binary, work):
    root = work / "hall"
    case = probe.load_case()
    vault = case["scope"]
    probe.seed(root, case)
    with (root / "exograph.toml").open("a", encoding="utf-8") as config:
        config.write('[agents.helper]\nowner = "team:garage"\nteams = ["garage"]\n')
    write_policy(root, case["project"], vault, 3600, ["person:bea"])
    probe.sync(binary, root)

    revisions = {}
    for row in case["before"]:
        with probe.client(binary, root, case["writer"]) as writer:
            append_with_line(writer, vault, row, revisions)
    with probe.client(binary, root, case["writer"]) as writer:
        append_with_line(writer, vault, case["correction"], revisions)
    with probe.client(binary, root, case["reader"]) as reader:
        assert not mcp.tools_problems(reader.tools()), "v2 MCP tool list changed"

    bea_cred = issue_credential(binary, root, "person:bea")
    alex_cred = issue_credential(binary, root, "person:alex")
    cora_cred = issue_credential(binary, root, "person:cora")

    # 1. Original client reads before the later edit.
    with api_server(binary, root) as addr:
        status, listed, _ = api_get(addr, "/api/cases", bea_cred["token"])
        assert status == 200 and listed["status"] == "complete" and listed["complete"] is True, (
            f"unexpected list response: status={status} body={listed}"
        )
        assert len(listed["cases"]) == 1
        e1 = listed["cases"][0]["event"]
        e1_recorded_at, e1_expires_at = captured_event_metadata(root, e1)
        before_pages = paginate_case(addr, bea_cred["token"], e1, limit=1)
        assert len(before_pages) == 4
        check_cases_schema_rejects_contradictions(listed, before_pages[0][1], before_pages[-1][1])
        # Bea actually inspects Tickets before normalizing the replay.
        with probe.client(binary, root, case["reader"]) as reader:
            inspected_read = probe.call(reader, "read", vault=vault, note="tickets.md")
            assert inspected_read["loc"]["checksum"] == revisions["tickets-1"][1]
        inspected = [case["inspect"]]
        bea = bea_cred["token"]
        assert reviews(addr, bea, e1) == []
        for query, field in [(f"event={e1}&limit=1", "limit"), ("event=", "event"),
                             (f"event={e1}&event={e1}", "event")]:
            st, err, _ = api_get(addr, "/api/cases/reviews", bea, raw_query=query)
            assert st == 400 and err["error"]["field"] == field, err
            st, err, _ = api_get(addr, "/api/cases/reviews", alex_cred["token"], raw_query=query)
            assert st == 404 and err["error"]["code"] == "not_found"
        assert submit(addr, bea, [], 404) == "not_found"
        with probe.client(binary, root, case["reader"]) as reader:
            loc = probe.call(reader, "read", vault=vault, note="sources/plan.md")["loc"]
        plan = dict(project=case["project"], vault=vault, note="sources/plan.md", checksum=loc["checksum"])
        seats, _, lunch, _ = [
            page["items"][0]["candidate"]["revision"]["handle"] for _, page in before_pages
        ]
        correction = before_pages[0][1]["correction"]["revision"]["handle"]
        first = dict(event=e1, candidate=seats, evidence=correction, verdict="revise", request_id="1"*32)
        second = dict(event=e1, candidate=lunch, evidence=plan, verdict="retain", request_id="2"*32)
        assert submit(addr, bea, first, 404) == "not_found"
        write_policy(root, case["project"], vault, 3600, ["person:bea"], reviewers=["person:bea"])

        def vault_contents():
            return {p: p.read_bytes() for p in (root / "vaults").rglob("*.md")}

        before_reviews = vault_contents()
        assert submit(addr, bea, [], 400) == "invalid_argument"
        saved = [submit(addr, bea, args) for args in (first, second)]
        assert saved[0]["id"] != saved[1]["id"]
        assert submit(addr, bea, first) == saved[0]
        assert reviews(addr, bea, e1) == saved
        assert before_pages == paginate_case(addr, bea, e1, limit=1)
        assert vault_contents() == before_reviews
        normalize_for_oracle(before_pages, revisions, case, e1, e1_recorded_at, e1_expires_at,
                             inspected, saved, plan)

        # Changing `limit` mid-page on detail endpoint is rejected with 400 invalid_argument on cursor.
        bea_p2_cursor = before_pages[0][1]["cursor"]
        st, err, _ = api_get(
            addr, "/api/cases", bea_cred["token"], {"event": e1, "limit": "2", "cursor": bea_p2_cursor}
        )
        assert st == 400 and err["error"]["code"] == "invalid_argument" and err["error"]["field"] == "cursor"

        # Unauthorized callers (alex has org vault access, cora has garage access) see generic not_found,
        # including for malformed query parameters (`event=`, `bogus=1`, duplicate `event`).
        for tok in (alex_cred["token"], cora_cred["token"]):
            for params in (None, {"event": e1}, {"event": e1, "cursor": bea_p2_cursor}, {"event": "missing"}):
                st, err, _ = api_get(addr, "/api/cases", tok, params)
                assert st == 404 and err["error"]["code"] == "not_found"
                assert err["error"]["message"] == "no revision case found"
            for bad_q in ("event=", "bogus=1", "event=a&event=b"):
                st, err, _ = api_get(addr, "/api/cases", tok, raw_query=bad_q)
                assert st == 404 and err["error"]["code"] == "not_found", f"leaked on {bad_q}: {st} {err}"
                assert err["error"]["message"] == "no revision case found"
        # Authorized caller DOES receive 400 invalid_argument for malformed query parameters.
        st, err, _ = api_get(addr, "/api/cases", bea_cred["token"], raw_query="event=")
        assert st == 400 and err["error"]["code"] == "invalid_argument"

        # Unauthenticated request rejected with 401.
        st, _, _ = api_get(addr, "/api/cases", None)
        assert st == 401

    # 2. Apply backdated later edit, delete index, rebuild, restart server, read with a fresh client.
    with probe.client(binary, root, case["writer"]) as writer:
        append_with_line(writer, vault, case["later"], revisions)
    shutil.rmtree(root / "index")
    probe.sync(binary, root)
    probe.check_twin(binary, root, case)

    fresh_bea = issue_credential(binary, root, "person:bea")
    helper = issue_credential(binary, root, "agent:helper")
    with api_server(binary, root) as addr:
        status, listed, _ = api_get(addr, "/api/cases", fresh_bea["token"])
        assert status == 200 and listed["status"] == "complete"
        assert len(listed["cases"]) == 2
        assert listed["cases"][0]["event"] == e1
        e2 = listed["cases"][1]["event"]
        assert listed["cases"][0]["recorded_at"] <= listed["cases"][1]["recorded_at"]

        # Multi-page list traversal (`limit=1` across 2 events): verify per-page limit,
        # exact concatenated unique sequence, list/detail metadata agreement, and limit mismatch.
        list_pages = paginate_list(addr, fresh_bea["token"], limit=1)
        assert len(list_pages) == 2
        for _, lp in list_pages:
            assert_matches_cases_schema("CaseListPage", lp)
            assert len(lp["cases"]) == 1
        assert list_pages[0][1]["status"] == "partial" and list_pages[0][1]["complete"] is True
        assert list_pages[1][1]["status"] == "complete" and list_pages[1][1]["complete"] is True
        all_listed = [c for _, lp in list_pages for c in lp["cases"]]
        assert [c["event"] for c in all_listed] == [e1, e2]
        assert len({c["event"] for c in all_listed}) == 2
        st, err, _ = api_get(
            addr, "/api/cases", fresh_bea["token"], {"limit": "2", "cursor": list_pages[0][1]["cursor"]}
        )
        assert st == 400 and err["error"]["code"] == "invalid_argument" and err["error"]["field"] == "cursor"

        after_pages = paginate_case(addr, fresh_bea["token"], e1, limit=1)
        assert len(after_pages) == len(before_pages)
        for (_, b), (_, a) in zip(before_pages, after_pages):
            assert b["before"] == a["before"]
            assert b["correction"] == a["correction"]
            assert b["items"] == a["items"]
        # Verify list item metadata for e1 matches detail response metadata exactly.
        e1_list = all_listed[0]
        e1_detail = after_pages[0][1]
        assert e1_list["commit"] == e1_detail["correction"]["commit"]
        assert e1_list["through"] == e1_detail["before"]["through"]
        assert e1_list["recorded_at"] == e1_detail["correction"]["recorded_at"]
        assert e1_list["expires_at"] == e1_detail["case"]["expires_at"]
        assert e1_list["complete"] == e1_detail["before"]["complete"]
        assert e1_list["prior"] == e1_detail["before"]["prior"]
        assert e1_list["correction"]["revision"] == e1_detail["correction"]["revision"]
        assert e1_list["correction"]["observed"] == e1_detail["correction"]["observed"]
        assert e1_list["correction"]["valid"] == e1_detail["correction"]["valid"]
        with probe.client(binary, root, case["reader"]) as reader:
            inspected_after = probe.call(reader, "read", vault=vault, note="tickets.md")
            assert inspected_after["loc"]["checksum"] == revisions["tickets-1"][1]
        history = reviews(addr, fresh_bea["token"], e1)
        assert history == saved
        normalize_for_oracle(after_pages, revisions, case, e1, e1_recorded_at, e1_expires_at,
                             [case["inspect"]], history, plan)

        # Unrelated eligible decisions remain available in e2, while corrected decision seats-1 is excluded.
        e2_pages = paginate_case(addr, fresh_bea["token"], e2, limit=10)
        assert len(e2_pages) == 1
        e2_items = e2_pages[0][1]["items"]
        e2_notes = [it["candidate"]["revision"]["note"] for it in e2_items]
        assert e2_notes == ["tickets.md", "lunch.md", "music.md"]
        assert len(e2_items[0]["paths"]) == 1
        assert e2_items[0]["paths"][0][0]["kind"] == "mentions"
        assert e2_items[0]["paths"][0][0]["to"]["kind"] == "note"
        assert e2_items[0]["paths"][0][0]["to"]["note"] == "seating.md"
        assert e2_items[0]["paths"][0][0]["to"]["checksum"] == revisions["seats-1"][1]
        assert e2_items[1]["paths"] == [] and e2_items[2]["paths"] == []

        assert reviews(addr, fresh_bea["token"], e2) == []
        check_review_history(root, addr, fresh_bea["token"], alex_cred["token"], helper["token"],
                             first, second, history)
        assert reviews(addr, cora_cred["token"], e1, 404) == "not_found"

        # 3. Cursor replay by a DIFFERENT authorized identity (alex) is rejected.
        write_policy(root, case["project"], vault, 3600, ["person:bea", "person:alex"])
        bea_p1 = api_get(addr, "/api/cases", fresh_bea["token"], {"event": e1, "limit": "1"})[1]
        bea_cursor = bea_p1["cursor"]
        st, err, _ = api_get(
            addr, "/api/cases", alex_cred["token"], {"event": e1, "limit": "1", "cursor": bea_cursor}
        )
        assert st == 400 and err["error"]["code"] == "invalid_argument" and err["error"]["field"] == "cursor"
        # Alex starting fresh succeeds.
        alex_pages = paginate_case(addr, alex_cred["token"], e1, limit=2)
        assert sum(len(p[1]["items"]) for p in alex_pages) == 4

        # 4a. Mid-page policy revocation (remove bea from readers) -> 404 not_found.
        write_policy(root, case["project"], vault, 3600, ["person:alex"])
        st, err, _ = api_get(
            addr, "/api/cases", fresh_bea["token"], {"event": e1, "limit": "1", "cursor": bea_cursor}
        )
        assert st == 404 and err["error"]["code"] == "not_found"

        # 4b. Mid-page reach change (grant bea team/garage) -> cursor invalidated (410 cursor_expired),
        # and restarting still never expands captured scope to team/garage.
        write_policy(root, case["project"], vault, 3600, ["person:bea", "person:alex"])
        bea_p1_again = api_get(addr, "/api/cases", fresh_bea["token"], {"event": e1, "limit": "1"})[1]
        cursor_before_team = bea_p1_again["cursor"]
        cfg_path = root / "exograph.toml"
        old_cfg = cfg_path.read_text(encoding="utf-8")
        cfg_path.write_text(
            old_cfg.replace("[people.bea]\n", '[people.bea]\nteams = ["garage"]\n'),
            encoding="utf-8",
        )
        st, err, _ = api_get(
            addr, "/api/cases", fresh_bea["token"], {"event": e1, "limit": "1", "cursor": cursor_before_team}
        )
        assert st == 410 and err["error"]["code"] == "cursor_expired"
        restarted_pages = paginate_case(addr, fresh_bea["token"], e1, limit=4)
        assert len(restarted_pages[0][1]["items"]) == 4
        cfg_path.write_text(old_cfg, encoding="utf-8")

        # 4c. Mid-page credential revocation -> 401.
        bea_p1_rev = api_get(addr, "/api/cases", fresh_bea["token"], {"event": e1, "limit": "1"})[1]
        revoke_credential(binary, root, fresh_bea["id"])
        st, _, _ = api_get(
            addr, "/api/cases", fresh_bea["token"], {"event": e1, "limit": "1", "cursor": bea_p1_rev["cursor"]}
        )
        assert st == 401

        assert api_get(addr, "/api/cases/reviews", fresh_bea["token"], {"event": e1})[0] == 401

        # 5. Incomplete capture (torn log line) reported explicitly while healthy e1 stays complete.
        writes_dir = root / "vaults/org/.exograph/writes"
        (next(writes_dir.glob("*/*.jsonl")).parent / "torn.jsonl").write_bytes(b'{"torn"')
        with probe.client(binary, root, case["writer"]) as writer:
            lid, csum, _ = revisions["hall-2"]
            obs = dict(
                category="supersedes",
                provenance="stated",
                date="2026-06-04",
                sources=[{"title": "Plan"}],
                text=f"Actually 30. Replaces [[Capacity#^{lid}]]",
            )
            probe.call(
                writer,
                "note_append",
                vault=vault,
                note="capacity.md",
                expected_checksum=csum,
                observations=[obs],
            )
        st, listed_gap, _ = api_get(addr, "/api/cases", alex_cred["token"])
        assert st == 200 and listed_gap["status"] == "incomplete" and listed_gap["complete"] is False
        assert "gap" in listed_gap
        e3 = listed_gap["cases"][-1]["event"]
        st, e3_body, _ = api_get(addr, "/api/cases", alex_cred["token"], {"event": e3})
        assert st == 200 and e3_body["status"] == "incomplete" and e3_body["before"]["complete"] is False
        assert "incomplete_capture" in e3_body["incomplete_reasons"]
        st, e1_still, _ = api_get(addr, "/api/cases", alex_cred["token"], {"event": e1})
        assert st == 200 and e1_still["status"] == "complete" and e1_still["before"]["complete"] is True

        # 6. Missing pin -> 503 case_unavailable for damaged pin's event while unrelated healthy case stays readable.
        head = json.loads((root / STORE / "head.json").read_bytes())
        damaged_pin = head["pins"][-1]["id"]
        (root / STORE / damaged_pin).unlink()
        st, err, _ = api_get(addr, "/api/cases", alex_cred["token"], {"event": e3})
        assert st == 503 and err["error"]["code"] == "case_unavailable"
        st, e1_ok, _ = api_get(addr, "/api/cases", alex_cred["token"], {"event": e1})
        assert st == 200 and e1_ok["status"] == "complete"

    # A read-only server sees lost evidence before physical cleanup. No fallback to current files.
    with hold_indexer_lease(root), api_server(binary, root) as addr:
        assert_serves_as_reader(addr, alex_cred["token"])
        write_policy(root, "fair", vault, 3600, ["person:alex"], reviewers=["person:alex"])
        source = root / "vaults" / vault / plan["note"]
        data = source.read_bytes()
        source.unlink()
        assert reviews(addr, alex_cred["token"], e1, 404) == "not_found"
        assert submit(addr, alex_cred["token"], second, 404) == "not_found"
        source.write_bytes(data)

    # 7. Pre-cleanup expiry: with the server stopped, end every pin one second after it was
    # recorded. `at` stays what the batch says (`recorded_at`): the reader refuses a pin whose
    # manifest line moves it. The indexer lease is held, so the server that starts is a reader
    # and nothing purges the expired pins before the lookup.
    head_path = root / STORE / "head.json"
    head_doc = json.loads(head_path.read_bytes())
    for pin in head_doc["pins"]:
        pin["expires"] = pin["at"] + 1
    head_path.write_text(json.dumps(head_doc), encoding="utf-8")
    last_expiry = max(pin["expires"] for pin in head_doc["pins"])
    while time.time() < last_expiry:
        time.sleep(0.05)
    with hold_indexer_lease(root), api_server(binary, root) as addr:
        assert_serves_as_reader(addr, alex_cred["token"])
        st, err, _ = api_get(addr, "/api/cases", alex_cred["token"], {"event": e1})
        assert st == 410 and err["error"]["code"] == "case_expired", f"{st} {err}"
        assert reviews(addr, alex_cred["token"], e1, 410) == "case_expired"
        # Still a reader, and the pins still in the manifest: the 410 came before any cleanup.
        assert_serves_as_reader(addr, alex_cred["token"])
        assert json.loads(head_path.read_bytes())["pins"] == head_doc["pins"]

    # Release lease and run maintenance to physically purge expired pins and their reviews.
    assert list((root / STORE).glob("reviews-*"))
    probe.sync(binary, root)
    assert not list((root / STORE).glob("reviews-*"))
    with api_server(binary, root) as addr:
        # Store still has the sticky gap marker from step 5, so absent e3 reports 503 case_unavailable.
        st, err, _ = api_get(addr, "/api/cases", alex_cred["token"], {"event": e3})
        assert st == 503 and err["error"]["code"] == "case_unavailable"
        # Clean gap marker -> post-cleanup fresh lookup of purged event returns 404 not_found.
        (root / STORE / "gap").unlink()
        st, err, _ = api_get(addr, "/api/cases", alex_cred["token"], {"event": e1})
        assert st == 404 and err["error"]["code"] == "not_found"

        # 8. Damaged head.json -> 503 case_unavailable (never falls back to current files).
        (root / STORE / "head.json").write_bytes(b"corrupt")
        st, err, _ = api_get(addr, "/api/cases", alex_cred["token"])
        assert st == 503 and err["error"]["code"] == "case_unavailable"


def check_team_scope_and_graph_semantics(binary, work):
    """Verify team-scoped vault revocation mid-page, cycles, duplicates, distinct kinds, and controls."""
    root = work / "team"
    root.mkdir()
    (root / "exograph.toml").write_text(
        'schema = 2\norganisation = "acme"\n'
        '[people.alex]\nteams = ["ops"]\n'
        '[people.bea]\nteams = ["ops"]\n',
        encoding="utf-8",
    )
    vault = "team/ops"
    plan = root / "vaults" / vault / "sources/plan.md"
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text("---\ntitle: Plan\n---\nOps plan.\n", encoding="utf-8")
    # Hand-written derived decision with an explicit `src:` citation to Source.
    cited = root / "vaults" / vault / "cited.md"
    cited.write_text(
        "---\ntitle: Cited\n---\n\n## Observations\n\n"
        "- [decision] Follow budget #stated src:[[Source]] (2026-06-01)\n",
        encoding="utf-8",
    )
    write_policy(root, "acme", vault, 3600, ["person:bea"])
    probe.sync(binary, root)

    revisions = {}
    rows = [
        dict(id="src-1", note="source.md", title="Source", category="fact", text="Budget is 100."),
        dict(id="a-1", note="alpha.md", title="Alpha", category="decision", text="Use [[Beta]] and [[Source]]."),
        dict(id="b-1", note="beta.md", title="Beta", category="decision", text="Coordinate with [[Alpha]]."),
        dict(id="ctrl-1", note="control.md", title="Control", category="decision", text="Keep lights on."),
    ]
    for row in rows:
        with probe.client(binary, root, "alex") as writer:
            append_with_line(writer, vault, row, revisions)
    # Add a decision that mentions Source (both exact line and whole note) and was served Source.
    with probe.client(binary, root, "alex") as writer:
        probe.call(writer, "read", vault=vault, note="source.md")
        src_lid = revisions["src-1"][0]
        obs = dict(
            category="decision",
            provenance="stated",
            date="2026-06-01",
            sources=[{"title": "Plan"}],
            text=f"Allocate per [[Source#^{src_lid}]] and [[Source]].",
        )
        res = probe.call(writer, "note_append", vault=vault, note="multi.md", title="Multi", observations=[obs])
        revisions["multi-1"] = (res["written"][0]["line_id"], res["checksum"], res["written"][0]["line"])
    # Duplicate identical lines in one note sharing the same line_id at different line numbers.
    with probe.client(binary, root, "alex") as writer:
        dup_obs = dict(
            category="decision",
            provenance="stated",
            date="2026-06-01",
            sources=[{"title": "Plan"}],
            text="Mirror [[Source]].",
        )
        res = probe.call(writer, "note_append", vault=vault, note="dup.md", title="Dup", observations=[dup_obs, dup_obs])
        assert res["written"][0]["line_id"] == res["written"][1]["line_id"]
        assert res["written"][0]["line"] != res["written"][1]["line"]
    # Supersede src-1.
    with probe.client(binary, root, "alex") as writer:
        append_with_line(
            writer,
            vault,
            dict(
                id="src-2",
                note="source.md",
                title="Source",
                category="supersedes",
                replaces="src-1",
                text="Budget is 50.",
                date="2026-06-02",
            ),
            revisions,
        )

    bea_cred = issue_credential(binary, root, "person:bea")
    with api_server(binary, root) as addr:
        st, listed, _ = api_get(addr, "/api/cases", bea_cred["token"])
        assert st == 200 and len(listed["cases"]) == 1
        event_id = listed["cases"][0]["event"]
        pages = paginate_case(addr, bea_cred["token"], event_id, limit=2)
        items = [it for _, body in pages for it in body["items"]]
        # alpha, beta, control, multi, dup(line1), dup(line2), cited = 7 eligible decisions.
        assert len(items) == 7
        by_note = {}
        for it in items:
            by_note.setdefault(it["candidate"]["revision"]["note"], []).append(it)
        # Cycle alpha <-> beta terminates cleanly; beta reaches Source in 2 hops via alpha.
        assert len(by_note["beta.md"][0]["paths"]) == 1
        assert len(by_note["beta.md"][0]["paths"][0]) == 2
        # Unlinked control stays present.
        assert by_note["control.md"][0]["paths"] == []
        # Cited keeps `src` distinct from `mentions` and `served`.
        assert len(by_note["cited.md"][0]["paths"]) == 1
        assert by_note["cited.md"][0]["paths"][0][0]["kind"] == "src"
        assert by_note["cited.md"][0]["paths"][0][0]["to"]["kind"] == "note"
        # Multi keeps mentions(line), mentions(note), and served(note) all distinct.
        multi_edges = {(p[0]["kind"], p[0]["to"]["kind"]) for p in by_note["multi.md"][0]["paths"]}
        assert multi_edges == {
            ("mentions", "line"),
            ("mentions", "note"),
            ("served", "note"),
        }, f"unexpected multi_edges={multi_edges} paths={by_note['multi.md'][0]['paths']}"
        # Duplicated origins in dup.md are preserved as two distinct occurrences with distinct handles.
        assert len(by_note["dup.md"]) == 2
        h0 = by_note["dup.md"][0]["candidate"]["revision"]
        h1 = by_note["dup.md"][1]["candidate"]["revision"]
        assert h0["line_id"] == h1["line_id"] and h0["line"] != h1["line"] and h0["handle"] != h1["handle"]

        write_policy(root, "acme", vault, 3600, ["person:bea"], reviewers=["person:bea"])
        review = dict(event=event_id, candidate=h0["handle"], verdict="retain",
                      evidence=listed["cases"][0]["correction"]["revision"]["handle"], request_id="f"*32)
        only = submit(addr, bea_cred["token"], review)
        assert only["candidate"] == h0["handle"]
        assert reviews(addr, bea_cred["token"], event_id) == [only]
        # Mid-page vault revocation: remove bea from team/ops in exograph.toml (bea still in readers!).
        p1 = api_get(addr, "/api/cases", bea_cred["token"], {"event": event_id, "limit": "1"})[1]
        (root / "exograph.toml").write_text(
            'schema = 2\norganisation = "acme"\n'
            '[people.alex]\nteams = ["ops"]\n'
            '[people.bea]\n',
            encoding="utf-8",
        )
        st, err, _ = api_get(
            addr, "/api/cases", bea_cred["token"], {"event": event_id, "limit": "1", "cursor": p1["cursor"]}
        )
        assert st == 404 and err["error"]["code"] == "not_found"

        assert reviews(addr, bea_cred["token"], event_id, 404) == "not_found"
        assert submit(addr, bea_cred["token"], review, 404) == "not_found"

    # Verify both post-cleanup cursor outcomes after sync purge:
    # 1. A long-lived cursor whose pin was purged early (retention shortened) -> 503 case_unavailable.
    # 2. A short-lived cursor whose own original expiry elapsed before sync purge -> 410 case_expired.
    (root / "exograph.toml").write_text(
        'schema = 2\norganisation = "acme"\n'
        '[people.alex]\nteams = ["ops"]\n'
        '[people.bea]\nteams = ["ops"]\n',
        encoding="utf-8",
    )
    write_policy(root, "acme", vault, 3600, ["person:bea"])
    with hold_indexer_lease(root), api_server(binary, root) as addr:
        assert_serves_as_reader(addr, bea_cred["token"])
        long_cursor = api_get(
            addr, "/api/cases", bea_cred["token"], {"event": event_id, "limit": "1"}
        )[1]["cursor"]
        # Use a generous 5s retention window while holding the indexer lease so issuing the
        # short-lived cursor never races a slow runner or background maintenance.
        write_policy(root, "acme", vault, 5, ["person:bea"])
        with probe.client(binary, root, "alex") as writer:
            lid, csum, _ = revisions["src-2"]
            obs = dict(
                category="supersedes",
                provenance="stated",
                date="2026-06-03",
                sources=[{"title": "Plan"}],
                text=f"Budget is 25. Replaces [[Source#^{lid}]]",
            )
            probe.call(
                writer,
                "note_append",
                vault=vault,
                note="source.md",
                expected_checksum=csum,
                observations=[obs],
            )
        st, listed_short, _ = api_get(addr, "/api/cases", bea_cred["token"])
        assert st == 200 and len(listed_short["cases"]) >= 1
        short_event = listed_short["cases"][-1]["event"]
        st, short_p1, _ = api_get(
            addr, "/api/cases", bea_cred["token"], {"event": short_event, "limit": "1"}
        )
        assert st == 200 and "cursor" in short_p1
        elapsed_cursor = short_p1["cursor"]
        padded = elapsed_cursor + "=" * (-len(elapsed_cursor) % 4)
        short_exp = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))["e"]
    # Wait past the exact embedded cursor expiry with the server stopped, then purge via sync.
    wait_s = short_exp - time.time() + 0.3
    if wait_s > 0:
        time.sleep(wait_s)
    probe.sync(binary, root)
    with api_server(binary, root) as addr:
        # 1. Long-lived cursor (embedded expiry still in the future) whose pin was purged -> 503.
        st, err, _ = api_get(
            addr, "/api/cases", bea_cred["token"], {"event": event_id, "limit": "1", "cursor": long_cursor}
        )
        assert st == 503 and err["error"]["code"] == "case_unavailable"
        # 2. Short-lived cursor whose own embedded expiry has elapsed -> 410 case_expired.
        st, err, _ = api_get(
            addr, "/api/cases", bea_cred["token"], {"event": short_event, "limit": "1", "cursor": elapsed_cursor}
        )
        assert st == 410 and err["error"]["code"] == "case_expired"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    args = parser.parse_args()
    binary = args.binary.resolve()
    with tempfile.TemporaryDirectory() as work:
        path = os.environ["PATH"]
        os.environ.clear()
        os.environ.update(
            HOME=work,
            PATH=path,
            TZ="UTC",
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_AUTHOR_NAME="Test",
            GIT_AUTHOR_EMAIL="test@example.test",
            GIT_COMMITTER_NAME="Test",
            GIT_COMMITTER_EMAIL="test@example.test",
        )
        check_hall_lifecycle(binary, Path(work))
        check_team_scope_and_graph_semantics(binary, Path(work))
    print("PASS hall-before-v1 case reader and explicit verdicts")


if __name__ == "__main__":
    main()
