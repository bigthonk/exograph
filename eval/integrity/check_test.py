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

SESSION, OTHER, SUM = "a" * 12, "b" * 12, "sha256:" + "0" * 64


def author_id(name):
    """The id of a person with no reported client (contract 7.5)."""
    block = (f"exograph-author/2\nkind=human\nchain=person:{name}\nowners=\n"
             "identity_trust=local\nmodel=\nmodel_trust=\nharness=\nharness_trust=\n")
    return hashlib.sha256(block.encode()).hexdigest()[:8]


ALEX, SAM = author_id("alex"), author_id("sam")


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

    def record(self, name="alex"):
        return self.put(f"org/.exograph/authors/{author_id(name)}.md",
                        f"---\ntype: author\nid: {author_id(name)}\nkind: human\n"
                        f"actor: person:{name}\nchain: person:{name}\nidentity_trust: local\n"
                        "created: 2026-12-02\n---\n")

    def note(self, *lines, name="org/plan.md"):
        return "sha256:" + hashlib.sha256(
            self.put(name, "".join(line + "\n" for line in lines)).read_bytes()).hexdigest()

    def log(self, *items, vault="org", session=SESSION):
        return self.put(f"{vault}/.exograph/writes/2026-12/{session}.jsonl", "".join(
            (item if isinstance(item, str) else json.dumps(item)) + "\n" for item in items))

    def entry(self, n, order, *lines, session=SESSION, redacted=0, before=None, after=SUM,
              author=ALEX):
        return dict(v=1, id=f"{session}.{n}", order=order, time="2026-12-02T10:00:00Z",
                    session=session, author=author, vault="org", note="plan.md", before=before,
                    after=after, lines=list(lines),
                    served=dict(code=[], commits=[], notes=[], redacted=redacted, tools={}))

    def read(self, n, *places, vault="org", session=SESSION):
        return dict(v=1, write=f"{session}.{n}", time="2026-12-02T10:00:00Z", vault=vault,
                    notes=[dict(path=f"{at}.md", checksum=SUM, at=at) for at in places])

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

    def test_the_last_real_stamp_counts(self):
        self.note(stamped("old") + " (by:claude 2026-10-02)",
                  "- [fact] No such day (by:claude 2026) (by:alex@deadbeef 2026-02-30)",
                  "- [fact] In a link [[Example (by:alex@deadbeef 2026)]] (by:claude 2026)")
        self.assertEqual(self.found(), ([], []))
        self.note(stamped("a") + " (by:claude 2026-02-30)")
        self.assertEqual(self.found(), ([], ["unlogged_lines"]))

    def test_a_pasted_line_is_unexplained_and_not_missing(self):
        self.note(stamped("pasted", "00000000"))
        self.assertEqual(self.found(), ([], ["author_record", "unlogged_lines"]))

    def test_a_second_copy_of_a_logged_line_is_unexplained(self):
        self.note(stamped("a"), stamped("a"))
        self.log(self.entry(1, 1, stamped("a")))
        self.assertEqual(self.found(), ([], ["unlogged_lines"]))
        self.assertEqual(self.report["unexplained"][0]["lines"], 1)

    def test_a_record_named_by_an_entry_is_missing(self):
        self.note(stamped("a", SAM))
        self.log(self.entry(1, 1, stamped("a", SAM), author=SAM))
        self.assertEqual(self.found(), (["author_record"], []))
        self.assertEqual(self.report["missing"][0]["state"], "absent")
        whole = self.record("sam").read_text()
        self.assertEqual(self.found(), ([], []))
        for bad in ("", whole[:-5], whole.replace("human", "ai"), f"---\nid: {SAM}\n---\n",
                    whole.replace("kind: human\n", "")):
            self.record("sam").write_text(bad)
            self.assertEqual(self.found(), (["author_record"], []), bad)
            self.assertEqual(self.report["missing"][0]["state"], "damaged")

    def test_a_quoted_or_salted_record_is_whole(self):
        # The server quotes a value that YAML would read as something else.
        fields = dict(kind="ai", chain="person:alex > agent:scout",
                      owners="agent:scout=person:alex", identity_trust="local", model='a: "b"',
                      model_trust="client-reported", harness="", harness_trust="")
        block = ("exograph-author/2\n" + "".join(f"{key}={v}\n" for key, v in fields.items())
                 + "salt=0123456789abcdef\n")
        name = hashlib.sha256(block.encode()).hexdigest()[:8]
        fields["model"] = json.dumps(fields["model"])
        text = "".join(f"{key}: {v}\n" for key, v in fields.items() if v)
        text = f'---\ntype: author\nid: "{name}"\n{text}salt: 0123456789abcdef\n---\n'
        self.assertEqual(check.record_version(name, text.encode()), 2)
        self.assertIsNone(check.record_version(name, text.replace("0123", "0124").encode()))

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

    def test_an_older_line_does_not_prove_an_interrupted_write(self):
        # The first line was there before a write of both that stopped before the note.
        before = self.note(stamped("a"))
        self.log(self.entry(1, 1, stamped("a"), after=before),
                 self.entry(2, 2, stamped("a"), stamped("b"), redacted=1, before=before))
        self.assertEqual(self.found(), ([], ["read_line"]))

    def test_a_write_is_proved_by_the_next_one(self):
        self.note(stamped("a"), stamped("b"))
        self.log(self.entry(1, 1, stamped("a"), redacted=1),
                 self.entry(2, 2, stamped("b"), before=SUM, after=None))
        self.assertEqual(self.found(), (["read_line"], []))

    def test_a_logged_line_in_a_fence_still_landed(self):
        after = self.note("```", stamped("a"), "```")
        self.log(self.entry(1, 1, stamped("a"), redacted=1, after=after))
        self.assertEqual(self.found(), (["read_line"], []))

    def test_a_read_line_the_server_ignores_does_not_count(self):
        after = self.note(stamped("a"))
        self.log(self.entry(1, 1, stamped("a"), redacted=1, after=after), self.read(1, 0))
        self.assertEqual(self.found(), (["read_line"], []))
        bad = self.read(1, 0)
        bad["notes"][0]["checksum"] = "sha256:0"
        self.log(bad, vault="person/alex")
        self.assertEqual(self.found(), (["read_line"], ["damaged_log_lines"]))

    def test_read_notes_are_counted_by_place(self):
        after = self.note(stamped("a"))
        self.log(self.entry(1, 1, stamped("a"), redacted=3, after=after))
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
        self.log(self.read(1, 0, vault="team/ovens"), vault="person/alex")
        self.assertEqual(self.found(), (["write_entry"], []))
        self.assertEqual(self.report["missing"][0]["vault"], "team/ovens")

    def test_a_skipped_session_number_is_unexplained(self):
        self.note(stamped("a"))
        self.log(self.entry(3, 1, stamped("a")))
        self.assertEqual(self.found(), ([], ["session_number"]))
        self.assertEqual(self.report["unexplained"][0]["writes"], 2)

    def test_a_log_line_is_read_as_the_server_reads_it(self):
        self.note(stamped("a"))
        good = self.entry(1, 1, stamped("a"))
        text = json.dumps(good)
        by_position = [1, good["id"], 1, good["time"], SESSION, ALEX, "plan.md", None, SUM,
                       good["lines"], [[], [], [], {}]]
        for line in (text, json.dumps(by_position), text[:-1] + ', "x": 1, "x": 2}',
                     json.dumps(dict(good, time="2026-12-02t10:00:00.5+05:30")),
                     json.dumps(dict(good, served=dict(redacted="many")))):
            self.log(line)
            self.assertEqual(self.found(), ([], []), line)
        for line in (text[:-9], "[1]", '"x"', text[:-1] + ', "v": 1}', text[:-1] + ', "x": NaN}',
                     text[:-1] + ', "read_set": {}}', json.dumps([*by_position, None, "", [], 0]),
                     *(json.dumps(dict(good, **bad)) for bad in (
                         dict(v=True), dict(order=0), dict(order=True), dict(lines=[1]),
                         dict(time="yesterday"), dict(time="2026-02-30T10:00:00Z"), dict(time=5),
                         dict(id=f"{SESSION}.0"), dict(id=f"{SESSION}.{2**64}"), dict(author="A"),
                         dict(served=None), dict(served=dict(notes=[dict(path="p")])),
                         dict(x=[0] * check.MAX_PIECES)))):
            self.log(line)
            self.assertEqual(self.found(), ([], ["unlogged_lines", "damaged_log_lines"]),
                             line[:200])

    def test_a_note_too_large_to_index_is_only_counted(self):
        self.note(stamped("a"), "x" * check.MAX_NOTE)
        self.assertEqual(self.found(), ([], []))
        self.assertEqual(self.report["vaults"]["org"]["oversize_notes"], 1)

    def test_a_log_where_the_server_does_not_look_is_not_there(self):
        self.note(stamped("a"))
        log = self.log(self.entry(1, 1, stamped("a")))
        log.rename(self.org / ".exograph/writes" / log.name)
        self.assertEqual(self.found(), ([], ["unlogged_lines"]))

    def test_the_inventory_lets_a_log_grow_and_nothing_else(self):
        self.note(stamped("a"))
        log = self.log(self.entry(1, 1, stamped("a")))
        source = self.put("org/sources/import.jsonl", "{}\n")
        before = check.inventory(self.root)

        def differs():
            return [[(Path(item["file"]).name, item["state"]) for item in found]
                    for found in check.compare(self.root, before)]

        log.write_text(log.read_text() + json.dumps(self.entry(2, 2, stamped("b"))) + "\n")
        self.assertEqual(differs(), [[], []])
        # A source is not a log, and an edited note is no proof of a lost record.
        source.write_text("{}\n{}\n")
        self.note("# Plan", stamped("a"))
        self.assertEqual(differs(), [[], [("plan.md", "changed"), ("import.jsonl", "changed")]])
        record = self.record()
        kept = record.rename(self.root / "record.md")
        record.symlink_to(kept)
        log.write_text(log.read_text()[1:])
        self.assertEqual(differs()[0], [(record.name, "absent"), (log.name, "changed")])

    def test_the_command(self):
        self.note(stamped("a"))
        log = self.log(self.entry(1, 1, stamped("a")))
        elsewhere = tempfile.TemporaryDirectory()
        self.addCleanup(elsewhere.cleanup)
        saved = Path(elsewhere.name, "inventory.json")
        self.assertEqual(self.main("--save", self.org / "inventory.json")[0], 2)
        self.assertFalse((self.org / "inventory.json").exists())
        code, text = self.main("--save", saved)
        self.assertEqual((code, text.splitlines()[-1][:13]), (0, "NO LOSS FOUND"))
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.main("--save", saved)[0], 2)
        self.assertEqual(self.main("--previous", saved)[0], 0)
        self.note(stamped("a"), "More.")
        code, text = self.main("--previous", saved)
        self.assertEqual((code, text.splitlines()[-1][:6]), (1, "REVIEW"))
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
