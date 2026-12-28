#!/usr/bin/env python3
"""The evaluation's own rules, each handed a wrong answer. No server, no binary.

    python3 eval/hosted_identity/hosted_identity_test.py
"""

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import client  # noqa: E402
import fixture  # noqa: E402
import judge  # noqa: E402
import run as evaluation  # noqa: E402
import secrets_scan  # noqa: E402
import host  # noqa: E402
from host import Host  # noqa: E402

SECRET = "0123456789abcdef" * 2 + "fedcba9876543210" * 2      # two halves that differ
TOKEN = client.Token("exg_0a1b2c3d4e5f_" + SECRET, "someone")


def answer(status, began, ended, body=judge.UNAUTHORIZED, headers=None, took=0.1):
    if headers is None:
        headers = {"www-authenticate": "Bearer"} if status == 401 else {}
    return client.Answer(status, headers, json.dumps(body), began, ended, took)


def good_cells():
    return {(c, v): {"reported": fixture.cell(c, v), "read": fixture.cell(c, v) != "-",
                     "write": fixture.cell(c, v) == "rw"}
            for c in fixture.CALLERS for v in fixture.VAULTS}


class Matrix(unittest.TestCase):
    def test_the_expected_cells_pass_and_print_as_the_matrix(self):
        self.assertEqual(judge.matrix_problems(good_cells()), [])
        self.assertEqual(fixture.matrix(judge.observed(good_cells())), fixture.matrix())

    def test_every_single_wrong_cell_is_a_problem(self):
        for key in good_cells():
            for act in ("read", "write"):
                cells = good_cells()
                cells[key][act] = not cells[key][act]
                self.assertEqual(len(judge.matrix_problems(cells)), 1, (key, act))
            cells = good_cells()
            cells[key]["reported"] = "r" if cells[key]["reported"] == "rw" else "rw"
            self.assertEqual(len(judge.matrix_problems(cells)), 1, key)
            cells = good_cells()
            del cells[key]
            self.assertEqual(len(judge.matrix_problems(cells)), 1, key)

    def test_the_fixture_holds_what_the_rules_can_show(self):
        words = [word for word, _ in fixture.VAULTS.values()]
        self.assertEqual(len(set(words + [fixture.ABSENT_WORD, fixture.CODE_WORD, fixture.COMMIT_WORD])),
                         len(words) + 3)
        for row in fixture.REACH.values():
            self.assertEqual(len(row), len(fixture.VAULTS))
        for vault, (_, writer) in fixture.VAULTS.items():
            self.assertEqual(fixture.cell(writer, vault), "rw", vault)
        for caller, vault in fixture.DEFAULT.items():
            first = fixture.CALLERS[caller][0].replace(":", "/")
            self.assertEqual(vault, first if fixture.cell(caller, first) == "rw" else None, caller)
        for vault in fixture.VAULTS:
            # Each vault is hidden from someone and open to someone.
            self.assertIn("-", [fixture.cell(c, vault) for c in fixture.CALLERS])
        # Nobody reaches the names that stand for nothing.
        self.assertNotIn(fixture.ABSENT_NAME, fixture.config("/upstream"))

    def test_the_readme_shows_this_matrix(self):
        with open(os.path.join(HERE, "README.md"), encoding="utf-8") as f:
            self.assertIn(fixture.matrix(), f.read())


