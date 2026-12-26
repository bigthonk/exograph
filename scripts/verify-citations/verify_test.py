"""Offline checks with the public eval/current fixture and a local portable binary."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import verify

HERE = Path(__file__).resolve().parent
FIXTURE = HERE.parents[1] / "eval/current/root"
BINARY = os.environ.get("EXOGRAPH", "exograph")


class Citations(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.env = {"HOME": home.name, "PATH": os.environ["PATH"]}
        self.root = shutil.copytree(FIXTURE, Path(home.name) / "root")
        self.org = self.root / "vaults/org"
        self.caller = ["--root", self.root, "--as", "agent:reader", "--for", "person:alex"]

    def loc(self, number, note="operations.md", vault="org"):
        args = dict(vault=vault, note=note, lines=[number, number], verbosity="detailed")
        output = subprocess.check_output(
            [BINARY, "call", *self.caller, "read", json.dumps(args)], env=self.env
        )
        return json.loads(output)["lines"][0]["loc"]

    def run_cli(self, raw, code, day="2026-03-01"):
        job = subprocess.run(
            [sys.executable, HERE / "verify.py", "--binary", BINARY, *self.caller, "--on", day],
            input=raw, capture_output=True, env=self.env, timeout=15,
        )
        self.assertEqual(job.returncode, code, job)
        self.assertEqual(job.stderr, b"")
        body = json.loads(job.stdout)
        self.assertIs(body["ok"], code == 0)
        self.assertEqual(body["check"], "structure")
        return body

    def check(self, locations, *expected, day="2026-03-01"):
        code = int(any(status != "verified" for status in expected))
        body = self.run_cli(json.dumps(locations).encode(), code, day)
        self.assertEqual([r["status"] for r in body["results"]], list(expected))
        return body["results"]

    def test_pager_two_hops(self):
        first = self.loc(11)
        second = self.loc(9, "revisions.md")
        last = self.loc(10, "revisions.md")
        results = self.check([first, second, last], "invalid", "invalid", "verified")
        self.assertEqual(results[0]["effective"], [last])
        self.assertEqual(results[1]["effective"], [last])
        self.assertNotIn("control room", json.dumps(results))

    def test_all_dated_questions(self):
        cases = json.loads((FIXTURE.parent / "cases.json").read_text())
        for case in cases:
            refs = {}
            for key in case["valid"]:
                path, number = key.rsplit(":", 1)
                refs[key] = self.loc(int(number), path.removeprefix("org/"))
            for row in case["dates"]:
                with self.subTest(question=case["question"], day=row["as_of"]):
                    current = row.get("effective", row.get("conflict"))
                    expected = ["verified" if key in current else "invalid" for key in refs]
                    self.check(list(refs.values()), *expected, day=row["as_of"])

    def test_future_drill_and_read_only_rebuild(self):
        old, new = self.loc(12), self.loc(13)

        def snapshot():
            return {p: p.read_bytes() if p.is_file() else None for p in self.root.rglob("*")}

        for _ in range(2):
            before = snapshot()
            self.check([old], "verified", day="2026-12-31")
            self.check([new], "invalid", day="2026-12-31")
            self.check([old, new], "invalid", "verified", day="2027-01-01")
            self.assertEqual(before, snapshot())
            if not (self.root / "index").exists():
                subprocess.run([BINARY, "sync", "--no-fetch", "--root", self.root],
                               check=True, env=self.env, stdout=subprocess.DEVNULL)

    def test_fabricated_and_edited(self):
        loc = self.loc(10)
        fabricated = self.check([dict(loc, lines=[99, 99]), dict(loc, lines=[1, 1]),
                                 dict(loc, line_id="0" * 12)], "invalid", "invalid", "invalid")
        self.assertEqual([r["reason"] for r in fabricated], ["line"] * 3)
        with (self.org / "operations.md").open("a") as f:
            f.write("\n")
        stale, _ = self.check([loc, self.loc(10)], "invalid", "verified")
        self.assertEqual(stale["reason"], "revision")

    def test_scoped_location_is_literal(self):
        config = self.root / "exograph.toml"
        config.write_text(config.read_text().replace("teams = []", 'teams = ["on-call"]'))
        team = self.root / "vaults/team/on-call"
        team.mkdir(parents=True)
        note = "-request $(echo hello).md"
        shutil.copyfile(self.org / "operations.md", team / note)
        loc = self.loc(10, note, "team/on-call")
        self.check([loc, dict(loc, vault="team/oncall")], "verified", "incomplete")

    def test_revocation_matches_absence_even_with_same_path_in_org(self):
        config = self.root / "exograph.toml"
        initial = config.read_text()
        config.write_text(initial.replace("teams = []", 'teams = ["ops"]'))
        team = self.root / "vaults/team/ops"
        shutil.copytree(self.org, team)
        loc = self.loc(10, vault="team/ops")
        self.check([loc], "verified")
        config.write_text(initial.replace("[people.sam]\nteams = []",
                                          '[people.sam]\nteams = ["ops"]'))
        revoked = self.check([loc], "incomplete")
        shutil.rmtree(team)
        config.write_text(initial)
        self.assertEqual(self.check([loc], "incomplete"), revoked)
        self.assertNotIn("ops", json.dumps(revoked))

    def test_incomplete(self):
        loc = self.loc(10)
        (self.org / "skipped.md").symlink_to("operations.md")
        self.check([loc], "incomplete")
        shutil.rmtree(self.root)
        self.check([loc], "incomplete")

    def test_removed_source_and_broken_pointer(self):
        sources = self.org / "sources"
        sources.mkdir()
        memo = sources / "memo.md"
        memo.write_text("---\ntitle: Memo\n---\nDrill on Tuesday\n")
        with (self.org / "operations.md").open("a") as f:
            f.write("- [rule] Tuesday #stated src:[[Memo]] (2026-01-01)\n")
        loc = self.loc(16)
        self.check([loc], "verified")
        memo.unlink()
        self.check([loc], "incomplete")
        replacement = self.loc(9, "revisions.md")
        (self.org / "operations.md").unlink()
        self.check([replacement], "incomplete")

    def test_bounded_chain(self):
        with (self.org / "operations.md").open("a") as f:
            f.write("- [rule] Original #stated (2026-01-01)\n")
        for i in range(verify.MAX_NODES):
            previous = self.loc(16 + i)["line_id"]
            with (self.org / "operations.md").open("a") as f:
                f.write(f"- [supersedes] Update [[Operations#^{previous}]] #stated (2026-02-01)\n")
        self.check([self.loc(16), self.loc(17)], "incomplete", "invalid")

    def test_future_branch_must_also_be_readable(self):
        first = self.loc(11)
        with (self.org / "revisions.md").open("a") as f:
            f.write(f"- [supersedes] Later [[Operations#^{first['line_id']}]] #stated (2027-01-01)\n")
        self.check([first], "verified", day="2026-01-31")
        with (self.org / "revisions.md").open("a") as f:
            f.write(f"- [supersedes] Undated [[Operations#^{first['line_id']}]] #stated\n")
        self.check([first], "incomplete", day="2026-01-31")

    def test_incomplete_reads_and_cycles(self):
        first, second = self.loc(11), self.loc(9, "revisions.md")
        command = [BINARY, "call", *self.caller]
        on = verify.day("2026-01-01")
        with patch.dict(os.environ, self.env, clear=True):
            body = verify.call(command, "read", dict(vault="org", note="operations.md",
                                                    lines=[11, 11], verbosity="detailed"))
        for change in [dict(cut=True), dict(truncated=True), dict(superseded=[]), dict(lines=[])]:
            with patch.object(verify, "call", return_value=dict(body, **change)):
                with self.assertRaises((verify.Incomplete, verify.Invalid)):
                    verify.trace(command, first, on)
        for edge in [first, dict(second, vault="team/hidden"), dict(second, note="../x.md")]:
            with patch.object(verify, "read", return_value=dict(body["lines"][0],
                                                              superseded_by=[edge])) as read:
                with self.assertRaises(verify.Incomplete):
                    verify.trace(command, first, on)
                read.assert_called_once_with(command, first)

    def test_bad_inputs(self):
        loc = self.loc(10)
        duplicate = json.dumps([loc]).replace('{"', '{"vault":"org","', 1)
        for raw in [b"", b"\xff", b"[" * 2000, duplicate.encode(), b" " * 65537,
                    b"[]", b"null", b"[NaN]", json.dumps([loc] * 17).encode()]:
            self.run_cli(raw, 2)
        for fields in [dict(vault="*"), dict(vault="person/sam\n"), dict(lines=[True, True]),
                       dict(note="../escape.md"), dict(note="/absolute.md"), dict(note="x\\a.md"),
                       dict(note="\ud800.md"), dict(note="x\u0000.md"), dict(lines=[1, 2]),
                       dict(checksum="bad"), dict(line_id="0"), dict(tool="note_append")]:
            self.run_cli(json.dumps([loc, dict(loc, **fields)]).encode(), 2)
        self.run_cli(json.dumps([loc]).encode(), 2, "2026-02-29")


if __name__ == "__main__":
    unittest.main()
