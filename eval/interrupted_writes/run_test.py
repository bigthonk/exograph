#!/usr/bin/env python3
"""Checks the evaluation itself: python3 eval/interrupted_writes/run_test.py. No binary."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import durable  # noqa: E402
import run  # noqa: E402

HEAD = "# Log\n\n## Observations\n\n"
NOTE, WRITES = "team/dock/berths/log.md", "team/dock/.exograph/writes/2026-12/"
PRIVATE = "person/alice/.exograph/writes/2026-12/"
ALICE = {"team/dock", "person/alice"}


def line(text, author="0a0a0a0a", name="pilot", day="2026-12-23"):
    return "- [decision] %s #stated (by:%s@%s %s) src:[[Tide table]] @m1 (2026-12-01)" % (text, name, author, day)


def content(*texts):
    return (HEAD + "".join(line(t) + "\n" for t in texts)).encode()


def entry(n, before, after, *texts, session="aaaaaaaaaaaa"):
    """The nth entry of the log: `before` and `after` are what the note held, or None."""
    return {"id": "%s.%d" % (session, n), "order": n, "vault": "team/dock", "note": "berths/log.md", "author": "0a0a0a0a",
            "before": before and durable.checksum(before), "after": durable.checksum(after),
            "lines": [line(t) for t in texts], "served": {"notes": []}}


def files(held, *entries):
    """The vault with this note, this log and the author's record."""
    out = {WRITES + "aaaaaaaaaaaa.jsonl": b"".join(json.dumps(e).encode() + b"\n" for e in entries),
           "team/dock/.exograph/authors/0a0a0a0a.md": b"---\n"}
    if held is not None:
        out[NOTE] = held
    return out


