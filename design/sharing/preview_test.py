#!/usr/bin/env python3
"""The offline preview, checked without a binary.

    python3 design/sharing/preview_test.py

The four cases of issue 421: a private source, a hidden link, a cancelled copy and a
colleague who leaves, as far as files alone can show them. run.py plays the same cases
through a real server.
"""

import contextlib
import dataclasses
import io
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

import preview as P
from preview import FIXTURE, Draft, preview
import run
from session import author_id

TEAM, NOTE = run.TEAM, run.NOTE
BLUE, GREEN, RUNBOOK, CONCERN = run.BLUE, run.GREEN, "900e9ddee912", "1dc919f553cf"
DRAFT = Draft(sharer="alice", note=NOTE, line=BLUE, to_vault=TEAM, to_note=NOTE,
              where=run.WHERE, today="2026-12-10", client="share-preview 1")
LINE = ("- [decision] Peregrine exports go through the blue queue #stated "
        "(by:alice@fe6f4814 2026-12-10) (unsourced - owner fiat, platform planning "
        "2026-12-09) (2026-11-30)")
PRIVATE_NOTE = FIXTURE / "vaults/person/alice" / NOTE
TEAM_NOTE = FIXTURE / "vaults" / TEAM / NOTE
TEAM_LINE = "814d2623c7f0"  # the one line of the team's Peregrine note


def crossing(shown):
    """Everything of a preview that would reach the team vault or its readers."""
    return json.dumps([shown.request, shown.line, shown.line_id, shown.author,
                       P.team_view(shown)], ensure_ascii=False)


def with_text(text, **changes):
    return preview(FIXTURE, dataclasses.replace(DRAFT, text=text, **changes))


class Root(unittest.TestCase):
    """A temporary copy of the fixture, for the tests that change it."""

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="exograph-sharing-")
        self.root = Path(self.directory.name) / "root"
        shutil.copytree(FIXTURE, self.root)

    def tearDown(self):
        for path in self.root.rglob("*"):
            path.chmod(stat.S_IRWXU)
        self.directory.cleanup()

    def edit(self, path, old, new):
        file = self.root / path
        text = file.read_text()
        self.assertEqual(text.count(old), 1, old)
        file.write_text(text.replace(old, new))


class PrivateSource(Root):
    def test_the_team_line_is_built_from_the_words_and_the_sharer(self):
        shown = preview(FIXTURE, DRAFT)
        self.assertEqual(shown.blocks, [])
        self.assertEqual(shown.request, {
            "vault": TEAM, "note": NOTE,
            "expected_checksum": P.checksum(TEAM_NOTE.read_bytes()),
            "observations": [{"category": "decision", "provenance": "stated",
                              "text": "Peregrine exports go through the blue queue",
                              "unsourced": "platform planning 2026-12-09",
                              "date": "2026-11-30"}]})
        self.assertEqual(shown.line, LINE)
        self.assertEqual(shown.line_id, P.line_id(LINE))
        self.assertEqual(shown.author, {
            "id": "fe6f4814", "actor": "person:alice", "chain": ["person:alice"],
            "owners": {}, "kind": "human", "identity_trust": "local", "origin": "record",
            "harness": "share-preview 1", "harness_trust": "client-reported"})
        self.assertEqual(shown.destination, {"vault": TEAM, "note": NOTE})

    def test_nothing_else_of_the_private_vault_crosses(self):
        sent = crossing(preview(FIXTURE, DRAFT))
        for word in run.PRIVATE:
            self.assertNotIn(word, sent)

    def test_the_sharer_is_told_what_stays(self):
        stays = "\n".join(preview(FIXTURE, DRAFT).stays_private)
        for kept in ("(by:alice-assistant@5d7befe7 2026-12-01)", "#inferred",
                     "src:[[Planning call 2026-11-30]] @m4", "3 other observation lines"):
            self.assertIn(kept, stays)

    def test_the_sharer_says_where_it_was_decided(self):
        shown = preview(FIXTURE, dataclasses.replace(DRAFT, where=None))
        self.assertEqual((shown.ok, shown.request, shown.line), (False, None, None))
        self.assertIn("--where", shown.blocks[0])

    def test_what_stays_private_cannot_change_what_is_sent(self):
        # Another writer, tag, source, place and neighbours, and another source file:
        # only the line id of the selection moves.
        old = PRIVATE_NOTE.read_text().split("\n")[11]
        new = ("- [decision] Peregrine exports go through the blue queue #hunch "
               "(by:someone-else@00000000 2026-01-01) src:[[Another call]] p.7 "
               "src:[[A third]] (2026-11-30)")
        self.edit("vaults/person/alice/" + NOTE, old, new)
        self.edit("vaults/person/alice/" + NOTE, "title: Peregrine", "title: Something else")
        self.edit("vaults/person/alice/" + NOTE, "Cara has not agreed", "Bob has agreed")
        (self.root / "vaults/person/alice/sources/calls/planning-2026-11-30.md").unlink()
        changed = preview(self.root, dataclasses.replace(DRAFT, line=P.line_id(new)))
        self.assertEqual(changed.selected["line_id"], P.line_id(new))
        self.assertEqual(crossing(changed), crossing(preview(FIXTURE, DRAFT)))


