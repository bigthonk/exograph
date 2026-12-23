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
DRAFT = Draft(sharer="alice", note=NOTE, line=BLUE, text=run.BLUE_WORDS, category="decision",
              date="2026-11-30", to_vault=TEAM, to_note=NOTE, where=run.WHERE,
              today="2026-12-10", client="share-preview 1")
LINE = ("- [decision] Peregrine exports go through the blue queue #stated "
        "(by:alice@fe6f4814 2026-12-10) (unsourced - owner fiat, platform planning "
        "2026-12-09) (2026-11-30)")
PRIVATE_NOTE = FIXTURE / "vaults/person/alice" / NOTE
TEAM_NOTE = FIXTURE / "vaults" / TEAM / NOTE
TEAM_LINE = "814d2623c7f0"  # the one line of the team's Peregrine note, a status
TEAM_RULE = "231d42eaa846"  # the one line of the team's runbook, a rule
GREEN_WORDS = "The green queue is retired once [[Vendor renewal]] closes"
RUNBOOK_WORDS = "Queue changes follow the steps in [[Runbook]]"
EXCERPT, OWN = "an excerpt of the selected line", "your own: they are not in the selected line as typed"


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
        for kept in ("nothing of it is sent but what you typed", "who wrote it and when",
                     "its sources", "3 other observation lines", "served nothing"):
            self.assertIn(kept, stays)
        # The line itself is shown to the sharer, whole, and to nobody else.
        shown = preview(FIXTURE, DRAFT)
        self.assertIn("src:[[Planning call 2026-11-30]] @m4", shown.selected["text"])
        self.assertIn(shown.selected["text"], P.render(shown))
        self.assertNotIn("Planning call", crossing(shown))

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
        shown = preview(FIXTURE, dataclasses.replace(DRAFT, line=GREEN, text=GREEN_WORDS))
        self.assertEqual((shown.ok, shown.request, shown.line, shown.author),
                         (False, None, None, None))
        self.assertEqual(shown.links, [{"link": "[[Vendor renewal]]", "opens": None}])
        self.assertEqual(len(shown.blocks), 1)
        self.assertIn("[[Vendor renewal]]", shown.blocks[0])

    def test_the_same_decision_in_plain_words_passes(self):
        shown = preview(FIXTURE, dataclasses.replace(
            DRAFT, line=GREEN, text="The green queue is retired in January"))
        self.assertEqual((shown.blocks, shown.words), ([], OWN))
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
        shown = preview(FIXTURE, dataclasses.replace(DRAFT, line=RUNBOOK, text=RUNBOOK_WORDS))
        self.assertEqual((shown.ok, shown.links, shown.words),
                         (False, [{"link": "[[Runbook]]", "opens": None}], EXCERPT))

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
            for draft in (DRAFT, dataclasses.replace(DRAFT, line=GREEN, text=GREEN_WORDS),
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
        for draft in (dataclasses.replace(DRAFT, line=GREEN, text=GREEN_WORDS),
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
        # A note without the heading the line goes under: the server would add it, and
        # a heading can become the note's title.
        note.write_bytes(kept.replace(b"## Observations\n", b"## Notes\n"))
        shown = preview(self.root, DRAFT)
        self.assertEqual((shown.ok, shown.request, shown.destination), (False, None, None))
        self.assertIn("## Observations", shown.blocks[0])
        note.write_bytes(kept)
        self.assertEqual(preview(self.root, DRAFT).line, LINE)
        # A vault whose `sources` is a link, or is spelled another way beside the real one.
        team = self.root / "vaults" / TEAM
        for name, make in (("sources", lambda path: path.symlink_to(team / "projects")),
                           ("Sources", lambda path: path.mkdir()),
                           ("sources", lambda path: path.write_text("a file\n"))):
            make(team / name)
            shown = preview(self.root, DRAFT)
            self.assertEqual((shown.ok, shown.request), (False, None), name)
            self.assertIn("under the name sources", shown.blocks[0])
            (team / name).rmdir() if (team / name).is_dir() and not (
                team / name).is_symlink() else (team / name).unlink()
        (team / "sources").mkdir()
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

    def test_a_line_the_vault_already_holds_or_points_at_is_not_shared_again(self):
        # The same line twice is one line to every pointer (contract 4.4): the second
        # copy would be superseded by whatever superseded the first.
        team = self.root / "vaults" / TEAM
        new_id = P.line_id(LINE)
        # As after a first share: the vault holds the sharer's author record.
        record = team / ".exograph/authors/fe6f4814.md"
        record.write_text(P.record_of(preview(FIXTURE, DRAFT).author) + "created: 2026-12-01\n---\n")
        for path, text in (("runbook.md", LINE + "\n"), ("fenced.md", f"```\n{LINE[2:]}\n```\n"),
                           ("later.md", f"- [supersedes] Use amber [[projects/peregrine#^{new_id}]]\n"),
                           ("sources/s.md", f"See [[x#^{new_id}]]\n")):
            file = team / path
            file.parent.mkdir(exist_ok=True)
            kept = file.read_bytes() if file.exists() else None
            file.write_bytes((kept or b"# Note\n\n") + text.encode())
            shown = preview(self.root, DRAFT)
            self.assertEqual((shown.ok, shown.request, shown.line), (False, None, None), path)
            self.assertIn("already holds this exact line", shown.blocks[0])
            file.write_bytes(kept) if kept is not None else file.unlink()
        self.assertEqual(preview(self.root, DRAFT).line, LINE)
        # A line that was written once and then removed by hand is still in the write
        # log, and the server would serve a new copy with the first write's id.
        log = team / ".exograph/writes/2026-12/0123456789ab.jsonl"
        log.parent.mkdir(parents=True)
        log.write_text(json.dumps({"v": 1, "id": "0123456789ab.1", "lines": ["- [a] x"]}) + "\n")
        self.assertEqual(preview(self.root, DRAFT).line, LINE)
        # The server reads each log line as JSON, so the same line spelled another way
        # is the same line; a line that is no JSON, or in a file of another name, is none.
        entry = json.dumps({"v": 1, "id": "0123456789ab.1", "lines": ["- [a] x", LINE]})
        spelled = entry.replace("Peregrine", "\\u0050eregrine")
        self.assertNotIn(LINE, spelled)
        # So is the line with space at its end, which the server leaves out when it
        # matches; an entry with space around it, which the server trims (a no-break
        # space too); an entry that names `lines` twice; and a file of any name.
        spaced = json.dumps({"v": 1, "lines": [LINE + " \u00a0\t"]})
        twice = '{"lines": ' + json.dumps([LINE]) + ', "lines": []}'
        nested = json.dumps({"outer": [1, {"inner": [[{"lines": [LINE]}]]}]})
        # A line that is no JSON ends nothing: the entry after it is read, and the
        # words NaN and Infinity inside a string are only words.
        after = '{"order": Infinity}\n' + json.dumps({"lines": [LINE], "note": "NaN Infinity"})
        for text in (entry, spelled, "not json\n" + spelled + "\n12\n{\"lines\": 3}",
                     spaced, "\u00a0 " + entry + "\u2003\r", twice, nested, after):
            for name in (log, log.with_suffix(".txt")):
                name.write_text(text + "\n")
                shown = preview(self.root, DRAFT)
                self.assertEqual((shown.ok, shown.request), (False, None), text)
                self.assertIn("in its write log", shown.blocks[0])
                name.unlink()
        for text in (entry[:-5], "\ufeff" + entry, json.dumps({"lines": [" " + LINE]}),
                     json.dumps({"lines": LINE}), json.dumps({"order": (1 << 53) - 1}),
                     json.dumps(LINE), "12", "null",
                     '{"padding": ' + "7" * 5000 + ', "lines": ["- [a] x"]}',
                     # Not JSON to its end: nothing in it counts, the line and the
                     # order included.
                     entry + "junk", entry + entry, '{"order": 9007199254740992}junk',
                     '{"a": ' + entry + ", junk}", nested[:-1],
                     # Python reads these three as numbers; they are no JSON.
                     '{"order": Infinity}', '{"x": NaN, "lines": ' + json.dumps([LINE]) + "}",
                     '{"x": -Infinity, "lines": ' + json.dumps([LINE]) + "}",
                     "[" + entry + ", NaN]"):
            # A torn line and a line after a byte-order mark are no JSON, and the
            # server takes neither as a write. Space before a line is another line.
            log.write_text(text + "\n")
            self.assertEqual(preview(self.root, DRAFT).line, LINE, text)
        # What the server would refuse to write after, or read differently: a write
        # order with no number left, bytes that are no text, the log under a name in
        # another case.
        # An entry with a number past any integer the reader converts is still read.
        log.write_text('{"padding": ' + "7" * 5000 + ', "lines": ' + json.dumps([LINE]) + "}\n")
        shown = preview(self.root, DRAFT)
        self.assertEqual((shown.ok, shown.request), (False, None))
        self.assertIn("in its write log", shown.blocks[0])
        positional = [1, "0123456789ab.1", 1, "2026-12-10T10:00:00Z", "0123456789ab", "fe6f4814",
                      NOTE, "sha256:" + "0" * 64, "sha256:" + "1" * 64, [LINE], {}, None, TEAM, []]
        for make, undo in (
                (lambda: log.write_text(json.dumps({"v": 1, "order": 1 << 53}) + "\n"), None),
                (lambda: log.write_text('{"order": ' + "9" * 5000 + "}\n"), None),
                (lambda: log.write_text('{"order": 1e400}\n'), None),
                # The server can read an entry written as a list, its fields in order.
                (lambda: log.write_text(json.dumps(positional) + "\n"), None),
                (lambda: log.write_text("[]\n"), None),
                (lambda: log.write_text("[" * 100000 + "\n"), None),
                (lambda: log.write_bytes(b"\xff\n"), None),
                (lambda: log.parent.parent.rename(log.parent.parent.with_name("Writes")),
                 lambda: log.parent.parent.with_name("Writes").rename(log.parent.parent))):
            make()
            shown = preview(self.root, DRAFT)
            self.assertEqual((shown.ok, shown.request), (False, None))
            self.assertIn("is not the write log the server keeps", shown.blocks[0])
            undo and undo()
        log.unlink()
        # A directory of the log that can be listed and not entered, empty as it is:
        # the server cannot look into it and refuses the write. The month, the log's
        # directory, and `.exograph` with nothing in it that the preview looks for.
        internal = team / ".exograph"
        self.assertEqual(preview(self.root, DRAFT).line, LINE, "the control: an empty month")
        if os.geteuid() != 0:
            record.unlink()
            for closed in (log.parent, log.parent.parent, internal):
                closed.chmod(0o600)
                self.assertEqual((os.access(closed, os.X_OK), os.listdir(closed) is not None),
                                 (False, True), "the control: listed, not entered")
                shown = preview(self.root, DRAFT)
                closed.chmod(0o700)
                self.assertEqual((shown.ok, shown.request), (False, None), closed.name)
                # Closed above the author records too, it is the record check that blocks.
                self.assertIn("already holds an author record" if closed == internal
                              else "is not the write log the server keeps", shown.blocks[0])
            # `writes` with nothing in it, under an open `.exograph`.
            log.parent.rmdir()
            log.parent.parent.chmod(0o600)
            self.assertEqual((os.access(internal, os.X_OK), os.listdir(log.parent.parent)),
                             (True, []))
            shown = preview(self.root, DRAFT)
            log.parent.parent.chmod(0o700)
            self.assertEqual((shown.ok, shown.request), (False, None))
            self.assertIn("is not the write log the server keeps", shown.blocks[0])
            self.assertEqual(preview(self.root, DRAFT).line, LINE, "the control: open again")
            # `.exograph` with no `writes` and no `authors` in it at all.
            log.parent.parent.rmdir()
            shutil.rmtree(internal / "authors")
            self.assertEqual((os.listdir(internal), preview(self.root, DRAFT).line), ([], LINE))
            internal.chmod(0o600)
            shown = preview(self.root, DRAFT)
            internal.chmod(0o700)
            self.assertEqual((shown.ok, shown.request), (False, None))
            self.assertIn("is not the write log the server keeps", shown.blocks[0])
            (internal / "authors").mkdir()
            log.parent.mkdir(parents=True)
            record.write_text(P.record_of(preview(FIXTURE, DRAFT).author)
                              + "created: 2026-12-01\n---\n")
        # What is not the log the server keeps: the server may refuse the write. A
        # pipe would also make a reader wait, and is not opened.
        for make in (lambda: log.symlink_to(team / "runbook.md"), lambda: os.mkfifo(log),
                     lambda: log.mkdir(),
                     lambda: (log.parent.rmdir(), log.parent.symlink_to(team / "projects")),
                     lambda: (log.parent.unlink(), log.parent.write_text("a file\n")),
                     lambda: (log.parent.unlink(), log.parent.parent.rmdir(),
                              log.parent.parent.write_text("a file\n"))):
            make()
            shown = preview(self.root, DRAFT)
            self.assertEqual((shown.ok, shown.request), (False, None))
            self.assertIn("is not the write log the server keeps", shown.blocks[0])
            if log.is_symlink() or log.is_fifo():
                log.unlink()
            elif log.is_dir():
                log.rmdir()

    def test_a_stamp_that_waits_for_the_record_blocks_the_share(self):
        # A team line already stamped with the id the share would be written under,
        # with no record of that id: the share would create the record, and the old
        # line would be read as written with this client.
        author = preview(self.root, DRAFT).author["id"]
        runbook = self.root / "vaults" / TEAM / "runbook.md"
        kept = runbook.read_bytes()
        runbook.write_bytes(kept + f"- [decision] Retire the old queue #stated "
                                   f"(by:alice@{author} 2026-11-20)\n".encode())
        shown = preview(self.root, DRAFT)
        self.assertEqual((shown.ok, shown.request, shown.author), (False, None, None))
        self.assertIn("which has no record yet", shown.blocks[0])
        # With the record there, nothing changes hands.
        record = self.root / "vaults" / TEAM / ".exograph/authors" / (author + ".md")
        record.write_text(P.record_of(preview(FIXTURE, DRAFT).author) + "created: 2026-12-01\n---\n")
        self.assertEqual(preview(self.root, DRAFT).line, LINE)
        record.unlink()
        runbook.write_bytes(kept)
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

    def test_nothing_is_taken_from_the_selected_line(self):
        # Whatever the line is (one the server wrote, one typed by hand, one that only
        # looks written), the request holds what the sharer typed and nothing else. So
        # the same typed fields give the same request, whichever line is selected.
        stamp = "(by:alice@c9cfa30e 2026-12-02)"
        lines = [BLUE, GREEN, CONCERN] + [self.add_line(line).line for line in (
            "- [rule] Exports stop on Fridays, says [[Vendor renewal]]",
            f"- [status] @effective[2026-06-10,2026-07-27) Exports ran on the old queue "
            f"#stated {stamp} (unsourced - owner fiat, x) (2026-07-27)",
            "- [decision] Dana approved the confidential renewal #stated "
            "(by:alice 2026-13-40) (2026-12-02)",
            f"- [decision] Dana approved the renewal #stated {stamp} "
            "src:[[Planning call 2026-11-30]] @2026-02-30 (2026-12-02)",
            f"- [decision] Exports use code://broken #stated {stamp} "
            "(unsourced - owner fiat, x) (2026)",
            f"- [supersedes] {'x' * 2001} #hunch {stamp} (unsourced - owner fiat, x) (2026-12-02)")]
        sent = set()
        for line in lines:
            draft = dataclasses.replace(DRAFT, line=line)
            for missing in ({"text": None}, {"category": None}, {"category": ""},
                            {"text": None, "category": None}):
                shown = preview(self.root, dataclasses.replace(draft, **missing))
                self.assertEqual((shown.ok, shown.request, shown.words), (False, None, None))
                self.assertIn("--text, --category", shown.blocks[0])
            shown = preview(self.root, draft)
            self.assertEqual(shown.request["observations"], [{
                "category": "decision", "text": run.BLUE_WORDS, "provenance": "stated",
                "unsourced": "platform planning 2026-12-09", "date": "2026-11-30"}])
            self.assertEqual(shown.words, EXCERPT if line == BLUE else OWN)
            sent.add(crossing(shown))
        self.assertEqual(len(sent), 1)

    def test_the_date_is_the_one_typed_or_the_day_of_the_write(self):
        shown = preview(FIXTURE, dataclasses.replace(DRAFT, date=None))
        self.assertNotIn("date", shown.request["observations"][0])
        self.assertTrue(shown.line.endswith(" (2026-12-10)"))
        for date in ("2026", "2026-11", "2024-02-29"):
            shown = preview(FIXTURE, dataclasses.replace(DRAFT, date=date))
            self.assertEqual(shown.request["observations"][0]["date"], date)
            self.assertTrue(shown.line.endswith(f" ({date})"))
        for date in ("2026-02-30", "2026-13", "tomorrow", "", "2026-1-2", " 2026"):
            shown = preview(FIXTURE, dataclasses.replace(DRAFT, date=date))
            self.assertEqual((shown.ok, shown.request), (False, None), date)
            self.assertIn("--date", shown.blocks[0])

    def test_a_line_other_notes_point_at_is_shared_with_a_warning(self):
        # What a later line says about the selected one (that it is replaced, endorsed,
        # contradicted) is written on neither and does not travel. The preview warns of
        # every pointer at it: in a note, a source or a fence, resolved or not. That is
        # more than the server counts, so that nothing it knows of is missed.
        self.assertEqual(preview(self.root, DRAFT).warnings, [])
        mine = self.root / "vaults/person/alice"
        (mine / "sources/report.md").write_text(f"# Report\n\nSee [[Peregrine#^{BLUE}]].\n")
        (mine / "later.md").write_text(
            f"# Later\n\n- [supersedes] Use amber [[Missing#^{BLUE}]] #stated\n\n```\nx\n```\n")
        (mine / "other.md").write_text(f"# Other\n\n- [fact] About [[Peregrine#^{GREEN}]]\n")
        shown = preview(self.root, DRAFT)
        self.assertEqual((shown.blocks, shown.line), ([], LINE))
        self.assertEqual([warning.split(" in your notes")[0] for warning in shown.warnings],
                         ["later.md", "sources/report.md"])
        self.assertIn("NOTE. later.md in your notes points at this line", P.render(shown))
        self.assertNotIn("later.md", crossing(shown))
        self.assertEqual(preview(self.root, dataclasses.replace(DRAFT, line=CONCERN)).warnings, [])

    def test_a_file_whose_name_is_not_utf8_is_no_note(self):
        # The server's walk leaves such a name out, so nothing in the file counts.
        odd = os.fsencode(self.root / "vaults/person/alice") + b"/odd\xff.md"
        try:
            with open(odd, "wb") as file:
                file.write(f"See [[Peregrine#^{BLUE}]]\n".encode())
        except OSError:
            self.skipTest("this file system keeps no such name")
        shown = preview(self.root, DRAFT)
        self.assertEqual((shown.warnings, shown.line), ([], LINE))
        json.dumps(dataclasses.asdict(shown)).encode("utf-8")

    def test_a_line_that_replaces_another_points_at_a_line_of_the_team(self):
        # `supersedes` without a pointer is written by the server and replaces nothing.
        for category in ("supersedes", "superseded"):
            shown = with_text("Exports go through the amber queue", category=category)
            self.assertEqual((shown.ok, shown.request), (False, None))
            self.assertIn("point at no line of team/platform", shown.blocks[0])
            for words in ("Exports go through the amber queue [[runbook]]",
                          f"Exports go through the amber queue [[runbook|#^{TEAM_LINE}]]",
                          f"Exports go through the amber queue [[runbook|x]] #^{TEAM_LINE}"):
                # A link to a note, and a line id that is only the shown text of one.
                shown = with_text(words, category=category)
                self.assertEqual((shown.ok, shown.request), (False, None), words)
                self.assertIn("point at no line", "\n".join(shown.blocks))
            shown = with_text(f"Exports go through the amber queue [[runbook#^{TEAM_RULE}]]",
                              category=category)
            self.assertEqual(shown.blocks, [])
            # A correction corrects a decision, a rule or a correction: not a status,
            # which the sharer's word is no evidence for, alone or beside a rule.
            for words in (f"Exports [[projects/peregrine#^{TEAM_LINE}]]",
                          f"Exports [[runbook#^{TEAM_RULE}]] [[projects/peregrine#^{TEAM_LINE}]]"):
                shown = with_text(words, category=category)
                self.assertEqual((shown.ok, shown.request), (False, None), words)
                self.assertIn(f"the line {TEAM_LINE} these words would replace is of category "
                              "status", shown.blocks[0])
        # As a plain link in a decision, a pointer at any line the team holds is one.
        self.assertTrue(with_text(f"Exports, see [[projects/peregrine#^{TEAM_LINE}]]").ok)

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
        read = []
        real = P.notes_of, P.read_file
        P.notes_of = lambda *args: read.append(args) or real[0](*args)
        P.read_file = lambda entry: read.append(entry.path) or real[1](entry)
        try:
            shown = preview(self.root, DRAFT)
            self.assertEqual((shown.blocks, shown.selected, shown.request), ([P.SCHEMA], None, None))
            self.assertEqual(self.run_listing(), (2, P.SCHEMA + "\n"))
            self.assertEqual(read, [], "no vault and no file of one is read")
            self.edit("exograph.toml", "schema       = 1", "schema       = 2")
            self.assertEqual(self.run_listing()[0], 0)
            self.assertNotEqual(read, [], "the control: with schema 2 the vault is read")
        finally:
            P.notes_of, P.read_file = real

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
        # A name the server would write quoted, read back as something else (` #1` is a
        # comment in a record), or that is hard to see, is not previewed.
        for client in ("share-preview #1", "odd: harness", "share-preview\u200d 1",
                       "caf\u00e9 1", "-x", "x" * 201, "\U000e0044"):
            shown = preview(FIXTURE, dataclasses.replace(DRAFT, client=client))
            self.assertEqual((shown.ok, shown.request, shown.author), (False, None, None), client)
            self.assertIn("client's name", shown.blocks[0])
        self.assertTrue(preview(FIXTURE, dataclasses.replace(DRAFT, client="Tool_2/v1.0-rc " + "x" * 185)).ok)

    def test_a_record_is_matched_as_the_server_writes_it(self):
        # A value YAML would read as a word or a number is written in quotes.
        for value, written in (("fe6f4814", "fe6f4814"), ("share-preview 1", "share-preview 1"),
                               ("null", '"null"'), ("True", '"True"'), ("off", '"off"'),
                               ("12345678", '"12345678"'), ("123e4567", '"123e4567"'),
                               ("1.5", '"1.5"'), ("5.", '"5."'), ("inf", '"inf"'),
                               ("NaN", '"NaN"'), ("1e", "1e"), ("0x10", "0x10"),
                               ("1_0", "1_0"), ("v1.5", "v1.5")):
            self.assertEqual(P.scalar(value), written)
        with tempfile.TemporaryDirectory(prefix="exograph-sharing-") as directory:
            root = Path(directory) / "root"
            shutil.copytree(FIXTURE, root)
            draft = dataclasses.replace(DRAFT, client="null")
            author = preview(root, draft).author
            record = root / "vaults" / TEAM / ".exograph/authors" / (author["id"] + ".md")
            head = P.record_of(author)
            self.assertIn('harness: "null"\n', head)
            record.write_text(head + "created: 2026-12-01\n---\n")
            self.assertTrue(preview(root, draft).ok)
            record.write_text(head.replace('"null"', "null") + "created: 2026-12-01\n---\n")
            self.assertFalse(preview(root, draft).ok)
        unnamed = preview(FIXTURE, dataclasses.replace(DRAFT, client=None))
        self.assertIn("a client that reports no name", P.render(unnamed))
        self.assertNotIn("harness", unnamed.author)

    def test_where_is_one_plain_line(self):
        for where in ("", "  ", "in (private)", "in [[Runbook]]", "x" * 501, "a\nb",
                      "stand-up #inferred", "stand-up @effective:2026", "src:notes",
                      "code://example.test/a/b@" + "0" * 40):
            shown = preview(FIXTURE, dataclasses.replace(DRAFT, where=where))
            self.assertEqual((shown.ok, shown.request), (False, None), repr(where))

    def test_the_category_is_one_the_sharers_word_is_evidence_for(self):
        # The unsourced marker is "only for a rule or decision the owner states directly"
        # (tools-v2.json). The server writes it under any category; the prototype does not.
        for category in ("decision", "rule"):
            self.assertTrue(with_text("Exports", category=category).ok, category)
        pointer = f"Exports [[projects/peregrine#^{TEAM_LINE}]]"
        for category in ("status", "fact", "concern", "endorsed", "contradiction", "Bad",
                         "two words", "x", "-a", "Decision", "decision "):
            for words in ("Exports", pointer):
                shown = with_text(words, category=category)
                self.assertEqual((shown.ok, shown.request), (False, None), category)
                self.assertIn("shares a decision, a rule", shown.blocks[0])
        shown = with_text(f"Exports [[runbook#^{TEAM_RULE}]]", category="superseded")
        self.assertEqual(shown.request["observations"][0]["category"], "supersedes")
        self.assertTrue(shown.line.startswith("- [supersedes] Exports [[runbook#^"))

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
        for word in [*run.WORDS, "2026-12-01", "2026-12-02", "@m4"]:
            self.assertIn(word.encode(), private)
        self.assertEqual(run.PRIVATE[14:18], [BLUE, GREEN, RUNBOOK, CONCERN])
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
             "--client", "share-preview 1", "--category", "decision", "--date", "2026-11-30"]
    BLUE_SHARE = ["--line", BLUE, "--text", run.BLUE_WORDS, *SHARE]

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
        status, out = self.run_main(*self.ARGS, *self.BLUE_SHARE)
        self.assertEqual(status, 0)
        self.assertIn(LINE, out)
        self.assertIn("The words to share are " + EXCERPT, out)
        for blocked in (["--text", GREEN_WORDS], []):
            # A link to a private note, and no words at all.
            status, out = self.run_main(*self.ARGS, "--line", GREEN, *blocked, *self.SHARE)
            self.assertEqual(status, 2)
            self.assertIn("BLOCKED", out)
            self.assertNotIn("note_append", out)

    def test_json_holds_the_request(self):
        status, out = self.run_main(*self.ARGS, *self.BLUE_SHARE, "--json")
        shown = json.loads(out)
        self.assertEqual((status, shown["ok"], shown["line"]), (0, True, LINE))
        self.assertEqual(shown["request"], preview(FIXTURE, DRAFT).request)
        # The whole preview: what the text says is in the JSON too.
        text = P.render(preview(FIXTURE, DRAFT))
        for key in ("assumptions", "cannot_be_recalled", "afterwards", "stays_private"):
            self.assertGreater(len(shown[key]), 1)
            for said in shown[key]:
                self.assertIn(said, text)
        self.assertEqual((shown["words"], shown["line_escaped"], shown["warnings"]),
                         (EXCERPT, None, []))
        # Characters outside ASCII are spelled out there as well.
        status, out = self.run_main(*self.ARGS, "--line", BLUE, "--text",
                                    "Exports go to the caf\u00e9 queue", *self.SHARE, "--json")
        shown = json.loads(out)
        self.assertEqual(status, 0)
        self.assertIn("caf\\xe9 queue #stated", shown["line_escaped"])
        self.assertEqual(shown["words"], OWN)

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