class Surfacing(unittest.TestCase):
    def test_a_word_or_a_vault_out_of_reach_is_found_however_it_is_written(self):
        for text in ("the crimsonibis logbook", '{"title":"Crimsonibis log"}', '{"vault":"team/review"}',
                     "canary in team/review/canary"):
            self.assertEqual(len(judge.words_problems("x", "builder", text)), 1, text)
            self.assertEqual(judge.words_problems("x", "reviewer", text), [], text)

    def test_names_that_only_look_alike_are_not(self):
        self.assertEqual(judge.words_problems("x", "builder", "team/reviewers team/platform cobaltheron"), [])
        self.assertEqual(len(judge.words_problems("x", "relay for alice", "amberfinch")), 1)

    def test_org_is_a_name_where_a_string_starts_with_it(self):
        for text in ('{"vault": "org"}', '{"vaults": ["team/platform", "org"]}', '{"key": "org:a.md"}', '"org/a.md"'):
            self.assertEqual(len(judge.words_problems("x", "relay for alice", text)), 1, text)
        for text in ('{"organisation": "example"}', '"memory.example.org"', '"the org chart"'):
            self.assertEqual(judge.words_problems("x", "relay for alice", text), [], text)

    def test_a_reach_that_shrank_is_what_counts(self):
        left = fixture.readable("reviewer") - {"team/review"}
        self.assertEqual(len(judge.words_problems("x", "reviewer", "crimsonibis", left)), 1)

    def test_sets_say_what_is_missing_and_what_is_too_much(self):
        self.assertEqual(judge.set_problems("x", ["org"], {"org"}), [])
        self.assertIn("missing ['a'], not expected ['b']", judge.set_problems("x", ["b"], ["a"])[0])

    def test_an_answer_about_something_hidden_may_differ_in_its_names_alone(self):
        def body(vault, word, message="no note in vault %s has the title %s log"):
            return {"error": {"code": "not_found", "message": message % (vault, word)}}
        word, vault, nowhere = "crimsonibis", "team/review", "team/absent"
        nothing = body(nowhere, "Greyshrike")
        self.assertFalse(judge.tells_apart(body(vault, "Crimsonibis"), nothing, word, vault, nowhere))
        for real in (body(vault, "Crimsonibis", "%s may not be read: %s"), {"hits": [], "vaults": [vault]},
                     (True, nothing)):
            self.assertTrue(judge.tells_apart(real, nothing, word, vault, nowhere))

    def test_org_is_taken_out_as_a_name_and_not_as_letters(self):
        self.assertEqual(judge.neutral("org organisation", "x1", "org"), '"<vault> organisation"')

    def test_the_names_of_members(self):
        self.assertEqual(judge.members({"a": [{"b": 1}, {"c": {"d": []}}], "e": "f"}), set("abcde"))

    def test_every_chain_has_a_reach(self):
        self.assertEqual(fixture.reach_of(["agent:builder"]), fixture.readable("builder"))
        self.assertEqual(fixture.reach_of(["agent:builder", "agent:relay"]), {"team/platform"})
        with self.assertRaises(KeyError):
            fixture.reach_of(["person:dana", "agent:relay"])

    def test_the_reference_of_a_credential(self):
        self.assertRegex(judge.reference(TOKEN.text), r"^[0-9a-f]{16}$")
        self.assertNotEqual(judge.reference(TOKEN.text), judge.reference(TOKEN.text[:-1] + "f"))

    def test_authors(self):
        author = {"actor": "agent:assistant", "chain": ["person:alice", "agent:assistant"], "kind": "ai",
                  "owners": {"agent:assistant": "person:alice"}, "identity_trust": "credential", "origin": "record"}
        self.assertEqual(judge.author_problems("x", "assistant for alice", author), [])
        for key, wrong in (("actor", "person:alice"), ("chain", ["agent:assistant"]), ("kind", "human"),
                           ("owners", {}), ("identity_trust", "local"), ("origin", "implicit")):
            self.assertEqual(len(judge.author_problems("x", "assistant for alice", dict(author, **{key: wrong}))), 1)
            self.assertEqual(len(judge.author_problems("x", "assistant for alice", {
                k: v for k, v in author.items() if k != key})), 1)


    def test_a_call_as_somebody_else_may_see_it(self):
        def event(tool, **more):
            return dict({"tool": tool, "seq": 1, "args_summary": "words"}, **more)
        def place(vault, **more):
            return dict({"kind": "note", "note": "a.md", "vault": vault}, **more)
        both = {"org", "team/review"}
        read = event("read", subject=place("team/review"), counts={"lines": 12})
        self.assertEqual(judge.cut(read, {"org"}, both), {"tool": "read", "seq": 1, "counts": {"lines": 0}})
        self.assertEqual(judge.cut(read, both, both), read)
        search = event("search", counts={"hits": 2}, touched=[place("team/review", rank=1), place("org", rank=2)])
        self.assertEqual(judge.cut(search, {"org"}, both), {
            "tool": "search", "seq": 1, "counts": {"hits": 1}, "touched": [place("org", rank=1)]})
        # Nothing was found out of reach, but it was looked for there.
        search = event("search", counts={"hits": 0})
        self.assertNotIn("args_summary", judge.cut(search, {"org"}, both))
        self.assertIn("args_summary", judge.cut(search, {"org"}, {"org"}))
        wrote = event("note_append", subject=place("team/review"), counts={"lines": 1}, write=place("team/review"))
        self.assertEqual(judge.cut(wrote, {"org"}, both), {"tool": "note_append", "seq": 1, "counts": {"lines": 0}})
        links = event("links", subject=place("org"), counts={"edges": 2}, touched=[place("org"), place("team/review")])
        self.assertEqual(judge.cut(links, {"org"}, both), event(
            "links", subject=place("org"), counts={"edges": 1}, touched=[place("org")]))


