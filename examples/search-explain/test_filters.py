"""Find the date or path filter that hid a line. Synthetic roots in disposable homes."""

import copy
import itertools
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import explain
import filters
from test_explain import BINARY, HERE

REF = dict(vault="org", note="cobalt/rules.md", lines=[3, 3])
LOC = dict(REF, checksum="sha256:" + "a" * 64)
READ = dict(loc=LOC, vaults=["org"], text="blue", truncated=False)
PAGE = dict(hits=[], more=False, vaults=["org"])
HIT = dict(loc=LOC, scope="notes", score=1)
TITLE = dict(loc={k: v for k, v in LOC.items() if k != "lines"}, scope="notes", score=1)
MORE = dict(PAGE, hits=[TITLE], more=True, cursor="next")
# What a detailed read says about an observation, here with a validity interval.
OBSERVED = dict(
    anchors=[], category="decision", date="2026-10-11", written="2026-10-11", pointers=[],
    provenance="stated", sources=[], unsourced="session 2026-10-11",
    author=dict(actor="person:ira", chain=["person:ira"], id="61868b84", kind="human",
                identity_trust="local", origin="implicit", owners={}),
    loc=dict(LOC, line_id="c0a6d3d154a3"), valid={"from": "2026-10-11", "to": "2026-11-01"})
DATED = dict(READ, drift=[], lines=[OBSERVED])
# The mock line has no validity, so the read says that any date filter excludes it.
SEARCH = dict(scope=["notes"], query="blue", mode="words", limit=1, vault=["org"],
              path="ochre", as_of="2026-11-01")
BOTH = ["as_of", "path"]
MISS = dict(result="miss", rank=None, page=1, hits_seen=0, more=False, partial_match=False)
FOUND = dict(MISS, result="hit", rank=1, hits_seen=1)


def run(replies, selected=BOTH, search=SEARCH, checksum=None):
    server = Mock()
    server.call.side_effect = [(True, reply, 0) for reply in replies]
    return server, explain.filter_report(server, search, REF, selected, checksum)


def sent(server):
    return [call.args for call in server.call.call_args_list]


def pages(search, count):
    """The calls of one search that follows `count` pages, then the read after it."""
    first = ("search", search)
    later = ("search", dict(search, cursor="next"))
    return [first, *[later] * (count - 1), ("read", dict(REF, verbosity="detailed"))]