class HiddenLink(Root):
    def test_a_link_to_a_private_note_blocks_the_share(self):
        shown = preview(FIXTURE, dataclasses.replace(DRAFT, line=GREEN))
        self.assertEqual((shown.ok, shown.request, shown.line, shown.author),
                         (False, None, None, None))
        self.assertEqual(shown.links, [{"link": "[[Vendor renewal]]", "opens": None}])
        self.assertEqual(len(shown.blocks), 1)
        self.assertIn("[[Vendor renewal]]", shown.blocks[0])

    def test_the_same_decision_in_plain_words_passes(self):
        shown = preview(FIXTURE, dataclasses.replace(
            DRAFT, line=GREEN, text="The green queue is retired in January"))
        self.assertEqual(shown.blocks, [])
        self.assertEqual(shown.request["observations"][0]["date"], "2026-12-02")
        for word in ("Vendor", "Dana", "one-to-one", "c9cfa30e"):
            self.assertNotIn(word, crossing(shown))

    def test_every_spelling_of_a_private_target_is_blocked(self):
        for link in ("[[Vendor renewal|the contract]]", "[[Vendor renewal#Terms]]",
                     "[[people/vendor-renewal]]", "[[people/vendor-renewal.md]]",
                     "[[vendor-renewal]]", "[[Planning call 2026-11-30]]",
                     f"[[Peregrine#^{BLUE}]]", f"[[projects/peregrine#^{BLUE}]]",
                     "[[#^" + BLUE + "]]", "[[ ]]"):
            shown = with_text("See " + link)
            self.assertEqual((shown.ok, shown.request), (False, None), link)
            self.assertEqual(shown.links, [{"link": link, "opens": None}])

    def test_a_link_the_preview_cannot_be_sure_of_is_blocked(self):
        # The server would resolve each of these in the team vault: by title, by file
        # name, past a heading, past `./`. Which note it then means depends on every
        # other note of the vault, so the preview does not say.
        for link in ("[[Runbook]]", "[[Peregrine]]", "[[peregrine]]", "[[./runbook.md]]",
                     "[[/runbook.md]]", "[[runbook#Observations]]", "[[Runbook#Observations]]",
                     f"[[Peregrine#^{TEAM_LINE}]]", f"[[projects/peregrine#^{TEAM_LINE.upper()}]]",
                     "[[RUNBOOK.md]]"):
            shown = with_text("See " + link)
            self.assertEqual((shown.ok, shown.request), (False, None), link)
            self.assertEqual(shown.links, [{"link": link, "opens": None}])
        shown = preview(FIXTURE, dataclasses.replace(DRAFT, line=RUNBOOK))
        self.assertEqual((shown.ok, shown.links), (False, [{"link": "[[Runbook]]", "opens": None}]))

    def test_a_link_the_team_can_open_is_shown_with_what_it_opens(self):
        shown = preview(FIXTURE, dataclasses.replace(
            DRAFT, line=RUNBOOK, text="Queue changes follow the steps in [[runbook]]"))
        self.assertEqual(shown.blocks, [])
        self.assertEqual(shown.links, [{"link": "[[runbook]]", "opens": "runbook.md"}])
        self.assertIn("[[runbook]] opens team/platform · runbook.md", P.render(shown))
        for link, opens in ((f"[[projects/peregrine#^{TEAM_LINE}]]", NOTE),
                            (f"[[projects/peregrine.md#^{TEAM_LINE}|that line]]", NOTE),
                            ("[[projects/peregrine]]", NOTE), ("[[runbook.md]]", "runbook.md"),
                            ("[[ runbook |the steps]]", "runbook.md")):
            shown = with_text("See " + link)
            self.assertEqual((shown.blocks, shown.links), ([], [{"link": link, "opens": opens}]))

    def test_a_private_note_at_the_same_path_is_not_what_the_team_opens(self):
        # Alice's own Peregrine note and the team's share a path. The link opens the
        # team's, and a pointer to a line only her note holds opens nothing.
        self.assertEqual(with_text("See [[projects/peregrine]]").links,
                         [{"link": "[[projects/peregrine]]", "opens": NOTE}])
        self.assertFalse(with_text(f"See [[projects/peregrine#^{GREEN}]]").ok)

    def test_a_pointer_opens_only_a_line_the_server_reads_as_one(self):
        # A source note has no observation lines, and this prototype does not read a
        # note with a fenced block. A plain link to either still opens the note.
        line = "- [fact] Exports were late twice in November"
        team = self.root / "vaults" / TEAM
        (team / "sources").mkdir()
        (team / "sources/report.md").write_text(f"# Report\n\n{line}\n")
        (team / "fenced.md").write_text(f"# Fenced\n\n{line}\n\n```\ncode\n```\n")
        (team / "plain.md").write_text(f"# Plain\n\n{line}\n")
        for link, opens in ((f"[[sources/report#^{P.line_id(line)}]]", None),
                            (f"[[fenced#^{P.line_id(line)}]]", None),
                            (f"[[plain#^{P.line_id(line)}]]", "plain.md"),
                            ("[[sources/report]]", "sources/report.md"),
                            ("[[fenced]]", "fenced.md")):
            shown = preview(self.root, dataclasses.replace(DRAFT, text="See " + link))
            self.assertEqual((shown.ok, shown.links),
                             (opens is not None, [{"link": link, "opens": opens}]))


class CancelledCopy(Root):
    def test_a_preview_changes_no_file(self):
        # Every file and directory of the root, the config and git's own files included.
        (self.root / "vaults" / TEAM / ".git").mkdir()
        (self.root / "vaults" / TEAM / ".git/HEAD").write_text("ref: refs/heads/main\n")
        for root in (FIXTURE, self.root):
            before = run.tree(root)
            for draft in (DRAFT, dataclasses.replace(DRAFT, line=GREEN),
                          dataclasses.replace(DRAFT, to_note="new.md")):
                preview(root, draft)
            self.assertEqual(run.tree(root), before)
        self.assertEqual(sorted(p.name for p in FIXTURE.iterdir()), ["exograph.toml", "vaults"])
        self.assertIn(f"vaults/{TEAM}/.git/HEAD", before)
        self.assertIn("exograph.toml", before)

    def test_a_note_that_cannot_be_read_is_left_out_as_the_server_leaves_it(self):
        locked = self.root / "vaults" / TEAM / "locked.md"
        locked.write_text("# Locked\n")
        locked.chmod(0)
        if os.access(locked, os.R_OK):
            self.skipTest("this user reads every file")
        self.assertEqual(preview(self.root, DRAFT).line, LINE)
        self.assertFalse(preview(self.root, dataclasses.replace(DRAFT, text="[[locked]]")).ok)

    def test_a_preview_needs_no_right_to_write(self):
        for path in [*self.root.rglob("*"), self.root]:
            path.chmod(stat.S_IRUSR | (stat.S_IXUSR if path.is_dir() else 0))
        if os.access(self.root, os.W_OK):
            self.skipTest("this user writes read-only directories")
        self.assertEqual(preview(self.root, DRAFT).line, LINE)

    def test_a_blocked_preview_holds_nothing_to_send(self):
        for draft in (dataclasses.replace(DRAFT, line=GREEN),
                      dataclasses.replace(DRAFT, where=None),
                      dataclasses.replace(DRAFT, to_vault="team/nowhere"),
                      dataclasses.replace(DRAFT, line="000000000000")):
            shown = preview(FIXTURE, draft)
            self.assertFalse(shown.ok)
            self.assertEqual((shown.request, shown.line, shown.line_id, shown.author),
                             (None, None, None, None))
            self.assertIn("BLOCKED", P.render(shown))
            self.assertNotIn("note_append", P.render(shown))


