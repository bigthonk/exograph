#!/usr/bin/env python3
"""Checks of gate.py. No model, no files: python3 eval/compare/gate_test.py"""
import os, sys, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gate  # noqa: E402


def result(system, rows):
    return {"system": system, "rows": [{"id": i, "exact": e, "input_tokens": t} for i, e, t in rows]}


class Gate(unittest.TestCase):
    def test_the_published_run_passes(self):
        # The totals of the 2026-12-05 set-2 run (docs/EVAL.md, "Token gate").
        exo = result("exograph2", [("q1", 197, 4561954)])
        base = result("baseline", [("q1", 180, 1261914)])
        code, lines = gate.compare(exo, base, max_ratio=3.5)  # the limit then
        self.assertEqual(code, 0)
        self.assertEqual(lines[-1], "ratio 3.30, limit 3.50: pass")

    def test_over_the_limit_fails(self):
        exo = result("exograph2", [("q1", 1, 3600), ("q2", 0, 400)])
        base = result("baseline", [("q1", 1, 500), ("q2", 1, 500)])
        # 4000 per exact answer against 500: a ratio of 8.
        code, lines = gate.compare(exo, base)
        self.assertEqual(code, 1)
        self.assertEqual(lines[-1], "ratio 8.00, limit 3.15: FAIL")
        # The limit is inclusive.
        self.assertEqual(gate.compare(exo, base, max_ratio=8.0)[0], 0)

    def test_different_questions_cannot_be_compared(self):
        exo = result("exograph2", [("q1", 1, 100)])
        base = result("baseline", [("q2", 1, 100)])
        self.assertEqual(gate.compare(exo, base)[0], 2)

    def test_no_exact_answer_cannot_be_compared(self):
        exo = result("exograph2", [("q1", 0, 100)])
        base = result("baseline", [("q1", 1, 100)])
        self.assertEqual(gate.compare(exo, base)[0], 2)


if __name__ == "__main__":
    unittest.main()