class Endings(unittest.TestCase):
    def test_the_one_refusal(self):
        self.assertEqual(judge.unauthorized_problems("x", answer(401, 0, 0.1)), [])
        told = {"error": {"code": "refused", "message": "expired"}}
        for wrong in (answer(200, 0, 1), answer(429, 0, 1), answer(401, 0, 1, headers={}),
                      answer(401, 0, 1, told), answer(401, 0, 1, took=0.0999)):
            self.assertEqual(len(judge.unauthorized_problems("x", wrong)), 1, wrong)

    def test_a_cutoff(self):
        served, refused = answer(200, 1, 2), answer(401, 11, 12)
        check = lambda *probes: judge.cutoff_problems("x", probes, 5, 10)
        self.assertEqual(check(served, refused), [])
        # Between the two times either answer is right.
        self.assertEqual(check(served, answer(200, 4, 6), answer(401, 6, 7), refused), [])
        for probes in ((refused,), (served,), (served, answer(200, 10, 11), refused),
                       (served, answer(401, 3, 4), refused), (served, answer(429, 6, 7), refused),
                       (served, answer(401, 6, 7), answer(200, 7, 8), refused),
                       (served, answer(401, 11, 12, took=0.01)), (served, answer(401, 11, 12, headers={}))):
            self.assertEqual(len(check(*probes)), 1, probes)
        # Told before the cutoff that it is refused, by an answer that ended after it.
        early = client.Answer(401, {"www-authenticate": "Bearer"}, json.dumps(judge.UNAUTHORIZED), 3, 6, 0.1, 4)
        self.assertEqual(check(served, early, refused), ["x: refused 1.000 s before the cutoff"])

    def test_a_stream_that_is_denied(self):
        over = '{"error": {"code": "refused", "message": "the credential is no longer valid: revoked"}}'
        call, denied = (4, "call", "{}"), (11, "denied", over)
        check = lambda events, ended=12: judge.denied_problems("x", events, ended, (5, 10), 20, "late")
        self.assertEqual(check([call, denied]), [])
        for events, ended in (([denied], 12), ([(6, "call", "{}"), denied], 12), ([call], None),
                              ([call, denied], None), ([call, denied, (12, "call", "{}")], 13),
                              ([call, (4.5, "denied", over)], 5), ([call, (31, "denied", over)], 32),
                              ([call, (11, "denied", over.replace("refused", "refused\", \"more\": \"x"))], 12),
                              ([call, (11, "denied", "{}")], 12)):
            self.assertEqual(len(check(events, ended)), 1, events)
        # Calls from before the cutoff may still come after it, and one made after it may not.
        queued = [(n, "call", '{"args_summary": "early"}') for n in (10.1, 10.2)]
        self.assertEqual(check([call, *queued, denied]), [])
        self.assertEqual(check([call, *queued, (10.3, "call", '{"args_summary": "late"}'), denied]),
                         ["x: was sent a call made after the cutoff"])

    def test_a_lockout(self):
        many = {"error": {"code": "refused", "message": "too many failed attempts; try again in 60 seconds"}}
        no, wait = answer(401, 0, 0.1), answer(429, 0, 0.1, many, {"retry-after": "60"})
        check = lambda *answers: judge.lockout_problems("x", answers, 2)
        turned = '{"error": {"message": "too many failed attempts", "code": "refused"}}'
        self.assertEqual(check(no, no, client.Answer(429, {"retry-after": "9"}, turned, 0, 0.1, 0.1)), [])
        self.assertEqual(check(no, no, wait), [])
        for answers in ((no, no), (no, wait, wait), (no, no, no), (no, no, answer(429, 0, 0.1, many, {})),
                        (no, no, answer(429, 0, 0.1, many, {"retry-after": "0"})),
                        (no, no, answer(429, 0, 0.1, many, {"retry-after": "61"})),
                        (no, no, answer(429, 0, 0.1, {}, {"retry-after": "9"})),
                        (no, no, client.Answer(429, {"retry-after": "9"}, json.dumps(many)[:-2], 0, 0.1, 0.1)),
                        (no, no, answer(429, 0, 0.1, many, {"retry-after": "9"}, took=0.01))):
            self.assertEqual(len(check(*answers)), 1, answers)


class Pagination(unittest.TestCase):
    hit = {"loc": {"vault": "org", "note": "shared.md"}}
    expired = {"error": {"code": "cursor_expired", "message": "start again"}}

    def problems(self, body, want, ok=True, more=False):
        return judge.page_problems("walk", "hits", ok, body, want, more, {"org"},
                                   {"team/platform": ["aabbccddeeff", "sha256:restricted"]})

    def test_expired_empty_and_missing_are_distinct(self):
        empty = {"hits": [], "more": False}
        self.assertEqual(self.problems(empty, []), [])
        self.assertEqual(self.problems(self.expired, None, ok=False), [])
        self.assertTrue(self.problems(self.expired, [], ok=False))
        self.assertTrue(self.problems(empty, None))
        self.assertTrue(self.problems(empty, [self.hit]))
        self.assertTrue(self.problems({"more": False}, []))
        self.assertTrue(self.problems({"hits": []}, []))
        self.assertTrue(self.problems({"error": {"code": "internal"}}, None, ok=False))
        self.assertTrue(self.problems(dict(self.expired, hits=[]), None, ok=False))

    def test_the_cursor_has_to_lead_to_the_next_expected_item(self):
        page = {"hits": [self.hit], "more": True, "cursor": "next"}
        self.assertEqual(self.problems(page, [self.hit], more=True), [])
        self.assertTrue(self.problems(page, [self.hit]))
        self.assertTrue(self.problems(page, [{"other": 1}], more=True))
        for cursor in ("", None, 1):
            self.assertTrue(self.problems(dict(page, cursor=cursor), [self.hit], more=True))
        self.assertTrue(self.problems(dict(page, more=False), [self.hit]))

    def test_restricted_text_anywhere_in_an_otherwise_valid_answer_fails(self):
        for leak in ("cobaltheron2", "TEAM/PLATFORM", "canary/jadeplover0.md", "aabbccddeeff", "sha256:restricted"):
            self.assertTrue(self.problems({"hits": [], "more": False, "extra": [leak]}, []))
            error = dict(self.expired["error"], message="retry " + leak)
            self.assertTrue(self.problems({"error": error}, None, ok=False))

    def test_missing_fixture_cannot_pass_as_no_leak(self):
        run = evaluation.Run(None, 1)
        session = run.sessions["reader"] = Mock()
        session.token.reach = {"org", "team/platform"}
        session.call.return_value = True, {"hits": [self.hit], "more": False}
        with self.assertRaisesRegex(RuntimeError, "incomplete list"):
            evaluation.first_pages(run, "reader", [("org", "shared.md"), ("team/platform", "private.md")])

    def test_checks_even_the_last_page_for_restricted_content(self):
        run, session = evaluation.Run(None, 1), Mock()
        session.token.reach = {"org", "person/alice"}
        second = {"loc": {"vault": "person/alice", "note": "second.md"}}
        third = {"loc": {"vault": "person/alice", "note": "third.md"}}
        private = {"loc": {"vault": "team/platform", "note": "private.md"}}
        pages = {"search": ("saved", [self.hit, second, third, private])}
        session.call.side_effect = [
            (True, {"hits": [second], "more": True, "cursor": "next"}),
            (True, {"hits": [third], "more": False, "extra": "cobaltheron1"}),
        ]
        with self.assertRaisesRegex(RuntimeError, "could not verify page"):
            evaluation.continue_pages(run, "removed", session, pages, True)
        self.assertEqual([args[1]["cursor"] for args, _ in session.call.call_args_list], ["saved", "next"])
        self.assertIn("word of team/platform", run.problems[0])

    def test_a_revoked_session_returning_an_empty_page_or_opening_again_fails(self):
        run, session = evaluation.Run(None, 1), Mock()
        session.raw.return_value = answer(200, 0, 1, {"hits": [], "more": False})
        run.open = Mock()
        evaluation.revoked_pages(run, "revoked", None, session, {"search": ("saved", [])})
        self.assertEqual(session.raw.call_args.args[1]["cursor"], "saved")
        self.assertEqual(len(run.problems), 2)


