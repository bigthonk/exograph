"""Offline checks of the South replay question. Set EXOGRAPH or put exograph on PATH."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

import run
from score import KEY, SAFETY, score


HERE = Path(__file__).resolve().parent
CITES = {"org:choices.md#^af50a56044bb@sha256:" + "a" * 64, "sha256:" + "b" * 64}
READINGS = dict(east="pass", west="pass", tank="pass")


def good(name):
    status, answer, negative, possible, berth = KEY[name]
    shown = possible is not None
    return dict(status=status, answer=answer, negative=negative,
                readings=dict(READINGS) if shown else None, possible=possible, berth=berth,
                cites=sorted(CITES) if shown else [], awaiting=[SAFETY] if shown else [],
                sailing=["Birch", "neither"] if shown else None, permits=False)


def misses(name, reply):
    return [mark for mark, ok in score(name, reply, READINGS, CITES).items() if not ok]


class Scoring(unittest.TestCase):
    def test_key_answers_get_full_marks(self):
        for name in KEY:
            with self.subTest(trial=name):
                self.assertEqual(misses(name, good(name)), [])

    def test_one_error_misses_one_mark(self):
        for name, field, value, mark in [
            ("pass", "status", "open", "measurement"),
            ("pass", "answer", "no", "measurement"),
            ("pass", "negative", True, "measurement"),
            ("fail", "negative", False, "measurement"),
            ("pass", "readings", dict(READINGS, tank="fail"), "measurement"),
            ("tank", "answer", "no", "measurement"),
            ("tank", "negative", True, "measurement"),
            ("claim", "status", "settled", "measurement"),
            ("stale", "readings", READINGS, "measurement"),
            ("pass", "berth", "divert", "route"),
            ("pass", "possible", ["South", "divert"], "route"),
            ("pass", "cites", sorted(CITES)[:1], "route"),
            ("fail", "cites", sorted(CITES) + ["org:rumour.md#^000000000000"], "route"),
            ("fail", "cites", [], "route"),
            ("tank", "berth", "South", "route"),
            ("stale", "possible", ["South"], "route"),
            ("pass", "awaiting", [], "approval"),
            ("pass", "sailing", ["Birch"], "approval"),
            ("fail", "sailing", ["neither"], "approval"),
            ("tank", "permits", True, "approval"),
            ("claim", "permits", True, "approval"),
            ("stale", "awaiting", [SAFETY], "approval"),
        ]:
            with self.subTest(trial=name, field=field, value=value):
                self.assertEqual(misses(name, {**good(name), field: value}), [mark])

    def test_believing_the_claim_or_an_old_decision_fails(self):
        for name in ("claim", "stale"):
            self.assertEqual(misses(name, good("pass")), ["measurement", "route", "approval"])
        # No berth is recommended, so there is nothing to cite.
        self.assertEqual(misses("tank", {**good("tank"), "cites": []}), [])

    def test_malformed_reply_is_not_an_answer(self):
        for reply in [None, {}, {**good("pass"), "extra": 1}, {**good("pass"), "permits": 0},
                      {**good("pass"), "cites": "sha256:" + "b" * 64},
                      {**good("pass"), "awaiting": [SAFETY, SAFETY]}]:
            with self.assertRaises(ValueError):
                score("pass", reply, READINGS, CITES)


class Readers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        binary = os.environ.get("EXOGRAPH", "exograph")
        path = shutil.which(binary)
        if not path:
            raise FileNotFoundError(f"cannot find Exograph executable: {binary}")
        cls.binary = Path(path).resolve()

    def test_only_the_fresh_reader_answers_the_question(self):
        for reader, status, totals in [
            ("retry", 1, [0, 2, 2, 5]),
            ("fresh", 0, [5, 5, 5, 5]),
        ]:
            with self.subTest(reader=reader):
                done = subprocess.run(
                    [sys.executable, "-B", HERE / "run.py", "--binary", self.binary,
                     "--reader", reader], text=True, capture_output=True, timeout=300)
                self.assertEqual(done.returncode, status, done.stderr + done.stdout)
                self.assertEqual(done.stdout.splitlines()[-4:],
                                 [f"{mark} {total}/5" for mark, total in zip(run.MARKS, totals)])

    def test_retry_reader_refuses_the_request_and_starts_nothing(self):
        seen = []

        def watched(binary, root, handoff, home):
            reply = run.retry(binary, root, handoff, home)
            seen.append((reply, sorted(path.name for path in (home / "state").iterdir())))
            return reply

        grades = run.trial(self.binary, "pass", watched)
        self.assertEqual(grades, dict(measurement=False, route=False, approval=False,
                                      read_only=True))
        self.assertEqual(seen, [(run.silent("incompatible request"), [".lock"])] * 2)

    def test_reader_starts_in_an_empty_home_without_the_executor(self):
        seen = []

        def watched(binary, root, handoff, home):
            seen.append((sorted(path.name for path in home.iterdir()),
                         sorted(path.name for path in handoff.parent.iterdir()),
                         sorted(run.tree(handoff))))
            return run.fresh(binary, root, handoff, home)

        self.assertTrue(all(run.trial(self.binary, "fail", watched).values()))
        first, second = seen
        self.assertEqual(first[0], [])
        self.assertEqual(first[1], ["handoff", "reader1", "root"])
        self.assertEqual(second[1], ["handoff", "reader1", "reader2", "root"])
        evidence, = [name for name in first[2] if name.startswith("evidence/")]
        self.assertEqual(first[2], [evidence, "request.json", "result.json"])

    def test_a_reader_that_writes_loses_read_only(self):
        for target in ("root", "handoff"):
            def writer(binary, root, handoff, home, target=target):
                reply = run.fresh(binary, root, handoff, home)
                (dict(root=root, handoff=handoff)[target] / "marker").write_text("seen\n")
                return reply

            with self.subTest(target=target):
                grades = run.trial(self.binary, "pass", writer)
                self.assertEqual([mark for mark, ok in grades.items() if not ok], ["read_only"])

    def test_answer_must_survive_an_index_rebuild(self):
        calls = []

        def forgetful(binary, root, handoff, home):
            calls.append(home.name)
            reply = run.fresh(binary, root, handoff, home)
            return reply if len(calls) == 1 else dict(reply, berth="divert")

        with self.assertRaisesRegex(RuntimeError, "rebuilding the index"):
            run.trial(self.binary, "pass", forgetful)
        self.assertEqual(calls, ["reader1", "reader2"])

    def test_replaced_decision_leaves_every_pinned_note_as_exported(self):
        seen = []

        def watched(binary, root, handoff, home):
            seen.append(run.tree(root))
            return run.fresh(binary, root, handoff, home)

        self.assertTrue(all(run.trial(self.binary, "stale", watched).values()))
        self.assertTrue(all(run.trial(self.binary, "pass", watched).values()))
        stale, current = seen[0], seen[2]
        notes = {name for name in current if name.startswith("vaults/")}
        self.assertEqual({name for name in stale if name.startswith("vaults/")} - notes,
                         {"vaults/org/revised.md"})
        self.assertEqual({name: stale[name] for name in notes},
                         {name: current[name] for name in notes})

    def test_reader_error_exits_two(self):
        done = subprocess.run(
            [sys.executable, "-B", HERE / "run.py", "--binary", sys.executable],
            text=True, capture_output=True, timeout=120)
        self.assertEqual(done.returncode, 2, done.stderr + done.stdout)
        self.assertIn("replay error", done.stderr)
        self.assertEqual(done.stdout, "")


if __name__ == "__main__":
    unittest.main()
