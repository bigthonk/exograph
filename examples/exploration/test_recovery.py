"""Recover a synthetic handoff after losing the writer's entire home."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import collect
import explore
from test_collect import BINARY, INCOMPLETE, Vault
from test_explore import sample


@unittest.skipUnless("EXOGRAPH" in os.environ or shutil.which(str(BINARY)),
                     "build the portable binary or set EXOGRAPH")
class Recovery(unittest.TestCase):
    def setUp(self):
        self.policy = sample()["policy"]
        self.projects = self.policy["projects"]
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.reader = Vault(Path(home.name), self.projects)

    def transfer(self, *, counts=(1, 2, 2), error=None, outcome="supported",
                 close=True, paraphrase=False, full_sample=False, pin=False):
        # The public handoff uses short evidence aliases and an opaque result ID.
        # Retain its request ID when resolving aliases to the shared findings.
        with tempfile.TemporaryDirectory() as first:
            writer = Vault(Path(first), self.projects)
            snapshot = sample()
            request = explore.propose(snapshot)["candidates"][0]["request"]
            self.originals = [writer.add(row["project"], "finding",
                                         "{seq} {trigger} {symptom}".format(**row))
                              for row in snapshot["records"][:3]]
            if full_sample:
                writer.repeat("Atlas", self.originals[0])
                for row in snapshot["records"][4:]:
                    writer.add(row["project"], "finding", "{seq} {trigger} {symptom}".format(**row))
            request["evidence_refs"] = self.originals.copy()
            if paraphrase:
                request.update(id="another-name", question="Did retrying store a second copy?")
                request["evidence_refs"][0] = writer.repeat("Atlas", self.originals[0])
            attempt = dict(id="a" * 32, ref="b" * 32, error=error, counts=counts)
            result = dict(version=1, request_id=request["id"], attempt_id=attempt["id"],
                          result_refs=[attempt["ref"]], outcome=outcome,
                          limitations=["Synthetic local note and discarded reply only."])
            if outcome == "failed":
                result["limitations"].append(error)
            elif outcome == "inconclusive":
                result["limitations"].append("Missing or inconsistent counts.")
            state = Path(first) / "trial.json"
            state.write_text(json.dumps(dict(attempt=attempt, result=result)))
            saved = json.loads(state.read_text())
            self.request_ref = writer.add("history", "request", request)
            self.receipt_ref = writer.add("Atlas", "receipt", dict(
                request_ref=self.request_ref, attempt=saved["attempt"]))
            if close:
                closed = 11 if full_sample and pin else 9
                self.closed_ref = writer.add("history", "closed", dict(
                    closed_seq=closed, result=saved["result"], receipt_ref=self.receipt_ref))
                if pin:
                    seq = 9 if full_sample else 4
                    self.policy_ref = writer.add("Quill", "premise", f"{seq} retry_policy refresh_once")
                    self.point_ref = writer.add("Atlas", "premise",
                                                f"{seq + 1} measurement_point after_rebuild")
                    writer.add("history", "premises", dict(
                        closed_ref=self.closed_ref, retry_policy=self.policy_ref,
                        measurement_point=self.point_ref))
            shutil.copytree(writer.directory, self.reader.directory, dirs_exist_ok=True)
        self.assertFalse(state.exists())
        self.assertFalse(list(self.reader.root.rglob("trial.json")))
        self.assertFalse((self.reader.root / "index").exists())
        return result

    def recover(self):
        self.reader.sync()
        return self.reader.cli(self.projects, "--allow-cross-project", actor="person:bob")

    def replace(self, ref, data):
        return self.reader.add("Loft", "supersedes", f"{data} [[{ref.removeprefix('org/')}]]",
                               day="2026-03-21")

    def test_review_only_a_changed_premise_after_transfer(self):
        self.transfer(pin=True)
        original = self.recover()
        self.assertEqual(original["coverage"], "complete")
        self.assertEqual(original["candidates"], [])
        prior, = original["prior"]
        conditions = prior["recovery"]["conditions"]
        self.assertEqual([c["status"] for c in conditions.values()], ["holds", "holds"])
        with (self.reader.directory / "Quill.md").open("a") as note:
            note.write("\n")
        self.assertEqual(self.recover(), original)
        self.reader.repeat("Atlas", self.policy_ref)
        self.reader.add("Atlas", "finding", "10 double_click duplicate_save")
        self.reader.add("Atlas", "finding", "11 retry_after_ack_loss duplicate_save")
        self.assertEqual(self.recover(), original)
        copy = self.replace(self.policy_ref, "12 retry_policy refresh_once")
        same = self.recover()
        self.assertEqual(same["coverage"], "complete")
        self.assertEqual(same["candidates"], [])
        current = self.replace(copy, "13 retry_policy check_first")
        changed = self.recover()
        self.assertEqual(changed["coverage"], "complete")
        proposal, = changed["candidates"]
        self.assertNotIn("request", proposal)
        self.assertEqual(proposal["review"]["closed_ref"], self.closed_ref)
        self.assertEqual(proposal["review"]["evidence_refs"], [current])
        updated, = changed["prior"]
        observed = updated["recovery"]["conditions"]
        self.assertEqual(observed["retry_policy"], dict(
            original_ref=self.policy_ref, original="refresh_once", current_ref=current,
            current="check_first", status="changed"))
        self.assertEqual(observed["measurement_point"], conditions["measurement_point"])
        self.assertEqual(updated, dict(prior, recovery=dict(prior["recovery"], conditions=observed)))
        shutil.rmtree(self.reader.root / "index")
        self.assertEqual(self.recover(), changed)
        self.replace(current, "14 retry_policy refresh_once")
        reverted = self.recover()
        self.assertEqual(reverted["coverage"], "complete")
        self.assertEqual(reverted["candidates"], [])

    def test_revocation_withholds_review_even_when_policy_changed(self):
        self.transfer(pin=True)
        self.replace(self.policy_ref, "10 retry_policy check_first")
        self.replace(self.point_ref, "11 measurement_point revoked")
        report = self.recover()
        self.assertEqual(report["coverage"], "incomplete")
        self.assertEqual(report["candidates"], [])
        prior, = report["prior"]
        self.assertEqual(prior["outcome"], "supported")
        checks = prior["recovery"]["conditions"]
        self.assertEqual(checks["measurement_point"]["status"], "unverified")
        self.assertEqual(checks["retry_policy"]["status"], "changed")

    def test_unavailable_premise_does_not_disclose_a_reference(self):
        self.transfer(pin=True)
        self.replace(self.policy_ref, "10 retry_policy check_first")
        path = self.reader.directory / "Atlas.md"
        lines = path.read_text().splitlines(keepends=True)
        private = self.reader.root / "vaults/person/alex/exploration/Atlas.md"
        private.parent.mkdir(parents=True)
        private.write_text("# Atlas\n\n" + lines[-1])
        path.write_text("".join(lines[:-1]))
        report = self.recover()
        self.assertEqual(report["coverage"], "incomplete")
        self.assertEqual(report["candidates"], [])
        prior, = report["prior"]
        self.assertEqual(prior["recovery"]["conditions"]["measurement_point"],
                         {"status": "unverified"})
        self.assertNotIn(self.point_ref, json.dumps(report))

    def test_no_review_from_fork_or_unrelated_replacement(self):
        self.transfer(pin=True)
        path = self.reader.directory / "Loft.md"
        original = path.read_text()
        self.replace(self.policy_ref, "10 retry_policy check_first")
        self.replace(self.policy_ref, "11 retry_policy refresh_once")
        self.assertEqual(self.recover(), INCOMPLETE)
        path.write_text(original)
        self.replace(self.originals[0], "10 retry_policy check_first")
        self.assertEqual(self.recover(), INCOMPLETE)

    def test_unverified_pin_blocks_proposals_even_outside_selected_topics(self):
        self.transfer(pin=True, full_sample=True)
        self.assertEqual(self.policy_ref, "org/exploration/Quill.md#^13ba7e8c882d")

        def search_only():
            self.reader.sync()
            return collect.collect(self.reader.call, "org", ["person:alex"],
                                   dict(self.policy, topics=["search"]), allow_cross_project=True)

        before = search_only()
        self.assertEqual(before["prior"], [])
        self.assertEqual([c["request"]["test_id"] for c in before["candidates"]], ["rename"])
        self.replace(self.point_ref, "12 measurement_point revoked")
        self.assertEqual(search_only(), INCOMPLETE)

    def test_only_current_scoped_replacements_after_closure(self):
        self.transfer(pin=True)
        path = self.reader.directory / "Loft.md"
        unchanged = path.read_text()
        for invalid in ("9 retry_policy check_first", "10 measurement_point before_rebuild",
                        "10 retry_policy unknown"):
            with self.subTest(invalid=invalid):
                self.replace(self.policy_ref, invalid)
                self.assertEqual(self.recover(), INCOMPLETE)
                path.write_text(unchanged)
        self.reader.add("Other", "supersedes",
                        f"10 retry_policy check_first [[{self.policy_ref[4:]}]]")
        self.assertEqual(self.recover(), INCOMPLETE)

    def test_budget_pending_request_and_later_closure(self):
        self.transfer(pin=True)
        current = self.replace(self.point_ref, "10 measurement_point before_rebuild")
        candidate, = self.recover()["candidates"]
        self.assertEqual(candidate["review"]["evidence_refs"], [current])
        for args in [("--minutes", "5"), ("--limit", "0"), ("--per-topic", "0")]:
            report = self.reader.cli(self.projects, "--allow-cross-project", *args)
            self.assertEqual(report["coverage"], "complete")
            self.assertEqual(report["candidates"], [])
        request = explore.propose(sample())["candidates"][0]["request"]
        request.update(id="later", evidence_refs=self.originals)
        self.reader.add("history", "request", request)
        pending = self.recover()
        self.assertEqual(pending["coverage"], "complete")
        self.assertEqual(pending["candidates"], [])
        ref = self.reader.add("Atlas", "context", "One copy before rebuild")
        result = dict(version=1, request_id="later", attempt_id="second", outcome="refuted",
                      result_refs=[ref], limitations=["Before rebuild only"])
        self.reader.add("history", "closed", dict(closed_seq=11, result=result))
        later = self.recover()
        self.assertEqual(later["coverage"], "complete")
        self.assertEqual(later["candidates"], [])

    def test_pins_must_identify_one_recovered_closure(self):
        self.transfer(pin=True)
        history = self.reader.directory / "history.md"
        original = history.read_text()
        history.write_text(original.replace(self.closed_ref, self.receipt_ref))
        self.assertEqual(self.recover(), INCOMPLETE)
        history.write_text(original + original.splitlines(keepends=True)[-1])
        self.assertEqual(self.recover(), INCOMPLETE)

    def test_replacement_must_match_both_tool_views(self):
        self.transfer(pin=True)
        self.replace(self.policy_ref, "10 retry_policy check_first")
        self.reader.sync()

        def collect_with(change):
            def call(tool, args):
                reply = self.reader.call(tool, args)
                if tool == change and args.get("path", args.get("note")) == "exploration/Quill.md":
                    if tool == "links":
                        reply["edges"][0]["name"] = "endorses"
                    elif tool == "read":
                        reply["superseded"].clear()
                    else:
                        hit, = [hit for hit in reply["hits"] if hit.get("superseded_by")]
                        hit["superseded_by"][0]["checksum"] = "other"
                return reply

            return collect.collect(call, "org", ["person:alex"], self.policy,
                                   allow_cross_project=True)

        self.assertEqual(len(collect_with(None)["candidates"]), 1)
        for tool in ("links", "read", "search"):
            with self.subTest(tool=tool):
                self.assertEqual(collect_with(tool), INCOMPLETE)

    def test_only_scoped_reads_after_losing_state(self):
        result = self.transfer()
        report = self.recover()
        self.assertEqual(report["coverage"], "complete")
        self.assertEqual(report["candidates"], [])
        self.assertEqual(report["prior"], [dict(
            test_id="retry_after_ack_loss", request_id=result["request_id"],
            evidence_refs=sorted(self.originals), outcome="supported", closed_seq=9,
            attempt_id=result["attempt_id"], limitations=result["limitations"],
            result_refs=[self.receipt_ref], recovery=dict(
                request_ref=self.request_ref, closed_ref=self.closed_ref,
                result_ref=result["result_refs"][0], counts=[1, 2, 2]))])

        # Replay just the tool replies with process and network access forbidden.
        calls = []

        def record(tool, params):
            calls.append((tool, params, self.reader.call(tool, params)))
            return calls[-1][2]

        def read(call):
            return collect.collect(call, "org", ["person:alex"], self.policy,
                                   allow_cross_project=True)

        # Alex and Bob independently see the same public org lines.
        self.assertEqual(read(record), report)
        self.assertEqual(len(calls), 26)

        def replay(tool, params):
            name, args, reply = calls.pop(0)
            self.assertEqual((tool, params), (name, args))
            return reply

        with patch.object(subprocess, "Popen", side_effect=AssertionError), \
                patch("socket.socket", side_effect=AssertionError):
            self.assertEqual(read(replay), report)
            self.assertFalse(calls)

    def test_interruption_exhausts_retry_but_leaves_other_questions(self):
        result = self.transfer(counts=None, error="Attempt interrupted.", outcome="failed",
                               full_sample=True)
        report = self.recover()
        prior, = report["prior"]
        self.assertEqual(prior["outcome"], "failed")
        self.assertIsNone(prior["recovery"]["counts"])
        self.assertEqual(prior["limitations"], result["limitations"])
        self.assertEqual([p["request"]["test_id"] for p in report["candidates"]], ["rename"])

    def test_missing_measurement_is_inconclusive(self):
        self.transfer(counts=[1, 2, None], outcome="inconclusive", full_sample=True)
        report = self.recover()
        prior, = report["prior"]
        self.assertEqual(prior["outcome"], "inconclusive")
        self.assertEqual(prior["recovery"]["counts"], [1, 2, None])
        self.assertEqual([p["request"]["test_id"] for p in report["candidates"]], ["rename"])

    def test_paraphrase_copy_and_material_change(self):
        self.transfer(paraphrase=True, counts=[1, 1, 1], outcome="refuted")
        self.reader.repeat("Loft", self.originals[1])
        report = self.recover()
        self.assertEqual(report["candidates"], [])
        prior, = report["prior"]
        self.assertEqual(prior["request_id"], "another-name")
        self.assertEqual(prior["evidence_refs"], sorted(self.originals))
        fresh = self.reader.add("Quill", "finding", "10 retry_after_ack_loss duplicate_save")
        reopened = self.recover()
        self.assertEqual(reopened["prior"], [prior])
        candidate, = reopened["candidates"]
        self.assertIn(fresh, candidate["novelty_reason"])
        self.assertIn("refuted", candidate["novelty_reason"])
        self.assertEqual(candidate["request"]["evidence_refs"], sorted([*self.originals, fresh]))
        self.assertNotIn("approval", json.dumps(reopened))

    def test_inaccessible_receipt_with_readable_request_and_findings(self):
        self.transfer()
        path = self.reader.directory / "Atlas.md"
        lines = path.read_text().splitlines(keepends=True)
        private = self.reader.root / "vaults/person/alex/exploration/Atlas.md"
        private.parent.mkdir(parents=True)
        private.write_text("# Atlas\n\n" + lines[-1])
        path.write_text("".join(lines[:-1]))
        self.assertEqual(self.recover(), INCOMPLETE)
        history = self.reader.directory / "history.md"
        history.write_text(history.read_text().replace(
            self.receipt_ref, self.receipt_ref.replace("org/", "person/alex/")))
        self.assertEqual(self.recover(), INCOMPLETE)

    def test_manual_and_recovered_closures_cannot_share_an_attempt(self):
        result = self.transfer()
        context = self.reader.add("Quill", "context", "Two copies survived")
        request = explore.propose(sample())["candidates"][0]["request"]
        request.update(id="second", evidence_refs=self.originals)
        self.reader.add("history", "request", request)
        result.update(request_id="second", result_refs=[context])
        self.reader.add("history", "closed", dict(closed_seq=11, result=result))
        self.assertEqual(self.recover(), INCOMPLETE)
        path = self.reader.directory / "history.md"
        lines = path.read_text().splitlines(keepends=True)
        path.write_text("".join(lines[:3] + lines[5:] + lines[3:5]))
        self.assertEqual(self.recover(), INCOMPLETE)
        path.write_text(path.read_text().replace(result["attempt_id"], "manual", 1))
        self.assertEqual(len(self.recover()["prior"]), 2)

    def second_receipt(self, *, attempt_id="c" * 32, output="d" * 32, wrong_request=False):
        result = self.transfer()
        request = explore.propose(sample())["candidates"][0]["request"]
        request.update(id="second", evidence_refs=self.originals)
        request_ref = self.reader.add("history", "request", request)
        attempt = dict(id=attempt_id, ref=output, error=None, counts=[1, 2, 2])
        receipt = self.reader.add("Atlas", "receipt", dict(
            request_ref=self.request_ref if wrong_request else request_ref, attempt=attempt))
        result.update(request_id="second", attempt_id=attempt_id, result_refs=[output])
        self.reader.add("history", "closed", dict(
            closed_seq=11, result=result, receipt_ref=receipt))

    def test_an_attempt_cannot_close_another_request(self):
        self.second_receipt(attempt_id="a" * 32)
        self.assertEqual(self.recover(), INCOMPLETE)

    def test_two_attempts_cannot_share_an_output(self):
        self.second_receipt(output="b" * 32)
        self.assertEqual(self.recover(), INCOMPLETE)

    def test_receipt_must_point_at_its_own_request(self):
        self.second_receipt(wrong_request=True)
        self.assertEqual(self.recover(), INCOMPLETE)

    def test_no_closure_is_not_completion(self):
        self.transfer(close=False)
        self.assertEqual(self.recover(), INCOMPLETE)
        history = self.reader.directory / "history.md"
        history.write_text("".join(history.read_text().splitlines(keepends=True)[:3]))
        self.assertEqual(self.recover(), INCOMPLETE)

    def test_a_claim_of_two_copies_needs_matching_counts(self):
        self.transfer(counts=[1, 1, 1])
        self.assertEqual(self.recover(), INCOMPLETE)

    def test_exact_request_premise_and_result_required(self):
        result = self.transfer()
        history = self.reader.directory / "history.md"
        original = history.read_text()
        for old, replacement in [
                (self.originals[0], self.originals[1]),
                (result["attempt_id"], "c" * 32),
                (result["result_refs"][0], "d" * 32),
                (result["limitations"][0], "Different limit"),
                (self.receipt_ref, self.originals[0])]:
            with self.subTest(old=old):
                history.write_text(original.replace(old, replacement))
                self.assertEqual(self.recover(), INCOMPLETE)
        history.write_text(original)
        path = self.reader.directory / "Quill.md"
        path.write_text(path.read_text().replace("duplicate_save", "single_save"))
        self.assertEqual(self.recover(), INCOMPLETE)

    def test_only_explicit_empty_history_permits_first_proposal(self):
        self.transfer()
        history = self.reader.directory / "history.md"
        heading, _, scope, request, _ = history.read_text().splitlines()
        atlas = self.reader.directory / "Atlas.md"
        atlas.write_text(atlas.read_text().rsplit("- [receipt]", 1)[0])
        history.unlink()
        self.assertEqual(self.recover(), INCOMPLETE)
        empty = f"{heading}\n\n{scope}\n"
        history.write_text(empty + request + "\n")
        pending = self.recover()
        self.assertEqual(pending["prior"][0]["outcome"], "pending")
        self.assertEqual(pending["candidates"], [])
        history.write_text(empty)
        first = self.recover()
        self.assertEqual(first["prior"], [])
        self.assertEqual(first["candidates"][0]["request"]["test_id"], "retry_after_ack_loss")