class Bounded(unittest.TestCase):
    def test_ceiling_and_fixed_arguments_for_both_filters(self):
        full = [*[MORE] * 9, PAGE, READ]
        trial = [MORE, MORE, PAGE, READ]
        server, report = run([READ, *full, *trial, *trial, *trial])
        no_day = {k: v for k, v in SEARCH.items() if k != "as_of"}
        no_path = {k: v for k, v in SEARCH.items() if k != "path"}
        neither = {k: v for k, v in no_day.items() if k != "path"}
        self.assertEqual(sent(server), [
            ("read", dict(REF, verbosity="detailed")), *pages(SEARCH, 10),
            *pages(no_day, 3), *pages(no_path, 3), *pages(neither, 3)])
        self.assertEqual(neither, dict(scope=["notes"], query="blue", mode="words", limit=1,
                                       vault=["org"]))
        self.assertEqual(report["cost"], dict(searches=19, reads=5, calls=24, max_calls=24))
        self.assertEqual(report["cost"]["calls"], server.call.call_count)
        late = dict(MISS, page=3, hits_seen=2, searches=3)
        self.assertEqual(report, dict(
            selected=BOTH, kept=["vault"], original=dict(MISS, page=10, hits_seen=9),
            trials=[dict(late, without=["as_of"]), dict(late, without=["path"]),
                    dict(late, without=BOTH)],
            evidence=dict(as_of="no_validity", path="outside"), assessment="not_restored",
            responsible=[], cost=report["cost"]))

    def test_ceiling_for_one_filter(self):
        for name in BOTH:
            with self.subTest(name=name):
                server, report = run([READ, *[MORE] * 9, PAGE, READ, MORE, MORE, PAGE, READ],
                                     selected=[name])
                other = {k: v for k, v in SEARCH.items() if k != name}
                self.assertEqual(sent(server), [("read", dict(REF, verbosity="detailed")),
                                                *pages(SEARCH, 10), *pages(other, 3)])
                self.assertEqual(report["cost"], dict(searches=13, reads=3, calls=16,
                                                      max_calls=16))
                self.assertEqual(report["kept"],
                                 ["vault", *[kept for kept in BOTH if kept != name]])
                self.assertEqual(report["assessment"], "not_restored")

    def test_capped_trial_is_unknown_and_never_absent(self):
        capped = [MORE, MORE, MORE, READ]
        for trials, expected in [([*capped, PAGE, READ], ["unknown", "miss"]),
                                 ([PAGE, READ, *capped], ["miss", "unknown"]),
                                 ([*capped, *capped], ["unknown", "unknown"])]:
            with self.subTest(expected=expected):
                server, report = run([READ, PAGE, READ, *trials])
                self.assertEqual([t["result"] for t in report["trials"]], expected)
                self.assertEqual([t["without"] for t in report["trials"]], [["as_of"], ["path"]])
                self.assertEqual(report["assessment"], "incomplete")
                self.assertEqual(report["responsible"], [])
                self.assertEqual(report["cost"]["calls"], server.call.call_count)
                for trial in report["trials"]:
                    self.assertEqual(trial["more"], trial["result"] == "unknown")
                    self.assertIsNone(trial["rank"])
        # A hit on the last allowed page is a hit, even with later pages unread.
        last = dict(MORE, hits=[HIT])
        server, report = run([READ, PAGE, READ, MORE, MORE, last, READ, PAGE, READ],
                             search=dict(SEARCH, path="cobalt"))
        self.assertEqual(report["trials"][0], dict(FOUND, without=["as_of"], rank=3, page=3,
                                                   hits_seen=3, more=True, searches=3))
        self.assertEqual(report["assessment"], "date_filter")

    def test_no_trial_without_a_proven_miss_inside_the_searched_vaults(self):
        elsewhere = dict(PAGE, vaults=["person/ira"])
        for replies, search, assessment, result in [
            ([*[MORE] * 10], SEARCH, "incomplete", "unknown"),
            ([dict(PAGE, hits=[HIT])], SEARCH, "not_hidden", "hit"),
            ([MORE, dict(PAGE, hits=[HIT])], SEARCH, "not_hidden", "hit"),
            ([elsewhere], dict(SEARCH, vault=["person/ira"]), "outside_searched_vaults", "miss"),
        ]:
            with self.subTest(assessment=assessment):
                server, report = run([READ, *replies, READ], search=search)
                self.assertEqual(sent(server), [("read", dict(REF, verbosity="detailed")),
                                                *pages(search, len(replies))])
                self.assertEqual(report["trials"], [])
                self.assertEqual(report["responsible"], [])
                self.assertEqual(report["assessment"], assessment)
                self.assertEqual(report["original"]["result"], result)
                self.assertEqual(report["cost"]["calls"], len(replies) + 2)

    def test_each_named_filter(self):
        found = dict(PAGE, hits=[HIT])
        cobalt = dict(SEARCH, path="cobalt")
        undated = {k: v for k, v in SEARCH.items() if k != "as_of"}
        for search, selected, trials, assessment, responsible, calls in [
            (cobalt, BOTH, [found, PAGE], "date_filter", ["as_of"], 7),
            (cobalt, ["as_of"], [found], "date_filter", ["as_of"], 5),
            (undated, ["path"], [found], "path_filter", ["path"], 5),
            (SEARCH, BOTH, [PAGE, PAGE, found], "both_filters", BOTH, 9),
            # The read contradicts these searches, so no filter is named.
            (SEARCH, BOTH, [found, PAGE], "unexplained", [], 7),
            (SEARCH, BOTH, [PAGE, found], "unexplained", [], 7),
            (SEARCH, BOTH, [found, found], "unexplained", [], 7),
            (cobalt, BOTH, [found, found], "unexplained", [], 7),
            (cobalt, BOTH, [PAGE, found], "unexplained", [], 7),
            (cobalt, BOTH, [PAGE, PAGE, found], "unexplained", [], 9),
            (cobalt, ["path"], [found], "unexplained", [], 5),
            (SEARCH, ["as_of"], [found], "unexplained", [], 5),
            (cobalt, ["path"], [PAGE], "not_restored", [], 5),
        ]:
            with self.subTest(search=search, selected=selected, trials=trials):
                replies = [reply for page in trials for reply in (page, READ)]
                server, report = run([READ, PAGE, READ, *replies], selected, search)
                self.assertEqual(report["assessment"], assessment)
                self.assertEqual(report["responsible"], responsible)
                self.assertEqual(server.call.call_count, calls)
                self.assertEqual(report["cost"]["calls"], calls)
                self.assertEqual([t["result"] for t in report["trials"]],
                                 ["hit" if page is found else "miss" for page in trials])

    def test_drift_stops_before_the_next_request(self):
        changed = dict(READ, text="changed")
        stale = dict(HIT, loc=dict(LOC, checksum="sha256:" + "b" * 64))
        wider = dict(PAGE, vaults=["org", "person/zoe"])
        unlisted = dict(PAGE, hits=[dict(HIT, loc=dict(LOC, vault="person/zoe"))])
        # Without a vault filter, only the list of the search as given bounds a trial.
        free = {k: v for k, v in SEARCH.items() if k != "vault"}
        # `shaped` says whether the last answer passes the contract checker by itself. If
        # so, the refusal comes from a check of this example and not from the checker.
        for search, replies, shaped in [
            (SEARCH, [READ, PAGE, changed], True),
            (SEARCH, [READ, PAGE, READ, PAGE, changed], True),
            (SEARCH, [READ, PAGE, READ, PAGE, READ, PAGE, changed], True),
            (SEARCH, [READ, PAGE, READ, PAGE, READ, PAGE, READ, PAGE, changed], True),
            (free, [READ, PAGE, READ, wider], True),
            # More pages are on offer, and none is asked for from a wider search.
            (free, [READ, PAGE, READ, dict(MORE, vaults=["org", "person/zoe"])], True),
            (free, [READ, PAGE, READ, PAGE, READ, dict(MORE, vaults=["agent/quill", "org"])],
             True),
            (free, [READ, PAGE, READ, PAGE, READ, dict(PAGE, vaults=[])], True),
            (free, [READ, PAGE, READ, MORE, wider], True),
            (SEARCH, [READ, PAGE, READ, dict(PAGE, hits=[stale])], True),
            (SEARCH, [READ, PAGE, READ, MORE, dict(PAGE, match="partial", words=2)], True),
            (SEARCH, [READ, PAGE, READ, unlisted], False),
            (SEARCH, [READ, PAGE, READ, dict(PAGE, unindexed={"notes": True})], True),
            (SEARCH, [READ, PAGE, READ,
                      dict(PAGE, partial=[{"repo": "example.test/kit/app"}])], True),
            (SEARCH, [READ, PAGE, READ,
                      dict(PAGE, skipped=[{"scope": "notes", "filter": "path"}])], True),
            (SEARCH, [READ, PAGE, READ, dict(PAGE, hits=[dict(HIT, cut=True)])], True),
            (SEARCH, [READ, PAGE, READ, None], False),
        ]:
            with self.subTest(replies=replies):
                server = Mock()
                # A run that went on would find answers that end in a full report.
                rest = [PAGE, READ] * 4
                server.call.side_effect = [(True, reply, 0) for reply in [*replies, *rest]]
                checksum = "sha256:" + "a" * 64
                with self.assertRaises(explain.Unavailable):
                    explain.filter_report(server, search, REF, BOTH, checksum)
                self.assertEqual(server.call.call_count, len(replies))
                problems = (explain.mcp.check(*sent(server)[-1], True, replies[-1])
                            if isinstance(replies[-1], dict) else ["no object"])
                self.assertEqual(problems == [], shaped, problems)
        server = Mock()
        server.call.side_effect = [(True, READ, 0), (False, {"error": {"code": "internal"}}, 0)]
        with self.assertRaises(explain.Unavailable):
            explain.filter_report(server, SEARCH, REF, BOTH)
        self.assertEqual(server.call.call_count, 2)

    def test_vault_filter_bounds_the_search_as_given(self):
        read = ("read", dict(REF, verbosity="detailed"))
        for selector, listed, accepted in [
            (["person/ira"], ["org", "person/ira"], False),
            (["person/*"], ["org", "person/ira"], False),
            (["*/*"], ["agent/quill", "org", "person/ira"], False),
            (["agent/*", "person/ira"], ["agent/quill", "org", "person/ira"], False),
            (["org"], ["org", "person/zoe"], False),
            (["*"], ["org", "person/ira"], False),
            (["org"], ["org"], True),
            (["*"], ["org"], True),
            (["*/*", "org"], ["agent/quill", "org", "person/ira"], True),
            (["agent/*", "org"], ["agent/quill", "org"], True),
            (["team/*", "org"], ["org"], True),
        ]:
            with self.subTest(selector=selector, listed=listed):
                # Only the path filter stands between this search and the line.
                search = dict(scope=["notes"], query="blue", mode="words", limit=1,
                              vault=selector, path="ochre")
                first = dict(MORE, vaults=listed)
                found = dict(PAGE, hits=[HIT], vaults=listed)
                self.assertEqual(explain.mcp.check("search", search, True, first), [])
                server = Mock()
                server.call.side_effect = [(True, reply, 0) for reply in [
                    READ, first, dict(PAGE, vaults=listed), READ, found, READ]]
                if accepted:
                    # With a list that the filter allows, these answers name the path filter.
                    report = explain.filter_report(server, search, REF, ["path"])
                    self.assertEqual(report["assessment"], "path_filter")
                    self.assertEqual(report["cost"]["calls"], 6)
                    self.assertEqual(server.call.call_count, 6)
                else:
                    with self.assertRaises(explain.Unavailable):
                        explain.filter_report(server, search, REF, ["path"])
                    self.assertEqual(sent(server), [read, ("search", search)])

    def test_validity_counts_only_from_the_read_line_itself(self):
        found = dict(PAGE, hits=[HIT])
        cobalt = dict(SEARCH, path="cobalt")
        read = ("read", dict(REF, verbosity="detailed"))
        self.assertEqual(explain.mcp.check(*read, True, DATED), [])
        for day, evidence, assessment in [("2026-11-01", "ended", "date_filter"),
                                          ("2026-10-10", "before_start", "date_filter"),
                                          ("2026-10-31", "within", "unexplained")]:
            server, report = run([DATED, PAGE, DATED, found, DATED, PAGE, DATED],
                                 search=dict(cobalt, as_of=day))
            self.assertEqual(report["evidence"], dict(as_of=evidence, path="inside"))
            self.assertEqual(report["assessment"], assessment)

        def about(**loc):
            return dict(OBSERVED, loc=dict(OBSERVED["loc"], **loc))

        undated = {k: v for k, v in SEARCH.items() if k != "as_of"}
        for lines in [[about(lines=[4, 4])], [about(note="cobalt/other.md")],
                      [about(checksum="sha256:" + "b" * 64)], [about(vault="person/ira")],
                      [OBSERVED, about(lines=[4, 4], line_id="3b99239cacb9")],
                      # Two observations for the cited line, with different intervals.
                      [OBSERVED, dict(about(line_id="3b99239cacb9"),
                                      valid={"from": "2026-10-11"})]]:
            # The contract checker accepts each of these reads. Only its line is wrong.
            other = dict(DATED, lines=lines, vaults=["org", "person/ira"])
            self.assertEqual(explain.mcp.check(*read, True, other), [])
            for search, selected, trials in [(cobalt, BOTH, [found, other, PAGE, other]),
                                             (cobalt, ["as_of"], [found, other]),
                                             (undated, ["path"], [found, other])]:
                with self.subTest(lines=lines, selected=selected):
                    server = Mock()
                    # The answers after the first would name a filter from this read.
                    server.call.side_effect = [(True, reply, 0) for reply in
                                               [other, PAGE, other, *trials]]
                    with self.assertRaises((explain.Unavailable, ValueError)):
                        explain.filter_report(server, search, REF, selected)
                    self.assertEqual(sent(server), [read])

    def test_first_read_decides_before_any_search(self):
        for ok, body, checksum in [
            (False, {"error": {"code": "not_found"}}, None),
            (True, dict(READ, truncated=True, cut=True), None),
            (True, dict(READ, loc=dict(LOC, note="other.md")), None),
            (True, READ, "sha256:" + "0" * 64),
        ]:
            server = Mock()
            server.call.return_value = ok, body, 0
            with self.assertRaises(explain.Unavailable):
                explain.filter_report(server, SEARCH, REF, BOTH, checksum)
            server.call.assert_called_once_with("read", dict(REF, verbosity="detailed"))


