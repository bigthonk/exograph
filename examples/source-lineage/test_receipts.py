"""Which executions can a reader trace back from the adopted decision?"""

from contextlib import redirect_stdout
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
