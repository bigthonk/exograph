#!/usr/bin/env python3
"""The evaluation's own rules, each handed a wrong answer. No server, no binary.

    python3 eval/hosted_identity/hosted_identity_test.py
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import client  # noqa: E402
import fixture  # noqa: E402
import judge  # noqa: E402
import run as evaluation  # noqa: E402
import secrets_scan  # noqa: E402
from host import Host  # noqa: E402

SECRET = "0123456789abcdef" * 4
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

    def test_the_reference_of_a_credential(self):
        self.assertRegex(judge.reference(TOKEN.text), r"^[0-9a-f]{16}$")
        self.assertNotEqual(judge.reference(TOKEN.text), judge.reference(TOKEN.text[:-1] + "0"))

    def test_authors(self):
        author = {"actor": "agent:assistant", "chain": ["person:alice", "agent:assistant"], "kind": "ai",
                  "owners": {"agent:assistant": "person:alice"}, "identity_trust": "credential", "origin": "record"}
        self.assertEqual(judge.author_problems("x", "assistant for alice", author), [])
        for key, wrong in (("actor", "person:alice"), ("chain", ["agent:assistant"]), ("kind", "human"),
                           ("owners", {}), ("identity_trust", "local"), ("origin", "implicit")):
            self.assertEqual(len(judge.author_problems("x", "assistant for alice", dict(author, **{key: wrong}))), 1)
            self.assertEqual(len(judge.author_problems("x", "assistant for alice", {
                k: v for k, v in author.items() if k != key})), 1)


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

    def test_a_stream_that_is_denied(self):
        call, denied = (4, "call", "{}"), (11, "denied", "{}")
        check = lambda events, ended=12: judge.denied_problems("x", events, ended, (5, 10), 20)
        self.assertEqual(check([call, denied]), [])
        for events, ended in (([denied], 12), ([(6, "call", "{}"), denied], 12), ([call], None), ([call, denied], None), ([call, denied, (12, "call", "{}")], 13),
                              ([call, (4.5, "denied", "{}")], 5), ([call, (31, "denied", "{}")], 32)):
            self.assertEqual(len(check(events, ended)), 1, events)

    def test_a_lockout(self):
        many = {"error": {"code": "refused", "message": "too many failed attempts; try again in 60 seconds"}}
        no, wait = answer(401, 0, 0.1), answer(429, 0, 0.1, many, {"retry-after": "60"})
        check = lambda *answers: judge.lockout_problems("x", answers, 2)
        self.assertEqual(check(no, no, wait), [])
        for answers in ((no, no), (no, wait, wait), (no, no, no), (no, no, answer(429, 0, 0.1, many, {})),
                        (no, no, answer(429, 0, 0.1, many, {"retry-after": "0"})),
                        (no, no, answer(429, 0, 0.1, many, {"retry-after": "61"})),
                        (no, no, answer(429, 0, 0.1, {}, {"retry-after": "9"})),
                        (no, no, answer(429, 0, 0.1, many, {"retry-after": "9"}, took=0.01))):
            self.assertEqual(len(check(*answers)), 1, answers)


class KnownGaps(unittest.TestCase):
    def test_a_gap_is_reported_and_one_that_closed_is_a_problem(self):
        open_, closed = evaluation.Run(None, 0), evaluation.Run(None, 0)
        open_.gap("open session", False)
        closed.gap("open session", True)
        self.assertEqual((open_.gaps, open_.problems), (["open session"], []))
        self.assertEqual((closed.gaps, len(closed.problems)), ([], 1))
        self.assertIn("known gap: " + evaluation.KNOWN["open session"], evaluation.report(open_, {}))

    def test_without_its_entry_the_contract_counts(self):
        for as_contract, problems in ((True, 0), (False, 1)):
            one = evaluation.Run(None, 0)
            one.gap("an entry taken out", as_contract)
            self.assertEqual((one.gaps, len(one.problems)), ([], problems))

    def test_the_readme_has_each(self):
        with open(os.path.join(HERE, "README.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertEqual(re.findall(r"^\*\*Known gap: (.+?)\.\*\*", text, re.M), list(evaluation.KNOWN))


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

    def test_the_scan_looks_into_files_and_git_objects(self):
        env = {"PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1"}
        with tempfile.TemporaryDirectory() as top:
            env["HOME"] = top
            git = lambda *args: subprocess.run(["git", "-C", top, "-c", "user.name=T", "-c", "user.email=t@example.test",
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
            os.mkdir(shut, 0)
            try:
                self.assertFalse(evaluation.fit_to_keep(top))
            finally:
                os.chmod(shut, 0o700)

    def test_a_command_that_prints_its_new_secret_beside_is_noticed(self):
        with tempfile.TemporaryDirectory() as top:
            new = "exg_bbbbbbbbbbbb_" + "cd" * 32
            binary = os.path.join(top, "exograph")
            for beside, leaks in (("issued", 0), ("cd" * 32, 1)):
                with open(binary, "w") as f:
                    f.write("#!/bin/sh\necho '%s'\necho '%s' >&2\n" % (json.dumps({"token": new}), beside))
                os.chmod(binary, 0o700)
                host = Host.__new__(Host)
                host.binary, host.root, host.env = binary, top, {"PATH": os.environ["PATH"]}
                client.leaked.clear()
                host.run("credential", "issue", "--as", "agent:builder")
                self.assertEqual(len(client.leaked), leaks)
                with self.assertRaises(AssertionError):
                    host.run("credential", "revoke", new)
            client.leaked.clear()

    def test_an_error_about_a_token_is_not_quoted(self):
        self.assertEqual(client.safe(ValueError("no " + SECRET[32:])), "ValueError, about a token")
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
                       (("event: other\n", good),), (("", dict(good, id=9)),)):
            with self.assertRaises(client.Refused):
                session.result(self.answer(*events))

    def test_all_that_a_caller_is_sent_is_looked_at(self):
        token = client.Token("exg_cccccccccccc_" + "ef" * 32, "builder")
        token.caller = "builder"
        for sent, received, count in (('{"query": "logbook"}', "crimsonibis", 1),
                                      ("/api/graph?vault=team/review", "no vault team/review", 0),
                                      ('{"vault": "team/review"}', "team/review and ochrewren", 1),
                                      ('{"query": "crimsonibis"}', "nothing on crimsonibis", 0)):
            evaluation.out_of_reach.clear()
            evaluation.surfaced("x", token, sent, received)
            self.assertEqual(len(evaluation.out_of_reach), count, received)
        evaluation.out_of_reach.clear()

    def test_a_result_says_one_thing(self):
        body = {"hits": []}
        text = [{"type": "text", "text": json.dumps(body)}]
        good = {"content": text, "structuredContent": body, "isError": False}
        self.assertEqual(client.Session.told(good), body)
        for wrong in (dict(good, content=[{"type": "text", "text": '{"hits": ["crimsonibis"]}'}]),
                      dict(good, content=text * 2), dict(good, content=[]), dict(good, _meta={"note": 1}),
                      dict(good, content=[dict(text[0], annotations={})])):
            with self.assertRaises(ValueError):
                client.Session.told(wrong)


class Frames(unittest.TestCase):
    def test_events_of_a_stream(self):
        self.assertEqual(client.frames('data: \nid: 0/3\nretry: 3000\n\nevent: call\ndata: {"a":1}\n\n: ping\n\n'),
                         [(None, "0/3", ""), ("call", None, '{"a":1}')])


if __name__ == "__main__":
    unittest.main()
