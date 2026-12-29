"""Compare two relay handoffs against the recorded lines and receipts."""

import hashlib
import json
import unittest
from unittest.mock import patch

import audit
from test_audit import DECISIONS, HERE, PRIVATE, PUBLIC, RUNS, Reader


class Compare(unittest.TestCase):
    def setUp(self):
        self.reader = Reader()

    def compare(self, left, right):
        return audit.compare(self.reader, (*PUBLIC, left), (*PUBLIC, right),
                             [PUBLIC, PRIVATE], [DECISIONS], [RUNS])

    def check_citation(self, step, previous=None):
        loc = step["loc"]
        text = self.reader.notes[loc["vault"], loc["note"]]
        self.assertEqual(loc["checksum"], "sha256:" + hashlib.sha256(text.encode()).hexdigest())
        line, end = loc["lines"]
        self.assertEqual(line, end)
        source = json.loads(text.splitlines()[line - 1])
        parent = source.pop("derived_from", None)
        if previous:
            loc = previous["loc"]
            self.assertEqual(parent, [loc["vault"], loc["note"], previous["id"]])
        self.assertEqual(source, {k: v for k, v in step.items() if k not in ("kind", "loc", "receipt")})
        if "receipt" in step:
            receipt = step["receipt"]
            self.assertEqual(step["run"], receipt["record"]["run"])
            self.check_citation(dict(receipt["record"], loc=receipt["loc"]))

    def test_labelled_pairs(self):
        evaluation = json.loads((HERE / "eval/pairs.json").read_text())
        for case in evaluation["cases"]:
            with self.subTest(tips=case["tips"]):
                result = self.compare(*case["tips"])
                if case["common"]:
                    self.assertEqual(result["status"], "shared premise")
                    self.assertEqual(result["last_common"]["id"], case["common"])
                    self.check_citation(result["last_common"])
                else:
                    self.assertEqual(result["status"], "no common origin")
                    self.assertIsNone(result["last_common"])
                for side, expected in zip(("left", "right"), case["first"]):
                    diff = result[side]["first_difference"]
                    self.assertEqual(diff and diff["after"]["id"], expected)
                    path = result[side]["path"]
                    for index, step in enumerate(path):
                        self.check_citation(step, path[index - 1] if index else None)
                    if diff:
                        position = path.index(diff["after"])
                        assertions = [s for s in path[:position] if "certainty" in s]
                        self.assertEqual(diff["before"], assertions[-1] if assertions else None)

    def test_copy_correction_and_uncertainty(self):
        result = self.compare("bulletin", "dissent")
        self.assertEqual(result["last_common"]["certainty"], "hunch")
        self.assertEqual(result["left"]["first_difference"]["reasons"], ["certainty"])
        right = result["right"]
        self.assertEqual(right["first_difference"]["before"]["id"], "dispatch")
        self.assertEqual(right["first_difference"]["reasons"], ["inference"])
        self.assertEqual(right["path"][-2]["change"], "correction")
        self.assertEqual(right["path"][-1]["certainty"], "hunch")
        self.assertEqual(self.reader.reads.count(PUBLIC), 1)
        self.assertEqual(self.reader.reads.count(RUNS), 1)

    def test_measurements(self):
        field = self.compare("field", "dispatch")["left"]["first_difference"]
        self.assertIn("measurement", field["reasons"])
        self.assertEqual(field["after"]["receipt"]["record"]["result"], "fail")
        original = self.reader.notes[PUBLIC]
        field_row = next(json.loads(line) for line in original.splitlines() if '"field"' in line)
        field_row["id"] = "second"
        self.reader.notes[PUBLIC] = original + json.dumps(field_row) + "\n"
        result = self.compare("field", "second")
        self.assertEqual(result["shared_runs"], ["job-10"])
        for side in ("left", "right"):
            self.assertEqual(result[side]["first_difference"]["reasons"], ["certainty"])
        del field_row["derived_from"]
        self.reader.notes[PUBLIC] = original + json.dumps(field_row) + "\n"
        result = self.compare("field", "second")
        self.assertEqual(result["status"], "shared measurement")
        self.assertIsNone(result["right"]["first_difference"])
        del self.reader.notes[RUNS]
        result = self.compare("field", "dispatch")
        self.assertEqual(result["status"], "partial")
        self.assertIn("unresolved measurement", result["left"]["first_difference"]["reasons"])

    def test_limits_and_corrections(self):
        with patch.object(audit, "MAX_RECORDS", 3):
            result = self.compare("bulletin", "dissent")
            self.assertEqual(result["status"], "partial")
            self.assertIsNone(result["last_common"])
            result = self.compare("bulletin", "dispatch")
            self.assertEqual(result["status"], "partial")
            self.assertEqual(result["last_common"]["id"], "brief")
            self.assertEqual(result["left"]["first_difference"]["after"]["id"], "digest")
        result = self.compare("counter", "dissent")
        self.assertIsNone(result["left"]["first_difference"])
        self.assertEqual(result["right"]["first_difference"]["reasons"], ["correction"])
        self.reader.notes[PUBLIC] = self.reader.notes[PUBLIC].replace('"correction"', '"invalid"')
        self.assertEqual(self.compare("brief", "bulletin")["status"], "partial")

    def test_incomplete_ancestry(self):
        for left, right in [("missing", "brief"), ("loop-a", "loop-b"), ("loop-a", "guess")]:
            result = self.compare(left, right)
            self.assertEqual(result["status"], "partial")
            self.assertIsNone(result["last_common"])
            self.assertIsNone(result["right"]["first_difference"])
        self.reader.changes[PRIVATE] = dict(truncated=True, next=[2, 4])
        result = self.compare("summary", "notice")
        self.assertEqual(result["status"], "partial")
        self.assertIsNone(result["last_common"])
        self.reader.changes.clear()
        del self.reader.notes[PRIVATE]
        self.assertEqual(result, self.compare("summary", "notice"))

    def test_distinct_claims_and_qualified_ids(self):
        self.reader.notes[PRIVATE] = self.reader.notes[PUBLIC]
        args = (self.reader, (*PUBLIC, "bulletin"), (*PRIVATE, "bulletin"),
                [PUBLIC, PRIVATE], [], [])
        # Only the tip lives in the other vault. Both point to the public digest.
        self.assertEqual(audit.compare(*args)["last_common"]["id"], "digest")
        self.reader.notes[PRIVATE] = self.reader.notes[PRIVATE].replace('"org"', '"person/alex"').replace(
            "reports.md", "bridge.md")
        self.assertEqual(audit.compare(*args)["status"], "no common origin")
        self.reader.notes[PRIVATE] = self.reader.notes[PRIVATE].replace("Relay R", "Relay S")
        self.assertEqual(audit.compare(*args)["status"], "different claims")
