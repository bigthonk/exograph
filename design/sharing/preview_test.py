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
        self.assertEqual(shown.destination, {"vault": TEAM, "note": NOTE, "exists": True,
                                             "title": "Peregrine"})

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
        self.assertEqual(changed.selected["title"], "Something else")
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
                     f"[[Peregrine#^{BLUE}]]", "[[#^" + BLUE + "]]", "[[ ]]"):
            shown = with_text("See " + link)
            self.assertEqual((shown.ok, shown.request), (False, None), link)
            self.assertEqual(shown.links, [{"link": link, "opens": None}])

    def test_a_link_the_team_can_open_is_shown_with_what_it_opens(self):
        shown = preview(FIXTURE, dataclasses.replace(DRAFT, line=RUNBOOK))
        self.assertEqual(shown.blocks, [])
        self.assertEqual(shown.links, [{"link": "[[Runbook]]", "opens": "runbook.md"}])
        self.assertIn("[[Runbook]] opens team/platform · runbook.md", P.render(shown))
        team_line = P.observations(TEAM_NOTE.read_text())[0][1]
        for link, opens in ((f"[[Peregrine#^{P.line_id(team_line)}]]", NOTE),
                            ("[[projects/peregrine]]", NOTE), ("[[runbook.md]]", "runbook.md"),
                            ("[[runbook|the steps]]", "runbook.md"),
                            ("[[Runbook#Observations]]", "runbook.md")):
            shown = with_text("See " + link)
            self.assertEqual((shown.blocks, shown.links), ([], [{"link": link, "opens": opens}]))

    def test_a_private_note_of_the_same_title_is_not_what_the_team_opens(self):
        # Alice's own Peregrine note and the team's share a title. The link opens the
        # team's, and a pointer to a line only her note holds opens nothing.
        self.assertEqual(with_text("See [[Peregrine]]").links,
                         [{"link": "[[Peregrine]]", "opens": NOTE}])
        self.assertFalse(with_text(f"See [[Peregrine#^{GREEN}]]").ok)


class CancelledCopy(Root):
    def test_a_preview_changes_no_file(self):
        before = run.files(FIXTURE)
        for draft in (DRAFT, dataclasses.replace(DRAFT, line=GREEN),
                      dataclasses.replace(DRAFT, to_note="new.md", title="New")):
            preview(FIXTURE, draft)
        self.assertEqual(run.files(FIXTURE), before)
        self.assertEqual(sorted(p.name for p in FIXTURE.iterdir()), ["exograph.toml", "vaults"])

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
            "people": ["alice", "bob", "cara"], "agents": ["release-bot"],
            "acting": {"alice-assistant": ["alice"],
                       "release-bot": ["alice", "bob", "cara"]}})

    def test_a_reader_who_left_is_no_longer_listed(self):
        self.edit("exograph.toml", '[people.bob]\nteams = ["platform"]\n', "[people.bob]\n")
        self.assertEqual(preview(self.root, DRAFT).readers, {
            "people": ["alice", "cara"], "agents": ["release-bot"],
            "acting": {"alice-assistant": ["alice"], "release-bot": ["alice", "cara"]}})

    def test_a_sharer_who_left_shares_nothing(self):
        self.edit("exograph.toml", '[people.alice]\nteams = ["platform"]\n\n', "")
        shown = preview(self.root, DRAFT)
        self.assertEqual((shown.ok, shown.selected, shown.request), (False, None, None))

    def test_the_organisation_vault_is_read_by_everyone(self):
        shown = preview(FIXTURE, dataclasses.replace(DRAFT, to_vault="org", to_note="new.md",
                                                     title="Queues"))
        self.assertEqual(shown.blocks, [])
        self.assertEqual((shown.readers["people"], shown.readers["agents"]),
                         (["alice", "bob", "cara", "ivy"], ["alice-assistant", "release-bot"]))

    def test_the_preview_says_what_cannot_be_recalled_and_what_happens_after(self):
        text = P.render(preview(FIXTURE, DRAFT))
        for said in ("Nothing has been written", "Cannot be recalled once written",
                     "does not reach the team line", "leaves the team", "If you leave"):
            self.assertIn(said, text)


