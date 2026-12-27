"""Run against the portable binary. All roots, people and decisions are synthetic."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock

import explain

HERE = Path(__file__).resolve().parent
BINARY = Path(os.environ.get(
    "EXOGRAPH", HERE.parents[1] / "rattle/rust/target/debug/exograph")).resolve()


def retries(report):
    return [json.loads(row.removeprefix("Tested "))
            for row in report.splitlines() if row.startswith("Tested ")]


class Incomplete(unittest.TestCase):
    ref = dict(vault="org", note="rules.md", lines=[1, 1])
    search = dict(query="blue", mode="words", scope=["notes"])
    loc = dict(**ref, checksum="sha256:" + "a" * 64)
    read = dict(loc=loc, vaults=["org"], text="blue", truncated=False)
    page = dict(hits=[], more=False, vaults=["org"])

    def test_unavailable_read_stops_before_search(self):
        for ok, body in [(False, {"error": {"message": "private"}}),
                         (True, dict(self.read, truncated=True, cut=True)),
                         (True, dict(self.read, loc=dict(self.loc, note="other.md")))]:
            server = Mock()
            server.call.return_value = ok, body, 0
            with self.assertRaises(explain.Unavailable):
                explain.explain(server, self.search, self.ref)
            server.call.assert_called_once_with("read", dict(self.ref, verbosity="detailed"))

    def test_incomplete_search_never_means_no_match(self):
        more = dict(self.page, more=True, cursor="next")
        stale = dict(self.loc, checksum="sha256:" + "b" * 64)
        hit = dict(loc=stale, scope="notes", score=1)
        for pages in [
            [dict(self.page, unindexed={"notes": True})],
            [dict(self.page, partial=[{"vault": "org", "note": "rules.md"}])],
            [dict(self.page, partial=[{"repo": "example.test/kit/app"}])],
            [dict(self.page, skipped=[{"scope": "notes", "filter": "path"}])],
            [dict(self.page, hits=[dict(hit, loc=self.loc, cut=True)])],
            [dict(self.page, hits=[dict(hit, loc=dict(self.loc, cut=True))])],
            [more, dict(self.page, match="partial", words=2)],
            [dict(self.page, hits=[hit])],
            [more, dict(self.page, vaults=[])],
            [more] * explain.MAX_PAGES,
        ]:
            with self.subTest(pages=pages):
                server = Mock()
                server.call.side_effect = [(True, b, 0) for b in [self.read, *pages, self.read]]
                with self.assertRaises(explain.Unavailable):
                    explain.explain(server, self.search, self.ref)

    def test_changed_read_withholds_the_report(self):
        server = Mock()
        server.call.side_effect = [(True, b, 0) for b in
                                   [self.read, self.page, dict(self.read, text="changed")]]
        with self.assertRaises(explain.Unavailable):
            explain.explain(server, self.search, self.ref)
        self.assertEqual([call.args[0] for call in server.call.call_args_list],
                         ["read", "search", "read"])

    def test_refinement_budget_and_filters(self):
        search = dict(self.search, query="blue-green?", vault=["org"], path="rules.md",
                      limit=1, as_of="2026-11-01")
        read = dict(self.read, text="Blue green boat")
        title = dict(loc={k: v for k, v in self.loc.items() if k != "lines"},
                     scope="notes", score=1)
        more = dict(self.page, hits=[title], more=True, cursor="next")
        server = Mock()
        pages = [more] * 9 + [self.page] + [more] * 4
        server.call.side_effect = [(True, b, 0) for b in [read, *pages, read]]
        report = explain.explain(server, search, self.ref, refine=True)
        self.assertEqual(server.call.call_count, 16)
        self.assertEqual([row["result"] for row in retries(report)], ["unknown", "unknown"])
        self.assertEqual([row["rank"] for row in retries(report)], [None, None])
        calls = server.call.call_args_list[1:-1]
        for start, count, query in [(0, 10, "blue-green?"), (10, 2, "blue green"),
                                    (12, 2, "Blue green boat")]:
            for i in range(count):
                args = dict(search, query=query)
                if i:
                    args["cursor"] = "next"
                self.assertEqual(calls[start + i].args, ("search", args))

    def test_no_extra_search_by_default_or_on_full_hit(self):
        hit = dict(loc=self.loc, scope="notes", score=1)
        search = dict(self.search, query="blue?")
        for refine, page in [(False, self.page), (True, dict(self.page, hits=[hit]))]:
            server = Mock()
            server.call.side_effect = [(True, b, 0) for b in [self.read, page, self.read]]
            report = explain.explain(server, search, self.ref, refine=refine)
            self.assertFalse(retries(report))
            self.assertEqual(server.call.call_count, 3)

    def test_refinement_requires_stable_scope_revision_and_complete_answers(self):
        stale = dict(self.loc, checksum="sha256:" + "b" * 64)
        hit = dict(loc=self.loc, scope="notes", score=1)
        search = dict(self.search, query="blue?")
        for pages in [
            [None],
            [dict(self.page, vaults=["org", "person/ira"])],
            [dict(self.page, hits=[dict(hit, loc=stale)])],
            [dict(self.page, hits=[hit], unindexed={"notes": True})],
            [dict(self.page, hits=[hit]), dict(self.read, loc=stale)],
        ]:
            with self.subTest(pages=pages):
                server = Mock()
                server.call.side_effect = [(True, b, 0) for b in [self.read, self.page, *pages]]
                with self.assertRaises(explain.Unavailable):
                    explain.explain(server, search, self.ref, refine=True)

    def test_first_hit_is_ambiguous_with_more_hits_on_this_or_the_next_page(self):
        hit = dict(loc=self.loc, scope="notes", score=1)
        other = dict(hit, loc=dict(self.loc, lines=[2, 2]))
        for page in [dict(self.page, hits=[hit], more=True, cursor="next"),
                     dict(self.page, hits=[hit, other])]:
            with self.subTest(page=page):
                server = Mock()
                server.call.side_effect = [(True, b, 0) for b in
                                           [self.read, self.page, page, self.read]]
                report = explain.explain(server, dict(self.search, query="blue?"), self.ref,
                                         refine=True, checksum=self.loc["checksum"])
                row, = retries(report)
                self.assertEqual(row["rank"], 1)
                self.assertEqual(row["hits_seen"], len(page["hits"]))
                self.assertTrue(row["ambiguous"])


class Workflow(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.root = self.home / "memory"
        self.env = dict(HOME=str(self.home), PATH=os.environ["PATH"],
                        GIT_CONFIG_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1")
        shutil.copytree(HERE.parent / "decision-recall/fixture", self.root)
        with (self.root / "exograph.toml").open("a", encoding="utf-8") as config:
            config.write('\n[agents.pen]\nowner = "person:ira"\n')
        self.sync()
        before = self.evidence()
        self.addCleanup(lambda: self.assertEqual(before, self.evidence()))

    def sync(self):
        result = subprocess.check_output(
            [BINARY, "sync", "--root", self.root, "--no-fetch"], env=self.env)
        self.assertTrue(json.loads(result)["ok"])

    def evidence(self):
        # Include vault metadata and write logs, exclude normal server index activity.
        return {p: p.read_bytes() for p in self.home.rglob("*")
                if p.is_file() and self.root / "index" not in p.parents}

    def run_cli(self, query, line, *options, vault="org", note="cobalt/rules.md",
                reader=("--as", "agent:quill", "--for", "person:ira"), status=0):
        proc = subprocess.run(
            [sys.executable, HERE / "explain.py", "--binary", BINARY, "--root", self.root,
             *reader, "--vault", vault, "--note", note, "--line", str(line), *options, query],
            cwd=self.home, env=self.env, capture_output=True, text=True)
        self.assertEqual(proc.returncode, status, proc.stderr)
        self.assertEqual(proc.stderr, "")
        return proc.stdout

    def test_synonym_and_rebuild(self):
        result = self.run_cli("image receipt refunds", 12)
        self.assertIn("did not return this line", result)
        self.assertIn("partial matches", result)
        self.assertIn('["image", "receipt"]', result)
        retry = next(row for row in result.splitlines() if row.startswith("Try this wording"))
        self.assertEqual(json.loads(retry.split("search ", 1)[1]), {
            "scope": ["notes"], "mode": "literal", "query": "Photo proof",
            "path": "cobalt/rules.md", "vault": ["org"]})
        self.assertIn("returned this line", self.run_cli(
            "Photo proof", 12, "--mode", "literal", "--search-vault", "org",
            "--path", "cobalt/rules.md"))
        self.assertIn('"lines": [12, 12]', result)
        self.assertIn("ranking", result)
        for event in (self.root / "index").glob("events-v1.*"):
            self.assertNotIn(b"Photo proof is mandatory", event.read_bytes())
        shutil.rmtree(self.root / "index")
        self.sync()
        self.assertEqual(result, self.run_cli("image receipt refunds", 12))

    def test_punctuation_near_duplicates_and_rebuild(self):
        args = ("Photo-proof?", 12, "--mode", "literal", "--limit", "1")
        self.assertFalse(retries(self.run_cli(*args)))
        report = self.run_cli(*args, "--refine")
        self.assertIn("did not return this line", report)
        short, long = retries(report)
        self.assertEqual(short["search"], dict(scope=["notes"], query="Photo proof",
                                               mode="literal", limit=1))
        self.assertTrue(short["ambiguous"])
        self.assertEqual(short["result"], "hit")
        self.assertEqual(short["rank"], 2)
        self.assertEqual(short["page"], 2)
        self.assertEqual(long["search"]["query"], "Photo proof is mandatory")
        self.assertEqual(long["rank"], 1)
        self.assertFalse(long["ambiguous"])
        shutil.rmtree(self.root / "index")
        self.sync()
        self.assertEqual(report, self.run_cli(*args, "--refine"))

    def test_refinement_never_promotes_lookalikes(self):
        for options in [("--as-of", "2026-10-12"), ("--path", "ochre"),
                        ("--search-vault", "person/ira")]:
            with self.subTest(options=options):
                report = self.run_cli("Dune-permits?", 14, "--mode", "literal",
                                      "--refine", *options)
                short, long = retries(report)
                self.assertEqual(short["search"]["query"], "Dune permits")
                self.assertEqual(short["hits_seen"], 0 if "--search-vault" in options else 1)
                for row in (short, long):
                    self.assertIsNone(row["rank"])
                    self.assertEqual(row["result"], "miss")
                self.assertNotIn("Try this wording", report)

    def test_refinement_access_and_revision(self):
        def denied(note):
            return self.run_cli("holiday?", 12, "--refine", vault="person/zoe",
                                note=note, status=1)

        hidden = denied("cobalt/quiet.md")
        self.assertEqual(hidden, denied("cobalt/missing.md"))
        self.assertEqual(hidden, self.run_cli("Photo-proof?", 12, "--refine", "--checksum",
                                             "sha256:" + "0" * 64, status=1))
        self.assertNotIn("holiday", hidden)
        self.assertFalse(retries(hidden))

    def test_delegated_partial_retry(self):
        reader = ("--as", "agent:quill", "--for", "person:ira", "--for", "agent:pen")
        report = self.run_cli("BTA approval?", 13, "--refine", reader=reader)
        partial, full = retries(report)
        self.assertTrue(partial["partial_match"])
        self.assertEqual(partial["rank"], 2)
        self.assertFalse(full["partial_match"])
        self.assertEqual(full["rank"], 1)

    def test_abbreviation_in_fallback(self):
        result = self.run_cli("BTA approval", 13)
        self.assertIn("partial matches", result)
        self.assertIn("returned this line", result)
        self.assertIn('["BTA"]', result)
        self.assertIn("Baggage travel allowance", result)

    def test_renamed_project(self):
        result = self.run_cli("Lark blue badges", 14, "--mode", "literal",
                              note="slate/rules.md")
        self.assertIn("did not return this line", result)
        self.assertIn("Swift accepts blue badges", result)
        self.assertIn("literal phrase", result)

    def test_hidden_missing_and_wrong_span_look_alike(self):
        def check(note, **kwargs):
            return self.run_cli("holiday", 12, vault="person/zoe", note=note, **kwargs)

        hidden = check("cobalt/quiet.md", status=1)
        self.assertEqual(hidden, check("cobalt/missing.md", status=1))
        self.assertEqual(hidden, self.run_cli("holiday", 100, status=1))
        self.assertEqual(hidden, self.run_cli("holiday", 12, note="Cobalt rules", status=1))
        self.assertIn("unavailable", hidden)
        for word in ("zoe", "quiet", "holiday", "pending"):
            self.assertNotIn(word, hidden)
        self.assertIn("holiday approval is pending",
                      check("cobalt/quiet.md", reader=("--as", "person:zoe")))

    def test_scope(self):
        result = self.run_cli("refunds", 12, "--search-vault", "person/ira")
        self.assertIn("outside the searched vaults", result)
        self.assertIn("outside the search path",
                      self.run_cli("refunds", 12, "--path", "ochre"))

    def test_full_delegation_chain(self):
        actor = ("--as", "agent:quill")
        expected = self.run_cli("refunds", 12, reader=actor + ("--for", "person:ira > agent:pen"))
        self.assertEqual(expected, self.run_cli(
            "refunds", 12, reader=actor + ("--for", "person:ira", "--for", "agent:pen")))
        # Dropping the first identity here would turn an invalid chain into a valid one.
        denied = self.run_cli("refunds", 12, status=1,
                              reader=actor + ("--for", "person:zoe", "--for", "person:ira"))
        self.assertIn("unavailable", denied)

    def test_exclusive_end_and_future_replacement(self):
        undated = self.run_cli("Dune permits", 14)
        self.assertIn("returned this line", undated)
        self.assertIn("no date filter", undated)
        old = self.run_cli("Dune permits", 14, "--as-of", "2026-10-12")
        self.assertIn("did not return this line", old)
        self.assertIn("stopped applying on 2026-10-12", old)
        self.assertIn("replacement", old)
        self.assertIn('"lines": [15, 15]', old)
        earlier = self.run_cli("Dune permits", 14, "--as-of", "2026-10-11")
        self.assertIn("returned this line", earlier)
        self.assertNotIn("stopped applying", earlier)
        future = self.run_cli("Sable", 17, "--as-of", "2026-10-12", note="slate/rules.md")
        self.assertIn("starts on 2099-01-01", future)

    def test_source_without_validity(self):
        result = self.run_cli("deposit", 2, "--as-of", "2026-10-11", note="sources/freight.md")
        self.assertIn("no recorded validity", result)
        self.assertNotIn("stopped applying", result)

    def test_cutoff_requires_an_actual_later_hit(self):
        result = self.run_cli("BTA approval", 13, "--limit", "1")
        self.assertIn("page 2", result)
        self.assertIn("rank 2", result)
        self.assertIn("first page", result)
        self.assertIn("did not return this line", self.run_cli("BTA approval", 12, "--limit", "1"))


if __name__ == "__main__":
    unittest.main()