class ColleagueWhoLeaves(Root):
    def test_the_preview_lists_who_reads_the_vault_now(self):
        self.assertEqual(preview(FIXTURE, DRAFT).readers, {
            "people": ["alice", "bob", "cara"], "agents": ["build-bot", "release-bot"],
            "acting": {"alice-assistant": ["alice"],
                       "build-bot": ["alice", "bob", "cara", "release-bot"],
                       "release-bot": ["alice", "bob", "cara", "build-bot"]}})

    def test_a_reader_who_left_is_no_longer_listed(self):
        self.edit("exograph.toml", '[people.bob]\nteams = ["platform"]\n', "[people.bob]\n")
        self.assertEqual(preview(self.root, DRAFT).readers, {
            "people": ["alice", "cara"], "agents": ["build-bot", "release-bot"],
            "acting": {"alice-assistant": ["alice"],
                       "build-bot": ["alice", "cara", "release-bot"],
                       "release-bot": ["alice", "cara", "build-bot"]}})

    def test_every_caller_that_reads_the_vault_is_listed(self):
        # Alone or as a pair, against the reach model of contract 7.3.
        org = P.organisation(FIXTURE)
        readers = preview(FIXTURE, DRAFT).readers
        listed = ({(p,) for p in readers["people"]} | {(a,) for a in readers["agents"]}
                  | {(first, a) for a, firsts in readers["acting"].items() for first in firsts})
        self.assertEqual(listed, {chain for chain in run.callers_of(org)
                                  if TEAM in P.reach.reach(org, list(chain))})
        self.assertEqual(len(listed), 14)

    def test_a_sharer_who_left_shares_nothing(self):
        self.edit("exograph.toml", '[people.alice]\nteams = ["platform"]\n\n', "")
        shown = preview(self.root, DRAFT)
        self.assertEqual((shown.ok, shown.selected, shown.request), (False, None, None))

    def test_the_organisation_vault_is_read_by_everyone(self):
        (self.root / "vaults/org").mkdir()
        (self.root / "vaults/org/queues.md").write_text("# Queues\n\n## Observations\n\n")
        shown = preview(self.root, dataclasses.replace(DRAFT, to_vault="org",
                                                       to_note="queues.md"))
        self.assertEqual(shown.blocks, [])
        self.assertEqual((shown.readers["people"], shown.readers["agents"]),
                         (["alice", "bob", "cara", "ivy"],
                          ["alice-assistant", "build-bot", "release-bot"]))
        # Leaving a team does not take the organisation's vault away, and the preview
        # does not say it does.
        text = P.render(shown)
        self.assertIn("Someone who leaves a team still reads the line", text)
        self.assertIn("Anyone in the organisation can supersede", text)
        self.assertNotIn("leaves the team, new sessions", text)
        self.assertNotIn("member of the team", text)

    def test_the_preview_says_what_cannot_be_recalled_and_what_happens_after(self):
        text = P.render(preview(FIXTURE, DRAFT))
        for said in ("Nothing has been written", "Cannot be recalled once written",
                     "does not reach the shared line", "If you leave", "already running",
                     "If a reader leaves the team, new sessions of theirs no longer find",
                     "Any member of the team can supersede", "sent with share-preview 1",
                     "as shown only if share-preview 1 sends the request on 2026-12-10",
                     "A request it refuses for what it says writes nothing",
                     "can leave the line in the vault's write log"):
            self.assertIn(said, text)


