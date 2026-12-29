"""Replay the public retry handoff without giving the reader a writer."""

from copy import deepcopy
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import explore
import preflight
from test_collect import BINARY, Vault
from test_explore import HERE, sample


@unittest.skipUnless("EXOGRAPH" in os.environ or shutil.which(str(BINARY)),
                     "build the portable binary or set EXOGRAPH")
class RetryFixture(unittest.TestCase):
    destination = "org"

    def add(self, *args):
        ref = self.vault.add(*args)
        return ref.replace("org/", self.destination + "/", 1)

    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        data = sample()
        self.projects = data["policy"]["projects"]
        self.vault = Vault(Path(home.name), self.projects)
        self.notes = self.vault.directory
        if self.destination != "org":
            private = self.vault.root / "vaults" / self.destination / "exploration"
            private.parent.mkdir(parents=True)
            self.notes.rename(private)
            self.notes = self.vault.directory = private
        self.scope = self.line_ref("history")
        self.request = explore.propose(data)["candidates"][0]["request"]
        self.request["evidence_refs"] = [
            self.add(row["project"], "finding", "{seq} {trigger} {symptom}".format(**row))
            for row in data["records"][:3]]
        self.request_ref = self.add("history", "request", self.request)
        self.reservation = dict(scope_ref=self.scope, request_id=self.request["id"],
                                request_ref=self.request_ref,
                                project="Atlas", attempt_id="a" * 32, result_ref="b" * 32)
        self.reserved = self.reserve()
        self.proposal = self.prepare()

    def line_ref(self, name):
        line = (self.notes / (name + ".md")).read_text().splitlines()[-1]
        return f"{self.destination}/exploration/{name}.md#^{sha256(line[2:].encode()).hexdigest()[:12]}"

    def reserve(self, **changes):
        return self.add("_reservations", "reservation", dict(self.reservation, **changes))

    def prepare(self, project="Atlas", counts=(1, 2, 2), outcome="supported", **changes):
        attempt = dict(id="a" * 32, ref="b" * 32, error=None,
                       counts=None if counts is None else list(counts))
        attempt.update(changes)
        receipt = dict(request_ref=self.request_ref, attempt=attempt)
        # Compute the proposed line in a disposable sender's home.
        with tempfile.TemporaryDirectory() as first:
            ref = Vault(Path(first), self.projects).add(project, "receipt", receipt)
            ref = ref.replace("org/", self.destination + "/", 1)
        result = dict(version=1, request_id=self.request["id"], attempt_id=attempt["id"],
                      result_refs=[attempt["ref"]], outcome=outcome,
                      limitations=["Synthetic local note and discarded reply only."])
        closed = dict(closed_seq=9, result=result, receipt_ref=ref)
        return dict(project=project, scope_ref=self.scope, date="2026-03-20",
                    request=deepcopy(self.request), receipt=receipt, closed=closed)

    def checksums(self):
        return {path: sha256(path.read_bytes()).hexdigest()
                for path in (self.vault.root / "vaults").rglob("*.md")}

    def check(self, status, proposal=None, *, extra=(), raw=None, actor="person:bob"):
        self.vault.sync()
        before = self.checksums()
        cmd = [sys.executable, "-IB", str(HERE / "preflight.py"), "--binary", str(BINARY),
               "--root", str(self.vault.root), "--as", actor, "--vault", self.destination,
               "--request-id", self.request["id"], "--allow-cross-project", *extra]
        for project in self.projects:
            cmd.extend(["--project", project])
        if raw is None:
            raw = json.dumps(self.proposal if proposal is None else proposal)
        run = subprocess.run(cmd, input=raw, text=True, capture_output=True,
                             env=self.vault.env, timeout=60)
        self.assertEqual(self.checksums(), before)
        self.assertEqual(run.stderr, "")
        report = json.loads(run.stdout)
        self.assertEqual(report["status"], status, report)
        self.assertEqual(run.returncode, 0 if status in ("ready", "already recorded") else 1)
        self.assertTrue(report["reason"])
        if status == "insufficient visibility":
            self.assertEqual(report, preflight.UNAVAILABLE)
        else:
            for ref in [self.scope, self.request_ref, self.reserved, *self.request["evidence_refs"]]:
                self.assertIn(ref, report["citations"])
        return report

    def record(self):
        p = self.proposal
        ref = self.add(p["project"], "receipt", p["receipt"])
        self.assertEqual(ref, p["closed"]["receipt_ref"])
        return self.add("history", "closed", p["closed"])


