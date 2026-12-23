"""Offline check of eval/drift_review.md against the portable binary."""

import argparse
from contextlib import redirect_stdout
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

import review
import sample

HERE = Path(__file__).resolve().parent
BINARY = review.BINARY
EXPECTED = sample.EXPECTED


class ReviewTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        sample.isolate_git(work.name)
        self.root = sample.seed(BINARY, Path(work.name).resolve() / "root", "doubled")

    def cli(self, *args, identity="person:ines"):
        return subprocess.check_output([
            sys.executable, HERE / "review.py", "--root", self.root.path, "--binary", BINARY,
            "--as", identity, *args], encoding="utf-8")

    def report(self, *args):
        return json.loads(self.cli("--json", *args))

    def test_history(self):
        want = EXPECTED["decision"]
        notes = {"delivery.md": HERE / "delivery.md",
                 "retries.md": sample.PROJECT / "demo/decision/root/vaults/org/retries.md"}
        originals = {name: path.read_text(encoding="utf-8").splitlines()
                     for name, path in notes.items()}
        for name, rev in sample.REVISIONS.items():
            with self.subTest(name=name):
                self.root.move_to(rev)
                report = self.report()
                self.assertFalse(report["incomplete"], report["reasons"])
                groups = report["groups"]
                for group in groups.values():
                    for row in group:
                        loc = row["decision"]
                        source = originals[loc["note"]][loc["lines"][0] - 1]
                        self.assertEqual(row["text"], source)
                        self.assertIn(row["pin"]["anchor"], source)
                unknown = groups["unresolved"]
                self.assertEqual([(row["pin"]["anchor"], "head" in row["pin"]) for row in unknown],
                                 [(p["anchor"], p["has_head"]) for p in EXPECTED["unresolved"]])
                for row in unknown:
                    self.assertEqual(row["pin"]["drift"], "unresolved")
                    self.assertEqual(row["pinned"]["error"], "not_found")
                self.assertIsNone(unknown[0]["current"])

                rows = groups["changed"] + groups["missing"]
                state = rev["drift"]["decision"]
                line_state = rev["drift"]["alternative"]
                anchors = []
                if state != "none":
                    anchors.append(want["anchor"])
                if line_state != "none":
                    anchors.append(want["alternative"]["anchor"])
                if name in ("moved", "removed"):
                    anchors.append(want["alternative"]["anchor"].replace("#L6-L7", "#L1"))
                self.assertCountEqual([row["pin"]["anchor"] for row in rows], anchors)
                for row in rows:
                    pin = row["pin"]
                    self.assertEqual(pin["head"], rev["commit"])
                    self.assertEqual(row["author"]["actor"], want["author"])
                    self.assertEqual(row["superseded_by"], [])
                    if row["decision"]["note"] == "delivery.md":
                        self.assertEqual(pin["basis"], "lines")
                        self.assertEqual(pin["drift"], line_state)
                        first = "#L1@" in pin["anchor"]
                        span = [1, 1] if first else [6, 7]
                        original = ('"""Deliver webhooks to the print gateway."""\n' if first
                                    else want["alternative"]["pinned_text"])
                        self.assertEqual(row["pinned"]["loc"]["lines"], span)
                        self.assertEqual(row["pinned"]["loc"]["commit"],
                                         sample.REVISIONS["pinned"]["commit"])
                        self.assertEqual(row["pinned"]["text"], original)
                        if line_state == "gone":
                            self.assertIn(row, groups["missing"])
                            self.assertIsNone(row["current"])
                        else:
                            self.assertIn(row, groups["changed"])
                            self.assertEqual(row["current"]["loc"]["commit"], rev["commit"])
                            self.assertEqual(row["current"]["loc"]["lines"], span)
                            self.assertEqual(row["current"]["text"], "\n\n")
                        continue
                    self.assertEqual(row["decision"]["line_id"], want["line_id"])
                    self.assertEqual(row["valid"], {"from": want["from"]})
                    self.assertEqual(pin["drift"], state)
                    self.assertEqual(pin["anchor"], want["anchor"])
                    self.assertEqual(row["pinned"]["text"], want["pinned_text"])
                    self.assertEqual(row["pinned"]["loc"]["lines"], [6, 7])
                    if state == "gone":
                        self.assertIn(row, groups["missing"])
                        self.assertIsNone(row["current"])
                    else:
                        self.assertIn(row, groups["changed"])
                        self.assertEqual(row["current"]["loc"]["commit"], rev["commit"])
                        self.assertEqual(row["current"]["loc"]["lines"], [12, 14])
                        if name == "doubled":
                            self.assertEqual(row["current"]["text"],
                                             EXPECTED["correction"]["pinned_text"])
                            self.assertEqual(unknown[1]["current"], row["current"])

    def test_pages_and_scope(self):
        whole = self.report()["groups"]
        rows = {name: [] for name in whole}
        args = ["--limit", "1"]
        for i in range(3):
            page = self.report(*args)
            self.assertTrue(page["incomplete"])
            self.assertEqual(page["more"], i < 2)
            for name, group in page["groups"].items():
                rows[name].extend(group)
            args = ["--limit", "1", "--cursor", page["cursor"]]
        self.assertEqual(rows, whole)
        self.assertIn("INCOMPLETE", self.cli("--limit", "1"))
        self.assertEqual(self.report("--path", "retries.md", "--vault", "org")["groups"],
                         {"changed": [whole["changed"][1]], "missing": [], "unresolved": []})
        private = self.report("--vault", "person/ines")
        self.assertFalse(any(private["groups"].values()))

    def test_correction_and_rebuild(self):
        vault = self.root.path / "vaults"

        def files():
            return {p: p.read_bytes() for p in vault.rglob("*") if p.is_file()}

        before = files()
        uncorrected = self.report()
        text = self.cli()
        for fragment in ("org/retries.md:13 #^36cd3fcafaac by person:mara",
                         EXPECTED["decision"]["anchor"], "lines 6–7", "lines 12–14",
                         "return 30 * 2", "UNRESOLVED (2)"):
            self.assertIn(fragment, text)
        self.assertNotIn("superseded by", text)
        self.assertEqual(files(), before)

        correction = json.loads((sample.PROJECT / "demo/decision/correction.json").read_text())
        written, = self.root.call("theo", "note_append", **correction)["written"]
        rev = sample.REVISIONS["doubled"]
        self.root.index(rev)
        result = self.report()

        def delivery(report):
            return [row for group in report["groups"].values() for row in group
                    if row["decision"]["note"] == "delivery.md"]

        self.assertEqual(delivery(result), delivery(uncorrected))
        decision, = [row for row in result["groups"]["changed"]
                     if row["decision"]["note"] == "retries.md"]
        by, = decision["superseded_by"]
        self.assertEqual(by["line_id"], written["line_id"])
        self.assertEqual(decision["valid"]["to"], EXPECTED["correction"]["from"])
        self.assertIn("superseded by org/retries.md:14", self.cli())
        shutil.rmtree(self.root.path / "index")
        self.root.index(rev)
        self.assertEqual(self.report(), result)

    def test_private_decision(self):
        self.root.call("mara", "note_append", vault="person/mara", note="private.md",
                       title="Private", observations=[{
                           "category": "decision", "provenance": "stated",
                           "text": "Keep a private copy of " + EXPECTED["decision"]["anchor"],
                       }])
        self.root.index(sample.REVISIONS["doubled"])
        self.assertIn("person/mara/private.md", self.cli(identity="person:mara"))
        self.assertNotIn("private.md", self.cli())
        self.assertNotIn("Keep a private copy", self.cli("--json"))

    def test_bounds(self):
        args = argparse.Namespace(vault=None, path=None, cursor=None, limit=2, allow_skip=False,
                                  binary=BINARY, root=self.root.path, identity="person:ines")
        with patch.object(review, "MAX_ANCHORS", 1), patch.object(review, "MAX_LINES", 1):
            result = review.review(args)
        self.assertTrue(result["incomplete"])
        self.assertTrue(result["more"])
        self.assertIsNone(result["cursor"])
        self.assertEqual(sum(map(len, result["groups"].values())), 1)
        self.assertIn("code excerpt shortened", result["reasons"])
        self.assertIn("anchor limit", " ".join(result["reasons"]))
        for extra in ({"partial": [{}]}, {"unindexed": {"notes": True}}):
            with patch.object(review, "call", return_value={"more": False, "hits": [], **extra}):
                self.assertTrue(review.review(args)["incomplete"])
        loc = {"vault": "org", "note": "delivery.md", "lines": [12, 12],
               "line_id": "2620405d64f6"}
        cut = {"more": True, "cursor": "next", "hits": [
            {"loc": loc, "line": {"cut": True, "category": "decision", "loc": loc,
                                  "anchors": [{"drift": "none"}]}}]}
        with patch.object(review, "call", return_value=cut):
            result = review.review(args)
        self.assertIsNone(result["cursor"])
        self.assertIn("search cut", " ".join(result["reasons"]))
        self.assertFalse(any(result["groups"].values()))
        self.assertEqual(result["inspect"], [loc])
        output = StringIO()
        with redirect_stdout(output):
            review.show(result)
        self.assertIn("org/delivery.md:12 #^2620405d64f6", output.getvalue())

    def test_distinct_code_excerpts(self):
        output = StringIO()
        with redirect_stdout(output):
            review.show_code("pinned", {"loc": {"lines": [6, 7]}, "truncated": False,
                                        "text": 'return r"\\t"\nreturn r"\t"\n'})
        self.assertEqual(output.getvalue().splitlines()[1:],
                         ['       6 | return r"\\\\t"', '       7 | return r"\\t"'])
        for text in ("retry", "retry\n"):
            output = StringIO()
            with redirect_stdout(output):
                review.show_code("current", {"loc": {"path": "jobs"}, "truncated": False,
                                             "text": text})
            self.assertEqual("No newline" in output.getvalue(), text == "retry")

    def test_ascii_terminal(self):
        with patch.dict(os.environ, PYTHONIOENCODING="ascii"):
            self.assertIn("INCOMPLETE", self.cli("--limit", "1"))

    def test_oversized_decision(self):
        # The second hit alone exceeds a one-anchor budget.
        args = argparse.Namespace(vault=None, path=None, cursor=self.report("--limit", "1")["cursor"],
                                  limit=1, allow_skip=False, binary=BINARY, root=self.root.path,
                                  identity="person:ines")
        with patch.object(review, "MAX_ANCHORS", 1):
            blocked = review.review(args)
            self.assertTrue(blocked["more"])
            self.assertIsNone(blocked["cursor"])
            args.allow_skip = True
            partial = review.review(args)
        self.assertTrue(partial["incomplete"])
        self.assertIn("anchor limit", " ".join(partial["reasons"]))
        self.assertEqual(len(partial["groups"]["unresolved"]), 1)
        last = self.report("--limit", "1", "--cursor", partial["cursor"])
        self.assertEqual(last["groups"]["changed"][0]["decision"]["note"], "retries.md")

    def test_explicit_arguments(self):
        # A leading ./ must select this file even if it isn't on PATH.
        binary = self.root.path / "local-exograph"
        binary.symlink_to(BINARY)
        cmd = [sys.executable, HERE / "review.py", "--root", self.root.path,
               "--as", "person:ines", "--binary", "./local-exograph"]
        for flag in ("--vault", "--path", "--cursor", "--root", "--as", "--binary"):
            result = subprocess.run([*cmd, flag, ""], cwd=self.root.path, capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn(f"{flag} cannot be empty".encode(), result.stderr)
            self.assertFalse(result.stdout)
        self.assertIn(b"CHANGED (2)", subprocess.check_output(cmd, cwd=self.root.path))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=BINARY)
    BINARY = parser.parse_args().binary.resolve()
    unittest.main(argv=[sys.argv[0]], verbosity=2)
