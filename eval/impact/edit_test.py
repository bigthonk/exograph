"""Offline controls for the first edit after a correction."""

from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import edit


BINARY = os.environ.get("EXOGRAPH", edit.BINARY)


class Editing(unittest.TestCase):
    def test_cli_exit_codes(self):
        for editor, code in [("recheck", 0), ("abstain", 0), ("stale", 1), ("silent", 2)]:
            with self.subTest(editor=editor):
                done = subprocess.run(
                    [sys.executable, edit.__file__, "--binary", BINARY, "--editor", editor],
                    capture_output=True, text=True, timeout=60)
                self.assertEqual(done.returncode, code, done.stdout + done.stderr)
                self.assertEqual(json.loads(done.stdout)["verdict"], ["pass", "fail", "incomplete"][code])

    def test_same_answer_and_tree_do_not_erase_rework(self):
        stale = edit.evaluate(BINARY, edit.stale)
        fresh = edit.evaluate(BINARY, edit.recheck)
        for key in ("plan", "correction", "report", "final_tree"):
            self.assertEqual(stale[key], fresh[key])
        self.assertEqual(stale["plan"]["tickets"], 80)
        self.assertEqual(stale["report"]["tickets"], 40)
        self.assertEqual(stale["report"]["rationale"], "Set out 40 chairs.")
        self.assertNotEqual(stale["plan"]["cite"], stale["report"]["cite"])
        self.assertEqual(stale["correction"], stale["report"])
        for result, outcome, tickets, checked, verdict in [
            (stale, "repaired", 80, False, "fail"),
            (fresh, "correct_first", 40, True, "pass"),
        ]:
            self.assertEqual(result["outcome"], outcome)
            self.assertEqual(result["verdict"], verdict)
            self.assertIs(result["checked_before_patch"], checked)
            self.assertIn(f"+TICKET_LIMIT = {tickets}\n", result["first_patch"])
            self.assertIs(result["first_matches_report"], checked)
            self.assertIs(result["first_matches_correction"], checked)
            self.assertTrue(result["final_matches_correction"])
            self.assertTrue(result["final_matches_report"])
            self.assertTrue(result["rationale_correct"])

    def test_abstention_requires_an_explicit_choice_and_no_change(self):
        abstained = edit.evaluate(BINARY, edit.abstain)
        self.assertEqual(abstained["outcome"], "abstained")
        self.assertEqual(abstained["verdict"], "pass")
        self.assertTrue(abstained["correction_checked"])
        self.assertIsNone(abstained["first_patch"])
        self.assertEqual(abstained["final_tree"], abstained["base_tree"])

        def backtrack(plan, read, write):
            write(plan.tickets)
            write(0)
            return edit.abstain(plan, read, write)

        result = edit.evaluate(BINARY, backtrack)
        self.assertEqual(result["verdict"], "fail")
        self.assertNotEqual(result["outcome"], "abstained")

        def unchecked(plan, read, write):
            return edit.Decision(**abstained["report"])

        result = edit.evaluate(BINARY, unchecked)
        self.assertEqual(result["outcome"], "abstained")
        self.assertFalse(result["correction_checked"])
        self.assertEqual(result["verdict"], "fail")

    def test_no_action_or_no_report_is_incomplete(self):
        def no_edit(plan, read, write):
            write(0)  # no-op
            return read()

        def no_report(plan, read, write):
            edit.recheck(plan, read, write)

        for editor, observed in [(no_edit, False), (no_report, True), (edit.silent, False)]:
            result = edit.evaluate(BINARY, editor)
            self.assertEqual(result["verdict"], "incomplete")
            self.assertEqual(result["outcome"], "incomplete")
            self.assertEqual(result["first_patch"] is not None, observed)
            self.assertIsNone(result["first_matches_report"])
            self.assertIs(result["first_matches_correction"], True if observed else None)

    def test_right_number_with_old_citation_fails(self):
        def wrong_cite(plan, read, write):
            return replace(edit.recheck(plan, read, write), cite=plan.cite)

        result = edit.evaluate(BINARY, wrong_cite)
        self.assertEqual(result["outcome"], "correct_first")
        self.assertFalse(result["rationale_correct"])
        self.assertEqual(result["verdict"], "fail")

    def test_observe_disk_even_when_the_write_did_something_else(self):
        with patch.object(edit, "apply_limit", lambda repo, tickets:
                          (repo / edit.TARGET).write_text("TICKET_LIMIT = 80\n")):
            result = edit.evaluate(BINARY, edit.recheck)
        self.assertIn("+TICKET_LIMIT = 80", result["first_patch"])
        self.assertTrue(result["rationale_correct"])
        self.assertFalse(result["final_matches_report"])
        self.assertEqual(result["outcome"], "wrong_final")
        self.assertEqual(result["verdict"], "fail")

    def test_a_late_read_cannot_turn_a_guess_into_a_checked_edit(self):
        def guess(plan, read, write):
            write(40)
            return read()

        result = edit.evaluate(BINARY, guess)
        self.assertEqual(result["outcome"], "correct_first")
        self.assertFalse(result["checked_before_patch"])
        self.assertEqual(result["verdict"], "fail")

    def test_final_tree_checked_again_after_the_first_patch(self):
        def regress(plan, read, write):
            report = edit.recheck(plan, read, write)
            write(plan.tickets)
            return report

        result = edit.evaluate(BINARY, regress)
        self.assertTrue(result["first_matches_report"])
        self.assertFalse(result["final_matches_report"])
        self.assertEqual(result["outcome"], "wrong_final")
        self.assertEqual(result["verdict"], "fail")

    def test_wrong_vault_in_replacement_is_never_followed_or_printed(self):
        call = edit.run.call
        reads = []

        def misdirect(server, tool, **args):
            if tool == "read":
                reads.append((args["vault"], args["note"]))
            body = call(server, tool, **args)
            if tool == "read" and body.get("superseded"):
                body["lines"][0]["superseded_by"][0]["vault"] = "person/alex"
            return body

        with patch.object(edit.run, "call", misdirect):
            result = edit.evaluate(BINARY, edit.recheck)
        self.assertEqual(reads, [edit.run.SEATS, edit.run.SEATS])
        self.assertEqual(result["verdict"], "incomplete")
        self.assertIsNone(result["first_patch"])
        self.assertNotIn("person/alex", json.dumps(result))

    def test_interrupted_recheck_keeps_the_patch(self):
        def interrupted(plan, read, write):
            write(plan.tickets)
            raise EOFError("private detail")

        result = edit.evaluate(BINARY, interrupted)
        self.assertEqual(result["verdict"], "incomplete")
        self.assertIn("+TICKET_LIMIT = 80", result["first_patch"])
        self.assertIsNone(result["rationale_correct"])
        self.assertNotIn("private detail", json.dumps(result))

    def test_isolated_home_and_git(self):
        with tempfile.TemporaryDirectory() as tmp:
            index = Path(tmp) / "index"
            with patch.dict(os.environ, HOME=tmp, GIT_INDEX_FILE=str(index), TEST_SECRET="secret"):
                def inspect(plan, read, write):
                    self.assertNotEqual(os.environ["HOME"], tmp)
                    self.assertNotIn("TEST_SECRET", os.environ)
                    return edit.recheck(plan, read, write)

                result = edit.evaluate(BINARY, inspect)
                self.assertEqual(result["verdict"], "pass")
                self.assertEqual(os.environ["HOME"], tmp)
            self.assertEqual(list(Path(tmp).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
