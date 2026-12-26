"""Can Ines still see what changed when the cited file moves?"""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import moves
import review
import sample

HERE = Path(__file__).resolve().parent
BINARY = review.BINARY
PIN = sample.REVISIONS["pinned"]["commit"]


class MoveTest(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        sample.isolate_git(home.name)
        self.root = sample.seed(BINARY, Path(home.name).resolve() / "root", "pinned")

    def git(self, *args, **kwargs):
        return subprocess.check_output(["git", "-C", self.root.mirror, *args], **kwargs)

    def change(self, *paths, edit=None):
        body = self.git("show", "pinned:retry.py")
        if edit:
            body = body.replace(b"return 30\n", edit)
        commands = b"D retry.py\n"
        for path in paths:
            commands += f"M 100644 inline {path}\ndata {len(body)}\n".encode() + body + b"\n"
        self.git("fast-import", "--quiet", "--done", input=(
            b"commit refs/heads/main\ncommitter Ines <ines@example.test> 1789990000 +0000\n"
            b"data 4\nmove\nfrom refs/heads/main^0\n" + commands + b"\ndone\n"))
        commit = self.git("rev-parse", "HEAD").decode().strip()
        self.root.index({"commit": commit})
        return commit

    def cli(self, *args):
        return subprocess.check_output([
            sys.executable, HERE / "review.py", "--root", self.root.path,
            "--as", "person:ines", "--binary", BINARY, *args], encoding="utf-8")

    def rows(self, *args):
        report = json.loads(self.cli("--json", *args))
        return [r for group in report["groups"].values() for r in group]

    def symbol(self):
        row, = self.rows("--find-moves", "--path", "retries.md")
        return row["moves"]

    def test_rename(self):
        head = self.change("new name.py")
        vault = self.root.path / "vaults"

        def snapshot():
            return {p: p.read_bytes() for p in vault.rglob("*") if p.is_file()}

        originals = snapshot()
        baseline = self.rows()
        rows = self.rows("--find-moves")
        self.assertEqual(len(baseline), 5)
        for row in rows:
            result = row.pop("moves")
            if row["pin"]["drift"] == "unresolved":
                self.assertEqual(result["status"], "unavailable")
                self.assertFalse(result["candidates"])
                continue
            self.assertEqual(result["status"], "candidate")
            candidate, = result["candidates"]
            self.assertEqual(candidate["loc"], dict(row["pinned"]["loc"],
                                                    path="new name.py", commit=head))
            self.assertEqual(candidate["diff"], [])
            self.assertIn("identical", candidate["reason"])
        self.assertEqual(rows, baseline)
        self.assertEqual(snapshot(), originals)
        output = self.cli("--find-moves")
        for fragment in (PIN, head, "new name.py", "identical", "candidate"):
            self.assertIn(fragment, output)
        report = self.rows("--find-moves")
        shutil.rmtree(self.root.path / "index")
        self.root.index({"commit": head})
        self.assertEqual(self.rows("--find-moves"), report)

    def test_moved_after_edits(self):
        self.root.move_to(sample.REVISIONS["moved"])
        rows = self.rows("--find-moves")
        self.assertCountEqual([r["moves"]["status"] for r in rows],
                              ["candidate", "no_match", "no_match", "unavailable", "unavailable"])
        match, = [r for r in rows if r["moves"]["candidates"]]
        self.assertIn("#L1@", match["pin"]["anchor"])
        self.assertEqual(match["moves"]["candidates"][0]["loc"]["path"], "delivery.py")

    def test_shifted_lines(self):
        self.root.move_to(sample.REVISIONS["shifted"])
        row, = [r for r in self.rows("--find-moves", "--path", "delivery.md")
                if r["pin"]["drift"] == "changed"]
        self.assertEqual(row["pinned"]["loc"]["lines"], [6, 7])
        self.assertEqual(row["moves"]["status"], "candidate")
        candidate, = row["moves"]["candidates"]
        self.assertEqual(candidate["loc"]["lines"], [12, 13])
        self.assertEqual(candidate["diff"], [])

    def test_file_anchor_and_access(self):
        anchor = f"code://example.test/juniper/webhooks/retry.py@{PIN}"
        for vault in ("org", "person/mara"):
            self.root.call("mara", "note_append", vault=vault, note="file.md",
                           title="File", observations=[{
                               "category": "decision", "provenance": "stated",
                               "text": f"Keep {vault} on {anchor}",
                           }])
        self.change("client\x1b.py")
        row, = self.rows("--find-moves", "--path", "file.md")
        self.assertEqual(row["decision"]["vault"], "org")
        candidate, = row["moves"]["candidates"]
        self.assertEqual(candidate["reason"], "identical file")
        self.assertEqual(candidate["loc"]["path"], "client\x1b.py")
        output = self.cli("--find-moves", "--path", "file.md")
        self.assertIn(r"client\x1b.py", output)
        self.assertNotIn("\x1b", output)
        self.assertNotIn("person/mara", output)

    def test_two_copies(self):
        self.change("b.py", "a.py")
        result = self.symbol()
        self.assertEqual(result["status"], "uncertain")
        self.assertEqual([c["loc"]["path"] for c in result["candidates"]], ["a.py", "b.py"])

    def test_edited(self):
        self.change("client.py", edit=b"return 60\n")
        result = self.symbol()
        self.assertEqual(result["status"], "uncertain")
        candidate, = result["candidates"]
        self.assertIn("symbol", candidate["reason"])
        self.assertIn("-    return 30", candidate["diff"])
        self.assertIn("+    return 60", candidate["diff"])

    def test_deleted(self):
        self.change()
        result = self.symbol()
        self.assertEqual(result["status"], "no_match")
        self.assertFalse(result["candidates"])

    def test_limits(self):
        self.change(*(f"copy{i}.py" for i in range(moves.MAX_CANDIDATES + 1)))
        result = self.symbol()
        self.assertEqual(result["status"], "uncertain")
        self.assertIn("omitted", result["reason"])
        self.assertEqual(len(result["candidates"]), moves.MAX_CANDIDATES)
        diff, shortened = moves.difference("before\n", ("x" * 500 + "\n") * 80)
        self.assertTrue(shortened)
        self.assertEqual(len(diff), moves.MAX_DIFF_LINES)
        self.assertEqual(max(map(len, diff)), moves.MAX_WIDTH)

    def test_ineligible_pins_and_file_limit(self):
        self.change(*(f"copy{i}.py" for i in range(moves.MAX_FILES + 1)))
        row, = self.rows("--path", "retries.md")
        args = argparse.Namespace(binary=BINARY, root=self.root.path, identity="person:ines")
        find = moves.finder(lambda tool, **params: review.call(args, tool, **params))
        old = row["pinned"]
        commit = {key: old["loc"][key] for key in ("repo", "commit")}
        for pin, reason in [(old, "changed file limit exceeded"),
                            (dict(old, loc=commit), "whole commit"),
                            (dict(old, text=" \t\n"), "empty or whitespace-only pin")]:
            with self.subTest(reason=reason):
                result = find(dict(row, pinned=pin))
                self.assertEqual(result, moves.unavailable(reason))

    def test_only_symbols_need_the_outline(self):
        self.change("client.py")
        args = argparse.Namespace(binary=BINARY, root=self.root.path, identity="person:ines")

        def capped(tool, **params):
            result = review.call(args, tool, **params)
            if tool == "read" and params.get("verbosity") == "detailed":
                result["cut"] = True
            return result

        find = moves.finder(capped)
        for row in self.rows():
            if row["pin"]["drift"] == "gone":
                expected = "unavailable" if "symbol" in row["pinned"]["loc"] else "candidate"
                self.assertEqual(find(row)["status"], expected)

    def test_missing_newline(self):
        before = "x" * (moves.MAX_WIDTH - 1)
        diff, shortened = moves.difference(before, "y")
        marker = r"\ No newline at end of file"
        self.assertEqual(diff[-4:], ["-" + before, marker, "+y", marker])
        self.assertFalse(shortened)
        with patch.object(moves, "MAX_DIFF_LINES", len(diff) - 1):
            self.assertEqual(moves.difference(before, "y"), (diff[:-1], True))

    def test_incomplete_history_and_reads(self):
        self.change("client.py")
        row, = self.rows("--path", "retries.md")
        args = argparse.Namespace(binary=BINARY, root=self.root.path, identity="person:ines")
        # A truncated symbol excerpt loses its name. Re-read the anchor before matching.
        shortened = review.call(args, "read", anchor=row["pin"]["anchor"], max_lines=1)
        self.assertTrue(shortened["truncated"])
        find = moves.finder(lambda tool, **params: review.call(args, tool, **params))
        self.assertEqual(find(dict(row, pinned=shortened)), find(row))
        for tool, override in [("history", {"more": True}), ("history", {"cut": True}),
                               ("history", {"commits": []}), ("read", {"truncated": True}),
                               ("read", {"error": {"code": "not_found"}})]:
            def incomplete(name, **params):
                result = review.call(args, name, **params)
                if name == tool:
                    result.update(override)
                return result

            with self.subTest(tool=tool, override=override):
                result = moves.finder(incomplete)(row)
                self.assertEqual(result["status"], "unavailable")
                self.assertFalse(result["candidates"])

    def test_shallow(self):
        head = self.change("client.py")
        mirror = self.root.mirror
        source = mirror.rename(self.root.path.parent / "source.git")
        subprocess.run(["git", "clone", "-q", "--bare", "--no-local", "--no-tags",
                        "--depth=1", source, mirror], check=True)
        shutil.rmtree(self.root.path / "index")
        self.root.index({"commit": head})
        self.assertEqual(self.git("rev-list", "--count", "HEAD"), b"1\n")
        result = self.symbol()
        self.assertEqual(result["status"], "unavailable")
        self.assertFalse(result["candidates"])

    def test_missing_details_are_not_a_negative_result(self):
        self.change("client.py")
        row, = self.rows("--path", "retries.md")
        args = argparse.Namespace(binary=BINARY, root=self.root.path, identity="person:ines")
        for missing in ("commits", "files", "outline"):
            def omit(tool, **params):
                result = review.call(args, tool, **params)
                if missing == "files" and tool == "history":
                    del result["commits"][0]["files"]
                else:
                    result.pop(missing, None)
                return result

            with self.subTest(missing=missing):
                result = moves.finder(omit)(row)
                self.assertEqual(result["status"], "unavailable")
                self.assertFalse(result["candidates"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=BINARY)
    BINARY = parser.parse_args().binary.resolve()
    unittest.main(argv=[sys.argv[0]], verbosity=2)
