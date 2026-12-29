#!/usr/bin/env python3
"""Check the authorized paginated case reader for hall-before-v1 against the real portable service."""

import argparse
import base64
from contextlib import contextmanager
import http.client
import json
import os
from pathlib import Path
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
    addr = None
    lines = []

    def drain():
        for line in proc.stderr:
            lines.append(line)

    try:
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            line = proc.stderr.readline()
            if not line:
                break
            lines.append(line)
            match = HTTP_ADDR.search(line)
            if match:
                addr = match.group(1)
                break
        if addr is None:
            raise RuntimeError(f"server failed to bind: {''.join(lines)}")
        reader = threading.Thread(target=drain, daemon=True)
        reader.start()
        yield addr
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def api_get(addr, path, token, params=None):
    target = path
    if params:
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


def decode_cursor(cursor):
    padded = cursor + "=" * (-len(cursor) % 4)
    return base64.urlsafe_b64decode(padded).decode("utf-8")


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
        if not body["more"]:
            assert "cursor" not in body
            break
        nxt = body["cursor"]
        assert nxt not in seen_cursors
        seen_cursors.add(nxt)
        decoded = decode_cursor(nxt)
        for hidden in ("seating", "capacity", "tickets", "lunch", "music", "bea", "alex", event_id):
            assert hidden not in decoded, f"cursor leaked {hidden!r}"
        cursor = nxt
    return pages


def write_policy(root, project, scope, retention_seconds, readers):
    payload = dict(
        project=project,
        scope=scope,
        retention_seconds=retention_seconds,
        readers=readers,
    )
    tmp = root / (POLICY + ".tmp")
    tmp.write_text(json.dumps(payload), encoding="utf-8")
    os.replace(tmp, root / POLICY)


def normalize_for_oracle(pages, revisions, case):
    """Normalize live paginated responses into the v1 envelope and check with eval/revision_cases/check.py."""
    line_aliases = {}
    note_aliases = {}
    for row in case["before"]:
        lid, checksum = revisions[row["id"]]
        line_aliases[(case["scope"], row["note"], checksum, lid)] = row["id"]
    for row in (case["correction"],):
        lid, checksum = revisions[row["id"]]
        line_aliases[(case["scope"], row["note"], checksum, lid)] = row["id"]
    note_aliases[(case["scope"], "capacity.md", revisions["hall-1"][1])] = "capacity-note-1"
    note_aliases[(case["scope"], "seating.md", revisions["seats-1"][1])] = "seating-note-1"

    def alias_rev(rev):
        if rev["kind"] == "line":
            key = (rev["vault"], rev["note"], rev["checksum"], rev["line_id"])
            assert key in line_aliases, f"unexpected line revision {key}"
            return line_aliases[key]
        if rev["kind"] == "note":
            key = (rev["vault"], rev["note"], rev["checksum"])
            assert key in note_aliases, f"unexpected note revision {key}"
            return note_aliases[key]
        raise AssertionError(f"unexpected revision kind {rev}")

    first = pages[0][1]
    event_id = first["case"]["event"]
    through = first["before"]["through"]
    commit = first["correction"]["commit"]
    assert through == 5 and commit == 6

    cursor_map = {None: None}
    norm_pages = []
    for idx, (cur_in, body) in enumerate(pages):
        assert body["version"] == 1
        assert body["status"] == "complete"
        assert body["case"]["project"] == case["project"]
        assert body["case"]["scope"] == case["scope"]
        assert body["case"]["event"] == event_id
        assert body["case"]["reader"] == f'person:{case["reader"]}'
        assert body["before"]["through"] == through
        assert body["before"]["complete"] is True
        assert alias_rev(body["before"]["prior"]) == "hall-1"
        assert body["correction"]["commit"] == commit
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

    # Supply harness-only `inspected` and offline fixture `reviews` (verdict storage belongs to #1078).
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
        inspected=[case["inspect"]],
        reviews=[
            dict(
                id="r1",
                candidate="seats-1",
                verdict="revise",
                evidence="hall-2",
                reviewer=case["reader"],
                provenance="human",
                recorded_at="2026-06-04T09:01:00Z",
            ),
            dict(
                id="r2",
                candidate="lunch-1",
                verdict="retain",
                evidence="plan-1",
                reviewer=case["reader"],
                provenance="human",
                recorded_at="2026-06-04T09:02:00Z",
            ),
        ],
    )
    oracle.check(envelope)