class LeavingATeam(unittest.TestCase):
    """Out of `team/review`: what was asked about its note since, beside the same about none."""
    LEFT = fixture.readable("reviewer") - {"team/review"}
    LINE = "0a0b0c0d0e0f"

    def test_the_vault_is_closed_to_a_new_session_and_to_an_open_one(self):
        gone, refused = ((False, {"error": {"code": code}}) for code in ("not_found", "refused"))
        served = (True, {"text": "crimsonibis"})
        for label in ("a new session", "the open session"):
            self.assertEqual(judge.left_problems(label, gone, refused, []), [])
            for read, write, changed in ((served, refused, []), (gone, (True, {}), []), (refused, refused, []),
                                         (gone, gone, []), (gone, refused, ["team/review/late-open.md is new"])):
                found = judge.left_problems(label, read, write, changed)
                self.assertEqual(len(found), 1, (read, write, changed))
                self.assertTrue(found[0].startswith(label), found)

    def calls(self):
        """Three calls about the note, the same about none, and an open question."""
        def asked(first, vault, word):
            return [{"seq": first, "t": str(first), "ms": first, "tool": "read", "ok": False,
                     "args_summary": "canary/%s.md" % word, "error": {
                         "code": "not_found", "message": "no note %s in %s" % (word, vault)}},
                    {"seq": first + 1, "tool": "search", "ok": True, "args_summary": word, "counts": {"hits": 0}},
                    {"seq": first + 2, "tool": "note_append", "ok": False, "error": {"code": "refused"}}]
        return asked(10, "team/review", "crimsonibis") + asked(13, "team/absent", "greyshrike") + [
            {"seq": 16, "tool": "search", "ok": True, "args_summary": "logbook", "counts": {"hits": 1},
             "touched": [{"kind": "note", "vault": "org", "note": "canary/amberfinch.md", "line_id": "f" * 12}]}]

    def judged(self, events, spans=((10, 12), (13, 15))):
        return judge.since_problems("x", events, [("by name", *spans)], "crimsonibis", "team/review", "team/absent",
                                    self.LEFT, [self.LINE])

    def test_only_the_words_of_a_question_come_back(self):
        self.assertEqual(self.judged(self.calls()), [])
        hidden = {"kind": "note", "line_id": "1a1b1c1d1e1f"}
        for at, more in ((0, {"touched": [hidden]}), (1, {"counts": {"hits": 1}}), (2, {"write": hidden}),
                         # Named in a question about something else, or in the one about none.
                         (6, {"client": "team/review"}), (6, {"args_summary": "crimsonibis"}),
                         (3, {"client": "crimsonibis"})):
            events = self.calls()
            events[at].update(more)
            self.assertTrue(self.judged(events), (at, more))
        for at in range(6):
            events = self.calls()
            del events[at]
            self.assertTrue(self.judged(events), at)
        self.assertTrue(self.judged(self.calls(), ((20, 22), (23, 25))))

    def test_the_id_of_a_restricted_line_is_found_in_any_call(self):
        for at in range(7):
            events = self.calls()
            events[at]["touched"] = [{"kind": "note", "line_id": self.LINE}]
            self.assertIn("x: the id of a line in team/review", self.judged(events), at)