class Destination(Root):
    def test_the_destination_is_a_note_the_team_already_has(self):
        # A new note would take a title and a path, and so could change what a link in
        # the vault opens. The prototype does not create one.
        shown = preview(FIXTURE, dataclasses.replace(DRAFT, to_note="decisions/queues.md"))
        self.assertEqual((shown.ok, shown.request, shown.destination), (False, None, None))
        self.assertIn("already has", shown.blocks[0])

    def test_the_checksum_is_of_the_bytes_the_links_were_checked_against(self):
        # One read of the vault serves both. A note that changes later is not written:
        # the server refuses the old checksum (run.py).
        reads = []
        real = P.notes_of
        with unittest.mock.patch.object(
                P, "notes_of", lambda root, vault: reads.append(vault) or real(root, vault)):
            shown = with_text(f"See [[projects/peregrine#^{TEAM_LINE}]]")
        self.assertEqual(reads, ["person/alice", TEAM])
        self.assertEqual(shown.request["expected_checksum"], P.checksum(TEAM_NOTE.read_bytes()))

    def test_a_note_the_server_would_refuse_to_grow_is_no_destination(self):
        # A fence left open: the server would put the line inside it, and then refuse.
        note = self.root / "vaults" / TEAM / NOTE
        kept = note.read_bytes()
        note.write_bytes(kept + b"```\n")
        shown = preview(self.root, DRAFT)
        self.assertEqual((shown.ok, shown.request, shown.destination), (False, None, None))
        self.assertIn("fenced code block", shown.blocks[0])
        # A note that the line would take past 8 MiB.
        note.write_bytes(kept + b"x" * (P.MAX_NOTE_BYTES - len(kept) - 1) + b"\n")
        self.assertEqual(note.stat().st_size, P.MAX_NOTE_BYTES)
        shown = preview(self.root, DRAFT)
        self.assertEqual((shown.ok, shown.request), (False, None))
        self.assertIn("would grow past", shown.blocks[0])
        note.write_bytes(kept)
        # A line longer than the server writes.
        shown = preview(self.root, dataclasses.replace(DRAFT, category="a" * P.MAX_LINE_BYTES))
        self.assertEqual((shown.ok, shown.request), (False, None))
        self.assertIn("bytes long", shown.blocks[0])
        self.assertEqual(preview(self.root, DRAFT).line, LINE)

    def test_an_author_record_already_in_the_vault_must_be_the_sharers(self):
        authors = self.root / "vaults" / TEAM / ".exograph/authors"
        record = authors / "fe6f4814.md"
        mine = ("---\ntype: author\nid: fe6f4814\nkind: human\nactor: person:alice\n"
                "chain: person:alice\nidentity_trust: local\nharness: share-preview 1\n"
                "harness_trust: client-reported\ncreated: 2026-12-01\n---\n")
        record.write_text(mine)
        self.assertEqual(preview(self.root, DRAFT).line, LINE)
        for other in ("junk\n", mine.replace("person:alice", "person:bob"),
                      mine.replace("\n", "\r\n"), mine + "more\n", ""):
            record.write_bytes(other.encode())
            shown = preview(self.root, DRAFT)
            self.assertEqual((shown.ok, shown.request, shown.line), (False, None, None), other)
            self.assertIn("already holds an author record fe6f4814", shown.blocks[0])
        record.unlink()
        record.symlink_to(authors / "6bab5e29.md")
        self.assertFalse(preview(self.root, DRAFT).ok)
        record.unlink()
        # A name a folding file system would open as the record's, or as its directory:
        # the server opens these by name, and would find it.
        for name in ("FE6F4814.md", "fe6f4814.MD", "fe6f\u200b4814.md"):
            (authors / name).symlink_to(authors / "absent.md")
            self.assertFalse(preview(self.root, DRAFT).ok, name)
            (authors / name).unlink()
        for twin in (authors.parent / "Authors", authors.parent.parent / ".Exograph"):
            twin.mkdir()
            self.assertFalse(preview(self.root, DRAFT).ok, twin.name)
            twin.rmdir()
        self.assertEqual(preview(self.root, DRAFT).line, LINE)
        shutil.rmtree(authors)
        authors.write_text("not a directory\n")
        self.assertFalse(preview(self.root, DRAFT).ok)
        authors.unlink()
        self.assertEqual(preview(self.root, DRAFT).line, LINE)

    def test_a_note_the_server_does_not_index_is_no_destination(self):
        big = self.root / "vaults" / TEAM / "big.md"
        big.write_text("# Big\n")
        os.truncate(big, P.MAX_NOTE_BYTES + 1)
        (self.root / "vaults" / TEAM / ".hidden").mkdir()
        (self.root / "vaults" / TEAM / ".hidden/x.md").write_text("# X\n")
        for note in ("big.md", ".hidden/x.md"):
            shown = preview(self.root, dataclasses.replace(DRAFT, to_note=note))
            self.assertEqual((shown.ok, shown.request), (False, None), note)
        self.assertFalse(preview(self.root, dataclasses.replace(DRAFT, text="See [[big]]")).ok)

    def test_a_vault_the_sharer_does_not_write_reads_as_one_that_does_not_exist(self):
        self.edit("exograph.toml", '[people.alice]\nteams = ["platform"]\n', "[people.alice]\n")
        real = preview(self.root, DRAFT)
        missing = preview(self.root, dataclasses.replace(DRAFT, to_vault="team/nowhere"))
        self.assertEqual((real.destination, real.readers, real.request), (None, None, None))
        self.assertEqual(real.blocks, [b.replace("team/nowhere", TEAM) for b in missing.blocks])

    def test_only_a_team_or_the_organisation_is_a_destination(self):
        for vault in ("person/alice", "person/bob", "agent/alice-assistant",
                      "agent/release-bot", "team/platform/x", "team", ""):
            shown = preview(FIXTURE, dataclasses.replace(DRAFT, to_vault=vault))
            self.assertEqual((shown.ok, shown.request, shown.readers), (False, None, None))

    def test_a_path_the_server_would_refuse_is_blocked(self):
        for note in ("sources/x.md", "Sources/x.md", "../x.md", "/x.md", ".hidden/x.md",
                     "-x.md", "a//x.md", "x.txt", ".md", "a\\x.md", "\u1e61ources/x.md",
                     "\u017fources/x.md", "caf\u00e9.md", "x" * 1022 + ".md", ""):
            shown = preview(FIXTURE, dataclasses.replace(DRAFT, to_note=note))
            self.assertEqual((shown.ok, shown.request), (False, None), note)
            self.assertIn("not a note path", shown.blocks[0])


