"""Which executions can a reader trace back from the adopted decision?"""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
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

import lineage
import withdraw

HERE = Path(__file__).resolve().parent
WRITERS = HERE.parents[1] / "eval/writers"
REPORTS = (WRITERS / "reports.md").read_text()
RUNS = (WRITERS / "runs.md").read_text()


def checksum(text):
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


class Receipts(unittest.TestCase):
    def setUp(self):
        self.server = lineage.Replay()
        # Give the lift example's paths to Notice the writers' report source.
        old = next(body["loc"]["checksum"] for tool, args, body in self.server.rows
                   if args["note"] == "sources/notice.md" and tool == "read")
        self.server.rows = json.loads(json.dumps(self.server.rows).replace(old, checksum(REPORTS)))
        self.reports = self.source("notice", REPORTS)
        self.runs = self.source("runs", RUNS)

    def source(self, name, text):
        target = dict(vault="org", note="sources/" + name + ".md")
        body = dict(loc=dict(target, checksum=checksum(text)), text=text, truncated=False)
        self.server.rows.append(["read", dict(target, max_lines=2000), body])
        return body

    def inspect(self, *extra):
        return lineage.trace(self.server, "org", "claims.md", "95dc972e5f14",
                             reports=[("org", "sources/notice.md")],
                             runs=[("org", "sources/runs.md"), *extra])

    def withdrawal(self, *markers, run="job-17", result="pass", extra=()):
        digest = next(body["lines"][0] for tool, args, body in self.server.rows
                      if tool == "read" and args["note"] == "digest.md")
        digest["sources"] = [dict(digest["sources"][0], at=m) for m in markers]
        decision = ("org", "digest.md", digest["loc"]["line_id"], result)
        return withdraw.inspect(self.server, "Guard closes", run, [decision],
                                [("org", "sources/notice.md")],
                                [("org", "sources/runs.md"), *extra])

    def test_withdraw_copies_then_add_an_independent_receipt(self):
        self.source("duplicate", RUNS)
        extra = [("org", "sources/duplicate.md")]
        answer = self.withdrawal("m3", "m4", "m6", "m7", extra=extra)
        self.assertEqual(len(answer["withdrawn"]["locations"]), 2)
        decision, = answer["decisions"]
        self.assertTrue(decision["affected"])
        self.assertEqual(decision["status"], "partial access")
        self.assertEqual(decision["support"], [])
        self.assertEqual(decision["unknown"][0]["report"], "outside")
        self.assertEqual(decision["dissent"][0]["run"], "job-18")
        self.assertEqual(decision["dissent"][0]["locations"][0]["lines"], [3, 3])
        self.assertEqual([r["report"] for r in decision["removed_reports"]], ["digest", "relay"])
        path, = decision["removed_reports"][1]["paths"]
        self.assertEqual([h["loc"]["lines"][0] for h in path[-4:]], [5, 4, 2, 2])

        self.source("other", "# Executions\n" + RUNS.splitlines()[1].replace("17", "19"))
        extra.append(("org", "sources/other.md"))
        answer = self.withdrawal("m3", "m4", "m6", "m7", extra=extra)
        self.assertTrue(answer["complete"])
        decision, = answer["decisions"]
        self.assertEqual(decision["status"], "surviving support")
        support, = decision["support"]
        self.assertEqual(support["run"], "job-19")
        self.assertEqual(support["reports"][0]["paths"][0][-1]["loc"], support["locations"][0])
        self.assertEqual(decision["dissent"][0]["run"], "job-18")

    def test_no_support_is_distinct_from_dissent_and_missing_data(self):
        for markers in [("m3", "m4"), ("m3", "m4", "m7")]:
            answer = self.withdrawal(*markers)
            self.assertTrue(answer["complete"])
            self.assertEqual(answer["decisions"][0]["status"], "no visible support")
        decision, = self.withdrawal("m3", "m4", "m7", result="fail")["decisions"]
        self.assertEqual(decision["support"][0]["run"], "job-18")
        self.assertEqual(self.withdrawal("m7")["decisions"][0]["status"], "unaffected")
        for marker in ("m5", "m8"):
            answer = self.withdrawal("m3", marker)
            self.assertFalse(answer["complete"])
            self.assertEqual(answer["decisions"][0]["status"], "partial access")

    def test_different_controls_and_report_disagreement(self):
        text = RUNS.replace("guard-v1", "guard-v2", 1).replace('"fail"', '"pass"')
        self.runs.update(text=text)
        self.runs["loc"]["checksum"] = checksum(text)
        decision, = self.withdrawal("m1", "m7")["decisions"]
        self.assertEqual(decision["status"], "no visible support")
        other, = decision["other_controls"]
        self.assertEqual(other["test"], "guard-v1")
        self.assertFalse(other["reports"][0]["agrees_with_run"])

    def test_copied_pass_cannot_override_a_failure_or_borrow_another_claim(self):
        text = RUNS.replace('"pass"', '"fail"')
        self.runs.update(text=text)
        self.runs["loc"]["checksum"] = checksum(text)
        self.source("other", RUNS.replace("Guard closes", "Guard opens"))
        answer = self.withdrawal("m4", "m7", run="job-18", extra=[("org", "sources/other.md")])
        decision, = answer["decisions"]
        self.assertEqual(decision["status"], "no visible support")
        dissent, = decision["dissent"]
        self.assertEqual(dissent["result"], "fail")
        relay, = dissent["reports"]
        self.assertFalse(relay["agrees_with_run"])
        self.assertEqual([hop["agrees_with_run"] for hop in relay["paths"][0]
                          if hop["via"] == "copy_of"], [False, False])

    def test_gaps_keep_visible_support_and_never_produce_a_complete_zero(self):
        decision, = self.withdrawal("m3", "m5", "m7", run="job-18")["decisions"]
        self.assertEqual(decision["status"], "partial access")
        self.assertEqual(decision["support"][0]["run"], "job-17")
        with patch.object(withdraw, "MAX_PATH_STEPS", 1):
            decision, = self.withdrawal("m4")["decisions"]
            self.assertEqual(decision["status"], "partial access")
            self.assertIn("withdrawal path limit", decision["problems"])
            self.assertIsNone(decision["affected"])
        self.reports["text"] += "\n"
        self.reports["loc"]["checksum"] = checksum(self.reports["text"])
        decision, = self.withdrawal("m4")["decisions"]
        self.assertIsNone(decision["affected"])
        self.assertEqual(decision["status"], "partial access")

    def test_unavailable_selector_and_conflicting_receipts_are_redacted(self):
        hidden = self.withdrawal("m3", run="secret", extra=[("private", "sources/hidden.md")])
        self.assertFalse(hidden["complete"])
        self.assertIsNone(hidden["withdrawn"])
        self.assertNotIn("secret", json.dumps(hidden))
        self.source("conflict", RUNS.replace('"pass"', '"fail"'))
        self.assertEqual(hidden, self.withdrawal("m3", extra=[("org", "sources/conflict.md")]))

    def test_all_routes_to_every_affected_decision(self):
        answer = withdraw.inspect(self.server, "Guard closes", "job-17",
                                  [("org", "claims.md", "95dc972e5f14", "pass"),
                                   ("org", "review.md", "202c8133b040", "pass"),
                                   ("private", "secret.md", "111111111111", "pass")],
                                  [("org", "sources/notice.md")], [("org", "sources/runs.md")])
        self.assertFalse(answer["complete"])
        first, second, missing = answer["decisions"]
        for decision in (first, second):
            self.assertTrue(decision["affected"])
            self.assertEqual([len(r["paths"]) for r in decision["removed_reports"]], [3] * 4)
        self.assertIsNone(missing["affected"])
        self.assertIsNone(missing["decision"])
        self.assertNotIn("secret", json.dumps(answer))

    def test_readable_decision_without_a_matching_catalog_or_reachable_source(self):
        self.source("uncited", REPORTS)
        obs = next(body["lines"][0] for tool, args, body in self.server.rows
                   if tool == "read" and args["note"] == "digest.md")
        target = ("org", "digest.md", obs["loc"]["line_id"], "pass")
        for missing in (False, True):
            if missing:
                self.server.rows = [row for row in self.server.rows
                                    if row[1]["note"] != "sources/notice.md"]
            answer = withdraw.inspect(self.server, "Guard closes", "job-17", [target],
                                      [("org", "sources/uncited.md")], [("org", "sources/runs.md")])
            decision, = answer["decisions"]
            self.assertEqual(decision["decision"], obs["loc"])
            self.assertIsNone(decision["affected"])
            self.assertEqual(decision["status"], "partial access")
            if not missing:
                self.assertEqual(decision["problems"], ["no matching report citations"])

    def test_withdrawal_cli_selection_and_redaction(self):
        digest = next(body["lines"][0] for tool, args, body in self.server.rows
                      if tool == "read" and args["note"] == "digest.md")
        source, = digest["sources"]
        digest["sources"] = [dict(source, at="m3"), dict(source, at="m6")]
        argv = ["withdraw.py", "--root", "demo", "--as", "person:bob",
                "--decision", "org", "digest.md", digest["loc"]["line_id"], "pass",
                "--reports", "org", "sources/notice.md", "--runs", "org", "sources/runs.md"]

        def preview(note, code):
            args = argv + ["--runs", "org", note, "--withdraw", "Guard closes", "job-17"]
            with patch.object(sys, "argv", args), redirect_stdout(StringIO()) as output:
                self.assertEqual(withdraw.main(), code)
            return json.loads(output.getvalue())

        with patch.object(lineage.why, "connect") as connect:
            connect.return_value.__enter__.return_value = self.server
            for claim, run in [("", "job-17"), ("Guard closes", " job-17")]:
                with patch.object(sys, "argv", argv + ["--withdraw", claim, run]):
                    with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as error:
                        withdraw.main()
                    self.assertEqual(error.exception.code, 2)
            connect.assert_not_called()
            self.source("other", "# Executions\n" + RUNS.splitlines()[1].replace("17", "19"))
            full = preview("sources/other.md", 0)
            self.assertEqual(full["decisions"][0]["status"], "surviving support")
            self.server.rows.pop()  # Replay now denies the request for that receipt.
            redacted = preview("sources/other.md", 1)
            self.assertEqual(redacted, preview("sources/absent.md", 1))
            self.assertNotIn("job-19", json.dumps(redacted))
            self.assertEqual(redacted["decisions"][0]["status"], "partial access")

    def test_shortest_path_and_dispute(self):
        self.source("copy", RUNS)
        result = self.inspect(("org", "sources/copy.md"))
        view = result["receipts"]
        self.assertFalse(result["complete"])
        self.assertEqual(view["document_count"], 1)
        self.assertEqual(view["execution_count"], 2)
        self.assertEqual(len(result["origins"][0]["shortest_path"]), 2)
        passed, failed = view["executions"]
        self.assertEqual(passed["reports"], ["bench", "digest", "relay", "watch"])
        self.assertEqual(failed["reports"], ["rerun"])
        self.assertEqual([row["report"] for row in view["unknown"]], ["outside", "rumour"])
        self.assertEqual([len(row["path"]) for row in view["executions"]], [3, 3])
        comparison, = view["comparisons"]
        self.assertEqual(comparison["status"], "disputed")
        self.assertEqual(len(comparison["outcomes"]["pass"]["job-17"]), 2)
        self.assertIn("disputed", lineage.render(result))

    def test_reports_cannot_outvote_a_receipt(self):
        text = RUNS.replace('"pass"', '"fail"')
        self.runs["text"] = text
        self.runs["loc"]["checksum"] = checksum(text)
        result = self.inspect()
        view = result["receipts"]
        self.assertEqual(view["comparisons"][0]["status"], "consistent")
        first, second = view["executions"]
        self.assertEqual([first["result"], second["result"]], ["fail", "fail"])
        self.assertEqual(first["disagreements"], dict.fromkeys(first["reports"], "pass"))
        self.assertIn("Reports disagree", lineage.render(result))

    def test_only_cited_message_and_its_copy_chain(self):
        for tool, args, body in self.server.rows:
            if tool == "read" and args["note"] in ("claims.md", "digest.md"):
                for ref in body["lines"][0]["sources"]:
                    if ref["target"] == "Notice":
                        ref["at"] = "m4"
        # The direct path mixes titles and a marker. Only Digest's single
        # source can be paired with its marker without guessing.
        result = self.inspect()
        self.assertFalse(result["complete"])
        execution, = result["receipts"]["executions"]
        self.assertEqual(execution["reports"], ["relay"])
        self.assertEqual([h["loc"]["lines"][0] for h in execution["path"][-4:]], [5, 4, 2, 2])
        self.assertEqual(result["receipts"]["comparisons"][0]["status"], "single")

    def test_a_verified_failure_is_complete_but_an_unknown_is_not(self):
        digest = next(body["lines"][0] for tool, args, body in self.server.rows
                      if tool == "read" and args["note"] == "digest.md")
        for marker, complete in [("m7", True), ("m5", False), ("m8", False), ("p.2", False)]:
            digest["sources"][0]["at"] = marker
            result = lineage.trace(self.server, "org", "digest.md", digest["loc"]["line_id"],
                                   reports=[("org", "sources/notice.md")],
                                   runs=[("org", "sources/runs.md")])
            self.assertEqual(result["complete"], complete)
            view = result["receipts"]
            self.assertEqual([r["result"] for r in view["executions"]], ["fail"] if complete else [])
            self.assertEqual(view["inputs_complete"], marker in ("m7", "m5"))

    def test_cli_dispute_is_complete_when_both_citations_resolve(self):
        digest = next(body["lines"][0] for tool, args, body in self.server.rows
                      if tool == "read" and args["note"] == "digest.md")
        source, = digest["sources"]
        digest["sources"] = [dict(source, at="m1"), dict(source, at="m7")]
        argv = ["lineage.py", "--replay", "--vault", "org", "--note", "digest.md",
                "--line-id", digest["loc"]["line_id"], "--json",
                "--reports", "org", "sources/notice.md", "--runs", "org", "sources/runs.md"]
        with patch.object(lineage, "Replay", return_value=self.server), patch.object(sys, "argv", argv):
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(lineage.main(), 0)
        result = json.loads(output.getvalue())
        self.assertTrue(result["complete"])
        self.assertEqual(result["receipts"]["comparisons"][0]["status"], "disputed")
        self.assertIn("runner IDs", result["limits"])

    def test_document_count_includes_ordinary_citations(self):
        result = lineage.trace(self.server, "org", "claims.md", "41dd9bed37a1",
                               reports=[("org", "sources/notice.md")],
                               runs=[("org", "sources/runs.md")])
        self.assertEqual(result["receipts"]["document_count"], 2)
        self.assertEqual([g["source"]["note"] for g in result["origins"]],
                         ["sources/notice.md", "sources/visit.md"])

    def test_unavailable_changed_and_conflicting_records(self):
        for source in (self.runs, self.reports):
            source["text"] += "\n"
            result = self.inspect()
            self.assertFalse(result["complete"])
            self.assertEqual(result["receipts"]["execution_count"], 0)
            self.assertEqual(result["receipts"]["comparisons"], [])
            source["text"] = source["text"][:-1]
        self.reports["text"] += "\n"
        self.reports["loc"]["checksum"] = checksum(self.reports["text"])
        self.assertEqual(self.inspect()["receipts"]["execution_count"], 0)
        self.reports.update(text=REPORTS)
        self.reports["loc"]["checksum"] = checksum(REPORTS)
        self.source("conflict", RUNS.replace('"pass"', '"fail"'))
        result = self.inspect(("org", "sources/conflict.md"))
        execution, = result["receipts"]["executions"]
        self.assertEqual(execution["run"], "job-18")
        self.assertEqual(len(result["receipts"]["unknown"]), 6)


@unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH for the live writers evaluation")
class Writers(unittest.TestCase):
    def test_withdrawal_for_two_readers_and_the_same_decision(self):
        binary = os.environ["EXOGRAPH"]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = dict(os.environ, HOME=directory)
            (root / "exograph.toml").write_text(
                'schema = 2\norganisation = "guard"\n[people.alice]\n[people.bob]\n')
            public = root / "vaults/org/sources"
            private = root / "vaults/person/alice/sources"
            public.mkdir(parents=True)
            private.mkdir(parents=True)
            (public / "runs.md").write_text(RUNS)
            other = "# Executions\n" + RUNS.splitlines()[1].replace("17", "19") + "\n"
            (private / "other.md").write_text(other)
            choice = "[decision] Keep the guard. #stated src:[[Reports]] (2026-12-26)"
            (public.parent / "choice.md").write_text("# Choice\n\n- " + choice + "\n")
            line_id = hashlib.sha256(choice.encode()).hexdigest()[:12]

            def sync(*messages):
                lines = REPORTS.splitlines()
                (public / "reports.md").write_text("\n".join(lines[i] for i in (0, *messages)) + "\n")
                subprocess.run([binary, "sync", "--root", root, "--no-fetch"], env=env,
                               check=True, stdout=subprocess.DEVNULL)

            def preview(actor, private_note=None, code=0):
                cmd = [sys.executable, HERE / "withdraw.py", "--binary", binary, "--root", root,
                       "--as", "person:" + actor, "--decision", "org", "choice.md", line_id, "pass",
                       "--withdraw", "Guard closes", "job-17", "--reports", "org", "sources/reports.md",
                       "--runs", "org", "sources/runs.md"]
                if private_note:
                    cmd.extend(["--runs", "person/alice", private_note])
                answer = subprocess.run(cmd, env=env, text=True, capture_output=True)
                self.assertEqual(answer.returncode, code, answer.stderr)
                return json.loads(answer.stdout)

            sync(1, 3, 4)
            copies, = preview("alice")["decisions"]
            self.assertEqual(copies["status"], "no visible support")
            self.assertEqual(len(copies["removed_reports"]), 3)
            sync(1, 3, 4, 6, 7)
            alice = preview("alice", "sources/other.md")
            decision, = alice["decisions"]
            self.assertEqual(decision["decision"], copies["decision"])
            self.assertEqual(decision["status"], "surviving support")
            self.assertEqual([s["run"] for s in decision["support"]], ["job-19"])
            self.assertEqual([s["run"] for s in decision["dissent"]], ["job-18"])
            bob = preview("bob", "sources/other.md", 1)
            self.assertEqual(bob, preview("bob", "sources/absent.md", 1))
            self.assertEqual(bob["decisions"][0]["status"], "partial access")
            for hidden in ("person/alice", "other.md", checksum(other), "job-19"):
                self.assertNotIn(hidden, json.dumps(bob))
            shutil.rmtree(root / "index")
            sync(1, 3, 4, 6, 7)
            self.assertEqual(alice, preview("alice", "sources/other.md"))
            self.assertEqual(bob, preview("bob", "sources/other.md", 1))

    def test_adoption_after_retries_and_rebuild(self):
        binary = os.environ["EXOGRAPH"]
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            env = dict(os.environ, HOME=directory)
            root = work / "guard/root"
            subprocess.run([sys.executable, WRITERS / "run.py", "--binary", binary,
                            "--notes", "1", "--out", work / "race.json", "--keep", root.parent],
                           env=env, check=True, stdout=subprocess.DEVNULL)
            parts = json.loads((work / "race.json").read_text())["parts"]
            race = next(p["independence"] for p in parts if "independence" in p)
            team = root / "vaults/team/floor"
            refs = " ".join("[[Uncertain count#^" + r["observation"]["line_id"] + "]]"
                            for r in race["reports"])
            (team / "review.md").write_text(
                f"# Review\n\n- [endorsed] Checked {refs} #stated (2026-12-26)\n")
            decision = "[decision] Keep the guard. #stated src:[[Review]] (2026-12-26)"
            (team / "choice.md").write_text("# Choice\n\n- " + decision + "\n")
            (team / "sources/copy.md").write_text("\n".join(RUNS.splitlines()[:2]) + "\n")

            def sync():
                subprocess.run([binary, "sync", "--root", root, "--no-fetch"], env=env,
                               check=True, stdout=subprocess.DEVNULL)

            def inspect(actor, private="sources/other.md"):
                cmd = [sys.executable, HERE / "lineage.py", "--binary", binary, "--root", root,
                       "--as", "person:" + actor, "--vault", "team/floor", "--note", "choice.md",
                       "--line-id", hashlib.sha256(decision.encode()).hexdigest()[:12], "--json",
                       "--reports", "team/floor", "sources/reports.md",
                       "--runs", "team/floor", "sources/runs.md",
                       "--runs", "team/floor", "sources/copy.md",
                       "--runs", "person/alice", private]
                run = subprocess.run(cmd, env=env, text=True, capture_output=True)
                self.assertEqual(run.returncode, 1, run.stderr)
                return json.loads(run.stdout)

            sync()
            bob = inspect("bob")
            self.assertEqual(bob, inspect("bob", "sources/absent.md"))
            self.assertNotIn("person/alice", json.dumps(bob))
            self.assertEqual(bob["origin_count"], 1)
            view = bob["receipts"]
            self.assertEqual([r["run"] for r in view["executions"]], race["origins"])
            self.assertEqual([r["report"] for r in view["unknown"]], race["unknown"])
            self.assertEqual(view["comparisons"][0]["status"], "disputed")
            self.assertEqual(len(view["comparisons"][0]["outcomes"]["pass"]["job-17"]), 2)
            for execution in view["executions"]:
                path = execution["path"]
                self.assertEqual([h["via"] for h in path], ["claim", "src", "endorses", "src", "run"])
                self.assertIn(path[2]["loc"], [r["observation"] for r in race["reports"]
                                               if r["execution"] == execution["run"]
                                               and r["loc"] == path[3]["loc"]])
            alice = inspect("alice")
            self.assertEqual(alice["receipts"]["execution_count"], 3)
            self.assertIn("person/alice", json.dumps(alice))
            shutil.rmtree(root / "index")
            sync()
            self.assertEqual(inspect("bob"), bob)
            self.assertEqual(inspect("alice"), alice)
