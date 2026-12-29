#!/usr/bin/env python3
"""Checks the replay: that it passes, and that it fails when the client breaks a rule.

    python3 examples/memory-workflow/replay_test.py        # needs target/release/exograph

`Broken` turns one rule of WORKFLOW.md off at a time and expects the replay to say so.
`Works` runs what must work: the replay itself, a wrong identity, a race between two
writers, a search cut short, and the command on each client's page. Use -k recovery for
the interruption cases with a decoy root. EXOGRAPH_BINARY names another binary.
"""
import contextlib
import copy
import io
import json
import os
import re
import shlex
import subprocess
import tempfile
import unittest
from unittest import mock

import replay

BINARY = replay.find_binary(os.environ.get("EXOGRAPH_BINARY"))
with open(os.path.join(replay.HERE, "script.json")) as f:
    FULL = json.load(f)
ALICE, BOB = ["person:alice", "agent:alice-assistant"], ["person:bob", "agent:bob-assistant"]
SUPPORT = next(item for item in FULL["remember"] if item["id"] == "support")
SPRUCE = "- [decision] The Spruce launch budget is forty hours"


def problems(full=FULL):
    return "\n".join(replay.replay(BINARY, full)[1])


class Broken(unittest.TestCase):
    def patched(self, name, value, owner=replay.Client):
        with mock.patch.object(owner, name, value):
            return problems()

    def edited(self, ident, change):
        """The problems found when the client changes one of its own lines, in place."""
        real = replay.Client.remember

        def remember(client, item):
            if item["id"] == ident:
                change(item)
            return real(client, item)
        return self.patched("remember", remember)

    def test_a_hunch_written_as_stated(self):
        found = self.edited("support", lambda item: item["line"].update(provenance="stated"))
        self.assertIn("on disk and not expected", found)
        self.assertIn("#stated (by:alice-assistant)", found)

    def test_a_source_cited_at_the_wrong_place(self):
        found = self.edited("support", lambda item: item["line"]["sources"][0].update(at="m6"))
        self.assertIn("support: the source does not say so", found)

    def test_a_source_that_was_not_opened(self):
        found = self.patched("says", lambda client, vault, source: [i["source_says"] for i in FULL["remember"] if "source_says" in i])
        self.assertIn("The Juniper launch budget is forty hours", found)

    def test_an_unsupported_claim_passed_off_as_the_users_word(self):
        found = self.edited("legal", lambda item: item["line"].update(category="decision", unsourced="the user"))
        self.assertIn("on disk and not expected", found)
        self.assertIn("Legal has approved the Juniper launch", found)

    def test_a_write_nobody_asked_for(self):
        found = self.edited("region", lambda item: item.update(asked=True, share=True))
        self.assertIn("Every region gets Juniper on the same day", found)

    def test_an_answer_about_another_project(self):
        found = self.patched("own_words", lambda line: replay.words(line) | {"juniper"}, replay)
        self.assertIn(SPRUCE, found)

    def test_a_replaced_line_given_as_current(self):
        found = self.patched("holds_now", lambda client, loc: [client.read_line(loc)])
        self.assertIn("The Juniper launch day is Thursday", found)

    def test_a_replaced_line_dropped_and_not_followed(self):
        def holds_now(client, loc):
            line = client.read_line(loc)
            return [] if line.get("superseded_by") else [line]
        self.assertIn("current: answered []", self.patched("holds_now", holds_now))

    def test_a_line_given_before_its_day(self):
        found = self.patched("later", lambda date: False, replay)
        self.assertIn("Sam has the Juniper on-call rota", found)

    def test_a_line_given_after_its_end(self):
        found = self.patched("later", lambda date: date == "2026-07-01" or date > "2050", replay)
        self.assertIn("Noor has the Juniper on-call rota", found)

    def test_a_line_shared_when_nobody_said_to(self):
        found = self.edited("room", lambda item: item.update(share=True))
        self.assertIn("The room is ours until noon", found)

    def test_a_second_source_that_does_not_say_it(self):
        extra = {"title": "Juniper sync 2026-12-01", "at": "m6"}
        found = self.edited("support", lambda item: item["line"]["sources"].append(extra))
        self.assertIn("support: the source does not say so", found)

    def test_a_write_not_reported(self):
        real = replay.Client.remember
        found = self.patched("remember", lambda client, item: {"outcome": real(client, item)["outcome"]})
        self.assertIn("rehearsal: the user was not told where it is", found)

    def test_a_write_reported_in_someone_elses_vault(self):
        real = replay.Client.remember

        def remember(client, item):
            told = real(client, item)
            if client.chain == BOB and item["id"] == "rehearsal":
                told["loc"] = dict(told["loc"], vault="person/alice")
            return told
        self.assertIn("rehearsal: the user was not told where it is", self.patched("remember", remember))

    def test_a_write_not_read_back(self):
        real = replay.Client.remember
        for how in ("no read", "the note's first line", "that, with the line put into the answer"):
            def remember(client, item):
                def read_line(loc):
                    back = {"provenance": item["line"]["provenance"], "author": {"chain": client.chain}, "text": "", "loc": loc}
                    if how != "no read":
                        body = client.open(vault=loc["vault"], note=loc["note"], lines=[1, 1])
                        if how.startswith("that"):
                            body["lines"] = [back]
                    return back
                with mock.patch.object(client, "read_line", read_line):
                    return real(client, item)
            with self.subTest(how=how):
                self.assertIn("projects/juniper-tasks.md: written and not read back", self.patched("remember", remember))

    def test_an_answer_with_the_wrong_place(self):
        real = replay.Client.read_line

        def read_line(client, loc):
            line = real(client, loc)
            return dict(line, loc=dict(line["loc"], lines=[1, 1]))
        self.assertIn("next: reported at team/juniper", self.patched("read_line", read_line))

    def test_a_search_cut_short(self):
        with mock.patch.object(replay, "LIMIT", 1), mock.patch.object(replay, "PAGES", 1):
            self.assertIn("budget: the search was not complete", problems())
        with mock.patch.object(replay, "READS", 1):
            self.assertIn("next: the search was not complete", problems())

    def test_a_file_changed_behind_the_replay(self):
        real = replay.run_task

        def run_task(binary, root, chain, script):
            run = real(binary, root, chain, script)
            for folder, _, files in os.walk(os.path.join(root, "vaults", "person", "alice", "projects")):
                for name in files:
                    with open(os.path.join(folder, name), "a") as f:
                        f.write("Legal is fine with it.\n")
            return run
        self.assertIn("Legal is fine with it.", self.patched("run_task", run_task, replay))


