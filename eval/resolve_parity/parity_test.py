"""Offline counterexamples for the judge. No binary needed."""

from dataclasses import replace
import io
import json
from pathlib import Path
import socket
import subprocess
import threading
from types import SimpleNamespace
import time
import unittest
from unittest.mock import patch

from cases import (
    ALPHA,
    ARRIVED,
    BARN,
    BARN_EDIT,
    BARN_HOURS,
    BASE,
    BEFORE,
    BOTH,
    CHAIN,
    CHANGED,
    EDIT,
    HTTP_INITIAL,
    HTTP_REPLACED,
    HTTP_RESTORED,
    HTTP_REVOKED,
    LATE,
    MID,
    OLD,
    OMEGA,
    ORG_HOURS,
    PENDING,
    PUBLIC,
    SHED_EDIT,
    SHED_HOURS,
    TEAM,
    WARM_EDIT,
    WARM_FS_INITIAL,
    WARM_FS_REPLACED,
    WARM_FS_RESTORED,
    WARM_FS_VANISHED,
    cases,
)
from checker import (
    Missing,
    check_ambiguous,
    check_links,
    check_no_leak,
    check_not_found,
    check_read,
)
from run import READERS, call, samples
from warm import (
    HttpSession,
    StdioSession,
    _ensure_unreadable,
    forbidden_tokens,
    probe_step,
    read_response_bounded,
    unpack_tool_result,
    validate_session_id,
    verify_session_header,
    warm_fs_samples,
    warm_http_samples,
)


def links():
    return {"edges": [{"kind": "relation", "name": "supersedes", "depth": 1,
                       "from": EDIT.loc(EDIT.lines[0]), "to": BASE.loc(OLD)}],
            "more": False, "vaults": READERS["ali"]}


def read():
    edit = EDIT.lines[0]
    return {"loc": EDIT.loc(), "text": EDIT.text, "truncated": False, "vaults": ["org"],
            "lines": [{"loc": EDIT.loc(edit), "category": "supersedes",
                       "pointers": [{"type": "supersedes", "line_id": OLD.id,
                                     "target": "Hours", "resolved": True}],
                       "valid": {"from": "2026-03-01"}, "sources": []}]}