class Selection(Root):
    def test_what_is_not_the_sharers_own_line_is_not_found(self):
        for change in ({"line": "000000000000"}, {"note": "projects/absent.md"},
                       {"note": "../../team/platform/runbook.md"}, {"sharer": "bob"},
                       {"note": "../alice/" + NOTE, "sharer": "bob"}):
            shown = preview(FIXTURE, dataclasses.replace(DRAFT, **change))
            self.assertEqual((shown.blocks, shown.selected, shown.request),
                             ([P.NOT_FOUND], None, None))

    def test_only_a_person_shares(self):
        for sharer in ("alice-assistant", "release-bot", "mallory", ""):
            shown = preview(FIXTURE, dataclasses.replace(DRAFT, sharer=sharer))
            self.assertEqual((shown.ok, shown.selected, shown.request), (False, None, None))
            self.assertIn("a person", shown.blocks[0])

    def test_an_immutable_source_is_not_shared_this_way(self):
        shown = preview(FIXTURE, dataclasses.replace(
            DRAFT, note="sources/calls/planning-2026-11-30.md"))
        self.assertEqual((shown.blocks, shown.request), ([P.SOURCE_NOTE], None))

    def add_line(self, line):
        with (self.root / "vaults/person/alice" / NOTE).open("a") as file:
            file.write(line + "\n")
        return dataclasses.replace(DRAFT, line=P.line_id(line))

    def test_a_line_written_by_hand_is_shared_only_as_typed_words(self):
        draft = self.add_line("- [rule] Exports stop on Fridays, says [[Vendor renewal]]")
        for typed in ({}, {"text": "Exports stop on Fridays"}, {"category": "rule"}):
            shown = preview(self.root, dataclasses.replace(draft, **typed))
            self.assertEqual((shown.ok, shown.request, shown.links), (False, None, []))
            self.assertIn("--text, --category", shown.blocks[0])
        shown = preview(self.root, dataclasses.replace(draft, text="Exports stop on Fridays",
                                                       category="decision"))
        self.assertIn("everything on the selected line", shown.stays_private[0])
        self.assertEqual(shown.line, "- [decision] Exports stop on Fridays #stated "
                         "(by:alice@fe6f4814 2026-12-10) (unsourced - owner fiat, "
                         "platform planning 2026-12-09) (2026-12-10)")
        self.assertNotIn("date", shown.request["observations"][0])

    def test_the_validity_dates_of_the_line_are_carried(self):
        tail = "#stated (by:alice@c9cfa30e 2026-12-02) (unsourced - owner fiat, x) (2026-07-27)"
        for token, fields in (
                ("@effective[2026-06-10,2026-07-27)",
                 {"effective_from": "2026-06-10", "effective_to": "2026-07-27"}),
                ("@effective:2026-06", {"effective_from": "2026-06"}),
                ("@effective:2026", {"effective_from": "2026"})):
            with self.subTest(token):
                shown = preview(self.root, self.add_line(
                    f"- [status] {token} Exports ran on the old queue {tail}"))
                said = shown.request["observations"][0]
                self.assertEqual({k: v for k, v in said.items() if k.startswith("eff")}, fields)
                self.assertEqual(shown.line, f"- [status] {token} Exports ran on the old "
                                 "queue #stated (by:alice@fe6f4814 2026-12-10) (unsourced - "
                                 "owner fiat, platform planning 2026-12-09) (2026-07-27)")

    def test_a_line_the_server_could_not_have_written_is_not_taken_apart(self):
        # It looks like a line of note_append and is not one: a date that is no date, a
        # validity that ends before it starts, a stamp without an author id, both kinds
        # of evidence or neither, a category the writer renames. Nothing of it is
        # carried: the sharer types the words and the category.
        stamp = "(by:alice@c9cfa30e 2026-12-02)"
        fiat = "(unsourced - owner fiat, x)"
        tail = f"#stated {stamp} {fiat}"
        for line in (f"- [decision] Exports stop {tail} (2026-02-30)",
                     f"- [status] @effective[2026-07-27,2026-06-10) Exports ran {tail} (2026-07-27)",
                     f"- [status] @effective[2026-06,2026-06-01) Exports ran {tail} (2026-07-27)",
                     f"- [status] @effective[2026-06-10,2026-06-10) Exports ran {tail} (2026-07-27)",
                     f"- [status] @effective[2026,) Exports ran {tail} (2026-07-27)",
                     f"- [status] @effective:2026-13 Exports ran {tail} (2026-07-27)",
                     "- [decision] Dana approved the confidential renewal #stated "
                     "(by:alice 2026-13-40) (2026-12-02)",
                     f"- [decision] Exports stop #stated (by:alice 2026-12-02) {fiat} (2026-12-02)",
                     f"- [decision] Exports stop #stated (by:alice@c9cfa30e 2026-12) {fiat} (2026-12-02)",
                     f"- [decision] Exports stop #stated {stamp} (2026-12-02)",
                     f"- [decision] Exports stop #stated {stamp} src:[[A call]] {fiat} (2026-12-02)",
                     f"- [decision] Exports stop #stated {stamp} (unsourced - owner fiat, ) (2026-12-02)",
                     f"- [superseded] Exports stop {tail} (2026-12-02)",
                     # Sources the writer would have refused, or written otherwise.
                     "- [decision] Dana approved the confidential renewal #stated "
                     f"{stamp} src:[[Planning call 2026-11-30]] @2026-02-30 (2026-12-02)",
                     f"- [decision] Exports stop #stated {stamp} src:[[A call]] @2026-11 (2026-12-02)",
                     f"- [decision] Exports stop #stated {stamp} src:[[A call]] @m4 "
                     "src:[[A call]] @m4 (2026-12-02)",
                     f"- [decision] Exports stop #stated {stamp} src:[[A call|shown]] (2026-12-02)",
                     f"- [decision] Exports stop #stated {stamp} src:[[ A call]] (2026-12-02)",
                     f"- [decision] Exports stop #stated {stamp}"
                     + "".join(f" src:[[Call {n}]]" for n in range(21)) + " (2026-12-02)",
                     f"- [decision] Exports stop #stated {stamp}"
                     + "".join(f" src:[[Call {n}]]" for n in range(21)) + f" {fiat} (2026-12-02)",
                     # Words past the writer's limits.
                     f"- [decision] {'x' * 2001} {tail} (2026-12-02)",
                     f"- [decision] Exports\u200d stop {tail} (2026-12-02)",
                     f"- [Decision] Exports stop {tail} (2026-12-02)",
                     f"- [decision]  Exports stop {tail} (2026-12-02)"):
            draft = self.add_line(line)
            shown = preview(self.root, draft)
            self.assertEqual((shown.ok, shown.request), (False, None), line)
            self.assertIn("--text, --category", shown.blocks[0], line)
            shown = preview(self.root, dataclasses.replace(draft, text="Exports stop",
                                                           category="decision"))
            self.assertEqual(shown.request["observations"], [{
                "category": "decision", "text": "Exports stop", "provenance": "stated",
                "unsourced": "platform planning 2026-12-09"}], line)

    def test_a_line_with_sources_as_the_writer_writes_them_is_taken_apart(self):
        stamp = "(by:alice@c9cfa30e 2026-12-02)"
        for sources in ("src:[[A call]]", "src:[[A call]] @m4 src:[[A call]] @m5",
                        "src:[[sources/b.md]] @2026-11-28 src:[[Book]] p.41",
                        " ".join(f"src:[[Call {n}]]" for n in range(20))):
            shown = preview(self.root, self.add_line(
                f"- [decision] Exports stop #inferred {stamp} {sources} (2026-12-02)"))
            self.assertEqual(shown.blocks, [], sources)
            self.assertEqual(shown.request["observations"], [{
                "category": "decision", "text": "Exports stop", "provenance": "stated",
                "unsourced": "platform planning 2026-12-09", "date": "2026-12-02"}])
            self.assertNotIn("Call", crossing(shown))

    def test_a_line_the_sharer_has_since_corrected_is_shared_with_a_warning(self):
        # The validity a later line gives an older one is written on neither, so it
        # does not travel. The preview says that the selection has been superseded.
        self.assertEqual(preview(self.root, DRAFT).warnings, [])
        later = f"- [supersedes] Exports go through the amber queue [[Peregrine#^{BLUE}]] #stated"
        (self.root / "vaults/person/alice/later.md").write_text(f"# Later\n\n{later}\n")
        shown = preview(self.root, DRAFT)
        self.assertEqual((shown.blocks, shown.line), ([], LINE))
        self.assertEqual(len(shown.warnings), 1)
        self.assertIn(f"later.md · {P.line_id(later)} supersedes it", shown.warnings[0])
        self.assertIn("NOTE. Your own notes correct this line", P.render(shown))
        self.assertNotIn("later.md", crossing(shown))
        self.assertEqual(preview(self.root, dataclasses.replace(DRAFT, line=GREEN)).warnings, [])

    def test_a_line_that_replaces_another_points_at_a_line_of_the_team(self):
        # `supersedes` without a pointer is written by the server and replaces nothing.
        for category in ("supersedes", "superseded", "endorsed", "contradiction"):
            shown = with_text("Exports go through the amber queue", category=category)
            self.assertEqual((shown.ok, shown.request), (False, None))
            self.assertIn("point at no line of team/platform", shown.blocks[0])
            shown = with_text("Exports go through the amber queue [[runbook]]", category=category)
            self.assertFalse(shown.ok, "a link to a note is no pointer to a line")
            shown = with_text(f"Exports go through the amber queue [[projects/peregrine#^{TEAM_LINE}]]",
                              category=category)
            self.assertEqual(shown.blocks, [])

    def test_evidence_in_the_words_of_the_line_is_not_carried(self):
        # A code anchor is evidence, and a date in brackets may be read as the line's
        # own date. Neither crosses unless the sharer says it in plain words.
        tail = "#stated (by:alice@c9cfa30e 2026-12-02) (unsourced - owner fiat, x) (2026-12-02)"
        for words, why in (
                ("Exports use code://example.test/acme/queue/src/blue.rs@" + "0" * 40, "anchor"),
                ("Exports stopped (2026) [[runbook]]", "date in brackets")):
            draft = self.add_line(f"- [decision] {words} {tail}")
            shown = preview(self.root, draft)
            self.assertEqual((shown.ok, shown.request), (False, None), words)
            self.assertIn(why, shown.blocks[0])
            self.assertTrue(preview(self.root, dataclasses.replace(
                draft, text="Exports use the blue queue")).ok)

    def test_a_vault_is_found_by_its_exact_name(self):
        # Contract 7.2, row 90: `aLice` is not Alice's vault, on a file system that folds
        # names too. The walk never opens a name it was given, only names it listed.
        person = self.root / "vaults/person"
        (person / "alice").rename(person / "aLice")
        real = os.scandir

        def folding(path):
            return real(str(path).replace("person/alice", "person/aLice"))
        with unittest.mock.patch.object(os, "scandir", folding):
            with os.scandir(person / "alice") as entries:  # The fold, as simulated.
                self.assertIn("projects", [entry.name for entry in entries])
            shown = preview(self.root, DRAFT)
            listing = self.run_listing()
        self.assertEqual((shown.blocks, shown.request), ([P.NOT_FOUND], None))
        self.assertEqual(listing, (2, P.NOT_FOUND + "\n"))
        self.assertIsNone(P.directory_of(self.root, "vaults", "person", "alice"))
        self.assertIsNotNone(P.directory_of(self.root, "vaults", "person", "aLice"))

    def run_listing(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), unittest.mock.patch.object(
                sys, "argv", ["preview.py", "--root", str(self.root), "--as", "alice",
                              "--note", NOTE]):
            return P.main(), out.getvalue()

    def test_a_root_of_another_schema_is_not_read(self):
        self.edit("exograph.toml", "schema       = 2", "schema       = 1")
        shown = preview(self.root, DRAFT)
        self.assertEqual((shown.blocks, shown.selected, shown.request), ([P.SCHEMA], None, None))
        self.assertEqual(self.run_listing(), (2, P.SCHEMA + "\n"))

    def test_a_symbolic_link_is_not_followed(self):
        # The server's index leaves links out, so a link is no note, here or there.
        mine = self.root / "vaults/person/alice"
        team = self.root / "vaults" / TEAM
        outside = self.root / "outside"
        shutil.copytree(mine / "projects", outside)
        (mine / "linked.md").symlink_to(outside / "peregrine.md")
        (mine / "linked").symlink_to(outside, target_is_directory=True)
        (team / "linked.md").symlink_to(team / "runbook.md")
        for note in ("linked.md", "linked/peregrine.md"):
            shown = preview(self.root, dataclasses.replace(DRAFT, note=note))
            self.assertEqual((shown.blocks, shown.request), ([P.NOT_FOUND], None), note)
        self.assertFalse(preview(self.root, dataclasses.replace(DRAFT, to_note="linked.md")).ok)
        self.assertFalse(preview(self.root, dataclasses.replace(DRAFT, text="[[linked]]")).ok)
        # The vault itself, and a directory above it.
        for path in ("vaults/person/alice", "vaults/person"):
            moved = self.root / (path.replace("/", "-") + "-moved")
            (self.root / path).rename(moved)
            (self.root / path).symlink_to(moved, target_is_directory=True)
            self.assertEqual(preview(self.root, DRAFT).blocks, [P.NOT_FOUND], path)
            (self.root / path).unlink()
            moved.rename(self.root / path)
        self.assertEqual(preview(self.root, DRAFT).line, LINE)

    def test_a_note_this_prototype_cannot_read_as_the_server_does_is_refused(self):
        # A fenced block: the server's rules for where one ends are not written again.
        for fence in ("```\nx\n```\n", "~~~~\nx\n~~~~\n", "  ```rust\n"):
            with self.subTest(fence):
                file = self.root / "vaults/person/alice" / NOTE
                kept = file.read_bytes()
                file.write_bytes(kept + fence.encode())
                self.assertEqual(preview(self.root, DRAFT).blocks, [P.UNREADABLE])
                file.write_bytes(kept)
        file.write_bytes(kept + b"\xff\n")
        self.assertEqual(preview(self.root, DRAFT).blocks, [P.UNREADABLE])
        os.truncate(file, P.MAX_NOTE_BYTES + 1)
        self.assertEqual(preview(self.root, DRAFT).blocks, [P.NOT_FOUND])

    def test_frontmatter_is_not_read_for_lines(self):
        # As the server reads it: closed by `---` or `...`, and absent when never closed.
        line = "- [decision] Hidden in the frontmatter"
        for head, found in ((f"---\n{line}\n---\n", False), (f"---\n{line}\n...\n", False),
                            (f"---\n{line}\n", True), (f"\ufeff---\n{line}\n---\n", False),
                            (f"\n---\n{line}\n---\n", True)):
            ids = [P.line_id(text) for _, text in P.observations(head.encode())]
            self.assertEqual(ids == [P.line_id(line)], found, head)


