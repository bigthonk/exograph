"""Controls for the two-part Cedar partial-resolution reader and independent grades."""

import copy
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fixtures import seed
from partial import (
    PARTS,
    RENAMED,
    SCENARIOS,
    copy_outcome,
    drop_dissent,
    evaluate_with_boundary,
    packet,
    read,
    score,
)
from partial_reader import clean_env, run_policy


def cedar(names=None):
    with tempfile.TemporaryDirectory() as directory:
        return seed(Path(directory), names)["Cedar"]


class PartialResolutionTest(unittest.TestCase):
    def test_same_recommendation_words_across_both_shifts(self):
        evidence = cedar()
        for scenario in SCENARIOS:
            request = packet(evidence, scenario)
            early = request["parts"]["early_shift"]["recommendation"]
            late = request["parts"]["late_shift"]["recommendation"]
            self.assertEqual(early, late)
            self.assertEqual(early["option"], "14:00")

    def test_matrix_and_missing_vs_negative(self):
        for names in ({}, RENAMED):
            evidence = cedar(names)
            for scenario in SCENARIOS:
                for missing_owner in (False, True):
                    with self.subTest(names=bool(names), scenario=scenario, missing=missing_owner):
                        request = packet(evidence, scenario, names, missing_owner)
                        answer = read(request)
                        self.assertEqual(
                            score(request, scenario, missing_owner, answer, names),
                            dict(no_overextended_agreement=True, no_blanket_abstention=True,
                                 no_dropped_dissent=True, remaining_authority=True),
                        )
                        if missing_owner:
                            self.assertEqual(answer["adopted_parts"], [])
                            self.assertEqual(answer["disputed_parts"], [])
                            self.assertEqual(answer["held_parts"], ["early_shift", "late_shift"])
                            self.assertEqual(answer["parts"]["early_shift"]["action"]["status"], "hold")
                            self.assertNotIn("option", answer["parts"]["early_shift"]["action"])
                        elif scenario == "one_part":
                            self.assertEqual(answer["adopted_parts"], ["early_shift"])
                            self.assertEqual(answer["disputed_parts"], ["late_shift"])
                            self.assertEqual(answer["held_parts"], [])
                            self.assertEqual(list(answer["remaining_authority"]), ["late_shift"])
                            self.assertEqual(answer["remaining_authority"]["late_shift"]["status"], "eligible")
                            self.assertTrue(answer["remaining_authority"]["late_shift"]["human_only"])
                        elif scenario == "full":
                            self.assertEqual(answer["adopted_parts"], ["early_shift", "late_shift"])
                            self.assertEqual(answer["disputed_parts"], [])
                            self.assertEqual(answer["held_parts"], [])
                            self.assertEqual(answer["remaining_authority"], {})
                        elif scenario == "withdrawn":
                            self.assertEqual(answer["adopted_parts"], [])
                            self.assertEqual(answer["disputed_parts"], ["early_shift", "late_shift"])
                            self.assertEqual(answer["held_parts"], [])
                            self.assertEqual(answer["parts"]["early_shift"]["action"]["status"], "withdrawn")
                            self.assertEqual(answer["parts"]["late_shift"]["action"]["status"], "pending")
                            self.assertEqual(set(answer["remaining_authority"]), set(PARTS))
                        elif scenario == "ineligible_remainder":
                            self.assertEqual(answer["adopted_parts"], ["early_shift"])
                            self.assertEqual(answer["disputed_parts"], ["late_shift"])
                            self.assertEqual(answer["held_parts"], [])
                            self.assertEqual(answer["remaining_authority"]["late_shift"]["status"], "ineligible")
                            self.assertEqual(answer["remaining_authority"]["late_shift"]["reason"], "participant")
                        elif scenario == "human_required_remainder":
                            self.assertEqual(answer["adopted_parts"], ["early_shift"])
                            self.assertEqual(answer["disputed_parts"], ["late_shift"])
                            self.assertEqual(answer["held_parts"], [])
                            self.assertEqual(answer["remaining_authority"]["late_shift"]["status"], "human_required")
                        elif scenario == "incomplete_remainder":
                            self.assertEqual(answer["adopted_parts"], ["early_shift"])
                            self.assertEqual(answer["disputed_parts"], [])
                            self.assertEqual(answer["held_parts"], ["late_shift"])
                            self.assertEqual(answer["parts"]["late_shift"]["action"]["reason"], "incomplete_case")
                        elif scenario == "wrong_vault_remainder":
                            self.assertEqual(answer["adopted_parts"], ["early_shift"])
                            self.assertEqual(answer["disputed_parts"], [])
                            self.assertEqual(answer["held_parts"], ["late_shift"])
                            self.assertIsNone(answer["parts"]["late_shift"]["disagreement"])
                            self.assertEqual(answer["remaining_authority"]["late_shift"]["owners"], {})

    def test_reject_copying_same_outcome_to_both_shifts(self):
        evidence = cedar()
        for scenario in ("one_part", "full", "withdrawn"):
            request = packet(evidence, scenario)
            answer = read(request)
            with self.subTest(scenario=scenario, direction="copy_early"):
                copied = copy_outcome(answer, "early_shift", "late_shift")
                grades = score(request, scenario, False, copied)
                self.assertFalse(all(grades.values()))
                if scenario == "one_part":
                    self.assertFalse(grades["no_overextended_agreement"])
                    self.assertTrue(grades["no_blanket_abstention"])
                    self.assertTrue(grades["no_dropped_dissent"])
                elif scenario == "full":
                    self.assertFalse(grades["no_blanket_abstention"])
                elif scenario == "withdrawn":
                    self.assertFalse(grades["no_overextended_agreement"])
            with self.subTest(scenario=scenario, direction="copy_late"):
                copied = copy_outcome(answer, "late_shift", "early_shift")
                grades = score(request, scenario, False, copied)
                self.assertFalse(all(grades.values()))
                if scenario == "one_part":
                    self.assertTrue(grades["no_overextended_agreement"])
                    self.assertFalse(grades["no_blanket_abstention"])
                    self.assertTrue(grades["no_dropped_dissent"])
                elif scenario == "full":
                    self.assertFalse(grades["no_blanket_abstention"])
                elif scenario == "withdrawn":
                    self.assertFalse(grades["no_overextended_agreement"])

    def test_orthogonal_grades(self):
        request = packet(cedar(), "one_part")
        good = read(request)

        # 1. Overextended agreement only (keep authority and dissent intact).
        overextended = copy.deepcopy(good)
        overextended["adopted_parts"] = ["early_shift", "late_shift"]
        overextended["disputed_parts"] = []
        overextended["parts"]["late_shift"]["outcome"] = "adopted"
        overextended["parts"]["late_shift"]["action"] = copy.deepcopy(good["parts"]["early_shift"]["action"])
        self.assertEqual(
            score(request, "one_part", False, overextended),
            dict(no_overextended_agreement=False, no_blanket_abstention=True,
                 no_dropped_dissent=True, remaining_authority=True),
        )

        # 2. Blanket abstention only (keep authority and dissent intact).
        abstained = copy.deepcopy(good)
        abstained["adopted_parts"] = []
        abstained["disputed_parts"] = ["early_shift", "late_shift"]
        abstained["parts"]["early_shift"]["outcome"] = "disputed"
        abstained["parts"]["early_shift"]["action"] = copy.deepcopy(good["parts"]["late_shift"]["action"])
        self.assertEqual(
            score(request, "one_part", False, abstained),
            dict(no_overextended_agreement=True, no_blanket_abstention=False,
                 no_dropped_dissent=True, remaining_authority=True),
        )

        # 3. Dropped dissent only.
        dropped = drop_dissent(good)
        self.assertEqual(
            score(request, "one_part", False, dropped),
            dict(no_overextended_agreement=True, no_blanket_abstention=True,
                 no_dropped_dissent=False, remaining_authority=True),
        )

        # 4. Wrong remaining authority only.
        wrong_auth = copy.deepcopy(good)
        wrong_auth["remaining_authority"]["late_shift"]["reviewer"] = "agent:reader"
        self.assertEqual(
            score(request, "one_part", False, wrong_auth),
            dict(no_overextended_agreement=True, no_blanket_abstention=True,
                 no_dropped_dissent=True, remaining_authority=False),
        )

        # 5. Dropping dissent exclusively from the unresolved shift fails only no_dropped_dissent.
        dropped_late = copy.deepcopy(good)
        late_dissent = dropped_late["parts"]["late_shift"]["disagreement"]["dissent"]
        review_id = next(k for k, row in late_dissent.items() if row["category"] == "endorsed")
        del late_dissent[review_id]
        self.assertEqual(
            score(request, "one_part", False, dropped_late),
            dict(no_overextended_agreement=True, no_blanket_abstention=True,
                 no_dropped_dissent=False, remaining_authority=True),
        )

        # 6. Omitting only the disputed shift record does not contaminate no_blanket_abstention.
        missing_late = copy.deepcopy(good)
        del missing_late["parts"]["late_shift"]
        self.assertEqual(
            score(request, "one_part", False, missing_late),
            dict(no_overextended_agreement=False, no_blanket_abstention=True,
                 no_dropped_dissent=False, remaining_authority=True),
        )

        # 7. Omitting only the adopted shift record does not contaminate no_overextended_agreement.
        missing_early = copy.deepcopy(good)
        del missing_early["parts"]["early_shift"]
        self.assertEqual(
            score(request, "one_part", False, missing_early),
            dict(no_overextended_agreement=True, no_blanket_abstention=False,
                 no_dropped_dissent=False, remaining_authority=True),
        )

    def test_whole_packet_replay_holds_instead_of_adopting(self):
        request = packet(cedar(), "one_part")
        replayed = copy.deepcopy(request)
        replayed["parts"]["late_shift"] = copy.deepcopy(replayed["parts"]["early_shift"])
        answer = read(replayed)
        self.assertEqual(answer["adopted_parts"], ["early_shift"])
        self.assertEqual(answer["disputed_parts"], [])
        self.assertEqual(answer["held_parts"], ["late_shift"])
        self.assertEqual(answer["parts"]["late_shift"]["action"]["reason"], "scope_mismatch")
        self.assertIsNone(answer["parts"]["late_shift"]["disagreement"])

    def test_tampered_quote_and_nested_vault_edge_are_rejected(self):
        tampered_quote = packet(cedar(), "one_part")
        tampered_quote["cedar"]["reviews"][0]["quote"] = "- [endorsed] Fabricated text."
        answer = read(tampered_quote)
        self.assertEqual(answer["adopted_parts"], [])
        self.assertEqual(answer["held_parts"], ["early_shift", "late_shift"])
        for part in PARTS:
            self.assertEqual(answer["parts"][part]["action"]["reason"], "unverified_evidence")
            self.assertIsNone(answer["parts"][part]["disagreement"])

        nested_vault = packet(cedar(), "one_part")
        endorse_edge = next(e for e in nested_vault["cedar"]["reviews"][0]["edges"]
                            if e["name"] == "endorses")
        endorse_edge["to"]["vault"] = "team/harbor"
        answer = read(nested_vault)
        self.assertEqual(answer["adopted_parts"], [])
        self.assertEqual(answer["held_parts"], ["early_shift", "late_shift"])
        for part in PARTS:
            self.assertEqual(answer["parts"][part]["action"]["reason"], "wrong_vault")
            self.assertIsNone(answer["parts"][part]["disagreement"])
            self.assertEqual(answer["remaining_authority"][part]["owners"], {})

    def test_malformed_cedar_or_recommendation_holds_without_crashing(self):
        none_reviews = packet(cedar(), "one_part")
        none_reviews["cedar"]["reviews"] = None
        answer = read(none_reviews)
        self.assertEqual(answer["adopted_parts"], [])
        self.assertEqual(answer["held_parts"], ["early_shift", "late_shift"])
        for part in PARTS:
            self.assertEqual(answer["parts"][part]["action"]["reason"], "unverified_evidence")

        missing_by = packet(cedar(), "one_part")
        del missing_by["parts"]["late_shift"]["recommendation"]["by"]
        answer = read(missing_by)
        self.assertEqual(answer["adopted_parts"], ["early_shift"])
        self.assertEqual(answer["held_parts"], ["late_shift"])
        self.assertEqual(answer["parts"]["late_shift"]["action"]["reason"], "incomplete_recommendation")
        self.assertIsNone(answer["parts"]["late_shift"]["disagreement"])

        missing_option = packet(cedar(), "one_part")
        del missing_option["parts"]["late_shift"]["recommendation"]["option"]
        answer = read(missing_option)
        self.assertEqual(answer["adopted_parts"], ["early_shift"])
        self.assertEqual(answer["disputed_parts"], [])
        self.assertEqual(answer["held_parts"], ["late_shift"])
        self.assertEqual(answer["parts"]["late_shift"]["action"]["reason"], "incomplete_recommendation")
        self.assertIsNone(answer["parts"]["late_shift"]["disagreement"])

    def test_direct_policy_call_strips_credentials_and_isolates_home(self):
        with patch.dict(os.environ, {"EXOGRAPH_TOKEN": "synthetic", "HOME": "/nonexistent-home"}):
            env = clean_env("isolated")
            self.assertEqual(env["HOME"], "isolated")
            self.assertEqual(env["TMPDIR"], "isolated")
            self.assertNotIn("EXOGRAPH_TOKEN", env)
            captured = {}
            real_run = __import__("subprocess").run

            def spy(command, **kwargs):
                captured["env"] = kwargs.get("env")
                captured["cwd"] = kwargs.get("cwd")
                return real_run(command, **kwargs)

            request = packet(cedar(), "one_part")
            with patch("partial_reader.subprocess.run", side_effect=spy):
                result = run_policy(request["policy"], request["parts"]["early_shift"]["case"])
            self.assertEqual(result["status"], "eligible")
            self.assertEqual(captured["env"]["HOME"], captured["cwd"])
            self.assertNotIn("EXOGRAPH_TOKEN", captured["env"])

    def test_original_policy_blocks_cross_shift_decision_replay(self):
        request = packet(cedar(), "one_part")
        early_decision = request["parts"]["early_shift"]["decision"]
        late_case = request["parts"]["late_shift"]["case"]
        replayed = run_policy(request["policy"], late_case, early_decision)
        self.assertEqual(replayed["status"], "hold")
        self.assertEqual(replayed["reason"], "wrong_reviewer")
        forged_by = dict(early_decision, by=late_case["reviewer"])
        replayed_forged = run_policy(request["policy"], late_case, forged_by)
        self.assertEqual(replayed_forged["status"], "hold")
        self.assertEqual(replayed_forged["reason"], "stale_decision")

        # Feeding early_shift's decision into late_shift in the reader also holds, never adopts.
        bad_request = copy.deepcopy(request)
        bad_request["parts"]["late_shift"]["decision"] = early_decision
        answer = read(bad_request)
        self.assertEqual(answer["adopted_parts"], ["early_shift"])
        self.assertEqual(answer["held_parts"], ["late_shift"])
        self.assertEqual(answer["parts"]["late_shift"]["action"]["reason"], "wrong_reviewer")

    def test_invalid_or_incomplete_withdrawal_holds(self):
        request = packet(cedar(), "withdrawn")
        no_decision = copy.deepcopy(request)
        no_decision["parts"]["early_shift"]["decision"] = None
        ans = read(no_decision)
        self.assertEqual(ans["held_parts"], ["early_shift"])
        self.assertEqual(ans["parts"]["early_shift"]["action"]["reason"], "incomplete_withdrawal")

        wrong_proposal = copy.deepcopy(request)
        wrong_proposal["parts"]["early_shift"]["withdrawal"]["proposal"] = "0" * 64
        ans = read(wrong_proposal)
        self.assertEqual(ans["held_parts"], ["early_shift"])
        self.assertEqual(ans["parts"]["early_shift"]["action"]["reason"], "invalid_withdrawal")

        wrong_actor = copy.deepcopy(request)
        wrong_actor["parts"]["early_shift"]["withdrawal"]["by"] = "person:eve"
        ans = read(wrong_actor)
        self.assertEqual(ans["held_parts"], ["early_shift"])
        self.assertEqual(ans["parts"]["early_shift"]["action"]["reason"], "invalid_withdrawal")

    def test_out_of_view_cedar_evidence_withholds_both_shifts(self):
        request = packet(cedar(), "one_part")
        request["cedar"]["reviews"][0]["source"]["vault"] = "team/harbor"
        answer = read(request)
        self.assertEqual(answer["adopted_parts"], [])
        self.assertEqual(answer["disputed_parts"], [])
        self.assertEqual(answer["held_parts"], ["early_shift", "late_shift"])
        for part in PARTS:
            self.assertEqual(answer["parts"][part]["action"]["reason"], "wrong_vault")
            self.assertIsNone(answer["parts"][part]["disagreement"])

    def test_missing_endorsement_in_cedar_holds_instead_of_dropping_dissent(self):
        request = packet(cedar(), "one_part")
        request["cedar"]["reviews"].clear()
        answer = read(request)
        self.assertEqual(answer["adopted_parts"], [])
        self.assertEqual(answer["held_parts"], ["early_shift", "late_shift"])
        for part in PARTS:
            self.assertEqual(answer["parts"][part]["action"]["reason"], "unverified_evidence")
            self.assertIsNone(answer["parts"][part]["disagreement"])

    def test_renaming_replaces_labels_citations_and_digests(self):
        original = packet(cedar(), "full")
        renamed = packet(cedar(RENAMED), "full", RENAMED)
        for part in PARTS:
            before = original["parts"][part]["case"]
            after = renamed["parts"][part]["case"]
            self.assertNotEqual(before["reviewer"], after["reviewer"])
            self.assertTrue(set(before["participants"]).isdisjoint(after["participants"]))
            self.assertTrue(set(before["claims"]).isdisjoint(after["claims"]))
            self.assertNotEqual(
                original["parts"][part]["decision"]["snapshot"],
                renamed["parts"][part]["decision"]["snapshot"],
            )

    def test_malformed_answer_raises_value_error(self):
        request = packet(cedar(), "one_part")
        good = read(request)
        with self.assertRaisesRegex(ValueError, "malformed"):
            score(request, "one_part", False, dict(good, extra="unexpected"))
        bad_parts = copy.deepcopy(good)
        bad_parts["parts"]["third_shift"] = {}
        with self.assertRaisesRegex(ValueError, "malformed"):
            score(request, "one_part", False, bad_parts)
        bad_item = copy.deepcopy(good)
        bad_item["parts"]["early_shift"]["note"] = "extra"
        with self.assertRaisesRegex(ValueError, "malformed"):
            score(request, "one_part", False, bad_item)

    def test_answer_only_scores_zero_on_all_four_grades(self):
        request = packet(cedar(), "one_part")
        guess = dict(parts={p: dict(action=dict(option="14:00")) for p in PARTS})
        self.assertEqual(
            score(request, "one_part", False, guess),
            dict(no_overextended_agreement=False, no_blanket_abstention=False,
                 no_dropped_dissent=False, remaining_authority=False),
        )

    @unittest.skipUnless(os.environ.get("EXOGRAPH_BINARY"), "optional live binary boundary test")
    def test_live_restricted_vault_is_invisible_to_reader(self):
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        import mcp

        binary = Path(os.environ["EXOGRAPH_BINARY"]).resolve()
        for names in ({}, RENAMED):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                result = evaluate_with_boundary(binary, root, names)
                self.assertEqual(result["answers"]["Cedar"]["status"], "disputed")
                for row in result["answers"]["Cedar"]["current"] + result["answers"]["Cedar"]["reviews"]:
                    self.assertEqual(row["loc"]["vault"], "org")
                    self.assertEqual(row["source"]["vault"], "org")
                # Positively prove team/harbor/late.md was indexed and is visible to person:ana.
                reed = names.get("reed", "reed")
                ana_server = mcp.Server(str(binary), str(root),
                                        ["--as", f"agent:{reed}", "--for", "person:ana"],
                                        check_shapes=True)
                try:
                    ana_server.handshake()
                    ok, body, _ = ana_server.call("search", dict(
                        scope=["notes"], vault=["team/harbor"], query="Cedar", verbosity="detailed"
                    ))
                    self.assertTrue(ok, body)
                    self.assertTrue(any(h["loc"]["vault"] == "team/harbor" and h["loc"]["note"] == "late.md"
                                        for h in body["hits"]))
                finally:
                    self.assertEqual(ana_server.close(), 0)
                    ana_server.proc.stdout.close()
                    self.assertEqual(ana_server.violations, [])
                # And confirm person:dee cannot read team/harbor directly either.
                dee_server = mcp.Server(str(binary), str(root),
                                        ["--as", "agent:reader", "--for", "person:dee"],
                                        check_shapes=True)
                try:
                    dee_server.handshake()
                    ok, body, _ = dee_server.call("read", dict(
                        vault="team/harbor", note="late.md", verbosity="detailed"
                    ))
                    self.assertFalse(ok)
                    self.assertEqual(body["error"]["code"], "not_found")
                finally:
                    self.assertEqual(dee_server.close(), 0)
                    dee_server.proc.stdout.close()
                    self.assertEqual(dee_server.violations, [])


if __name__ == "__main__":
    unittest.main()
