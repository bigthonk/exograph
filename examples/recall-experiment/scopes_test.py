#!/usr/bin/env python3
"""Run with --binary <exograph> to include the three real caller contexts."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import recall
import run
import scopes

BINARY = None


class Comparison(unittest.TestCase):
    def test_same_project_with_a_loss_is_not_recommended(self):
        cases = [{"project": name, "id": ident, "effect": effect}
                 for name, ident, effect in [
                     ("one", "a", "improved"), ("one", "b", "displaced"),
                     ("two", "a", "unchanged"), ("three", "a", "improved")]]
        self.assertFalse(scopes.propose(cases[:3])["cross_project_conflict"])
        self.assertEqual(scopes.propose(cases), {
            "cross_project_conflict": True,
            "expand_only_in": ["three"], "otherwise": "direct",
            "improved": ["one/a", "three/a"], "displaced": ["one/b"]})

    def test_rank_changes_include_falling_off_the_page(self):
        for before, after, effect in [(None, None, "unchanged"), (2, 2, "unchanged"),
                                      (4, 1, "improved"), (None, 5, "improved"),
                                      (1, 2, "displaced"), (5, None, "displaced")]:
            self.assertEqual(scopes.effect(before, after), effect)

    def test_incomplete_search_is_not_a_miss(self):
        args = {"scope": ["notes"], "limit": recall.LIMIT, "query": "rotation"}
        empty = {"hits": []}
        for flag in ("partial", "skipped", "unindexed"):
            with self.assertRaises(run.Broken):
                scopes.check_searches([(args, empty), (args, {flag: True, "hits": []})])
        with self.assertRaises(run.Broken):
            scopes.check_searches([(args, {"hits": [{"cut": True}]})])
        for changed in (dict(args, limit=6), dict(args, scope=["code"])):
            with self.assertRaises(run.Broken):
                scopes.check_searches([(args, empty), (changed, empty)])
        scopes.check_searches([(args, {"match": "partial", "more": True, "hits": []})])

    def test_missing_and_private_targets_fail_before_running_search(self):
        with self.assertRaisesRegex(ValueError, "missing question"):
            run.run("unused", scopes.TEAMS, {}, cases=scopes.TEAMS / "keys", only="missing")
        with tempfile.TemporaryDirectory() as tmp:
            cases = Path(tmp)
            for name in ("caller.json", "questions.tsv", "expected.tsv"):
                source = scopes.TEAMS / ("keys" if name == "caller.json" else "support")
                (cases / name).write_bytes((source / name).read_bytes())
            with self.assertRaisesRegex(ValueError, "not a note"):
                run.run("unused", scopes.TEAMS, {}, cases=cases)

    def test_real_comparison(self):
        if not BINARY:
            self.skipTest("needs --binary")
        here = Path(run.HERE)
        glossary = here / "glossary.json"
        before = glossary.read_bytes()
        output = subprocess.check_output([sys.executable, str(here / "scopes.py"),
                                          "--binary", BINARY])
        self.assertEqual(glossary.read_bytes(), before)
        report = json.loads(output)
        self.assertEqual(report["limit"], 5)
        self.assertEqual(report["alias"], {"weekly rotation": "on-call rota"})
        self.assertEqual(report["proposal"], {
            "cross_project_conflict": True,
            "expand_only_in": ["support"], "otherwise": "direct",
            "improved": ["support/handoff"], "displaced": ["keys/handoff", "keys/audit"]})
        cases = report["cases"] + report["withheld"]
        self.assertEqual([(c["project"], c["id"], c["direct"]["rank"], c["expanded"]["rank"])
                          for c in cases], [("support", "handoff", None, 1),
                                            ("keys", "handoff", 1, None),
                                            ("keys", "audit", 1, 2),
                                            ("paraphrase", "01", None, 1)])
        support, keys, audit, withheld = cases
        self.assertIsNone(support["direct"]["precision"])
        self.assertTrue(support["direct"]["missed_correction"])
        self.assertFalse(support["expanded"]["missed_correction"])
        self.assertEqual(keys["direct"]["precision"], 1)
        self.assertEqual(keys["expanded"]["precision"], 0)
        self.assertEqual(keys["expanded"]["hits"], recall.LIMIT)
        self.assertTrue(keys["expanded"]["missed_correction"])
        self.assertIsNone(audit["expanded"]["missed_correction"])
        self.assertEqual(withheld["proposed"], "direct")
        self.assertEqual(withheld["expanded"]["precision"], 1 / 3)
        for case in cases:
            vault = case["target"][0]
            for way in ("direct", "expanded"):
                first = case[way]["first"]
                if first:
                    self.assertEqual(first[0], vault)


if __name__ == "__main__":
    if "--binary" in sys.argv:
        at = sys.argv.index("--binary")
        BINARY = sys.argv[at + 1]
        del sys.argv[at:at + 2]
    unittest.main()