class Words(unittest.TestCase):
    def test_words_the_server_would_refuse_or_rewrite_are_blocked(self):
        for text in ("Exports #stated here", "Exports (by:me 2026-01-01)", "see src:[[A]]",
                     "Exports @effective:2026", "Exports (unsourced - owner fiat, x)",
                     "Exports stopped (2026-12-01)", "two\nlines", "tab\there",
                     "reversed \u202e text", "zero\u200bwidth", "", "   ", "x" * 2001,
                     "see code://example.test/a/b@" + "0" * 40, "see code://broken",
                     "Exports stopped (2026) [[runbook]]", "Exports stopped (2026-12)"):
            shown = with_text(text)
            self.assertEqual((shown.ok, shown.request), (False, None), repr(text))

    def test_words_are_trimmed_and_otherwise_sent_as_typed(self):
        shown = with_text(" \u00a0 Exports use the blue  queue; ask Bob (he knows) \u2003")
        self.assertEqual(shown.request["observations"][0]["text"],
                         "Exports use the blue  queue; ask Bob (he knows)")
        self.assertIn("] Exports use the blue  queue; ask Bob (he knows) #stated", shown.line)

    def test_a_character_that_is_hard_to_see_blocks_the_share(self):
        # More than the server refuses: it writes tag characters, joiners, odd spaces and
        # variation selectors. The first of these spells "Dana" in characters no font draws.
        for hidden, code in (("\U000e0044\U000e0061\U000e006e\U000e0061", "U+E0044"),
                             ("\u200d", "U+200D"), ("\u00ad", "U+00AD"), ("\u00a0", "U+00A0"),
                             ("\u2003", "U+2003"), ("\ufe0f", "U+FE0F"), ("\u3164", "U+3164"),
                             ("\ue000", "U+E000"), ("\u0378", "U+0378"), ("\u202e", "U+202E")):
            changes = [{"text": f"Exports use{hidden} the blue queue"},
                       {"where": f"platform{hidden} planning"}]
            if not hidden.isspace():
                # A space of any kind in a client's name is one the server makes plain.
                changes.append({"client": f"share-preview{hidden} 1"})
            for change in changes:
                shown = preview(FIXTURE, dataclasses.replace(DRAFT, **change))
                self.assertEqual((shown.ok, shown.request, shown.line), (False, None, None))
                self.assertIn(code, shown.blocks[0])

    def test_characters_outside_ascii_are_spelled_out(self):
        shown = with_text("Exports go to the caf\u00e9 queue \u2014 \u043e\u043a")
        self.assertEqual(shown.blocks, [])
        text = P.render(shown)
        self.assertIn("caf\u00e9 queue \u2014 \u043e\u043a #stated", text)
        self.assertIn("with every character outside ASCII spelled out:", text)
        self.assertIn("caf\\xe9 queue \\u2014 \\u043e\\u043a #stated", text)
        self.assertNotIn("spelled out", P.render(preview(FIXTURE, DRAFT)))

    def test_the_author_is_that_of_the_client_named(self):
        # The harness is part of the author id (7.5): another client, another id.
        ids = {client: preview(FIXTURE, dataclasses.replace(DRAFT, client=client)).author["id"]
               for client in ("share-preview 1", "share-preview 2", None)}
        self.assertEqual(len(set(ids.values())), 3)
        self.assertEqual(ids["share-preview 1"], "fe6f4814")
        # The server keeps a client's name as one line: so does the preview.
        for client in ("share-preview  1", " share-preview\t1\n", "share-preview\u00a01"):
            shown = preview(FIXTURE, dataclasses.replace(DRAFT, client=client))
            self.assertEqual((shown.author["id"], shown.author["harness"], shown.line),
                             ("fe6f4814", "share-preview 1", LINE), repr(client))
        for client in ("", "  ", "\t"):
            self.assertNotIn("harness", preview(FIXTURE, dataclasses.replace(
                DRAFT, client=client)).author)
        unnamed = preview(FIXTURE, dataclasses.replace(DRAFT, client=None))
        self.assertIn("a client that reports no name", P.render(unnamed))
        self.assertNotIn("harness", unnamed.author)

    def test_where_is_one_plain_line(self):
        for where in ("", "  ", "in (private)", "in [[Runbook]]", "x" * 501, "a\nb",
                      "stand-up #inferred", "stand-up @effective:2026", "src:notes",
                      "code://example.test/a/b@" + "0" * 40):
            shown = preview(FIXTURE, dataclasses.replace(DRAFT, where=where))
            self.assertEqual((shown.ok, shown.request), (False, None), repr(where))

    def test_the_category_is_one_the_server_writes(self):
        for category in ("Bad", "two words", "x", "-a"):
            self.assertFalse(with_text("Exports", category=category).ok, category)
        shown = with_text(f"Exports [[projects/peregrine#^{TEAM_LINE}]]", category="superseded")
        self.assertEqual(shown.request["observations"][0]["category"], "supersedes")
        self.assertTrue(shown.line.startswith("- [supersedes] Exports [[projects/"))

    def test_today_is_a_day(self):
        for today in ("2026-12", "2026-02-30", "tomorrow"):
            self.assertFalse(preview(FIXTURE, dataclasses.replace(DRAFT, today=today)).ok)


