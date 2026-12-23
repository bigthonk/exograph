"""capture-1. Simulate replies and inspect a real, disposable memory."""
import os
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from unittest.mock import Mock, patch

import capture

BINARY = capture.replay.find_binary(os.environ.get("EXOGRAPH_BINARY"))
EDIT = "Tuesday is the Juniper rollback rehearsal"
NOTE = "person/alice/decisions/juniper/rollback-rehearsal.md"


class Capture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.join(tmp.name, "empty")
        subprocess.run([BINARY, "init", "--root", self.root, "--name", "alice", "--no-clients"],
                       check=True, capture_output=True)
        self.counts = Counter()

    def offer(self, *replies, **options):
        ask = Mock(side_effect=replies)
        args = dict(enabled_project="juniper", handoff=True, decision=capture.REHEARSAL)
        args.update(options)
        result = capture.offer(BINARY, self.root, self.counts, ask=ask, **args)
        return result, [call.args[0] for call in ask.call_args_list]

    def disk(self):
        return capture.replay.on_disk(self.root)

    def test_disabled_or_not_at_handoff(self):
        with patch.object(capture.replay, "Client", side_effect=AssertionError("contacted server")):
            for options in ({"enabled_project": None}, {"enabled_project": "spruce"},
                            {"handoff": False}, {"decision": None}):
                self.assertEqual(self.offer(**options), (None, []))
        self.assertEqual(self.counts, {})
        self.assertEqual(self.disk(), {})

    def test_piped_save_does_not_run(self):
        run = subprocess.run([sys.executable, capture.__file__, "--enable", "juniper", "--binary", BINARY],
                             input="save\n", text=True, capture_output=True)
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("interactive terminal", run.stderr)

    def test_dismiss_never_sends_the_draft(self):
        calls = []
        call = capture.replay.Client.call

        def record(client, tool, **args):
            calls.append((tool, args))
            return call(client, tool, **args)

        with patch.object(capture.replay.Client, "call", record):
            self.offer("edit", EDIT, "dismiss")
        self.assertEqual({tool for tool, _ in calls}, {"status", "read"})
        self.assertNotIn(capture.REHEARSAL.text, str(calls))
        self.assertNotIn(EDIT, str(calls))

    def test_accept(self):
        result, prompts = self.offer("save")
        self.assertEqual(len(prompts), 1)
        for field in ("The Juniper rollback rehearsal is on Tuesday", "person:alice", "agent:codex",
                      "person/alice", "decisions/juniper/rollback-rehearsal.md", "stated", "unsourced",
                      "the user, during this task"):
            self.assertIn(field, prompts[0])
        self.assertIn("person/alice decisions/juniper/rollback-rehearsal.md line 12", result)
        self.assertEqual(self.counts, {"shown": 1, "accepted": 1, "saved": 1})
        self.assertEqual(list(self.disk()), [NOTE])
        self.assertIn("- [decision] The Juniper rollback rehearsal is on Tuesday #stated (by:codex) "
                      "(unsourced - owner fiat, the user, during this task)", self.disk()[NOTE])

    def test_edit_then_replay_in_fresh_session(self):
        _, prompts = self.offer("edit", EDIT, "save")
        self.assertIn(EDIT, prompts[-1])
        self.assertNotIn(capture.REHEARSAL.text, prompts[-1])
        disk = self.disk()
        self.assertIn(f"- [decision] {EDIT} #stated", disk[NOTE])
        self.assertNotIn(capture.REHEARSAL.text, disk[NOTE])
        self.assertEqual(disk[NOTE].count("- [decision]"), 1)
        self.counts.clear()
        self.assertEqual(self.offer()[1], [])
        self.assertEqual(self.counts, {})
        self.assertEqual(self.disk(), disk)

    def test_edit_is_not_consent(self):
        for response in ("dismiss", "", "yes", EOFError(), KeyboardInterrupt()):
            self.offer("edit", EDIT, response)
        self.offer("edit", EOFError())
        self.offer("edit", "")
        self.assertEqual(self.disk(), {})
        self.assertEqual(self.counts["accepted"], 0)

    def test_annoyance_is_explicit(self):
        self.offer("dismiss")
        self.assertEqual(self.counts, {"shown": 1, "dismissed": 1})
        self.offer("annoying")
        self.assertEqual(self.counts, {"shown": 2, "dismissed": 1, "annoying": 1})
        self.assertEqual(self.disk(), {})

    def test_same_text_already_in_another_note(self):
        other = capture.OwnerDecision("juniper", "another-topic", EDIT)
        self.offer("save", decision=other)
        disk = self.disk()
        result, _ = self.offer("edit", EDIT, "save")
        self.assertIn("Already at", result)
        self.assertEqual(self.disk(), disk)
        self.assertEqual(self.counts, {"shown": 2, "accepted": 2, "saved": 1})

    def test_another_session_saved_during_review(self):
        def concurrent_save(_):
            self.offer("edit", EDIT, "save")
            return "save"

        capture.offer(BINARY, self.root, self.counts, enabled_project="juniper", handoff=True,
                      decision=capture.REHEARSAL, ask=concurrent_save)
        self.assertEqual(self.counts["saved"], 1)
        self.assertIn(EDIT, self.disk()[NOTE])
        self.assertEqual(self.disk()[NOTE].count("- [decision]"), 1)

    def test_note_created_after_last_check(self):
        # Hold the approved request until a different session has won the race.
        call = capture.replay.Client.call
        requests = []

        def race(client, tool, **args):
            if tool == "note_append":
                requests.append(args)
                if len(requests) == 1:
                    self.offer("edit", EDIT, "save")
            return call(client, tool, **args)

        with patch.object(capture.replay.Client, "call", race):
            with self.assertRaisesRegex(capture.replay.Stop, "note_append"):
                self.offer("save")
        self.assertEqual(len(requests), 2)
        self.assertEqual(self.counts["saved"], 1)
        self.assertIn(EDIT, self.disk()[NOTE])
        self.assertNotIn(capture.REHEARSAL.text, self.disk()[NOTE])


if __name__ == "__main__":
    unittest.main()