class Judged(unittest.TestCase):
    def test_line_evidence_at_each_boundary(self):
        def found(valid, **search):
            line = dict(loc=LOC, valid=valid) if valid else dict(loc=LOC)
            return filters.evidence(search, dict(loc=LOC, lines=[line]))

        for body in (dict(loc=LOC), dict(loc=LOC, lines=[])):
            self.assertEqual(filters.evidence(dict(as_of="2026-10-11"), body),
                             dict(as_of="no_validity"))

        span = {"from": "2026-10-11", "to": "2026-10-12"}
        for valid, day, expected in [
            (span, "2026-10-10", "before_start"), (span, "2026-10-11", "within"),
            (span, "2026-10-12", "ended"), (span, "2026-10-13", "ended"),
            ({"from": "2026-10-11"}, "2026-10-11", "within"),
            ({"from": "2026-10-11"}, "2099-01-01", "within"),
            ({"from": "2026-10-11"}, "2026-10-10", "before_start"),
            (None, "2026-10-11", "no_validity"),
        ]:
            self.assertEqual(found(valid, as_of=day), dict(as_of=expected), (valid, day))
        for path, expected in [("cobalt", "inside"), ("cobalt/rules.md", "inside"),
                               ("cob", "outside"), ("cobalt/rules", "outside"),
                               ("ochre", "outside"), ("rules.md", "outside")]:
            self.assertEqual(found(span, path=path), dict(path=expected), path)
        self.assertEqual(found(span), {})
        self.assertEqual(found(span, path="ochre", as_of="2026-10-11", vault=["org"]),
                         dict(as_of="within", path="outside"))

    def test_vault_patterns_match_inside_one_segment_without_retries(self):
        for pattern, vault, expected in [
            ("org", "org", True), ("or", "org", False), ("org", "person/org", False),
            ("person/ira", "person/ira", True), ("person/ira", "person/irate", False),
            ("person/*", "person/ira", True), ("person/*", "org", False),
            ("person/*", "agent/quill", False), ("*", "org", True), ("*", "person/ira", False),
            ("*/*", "person/ira", True), ("*/*", "org", False), ("p*/i*a", "person/ira", True),
            ("p*/i*a", "person/iris", False), ("person/i.a", "person/ira", False),
            ("person/ira/", "person/ira", True), ("./org", "org", True),
            ("person/**", "person/ira", True), ("person/*ira*", "person/ira", True),
            ("person/*r*r*", "person/ira", False), ("person/i*i", "person/i", False),
            # Many wildcards must not multiply the work.
            ("person/" + "*a" * 30, "person/" + "a" * 30, True),
            ("person/" + "*a" * 30, "person/" + "a" * 29, False),
            ("person/" + "*a" * 30 + "b", "person/" + "a" * 60, False),
        ]:
            self.assertEqual(filters.selects(pattern, vault), expected, (pattern, vault))
        # Every short pattern and name, against a regular expression with the same meaning.
        names = ["".join(name) for size in range(7)
                 for name in itertools.product("ab", repeat=size)]
        checked = 0
        for size in range(6):
            for pattern in map("".join, itertools.product("ab*", repeat=size)):
                oracle = re.compile(".*".join(map(re.escape, pattern.split("*"))))
                for name in names:
                    checked += 1
                    self.assertEqual(filters.segment_matches(pattern, name),
                                     bool(oracle.fullmatch(name)), (pattern, name))
        self.assertEqual(checked, 364 * 127)

    def test_every_combination_names_a_filter_only_on_agreeing_evidence(self):
        days = ("no_validity", "before_start", "ended", "within")
        places = ("outside", "inside")
        results = ("hit", "miss", "unknown")
        seen = set()
        for selected in (["as_of"], ["path"], BOTH):
            evidence = [dict(as_of=day, path=place) for day in days for place in places]
            evidence += [{selected[0]: state} for state in (days, places)[selected[0] == "path"]
                         if len(selected) == 1]
            for original, in_vaults, found in itertools.product(results, (True, False), evidence):
                steps = filters.steps(selected)
                for outcome in itertools.product(results, repeat=len(steps)):
                    trials = [dict(without=names, result=result)
                              for names, result in zip(steps, outcome)]
                    if len(selected) > 1 and not filters.together(trials[:2]):
                        trials = trials[:2]
                    if original != "miss" or not in_vaults:
                        trials = []
                    assessment, responsible = filters.assess(
                        dict(result=original), in_vaults, trials, found)
                    seen.add(assessment)
                    case = (selected, original, in_vaults, found, trials)
                    self.assertIn(assessment, filters.ASSESSMENTS, case)
                    restored = [t["without"] for t in trials if t["result"] == "hit"]
                    excluding = [name for name in BOTH
                                 if found.get(name) not in (None, "within", "inside")]
                    named = (original == "miss" and in_vaults and len(restored) == 1
                             and all(t["result"] != "unknown" for t in trials)
                             and restored[0] == excluding)
                    self.assertEqual(bool(responsible), named, case)
                    if named:
                        self.assertEqual(responsible, restored[0], case)
                        self.assertEqual(assessment, {"as_of": "date_filter",
                                                      "path": "path_filter"}.get(
                            "+".join(responsible), "both_filters"), case)
                    elif original == "hit":
                        self.assertEqual(assessment, "not_hidden", case)
                    elif original == "unknown" or any(t["result"] == "unknown" for t in trials):
                        self.assertEqual(assessment, "incomplete", case)
                    elif not in_vaults:
                        self.assertEqual(assessment, "outside_searched_vaults", case)
                    else:
                        self.assertEqual(assessment,
                                         "unexplained" if restored else "not_restored", case)
        self.assertEqual(seen, set(filters.ASSESSMENTS))

    def test_readme_lists_every_assessment_and_evidence_word(self):
        text = (HERE / "README.md").read_text()
        section = text.split("## Find the filter that hid a line")[1].split("\n## ")[0]
        rows = [row.split("|")[1] for row in section.splitlines() if row.startswith("| `")]
        listed = [name for row in rows for name in re.findall(r"`([a-z_]+)`", row)]
        words = [word for name in filters.NAMES for word in filters.EXCLUDES[name]]
        self.assertEqual(sorted(listed), sorted([*filters.ASSESSMENTS, *words, "within", "inside"]))
        self.assertIn(f"{filters.TRIAL_PAGES} pages", section)
        self.assertIn(f"{filters.max_calls(BOTH, explain.MAX_PAGES)} MCP tool calls", section)
        self.assertIn(f"{filters.max_calls(['path'], explain.MAX_PAGES)} with one", section)