class Fixture(unittest.TestCase):
    def test_every_author_record_has_the_id_of_its_fields(self):
        records = sorted(FIXTURE.rglob(".exograph/authors/*.md"))
        self.assertEqual(len(records), 3)
        for file in records:
            fields = dict(line.split(": ", 1) for line in file.read_text().splitlines()
                          if ": " in line)
            owners = dict(pair.split("=") for pair in fields.get("owners", "").split("; ")
                          if pair)
            record = dict(fields, chain=fields["chain"].split(" > "), owners=owners)
            self.assertEqual(author_id(record), file.stem)
            self.assertEqual(fields["id"], file.stem)

    def test_the_lines_have_the_ids_the_tests_name(self):
        ids = [P.line_id(line) for _, line in P.observations(PRIVATE_NOTE.read_bytes())]
        self.assertEqual(ids, [BLUE, GREEN, RUNBOOK, CONCERN])

    def test_the_private_words_are_private(self):
        # Each word is in Alice's vault, as text or as a file name, and nowhere else.
        mine = FIXTURE / "vaults/person/alice"
        private = b"".join(file.relative_to(mine).as_posix().encode() + file.read_bytes()
                           for file in sorted(mine.rglob("*")) if file.is_file())
        for word in run.PRIVATE:
            self.assertIn(word.encode(), private)
        run.check_no_private_words(FIXTURE)

    def test_a_private_word_in_a_shared_vault_is_caught(self):
        with tempfile.TemporaryDirectory(prefix="exograph-sharing-") as directory:
            root = Path(directory) / "root"
            shutil.copytree(FIXTURE, root)
            (root / "vaults" / TEAM / "leak.md").write_text("Ask Dana\n")
            with self.assertRaisesRegex(AssertionError, "leak.md holds 'Dana'"):
                run.check_no_private_words(root)


