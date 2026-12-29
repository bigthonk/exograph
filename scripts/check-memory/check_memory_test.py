#!/usr/bin/env python3
"""Cases of check_memory.py that need no binary. The roots are built with the helpers of
eval/integrity/check_test.py, which holds the cases of the checker itself."""

import contextlib
import importlib.util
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

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "eval/integrity")]
import check  # noqa: E402
import check_memory  # noqa: E402
import check_test  # noqa: E402
from matrix import state  # noqa: E402

ALEX, SAM, SESSION, OTHER = (check_test.ALEX, check_test.SAM, check_test.SESSION,
                             check_test.OTHER)
stamped = check_test.stamped
SECRET = "Zanzibar"     # in every name that only --paths may print
BODY = "Quokka"         # in every text, which nothing may print
NOTE = f"org/{SECRET}.md"


def said(text):
    """A paragraph of the output or of the README, without its line breaks."""
    return " ".join(text.split())


class CommandTest(unittest.TestCase):
    put, record, note, log, read = (getattr(check_test.CheckTest, name)
                                    for name in ("put", "record", "note", "log", "read"))

    def entry(self, *args, note=f"{SECRET}.md", **more):
        return dict(check_test.CheckTest.entry(self, *args, **more), note=note)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name, "root")
        self.org = self.root / "vaults/org"
        self.saved = Path(folder.name, "inventory.json")
        self.whole()

    def whole(self):
        """A root with nothing missing: one line by Alex, who had read a private note."""
        shutil.rmtree(self.root, ignore_errors=True)
        self.record()
        self.note(stamped(BODY), name=NOTE)
        self.log(self.entry(1, 1, stamped(BODY), redacted=1))
        self.log(self.read(1, 0), vault="person/alex")

    def save(self):
        self.saved.write_text(json.dumps(check.inventory(self.root)))

    def main(self, *args):
        with (contextlib.redirect_stdout(io.StringIO()) as out,
              contextlib.redirect_stderr(io.StringIO()) as err):
            code = check_memory.main([str(self.root), *map(str, args)])
        self.assertEqual(err.getvalue(), "")
        return code, out.getvalue()

    def run_it(self, *args):
        """The status, the kinds found and the printed text. In both forms of the output:
        the same verdict, next steps and limits, no secret, nothing that steers a terminal,
        and the root as it was."""
        before = state(self.root)
        code, text = self.main(*args)
        json_code, data = self.main("--json", *args)
        self.assertEqual(state(self.root), before)
        self.report = json.loads(data)
        self.assertEqual((json_code, self.report["exit_status"]), (code, code))
        self.assertEqual(text.split("  ")[0], self.report["verdict"])
        self.assertEqual(self.report["verdict"], check_memory.NAMES[code])
        self.assertEqual({said(block.split("\n  Next: ")[1]) for block in text.split("\n\n")
                          if "\n  Next: " in block}, set(self.report["next_steps"].values()))
        self.assertEqual([said(item) for item in
                          text.partition("\nNOT DETECTABLE")[2].split("\n  - ")[1:]],
                         self.report["cannot_detect"])
        for output in (text, data):
            self.assertTrue(output.isascii() and output.replace("\n", "").isprintable(), output)
            self.assertNotIn(BODY, output)
            if "--paths" not in args:
                self.assertNotIn(SECRET, output)
        return code, [item["kind"] for level in ("missing", "unexplained")
                      for item in self.report[level]], text

    def test_a_whole_root_is_clean_and_says_what_it_cannot_show(self):
        code, kinds, text = self.run_it()
        self.assertEqual((code, kinds), (0, []))
        self.assertIn("org: 1 line, 1 author record, 1 write record, 0 read records", text)
        self.assertIn("person/alex: 0 lines, 0 author records, 0 write records, 1 read record",
                      text)
        self.assertIn("NOT DETECTABLE without an earlier inventory", text)
        self.assertEqual(self.report["cannot_detect"], check_memory.WITHOUT_BASELINE)

    def test_a_missing_author_record(self):
        (self.org / f".exograph/authors/{ALEX}.md").unlink()
        code, kinds, text = self.run_it()
        self.assertEqual((code, kinds), (1, ["author_record"]))
        self.assertIn(f"MISSING  Author records\n  org: {ALEX}, named by 1 write and 1 line\n"
                      "  Next: Stop every writer.", text)
        self.assertEqual(self.report["missing"], [dict(
            kind="author_record", vault="org", author=ALEX, entries=1, lines=1,
            file=f"vaults/org/.exograph/authors/{ALEX}.md")])

    def test_a_missing_write_record(self):
        self.log(self.entry(3, 3, stamped(BODY)))
        self.log(self.read(1, 0), self.read(2, 0), vault="person/alex")
        code, kinds, text = self.run_it()
        self.assertEqual((code, kinds), (1, ["write_entry"]))
        self.assertIn(f"  org: at least 2, ids {SESSION}.1, {SESSION}.2, places in the vault's "
                      "order 1-2\n", text)

    def test_a_missing_read_record_is_not_called_damage(self):
        (self.root / f"vaults/person/alex/.exograph/writes/2026-12/{SESSION}.jsonl").unlink()
        code, kinds, text = self.run_it()
        self.assertEqual((code, kinds), (3, ["read_line"]))
        self.assertIn(f"CANNOT TELL  Read records\n  org: write {SESSION}.1 left out 1 note that "
                      "it read, and read records name 0\n", text)
        self.assertIn("Add --paths", text)
        self.assertIn(f'in "{SECRET}.md"', self.run_it("--paths")[2])

    def test_damage_wins_over_what_cannot_be_told(self):
        (self.org / f".exograph/authors/{ALEX}.md").unlink()
        self.note(stamped(BODY), stamped("pasted"), name=NOTE)
        code, kinds, _ = self.run_it()
        self.assertEqual((code, kinds), (1, ["author_record", "unlogged_lines"]))

    def test_older_notes_are_not_damage(self):
        self.note(f"- [fact] {BODY} (2026-10-01)", "- [fact] Old (by:claude 2026-10-02)",
                  name="org/old.md")
        code, kinds, text = self.run_it()
        self.assertEqual((code, kinds), (0, []))
        self.assertIn("never recorded, so not a loss: 1 lines without a stamp, 1 stamps without "
                      "an author id", text)
        # The same with no record or log at all, as in a vault from before Exograph.
        shutil.rmtree(self.root)
        self.note(f"- [fact] {BODY} (2026-10-01)", name=NOTE)
        self.assertEqual(self.run_it()[:2], (0, []))

    def test_nothing_to_check_is_not_a_clean_root(self):
        shutil.rmtree(self.root)
        self.root.mkdir()
        self.assertIn("holds no vault", self.run_it()[2])
        self.assertEqual(self.report["exit_status"], 3)
        self.org.mkdir(parents=True)
        code, _, text = self.run_it()
        self.assertEqual(code, 3)
        self.assertIn("nothing to check", text)
        # An inventory can say that there never was more.
        self.note("Only prose.", name="org/prose.md")
        self.assertEqual(self.run_it()[0], 3)
        self.save()
        self.assertEqual(self.run_it("--previous", self.saved)[:2], (0, []))
        self.root = self.root / "absent"
        self.assertEqual(self.main()[0], 3)

    def test_what_cannot_be_read_is_unverifiable(self):
        if os.geteuid() == 0:
            self.skipTest("root reads everything")
        self.save()
        # Each time there is a loss too: it must not be judged from what is left.
        record = f"vaults/org/.exograph/authors/{ALEX}.md"
        for name, printed in (
                (f"vaults/{NOTE}", "org: note, name withheld"), (record, f'org: "{record}"'),
                (f"vaults/org/.exograph/writes/2026-12/{SESSION}.jsonl",
                 f'org: "vaults/org/.exograph/writes/2026-12/{SESSION}.jsonl"'),
                *((name, f'org: "{name}"') for name in (
                    "vaults/org/.exograph", "vaults/org/.exograph/authors",
                    "vaults/org/.exograph/writes", "vaults/org/.exograph/writes/2026-12")),
                (f"vaults/org/{SECRET}", "org: folder, name withheld"),
                (f"vaults/org/sources/{SECRET}.jsonl", "org: file, name withheld"),
                (f"vaults/org/.trash/{SECRET}.md", "org: file, name withheld"),
                ("vaults/person/alex", 'person/alex: "vaults/person/alex"'),
                ("vaults/person", '"vaults/person"'), ("vaults", '"vaults"')):
            self.whole()
            (self.org / SECRET).mkdir()
            self.put(f"org/sources/{SECRET}.jsonl", BODY)
            self.put(f"org/.trash/{SECRET}.md", BODY)
            self.log(self.entry(2, 2, stamped("x", SAM), session=OTHER, author=SAM),
                     session=OTHER)
            path = self.root / name
            mode = path.stat().st_mode
            with self.subTest(name):
                self.assertEqual(self.run_it()[0], 1)
                path.chmod(0)
                try:
                    code, text = self.main()
                    compared = self.main("--previous", self.saved)[0]
                    shown = self.main("--paths")[1]
                finally:
                    path.chmod(mode)
                self.assertEqual((code, compared), (3, 3))
                self.assertIn(f"  {printed}: Permission denied\n", text)
                self.assertNotIn(SECRET, text)
                self.assertNotIn("MISSING", text)
                self.assertIn(name, shown)

    def test_a_root_that_may_not_be_entered_is_not_an_empty_one(self):
        if os.geteuid() == 0:
            self.skipTest("root reads everything")
        self.save()
        self.root.chmod(0o600)
        try:
            found = [self.main(*args) for args in ((), ("--previous", self.saved))]
        finally:
            self.root.chmod(0o700)
        for code, text in found:
            self.assertEqual(code, 3)
            self.assertIn('  "vaults": Permission denied\n', text)

    def test_a_file_that_fails_halfway_is_unverifiable(self):
        self.put(f"org/sources/{SECRET}.jsonl", "x" * (3 << 20))

        def failing(path, mode):
            if path.suffix != ".jsonl" or "sources" not in path.parts:
                return open(path, mode)
            file = mock.MagicMock()
            file.__enter__.return_value.read.side_effect = [b"x" * (1 << 20), OSError(5, SECRET)]
            file.__exit__.return_value = False
            return file

        with mock.patch.object(check_memory, "open", failing, create=True):
            code, _, text = self.run_it()
        self.assertEqual(code, 3)
        self.assertIn(f"  org: file, name withheld: {os.strerror(5)}\n", text)

    def test_a_folder_that_only_gives_names_is_unverifiable(self):
        if os.geteuid() == 0:
            self.skipTest("root reads everything")
        # Some versions of Python take what is in it for absent instead of failing.
        folder = self.org / ".exograph/authors"
        folder.chmod(0o400)
        try:
            code, text = self.main()
        finally:
            folder.chmod(0o700)
        self.assertEqual(code, 3)
        self.assertIn(f'  org: "vaults/org/.exograph/authors/{ALEX}.md": Permission denied\n', text)

    def test_the_history_of_a_vault_is_left_alone(self):
        self.put("org/.git/objects/x.md", BODY)
        (self.org / ".git/link").symlink_to("nowhere")
        locked = self.org / ".git/locked"
        locked.mkdir()
        locked.chmod(0)
        try:
            code, text = self.main()
        finally:
            locked.chmod(0o700)
        self.assertEqual(code, 0)
        self.assertNotIn("not looked at", text)

    def test_a_link_or_a_folder_in_place_of_a_record_is_unverifiable(self):
        record = self.org / f".exograph/authors/{ALEX}.md"
        month = self.org / ".exograph/writes/2026-12"
        kept = self.root / "kept"
        for path in (record, month / f"{SESSION}.jsonl", month, record.parent, month.parent,
                     self.org / ".exograph", self.org):
            self.whole()
            path.rename(kept)
            path.symlink_to(kept)
            with self.subTest(path=path):
                code, _, text = self.run_it()
                self.assertEqual(code, 3)
                self.assertIn("a link, which Exograph does not follow", text)
            path.unlink()
            path.mkdir() if kept.is_file() else path.write_text("")
            code, _, text = self.run_it()
            if path != month:   # a file there is no log, so the log is gone
                self.assertEqual(code, 3)
                self.assertIn(": not a f", text)
            shutil.rmtree(kept) if kept.is_dir() else kept.unlink()

    def test_a_pipe_is_not_waited_for(self):
        record = self.org / f".exograph/authors/{ALEX}.md"
        record.unlink()
        os.mkfifo(record)
        os.mkfifo(self.org / "pipe.md")
        code, _, text = self.run_it()
        self.assertEqual(code, 3)
        self.assertEqual(text.count("not a file"), 1)

    def test_a_folder_that_is_no_vault_is_not_passed_over(self):
        for name in (f"persons/{SECRET}", f"team/{SECRET}_old"):
            self.whole()
            folder = self.root / "vaults" / name
            folder.mkdir(parents=True)
            with self.subTest(name):
                code, _, text = self.run_it()
                self.assertEqual(code, 3)
                self.assertIn("folder in vaults/, name withheld: not the name of a vault", text)
        self.whole()
        (self.put("team/ovens/x.md", "").parents[1] / f"{SECRET}_link").symlink_to(self.org)
        self.assertEqual(self.run_it()[0], 3)
        self.whole()
        for name in (".DS_Store", "person/.DS_Store", "README.md", ".trash/x"):
            self.put(name, "")
        self.assertEqual(self.run_it()[0], 0)

    def test_links_among_the_notes_are_counted(self):
        # Exograph does not index them, so they are no loss, and they are not kept quiet.
        (self.org / f"{SECRET}-2.md").symlink_to(self.root / "nowhere")
        (self.org / f"{SECRET}-3").symlink_to(self.root)
        code, _, text = self.run_it()
        self.assertEqual(code, 0)
        self.assertIn("    not looked at, nor indexed by Exograph: 2 links\n", text)

    def test_a_root_that_changes_meanwhile_is_unverifiable(self):
        real = check.check
        log = self.org / f".exograph/writes/2026-12/{SESSION}.jsonl"

        def grow():
            log.write_text(log.read_text() + "\n")

        for change in (grow, log.unlink, lambda: self.put("org/new.md", "x")):
            self.whole()

            def meanwhile(root, change=change):
                found = real(root)
                change()
                return found

            with mock.patch.object(check, "check", meanwhile), \
                    mock.patch.object(check_memory, "load_checker", lambda: check):
                code, text = self.main()
            self.assertEqual(code, 3)
            self.assertIn("changed while it was checked", text)

    def test_the_inventory_shows_what_the_files_cannot(self):
        self.save()
        code, _, text = self.run_it("--previous", self.saved)
        self.assertEqual(code, 0)
        self.assertIn("NOT DETECTABLE\n  - by comparing with the inventory: anything that was "
                      "already gone when", text)
        # The whole of what Alex wrote is gone, and nothing refers to it.
        shutil.rmtree(self.root / "vaults")
        self.note("- [fact] Other (2026-10-01)", name="org/other.md")
        self.assertEqual(self.run_it()[:2], (0, []))
        code, kinds, text = self.run_it("--previous", self.saved)
        self.assertEqual((code, sorted(kinds)), (1, ["inventory_file", *["inventory_record"] * 3]))
        self.assertIn(f'  person/alex: "vaults/person/alex/.exograph/writes/2026-12/{SESSION}'
                      '.jsonl", absent\n', text)
        self.assertIn("  org: a file, name withheld, absent\n", text)
        self.assertIn(f'"vaults/{NOTE}", absent', self.run_it("--previous", self.saved,
                                                             "--paths")[2])
        shutil.rmtree(self.root / "vaults")
        self.assertEqual(self.run_it("--previous", self.saved)[0], 1)

    def test_what_is_listed_as_not_detectable_is_not_detected(self):
        self.save()
        logs = [self.org / f".exograph/writes/2026-12/{SESSION}.jsonl",
                self.root / f"vaults/person/alex/.exograph/writes/2026-12/{SESSION}.jsonl"]

        def everything():
            for path in (*logs, self.root / "vaults" / NOTE):
                path.unlink()

        def unnamed_record():
            everything()
            (self.org / f".exograph/authors/{ALEX}.md").unlink()
            self.note("- [fact] Other (2026-10-01)", name="org/other.md")

        def edited_line():
            logs[1].unlink()
            self.note(f"- [fact] {BODY} (2026-10-01)", name=NOTE)

        def number_used_again():
            everything()
            self.note(stamped("b"), name=NOTE)
            self.log(self.entry(1, 1, stamped("b"), session=OTHER), session=OTHER)

        # A later write of the lost one's session is left, in another vault. The files show
        # that much, whether the number in this vault was used again or not.
        for loss in (everything, number_used_again):
            self.whole()
            loss()
            self.record().replace(self.put(f"team/ovens/.exograph/authors/{ALEX}.md", ""))
            self.record()
            self.note(stamped("c"), name="team/ovens/c.md")
            self.log(dict(self.entry(2, 1, stamped("c"), note="c.md"), vault="team/ovens"),
                     vault="team/ovens")
            self.assertEqual(self.run_it()[:2], (3, ["session_number"]), loss)
        # Or a read record names the lost write.
        self.whole()
        everything()
        self.note(stamped("b"), name=NOTE)
        self.log(self.entry(1, 1, stamped("b"), session=OTHER), session=OTHER)
        self.log(self.read(1, 0), vault="person/alex")
        self.assertEqual(self.run_it()[:2], (1, ["write_entry"]))

        for loss in (everything, unnamed_record, (self.root / "vaults" / NOTE).unlink,
                     edited_line, number_used_again):
            self.whole()
            loss()
            self.assertEqual(self.run_it()[:2], (0, []), loss)
            self.assertNotEqual(self.run_it("--previous", self.saved)[0], 0, loss)
        # Five of the six listed. The sixth is a whole vault, which has its own test below.
        self.assertEqual(len(check_memory.WITHOUT_BASELINE), 6)

    def test_a_later_write_in_the_vault_shows_a_lost_log(self):
        logs = [self.org / f".exograph/writes/2026-12/{SESSION}.jsonl",
                self.root / f"vaults/person/alex/.exograph/writes/2026-12/{SESSION}.jsonl"]
        # All of Alex's session is gone with its note, and no read record names its write.
        for later, found in ((False, (0, [])), (True, (1, ["write_entry"]))):
            self.whole()
            if later:   # Sam's session wrote to the vault after it, and that is left.
                self.record("sam")
                self.note(stamped("later", SAM), name="org/later.md")
                self.log(self.entry(1, 2, stamped("later", SAM), session=OTHER, author=SAM,
                                    note="later.md"), session=OTHER)
                self.assertEqual(self.run_it()[:2], (0, []))
            for path in (*logs, self.root / "vaults" / NOTE):
                path.unlink()
            code, kinds, text = self.run_it()
            self.assertEqual((code, kinds), found)
        self.assertIn("MISSING  Write records\n  org: at least 1, places in the vault's order "
                      "1\n", text)
        self.assertEqual(self.report["missing"], [dict(
            kind="write_entry", vault="org", at_least=1, orders=[[1, 1]], writes=[])])
        # So the list of what leaves no trace has the condition, in the text as well (run_it).
        self.assertEqual(self.report["cannot_detect"][0], (
            "the last writes in a vault's order together with the notes they wrote, when no "
            "read record names them and no later write of their sessions is left. A write of "
            "any session that is left after them in that order leaves a gap, and the gap is "
            "reported"))

    def test_a_lost_vault_shows_in_what_a_write_left_out(self):
        # Alex's vault held the read record of the shared write, and is gone whole.
        shutil.rmtree(self.root / "vaults/person")
        code, kinds, text = self.run_it()
        self.assertEqual((code, kinds), (3, ["read_line"]))
        self.assertIn(f"CANNOT TELL  Read records\n  org: write {SESSION}.1 left out 1 note that "
                      "it read, and read records name 0\n", text)
        self.assertEqual(self.report["unexplained"], [dict(
            kind="read_line", vault="org", write=f"{SESSION}.1", named=0, expected=1)])
        self.assertNotIn("person/alex", text + json.dumps(self.report))
        self.assertEqual(self.report["cannot_detect"][1], (
            "a whole vault, when no read record elsewhere names its writes and no later write "
            "of its sessions is left. If a write that is left had read a note there and left "
            "it out, that write is reported with fewer read records than the notes it left "
            "out. That shows that something is gone, and not which vault"))
        # A vault that no write elsewhere had read from leaves no trace.
        self.whole()
        self.put(f"team/ovens/.exograph/authors/{SAM}.md",
                 self.record("sam").read_text())
        (self.org / f".exograph/authors/{SAM}.md").unlink()
        self.note(stamped("c", SAM), name="team/ovens/c.md")
        self.log(dict(self.entry(1, 1, stamped("c", SAM), session=OTHER, author=SAM,
                                 note="c.md"), vault="team/ovens"),
                 vault="team/ovens", session=OTHER)
        self.save()
        self.assertEqual(self.run_it()[:2], (0, []))
        self.assertEqual(self.report["vaults"]["team/ovens"]["write_entries"], 1)
        shutil.rmtree(self.root / "vaults/team")
        self.assertEqual(self.run_it()[:2], (0, []))
        self.assertEqual(self.run_it("--previous", self.saved)[0], 1)

    def test_an_inventory_does_not_hide_what_the_files_show(self):
        limit = ("by comparing with the inventory: anything that was already gone when the "
                 "inventory was saved. The files themselves are still checked, so such a loss "
                 "is reported if they show it. What they never show is listed when this is run "
                 "without --previous")
        # The record was gone before the inventory was saved. The log still names it.
        (self.org / f".exograph/authors/{ALEX}.md").unlink()
        self.save()
        code, kinds, text = self.run_it("--previous", self.saved)
        self.assertEqual((code, kinds), (1, ["author_record"]))
        self.assertIn(f"MISSING  Author records\n  org: {ALEX}, named by 1 write and 1 line\n",
                      text)
        self.assertEqual((self.report["compared"], self.report["cannot_detect"]), (True, [limit]))
        self.assertEqual(said(text.partition("\nNOT DETECTABLE\n")[2]), f"- {limit}")
        # What the files do not show either stays unseen: the write, its note and its log.
        self.whole()
        for path in (self.org / f".exograph/writes/2026-12/{SESSION}.jsonl",
                     self.root / f"vaults/person/alex/.exograph/writes/2026-12/{SESSION}.jsonl",
                     self.root / "vaults" / NOTE):
            path.unlink()
        self.save()
        self.assertEqual(self.run_it("--previous", self.saved)[:2], (0, []))
        self.assertEqual(self.report["cannot_detect"], [limit])

    def test_both_forms_give_the_next_step_for_what_was_not_checked(self):
        step = ("Run this as the account that runs Exograph. Where a link stands, put the file "
                "or folder itself, and move what is no vault out of vaults/. Then check again.")
        self.assertNotIn("unchecked", check.RECOVER)    # no kind of finding has this name
        record = self.org / f".exograph/authors/{ALEX}.md"
        kept = self.root / "kept"
        record.rename(kept)
        record.symlink_to(kept)
        code, kinds, text = self.run_it()
        self.assertEqual((code, kinds), (3, []))
        self.assertEqual(self.report["unchecked"], [dict(
            vault="org", what="author record", why="a link, which Exograph does not follow",
            file=f"vaults/org/.exograph/authors/{ALEX}.md")])
        self.assertEqual(self.report["next_steps"], {"unchecked": step})
        self.assertEqual(said(text.partition("\n  Next: ")[2]), step)
        # Without such a place there is no such step, in either form.
        shutil.rmtree(self.root)
        self.root.mkdir()
        code, _, text = self.run_it()
        self.assertEqual((code, self.report["unchecked"], self.report["next_steps"]), (3, [], {}))
        self.assertNotIn("Next:", text)

    def test_the_readme_lists_the_same_limits(self):
        readme = said((HERE / "README.md").read_text().replace("`", ""))
        for limit in (*check_memory.WITHOUT_BASELINE, *check_memory.WITH_BASELINE):
            self.assertTrue(limit in readme, limit)

    def test_a_changed_file_is_not_called_damage(self):
        self.save()
        self.note(stamped(BODY), "More.", name=NOTE)
        code, kinds, text = self.run_it("--previous", self.saved)
        self.assertEqual((code, kinds), (3, ["inventory_file"]))
        self.assertIn("  org: a file, name withheld, changed, 1 line before and 2 now\n",
                      text)

    def test_a_bad_inventory_is_unverifiable(self):
        self.save()
        wrong = json.loads(self.saved.read_text())
        wrong[f"vaults/{NOTE}"]["lines"] = 0
        for bad in (f'{{"{SECRET}": 1}}', SECRET, "", "[" * 100000, json.dumps(wrong)):
            self.saved.write_text(bad)
            code, _, text = self.run_it("--previous", self.saved)
            self.assertEqual(code, 3, bad[:40])
            self.assertIn("The inventory", text)
        self.saved.unlink()
        self.assertEqual(self.run_it("--previous", self.saved)[0], 3)

    def test_names_out_of_files_are_not_printed(self):
        # The name of a record, of a note in a log and of a file in an inventory can hold
        # anything, a sequence that steers a terminal included.
        steer = f"{SECRET}\x1b[2J\n"
        self.put(f"org/.exograph/authors/{steer}.md", BODY)
        self.log(self.entry(1, 1, stamped(BODY), redacted=2))
        self.put(f"org/{steer}.md", stamped(BODY) + "\n")
        self.put(f"org/.exograph/writes/{steer}/{SECRET}.jsonl", BODY + "\n")
        self.save()
        shutil.rmtree(self.org / f".exograph/writes/{steer}")
        for more in ((), ("--previous", self.saved)):
            code, kinds, text = self.run_it(*more)
            self.assertIn("unfamiliar_record", kinds)
            self.assertIn("  org: a file, name withheld, named by 0 writes and 0 lines\n", text)
            self.assertIn("\\u001b[2J\\n", self.run_it("--paths", *more)[2])
        self.assertIn("inventory_record", kinds)

    def test_every_kind_of_finding_can_be_shown(self):
        # A kind that the checker gains and this command does not know would end as an error.
        # Only approval_review makes "attribution", from a receipt and an answer of a server,
        # and this command does not call it.
        kinds = set(check.RECOVER) - {"attribution"}
        self.assertEqual(set(check_memory.TITLES), kinds)
        shown = set()

        def see(*args):
            code, kinds, text = self.run_it(*args)
            for kind in kinds:
                self.assertIn(f"  {check_memory.TITLES[kind]}\n", text)
                self.assertEqual(self.report["next_steps"][kind], check.RECOVER[kind])
            shown.update(kinds)
            return code

        anchored = f"- [fact] (by:claude 2026) code://h/o/r@abcdef0(by:alex@{ALEX} 2026)"
        self.save()
        self.note(stamped(BODY), stamped("b"), anchored, name=NOTE)
        self.log(self.entry(1, 1, stamped(BODY), redacted=2), "{}",
                 self.entry(4, 5, stamped("c"), redacted=1))
        self.log(self.read(1, 0), vault="team/ovens")
        self.put(f"org/.exograph/authors/{SAM}.md", "")
        self.assertEqual(see("--previous", self.saved), 3)
        (self.org / f".exograph/authors/{ALEX}.md").unlink()
        with mock.patch.object(check, "MAX_ENTRIES", 1), \
                mock.patch.object(check_memory, "load_checker", lambda: check):
            self.assertEqual(see("--previous", self.saved), 1)
        self.assertEqual(shown, kinds)

    def test_long_lists_are_cut_and_say_so(self):
        for n in range(30):
            author = f"{n:08x}"
            self.log(self.entry(1, n + 2, stamped(f"{n}", author), author=author,
                                session=f"{n:012x}"), session=f"{n:012x}")
        self.log(self.read(1, 0), *(self.read(n, 0) for n in range(50, 65)), vault="person/alex")
        code, _, text = self.run_it()
        self.assertEqual(code, 1)
        self.assertIn("  and 20 more, all listed by --json\n", text)
        self.assertIn(f"{SESSION}.59 and 5 more", text)
        self.assertEqual(len(self.report["missing"]), 31)

    def test_equal_lines_are_printed_once(self):
        for n in range(12):
            self.note("x", name=f"org/{SECRET}-{n}.md")
        self.save()
        for n in range(12):
            (self.org / f"{SECRET}-{n}.md").unlink()
        self.assertIn("  org: a file, name withheld, absent (x12)\n",
                      self.run_it("--previous", self.saved)[2])

    def test_an_error_never_looks_like_damage(self):
        for error in (KeyError(SECRET), OSError(5, SECRET), MemoryError(), SyntaxError(SECRET)):
            with mock.patch.object(check_memory, "load_checker", side_effect=error):
                code, _, text = self.run_it()
            self.assertEqual(code, 3)
            self.assertIn(f"did not finish ({type(error).__name__})", text)
        with mock.patch.object(check_memory, "TITLES", {}):
            (self.org / f".exograph/authors/{ALEX}.md").unlink()
            self.assertEqual(self.main()[0], 3)

    def test_the_command_alone(self):
        def run(script, *args, **more):
            return subprocess.run([sys.executable, script, *args], text=True,
                                  stderr=subprocess.PIPE, **more)

        script = HERE / "check_memory.py"
        quiet = dict(stdout=subprocess.DEVNULL)
        self.assertEqual(run(script, self.root, **quiet).returncode, 0)
        # An empty path is a variable that is not set. The current folder is not meant.
        for wrong in ((), (self.root, "--repair"), (self.root, self.root), ("",),
                      (self.root, "--pa"), (self.root, "--previous", "")):
            self.assertEqual(run(script, *wrong, **quiet).returncode, 2)
        (self.org / f".exograph/authors/{ALEX}.md").unlink()
        # The status holds when nobody reads the output, and when there is none.
        reader, writer = os.pipe()
        os.close(reader)
        gone = run(script, self.root, stdout=writer)
        os.close(writer)
        self.assertEqual((gone.returncode, gone.stderr), (1, ""))
        closed = subprocess.run(["sh", "-c", 'exec "$@" >&-', "sh", sys.executable, script,
                                 self.root], stderr=subprocess.PIPE, text=True)
        self.assertEqual((closed.returncode, closed.stderr), (1, ""))
        # Copied away from the checker, it cannot judge.
        alone = shutil.copy(script, self.root.parent)
        found = run(alone, self.root, stdout=subprocess.PIPE)
        self.assertEqual((found.returncode, found.stderr), (3, ""))
        self.assertIn("UNVERIFIABLE", found.stdout)


if __name__ == "__main__":
    unittest.main()