class Recorder:
    """Keeps every request and answer of a real server session."""

    def __init__(self, server):
        self.server = server
        self.calls = []

    def call(self, tool, args):
        sent = copy.deepcopy(args)
        ok, body, took = self.server.call(tool, args)
        self.calls.append((tool, sent, ok, copy.deepcopy(body)))
        return ok, body, took


class Isolated(unittest.TestCase):
    fixture = HERE.parent / "decision-recall/fixture"
    reader = ("--as", "agent:quill", "--for", "person:ira")
    note = "cobalt/rules.md"

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.root = self.home / "memory"
        self.env = dict(HOME=str(self.home), PATH=os.environ["PATH"],
                        GIT_CONFIG_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1")
        shutil.copytree(self.fixture, self.root)
        self.sync()

    def sync(self):
        result = subprocess.check_output(
            [BINARY, "sync", "--root", self.root, "--no-fetch"], env=self.env)
        self.assertTrue(json.loads(result)["ok"])

    def files(self):
        # Everything in the home but the index, where a server records its own activity.
        return {p: p.read_bytes() for p in self.home.rglob("*")
                if p.is_file() and self.root / "index" not in p.parents}

    def run_cli(self, query, line, *options, vault="org", note=None, reader=None, status=0,
                binary=BINARY):
        before = self.files()
        proc = subprocess.run(
            [sys.executable, HERE / "explain.py", "--binary", binary, "--root", self.root,
             *(reader or self.reader), "--vault", vault, "--note", note or self.note,
             "--line", str(line), *options, query],
            cwd=self.home, env=self.env, capture_output=True, text=True)
        self.assertEqual(proc.returncode, status, proc.stderr + proc.stdout)
        self.assertEqual(before, self.files())
        if status == 2:
            self.assertEqual(proc.stdout, "")
            return proc.stderr
        self.assertEqual(proc.stderr, "")
        if status:
            self.assertIn("unavailable", proc.stdout)
            return proc.stdout
        report = json.loads(proc.stdout)
        self.assertLessEqual(report["cost"]["calls"], report["cost"]["max_calls"])
        return report

    def session(self, *caller):
        with patch.dict(os.environ, self.env, clear=True):
            server = explain.mcp.Server(str(BINARY), str(self.root), list(caller or self.reader))

        def close():
            server.close()
            server.proc.stdout.close()

        self.addCleanup(close)
        server.handshake("search-explain-test", "1")
        return Recorder(server)

    def report(self, session, query, line, selected, note=None, **filters_):
        ref = dict(vault="org", note=note or self.note, lines=[line, line])
        search = dict(scope=["notes"], query=query, mode="words", limit=20, **filters_)
        return explain.filter_report(session, search, ref, selected)


class Workflow(Isolated):
    def test_date_only(self):
        both = ("--isolate", "as-of", "--isolate", "path")
        report = self.run_cli("Dune permits", 14, "--as-of", "2026-10-12", "--path", "cobalt",
                              *both)
        self.assertEqual(report, dict(
            selected=BOTH, kept=[], original=dict(MISS, hits_seen=1),
            trials=[dict(FOUND, without=["as_of"], hits_seen=3, searches=1),
                    dict(MISS, without=["path"], hits_seen=2, searches=1)],
            evidence=dict(as_of="ended", path="inside"), assessment="date_filter",
            responsible=["as_of"], cost=dict(searches=3, reads=4, calls=7, max_calls=24)))
        alone = self.run_cli("Dune permits", 14, "--as-of", "2026-10-12", "--isolate", "as-of")
        self.assertEqual(alone["assessment"], "date_filter")
        ok, line, _ = self.session().call("read", dict(vault="org", note=self.note,
                                                       lines=[14, 14]))
        self.assertTrue(ok)
        self.assertEqual(alone, self.run_cli("Dune permits", 14, "--as-of", "2026-10-12",
                                             "--isolate", "as-of", "--checksum",
                                             line["loc"]["checksum"]))
        self.assertEqual(alone["evidence"], dict(as_of="ended"))
        self.assertEqual(alone["cost"], dict(searches=2, reads=3, calls=5, max_calls=16))
        # The day before the end still finds the line, so there is nothing to explain.
        earlier = self.run_cli("Dune permits", 14, "--as-of", "2026-10-11", "--path", "cobalt",
                               *both)
        self.assertEqual(earlier["assessment"], "not_hidden")
        self.assertEqual(earlier["evidence"], dict(as_of="within", path="inside"))
        self.assertEqual(earlier["trials"], [])
        before = self.run_cli("Dune permits", 14, "--as-of", "2026-10-10", "--isolate", "as-of")
        self.assertEqual(before["assessment"], "date_filter")
        self.assertEqual(before["evidence"], dict(as_of="before_start"))
        future = self.run_cli("Sable", 17, "--as-of", "2026-10-12", "--isolate", "as-of",
                              note="slate/rules.md")
        self.assertEqual(future["assessment"], "date_filter")
        self.assertEqual(future["evidence"], dict(as_of="before_start"))
        source = self.run_cli("deposit", 2, "--as-of", "2026-10-11", "--isolate", "as-of",
                              note="sources/freight.md")
        self.assertEqual(source["assessment"], "date_filter")
        self.assertEqual(source["evidence"], dict(as_of="no_validity"))

    def test_project_only(self):
        report = self.run_cli("refunds", 12, "--as-of", "2026-10-11", "--path", "ochre",
                              "--isolate", "path", "--isolate", "as-of")
        self.assertEqual(report, dict(
            selected=BOTH, kept=[], original=dict(MISS, hits_seen=1),
            trials=[dict(MISS, without=["as_of"], hits_seen=1, searches=1),
                    dict(FOUND, without=["path"], rank=2, hits_seen=2, searches=1)],
            evidence=dict(as_of="within", path="outside"), assessment="path_filter",
            responsible=["path"], cost=dict(searches=3, reads=4, calls=7, max_calls=24)))
        for path, assessment, place in [("cobalt", "not_hidden", "inside"),
                                        ("cobalt/rules.md", "not_hidden", "inside"),
                                        ("cob", "path_filter", "outside"),
                                        ("cobalt/rules", "path_filter", "outside"),
                                        ("rules.md", "path_filter", "outside")]:
            with self.subTest(path=path):
                alone = self.run_cli("refunds", 12, "--path", path, "--isolate", "path")
                self.assertEqual(alone["assessment"], assessment)
                self.assertEqual(alone["evidence"], dict(path=place))
                self.assertEqual(alone["kept"], [])

    def test_interacting_filters_and_rebuild(self):
        args = ("Dune permits", 14, "--as-of", "2026-10-12", "--path", "ochre")
        both = ("--isolate", "as-of", "--isolate", "path")
        report = self.run_cli(*args, *both)
        # The other project's line with the same words fills a rank and is never the target.
        self.assertEqual(report, dict(
            selected=BOTH, kept=[], original=dict(MISS, hits_seen=1),
            trials=[dict(MISS, without=["as_of"], hits_seen=1, searches=1),
                    dict(MISS, without=["path"], hits_seen=2, searches=1),
                    dict(FOUND, without=BOTH, hits_seen=4, searches=1)],
            evidence=dict(as_of="ended", path="outside"), assessment="both_filters",
            responsible=BOTH, cost=dict(searches=4, reads=5, calls=9, max_calls=24)))
        for name in ("as-of", "path"):
            one = self.run_cli(*args, "--isolate", name)
            self.assertEqual(one["assessment"], "not_restored")
            self.assertEqual(one["responsible"], [])
            self.assertEqual(one["kept"], ["path" if name == "as-of" else "as_of"])
            self.assertEqual(one["evidence"], report["evidence"])
            self.assertEqual(one["cost"], dict(searches=2, reads=3, calls=5, max_calls=16))
        shutil.rmtree(self.root / "index")
        self.sync()
        self.assertEqual(report, self.run_cli(*args, *both))

    def test_wording_and_vault_scope_are_not_blamed_on_a_filter(self):
        wording = self.run_cli("image receipt refunds", 12, "--path", "cobalt",
                               "--isolate", "path")
        self.assertEqual(wording["assessment"], "not_restored")
        self.assertTrue(wording["original"]["partial_match"])
        self.assertTrue(wording["trials"][0]["partial_match"])
        self.assertEqual(wording["evidence"], dict(path="inside"))
        # The date excludes the line, and the wording would have missed it anyway.
        dated = self.run_cli("image receipt", 14, "--as-of", "2026-10-12", "--isolate", "as-of")
        self.assertEqual(dated["assessment"], "not_restored")
        self.assertEqual(dated["evidence"], dict(as_of="ended"))
        # The path excludes the line too. Without it, lines with more of the words come first.
        longer = self.run_cli("image receipt refunds", 12, "--path", "ochre", "--isolate", "path")
        self.assertEqual(longer["assessment"], "not_restored")
        self.assertEqual(longer["evidence"], dict(path="outside"))
        self.assertEqual(longer["trials"], [dict(MISS, without=["path"], hits_seen=1,
                                                 partial_match=True, searches=1)])
        for selector in ("person/ira", "person/*", "*/*"):
            scope = self.run_cli("refunds", 12, "--search-vault", selector, "--path", "ochre",
                                 "--isolate", "path")
            self.assertEqual(scope["assessment"], "outside_searched_vaults")
            self.assertEqual(scope["kept"], ["vault"])
            self.assertEqual(scope["trials"], [])
            self.assertEqual(scope["cost"], dict(searches=1, reads=2, calls=3, max_calls=16))
        for selector in ("org", "*", "./org"):
            scope = self.run_cli("refunds", 12, "--search-vault", selector, "--path", "ochre",
                                 "--isolate", "path")
            self.assertEqual(scope["assessment"], "path_filter")
            self.assertEqual(scope["kept"], ["vault"])

    def test_vault_patterns_select_as_the_server_does(self):
        session = self.session()
        ok, status, _ = session.call("status", {})
        self.assertTrue(ok)
        readable = status["server"]["vaults"]
        self.assertEqual(readable, ["agent/quill", "org", "person/ira"])
        for selector in (["org"], ["or"], ["*"], ["*/*"], ["person/*"], ["p*/i*a"], ["person/zoe"],
                         ["person/ira/"], ["./org"], ["team/none"], ["org", "agent/*"],
                         ["person/i.a"], ["agent/quill", "person/ira"], ["*g"], ["o*o"],
                         ["*/*i*"], ["*/*l*l"], ["*/**"], ["p*r*n/*r*"], ["*e*/*q*"]):
            with self.subTest(selector=selector):
                search = dict(scope=["notes"], query="refunds", vault=selector)
                ok, body, _ = session.call("search", search)
                self.assertTrue(ok)
                self.assertEqual(body["vaults"], [vault for vault in readable if any(
                    filters.selects(pattern, vault) for pattern in selector)])
                self.assertTrue(filters.within(search, body["vaults"]))

    def test_partial_word_fallback_is_flagged_on_a_restored_line(self):
        report = self.run_cli("BTA approval", 13, "--path", "ochre", "--isolate", "path")
        self.assertEqual(report["original"], dict(MISS, hits_seen=1, partial_match=True))
        self.assertEqual(report["trials"], [dict(FOUND, without=["path"], rank=2, hits_seen=2,
                                                 partial_match=True, searches=1)])
        self.assertEqual(report["assessment"], "path_filter")

    def test_capped_trial_is_not_a_miss(self):
        for i in range(4):
            (self.root / f"vaults/org/ivory/extra{i}.md").write_text(f"# Refunds {i}\n")
        self.sync()
        args = ("refunds", 12, "--path", "ochre", "--isolate", "path")
        capped = self.run_cli(*args, "--limit", "1")
        self.assertEqual(capped["original"], dict(MISS, hits_seen=1))
        self.assertEqual(capped["trials"], [dict(
            MISS, without=["path"], result="unknown", page=3, hits_seen=3, more=True,
            searches=3)])
        self.assertEqual(capped["assessment"], "incomplete")
        self.assertEqual(capped["responsible"], [])
        self.assertEqual(capped["cost"], dict(searches=4, reads=3, calls=7, max_calls=16))
        wide = self.run_cli(*args)
        self.assertEqual(wide["assessment"], "path_filter")
        self.assertEqual(wide["trials"][0]["result"], "hit")
        self.assertEqual(wide["trials"][0]["hits_seen"], 6)

    def test_inaccessible_missing_and_stale_citations_look_alike(self):
        options = ("--path", "ochre", "--as-of", "2026-10-12", "--isolate", "path",
                   "--isolate", "as-of")

        def check(note, **kwargs):
            return self.run_cli("holiday", 12, *options, vault="person/zoe", note=note, **kwargs)

        hidden = check("cobalt/quiet.md", status=1)
        self.assertEqual(hidden, check("cobalt/missing.md", status=1))
        self.assertEqual(hidden, self.run_cli("holiday", 100, *options, status=1))
        self.assertEqual(hidden, self.run_cli("holiday", 12, *options, "--checksum",
                                             "sha256:" + "0" * 64, status=1))
        self.assertEqual(hidden, self.run_cli(
            "holiday", 12, *options, status=1,
            reader=("--as", "agent:quill", "--for", "person:zoe", "--for", "person:ira")))
        for word in ("zoe", "quiet", "holiday", "pending", "{"):
            self.assertNotIn(word, hidden)
        # The owner gets a report for the same line, so the fixture has something to hide.
        own = check("cobalt/quiet.md", reader=("--as", "person:zoe"))
        self.assertEqual(own["assessment"], "path_filter")
        # An unreadable line costs one read. No search runs for it.
        session = self.session()
        with self.assertRaises(explain.Unavailable):
            explain.filter_report(session, dict(scope=["notes"], query="holiday", mode="words",
                                                limit=20, path="ochre"),
                                  dict(vault="person/zoe", note="cobalt/quiet.md",
                                       lines=[12, 12]), ["path"])
        self.assertEqual([(tool, ok) for tool, _, ok, _ in session.calls], [("read", False)])

    def test_requests_stay_within_the_original_vaults_and_caller(self):
        aside = tempfile.TemporaryDirectory()
        self.addCleanup(aside.cleanup)
        log = Path(aside.name) / "serve.log"
        wrapper = Path(aside.name) / "exograph-logged"
        wrapper.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$SERVE_LOG"\n'
                           'exec "$REAL_EXOGRAPH" "$@"\n')
        wrapper.chmod(0o700)
        self.env.update(SERVE_LOG=str(log), REAL_EXOGRAPH=str(BINARY))
        args = ("approval", 13, "--as-of", "2026-10-09", "--path", "ochre",
                "--isolate", "as-of", "--isolate", "path")
        report = self.run_cli(*args, binary=wrapper)
        self.assertEqual(report["assessment"], "both_filters")
        # One server process answers every request, started with the caller as given.
        self.assertEqual(log.read_text(), f"serve --root {self.root} {' '.join(self.reader)}\n")

        for vault in (None, ["org"]):
            scoped = dict(vault=vault) if vault else {}
            session = self.session()
            same = self.report(session, "approval", 13, BOTH, as_of="2026-10-09", path="ochre",
                               **scoped)
            self.assertEqual({k: v for k, v in same.items() if k != "kept"},
                             {k: v for k, v in report.items() if k != "kept"})
            self.assertEqual(same["cost"]["calls"], len(session.calls))
            self.assertEqual(same["cost"]["searches"],
                             sum(tool == "search" for tool, *_ in session.calls))
            read = dict(vault="org", note=self.note, lines=[13, 13], verbosity="detailed")
            base = dict(scope=["notes"], query="approval", mode="words", limit=20, **scoped)
            self.assertEqual([(tool, sent) for tool, sent, _, _ in session.calls], [
                ("read", read), ("search", dict(base, as_of="2026-10-09", path="ochre")),
                ("read", read), ("search", dict(base, path="ochre")),
                ("read", read), ("search", dict(base, as_of="2026-10-09")),
                ("read", read), ("search", base), ("read", read)])
            reads = [body for tool, _, _, body in session.calls if tool == "read"]
            self.assertTrue(all(body == reads[0] for body in reads))
            allowed = vault or ["agent/quill", "org", "person/ira"]
            hits = 0
            for tool, _, ok, body in session.calls:
                self.assertTrue(ok)
                if tool == "search":
                    self.assertEqual(body["vaults"], allowed)
                    for hit in body["hits"]:
                        hits += 1
                        self.assertEqual(hit["loc"]["vault"], "org")
                        if hit["loc"]["note"] == self.note:
                            self.assertEqual(hit["loc"]["checksum"], reads[0]["loc"]["checksum"])
            self.assertEqual(hits, same["original"]["hits_seen"]
                             + sum(trial["hits_seen"] for trial in same["trials"]))
            self.assertNotIn("zoe", json.dumps(session.calls))

        # The widest trial search does reach the private line for its owner.
        owner = self.session("--as", "person:zoe")
        ok, body, _ = owner.call("search", dict(scope=["notes"], query="approval",
                                                mode="words", limit=20))
        self.assertTrue(ok)
        self.assertIn(("person/zoe", "cobalt/quiet.md"),
                      [(hit["loc"]["vault"], hit["loc"]["note"]) for hit in body["hits"]])

    def test_prints_and_saves_no_text(self):
        args = ("Dune permits", 14, "--as-of", "2026-10-12", "--path", "ochre",
                "--isolate", "as-of", "--isolate", "path")
        report = json.dumps(self.run_cli(*args))
        for text in ("Dune", "permits", "kiln", "cobalt", "ochre", "rules", "ira", "quill",
                     "2026", "sha256", str(self.home)):
            self.assertNotIn(text, report)
        self.assertEqual(set(self.home.iterdir()), {self.root})
        # Local activity records the query of each search and nothing from the line.
        activity = b"".join(event.read_bytes()
                            for event in (self.root / "index").glob("events-v1.*"))
        self.assertIn(b"Dune permits", activity)
        self.assertNotIn(b"two kiln firings", activity)

    def test_isolate_needs_its_own_filter_once_and_no_other_action(self):
        for options in [("--isolate", "path"), ("--isolate", "as-of"),
                        ("--path", "ochre", "--isolate", "as-of"),
                        ("--as-of", "2026-10-12", "--isolate", "path"),
                        ("--path", "ochre", "--isolate", "path", "--isolate", "path"),
                        ("--path", "ochre", "--isolate", "vault"),
                        ("--path", "ochre", "--isolate", "path", "--refine"),
                        ("--path", "ochre", "--isolate", "path", "--snapshot", "saved.json"),
                        ("--path", "ochre", "--isolate", "path", "--compare", "saved.json")]:
            with self.subTest(options=options):
                error = self.run_cli("refunds", 12, *options, status=2)
                self.assertIn("--isolate", error)
        self.assertFalse((self.home / "saved.json").exists())


