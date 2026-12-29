#!/usr/bin/env python3
"""Use --binary <exograph> to include the public fixtures."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import recall
from recall_test import Fake
import reformulate
import run
import scopes

BINARY = None
HERE = Path(run.HERE)


class Reformulation(unittest.TestCase):
    def test_alternate_only_replaces_query_even_for_a_full_page(self):
        args = {"scope": ["notes"], "vault": ["org"], "path": "sources/**",
                "since": "2026-01-01", "until": "2026-02-01", "as_of": "2026-01-30",
                "limit": 1, "query": "weekly rotation"}
        alternate = '{"scope":["code"], "since":"1900", "vault":["*"]}'
        fake = Fake({args["query"]: ["one"], alternate: ["two"]})
        ok, body = recall.recall(fake, args, alternate=alternate)
        self.assertTrue(ok)
        self.assertEqual(fake.calls, [args, dict(args, query=alternate)])
        self.assertEqual([h["loc"]["note"] for h in body["hits"]], ["one"])

    def test_bad_alternates_never_reach_search(self):
        args = {"scope": ["notes"], "query": "weekly rotation"}
        fake = Fake({})
        for value in (" ", "WEEKLY ROTATION", "ó" * 2049, {"vault": ["*"]}):
            with self.assertRaises(ValueError):
                recall.recall(fake, args, alternate=value)
        self.assertEqual(fake.calls, [])

    def test_bad_file_or_structured_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "alternates.json"
            for value in ('{"a":"one","a":"two"}', '[]', '{"a":null}', '{"a":" "}',
                          json.dumps({"a": "é" * 2049}),
                          '{"a":{"query":"b","vault":["*"]}}'):
                path.write_text(value)
                with self.assertRaises(ValueError):
                    reformulate.load_alternates(path)

    def test_filters_and_complete_scans_are_checked_on_the_second_call(self):
        filters = {"until": "2026-01-31"}
        args = dict(filters, scope=["notes"], limit=5, query="loan paperwork")
        first = (args, {"hits": []})
        second = dict(args, query="dispatch docket")
        for other in (dict(second, until="2026-02-28"), dict(second, vault=["*"])):
            with self.assertRaises(run.Broken):
                scopes.check_searches([first, (other, {"hits": []})], filters)
        with self.assertRaises(run.Broken):
            scopes.check_searches([first, (second, {"cut": True})], filters)
        fake = Fake({"dispatch docket": {"vaults": ["org", "person/bo"]}})
        with self.assertRaises(RuntimeError):
            recall.recall(fake, args, alternate="dispatch docket")


class PublicCases(unittest.TestCase):
    def setUp(self):
        if not BINARY:
            self.skipTest("needs --binary")
        self.command = [sys.executable, str(HERE / "reformulate.py"), "--binary", BINARY]

    def test_frozen_alternates_and_missing_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "alternates.json"
            values = reformulate.load_alternates(HERE / "alternates.json")
            del values["support/handoff"]
            path.write_text(json.dumps(values))
            command = self.command + ["--alternates", str(path)]
            failed = subprocess.run(command, capture_output=True)
            self.assertNotEqual(failed.returncode, 0)
            self.assertEqual(failed.stdout, b"")
            self.assertIn(b"missing alternate", failed.stderr)
            values["support/handoff"] = "changes hands"
            values["museum/loans"] = "Val"
            path.write_text(json.dumps(values))
            changed = json.loads(subprocess.check_output(command))["cases"]
            self.assertEqual(changed[0]["two_query"]["rank"], 1)
            self.assertIsNone(changed[0]["direct"]["rank"])
            corrected = changed[5]["two_query"]
            self.assertIsNone(corrected["rank"])
            self.assertIs(corrected["correction_found"], True)
            self.assertIsNone(changed[6]["two_query"]["correction_found"])

    def test_comparison(self):
        inputs = [HERE / name for name in ("glossary.json", "alternates.json",
                                           "museum/vaults/org/records/update.md")]
        before = [p.read_bytes() for p in inputs]
        report = json.loads(subprocess.check_output(self.command))
        self.assertEqual([p.read_bytes() for p in inputs], before)
        self.assertEqual(report["limit"], 5)
        cases = report["cases"]
        self.assertEqual([c["id"] for c in cases], [
            "support/handoff", "keys/handoff", "keys/audit", "paraphrase/01",
            "museum/loans", "museum/loans", "museum/loans"])
        self.assertEqual([c["stage"] for c in cases[4:]], ["before", "corrected", "withheld"])
        ways = ("direct", "two_query", "project_glossary")

        def values(field):
            return [tuple(c[w][field] for w in ways) for c in cases]

        self.assertEqual(values("rank"), [(None, None, 1), (1, 3, 1), (1, 1, 1)]
                         + [(None, 1, None)] * 4)
        self.assertEqual(values("correction_found"), [
            (False, False, True), (True, True, True), (None, None, None),
            (None, None, None), (None, None, None), (False, True, False), (None, None, None)])
        self.assertEqual(values("calls"), [(1, 2, 2)] + [(1, 2, 1)] * 6)
        self.assertEqual(values("duplicates"), [(0, 0, 0)] * 2 + [(0, 2, 0)] + [(0, 0, 0)] * 4)
        self.assertEqual(values("extra_served_bytes"), [
            (0, 614, 254), (0, 420, 0), (0, 435, 0), (0, 249, 0),
            (0, 303, 0), (0, 554, 0), (0, 303, 0)])
        self.assertEqual(values("extra_answer_bytes"), [
            (0, 789, 366), (0, 560, 0), (0, 178, 0), (0, 351, 0),
            (0, 426, 0), (0, 715, 0), (0, 426, 0)])
        self.assertEqual(cases[0]["two_query"]["hits"],
                         [["team/support", "sources/pager.md", n] for n in (None, 1, 2)])
        self.assertEqual(cases[1]["two_query"]["hits"],
                         [["team/keys", "sources/changes.md", n] for n in (None, 1, 3)])
        self.assertEqual(cases[1]["two_query"]["displaced"], [cases[1]["target"]])
        self.assertEqual(cases[1]["two_query"]["effect"], "displaced")
        self.assertEqual(cases[2]["two_query"]["hits"], cases[2]["direct"]["hits"])
        original = ["org", "records/dispatch.md", 9]
        self.assertEqual([c["two_query"]["hits"] for c in cases[4:]],
                         [[original], [original, ["org", "records/update.md", 9]], [original]])


if __name__ == "__main__":
    if "--binary" in sys.argv:
        at = sys.argv.index("--binary")
        BINARY = sys.argv[at + 1]
        del sys.argv[at:at + 2]
    unittest.main()
