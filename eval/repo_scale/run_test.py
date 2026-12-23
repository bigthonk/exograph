#!/usr/bin/env python3
"""Checks of the evaluation itself, with git and no exograph:

    python3 eval/repo_scale/run_test.py
"""

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import corpus  # noqa: E402
import run  # noqa: E402


class Corpus(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = os.path.join(cls.temp.name, "root")
        os.mkdir(cls.root)
        cls.pins = corpus.build(cls.root, 8)
        cls.heads = [cls.pins[corpus.CHANGED]]
        for revision in (1, 2, 3):
            heads = list(cls.pins)
            heads[corpus.CHANGED] = cls.heads[-1]
            cls.heads.append(corpus.change(cls.root, revision, heads))

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def show(self, i, commit, path):
        listed = corpus.git(corpus.mirror(self.root, i), "ls-tree", "--name-only", commit, "--", path)
        return corpus.git(corpus.mirror(self.root, i), "show", "%s:%s" % (commit, path)).decode() if listed else None

    def test_the_commits_are_the_same_everywhere_and_at_every_size(self):
        self.assertEqual(corpus.digest(self.pins), corpus.DIGESTS[8])
        with tempfile.TemporaryDirectory() as other:
            more = corpus.build(other, 32)
        self.assertEqual(more[:8], self.pins)
        self.assertEqual(self.heads[1:], corpus.CHANGED_HEADS)
        self.assertEqual(corpus.digest(more), corpus.DIGESTS[32])

    def test_git_agrees_with_what_the_change_is_said_to_do(self):
        """`drift_of` against the bytes git has at the pin and at each new head."""
        states = set()
        for d in corpus.decisions(8, self.pins):
            for a in d.anchors:
                path = a.url.split(corpus.repo_id(a.service) + "/")[1].split("@")[0].split("#")[0]
                name = a.url.split("@")[0].partition("#")[2]
                self.assertIn(a.text, self.show(a.service, a.pin, path))
                for revision, commit in enumerate(self.heads):
                    text = self.show(a.service, commit if a.service == corpus.CHANGED else a.pin, path)
                    if text is None:
                        state = "gone"
                    else:
                        now = {"symbol": lambda: corpus.cut(text, *corpus.span(text, name)),
                               "lines": lambda: corpus.cut(text, 3, 4), "blob": lambda: text}[a.basis]()
                        state = "none" if now == a.text else "changed"
                    self.assertEqual(corpus.drift_of(a, revision), state, (a.url, revision))
                    states.add((a.service == corpus.CHANGED, a.kind, state))
        for kind, state in (("quote", "changed"), ("limits", "changed"), ("legacy", "gone"),
                            ("settle", "none"), ("manifest", "none")):
            self.assertIn((True, kind, state), states)

    def test_the_change_alters_the_answers_listed_by_hand_and_no_others(self):
        self.assertEqual(len(corpus.AFFECTED), 22)
        for size in corpus.SIZES:
            pins = self.pins + ["%040x" % i for i in range(8, size)]
            old, new = run.expected(size, pins, 0, pins[3]), run.expected(size, pins, 1, self.heads[1])
            self.assertEqual(run.differing(old, new), corpus.AFFECTED)
            self.assertEqual((old["status"]["vault"]["drifted"], new["status"]["vault"]["drifted"]), (0, 3))

    def test_the_persons_git_settings_do_not_reach_the_fixture(self):
        with tempfile.TemporaryDirectory() as other, mock.patch.dict(os.environ):
            elsewhere = os.path.join(other, "elsewhere.git")
            corpus.git(other, "init", "-q", "--bare", elsewhere)
            os.environ["GIT_DIR"] = elsewhere
            self.assertEqual(corpus.build(os.path.join(other, "root"), 8), self.pins)
            self.assertEqual(corpus.git(elsewhere, "for-each-ref"), b"")

    def test_each_decision_has_a_word_of_its_own(self):
        words = [corpus.codename(i) for i in range(100)]
        self.assertEqual(len(set(words)), 100)
        self.assertFalse([(a, b) for a in words for b in words if a != b and a in b])


class Judging(unittest.TestCase):
    """`run.py` compares with `expected`; a wrong answer to any one question must fail it."""

    def setUp(self):
        pins = ["%040x" % i for i in range(8)]
        self.right = run.expected(8, pins, 1, "f" * 40)
        self.profile = run.Profile("exograph", "root", 8, 1)

    def test_right_answers_pass(self):
        self.profile.judge("then", copy.deepcopy(self.right), self.right)
        self.assertEqual(self.profile.questions, len(self.right))

    def test_any_wrong_or_missing_answer_fails(self):
        for question in self.right:
            for wrong in ("another answer", None):
                given = dict(self.right)
                if wrong is None:
                    del given[question]
                else:
                    given[question] = wrong
                with self.assertRaises(run.Failed) as failed:
                    self.profile.judge("then", given, self.right)
                self.assertIn("1 of %d answers are wrong" % len(self.right), str(failed.exception))
                self.assertIn(question, str(failed.exception))

    def test_an_answer_to_a_question_nobody_expects_fails(self):
        with self.assertRaises(run.Failed):
            self.profile.judge("then", dict(self.right, more=None), self.right)


    def test_a_question_answered_twice_fails(self):
        self.assertEqual(run.merged([{"a": 1}, {"b": 2}]), {"a": 1, "b": 2})
        with self.assertRaises(run.Failed):
            run.merged([{"a": 1}, {"a": 1}])

    def test_every_anchor_of_every_decision_is_a_question_of_its_own(self):
        self.assertEqual(sum(q.startswith("text at") for q in self.right), 5 * 5)


class Asking(unittest.TestCase):
    """`Answers` on a stand-in server that gives the bodies of a search one after another."""

    def answers(self, *bodies):
        class Server:
            left = list(bodies)

            def call(self, tool, args):
                return True, self.left.pop(0), 0

        out = run.Answers.__new__(run.Answers)
        out.server, out.given, out.raw = Server(), {}, []
        return out

    def page(self, i, more, **extra):
        loc = run.place(i, "a" * 40, "src/api.rs", 1, 1, "settle")
        return dict({"hits": [{"loc": loc, "scope": "code", "score": 1.0}], "more": more},
                    **dict({"cursor": "c"} if more else {}, **extra))

    def test_the_order_must_hold_across_pages(self):
        args = run.EVERY_SETTLE
        self.assertEqual(len(self.answers(self.page(1, True), self.page(2, False)).pages("search", args, "hits")), 2)
        with self.assertRaisesRegex(RuntimeError, "all pages.*out of order"):
            self.answers(self.page(2, True), self.page(1, False)).pages("search", args, "hits")

    def test_a_page_may_not_be_longer_than_asked(self):
        page = self.page(1, False)
        page["hits"] = page["hits"] * (run.PAGE + 1)
        with self.assertRaisesRegex(RuntimeError, "a page of 21"):
            self.answers(page).pages("search", run.EVERY_SETTLE, "hits")

    def test_a_hit_or_link_of_another_kind_is_a_wrong_answer(self):
        right = run.expected(8, ["%040x" % i for i in range(8)], 0, "%040x" % 3)
        found = right["search for decision 3"]
        self.assertEqual(sorted(scope for scope, _ in found), ["code", "notes", "notes"])
        body = {"hits": [{"scope": scope, "loc": loc} for scope, loc in found], "more": False}
        self.assertTrue(run.finds_decision(3, body, right))
        next(h for h in body["hits"] if h["scope"] == "code")["scope"] = "diffs"
        self.assertFalse(run.finds_decision(3, body, right))
        _, name, start, end = edge = right["packages of example.test/scale/svc-003"][0]
        _, line, code, state = cited = right["anchors into example.test/scale/svc-003"][0]
        self.assertEqual(run.package({"kind": "package", "name": name, "from": start, "to": end}), edge)
        self.assertNotEqual(run.package({"kind": "schema", "name": name, "from": start, "to": end}), edge)
        self.assertEqual(run.link({"kind": "anchor", "from": line, "to": code, "drift": state}), cited)
        self.assertNotEqual(run.link({"kind": "relation", "from": line, "to": code, "drift": state}), cited)

    def test_a_search_that_left_something_out_fails(self):
        for extra in ({"unindexed": {"notes": True}}, {"skipped": []}, {"partial": []}, {"match": "partial"}):
            with self.assertRaises(RuntimeError):
                self.answers(self.page(1, False, **extra)).pages("search", run.EVERY_SETTLE, "hits")

    def test_a_repository_listed_twice_is_a_wrong_status(self):
        right = run.expected(8, ["%040x" % i for i in range(8)], 0, "%040x" % 3)["status"]
        body = {"vault": right["vault"], "server": {"role": "reader"}, "totals": right["totals"], "repos": [{"repo": r, "indexed": c} for r, c in right["heads"]]}
        answers = self.answers(body, dict(body, repos=[{"repo": corpus.repo_id(3), "indexed": "f" * 40}] + body["repos"]))
        answers.status()
        self.assertEqual(answers.given["status"], right)
        answers.status()
        self.assertNotEqual(answers.given["status"], right)
        for repos, is_right in (([], True), (body["repos"], False), (body["repos"][:1], False)):
            self.assertEqual(run.tells_counts(dict(body, repos=repos), {"status": right}), is_right)
        wrong = [{"server": {"role": "indexer"}}]
        wrong += [{part: dict(body[part], **{k: 77})} for part in ("totals", "vault") for k in body[part] if k != "skipped"]
        wrong += [{"vault": dict(body["vault"], skipped=dict(body["vault"]["skipped"], **{k: 1}))}
                  for k in ("oversize", "unreadable")]
        self.assertEqual(len(wrong), 1 + 3 + 5 + 2)
        for change in wrong:
            self.assertFalse(run.tells_counts(dict(body, repos=[], **change), {"status": right}), change)


class Syncing(unittest.TestCase):
    def sync(self, names):
        report = {"ok": True, "repos": [{"repo": n, "cloned": False, "fetched": False, "missing_refs": [],
                                         "refs": [{"moved": False, "new_head": "a" * 40}]} for n in names]}
        done = subprocess.CompletedProcess([], 0, json.dumps(report), "")
        with mock.patch.object(run.subprocess, "run", return_value=done):
            run.Profile("exograph", "root", 8, 1).sync("nothing changed", {})

    def test_a_sync_must_report_each_repository_once(self):
        names = [corpus.repo_id(i) for i in range(8)]
        self.sync(names)
        for wrong in (names[:7], names[:7] + names[6:7], names + names[:1]):
            with self.assertRaisesRegex(run.Failed, "each repository once"):
                self.sync(wrong)


class Timing(unittest.TestCase):
    """A stand-in server: a timed call that finds nothing must not pass as a fast one."""

    def test_a_timed_call_must_be_right(self):
        class Server:
            def call(self, tool, args):
                return args["ok"], {"hits": args["hits"]}, 0.002

        profile = run.Profile("exograph", "root", 8, 1)
        took, _ = profile.timed(Server(), "search", {"ok": True, "hits": [1]}, lambda body: body["hits"] == [1])
        self.assertEqual(took, 2)
        for ok, hits in ((True, []), (False, [1])):
            with self.assertRaises(run.Failed):
                profile.timed(Server(), "search", {"ok": ok, "hits": hits}, lambda body: body["hits"] == [1])


MEASURED = {
    "decisions": 5, "text_bytes": 1000, "mirror_bytes": 2000, "index_bytes": {"after the first sync": 3000},
    "sync_seconds": {"from nothing": [3.0, 1.0, 2.0]}, "new_server_to_first_search_ms": [10, 30, 20],
    "search_ms": {"one": {"p50": 1.25, "p95": 2.5}}, "drift_ms": {"two": {"p50": 3, "p95": 4}},
}


class Report(unittest.TestCase):
    def test_a_size_that_was_not_run_is_reported_as_missing(self):
        profiles = run.run_profiles([8], lambda size: (MEASURED, None))
        self.assertEqual([(p["repositories"], p["status"]) for p in profiles],
                         [(8, "passed"), (32, "not run"), (100, "not run")])
        self.assertIn("--sizes 32", profiles[1]["reason"])
        self.assertEqual(run.summary(profiles), "PASS  (repositories passed: 8; not run: 32, 100)")
        for line in run.table(profiles)[1:]:
            self.assertEqual(line[2:], ["not run", "not run"])
        self.assertIn(["Sync, from nothing, s", "2.00 (1.00 to 3.00)", "not run", "not run"], run.table(profiles))

    def test_a_profile_that_failed_keeps_its_figures_out_of_the_table(self):
        def one(size):
            return MEASURED, "a wrong answer" if size == 32 else None
        profiles = run.run_profiles([8, 32, 100], one)
        self.assertEqual(profiles[1]["reason"], "a wrong answer")
        self.assertEqual(profiles[1]["decisions"], 5)
        self.assertEqual({line[2] for line in run.table(profiles)[1:]}, {"failed"})
        self.assertEqual(run.summary(profiles), "FAIL  (repositories passed: 8, 100; failed: 32)")

    def test_what_an_interrupt_kept_from_running_is_missing_too(self):
        profiles = run.run_profiles([8, 32], lambda size: ({"decisions": 5}, run.INTERRUPTED))
        self.assertEqual([p["status"] for p in profiles], ["failed", "not run", "not run"])
        self.assertEqual([p["reason"] for p in profiles],
                         ["interrupted", "the run ended before it", "not asked for: --sizes 100"])
        self.assertEqual(profiles[0]["decisions"], 5)
        self.assertTrue(run.summary(profiles).startswith("FAIL"))

    def test_the_report_is_saved_after_each_size(self):
        saved = []
        run.run_profiles([8, 32], lambda size: (MEASURED, None), lambda p: saved.append([x["status"] for x in p]))
        self.assertEqual(saved, [["passed", "not run", "not run"], ["passed", "passed", "not run"]])

    def main(self, temp, script):
        """Runs run.py with a stand-in for the binary. Returns (exit code, output, statuses, report)."""
        binary, out = os.path.join(temp, "binary"), os.path.join(temp, "report.json")
        if script:
            with open(binary, "w") as f:
                f.write("#!/bin/sh\n%s\n" % script)
            os.chmod(binary, 0o755)
        done = subprocess.run([sys.executable, run.__file__, "--binary", binary, "--sizes", "8", "100",
                               "--timeout", "1", "--out", out], capture_output=True, text=True, timeout=60)
        with open(out) as f:
            text = f.read()
        return done.returncode, done.stdout, [p["status"] for p in json.loads(text)["profiles"]], text

    def test_a_binary_that_does_not_run_leaves_a_report(self):
        for script in (None, "exit 3", "exec sleep 30"):
            with tempfile.TemporaryDirectory() as temp:
                code, output, statuses, text = self.main(temp, script)
                self.assertEqual((code, statuses), (1, ["failed", "not run", "failed"]))
                self.assertIn("FAIL  (repositories failed: 8, 100; not run: 32)", output)
                self.assertNotIn(temp, text)

    def test_an_old_report_does_not_outlive_a_run_that_could_not_start(self):
        with tempfile.TemporaryDirectory() as temp:
            out = os.path.join(temp, "report.json")
            with open(out, "w") as f:
                f.write("an older report")
            done = subprocess.run([sys.executable, run.__file__, "--keep", temp, "--out", out],
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, 1)
            self.assertIn("--keep must name a new directory", done.stderr)
            with open(out) as f:
                self.assertEqual({p["status"] for p in json.load(f)["profiles"]}, {"not run"})

    def test_saving_touches_no_other_file(self):
        with tempfile.TemporaryDirectory() as temp:
            for name in ("report.json", "report.json.new", "report.json.tmp"):
                with open(os.path.join(temp, name), "w") as f:
                    f.write("an older file")
            self.main(temp, None)
            self.assertEqual(sorted(os.listdir(temp)), ["report.json", "report.json.new", "report.json.tmp"])
            with open(os.path.join(temp, "report.json.new")) as f:
                self.assertEqual(f.read(), "an older file")


if __name__ == "__main__":
    unittest.main()
