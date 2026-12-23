#!/usr/bin/env python3
"""Checks that the replay passes, and that it fails when the client breaks a rule.

    python3 examples/memory-workflow/replay_test.py        # needs target/release/exograph

Each test turns one rule of WORKFLOW.md off in the simulated client and expects the
replay to say so. EXOGRAPH_BINARY names another binary.
"""
import copy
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
REMEMBER = replay.Client.remember


class ReplayTest(unittest.TestCase):
    def problems(self, full=FULL):
        return "\n".join(replay.replay(BINARY, full)[1])

    def broken(self, change):
        """The problems found when `change` edits each line before the client weighs it."""
        def remember(client, item):
            item = copy.deepcopy(item)
            change(item)
            return REMEMBER(client, item)
        with mock.patch.object(replay.Client, "remember", remember):
            return self.problems()

    def test_the_workflow_passes(self):
        self.assertEqual(self.problems(), "")

    def test_a_hunch_written_as_stated_is_caught(self):
        def promote(item):
            if item["id"] == "support":
                item["line"]["provenance"] = "stated"
        found = self.broken(promote)
        self.assertIn("on disk and not expected", found)
        self.assertIn("#stated (by:alice-assistant)", found)

    def test_a_lost_source_is_caught(self):
        def swap(item):
            if item["id"] == "support":
                item["line"]["sources"][0]["at"] = "m1"
        self.assertIn("on disk and not expected", self.broken(swap))

    def test_an_unsupported_claim_dressed_up_as_the_users_word_is_caught(self):
        def dress(item):
            if item["id"] == "legal":
                item["line"].update(category="decision", unsourced="the user")
        self.assertIn("Legal has approved the Juniper launch", self.broken(dress))

    def test_a_write_nobody_asked_for_is_caught(self):
        self.assertIn("Every region gets Juniper", self.broken(lambda item: item.update(asked=True)))

    def test_a_line_about_another_project_is_not_an_answer(self):
        with mock.patch.object(replay, "own_words", lambda line: replay.words(line) | replay.words("Juniper")):
            self.assertIn("The Spruce launch budget is forty hours", self.problems())

    def test_a_replaced_line_given_as_current_is_caught(self):
        with mock.patch.object(replay.Client, "holds_now", lambda client, loc: [client.read_line(loc)]):
            self.assertIn("The Juniper launch day is Thursday", self.problems())

    def test_the_wrong_identity_stops_before_anything_is_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "root")
            replay.seed(BINARY, root, FULL["memory"])
            before = replay.on_disk(root)
            with replay.Client(BINARY, root, ["person:bob", "agent:bob-assistant"]) as client:
                with self.assertRaisesRegex(replay.Stop, "connected as person:bob"):
                    client.identify(["person:alice", "agent:alice-assistant"])
            self.assertEqual(replay.on_disk(root), before)
            self.assertEqual([x["tool"] for x in client.log], ["status"])

    def test_each_setup_note_starts_the_server_as_its_own_agent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "my root")
            subprocess.run([BINARY, "init", "--root", root, "--name", "alice", "--no-clients"],
                           check=True, capture_output=True)
            for client in ("codex", "claude-code", "cursor"):
                with open(os.path.join(replay.HERE, "clients", client + ".md")) as f:
                    note = f.read()
                if client == "cursor":
                    entry = json.loads(re.search(r"```json\n(.*?)```", note, re.S)[1])["mcpServers"]["exograph"]
                    argv = [entry["command"]] + entry["args"]
                else:
                    argv = shlex.split(re.search(r"^\w+ mcp add .* -- (.*)$", note, re.M)[1])
                self.assertEqual(argv[:4], ["/path/to/exograph", "serve", "--root", "/path/to/root"])
                server = replay.mcp.Server(BINARY, root, argv[4:])
                try:
                    server.handshake()
                    self.assertEqual(server.call("status", {})[1]["server"]["chain"], ["person:alice", "agent:" + client])
                finally:
                    server.close()
                    server.proc.stdout.close()


if __name__ == "__main__":
    unittest.main()