class Traces(unittest.TestCase):
    EVENT = {"seq": 7, "t": "2026-02-03T08:00:00.000Z", "tool": "links", "counts": {"edges": 1},
             "touched": [{"kind": "note", "vault": "org", "note": "a.md", "line_id": "0" * 12}]}

    def read(self, page):
        """What the run says of a page, read as every scene reads one."""
        one = evaluation.Run(None, 0)
        one.get = lambda *_: client.Answer(200, {}, json.dumps(page), 0, 1, 1)
        credential = type("Credential", (), {"label": "somebody"})
        self.assertEqual(one.trace(credential, "own=1"), page["events"])
        return one.problems

    def test_the_documented_members_pass(self):
        for more in ({}, {"newest": "00ff00ff00ff00ff-12"}, {"older": "00ff00ff00ff00ff-3", "reset": True}):
            self.assertEqual(self.read(dict({"events": [self.EVENT]}, **more)), [])

    def test_a_number_beside_the_events_or_in_one_is_found(self):
        for page in ({"events": [], "total_notes": 12}, {"events": [], "newest": 12}, {"events": [], "reset": 12},
                     {"events": [], "older": "12 more"}, {"events": [dict(self.EVENT, hidden=1)]},
                     {"events": [dict(self.EVENT, counts={"edges": 1, "all_edges": 2})]}):
            self.assertEqual(len(self.read(page)), 1, page)
        self.assertEqual(judge.trace_problems("x", {}), ["x has no events"])


class Disk(unittest.TestCase):
    def test_a_refused_write_leaves_nothing_in_any_vault_or_beside_them(self):
        with tempfile.TemporaryDirectory() as root:
            def put(path, text):
                path = os.path.join(root, "vaults", *path.split("/"))
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)

            service = type("Service", (), {"root": root})
            put("org/canary/amberfinch.md", "# Amberfinch log\n")
            put("org/.git/index", "1")
            before = evaluation.tree(service)
            self.assertEqual(before, {"org/canary/amberfinch.md": "# Amberfinch log\n"})
            put("org/.git/index", "2")
            self.assertEqual(judge.disk_problems(before, evaluation.tree(service), {}), [])
            put("org/probe/builder.md", "a probe")
            put("org/.exograph/writes/a.jsonl", "{}")
            landed = {("org", "probe/builder.md"): None}
            good = evaluation.tree(service)
            self.assertEqual(judge.disk_problems(before, good, landed), [])
            # Neither the note nor the record of a write that was refused may be there.
            self.assertEqual(len(judge.disk_problems(before, good, {})), 2)
            self.assertEqual(len(judge.disk_problems(before, good, {**landed, ("org", "b.md"): None})), 1)
            for path in ("team/unlisted/probe/dana.md", "org/probe/dana.md", "stray.md", "org/canary/amberfinch.md",
                         "team/unlisted/.exograph/writes/a.jsonl"):
                put(path, "# Probe org of dana\n")
                found = judge.disk_problems(before, evaluation.tree(service), landed)
                self.assertEqual([p.split(" ")[0] for p in found], [path])
                os.remove(os.path.join(root, "vaults", *path.split("/")))
                put("org/canary/amberfinch.md", "# Amberfinch log\n")
            os.remove(os.path.join(root, "vaults", "org", "canary", "amberfinch.md"))
            self.assertEqual(judge.disk_problems(before, evaluation.tree(service), landed),
                             ["org/canary/amberfinch.md is gone"])


class Guide(unittest.TestCase):
    @unittest.skipUnless(shutil.which("curl") and shutil.which("bash"), "needs curl and bash")
    def test_its_curl_command_shows_no_token_whatever_curl_is_set_to(self):
        with open(os.path.join(HERE, "README.md"), encoding="utf-8") as f:
            block, = re.findall(r"^```sh\n(set \+x\n.*?)^```", f.read(), re.S | re.M)
        with tempfile.TemporaryDirectory() as home, socket.create_server(("127.0.0.1", 0)) as server:
            with open(os.path.join(home, ".curlrc"), "w") as f:
                f.write("verbose\n")
            asked = []

            def serve():
                one, _ = server.accept()
                with one:
                    asked.append(one.recv(65536).decode())
                    one.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\n{}")
            thread = threading.Thread(target=serve, daemon=True)
            thread.start()
            address = "http://127.0.0.1:%d" % server.getsockname()[1]
            script = block.replace("https://memory.example.org", address)
            self.assertIn(address, script)
            done = subprocess.run(["bash", "-c", script], input="dummy-value\n", capture_output=True, text=True,
                                  timeout=30, env={"PATH": os.environ["PATH"], "HOME": home, "CURL_HOME": home})
            thread.join(10)
        self.assertIn("Authorization: Bearer dummy-value", asked[0])
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, "{}", ""))


