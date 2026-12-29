"""Tests for read-only question overlap review across proposal exports."""

from copy import deepcopy
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import overlap

HERE = Path(__file__).resolve().parent
EXPLORATION = HERE.parent / "exploration"
sys.path.insert(0, str(EXPLORATION))
import explore  # noqa: E402

PLANNED_PATH = HERE / "eval" / "planned.json"
DECL_PATH = HERE / "eval" / "declarations.json"

RETRY_ID = "explore-c6594bc137e06ed4cb49ab5a83be90ce1f51b145e3d30bc32a025f676123adfb"
RENAME_ID = "explore-62b1b16618744780ac779b32d3584e124a626ffbe600bf3444860e15e9b0299a"
NORTHSTAR_ID = "planned-northstar-retry-dup"
HARBOR_ID = "planned-harbor-mobile-retry"
CEDAR_ID = "planned-cedar-retry-threshold"
BEACON_ID = "planned-beacon-missing-threshold"


def sample_snapshot():
    return json.loads((EXPLORATION / "sample.json").read_text(encoding="utf-8"))


def pair_map(report):
    return {tuple(entry["pair"]): entry for entry in report["pairs"]}


def pair_key(left_id, right_id):
    return tuple(sorted((left_id, right_id)))


class QuestionOverlapTests(unittest.TestCase):
    def setUp(self):
        self.novel = explore.propose(sample_snapshot())
        self.planned = json.loads(PLANNED_PATH.read_text(encoding="utf-8"))
        self.declarations = json.loads(DECL_PATH.read_text(encoding="utf-8"))

    def run_cli(self, exports_args, decl_path, *, stdin_data=None):
        with tempfile.TemporaryDirectory() as home:
            result = subprocess.run(
                [
                    sys.executable,
                    "-IB",
                    str(HERE / "overlap.py"),
                    "--declarations",
                    str(decl_path),
                    *exports_args,
                ],
                input=stdin_data,
                capture_output=True,
                text=True,
                cwd=home,
                env={"HOME": home, "PATH": os.environ["PATH"]},
            )
            self.assertEqual(os.listdir(home), [])
            return result

    def test_four_core_classifications_and_ownership_retention(self):
        report = overlap.compare([self.novel, self.planned], self.declarations)
        self.assertEqual(report["status"], "incomplete")
        self.assertTrue(report["read_only"])
        self.assertFalse(report["reuse_permission_granted"])
        pairs = pair_map(report)

        # 1. Paraphrase under another project name -> equivalent
        paraphrase = pairs[pair_key(RETRY_ID, NORTHSTAR_ID)]
        self.assertEqual(paraphrase["classification"], "equivalent")
        self.assertEqual(paraphrase["wording_relation"], "different")
        self.assertFalse(paraphrase["same_project"])
        self.assertEqual(
            paraphrase["citations"]["matched_dimensions"],
            list(overlap.CONDITIONS),
        )
        self.assertEqual(paraphrase["citations"]["mismatched_dimensions"], [])
        self.assertEqual(paraphrase["citations"]["missing_dimensions"], [])
        self.assertFalse(paraphrase["boundaries"]["merged"])
        self.assertFalse(paraphrase["boundaries"]["wording_decisive"])
        self.assertFalse(paraphrase["boundaries"]["reuse_permission_granted"])
        self.assertTrue(paraphrase["boundaries"]["read_only"])
        owners = {o["request_id"]: o for o in paraphrase["retained_ownership"]}
        self.assertEqual(owners[RETRY_ID]["project"], "Quill")
        self.assertEqual(
            owners[RETRY_ID]["project_decision"], "decision:quill-retry-durability"
        )
        self.assertEqual(owners[RETRY_ID]["budget_owner"], "budget:quill-storage")
        self.assertEqual(owners[RETRY_ID]["request_decision_refs"], [])
        self.assertEqual(owners[NORTHSTAR_ID]["project"], "Northstar")
        self.assertEqual(
            owners[NORTHSTAR_ID]["project_decision"],
            "decision:northstar-write-idempotency",
        )
        self.assertEqual(owners[NORTHSTAR_ID]["budget_owner"], "budget:northstar-core")
        self.assertEqual(
            owners[NORTHSTAR_ID]["request_decision_refs"],
            ["org/decisions/northstar-writes.md#^100000000001"],
        )

        # 2. Same wording with different population -> distinct
        same_words = pairs[pair_key(RETRY_ID, HARBOR_ID)]
        self.assertEqual(same_words["classification"], "distinct")
        self.assertEqual(same_words["wording_relation"], "identical")
        self.assertEqual(same_words["citations"]["mismatched_dimensions"], ["population"])
        self.assertEqual(
            same_words["dimensions"]["population"]["differences"],
            [{
                "field": "cohort",
                "present_in": sorted([RETRY_ID, HARBOR_ID]),
                "values": {
                    RETRY_ID: "desktop-sync-v1",
                    HARBOR_ID: "mobile-offline-v2",
                },
            }],
        )
        self.assertEqual(len(same_words["retained_ownership"]), 2)
        self.assertIn("identical wording", same_words["summary"])

        # 3. One measurement with two thresholds -> shared_measurement_only
        two_thresholds = pairs[pair_key(RETRY_ID, CEDAR_ID)]
        self.assertEqual(two_thresholds["classification"], "shared_measurement_only")
        self.assertEqual(
            two_thresholds["citations"]["matched_dimensions"],
            list(overlap.MEASUREMENT_CONDITIONS),
        )
        self.assertEqual(
            two_thresholds["citations"]["mismatched_dimensions"],
            ["decision_threshold"],
        )
        self.assertEqual(
            two_thresholds["dimensions"]["decision_threshold"]["differences"],
            [{
                "field": "value",
                "present_in": sorted([RETRY_ID, CEDAR_ID]),
                "values": {RETRY_ID: 2, CEDAR_ID: 3},
            }],
        )
        cedar_owners = {o["request_id"]: o for o in two_thresholds["retained_ownership"]}
        self.assertEqual(
            cedar_owners[CEDAR_ID]["project_decision"],
            "decision:cedar-replication-fanout",
        )
        self.assertEqual(cedar_owners[CEDAR_ID]["budget_owner"], "budget:cedar-platform")

        # 4. One missing condition -> insufficient_information (never distinct)
        missing_cond = pairs[pair_key(RETRY_ID, BEACON_ID)]
        self.assertEqual(missing_cond["classification"], "insufficient_information")
        self.assertEqual(
            missing_cond["citations"]["missing_dimensions"], ["decision_threshold"]
        )
        self.assertEqual(
            missing_cond["dimensions"]["decision_threshold"]["missing_in"],
            [BEACON_ID],
        )
        self.assertIn("not a negative result", missing_cond["summary"])

        # Rename vs Beacon has declared mismatches AND a missing condition:
        # still classified as insufficient_information while citing both.
        rename_beacon = pairs[pair_key(RENAME_ID, BEACON_ID)]
        self.assertEqual(rename_beacon["classification"], "insufficient_information")
        self.assertEqual(
            rename_beacon["citations"]["missing_dimensions"], ["decision_threshold"]
        )
        self.assertEqual(
            rename_beacon["citations"]["mismatched_dimensions"],
            ["intervention", "observable_outcome"],
        )

        # Verify expected classifications across all 15 fixture pairs and counts.
        expected_all_15 = {
            pair_key(RETRY_ID, NORTHSTAR_ID): "equivalent",
            pair_key(RETRY_ID, CEDAR_ID): "shared_measurement_only",
            pair_key(NORTHSTAR_ID, CEDAR_ID): "shared_measurement_only",
            pair_key(RETRY_ID, HARBOR_ID): "distinct",
            pair_key(NORTHSTAR_ID, HARBOR_ID): "distinct",
            pair_key(HARBOR_ID, CEDAR_ID): "distinct",
            pair_key(RENAME_ID, RETRY_ID): "distinct",
            pair_key(RENAME_ID, NORTHSTAR_ID): "distinct",
            pair_key(RENAME_ID, HARBOR_ID): "distinct",
            pair_key(RENAME_ID, CEDAR_ID): "distinct",
            pair_key(RETRY_ID, BEACON_ID): "insufficient_information",
            pair_key(RENAME_ID, BEACON_ID): "insufficient_information",
            pair_key(NORTHSTAR_ID, BEACON_ID): "insufficient_information",
            pair_key(HARBOR_ID, BEACON_ID): "insufficient_information",
            pair_key(CEDAR_ID, BEACON_ID): "insufficient_information",
        }
        self.assertEqual(
            {key: entry["classification"] for key, entry in pairs.items()},
            expected_all_15,
        )
        self.assertEqual(
            report["counts"],
            {
                "questions": 6,
                "pairs": 15,
                "equivalent": 1,
                "shared_measurement_only": 2,
                "distinct": 7,
                "insufficient_information": 5,
            },
        )

        # Rename vs Northstar has all four conditions -> verified distinct
        rename_northstar = pairs[pair_key(RENAME_ID, NORTHSTAR_ID)]
        self.assertEqual(rename_northstar["classification"], "distinct")
        self.assertEqual(
            rename_northstar["citations"]["mismatched_dimensions"],
            ["intervention", "observable_outcome", "decision_threshold"],
        )

    def test_reverse_input_order_is_invariant_across_cli_and_api(self):
        forward = overlap.compare([self.novel, self.planned], self.declarations)

        reversed_novel = deepcopy(self.novel)
        reversed_novel["candidates"].reverse()
        reversed_planned = deepcopy(self.planned)
        reversed_planned["candidates"].reverse()

        reversed_decl = {}
        for qid, entry in reversed(list(self.declarations.items())):
            reordered = {}
            for key, val in reversed(list(entry.items())):
                if isinstance(val, dict):
                    reordered[key] = dict(reversed(list(val.items())))
                else:
                    reordered[key] = val
            reversed_decl[qid] = reordered

        before = deepcopy((reversed_planned, reversed_novel, reversed_decl))
        backward = overlap.compare([reversed_planned, reversed_novel], reversed_decl)
        self.assertEqual(before, (reversed_planned, reversed_novel, reversed_decl))
        self.assertEqual(forward, backward)
        self.assertEqual(
            {tuple(p["pair"]): p["classification"] for p in forward["pairs"]},
            {tuple(p["pair"]): p["classification"] for p in backward["pairs"]},
        )

        # Also exercise CLI in forward and reversed argument orders with stdin piping.
        novel_json = json.dumps(self.novel)
        cli_fwd = self.run_cli(["-", str(PLANNED_PATH)], DECL_PATH, stdin_data=novel_json)
        cli_rev = self.run_cli([str(PLANNED_PATH), "-"], DECL_PATH, stdin_data=novel_json)
        self.assertEqual(cli_fwd.returncode, 1, cli_fwd.stderr)
        self.assertEqual(cli_rev.returncode, 1, cli_rev.stderr)
        self.assertEqual(cli_fwd.stderr, "")
        self.assertEqual(cli_rev.stderr, "")
        self.assertEqual(cli_fwd.stdout, cli_rev.stdout)
        self.assertEqual(json.loads(cli_fwd.stdout), forward)

    def test_missing_each_condition_individually_and_missing_declaration(self):
        # Drop Beacon so the baseline pair is complete and equivalent.
        planned = deepcopy(self.planned)
        planned["candidates"] = [
            c for c in planned["candidates"] if c["request"]["id"] == NORTHSTAR_ID
        ]
        baseline = overlap.compare([self.novel, planned], self.declarations)
        self.assertEqual(baseline["status"], "complete")
        self.assertEqual(
            pair_map(baseline)[pair_key(RETRY_ID, NORTHSTAR_ID)]["classification"],
            "equivalent",
        )

        # Removing or nulling each of the four conditions yields insufficient_information.
        for field in overlap.CONDITIONS:
            for mode in ("null", "omitted"):
                with self.subTest(field=field, mode=mode):
                    decl = deepcopy(self.declarations)
                    if mode == "null":
                        decl[NORTHSTAR_ID][field] = None
                    else:
                        del decl[NORTHSTAR_ID][field]
                    report = overlap.compare([self.novel, planned], decl)
                    self.assertEqual(report["status"], "incomplete")
                    pair = pair_map(report)[pair_key(RETRY_ID, NORTHSTAR_ID)]
                    self.assertEqual(pair["classification"], "insufficient_information")
                    self.assertEqual(pair["citations"]["missing_dimensions"], [field])
                    self.assertEqual(
                        pair["dimensions"][field]["missing_in"], [NORTHSTAR_ID]
                    )

        # Missing entire declaration for a visible question yields insufficient_information.
        decl_missing = deepcopy(self.declarations)
        del decl_missing[NORTHSTAR_ID]
        report = overlap.compare([self.novel, planned], decl_missing)
        self.assertEqual(report["status"], "incomplete")
        pair = pair_map(report)[pair_key(RETRY_ID, NORTHSTAR_ID)]
        self.assertEqual(pair["classification"], "insufficient_information")
        self.assertEqual(
            pair["citations"]["missing_dimensions"], list(overlap.CONDITIONS)
        )
        owners = {o["request_id"]: o for o in pair["retained_ownership"]}
        self.assertIsNone(owners[NORTHSTAR_ID]["project"])
        self.assertIsNone(owners[NORTHSTAR_ID]["budget_owner"])
        self.assertEqual(
            owners[NORTHSTAR_ID]["request_decision_refs"],
            ["org/decisions/northstar-writes.md#^100000000001"],
        )

    def test_complete_negative_result_returns_exit_zero(self):
        # Keep only Harbor (different population) + novel retry/rename -> all distinct, exit 0.
        planned = deepcopy(self.planned)
        planned["candidates"] = [
            c for c in planned["candidates"] if c["request"]["id"] == HARBOR_ID
        ]
        with tempfile.TemporaryDirectory() as home:
            p_path = Path(home) / "harbor.json"
            n_path = Path(home) / "novel.json"
            p_path.write_text(json.dumps(planned), encoding="utf-8")
            n_path.write_text(json.dumps(self.novel), encoding="utf-8")
            res = subprocess.run(
                [
                    sys.executable,
                    "-IB",
                    str(HERE / "overlap.py"),
                    "--declarations",
                    str(DECL_PATH),
                    str(n_path),
                    str(p_path),
                ],
                capture_output=True,
                text=True,
                cwd=home,
                env={"HOME": home, "PATH": os.environ["PATH"]},
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertEqual(sorted(os.listdir(home)), ["harbor.json", "novel.json"])
            report = json.loads(res.stdout)
            self.assertEqual(report["status"], "complete")
            self.assertEqual(report["counts"]["equivalent"], 0)
            self.assertEqual(report["counts"]["shared_measurement_only"], 0)
            self.assertEqual(report["counts"]["insufficient_information"], 0)
            self.assertEqual(report["counts"]["distinct"], 3)

    def test_hidden_project_is_indistinguishable_from_absence(self):
        # Withhold Loft from the exploration snapshot so rename disappears and
        # retry gets a new cohort request ID.
        snap = sample_snapshot()
        snap["policy"]["projects"].remove("Loft")
        snap["readable_refs"] = [r for r in snap["readable_refs"] if r not in ("c1", "c2")]
        narrow_novel = explore.propose(snap)
        narrow_retry_id = narrow_novel["candidates"][0]["request"]["id"]
        self.assertNotEqual(narrow_retry_id, RETRY_ID)

        planned = deepcopy(self.planned)
        planned["candidates"] = [
            c for c in planned["candidates"] if c["request"]["id"] == NORTHSTAR_ID
        ]

        clean_decl = {
            narrow_retry_id: deepcopy(self.declarations[RETRY_ID]),
            NORTHSTAR_ID: deepcopy(self.declarations[NORTHSTAR_ID]),
        }
        with_hidden_decl = deepcopy(clean_decl)
        with_hidden_decl["hidden-vault-project-99"] = {
            "project": "SecretVault",
            "project_decision": "decision:secret-merger",
            "budget_owner": "budget:secret-ops",
            "intervention": {"action": "secret"},
            "population": {"cohort": "secret"},
            "observable_outcome": {"metric": "secret"},
            "decision_threshold": {"value": 1},
        }
        # Even malformed/stale entries for hidden or old-cohort IDs are never read.
        with_hidden_decl[RENAME_ID] = {"invalid": "ignored"}
        with_hidden_decl[RETRY_ID] = deepcopy(self.declarations[RETRY_ID])

        clean_report = overlap.compare([narrow_novel, planned], clean_decl)
        hidden_report = overlap.compare([narrow_novel, planned], with_hidden_decl)
        self.assertEqual(clean_report, hidden_report)
        serialized = json.dumps(hidden_report)
        self.assertNotIn("SecretVault", serialized)
        self.assertNotIn("hidden-vault-project-99", serialized)
        self.assertNotIn(RENAME_ID, serialized)
        self.assertNotIn(RETRY_ID, serialized)

    def test_incomplete_upstream_export_suppresses_comparisons_in_any_order(self):
        incomplete = {"coverage": "incomplete", "candidates": [], "prior": []}
        # Also verify an export whose coverage was flipped to incomplete after candidates existed.
        flipped = deepcopy(self.novel)
        flipped["coverage"] = "incomplete"

        for bad in (incomplete, flipped):
            fwd = overlap.compare([bad, self.planned], self.declarations)
            rev = overlap.compare([self.planned, bad], self.declarations)
            self.assertEqual(fwd, rev)
            self.assertEqual(fwd["status"], "incomplete")
            self.assertEqual(fwd["reason"], "incomplete proposal coverage")
            self.assertNotIn("pairs", fwd)
            self.assertNotIn("Northstar", json.dumps(fwd))

    def test_collect_review_candidates_and_empty_or_single_exports(self):
        collect_shaped = {
            "coverage": "complete",
            "candidates": [
                {
                    "review": {
                        "test_id": "retry_after_ack_loss",
                        "request_id": RETRY_ID,
                        "closed_ref": "org/exploration/history.md#^aaaaaaaaaaaa",
                        "evidence_refs": ["org/exploration/Quill.md#^bbbbbbbbbbbb"],
                    },
                    "novelty_reason": "Review applicability after a change in retry_policy.",
                    "estimated_resources": {"minutes": 6},
                    "stop_condition": "Stop at review. A different procedure needs separate approval.",
                }
            ],
            "prior": [
                {
                    "test_id": "retry_after_ack_loss",
                    "request_id": RETRY_ID,
                    "evidence_refs": ["a1", "b1", "c1"],
                    "outcome": "refuted",
                    "recovery": {
                        "request_ref": "org/exploration/history.md#^111111111111",
                        "closed_ref": "org/exploration/history.md#^aaaaaaaaaaaa",
                        "result_ref": "0" * 32,
                        "counts": [1, 1, 1],
                    },
                }
            ],
        }
        report = overlap.compare([collect_shaped], self.declarations)
        self.assertEqual(report["status"], "complete")
        self.assertEqual(report["counts"]["questions"], 0)
        self.assertEqual(report["counts"]["pairs"], 0)
        self.assertEqual(len(report["skipped_reviews"]), 1)
        self.assertEqual(report["skipped_reviews"][0]["request_id"], RETRY_ID)

        # Mixed collect.py export: a historical review with surrounding whitespace
        # in request_id and >256-char premise/closure refs (all accepted by
        # explore.history / collect.retry_reviews) must not invalidate comparison
        # of executable candidates in the same export.
        long_vault = "team/" + ("v" * 240)
        long_closed_ref = f"{long_vault}/exploration/history.md#^aaaaaaaaaaaa"
        long_premise_ref = f"{long_vault}/exploration/" + ("p" * 64) + ".md#^bbbbbbbbbbbb"
        self.assertGreater(len(long_closed_ref), 256)
        self.assertGreater(len(long_premise_ref), 256)
        mixed_collect = deepcopy(collect_shaped)
        mixed_collect["candidates"][0]["review"]["request_id"] = " retry-1 "
        mixed_collect["candidates"][0]["review"]["closed_ref"] = long_closed_ref
        mixed_collect["candidates"][0]["review"]["evidence_refs"] = [long_premise_ref]
        rename_cand = next(
            c for c in self.novel["candidates"] if c["request"]["id"] == RENAME_ID
        )
        mixed_collect["candidates"].append(deepcopy(rename_cand))
        planned_one = deepcopy(self.planned)
        planned_one["candidates"] = [
            c for c in planned_one["candidates"] if c["request"]["id"] == NORTHSTAR_ID
        ]
        mixed_report = overlap.compare(
            [mixed_collect, planned_one], self.declarations
        )
        self.assertEqual(mixed_report["status"], "complete")
        self.assertEqual(len(mixed_report["skipped_reviews"]), 1)
        self.assertEqual(mixed_report["skipped_reviews"][0]["request_id"], " retry-1 ")
        self.assertEqual(mixed_report["skipped_reviews"][0]["closed_ref"], long_closed_ref)
        self.assertEqual(
            pair_map(mixed_report)[pair_key(RENAME_ID, NORTHSTAR_ID)]["classification"],
            "distinct",
        )

        # Single question with complete declaration -> complete (0 pairs)
        one_complete = deepcopy(self.planned)
        one_complete["candidates"] = [one_complete["candidates"][0]]
        self.assertEqual(
            overlap.compare([one_complete], self.declarations)["status"], "complete"
        )

        # Single question with missing condition -> incomplete (0 pairs)
        one_incomplete = deepcopy(self.planned)
        one_incomplete["candidates"] = [one_incomplete["candidates"][3]]
        self.assertEqual(
            overlap.compare([one_incomplete], self.declarations)["status"], "incomplete"
        )

        # Skipped premise reviews are bounded at MAX_QUESTIONS (32 passes, 33 fails).
        def review_export(count_reviews):
            return {
                "coverage": "complete",
                "candidates": [
                    {
                        "review": {
                            "test_id": "retry_after_ack_loss",
                            "request_id": f"rev-{i}",
                            "closed_ref": f"org/exploration/history.md#^{i:012x}",
                            "evidence_refs": [f"org/exploration/Quill.md#^{i:012x}"],
                        },
                        "novelty_reason": "Review applicability after a change.",
                        "estimated_resources": {"minutes": 6},
                        "stop_condition": "Stop at review.",
                    }
                    for i in range(count_reviews)
                ],
                "prior": [],
            }

        at_limit = overlap.compare([review_export(overlap.MAX_QUESTIONS)], {})
        self.assertEqual(at_limit["status"], "complete")
        self.assertEqual(len(at_limit["skipped_reviews"]), overlap.MAX_QUESTIONS)
        with self.assertRaises(ValueError):
            overlap.compare([review_export(overlap.MAX_QUESTIONS + 1)], {})

    def test_type_strict_comparison_and_extra_qualifier_mismatch(self):
        planned = deepcopy(self.planned)
        planned["candidates"] = [
            c for c in planned["candidates"] if c["request"]["id"] == NORTHSTAR_ID
        ]
        # 1 vs True in decision_threshold must NOT match.
        decl = deepcopy(self.declarations)
        decl[RETRY_ID]["decision_threshold"]["value"] = 1
        decl[NORTHSTAR_ID]["decision_threshold"]["value"] = True
        pair = pair_map(overlap.compare([self.novel, planned], decl))[
            pair_key(RETRY_ID, NORTHSTAR_ID)
        ]
        self.assertEqual(pair["classification"], "shared_measurement_only")
        self.assertEqual(
            pair["dimensions"]["decision_threshold"]["status"], "mismatch"
        )

        # Extra qualifier in one population map must NOT silently match.
        decl2 = deepcopy(self.declarations)
        decl2[NORTHSTAR_ID]["population"]["region"] = "eu-west"
        pair2 = pair_map(overlap.compare([self.novel, planned], decl2))[
            pair_key(RETRY_ID, NORTHSTAR_ID)
        ]
        self.assertEqual(pair2["classification"], "distinct")
        self.assertEqual(
            pair2["dimensions"]["population"]["differences"],
            [{
                "field": "region",
                "present_in": [NORTHSTAR_ID],
                "values": {RETRY_ID: None, NORTHSTAR_ID: "eu-west"},
            }],
        )

        # Same intervention and population with different observable_outcome -> distinct.
        decl3 = deepcopy(self.declarations)
        decl3[NORTHSTAR_ID]["observable_outcome"]["metric"] = "memory_rss_bytes"
        pair3 = pair_map(overlap.compare([self.novel, planned], decl3))[
            pair_key(RETRY_ID, NORTHSTAR_ID)
        ]
        self.assertEqual(pair3["classification"], "distinct")
        self.assertEqual(
            pair3["citations"]["mismatched_dimensions"], ["observable_outcome"]
        )

        # Intervention-only mismatch (population, outcome, threshold all match) -> distinct.
        decl4 = deepcopy(self.declarations)
        decl4[NORTHSTAR_ID]["intervention"]["action"] = "retry_twice"
        pair4 = pair_map(overlap.compare([self.novel, planned], decl4))[
            pair_key(RETRY_ID, NORTHSTAR_ID)
        ]
        self.assertEqual(pair4["classification"], "distinct")
        self.assertEqual(
            pair4["citations"]["mismatched_dimensions"], ["intervention"]
        )

    def test_accepts_long_explore_novelty_reason_and_padded_evidence_refs(self):
        # Producer explore.py allows 256-char refs with surrounding whitespace and
        # concatenates citations into a novelty_reason exceeding 1,024 characters.
        refs = [f" ref-{i}-" + ("x" * 190) + " " for i in range(6)]
        snap = {
            "complete": True,
            "readable_refs": refs,
            "policy": {
                "projects": ["Quill", "Atlas"],
                "topics": ["writes"],
                "limit": 3,
                "per_topic": 1,
                "minutes": 10,
            },
            "records": [
                {
                    "ref": ref,
                    "project": "Quill" if i % 2 == 0 else "Atlas",
                    "seq": i + 1,
                    "trigger": "retry_after_ack_loss",
                    "symptom": "duplicate_save",
                }
                for i, ref in enumerate(refs)
            ],
            "history": [],
        }
        generated = explore.propose(snap)
        self.assertEqual(generated["coverage"], "complete")
        candidate = generated["candidates"][0]
        self.assertGreater(len(candidate["novelty_reason"]), 1024)
        gen_id = candidate["request"]["id"]

        planned = deepcopy(self.planned)
        planned["candidates"] = [
            c for c in planned["candidates"] if c["request"]["id"] == NORTHSTAR_ID
        ]
        decl = {
            gen_id: deepcopy(self.declarations[RETRY_ID]),
            NORTHSTAR_ID: deepcopy(self.declarations[NORTHSTAR_ID]),
        }
        report = overlap.compare([generated, planned], decl)
        self.assertEqual(report["status"], "complete")
        self.assertEqual(
            pair_map(report)[pair_key(gen_id, NORTHSTAR_ID)]["classification"],
            "equivalent",
        )

    def test_rejects_malformed_tampered_and_oversized_inputs(self):
        # Oversized stream
        self.assertEqual(
            overlap.read(BytesIO(b"{}" + b" " * (overlap.MAX_BYTES - 2))), {}
        )
        with self.assertRaises(ValueError):
            overlap.read(BytesIO(b"{}" + b" " * (overlap.MAX_BYTES - 1)))

        # Duplicate request ID across exports
        with self.assertRaises(ValueError):
            overlap.compare([self.novel, deepcopy(self.novel)], self.declarations)

        # Tampered explore- digest
        tampered = deepcopy(self.novel)
        tampered["candidates"][0]["request"]["evidence_refs"].append("extra")
        with self.assertRaises(ValueError):
            overlap.compare([tampered], self.declarations)

        # Unknown key in declaration (e.g. attempting to pass authorization or typo)
        for bad_patch in (
            {"authorization": "lab-A"},
            {"populations": {"cohort": "desktop-sync-v1"}},
            {"stage": "approved"},
            {"intervention": {}},
            {"population": {"cohort": " padded "}},
            {"population": {"cohort": "x" * 257}},
            {"decision_threshold": {"value": 2.5}},
            {"decision_threshold": {"value": ["a"]}},
            {"budget_owner": "   "},
        ):
            with self.subTest(bad_patch=bad_patch):
                decl = deepcopy(self.declarations)
                decl[RETRY_ID].update(bad_patch)
                with self.assertRaises(ValueError):
                    overlap.compare([self.novel], decl)

        # Missing required ownership field inside a present declaration
        for owner_field in overlap.OWNERSHIP_FIELDS:
            with self.subTest(missing_owner=owner_field):
                decl = deepcopy(self.declarations)
                del decl[RETRY_ID][owner_field]
                with self.assertRaises(ValueError):
                    overlap.compare([self.novel], decl)

        # CLI rejects duplicate JSON keys and double stdin without echoing input
        with tempfile.TemporaryDirectory() as home:
            dup_decl = Path(home) / "dup.json"
            dup_decl.write_text('{"secret_key": {}, "secret_key": {}}', encoding="utf-8")
            res = subprocess.run(
                [
                    sys.executable,
                    "-IB",
                    str(HERE / "overlap.py"),
                    "--declarations",
                    str(dup_decl),
                ],
                input=json.dumps(self.novel),
                capture_output=True,
                text=True,
                cwd=home,
                env={"HOME": home, "PATH": os.environ["PATH"]},
            )
            self.assertEqual(res.returncode, 2)
            self.assertEqual(res.stdout, "")
            self.assertNotIn("secret_key", res.stderr)

            double_stdin = self.run_cli(["-", "-"], DECL_PATH, stdin_data=json.dumps(self.novel))
            self.assertEqual(double_stdin.returncode, 2)
            self.assertEqual(double_stdin.stdout, "")

            # Nonstandard JSON numeric constants (NaN, Infinity, -Infinity) must exit 2
            # even inside otherwise ignored fields like estimated_resources.
            base_planned = deepcopy(self.planned)
            base_planned["candidates"] = [base_planned["candidates"][0]]
            for constant in ("NaN", "Infinity", "-Infinity"):
                with self.subTest(constant=constant):
                    bad_json = json.dumps(base_planned).replace(
                        '"minutes": 6', f'"minutes": {constant}'
                    )
                    bad_path = Path(home) / f"bad-{constant}.json"
                    bad_path.write_text(bad_json, encoding="utf-8")
                    res_const = self.run_cli([str(bad_path)], DECL_PATH)
                    self.assertEqual(res_const.returncode, 2)
                    self.assertEqual(res_const.stdout, "")

            # CLI argument errors must not echo flag-like project names on stderr.
            bad_arg = self.run_cli(["--SecretVault.json"], DECL_PATH)
            self.assertEqual(bad_arg.returncode, 2)
            self.assertEqual(bad_arg.stdout, "")
            self.assertNotIn("SecretVault", bad_arg.stderr)


if __name__ == "__main__":
    unittest.main()