class CommandLine(unittest.TestCase):
    ARGS = ["--as", "alice", "--note", NOTE]
    SHARE = ["--to", TEAM, "--into", NOTE, "--where", run.WHERE, "--today", "2026-12-10",
             "--client", "share-preview 1"]

    def run_main(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), unittest.mock.patch.object(
                sys, "argv", ["preview.py", *args]):
            status = P.main()
        return status, out.getvalue()

    def test_the_lines_of_a_note_are_listed_with_their_ids(self):
        status, out = self.run_main(*self.ARGS)
        self.assertEqual(status, 0)
        self.assertEqual([line.split()[0] for line in out.splitlines()],
                         [BLUE, GREEN, RUNBOOK, CONCERN])
        self.assertEqual(self.run_main("--as", "bob", "--note", NOTE),
                         (2, P.NOT_FOUND + "\n"))

    def test_a_share_is_shown_and_a_blocked_one_exits_2(self):
        status, out = self.run_main(*self.ARGS, "--line", BLUE, *self.SHARE)
        self.assertEqual(status, 0)
        self.assertIn(LINE, out)
        status, out = self.run_main(*self.ARGS, "--line", GREEN, *self.SHARE)
        self.assertEqual(status, 2)
        self.assertIn("BLOCKED", out)

    def test_json_holds_the_request(self):
        status, out = self.run_main(*self.ARGS, "--line", BLUE, *self.SHARE, "--json")
        shown = json.loads(out)
        self.assertEqual((status, shown["ok"], shown["line"]), (0, True, LINE))
        self.assertEqual(shown["request"], preview(FIXTURE, DRAFT).request)
        # The whole preview: what the text says is in the JSON too.
        text = P.render(preview(FIXTURE, DRAFT))
        for key in ("assumptions", "cannot_be_recalled", "afterwards", "stays_private"):
            self.assertGreater(len(shown[key]), 1)
            for said in shown[key]:
                self.assertIn(said, text)

    def test_the_program_runs_from_any_directory(self):
        done = subprocess.run([sys.executable, str(Path(P.__file__)), *self.ARGS], cwd="/",
                              capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout.split()[0]), (0, BLUE))


class Documents(unittest.TestCase):
    FILES = [FIXTURE.parent / "PROPOSAL.md", FIXTURE.parent / "README.md"]

    def test_every_relative_link_leads_somewhere(self):
        for file in self.FILES:
            for target in re.findall(r"\]\(([^)#]*)(#[^)]*)?\)", file.read_text()):
                path, anchor = target
                if path.startswith("https://"):
                    continue
                linked = (file.parent / path).resolve() if path else file
                self.assertTrue(linked.exists(), f"{file.name}: {path}")
                if anchor:
                    headings = {re.sub(r"[^a-z0-9 -]", "", line.lstrip("#").strip().lower())
                                .replace(" ", "-")
                                for line in linked.read_text().splitlines()
                                if line.startswith("#")}
                    self.assertIn(anchor[1:], headings, f"{file.name}: {path}{anchor}")

    def test_the_preview_quoted_in_the_proposal_is_the_preview(self):
        quoted = self.FILES[0].read_text().split("```")[1].strip().splitlines()
        shown = P.render(preview(FIXTURE, DRAFT)).splitlines()
        self.assertGreater(len(quoted), 16)
        for line in quoted:
            if line:
                self.assertIn(line, shown)

    def test_the_commands_of_the_readme_name_real_lines(self):
        text = self.FILES[1].read_text()
        for word in (BLUE, GREEN, NOTE, TEAM, "preview_test.py", "run.py", "--where",
                     '--client "share-preview 1"'):
            self.assertIn(word, text)


if __name__ == "__main__":
    unittest.main()
