"""Exercise the read-only checklist on a disposable hosted team."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import bootstrap
from run import DANA, FOR_DANA, OMAR, ONE, TEAM, Hosted, Session, issue, tree, write

SCRIPT = Path(__file__).with_name("departure_preview.py")
BINARY = os.environ.get("EXOGRAPH_BINARY", bootstrap.BINARY)
OWNER, EDITOR, OUTSIDE = "person:lee", "person:jo", "person:ivy"
NOTE = "notes/work.md"
CANARY = "Restricted travel plans"


class DeparturePreview(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        env = patch.dict(os.environ, HOME=str(home), PATH=os.environ["PATH"],
                         GIT_CONFIG_NOSYSTEM="1", clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.root = home / "shared"
        config = Path(bootstrap.SAMPLE).read_text()
        for person in (OMAR, OWNER, EDITOR, OUTSIDE):
            config += f"\n[people.{person.split(':')[1]}]\n"
            if person != OUTSIDE:
                config += 'teams = ["engineering"]\n'
        bootstrap.make(BINARY, self.root, config.encode())
        self.tokens = {who: issue(BINARY, self.root, who)
                       for who in (DANA, FOR_DANA, ONE, OMAR, OWNER, EDITOR, OUTSIDE)}
        self.server = Hosted(BINARY, self.root)
        self.addCleanup(self.server.stop)
        self.dana = Session(self.server.address, self.tokens[DANA])
        builder = Session(self.server.address, self.tokens[ONE])
        ok, receipt = write(builder, "agent/builder-one", "notes/test.md", "Rehearsal passed", None)
        self.assertTrue(ok)
        self.evidence = {k: receipt[k] for k in ("vault", "note", "checksum")}
        omar = Session(self.server.address, self.tokens[OMAR])
        server = omar.ask("status")[1]["server"]
        self.assertIn(self.evidence["vault"], server["vaults"])
        self.assertNotIn(self.evidence["vault"], server["write_vaults"])
        ok, _ = self.dana.ask("note_append", vault="person/dana", note="notes/private.md",
                              title=CANARY, observations=[self.entry("question", "Owner person:dana " + CANARY)])
        self.assertTrue(ok)
        self.revision = None
        self.other = self.add("question", "Owner person:lee Ask person:dana about dates")
        self.done = self.add("question", "Owner person:dana Old work")
        self.add("supersedes", f"Closed [[Work#^{self.done}]]")
        self.question = self.add("question", "Owner person:dana Which day?")
        self.request = self.add("approval-request", "Owner person:dana Release", writer=omar)
        self.policy = {
            self.question: {"finishers": [OWNER], "evidence": [self.evidence]},
            self.request: {"finishers": [OWNER], "evidence": [self.evidence],
                           "participants": [], "reviewers": [DANA, OWNER, EDITOR]},
        }

    @staticmethod
    def entry(kind, text):
        return dict(category=kind, text=text, provenance="stated", unsourced="team review")

    def add(self, kind, text, writer=None):
        revision = {"expected_checksum": self.revision} if self.revision else {"title": "Work"}
        session = writer or self.dana
        ok, result = session.ask("note_append", vault=TEAM, note=NOTE,
                                 observations=[self.entry(kind, text)], **revision)
        self.assertTrue(ok)
        self.revision = result["checksum"]
        return result["written"][0]["line_id"]

    def preview(self, candidate=OWNER, reviewer=EDITOR, code=0, token_for=None, note=NOTE,
                reviewer_token_for=None, port=None):
        plan = self.root.parent / "plan.json"
        plan.write_text(json.dumps(dict(organisation="acme", vault=TEAM, note=note,
                                        checksum=self.revision, duties=self.policy)))
        command = [sys.executable, "-I", "-B", SCRIPT, "--port", port or self.server.address.split(":")[-1],
                   "--plan", plan, "--departing", DANA, "--candidate", candidate]
        env = dict(os.environ)
        if token_for != "":
            env["EXOGRAPH_TOKEN"] = self.tokens[token_for or candidate]
        if reviewer:
            command.extend(["--reviewer", reviewer, "EDITOR_TOKEN"])
            env["EDITOR_TOKEN"] = self.tokens[reviewer_token_for or reviewer]
        before = tree(str(self.root))
        result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=30)
        self.assertTrue(before == tree(str(self.root)), "team state changed")
        self.assertEqual(result.stderr, "")
        for secret in (CANARY, "Rehearsal passed", "Which day?", ".md", "exg_", "Traceback"):
            self.assertNotIn(secret, result.stdout)
        self.assertEqual(result.returncode, code, result.stdout)
        return json.loads(result.stdout)

    def test_visible_evidence_alone_cannot_finish_the_work(self):
        report = self.preview(OMAR)
        self.assertEqual(report["scope"], "one_note")
        self.assertEqual(report["items"], [
            dict(line_id=self.question, kind="question", evidence="yes", authority="no",
                 independent_review="not_required"),
            dict(line_id=self.request, kind="approval-request", evidence="yes", authority="no",
                 independent_review="yes"),
        ])
        self.assertEqual(report["checklist"], [
            dict(line_id=line, uncovered=["authority"], verify=[])
            for line in (self.question, self.request)])
        eligible = self.preview()
        self.assertEqual(eligible["status"], "reviewed")
        self.assertEqual(eligible["checklist"], [])
        self.assertEqual(eligible["items"], [dict(item, authority="yes") for item in report["items"]])

    def test_departing_person_new_owner_author_and_participant_cannot_review(self):
        # Omar authored this request for Dana. Each excluded person has a
        # credential that independently reaches both notes.
        self.policy[self.request]["participants"] = [EDITOR]
        for person in (DANA, OWNER, OMAR, EDITOR):
            with self.subTest(person=person):
                self.policy[self.request]["reviewers"] = [person]
                self.assertEqual(self.preview(reviewer=person)["checklist"], [
                    dict(line_id=self.request, uncovered=["independent_review"], verify=[])])

    def test_authority_is_per_line_and_an_outsider_cannot_cover_review(self):
        self.policy[self.question]["finishers"] = []
        self.policy[self.request]["reviewers"] = [OUTSIDE]
        self.assertEqual(self.preview(reviewer=OUTSIDE)["checklist"], [
            dict(line_id=self.question, uncovered=["authority"], verify=[]),
            dict(line_id=self.request, uncovered=["independent_review"], verify=[])])

    def test_missing_or_wrong_reviewer_session_is_unknown(self):
        for options in (dict(reviewer=None), dict(reviewer_token_for=OMAR), dict(reviewer_token_for=FOR_DANA)):
            report = self.preview(code=1, **options)
            self.assertEqual(report["checklist"], [
                dict(line_id=self.request, uncovered=[], verify=["independent_review"])])

    def test_reviewer_needs_own_access_to_the_evidence(self):
        lee = Session(self.server.address, self.tokens[OWNER])
        ok, receipt = lee.ask("note_append", vault="person/lee", note="notes/private.md",
                              title=CANARY, observations=[self.entry("decision", "Private trial")])
        self.assertTrue(ok)
        self.policy[self.request]["evidence"] = [
            self.evidence, {k: receipt[k] for k in ("vault", "note", "checksum")}]
        report = self.preview()
        self.assertEqual(report["items"][1]["evidence"], "yes")
        self.assertEqual(report["checklist"], [
            dict(line_id=self.request, uncovered=["independent_review"], verify=[])])

    def test_missing_participants_do_not_establish_independence(self):
        del self.policy[self.request]["participants"]
        report = self.preview(code=1)
        self.assertEqual(report["items"][1]["independent_review"], "unknown")

    def test_unknown_roster_and_no_reviewers_are_different(self):
        duty = self.policy[self.request]
        del duty["reviewers"]
        self.assertEqual(self.preview(code=1)["items"][1]["independent_review"], "unknown")
        duty["reviewers"] = []
        self.assertEqual(self.preview()["items"][1]["independent_review"], "no")

    def test_unavailable_is_distinct_from_no_access(self):
        self.evidence["vault"] = "person/dana"
        self.evidence["note"] = "notes/private.md"
        self.assertEqual(self.preview()["items"][0]["evidence"], "no")
        self.evidence["vault"] = "org"
        self.assertEqual(self.preview(code=1)["items"][0]["evidence"], "unknown")
        self.evidence.update(vault="agent/builder-one", note="notes/test.md", checksum="sha256:" + "0" * 64)
        self.assertEqual(self.preview(code=1)["items"][0]["evidence"], "unknown")

    def test_missing_policy_is_not_a_denial(self):
        del self.policy[self.question]
        self.assertEqual(self.preview(code=1)["checklist"], [
            dict(line_id=self.question, uncovered=[], verify=["evidence", "authority"])])

    def test_invalid_evidence_is_a_plan_error(self):
        for refs in (None, [dict(vault=TEAM, note=NOTE)], [dict(self.evidence, checksum=CANARY)]):
            self.policy[self.request]["evidence"] = refs
            self.assertEqual(self.preview(code=1), {"status": "unavailable"})

    def test_empty_evidence_does_not_confirm_access(self):
        duty = self.policy[self.request]
        duty["evidence"] = []
        for omitted in (False, True):
            if omitted:
                del duty["evidence"]
            report = self.preview(code=1)
            self.assertEqual(report["status"], "incomplete")
            self.assertEqual(report["checklist"], [
                dict(line_id=self.request, uncovered=[], verify=["evidence", "independent_review"])])

    def test_plan_keys_must_match_current_duties_of_the_departing_person(self):
        for ident in (self.other, self.done):
            self.policy[ident] = self.policy[self.question]
            self.assertEqual(self.preview(code=1), {"status": "unavailable"})
            del self.policy[ident]
        self.policy.clear()
        report = self.preview(code=1)
        self.assertEqual([row["line_id"] for row in report["items"]], [self.question, self.request])

    def test_questions_cannot_have_review_fields(self):
        for key in ("participants", "reviewers"):
            self.policy[self.question][key] = []
            self.assertEqual(self.preview(code=1), {"status": "unavailable"})
            del self.policy[self.question][key]

    def test_port_and_parser_errors(self):
        for port in ("0", "65536"):
            self.assertEqual(self.preview(port=port, code=1), {"status": "unavailable"})
        args = [sys.executable, "-I", "-B", SCRIPT, "--plan", CANARY, "--departing", DANA]
        for flags in (["--port", "1"], ["--port", CANARY, "--candidate", OWNER]):
            result = subprocess.run(args + flags, capture_output=True, text=True, timeout=10)
            self.assertEqual((result.returncode, result.stdout), (2, ""))
            self.assertIn("usage", result.stderr)
            self.assertNotIn(CANARY, result.stderr)

    def test_no_inventory_without_verified_access(self):
        for options in (dict(candidate=OUTSIDE), dict(token_for=FOR_DANA), dict(token_for=OMAR),
                        dict(token_for=""), dict(candidate=DANA), dict(note="notes/absent.md")):
            self.assertEqual(self.preview(code=1, **options), {"status": "unavailable"})

    def test_changed_note_or_ambiguous_work_cannot_reuse_a_grant(self):
        old = self.revision
        self.add("question", "Who takes this?")
        self.assertEqual(self.preview(code=1), {"status": "unavailable"})
        self.revision = old
        self.assertEqual(self.preview(code=1), {"status": "unavailable"})

    def test_empty_is_scoped_to_current_work_for_this_person(self):
        for ident in self.policy:
            self.add("supersedes", f"Closed [[Work#^{ident}]]")
        self.policy.clear()
        report = self.preview()
        self.assertEqual((report["items"], report["checklist"]), ([], []))
        self.assertEqual(report["scope"], "one_note")


if __name__ == "__main__":
    unittest.main()
