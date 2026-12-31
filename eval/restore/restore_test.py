"""Offline decision controls and an optional end-to-end recovery test."""

from copy import deepcopy
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys
import unittest

import run


class Decision(unittest.TestCase):
    def setUp(self):
        self.original = dict(category="decision", loc=dict(line_id="111111111111"), write_id="rule.1")
        self.correction = dict(category="supersedes", loc=dict(line_id="222222222222"), write_id="rule.2")
        self.original["superseded_by"] = [self.correction["loc"]]
        self.approval = dict(category="endorsed", author=dict(actor="person:bob"), write_id="bob.1",
                             pointers=[run.pointer("endorses", self.original)])
        self.new = dict(self.approval, write_id="bob.2",
                        pointers=[run.pointer("endorses", self.correction)])
        self.reference = dict(shared=dict(lines=[self.original, self.correction]),
                              review=dict(lines=[self.approval, self.new]))

        self.reviews("Approved")

    def reviews(self, latest):
        rows = []
        for n, (review, words) in enumerate([(self.approval, "Approved"), (self.new, latest)], 1):
            target = review["pointers"][0]["line_id"]
            raw = f"- [endorsed] {words} [[Timing#^{target}]] #stated (by:bob 2026-12-01)"
            review["loc"] = dict(lines=[n, n], line_id=sha256(raw[2:].encode()).hexdigest()[:12])
            rows.append(raw)
        self.reference["review"]["text"] = "\n".join(rows)

    def test_matching_copies_of_a_dismissal_do_not_approve(self):
        self.reviews("Dismissed")
        self.assertEqual(run.action(deepcopy(self.reference), self.reference), "HOLD (old endorsement)")
        del self.reference["review"]["text"]
        self.assertEqual(run.action(deepcopy(self.reference), self.reference), "HOLD (old endorsement)")

    def test_complete_history_needs_approval_of_the_current_line(self):
        self.assertEqual(run.action(deepcopy(self.reference), self.reference), "15 minutes")
        self.reference["review"]["lines"].pop()
        self.assertEqual(run.action(deepcopy(self.reference), self.reference), "HOLD (old endorsement)")

    def test_missing_review_is_unknown(self):
        for review in ({}, {"lines": []}, {"lines": [{}]}):
            with self.subTest(review=review):
                self.assertEqual(run.action(dict(self.reference, review=review), self.reference),
                                 "HOLD (missing write evidence)")

    def test_multiple_current_rules_cannot_authorize_either(self):
        del self.original["superseded_by"]
        self.assertEqual(run.action(deepcopy(self.reference), self.reference), "HOLD (ambiguous rule)")

    def test_same_count_wrong_evidence(self):
        for change in (dict(write_id="bob.1"), dict(author=dict(actor="person:alice")),
                       dict(pointers=self.approval["pointers"]), dict(superseded_by=[{}])):
            with self.subTest(change=change):
                restored = deepcopy(self.reference)
                restored["review"]["lines"][1].update(change)
                self.assertEqual(run.action(restored, self.reference), "HOLD (evidence mismatch)")

    def test_old_backup_cannot_stand_in_for_latest(self):
        earlier = deepcopy(self.reference)
        earlier["review"]["lines"].pop()
        earlier["shared"]["lines"].pop()
        del earlier["shared"]["lines"][0]["superseded_by"]
        self.assertEqual(run.action(earlier, deepcopy(earlier)), "12 minutes (historical only)")
        self.assertEqual(run.action(earlier, self.reference), "HOLD (evidence mismatch)")


class Recovery(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH to a binary path")
    def test_offline_restores(self):
        output = subprocess.check_output(
            [sys.executable, Path(run.__file__), "--binary", os.environ["EXOGRAPH"]], text=True)
        for row in ("before correction: 12 minutes (historical only)",
                    "before reapproval: HOLD (old endorsement)",
                    "after reapproval: 15 minutes",
                    "missing approval log: HOLD (missing write evidence)",
                    "changed private citation: HOLD (evidence mismatch)"):
            self.assertIn(row, output)


if __name__ == "__main__":
    unittest.main()