class Files(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def expected(self, held, reach=ALICE):
        with tempfile.TemporaryDirectory(dir=self.dir.name) as root:
            durable.lay(root, held)
            self.assertEqual(durable.files(root), held)
            return durable.expected(root, "team/dock", "berths/log.md", reach, ["ferry"])

    def credit(self, *held):
        return [(n, ident) for n, _, ident, _ in self.expected(files(*held))["lines"]]

    # -- which entries landed --

    def test_an_entry_alone_is_no_line(self):
        one, two = content("a"), content("a", "ferry")
        got = self.expected(files(one, entry(1, None, one, "a"), entry(2, one, two, "ferry")))
        self.assertEqual([x[2] for x in got["lines"]], ["aaaaaaaaaaaa.1"])
        self.assertEqual((got["found by search"], got["lines counted by status"]), ({"ferry": []}, 1))
        got = self.expected(files(None, entry(1, None, one, "a")))
        self.assertEqual((got["checksum"], got["text"], got["lines"]), (None, None, []))

    def test_a_repeat_with_the_same_line_gets_the_credit(self):
        one, two = content("a"), content("a", "ferry")
        self.assertEqual(self.credit(two, entry(1, None, one, "a"), entry(2, one, two, "ferry"), entry(3, one, two, "ferry")),
                         [(5, "aaaaaaaaaaaa.1"), (6, "aaaaaaaaaaaa.3")])

    def test_another_write_landed_in_between(self):
        a, b, c = content("a"), content("a", "b"), content("a", "b", "ferry")
        self.assertEqual(self.credit(c, entry(1, None, a, "a"), entry(2, a, content("a", "ferry"), "ferry"),
                                     entry(3, a, b, "b"), entry(4, b, c, "ferry")),
                         [(5, "aaaaaaaaaaaa.1"), (6, "aaaaaaaaaaaa.3"), (7, "aaaaaaaaaaaa.4")])

    def test_identical_lines_are_a_write_each(self):
        one, two = content("ferry"), content("ferry", "ferry")
        got = self.expected(files(two, entry(1, None, one, "ferry"), entry(2, one, two, "ferry")))
        self.assertEqual([x[2] for x in got["lines"]], ["aaaaaaaaaaaa.1", "aaaaaaaaaaaa.2"])
        self.assertEqual(got["found by search"], {"ferry": [5, 6]})
        # A third that did not land adds nothing, though its words are there twice.
        self.assertEqual(self.credit(two, entry(1, None, one, "ferry"), entry(2, one, two, "ferry"),
                                     entry(3, two, content(*["ferry"] * 3), "ferry")),
                         [(5, "aaaaaaaaaaaa.1"), (6, "aaaaaaaaaaaa.2")])

    def test_what_no_entry_explains_is_an_error(self):
        one = content("a")
        for held, entries in ((one + b"\nBy hand.\n", [entry(1, None, one, "a")]),      # an edit
                              (one, [entry(1, None, one, "b")]),                        # another line
                              (one, [])):
            with self.assertRaises(ValueError):
                self.expected(files(held, *entries))
        held = files(one, entry(1, None, one, "a"))
        del held["team/dock/.exograph/authors/0a0a0a0a.md"]
        with self.assertRaisesRegex(ValueError, "no record"):
            self.expected(held)

    def test_evidence_is_what_the_reader_may_read(self):
        one = content("a")
        e = entry(1, None, one, "a")
        e["served"]["notes"] = [{"vault": "team/dock", "path": "x.md", "checksum": "c1"}]
        held = files(one, e)
        held[PRIVATE + "aaaaaaaaaaaa.jsonl"] = json.dumps(
            {"write": e["id"], "vault": "team/dock", "notes": [{"path": "p.md", "checksum": "c2", "at": 1}]}).encode() + b"\n"
        shared = (5, "team/dock", "x.md", "c1")
        self.assertEqual(self.expected(held)["evidence"], [(5, "person/alice", "p.md", "c2"), shared])
        self.assertEqual(self.expected(held, {"team/dock"})["evidence"], [shared])

    # -- the states of a write --

    def write(self):
        """The files before and after a write by a new author that also leaves a read line."""
        one, two = content("a"), content("a", "ferry")
        before = files(one, entry(1, None, one, "a"))
        e = entry(2, one, two, "ferry", session="bbbbbbbbbbbb")
        return before, {**before, NOTE: two, WRITES + "bbbbbbbbbbbb.jsonl": json.dumps(e).encode() + b"\n",
                        PRIVATE + "bbbbbbbbbbbb.jsonl": b'{"write": "bbbbbbbbbbbb.2"}\n',
                        "team/dock/.exograph/authors/0b0b0b0b.md": b"---\n"}

    def cut(self, before, after):
        return durable.cuts(before, after, "team/dock", "berths/log.md")

    def test_the_states_come_in_the_order_of_the_steps(self):
        before, after = self.write()
        cuts = self.cut(before, after)
        self.assertEqual(len(cuts), 10)
        self.assertEqual({**before, **cuts[-1][1]}, after)
        reached = [durable.reached(before, {**before, **c}, "team/dock", "berths/log.md") for _, c in cuts]
        self.assertEqual(reached, ["nothing"] * 2 + ["author record"] * 3 + ["log entry"] * 2 + ["read line"] * 2 + ["note"])
        temporary = [p for _, c in cuts for p in c if durable.TEMPORARY.match(os.path.basename(p))]
        self.assertEqual([os.path.basename(p) for p in temporary],
                         [".0b0b0b0b.md.author-0123456789abcdef.tmp", ".log.md.bbbbbbbbbbbb-0123456789abcdef.tmp"])
        for name, changed in cuts[:-1]:
            self.assertNotIn(NOTE, changed, name)

    def test_a_known_author_leaves_no_record(self):
        before, after = self.write()
        before["team/dock/.exograph/authors/0b0b0b0b.md"] = b"---\n"
        self.assertEqual([n for n, _ in self.cut(before, after)][:2], ["nothing", "half a log entry"])

    def test_a_write_that_did_something_else(self):
        before, after = self.write()
        without = {p: c for p, c in after.items() if not p.startswith(PRIVATE)}
        for other in ({**after, "team/dock/other.md": b"x"}, {**after, NOTE: b"rewritten"}, without):
            with self.assertRaises(ValueError):
                self.cut(before, other)

    def test_steps_out_of_order(self):
        before, after = self.write()
        log = WRITES + "bbbbbbbbbbbb.jsonl"
        for now in ({**before, NOTE: after[NOTE]},                              # the note before its entry
                    {p: c for p, c in after.items() if p != log},               # no entry at all
                    {**after, log: after[log][:-9]},                            # a cut entry, and more after it
                    {**after, NOTE: after[NOTE][:-9]},                          # a cut note
                    {**before, "team/dock/other.md": b"x"}):
            with self.assertRaises(ValueError):
                durable.reached(before, now, "team/dock", "berths/log.md")


# ---- the client's rule ----

SENT = {"vault": "team/dock", "note": "berths/log.md", "expected_checksum": durable.checksum(content("a")),
        "observations": [run.observation("ferry")]}
STALE = {"error": {"code": "stale_checksum", "checksum": "x"}}


class Vault:
    """A client whose note is `(texts, write ids)`. Its appends give `answers` in turn: an
    error, or a (texts, ids) that the note becomes and the error the client gets."""

    def __init__(self, note, *answers):
        self.note, self.answers, self.sent = note, list(answers), []

    def look(self, note):
        if self.note is None:
            return None
        texts, idents = self.note
        rows = [t if t.startswith("- ") else line(t) for t in texts]
        held = (HEAD + "".join(r + "\n" for r in rows))
        return {"text": held, "loc": {"checksum": durable.checksum(held.encode())},
                "lines": [{"loc": {"lines": [5 + i, 5 + i], "line_id": "id of " + texts[i]}, **({"write_id": x} if x else {})}
                          for i, x in enumerate(idents)]}

    def call(self, tool, args):
        if tool == "status":
            return True, {"author": {"actor": "agent:pilot", "id": "not looked at"}}
        self.sent.append(args)
        answer = self.answers.pop(0) if self.answers else None
        if isinstance(answer, tuple):
            self.note, answer = answer
        return (False, answer) if answer else (True, {"write_id": "new.%d" % len(self.sent)})


class Rule(unittest.TestCase):
    def setUp(self):
        ids = {None: "0a0a0a0a", "m": "0e0e0e0e"}
        mock = unittest.mock.patch.object(run.session, "author_id", lambda author: ids[author.get("model")])
        mock.start()
        self.addCleanup(mock.stop)

    def settle(self, vault, seen=("w.1",), sent=SENT):
        return run.reconcile(vault, sent, set(seen)), vault.sent

    def test_nothing_changed_so_the_same_call_goes_again(self):
        self.assertEqual(self.settle(Vault((["a"], ["w.1"]))), (("landed", "new.1"), [SENT]))

    def test_the_line_is_found_and_nothing_is_sent(self):
        yesterday = line("ferry", day="2026-12-22")
        for text in ("ferry", yesterday):
            self.assertEqual(self.settle(Vault((["a", text], ["w.1", "lost.1"]))), (("found", "lost.1"), []))

    def test_words_that_were_there_before_prove_nothing(self):
        sent = dict(SENT, expected_checksum=durable.checksum(content("ferry")))
        self.assertEqual(self.settle(Vault((["ferry"], ["w.1"])), sent=sent), (("landed", "new.1"), [sent]))
        # Nor do they when someone else wrote since, nor the same words by another actor.
        others = line("ferry", "0c0c0c0c", "crane")
        for texts in (["ferry", "b"], ["ferry", others]):
            (end, _), [again] = self.settle(Vault((texts, ["w.1", "w.2"])), sent=sent)
            self.assertEqual((end, again), ("landed", dict(sent, expected_checksum=again["expected_checksum"])))
            self.assertNotEqual(again, sent)

    def test_two_new_lines_alike_are_for_a_person(self):
        self.assertEqual(self.settle(Vault((["a", "ferry", "ferry"], ["w.1", "x.1", "y.1"]))), (("ambiguous", None), []))

    def test_one_like_it_by_another_author_id_is_for_a_person(self):
        self.assertEqual(self.settle(Vault((["a", line("ferry", "0d0d0d0d")], ["w.1", "x.1"]))), (("ambiguous", None), []))

    def test_the_model_of_the_call_is_part_of_the_author(self):
        sent, note = dict(SENT, model="m"), (["a", line("ferry", "0e0e0e0e")], ["w.1", "lost.1"])
        self.assertEqual(self.settle(Vault(note), sent=sent), (("found", "lost.1"), []))
        self.assertEqual(self.settle(Vault(note)), (("ambiguous", None), []))

    def test_lines_that_no_write_explains(self):
        # One that was there before says nothing; a new one may be the write, changed by hand.
        self.assertEqual(self.settle(Vault((["a", "typed", "ferry"], ["w.1", None, "lost.1"])), ("w.1", "id of typed")),
                         (("found", "lost.1"), []))
        (end, _), sent = self.settle(Vault((["a", "typed", "b"], ["w.1", None, "w.2"])), ("w.1", "id of typed"))
        self.assertEqual((end, len(sent)), ("landed", 1))
        for texts in (["a", "fairy"], ["a", "ferry"]):
            self.assertEqual(self.settle(Vault((texts, ["w.1", None]))), (("ambiguous", None), []))

    def test_the_first_call_lands_while_the_second_waits(self):
        vault = Vault((["a"], ["w.1"]), (((["a", "ferry"]), ["w.1", "lost.1"]), STALE))
        self.assertEqual(self.settle(vault), (("found", "lost.1"), [SENT]))

    def test_a_new_note(self):
        sent = dict({k: v for k, v in SENT.items() if k != "expected_checksum"}, title="Log", type="log")
        exists = {"error": {"code": "invalid_argument", "field": "title"}}
        self.assertEqual(self.settle(Vault(None), (), sent), (("landed", "new.1"), [sent]))
        self.assertEqual(self.settle(Vault((["ferry"], ["lost.1"])), (), sent), (("found", "lost.1"), []))
        (end, _), calls = self.settle(Vault(None, ((["b"], ["w.1"]), exists)), (), sent)
        self.assertEqual((end, calls[0], set(calls[1])), ("landed", sent, set(SENT)))

    def test_a_call_that_the_rule_cannot_settle(self):
        [one] = SENT["observations"]
        [source] = one["sources"]
        for sent in (dict(SENT, relations=[]), {k: v for k, v in SENT.items() if k != "observations"},
                     *(dict(SENT, observations=x) for x in (
                         [one, one], [dict(one, anchors=["x"])], [dict(one, category="superseded")],
                         [{k: v for k, v in one.items() if k != "sources"}], [dict(one, sources=[source, source])],
                         *([dict(one, text=x)] for x in ("ferry  now", "ferry @x", "code://ferry")),
                         *([dict(one, sources=[dict(source, **x)])] for x in (
                             {"at": "p.4"}, {"at": "2026-12-01"}, {"title": "Tide  table"}))))):
            vault = Vault((["a", "b"], ["w.1", "w.2"]))
            with self.assertRaisesRegex(ValueError, "not a call that this rule"):
                self.settle(vault, sent=sent)
            self.assertEqual(vault.sent, [])

    def test_a_note_that_is_gone(self):
        with self.assertRaisesRegex(RuntimeError, "is gone"):
            self.settle(Vault(None))

    def test_it_ends(self):
        self.assertEqual(self.settle(Vault((["a"], ["w.1"]), *[STALE] * 9))[0], ("gave up", None))
        with self.assertRaises(RuntimeError):
            self.settle(Vault((["a"], ["w.1"]), {"error": {"code": "refused"}}))


class Receipt(unittest.TestCase):
    """A receiver has the previous acknowledgement and the next request, never its reply."""

    def setUp(self):
        self.prior = {"vault": run.VAULT, "note": run.LOG, "checksum": SENT["expected_checksum"],
                      "author": {"actor": "agent:pilot", "id": "0a0a0a0a"}, "write_id": "aaaaaaaaaaaa.1",
                      "written": [{"line": 5, "line_id": durable.line_id(line("a"))}]}
        self.correct(run.NEW)

    def correct(self, note):
        self.notes = {}
        ident = durable.line_id(line("ferry"))
        correction = line("Use berth five [[Log#^%s]]" % ident).replace("[decision]", "[supersedes]")
        correction = correction.replace("2026-12-01", "2026-12-02")
        original = [line("a"), line("ferry")]
        if note == run.LOG:
            _, self.old, self.new = self.note(run.LOG, original + [correction])
        else:
            self.old = self.note(run.LOG, original)[-1]
            self.new = self.note(note, [correction])[0]
        self.new.update(category="supersedes", valid={"from": "2026-12-02"}, pointers=[
            {"type": "supersedes", "target": "Log", "line_id": ident, "resolved": True}])
        self.old["valid"]["to"] = "2026-12-02"
        self.old["superseded_by"] = [self.new["loc"]]
        self.notes[run.LOG]["superseded"] = [{"line": 6, "by": [self.new["loc"]]}]

    def note(self, note, rows):
        text = HEAD + "".join(r + "\n" for r in rows)
        loc = {"vault": run.VAULT, "note": note, "checksum": durable.checksum(text.encode())}
        session = "aaaaaaaaaaaa" if note == run.LOG else "bbbbbbbbbbbb"
        lines = [{"loc": dict(loc, lines=[n, n], line_id=durable.line_id(row)),
                  "write_id": "%s.%d" % (session, n - 4), "author": self.prior["author"],
                  "category": "decision", "valid": {"from": "2026-12-01"}}
                 for n, row in enumerate(rows, 5)]
        self.notes[note] = {"vaults": [run.VAULT], "loc": loc, "text": text, "truncated": False, "lines": lines}
        return lines

    def verify(self):
        return run.receipt(self.notes.get, self.prior, SENT)

    def test_the_two_citations_are_different(self):
        self.assertEqual(self.verify(), {"delivery": "delivered", "action": "use correction",
                                         "original": dict(self.old["loc"], write_id="aaaaaaaaaaaa.2"),
                                         "current": dict(self.new["loc"], write_id="bbbbbbbbbbbb.1")})

    def test_same_note_uses_the_new_checksum_for_both_citations(self):
        before = self.old["loc"]["checksum"]
        self.correct(run.LOG)
        after = self.notes[run.LOG]["loc"]["checksum"]
        self.assertNotEqual(before, after)
        read = unittest.mock.Mock(side_effect=self.notes.get)
        got = run.receipt(read, self.prior, SENT)
        read.assert_called_once_with(run.LOG)
        self.assertEqual((got["delivery"], got["action"]), ("delivered", "use correction"))
        self.assertEqual([got[k]["checksum"] for k in ("original", "current")], [after, after])
        self.assertEqual([got[k]["lines"] for k in ("original", "current")], [[6, 6], [7, 7]])

    def test_words_author_and_line_id_cannot_identify_the_write(self):
        for other in ("bbbbbbbbbbbb.2", "aaaaaaaaaaaa.3", None):
            self.old["write_id"] = other
            self.assertEqual(self.verify(), {"delivery": "unknown", "action": "withhold"})
        self.old["write_id"] = "aaaaaaaaaaaa.2"
        self.notes[run.LOG]["lines"].append(self.old)
        self.assertEqual(self.verify(), {"delivery": "unknown", "action": "withhold"})

    def test_no_answer_is_not_a_negative_answer(self):
        self.note(run.LOG, [line("a")])
        self.assertEqual(self.verify(), {"delivery": "undelivered", "action": "withhold"})
        full = self.notes[run.LOG]
        for body in (None, dict(full, truncated=True), dict(full, vaults=[]), dict(full, lines=[]),
                     dict(full, text=""), dict(full, cut=True)):
            self.notes[run.LOG] = body
            self.assertEqual(self.verify(), {"delivery": "unknown", "action": "withhold"})

    def test_both_sides_of_the_handoff_must_match(self):
        unknown = {"delivery": "unknown", "action": "withhold"}
        without_vault = {k: v for k, v in self.prior.items() if k != "vault"}
        for prior in (None, {}, without_vault, dict(self.prior, write_id="bbbbbbbbbbbb.1"), dict(self.prior, written=[]),
                      dict(self.prior, checksum="stale"), dict(self.prior, author={})):
            self.assertEqual(run.receipt(self.notes.get, prior, SENT), unknown)
        changed = dict(SENT, observations=[run.observation("different")])
        self.assertEqual(run.receipt(self.notes.get, self.prior, changed), unknown)
        self.old["author"] = dict(self.prior["author"], id="0b0b0b0b")
        self.assertEqual(self.verify(), unknown)

    def test_index_unavailable_at_either_read(self):
        for answers, delivery in (([run.NotIndexed()], "unknown"),
                                  ([self.notes[run.LOG], run.NotIndexed()], "delivered")):
            got = run.receipt(unittest.mock.Mock(side_effect=answers), self.prior, SENT)
            self.assertEqual((got["delivery"], got["action"]), (delivery, "withhold"))
            self.assertNotIn("current", got)

    def test_a_missing_or_stale_correction_never_revives_the_old_line(self):
        held = {"delivery": "delivered", "action": "withhold",
                "original": dict(self.old["loc"], write_id="aaaaaaaaaaaa.2")}
        body = self.notes.pop(run.NEW)
        self.assertEqual(self.verify(), held)
        for change in ({"pointers": []}, {"pointers": [dict(self.new["pointers"][0], resolved=False)]},
                       {"loc": dict(self.new["loc"], checksum="stale")}, {"write_id": None},
                       {"valid": {"from": "2026-12-01", "to": "2026-12-03"}},
                       {"superseded_by": [self.old["loc"]]}):
            self.notes[run.NEW] = dict(body, lines=[dict(self.new, **change)])
            self.assertEqual(self.verify(), held)
        self.notes[run.NEW] = body
        self.old["superseded_by"] = [self.new["loc"]] * 2
        self.assertEqual(self.verify(), held)
        self.old["superseded_by"] = []
        self.assertEqual(self.verify(), held)
        self.old["superseded_by"] = [self.new["loc"]]
        del self.notes[run.LOG]["superseded"]
        self.assertEqual(self.verify(), held)

    def test_no_lookup_across_vaults(self):
        self.new["loc"]["vault"] = run.PRIVATE
        read = unittest.mock.Mock(side_effect=self.notes.get)
        result = run.receipt(read, self.prior, SENT)
        read.assert_called_once_with(run.LOG)
        self.assertEqual(result["action"], "withhold")
        self.assertNotIn(run.PRIVATE, json.dumps(result))


class Report(unittest.TestCase):
    def test_a_server_that_does_not_work_fails(self):
        with tempfile.TemporaryDirectory() as d:
            binary = os.path.join(d, "exograph")
            with open(binary, "w") as f:
                f.write("#!/bin/sh\n[ \"$1\" = --version ]\n")
            os.chmod(binary, 0o755)
            out = os.path.join(d, "report.json")
            done = subprocess.run([sys.executable, os.path.join(HERE, "run.py"), "--binary", binary, "--out", out],
                                  capture_output=True, text=True, timeout=60)
            self.assertEqual((done.returncode, done.stdout.split("\n")[-2]), (1, "FAIL"), done.stderr)
            with open(out) as f:
                self.assertTrue(json.load(f)["parts"][0]["problems"])
            done = subprocess.run([sys.executable, os.path.join(HERE, "run.py"), "--binary", binary + "-not"],
                                  capture_output=True, text=True, timeout=60)
            self.assertEqual((done.returncode, done.stdout.split("\n")[-2]), (1, "FAIL"), done.stderr)

    def test_what_a_reader_is_told_is_compared_field_by_field(self):
        with tempfile.TemporaryDirectory() as root:
            one = content("a")
            durable.lay(root, files(one, entry(1, None, one, "a")))
            e = run.Evaluation("", root, 0, 0)
            client = type("Client", (), {"who": {"reach": ALICE}})
            observe, run.observe = run.observe, lambda *_: got
            self.addCleanup(setattr, run, "observe", observe)
            right = durable.expected(root, run.VAULT, run.LOG, ALICE, run.WORDS)
            got = right
            self.assertEqual(e.differs(client, root, run.LOG, "now"), [])
            client.call = lambda *_: (True, {"hits": []})
            [problem, *_] = e.differs(client, root, run.LOG, "now", "beacon")
            self.assertIn("never saw the files", problem)
            for field in right:
                got = dict(right, **{field: "wrong"})
                [problem] = e.differs(client, root, run.LOG, "now")
                self.assertTrue(problem.startswith("now: %s: 'wrong'" % field), problem)


if __name__ == "__main__":
    unittest.main()
