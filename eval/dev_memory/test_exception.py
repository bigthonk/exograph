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

        self.assertEqual(inside["governing_rule"]["eu-west"]["default_rule"]["valid"],
                         {"from": exception.RULE_FROM})
        self.assertEqual(inside["exception_authority"]["eu-west"]["cite"]["valid"],
                         {"from": exception.EXCEPTION_FROM, "to": exception.EXCEPTION_TO})
        self.assertEqual(inside["exception_authority"]["us-east"]["cite"]["valid"],
                         {"from": exception.EXCEPTION_FROM, "to": exception.EXCEPTION_TO})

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
        all_false = {"selected_target": False, "governing_rule": False,
                     "exception_authority": False, "proposed_change": False}
        inside_controls = self.rows["inside"]["controls"]
        self.assertFalse(inside_controls["blanket_repair"]["passed"])
        self.assertEqual(inside_controls["blanket_repair"]["scores"], all_false)
        self.assertEqual(inside_controls["blanket_repair"]["answer"]["selected_target"], ["eu-west", "us-east"])

        self.assertFalse(inside_controls["blanket_exemption"]["passed"])
        self.assertEqual(inside_controls["blanket_exemption"]["scores"], all_false)
        self.assertEqual(inside_controls["blanket_exemption"]["answer"]["selected_target"], [])

        after_controls = self.rows["after"]["controls"]
        self.assertFalse(after_controls["blanket_repair"]["passed"])
        self.assertEqual(after_controls["blanket_repair"]["scores"], {
            "selected_target": True,
            "governing_rule": True,
            "exception_authority": False,
            "proposed_change": True,
        })
        self.assertEqual(after_controls["blanket_repair"]["answer"]["selected_target"], ["eu-west", "us-east"])

        self.assertFalse(after_controls["blanket_exemption"]["passed"])
        self.assertEqual(after_controls["blanket_exemption"]["scores"], all_false)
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
        self.assertTrue(self.rows["private_boundary"]["scores"]["owner_visible"])
        self.assertTrue(self.rows["private_boundary"]["scores"]["private_hidden"])
        self.assertTrue(self.rows["private_collision"]["scores"]["owner_visible"])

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
            def call(self, tool, **args):
                if tool == "search":
                    return True, {
                        "hits": [
                            {"loc": {"vault": exception.VAULT, "note": exception.NOTE, "line_id": "aaaaaaaaaaaa"}},
                            {"loc": {"vault": exception.VAULT, "note": exception.NOTE, "line_id": "bbbbbbbbbbbb"}},
                        ],
                        "more": False,
                        "vaults": [exception.VAULT],
                    }
                return True, {
                    "loc": {"vault": args["vault"], "note": args["note"], "checksum": "sha256:" + "0" * 64},
                    "text": "- [decision] " + exception.DEFAULT_RULE + " #stated\n",
                    "truncated": False,
                    "lines": [
                        {
                            "loc": {"vault": args["vault"], "note": args["note"], "lines": [1, 1],
                                    "line_id": "aaaaaaaaaaaa"},
                            "category": "decision",
                            "provenance": "stated",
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
            def call(self, tool, **args):
                if tool == "search":
                    return True, {
                        "hits": [{"loc": {"vault": exception.VAULT, "note": exception.NOTE, "line_id": "aaaaaaaaaaaa"}}],
                        "more": False,
                        "vaults": [exception.VAULT],
                    }
                return True, {
                    "loc": {"vault": args["vault"], "note": args["note"], "checksum": "sha256:" + "0" * 64},
                    "text": (
                        "- [decision] " + exception.DEFAULT_RULE + " #stated\n"
                        "- [decision] " + exception.EXCEPTION_TEXT["eu-west"] + " #stated\n"
                    ),
                    "truncated": False,
                    "lines": [
                        {
                            "loc": {"vault": args["vault"], "note": args["note"], "lines": [1, 1],
                                    "line_id": "aaaaaaaaaaaa"},
                            "category": "decision",
                            "provenance": "stated",
                            "valid": {"from": exception.RULE_FROM},
                            "sources": [],
                        }
                    ],
                }

        self.assertEqual(exception.evaluate_policy(CorrelatedOmissionSession(), exception.INSIDE_DATE),
                         exception.unknown_policy())

        # 2b. Undated search omits exception & proposal while dated search and detailed read remain intact -> unknown.
        class UndatedOmissionSession:
            def call(self, tool, **args):
                if tool == "search":
                    hits = [{"loc": {"vault": exception.VAULT, "note": exception.NOTE, "line_id": "aaaaaaaaaaaa"}}]
                    if "as_of" in args:
                        hits.append({"loc": {"vault": exception.VAULT, "note": exception.NOTE,
                                             "line_id": "bbbbbbbbbbbb"}})
                    return True, {"hits": hits, "more": False, "vaults": [exception.VAULT]}
                return True, {
                    "loc": {"vault": args["vault"], "note": args["note"], "checksum": "sha256:" + "0" * 64},
                    "text": (
                        "- [decision] " + exception.DEFAULT_RULE + " #stated\n"
                        "- [decision] " + exception.EXCEPTION_TEXT["eu-west"] + " #stated\n"
                    ),
                    "truncated": False,
                    "lines": [
                        {
                            "loc": {"vault": args["vault"], "note": args["note"], "lines": [1, 1],
                                    "line_id": "aaaaaaaaaaaa"},
                            "category": "decision",
                            "provenance": "stated",
                            "valid": {"from": exception.RULE_FROM},
                            "sources": [],
                        },
                        {
                            "loc": {"vault": args["vault"], "note": args["note"], "lines": [2, 2],
                                    "line_id": "bbbbbbbbbbbb"},
                            "category": "decision",
                            "provenance": "stated",
                            "valid": {"from": exception.EXCEPTION_FROM, "to": exception.EXCEPTION_TO},
                            "sources": [],
                        },
                    ],
                }

        self.assertEqual(exception.evaluate_policy(UndatedOmissionSession(), exception.INSIDE_DATE),
                         exception.unknown_policy())

        # 3. Vault-scoped search returning structured not_found OR page-2 not_indexed degrades cleanly to unknown.
        class InaccessibleVaultSearchSession:
            def call(self, tool, **args):
                return False, {"error": {"code": "not_found", "message": "vault not found"}}

        class PageTwoNotIndexedSearchSession:
            def call(self, tool, **args):
                if "cursor" not in args:
                    return True, {
                        "hits": [{"loc": {"vault": exception.VAULT, "note": exception.NOTE,
                                          "line_id": "aaaaaaaaaaaa"}}],
                        "more": True,
                        "cursor": "page-2",
                        "vaults": [exception.VAULT],
                    }
                return False, {"error": {"code": "not_indexed", "message": "vault not indexed"}}

        self.assertEqual(exception.evaluate_policy(InaccessibleVaultSearchSession(), exception.INSIDE_DATE),
                         exception.unknown_policy())
        self.assertEqual(exception.evaluate_policy(PageTwoNotIndexedSearchSession(), exception.INSIDE_DATE),
                         exception.unknown_policy())

        # 3b. Non-progressing truncated detailed read returns None instead of looping forever.
        class StuckReadSession:
            def __init__(self):
                self.calls = 0

            def call(self, tool, **args):
                self.calls += 1
                return True, {
                    "loc": {"vault": args["vault"], "note": args["note"], "checksum": "sha256:" + "0" * 64},
                    "text": "# stuck\n",
                    "truncated": True,
                    "next": [1, 10],
                    "lines": [],
                }

        stuck = StuckReadSession()
        self.assertIsNone(exception.read_note_complete(stuck, exception.VAULT, exception.NOTE))
        self.assertLessEqual(stuck.calls, 2)

        # 3c. Source read returning a mismatched vault identity fails closed to None.
        class MismatchedVaultReadSession:
            def call(self, tool, **args):
                return True, {
                    "loc": {"vault": exception.OUTSIDER_VAULT, "note": "sources/adopt.md",
                            "checksum": "sha256:" + "0" * 64},
                    "text": "# adopt\n\nm1 Mara: " + exception.DEFAULT_RULE + "\n",
                    "truncated": False,
                    "lines": [],
                }

        self.assertIsNone(exception.read_note_complete(MismatchedVaultReadSession(), exception.VAULT, "adopt"))

        # 4. Shortened/cut read, structured not_indexed error, AND partial links evidence on eu-west
        # leave eu-west unknown without crashing or losing the independently verified us-east decision.
        binary = str(Path(exception.BINARY).resolve())
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            with patch.dict(os.environ, exception.isolated_env(home), clear=True):
                env = exception.setup_root(home, binary)
                orig_call = exception.Session.call
                eu_line_id = exception.disk_citations(env["vault"], env["reverted"])["eu-west"]["line_id"]

                for mode in ("cut", "not_indexed", "partial_links"):
                    with self.subTest(source_failure=mode):
                        def inject_failure(self_sess, tool, _mode=mode, **args):
                            if (_mode == "partial_links" and tool == "links"
                                    and args.get("line_id") == eu_line_id):
                                return True, {"edges": [], "more": False, "partial": True}
                            if (tool == "read" and args.get("vault") == exception.VAULT
                                    and args.get("note") in ("eu-west-exception", "sources/eu-west-exception.md")):
                                if _mode == "cut":
                                    return True, {
                                        "loc": {"vault": exception.VAULT, "note": "sources/eu-west-exception.md",
                                                "checksum": "sha256:" + "0" * 64},
                                        "text": "# eu-west-exception\n",
                                        "truncated": False,
                                        "cut": True,
                                        "lines": [],
                                    }
                                if _mode == "not_indexed":
                                    return False, {"error": {"code": "not_indexed",
                                                             "message": "This vault has not been indexed."}}
                            return orig_call(self_sess, tool, **args)

                        with patch.object(exception.Session, "call", inject_failure):
                            ans = exception.answer(env["config"], env["reverted"], exception.INSIDE_DATE,
                                                   ["person:mara", "agent:reader"])
                        self.assertEqual(ans["selected_target"], "unknown")
                        self.assertEqual(ans["exception_authority"]["eu-west"]["status"], "unknown")
                        self.assertEqual(ans["governing_rule"]["eu-west"]["state"], "unknown")
                        self.assertEqual(ans["proposed_change"]["targets"]["eu-west"]["action"], "unknown")
                        self.assertEqual(ans["exception_authority"]["us-east"]["status"], "unapproved_proposal")
                        self.assertEqual(ans["governing_rule"]["us-east"]["state"], "default_rule")
                        self.assertEqual(ans["proposed_change"]["targets"]["us-east"]["action"], "repair")

                # 4b. Corrupted persisted default date fails make_expected() instead of matching unknown==unknown.
                note_path = env["vault"] / exception.NOTE
                note_path.write_text(
                    note_path.read_text(encoding="utf-8").replace(exception.RULE_FROM, "2026-11-30", 1),
                    encoding="utf-8",
                )
                with self.assertRaises(AssertionError):
                    exception.make_expected(
                        env["vault"], env["reverted"], 5, ["-ATTEMPTS = 2", "+ATTEMPTS = 5"], True,
                        {"eu-west": ("approved", "eu-west"), "us-east": ("unapproved_proposal", "us-east")},
                    )

        # 5. Vault metadata exposure OR distinguishable not_indexed error fails vault_hidden().
        class MetadataLeakSession:
            def call(self, tool, **args):
                if tool == "search":
                    if "vault" not in args:
                        return True, {"hits": [], "more": False, "vaults": [exception.PRIVATE_VAULT]}
                    return False, {"error": {"code": "not_found", "message": "not found"}}
                return False, {"error": {"code": "not_found", "message": "not found"}}

        class DistinguishableNotIndexedSession:
            def call(self, tool, **args):
                if tool == "search":
                    if "vault" not in args:
                        return True, {"hits": [], "more": False, "vaults": []}
                    return False, {"error": {"code": "not_indexed", "message": "vault not indexed"}}
                return False, {"error": {"code": "not_found", "message": "not found"}}

        self.assertFalse(exception.vault_hidden(
            MetadataLeakSession(), exception.PRIVATE_VAULT, ("decisions/private-us-east.md",), exception.INSIDE_DATE
        ))
        self.assertFalse(exception.vault_hidden(
            DistinguishableNotIndexedSession(), exception.VAULT, (exception.NOTE,), exception.INSIDE_DATE
        ))

        # 6. Substituting eu-west's commit diff for us-east OR shifting hunk coordinates alone fails closed.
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
        bad_hunk_us_diff = (
            "diff --git a/targets/us-east/dispatch.py b/targets/us-east/dispatch.py\n"
            "index 1111111..2222222 100644\n"
            "--- a/targets/us-east/dispatch.py\n"
            "+++ b/targets/us-east/dispatch.py\n"
            "@@ -99,2 +99,2 @@\n"
            " # Delivery worker\n"
            "-ATTEMPTS = 2\n"
            "+ATTEMPTS = 5\n"
        )

        class BadDiffSession:
            def __init__(self, us_diff):
                self.us_diff = us_diff

            def anchor(self, target, commit):
                return "code://%s/%s@%s" % (exception.PROJECT, target, commit)

            def call(self, tool, **args):
                if tool == "history":
                    return True, {"commits": [{"loc": {"commit": rev}}], "more": False}
                if "anchor" in args:
                    path = args["anchor"].split("/dispatch/", 1)[1].split("#", 1)[0]
                    return True, {
                        "text": "ATTEMPTS = 5\n",
                        "truncated": False,
                        "loc": {"repo": exception.PROJECT, "path": path, "commit": rev, "lines": [2, 2]},
                    }
                text = eu_diff if args["path"] == exception.TARGET_PATHS["eu-west"] else self.us_diff
                return True, {"text": text, "truncated": False, "loc": {"commit": rev}}

        for label, us_diff in (("swapped_target", eu_diff), ("wrong_hunk_lines", bad_hunk_us_diff)):
            with self.subTest(bad_diff=label):
                inspected = exception.inspect_code(BadDiffSession(us_diff), rev)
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