class Pager(Isolated):
    """The steps of the README, on the public eval/current question."""

    fixture = HERE.parents[1] / "eval/current/root"
    reader = ("--as", "agent:reader", "--for", "person:alex")
    note = "operations.md"

    def test_isolate_resolves_an_ambiguous_comparison(self):
        before = self.home / "before.json"
        subprocess.run(
            [sys.executable, HERE / "explain.py", "--binary", BINARY, "--root", self.root,
             *self.reader, "--vault", "org", "--note", self.note, "--line", "11",
             "--as-of", "2026-01-31", "--snapshot", before, "pager"],
            cwd=self.home, env=self.env, check=True, capture_output=True)
        saved = before.read_bytes()
        changed = ("pager", 11, "--as-of", "2026-02-01", "--path", "revisions.md")
        compared = subprocess.run(
            [sys.executable, HERE / "explain.py", "--binary", BINARY, "--root", self.root,
             *self.reader, "--vault", "org", "--note", self.note, "--line", "11",
             *changed[2:], "--compare", before, "pager"],
            cwd=self.home, env=self.env, check=True, capture_output=True, text=True)
        self.assertEqual(json.loads(compared.stdout)["assessment"], "ambiguous")
        self.assertEqual(json.loads(compared.stdout)["changes"], ["path", "as_of"])
        both = self.run_cli(*changed, "--isolate", "as-of", "--isolate", "path")
        self.assertEqual(both["assessment"], "both_filters")
        self.assertEqual(both["responsible"], BOTH)
        self.assertEqual([trial["result"] for trial in both["trials"]], ["miss", "miss", "hit"])
        self.assertEqual(both["cost"], dict(searches=4, reads=5, calls=9, max_calls=24))
        day = self.run_cli("pager", 11, "--as-of", "2026-02-01", "--path", "operations.md",
                           "--isolate", "as-of", "--isolate", "path")
        self.assertEqual(day["assessment"], "date_filter")
        self.assertEqual(day["evidence"], dict(as_of="ended", path="inside"))
        self.assertEqual([trial["result"] for trial in day["trials"]], ["hit", "miss"])
        self.assertEqual(day["cost"], dict(searches=3, reads=4, calls=7, max_calls=24))
        self.assertEqual(before.read_bytes(), saved)
        self.assertEqual(set(self.home.iterdir()), {self.root, before})

    def test_readme_commands_as_written(self):
        text = (HERE / "README.md").read_text()
        blocks = [text.split(heading)[1].split("```sh\n")[1].split("```")[0]
                  for heading in ("## Compare two searches", "## Find the filter that hid a line")]
        env = dict(self.env, TMPDIR=str(self.home), EXOGRAPH=str(BINARY),
                   example="examples/search-explain")
        proc = subprocess.run(["bash", "-e"], input="".join(blocks), cwd=HERE.parents[1],
                              env=env, capture_output=True, text=True)
        self.assertEqual((proc.returncode, proc.stderr), (0, ""))
        # The sync prints its own summary over several lines before the four reports.
        saved, day, both, isolated = map(json.loads, proc.stdout.splitlines()[-4:])
        self.assertEqual(proc.stdout.count("assessment"), 3)
        self.assertEqual(saved["rank"], 1)
        self.assertEqual(day["assessment"], "day_excluded")
        self.assertEqual((both["changes"], both["assessment"]), (["path", "as_of"], "ambiguous"))
        self.assertEqual(isolated["assessment"], "both_filters")
        self.assertEqual([(trial["result"], trial["rank"]) for trial in isolated["trials"]],
                         [("miss", None), ("miss", None), ("hit", 1)])
        prose = " ".join(text.split("## Find the filter that hid a line")[1].split())
        cost = isolated["cost"]
        self.assertIn(f"That took {cost['searches']} searches and {cost['reads']} reads.", prose)


if __name__ == "__main__":
    unittest.main()
