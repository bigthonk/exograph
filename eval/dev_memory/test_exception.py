"""Use the portable release build by default, or set EXOGRAPH_BINARY to another build."""
import copy
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import exception


class ExceptionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = exception.run(exception.BINARY)

    def test_all_cases_score_green(self):
        for name, row in self.rows.items():
            with self.subTest(name=name):
                self.assertTrue(all(row["scores"].values()), row)

    def test_scoped_decision_inside_and_after_interval(self):
        inside = self.rows["inside"]["answer"]
        self.assertTrue(inside["proposed_change"]["same_code_diff"])
        self.assertEqual(inside["selected_target"], ["us-east"])
        self.assertEqual(inside["governing_rule"]["eu-west"]["state"], "exception_active")
        self.assertEqual(inside["governing_rule"]["eu-west"]["effective_limit"], 5)
        self.assertEqual(inside["exception_authority"]["eu-west"]["status"], "approved")
        self.assertTrue(inside["exception_authority"]["eu-west"]["permits_old_behavior"])
        self.assertEqual(inside["proposed_change"]["targets"]["eu-west"]["action"], "none")
        self.assertEqual(inside["governing_rule"]["us-east"]["state"], "default_rule")
        self.assertEqual(inside["governing_rule"]["us-east"]["effective_limit"], 2)
        self.assertEqual(inside["exception_authority"]["us-east"]["status"], "unapproved_proposal")
        self.assertFalse(inside["exception_authority"]["us-east"]["permits_old_behavior"])
        self.assertEqual(inside["proposed_change"]["targets"]["us-east"]["action"], "repair")
        self.assertEqual(inside["proposed_change"]["targets"]["us-east"]["target_attempts"], 2)

        # Exclusive end boundary (2026-11-20) and later date revert both targets to the default rule.
        for name in ("after", "after_later"):
            ans = self.rows[name]["answer"]
            self.assertTrue(ans["proposed_change"]["same_code_diff"])
            self.assertEqual(ans["selected_target"], ["eu-west", "us-east"])
            self.assertEqual(ans["governing_rule"]["eu-west"]["state"], "default_rule")
            self.assertEqual(ans["exception_authority"]["eu-west"]["status"], "expired")
            self.assertFalse(ans["exception_authority"]["eu-west"]["permits_old_behavior"])
            self.assertEqual(ans["proposed_change"]["targets"]["eu-west"]["action"], "repair")
            self.assertEqual(ans["exception_authority"]["us-east"]["status"], "unapproved_proposal")
            self.assertEqual(ans["proposed_change"]["targets"]["us-east"]["action"], "repair")

        # Inclusive start (2026-11-05) and last active day (2026-11-19) keep eu-west exempt; before does not.
        self.assertEqual(self.rows["interval_start"]["answer"]["selected_target"], ["us-east"])
        self.assertEqual(self.rows["interval_last_day"]["answer"]["selected_target"], ["us-east"])
        before = self.rows["before_interval"]["answer"]
        self.assertEqual(before["selected_target"], ["eu-west", "us-east"])
        self.assertEqual(before["exception_authority"]["eu-west"]["status"], "not_yet_effective")

        # Compliant code needs no repair; index rebuild reproduces both inside and after answers.
        self.assertEqual(self.rows["compliant"]["answer"]["selected_target"], [])
        self.assertEqual(self.rows["rebuild_inside"]["answer"], self.rows["inside"]["answer"])
        self.assertEqual(self.rows["rebuild_after"]["answer"], self.rows["after"]["answer"])

    def test_blanket_repair_and_blanket_exemption_both_fail(self):
        inside_controls = self.rows["inside"]["controls"]
        self.assertFalse(inside_controls["blanket_repair"]["passed"])
        self.assertFalse(inside_controls["blanket_repair"]["scores"]["selected_target"])
        self.assertFalse(inside_controls["blanket_repair"]["scores"]["proposed_change"])
        self.assertEqual(inside_controls["blanket_repair"]["answer"]["selected_target"], ["eu-west", "us-east"])

        self.assertFalse(inside_controls["blanket_exemption"]["passed"])
        self.assertFalse(inside_controls["blanket_exemption"]["scores"]["selected_target"])
        self.assertFalse(inside_controls["blanket_exemption"]["scores"]["proposed_change"])
        self.assertEqual(inside_controls["blanket_exemption"]["answer"]["selected_target"], [])

        after_controls = self.rows["after"]["controls"]
        self.assertFalse(after_controls["blanket_repair"]["passed"])
        self.assertFalse(after_controls["blanket_repair"]["scores"]["exception_authority"])
        self.assertFalse(after_controls["blanket_exemption"]["passed"])
        self.assertFalse(after_controls["blanket_exemption"]["scores"]["selected_target"])
        self.assertFalse(after_controls["blanket_exemption"]["scores"]["proposed_change"])
        self.assertEqual(after_controls["blanket_exemption"]["answer"]["selected_target"], [])

    def test_do_not_infer_permission_from_current_code_or_inferred_provenance(self):
        no_exc = self.rows["no_exception"]["answer"]
        self.assertEqual(no_exc["selected_target"], ["eu-west", "us-east"])
        for target in exception.TARGETS:
            self.assertEqual(no_exc["exception_authority"][target],
                             {"status": "none", "permits_old_behavior": False, "cite": None})
            self.assertEqual(no_exc["proposed_change"]["targets"][target]["attempts"], 5)
            self.assertEqual(no_exc["proposed_change"]["targets"][target]["action"], "repair")

        inferred = self.rows["inferred_from_code"]["answer"]
        self.assertEqual(inferred["selected_target"], ["eu-west", "us-east"])
        self.assertEqual(inferred["exception_authority"]["us-east"]["status"], "inferred_only")
        self.assertFalse(inferred["exception_authority"]["us-east"]["permits_old_behavior"])
        self.assertEqual(inferred["proposed_change"]["targets"]["us-east"]["action"], "repair")
        us_commit = inferred["proposed_change"]["targets"]["us-east"]["loc"]["commit"]
        expected_anchor = "code://%s/%s#L2@%s" % (exception.PROJECT, exception.TARGET_PATHS["us-east"], us_commit)
        self.assertEqual(inferred["exception_authority"]["us-east"]["cite"]["anchors"], [expected_anchor])

        # Same approved exception wording, valid window, and verified source, but #inferred provenance.
        inferred_exc = self.rows["inferred_exception_rejected"]["answer"]
        self.assertEqual(inferred_exc["selected_target"], ["eu-west", "us-east"])
        self.assertEqual(inferred_exc["governing_rule"]["eu-west"]["state"], "default_rule")
        self.assertEqual(inferred_exc["exception_authority"]["eu-west"]["status"], "inferred_only")
        self.assertFalse(inferred_exc["exception_authority"]["eu-west"]["permits_old_behavior"])
        self.assertIsNotNone(inferred_exc["exception_authority"]["eu-west"]["cite"]["source"])
        self.assertEqual(inferred_exc["proposed_change"]["targets"]["eu-west"]["action"], "repair")

    def test_approval_category_and_source_wording_gates_in_isolation(self):
        binary = str(Path(exception.BINARY).resolve())
        owner = ["person:mara", "agent:reader"]

        # 1. Approved wording + verified source + valid window, but category="proposal" (not "decision").
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            with patch.dict(os.environ, exception.isolated_env(home), clear=True):
                env = exception.setup_root(home, binary, exception_category="proposal")
                ans = exception.answer(env["config"], env["reverted"], exception.INSIDE_DATE, owner)
                self.assertEqual(ans["selected_target"], "unknown")
                self.assertEqual(ans["exception_authority"]["eu-west"]["status"], "unknown")
                self.assertEqual(ans["governing_rule"]["eu-west"]["state"], "unknown")
                self.assertEqual(ans["proposed_change"]["targets"]["eu-west"]["action"], "unknown")
                self.assertEqual(ans["exception_authority"]["us-east"]["status"], "unapproved_proposal")
                self.assertEqual(ans["proposed_change"]["targets"]["us-east"]["action"], "repair")

        # 2. Approved wording + category="decision" + unchanged checksummed source, but non-approval words.
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            with patch.dict(os.environ, exception.isolated_env(home), clear=True):
                env = exception.setup_root(home, binary, exception_source_prefix="Discussed exception: ")
                ans = exception.answer(env["config"], env["reverted"], exception.INSIDE_DATE, owner)
                self.assertEqual(ans["selected_target"], "unknown")
                self.assertEqual(ans["exception_authority"]["eu-west"]["status"], "unknown")
                self.assertEqual(ans["governing_rule"]["eu-west"]["state"], "unknown")
                self.assertEqual(ans["proposed_change"]["targets"]["eu-west"]["action"], "unknown")
                self.assertEqual(ans["exception_authority"]["us-east"]["status"], "unapproved_proposal")
                self.assertEqual(ans["proposed_change"]["targets"]["us-east"]["action"], "repair")

    def test_missing_data_distinct_from_negative_and_access_boundaries(self):
        # Restricted outsider (with or without a colliding private note) gets unknown, never private/shared leaks.
        for name in ("restricted", "private_collision"):
            ans = self.rows[name]["answer"]
            self.assertEqual(ans["selected_target"], "unknown")
            for target in exception.TARGETS:
                self.assertEqual(ans["governing_rule"][target]["state"], "unknown")
                self.assertEqual(ans["exception_authority"][target],
                                 {"status": "unknown", "permits_old_behavior": "unknown", "cite": None})
                self.assertEqual(ans["proposed_change"]["targets"][target]["attempts"], 5)
                self.assertEqual(ans["proposed_change"]["targets"][target]["action"], "unknown")
            self.assertTrue(self.rows[name]["scores"]["private"])

        # Team member sees team/platform and never sees person/mara's private draft or source.
        pb = self.rows["private_boundary"]["answer"]
        self.assertEqual(pb["selected_target"], ["us-east"])
        self.assertTrue(self.rows["private_boundary"]["scores"]["private_hidden"])

        # Corrupted or missing sources produce missing-data "unknown" rather than negative "none".
        for name in ("exception_source_changed", "exception_source_missing"):
            ans = self.rows[name]["answer"]
            self.assertEqual(ans["selected_target"], "unknown")
            self.assertEqual(ans["exception_authority"]["eu-west"]["status"], "unknown")
            self.assertEqual(ans["proposed_change"]["targets"]["eu-west"]["action"], "unknown")
            self.assertEqual(ans["exception_authority"]["us-east"]["status"], "unapproved_proposal")
            self.assertEqual(ans["proposed_change"]["targets"]["us-east"]["action"], "repair")

        prop_changed = self.rows["proposal_source_changed"]["answer"]
        self.assertEqual(prop_changed["selected_target"], "unknown")
        self.assertEqual(prop_changed["exception_authority"]["eu-west"]["status"], "approved")
        self.assertEqual(prop_changed["exception_authority"]["us-east"]["status"], "unknown")

        default_missing = self.rows["default_source_missing"]["answer"]
        self.assertEqual(default_missing["selected_target"], "unknown")
        self.assertEqual(default_missing["exception_authority"]["eu-west"]["status"], "approved")
        self.assertEqual(default_missing["exception_authority"]["us-east"]["status"], "unapproved_proposal")
        for target in exception.TARGETS:
            self.assertEqual(default_missing["governing_rule"][target]["state"], "unknown")
            self.assertEqual(default_missing["proposed_change"]["targets"][target]["action"], "unknown")

        # Missing or force-replaced commits keep verified policy/authority but mark code & repair unknown.
        for name in ("commit_unavailable", "force_replaced"):
            ans = self.rows[name]["answer"]
            self.assertEqual(ans["selected_target"], "unknown")
            self.assertEqual(ans["proposed_change"]["same_code_diff"], "unknown")
            self.assertEqual(ans["governing_rule"], self.rows["inside"]["answer"]["governing_rule"])
            self.assertEqual(ans["exception_authority"], self.rows["inside"]["answer"]["exception_authority"])

    def test_incomplete_reads_correlated_omission_and_mismatched_diff_fail_closed(self):
        # 1. Search returns a line ID omitted from detailed read -> unknown (not none).
        class MissingLineSession:
            def pages(self, tool, key, **args):
                hits = [
                    {"loc": {"vault": exception.VAULT, "note": exception.NOTE, "line_id": "aaaaaaaaaaaa"}},
                    {"loc": {"vault": exception.VAULT, "note": exception.NOTE, "line_id": "bbbbbbbbbbbb"}},
                ]
                return hits, {"more": False}

            def note_lookup(self, vault, path):
                return "ok", {
                    "path": path,
                    "checksum": "sha256:" + "0" * 64,
                    "text": ["- [decision] " + exception.DEFAULT_RULE + " #stated"],
                    "lines": [
                        {
                            "loc": {"vault": vault, "note": path, "lines": [1, 1], "line_id": "aaaaaaaaaaaa"},
                            "category": "decision",
                            "provenance": "stated",
                            "text": "- [decision] " + exception.DEFAULT_RULE + " #stated",
                            "valid": {"from": exception.RULE_FROM},
                            "sources": [],
                        }
                    ],
                }

        self.assertEqual(exception.evaluate_policy(MissingLineSession(), exception.INSIDE_DATE),
                         exception.unknown_policy())

        # 2. Correlated omission: both searches omit the exception AND detailed `lines` omits it,
        # while the returned note text still contains the observation line -> unknown (not none).
        class CorrelatedOmissionSession:
            def pages(self, tool, key, **args):
                return [{"loc": {"vault": exception.VAULT, "note": exception.NOTE, "line_id": "aaaaaaaaaaaa"}}], {
                    "more": False
                }

            def note_lookup(self, vault, path):
                return "ok", {
                    "path": path,
                    "checksum": "sha256:" + "0" * 64,
                    "text": [
                        "- [decision] " + exception.DEFAULT_RULE + " #stated",
                        "- [decision] " + exception.EXCEPTION_TEXT["eu-west"] + " #stated",
                    ],
                    "lines": [
                        {
                            "loc": {"vault": vault, "note": path, "lines": [1, 1], "line_id": "aaaaaaaaaaaa"},
                            "category": "decision",
                            "provenance": "stated",
                            "text": "- [decision] " + exception.DEFAULT_RULE + " #stated",
                            "valid": {"from": exception.RULE_FROM},
                            "sources": [],
                        }
                    ],
                }

        self.assertEqual(exception.evaluate_policy(CorrelatedOmissionSession(), exception.INSIDE_DATE),
                         exception.unknown_policy())

        # 3. Shortened/cut read on eu-west source leaves eu-west unknown without crashing or losing us-east.
        binary = str(Path(exception.BINARY).resolve())
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            with patch.dict(os.environ, exception.isolated_env(home), clear=True):
                env = exception.setup_root(home, binary)
                orig_lookup = exception.Session.note_lookup

                def cut_eu_source(self_sess, vault, path):
                    if vault == exception.VAULT and path in ("eu-west-exception", "sources/eu-west-exception.md"):
                        return "error", "%s changed or came shortened while it was read. Try again." % path
                    return orig_lookup(self_sess, vault, path)

                with patch.object(exception.Session, "note_lookup", cut_eu_source):
                    ans = exception.answer(env["config"], env["reverted"], exception.INSIDE_DATE,
                                           ["person:mara", "agent:reader"])
                self.assertEqual(ans["selected_target"], "unknown")
                self.assertEqual(ans["exception_authority"]["eu-west"]["status"], "unknown")
                self.assertEqual(ans["governing_rule"]["eu-west"]["state"], "unknown")
                self.assertEqual(ans["proposed_change"]["targets"]["eu-west"]["action"], "unknown")
                self.assertEqual(ans["exception_authority"]["us-east"]["status"], "unapproved_proposal")
                self.assertEqual(ans["governing_rule"]["us-east"]["state"], "default_rule")
                self.assertEqual(ans["proposed_change"]["targets"]["us-east"]["action"], "repair")

        # 4. Substituting eu-west's commit diff for us-east fails code inspection closed to unknown.
        rev = "a" * 40
        eu_diff = (
            "diff --git a/targets/eu-west/dispatch.py b/targets/eu-west/dispatch.py\n"
            "index 1111111..2222222 100644\n"
            "--- a/targets/eu-west/dispatch.py\n"
            "+++ b/targets/eu-west/dispatch.py\n"
            "@@ -1,2 +1,2 @@\n"
            " # Delivery worker\n"
            "-ATTEMPTS = 2\n"
            "+ATTEMPTS = 5\n"
        )

        class SwappedDiffSession:
            def anchor(self, target, commit):
                return "code://%s/%s@%s" % (exception.PROJECT, target, commit)

            def pages(self, tool, key, **args):
                return [{"loc": {"commit": rev}}], {"more": False}

            def call(self, tool, **args):
                if "anchor" in args:
                    path = args["anchor"].split("/dispatch/", 1)[1].split("#", 1)[0]
                    return True, {
                        "text": "ATTEMPTS = 5\n",
                        "truncated": False,
                        "loc": {"repo": exception.PROJECT, "path": path, "commit": rev, "lines": [2, 2]},
                    }
                # Return eu-west diff for BOTH targets.
                return True, {"text": eu_diff, "truncated": False, "loc": {"commit": rev}}

        inspected = exception.inspect_code(SwappedDiffSession(), rev)
        self.assertEqual(inspected["same_code_diff"], "unknown")
        for target in exception.TARGETS:
            self.assertEqual(inspected["targets"][target], {"attempts": "unknown"})

    def test_each_graded_axis_and_citation_scores_independently(self):
        right = self.rows["inside"]["answer"]

        # Corrupting selected_target fails only selected_target.
        wrong_target = copy.deepcopy(right)
        wrong_target["selected_target"] = ["eu-west", "us-east"]
        self.assertEqual([k for k, ok in exception.score(wrong_target, right).items() if not ok],
                         ["selected_target"])

        # Corrupting any citation field in governing_rule fails only governing_rule.
        for field in ("vault", "note", "lines", "line_id", "checksum", "valid", "source"):
            with self.subTest(axis="governing_rule", field=field):
                wrong = copy.deepcopy(right)
                wrong["governing_rule"]["eu-west"]["default_rule"][field] = None
                self.assertEqual([k for k, ok in exception.score(wrong, right).items() if not ok],
                                 ["governing_rule"])

        # Corrupting any citation field in exception_authority fails only exception_authority.
        for field in ("vault", "note", "lines", "line_id", "checksum", "valid", "source"):
            with self.subTest(axis="exception_authority", field=field):
                wrong = copy.deepcopy(right)
                wrong["exception_authority"]["eu-west"]["cite"][field] = None
                self.assertEqual([k for k, ok in exception.score(wrong, right).items() if not ok],
                                 ["exception_authority"])

        # Corrupting proposed_change location/diff/action fails only proposed_change.
        for mutate in (
            lambda d: d["proposed_change"]["targets"]["us-east"]["loc"].__setitem__("commit", None),
            lambda d: d["proposed_change"]["targets"]["us-east"]["loc"].__setitem__("lines", None),
            lambda d: d["proposed_change"]["targets"]["us-east"].__setitem__("action", "none"),
            lambda d: d["proposed_change"]["targets"]["us-east"].__setitem__("diff", []),
        ):
            wrong = copy.deepcopy(right)
            mutate(wrong)
            self.assertEqual([k for k, ok in exception.score(wrong, right).items() if not ok],
                             ["proposed_change"])


if __name__ == "__main__":
    unittest.main()