def check_hall_lifecycle(binary, work):
    root = work / "hall"
    case = probe.load_case()
    vault = case["scope"]
    probe.seed(root, case)
    write_policy(root, case["project"], vault, 3600, ["person:bea"])
    probe.sync(binary, root)

    revisions = {}
    for row in case["before"]:
        with probe.client(binary, root, case["writer"]) as writer:
            probe.append(writer, vault, row, revisions)
    with probe.client(binary, root, case["writer"]) as writer:
        probe.append(writer, vault, case["correction"], revisions)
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
        before_pages = paginate_case(addr, bea_cred["token"], e1, limit=1)
        assert len(before_pages) == 4
        normalize_for_oracle(before_pages, revisions, case)

        # Unauthorized callers (alex has org vault access, cora has garage access) see generic not_found.
        bea_p2_cursor = before_pages[0][1]["cursor"]
        for tok in (alex_cred["token"], cora_cred["token"]):
            for params in (None, {"event": e1}, {"event": e1, "cursor": bea_p2_cursor}, {"event": "missing"}):
                st, err, _ = api_get(addr, "/api/cases", tok, params)
                assert st == 404 and err["error"]["code"] == "not_found"
                assert err["error"]["message"] == "no revision case found"

        # Unauthenticated request rejected with 401.
        st, _, _ = api_get(addr, "/api/cases", None)
        assert st == 401

    # 2. Apply backdated later edit, delete index, rebuild, restart server, read with a fresh client.
    with probe.client(binary, root, case["writer"]) as writer:
        probe.append(writer, vault, case["later"], revisions)
    shutil.rmtree(root / "index")
    probe.sync(binary, root)
    probe.check_twin(binary, root, case)

    fresh_bea = issue_credential(binary, root, "person:bea")
    with api_server(binary, root) as addr:
        status, listed, _ = api_get(addr, "/api/cases", fresh_bea["token"])
        assert status == 200 and listed["status"] == "complete"
        assert len(listed["cases"]) == 2
        assert listed["cases"][0]["event"] == e1
        e2 = listed["cases"][1]["event"]

        after_pages = paginate_case(addr, fresh_bea["token"], e1, limit=1)
        assert len(after_pages) == len(before_pages)
        for (_, b), (_, a) in zip(before_pages, after_pages):
            assert b["before"] == a["before"]
            assert b["correction"] == a["correction"]
            assert b["items"] == a["items"]
        normalize_for_oracle(after_pages, revisions, case)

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

        # 3. Cursor replay by a DIFFERENT authorized identity (alex) is rejected.
        write_policy(root, case["project"], vault, 3600, ["person:bea", "person:alex"])
        bea_p1 = api_get(addr, "/api/cases", fresh_bea["token"], {"event": e1, "limit": "1"})[1]
        bea_cursor = bea_p1["cursor"]
        st, err, _ = api_get(addr, "/api/cases", alex_cred["token"], {"event": e1, "cursor": bea_cursor})
        assert st == 400 and err["error"]["code"] == "invalid_argument" and err["error"]["field"] == "cursor"
        # Alex starting fresh succeeds.
        alex_pages = paginate_case(addr, alex_cred["token"], e1, limit=2)
        assert sum(len(p[1]["items"]) for p in alex_pages) == 4

        # 4a. Mid-page policy revocation (remove bea from readers) -> 404 not_found.
        write_policy(root, case["project"], vault, 3600, ["person:alex"])
        st, err, _ = api_get(addr, "/api/cases", fresh_bea["token"], {"event": e1, "cursor": bea_cursor})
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
        st, err, _ = api_get(addr, "/api/cases", fresh_bea["token"], {"event": e1, "cursor": cursor_before_team})
        assert st == 410 and err["error"]["code"] == "cursor_expired"
        restarted_pages = paginate_case(addr, fresh_bea["token"], e1, limit=4)
        assert len(restarted_pages[0][1]["items"]) == 4
        cfg_path.write_text(old_cfg, encoding="utf-8")

        # 4c. Mid-page credential revocation -> 401.
        bea_p1_rev = api_get(addr, "/api/cases", fresh_bea["token"], {"event": e1, "limit": "1"})[1]
        revoke_credential(binary, root, fresh_bea["id"])
        st, _, _ = api_get(addr, "/api/cases", fresh_bea["token"], {"event": e1, "cursor": bea_p1_rev["cursor"]})
        assert st == 401

        # 5. Incomplete capture (torn log line) reported explicitly while healthy e1 stays complete.
        writes_dir = root / "vaults/org/.exograph/writes"
        (next(writes_dir.glob("*/*.jsonl")).parent / "torn.jsonl").write_bytes(b'{"torn"')
        with probe.client(binary, root, case["writer"]) as writer:
            lid, csum = revisions["hall-2"]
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

        # 7. Expiry (even before physical cleanup) -> 410 case_expired.
        write_policy(root, case["project"], vault, 1, ["person:alex"])
        time.sleep(1.1)
        st, err, _ = api_get(addr, "/api/cases", alex_cred["token"], {"event": e1})
        assert st == 410 and err["error"]["code"] == "case_expired"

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
            probe.append(writer, vault, row, revisions)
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
        revisions["multi-1"] = (res["written"][0]["line_id"], res["checksum"])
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
        probe.append(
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

        # Mid-page vault revocation: remove bea from team/ops in exograph.toml (bea still in readers!).
        p1 = api_get(addr, "/api/cases", bea_cred["token"], {"event": event_id, "limit": "1"})[1]
        (root / "exograph.toml").write_text(
            'schema = 2\norganisation = "acme"\n'
            '[people.alex]\nteams = ["ops"]\n'
            '[people.bea]\n',
            encoding="utf-8",
        )
        st, err, _ = api_get(addr, "/api/cases", bea_cred["token"], {"event": event_id, "cursor": p1["cursor"]})
        assert st == 404 and err["error"]["code"] == "not_found"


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
    print("PASS hall-before-v1 case reader")


if __name__ == "__main__":
    main()
