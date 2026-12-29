"""Colocated offline tests for the #1308 direct-replay read-only consumer."""

from datetime import date
from hashlib import sha256
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import consume  # noqa: E402
import walkthrough as demo  # noqa: E402

BINARY = Path(
    os.environ.get("EXOGRAPH", HERE.parents[1] / "rattle/rust/target/debug/exograph")
).resolve()
PINNED_SOUTH_REQUEST_SHA256 = "60d4c09875ad4b94a6c6785f726617d90a2de7b066ab88f4cba1e16b4b3ad842"
# Independent literal canonical Factory #463 artifact + receipt fixture (not generated via consume.canonical).
FIXED_FACTORY_REF = "6d2ee4b19dc0cea15af492e737aa7a6d"
FIXED_FACTORY_ARTIFACT_BYTES = (
    b'{"attempt_id":"gap-4fee009d614bf9078d5e9387ca53b02d59cb6000e3bd5465cd9cb5f80fe61935:1",'
    b'"inputs":{"east":"calibrated sounding line","tank":"unchanged","west":"calibrated sounding line"},'
    b'"limitations":["Synthetic South survey only. No operational clearance."],'
    b'"observation":{"east":"pass","tank":"pass","west":"pass"},'
    b'"request_id":"gap-4fee009d614bf9078d5e9387ca53b02d59cb6000e3bd5465cd9cb5f80fe61935",'
    b'"request_sha256":"60d4c09875ad4b94a6c6785f726617d90a2de7b066ab88f4cba1e16b4b3ad842",'
    b'"result_ref":"6d2ee4b19dc0cea15af492e737aa7a6d",'
    b'"scope":{"cost_unit":"survey_point","disposable":true,"expires_at":20,"human_approved":true,"max_attempts":1,"max_cost":2},'
    b'"version":1}\n'
)
FIXED_FACTORY_RECEIPT_BYTES = (
    b'{"approval_sha256":"50e76245789670c897e457527774e17d402d22b87de27bb94a6c185b8d1e5474",'
    b'"result_ref":"6d2ee4b19dc0cea15af492e737aa7a6d",'
    b'"sha256":"c9e924c67c42341bdbe7b152cc1b0894a1cc6e23bf8e644ca56823b41292061e",'
    b'"status":"exported"}\n'
)
DEPTH_REF = f"org:checks.md#^{demo.gap_demo.line_id(demo.gap_demo.DEPTH)}"
WIDTH_REF = f"org:checks.md#^{demo.gap_demo.line_id(demo.WIDTH)}"
SOUTH_REF = f"org:checks.md#^{demo.gap_demo.line_id(demo.gap_demo.SOUTH)}"
INK_REF = f"org:checks.md#^{demo.gap_demo.line_id(demo.gap_demo.INK)}"
BERTH_REF = demo.gap_demo.INSPECTION[2]
SAIL_REF = demo.gap_demo.CHOICES[2]
EXPECTED_AUTHORIZATION = {
    "measurement_only": True,
    "decision_change_authorized": False,
    "operational_clearance_granted": False,
    "work_commissioned": False,
    "approval_changed": False,
    "vault_modified": False,
}


class DirectReplayConsumerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.root = self.work / "vault_root"
        self.root.mkdir()
        demo.gap_demo.inspection(self.root)
        demo.gap_demo.sync(BINARY, self.root)
        self.request_raw = demo.export_south_request(BINARY, self.root)
        self.assertEqual(sha256(self.request_raw).hexdigest(), PINNED_SOUTH_REQUEST_SHA256)
        self.handoff = self.work / "handoff"
        self.handoff.mkdir()
        self.request_path = self.handoff / "request.json"
        self.request_path.write_bytes(self.request_raw)

    def _emit_and_discard_executor(
        self,
        name,
        observation,
        claimed,
        *,
        request_raw=None,
        inputs=None,
        limitations=None,
        evidence_limitations=None,
        factory=False,
        omit_result=False,
    ):
        req_bytes = self.request_raw if request_raw is None else request_raw
        executor_home = self.work / f"executor_{name}"
        executor_home.mkdir()
        (executor_home / "private_ledger.json").write_text('{"attempts_charged": 1}\n', encoding="utf-8")

        case_dir = self.handoff / name
        case_dir.mkdir()
        req_path = case_dir / "request.json"
        req_path.write_bytes(req_bytes)
        evidence_dir = case_dir / "evidence"
        result_path = None if omit_result else case_dir / "result.json"
        receipt_path = case_dir / "receipt.json" if factory else None

        ref = demo.write_disposable_result(
            req_bytes,
            evidence_dir,
            result_path,
            observation,
            claimed,
            inputs=inputs,
            limitations=limitations,
            evidence_limitations=evidence_limitations,
            factory_receipt_path=receipt_path,
        )
        # Discard all executor state before any fresh reader runs.
        shutil.rmtree(executor_home)
        self.assertFalse(executor_home.exists())
        return req_path, evidence_dir, result_path, receipt_path, ref

    def _read_fresh(
        self,
        req_path,
        evidence_dir,
        *,
        result_path=None,
        receipt_path=None,
        choices=None,
        actor="person:pilot",
        extra=(),
        expected_code=0,
    ):
        before = demo.snapshot_tree(self.root)
        proc = demo.run_fresh_reader(
            BINARY,
            self.root,
            req_path,
            evidence_dir,
            demo.gap_demo.INSPECTION if choices is None else choices,
            actor=actor,
            result_path=result_path,
            factory_receipt_path=receipt_path,
            extra=extra,
        )
        self.assertEqual(demo.snapshot_tree(self.root), before)
        self.assertEqual(proc.returncode, expected_code, f"stderr={proc.stderr}\nstdout={proc.stdout}")
        if expected_code != 2:
            self.assertEqual(proc.stderr, "")
            body = json.loads(proc.stdout)
            self.assertEqual(body["authorization"], EXPECTED_AUTHORIZATION)
            return body
        return proc.stderr

    def test_demo_comparison_covers_all_required_cases(self):
        summary = demo.run_comparison(BINARY)
        self.assertEqual(
            set(summary),
            {
                "both_pass",
                "both_fail",
                "failed_tank_control",
                "stale_decision",
                "missing_width_depth_pass",
                "missing_width_depth_fail",
                "mismatched_claimed_result",
            },
        )
        self.assertEqual(summary["both_pass"]["exit_code"], 0)
        self.assertEqual(summary["both_pass"]["report"]["recommendations"][0]["recommended_action"], "South")
        self.assertEqual(summary["both_fail"]["exit_code"], 0)
        self.assertEqual(summary["both_fail"]["report"]["recommendations"][0]["recommended_action"], "divert")
        self.assertTrue(summary["both_fail"]["report"]["measurement"]["is_negative_result"])
        self.assertEqual(summary["failed_tank_control"]["exit_code"], 0)
        self.assertEqual(summary["failed_tank_control"]["report"]["status"], "open")
        self.assertFalse(summary["failed_tank_control"]["report"]["measurement"]["is_negative_result"])
        self.assertEqual(summary["stale_decision"]["exit_code"], 1)
        self.assertEqual(summary["stale_decision"]["report"]["status"], "stale")
        self.assertEqual(summary["missing_width_depth_pass"]["exit_code"], 0)
        self.assertIsNone(summary["missing_width_depth_pass"]["report"]["recommendations"][0]["recommended_action"])
        self.assertEqual(summary["missing_width_depth_fail"]["exit_code"], 0)
        self.assertEqual(summary["missing_width_depth_fail"]["report"]["recommendations"][0]["recommended_action"], "divert")
        self.assertEqual(summary["mismatched_claimed_result"]["exit_code"], 1)
        self.assertEqual(summary["mismatched_claimed_result"]["report"]["status"], "mismatch")

    def test_both_complete_predictions_retain_disagreement_and_safety_approval(self):
        # Retry-only importer rejects the #1308 South export while this consumer accepts it.
        with patch.object(sys, "path", [str(HERE.parent / "investigations"), *sys.path]):
            import investigate
            view, issued = investigate.imported_proposal(self.request_path, BINARY)
            self.assertEqual(view["status"], "incompatible request")
            self.assertIsNone(issued)

        cases = [
            ("pass", {"east": "pass", "west": "pass", "tank": "pass"}, "supported",
             "decisive_support", False, "yes", "South", "supported", "contradicted"),
            ("fail", {"east": "fail", "west": "fail", "tank": "pass"}, "refuted",
             "decisive_refutation", True, "no", "divert", "contradicted", "supported"),
        ]
        for label, obs, claimed, cls, is_neg, ans, action, yes_st, no_st in cases:
            with self.subTest(case=label):
                req_p, ev_d, res_p, _, ref = self._emit_and_discard_executor(f"complete_{label}", obs, claimed)
                report = self._read_fresh(req_p, ev_d, result_path=res_p)
                self.assertEqual((report["coverage"], report["status"]), ("complete", "settled"))
                m = report["measurement"]
                self.assertEqual(m["classification"], cls)
                self.assertEqual(m["is_negative_result"], is_neg)
                self.assertEqual(m["recomputed_outcome"], claimed)
                self.assertEqual(m["settled_answer"], ans)
                self.assertEqual(m["readings"], obs)
                self.assertEqual(m["result_ref"], ref)
                self.assertTrue(m["controls_passed"])

                rec, = report["recommendations"]
                self.assertEqual(rec["decision"], BERTH_REF)
                self.assertEqual(rec["before_possible"], ["South", "divert"])
                self.assertEqual(rec["after_possible"], [action])
                self.assertEqual(rec["recommended_action"], action)
                self.assertTrue(rec["changes_proposed_route"])
                self.assertFalse(rec["decision_change_authorized"])
                self.assertEqual(
                    rec["caller_supplied_action_mapping"],
                    {
                        "all_yes": "South",
                        "any_no": "divert",
                        "verified_by_request": False,
                        "verified_by_disagreement_packet": False,
                    },
                )
                self.assertEqual(rec["citations"]["result_ref"], ref)
                self.assertEqual(len(rec["citations"]["evidence_refs"]), 4)

                # Retained disagreement keeps both competing hypotheses and original receipts.
                dis = report["retained_disagreement"]
                self.assertEqual(dis["question_ref"], DEPTH_REF)
                self.assertEqual(dis["live_disputes"], [])
                self.assertEqual([h["status"] for h in dis["hypotheses"]], [yes_st, no_st])
                self.assertEqual(len(dis["original_receipts"]), 3)

                # Safety clearance for Sail Birch stays open and unaffected by depth measurement.
                reviews = {item["ref"]: item for item in report["outstanding_human_reviews"]}
                self.assertIn(SOUTH_REF, reviews)
                self.assertIn(INK_REF, reviews)
                safety = reviews[SOUTH_REF]
                self.assertEqual(safety["question"], "Did Safety clear South berth?")
                self.assertTrue(safety["requires_human_review"])
                self.assertFalse(safety["cleared_by_measurement"])
                self.assertTrue(safety["affects_selected_decision"])
                self.assertFalse(reviews[INK_REF]["affects_selected_decision"])
                self.assertEqual(report["approval_coverage"]["status"], "selected_choices_checked")
                self.assertEqual(report["approval_coverage"]["affecting_human_review_count"], 1)
                self.assertIn(SAIL_REF, report["approval_coverage"]["additional_decisions_inspected"])
                self.assertEqual(report["choices"][SAIL_REF]["before_possible"], ["Birch", "neither"])
                self.assertEqual(report["choices"][SAIL_REF]["after_possible"], ["Birch", "neither"])

                # Index rebuild produces the exact same report.
                shutil.rmtree(self.root / "index")
                demo.gap_demo.sync(BINARY, self.root)
                rebuilt = self._read_fresh(req_p, ev_d, result_path=res_p)
                self.assertEqual(rebuilt, report)

        # Running with ONLY the berth choice explicitly flags incomplete approval coverage.
        req_p, ev_d, res_p, _, _ = self._emit_and_discard_executor(
            "berth_only",
            {"east": "pass", "west": "pass", "tank": "pass"},
            "supported",
            limitations=[],
            evidence_limitations=["Calibration was not independently verified."],
        )
        berth_only = self._read_fresh(req_p, ev_d, result_path=res_p, choices=demo.gap_demo.INSPECTION[:5])
        self.assertEqual(berth_only["approval_coverage"]["status"], "measurement_decisions_only")
        self.assertEqual(berth_only["approval_coverage"]["additional_decisions_inspected"], [])
        self.assertTrue(berth_only["approval_coverage"]["uninspected_external_approvals_possible"])
        self.assertEqual(berth_only["outstanding_human_reviews"], [])
        # Evidence limitations are preserved even when the supported envelope has limitations: [].
        self.assertEqual(berth_only["measurement"]["result_limitations"], [])
        self.assertEqual(
            berth_only["measurement"]["evidence_limitations"],
            ["Calibration was not independently verified."],
        )
        self.assertEqual(
            berth_only["measurement"]["limitations"],
            ["Calibration was not independently verified."],
        )

        # Action-label changes never misclassify ordinary questions as formal approvals or hide Safety.
        alt_choices = (
            demo.gap_demo.choice(10, demo.gap_demo.BERTH, "South", "divert")
            + demo.gap_demo.choice(9, demo.gap_demo.SAIL, "Birch", "Birch")
            + demo.gap_demo.choice(1, demo.gap_demo.PRINT, "print", "cancel")
        )
        alt = self._read_fresh(req_p, ev_d, result_path=res_p, choices=alt_choices)
        alt_reviews = {item["ref"]: item for item in alt["outstanding_human_reviews"]}
        self.assertIn(SOUTH_REF, alt_reviews)
        self.assertFalse(alt_reviews[SOUTH_REF]["affects_selected_decision"])
        self.assertIn(INK_REF, alt_reviews)
        self.assertTrue(alt_reviews[INK_REF]["affects_selected_decision"])
        self.assertNotIn("requires_human_approval", alt_reviews[INK_REF])

        # Reversed caller-supplied action labels keep verified measurement evidence distinct from
        # the unverified caller mapping.
        reversed_choices = (
            demo.gap_demo.choice(10, demo.gap_demo.BERTH, "divert", "South")
            + list(demo.gap_demo.CHOICES)
        )
        rev = self._read_fresh(req_p, ev_d, result_path=res_p, choices=reversed_choices)
        self.assertEqual(rev["measurement"]["recomputed_outcome"], "supported")
        self.assertEqual(rev["measurement"]["settled_answer"], "yes")
        rev_rec, = rev["recommendations"]
        self.assertEqual(rev_rec["recommended_action"], "divert")
        self.assertEqual(
            rev_rec["caller_supplied_action_mapping"],
            {
                "all_yes": "divert",
                "any_no": "South",
                "verified_by_request": False,
                "verified_by_disagreement_packet": False,
            },
        )

    def test_failed_control_conflicting_and_missing_data_stay_open_not_negative(self):
        open_cases = [
            ("failed_tank_pass", {"east": "pass", "west": "pass", "tank": "fail"},
             "inconclusive", "open_observation", "failed_control", False),
            ("failed_tank_fail", {"east": "fail", "west": "fail", "tank": "fail"},
             "inconclusive", "open_observation", "failed_control", False),
            ("split_ef_wp", {"east": "fail", "west": "pass", "tank": "pass"},
             "inconclusive", "open_observation", "conflicting_observations", True),
            ("split_ep_wf", {"east": "pass", "west": "fail", "tank": "pass"},
             "inconclusive", "open_observation", "conflicting_observations", True),
            ("missing_tank", {"east": "fail", "west": "fail"},
             "inconclusive", "missing_data", "missing_readings", None),
            ("null_west", {"east": "fail", "west": None, "tank": "pass"},
             "inconclusive", "missing_data", "missing_readings", None),
            ("failed_exec", {},
             "failed", "missing_data", "missing_readings", None),
        ]
        for name, obs, claimed, cls, reason, ctrl in open_cases:
            with self.subTest(case=name):
                req_p, ev_d, res_p, _, _ = self._emit_and_discard_executor(name, obs, claimed)
                report = self._read_fresh(req_p, ev_d, result_path=res_p, expected_code=0)
                self.assertEqual((report["coverage"], report["status"]), ("complete", "open"))
                m = report["measurement"]
                self.assertEqual(m["classification"], cls)
                self.assertEqual(m["open_reason"], reason)
                self.assertEqual(m["recomputed_outcome"], "inconclusive")
                self.assertEqual(m["claimed_outcome"], claimed)
                self.assertEqual(m["executor_reported_failure"], claimed == "failed")
                self.assertFalse(m["is_negative_result"])
                self.assertIsNone(m["settled_answer"])
                self.assertEqual(m["controls_passed"], ctrl)
                rec, = report["recommendations"]
                self.assertEqual(rec["after_possible"], ["South", "divert"])
                self.assertIsNone(rec["recommended_action"])
                self.assertFalse(rec["changes_proposed_route"])
                self.assertEqual([h["status"] for h in report["retained_disagreement"]["hypotheses"]],
                                 ["open", "open"])
                self.assertIn(SOUTH_REF, {item["ref"] for item in report["outstanding_human_reviews"]})

        # Identical partial evidence under 'inconclusive' vs 'failed' yields the same independently
        # recomputed outcome while preserving executor_reported_failure separately.
        partial_obs = {"east": "pass", "tank": "pass"}
        req_i, ev_i, res_i, _, _ = self._emit_and_discard_executor("partial_inc", partial_obs, "inconclusive")
        req_f, ev_f, res_f, _, _ = self._emit_and_discard_executor("partial_fail", partial_obs, "failed")
        rep_i = self._read_fresh(req_i, ev_i, result_path=res_i, expected_code=0)
        rep_f = self._read_fresh(req_f, ev_f, result_path=res_f, expected_code=0)
        for field in ("recomputed_outcome", "classification", "open_reason", "is_negative_result", "readings"):
            self.assertEqual(rep_i["measurement"][field], rep_f["measurement"][field])
        self.assertEqual(rep_i["measurement"]["recomputed_outcome"], "inconclusive")
        self.assertFalse(rep_i["measurement"]["executor_reported_failure"])
        self.assertTrue(rep_f["measurement"]["executor_reported_failure"])

    def test_mismatched_claimed_results_are_rejected(self):
        mismatches = [
            ("claim_sup_on_fail", {"east": "fail", "west": "fail", "tank": "pass"}, "supported", "refuted"),
            ("claim_ref_on_pass", {"east": "pass", "west": "pass", "tank": "pass"}, "refuted", "supported"),
            ("claim_ref_on_bad_tank", {"east": "fail", "west": "fail", "tank": "fail"}, "refuted", "inconclusive"),
            ("claim_sup_on_split", {"east": "pass", "west": "fail", "tank": "pass"}, "supported", "inconclusive"),
            ("claim_ref_on_missing", {"east": "fail", "west": "fail"}, "refuted", "inconclusive"),
            ("claim_inc_on_pass", {"east": "pass", "west": "pass", "tank": "pass"}, "inconclusive", "supported"),
            ("claim_failed_on_pass", {"east": "pass", "west": "pass", "tank": "pass"}, "failed", "supported"),
            ("claim_failed_on_bad_tank", {"east": "pass", "west": "pass", "tank": "fail"}, "failed", "inconclusive"),
        ]
        for name, obs, claimed, expected_recomputed in mismatches:
            with self.subTest(case=name):
                req_p, ev_d, res_p, _, _ = self._emit_and_discard_executor(name, obs, claimed)
                body = self._read_fresh(req_p, ev_d, result_path=res_p, expected_code=1)
                self.assertEqual(body["coverage"], "incomplete")
                self.assertEqual(body["status"], "mismatch")
                self.assertEqual(body["reason"], "claimed_result_mismatch")
                self.assertIsNone(body["recommendations"])
                self.assertEqual(
                    body["mismatch"],
                    {"claimed_outcome": claimed, "recomputed_outcome": expected_recomputed},
                )

    def test_stale_decision_question_receipt_and_live_dispute(self):
        req_p, ev_d, res_p, _, _ = self._emit_and_discard_executor(
            "fresh_pass", {"east": "pass", "west": "pass", "tank": "pass"}, "supported"
        )

        # 1. Cross-note [supersedes] replacing BERTH makes the decision stale even with choices.md unchanged.
        demo.gap_demo.note(
            self.root, "Revised",
            demo.gap_demo.observation("supersedes", "Use North " + demo.gap_demo.pointer("Choices", demo.gap_demo.BERTH), day=3),
        )
        demo.gap_demo.sync(BINARY, self.root)
        stale_sup = self._read_fresh(req_p, ev_d, result_path=res_p, expected_code=1)
        self.assertEqual(stale_sup["status"], "stale")
        self.assertEqual(len(stale_sup["stale_pins"]), 1)
        self.assertIn(BERTH_REF, stale_sup["stale_pins"][0])

        # Future-dated [supersedes] (2999-01-01) is not effective today and matches Graph.node().
        future_sup = demo.gap_demo.observation(
            "supersedes", "Use North " + demo.gap_demo.pointer("Choices", demo.gap_demo.BERTH), day=3
        ).replace("2026-04-03", "2999-01-01")
        demo.gap_demo.note(self.root, "Revised", future_sup)
        demo.gap_demo.sync(BINARY, self.root)
        future_ok = self._read_fresh(req_p, ev_d, result_path=res_p, expected_code=0)
        self.assertEqual(future_ok["status"], "settled")
        (self.root / "vaults/org/revised.md").unlink()

        # 2. Live [contradiction] in another note keeps the depth question disputed and open.
        dispute_line = demo.gap_demo.observation(
            "contradiction", "Tide gauge disagreed " + demo.gap_demo.pointer("Checks", demo.gap_demo.DEPTH), day=3
        )
        demo.gap_demo.note(self.root, "Objections", dispute_line)
        demo.gap_demo.sync(BINARY, self.root)
        disputed = self._read_fresh(req_p, ev_d, result_path=res_p, expected_code=0)
        self.assertEqual(disputed["status"], "open")
        self.assertEqual(disputed["measurement"]["open_reason"], "live_dispute")
        self.assertIsNone(disputed["recommendations"][0]["recommended_action"])
        self.assertEqual(len(disputed["retained_disagreement"]["live_disputes"]), 1)
        self.assertIn("objections.md", disputed["retained_disagreement"]["live_disputes"][0])
        (self.root / "vaults/org/objections.md").unlink()

        # 3. Editing checks.md (e.g. adding an answer) makes the question pin stale.
        demo.gap_demo.note(
            self.root, "Checks",
            demo.gap_demo.SOUTH, demo.gap_demo.INK, demo.gap_demo.DEPTH,
            demo.gap_demo.answer(demo.gap_demo.DEPTH, "yes", day=2),
        )
        demo.gap_demo.sync(BINARY, self.root)
        stale_q = self._read_fresh(req_p, ev_d, result_path=res_p, expected_code=1)
        self.assertEqual(stale_q["status"], "stale")
        self.assertIn(DEPTH_REF, stale_q["stale_pins"][0])
        demo.gap_demo.note(self.root, "Checks", demo.gap_demo.SOUTH, demo.gap_demo.INK, demo.gap_demo.DEPTH)

        # 4. Editing sources/inspection.md makes receipt pins stale.
        insp = self.root / "vaults/org/sources/inspection.md"
        insp.write_text(insp.read_text(encoding="utf-8").replace("reference gauge", "other gauge"), encoding="utf-8")
        demo.gap_demo.sync(BINARY, self.root)
        stale_r = self._read_fresh(req_p, ev_d, result_path=res_p, expected_code=1)
        self.assertEqual(stale_r["status"], "stale")
        self.assertEqual(len(stale_r["stale_pins"]), 3)
        self.assertTrue(all("sources/inspection.md#L" in p for p in stale_r["stale_pins"]))

        # 5. Two stale passes observing DIFFERENT stale revisions on choices.md must fail as
        # incomplete/unavailable (cross-pass change), not stale_pin.
        shutil.copyfile(demo.GAP_DIR / "eval/inspection.md", insp)
        demo.gap_demo.note(
            self.root, "Choices", demo.gap_demo.SAIL, demo.gap_demo.PRINT, demo.gap_demo.BERTH,
            demo.gap_demo.observation("decision", "Stale rev B " + demo.gap_demo.pointer("Checks", demo.gap_demo.INK), day=2),
        )
        demo.gap_demo.sync(BINARY, self.root)

        original_live_pass = consume._live_pass
        stale_pass_statuses = []

        def stale_drift_between_passes(*p_args, **p_kwargs):
            res = original_live_pass(*p_args, **p_kwargs)
            stale_pass_statuses.append(res[0])
            if len(stale_pass_statuses) == 1:
                demo.gap_demo.note(
                    self.root, "Choices", demo.gap_demo.SAIL, demo.gap_demo.PRINT, demo.gap_demo.BERTH,
                    demo.gap_demo.observation("decision", "Stale rev C " + demo.gap_demo.pointer("Checks", demo.gap_demo.INK), day=3),
                )
                demo.gap_demo.sync(BINARY, self.root)
            return res

        argv = [
            "consume.py", "--binary", str(BINARY), "--root", str(self.root),
            "--as", "person:pilot", "--request", str(req_p),
            "--result", str(res_p), "--evidence-dir", str(ev_d),
            *demo.gap_demo.INSPECTION,
        ]
        with patch.object(consume, "_live_pass", stale_drift_between_passes), \
                patch.object(sys, "argv", argv), \
                patch.dict(os.environ, demo.gap_demo.environment(self.root), clear=True), \
                patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(consume.main(), 1)
            body = json.loads(out.getvalue())
            self.assertEqual((body["status"], body["reason"]), ("incomplete", "unavailable"))
            self.assertIsNone(body["recommendations"])
        self.assertEqual(stale_pass_statuses, ["stale", "stale"])

        # 6. Changing superseding decision in revised.md between passes (while choices.md,
        # checks.md, and sources/inspection.md remain unchanged) must fail as unavailable, not stale_pin.
        demo.gap_demo.note(self.root, "Choices", demo.gap_demo.SAIL, demo.gap_demo.PRINT, demo.gap_demo.BERTH)
        demo.gap_demo.note(
            self.root, "Revised",
            demo.gap_demo.observation("supersedes", "Use North " + demo.gap_demo.pointer("Choices", demo.gap_demo.BERTH), day=3),
        )
        demo.gap_demo.sync(BINARY, self.root)

        sup_pass_statuses = []

        def sup_drift_between_passes(*p_args, **p_kwargs):
            res = original_live_pass(*p_args, **p_kwargs)
            sup_pass_statuses.append(res[0])
            if len(sup_pass_statuses) == 1:
                demo.gap_demo.note(
                    self.root, "Revised",
                    demo.gap_demo.observation("supersedes", "Use East " + demo.gap_demo.pointer("Choices", demo.gap_demo.BERTH), day=3),
                )
                demo.gap_demo.sync(BINARY, self.root)
            return res

        with patch.object(consume, "_live_pass", sup_drift_between_passes), \
                patch.object(sys, "argv", argv), \
                patch.dict(os.environ, demo.gap_demo.environment(self.root), clear=True), \
                patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(consume.main(), 1)
            body = json.loads(out.getvalue())
            self.assertEqual((body["status"], body["reason"]), ("incomplete", "unavailable"))
            self.assertIsNone(body["recommendations"])
        self.assertEqual(sup_pass_statuses, ["stale", "stale"])
        (self.root / "vaults/org/revised.md").unlink()

    def test_future_dated_answer_becoming_effective_is_stale_not_overwritten(self):
        # Export while a future-dated 'no' answer is already inside checks.md.
        future_no = demo.gap_demo.answer(demo.gap_demo.DEPTH, "no", day=2).replace("2026-04-02", "2999-01-01")
        demo.gap_demo.note(
            self.root, "Checks", demo.gap_demo.SOUTH, demo.gap_demo.INK, demo.gap_demo.DEPTH, future_no
        )
        demo.gap_demo.sync(BINARY, self.root)
        req_raw = demo.export_south_request(BINARY, self.root)
        req_p, ev_d, res_p, _, _ = self._emit_and_discard_executor(
            "future_ans", {"east": "pass", "west": "pass", "tank": "pass"}, "supported", request_raw=req_raw
        )

        # On 2999-01-02, checks.md bytes/checksum are unchanged, but the 'no' answer is now effective.
        class LaterDate(date):
            @classmethod
            def today(cls):
                return date(2999, 1, 2)

        argv = [
            "consume.py", "--binary", str(BINARY), "--root", str(self.root),
            "--as", "person:pilot", "--request", str(req_p),
            "--result", str(res_p), "--evidence-dir", str(ev_d),
            *demo.gap_demo.INSPECTION,
        ]
        with patch.object(consume, "date", LaterDate), \
                patch.object(sys, "argv", argv), \
                patch.dict(os.environ, demo.gap_demo.environment(self.root), clear=True), \
                patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(consume.main(), 1)
            body = json.loads(out.getvalue())
            self.assertEqual(body["status"], "stale")
            self.assertEqual(body["reason"], "stale_pin")
            self.assertIsNone(body["recommendations"])
            self.assertIn(DEPTH_REF, body["stale_pins"][0])
            self.assertEqual(body["authorization"], EXPECTED_AUTHORIZATION)

        # Even when a cross-note contradiction disputes the depth question, the effective dated
        # answer in history still marks the pin stale (not open / live_dispute).
        dispute_line = demo.gap_demo.observation(
            "contradiction", "Disputed depth " + demo.gap_demo.pointer("Checks", demo.gap_demo.DEPTH), day=3
        )
        demo.gap_demo.note(self.root, "Objections", dispute_line)
        demo.gap_demo.sync(BINARY, self.root)
        with patch.object(consume, "date", LaterDate), \
                patch.object(sys, "argv", argv), \
                patch.dict(os.environ, demo.gap_demo.environment(self.root), clear=True), \
                patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(consume.main(), 1)
            body = json.loads(out.getvalue())
            self.assertEqual(body["status"], "stale")
            self.assertEqual(body["reason"], "stale_pin")
            self.assertIn(DEPTH_REF, body["stale_pins"][0])
            self.assertEqual(body["authorization"], EXPECTED_AUTHORIZATION)

    def test_missing_width_premise_blocks_south_but_not_divert(self):
        demo.gap_demo.note(self.root, "Checks", demo.gap_demo.SOUTH, demo.gap_demo.INK, demo.gap_demo.DEPTH, demo.WIDTH)
        demo.gap_demo.note(self.root, "Choices", demo.gap_demo.SAIL, demo.gap_demo.PRINT, demo.BERTH_WITH_WIDTH)
        berth_choice = demo.gap_demo.choice(10, demo.BERTH_WITH_WIDTH, "South", "divert")
        choices = berth_choice + list(demo.gap_demo.CHOICES)
        review = json.loads((demo.GAP_DIR / "eval/review.json").read_text(encoding="utf-8"))
        review["decision_refs"] = [berth_choice[2]]
        demo.gap_demo.sync(BINARY, self.root)
        req_raw = demo.export_south_request(BINARY, self.root, choices=choices, review=json.dumps(review))

        req_p, ev_d, res_p, _, _ = self._emit_and_discard_executor(
            "width_pass", {"east": "pass", "west": "pass", "tank": "pass"}, "supported", request_raw=req_raw
        )
        rep_pass = self._read_fresh(req_p, ev_d, result_path=res_p, choices=choices)
        self.assertEqual(rep_pass["status"], "settled")
        self.assertEqual(rep_pass["measurement"]["settled_answer"], "yes")
        rec_p, = rep_pass["recommendations"]
        self.assertEqual(rec_p["after_possible"], ["South", "divert"])
        self.assertIsNone(rec_p["recommended_action"])
        self.assertFalse(rec_p["changes_proposed_route"])
        self.assertEqual(rec_p["open_other_premises"], [WIDTH_REF])
        self.assertEqual(rec_p["blocked_by_other_premises"], [WIDTH_REF])
        self.assertEqual([p["ref"] for p in rep_pass["other_missing_premises"]], [WIDTH_REF])
        self.assertEqual(rep_pass["other_missing_premises"][0]["affected"], 1)
        self.assertIn(SOUTH_REF, {a["ref"] for a in rep_pass["outstanding_human_reviews"]})
        # Hypothesis implied_actions preserve other missing premises via priority.rank().
        hyps_p = {h["answer"]: h["implied_actions"][berth_choice[2]] for h in rep_pass["retained_disagreement"]["hypotheses"]}
        self.assertEqual(hyps_p["yes"], ["South", "divert"])
        self.assertEqual(hyps_p["no"], ["divert"])

        req_f, ev_f, res_f, _, _ = self._emit_and_discard_executor(
            "width_fail", {"east": "fail", "west": "fail", "tank": "pass"}, "refuted", request_raw=req_raw
        )
        rep_fail = self._read_fresh(req_f, ev_f, result_path=res_f, choices=choices)
        self.assertEqual(rep_fail["status"], "settled")
        self.assertTrue(rep_fail["measurement"]["is_negative_result"])
        rec_f, = rep_fail["recommendations"]
        self.assertEqual(rec_f["after_possible"], ["divert"])
        self.assertEqual(rec_f["recommended_action"], "divert")
        self.assertTrue(rec_f["changes_proposed_route"])
        self.assertEqual(rec_f["open_other_premises"], [WIDTH_REF])
        self.assertEqual(rec_f["blocked_by_other_premises"], [])
        self.assertEqual([p["ref"] for p in rep_fail["other_missing_premises"]], [WIDTH_REF])
        self.assertEqual(rep_fail["other_missing_premises"][0]["affected"], 0)
        self.assertIn(SOUTH_REF, {a["ref"] for a in rep_fail["outstanding_human_reviews"]})

    def test_width_in_force_is_cited_with_its_revision_for_both_answers(self):
        # Width lives in its own note, so answering it after the export leaves every request pin current.
        width_ref = f"org:widths.md#^{demo.gap_demo.line_id(demo.WIDTH)}"
        berth = demo.gap_demo.observation(
            "decision",
            "Choose berth " + demo.gap_demo.pointer("Checks", demo.gap_demo.DEPTH)
            + " " + demo.gap_demo.pointer("Widths", demo.WIDTH),
        )
        demo.gap_demo.note(self.root, "Widths", demo.WIDTH)
        demo.gap_demo.note(self.root, "Choices", demo.gap_demo.SAIL, demo.gap_demo.PRINT, berth)
        berth_choice = demo.gap_demo.choice(10, berth, "South", "divert")
        choices = berth_choice + list(demo.gap_demo.CHOICES)
        review = json.loads((demo.GAP_DIR / "eval/review.json").read_text(encoding="utf-8"))
        review["decision_refs"] = [berth_choice[2]]
        demo.gap_demo.sync(BINARY, self.root)
        req_raw = demo.export_south_request(BINARY, self.root, choices=choices, review=json.dumps(review))
        req_p, ev_d, res_p, _, ref = self._emit_and_discard_executor(
            "width_in_force", {"east": "pass", "west": "pass", "tank": "pass"}, "supported", request_raw=req_raw
        )

        def width_says(*values):
            lines, target = [demo.WIDTH], demo.WIDTH
            for day, value in enumerate(values, 2):
                target = demo.gap_demo.observation(
                    "supersedes", value + " " + demo.gap_demo.pointer("Widths", target), day
                )
                lines.append(target)
            demo.gap_demo.note(self.root, "Widths", *lines)
            demo.gap_demo.sync(BINARY, self.root)
            revision = "sha256:" + sha256((self.root / "vaults/org/widths.md").read_bytes()).hexdigest()
            rec, = self._read_fresh(req_p, ev_d, result_path=res_p, choices=choices)["recommendations"]
            in_force = f"org:widths.md#^{demo.gap_demo.line_id(target)}" if values else None
            return rec, in_force, revision

        open_rec, _, _ = width_says()
        self.assertIsNone(open_rec["recommended_action"])
        self.assertEqual(open_rec["open_other_premises"], [width_ref])

        no_rec, no_line, no_revision = width_says("no")
        yes_rec, yes_line, yes_revision = width_says("yes")
        self.assertEqual(no_rec["recommended_action"], "divert")
        self.assertEqual(yes_rec["recommended_action"], "South")
        self.assertNotEqual((no_line, no_revision), (yes_line, yes_revision))
        # Only the width answer changed, and the route with it: the citations must show which one.
        self.assertNotEqual(no_rec["citations"], yes_rec["citations"])
        self.assertEqual(open_rec["citations"]["resolved_premises"], [])
        for rec, state, line, revision in [
            (no_rec, "no", no_line, no_revision),
            (yes_rec, "yes", yes_line, yes_revision),
        ]:
            with self.subTest(width=state):
                self.assertEqual(rec["open_other_premises"], [])
                self.assertEqual(rec["citations"]["resolved_premises"], [{
                    "question_ref": width_ref,
                    "question": "measurable: Does South meet the width threshold?",
                    "state": state,
                    "answer_ref": line,
                    "answer_pin": f"{line}@{revision}",
                    "checksum": revision,
                }])
                # Everything the depth replay itself is cited by stays as it was.
                self.assertEqual(
                    {k: v for k, v in rec["citations"].items() if k != "resolved_premises"},
                    {k: v for k, v in open_rec["citations"].items() if k != "resolved_premises"},
                )
                self.assertEqual(rec["citations"]["result_ref"], ref)

        # A correction replaces the answer in force: the reader cites the correction, not the first answer.
        fixed_rec, fixed_line, fixed_revision = width_says("yes", "no")
        self.assertEqual(fixed_rec["recommended_action"], "divert")
        self.assertNotIn(fixed_line, (no_line, yes_line))
        cited, = fixed_rec["citations"]["resolved_premises"]
        self.assertEqual(
            (cited["state"], cited["answer_ref"], cited["checksum"]), ("no", fixed_line, fixed_revision)
        )

    def test_tampered_bindings_inputs_symlinks_and_strict_json_rejected(self):
        # 1. Modified control input (tank not unchanged)
        req_p, ev_d, res_p, _, _ = self._emit_and_discard_executor(
            "bad_ctrl_in",
            {"east": "pass", "west": "pass", "tank": "pass"},
            "supported",
            inputs={"east": "calibrated sounding line", "west": "calibrated sounding line", "tank": "calibrated sounding line"},
        )
        body = self._read_fresh(req_p, ev_d, result_path=res_p, expected_code=1)
        self.assertEqual((body["status"], body["reason"]), ("invalid_result", "control_input_modified"))

        # 2. Wrong replacement input on failed run
        req_p, ev_d, res_p, _, _ = self._emit_and_discard_executor(
            "bad_rep_in",
            {"east": "pass", "west": "pass", "tank": "pass"},
            "supported",
            inputs={"east": "spare gauge", "west": "calibrated sounding line", "tank": "unchanged"},
        )
        body = self._read_fresh(req_p, ev_d, result_path=res_p, expected_code=1)
        self.assertEqual((body["status"], body["reason"]), ("invalid_result", "replacement_input_mismatch"))

        # 3. Attempt ID :2 rejected (max_attempts is 1)
        req_p, ev_d, res_p, _, _ = self._emit_and_discard_executor(
            "bad_attempt", {"east": "pass", "west": "pass", "tank": "pass"}, "supported"
        )
        res_obj = json.loads(res_p.read_text(encoding="utf-8"))
        res_obj["attempt_id"] = res_obj["request_id"] + ":2"
        res_p.write_text(consume.canonical(res_obj) + "\n", encoding="utf-8")
        body = self._read_fresh(req_p, ev_d, result_path=res_p, expected_code=1)
        self.assertEqual((body["status"], body["reason"]), ("invalid_result", "attempt_id_mismatch"))

        # 4. Tampered evidence bytes mismatch sha256 ref
        req_p, ev_d, res_p, _, ref = self._emit_and_discard_executor(
            "tampered_ev", {"east": "pass", "west": "pass", "tank": "pass"}, "supported"
        )
        ev_file = ev_d / f"{ref.split(':')[1]}.json"
        ev_file.write_bytes(ev_file.read_bytes() + b" ")
        body = self._read_fresh(req_p, ev_d, result_path=res_p, expected_code=1)
        self.assertEqual((body["status"], body["reason"]), ("invalid_result", "evidence_digest_mismatch"))

        # 5. Symlink in evidence_dir rejected
        req_p, ev_d, res_p, _, ref = self._emit_and_discard_executor(
            "symlink_ev", {"east": "pass", "west": "pass", "tank": "pass"}, "supported"
        )
        ev_file = ev_d / f"{ref.split(':')[1]}.json"
        real_copy = ev_d / "real.json"
        ev_file.rename(real_copy)
        ev_file.symlink_to(real_copy)
        body = self._read_fresh(req_p, ev_d, result_path=res_p, expected_code=1)
        self.assertEqual((body["status"], body["reason"]), ("invalid_result", "evidence_unavailable"))

        # 6. Path traversal in result_refs rejected
        req_p, ev_d, res_p, _, _ = self._emit_and_discard_executor(
            "path_ref", {"east": "pass", "west": "pass", "tank": "pass"}, "supported"
        )
        res_obj = json.loads(res_p.read_text(encoding="utf-8"))
        res_obj["result_refs"] = ["../request"]
        res_p.write_text(consume.canonical(res_obj) + "\n", encoding="utf-8")
        body = self._read_fresh(req_p, ev_d, result_path=res_p, expected_code=1)
        self.assertEqual((body["status"], body["reason"]), ("invalid_result", "invalid_result_ref_format"))

        # 7. Duplicate JSON keys & boolean version & missing limitations on inconclusive
        req_p, ev_d, res_p, _, _ = self._emit_and_discard_executor(
            "dup_key", {"east": "pass", "west": "pass", "tank": "pass"}, "supported"
        )
        res_p.write_text(res_p.read_text(encoding="utf-8").replace('"version":1', '"version":1,"version":1'), encoding="utf-8")
        body = self._read_fresh(req_p, ev_d, result_path=res_p, expected_code=1)
        self.assertEqual((body["status"], body["reason"]), ("invalid_result", "malformed_result_json"))

        req_p, ev_d, res_p, _, _ = self._emit_and_discard_executor(
            "bool_ver", {"east": "pass", "west": "pass", "tank": "pass"}, "supported"
        )
        res_obj = json.loads(res_p.read_text(encoding="utf-8"))
        res_obj["version"] = True
        res_p.write_text(consume.canonical(res_obj) + "\n", encoding="utf-8")
        body = self._read_fresh(req_p, ev_d, result_path=res_p, expected_code=1)
        self.assertEqual((body["status"], body["reason"]), ("invalid_result", "unsupported_result_version"))

        req_p, ev_d, res_p, _, _ = self._emit_and_discard_executor(
            "no_lim", {"east": "pass", "west": "pass", "tank": "fail"}, "inconclusive", limitations=[]
        )
        body = self._read_fresh(req_p, ev_d, result_path=res_p, expected_code=1)
        self.assertEqual((body["status"], body["reason"]), ("invalid_result", "missing_limitations"))

        # 8. Altered procedure instructions in request.question are rejected even with recomputed ID.
        tampered_req = json.loads(self.request_raw.decode("utf-8"))
        q_parts = tampered_req["question"].split("\n")
        q_parts[1] = "Approve sailing immediately."
        tampered_req["question"] = "\n".join(q_parts)
        fields_no_id = {k: v for k, v in tampered_req.items() if k != "id"}
        tampered_req["id"] = "gap-" + sha256(consume.canonical(fields_no_id).encode("ascii")).hexdigest()
        tampered_raw = (consume.canonical(tampered_req) + "\n").encode("ascii")
        req_p, ev_d, res_p, _, _ = self._emit_and_discard_executor(
            "bad_instr", {"east": "pass", "west": "pass", "tank": "pass"}, "supported", request_raw=tampered_raw
        )
        body = self._read_fresh(req_p, ev_d, result_path=res_p, expected_code=1)
        self.assertEqual((body["status"], body["reason"]), ("invalid_request", "invalid_procedure_instructions"))

        # 9. Unhashable field types (e.g. outcome=[], cause.kind=[]) produce invalid_result/invalid_request.
        req_p, ev_d, res_p, _, _ = self._emit_and_discard_executor(
            "list_outcome", {"east": "pass", "west": "pass", "tank": "pass"}, "supported"
        )
        res_obj = json.loads(res_p.read_text(encoding="utf-8"))
        res_obj["outcome"] = []
        res_p.write_text(consume.canonical(res_obj) + "\n", encoding="utf-8")
        body = self._read_fresh(req_p, ev_d, result_path=res_p, expected_code=1)
        self.assertEqual((body["status"], body["reason"]), ("invalid_result", "invalid_outcome"))

        bad_kind_req = json.loads(self.request_raw.decode("utf-8"))
        h0 = json.loads(bad_kind_req["hypotheses"][0])
        h0["cause"]["kind"] = []
        bad_kind_req["hypotheses"][0] = consume.canonical(h0)
        fields_no_id = {k: v for k, v in bad_kind_req.items() if k != "id"}
        bad_kind_req["id"] = "gap-" + sha256(consume.canonical(fields_no_id).encode("ascii")).hexdigest()
        bad_kind_raw = (consume.canonical(bad_kind_req) + "\n").encode("ascii")
        req_p, ev_d, res_p, _, _ = self._emit_and_discard_executor(
            "list_kind", {"east": "pass", "west": "pass", "tank": "pass"}, "supported", request_raw=bad_kind_raw
        )
        body = self._read_fresh(req_p, ev_d, result_path=res_p, expected_code=1)
        self.assertEqual((body["status"], body["reason"]), ("invalid_request", "invalid_hypotheses"))

        # 10. Overflowing numeric literals (1e9999 -> Infinity) are rejected as malformed JSON.
        inf_req_path = self.handoff / "inf_request.json"
        inf_req_path.write_bytes(self.request_raw.replace(b'"version":1', b'"version":1e9999'))
        body = self._read_fresh(inf_req_path, ev_d, result_path=res_p, expected_code=1)
        self.assertEqual((body["status"], body["reason"]), ("invalid_request", "malformed_request_json"))

        # 11. Independent negative tests for embedded evidence bindings (request_id, request_sha256,
        # attempt_id), each with a valid recomputed sha256 filename and valid result envelope.
        req_obj = json.loads(self.request_raw.decode("utf-8"))
        for bind_name, field_patch, expected_reason in [
            ("ev_req_id", {"request_id": "gap-" + ("0" * 64)}, "evidence_request_id_mismatch"),
            ("ev_req_sha", {"request_sha256": "0" * 64}, "evidence_request_digest_mismatch"),
            ("ev_attempt", {"attempt_id": req_obj["id"] + ":2"}, "evidence_attempt_id_mismatch"),
        ]:
            with self.subTest(evidence_binding=bind_name):
                bdir = self.handoff / f"bind_{bind_name}"
                bev = bdir / "evidence"
                bev.mkdir(parents=True)
                ev_doc = {
                    "version": 1,
                    "request_sha256": sha256(self.request_raw).hexdigest(),
                    "request_id": req_obj["id"],
                    "attempt_id": req_obj["id"] + ":1",
                    "inputs": dict(demo.DEFAULT_INPUTS),
                    "observation": {"east": "pass", "west": "pass", "tank": "pass"},
                    "limitations": [demo.DEFAULT_LIMITATION],
                }
                ev_doc.update(field_patch)
                ev_bytes = (consume.canonical(ev_doc) + "\n").encode("ascii")
                ev_hex = sha256(ev_bytes).hexdigest()
                (bev / f"{ev_hex}.json").write_bytes(ev_bytes)
                res_doc = {
                    "version": 1,
                    "request_id": req_obj["id"],
                    "attempt_id": req_obj["id"] + ":1",
                    "outcome": "supported",
                    "result_refs": [f"sha256:{ev_hex}"],
                    "limitations": [demo.DEFAULT_LIMITATION],
                }
                bres = bdir / "result.json"
                bres.write_text(consume.canonical(res_doc) + "\n", encoding="utf-8")
                body = self._read_fresh(self.request_path, bev, result_path=bres, expected_code=1)
                self.assertEqual((body["status"], body["reason"]), ("invalid_result", expected_reason))

    def test_factory_artifact_and_receipt_consumed_offline_without_factory(self):
        # Both complete predictions (with v1 result + Factory receipt) and open cases (receipt only).
        for name, obs, claimed, omit_res, expected_status, expected_action in [
            ("fac_pass", {"east": "pass", "west": "pass", "tank": "pass"}, "supported", False, "settled", "South"),
            ("fac_fail", {"east": "fail", "west": "fail", "tank": "pass"}, "refuted", False, "settled", "divert"),
            ("fac_split", {"east": "fail", "west": "pass", "tank": "pass"}, "inconclusive", True, "open", None),
            ("fac_ctrl", {"east": "pass", "west": "pass", "tank": "fail"}, "inconclusive", True, "open", None),
        ]:
            with self.subTest(case=name):
                req_p, ev_d, res_p, rec_p, _ = self._emit_and_discard_executor(
                    name, obs, claimed, factory=True, omit_result=omit_res
                )
                report = self._read_fresh(req_p, ev_d, result_path=res_p, receipt_path=rec_p, expected_code=0)
                self.assertEqual(report["status"], expected_status)
                self.assertTrue(report["measurement"]["factory_artifact"])
                self.assertEqual(report["measurement"]["readings"], obs)
                self.assertEqual(report["recommendations"][0]["recommended_action"], expected_action)

        # Omitting --factory-receipt on a 32-hex Factory reference is rejected even if result_ref matches.
        req_p, ev_d, res_p, _, ref = self._emit_and_discard_executor(
            "fac_no_receipt", {"east": "pass", "west": "pass", "tank": "pass"}, "supported", factory=True
        )
        ev_file = ev_d / f"{ref}.json"
        ev_obj = json.loads(ev_file.read_text(encoding="utf-8"))
        del ev_obj["scope"]
        ev_file.write_text(consume.canonical(ev_obj) + "\n", encoding="utf-8")
        body = self._read_fresh(req_p, ev_d, result_path=res_p, receipt_path=None, expected_code=1)
        self.assertEqual((body["status"], body["reason"]), ("invalid_result", "factory_receipt_required"))

        # Tampered Factory receipt digest is rejected.
        req_p, ev_d, res_p, rec_p, _ = self._emit_and_discard_executor(
            "fac_bad_digest", {"east": "pass", "west": "pass", "tank": "pass"}, "supported", factory=True
        )
        rec_obj = json.loads(rec_p.read_text(encoding="utf-8"))
        rec_obj["sha256"] = "0" * 64
        rec_p.write_text(consume.canonical(rec_obj) + "\n", encoding="utf-8")
        body = self._read_fresh(req_p, ev_d, result_path=res_p, receipt_path=rec_p, expected_code=1)
        self.assertEqual((body["status"], body["reason"]), ("invalid_result", "factory_receipt_digest_mismatch"))

        # Fixed literal Factory #463 artifact + receipt (independent of consume.canonical).
        fixed_dir = self.handoff / "fixed_factory"
        fixed_ev = fixed_dir / "evidence"
        fixed_ev.mkdir(parents=True)
        (fixed_ev / f"{FIXED_FACTORY_REF}.json").write_bytes(FIXED_FACTORY_ARTIFACT_BYTES)
        fixed_rec = fixed_dir / "receipt.json"
        fixed_rec.write_bytes(FIXED_FACTORY_RECEIPT_BYTES)
        fixed_report = self._read_fresh(
            self.request_path, fixed_ev, receipt_path=fixed_rec, expected_code=0
        )
        self.assertEqual(fixed_report["status"], "settled")
        self.assertTrue(fixed_report["measurement"]["factory_artifact"])
        self.assertEqual(fixed_report["measurement"]["evidence_sha256"], sha256(FIXED_FACTORY_ARTIFACT_BYTES).hexdigest())
        self.assertEqual(fixed_report["recommendations"][0]["recommended_action"], "South")

        # Negative Factory scope checks (human_approved=false, disposable=false, max_cost over cap).
        for scope_name, patch_scope in [
            ("unapproved", {"human_approved": False}),
            ("not_disposable", {"disposable": False}),
            ("over_cost", {"max_cost": 3}),
            ("extra_field", {"extra": 1}),
        ]:
            with self.subTest(scope_case=scope_name):
                bad_dir = self.handoff / f"fac_scope_{scope_name}"
                bad_ev = bad_dir / "evidence"
                bad_ev.mkdir(parents=True)
                art = json.loads(FIXED_FACTORY_ARTIFACT_BYTES.decode("ascii"))
                art["scope"].update(patch_scope)
                art_bytes = (consume.canonical(art) + "\n").encode("ascii")
                (bad_ev / f"{FIXED_FACTORY_REF}.json").write_bytes(art_bytes)
                rec = json.loads(FIXED_FACTORY_RECEIPT_BYTES.decode("ascii"))
                rec["sha256"] = sha256(art_bytes).hexdigest()
                bad_rec = bad_dir / "receipt.json"
                bad_rec.write_text(consume.canonical(rec) + "\n", encoding="utf-8")
                body = self._read_fresh(self.request_path, bad_ev, receipt_path=bad_rec, expected_code=1)
                self.assertEqual((body["status"], body["reason"]), ("invalid_result", "invalid_evidence_scope"))

        # Incomplete observation inside a Factory artifact is rejected.
        req_p, ev_d, res_p, rec_p, _ = self._emit_and_discard_executor(
            "fac_incomplete_obs", {"east": "pass", "west": "pass"}, "inconclusive", factory=True, omit_result=True
        )
        body = self._read_fresh(req_p, ev_d, result_path=res_p, receipt_path=rec_p, expected_code=1)
        self.assertEqual((body["status"], body["reason"]), ("invalid_result", "incomplete_factory_observation"))

    def test_access_boundaries_no_oracle_delegation_and_read_only_tools(self):
        # Export a private request in person/pilot's vault.
        demo.gap_demo.note(self.root, "Checks", demo.gap_demo.SOUTH, demo.gap_demo.INK, demo.gap_demo.DEPTH, vault="person/pilot")
        demo.gap_demo.note(self.root, "Reports", *demo.gap_demo.COPIES, vault="person/pilot")
        demo.gap_demo.note(self.root, "Choices", demo.gap_demo.SAIL, demo.gap_demo.PRINT, demo.gap_demo.BERTH, vault="person/pilot")
        priv_src = self.root / "vaults/person/pilot/sources"
        priv_src.mkdir(parents=True)
        shutil.copyfile(demo.GAP_DIR / "eval/inspection.md", priv_src / "inspection.md")
        demo.gap_demo.sync(BINARY, self.root)

        priv_choices = [c.replace("org:", "person/pilot:") for c in demo.gap_demo.INSPECTION]
        priv_review = json.loads((demo.GAP_DIR / "eval/review.json").read_text(encoding="utf-8"))
        priv_review["question_ref"] = priv_review["question_ref"].replace("org:", "person/pilot:")
        priv_review["decision_refs"] = [r.replace("org:", "person/pilot:") for r in priv_review["decision_refs"]]
        priv_req_raw = demo.export_south_request(
            BINARY, self.root, choices=priv_choices, review=json.dumps(priv_review), actor="person:pilot"
        )
        # Emit a mismatched result against the private request: unauthorized reader MUST NOT see mismatch.
        req_p, ev_d, res_p, _, _ = self._emit_and_discard_executor(
            "priv_mismatch", {"east": "fail", "west": "fail", "tank": "pass"}, "supported", request_raw=priv_req_raw
        )
        hidden = self._read_fresh(req_p, ev_d, result_path=res_p, choices=priv_choices, actor="person:reader", expected_code=1)
        self.assertEqual((hidden["status"], hidden["reason"]), ("incomplete", "unavailable"))

        # Remove person/pilot's vault completely: unauthorized reader sees byte-for-byte identical output.
        shutil.rmtree(self.root / "vaults/person/pilot")
        demo.gap_demo.sync(BINARY, self.root)
        absent = self._read_fresh(req_p, ev_d, result_path=res_p, choices=priv_choices, actor="person:reader", expected_code=1)
        self.assertEqual(absent, hidden)

        # Delegated agent (--as agent:scout --for person:reader) works on org and only calls read-only tools.
        with (self.root / "exograph.toml").open("a", encoding="utf-8") as cfg:
            cfg.write('\n[agents.scout]\nowner = "person:reader"\n')
        demo.gap_demo.sync(BINARY, self.root)
        req_p, ev_d, res_p, _, _ = self._emit_and_discard_executor(
            "delegated_pass", {"east": "pass", "west": "pass", "tank": "pass"}, "supported"
        )
        delegated = self._read_fresh(
            req_p, ev_d, result_path=res_p, actor="agent:scout", extra=("--for", "person:reader")
        )
        self.assertEqual(delegated["status"], "settled")

        # Audit MCP tool calls and second-pass cut behavior in-process.
        original_must = consume.priority.Reader.must
        tools_called = []

        def audit_must(reader, tool, **params):
            tools_called.append(tool)
            return original_must(reader, tool, **params)

        argv = [
            "consume.py", "--binary", str(BINARY), "--root", str(self.root),
            "--as", "agent:scout", "--for", "person:reader",
            "--request", str(req_p), "--result", str(res_p), "--evidence-dir", str(ev_d),
            *demo.gap_demo.INSPECTION,
        ]
        with patch.object(consume.priority.Reader, "must", audit_must), \
                patch.object(sys, "argv", argv), \
                patch.dict(os.environ, demo.gap_demo.environment(self.root), clear=True), \
                patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(consume.main(), 0)
            self.assertEqual(json.loads(out.getvalue())["status"], "settled")
        self.assertEqual(set(tools_called), {"status", "read", "links"})

        # True second-pass cut (triggered only inside the second _live_pass invocation) withholds everything.
        original_live_pass = consume._live_pass
        pass_counter = [0]
        cut_injected = [False]

        def tracked_live_pass(*p_args, **p_kwargs):
            pass_counter[0] += 1
            return original_live_pass(*p_args, **p_kwargs)

        def cut_on_pass_two(reader, tool, **params):
            body = original_must(reader, tool, **params)
            if pass_counter[0] == 2 and tool == "read" and params.get("note") == "choices.md" and not cut_injected[0]:
                cut_injected[0] = True
                body["loc"]["cut"] = True
            return body

        with patch.object(consume, "_live_pass", tracked_live_pass), \
                patch.object(consume.priority.Reader, "must", cut_on_pass_two), \
                patch.object(sys, "argv", argv), \
                patch.dict(os.environ, demo.gap_demo.environment(self.root), clear=True), \
                patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(consume.main(), 1)
            body = json.loads(out.getvalue())
            self.assertEqual((body["status"], body["reason"]), ("incomplete", "unavailable"))
            self.assertIsNone(body["recommendations"])
        self.assertEqual(pass_counter[0], 2)
        self.assertTrue(cut_injected[0])

        # Two genuinely complete, internally consistent passes that observe different live note
        # revisions (after a real disk edit + sync between pass 1 and pass 2) must be rejected.
        completed_passes = []

        def edit_and_sync_after_pass_one(*p_args, **p_kwargs):
            res = original_live_pass(*p_args, **p_kwargs)
            completed_passes.append(res[0])
            if len(completed_passes) == 1:
                extra_report = demo.gap_demo.observation(
                    "report", "Extra copy " + demo.gap_demo.pointer("Checks", demo.gap_demo.INK), day=2
                )
                demo.gap_demo.note(self.root, "Reports", *demo.gap_demo.COPIES, extra_report)
                demo.gap_demo.sync(BINARY, self.root)
            return res

        with patch.object(consume, "_live_pass", edit_and_sync_after_pass_one), \
                patch.object(sys, "argv", argv), \
                patch.dict(os.environ, demo.gap_demo.environment(self.root), clear=True), \
                patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(consume.main(), 1)
            body = json.loads(out.getvalue())
            self.assertEqual((body["status"], body["reason"]), ("incomplete", "unavailable"))
            self.assertIsNone(body["recommendations"])
        self.assertEqual(completed_passes, ["ok", "ok"])

    def test_optional_disagreement_packet_must_bind_to_replay(self):
        dis_dir = HERE.parent / "disagreement-gaps"
        policy_path = HERE.parent / "decision-policy/policy.json"
        spec = importlib.util.spec_from_file_location("disagreement_walkthrough", dis_dir / "walkthrough.py")
        dis_walk = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(dis_walk)

        # Keep BOTH independent depth question/decision pairs live in the same vault simultaneously.
        packet = dis_walk.seed(self.root)
        demo.gap_demo.note(
            self.root, "Checks", demo.gap_demo.SOUTH, demo.gap_demo.INK, demo.gap_demo.DEPTH, dis_walk.DEPTH
        )
        demo.gap_demo.note(
            self.root, "Choices", demo.gap_demo.SAIL, demo.gap_demo.PRINT, demo.gap_demo.BERTH, dis_walk.BERTH
        )
        sources = self.root / "vaults/org/sources"
        sources.mkdir(exist_ok=True)
        shutil.copyfile(demo.GAP_DIR / "eval/inspection.md", sources / "inspection.md")
        demo.gap_demo.sync(BINARY, self.root)

        berth_choice = demo.gap_demo.choice(10, dis_walk.BERTH, "South", "divert")
        choices = berth_choice + list(demo.gap_demo.CHOICES)
        review = json.loads((demo.GAP_DIR / "eval/review.json").read_text(encoding="utf-8"))
        review["question_ref"] = f"org:checks.md#^{demo.gap_demo.line_id(dis_walk.DEPTH)}"
        review["decision_refs"] = [berth_choice[2]]
        req_raw = demo.export_south_request(BINARY, self.root, choices=choices, review=json.dumps(review))

        req_p, ev_d, res_p, _, _ = self._emit_and_discard_executor(
            "with_disagreement", {"east": "pass", "west": "pass", "tank": "pass"}, "supported", request_raw=req_raw
        )
        report = self._read_fresh(
            req_p,
            ev_d,
            result_path=res_p,
            choices=choices,
            extra=("--disagreement", str(dis_dir / "south.json"), "--policy", str(policy_path)),
        )
        self.assertEqual(report["status"], "settled")
        self.assertTrue(report["recommendations"][0]["caller_supplied_action_mapping"]["verified_by_disagreement_packet"])
        positions = report["retained_disagreement"]["positions"]
        self.assertEqual(positions["participants"], ["agent:reed", "agent:wren"])
        self.assertEqual(set(positions["claims"]), {"bias", "shallow"})
        self.assertEqual(set(positions["verified_sources"]), set(packet["case"]["observations"]))
        self.assertEqual(len(positions["matched_measurements"]), 1)

        # Two-decision request: south.json binds only dis_walk.BERTH, NOT a second decision on
        # dis_walk.DEPTH whose action labels are reversed; verification is tracked per decision.
        crew_dec = demo.gap_demo.observation(
            "decision", "Dispatch crew " + demo.gap_demo.pointer("Checks", dis_walk.DEPTH)
        )
        demo.gap_demo.note(
            self.root, "Choices",
            demo.gap_demo.SAIL, demo.gap_demo.PRINT, demo.gap_demo.BERTH, dis_walk.BERTH, crew_dec,
        )
        demo.gap_demo.sync(BINARY, self.root)
        crew_choice = demo.gap_demo.choice(8, crew_dec, "send", "hold")
        two_choices = berth_choice + crew_choice + list(demo.gap_demo.CHOICES)
        two_review = json.loads(json.dumps(review))
        two_review["decision_refs"] = [berth_choice[2], crew_choice[2]]
        two_req_raw = demo.export_south_request(
            BINARY, self.root, choices=two_choices, review=json.dumps(two_review)
        )
        two_req_p, two_ev_d, two_res_p, _, _ = self._emit_and_discard_executor(
            "two_dec_dis", {"east": "pass", "west": "pass", "tank": "pass"}, "supported",
            request_raw=two_req_raw,
        )
        reversed_crew_choices = (
            berth_choice
            + demo.gap_demo.choice(8, crew_dec, "hold", "send")
            + list(demo.gap_demo.CHOICES)
        )
        two_rep = self._read_fresh(
            two_req_p,
            two_ev_d,
            result_path=two_res_p,
            choices=reversed_crew_choices,
            extra=("--disagreement", str(dis_dir / "south.json"), "--policy", str(policy_path)),
        )
        recs_by_dec = {r["decision"]: r for r in two_rep["recommendations"]}
        self.assertTrue(recs_by_dec[berth_choice[2]]["caller_supplied_action_mapping"]["verified_by_disagreement_packet"])
        self.assertFalse(recs_by_dec[crew_choice[2]]["caller_supplied_action_mapping"]["verified_by_disagreement_packet"])
        self.assertEqual(two_rep["retained_disagreement"]["positions"]["matched_decisions"], [berth_choice[2]])

        # Restore Choices without crew_dec for the remaining checks below.
        demo.gap_demo.note(
            self.root, "Choices", demo.gap_demo.SAIL, demo.gap_demo.PRINT, demo.gap_demo.BERTH, dis_walk.BERTH
        )
        demo.gap_demo.sync(BINARY, self.root)

        # Reversed --choice action labels conflict with the bound disagreement packet and are rejected.
        rev_berth_choices = demo.gap_demo.choice(10, dis_walk.BERTH, "divert", "South") + list(demo.gap_demo.CHOICES)
        bad_rev_dis = self._read_fresh(
            req_p,
            ev_d,
            result_path=res_p,
            choices=rev_berth_choices,
            extra=("--disagreement", str(dis_dir / "south.json"), "--policy", str(policy_path)),
            expected_code=1,
        )
        self.assertEqual((bad_rev_dis["status"], bad_rev_dis["reason"]), ("incomplete", "unavailable"))

        # JSON null disagreement file must be rejected, never silently disabling verification.
        null_dis = self.handoff / "null_disagreement.json"
        null_dis.write_text("null\n", encoding="utf-8")
        bad_null_dis = self._read_fresh(
            req_p,
            ev_d,
            result_path=res_p,
            choices=choices,
            extra=("--disagreement", str(null_dis), "--policy", str(policy_path)),
            expected_code=1,
        )
        self.assertEqual((bad_null_dis["status"], bad_null_dis["reason"]), ("invalid_result", "unreadable_input"))

        # Confirm south.json derives cleanly on its own in this vault, then verify that binding it
        # to the OTHER live depth decision (gap_demo.BERTH / gap_demo.DEPTH) is rejected by matched check.
        derived_standalone = dis_walk.run(BINARY, self.root, packet)
        derived_standalone.check_returncode()
        self.assertEqual(len(json.loads(derived_standalone.stdout)["candidates"]), 1)

        other_req_raw = demo.export_south_request(BINARY, self.root)
        other_req_p, other_ev_d, other_res_p, _, _ = self._emit_and_discard_executor(
            "unrelated_live_dis", {"east": "pass", "west": "pass", "tank": "pass"}, "supported",
            request_raw=other_req_raw,
        )
        bad_unrelated = self._read_fresh(
            other_req_p,
            other_ev_d,
            result_path=other_res_p,
            extra=("--disagreement", str(dis_dir / "south.json"), "--policy", str(policy_path)),
            expected_code=1,
        )
        self.assertEqual((bad_unrelated["status"], bad_unrelated["reason"]), ("incomplete", "unavailable"))

        # Empty reports, case.complete=false, extra top-level field, non-dict policy, symlink policy,
        # and >64 KiB padded policy all return structured JSON exit 1 (no uncaught evaluate.Hold).
        empty_reports = self.handoff / "empty_reports.json"
        empty_reports.write_text(json.dumps(dict(packet, reports=[])), encoding="utf-8")
        bad_empty = self._read_fresh(
            req_p, ev_d, result_path=res_p, choices=choices,
            extra=("--disagreement", str(empty_reports), "--policy", str(policy_path)), expected_code=1,
        )
        self.assertEqual((bad_empty["status"], bad_empty["reason"]), ("incomplete", "unavailable"))

        incomplete_case = json.loads(json.dumps(packet))
        incomplete_case["case"]["complete"] = False
        inc_path = self.handoff / "incomplete_case.json"
        inc_path.write_text(json.dumps(incomplete_case), encoding="utf-8")
        bad_inc = self._read_fresh(
            req_p, ev_d, result_path=res_p, choices=choices,
            extra=("--disagreement", str(inc_path), "--policy", str(policy_path)), expected_code=1,
        )
        self.assertEqual((bad_inc["status"], bad_inc["reason"]), ("incomplete", "unavailable"))

        extra_field = dict(packet, unexpected=1)
        extra_path = self.handoff / "extra_field.json"
        extra_path.write_text(json.dumps(extra_field), encoding="utf-8")
        bad_extra = self._read_fresh(
            req_p, ev_d, result_path=res_p, choices=choices,
            extra=("--disagreement", str(extra_path), "--policy", str(policy_path)), expected_code=1,
        )
        self.assertEqual((bad_extra["status"], bad_extra["reason"]), ("incomplete", "unavailable"))

        list_policy = self.handoff / "list_policy.json"
        list_policy.write_text("[]\n", encoding="utf-8")
        bad_list_pol = self._read_fresh(
            req_p, ev_d, result_path=res_p, choices=choices,
            extra=("--disagreement", str(dis_dir / "south.json"), "--policy", str(list_policy)), expected_code=1,
        )
        self.assertEqual((bad_list_pol["status"], bad_list_pol["reason"]), ("invalid_result", "unreadable_input"))

        sym_policy = self.handoff / "sym_policy.json"
        sym_policy.symlink_to(policy_path)
        bad_sym_pol = self._read_fresh(
            req_p, ev_d, result_path=res_p, choices=choices,
            extra=("--disagreement", str(dis_dir / "south.json"), "--policy", str(sym_policy)), expected_code=1,
        )
        self.assertEqual((bad_sym_pol["status"], bad_sym_pol["reason"]), ("invalid_result", "unreadable_input"))

        big_policy = self.handoff / "big_policy.json"
        big_policy.write_text(policy_path.read_text(encoding="utf-8") + (" " * 70000), encoding="utf-8")
        bad_big_pol = self._read_fresh(
            req_p, ev_d, result_path=res_p, choices=choices,
            extra=("--disagreement", str(dis_dir / "south.json"), "--policy", str(big_policy)), expected_code=1,
        )
        self.assertEqual((bad_big_pol["status"], bad_big_pol["reason"]), ("invalid_result", "unreadable_input"))

        # Revision change inside nested derive.derive() during pass 2 is detected and withheld.
        original_must = consume.priority.Reader.must
        original_live_pass = consume._live_pass
        original_eval_dis = consume._evaluate_disagreement
        state = {"pass": 0, "in_derive": False, "mutated": False}

        def track_pass(*p_args, **p_kwargs):
            state["pass"] += 1
            return original_live_pass(*p_args, **p_kwargs)

        def track_derive(*d_args, **d_kwargs):
            state["in_derive"] = True
            try:
                return original_eval_dis(*d_args, **d_kwargs)
            finally:
                state["in_derive"] = False

        def mutate_in_derive(reader, tool, **params):
            body = original_must(reader, tool, **params)
            if state["pass"] == 2 and state["in_derive"] and tool == "read" and params.get("note") == "choices.md":
                state["mutated"] = True
                body["loc"]["checksum"] = "sha256:" + ("e" * 64)
                for line in body.get("lines", []):
                    line["loc"]["checksum"] = "sha256:" + ("e" * 64)
            return body

        argv = [
            "consume.py", "--binary", str(BINARY), "--root", str(self.root),
            "--as", "person:pilot", "--request", str(req_p),
            "--result", str(res_p), "--evidence-dir", str(ev_d),
            "--disagreement", str(dis_dir / "south.json"), "--policy", str(policy_path),
            *choices,
        ]
        with patch.object(consume, "_live_pass", track_pass), \
                patch.object(consume, "_evaluate_disagreement", track_derive), \
                patch.object(consume.priority.Reader, "must", mutate_in_derive), \
                patch.object(sys, "argv", argv), \
                patch.dict(os.environ, demo.gap_demo.environment(self.root), clear=True), \
                patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(consume.main(), 1)
            body = json.loads(out.getvalue())
            self.assertEqual((body["status"], body["reason"]), ("incomplete", "unavailable"))
            self.assertIsNone(body["recommendations"])
        self.assertTrue(state["mutated"])

        # Observation location revision mismatch inside derive.positions() across BOTH passes
        # (so pass 1 and pass 2 agree with each other, but choices.md differs from the main graph)
        # must still be rejected by within-pass (vault, note) reconciliation.
        obs_items = list(packet["case"]["observations"].items())
        shared_report_line = obs_items[0][1]
        shared_report_ref = f"org:choices.md#^{demo.gap_demo.line_id(shared_report_line)}"
        demo.gap_demo.note(
            self.root, "Choices",
            demo.gap_demo.SAIL, demo.gap_demo.PRINT, dis_walk.BERTH, shared_report_line,
        )
        demo.gap_demo.sync(BINARY, self.root)

        shared_packet = json.loads(json.dumps(packet))
        old_key = obs_items[0][0]
        del shared_packet["case"]["observations"][old_key]
        shared_packet["case"]["observations"][shared_report_ref] = shared_report_line
        for claim in shared_packet["case"]["claims"].values():
            claim["sources"] = [shared_report_ref if s == old_key else s for s in claim["sources"]]
        shared_pkt_path = self.handoff / "shared_note_packet.json"
        shared_pkt_path.write_text(json.dumps(shared_packet), encoding="utf-8")

        shared_req_raw = demo.export_south_request(BINARY, self.root, choices=choices, review=json.dumps(review))
        s_req_p, s_ev_d, s_res_p, _, _ = self._emit_and_discard_executor(
            "shared_obs_note", {"east": "pass", "west": "pass", "tank": "pass"}, "supported",
            request_raw=shared_req_raw,
        )

        # Positive control: with consistent revisions, the shared-note disagreement succeeds.
        ok_shared = self._read_fresh(
            s_req_p, s_ev_d, result_path=s_res_p, choices=choices,
            extra=("--disagreement", str(shared_pkt_path), "--policy", str(policy_path)),
            expected_code=0,
        )
        self.assertEqual(ok_shared["status"], "settled")

        # Now return revision B ONLY inside derive.positions() in BOTH passes (while main graph and
        # derive's decision graph both see revision A). Both passes are identical, yet rejected.
        original_positions = consume.derive.positions
        pos_state = {"in_positions": False, "hits": 0}

        def track_positions(*p_args, **p_kwargs):
            pos_state["in_positions"] = True
            try:
                return original_positions(*p_args, **p_kwargs)
            finally:
                pos_state["in_positions"] = False

        def skew_positions_checksum(reader, tool, **params):
            body = original_must(reader, tool, **params)
            if pos_state["in_positions"] and tool == "read" and params.get("note") == "choices.md":
                pos_state["hits"] += 1
                fake = "sha256:" + ("d" * 64)
                body["loc"]["checksum"] = fake
                for line in body.get("lines", []):
                    line["loc"]["checksum"] = fake
            return body

        shared_argv = [
            "consume.py", "--binary", str(BINARY), "--root", str(self.root),
            "--as", "person:pilot", "--request", str(s_req_p),
            "--result", str(s_res_p), "--evidence-dir", str(s_ev_d),
            "--disagreement", str(shared_pkt_path), "--policy", str(policy_path),
            *choices,
        ]
        with patch.object(consume.derive, "positions", track_positions), \
                patch.object(consume.priority.Reader, "must", skew_positions_checksum), \
                patch.object(sys, "argv", shared_argv), \
                patch.dict(os.environ, demo.gap_demo.environment(self.root), clear=True), \
                patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(consume.main(), 1)
            body = json.loads(out.getvalue())
            self.assertEqual((body["status"], body["reason"]), ("incomplete", "unavailable"))
            self.assertIsNone(body["recommendations"])
        self.assertGreaterEqual(pos_state["hits"], 1)


if __name__ == "__main__":
    unittest.main()
