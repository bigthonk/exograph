#!/usr/bin/env python3
"""Checks recall.py against a server of a few lines, and the practice set against a real one.

    python3 examples/recall-experiment/recall_test.py [--binary <exograph>]

Without --binary the tests that need a server are skipped.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import recall
import run

BINARY = None
VAULTS = ["org", "person/alex"]


def glossary(text):
    with tempfile.NamedTemporaryFile("w", suffix=".json", encoding="utf-8") as f:
        f.write(text if isinstance(text, str) else json.dumps(text))
        f.flush()
        return recall.load_glossary(f.name)


def hit(note, line=9, **more):
    return dict({"loc": {"vault": "org", "note": note, "lines": [line, line]}, "score": 1.0}, **more)


class Fake:
    """`search`, from {query: body or [note, ...]}; it keeps the calls."""

    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def __call__(self, args):
        self.calls.append(args)
        body = self.answers.get(args["query"], [])
        if isinstance(body, dict) and "error" in body:
            return False, body
        if isinstance(body, list):
            body = {"hits": [hit(note) for note in body]}
        return True, dict({"more": False, "vaults": VAULTS}, **body)


def ask(answers, query, words, **more):
    fake = Fake(answers)
    ok, body = recall.recall(fake, dict({"query": query, "scope": ["notes"]}, **more),
                             words and glossary(words))
    return fake.calls, ok, body


def notes(body):
    return [h["loc"]["note"] for h in body["hits"]]


def asked(query, words):
    return [q for q, _ in recall.expansions(query, glossary(words))[0]]


class Terms(unittest.TestCase):
    def test_a_term_is_whole_words_in_any_case(self):
        words = {"Kestrel": "Harrier", "weekly rotation": "on-call rota"}
        self.assertEqual(asked("who owns KESTREL?", words), ["who owns Harrier"])
        self.assertEqual(asked("Weekly  rotation, today", words), ["on-call rota today"])
        self.assertEqual(asked("weekly credential rotation", words), [])

    def test_identifiers_and_quotations_stay_as_written(self):
        words = {"Kestrel": "Harrier", "weekly rotation": "on-call rota"}
        for query in ("kestrel-api", "src/kestrel.rs", "KESTREL_URL", "kestrel.io", "@kestrel",
                      "kestrel()", ".kestrel", "{kestrel}", "$kestrel", '"kestrel"', "`kestrel`",
                      "'kestrel'", '"the kestrel plan"', "'the kestrel plan'", "“the kestrel plan”",
                      "‘the kestrel plan’", "«the kestrel plan»", "‘Sam’s kestrel plan’", "'Sam's kestrel plan'", 'weekly "or" rotation', "kestrels",
                      "kestrel's"):
            self.assertEqual(asked(query, words), [], query)

    def test_the_punctuation_of_a_sentence_is_not_part_of_a_word(self):
        for query in ("(kestrel)", "[Kestrel],", "kestrel?!", "kestrel:"):
            self.assertEqual(asked(query, {"Kestrel": "Harrier"}), ["Harrier"], query)
        self.assertEqual(asked("Sam's kestrel isn't here", {"Kestrel": "Harrier"}),
                         ["Sam's Harrier isn't here"])

    def test_a_name_that_is_itself_a_term_is_replaced(self):
        self.assertEqual(asked("kestrel-api port", {"kestrel-api": "harrier-api"}),
                         ["harrier-api port"])

    def test_capitals_only_match_capitals(self):
        self.assertEqual(asked("can it wait", {"IT": "information technology"}), [])
        self.assertEqual(asked("ask IT", {"IT": "information technology"}),
                         ["ask information technology"])

    def test_the_longest_term_wins_and_nothing_is_expanded_twice(self):
        words = {"rotation": "turn", "weekly rotation": "rota", "rota": "roster"}
        self.assertEqual(asked("weekly rotation", words), ["rota"])

    def test_fewest_changes_first_and_no_repeats(self):
        words = {"a": "b", "c": "d"}
        self.assertEqual(asked("a c", words), ["b c", "a d", "b d"])
        self.assertEqual(asked("a and a", {"a": "b"}), ["b and b"])

    def test_the_number_of_searches_is_bounded(self):
        words = {t: ["%s%d" % (t, n) for n in range(4)] for t in "abcdefghijklmnopqrstuvwxyz"}
        found, more = recall.expansions(" ".join(words), glossary(words))
        self.assertEqual((len(found), more), (recall.MAX_EXPANSIONS, True))
        self.assertEqual(recall.expansions("a b", glossary({"a": "x", "b": "y"}))[1], False)

    def test_the_work_is_bounded_when_replacements_meet(self):
        # Forty terms, and one text whichever of them are replaced: 2^40 ways to find it.
        words = ["w%d" % n for n in range(40)]
        same = {(w,): (w, [w.upper()]) for w in words}
        self.assertEqual(recall.expansions(" ".join(words), same), ([], True))

    def test_no_query_is_made_longer_than_the_server_takes(self):
        words = glossary({"a": ["b" * 60000, "c"]})
        found, more = recall.expansions("a " * 1000, words)
        self.assertEqual(([q for q, _ in found], more), (["c " * 1000], True))
        # Bytes, not characters.
        self.assertEqual(recall.expansions("a", glossary({"a": "é" * 2049})), ([], True))


class Glossary(unittest.TestCase):
    def test_what_is_refused(self):
        for text in ("", "[]", '[["a", "b"]]', '"a"', "{", {"a": []}, {"a": ""}, {"a": 1},
                     {"a": {"b": "c"}}, {" ": "a"}, {"?": "a"}, {"a": list("bcdef")},
                     {"a": "A"}, {"a": ["b", "B"]}, {"a?": "a"}, {"a": "?"}, {"a " * 9: "b"},
                     '{"ab": "c", "Ab": "d"}',
                     {str(n): "a" for n in range(recall.MAX_TERMS + 1)},
                     {"a": "b" * recall.MAX_BYTES}):
            with self.assertRaises(recall.GlossaryError, msg=str(text)[:60]):
                glossary(text)

    def test_no_terms(self):
        self.assertEqual(glossary({}), {})


class Answers(unittest.TestCase):
    def test_without_a_glossary_nothing_differs(self):
        plain = {"hits": [hit("a")], "more": True, "cursor": "c", "match": "partial", "words": 2}
        for more in ({}, {"vault": ["org"]}, {"mode": "regex"}, {"cursor": "c"}):
            calls, ok, body = ask({"x": plain}, "x", None, **more)
            self.assertEqual(calls, [dict({"query": "x", "scope": ["notes"]}, **more)])
            self.assertEqual((ok, body), (True, dict(plain, vaults=VAULTS)))

    def test_an_expansion_says_what_it_replaced(self):
        calls, _, body = ask({"on-call rota": ["ops"]}, "weekly rotation",
                             {"weekly rotation": "on-call rota"})
        via = {"weekly rotation": "on-call rota"}
        self.assertEqual(body["hits"], [hit("ops", via=via)])
        self.assertEqual(body["searches"], [
            {"query": "weekly rotation", "found": 0, "more": False},
            {"query": "on-call rota", "found": 1, "via": via, "more": False}])

    def test_every_search_has_the_filters_of_the_question(self):
        filters = {"vault": ["org"], "path": "ops/**", "as_of": "2026-03-01", "limit": 3}
        calls, _, _ = ask({}, "a b", {"a": ["c", "d"], "b": "e"}, **filters)
        self.assertEqual(len(calls), 6)
        for call in calls:
            self.assertEqual({k: v for k, v in call.items() if k != "query"},
                             dict(filters, scope=["notes"]))

    def test_full_matches_of_the_words_asked_come_first(self):
        _, _, body = ask({"a": ["1", "2"], "b": ["3", "2", "5"], "c": ["4"]}, "a", {"a": ["b", "c"]})
        self.assertEqual(notes(body), ["1", "2", "3", "4", "5"])
        self.assertNotIn("via", body["hits"][1])

    def test_a_full_page_of_them_is_the_answer(self):
        calls, _, body = ask({"a": list("12345"), "b": ["6"]}, "a", {"a": "b"})
        self.assertEqual(len(calls), 1)
        self.assertEqual((notes(body), body["not_searched"]), (list("12345"), ["b"]))

    def test_partial_matches_come_last_by_their_share(self):
        def some(*held, words):
            return {"match": "partial", "words": words,
                    "hits": [hit(n, matched=m) for n, m in held]}
        _, _, body = ask({"a x y": some(("1", 2), ("2", 2), words=3),
                          "b x y": some(("3", 3), ("2", 2), words=4),
                          "c x y": ["4"]}, "a x y", {"a": ["b", "c"]})
        self.assertEqual(notes(body), ["4", "3", "1", "2"])
        self.assertNotIn("via", body["hits"][3])

    def test_a_name_in_the_question_keeps_its_own_hits_first(self):
        def some(note, held, words):
            return {"match": "partial", "words": words, "hits": [hit(note, matched=held)]}
        for name, order in (("kestrel-api", ["1", "2"]), ('"kestrel"', ["1", "2"]),
                            ("kestrel", ["2", "1"])):
            _, _, body = ask({name + " x": some("1", 1, 2), name + " y z": some("2", 2, 3)},
                             name + " x", {"x": "y z"})
            self.assertEqual(notes(body), order, name)
            _, _, body = ask({name + " x": some("1", 1, 2), name + " y z": ["2"]}, name + " x",
                             {"x": "y z"})
            self.assertEqual(notes(body), order, name)

    def test_what_the_server_says_of_a_search_is_kept(self):
        cut = {"hits": [], "partial": [{"vault": "org", "note": "n"}], "unindexed": {"notes": True}}
        _, _, body = ask({"b": cut}, "a", {"a": "b"})
        self.assertEqual({k: body["searches"][1][k] for k in ("partial", "unindexed")},
                         {k: cut[k] for k in ("partial", "unindexed")})

    def test_a_search_that_a_filter_kept_from_notes(self):
        skipped = {"hits": [], "more": False, "skipped": [{"scope": "notes", "filter": "path"}]}
        ok, body = recall.recall(lambda _: (True, skipped), {"query": "a", "scope": ["notes"]},
                                 glossary({"a": "b"}))
        self.assertEqual((ok, body["hits"], "vaults" in body), (True, [], False))
        self.assertEqual([s["skipped"] for s in body["searches"]], [skipped["skipped"]] * 2)

    def test_errors_and_a_changed_reach_end_it(self):
        error = {"error": {"code": "not_indexed", "message": "wait"}}
        self.assertEqual(ask({"a": error}, "a", {"a": "b"})[1:], (False, error))
        self.assertEqual(ask({"b": error}, "a", {"a": "b"})[1:], (False, error))
        with self.assertRaises(RuntimeError):
            ask({"b": {"hits": [], "vaults": ["org"]}}, "a", {"a": "b"})

    def test_a_glossary_is_for_plain_searches_of_notes(self):
        for more in ({"mode": "regex"}, {"cursor": "c"}, {"scope": ["code"]}, {"group_by": "path"}):
            with self.assertRaises(ValueError):
                ask({}, "a", {"a": "b"}, **more)


class Runner(unittest.TestCase):
    def test_what_the_runner_refuses(self):
        session = run.Session.__new__(run.Session)
        session.readable = VAULTS
        fine = {"vaults": VAULTS, "hits": [hit("a")] * 2}
        session.check({"query": "a", "limit": 2}, fine)
        private = dict(hit("a"), loc={"vault": "person/sam", "note": "a"})
        for body, limit in ((fine, 1), (dict(fine, vaults=VAULTS + ["person/sam"]), 2),
                            (dict(fine, hits=[private]), 2)):
            with self.assertRaises(run.Broken):
                session.check({"query": "a", "limit": limit}, body)

    def test_outcomes(self):
        pin, old = ("org", "new", 9), ("org", "old", 9)
        for found, want in ((["new", "old"], "right"), (["old", "new"], "outdated first #2"),
                            (["x", "new"], "wrong first #2"), (["x"], "wrong first"),
                            ([], "abstained")):
            outcome, rank = run.judge({"pin": pin, "outdated": old}, {"hits": list(map(hit, found))})
            self.assertEqual(run.verdict({"outcome": outcome, "rank": rank}), want)
        self.assertEqual(run.judge({"pin": None, "outdated": None}, {"hits": [hit("x")]}),
                         ("false answer", None))


    def test_what_a_set_may_say(self):
        with tempfile.TemporaryDirectory() as folder:
            def write(name, text):
                os.makedirs(os.path.dirname(os.path.join(folder, name)), exist_ok=True)
                with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
                    f.write(text)

            def pinned(line, old):
                write("expected.tsv", "id\tvault\tnote\tline\tevidence\toutdated\n"
                      "1\torg\tp/a.md\t%s\tnew\t%s\n" % (line, old))
                return run.questions(folder, ["org"])[0]

            write("vaults/org/p/a.md", "old\nnew\n")
            write("vaults/person/sam/b.md", "own\n")
            write("questions.tsv", "id\tclass\tquery\n1\texact\tnew\n")
            row = pinned("2", "org/p/a.md:1")
            self.assertEqual((row["pin"], row["outdated"]),
                             (("org", "p/a.md", 2), ("org", "p/a.md", 1)))
            for line in ("0", "1", "3"):
                with self.assertRaises(ValueError):
                    pinned(line, "-")
            for old in ("person/sam/b.md:1", "org/../person/sam/b.md:1", "org//p/a.md:1", "nowhere/a.md:1"):
                with self.assertRaises(ValueError, msg=old):
                    pinned("2", old)
            pinned("2", "-")
            def refused(readable, hidden):
                write("caller.json", json.dumps({"as": "person:alex", "for": [],
                                                 "readable": readable, "hidden": hidden}))
                with self.assertRaises(ValueError, msg=str(hidden)):
                    run.run("no such binary", folder, {})

            for hidden in (["person"], ["person/.."], ["../x"], ["org"], ["person/lee"], []):
                refused(["org"], hidden)
            refused(["person/alex"], ["person/sam"])   # the pin is in org
            # A pin on a private note is refused, as itself and as a link, before it is opened.
            opened = []

            def watched(path, *args, **more):
                opened.append(os.path.realpath(path))
                return open(path, *args, **more)

            head = "id\tvault\tnote\tline\tevidence\n"
            write("expected.tsv", head + "1\tperson/sam\tb.md\t1\town\n")
            with mock.patch.object(run, "open", watched, create=True):
                refused(["org"], ["person/sam"])
                write("expected.tsv", head + "1\torg\tc.md\t1\town\n")
                os.symlink("../person/sam/b.md", os.path.join(folder, "vaults/org/c.md"))
                refused(["org"], ["person/sam"])
                # Nor is it opened when the link's folder cannot be listed.
                scan = os.scandir

                def unlisted(path):
                    if str(path).endswith("org"):
                        raise PermissionError(path)
                    return scan(path)

                with mock.patch.object(os, "scandir", unlisted):
                    with self.assertRaises(PermissionError):
                        run.run("no such binary", folder, {})
            self.assertTrue(opened)
            self.assertNotIn(os.path.realpath(os.path.join(folder, "vaults/person/sam/b.md")), opened)

    def test_the_searches_are_kept_and_not_only_the_answer(self):
        def session(last):
            fake = Fake({"b": list("12345"), "c": list("6789") + [last]})
            fake.search, fake.check = lambda a: (fake.log.append((a, fake(a)[1])), fake(a))[1], \
                lambda *_: None
            return fake
        one, other = (run.ask(session(last), "aliases", "a", glossary({"a": ["b", "c"]}))
                      for last in "xy")
        self.assertEqual(one["body"], other["body"])
        self.assertNotEqual(one["log"], other["log"])

    def test_a_search_that_differs_the_second_time_is_seen(self):
        answers = iter("xy")

        class Session(Fake):
            server = type("Server", (), {"violations": []})

            def __init__(self, *_, **__):
                super().__init__({"b": list("12345")})
                self.check = lambda *_: None

            def __enter__(self):
                return self

            def __exit__(self, *_):
                pass

            def search(self, args):
                if args["query"] == "c":   # its fifth hit, which the merged answer leaves out
                    self.answers["c"] = list("6789") + [next(answers)]
                ok, body = self(args)
                self.log.append((args, body))
                return ok, body

        question = {"id": "1", "query": "a", "pin": None, "outdated": None}
        with mock.patch.object(run, "Session", Session), mock.patch.object(run.subprocess, "run"):
            with self.assertRaisesRegex(run.Broken, "two answers"):
                run.evaluate("", "", [question], glossary({"a": ["b", "c"]}), {}, timed=2)


class Practice(unittest.TestCase):
    """The practice set on a real server: run.py's checks, and what is found and missed."""

    def setUp(self):
        if not BINARY:
            self.skipTest("needs --binary")

    def check_results(self, folder, results, words):
        rows, _ = run.run(BINARY, folder, recall.load_glossary(words), results)
        written = run.table(results, "results.tsv")
        self.assertEqual({r["id"]: {way: run.verdict(r[way]) for way in run.WAYS} for r in rows},
                         {i: {way: r[way] for way in run.WAYS} for i, r in written.items()})

    def test_every_question_is_found_and_missed_as_written_down(self):
        """results.tsv, so that no miss goes away or appears unseen."""
        practice = os.path.join(run.HERE, "practice")
        self.check_results(practice, practice, os.path.join(run.HERE, "glossary.json"))

    def test_the_held_out_set(self):
        holdout = os.path.join(run.HERE, "holdout")
        self.check_results(os.path.join(run.HERE, "../../eval/paraphrase"), holdout,
                           os.path.join(holdout, "glossary.json"))

    def test_the_command(self):
        def client(root, *more):
            out = subprocess.run(
                [sys.executable, os.path.join(run.HERE, "recall.py"), "--binary", BINARY, "--root",
                 root, "--as", "agent:reader", "--for", "person:alex", *more],
                check=True, stdout=subprocess.PIPE).stdout
            return json.loads(out)

        with tempfile.TemporaryDirectory() as root:
            subprocess.run(["cp", "-R", os.path.join(run.HERE, "practice") + "/.", root], check=True)
            subprocess.run([BINARY, "sync", "--root", root, "--no-fetch"], check=True,
                           stdout=subprocess.DEVNULL)
            words = ["--glossary", os.path.join(run.HERE, "glossary.json")]
            args = {"query": "bridge", "scope": ["notes"], "limit": 5}
            plain = subprocess.run([BINARY, "call", "--root", root, "--as", "agent:reader", "--for",
                                    "person:alex", "search", json.dumps(args)],
                                   check=True, stdout=subprocess.PIPE).stdout
            self.assertEqual(client(root, "bridge"), json.loads(plain))
            # A full match is a note that holds every word: the handbook has an incident
            # review and an on-call rota, so its lines follow those of both readings.
            self.assertEqual(notes(client(root, *words, "bridge")),
                             ["incidents.md", "payments.md", "operations.md", "operations.md"])
            org = client(root, *words, "--vault", "org", "bridge")
            self.assertEqual(org["vaults"], ["org"])
            self.assertEqual({h["loc"]["vault"] for h in org["hits"]}, {"org"})


if __name__ == "__main__":
    if "--binary" in sys.argv:
        at = sys.argv.index("--binary")
        BINARY = os.path.abspath(sys.argv[at + 1])
        del sys.argv[at:at + 2]
    unittest.main()
