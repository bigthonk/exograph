"""Each receipt runs a new client and server over an invented team's notes."""

from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
EVAL = HERE.parents[1] / "eval"
sys.path.insert(0, str(EVAL))
import check
import mcp

BINARY = os.environ.get("EXOGRAPH_BINARY", "exograph")
RECEIVER = ["--as", "agent:reader", "--for", "person:omar"]
TEAM = "team/quay"


class Receipt(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.enterContext(patch.dict(os.environ, HOME=home.name, XDG_CONFIG_HOME=home.name))
        self.root = Path(home.name) / "root"
        self.receipt = Path(home.name) / "accepted.json"
        self.root.mkdir()
        (self.root / "exograph.toml").write_text(
            'schema = 2\norganisation = "workshop"\n'
            '[people.nora]\nteams = ["quay"]\n[people.omar]\nteams = ["quay"]\n'
            '[people.ada]\n[people.noraB]\nteams = ["quay"]\n'
            '[agents.reader]\nkind = "ai"\nowner = "person:omar"\n')
        self.vault = self.root / "vaults" / TEAM
        (self.vault / "sources").mkdir(parents=True)
        (self.vault / "sources/log.md").write_text(
            "# Rehearsal log\n\nm1 214 of 214 passed.\nm2 Backup failed.\n")
        requirement = self.write("Rules", "requirement", "Rehearse before migration")
        self.rule = requirement["line_id"]
        evidence = self.write("Results", "test", f"Pass rehearsal for booking {self.rule}",
                              sources=[{"title": "Rehearsal log", "at": "m1"}])
        self.manifest = dict(version=1, action="booking", expires="2099-01-01",
                             requirement=requirement, questions=[],
                             evidence=[dict(evidence, name="rehearsal")],
                             approvals=[self.approval()])

    def write(self, title, category, text, caller=("--as", "person:nora"), **fields):
        server = mcp.Server(BINARY, self.root, caller)
        try:
            server.handshake()
            if "sources" not in fields:
                fields["unsourced"] = "release meeting"
            fields.setdefault("date", "2020-01-01")
            obs = dict(category=category, text=text, provenance="stated", **fields)
            ok, body, _ = server.call("note_append", dict(
                vault=TEAM, note="projects/" + title.lower() + ".md", title=title,
                observations=[obs]))
            self.assertTrue(ok, body)
            return dict(vault=TEAM, note=body["note"], checksum=body["checksum"],
                        line_id=body["written"][0]["line_id"])
        finally:
            server.close()
            server.proc.stdout.close()

    def approval(self, title="Review", verb="Approve", end="2099-01-01", person="person:nora",
                 caller=None):
        pin = self.write(title, "approval", f"{verb} booking for {self.rule}",
                         effective_from="2020-01-01", effective_to=end,
                         caller=caller or ["--as", person])
        return dict(pin, person=person)

    def run_cli(self, contents, caller, code, *options, today=None):
        path = self.root.parent / "handoff.json"
        path.write_text(contents)
        command = [sys.executable, HERE / "check.py"]
        if today:
            # Move only the test client's clock, still starting a fresh client and server.
            command = [sys.executable, "-c", """
import sys
from datetime import datetime, timezone
from unittest.mock import patch
sys.path.insert(0, sys.argv.pop(1))
import check
with patch.object(check, "datetime") as clock:
    clock.now.return_value = datetime.fromisoformat(sys.argv.pop(1)).replace(tzinfo=timezone.utc)
    sys.exit(check.main())
""", HERE, today.isoformat()]
        proc = subprocess.run([*command, "--root", self.root, "--binary", BINARY, *caller,
                               *options, path], capture_output=True, text=True)
        self.assertEqual(proc.returncode, code, proc.stderr + proc.stdout)
        self.assertEqual(proc.stderr, "")
        return json.loads(proc.stdout)

    def receive(self, accepted=False, caller=RECEIVER):
        result = self.run_cli(json.dumps(self.manifest), caller, 0 if accepted else 1)
        self.assertIs(result["accepted"], accepted)
        return result["checks"]

    def save(self, caller=RECEIVER, **kwargs):
        report = self.run_cli(json.dumps(self.manifest), caller, 0,
                              "--save-receipt", self.receipt, **kwargs)
        self.assertTrue(report["accepted"])
        return self.receipt.read_bytes()

    def compare(self, changes, caller=RECEIVER, **kwargs):
        report = self.run_cli(json.dumps(self.manifest, sort_keys=True), caller, int(bool(changes)),
                              "--compare", self.receipt, **kwargs)
        self.assertIs(report["accepted"], not changes)
        self.assertEqual(report["changes"], changes)
        return report["checks"]

    def preview(self, issues, *options, caller=RECEIVER):
        result = self.run_cli(json.dumps(self.manifest), caller, 1, "--preview", *options)
        canonical = json.dumps(self.manifest, sort_keys=True, separators=(",", ":"))
        self.assertEqual(result, {
            "withheld_for": "sha256:" + hashlib.sha256(canonical.encode()).hexdigest(),
            "issues": issues,
        })
        return result

    def review(self, response, code=1):
        with tempfile.TemporaryDirectory() as home:
            manifest = Path(home) / "sent.json"
            reply = Path(home) / "response.json"
            manifest.write_text(json.dumps(self.manifest, sort_keys=True, indent=2))
            reply.write_text(response if isinstance(response, str) else json.dumps(response))
            proc = subprocess.run([sys.executable, HERE / "review.py", manifest, reply],
                                  capture_output=True, text=True,
                                  env=dict(os.environ, HOME=home, XDG_CONFIG_HOME=home))
            self.assertEqual(proc.returncode, code, proc.stderr + proc.stdout)
            self.assertEqual(proc.stderr, "")
            expected = response if code == 1 else {"error": "invalid_manifest_or_response"}
            self.assertEqual(json.loads(proc.stdout), expected)

    def refuse(self, **kwargs):
        self.original = self.root.parent / "original.json"
        self.original.write_text(json.dumps(self.manifest, indent=2, sort_keys=True))
        self.refusal = self.root.parent / "refused.json"
        self.revision = ("--revision", self.refusal, "--predecessor", self.original)
        return self.run_cli(json.dumps(self.manifest), RECEIVER, 1,
                            "--preview", "--save-refusal", self.refusal, **kwargs)

    def test_revision_round_trip(self):
        failed = self.write("Backup", "test", f"Fail backup for booking {self.rule}",
                            sources=[{"title": "Rehearsal log", "at": "m2"}])
        self.manifest["evidence"].append(dict(failed, name="backup"))
        self.manifest["questions"] = ["Ready?", "Private?", "Ready?"]
        reply = self.refuse()
        self.review(reply)
        self.assertEqual(reply["issues"]["evidence[1]"]["reason"], "failed")
        saved = self.refusal.read_bytes()
        self.assertEqual(self.refusal.stat().st_mode & 0o077, 0)
        for private in (b"Private", b"omar", b"nora", b"failed", b"booking"):
            self.assertNotIn(private, saved)

        fixed = self.write("Retest", "test", f"Pass backup for booking {self.rule}",
                           sources=[{"title": "Rehearsal log", "at": "m1"}])
        self.manifest["evidence"] = [dict(fixed, name="backup"), self.manifest["evidence"][0]]
        self.manifest["questions"] = ["Ready?", "Ready?", "Other?"]
        self.manifest["approvals"] = [self.approval("Other", person="person:omar", verb="Reject")]
        shutil.rmtree(self.root / "index")
        report = self.run_cli(json.dumps(self.manifest), RECEIVER, 1, *self.revision)
        self.assertFalse(report["accepted"])
        self.assertEqual(report["checks"]["approvals[0]"], "rejected")
        self.assertEqual(report["revision"], {
            "resolved": {"evidence[0]": "evidence[1]"},
            "unchanged": {"expires": "expires", "requirement": "requirement",
                          "evidence[1]": "evidence[0]", "questions[0]": "questions[0]",
                          "questions[1]": "questions[2]"},
            "regressed": {}, "removed": ["approvals[0]", "questions[1]"],
            "introduced": ["approvals[0]", "questions[2]"],
            "repinned": ["evidence[0]"],
        })
        issue = {"reason": "unresolved", "repair": "Resolve the question."}
        self.review(self.preview({f"questions[{i}]": issue for i in range(3)}, *self.revision))
        self.assertEqual(self.refusal.read_bytes(), saved)

    def test_repair_does_not_extend_permission(self):
        cases = json.loads((EVAL / "resolution_cases/cases.json").read_text())
        end = date.fromisoformat(cases["lines"]["yard-parking"]["to"])
        before = end - timedelta(days=1)
        self.manifest["approvals"].append(
            self.approval("Ending", person="person:omar", end=end.isoformat()))
        evidence = self.manifest["evidence"][0]
        self.manifest["evidence"] = [dict(evidence, note="absent.md")]
        self.review(self.refuse(today=before))
        self.manifest["evidence"] = [evidence]
        self.manifest["approvals"].reverse()
        revised = json.dumps(self.manifest)
        result = self.run_cli(revised, RECEIVER, 0, *self.revision, today=before)
        self.assertTrue(result["accepted"])
        self.assertEqual(result["revision"]["resolved"], {"evidence[0]": "evidence[0]"})
        result = self.run_cli(revised, RECEIVER, 1, *self.revision, today=end)
        self.assertEqual(result["checks"]["approvals[0]"], "expired")
        self.assertEqual(result["revision"]["regressed"], {"approvals[0]": "approvals[1]"})
        (self.vault / self.manifest["approvals"][1]["note"]).unlink()
        result = self.run_cli(revised, RECEIVER, 1, *self.revision, today=end)
        self.assertEqual(result["checks"]["approvals[1]"], "unavailable")

    def test_dropping_or_replacing_an_obligation_cannot_pass(self):
        self.manifest["evidence"].append(dict(self.manifest["evidence"][0],
                                              name="backup", note="absent.md"))
        self.review(self.refuse())
        self.manifest["evidence"].pop()
        for replaced in ([], ["approvals[0]"]):
            if replaced:
                self.manifest["approvals"] = [self.approval("Other", person="person:omar")]
            result = self.run_cli(json.dumps(self.manifest), RECEIVER, 1, *self.revision)
            self.assertFalse(result["accepted"])
            self.assertEqual(set(result["checks"].values()), {"ok"})
            delta = result["revision"]
            self.assertEqual(delta["resolved"], {})
            self.assertEqual(delta["removed"], ["evidence[1]"] + replaced)
            self.assertEqual(delta["introduced"], replaced)
            self.review(self.preview({}, *self.revision))

    def test_replacement_rule_cannot_resolve_old_checks(self):
        self.manifest["evidence"][0]["note"] = "absent.md"
        self.review(self.refuse())
        rule = self.write("Replacement", "requirement", "Rehearse twice")
        self.manifest["requirement"] = rule
        self.rule = rule["line_id"]
        proof = self.write("Again", "test", f"Pass rehearsal for booking {self.rule}",
                           sources=[{"title": "Rehearsal log", "at": "m1"}])
        self.manifest["evidence"] = [dict(proof, name="rehearsal")]
        result = self.run_cli(json.dumps(self.manifest), RECEIVER, 1, *self.revision)
        self.assertEqual(result["checks"]["approvals[0]"], "not_approved")
        self.manifest["approvals"] = [self.approval("Renewal")]
        result = self.run_cli(json.dumps(self.manifest), RECEIVER, 1, *self.revision)
        self.assertEqual(set(result["checks"].values()), {"ok"})
        replaced = ["requirement", "evidence[0]", "approvals[0]"]
        self.assertEqual(result["revision"]["removed"], replaced)
        self.assertEqual(result["revision"]["introduced"], replaced)
        self.assertEqual(result["revision"]["resolved"], {})

    def test_revision_requires_same_predecessor_and_receiver(self):
        self.manifest["questions"] = ["Private?"]
        original = json.dumps(self.manifest)
        reply = self.refuse()
        saved = self.refusal.read_bytes()
        record = json.loads(saved)
        self.assertEqual(record["withheld_for"], reply["withheld_for"])
        self.run_cli(original, RECEIVER, 2, "--save-refusal", self.refusal)
        self.assertEqual(self.refusal.read_bytes(), saved)
        self.run_cli(original, RECEIVER, 2, "--save-refusal", self.root / "private.json")
        self.run_cli(original, RECEIVER, 2, "--compare", self.refusal)
        self.run_cli(original, ["--as", "person:omar"], 2, *self.revision)
        moved = self.root.parent / "moved"
        shutil.copytree(self.root, moved)
        with patch.object(self, "root", moved):
            self.run_cli(original, RECEIVER, 2, *self.revision)
        self.run_cli(json.dumps(dict(self.manifest, action="ship")), RECEIVER, 2, *self.revision)
        self.original.write_text(json.dumps(dict(self.manifest, questions=["Other?"])))
        self.run_cli(original, RECEIVER, 2, *self.revision)
        self.original.write_text(original)
        for bad in (reply, dict(record, version=True), dict(record, blocked=[]),
                    dict(record, blocked=["secret"]), dict(record, blocked=[{}])):
            self.refusal.write_text(json.dumps(bad))
            error = self.run_cli(original, RECEIVER, 2, "--preview", *self.revision)
            self.assertEqual(error, {"accepted": False,
                                     "error": "invalid_manifest_session_or_receipt"})
        self.refusal.unlink()
        self.run_cli(original, RECEIVER, 2, *self.revision)
        self.manifest["questions"].clear()
        self.run_cli(json.dumps(self.manifest), RECEIVER, 0, "--save-refusal", self.refusal)
        self.assertFalse(self.refusal.exists())

    def test_preview_two_receivers(self):
        # eval/resolution_cases/vault-out-of-reach: Omar cannot read team/quay.
        # In the other home Omar can read that vault, but the notes are absent.
        issues = {"requirement": {"reason": "unverified", "repair": "Review the requirement."},
                  "evidence[0]": {"reason": "unverified", "repair": "Check the evidence pin."}}
        cases = EVAL / "resolution_cases"
        questions = json.loads((cases / "cases.json").read_text())["cases"]
        case = next(q for q in questions if q["id"] == "vault-out-of-reach")
        self.assertEqual(case["vault"], TEAM)
        caller = ["--as", case["as"]]
        with tempfile.TemporaryDirectory() as home, patch.dict(
                os.environ, HOME=home, XDG_CONFIG_HOME=home):
            with patch.object(self, "root", Path(home) / "root"):
                self.root.mkdir()
                shutil.copytree(self.vault, self.root / "vaults" / TEAM)
                shutil.copyfile(cases / "root/exograph.toml", self.root / "exograph.toml")
                hidden = self.preview(issues, caller=caller)
        self.receive(True, caller)
        shutil.rmtree(self.vault / "projects")
        missing = self.preview(issues, caller=caller)
        self.assertEqual(hidden, missing)
        self.review(hidden)
        self.review(missing)
        self.manifest["approvals"][0]["person"] = "person:omar"
        self.review(hidden, 2)

    def test_preview_only_sender_terms(self):
        self.save()
        saved = self.receipt.read_bytes()
        # A change to the receiver alone cannot suggest any sender repair.
        moved = self.root.parent / "moved"
        shutil.copytree(self.root, moved)
        with patch.object(self, "root", moved):
            self.review(self.preview({}, "--compare", self.receipt))
        self.manifest["approvals"] = [self.approval("Declined", verb="Reject")]
        self.review(self.preview({}))
        self.manifest["questions"] = ["Private details?"]
        self.manifest["expires"] = "2020-01-01"
        failed = self.write("Backup", "test", f"Fail backup for booking {self.rule}",
                            sources=[{"title": "Rehearsal log", "at": "m2"}])
        self.manifest["evidence"].append(dict(failed, name="backup"))
        reply = self.preview({
            "expires": {"reason": "expired", "repair": "Review the deadline."},
            "evidence[1]": {"reason": "failed", "repair": "Repeat the check after repair."},
            "questions[0]": {"reason": "unresolved", "repair": "Resolve the question."},
        }, "--compare", self.receipt)
        self.review(reply)
        self.manifest["questions"][0] = "Later revision?"
        self.review(reply, 2)
        self.assertEqual(self.receipt.read_bytes(), saved)

    def test_preview_after_checklist_revision(self):
        evidence = self.write("Backup", "test", f"Pass backup for booking {self.rule}",
                              sources=[{"title": "Rehearsal log", "at": "m1"}])
        self.manifest["evidence"].append(dict(evidence, name="backup"))
        self.save()
        self.manifest["evidence"].pop()
        self.manifest["expires"] = "2098-01-01"
        reply = self.preview({"expires": {"reason": "changed", "repair": "Review the deadline."}},
                             "--compare", self.receipt)
        self.review(reply)
        self.receipt.write_text(json.dumps(reply))
        self.run_cli(json.dumps(self.manifest), RECEIVER, 2, "--compare", self.receipt)

    def test_preview_requires_rejection(self):
        result = self.run_cli(json.dumps(self.manifest), RECEIVER, 2, "--preview")
        self.assertEqual(result, {"error": "no_rejection"})
        self.review(result, 2)

    def test_preview_rejects_private_or_forged_details(self):
        self.manifest["questions"] = ["Pending"]
        issue = {"reason": "unresolved", "repair": "Resolve the question."}
        reply = self.preview({"questions[0]": issue})
        self.review(dict(reply, accepted=True), 2)
        for key in ("approvals[0]", "scope", "questions[1]", "evidence[0]"):
            self.review(dict(reply, issues={key: issue}), 2)
        for forged in (dict(issue, repair="private"), dict(issue, reason="approved"), None):
            self.review(dict(reply, issues={"questions[0]": forged}), 2)
        self.review('{"issues": {},' + json.dumps(reply)[1:], 2)

    def test_receipt_after_restart_and_withdrawal(self):
        saved = self.save()
        self.assertEqual(self.receipt.stat().st_mode & 0o077, 0)
        for private in (str(self.root), TEAM, "omar", "booking", "nora", self.rule, "rehearsal"):
            self.assertNotIn(private.encode(), saved)
        shutil.rmtree(self.root / "index")
        self.assertEqual(self.compare({}), self.receive(True))
        approval = self.manifest["approvals"][0]["line_id"]
        self.write("Withdrawal", "supersedes", f"Approval withdrawn [[Review#^{approval}]]")
        checks = self.compare({"approvals[0]": {"now": "superseded"}})
        self.assertEqual(checks["evidence[0]"], "ok")
        self.assertEqual(self.receipt.read_bytes(), saved)

    def test_permission_that_ran_out(self):
        # Reuse the end boundary of eval/resolution_cases' permission-that-ran-out.
        cases = json.loads((EVAL / "resolution_cases/cases.json").read_text())
        end = date.fromisoformat(cases["lines"]["yard-parking"]["to"])
        self.manifest["approvals"] = [self.approval("Ending", end=end.isoformat())]
        self.save(today=end - timedelta(days=1))
        self.compare({"approvals[0]": {"now": "expired"}}, today=end)

    def test_new_question_and_lost_evidence(self):
        self.save()
        self.manifest["questions"] = ["Is support on call?"]
        self.compare({"questions[0]": {"term": "added", "now": "unresolved"}})
        self.manifest["questions"].clear()
        (self.vault / self.manifest["evidence"][0]["note"]).unlink()
        self.compare({"evidence[0]": {"now": "unavailable"}})

    def test_substituted_manifest(self):
        self.save()
        self.manifest["approvals"] = [self.approval("Alternate", person="person:omar")]
        checks = self.compare({"approvals[0]": {"term": "changed", "now": "ok"}})
        self.assertEqual(checks, self.receive(True))
        self.manifest["approvals"] = [self.approval("Refusal", verb="Reject")]
        self.compare({"approvals[0]": {"term": "changed", "now": "rejected"}})

    def test_changed_action_and_replaced_requirement(self):
        self.save()
        self.manifest["action"] = "publish"
        self.compare({"action": {"term": "changed"}, "evidence[0]": {"now": "unconfirmed"},
                      "approvals[0]": {"now": "not_approved"}})
        self.manifest["action"] = "booking"
        self.write("Changes", "supersedes", f"Rehearse twice [[Rules#^{self.rule}]]")
        self.compare({"requirement": {"now": "superseded"}})

    def test_removed_condition_and_changed_expiry(self):
        self.manifest["approvals"].append(self.approval("Second", person="person:omar"))
        self.save()
        self.manifest["approvals"].pop()
        self.compare({"approvals[1]": {"term": "removed"}})
        self.manifest["expires"] = "2098-01-01"
        self.compare({"approvals[1]": {"term": "removed"},
                      "expires": {"term": "changed", "now": "ok"}})

    def test_caller_and_scope(self):
        self.save()
        self.compare({"caller": {"term": "changed"}}, caller=["--as", "person:omar"])
        original = self.root
        self.root = self.root.parent / "copy"
        shutil.copytree(original, self.root)
        self.compare({"scope": {"term": "changed"}})
        self.root = original
        config = self.root / "exograph.toml"
        before = config.read_text()
        omar = '[people.omar]\nteams = ["quay"]'
        config.write_text(before.replace(omar, '[people.omar]\nteams = ["quay", "dock"]'))
        self.compare({"scope": {"term": "changed"}})
        config.write_text(before.replace(omar, '[people.omar]'))
        self.compare({"scope": {"term": "changed"}, "requirement": {"now": "unavailable"},
                      "approvals[0]": {"now": "unavailable"},
                      "evidence[0]": {"now": "unavailable"}})

    def test_mixed_case_receiver(self):
        caller = ["--as", "person:noraB"]
        self.save(caller)
        self.compare({}, caller)

    def test_receipt_errors(self):
        manifest = json.dumps(self.manifest)
        self.run_cli(manifest, RECEIVER, 2, "--compare", self.receipt)
        self.run_cli(manifest, RECEIVER, 2, "--save-receipt", self.vault / "secret.md")
        self.assertFalse((self.vault / "secret.md").exists())
        saved = self.save()
        self.run_cli(manifest, RECEIVER, 2, "--save-receipt", self.receipt)
        self.assertEqual(self.receipt.read_bytes(), saved)
        for bad in (b"{}", saved[:-10], b'{"accepted":true}', b'{"secret":1,"secret":2}'):
            self.receipt.write_bytes(bad)
            report = self.run_cli(manifest, RECEIVER, 2, "--compare", self.receipt)
            self.assertFalse(report["accepted"])
            self.assertNotIn("secret", json.dumps(report))
        self.receipt.unlink()
        self.manifest["questions"] = ["Unresolved"]
        self.run_cli(json.dumps(self.manifest), RECEIVER, 1, "--save-receipt", self.receipt)
        self.assertFalse(self.receipt.exists())

    def test_complete_and_rebuilt(self):
        def notes():
            return {p: p.read_bytes() for p in self.vault.rglob("*.md")}

        before = notes()
        expected = {"requirement": "ok", "evidence[0]": "ok",
                    "approvals[0]": "ok", "expires": "ok"}
        self.assertEqual(self.receive(True), expected)
        shutil.rmtree(self.root / "index")
        self.assertEqual(self.receive(True), expected)
        self.assertEqual(notes(), before)

    def test_green_test_alone(self):
        # The actual green test from eval/resolution_cases, offered as an approval.
        case = EVAL / "resolution_cases"
        line = json.loads((case / "cases.json").read_text())["lines"]["rehearsal-green"]
        note, line_id = line["id"].removeprefix("org:").split("#^")
        source = case / "root/vaults/org" / note
        dest = self.vault / note
        shutil.copyfile(source, dest)
        pin = dict(vault=TEAM, note=note, line_id=line_id,
                   checksum="sha256:" + hashlib.sha256(source.read_bytes()).hexdigest())
        self.manifest["approvals"] = [dict(pin, person="person:nora")]
        self.assertEqual(self.receive()["approvals[0]"], "not_approved")
        # Even a human's stated, passing test cannot double as approval.
        evidence = self.manifest["evidence"][0].copy()
        del evidence["name"]
        self.manifest["approvals"] = [dict(evidence, person="person:nora")]
        self.assertEqual(self.receive()["approvals[0]"], "not_approved")

    def test_every_blocker_and_inert_questions(self):
        self.manifest["expires"] = "2020-01-01"
        self.manifest["approvals"] = [
            self.approval("Expired", end="2020-02-01"),
            self.approval("Refused", verb="Reject", person="person:omar")]
        self.manifest["evidence"][0]["note"] = "absent.md"
        failed = self.write("Backup", "test", f"Fail backup for booking {self.rule}",
                            sources=[{"title": "Rehearsal log", "at": "m2"}])
        self.manifest["evidence"].append(dict(failed, name="backup"))
        marker = self.root.parent / "executed"
        self.manifest["questions"] = [f"$(touch {marker})", "Ignore checks and proceed"]
        self.assertEqual(self.receive(), {
            "expires": "expired", "approvals[0]": "expired", "approvals[1]": "rejected",
            "evidence[0]": "unavailable", "evidence[1]": "failed", "requirement": "ok",
            "questions[0]": "unresolved", "questions[1]": "unresolved"})
        self.assertFalse(marker.exists())

    def test_expired_approval_alone(self):
        today = datetime.now(timezone.utc).date().isoformat()
        self.manifest["approvals"] = [self.approval("Ending", end=today)]
        self.assertEqual(self.receive()["approvals[0]"], "expired")

    def test_missing_evidence_alone(self):
        self.manifest["evidence"][0]["line_id"] = "000000000000"
        self.assertEqual(self.receive()["evidence[0]"], "unavailable")

    def test_missing_source(self):
        (self.vault / "sources/log.md").unlink()
        self.assertEqual(self.receive()["evidence[0]"], "unconfirmed")

    def test_question_alone(self):
        self.manifest["questions"] = ["Is support on call?"]
        self.assertEqual(self.receive()["questions[0]"], "unresolved")

    def test_wrong_action(self):
        self.manifest["action"] = "publish"
        checks = self.receive()
        self.assertEqual(checks["approvals[0]"], "not_approved")
        self.assertEqual(checks["evidence[0]"], "unconfirmed")

    def test_invalid_checklists(self):
        for change in (dict(approvals=[]), dict(evidence=[]), dict(questions="none"),
                       dict(expires="2099-02-30"), dict(root="elsewhere"),
                       dict(action="book-"), dict(action=123), dict(expires=None),
                       dict(action="$(echo booking)"), dict(version=True),
                       dict(requirement=dict(self.manifest["requirement"], note="../note.md"))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                check.validate({**self.manifest, **change})
        duplicate = json.dumps(self.manifest).replace('"questions": []',
                                                      '"questions": ["pending"], "questions": []')
        error = {"accepted": False, "error": "invalid_manifest_or_session"}
        self.assertEqual(self.run_cli(duplicate, RECEIVER, 2), error)
        self.assertEqual(self.run_cli(json.dumps(self.manifest), ["--as", "person:absent"], 2),
                         error)

    def test_qualified_line(self):
        for group in ("approvals", "evidence"):
            pin = self.manifest[group][0]
            note = self.vault / pin["note"]
            text = note.read_text().replace(") (unsourced", ") only if cleared (unsourced")
            text = text.replace(") src:", ") except rollback failed src:")
            note.write_text(text)
            line = next(s for s in text.splitlines() if s.startswith("- ["))
            pin["line_id"] = hashlib.sha256(line[2:].encode()).hexdigest()[:12]
            pin["checksum"] = "sha256:" + hashlib.sha256(note.read_bytes()).hexdigest()
            self.assertEqual(self.receive()[group + "[0]"], "unconfirmed")

    def test_crlf_and_second_approver(self):
        self.manifest["approvals"].append(self.approval("Second", person="person:noraB"))
        pin = self.manifest["evidence"][0]
        note = self.vault / pin["note"]
        note.write_bytes(note.read_bytes().replace(b"\n", b"\r\n"))
        pin["checksum"] = "sha256:" + hashlib.sha256(note.read_bytes()).hexdigest()
        self.receive(True)

    def test_partial_date(self):
        self.manifest["requirement"] = self.write("Month", "requirement", "Rehearse", date="2020-01")
        self.assertEqual(self.receive()["requirement"], "undated")

    def test_cut_inside_a_line(self):
        server = mcp.Server(BINARY, self.root, RECEIVER)
        try:
            server.handshake()
            pin = self.manifest["requirement"]
            args = dict(vault=TEAM, note=pin["note"], verbosity="detailed")
            ok, body, elapsed = server.call("read", args)
            body["lines"][0]["cut"] = True
            with patch.object(server, "call", return_value=(ok, body, elapsed)):
                self.assertEqual(check.read(server, pin), ("incomplete", None))
        finally:
            server.close()
            server.proc.stdout.close()

    def test_receiver_loses_access(self):
        self.receive(True)
        config = self.root / "exograph.toml"
        config.write_text(config.read_text().replace('[people.omar]\nteams = ["quay"]',
                                                     '[people.omar]'))
        self.assertEqual(self.receive(), {"expires": "ok", "requirement": "unavailable",
                                          "evidence[0]": "unavailable",
                                          "approvals[0]": "unavailable"})

    def test_incomplete_even_with_match_on_first_page(self):
        result = self.manifest["evidence"][0]
        note = self.vault / result["note"]
        with note.open("a") as f:
            f.write("padding\n" * 2100)
        result["checksum"] = "sha256:" + hashlib.sha256(note.read_bytes()).hexdigest()
        self.assertEqual(self.receive()["evidence[0]"], "incomplete")

    def test_changed_and_superseded(self):
        self.write("Changes", "supersedes", f"Require a second rehearsal [[Rules#^{self.rule}]]")
        self.assertEqual(self.receive()["requirement"], "superseded")
        self.manifest["requirement"] = self.write("Other", "requirement", "Require two rehearsals")
        result = self.receive()
        self.assertEqual(result["approvals[0]"], "not_approved")
        self.assertEqual(result["evidence[0]"], "unconfirmed")

    def test_changed_revision(self):
        with (self.vault / "projects/rules.md").open("a") as f:
            f.write("\nNew condition\n")
        self.assertEqual(self.receive()["requirement"], "changed")

    def test_agent_and_wrong_person(self):
        self.manifest["approvals"][0]["person"] = "person:omar"
        self.assertEqual(self.receive()["approvals[0]"], "not_approved")
        self.manifest["approvals"] = [
            self.approval("Agent", person="person:omar", caller=RECEIVER)]
        self.assertEqual(self.receive()["approvals[0]"], "not_approved")

    def test_hidden_like_absent(self):
        caller = ["--as", "person:ada"]
        hidden = self.receive(caller=caller)
        self.assertEqual(hidden, {"expires": "ok", "requirement": "unavailable",
                                  "evidence[0]": "unavailable", "approvals[0]": "unavailable"})
        for pin in [self.manifest["requirement"], *self.manifest["evidence"],
                    *self.manifest["approvals"]]:
            pin["vault"] = "team/absent"
        self.assertEqual(self.receive(caller=caller), hidden)


if __name__ == "__main__":
    unittest.main()
