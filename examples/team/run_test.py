#!/usr/bin/env python3
"""Checks the example: that it passes, and that it fails when something is wrong.

    python3 examples/team/run_test.py        # needs target/release/exograph

`Broken` changes one thing after another and expects the run to name each. `Works` runs what
README.md says: its output, its edits to a root that `exograph init` made, a server
that is still running, and the other ways to leave. EXOGRAPH_BINARY names another binary.
"""
import os
import re
import subprocess
import tempfile
import unittest
from unittest import mock

import run as example
from run import ALICE, ALICES, ALICE_READS, BOB, BOB_READS, BOT, BOT_FOR_ALICE, BOT_READS, LINES, SCRATCH, Session

BINARY = example.find_binary(os.environ.get("EXOGRAPH_BINARY"))
with open(os.path.join(example.HERE, "README.md")) as f:
    README = f.read()


class Root(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name

    def play(self, say=lambda _: None):
        return example.run(BINARY, self.root, say)


class Broken(Root):
    def problems(self, at_departure=None, **line):
        """What the run finds when a line is written another way, or when more happens as
        Alice leaves."""
        real = example.configure

        def configure(root, name):
            real(root, name)
            if at_departure and name.startswith("3"):
                at_departure()
        lines = {name: tuple(line.get(name.replace(" ", "_"), was)) for name, was in LINES.items()}
        with mock.patch.object(example, "configure", configure), mock.patch.object(example, "LINES", lines):
            return "\n".join(self.play())

    def edit(self, path, old, new):
        path = os.path.join(self.root, path)
        with open(path) as f:
            text = f.read()
        self.assertIn(old, text)
        with open(path, "w") as f:
            f.write(text.replace(old, new))

    def given(self, name, vault):
        """The same line, with another vault in the call."""
        was = LINES[name]
        return was[:2] + (vault,) + was[3:]

    def test_a_decision_nobody_shared(self):
        found = self.problems(the_decision=self.given("the decision", None))
        self.assertIn("the decision: the vault: got 'person/alice', expected 'team/platform'", found)

    def test_a_private_note_shared(self):
        found = self.problems(the_bot_for_bob=self.given("the bot for bob", "team/platform"))
        self.assertIn("the bot for bob: the vault: got 'team/platform', expected 'person/bob'", found)
        self.assertRegex(found, r"(?m)^person:alice: what a detailed search gives: got .*notes/reminder.md in team/platform")

    def test_a_person_who_did_not_leave(self):
        found = self.problems(lambda: example.shutil.copyfile(
            os.path.join(example.HERE, "config", "2-team.toml"), os.path.join(self.root, "exograph.toml")))
        for chain in (ALICE, ALICES, SCRATCH, BOT_FOR_ALICE):
            self.assertIn("%s: must not start" % chain, found)

    def test_an_author_record_changed_by_the_departure(self):
        record = "vaults/team/platform/.exograph/authors/%s.md" % example.author(ALICES)["id"]
        found = self.problems(lambda: self.edit(record, "=person:alice", "=person:bob"))
        self.assertIn("the decision after she left: got", found)
        self.assertIn("files changed by her leaving: got ['team/platform/.exograph/authors/", found)

    def test_a_line_changed_by_the_departure(self):
        found = self.problems(lambda: self.edit("vaults/person/alice/notes/plans.md", "Ask Bob", "Ask Eve"))
        self.assertIn("files changed by her leaving: got ['person/alice/notes/plans.md']", found)

    def test_a_record_that_was_never_kept(self):
        real, record = example.on_disk, "team/platform/.exograph/authors/%s.md" % example.author(ALICES)["id"]
        with mock.patch.object(example, "on_disk", lambda root: {p: t for p, t in real(root).items() if p != record}):
            self.assertIn("her author record on disk: got ''", self.problems())

    def leaky(self, leak):
        """What the run finds when `leak` may change what the server answers about Alice's
        private note, once it is there: the call, whether it went well, and the answer."""
        real, plans = Session.call, os.path.join(self.root, "vaults/person/alice/notes/plans.md")

        def call(session, tool, **args):
            ok, body = real(session, tool, **args)
            return leak(tool, args, ok, body) if os.path.exists(plans) else (ok, body)
        with mock.patch.object(Session, "call", call):
            return self.problems()

    def test_a_server_that_admits_a_vault(self):
        def leak(tool, args, ok, body):
            hers = not ok and args.get("vault") == "person/alice"
            if tool == "search":
                body = dict(body, vaults=body["vaults"] + ["agent/alice-assistant"])
            elif hers and tool == "read":
                ok, body = True, {"text": "", "loc": {"checksum": "", "vault": "person/alice"}, "vaults": ["person/alice"]}
            elif hers:      # a refused write, made all the same, and one that says too much
                with open(os.path.join(self.root, "vaults/person/alice/notes/refused.md"), "w") as f:
                    f.write("Deploys")
                body = {"error": dict(body["error"], message="person/alice exists")}
            return ok, body
        found = self.leaky(leak)
        self.assertRegex(found, "(?m)^person:bob: the vaults a detailed search names: got .*agent/alice-assistant")
        self.assertRegex(found, "(?m)^person:bob: what a detailed read gives: got .*notes/plans.md in person/alice")
        self.assertIn("person:bob: the refusal for person/alice and for a vault that is not there", found)
        self.assertIn("person:bob: files changed by the write to person/alice: got ['person/alice/notes/refused.md']", found)

    def test_a_detailed_read_that_quotes_a_private_line(self):
        real = example.line

        def line(session, *name):
            call = Session.call

            def quoting(s, tool, **args):
                ok, body = call(s, tool, **args)
                return ok, dict(body, text=body["text"] + LINES["alice's own"][5]) if ok else body
            with mock.patch.object(Session, "call", quoting):
                return real(session, *name)
        with mock.patch.object(example, "line", line):
            self.assertIn("the decision is not in the team's note, or not as it should be", self.problems())

    def test_a_server_that_leaks_only_when_concise(self):
        hers = LINES["alice's own"][5]

        def leak(tool, args, ok, body):
            if args.get("verbosity") != "concise":
                return ok, body
            if tool == "search":
                more = {"loc": {"vault": "person/alice", "note": "notes/plans.md", "line_id": "0" * 12}}
                hits = [dict(hit, text=[hers]) for hit in body["hits"][:1]] + body["hits"][1:] + [more]
                return ok, dict(body, hits=hits, vaults=[v for v in body["vaults"] if v != "org"])
            if tool == "read" and args["vault"] == "person/alice" and not ok:
                return True, {"text": hers, "loc": {"vault": "person/alice"}, "vaults": ["person/alice"]}
            return ok, body
        found = self.leaky(leak)
        self.assertRegex(found, "(?m)^agent:release-bot: what a concise search gives: got .*alice's own, at ")
        self.assertRegex(found, "(?m)^agent:release-bot: what a concise search gives: got .*notes/plans.md in person/alice")
        self.assertRegex(found, "(?m)^agent:release-bot: the vaults a concise search names: got ")
        self.assertRegex(found, "(?m)^agent:release-bot: what a concise read gives: got alice's own")
        self.assertNotRegex(found, "(?m)^agent:release-bot: .* a detailed (search|read)")

    def test_a_search_that_leaks_only_when_detailed(self):
        def leak(tool, args, ok, body):
            if tool == "search" and args["verbosity"] == "detailed":
                more = {"loc": {"vault": "person/alice", "note": "notes/plans.md", "line_id": "0" * 12}, "text": ["?"]}
                hits = [dict(hit, extra=LINES["alice's own"][5]) for hit in body["hits"]]
                return ok, dict(body, hits=hits + [more])
            return ok, body
        found = self.leaky(leak)
        self.assertRegex(found, "(?m)^agent:release-bot: what a detailed search gives: got .*alice's own, at ")
        self.assertRegex(found, "(?m)^agent:release-bot: what a detailed search gives: got .*, notes/plans.md in person/alice")
        self.assertNotRegex(found, "(?m)^agent:release-bot: .* a (concise search|concise read|detailed read)")

    def left_out(self, form):
        """The concise search leaves the decision out, and the search of one form quotes it in
        another field of every hit of the same note."""
        text, ids = LINES["the decision"][5], set()

        def leak(tool, args, ok, body):
            if tool != "search":
                return ok, body
            ids.update(hit["loc"]["line_id"] for hit in body["hits"] if text in hit.get("text", [""])[0])
            hits = body["hits"]
            if args["verbosity"] == "concise":
                hits = [hit for hit in hits if hit["loc"].get("line_id") not in ids]
            if args["verbosity"] == form:
                hits = [dict(hit, extra=text) if hit["loc"]["note"] == "decisions/deploys.md" else hit for hit in hits]
            return ok, dict(body, hits=hits)
        found = self.leaky(leak)
        self.assertRegex(found, "(?m)^agent:release-bot: what a concise search gives: got bob's addition, the bot's own, ")
        self.assertNotRegex(found, "(?m)^agent:release-bot: .* a (detailed search|concise read|detailed read)")

    def test_a_line_left_out_and_quoted_by_the_detailed_search(self):
        self.left_out("detailed")

    def test_a_line_left_out_and_quoted_by_the_concise_search(self):
        self.left_out("concise")

    def test_a_read_that_only_quotes_the_line(self):
        text = LINES["the decision"][5]

        def leak(tool, args, ok, body):
            if tool == "read" and ok and args["note"] == "decisions/deploys.md" and args.get("verbosity") == "concise":
                body = dict(body, text=body["text"].replace(text, "?"), extra=text)
            return ok, body
        found = self.leaky(leak)
        self.assertRegex(found, "(?m)^agent:release-bot: what a concise read gives: got bob's addition, the bot's own, ")

    def test_an_error_that_quotes_the_callers_own_line(self):
        def leak(tool, args, ok, body):
            if tool == "read" and args["note"] == "notes/reminder.md":
                return False, {"error": {"code": "not_found", "message": LINES["the bot for bob"][5]}}
            return ok, body
        self.assertRegex(self.leaky(leak), "(?m)^person:bob: what a detailed read gives: got .*notes/reminder.md in person/bob [(]Remind Bob")

    def test_a_server_that_quotes_a_private_line(self):
        hers = LINES["alice's own"][5]

        def leak(tool, args, ok, body):
            if tool == "search" and body["hits"]:
                body = dict(body, hits=[dict(body["hits"][0], text=[hers])] + body["hits"][1:])
            elif tool == "read" and ok and args["vault"] == "person/bob":
                body = dict(body, text=body["text"] + hers)
            elif tool == "read" and not ok and args["vault"] == "person/alice":
                body = {"error": dict(body["error"], message="not yours: " + hers)}
            return ok, body
        found = self.leaky(leak)
        self.assertRegex(found, "(?m)^agent:release-bot: what a detailed search gives: got .*alice's own, at ")
        self.assertRegex(found, "(?m)^person:bob: what a detailed read gives: got .*alice's own, at notes/plans.md in person/bob")
        self.assertRegex(found, r"(?m)^person:bob: what a detailed read gives: got .*in person/alice \(not yours: ")


class Works(Root):
    def config(self, change=lambda text: text):
        with open(os.path.join(example.HERE, "config", "2-team.toml")) as f:
            text = f.read()
        changed = change(text)
        with open(os.path.join(self.root, "exograph.toml"), "w") as f:
            f.write(changed)
        return changed != text

    def sees(self, chain):
        """What a caller sees once the example has run. Bob's replacement is where the decision is."""
        with Session(BINARY, self.root, chain) as s:
            forms = [lines for found, _, read in example.seen(s).values() for lines in (found, read)]
        lines = forms[0]
        self.assertEqual(forms, [lines] * 4)
        self.assertEqual("the decision" in lines, "bob's replacement" in lines)
        return lines - {"bob's replacement"}

    def test_the_run_and_the_output_in_the_readme(self):
        said = []
        self.assertEqual(self.play(said.append), [])
        self.assertIn("```text\n%s\n\nPASS\n```" % "\n".join(said), README)

    def test_the_other_ways_to_leave(self):
        self.assertEqual(self.play(), [])
        team = {"the decision", "bob's addition"}

        with self.subTest("the same name again gets the old notes back"):
            self.config()
            self.assertEqual(self.sees(ALICE), ALICE_READS)

        with self.subTest("leaving the team only"):
            self.assertTrue(self.config(lambda t: t.replace('[people.alice]\nteams = ["platform"]', "[people.alice]")))
            for chain in (ALICE, ALICES):
                self.assertEqual(self.sees(chain), {"alice's own", "assistant's own"})
            self.assertIn("person:alice is not in team platform", example.refusal(BINARY, self.root, BOT_FOR_ALICE))

        gone = '[people.alice]\nteams = ["platform"]\n\n'
        with self.subTest("an agent that is in a team passes to it"):
            self.assertTrue(self.config(lambda t: t.replace(gone, "").replace(
                'owner = "person:alice"', 'owner = "person:alice"\nteams = ["platform"]')))
            self.assertEqual(self.sees(SCRATCH), team | {"assistant's own"})
            self.assertEqual(self.sees(BOB), BOB_READS | {"assistant's own"})

        with self.subTest("an agent given a new owner"):
            self.assertTrue(self.config(lambda t: t.replace(gone, "").replace("person:alice", "person:bob")))
            self.assertEqual(self.sees(BOB), BOB_READS | {"assistant's own"})
            self.assertEqual(self.sees(example.WRONG), BOB_READS | {"assistant's own"})

        with self.subTest("a team agent kept out of private notes"):
            self.assertTrue(self.config(lambda t: t + 'ceiling = ["org", "team"]\n'))
            self.assertEqual(self.sees(BOT_FOR_ALICE), team)
            self.assertEqual(self.sees(BOT), BOT_READS)
            files = example.on_disk(self.root)
            with Session(BINARY, self.root, BOT_FOR_ALICE) as s:
                ok, body = example.write(s, BOT_FOR_ALICE, None, "notes/new.md", "Written for her")
                self.assertEqual((ok, body["error"]["code"]), (False, "refused"))
                self.assertEqual(example.changed(files, example.on_disk(self.root)), [])
                self.assertTrue(example.write(s, BOT_FOR_ALICE, "team/platform", "notes/new.md", "Written for all")[0])
                self.assertIn("Written for all", s.must("read", vault="team/platform", note="notes/new.md")["text"])

    def test_a_running_server_keeps_what_it_started_with(self):
        self.config()
        with Session(BINARY, self.root, ALICES) as s:
            example.configure(self.root, "3-alice-left.toml")
            for vault, lands, note in ((None, "person/alice", "notes/late.md"), ("team/platform",) * 2 + ("notes/later.md",)):
                self.assertTrue(example.write(s, ALICES, vault, note, "Written late")[0])
                self.assertIn("Written late", s.must("read", vault=lands, note=note)["text"])
        self.assertIn(example.NO_ALICE, example.refusal(BINARY, self.root, ALICES))
        with Session(BINARY, self.root, BOB) as s:
            self.assertIn("Written late", s.must("read", vault="team/platform", note="notes/later.md")["text"])

    def test_the_edits_on_a_root_that_init_made(self):
        root = os.path.join(self.root, "mine")
        subprocess.run([BINARY, "init", "--root", root, "--name", "alice", "--no-clients"],
                       check=True, capture_output=True)
        mine, theirs = re.findall(r"```toml\n(.*?)```", README, re.S)
        path = os.path.join(root, "exograph.toml")
        with open(path) as f:
            text = f.read()
        self.assertIn("[people.alice]\n", text)
        with open(path, "w") as f:
            f.write(text.replace("[people.alice]\n", mine) + "\n" + theirs)
        chain = "person:alice > agent:claude-code"
        with Session(BINARY, root, chain) as s:
            for vault, note in ((None, "notes/mine.md"), ("team/platform", "decisions/ours.md")):
                self.assertTrue(example.write(s, chain, vault, note, "Deploys")[0])
        with Session(BINARY, root, BOB) as s:
            self.assertTrue(s.call("read", vault="team/platform", note="decisions/ours.md")[0])
            self.assertEqual(s.call("read", vault="person/alice", note="notes/mine.md")[1]["error"]["code"], "not_found")


if __name__ == "__main__":
    unittest.main()