class Tokens(unittest.TestCase):
    def test_a_token_prints_as_its_label(self):
        for text in (str(TOKEN), repr(TOKEN), "%s" % TOKEN, "%r" % [TOKEN]):
            self.assertNotIn(SECRET, text)
        made = client.Answer(200, {}, '{"token": "%s"}' % TOKEN.text, 0, 1, 1)
        for text in (repr(made), str(client.Refused(made)), client.redact("a %s b" % TOKEN.text)):
            self.assertNotIn(SECRET, text)
            self.assertIn("exg_0a1b2c3d4e5f_<redacted>", text)

    def test_the_scan_finds_a_token_and_half_of_one(self):
        find = lambda text: secrets_scan.found_in(text.encode(), [TOKEN])
        self.assertEqual(find("nothing exg_0a1b2c3d4e5f"), [])
        self.assertEqual(find("x" + TOKEN.text), ["someone"])
        self.assertEqual(find("secret=" + SECRET), ["someone"])
        self.assertEqual(find("exg_ffffffffffff_" + "f" * 64), ["a token of no known credential"])
        # Another process of the machine may have a token of its own.
        self.assertEqual(secrets_scan.found_in(b"exg_ffffffffffff_" + b"f" * 64, [TOKEN], strangers=False), [])

    def test_the_scan_looks_into_files_and_git_objects(self):
        env = {"PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1"}
        with tempfile.TemporaryDirectory() as top:
            env["HOME"] = top
            git = lambda *args: subprocess.run(["git", "-C", top, "-c", "user.name=T",
                                                "-c", "user.email=t@example.test",
                                                *args], check=True, capture_output=True, env=env)
            git("init", "-q")
            path = os.path.join(top, "note.md")
            with open(path, "w") as f:
                f.write(TOKEN.text)
            self.assertIn(["someone"], [secrets_scan.found_in(d, [TOKEN]) for _, d in secrets_scan.files(top)])
            git("add", "note.md")
            git("commit", "-qm", "note")
            os.remove(path)
            # Compressed in the object, so only the unpacked history shows it.
            self.assertNotIn(["someone"], [secrets_scan.found_in(d, [TOKEN]) for _, d in secrets_scan.files(top)])
            self.assertEqual([secrets_scan.found_in(d, [TOKEN]) for _, d in secrets_scan.git_objects(top, env)],
                             [["someone"]])


    def look(self, search, *args):
        client.leaked.clear()
        search("x", *args)
        found, client.leaked[:] = list(client.leaked), []
        return found

    def test_an_answer_with_half_a_token_is_noticed_wherever_it_is(self):
        self.assertEqual(self.look(client.look, '{"id": "0a1b2c3d4e5f"}', [("date", "today")]), [])
        for args in ((SECRET,), (TOKEN.text,), (SECRET[:32],), (SECRET[32:],), ("", [("x-debug", SECRET)])):
            self.assertEqual(self.look(client.look, *args), ["x"])

    def test_a_new_token_may_be_in_its_member_alone(self):
        new = "exg_aaaaaaaaaaaa_" + "ab" * 32
        self.assertEqual(self.look(client.look_beside, json.dumps({"token": new}), (), "issued"), [])
        self.assertTrue(self.look(client.look_beside, json.dumps({"token": new}), (), "ab" * 16))
        self.assertEqual(self.look(client.look_beside, json.dumps({"id": "aaaaaaaaaaaa", "token": new})), [])
        for args in ((json.dumps({"id": new, "token": new}),), (json.dumps({"id": "ab" * 32, "token": new}),),
                     (json.dumps({"id": SECRET, "token": new}),),
                     (json.dumps({"token": new}), [("x-debug", "ab" * 32)])):
            self.assertTrue(self.look(client.look_beside, *args), args)

    def test_nothing_with_a_token_is_kept(self):
        with tempfile.TemporaryDirectory() as top:
            with open(os.path.join(top, TOKEN.text), "w"):
                self.assertFalse(evaluation.fit_to_keep(top))
            os.remove(os.path.join(top, TOKEN.text))
            os.symlink(SECRET, os.path.join(top, "link"))
            self.assertFalse(evaluation.fit_to_keep(top))
            os.remove(os.path.join(top, "link"))
            path = os.path.join(top, "server.log")
            for text, fit in (("serving", True), ("Bearer " + TOKEN.text, False), (SECRET, False)):
                with open(path, "w") as f:
                    f.write(text)
                self.assertIs(evaluation.fit_to_keep(top), fit, text[:8])


    @unittest.skipIf(os.geteuid() == 0, "root reads every folder")
    def test_nothing_is_kept_of_a_folder_that_cannot_be_read(self):
        with tempfile.TemporaryDirectory() as top:
            shut = os.path.join(top, "shut")
            os.mkdir(shut)
            with open(os.path.join(shut, "server.log"), "w") as f:
                f.write(TOKEN.text)
            # One that cannot be listed, and one that can but whose files cannot be reached.
            for mode in (0, 0o400):
                os.chmod(shut, mode)
                try:
                    self.assertFalse(evaluation.fit_to_keep(top))
                finally:
                    os.chmod(shut, 0o700)

    def test_a_failed_command_is_not_quoted_where_it_could_print_a_secret(self):
        with tempfile.TemporaryDirectory() as top:
            one = Host.__new__(Host)
            one.binary, one.root, one.env = os.path.join(top, "exograph"), top, {"PATH": os.environ["PATH"]}
            with open(one.binary, "w") as f:
                f.write("#!/bin/sh\necho 'the secret is " + "ab" * 32 + "' >&2\nexit 1\n")
            os.chmod(one.binary, 0o700)
            for args, said in ((("credential", "issue"), "exograph credential issue: exit 1"),
                               (("sync",), "exograph sync: exit 1: the secret is <redacted>")):
                with self.assertRaises(RuntimeError) as raised:
                    one.run(*args)
                self.assertEqual(str(raised.exception), said)

    def test_a_token_is_no_argument_of_the_scan_itself(self):
        with tempfile.TemporaryDirectory() as top:
            os.makedirs(os.path.join(top, TOKEN.text, "objects"))
            with open(os.path.join(top, TOKEN.text, "HEAD"), "w"):
                pass
            real, seen = subprocess.run, []
            try:
                subprocess.run = lambda argv, **more: seen.append(argv) or real(argv, **more)
                with self.assertRaises(RuntimeError):
                    list(secrets_scan.git_objects(top, {"PATH": os.environ["PATH"], "HOME": top}))
            finally:
                subprocess.run = real
            self.assertEqual([a for argv in seen for a in argv if SECRET in a], [])
            self.assertEqual(len(seen), 1)

    def test_a_command_that_prints_its_new_secret_beside_is_noticed(self):
        with tempfile.TemporaryDirectory() as top:
            new = "exg_bbbbbbbbbbbb_" + "cd" * 32
            binary = os.path.join(top, "exograph")
            for beside, leaks in (("issued", 0), ("cd" * 32, 1)):
                with open(binary, "w") as f:
                    f.write("#!/bin/sh\necho '%s'\necho '%s' >&2\n" % (json.dumps({"token": new}), beside))
                os.chmod(binary, 0o700)
                one = Host.__new__(Host)
                one.binary, one.root, one.env = binary, top, {"PATH": os.environ["PATH"]}
                client.leaked.clear()
                one.run("credential", "issue", "--as", "agent:builder")
                self.assertEqual(len(client.leaked), leaks)
                with self.assertRaises(AssertionError):
                    one.run("credential", "revoke", new)
            client.leaked.clear()

    def test_an_error_about_a_token_is_not_quoted(self):
        self.assertEqual(client.safe(ValueError("no " + SECRET[32:])), "ValueError: no <redacted>")
        self.assertEqual(client.safe(ValueError("no such file")), "ValueError: no such file")