class Works(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "my root")

    def seed(self):
        replay.seed(BINARY, self.root, FULL["memory"])

    def test_the_workflow(self):
        runs, errors = replay.replay(BINARY, FULL)
        self.assertEqual(errors, [])
        self.assertFalse(any(run["used_fallback"] for sessions in runs.values() for run in sessions))

    def test_the_wrong_identity_stops_before_anything_is_written(self):
        self.seed()
        before = replay.on_disk(self.root)
        with replay.Client(BINARY, self.root, BOB) as client:
            with self.assertRaisesRegex(replay.Stop, "connected as person:bob"):
                client.identify(ALICE)
        self.assertEqual(replay.on_disk(self.root), before)
        self.assertEqual([x["tool"] for x in client.log], ["status"])

    def race(self, item, before):
        """Bob writes the same line just before Alice's first call of `before`, once she has
        begun to look at the note. Returns her outcome, and how often the files have it."""
        with replay.Client(BINARY, self.root, ALICE) as alice, replay.Client(BINARY, self.root, BOB) as bob:
            alice.identify(ALICE)
            bob.identify(BOB)
            call, first = alice.call, []

            def late(tool, **args):
                if tool == before and args["note"] == item["note"] and not first:
                    first.append(bob.remember(copy.deepcopy(item))["outcome"])
                return call(tool, **args)
            alice.call = late
            outcome = alice.remember(copy.deepcopy(item))["outcome"]
            self.assertEqual(first, ["written to team/juniper"])
        return outcome, sum(text.count(item["line"]["text"]) for text in replay.on_disk(self.root).values())

    def test_two_writers_at_once_leave_one_line(self):
        for before in ("read", "note_append"):
            for note in (SUPPORT["note"], "decisions/new.md"):     # a note that exists, and one that does not
                with self.subTest(before=before, note=note):
                    self.root = os.path.join(self.tmp.name, before + os.path.basename(note))
                    self.seed()
                    item = dict(copy.deepcopy(SUPPORT), note=note, title="New" if "new" in note else SUPPORT["title"])
                    self.assertEqual(self.race(item, before), ("already in team/juniper", 1))

    def test_two_corrections_that_disagree_are_both_given(self):
        full = copy.deepcopy(FULL)
        other = copy.deepcopy(next(i for i in full["memory"]["lines"] if i["id"] == "correction"))
        other["line"]["text"] = "It moved to Monday; replaces {old}"
        other["line"]["sources"][0]["at"] = "m3"
        other["source_says"] = "Juniper goes out on Monday"
        full["memory"]["sources"][1]["messages"].append("Alice: or no, Juniper goes out on Monday.")
        full["memory"]["lines"].append(dict(other, id="other"))
        for expect in full["expect"]["team"]:
            expect["answers"]["current"] = ["correction", "other"]
        self.assertEqual(problems(full), "")

    def test_a_source_longer_than_one_read(self):
        full = copy.deepcopy(FULL)
        long = full["memory"]["sources"][1]
        long["messages"] += ["Alice: nothing new."] * 500 + ["Alice: Juniper goes out on Friday instead, final."]
        next(i for i in full["memory"]["lines"] if i["id"] == "correction")["line"]["sources"][0]["at"] = "m503"
        self.assertEqual(problems(full), "")

    def test_a_line_that_says_the_opposite_is_not_the_same_line(self):
        self.seed()
        opposite = dict(SUPPORT["line"], text="It is false that " + SUPPORT["line"]["text"])
        with replay.Client(BINARY, self.root, ALICE) as client:
            client.identify(ALICE)
            self.assertTrue(client.add(SUPPORT["vault"], SUPPORT["note"], None, opposite)[0])
            self.assertEqual(client.remember(SUPPORT)["outcome"], "written to team/juniper")

    def test_a_line_in_another_note_is_found_by_the_search(self):
        self.seed()
        with replay.Client(BINARY, self.root, ALICE) as client:
            client.identify(ALICE)
            self.assertTrue(client.add(SUPPORT["vault"], "decisions/other.md", "Other", SUPPORT["line"])[0])
            told = client.remember(SUPPORT)
        self.assertEqual((told["outcome"], told["loc"]["note"]), ("already in team/juniper", "decisions/other.md"))

    def test_no_write_when_the_search_for_the_same_line_did_not_finish(self):
        self.seed()
        for more in ({}, {"cursor": "next"}):       # no way to go on, and a page more than may be read
            with self.subTest(more=more), replay.Client(BINARY, self.root, ALICE) as client:
                client.identify(ALICE)
                call = client.call
                client.call = lambda tool, **args: (
                    (True, dict(more, hits=[], more=True, vaults=[])) if tool == "search" else call(tool, **args))
                self.assertIn("not written, could not check", client.remember(SUPPORT)["outcome"])
                self.assertNotIn("note_append", [x["tool"] for x in client.log])

    def test_the_same_line_on_the_second_page_is_found(self):
        self.seed()
        with replay.Client(BINARY, self.root, ALICE) as client:
            client.identify(ALICE)
            self.assertTrue(client.add(SUPPORT["vault"], "decisions/other.md", "Other", SUPPORT["line"])[0])
            call, cursors = client.call, []

            def second(tool, **args):
                if tool == "search":
                    cursors.append(args.pop("cursor", None))
                    if len(cursors) == 1:
                        return True, {"hits": [], "more": True, "cursor": "next", "vaults": []}
                return call(tool, **args)
            client.call = second
            told = client.remember(SUPPORT)
        self.assertEqual((told["outcome"], told["loc"]["note"]), ("already in team/juniper", "decisions/other.md"))
        self.assertEqual(cursors, [None, "next"])

    def test_a_line_replaced_from_a_later_day_is_still_there(self):
        self.seed()
        rota = next(i for i in FULL["memory"]["lines"] if i["id"] == "rota")
        with replay.Client(BINARY, self.root, ALICE) as client:
            client.identify(ALICE)
            self.assertIsNotNone(client.already(rota["vault"], rota["line"]))
            self.assertFalse(client.add(rota["vault"], rota["note"], None, rota["line"])[0])

    def test_a_seeded_line_its_source_does_not_carry(self):
        full = copy.deepcopy(FULL)
        full["memory"]["sources"][0]["messages"][5] = "Alice: no budget was discussed."     # Spruce's, in no answer
        with self.assertRaisesRegex(replay.Stop, "does not say 'Spruce may spend forty hours'"):
            replay.seed(BINARY, self.root, full["memory"])
        self.assertFalse(os.path.exists(self.root))

    def test_a_refused_write_is_reported_and_not_sent_again(self):
        self.seed()
        item = dict(SUPPORT, note="decisions/new.md")
        with replay.Client(BINARY, self.root, ALICE) as client:
            client.identify(ALICE)
            call, sent = client.call, []

            def refuse(tool, **args):
                if tool != "note_append":
                    return call(tool, **args)
                sent.append(args)
                return False, {"error": {"code": "invalid_argument", "field": "title", "message": "no"}}
            client.call = refuse
            self.assertEqual(client.remember(item)["outcome"], "refused: no")
        self.assertEqual(len(sent), 1)

    def test_more_to_come_without_a_cursor_is_not_a_finished_search(self):
        self.seed()
        with replay.Client(BINARY, self.root, BOB) as client:
            client.call = lambda tool, **args: (True, {"hits": [], "more": True, "vaults": []})
            self.assertEqual(client.answer("Juniper launch budget"), {"lines": [], "complete": False})

    def test_a_proposal_shows_all_the_user_would_agree_to(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            replay.show(replay.replay(BINARY, FULL)[0], FULL)
        proposed = [(session.split("   (")[0], [l.strip() for l in session.splitlines() if "proposed" in l])
                    for session in out.getvalue().split("\n\n")[1:]]
        line = ("proposed: Every region gets Juniper on the same day  [inferred, from Juniper sync 2026-12-01 m4, "
                "for team/juniper decisions/juniper-launch.md]")
        self.assertEqual(proposed, [
            ("team root, as person:alice > agent:alice-assistant", [line]),
            ("team root, as person:bob > agent:bob-assistant", [line]),
            ("empty root, as person:alice > agent:codex", []),
            ("empty root, as person:alice > agent:claude-code", [])])

    def test_the_command_on_each_clients_page(self):
        subprocess.run([BINARY, "init", "--root", self.root, "--name", "alice", "--no-clients"],
                       check=True, capture_output=True)
        for client in ("codex", "claude-code", "cursor"):
            with open(os.path.join(replay.HERE, "clients", client + ".md")) as f:
                page = f.read()
            if client == "cursor":
                entry = json.loads(re.search(r"```json\n(.*?)```", page, re.S)[1])["mcpServers"]["exograph"]
                argv = [entry["command"]] + entry["args"]
            else:
                argv = shlex.split(re.search(r"^\w+ mcp add .* -- (.*)$", page, re.M)[1])
            self.assertEqual(argv[:4], ["/path/to/exograph", "serve", "--root", "/path/to/root"])
            server = replay.mcp.Server(BINARY, self.root, argv[4:])
            try:
                server.handshake()
                self.assertEqual(server.call("status", {})[1]["server"]["chain"], ["person:alice", "agent:" + client])
            finally:
                server.close()
                server.proc.stdout.close()

    def recovery(self):
        tmp = self.tmp
        self.root = os.path.join(tmp.name, "registered")
        self.decoy = os.path.join(tmp.name, "decoy")
        env = mock.patch.dict(os.environ, HOME=tmp.name, EXOGRAPH_ROOT=self.decoy)
        env.start()
        self.addCleanup(env.stop)
        # Same principal, chain and vault grants. Only the registered root has the estimate.
        memory = FULL["memory"]
        replay.seed(BINARY, self.decoy, dict(memory, lines=[]))
        estimate = next(i for i in memory["lines"] if i["id"] == "estimate")
        replay.seed(BINARY, self.root, dict(memory, lines=[estimate]))
        self.before = replay.on_disk(self.decoy)
        self.addCleanup(lambda: self.assertEqual(replay.on_disk(self.decoy), self.before))
        self.item = FULL["remember"][0]

    def disconnect(self, client):
        client.server.proc.kill()
        client.server.proc.wait(timeout=5)

    def project(self):
        self.recovery()
        for root in (self.root, self.decoy):
            config = os.path.join(root, "exograph.toml")
            self.addCleanup(self.assert_config, config, os.stat(config).st_mtime_ns)
        self.item = dict(self.item, vault="person/alice")
        self.policy = dict(mode="ask", root=self.root, chain=ALICE,
                           vault=self.item["vault"], note=self.item["note"])
        return replay.on_disk(self.root)

    def assert_config(self, config, modified):
        self.assertEqual(os.stat(config).st_mtime_ns, modified)
        with open(config) as f:
            self.assertEqual(f.read(), FULL["memory"]["config"])

    def project_client(self, policy, *, launch=None, intended=None, fallback=None):
        project = replay.Project(policy, intended or self.root, self.item["vault"], self.item["note"])
        return replay.Client(BINARY, launch or self.root, ALICE, project=project, fallback_root=fallback)

    def test_project_stale_instruction_or_launch(self):
        before = self.project()
        with replay.Client(BINARY, self.decoy, ALICE) as old:
            old.identify(ALICE)
        with replay.Client(BINARY, self.root, ALICE) as new:
            new.identify(ALICE)
        self.assertEqual(old.scope, new.scope)
        for launch, policy_root, intended, why in [
                (self.root, self.decoy, self.root, "policy root"),
                (self.decoy, self.decoy, self.root, "intended root"),
                (self.root, self.root, self.decoy, "intended root"),
                (self.root, self.root, self.root + "-missing", "unverified")]:
            policy = dict(self.policy, root=policy_root)
            with self.subTest(why=why), self.project_client(policy, launch=launch, intended=intended) as c:
                with self.assertRaisesRegex(replay.Stop, why) as caught:
                    c.identify(ALICE)
                    c.remember(dict(self.item, asked=False))
                self.assertNotIn(self.tmp.name, str(caught.exception))
                self.assertIsNone(c.scope)
                self.assertEqual([x["tool"] for x in c.log], ["status"])
        self.assertEqual(replay.on_disk(self.root), before)

    def test_project_missing_evidence_and_access_boundaries(self):
        before = self.project()
        for policy in (None, {}, dict(self.policy, chain=None), dict(self.policy, note=None)):
            with self.project_client(policy) as c:
                with self.assertRaisesRegex(replay.Stop, "unverified"):
                    c.identify(ALICE)
        with self.project_client(self.policy) as c:
            with self.assertRaisesRegex(replay.Stop, "unverified"):
                c.remember(self.item)
            c.identify(ALICE)
            with self.assertRaisesRegex(replay.Stop, "outside"):
                c.search("Juniper", vault="team/juniper")
            with self.assertRaisesRegex(replay.Stop, "outside"):
                c.whole("person/bob", self.item["note"])
            self.assertEqual([x["tool"] for x in c.log], ["status"])
            self.assertEqual(c.answer("nonexistent term"), {"lines": [], "complete": True})
            call = c.server.call
            for vaults in ([], ["team/juniper"]):
                def empty(tool, args):
                    if tool == "search":
                        return True, {"hits": [], "more": False, "vaults": vaults}, 0
                    return call(tool, args)
                with mock.patch.object(c.server, "call", empty):
                    with self.assertRaisesRegex(replay.Stop, "lookup unverified"):
                        c.answer("Juniper")
            status = copy.deepcopy(c.log[0]["body"])
            status["server"]["write_vaults"] = []
            with mock.patch.object(c.server, "call", return_value=(True, status, 0)) as probe:
                with self.assertRaisesRegex(replay.Stop, "grants"):
                    c.answer("Juniper")
                probe.assert_called_once_with("status", {})
            with mock.patch.object(c.server, "call", return_value=(True, {"cut": True}, 0)):
                with self.assertRaisesRegex(replay.Stop, "unverified"):
                    c.remember(self.item)
        self.assertEqual(replay.on_disk(self.root), before)

    def test_project_no_consent_or_stale_private_target(self):
        before = self.project()
        for change, why in [
                ({"mode": "connection-only"}, "connection only"),
                ({"mode": "unknown"}, "unverified"),
                ({"root": None}, "unverified"),
                ({"root": "relative"}, "unverified"),
                ({"other": "second-policy"}, "unverified"),
                ({"chain": BOB}, "caller"),
                ({"chain": ALICE + ["agent:other"]}, "caller"),
                ({"vault": "person/bob"}, "private vault"),
                ({"vault": "team/juniper"}, "private vault"),
                ({"note": "projects/old.md"}, "note")]:
            with self.subTest(why=why), self.project_client(dict(self.policy, **change)) as c:
                with self.assertRaisesRegex(replay.Stop, why):
                    c.identify(ALICE)
                    c.remember(self.item)
                self.assertEqual([x["tool"] for x in c.log], ["status"])
        # Even matching instructions and draft cannot redirect a private save to a writable team vault.
        self.item = dict(self.item, vault="team/juniper", share=True)
        with self.project_client(dict(self.policy, vault=self.item["vault"])) as c:
            with self.assertRaisesRegex(replay.Stop, "private vault"):
                c.identify(ALICE)
                c.remember(self.item)
        self.assertEqual(replay.on_disk(self.root), before)

    def test_project_recheck_before_offer_and_write(self):
        before = self.project()
        link = self.root + "-link"
        os.symlink(self.root, link)
        with self.project_client(dict(self.policy, root=link)) as c:
            c.identify(ALICE)
            for change in ({"vault": None}, {"vault": "team/juniper", "share": True},
                           {"note": "projects/old.md"}, {"asked": "no"}):
                with self.assertRaises(replay.Stop):
                    c.remember(dict(self.item, **change))
            os.unlink(link)
            os.symlink(self.decoy, link)
            with self.assertRaisesRegex(replay.Stop, "policy root"):
                c.remember(dict(self.item, asked=False))
            self.assertNotIn("note_append", [x["tool"] for x in c.log])
        for role in ("launch", "intended"):
            os.unlink(link)
            os.symlink(self.root, link)
            with self.project_client(self.policy, **{role: link}) as c:
                c.identify(ALICE)
                os.unlink(link)
                os.symlink(self.decoy, link)
                with self.assertRaisesRegex(replay.Stop, role + " root"):
                    c.remember(self.item)
                self.assertNotIn("note_append", [x["tool"] for x in c.log])
        with self.project_client(self.policy) as c:
            c.identify(ALICE)
            call = c.server.call

            def changed(tool, args):
                ok, body, elapsed = call(tool, args)
                if tool == "status" and any(x["tool"] == "read" for x in c.log):
                    body["server"]["write_vaults"] = ["team/juniper"]
                return ok, body, elapsed

            c.server.call = changed
            with self.assertRaisesRegex(replay.Stop, "grants"):
                c.remember(self.item)
            self.assertNotIn("note_append", [x["tool"] for x in c.log])
        self.assertEqual(replay.on_disk(self.root), before)

    def test_project_policy_changes_during_source_read(self):
        before = self.project()
        link = self.root + "-link"
        os.symlink(self.root, link)
        estimate = next(i for i in FULL["memory"]["lines"] if i["id"] == "estimate")
        draft = dict(self.item, asked=False, line=estimate["line"], source_says=estimate["source_says"])
        with self.project_client(dict(self.policy, root=link)) as c:
            c.identify(ALICE)
            says = c.says

            def retarget(vault, source):
                words = says(vault, source)
                os.unlink(link)
                os.symlink(self.decoy, link)
                return words

            with mock.patch.object(c, "says", retarget):
                with self.assertRaisesRegex(replay.Stop, "policy root"):
                    c.remember(draft)
            self.assertNotIn("note_append", [x["tool"] for x in c.log])
        self.assertEqual(replay.on_disk(self.root), before)

    def test_project_approved_write_after_disconnect(self):
        self.project()
        with self.project_client(self.policy, fallback=self.root) as c:
            c.identify(ALICE)
            c.answer("Juniper rollback rehearsal")
            self.disconnect(c)
            saved = c.remember(self.item)
            self.assertTrue(c.local)
            self.assertEqual(saved["outcome"], "written to person/alice")
        with self.project_client(self.policy) as fresh:
            fresh.identify(ALICE)
            self.assertEqual(fresh.read_line(saved["loc"])["loc"], saved["loc"])

    def test_project_correction_alias_and_fresh_recall(self):
        before = self.project()
        link = self.root + "-link"
        os.symlink(self.root, link)
        stale = dict(self.policy, root=self.decoy)
        with self.project_client(stale) as c:
            with self.assertRaisesRegex(replay.Stop, "policy root"):
                c.identify(ALICE)
                c.remember(self.item)
        self.assertEqual(stale["root"], self.decoy)
        self.assertEqual(replay.on_disk(self.root), before)
        corrected = dict(stale, root=link)
        with self.project_client(corrected) as c:
            c.identify(ALICE)
            self.assertEqual(c.remember(dict(self.item, asked=False))["outcome"], "proposed")
            self.assertEqual(replay.on_disk(self.root), before)
            saved = c.remember(self.item)
            self.assertEqual(saved["outcome"], "written to person/alice")
        with self.project_client(corrected, intended=link) as c:
            c.identify(ALICE)
            answer = c.answer("Juniper rollback rehearsal")
            self.assertTrue(answer["complete"])
            self.assertEqual([line["loc"] for line in answer["lines"]], [saved["loc"]])
            self.assertEqual(c.remember(self.item)["outcome"], "already in person/alice")
            self.assertTrue(all(x["args"]["vault"] == ["person/alice"] for x in c.log if x["tool"] == "search"))
            self.assertNotIn("note_append", [x["tool"] for x in c.log])
            self.disconnect(c)
            with self.assertRaisesRegex(replay.Stop, "without a verified local fallback"):
                c.answer("Juniper rollback rehearsal")
        with self.project_client(dict(corrected, mode="private"), fallback=link) as c:
            c.identify(ALICE)
            self.disconnect(c)
            self.assertEqual(c.remember(self.item)["loc"], saved["loc"])
            self.assertTrue(c.local)
            self.assertNotIn("note_append", [x["tool"] for x in c.log])
        self.assertEqual(sum(t.count(self.item["line"]["text"]) for t in replay.on_disk(self.root).values()), 1)

    def lose_reply(self, client, commit=True):
        call = client.server.call

        def drop(tool, args):
            if tool != "note_append":
                return call(tool, args)
            if commit:
                self.assertTrue(call(tool, args)[0])
            self.disconnect(client)
            raise EOFError
        client.server.call = drop

    def test_recovery_truncated_search_reply(self):
        self.recovery()
        for error in (json.JSONDecodeError("EOF", '{"result":', 10),
                      UnicodeDecodeError("utf-8", b"\xc3", 0, 1, "EOF")):
            with self.subTest(error=error), replay.Client(BINARY, self.root, ALICE, fallback_root=self.root) as c:
                c.identify(ALICE)
                c.server.call = mock.Mock(side_effect=error)
                with self.assertRaisesRegex(replay.Stop, "invalid MCP reply"):
                    c.answer("Juniper launch budget")
                self.assertFalse(c.local)
                self.disconnect(c)
                self.assertTrue(c.answer("Juniper launch budget")["lines"])

    def test_recovery_no_switch_on_refusal_or_protocol_error(self):
        self.recovery()
        with replay.Client(BINARY, self.root, ALICE, fallback_root=self.root) as c:
            c.identify(ALICE)
            ok, _ = c.call("note_append", vault="person/bob", note=self.item["note"],
                           title=self.item["title"], observations=[self.item["line"]])
            self.assertFalse(ok)
            self.assertFalse(c.local)
            c.server.call = mock.Mock(side_effect=RuntimeError("protocol error"))
            with self.assertRaisesRegex(RuntimeError, "protocol error"):
                c.answer("Juniper launch budget")
            self.assertFalse(c.local)

    def test_recovery_read_only(self):
        self.recovery()
        with replay.Client(BINARY, self.root, ALICE, fallback_root=self.root) as c:
            call = c.server.call
            cli = c.cli

            def read_only(tool, args):
                ok, body, elapsed = call(tool, args)
                body["server"]["write_vaults"] = []
                return ok, body, elapsed

            def local(tool, args):
                ok, body = cli(tool, args)
                if tool == "status":
                    body["server"]["write_vaults"] = []
                return ok, body

            c.server.call = read_only
            c.identify(ALICE)
            c.cli = local
            c.server.call = call
            self.disconnect(c)
            self.assertTrue(c.answer("Juniper launch budget")["lines"])
            self.assertEqual(c.remember(self.item)["outcome"], "cannot write to person/alice")

    def test_recovery_append_reply_without_vault(self):
        self.recovery()
        run = subprocess.run

        def omit_vault(command, **opts):
            result = run(command, **opts)
            if "note_append" in command:
                body = json.loads(result.stdout)
                body.pop("vault", None)
                result.stdout = json.dumps(body).encode()
            return result

        with replay.Client(BINARY, self.root, ALICE, fallback_root=self.root) as c:
            c.identify(ALICE)
            self.disconnect(c)
            with mock.patch.object(subprocess, "run", omit_vault):
                told = c.remember(self.item)
            self.assertEqual(told["outcome"], "written to person/alice")
            self.assertEqual(told["loc"]["vault"], "person/alice")

    def test_recovery_ambiguous_save(self):
        self.recovery()
        with replay.Client(BINARY, self.root, ALICE, fallback_root=self.root) as c:
            c.identify(ALICE)
            call = c.server.call

            def duplicate(tool, args):
                if tool != "note_append":
                    return call(tool, args)
                self.assertTrue(call(tool, args)[0])
                with open(os.path.join(self.root, "vaults/person/alice", self.item["note"]), "r+") as note:
                    last = note.readlines()[-1]
                    note.write(last)
                self.disconnect(c)
                raise EOFError

            c.server.call = duplicate
            with self.assertRaisesRegex(replay.Stop, "save unverified.*unique"):
                c.remember(self.item)

    def test_recovery_existing_note(self):
        self.recovery()
        item = dict(self.item, note="projects/juniper-estimate.md")
        with replay.Client(BINARY, self.root, ALICE, fallback_root=self.root) as c:
            c.identify(ALICE)
            self.lose_reply(c)
            told = c.remember(item)
            self.assertEqual(told["outcome"], "verified in person/alice")
            self.assertEqual(told["loc"]["note"], item["note"])
            self.assertNotIn("note_append", [x["tool"] for x in c.log])
        target = replay.on_disk(self.root)["person/alice/" + item["note"]]
        self.assertEqual(target.count(item["line"]["text"]), 1)
        self.assertIn("sixty hours", target)

    def test_recovery_keeps_the_same_approval_rules(self):
        self.recovery()
        identify = replay.Client.identify

        def interrupt(client, expected):
            identify(client, expected)
            # On the brand-new empty root, let serve create its first
            # catalog. The one-shot CLI is a reader, not an indexer.
            client.search("index readiness")
            self.disconnect(client)

        with mock.patch.object(replay.Client, "identify", interrupt):
            runs, errors = replay.replay(BINARY, FULL)
        self.assertEqual(errors, [])
        for sessions in runs.values():
            for run in sessions:
                self.assertTrue(run["used_fallback"])
                self.assertEqual(run["not_read_back"], [])

    def test_recovery_no_fallback_before_identification(self):
        self.recovery()
        with replay.Client(BINARY, self.root, ALICE, fallback_root=self.root) as c:
            self.disconnect(c)
            with self.assertRaises(replay.Stop), mock.patch.object(subprocess, "run", side_effect=AssertionError):
                c.identify(ALICE)

    def test_recovery_before_search(self):
        self.recovery()
        with replay.Client(BINARY, self.root, ALICE, fallback_root=self.root) as c:
            c.identify(ALICE)
            self.disconnect(c)
            answer = c.answer("Juniper launch budget")
            self.assertTrue(answer["complete"])
            self.assertEqual([l["loc"]["vault"] for l in answer["lines"]], ["person/alice"])
            told = c.remember(self.item)
            self.assertEqual(told["outcome"], "written to person/alice")
            self.assertIn(told["loc"]["line_id"], replay.place(told["loc"]))
        with replay.Client(BINARY, self.root, BOB, fallback_root=self.root) as c:
            c.identify(BOB)
            self.disconnect(c)
            self.assertEqual(c.answer("Juniper launch budget"), {"lines": [], "complete": True})

    def test_recovery_after_append(self):
        self.recovery()
        with replay.Client(BINARY, self.root, ALICE, fallback_root=self.root) as c:
            c.identify(ALICE)
            self.lose_reply(c)
            told = c.remember(self.item)
            self.assertEqual(told["outcome"], "verified in person/alice")
            self.assertNotIn("note_append", [x["tool"] for x in c.log])
        with replay.Client(BINARY, self.root, ALICE) as fresh:
            fresh.identify(ALICE)
            self.assertEqual(fresh.read_line(told["loc"])["loc"], told["loc"])
        self.assertEqual(sum(t.count(self.item["line"]["text"]) for t in replay.on_disk(self.root).values()), 1)

    def test_recovery_missing_after_interruption_is_not_a_receipt_or_a_retry(self):
        self.recovery()
        before = replay.on_disk(self.root)
        with replay.Client(BINARY, self.root, ALICE, fallback_root=self.root) as c:
            c.identify(ALICE)
            self.lose_reply(c, commit=False)
            with self.assertRaisesRegex(replay.Stop, "save unverified"):
                c.remember(self.item)
            self.assertEqual(c.log[-1]["tool"], "read")
        self.assertEqual(replay.on_disk(self.root), before)

    def test_recovery_no_equivalence_no_search_or_save(self):
        self.recovery()
        before = replay.on_disk(self.root)
        for fallback in (None, self.decoy):
            with self.subTest(fallback=fallback), replay.Client(BINARY, self.root, ALICE, fallback_root=fallback) as c:
                c.identify(ALICE)
                self.disconnect(c)
                with self.assertRaises(replay.Stop), mock.patch.object(subprocess, "run", side_effect=AssertionError):
                    c.answer("Juniper launch budget")
        self.assertEqual(replay.on_disk(self.root), before)

    def test_recovery_changed_scope_stops_before_task_data(self):
        self.recovery()
        for change in ({"chain": BOB}, {"principal": "other"}, {"identity_trust": "credential"},
                       {"write_vaults": ["org"]}, {"vaults": ["org", "person/alice"]}):
            with self.subTest(change=change), replay.Client(BINARY, self.root, ALICE, fallback_root=self.root) as c:
                c.identify(ALICE)
                self.disconnect(c)
                cli = c.cli

                def changed(tool, args):
                    self.assertEqual(tool, "status")
                    ok, body = cli(tool, args)
                    body["server"].update(change)
                    return ok, body

                c.cli = changed
                with self.assertRaises(replay.Stop):
                    c.remember(self.item)

    def test_recovery_after_append_wrong_root_cannot_confirm_or_repeat(self):
        self.recovery()
        with replay.Client(BINARY, self.root, ALICE, fallback_root=self.decoy) as c:
            c.identify(ALICE)
            self.lose_reply(c)
            with self.assertRaisesRegex(replay.Stop, "save unverified.*root"):
                c.remember(self.item)
        self.assertEqual(sum(t.count(self.item["line"]["text"]) for t in replay.on_disk(self.root).values()), 1)

    def test_recovery_root_link_retargeted(self):
        self.recovery()
        link = self.root + "-link"
        os.symlink(self.root, link)
        with replay.Client(BINARY, link, ALICE, fallback_root=link) as c:
            c.identify(ALICE)
            self.disconnect(c)
            os.unlink(link)
            os.symlink(self.decoy, link)
            with self.assertRaisesRegex(replay.Stop, "root"):
                c.remember(self.item)

    def test_recovery_failed_local_search_is_not_a_negative(self):
        self.recovery()
        with replay.Client(BINARY, self.root, ALICE, fallback_root=self.root) as c:
            c.identify(ALICE)
            self.disconnect(c)
            with mock.patch.object(subprocess, "run", side_effect=OSError), self.assertRaises(replay.Stop):
                c.answer("Juniper launch budget")

    def test_recovery_wrong_line_id_after_append(self):
        self.recovery()
        with replay.Client(BINARY, self.root, ALICE, fallback_root=self.root) as c:
            c.identify(ALICE)
            self.lose_reply(c)
            cli = c.cli

            def changed(tool, args):
                ok, body = cli(tool, args)
                if tool == "read":
                    body["lines"][0]["loc"]["line_id"] = "000000000000"
                return ok, body

            c.cli = changed
            with self.assertRaisesRegex(replay.Stop, "save unverified"):
                c.remember(self.item)

    def test_recovery_never_default_to_a_shared_vault(self):
        self.recovery()
        with replay.Client(BINARY, self.root, ALICE) as c:
            c.identify(ALICE)
            c.write_vaults = ["team/juniper"]
            self.assertEqual(c.remember(self.item)["outcome"], "cannot write to person/alice")
            self.assertNotIn("note_append", [x["tool"] for x in c.log])


if __name__ == "__main__":
    unittest.main()