class Judge(unittest.TestCase):
    def test_every_edge_has_two_visible_ends(self):
        all_cases = [
            *cases(),
            BEFORE,
            LATE,
            CHAIN,
            PENDING,
            ARRIVED,
            CHANGED,
            PUBLIC,
            BOTH,
            WARM_FS_INITIAL,
            WARM_FS_VANISHED,
            WARM_FS_REPLACED,
            WARM_FS_RESTORED,
            HTTP_INITIAL,
            HTTP_REVOKED,
            HTTP_REPLACED,
            HTTP_RESTORED,
        ]
        for case in all_cases:
            rows = [(line.name, (note, line)) for note in case.notes for line in note.lines]
            lines = dict(rows)
            self.assertEqual(len(rows), len(lines))
            visible_paths = {(note.vault, note.path) for note in case.notes}
            for src, dst in case.edges:
                note, edit = lines[src]
                target, old = lines[dst]
                self.assertEqual(note.vault, target.vault)
                self.assertEqual(edit.pin, old.id)
            for src, path in case.citations:
                note, _ = lines[src]
                self.assertIn((note.vault, path), visible_paths)

    def test_exact_edges(self):
        def check(reply):
            return check_links(LATE, EDIT, reply, READERS["ali"])

        self.assertEqual(check(links()), [])
        edge = links()["edges"][0]
        reverse = {**edge, "from": edge["to"], "to": edge["from"]}
        away = {**edge, "to": {**edge["to"], "vault": TEAM}}
        for edges in ([], [edge, edge], [reverse], [away]):
            self.assertTrue(check(dict(links(), edges=edges)))
        self.assertNotIn(TEAM, str(check(dict(links(), edges=[away]))))

    def test_wrong_holder_same_id(self):
        case = next(c for c in cases() if c.name == "holder")
        reply = links()
        twin = case.notes[0]
        reply["edges"][0]["to"] = twin.loc(twin.lines[0])
        errors = check_links(case, EDIT, reply, READERS["ali"])
        self.assertIn("edit supersedes copy", str(errors))
        self.assertIn("edit supersedes old", str(errors))

    def test_explicit_unresolved(self):
        reply = read()
        self.assertEqual(check_read(LATE, EDIT, reply), [])
        pointer = reply["lines"][0]["pointers"][0]
        pointer["resolved"] = False
        self.assertEqual(check_read(PENDING, EDIT, reply), [])
        self.assertTrue(check_read(LATE, EDIT, reply))
        for value in (0, None, "false"):
            pointer["resolved"] = value
            self.assertTrue(check_read(PENDING, EDIT, reply))
        del pointer["resolved"]
        self.assertTrue(check_read(PENDING, EDIT, reply))
        del reply["lines"][0]["pointers"]
        with self.assertRaises(Missing):
            check_read(PENDING, EDIT, reply)

    def test_reverse_and_dates(self):
        by = [EDIT.loc(EDIT.lines[0])]
        row = dict(loc=BASE.loc(OLD), category="rule", pointers=[], sources=[],
                   valid={"from": OLD.day, "to": "2026-03-01"}, superseded_by=by)
        reply = dict(loc=BASE.loc(), text=BASE.text, truncated=False, vaults=["org"],
                     lines=[row], superseded=[dict(line=5, by=by)])
        self.assertEqual(check_read(LATE, BASE, reply), [])
        del row["valid"]["to"]
        row["superseded_by"] = []
        reply["superseded"] = []
        self.assertEqual(check_read(LATE, BASE, reply),
                         ["old.superseded_by", "old.valid", "note.superseded"])

    def test_gaps_are_not_negatives(self):
        for reply in ({}, {"more": False}, dict(links(), more=True), dict(links(), cut=True),
                      dict(links(), cursor="next"), dict(links(), edges=[{"cut": True}])):
            with self.assertRaises(Missing):
                check_links(LATE, EDIT, reply, READERS["ali"])
        for reply in (dict(read(), truncated=True), dict(read(), lines=[]),
                      dict(read(), error={"code": "not_found"})):
            with self.assertRaises(Missing):
                check_read(LATE, EDIT, reply)

    @patch("run.subprocess.run")
    def test_denied_requires_explicit_not_found(self, invoke):
        for status, output in [(0, b"{}"), (1, b""), (1, b'{"error":{"code":"other"}}')]:
            invoke.return_value = subprocess.CompletedProcess([], status, output, b"")
            with self.assertRaises(Missing):
                call("binary", Path("."), "bo", BOTH.notes[-1], "read", denied=True)

    @patch("run.observe")
    def test_hidden_difference_is_reported_without_content(self, observe):
        def answers(binary, root, case, reader="ali"):
            if reader == "bo" and (root / "vaults" / TEAM).exists():
                return [], {"leak": "private data"}
            return [], {}

        observe.side_effect = answers
        issues, _ = dict(samples(None, False))["limited"]
        self.assertTrue(issues)
        self.assertNotIn("private data", str(issues))

    def test_reverse_links_and_citations(self):
        edit_line, cite_line = WARM_EDIT.lines
        alpha_old = ALPHA.lines[0]
        omega_old = OMEGA.lines[0]
        in_alpha = {
            "edges": [
                {
                    "kind": "relation",
                    "name": "supersedes",
                    "depth": 1,
                    "from": WARM_EDIT.loc(edit_line),
                    "to": ALPHA.loc(alpha_old),
                },
                {
                    "kind": "relation",
                    "name": "src",
                    "depth": 1,
                    "from": WARM_EDIT.loc(cite_line),
                    "to": ALPHA.loc(),
                },
            ],
            "more": False,
            "vaults": READERS["ali"],
        }
        self.assertEqual(
            check_links(WARM_FS_INITIAL, ALPHA, in_alpha, READERS["ali"], direction="in"),
            [],
        )
        # Dropping one reverse edge or keeping an obsolete reverse edge on OMEGA after restore fails.
        self.assertTrue(
            check_links(
                WARM_FS_INITIAL,
                ALPHA,
                dict(in_alpha, edges=in_alpha["edges"][:1]),
                READERS["ali"],
                direction="in",
            )
        )
        stale_in_omega = {
            "edges": [
                {
                    "kind": "relation",
                    "name": "supersedes",
                    "depth": 1,
                    "from": WARM_EDIT.loc(edit_line),
                    "to": OMEGA.loc(omega_old),
                }
            ],
            "more": False,
            "vaults": READERS["ali"],
        }
        self.assertEqual(
            check_links(WARM_FS_REPLACED, OMEGA, stale_in_omega, READERS["ali"], direction="in"),
            [],
        )
        self.assertTrue(
            check_links(WARM_FS_RESTORED, OMEGA, stale_in_omega, READERS["ali"], direction="in")
        )
        with self.assertRaises(ValueError):
            check_links(WARM_FS_INITIAL, ALPHA, in_alpha, READERS["ali"], direction="both")

    def test_stale_expected_edge_detected(self):
        edit_line, cite_line = WARM_EDIT.lines
        vanished_read = {
            "loc": WARM_EDIT.loc(),
            "text": WARM_EDIT.text,
            "truncated": False,
            "vaults": ["org"],
            "lines": [
                {
                    "loc": WARM_EDIT.loc(edit_line),
                    "category": "supersedes",
                    "pointers": [
                        {
                            "type": "supersedes",
                            "line_id": OLD.id,
                            "target": "Hours",
                            "resolved": False,
                        }
                    ],
                    "valid": {"from": "2026-03-01"},
                    "sources": [],
                },
                {
                    "loc": WARM_EDIT.loc(cite_line),
                    "category": "rule",
                    "pointers": [],
                    "valid": {"from": "2026-03-01"},
                    "sources": [{"target": "Hours#day", "resolved": True}],
                },
            ],
        }
        vanished_links = {
            "edges": [
                {
                    "kind": "relation",
                    "name": "src",
                    "depth": 1,
                    "from": WARM_EDIT.loc(cite_line),
                    "to": MID.loc(),
                }
            ],
            "more": False,
            "vaults": READERS["ali"],
        }
        self.assertEqual(check_read(WARM_FS_VANISHED, WARM_EDIT, vanished_read), [])
        self.assertEqual(
            check_links(WARM_FS_VANISHED, WARM_EDIT, vanished_links, READERS["ali"], direction="out"),
            [],
        )
        stale_case = replace(WARM_FS_VANISHED, edges=(("edit", "alpha_old"),))
        self.assertEqual(check_read(stale_case, WARM_EDIT, vanished_read), ["edit.pointers"])
        errors = check_links(stale_case, WARM_EDIT, vanished_links, READERS["ali"], direction="out")
        self.assertIn("edit supersedes alpha_old", str(errors))

    def test_ambiguous_title_and_hidden_candidate_leak(self):
        reply = {
            "error": {
                "code": "ambiguous",
                "message": '2 notes have the title "Hours"',
                "candidates": [ORG_HOURS.loc(), SHED_HOURS.loc()],
            }
        }
        self.assertEqual(check_ambiguous(reply, (ORG_HOURS, SHED_HOURS)), [])
        self.assertEqual(check_ambiguous(reply, (ORG_HOURS, BARN_HOURS)), ["ambiguous.candidates"])
        with self.assertRaises(Missing):
            check_ambiguous({"error": {"code": "not_found"}}, (ORG_HOURS, SHED_HOURS))
        with self.assertRaises(Missing):
            check_ambiguous(
                {"error": {"code": "ambiguous", "candidates": [ORG_HOURS.loc()]}},
                (ORG_HOURS, SHED_HOURS),
            )
        denial = {"code": "not_found", "message": "no such note"}
        check_not_found({"error": denial})
        for incomplete in ({"error": {"code": "not_found"}},
                           {"error": denial, "edges": []},
                           {"error": dict(denial, candidates=[SHED_HOURS.loc()])}):
            with self.assertRaises(Missing):
                check_not_found(incomplete)
        with self.assertRaises(Missing):
            check_not_found({"error": {"code": "ambiguous"}})

    def test_no_leak_hides_secret_values(self):
        vis_forbid = forbidden_tokens((ALPHA, OMEGA), WARM_FS_VANISHED.notes)
        den_forbid = forbidden_tokens(
            (ALPHA, OMEGA),
            WARM_FS_VANISHED.notes,
            request_args={"note": ALPHA.path, "vault": "org"},
        )
        # Pointer pin OLD.id appears in changes.md, so it is not flagged as a hidden leak,
        # while hidden sentinel claims, line ids, paths and checksums remain forbidden.
        self.assertNotIn("note#0.line#0.id", vis_forbid)
        self.assertIn("note#0.line#1.claim", vis_forbid)
        self.assertIn("note#0.line#1.claim", den_forbid)
        self.assertIn("note#0.checksum", den_forbid)
        self.assertIn("note#0.path", vis_forbid)
        # Denied request for ALPHA excludes ALPHA.path (echoed by the error), but
        # STILL forbids unrelated hidden note OMEGA.path.
        self.assertNotIn("note#0.path", den_forbid)
        self.assertIn("note#1.path", den_forbid)
        leaked_text = f"bad {ALPHA.path} {OMEGA.path} {ALPHA.lines[1].claim} {ALPHA.loc()['checksum']}"
        issues = check_no_leak(leaked_text, vis_forbid)
        self.assertTrue(issues)
        self.assertNotIn(ALPHA.path, str(issues))
        self.assertNotIn(OMEGA.path, str(issues))
        self.assertNotIn(ALPHA.lines[1].claim, str(issues))
        self.assertNotIn(ALPHA.loc()["checksum"], str(issues))
        # Unrelated hidden vault name is still forbidden during a denied request for another vault.
        den_shed = forbidden_tokens(
            (SHED_HOURS, BARN_HOURS),
            HTTP_REVOKED.notes,
            request_args={"note": SHED_HOURS.path, "vault": TEAM},
        )
        self.assertNotIn("note#0.vault", den_shed)
        self.assertIn("note#1.vault", den_shed)

    def test_warm_vs_clean_mismatch_and_hidden_content_caught(self):
        edit_line, cite_line = WARM_EDIT.lines
        alpha_old = ALPHA.lines[0]
        clean_edit_read = {
            "loc": WARM_EDIT.loc(),
            "text": WARM_EDIT.text,
            "truncated": False,
            "vaults": ["org"],
            "lines": [
                {
                    "loc": WARM_EDIT.loc(edit_line),
                    "category": "supersedes",
                    "pointers": [
                        {
                            "type": "supersedes",
                            "line_id": OLD.id,
                            "target": "Hours",
                            "resolved": False,
                        }
                    ],
                    "valid": {"from": "2026-03-01"},
                    "sources": [],
                },
                {
                    "loc": WARM_EDIT.loc(cite_line),
                    "category": "rule",
                    "pointers": [],
                    "valid": {"from": "2026-03-01"},
                    "sources": [{"target": "Hours#day", "resolved": True}],
                },
            ],
        }
        clean_mid_read = {
            "loc": MID.loc(),
            "text": MID.text,
            "truncated": False,
            "vaults": ["org"],
            "lines": [
                {
                    "loc": MID.loc(MID.lines[0]),
                    "category": "rule",
                    "pointers": [],
                    "valid": {"from": "2026-01-01"},
                    "sources": [],
                }
            ],
        }
        clean_edit_out = {
            "edges": [
                {
                    "kind": "relation",
                    "name": "src",
                    "depth": 1,
                    "from": WARM_EDIT.loc(cite_line),
                    "to": MID.loc(),
                }
            ],
            "more": False,
            "vaults": READERS["ali"],
        }
        stale_warm_out = {
            "edges": clean_edit_out["edges"]
            + [
                {
                    "kind": "relation",
                    "name": "supersedes",
                    "depth": 1,
                    "from": WARM_EDIT.loc(edit_line),
                    "to": ALPHA.loc(alpha_old),
                }
            ],
            "more": False,
            "vaults": READERS["ali"],
        }
        empty_links = {"edges": [], "more": False, "vaults": READERS["ali"]}
        nf = {"error": {"code": "not_found", "message": "not found"}}

        def answer(stale, tool, args):
            note = args["note"]
            if note in (ALPHA.path, OMEGA.path):
                return False, nf
            if tool == "read":
                return True, clean_edit_read if note == WARM_EDIT.path else clean_mid_read
            direction = args["direction"]
            if note == WARM_EDIT.path and direction == "out":
                return True, stale_warm_out if stale else clean_edit_out
            if note == MID.path and direction == "in":
                return True, clean_edit_out
            return True, empty_links

        def mcp_frame(ok, body, extra=None):
            result = {
                "structuredContent": body,
                "content": [{"type": "text", "text": json.dumps(body)}],
            }
            if not ok:
                result["isError"] = True
            if extra:
                result.update(extra)
            frame = {"jsonrpc": "2.0", "id": 1, "result": result}
            return frame, json.dumps(frame)

        class FakeSession:
            def call(self, tool, args):
                ok, body = answer(True, tool, args)
                return mcp_frame(ok, body)

        def fake_clean(binary, root, env, reader, tool, args):
            ok, body = answer(False, tool, args)
            return ok, body, b""

        issues, answers = probe_step(
            FakeSession(),
            None,
            Path("."),
            {},
            "ali",
            WARM_FS_VANISHED,
            READERS["ali"],
            hidden_notes=(ALPHA, OMEGA),
            title_probe={"note": "Hours", "vault": "org", "verbosity": "detailed"},
            title_expected=(MID,),
            clean_runner=fake_clean,
            denied_first=True,
        )
        joined = "\n".join(issues)
        self.assertIn("warm reader differed from clean process", joined)
        self.assertIn("leaked hidden note#0.checksum", joined)
        self.assertIn("edit supersedes ?", joined)
        # Diagnostics and denied answer keys must never print hidden paths or secrets.
        self.assertNotIn(ALPHA.path, joined)
        self.assertNotIn(OMEGA.path, joined)
        self.assertNotIn(ALPHA.loc()["checksum"], joined)
        self.assertNotIn(ALPHA.lines[1].claim, joined)
        self.assertTrue(any(k.startswith("warm hidden#0 denied read") for k in answers))
        self.assertFalse(any(ALPHA.path in k or OMEGA.path in k for k in answers))

        # Hidden data in MCP metadata (_meta) must be caught both by raw scan and strict envelope.
        class MetaLeakingSession:
            def call(self, tool, args):
                ok, body = answer(False, tool, args)
                extra = {"_meta": {"debug": ALPHA.lines[1].claim}} if args["note"] == MID.path else None
                return mcp_frame(ok, body, extra=extra)

        meta_issues, _ = probe_step(
            MetaLeakingSession(),
            None,
            Path("."),
            {},
            "ali",
            WARM_FS_VANISHED,
            READERS["ali"],
            hidden_notes=(ALPHA, OMEGA),
            clean_runner=fake_clean,
        )
        meta_joined = "\n".join(meta_issues)
        self.assertIn("raw leaked hidden note#0.line#1.claim", meta_joined)
        self.assertIn("unexpected result keys", meta_joined)
        self.assertNotIn(ALPHA.lines[1].claim, meta_joined)

        # Clean stderr is retained as raw bytes so non-UTF-8 byte drift (e.g. \xff vs \xfe) is caught.
        self.assertEqual(len(answers["clean org/changes.md read"]), 3)
        self.assertIsInstance(answers["clean org/changes.md read"][2], bytes)
        _, answers_ff = probe_step(
            FakeSession(),
            None,
            Path("."),
            {},
            "ali",
            WARM_FS_VANISHED,
            READERS["ali"],
            clean_runner=lambda *a: (*answer(False, a[4], a[5]), b"\xff"),
        )
        _, answers_fe = probe_step(
            FakeSession(),
            None,
            Path("."),
            {},
            "ali",
            WARM_FS_VANISHED,
            READERS["ali"],
            clean_runner=lambda *a: (*answer(False, a[4], a[5]), b"\xfe"),
        )
        self.assertNotEqual(answers_ff["clean org/changes.md read"], answers_fe["clean org/changes.md read"])

    def test_stdio_notification_is_checked_before_matching_frame(self):
        class DummyProc:
            def __init__(self, lines):
                self.stdin = io.BytesIO()
                self.stdout = io.BytesIO(b"".join(lines))

            def kill(self):
                pass

        notif = json.dumps({
            "jsonrpc": "2.0", "method": "notifications/message",
            "params": {"text": ALPHA.lines[1].claim},
        }).encode().replace(b"Alpha", b"\\u0041lpha") + b"\n"
        resp = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {}}).encode() + b"\n"
        sess = object.__new__(StdioSession)
        sess.proc = DummyProc([notif, resp])
        sess._next_id = 1
        frame, raw_wire = sess.call("read", {"note": MID.path, "vault": "org"})
        self.assertEqual(frame["id"], 1)
        self.assertIn(ALPHA.lines[1].claim, raw_wire)
        forbid = forbidden_tokens((ALPHA,), WARM_FS_VANISHED.notes)
        self.assertTrue(check_no_leak(raw_wire, forbid))

    def test_missing_data_vs_negative_result(self):
        with self.assertRaises(Missing):
            unpack_tool_result({"structuredContent": {"a": 1}, "content": [{"type": "text", "text": '{"a": 2}'}]})
        with self.assertRaises(Missing):
            unpack_tool_result({"structuredContent": {"a": 1}, "content": []})
        with self.assertRaises(Missing):
            unpack_tool_result("not a dict")
        # Malformed isError types and extra result keys must be refused.
        for bad_err in ("false", "true", 0, 1, None):
            with self.assertRaises(Missing):
                unpack_tool_result(
                    {
                        "structuredContent": {"error": {"code": "not_found"}},
                        "content": [{"type": "text", "text": '{"error":{"code":"not_found"}}'}],
                        "isError": bad_err,
                    }
                )
        with self.assertRaises(Missing):
            unpack_tool_result(
                {
                    "structuredContent": {"a": 1},
                    "content": [{"type": "text", "text": '{"a": 1}'}],
                    "_meta": {"x": 1},
                }
            )

    def test_http_session_id_and_repeated_headers(self):
        for bad_headers in (
            [],
            [("Mcp-Session-Id", "")],
            [("Mcp-Session-Id", "   ")],
            [("Mcp-Session-Id", "a b")],
            [("Mcp-Session-Id", "\x00")],
            [("Mcp-Session-Id", "abc"), ("Mcp-Session-Id", "def")],
        ):
            with self.assertRaises(Missing):
                validate_session_id(bad_headers)
        self.assertEqual(validate_session_id([("Mcp-Session-Id", "abc-123")]), "abc-123")
        # Conflicting or empty echoed Mcp-Session-Id on subsequent calls must be refused.
        verify_session_header([("Mcp-Session-Id", "abc-123")], "abc-123")
        verify_session_header([], "abc-123")
        for conflict in ([("Mcp-Session-Id", "other")], [("Mcp-Session-Id", "")]):
            with self.assertRaises(Missing):
                verify_session_header(conflict, "abc-123")

        # Repeated HTTP headers must all survive leak scanning.
        repeated = [("X-Debug", SHED_HOURS.lines[1].claim), ("X-Debug", "safe")]
        forbid_shed = forbidden_tokens((SHED_HOURS,), HTTP_REVOKED.notes)
        self.assertTrue(check_no_leak(json.dumps(repeated), forbid_shed))


    def test_http_deadline_survives_connection_close(self):
        # Even after http.client detaches a socket, a response can keep it
        # alive. Keep writing often enough to defeat an inactivity timeout.
        client, peer = socket.socketpair()
        session = object.__new__(HttpSession)
        session.server = SimpleNamespace(address="localhost", token="disposable")

        def trickle():
            with peer:
                try:
                    peer.recv(8192)
                    peer.sendall(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n")
                    for _ in range(100):
                        peer.sendall(b": heartbeat\n\n")
                        time.sleep(0.01)
                except OSError:
                    pass

        worker = threading.Thread(target=trickle)
        worker.start()
        try:
            with client, patch("http.client.HTTPConnection.connect", lambda conn: setattr(conn, "sock", client)):
                with self.assertRaisesRegex(Missing, "http timeout"):
                    session._exchange("POST", {}, timeout=0.1)
        finally:
            worker.join(timeout=2)
        self.assertFalse(worker.is_alive())

    def test_trickling_deadline(self):
        class TricklingResp:
            def read1(self, _n):
                time.sleep(0.025)
                return b": heartbeat\n\n"

        with self.assertRaises(Missing):
            read_response_bounded(TricklingResp(), deadline=time.monotonic() + 0.04)

    @patch("warm.sync_root")
    @patch("warm._ensure_unreadable")
    @patch("warm.HttpServer")
    def test_first_queries_repeat_across_every_transition(self, server, permissions, sync):
        # Record actual requests from the scenarios without running a binary.
        # A single additional call would prime the reader and mask stale access.
        class Reader:
            def __init__(self, *args):
                self.calls = []
                readers.append(self)

            def call(self, tool, args):
                self.calls.append((tool, args.get("vault"), args["note"], args.get("direction")))
                raise Missing("recorded")

            def drain_log(self):
                return ""

            def close(self):
                return ""

        for suite, transport, expected in (
            (warm_fs_samples, "StdioSession", {
                ("read", "org", "Hours", None),
                ("read", "org", WARM_EDIT.path, None),
                ("links", "org", WARM_EDIT.path, "out"),
                ("links", "org", ALPHA.path, "in"),
                ("read", "org", OMEGA.path, None),
                ("links", "org", OMEGA.path, "in"),
                ("links", "org", MID.path, "in"),
            }),
            (warm_http_samples, "HttpSession", {
                ("read", None, "Hours", None),
                ("read", TEAM, SHED_HOURS.path, None),
                ("links", TEAM, SHED_HOURS.path, "in"),
                ("read", TEAM, SHED_EDIT.path, None),
                ("links", TEAM, SHED_EDIT.path, "out"),
                ("read", BARN, BARN_HOURS.path, None),
                ("links", BARN, BARN_HOURS.path, "in"),
                ("read", BARN, BARN_EDIT.path, None),
                ("links", BARN, BARN_EDIT.path, "out"),
            }),
        ):
            readers = []
            with patch("warm." + transport, Reader):
                views = list(suite(None, settle=0))
            self.assertEqual(len(views), 4)
            self.assertGreater(len(readers[0].calls), 4)
            for reader in readers[1:]:
                self.assertEqual(len(reader.calls), 4)
                self.assertEqual(reader.calls, [reader.calls[0]] * 4)
            self.assertCountEqual(expected, [reader.calls[0] for reader in readers[1:]])

    def test_missing_session_and_unenforced_permissions(self):
        class BrokenSession:
            def call(self, tool, args):
                raise Missing("timeout")

        issues, _ = probe_step(
            BrokenSession(),
            None,
            Path("."),
            {},
            "ali",
            WARM_FS_VANISHED,
            READERS["ali"],
            hidden_notes=(ALPHA,),
            clean_runner=lambda *a: (True, {}, b""),
        )
        self.assertTrue(issues)
        self.assertTrue(all("no usable result (timeout)" in item for item in issues))
        self.assertNotIn(ALPHA.path, "\n".join(issues))

        with patch("warm.os.geteuid", return_value=0, create=True):
            with self.assertRaises(Missing):
                _ensure_unreadable(Path("nonexistent"))

        # Vault name leakage must still be caught when hidden vault is out of reach.
        vis_forbid = forbidden_tokens((BARN_HOURS,), HTTP_INITIAL.notes)
        self.assertIn("note#0.vault", vis_forbid)
        leaks = check_no_leak(f"seen {BARN}", vis_forbid)
        self.assertTrue(leaks)
        self.assertNotIn(BARN, str(leaks))


if __name__ == "__main__":
    unittest.main()