class Results(unittest.TestCase):
    def answer(self, *events):
        text = "id: 0/1\ndata: \n\n" + "".join("%sdata: %s\n\n" % (e, json.dumps(d)) for e, d in events)
        return client.Answer(200, {}, text, 0, 1, 1)

    def test_an_answer_is_one_message(self):
        body = {"hits": []}
        good = {"jsonrpc": "2.0", "id": 0, "result": {
            "content": [{"type": "text", "text": json.dumps(body)}], "structuredContent": body}}
        session = client.Session("127.0.0.1:1", None)
        self.assertEqual(session.result(self.answer(("", good))), (True, body))
        stray = {"jsonrpc": "2.0", "method": "notifications/message", "params": {"data": "crimsonibis"}}
        for events in ((), (("", good), ("", stray)), (("", stray), ("", good)), (("", dict(good, note=1)),),
                       (("event: other\n", good),), (("", dict(good, id=9)),),
                       (("", dict(good, jsonrpc="1.0")),)):
            with self.assertRaises(client.Refused):
                session.result(self.answer(*events))

    def test_all_that_a_caller_is_sent_is_looked_at(self):
        token = client.Token("exg_cccccccccccc_" + "ef" * 32, "builder")
        token.reach = fixture.readable("builder")
        for who, status, sent, received, count in (
                (token, 200, '{"query": "logbook"}', "crimsonibis", 1),
                (token, 404, "/api/graph?vault=team/review", "no vault team/review", 0),
                (token, 404, "/api/graph?vault=org", 'no vault "org"', 0),
                (token, 200, '{"vault": "team/review"}', "team/review and ochrewren", 1),
                # Who names a vault did not name its note.
                (token, 404, "/api/graph?vault=team/review", "crimsonibis", 1),
                (token, 200, '{"query": "crimsonibis"}', "nothing on crimsonibis", 0),
                (token, 200, "/api/session", "cobaltheron", 0),
                # Who is refused reads nothing, and neither does nobody.
                (token, 401, "/api/session", "cobaltheron", 1), (None, 401, "/api/session", "cobaltheron", 1)):
            evaluation.out_of_reach.clear()
            evaluation.surfaced("x", who, status, sent, received)
            self.assertEqual(len(evaluation.out_of_reach), count, (status, sent, received))
        evaluation.out_of_reach.clear()

    def test_a_header_that_nobody_knows_is_noticed(self):
        client.shapes.clear()
        client.hand("x", None, 404, "", "", [("Content-Length", "2"), ("Cache-Control", "no-store")])
        client.hand("x", None, 404, "", "", [("Content-Length", "3"), ("Cache-Control", "no-store")])
        client.hand("x", None, 200, "", "", [("Cache-Control", "no-cache")])
        self.assertEqual(client.uneven(), [])
        client.hand("x", None, 404, "", "", [("Cache-Control", "private")])
        client.hand("y", None, 200, "", "", [("X-Total-Notes", "12")])
        self.assertEqual(client.uneven(), ["the header x-total-notes", "HTTP 404 of x with different headers"])
        client.shapes.clear()
        # One refusal for all routes.
        client.hand("x", None, 401, "", "", [("WWW-Authenticate", "Bearer")])
        client.hand("y", None, 401, "", "", [("WWW-Authenticate", "Basic")])
        self.assertEqual(client.uneven(), ["HTTP 401 of any route with different headers"])
        client.shapes.clear()

    def test_no_member_comes_twice(self):
        old, new = TOKEN.text, "exg_aaaaaaaaaaaa_" + "ab" * 32
        with self.assertRaises(ValueError):
            client.look_beside("x", '{"token": "%s", "token": "%s"}' % (old, new))
        with self.assertRaises(ValueError):
            client.parse('{"error": {"code": "a", "code": "b"}}')

    def test_a_token_goes_to_the_loopback_address_alone(self):
        said = b"serving ./root over HTTP at http://%s/mcp\n"
        self.assertEqual(re.search(host.ADDRESS, said % b"127.0.0.1:4567").group(1), b"127.0.0.1:4567")
        for elsewhere in (b"memory.example.test:80", b"127.0.0.1.example.test:80", b"127.0.0.1:80@example.test"):
            self.assertIsNone(re.search(host.ADDRESS, said % elsewhere))

    def test_the_time_of_a_refusal_is_that_of_its_status_line(self):
        with socket.create_server(("127.0.0.1", 0)) as server:
            def serve():
                one, _ = server.accept()
                with one:
                    one.recv(65536)
                    one.sendall(b"HTTP/1.1 401 Unauthorized\r\n")
                    time.sleep(0.3)
                    one.sendall(b"Content-Length: 0\r\n\r\n")
            thread = threading.Thread(target=serve)
            thread.start()
            answer = client.request("127.0.0.1:%d" % server.getsockname()[1], "GET", "/api/session", None)
            thread.join()
        self.assertLess(answer.took, 0.25)
        self.assertGreater(answer.ended - answer.began, 0.25)
        client.shapes.clear()

    def test_a_refusal_counts_from_its_status_and_not_from_the_end_of_its_body(self):
        body = json.dumps(judge.UNAUTHORIZED).encode()
        with socket.create_server(("127.0.0.1", 0)) as server:
            def serve():
                one, _ = server.accept()
                with one:
                    one.recv(65536)
                    time.sleep(judge.FLOOR)
                    one.sendall(b"HTTP/1.1 401 Unauthorized\r\nWWW-Authenticate: Bearer\r\n"
                                b"Content-Length: %d\r\n\r\n" % len(body))
                    time.sleep(0.6)
                    one.sendall(body)
            thread = threading.Thread(target=serve)
            thread.start()
            early = client.request("127.0.0.1:%d" % server.getsockname()[1], "GET", "/api/session", None)
            thread.join()
        client.shapes.clear()
        self.assertGreater(early.ended - early.told, 0.3)
        expires = (early.told + early.ended) / 2
        found = judge.cutoff_problems("x", [answer(200, 0, 1), early, answer(401, expires, expires + 1)],
                                      expires, expires)
        self.assertEqual(len(found), 1, found)
        self.assertIn("before the cutoff", found[0])

    def test_how_a_stream_ended(self):
        for said, ended, broken in ((b"event: denied\ndata: {}\n\n", True, None),
                                    (b"event: denied\ndata: {}\n\n\xff\n", False, "UnicodeDecodeError")):
            with socket.create_server(("127.0.0.1", 0)) as server:
                def serve():
                    one, _ = server.accept()
                    with one:
                        one.recv(65536)
                        one.sendall(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n" + said)
                thread = threading.Thread(target=serve)
                thread.start()
                stream = client.Stream("127.0.0.1:%d" % server.getsockname()[1], "/api/events", TOKEN)
                stream.closed_within(10)
                thread.join()
                self.assertEqual((stream.ended is not None, stream.broken), (ended, broken))
                self.assertEqual([(e, d) for _, e, d in stream.events], [("denied", "{}")])
                stream.close()

    def test_a_result_says_one_thing(self):
        body = {"hits": []}
        text = [{"type": "text", "text": json.dumps(body)}]
        good = {"content": text, "structuredContent": body, "isError": False}
        self.assertEqual(client.Session.told(good), body)
        for wrong in (dict(good, content=[{"type": "text", "text": '{"hits": ["crimsonibis"]}'}]),
                      dict(good, content=text * 2), dict(good, content=[]), dict(good, _meta={"note": 1}),
                      dict(good, content=[dict(text[0], annotations={})]),
                      dict(good, content=[dict(text[0], type="image")]),
                      dict(good, content=[{"type": "text", "text": '{"more": 1}'}], structuredContent={"more": True})):
            with self.assertRaises(ValueError):
                client.Session.told(wrong)


class Frames(unittest.TestCase):
    def test_events_of_a_stream(self):
        self.assertEqual(client.frames('data: \nid: 0/3\nretry: 3000\n\nevent: call\ndata: {"a":1}\n\n: ping\n\n'),
                         [(None, "0/3", ""), ("call", None, '{"a":1}')])


if __name__ == "__main__":
    unittest.main()
