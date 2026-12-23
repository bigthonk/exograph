#!/usr/bin/env python3
"""Checks recall.py against a server of a few lines, and the practice set against a real one.

    python3 examples/recall-experiment/recall_test.py [--binary <exograph>]

Without --binary the test that needs a server is skipped, and says so.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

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
                      '"kestrel"', "`kestrel`", '"the kestrel plan"', 'weekly "or" rotation',
                      "kestrels"):
            self.assertEqual(asked(query, words), [], query)

    def test_capitals_only_match_capitals(self):
        self.assertEqual(asked("can it wait", {"IT": "information technology"}), [])
        self.assertEqual(asked("ask IT", {"IT": "information technology"}),
                         ["ask information technology"])

    def test_the_longest_term_wins_and_nothing_is_expanded_twice(self):
        words = {"rotation": "turn", "weekly rotation": "rota", "rota": "roster"}
        self.assertEqual(asked("weekly rotation", words), ["rota"])

    def test_fewest_changes_first_and_no_repeats(self):
        words = {"a": ["b", "B", "A"], "c": "d"}
        self.assertEqual(asked("a c", words), ["b c", "a d", "b d"])
        self.assertEqual(asked("a and a", {"a": "b"}), ["b and b"])

    def test_the_number_of_searches_is_bounded(self):
        words = {t: ["%s%d" % (t, n) for n in range(4)] for t in "abcdefghijklmnopqrstuvwxyz"}
        found, more = recall.expansions(" ".join(words), glossary(words))
        self.assertEqual((len(found), more), (recall.MAX_EXPANSIONS, True))
        self.assertEqual(recall.expansions("a b", glossary({"a": "x", "b": "y"}))[1], False)


class Glossary(unittest.TestCase):
    def test_what_is_refused(self):
        for text in ("", "[]", '[["a", "b"]]', '"a"', "{", {"a": []}, {"a": ""}, {"a": 1},
                     {"a": {"b": "c"}}, {" ": "a"}, {"?": "a"}, {"a": ["b"] * 5},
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

    def test_what_the_server_says_of_a_search_is_kept(self):
        cut = {"hits": [], "partial": [{"vault": "org", "note": "n"}], "unindexed": {"notes": True}}
        _, _, body = ask({"b": cut}, "a", {"a": "b"})
        self.assertEqual({k: body["searches"][1][k] for k in ("partial", "unindexed")},
                         {k: cut[k] for k in ("partial", "unindexed")})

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


class Practice(unittest.TestCase):
    """The practice set on a real server: run.py's checks, and what is found and missed."""

    def setUp(self):
        if not BINARY:
            self.skipTest("needs --binary")

    def test_scores(self):
        rows = run.run(BINARY, os.path.join(run.HERE, "practice"),
                       recall.load_glossary(os.path.join(run.HERE, "glossary.json")))
        got = {way: {r["id"]: (r[way]["outcome"], r[way]["rank"]) for r in rows} for way in run.WAYS}
        pinned = [r["id"] for r in rows if r["pin"]]
        missed = {way: {i for i in pinned if not got[way][i][1]} for way in run.WAYS}
        self.assertEqual(missed["words"] - missed["aliases"], {
            "renamed-3", "synonym-1", "synonym-2", "synonym-3", "acronym-2", "acronym-3",
            "ambiguous-1", "ambiguous-2"})
        # The failures that stay: a page full of the word's other meaning, and wording
        # that nobody put in the glossary.
        self.assertEqual(missed["aliases"], {"ambiguous-4", "unlisted-1", "unlisted-2"})
        # And one that is new: a note on the subject, for a question it does not answer.
        self.assertEqual({r["id"] for r in rows if got["aliases"][r["id"]][0] == "false answer"
                          and got["words"][r["id"]][0] == "abstained"}, {"unavailable-4"})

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
