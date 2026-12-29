"""Fresh-session checks for decision_record.py alternative. Set EXOGRAPH_BINARY as for run_test.py."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import decision_record
import record
import run

BINARY = record.find_binary()
VAULT = "team/juniper"


class Alternative(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        env = mock.patch.dict(os.environ, HOME=home.name)
        env.start()
        self.addCleanup(env.stop)
        self.root = Path(home.name, "memory")
        self.scenario = run.load("scenario.json")

    def lookup(self, words, project="decisions", vault=VAULT, code=0, caller=("person:alice", "agent:codex"),
               binary=BINARY):
        result = subprocess.run([
            sys.executable, os.path.join(run.HERE, "decision_record.py"), "alternative",
            "--binary", binary, "--root", self.root, "--for", caller[0], "--as", caller[1],
            "--vault", vault, "--project", project, words,
        ], capture_output=True, text=True)
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        return json.loads(result.stdout)

    def note(self, path, title, *lines, vault=VAULT):
        file = self.root / "vaults" / vault / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("# " + title + "\n\n" + "\n".join(lines) + "\n")

    def test_handoff_rejected_without_a_decision_pointer(self):
        # eval/handoff/case.json, question "rejected". The alternative is known, its note is not.
        problems = []
        run.handoff(BINARY, str(self.root), self.scenario, run.load("expected.json"), lambda _: None, {}, problems)
        self.assertEqual(problems, [])
        match, = self.lookup("region by region")["matches"]
        self.assertEqual(match["recorded_as"], "rejected")
        option, = match["option"]
        self.assertIn("support covers one region at a time", option["text"])
        self.assertEqual(option["sources"], [{"target": "Juniper sync 2026-12-01", "at": "m4"}])
        self.assertEqual(option["reasons"], [])
        self.assertEqual(match["decisions"], [])

    def test_renamed_option_original_reason_and_reopening(self):
        run.seed(BINARY, self.root, self.scenario)
        question = "- [question] How should we launch? #stated (2026-12-01)"
        option = "- [rejected] One region after another #stated (2026-12-01)"
        link = "[[Options#^%s]]" % record.line_id(option)
        self.note("decisions/options.md", "Options", option,
                  "- [reason] Support covers one region at a time " + link +
                  " #stated src:[[Juniper sync 2026-12-01]] @m4 (2026-12-01)",
                  "- [supersedes] Staged rollout " + link + " #stated (2026-12-02)")
        decision = "- [decision] Launch together [[Plan#^%s]] %s #stated (2026-12-01)" % (record.line_id(question), link)
        chosen = "[[Plan#^%s]]" % record.line_id(decision)
        self.note("decisions/plan.md", "Plan", question, decision,
                  "- [next] Revisit when staffing doubles " + chosen + " #stated (2026-12-01)",
                  "- [supersedes] Reopened after staffing doubled " + chosen + " #stated (2026-12-03)")
        self.note("other/options.md", "Other", "- [rejected] Staged rollout for Spruce #stated (2026-12-01)",
                  "- [decision] Spruce only " + link + " #stated (2026-12-01)")
        run.sync(BINARY, self.root)
        before = run.on_disk(self.root)
        answer = self.lookup("STAGED rollout?")
        self.assertEqual(answer, self.lookup("one region after another"))
        self.assertNotIn("Spruce", json.dumps(answer))
        self.assertIn("Spruce", json.dumps(self.lookup("Staged rollout", project="other")))
        match, = answer["matches"]
        self.assertEqual(match["recorded_as"], "rejected")
        old, new = match["option"]
        self.assertEqual([old["text"], new["text"]], ["One region after another", "Staged rollout"])
        self.assertEqual(new["reasons"], [])
        reason, = old["reasons"]
        self.assertEqual(reason["text"], "Support covers one region at a time")
        self.assertEqual(reason["sources"], [{"target": "Juniper sync 2026-12-01", "at": "m4"}])
        plan, = match["decisions"]
        self.assertEqual(plan["questions"][0]["text"], "How should we launch?")
        self.assertEqual(plan["next"][0]["text"], "Revisit when staffing doubles")
        self.assertEqual([v["text"] for v in plan["versions"]], ["Launch together", "Reopened after staffing doubled"])
        self.assertEqual(run.on_disk(self.root), before)
        shutil.rmtree(self.root / "index")
        run.sync(BINARY, self.root)
        self.assertEqual(self.lookup("staged rollout"), answer)
        self.assertEqual(self.lookup("region staged", code=1)["status"], "no_match")

    def test_existing_draft_and_changed_decision(self):
        problems = []
        run.juniper(BINARY, str(self.root), self.scenario, run.load("expected.json"), lambda _: None, {}, problems)
        self.assertEqual(problems, [])
        match, = self.lookup("one region after another", caller=self.scenario["second"]["chain"])["matches"]
        reason, = match["option"][0]["reasons"]
        self.assertEqual((reason["status"], reason["sources"][0]["at"]), ("cited", "m4"))
        plan, = match["decisions"]
        old, current = plan["versions"]
        self.assertEqual(plan["questions"][0]["text"], "Which day does Juniper go out?")
        self.assertIn("Rehearse the rollback", plan["next"][0]["text"])
        self.assertIn("Thursday", old["text"])
        self.assertFalse(old["latest"])
        self.assertEqual(old["reasons"][0]["status"], "direct")
        self.assertEqual(old["reasons"][0]["unsourced"], "call with Alice, 2026-12-02")
        self.assertTrue(current["latest"])
        self.assertIn("Friday", current["text"])
        self.assertEqual(current["reasons"], [])
        self.assertNotIn("Spruce", json.dumps(match))
        self.assertEqual(self.lookup("new year")["matches"][0]["recorded_as"], "discussed")

        answer = self.lookup("Thursday", caller=self.scenario["second"]["chain"])
        self.assertEqual(answer["status"], "found")
        self.assertEqual(self.lookup("Friday", caller=self.scenario["second"]["chain"]), answer)
        decision, = answer["matches"]
        self.assertEqual(decision["recorded_as"], "decision")
        self.assertEqual(decision["option"], plan["versions"])
        self.assertEqual(decision["questions"], plan["questions"])
        self.assertEqual(decision["next"], plan["next"])
        self.assertNotIn("Spruce", json.dumps(answer))
        self.assertEqual(self.lookup("Saturday", code=1)["status"], "no_match")

    def test_changed_decision_with_a_rejected_option(self):
        run.seed(BINARY, self.root, self.scenario)
        question = "- [question] How should we launch? #stated (2026-12-01)"
        option = "- [rejected] One region after another #stated (2026-12-01)"
        decision = "- [decision] Launch together [[Plan#^%s]] [[Plan#^%s]] #stated (2026-12-01)" % (
            record.line_id(question), record.line_id(option))
        link = "[[Plan#^%s]]" % record.line_id(decision)
        self.note("decisions/plan.md", "Plan", question, option, decision,
                  "- [reason] One announcement " + link + " #stated (unsourced - owner fiat, call with Alice) (2026-12-01)",
                  "- [supersedes] Launch in two waves " + link + " #stated (2026-12-02)")
        run.sync(BINARY, self.root)
        for words in ("launch together", "two waves"):
            with self.subTest(words=words):
                match, = self.lookup(words)["matches"]
                self.assertEqual(match["recorded_as"], "decision")
                self.assertEqual(match["questions"][0]["text"], "How should we launch?")
                old, new = match["option"]
                self.assertEqual((old["text"], old["latest"]), ("Launch together", False))
                reason, = old["reasons"]
                self.assertEqual((reason["status"], reason["text"]), ("direct", "One announcement"))
                self.assertEqual((new["text"], new["latest"]), ("Launch in two waves", True))
                self.assertEqual(new["reasons"], [])
                rejected, = match["related_options"]
                self.assertEqual(rejected["recorded_as"], "rejected")
                self.assertEqual(rejected["option"][0]["text"], "One region after another")
        self.assertEqual(self.lookup("together waves", code=1)["status"], "no_match")

    def test_discussion_and_unavailable_data(self):
        run.seed(BINARY, self.root, self.scenario)
        self.note("decisions/options.md", "Options",
                  "- [alternative] Deploy overnight #stated (2026-12-01)",
                  "- [rejected] Deploy Saturday #hunch (2026-12-01)",
                  "- [decision] Unrelated choice #stated (2026-12-01)")
        run.sync(BINARY, self.root)
        match, = self.lookup("overnight")["matches"]
        self.assertEqual((match["recorded_as"], match["decisions"]), ("discussed", []))
        self.assertEqual(self.lookup("Saturday")["matches"][0]["recorded_as"], "unconfirmed")
        self.assertEqual(self.lookup("unrelated")["matches"][0]["recorded_as"], "decision")
        self.assertEqual(self.lookup("Sunday", code=1)["status"], "no_match")
        self.assertEqual(self.lookup("overnight", project="missing", code=2)["status"], "unavailable")
        hidden = self.lookup("overnight", vault="person/bob", code=2)
        self.assertEqual(hidden, self.lookup("overnight", vault="person/nobody", code=2))
        self.assertEqual(hidden["status"], "unavailable")
        for project in ("*", "../decisions", "sources"):
            self.assertEqual(self.lookup("overnight", project=project, code=2), hidden)
        self.assertEqual(self.lookup("overnight", binary=self.root / "absent", code=2), hidden)

    def test_incomplete_search_hit_is_not_a_negative_answer(self):
        args = ["decision_record.py", "alternative", "--root", str(self.root), "--as", "person:alice",
                "--vault", VAULT, "--project", "decisions", "weekend"]
        with mock.patch.object(sys, "argv", args), mock.patch.object(record, "Client") as client:
            client.return_value.__enter__.return_value.must.return_value = {
                "hits": [{"loc": {"vault": VAULT, "note": "decisions/options.md"}}]}
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(decision_record.main(), 2)
            self.assertEqual(json.loads(output.getvalue()), {"status": "unavailable"})

    def test_matching_correction_of_an_unrelated_fact_does_not_hide_a_proposal(self):
        run.seed(BINARY, self.root, self.scenario)
        fact = "- [fact] Staged rollout needs three people #stated (2026-12-01)"
        self.note("decisions/facts.md", "Facts", fact)
        self.note("decisions/options.md", "Options",
                  "- [rejected] Staged rollout #stated (2026-12-01)",
                  "- [supersedes] Staged rollout needs six people [[Facts#^%s]] #stated (2026-12-02)"
                  % record.line_id(fact))
        run.sync(BINARY, self.root)
        match, = self.lookup("staged rollout")["matches"]
        self.assertEqual(match["recorded_as"], "rejected")
        self.assertEqual(self.lookup("six people", code=1)["status"], "no_match")

    def test_direct_pointers_without_a_decision(self):
        run.seed(BINARY, self.root, self.scenario)
        question = "- [question] Which rollout? #stated (2026-12-01)"
        option = "- [alternative] Staged rollout [[Plan#^%s]] #stated (2026-12-01)" % record.line_id(question)
        link = "[[Plan#^%s]]" % record.line_id(option)
        self.note("decisions/plan.md", "Plan", question, option,
                  "- [rejected] No region by region " + link + " #stated (2026-12-02)",
                  "- [next] Reconsider with extra staff " + link + " #stated (2026-12-03)")
        run.sync(BINARY, self.root)
        match, = self.lookup("staged rollout")["matches"]
        self.assertEqual(match["decisions"], [])
        self.assertEqual(match["questions"][0]["text"], "Which rollout?")
        self.assertEqual(match["next"][0]["text"], "Reconsider with extra staff")
        rejection, = match["related_options"]
        self.assertEqual(rejection["recorded_as"], "rejected")
        self.assertEqual(rejection["option"][0]["text"], "No region by region")

    def test_hidden_source_guess_and_wrong_quote_are_not_reasons(self):
        run.seed(BINARY, self.root, self.scenario)
        self.note("sources/private.md", "Private", "m1 Private staffing limit", vault="person/bob")
        self.note("decisions/options.md", "Hidden", "- [rejected] Weekend secret #stated (2026-12-01)",
                  vault="person/bob")
        option = "- [rejected] Weekend #stated src:[[Private]] @m1 (2026-12-01)"
        link = "[[Options#^%s]]" % record.line_id(option)
        self.note("decisions/options.md", "Options", option,
                  "- [reason] Private staffing limit " + link + " #stated src:[[Private]] @m1 (2026-12-01)",
                  "- [reason] Wrong quote " + link + " #stated src:[[Juniper sync 2026-12-01]] @m4 (2026-12-01)",
                  "- [reason] Maybe fatigue " + link + " #inferred (2026-12-01)")
        run.sync(BINARY, self.root)
        answer = self.lookup("weekend")
        option, = answer["matches"][0]["option"]
        self.assertTrue(option["missing_source"])
        self.assertEqual(option["sources"], [])
        self.assertEqual([r["status"] for r in option["reasons"]], ["unverified", "unverified", "guess"])
        for text in ("Private", "Wrong quote", "fatigue"):
            self.assertNotIn(text, json.dumps(answer))
        self.assertEqual(self.lookup("Weekend", vault="person/bob", code=2), {"status": "unavailable"})

    def test_unresolved_rename_is_incomplete(self):
        run.seed(BINARY, self.root, self.scenario)
        self.note("decisions/options.md", "Options",
                  "- [supersedes] Overnight [[Missing#^0123456789ab]] #stated (2026-12-01)")
        run.sync(BINARY, self.root)
        self.assertEqual(self.lookup("overnight", code=2), {"status": "unavailable"})

    def test_every_pointer_of_a_matching_correction_must_resolve_in_the_project(self):
        run.seed(BINARY, self.root, self.scenario)
        old = "- [rejected] Overnight #stated (2026-12-01)"
        fact = "- [fact] Budget approved #stated (2026-12-01)"
        self.note("outside/other.md", "Other", old)
        outside = "[[Other#^%s]]" % record.line_id(old)
        self.note("decisions/options.md", "Options", old, fact,
                  "- [supersedes] Evening [[Options#^%s]] [[Missing#^%s]] #stated (2026-12-02)"
                  % (record.line_id(old), record.line_id(old)),
                  "- [supersedes] Midnight [[Options#^%s]] %s #stated (2026-12-02)" % (record.line_id(fact), outside),
                  "- [supersedes] Dawn %s #stated (2026-12-02)" % outside)
        run.sync(BINARY, self.root)
        for words in ("Evening", "Overnight", "Midnight", "Dawn"):
            with self.subTest(words=words):
                self.assertEqual(self.lookup(words, code=2), {"status": "unavailable"})

    def test_reverse_reason_and_missing_question(self):
        run.seed(BINARY, self.root, self.scenario)
        why = "- [reason] Support covers one region at a time #stated src:[[Juniper sync 2026-12-01]] @m4 (2026-12-01)"
        option = "- [rejected] Weekend [[Options#^%s]] #stated (2026-12-01)" % record.line_id(why)
        self.note("decisions/options.md", "Options", why, option,
                  "- [decision] Monday [[Options#^%s]] [[Missing#^0123456789ab]] #stated (2026-12-01)"
                  % record.line_id(option))
        run.sync(BINARY, self.root)
        match, = self.lookup("weekend")["matches"]
        self.assertEqual(match["option"][0]["reasons"], [])
        plan, = match["decisions"]
        self.assertEqual(plan["questions"], [])
        self.assertTrue(plan["versions"][0]["incomplete_links"])

    def test_duplicate_messages_mixed_evidence_and_ambiguous_titles(self):
        run.seed(BINARY, self.root, self.scenario)
        self.note("sources/duplicate.md", "Repeated", "m1 Too late", "m1 Too late")
        for name in ("one", "two"):
            self.note("sources/" + name + ".md", "Minutes", "m1 Too late")
        option = "- [rejected] Weekend #stated src:[[Repeated]] @m1 (2026-12-01)"
        link = "[[Options#^%s]]" % record.line_id(option)
        self.note("decisions/options.md", "Options", option,
                  "- [reason] Too late " + link + " #stated src:[[Repeated]] @m1 (2026-12-01)",
                  "- [reason] Support covers one region at a time " + link + " #stated src:[[Juniper sync 2026-12-01]]"
                  " @m4 (unsourced - owner fiat, dispatch) (2026-12-01)",
                  "- [alternative] Overnight #stated src:[[Minutes]] @m1 (2026-12-01)")
        run.sync(BINARY, self.root)
        found, = self.lookup("weekend")["matches"][0]["option"]
        self.assertTrue(found["missing_source"])
        self.assertEqual([r["status"] for r in found["reasons"]], ["unverified", "unverified"])
        self.assertEqual(self.lookup("overnight", code=2), {"status": "unavailable"})

    def test_ambiguous_and_out_of_project_corrections_are_incomplete(self):
        run.seed(BINARY, self.root, self.scenario)
        old = "- [alternative] Overnight #stated (2026-12-01)"
        other = "- [rejected] Midnight #stated (2026-12-01)"
        self.note("decisions/options.md", "Options", old, other,
                  "- [supersedes] Evening [[Options#^%s]] [[Options#^%s]] #stated (2026-12-02)"
                  % (record.line_id(old), record.line_id(other)))
        self.note("plans/plan.md", "Plan", old)
        self.note("outside/update.md", "Update",
                  "- [supersedes] Secret [[Plan#^%s]] #stated (2026-12-02)" % record.line_id(old))
        for project in ("decisions", "plans"):
            self.note(project + "/days.md", "Days", "- [rejected] Wednesday #stated (2026-12-01)")
        run.sync(BINARY, self.root)
        for project in ("decisions", "plans"):
            self.assertEqual(self.lookup("overnight", project=project, code=2), {"status": "unavailable"})
            self.assertEqual(self.lookup("Wednesday", project=project)["status"], "found")

    def test_correction_with_another_original_outside_the_lookup(self):
        run.seed(BINARY, self.root, self.scenario)
        other = "- [alternative] Midnight #stated (2026-12-01)"
        fact = "- [fact] Budget approved #stated (2026-12-01)"
        self.note("outside/other.md", "Other", other)
        self.note("decisions/facts.md", "Facts", fact)
        for title, target in (("Other", other), ("Facts", fact)):
            option = "- [rejected] Overnight %s #stated (2026-12-01)" % title
            self.note("decisions/plan-" + title + ".md", "Plan " + title, option,
                      "- [supersedes] Evening [[Plan %s#^%s]] [[%s#^%s]] #stated (2026-12-02)"
                      % (title, record.line_id(option), title, record.line_id(target)))
        run.sync(BINARY, self.root)
        for words in ("Overnight Other", "Overnight Facts", "Evening"):
            with self.subTest(words=words):
                self.assertEqual(self.lookup(words, code=2), {"status": "unavailable"})

    def test_reopening_with_only_a_stamp(self):
        run.seed(BINARY, self.root, self.scenario)
        option = "- [rejected] Weekend #stated (2026-12-01)"
        self.note("decisions/options.md", "Options", option,
                  "- [supersedes] Reopened [[Options#^%s]] #stated (by:alice 2026-12-02) "
                  "(unsourced - owner fiat, dispatch)" % record.line_id(option))
        run.sync(BINARY, self.root)
        old, new = self.lookup("weekend")["matches"][0]["option"]
        self.assertFalse(old["latest"])
        self.assertEqual(old["valid"]["to"], "2026-12-02")
        self.assertEqual(new["written"], "2026-12-02")
        self.assertIsNone(new["date"])
        self.assertEqual(new["valid"], {})

    def test_direct_statement_and_absent_evidence_on_options_and_decisions(self):
        run.seed(BINARY, self.root, self.scenario)
        for title, marker in (("Direct", " (unsourced - owner fiat, call with Alice)"), ("Bare", "")):
            option = "- [rejected] Weekend #stated%s (2026-12-01)" % marker
            decision = "- [decision] Monday [[%s#^%s]] #stated%s (2026-12-01)" % (
                title, record.line_id(option), marker)
            self.note("decisions/" + title + ".md", title, option, decision)
        run.sync(BINARY, self.root)
        bare, direct = self.lookup("Weekend")["matches"]
        for line in (bare["option"][0], bare["decisions"][0]["versions"][0]):
            self.assertTrue(line["missing_source"])
            self.assertNotIn("unsourced", line)
        for line in (direct["option"][0], direct["decisions"][0]["versions"][0]):
            self.assertEqual(line["unsourced"], "call with Alice")
            self.assertNotIn("missing_source", line)

    def test_an_objection_to_the_reason_does_not_replace_it(self):
        run.seed(BINARY, self.root, self.scenario)
        option = "- [rejected] Split release #stated (2026-12-01)"
        reason = ("- [reason] Support covers one region at a time [[Options#^%s]] "
                  "#stated src:[[Juniper sync 2026-12-01]] @m4 (2026-12-01)") % record.line_id(option)
        self.note("decisions/options.md", "Options", option, reason)
        self.note("decisions/changes.md", "Changes",
                  "- [contradiction] Support now covers all regions [[Options#^%s]] #stated (2026-12-03)"
                  % record.line_id(reason))
        run.sync(BINARY, self.root)
        found, = self.lookup("split release")["matches"][0]["option"][0]["reasons"]
        self.assertTrue(found["latest"])
        self.assertEqual(found["status"], "cited")
        self.assertEqual(found["contradictions"][0]["text"], "Support now covers all regions")

    def test_large_answers_are_incomplete(self):
        run.seed(BINARY, self.root, self.scenario)
        option = "- [alternative] Huge #stated (2026-12-01)"
        for size, count, code in ((64000, 99, 0), (65200, 100, 2)):
            self.note("large/option.md", "Large", "- [alternative] Huge " + "a" * size + " #stated (2026-12-01)")
            self.note("many/option.md", "Many", option, *[
                "- [reason] Reason %d [[Many#^%s]] #hunch (2026-12-01)" % (n, record.line_id(option))
                for n in range(count)])
            run.sync(BINARY, self.root)
            for project in ("large", "many"):
                answer = self.lookup("huge", project=project, code=code)
                self.assertEqual(answer["status"], "unavailable" if code else "found")

    def test_corrected_reason_follows_its_own_pointer(self):
        run.seed(BINARY, self.root, self.scenario)
        option = "- [rejected] Split release #stated (2026-12-01)"
        link = "[[Options#^%s]]" % record.line_id(option)
        reason = "- [reason] Support covers one region at a time " + link + (
            " #stated src:[[Juniper sync 2026-12-01]] @m4 (2026-12-01)")
        self.note("plans/a/options.md", "Options", option, reason,
                  "- [supersedes] Staffing changed [[Options#^%s]] #stated " % record.line_id(reason) +
                  "(unsourced - owner fiat, call with Alice) (2026-12-02)")
        self.note("plans/ab/options.md", "Other", "- [rejected] Split release elsewhere #stated (2026-12-01)")
        run.sync(BINARY, self.root)
        match, = self.lookup("split release", project="plans/a")["matches"]
        original, changed = match["option"][0]["reasons"]
        self.assertEqual((original["status"], original["latest"]), ("cited", False))
        self.assertEqual((changed["text"], changed["latest"]), ("Staffing changed", True))

    def test_limits(self):
        run.seed(BINARY, self.root, self.scenario)
        for count in (6, 201):
            self.note("decisions/many.md", "Many", *[
                "- [alternative] Launch %d #stated (2026-12-01)" % n for n in range(count)],
                "- [rejected] Launch in waves #stated (2026-12-01)")
            run.sync(BINARY, self.root)
            if count == 6:
                answer = self.lookup("launch")
                self.assertEqual(len(answer["matches"]), 5)
                self.assertEqual(answer["matches"][0]["recorded_as"], "rejected")
                self.assertTrue(answer["more"])
            else:
                self.assertEqual(self.lookup("launch", code=2)["status"], "unavailable")


if __name__ == "__main__":
    unittest.main()
