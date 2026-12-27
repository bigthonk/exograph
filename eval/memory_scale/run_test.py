"""Checks for the memory scale evaluation, including real two-reader smoke runs."""

import copy
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import run

BINARY = run.BINARY


class Scale(unittest.TestCase):
    def test_mix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run.seed(root, 20, 80)
            vault = root / "vaults" / run.VAULT
            self.assertEqual(len(list(vault.rglob("*.md"))), 20)
            self.assertEqual(len(list((vault / "sources").glob("*.md"))), 16)
            self.assertIn("parcel000003", (vault / run.note(3)).read_text())
            toml = (root / "exograph.toml").read_text()
            self.assertIn("[people.alice]", toml)
            self.assertIn("[people.bob]", toml)

    def test_nearest_rank(self):
        self.assertEqual(run.percentile(list(range(20, 0, -1)), 95), 19)
        self.assertEqual(run.percentile([20, 10], 50), 10)
        self.assertEqual(run.percentile([1], 95), 1)

    def test_summary_preserves_the_slowest_reader_and_largest_peak(self):
        samples = [dict(ms=ms, rss=rss, read_calls=calls, read_bytes=rbytes, index_bytes=size)
                   for ms, rss, calls, rbytes, size in [(1, 9, 11, 100, 20), (2, 7, 12, 250, 22)]]
        self.assertEqual(run.summary(samples), dict(
            n=2, p50_ms=1, p95_ms=2, peak_rss_kib=9, index_bytes=22,
            read_calls=dict(min=11, p50=11, max=12),
            read_bytes=dict(min=100, p50=100, max=250)))

    def test_summary_reports_unsupported_counters_as_null_not_zero(self):
        samples = [
            dict(ms=1.5, rss=None, read_calls=None, read_bytes=None, index_bytes=20,
                 unsupported=dict(
                     peak_rss_kib="/usr/bin/time unavailable",
                     read_calls="/proc/1/io unavailable",
                     read_bytes="/proc/1/io unavailable",
                 )),
            dict(ms=2.5, rss=100, read_calls=5, read_bytes=50, index_bytes=22),
        ]
        row = run.summary(samples)
        self.assertIsNone(row["peak_rss_kib"])
        self.assertIsNone(row["read_calls"])
        self.assertIsNone(row["read_bytes"])
        self.assertEqual(row["unsupported_counters"], dict(
            peak_rss_kib="/usr/bin/time unavailable",
            read_calls="/proc/1/io unavailable",
            read_bytes="/proc/1/io unavailable",
        ))
        self.assertEqual(row["p50_ms"], 1.5)
        self.assertEqual(row["p95_ms"], 2.5)

    def test_missing_counter_fails_when_required_and_reports_null_when_allowed(self):
        class FakeClient:
            def __init__(self):
                self.proc = type("Proc", (), {"pid": os.getpid(), "kill": lambda self: None})()

            def call(self, tool, args):
                return True, {"ok": True}, 0.005

        client = FakeClient()
        missing_bytes = (dict(read_calls=10, read_bytes=None),
                         dict(read_bytes="rchar missing from /proc/test/io"))
        with patch.object(run, "probe_proc_io", return_value=missing_bytes), \
             patch.object(run, "probe_proc_hwm", return_value=(4096, None)):
            with self.assertRaisesRegex(ValueError, "missing counter read_bytes"):
                run.call(BINARY, Path("."), client, "search", {}, require_counters=True)
            _, sample = run.call(BINARY, Path("."), client, "search", {}, require_counters=False)
            self.assertEqual(sample["read_calls"], 0)
            self.assertIsNone(sample["read_bytes"])
            self.assertEqual(sample["rss"], 4096)
            self.assertEqual(sample["unsupported"], dict(read_bytes="rchar missing from /proc/test/io"))

        with patch.object(run, "probe_proc_io", return_value=(dict(read_calls=10, read_bytes=20), {})), \
             patch.object(run, "probe_proc_hwm", return_value=(None, "VmHWM missing")):
            with self.assertRaisesRegex(ValueError, "missing counter peak_rss_kib"):
                run.call(BINARY, Path("."), client, "search", {}, require_counters=True)
            _, sample = run.call(BINARY, Path("."), client, "search", {}, require_counters=False)
            self.assertIsNone(sample["rss"])
            self.assertEqual(sample["unsupported"], dict(peak_rss_kib="VmHWM missing"))

        with patch.object(run, "probe_gnu_time", return_value=(False, "/usr/bin/time unavailable")):
            with self.assertRaisesRegex(ValueError, "missing counter peak_rss_kib"):
                run.one_shot([sys.executable, "-c", "print('{}')"], require_counters=True)
            body, sample = run.one_shot([sys.executable, "-c", "print('{}')"], require_counters=False)
            self.assertEqual(body, {})
            self.assertIsNone(sample["rss"])
            self.assertIsNone(sample["read_calls"])
            self.assertIsNone(sample["read_bytes"])
            self.assertEqual(sample["unsupported"]["peak_rss_kib"], "/usr/bin/time unavailable")

    def test_incompatible_time_executable_triggers_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_time = Path(tmp) / "bsd-time"
            fake_time.write_text("#!/bin/sh\necho 'usage: time [-l] command' >&2\nexit 1\n")
            fake_time.chmod(fake_time.stat().st_mode | stat.S_IXUSR)
            run._probe_gnu_time_executable.cache_clear()
            try:
                with patch.object(run, "GNU_TIME", fake_time):
                    ok, reason = run.probe_gnu_time()
                    self.assertFalse(ok)
                    self.assertIn("GNU -f %M", reason)
                    with self.assertRaisesRegex(ValueError, "missing counter peak_rss_kib"):
                        run.one_shot([sys.executable, "-c", "print('{}')"], require_counters=True)
                    body, sample = run.one_shot(
                        [sys.executable, "-c", "print('{\"ok\": true}')"],
                        require_counters=False,
                    )
                    self.assertEqual(body, {"ok": True})
                    self.assertIsNone(sample["rss"])
                    self.assertIsNone(sample["read_calls"])
                    self.assertIsNone(sample["read_bytes"])
                    self.assertIn("GNU -f %M", sample["unsupported"]["peak_rss_kib"])
            finally:
                run._probe_gnu_time_executable.cache_clear()

    def test_missing_counter_fails_during_measure(self):
        missing = (dict(read_calls=None, read_bytes=None),
                   dict(read_calls="syscr missing", read_bytes="rchar missing"))
        with patch.object(run, "probe_proc_io", return_value=missing):
            with self.assertRaisesRegex(ValueError, "missing counter"):
                run.measure(BINARY.resolve(), 20, 20, 1, start="immediate", require_counters=True)
            case = run.measure(BINARY.resolve(), 20, 20, 1, start="immediate", require_counters=False)
            for phase in ("first", "repeat", "append", "changed", "repeat_changed"):
                row = case["persistent"][phase]
                self.assertIsNone(row["read_calls"])
                self.assertIsNone(row["read_bytes"])
                self.assertEqual(row["unsupported_counters"]["read_calls"], "syscr missing")
                self.assertEqual(row["unsupported_counters"]["read_bytes"], "rchar missing")
                self.assertGreater(row["peak_rss_kib"], 0)

    def test_stale_search_fails(self):
        loc = dict(vault=run.VAULT, note=run.note(0), checksum="old")
        hit = dict(loc=loc, text=["receipt000000"], scope="notes")
        with self.assertRaisesRegex(ValueError, "checksum"):
            run.check_hit(dict(hits=[hit], more=False, vaults=list(run.ALICE_VAULTS)),
                          run.note(0), "receipt000000", b"new", "Dispatch 0", "m2")

    def test_hit_needs_exact_evidence_and_a_complete_match(self):
        data = b"receipt000000 issued\n"
        loc = dict(vault=run.VAULT, note=run.note(0), checksum=run.checksum(data),
                   lines=[1, 1], line_id="e308cc51ae42")
        source = dict(target="Dispatch 0", at="m2", resolved=True)
        hit = dict(loc=loc, text=data.decode().splitlines(), scope="notes",
                   line=dict(loc=loc, sources=[source], category="fact", provenance="stated",
                             date="2026-12-01", author=dict(actor="person:alice"),
                             pointers=[], anchors=[]))
        body = dict(hits=[hit], more=False, vaults=list(run.ALICE_VAULTS))
        args = run.note(0), "receipt000000", data, "Dispatch 0", "m2"
        run.check_hit(body, *args)
        with self.assertRaisesRegex(ValueError, "unexpected supersession"):
            run.check_hit(dict(body, hits=[dict(hit, superseded_by=[loc])]), *args)
        with self.assertRaisesRegex(ValueError, "unexpected pointers or anchors"):
            bad_line = dict(hit["line"], pointers=[{"type": "supersedes"}])
            run.check_hit(dict(body, hits=[dict(hit, line=bad_line)]), *args)
        with self.assertRaisesRegex(ValueError, "unexpected search vault reach"):
            run.check_hit(dict(body, vaults=["org", "person/alice", "person/bob", run.VAULT]), *args)
        for incomplete in (dict(match="partial"), dict(partial=[{"repo": "r"}]),
                           dict(cut=True), dict(hits=[dict(hit, cut=True)]),
                           dict(unindexed={"notes": True}), dict(skipped=[{"scope": "notes"}])):
            with self.assertRaisesRegex(ValueError, "incomplete search"):
                run.check_hit(dict(body, **incomplete), *args)
        hit["line"]["loc"] = dict(loc, checksum="old")
        with self.assertRaisesRegex(ValueError, "conflicting locations"):
            run.check_hit(body, *args)
        hit["line"]["loc"] = loc
        for wrong in (dict(source, at="m1"), dict(source, target="Dispatch 1")):
            hit["line"]["sources"] = [wrong]
            with self.assertRaisesRegex(ValueError, "evidence"):
                run.check_hit(body, *args)

    def test_negative_search_rejects_incomplete_responses(self):
        good = dict(hits=[], more=False, vaults=list(run.BOB_VAULTS))
        run.check_negative_search(good, "receipt000000", run.VAULT, expected_vaults=run.BOB_VAULTS)
        for incomplete in (
            dict(match="partial"),
            dict(partial=[{"repo": "r"}]),
            dict(more=True),
            dict(cut=True),
            dict(unindexed={"notes": True}),
            dict(skipped=[{"scope": "notes"}]),
        ):
            with self.assertRaisesRegex(ValueError, "incomplete search"):
                run.check_negative_search(dict(good, **incomplete), "receipt000000", run.VAULT,
                                          expected_vaults=run.BOB_VAULTS)
        with self.assertRaisesRegex(ValueError, "leaked"):
            run.check_negative_search(dict(good, vaults=["org", run.VAULT]),
                                      "receipt000000", run.VAULT, expected_vaults=run.BOB_VAULTS)
        with self.assertRaisesRegex(ValueError, "unexpected vault reach"):
            run.check_negative_search(dict(good, vaults=[]),
                                      "receipt000000", run.VAULT, expected_vaults=run.BOB_VAULTS)
        with self.assertRaisesRegex(ValueError, "unexpected vault reach"):
            run.check_negative_search(dict(good, vaults=["org", "person/alice", "person/bob"]),
                                      "receipt000000", run.VAULT, expected_vaults=run.BOB_VAULTS)

    def test_outsider_error_rejects_leaked_protected_content(self):
        path = run.note(0)
        args = dict(vault=run.VAULT, note=path, verbosity="detailed")
        clean = dict(error=dict(code="not_found", message=f"no note {path}"))
        control = dict(error=dict(code="not_found", message=f"no note {run.CONTROL_MISSING_NOTE}"))
        run.check_outsider_error("read", args, clean, control_body=control, path=path,
                                 forbidden_substrings=("receipt000000", "parcel000000", "issued"))
        leaked = dict(error=dict(code="refused",
                                 message="Access denied. Note contains receipt000000 issued."))
        with self.assertRaisesRegex(ValueError, "leaked protected content"):
            run.check_outsider_error("read", args, leaked, control_body=control, path=path,
                                     forbidden_substrings=("receipt000000", "parcel000000", "issued"))
        # Metadata disclosure without either search token must also fail against the control.
        leaked_meta = dict(error=dict(code="not_found",
                                      message="Access denied. Title: Parcel 0. Author: alice."))
        with self.assertRaisesRegex(ValueError, "differed from missing-note control"):
            run.check_outsider_error("read", args, leaked_meta, control_body=control, path=path)
        # Identical real and control error messages that both disclose protected source text must fail.
        leaked_both = dict(error=dict(code="refused",
                                      message="Access denied. Last source message: The shift ended."))
        with self.assertRaisesRegex(ValueError, "leaked protected content"):
            run.check_outsider_error("read", args, leaked_both, control_body=leaked_both,
                                     path=path, forbidden_substrings=("The shift ended",))

    def test_original_observation_cannot_inherit_the_new_write(self):
        data = b"parcel000000 arrived\n"
        loc = dict(vault=run.VAULT, note=run.note(0), checksum=run.checksum(data),
                   lines=[1, 1], line_id="f82c04fb00e7")
        line = dict(loc=loc, category="fact", provenance="stated", author=dict(actor="person:alice"),
                    date="2026-12-01", written="2026-12-01",
                    sources=[dict(target="Dispatch 0", at="m1", resolved=True)])
        hit = dict(loc=loc, text=data.decode().splitlines(), scope="notes", line=line)
        body = dict(hits=[hit], more=False, vaults=list(run.ALICE_VAULTS))
        args = run.note(0), "parcel000000", data, "Dispatch 0", "m1"
        run.check_hit(body, *args)
        original_id = loc.pop("line_id")
        with self.assertRaisesRegex(ValueError, "line ID"):
            run.check_hit(body, *args)
        loc["line_id"] = "e308cc51ae42"  # The receipt's ID.
        with self.assertRaisesRegex(ValueError, "line ID"):
            run.check_hit(body, *args)
        loc["line_id"] = original_id
        for field, value in (("provenance", "inferred"), ("category", "decision"),
                             ("date", "2026-12-02"), ("write_id", "123456789abc.1")):
            hit["line"] = dict(line, **{field: value})
            with self.assertRaisesRegex(ValueError, "metadata|attribution"):
                run.check_hit(body, *args)

    def test_links_and_read_fail_on_stale_checksum_or_missing_reference(self):
        note_bytes = b"line1\nline2\n"
        src_bytes = b"source\n"
        note_sum = run.checksum(note_bytes)
        src_sum = run.checksum(src_bytes)

        def make_edge(lid, lines_span, text, kind="human", fsum=note_sum, tsum=src_sum):
            return {
                "kind": "relation",
                "name": "src",
                "depth": 1,
                "by": {"actor": "person:alice", "kind": kind},
                "text": text,
                "from": {
                    "vault": run.VAULT, "note": run.note(0), "checksum": fsum,
                    "lines": list(lines_span), "line_id": lid,
                },
                "to": {"vault": run.VAULT, "note": run.source_note(0), "checksum": tsum},
            }

        expected_hits = [
            {
                "loc": {"vault": run.VAULT, "note": run.note(0), "checksum": note_sum,
                        "lines": [10, 10], "line_id": "aaaaaaaaaaaa"},
                "by": {"actor": "person:alice", "kind": "unknown"},
                "text": ["line1"],
            },
            {
                "loc": {"vault": run.VAULT, "note": run.note(0), "checksum": note_sum,
                        "lines": [11, 11], "line_id": "bbbbbbbbbbbb"},
                "by": {"actor": "person:alice", "kind": "human"},
                "text": ["line2"],
            },
        ]
        good_links = {
            "more": False,
            "vaults": list(run.ALICE_VAULTS),
            "edges": [
                make_edge("aaaaaaaaaaaa", [10, 10], "line1", kind="unknown"),
                make_edge("bbbbbbbbbbbb", [11, 11], "line2", kind="human"),
            ],
        }
        run.check_links(good_links, run.note(0), note_bytes, run.source_note(0), src_bytes,
                        ["aaaaaaaaaaaa", "bbbbbbbbbbbb"], expected_hits=expected_hits)
        with self.assertRaisesRegex(ValueError, "reference source location disagreed"):
            bad_lines = copy.deepcopy(good_links)
            bad_lines["edges"][1]["from"]["lines"] = [10, 10]
            run.check_links(bad_lines, run.note(0), note_bytes, run.source_note(0), src_bytes,
                            ["aaaaaaaaaaaa", "bbbbbbbbbbbb"], expected_hits=expected_hits)
        with self.assertRaisesRegex(ValueError, "unexpected links vault reach"):
            run.check_links(dict(good_links, vaults=["org", "person/alice", "person/bob", run.VAULT]),
                            run.note(0), note_bytes, run.source_note(0), src_bytes,
                            ["aaaaaaaaaaaa", "bbbbbbbbbbbb"])
        with self.assertRaisesRegex(ValueError, "expected 2 outgoing references"):
            run.check_links(dict(good_links, edges=[make_edge("aaaaaaaaaaaa", [10, 10], "line1", kind="unknown")]),
                            run.note(0), note_bytes, run.source_note(0), src_bytes,
                            ["aaaaaaaaaaaa", "bbbbbbbbbbbb"])
        with self.assertRaisesRegex(ValueError, "source location or checksum"):
            run.check_links(dict(good_links, edges=[
                make_edge("aaaaaaaaaaaa", [10, 10], "line1", kind="unknown", fsum="sha256:" + "0" * 64),
                make_edge("bbbbbbbbbbbb", [11, 11], "line2", kind="human"),
            ]),
                            run.note(0), note_bytes, run.source_note(0), src_bytes,
                            ["aaaaaaaaaaaa", "bbbbbbbbbbbb"])
        with self.assertRaisesRegex(ValueError, "incomplete links"):
            run.check_links(dict(good_links, more=True),
                            run.note(0), note_bytes, run.source_note(0), src_bytes,
                            ["aaaaaaaaaaaa", "bbbbbbbbbbbb"])

        expected_obs = [
            {
                "loc": {"vault": run.VAULT, "note": run.note(0), "checksum": note_sum, "line_id": "aaaaaaaaaaaa"},
                "sources": [{"target": "Dispatch 0", "at": "m1", "resolved": True}],
            },
            {
                "loc": {"vault": run.VAULT, "note": run.note(0), "checksum": note_sum, "line_id": "bbbbbbbbbbbb"},
                "sources": [{"target": "Dispatch 0", "at": "m2", "resolved": True}],
            },
        ]
        good_read = {
            "truncated": False,
            "vaults": [run.VAULT],
            "loc": {"vault": run.VAULT, "note": run.note(0), "checksum": note_sum},
            "text": note_bytes.decode(),
            "lines": copy.deepcopy(expected_obs),
        }
        run.check_read(good_read, run.note(0), note_bytes, ["aaaaaaaaaaaa", "bbbbbbbbbbbb"],
                       expected_lines=expected_obs)
        with self.assertRaisesRegex(ValueError, "unexpected read vault reach"):
            run.check_read(dict(good_read, vaults=["person/bob", run.VAULT]),
                           run.note(0), note_bytes, ["aaaaaaaaaaaa", "bbbbbbbbbbbb"],
                           expected_lines=expected_obs)
        with self.assertRaisesRegex(ValueError, "disagree with verified search observations"):
            wrong_meta = copy.deepcopy(good_read)
            wrong_meta["lines"][1]["sources"][0]["at"] = "m1"
            run.check_read(wrong_meta, run.note(0), note_bytes, ["aaaaaaaaaaaa", "bbbbbbbbbbbb"],
                           expected_lines=expected_obs)
        with self.assertRaisesRegex(ValueError, "wrong read location or checksum"):
            bad = copy.deepcopy(good_read)
            bad["loc"]["checksum"] = "sha256:" + "0" * 64
            run.check_read(bad, run.note(0), note_bytes, ["aaaaaaaaaaaa", "bbbbbbbbbbbb"])
        with self.assertRaisesRegex(ValueError, "incomplete read"):
            run.check_read(dict(good_read, truncated=True), run.note(0), note_bytes,
                           ["aaaaaaaaaaaa", "bbbbbbbbbbbb"])

    def test_status_distinguishes_missing_data_and_checks_exact_vault_reach(self):
        good = {
            "server": {
                "role": "reader",
                "principal": "example",
                "agent": "alice",
                "chain": ["person:alice"],
                "vaults": list(run.ALICE_VAULTS),
                "write_vaults": ["person/alice", "org", run.VAULT],
            },
            "author": {"actor": "person:alice", "chain": ["person:alice"]},
            "vault": {
                "notes": 20, "lines": 17, "defects": 0, "rejected_authors": 0,
                "skipped": {"oversize": 0, "unreadable": 0},
            },
        }
        run.check_status(good, 20, 17)
        for field in ("unreadable", "oversize"):
            bad = copy.deepcopy(good)
            bad["vault"]["skipped"][field] = 1
            with self.assertRaisesRegex(ValueError, "missing/skipped data"):
                run.check_status(bad, 20, 17)
        bad_role = copy.deepcopy(good)
        bad_role["server"]["role"] = "indexer"
        with self.assertRaisesRegex(ValueError, "unexpected server role"):
            run.check_status(bad_role, 20, 17)
        wrong_caller = copy.deepcopy(good)
        wrong_caller["server"]["chain"] = ["person:bob"]
        wrong_caller["server"]["principal"] = "bob"
        with self.assertRaisesRegex(ValueError, "unexpected caller identity"):
            run.check_status(wrong_caller, 20, 17)
        extra_vault = copy.deepcopy(good)
        extra_vault["server"]["vaults"].append("person/bob")
        with self.assertRaisesRegex(ValueError, "unexpected vault reach"):
            run.check_status(extra_vault, 20, 17)

    def test_writer_cannot_confirm_its_own_wrong_line(self):
        line = ("- [fact] receipt000000 issued #stated (by:alice@12345678 2026-12-01) "
                "src:[[Dispatch 0]] @m2 (2026-12-01)")
        before = b"Original\n"

        def check(text, number, actor="person:alice", extra=None):
            after = before + text.encode() + b"\n"
            body = dict(
                vault=run.VAULT,
                note=run.note(0),
                text=[text],
                write_id="123456789abc.1",
                author=dict(
                    id="12345678",
                    kind="human",
                    actor=actor,
                    chain=[actor],
                    owners={},
                    identity_trust="local",
                    origin="record",
                ),
                checksum=run.checksum(after),
                written=[dict(line=number, line_id="e308cc51ae42")],
            )
            if extra:
                body.update(extra)
            append_args = dict(vault=run.VAULT, note=run.note(0), verbosity="detailed")
            run.check_append(body, run.note(0), before, after, "receipt000000", "Dispatch 0",
                             {"2026-12-01", "2026-12-02"}, args=append_args)

        check(line, 2)
        check(line.replace("2026-12-01", "2026-12-02", 1), 2)
        check(line, 2, extra=dict(served=dict(code=[], commits=[], notes=[], tools={})))
        with self.assertRaisesRegex(ValueError, "cut append response"):
            check(line, 2, extra=dict(cut=True))
        with self.assertRaisesRegex(ValueError, "invalid note_append response"):
            check(line, 2, extra=dict(unexpected=True))
        with self.assertRaisesRegex(ValueError, "unexpected prior reads in served"):
            check(line, 2, extra=dict(served=dict(
                code=[],
                commits=[],
                notes=[dict(vault="person/bob", path="notes/private.md",
                            checksum="sha256:" + "0" * 64)],
                tools=dict(read=1),
            )))
        with self.assertRaisesRegex(ValueError, "unexpected unresolved"):
            check(line, 2, extra=dict(unresolved=[dict(
                line=2, type="supersedes", elsewhere=[dict(vault="person/bob", note="notes/private.md")]
            )]))
        with self.assertRaisesRegex(ValueError, "inactive writer"):
            run.check_append({}, run.note(0), before, before, "receipt000000", "Dispatch 0",
                             {"2026-12-01"})
        with self.assertRaisesRegex(ValueError, "wrong append author"):
            check(line, 2, "person:bob")
        for wrong, number in [(line, 1), (line.replace("issued", "cancelled"), 2),
                              (line.replace("12345678", "deadbeef"), 2),
                              (line.replace("2026-12-01", "1970-01-01", 1), 2),
                              (line.replace("Dispatch 0", "Dispatch 1"), 2),
                              (line.replace("m2", "m1"), 2)]:
            with self.assertRaisesRegex(ValueError, "wrong append"):
                check(wrong, number)

    def test_inactive_writer_fails(self):
        real_call = run.call

        def noop_append(binary, root, client, tool, args, **kwargs):
            if tool == "note_append":
                return dict(
                    vault=args["vault"],
                    note=args["note"],
                    checksum=args["expected_checksum"],
                    write_id="123456789abc.1",
                    author=dict(actor="person:alice", id="12345678"),
                    written=[dict(line=11, line_id="aaaaaaaaaaaa")],
                    text=[],
                ), dict(ms=1.0, rss=4096, read_calls=1, read_bytes=1)
            return real_call(binary, root, client, tool, args, **kwargs)

        with patch.object(run, "call", noop_append), \
             self.assertRaisesRegex(ValueError, "inactive writer"):
            run.measure(BINARY.resolve(), 20, 20, 1, start="immediate")

    def test_stale_reader_fails_on_search_links_read_or_status_mismatch(self):
        real_search = run.search
        real_links = run.links
        real_read = run.read_note
        real_status = run.status

        # 1) One reader returns stale search hits after append.
        seen_changed = 0

        def stale_search(binary, root, client, token, **kwargs):
            nonlocal seen_changed
            body, sample = real_search(binary, root, client, token, **kwargs)
            if token.startswith("receipt") and client is not None:
                seen_changed += 1
                if seen_changed == 2:
                    stale = copy.deepcopy(body)
                    stale["hits"][0]["loc"]["checksum"] = "sha256:" + "0" * 64
                    return stale, sample
            return body, sample

        with patch.object(run, "search", stale_search), \
             self.assertRaisesRegex(ValueError, "checksum"):
            run.measure(BINARY.resolve(), 20, 20, 1, start="immediate")

        # 2) One reader returns stale links (missing the appended reference).
        seen_links = 0

        def stale_links(binary, root, client, path, **kwargs):
            nonlocal seen_links
            body, sample = real_links(binary, root, client, path, **kwargs)
            if client is not None:
                seen_links += 1
                if seen_links == 2:
                    stale = copy.deepcopy(body)
                    stale["edges"] = stale["edges"][:1]
                    return stale, sample
            return body, sample

        with patch.object(run, "links", stale_links), \
             self.assertRaisesRegex(ValueError, "expected 2 outgoing references"):
            run.measure(BINARY.resolve(), 20, 20, 1, start="immediate")

        # 3) Both readers agree with each other on links, but disagree with clean rebuild.
        def altered_rebuild_links(binary, root, client, path, **kwargs):
            body, sample = real_links(binary, root, client, path, **kwargs)
            if client is None:
                changed = copy.deepcopy(body)
                changed["edges"][1]["text"] = changed["edges"][1]["text"] + " "
                return changed, sample
            return body, sample

        with patch.object(run, "links", altered_rebuild_links), \
             self.assertRaisesRegex(ValueError, "disagreed with clean rebuild on references"):
            run.measure(BINARY.resolve(), 20, 20, 1, start="immediate")

        # 4) Both readers agree with each other on read, but disagree with clean rebuild.
        def altered_rebuild_read(binary, root, client, path, **kwargs):
            body, sample = real_read(binary, root, client, path, **kwargs)
            if client is None:
                changed = copy.deepcopy(body)
                changed["loc"]["checksum"] = "sha256:" + "0" * 64
                return changed, sample
            return body, sample

        with patch.object(run, "read_note", altered_rebuild_read), \
             self.assertRaisesRegex(ValueError, "disagreed with clean rebuild on note read/checksum"):
            run.measure(BINARY.resolve(), 20, 20, 1, start="immediate")

        # 5) Both readers agree on status, but disagree with clean rebuild on status.
        def altered_rebuild_status(binary, root, client, **kwargs):
            body, sample = real_status(binary, root, client, **kwargs)
            if client is None and kwargs.get("caller", run.CALLER) == run.CALLER:
                changed = copy.deepcopy(body)
                changed["server"]["version"] = "0.0.0-mismatch"
                return changed, sample
            return body, sample

        with patch.object(run, "status", altered_rebuild_status), \
             self.assertRaisesRegex(ValueError, "disagreed with clean rebuild on status"):
            run.measure(BINARY.resolve(), 20, 20, 1, start="immediate")

        # 6) Valid-shaped rebuild-only search discrepancy for both original and appended tokens.
        for prefix, pattern in (("parcel", "disagreed with clean rebuild for parcel"),
                                ("receipt", "disagreed with clean rebuild for receipt")):
            def altered_rebuild_search(binary, root, client, token, _prefix=prefix, **kwargs):
                body, sample = real_search(binary, root, client, token, **kwargs)
                if client is None and token.startswith(_prefix):
                    changed = copy.deepcopy(body)
                    changed["hits"][0]["score"] = changed["hits"][0]["score"] + 0.5
                    return changed, sample
                return body, sample

            with self.subTest(rebuild_search=prefix), \
                 patch.object(run, "search", altered_rebuild_search), \
                 self.assertRaisesRegex(ValueError, pattern):
                run.measure(BINARY.resolve(), 20, 20, 1, start="immediate")

        # 7) Consistent-across-rebuild unauthorized vault reach in search, links, or read must fail,
        # and consistent-across-rebuild structured read metadata mismatch must fail.
        def extra_vault_search(binary, root, client, token, **kwargs):
            body, sample = real_search(binary, root, client, token, **kwargs)
            if kwargs.get("caller", run.CALLER) == run.CALLER:
                body = copy.deepcopy(body)
                body["vaults"] = ["org", "person/alice", "person/bob", run.VAULT]
            return body, sample

        with patch.object(run, "search", extra_vault_search), \
             self.assertRaisesRegex(ValueError, "unexpected search vault reach"):
            run.measure(BINARY.resolve(), 20, 20, 1, start="immediate")

        def extra_vault_links(binary, root, client, path, **kwargs):
            body, sample = real_links(binary, root, client, path, **kwargs)
            body = copy.deepcopy(body)
            body["vaults"] = ["org", "person/alice", "person/bob", run.VAULT]
            return body, sample

        with patch.object(run, "links", extra_vault_links), \
             self.assertRaisesRegex(ValueError, "unexpected links vault reach"):
            run.measure(BINARY.resolve(), 20, 20, 1, start="immediate")

        def extra_vault_read(binary, root, client, path, **kwargs):
            body, sample = real_read(binary, root, client, path, **kwargs)
            body = copy.deepcopy(body)
            body["vaults"] = ["person/bob", run.VAULT]
            return body, sample

        with patch.object(run, "read_note", extra_vault_read), \
             self.assertRaisesRegex(ValueError, "unexpected read vault reach"):
            run.measure(BINARY.resolve(), 20, 20, 1, start="immediate")

        def wrong_read_source_at(binary, root, client, path, **kwargs):
            body, sample = real_read(binary, root, client, path, **kwargs)
            body = copy.deepcopy(body)
            body["lines"][1]["sources"][0]["at"] = "m1"
            return body, sample

        with patch.object(run, "read_note", wrong_read_source_at), \
             self.assertRaisesRegex(ValueError, "disagree with verified search observations"):
            run.measure(BINARY.resolve(), 20, 20, 1, start="immediate")

        # 8) Consistent-across-rebuild fabricated supersession on original search hit must fail.
        def fabricated_supersession(binary, root, client, token, **kwargs):
            body, sample = real_search(binary, root, client, token, **kwargs)
            if kwargs.get("caller", run.CALLER) == run.CALLER and token.startswith("parcel"):
                body = copy.deepcopy(body)
                body["hits"][0]["superseded_by"] = [copy.deepcopy(body["hits"][0]["loc"])]
            return body, sample

        with patch.object(run, "search", fabricated_supersession), \
             self.assertRaisesRegex(ValueError, "unexpected supersession"):
            run.measure(BINARY.resolve(), 20, 20, 1, start="immediate")

        # 9) Bob seeing an existing indexed observation (parcel*) while receipt* stays hidden must fail.
        def bob_sees_parcel(binary, root, client, token, **kwargs):
            body, sample = real_search(binary, root, client, token, **kwargs)
            if kwargs.get("caller") == run.OUTSIDER and token.startswith("parcel"):
                body = copy.deepcopy(body)
                body["hits"] = [{"fake": True}]
            return body, sample

        with patch.object(run, "search", bob_sees_parcel), \
             self.assertRaisesRegex(ValueError, "negative search leaked"):
            run.measure(BINARY.resolve(), 20, 20, 1, start="immediate")

    def test_fallback_after_damaged_initial_index_or_rebuild_fails(self):
        real_sync = run.sync

        def damage(binary, root, count, lines, **kwargs):
            sample = real_sync(binary, root, count, lines, **kwargs)
            if lines == damage_at:
                (root / "index/rattle-v1/vault/index").write_bytes(b"truncated")
            return sample

        for damage_at in (16, 17):
            with self.subTest(lines=damage_at), patch.object(run, "sync", damage):
                with self.assertRaisesRegex(ValueError, "stored index changed"):
                    run.measure(BINARY.resolve(), 20, 20, 1, start="immediate")

    def test_phase_index_bytes_reflects_actual_index_growth_and_sync_boundaries(self):
        real_call = run.call
        real_sync = run.sync
        extra = 4096

        def grow_index(binary, root, client, tool, args, **kwargs):
            result = real_call(binary, root, client, tool, args, **kwargs)
            if tool == "note_append":
                (root / "index/rattle-v1/extra-growth").write_bytes(b"x" * extra)
            return result

        with patch.object(run, "call", grow_index):
            case = run.measure(BINARY.resolve(), 20, 20, 1, start="immediate")
        self.assertGreaterEqual(
            case["persistent"]["append"]["index_bytes"] - case["persistent"]["repeat"]["index_bytes"],
            extra,
        )

        # Initial sync deleting vault/index (leaving stamp intact) must fail before trial() is entered.
        sync_calls = 0

        def missing_initial_vault_index(binary, root, count, lines, **kwargs):
            nonlocal sync_calls
            sync_calls += 1
            sample = real_sync(binary, root, count, lines, **kwargs)
            if sync_calls == 1:
                (root / "index/rattle-v1/vault/index").unlink()
            return sample

        with patch.object(run, "sync", missing_initial_vault_index), \
             patch.object(run, "trial") as mock_trial, \
             self.assertRaisesRegex(ValueError, "missing or empty stored vault index artifact"):
            run.measure(BINARY.resolve(), 20, 20, 1, start="immediate")
        mock_trial.assert_not_called()

        # Rebuild sync deleting vault/index (leaving stamp intact) must also fail.
        sync_calls_rebuild = 0

        def missing_rebuild_vault_index(binary, root, count, lines, **kwargs):
            nonlocal sync_calls_rebuild
            sync_calls_rebuild += 1
            sample = real_sync(binary, root, count, lines, **kwargs)
            if sync_calls_rebuild == 2:
                (root / "index/rattle-v1/vault/index").unlink()
            return sample

        with patch.object(run, "sync", missing_rebuild_vault_index), \
             self.assertRaisesRegex(ValueError, "missing or empty stored vault index artifact"):
            run.measure(BINARY.resolve(), 20, 20, 1, start="immediate")

        # Initial sync corrupting the target note before trial must fail.
        def corrupt_target_in_initial_sync(binary, root, count, lines, **kwargs):
            sample = real_sync(binary, root, count, lines, **kwargs)
            target = root / "vaults" / run.VAULT / run.note(0)
            target.write_text(target.read_text().replace("arrived", "delayed"))
            return sample

        with patch.object(run, "sync", corrupt_target_in_initial_sync), \
             self.assertRaisesRegex(ValueError, "did not match deterministic seeded bytes"):
            run.measure(BINARY.resolve(), 20, 20, 1, start="immediate")

        # Post-rebuild verification calls writing extra files under index/ must not pollute
        # the rebuild phase's index_bytes measurement.
        extra_post = 8192

        def grow_after_rebuild_search(binary, root, client, tool, args, **kwargs):
            result = real_call(binary, root, client, tool, args, **kwargs)
            if client is None and tool == "search" and args.get("query", "").startswith("receipt"):
                (root / "index/post-rebuild-extra").write_bytes(b"z" * extra_post)
            return result

        with patch.object(run, "call", grow_after_rebuild_search):
            case_post = run.measure(BINARY.resolve(), 20, 20, 1, start="immediate")
        # Rebuild index size should stay near the initial index (~10-12 KiB), not +8 KiB larger.
        self.assertLess(
            case_post["persistent"]["rebuild"]["index_bytes"] - case_post["persistent"]["first"]["index_bytes"],
            extra_post,
        )

    def test_collateral_edit_fails_and_no_private_stamp_is_parsed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run.seed(root, 20, 20)
            # No index/ directory exists at all; other_notes must not touch private stamp files.
            self.assertFalse((root / "index").exists())
            before = run.other_notes(root, run.note(0), 20)
            self.assertEqual(len(before), 19)
            run.check_other_notes_bytes(root, run.note(0), 20, 4)

        real_call = run.call

        def edit(binary, root, client, tool, args, **kwargs):
            result = real_call(binary, root, client, tool, args, **kwargs)
            if tool == "note_append":
                other = root / "vaults" / run.VAULT / run.note(15)
                other.write_text(other.read_text().replace("arrived", "cancelled"))
            return result

        with patch.object(run, "call", edit), self.assertRaisesRegex(ValueError, "another note"):
            run.measure(BINARY.resolve(), 20, 20, 1, start="immediate")

        # Same-tick, same-length collateral edit ("arrived" -> "delayed") where metadata is
        # mocked as unchanged must still be caught by deterministic content verification.
        def same_len_edit(binary, root, client, tool, args, **kwargs):
            result = real_call(binary, root, client, tool, args, **kwargs)
            if tool == "note_append":
                other = root / "vaults" / run.VAULT / run.note(15)
                other.write_text(other.read_text().replace("arrived", "delayed"))
            return result

        with patch.object(run, "call", same_len_edit), \
             patch.object(run, "other_notes", return_value={}), \
             self.assertRaisesRegex(ValueError, "another note changed content"):
            run.measure(BINARY.resolve(), 20, 20, 1, start="immediate")

    def test_access_boundaries_isolate_private_vault_and_outsider(self):
        with run.isolated_home(), tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run.seed(root, 20, 20)
            run.sync(BINARY.resolve(), root, 20, 16)
            run.check_access_boundary(BINARY.resolve(), root, run.note(0), "parcel000000")

            # Injecting a partial search answer into outsider search must fail rather than
            # being accepted as a negative result.
            real_search = run.search

            def partial_outsider(binary, root_arg, client, token, **kwargs):
                body, sample = real_search(binary, root_arg, client, token, **kwargs)
                if kwargs.get("caller") == run.OUTSIDER:
                    body = dict(body, match="partial", words=1)
                return body, sample

            with patch.object(run, "search", partial_outsider), \
                 self.assertRaisesRegex(ValueError, "incomplete search"):
                run.check_access_boundary(BINARY.resolve(), root, run.note(0), "parcel000000")

            # Injecting empty vaults or an unexpected personal vault into Bob's status must fail.
            real_status = run.status
            for change in ({"cut": True}, {"author": {"actor": "person:alice"}}):
                def damaged_status(*args, **kwargs):
                    body, sample = real_status(*args, **kwargs)
                    return dict(body, **change), sample

                with self.subTest(change=change), patch.object(run, "status", damaged_status), \
                     self.assertRaisesRegex(ValueError, "outsider status"):
                    run.check_access_boundary(BINARY.resolve(), root, run.note(0), "parcel000000")

            for bad_vaults, bad_writes in (
                ([], []),
                (["org", "person/alice", "person/bob"], ["org", "person/alice", "person/bob"]),
            ):
                def bad_bob_status(binary, root_arg, client, _v=bad_vaults, _w=bad_writes, **kwargs):
                    body, sample = real_status(binary, root_arg, client, **kwargs)
                    if kwargs.get("caller") == run.OUTSIDER:
                        body = copy.deepcopy(body)
                        body["server"]["vaults"] = list(_v)
                        body["server"]["write_vaults"] = list(_w)
                    return body, sample

                with self.subTest(bob_vaults=bad_vaults), \
                     patch.object(run, "status", bad_bob_status), \
                     self.assertRaisesRegex(ValueError, "unexpected outsider vault reach"):
                    run.check_access_boundary(BINARY.resolve(), root, run.note(0), "parcel000000")

            bob_vault = root / "vaults/person/bob"
            (bob_vault / "sources").mkdir(parents=True)
            (bob_vault / "notes").mkdir()
            (bob_vault / "sources/log.md").write_text(
                "---\ntitle: Bob Dispatch\ntype: source\n---\n# Bob Dispatch\n\n"
                "m1 Bob: Private note opened.\n"
            )
            (bob_vault / "notes/private.md").write_text(
                "---\ntitle: Bob Private\ntype: log\nauthor: bob\n---\n# Bob Private\n\n"
                "## Observations\n\n- [fact] secretbobtoken999 #stated (by:bob 2026-12-01) "
                "src:[[Bob Dispatch]] @m1 (2026-12-01)\n"
            )
            run.sync(BINARY.resolve(), root, 22, 17)
            # Alice must receive a complete negative search with Alice's exact vault reach.
            alice_res, _ = run.search(BINARY.resolve(), root, None, "secretbobtoken999")
            run.check_negative_search(alice_res, "secretbobtoken999", "person/bob",
                                      expected_vaults=run.ALICE_VAULTS)
            # Bob CAN see his own private note, proving the negative result for Alice is
            # an access boundary rather than missing data, while dispatch stays hidden.
            bob_res, _ = run.search(BINARY.resolve(), root, None, "secretbobtoken999",
                                    caller=run.OUTSIDER)
            run.check_search_complete(bob_res, "secretbobtoken999")
            self.assertEqual(len(bob_res["hits"]), 1)
            self.assertEqual(bob_res["hits"][0]["loc"]["vault"], "person/bob")
            bob_dispatch, _ = run.search(BINARY.resolve(), root, None, "parcel000000",
                                         caller=run.OUTSIDER)
            run.check_negative_search(bob_dispatch, "parcel000000", run.VAULT,
                                      expected_vaults=run.BOB_VAULTS)

    def test_start_timing_checks_settled_and_immediate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run.seed(root, 20, 20)
            run.check_start_timing(root, "immediate")
            with self.assertRaisesRegex(ValueError, "expected settled vault files"):
                run.check_start_timing(root, "settled")
            now = int(time.time())
            with patch.object(run, "vault_time_bounds", return_value=(now - 10, now - 10)):
                run.check_start_timing(root, "settled")
                with self.assertRaisesRegex(ValueError, "already settled"):
                    run.check_start_timing(root, "immediate")

    def test_immediate_fails_if_files_settle_during_first_or_changed_search(self):
        now = int(time.time())
        # 1) Wall-clock settlement crossed during first search.
        bounds_first = iter([(now, now), (now - run.SETTLE_SECONDS - 1, now - run.SETTLE_SECONDS - 1)])
        with patch.object(run, "vault_time_bounds", side_effect=lambda _root: next(bounds_first)):
            with self.assertRaisesRegex(ValueError, "after first search"):
                run.measure(BINARY.resolve(), 20, 20, 1, start="immediate")

        # 2) Wall-clock settlement crossed between first and changed search.
        bounds_changed = iter([
            (now, now),
            (now, now),
            (now - run.SETTLE_SECONDS - 1, now - run.SETTLE_SECONDS - 1),
        ])
        with patch.object(run, "vault_time_bounds", side_effect=lambda _root: next(bounds_changed)):
            with self.assertRaisesRegex(ValueError, "after changed search"):
                run.measure(BINARY.resolve(), 20, 20, 1, start="immediate")

        # 3) Process-local monotonic wait threshold crossed between first and changed search.
        real_monotonic = time.monotonic
        base = real_monotonic()
        mono_values = iter([base, base + 0.1, base + run.OWN_WAIT_SECONDS + 0.1])
        with patch.object(run, "vault_time_bounds", return_value=(now, now)), \
             patch.object(run.time, "monotonic", side_effect=lambda: next(mono_values)):
            with self.assertRaisesRegex(ValueError, "monotonic wait threshold after changed search"):
                run.measure(BINARY.resolve(), 20, 20, 1, start="immediate")

    def test_isolated_home_restores_environment(self):
        orig_home = os.environ.get("HOME")
        with patch.dict(os.environ, {"EXOGRAPH_ROOT": "/should/not/leak"}, clear=False):
            with run.isolated_home() as temp_home:
                self.assertEqual(os.environ.get("HOME"), str(temp_home))
                self.assertNotIn("EXOGRAPH_ROOT", os.environ)
                self.assertTrue(temp_home.is_dir())
            self.assertEqual(os.environ.get("HOME"), orig_home)
            self.assertEqual(os.environ.get("EXOGRAPH_ROOT"), "/should/not/leak")

    def test_smoke_settled_and_immediate(self):
        result = subprocess.check_output([sys.executable, str(Path(run.__file__)),
                                          "--binary", str(BINARY), "--revision", "smoke"])
        report = json.loads(result)
        self.assertEqual(report["schema_version"], run.SCHEMA_VERSION)
        self.assertEqual(report["starts"], ["settled", "immediate"])
        self.assertTrue(report["counter_support"]["proc_io"]["supported"])
        self.assertEqual([c["start"] for c in report["cases"]], ["settled", "immediate"])
        by_start = {c["start"]: c for c in report["cases"]}
        for start_name, case in by_start.items():
            self.assertEqual(case["notes"], 20)
            for mode in ("persistent", "fresh"):
                for phase in ("first", "repeat", "changed", "repeat_changed", "append", "rebuild"):
                    row = case[mode][phase]
                    self.assertEqual(row["n"], 1 if phase in ("append", "rebuild") else 2)
                    self.assertGreater(row["peak_rss_kib"], 0)
                    self.assertGreater(row["index_bytes"], 0)
                    self.assertGreaterEqual(row["p95_ms"], row["p50_ms"])
                    if mode == "persistent" and phase != "rebuild":
                        self.assertIsInstance(row["read_calls"], dict)
                        self.assertIsInstance(row["read_bytes"], dict)
                        self.assertNotIn("unsupported_counters", row)
                    else:
                        self.assertIsNone(row["read_calls"])
                        self.assertIsNone(row["read_bytes"])
                        self.assertIn("read_calls", row["unsupported_counters"])
                        self.assertIn("read_bytes", row["unsupported_counters"])
        # Settled persistent refresh after append should issue fewer read calls than immediate.
        self.assertLess(
            by_start["settled"]["persistent"]["changed"]["read_calls"]["max"],
            by_start["immediate"]["persistent"]["changed"]["read_calls"]["min"],
        )


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        BINARY = Path(sys.argv.pop(1))
    unittest.main()
