"""Can one plan cover all three current questions for five credits?"""

from copy import deepcopy
from itertools import product
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import portfolio

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / "exploration"
sys.path.insert(0, str(SOURCE))
import explore  # noqa: E402

ALLOWED = HERE / "eval/allowed.json"
RETRY = "retry_after_ack_loss"


def sample():
    data = json.loads((SOURCE / "sample.json").read_text())
    data["policy"].update(minutes=17, per_topic=2)
    return data


class Portfolio(unittest.TestCase):
    def setUp(self):
        self.report = explore.propose(sample())
        self.ids = {c["request"]["test_id"]: c["request"]["id"]
                    for c in self.report["candidates"]}
        self.allowed = json.loads(ALLOWED.read_text())
        self.retry = self.allowed[self.ids[RETRY]]
        self.restart = self.allowed[self.ids["restart"]]["persist"]

    def plan(self, budget=5):
        return portfolio.compare(self.report, self.allowed, budget)

    def test_five_credits(self):
        report = explore.propose(sample())
        self.assertEqual(len(report["candidates"]), 3)
        with tempfile.TemporaryDirectory() as home:
            result = subprocess.run(
                [sys.executable, "-IB", str(HERE / "portfolio.py"), "--budget", "5",
                 str(ALLOWED)], input=json.dumps(report), capture_output=True, text=True,
                env={"HOME": home, "PATH": os.environ["PATH"]}, cwd=home, check=True)
            self.assertEqual(os.listdir(home), [])
        answer = json.loads(result.stdout)
        self.assertEqual(answer, self.plan())
        self.assertEqual(answer["status"], "complete")
        self.assertEqual(answer["portfolio"]["cost"], 5)
        self.assertEqual(answer["portfolio"]["covered"], sorted(self.ids))
        self.assertEqual(answer["portfolio"]["remaining"], {})
        shared = answer["portfolio"]["measurements"]
        self.assertEqual([m["operation"] for m in shared], ["index-v1", "storage-v1"])
        self.assertEqual([r["predict"] for r in shared[1]["readings"]],
                         [self.restart["predict"], self.retry["count"]["predict"]])
        self.assertEqual(answer["per_question"]["cost"], 4)
        self.assertEqual(answer["per_question"]["covered"], ["restart", RETRY])
        self.assertEqual([m["operation"] for m in answer["per_question"]["measurements"]],
                         ["storage-v1", "storage-v1"])

    def test_incompatible_substitution_and_low_budgets(self):
        answer = self.plan(2)
        self.assertEqual(answer["portfolio"]["covered"], ["restart", RETRY])
        self.assertEqual(answer["portfolio"]["remaining"], {"rename": "budget trade-off"})
        self.assertEqual(len(answer["per_question"]["covered"]), 1)
        self.assertEqual([r["differences"] for r in answer["rejected_overlaps"]],
                         [["operation"], ["operation"]])
        for budget in (0, 1):
            low = self.plan(budget)
            self.assertEqual(low["status"], "complete")
            self.assertEqual(low["excluded"][0]["reason"], "identical predictions")
            self.assertEqual(low["portfolio"]["measurements"], [])
            self.assertEqual(set(low["portfolio"]["remaining"]), set(self.ids))

    def test_identity_checks_every_field_even_with_equal_names(self):
        self.retry["persist"] = self.retry.pop("count")
        for field, value in [("operation", "storage-v2"),
                             ("replace", {"writer-v1": "instrumented-writer-v2"}),
                             ("premises", {"fixture": "empty-v1"}),
                             ("authorization", "lab-B")]:
            with self.subTest(field=field):
                before = self.restart[field]
                self.restart[field] = value
                answer = self.plan(2)
                self.assertEqual(len(answer["portfolio"]["covered"]), 1)
                self.assertIn(dict(pair=[["restart", "persist"], [RETRY, "persist"]],
                                   differences=[field]), answer["rejected_overlaps"])
                self.restart[field] = before

    def test_cheaper_private_alternative_does_not_hide_shared_measurement(self):
        self.retry["solo"] = dict(self.retry["count"], cost=1, operation="retry-only")
        self.assertEqual(self.plan(2)["portfolio"]["covered"], ["restart", RETRY])
        self.assertEqual(self.plan(1)["portfolio"]["covered"], [RETRY])

    def test_best_coverage_and_cost_against_exhaustive_subsets(self):
        # Three independently priced operations, including two that overlap.
        for costs in product((1, 2, 4), repeat=3):
            index, shared, solo = costs
            self.allowed[self.ids["rename"]]["index"]["cost"] = index
            self.retry["count"]["cost"] = self.restart["cost"] = shared
            self.retry["solo"] = dict(self.retry["count"], cost=solo, operation="retry-only")
            for budget in range(9):
                expected = min((-int(i) - int(s) - int(s or t), cost)
                               for i, s, t in product((0, 1), repeat=3)
                               if (cost := i * index + s * shared + t * solo) <= budget)
                answer = self.plan(budget)["portfolio"]
                self.assertEqual((-len(answer["covered"]), answer["cost"]), expected)

    def test_stable_tie_and_no_mutation(self):
        self.retry["alias"] = deepcopy(self.retry["count"])
        before = deepcopy((self.report, self.allowed))
        answer = self.plan()
        self.assertEqual(before, (self.report, self.allowed))
        self.report["candidates"].reverse()
        self.allowed[self.ids[RETRY]] = dict(reversed(self.retry.items()))
        self.restart["premises"] = dict(reversed(self.restart["premises"].items()))
        self.assertEqual(answer, self.plan())
        self.assertEqual(len(answer["portfolio"]["measurements"]), 2)
        readings = answer["portfolio"]["measurements"][1]["readings"]
        self.assertEqual([r["option"] for r in readings], ["persist", "alias"])

    def test_conflicting_predictions_for_the_same_reading(self):
        self.retry["alias"] = deepcopy(self.retry["count"])
        first = next(iter(self.retry["alias"]["predict"]))
        self.retry["alias"]["predict"][first] = "different"
        with self.assertRaises(ValueError):
            self.plan()

    def test_partial_upstream_discards_everything(self):
        self.report["coverage"] = "incomplete"
        self.assertEqual(self.plan(), {"status": "incomplete",
                                       "reason": "incomplete proposal coverage"})

    def test_pending_request_cannot_reenter_via_an_old_permission(self):
        data = sample()
        request = self.report["candidates"][0]["request"]
        self.assertEqual(request["test_id"], RETRY)
        data["history"].append(dict(request=request))
        self.report = explore.propose(data)
        answer = self.plan()
        self.assertEqual(answer["portfolio"]["covered"], ["rename", "restart"])
        self.assertNotIn(request["id"], json.dumps(answer))
        self.assertNotIn(RETRY, json.dumps(answer))

    def test_empty_scope_and_input_limits(self):
        self.assertEqual(portfolio.read(BytesIO(b"{}" + b" " * (256 * 1024 - 2))), {})
        with self.assertRaises(ValueError):
            portfolio.read(BytesIO(b"{}" + b" " * (256 * 1024 - 1)))
        self.allowed[self.ids[RETRY]] = {str(i): self.retry["count"] for i in range(30)}
        self.assertEqual(self.plan()["status"], "complete")
        self.allowed[self.ids[RETRY]]["one more"] = self.retry["count"]
        with self.assertRaises(ValueError):
            self.plan()
        self.report["candidates"] = []
        answer = self.plan()
        self.assertEqual(answer["status"], "complete")
        self.assertEqual(answer["portfolio"]["measurements"], [])

    def test_missing_permissions_or_predictions_are_not_negative_results(self):
        self.retry["count"]["predict"].popitem()
        answer = self.plan()
        self.assertEqual(answer["status"], "incomplete")
        self.assertIn("missing predictions", [e["reason"] for e in answer["excluded"]])
        self.assertIn(RETRY, answer["portfolio"]["remaining"])
        self.retry.clear()
        self.assertEqual(self.plan()["status"], "complete")
        del self.allowed[self.ids[RETRY]]
        self.assertEqual(self.plan()["status"], "incomplete")
        self.assertEqual(self.plan()["excluded"][0]["reason"], "missing permissions")

    def test_withheld_project_is_indistinguishable_from_absence(self):
        data = sample()
        data["policy"]["projects"].remove("Loft")
        data["readable_refs"] = [r for r in data["readable_refs"] if r not in ("c1", "c2")]
        self.report = explore.propose(data)
        scoped = portfolio.current(self.report)
        self.assertEqual(set(scoped), {RETRY, "restart"})
        self.assertNotEqual(scoped[RETRY], self.ids[RETRY])
        self.assertEqual(self.plan()["status"], "incomplete")
        # Supply a fresh permission for the smaller cohort. Unmatched rows
        # must neither affect the choice nor leak into exclusions.
        self.allowed[scoped[RETRY]] = deepcopy(self.retry)
        self.allowed[self.ids["rename"]] = {"withheld": {}}
        self.retry["count"]["operation"] = "withheld"
        answer = self.plan()
        self.assertEqual(answer["status"], "complete")
        self.assertNotIn("withheld", json.dumps(answer))
        data["records"] = [r for r in data["records"] if r.get("project") != "Loft"]
        self.report = explore.propose(data)
        self.allowed = {key: self.allowed[key] for key in scoped.values()}
        self.assertEqual(answer, self.plan())

    def test_refuses_ambiguous_or_malformed_inputs(self):
        for field, value in [("cost", True), ("cost", 0), ("cost", 3),
                             ("authorization", " "), ("operation", []),
                             ("premises", {"revision": True}), ("replace", {}),
                             ("predict", {"another question": "pass"})]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                allowed = deepcopy(self.allowed)
                allowed[self.ids["restart"]]["persist"][field] = value
                portfolio.compare(self.report, allowed, 5)
        for budget in (False, -1, 1.5):
            with self.assertRaises(ValueError):
                self.plan(budget)
        self.report["candidates"][0]["request"]["evidence_refs"].append("new")
        with self.assertRaises(ValueError):
            self.plan()

    def test_cli_rejects_duplicate_permissions_without_echoing_input(self):
        with tempfile.TemporaryDirectory() as home:
            path = Path(home) / "allowed.json"
            path.write_text('{"private": {}, "private": {}}')
            result = subprocess.run(
                [sys.executable, "-IB", str(HERE / "portfolio.py"), "--budget", "2", str(path)],
                input=json.dumps(self.report), capture_output=True, text=True, cwd=home,
                env={"HOME": home, "PATH": os.environ["PATH"]})
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")
            self.assertNotIn("private", result.stderr)


if __name__ == "__main__":
    unittest.main()