class PrivateRegister(RetryFixture):
    destination = "person/alex"

    def test_only_owner_can_verify_private_receipt(self):
        self.check("insufficient visibility")
        self.check("ready", actor="person:alex")
        line = self.record()
        after = self.check("already recorded", actor="person:alex")
        self.assertIn(line, after["citations"])
        self.assertTrue(all(ref.startswith("person/alex/") for ref in after["citations"]))
        self.check("insufficient visibility")


class Preflight(RetryFixture):
    def test_public_retry_before_and_after_copy_and_rebuild(self):
        guide = (HERE / "PREFLIGHT.md").read_text()
        self.assertIn(f"- [reservation] {json.dumps(self.reservation)} #stated (2026-03-20)", guide)
        before = self.check("ready")
        self.assertNotIn(self.proposal["closed"]["receipt_ref"], before["citations"])
        line = self.record()
        after = self.check("already recorded")
        self.assertIn(line, after["citations"])
        self.assertIn(self.proposal["closed"]["receipt_ref"], after["citations"])
        shutil.rmtree(self.vault.root / "index")
        self.assertEqual(self.check("already recorded"), after)
        view = self.vault.cli(self.projects, "--allow-cross-project", actor="person:bob")
        self.assertEqual(view["coverage"], "complete")
        self.assertEqual(view["prior"][0]["recovery"]["counts"], [1, 2, 2])
        self.assertEqual(view["candidates"], [])
        # Score only the independently recovered trial, never the proposed bytes.
        prior, = view["prior"]
        source = {k: prior[k] for k in ("request_id", "attempt_id", "limitations")}
        source.update({k: prior["recovery"][k] for k in ("result_ref", "counts")})
        action = dict(operation="note_append", retry_policy="refresh checksum then retry once",
                      measurement_point="after index rebuild", revision="synthetic-1")
        trial = dict(current=True, failed=False, source=source, protocol=action)
        reader = HERE.parents[1] / "eval/exploration_handoff/reader.py"
        answer = subprocess.check_output(
            [sys.executable, "-IB", str(reader)], env=self.vault.env, timeout=10,
            input=json.dumps(dict(complete=True, action=action, findings=[trial])), text=True)
        self.assertEqual(json.loads(answer)["recommendation"], "check first")
        self.assertEqual(json.loads(answer)["citation"], source)

    def test_project_is_reserved_even_inside_scope(self):
        quill = self.prepare(project="Quill")
        self.assertIn("project", self.check("conflict", quill)["reason"])
        (self.notes / "_reservations.md").unlink()
        self.reserved = self.reserve(project="Quill")
        self.check("ready", quill)

    def test_stale_reservation_link_and_unrelated_request(self):
        path = self.notes / "_reservations.md"
        path.unlink()
        stale = self.request_ref[:-1] + "1"
        self.reserved = self.reserve(request_ref=stale)
        report = self.check("conflict")
        self.assertIn("request", report["reason"])
        self.assertNotIn(stale, json.dumps(report))
        path.unlink()
        self.reserved = self.reserve(request_id="other")
        self.check("conflict")
        path.unlink()
        self.reserve(request_id="other", request_ref=stale, attempt_id="e" * 32, result_ref="f" * 32)
        self.check("insufficient visibility")

    def test_reuse_with_different_result_or_sequence(self):
        line = self.record()
        for proposal in (self.prepare(counts=[1, 1, 1], outcome="refuted"),
                         self.prepare(ref="c" * 32), self.prepare(id="d" * 32)):
            self.assertIn(line, self.check("conflict", proposal)["citations"])
        self.proposal["closed"]["closed_seq"] = 10
        self.check("conflict")

    def test_hidden_reservation_and_missing_evidence(self):
        private = self.vault.root / "vaults/person/alex/exploration"
        private.mkdir(parents=True)
        path = self.notes / "_reservations.md"
        path.rename(private / path.name)
        report = self.check("insufficient visibility", extra=("--reservation-vault", "person/alex"))
        self.assertNotIn("alex", json.dumps(report))
        self.assertNotIn(self.reserved, json.dumps(report))
        self.assertEqual(self.check("insufficient visibility"), report)
        previous = self.reserved
        self.reserved = previous.replace("org/", "person/alex/")
        self.check("ready", actor="agent:reader",
                   extra=("--for", "person:alex", "--reservation-vault", "person/alex"))
        self.reserved = previous
        (private / path.name).rename(path)
        (self.notes / "Quill.md").unlink()
        self.assertEqual(self.check("insufficient visibility"), report)

    def test_mismatches_never_echo_input(self):
        for key, field, value in [
                ("request", "question", "PRIVATE"),
                ("request", "evidence_refs", ["PRIVATE"]),
                ("request", "version", True),
                ("receipt", "request_ref", "PRIVATE"),
                ("closed", "receipt_ref", "PRIVATE"),
                ("closed", "closed_seq", 2),
                ("result", "request_id", "PRIVATE"),
                ("result", "attempt_id", "PRIVATE"),
                ("result", "result_refs", ["PRIVATE"]),
                ("result", "limitations", ["PRIVATE"]),
                ("result", "outcome", "refuted"),
                ("result", "version", True)]:
            with self.subTest(field=field):
                proposal = deepcopy(self.proposal)
                obj = proposal["closed"]["result"] if key == "result" else proposal[key]
                obj[field] = value
                report = self.check("conflict", proposal)
                self.assertNotIn("PRIVATE", json.dumps(report))
                if field in ("request_id", "attempt_id", "result_refs"):
                    self.assertIn("result identity", report["reason"])
        scope = self.check("conflict", dict(self.proposal, scope_ref="PRIVATE"))
        self.assertNotIn("PRIVATE", json.dumps(scope))
        self.check("conflict", self.prepare(id="d" * 32))
        self.check("conflict", self.prepare(ref="c" * 32))

    def test_same_request_manually_closed(self):
        output = self.add("Quill", "context", "One save")
        result = dict(self.proposal["closed"]["result"], attempt_id="manual", outcome="refuted",
                      result_refs=[output], limitations=["One writer"])
        line = self.add("history", "closed", dict(closed_seq=9, result=result))
        self.assertIn(line, self.check("conflict")["citations"])

    def test_other_manual_closure_and_duplicate_reservation(self):
        self.vault.add("history", "request", dict(self.request, id="another"))
        output = self.vault.add("Quill", "context", "One save")
        result = dict(self.proposal["closed"]["result"], request_id="another", result_refs=[output])
        line = self.vault.add("history", "closed", dict(closed_seq=8, result=result))
        self.assertIn(line, self.check("conflict")["citations"])
        other = self.reserve(result_ref="c" * 32)
        self.assertIn(other, self.check("conflict")["citations"])

    def test_another_recovered_trial_owns_the_result(self):
        req = self.vault.add("history", "request", dict(self.request, id="other"))
        receipt = self.prepare(id="c" * 32)["receipt"]
        ref = self.vault.add("Atlas", "receipt", dict(receipt, request_ref=req))
        result = dict(self.proposal["closed"]["result"], request_id="other", attempt_id="c" * 32)
        line = self.vault.add("history", "closed", dict(closed_seq=8, result=result, receipt_ref=ref))
        self.assertIn(line, self.check("conflict")["citations"])
        (self.notes / "_reservations.md").unlink()
        self.reserved = self.reserve(result_ref="d" * 32)
        self.check("ready", self.prepare(ref="d" * 32))

    def test_failed_and_inconclusive_trials_do_not_refute(self):
        for outcome, counts, error, limitation in [
                ("failed", None, "Interrupted", "Interrupted"),
                ("inconclusive", [1, 2, None], None, "Missing or inconsistent counts.")]:
            proposal = self.prepare(outcome=outcome, error=error, counts=counts)
            result = proposal["closed"]["result"]
            result["limitations"].append(limitation)
            self.check("ready", proposal)
            result["outcome"] = "refuted"
            self.check("conflict", proposal)

    def test_failed_trial_replay(self):
        self.proposal = self.prepare(outcome="failed", counts=None, error="Interrupted")
        self.proposal["closed"]["result"]["limitations"].append("Interrupted")
        self.check("ready")
        line = self.record()
        self.assertIn(line, self.check("already recorded")["citations"])

    def test_inconclusive_replay_at_capacity(self):
        self.proposal = self.prepare(outcome="inconclusive", counts=[1, 2, None])
        self.proposal["closed"]["result"]["limitations"].append("Missing or inconsistent counts.")
        line = self.record()
        for i in range(97):
            self.add("Atlas", "context", f"Item {i}")
            self.add("history", "request", dict(self.request, id=f"other-{i}"))
        self.assertIn(line, self.check("already recorded")["citations"])

    def test_missing_request_disputed_reservation_and_duplicate_keys(self):
        self.check("conflict", raw='{"project":"Atlas","project":"Quill"}')
        self.check("conflict", raw=json.dumps(self.proposal).ljust(65537))
        self.vault.add("review", "contradiction",
                       f"Disputed [[{self.reserved.removeprefix('org/')}]]")
        self.check("insufficient visibility")
        (self.notes / "review.md").unlink()
        path = self.notes / "history.md"
        path.write_text("\n".join(path.read_text().splitlines()[:-1]) + "\n")
        self.check("insufficient visibility")

    def test_unavailable_binary_has_safe_diagnostic(self):
        missing = str(self.vault.root / "missing")
        for binary, message in [(missing, "Cannot start Exograph. Check --binary."),
                                ("false", "Exograph call failed. Check the root and caller.")]:
            cmd = [sys.executable, "-IB", str(HERE / "preflight.py"), "--binary", binary,
                   "--root", str(self.vault.root), "--as", "person:bob",
                   "--vault", "org", "--request-id", self.request["id"], "--project", "Atlas"]
            run = subprocess.run(cmd, input=json.dumps(self.proposal), env=self.vault.env,
                                 text=True, capture_output=True, timeout=10)
            self.assertEqual(run.returncode, 1)
            self.assertEqual(json.loads(run.stdout), preflight.UNAVAILABLE)
            self.assertEqual(run.stderr, message + "\n")

    def test_read_error_or_timeout_gives_no_verdict(self):
        argv = ["preflight", "--root", str(self.vault.root), "--as", "person:bob",
                "--vault", "org", "--request-id", self.request["id"], "--project", "Atlas"]
        for broken in (True, False):
            with patch.object(sys, "argv", argv), patch.object(sys, "stdin") as source, \
                    patch.object(sys, "stdout", StringIO()) as out, \
                    patch.object(sys, "stderr", StringIO()) as err, patch.object(subprocess, "run") as call:
                if broken:
                    source.buffer.read.side_effect = OSError("PRIVATE")
                else:
                    source.buffer.read.return_value = json.dumps(self.proposal).encode()
                call.side_effect = subprocess.TimeoutExpired("PRIVATE", 10)
                self.assertEqual(preflight.main(), 1)
                self.assertEqual(json.loads(out.getvalue()), preflight.UNAVAILABLE)
                self.assertNotIn("PRIVATE", err.getvalue())
                self.assertEqual(call.call_count, 0 if broken else 1)

    def test_unreadable_copy_and_stale_event(self):
        pointer = "[[exploration/Quill.md]]"
        proposal = self.prepare(outcome="failed", counts=None, error=pointer)
        proposal["closed"]["result"]["limitations"].append(pointer)
        self.check("conflict", proposal)
        self.check("conflict", dict(self.proposal, date="2026-03-19"))
        line = self.vault.add("Quill", "premise", "9 retry_policy refresh_once")
        self.assertIn(line, self.check("conflict")["citations"])
        self.proposal["closed"]["closed_seq"] = 10
        self.check("ready")
        for i in range(98):
            self.vault.add("Atlas", "context", f"Item {i}")
        self.assertIn("100-entry", self.check("conflict")["reason"])

    def test_two_read_only_passes_and_drift(self):
        self.vault.sync()
        calls = []

        def record(tool, args):
            reply = self.vault.call(tool, args)  # Rejects tools outside the four reads.
            calls.append((tool, args, reply))
            return reply

        def check(call, **options):
            return preflight.preflight(call, "org", ["person:alex"], self.projects,
                                       "org", self.request["id"], self.proposal, **options)

        self.assertEqual(check(record), preflight.UNAVAILABLE)
        self.assertEqual(calls, [])
        self.assertEqual(check(record, allow_cross_project=True)["status"], "ready")
        self.assertEqual(len(calls), 32)
        self.assertEqual(calls[:16], calls[16:])
        # The second read is internally consistent but has a different reservation.
        (self.notes / "_reservations.md").unlink()
        self.reserve(project="Quill")
        self.vault.sync()
        self.assertEqual(check(record, allow_cross_project=True)["status"], "conflict")
        replay = iter(calls[:16] + calls[-16:])

        def changed(tool, args):
            name, params, reply = next(replay)
            self.assertEqual((tool, args), (name, params))
            return reply

        self.assertEqual(check(changed, allow_cross_project=True), preflight.UNAVAILABLE)