class Destination(Root):
    def test_a_new_note_needs_its_title(self):
        new = dataclasses.replace(DRAFT, to_note="decisions/queues.md")
        self.assertIn("--title", preview(FIXTURE, new).blocks[0])
        shown = preview(FIXTURE, dataclasses.replace(new, title=" Queue decisions "))
        self.assertEqual(shown.blocks, [])
        self.assertEqual(shown.line, LINE)
        self.assertEqual({k: v for k, v in shown.request.items() if k != "observations"},
                         {"vault": TEAM, "note": "decisions/queues.md",
                          "title": "Queue decisions"})

    def test_an_existing_note_takes_no_title(self):
        shown = preview(FIXTURE, dataclasses.replace(DRAFT, title="Peregrine"))
        self.assertEqual((shown.ok, shown.request), (False, None))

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
                     "-x.md", "a//x.md", "x.txt", ".md", "a\\x.md"):
            shown = preview(FIXTURE, dataclasses.replace(DRAFT, to_note=note, title="X"))
            self.assertEqual((shown.ok, shown.request), (False, None), note)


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
        shown = preview(self.root, draft)
        self.assertEqual((shown.ok, shown.request, shown.links), (False, None, []))
        self.assertIn("--text", shown.blocks[0])
        shown = preview(self.root, dataclasses.replace(draft, text="Exports stop on Fridays"))
        self.assertEqual(shown.line, "- [rule] Exports stop on Fridays #stated "
                         "(by:alice@fe6f4814 2026-12-10) (unsourced - owner fiat, "
                         "platform planning 2026-12-09) (2026-12-10)")
        self.assertNotIn("date", shown.request["observations"][0])

    def test_the_validity_dates_of_the_line_are_carried(self):
        tail = "#stated (by:alice@c9cfa30e 2026-12-02) (unsourced - owner fiat, x) (2026-07-27)"
        for token, fields in (
                ("@effective[2026-06-10,2026-07-27)",
                 {"effective_from": "2026-06-10", "effective_to": "2026-07-27"}),
                ("@effective:2026-06", {"effective_from": "2026-06"}),
                ("@effective[2026,)", {"effective_from": "2026"})):
            with self.subTest(token):
                shown = preview(self.root, self.add_line(
                    f"- [status] {token} Exports ran on the old queue {tail}"))
                said = shown.request["observations"][0]
                self.assertEqual({k: v for k, v in said.items() if k.startswith("eff")}, fields)
                written = token if "," in token and not token.endswith(",)") else (
                    "@effective:" + fields["effective_from"])
                self.assertEqual(shown.line, f"- [status] {written} Exports ran on the old "
                                 "queue #stated (by:alice@fe6f4814 2026-12-10) (unsourced - "
                                 "owner fiat, platform planning 2026-12-09) (2026-07-27)")

    def test_an_impossible_date_on_the_line_blocks_it(self):
        shown = preview(self.root, self.add_line(
            "- [decision] Exports stop #stated (by:alice 2026-12-02) (unsourced - owner "
            "fiat, x) (2026-02-30)"))
        self.assertEqual((shown.ok, shown.request), (False, None))


class Words(unittest.TestCase):
    def test_words_the_server_would_refuse_or_rewrite_are_blocked(self):
        for text in ("Exports #stated here", "Exports (by:me 2026-01-01)", "see src:[[A]]",
                     "Exports @effective:2026", "Exports (unsourced - owner fiat, x)",
                     "Exports stopped (2026-12-01)", "two\nlines", "tab\there",
                     "reversed \u202e text", "zero\u200bwidth", "", "   ", "x" * 2001):
            shown = with_text(text)
            self.assertEqual((shown.ok, shown.request), (False, None), repr(text))

    def test_words_are_trimmed_and_otherwise_sent_as_typed(self):
        shown = with_text("  Exports use the blue queue; see code://example.test/a/b@" + "0" * 40)
        self.assertEqual(shown.request["observations"][0]["text"],
                         "Exports use the blue queue; see code://example.test/a/b@" + "0" * 40)

    def test_where_is_one_plain_line(self):
        for where in ("", "  ", "in (private)", "in [[Runbook]]", "x" * 501, "a\nb",
                      "stand-up #inferred", "stand-up @effective:2026", "src:notes",
                      "code://example.test/a/b@" + "0" * 40):
            shown = preview(FIXTURE, dataclasses.replace(DRAFT, where=where))
            self.assertEqual((shown.ok, shown.request), (False, None), repr(where))

    def test_the_category_is_one_the_server_writes(self):
        for category in ("Bad", "two words", "x", "-a"):
            self.assertFalse(with_text("Exports", category=category).ok, category)
        shown = with_text("Exports", category="superseded")
        self.assertEqual(shown.request["observations"][0]["category"], "supersedes")
        self.assertTrue(shown.line.startswith("- [supersedes] Exports #stated"))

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
        ids = [P.line_id(line) for _, line in P.observations(PRIVATE_NOTE.read_text())]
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
        self.assertGreater(len(quoted), 8)
        for line in quoted:
            if line:
                self.assertIn(line, shown)

    def test_the_commands_of_the_readme_name_real_lines(self):
        text = self.FILES[1].read_text()
        for word in (BLUE, GREEN, NOTE, TEAM, "preview_test.py", "run.py", "--where"):
            self.assertIn(word, text)


if __name__ == "__main__":
    unittest.main()
