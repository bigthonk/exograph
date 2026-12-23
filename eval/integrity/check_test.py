#!/usr/bin/env python3
"""Cases of check.py that need no binary: what must not be called a loss, and what must."""

import contextlib
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check  # noqa: E402

ALEX, SESSION, OTHER = "2911fed2", "a" * 12, "b" * 12


def stamped(text, author=ALEX):
    return f"- [fact] {text} #stated (by:alex@{author} 2026-12-02) (2026-12-02)"


class CheckTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.org = self.root / "vaults/org"
        self.record()

    def put(self, name, text):
        path = self.root / "vaults" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def record(self, vault="org", author=ALEX):
        return self.put(f"{vault}/.exograph/authors/{author}.md",
                        f"---\ntype: author\nid: {author}\nchain: person:alex\n---\n")

    def note(self, *lines, name="org/plan.md"):
        return "sha256:" + hashlib.sha256(
            self.put(name, "".join(line + "\n" for line in lines)).read_bytes()).hexdigest()

    def log(self, *items, vault="org", session=SESSION):
        return self.put(f"{vault}/.exograph/writes/2026-12/{session}.jsonl", "".join(
            (item if isinstance(item, str) else json.dumps(item)) + "\n" for item in items))

    def entry(self, n, order, *lines, session=SESSION, redacted=0, before=None, after="sha256:0",
              author=ALEX):
        return dict(v=1, id=f"{session}.{n}", order=order, time="2026-12-02T10:00:00Z",
                    session=session, author=author, vault="org", note="plan.md", before=before,
                    after=after, lines=list(lines),
                    served=dict(code=[], commits=[], notes=[], redacted=redacted, tools={}))

    def read(self, n, *places, vault="org", session=SESSION):
        return dict(v=1, write=f"{session}.{n}", time="2026-12-02T10:00:00Z", vault=vault,
                    notes=[dict(path=f"{at}.md", checksum="sha256:0", at=at) for at in places])

    def found(self):
        """The kinds missing and unexplained."""
        self.report = check.check(self.root)
        return ([item["kind"] for item in self.report["missing"]],
                [item["kind"] for item in self.report["unexplained"]])

    def main(self, *args):
        with (mock.patch.object(sys, "argv", ["check.py", str(self.root), *map(str, args)]),
              contextlib.redirect_stdout(io.StringIO()) as out,
              contextlib.redirect_stderr(io.StringIO())):
            return check.main(), out.getvalue()

    def test_an_old_note_is_not_a_loss(self):
        self.note("- [fact] Unsigned (2026-10-01)", "- [fact] Old (by:claude 2026-10-02)",
                  "- [ ] todo")
        self.assertEqual(self.found(), ([], []))
        never = self.report["vaults"]["org"]["never_recorded"]
        self.assertEqual((never["lines_without_a_stamp"], never["stamps_without_an_author_id"]),
                         (1, 1))

    def test_only_observations_are_looked_at(self):
        line = stamped("quoted")
        self.note("---", f"title: {line}", line, "---", "```", line, "```", f"See {line}")
        self.note(line, name="org/sources/chat.md")
        self.note(line, name="org/.trash/old.md")
        self.assertEqual(self.found(), ([], []))

    def test_the_last_stamp_counts(self):
        self.note(stamped("old") + " (by:claude 2026-10-02)")
        self.assertEqual(self.found(), ([], []))

    def test_a_pasted_line_is_unexplained_and_not_missing(self):
        self.note(stamped("pasted", "00000000"))
        self.assertEqual(self.found(), ([], ["author_record", "unlogged_lines"]))

    def test_a_second_copy_of_a_logged_line_is_unexplained(self):
        self.note(stamped("a"), stamped("a"))
        self.log(self.entry(1, 1, stamped("a")))
        self.assertEqual(self.found(), ([], ["unlogged_lines"]))
        self.assertEqual(self.report["unexplained"][0]["lines"], 1)

    def test_a_record_named_by_an_entry_is_missing(self):
        self.note(stamped("a", "0badcafe"))
        self.log(self.entry(1, 1, stamped("a", "0badcafe"), author="0badcafe"))
        self.assertEqual(self.found(), (["author_record"], []))
        self.record(author="0badcafe").write_text("---\ntype: author\nid: 0badcafe\n")
        self.assertEqual(self.found(), (["author_record"], []))
        self.assertEqual(self.report["missing"][0]["state"], "damaged")

    def test_an_interrupted_write_and_its_retry_are_not_a_loss(self):
        # The first entry was logged, then the server stopped before its read line. The
        # retry logged both and wrote the note.
        after = self.note(stamped("a"))
        self.log(self.entry(1, 1, stamped("a"), redacted=1, after=after))
        self.log(self.entry(1, 2, stamped("a"), redacted=1, after=after, session=OTHER),
                 session=OTHER)
        self.log(self.read(1, 0, session=OTHER), vault="person/alex", session=OTHER)
        self.assertEqual(self.found(), ([], []))

    def test_a_write_that_never_landed_is_not_a_loss(self):
        self.note("# Plan")
        self.log(self.entry(1, 1, stamped("a"), redacted=2))
        self.assertEqual(self.found(), ([], []))

    def test_read_notes_are_counted_by_place(self):
        self.note(stamped("a"))
        self.log(self.entry(1, 1, stamped("a"), redacted=3))
        self.log(self.read(1, 0, 2), self.read(1, 2), vault="person/alex")
        self.assertEqual(self.found(), (["read_line"], []))
        item, = self.report["missing"]
        self.assertEqual((item["named"], item["expected"]), (2, 3))

    def test_a_gap_in_the_write_order_is_missing(self):
        self.note(stamped("a"), stamped("b"))
        self.log(self.entry(1, 2, stamped("a")))
        self.log(self.entry(1, 6, stamped("b"), session=OTHER), session=OTHER)
        self.assertEqual(self.found(), (["write_entry"], []))
        item, = self.report["missing"]
        self.assertEqual((item["at_least"], item["orders"]), (4, [[1, 1], [3, 5]]))

    def test_numbers_repeated_by_two_clones_are_not_a_gap(self):
        self.note(stamped("a"), stamped("b"))
        self.log(self.entry(1, 1, stamped("a")))
        self.log(self.entry(1, 1, stamped("b"), session=OTHER), session=OTHER)
        self.assertEqual(self.found(), ([], []))

    def test_a_read_line_names_a_write_of_an_absent_vault(self):
        self.log(self.read(1, 0, vault="team/ovens"))
        self.assertEqual(self.found(), (["write_entry"], []))
        self.assertEqual(self.report["missing"][0]["vault"], "team/ovens")

    def test_a_skipped_session_number_is_unexplained(self):
        self.note(stamped("a"))
        self.log(self.entry(3, 1, stamped("a")))
        self.assertEqual(self.found(), ([], ["session_number"]))
        self.assertEqual(self.report["unexplained"][0]["writes"], 2)

    def test_a_damaged_log_line_is_unexplained(self):
        self.note(stamped("a"))
        whole = self.entry(1, 1, stamped("a"))
        for bad in ('{"v":1,"id":"aaa', "[1]", "\"x\"", json.dumps(dict(whole, order=True)),
                    json.dumps(dict(whole, lines=[1])), json.dumps(dict(whole, time=5)),
                    json.dumps(dict(self.read(1, 0), notes=[]))):
            self.log(whole, bad)
            self.assertEqual(self.found(), ([], ["damaged_log_lines"]), bad)

    def test_a_log_where_the_server_does_not_look_is_not_there(self):
        self.note(stamped("a"))
        log = self.log(self.entry(1, 1, stamped("a")))
        log.rename(self.org / ".exograph/writes" / log.name)
        self.assertEqual(self.found(), ([], ["unlogged_lines"]))

    def test_the_inventory_lets_a_log_grow_and_nothing_else(self):
        self.note(stamped("a"))
        log = self.log(self.entry(1, 1, stamped("a")))
        before = check.inventory(self.root)
        log.write_text(log.read_text() + json.dumps(self.entry(2, 2, stamped("b"))) + "\n")
        self.assertEqual(check.compare(self.root, before), [])
        log.write_text(log.read_text()[1:])
        self.record().write_text("")
        self.assertEqual([item["state"] for item in check.compare(self.root, before)],
                         ["changed", "changed"])

    def test_the_command(self):
        self.note(stamped("a"))
        log = self.log(self.entry(1, 1, stamped("a")))
        saved = self.root / "inventory.json"
        code, text = self.main("--save", saved)
        self.assertEqual((code, text.splitlines()[-1][:13]), (0, "NO LOSS FOUND"))
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.main("--save", saved)[0], 2)
        self.assertEqual(self.main("--previous", saved)[0], 0)
        log.unlink()
        code, text = self.main()
        self.assertEqual((code, text.splitlines()[-1][:6]), (1, "REVIEW"))
        code, text = self.main("--previous", saved, "--json")
        self.assertEqual((code, json.loads(text)["verdict"]), (1, "INCOMPLETE"))
        for bad in ("{}", "[]", "[1]", "{\"a\": 1}", "x"):
            saved.write_text(bad)
            self.assertEqual(self.main("--previous", saved)[0], 2, bad)

    def test_nothing_to_check_is_an_error(self):
        with tempfile.TemporaryDirectory() as empty:
            self.root = Path(empty)
            self.assertEqual(self.main()[0], 2)
            (self.root / "vaults").mkdir()
            self.assertEqual(self.main()[0], 2)


if __name__ == "__main__":
    unittest.main()
