"""The lift questions from eval/continuity, with explicit citations."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import record
import lineage

HERE = Path(__file__).resolve().parent
EARLY = "95dc972e5f14"
LATE = "41dd9bed37a1"
GAPS = "0491b7b99873"


def trace(server, line=LATE):
    return lineage.trace(server, "org", "claims.md", line)


class Lift(unittest.TestCase):
    def setUp(self):
        self.server = lineage.Replay()

    def test_reports_are_not_origins(self):
        for line, direct, paths in [(EARLY, 3, [3]), (LATE, 5, [4, 1])]:
            # The one-hop baseline counts each intermediate report again.
            baseline = next(body for tool, args, body in self.server.rows
                            if tool == "links" and args["note"] == "claims.md"
                            and args["line_id"] == line)
            self.assertEqual(len(baseline["edges"]), direct)
            result = trace(self.server, line)
            self.assertTrue(result["complete"])
            self.assertEqual(result["origin_count"], len(paths))
            self.assertEqual([len(g["paths"]) for g in result["origins"]], paths)
            self.assertEqual(result["origins"][0]["source"]["note"], "sources/notice.md")
            self.assertIn(["claims.md", "scout.md", "digest.md", "sources/notice.md"],
                          [[hop["loc"]["note"] for hop in path]
                           for path in result["origins"][0]["paths"]])

    def test_cycle_and_missing(self):
        result = trace(self.server, GAPS)
        self.assertFalse(result["complete"])
        self.assertEqual(result["origin_count"], 1)
        self.assertEqual({gap["reason"] for gap in result["gaps"]},
                         {"cycle", "unresolved citation"})

    def test_endorsement_selects_just_one_line(self):
        result = lineage.trace(self.server, "org", "review.md", "202c8133b040")
        self.assertTrue(result["complete"])
        self.assertEqual(result["origin_count"], 1)
        paths = result["origins"][0]["paths"]
        self.assertEqual(len(paths), 3)
        for path in paths:
            self.assertEqual(path[1]["via"], "endorses")
            self.assertEqual(path[1]["loc"]["line_id"], EARLY)

    def test_stable_cli_and_exit(self):
        for line, code in ((LATE, 0), (GAPS, 1)):
            cmd = [sys.executable, str(HERE / "lineage.py"), "--replay", "--vault", "org",
                   "--note", "claims.md", "--line-id", line]
            result = trace(self.server, line)
            for extra, expected in [([], lineage.render(result)),
                                    (["--json"], json.dumps(result, sort_keys=True, indent=2))]:
                run = subprocess.run(cmd + extra, capture_output=True, text=True)
                self.assertEqual(run.returncode, code)
                self.assertEqual(run.stdout, expected + "\n")
                self.assertEqual(run.stderr, "")
                self.assertIn("independence", run.stdout)
        # No dependence on delivery order.
        for _, _, body in self.server.rows:
            body.get("edges", []).reverse()
        self.assertEqual(trace(self.server), trace(lineage.Replay()))

    def test_budgets(self):
        for name, reason in [("MAX_VISITS", "visit limit"), ("MAX_DEPTH", "depth limit")]:
            with patch.object(lineage, name, 1):
                result = trace(self.server)
                self.assertFalse(result["complete"])
                self.assertIn(reason, [gap["reason"] for gap in result["gaps"]])

    def test_diamond_across_pages_and_repeated_edges(self):
        expected = trace(self.server)
        for tool, args, body in self.server.rows:
            if tool == "links" and args["line_id"] == LATE:
                original = body["edges"]
                body.update(more=True, cursor="next", edges=original[:2])
                self.server.rows.append([tool, dict(args, cursor="next"),
                                         dict(more=False, edges=original[1:])])
                break
        self.assertEqual(trace(self.server), expected)
        with patch.object(lineage, "MAX_PAGES", 1):
            result = trace(self.server)
            self.assertFalse(result["complete"])
            self.assertIn("citations links page limit", [gap["reason"] for gap in result["gaps"]])
            self.assertGreater(result["origin_count"], 0)

    def test_incomplete_inputs(self):
        for problem, reason in [("duplicate", "missing or ambiguous observation"),
                                ("cut", "citations unavailable or cut page"),
                                ("truncated", "read limit"), ("changed", "changed observation"),
                                ("failed page", "citations unavailable or cut page"),
                                ("missing edge", "citation targets disagree")]:
            server = lineage.Replay()
            for tool, args, body in server.rows:
                if args.get("note") != "claims.md":
                    continue
                if tool == "read":
                    if problem == "duplicate":
                        body["lines"].append(body["lines"][1])
                    elif problem == "truncated":
                        body.update(truncated=True, next=[6, 8])
                    elif problem == "changed":
                        body["loc"]["checksum"] = "new"
                elif args["line_id"] == LATE and "relation" in args["kind"]:
                    if problem == "cut":
                        body["edges"][0]["cut"] = True
                    elif problem == "failed page":
                        body.update(more=True, cursor="next")
                    elif problem == "missing edge":
                        body["edges"].pop()
            result = trace(server)
            self.assertFalse(result["complete"], problem)
            self.assertIn(reason, [gap["reason"] for gap in result["gaps"]], problem)
            self.assertEqual(result["origin_count"], {"failed page": 2, "missing edge": 1}
                             .get(problem, 0), problem)

    def test_alias_and_missing_anchor_preserve_valid_paths(self):
        for tool, args, body in self.server.rows:
            if tool == "read" and args["note"] == "claims.md":
                obs = body["lines"][1]
                obs["sources"].append(dict(target="Notice alias", resolved=True))
                obs["anchors"].append(dict(anchor="code://org/project/tool@1234567"))
        result = trace(self.server)
        self.assertEqual(result["origins"], trace(lineage.Replay())["origins"])
        self.assertEqual({gap["reason"] for gap in result["gaps"]},
                         {"citation targets disagree", "anchor targets disagree"})

    def test_cut_source_text_and_failed_read_cache(self):
        for tool, args, body in self.server.rows:
            if args["note"] == "sources/notice.md":
                body.update(cut=True)
                self.assertEqual(args["max_lines"], 1)
                self.assertEqual(trace(self.server), trace(lineage.Replay()))
                body["loc"]["checksum"] = "changed"
        with patch.object(self.server, "call", wraps=self.server.call) as calls:
            result = trace(self.server)
            self.assertEqual(result["origin_count"], 1)
            self.assertEqual(len(result["gaps"]), 4)
            self.assertEqual(sum(call.args[1]["note"] == "sources/notice.md"
                                 for call in calls.call_args_list), 1)

    def test_garden_replay_and_served_overflow(self):
        server = lineage.Replay(garden=True)
        target = ("org", "watering.md", "58c5a310473c")
        result = lineage.trace(server, *target)
        self.assertTrue(result["complete"])
        self.assertEqual(result["origin_count"], 1)
        self.assertEqual(len(result["served"]), 2)
        self.assertEqual(len({item["to"]["checksum"] for item in result["served"]}), 2)
        self.assertNotIn("person/alice", lineage.render(result))

        # Simulate five pages of evidence for the same citation.
        args, body = next((a, b) for _, a, b in server.rows if a.get("kind") == ["evidence"])
        edge = body["edges"][0]
        for page in range(5):
            if page:
                body = {}
                server.rows.append(["links", dict(args, cursor=str(page)), body])
            body.update(more=page < 4, edges=[
                dict(edge, to=dict(repo="example", commit=f"{50 * page + i:040x}"))
                for i in range(50)])
            if body["more"]:
                body["cursor"] = str(page + 1)
        partial = lineage.trace(server, *target)
        self.assertEqual(partial["origins"], result["origins"])
        self.assertEqual(len(partial["served"]), 200)
        self.assertEqual(partial["gaps"][0]["reason"], "served links page limit")

    def test_pinned_versions_and_served_only(self):
        # Simulate two resolved pins, plus one unrelated served file.
        for tool, args, body in self.server.rows:
            if args["note"] != "claims.md":
                continue
            if tool == "read":
                obs = body["lines"][1]
                obs["sources"] = []
                loc = obs["loc"]
            elif args["line_id"] == LATE and "anchor" in args["kind"]:
                body["edges"] = []
                pins = body["edges"]
                for digit in "ab":
                    commit = digit * 40
                    anchor = dict(anchor="code://org/project/tool/main.rs@" + commit, drift="none")
                    obs["anchors"].append(anchor)
                    target = dict(repo="org/project/tool", path="main.rs", commit=commit)
                    body["edges"].append({"kind": "anchor", "depth": 1, "drift": anchor,
                                          "from": loc, "to": target})
            elif args["line_id"] == LATE:
                body["edges"].append({"kind": "evidence", "depth": 1, "from": loc,
                                      "to": dict(repo="other", commit="c" * 40)})
        result = trace(self.server)
        self.assertTrue(result["complete"])
        self.assertEqual(result["origin_count"], 1)
        self.assertEqual(result["origins"][0]["versions"], ["a" * 40, "b" * 40])
        self.assertNotIn("other", json.dumps(result["origins"]))
        self.assertEqual(len(result["served"]), 1)
        for pin in pins:
            del pin["to"]["path"]
            pin["drift"]["anchor"] = pin["drift"]["anchor"].replace("/main.rs", "")
        self.assertEqual(trace(self.server)["origin_count"], 2)
        anchor["drift"] = "unresolved"
        self.assertFalse(trace(self.server)["complete"])


@unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH for portable server checks")
class Portable(unittest.TestCase):
    binary = os.environ.get("EXOGRAPH")

    def test_record_and_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(record.record(self.binary, root), (HERE / "lift.jsonl").read_text())
            with lineage.why.connect(self.binary, root, ["--as", "person:alex"]) as server:
                for line in (EARLY, LATE, GAPS):
                    self.assertEqual(trace(server, line), trace(lineage.Replay(), line))

    def test_restricted_view_and_versions(self):
        # Reuse the Garden walk's two actual served versions and one private note.
        import demo
        import hashlib

        def checksum(text):
            return "sha256:" + hashlib.sha256(text.encode()).hexdigest()

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            line, _ = demo.seed(self.binary, root)

            def run(actor, *extra):
                cmd = [sys.executable, str(HERE / "lineage.py"), "--root", root,
                       "--binary", self.binary, "--as", actor, "--vault", "org",
                       "--note", "watering.md", "--line-id", line]
                return subprocess.check_output(cmd + list(extra), text=True)

            visible = json.loads(run("person:alice", "--json"))
            self.assertEqual(visible["origin_count"], 1)
            self.assertEqual(visible["origins"][0]["versions"], [checksum(demo.SECOND)])
            self.assertEqual({e["to"]["checksum"] for e in visible["served"]},
                             set(map(checksum, [demo.FIRST, demo.SECOND, demo.PRIVATE])))
            visible["served"] = [e for e in visible["served"] if e["to"]["vault"] == "org"]
            self.assertEqual(len(visible["served"]), 2)
            self.assertEqual(json.loads(run("person:bob", "--json")), visible)
            self.assertEqual(run("person:bob"), lineage.render(visible) + "\n")
            self.assertNotIn(checksum(demo.PRIVATE), json.dumps(visible))
            self.assertNotIn("person/alice", json.dumps(visible))
