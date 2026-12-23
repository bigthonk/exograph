"""capture-1. Simulate replies and inspect a real, disposable memory."""
import os
import re
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from unittest.mock import patch

import capture

BINARY = capture.replay.find_binary(os.environ.get("EXOGRAPH_BINARY"))
EDIT = "Tuesday is the Juniper rollback rehearsal"
NOTE = "person/alice/decisions/juniper/rollback-rehearsal.md"


def accept(prompt):
    return re.search(r"Type (save \d+-[0-9a-f]{4}) to confirm", prompt).group(1)


class Capture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.join(tmp.name, "empty")
        subprocess.run([BINARY, "init", "--root", self.root, "--name", "alice", "--no-clients"],
                       check=True, capture_output=True)
        self.counts = Counter()

    def offer(self, *replies, **options):
        answers, prompts = iter(replies), []

        def ask(prompt):
            prompts.append(prompt)
            reply = next(answers)
            if isinstance(reply, BaseException):
                raise reply
            return reply(prompt) if callable(reply) else reply

        args = dict(enabled_project="juniper", handoff=True, decision=capture.REHEARSAL)
        args.update(options)
        result = capture.offer(BINARY, self.root, self.counts, ask=ask, **args)
        return result, prompts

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

    @unittest.skipUnless(hasattr(os, "openpty"), "needs a pseudo-terminal")
    def test_multiline_paste_cannot_approve_an_edit(self):
        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        args = [sys.executable, capture.__file__, "--enable", "juniper", "--binary", BINARY]
        os.write(master, b"edit\nMove the rehearsal to Friday\nsave\n")
        subprocess.run(args, stdin=slave, stdout=slave, stderr=slave, check=True, timeout=30)
        os.set_blocking(master, False)
        output = b""
        try:
            while chunk := os.read(master, 4096):
                output += chunk
        except BlockingIOError:
            pass
        self.assertIn(b"Type save 2-", output)
        self.assertIn(b"shown=1 accepted=0 annoying=0 dismissed=1 saved=0", output)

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

    def check_preview_and_note(self, prompt, text):
        self.assertEqual(prompt.splitlines()[:-1], [
            "Save this decision?",
            f"  {text}",
            "  Author: person:alice > agent:codex",
            "  Private: person/alice / decisions/juniper/rollback-rehearsal.md",
            "  Source: unsourced (the user, during this task)",
            "  Uncertainty: stated",
        ])
        disk = self.disk()
        self.assertEqual(list(disk), [NOTE])
        normalized = re.sub(r" \(\d{4}-\d\d-\d\d\)\n\Z", " (DAY)\n", disk[NOTE])
        self.assertEqual(normalized,
                         "---\ntitle: juniper rollback-rehearsal\ntype: note\nderived: true\n"
                         "author: codex\ncreated: DAY\n---\n# juniper rollback-rehearsal\n\n"
                         f"## Observations\n\n- [decision] {text} #stated (by:codex) "
                         "(unsourced - owner fiat, the user, during this task) (DAY)\n")

    def test_accept(self):
        result, prompts = self.offer(accept)
        self.assertEqual(len(prompts), 1)
        self.check_preview_and_note(prompts[0], "The Juniper rollback rehearsal is on Tuesday")
        self.assertIn("person/alice decisions/juniper/rollback-rehearsal.md line 12", result)
        self.assertEqual(self.counts, {"shown": 1, "accepted": 1, "saved": 1})

    def test_read_back_must_match(self):
        read = capture.replay.Client.read_line

        def changed(client, loc):
            return dict(read(client, loc), provenance="inferred")

        with patch.object(capture.replay.Client, "read_line", changed):
            with self.assertRaisesRegex(capture.replay.Stop, "differs"):
                self.offer(accept)
        self.assertEqual(self.counts["saved"], 0)
        self.assertEqual(self.offer()[1], [])

    def test_contract_append_result_without_vault(self):
        call = capture.replay.Client.call

        def omit_vault(client, tool, **args):
            ok, body = call(client, tool, **args)
            if tool == "note_append":
                body.pop("vault", None)
            return ok, body

        with patch.object(capture.replay.Client, "call", omit_vault):
            result, _ = self.offer(accept)
        self.assertIn("person/alice decisions/juniper/rollback-rehearsal.md", result)
        self.assertEqual(self.counts["saved"], 1)

    def test_conflicting_write_id(self):
        read = capture.replay.Client.read_line

        def changed(client, loc):
            return dict(read(client, loc), write_id="000000000000.2")

        with patch.object(capture.replay.Client, "read_line", changed):
            with self.assertRaisesRegex(capture.replay.Stop, "differs"):
                self.offer(accept)
        self.assertEqual(self.counts["saved"], 0)

    def test_edit_then_replay_in_fresh_session(self):
        _, prompts = self.offer("edit", EDIT, accept)
        self.check_preview_and_note(prompts[-1], EDIT)
        self.assertNotIn(capture.REHEARSAL.text, prompts[-1])
        disk = self.disk()
        self.counts.clear()
        self.assertEqual(self.offer()[1], [])
        self.assertEqual(self.counts, {})
        self.assertEqual(self.disk(), disk)

    def test_literal_template_variable(self):
        text = "Keep {old} as the rollback template variable"
        _, prompts = self.offer("edit", text, accept)
        self.check_preview_and_note(prompts[-1], text)
        self.assertEqual(self.counts["saved"], 1)

    def test_missing_read_back_date(self):
        read = capture.replay.Client.read_line

        def undated(client, loc):
            line = read(client, loc)
            del line["date"]
            return line

        with patch.object(capture.replay.Client, "read_line", undated):
            with self.assertRaisesRegex(capture.replay.Stop, "date"):
                self.offer(accept)
        self.assertEqual(self.counts["saved"], 0)

    def test_confirmation_is_only_for_its_own_preview(self):
        first = []

        def edit(prompt):
            first.append(accept(prompt))
            return "edit"

        self.offer(edit, EDIT, lambda prompt: first[0])
        self.assertEqual(self.counts, {"shown": 1, "dismissed": 1})
        self.assertEqual(self.disk(), {})

    def test_first_preview_requires_the_displayed_code(self):
        self.offer("save")
        self.offer(lambda prompt: "save 1-0001" if accept(prompt) == "save 1-0000" else "save 1-0000")
        self.assertEqual(self.counts, {"shown": 2, "dismissed": 2})
        self.assertEqual(self.disk(), {})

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
        self.offer(accept, decision=other)
        disk = self.disk()
        result, _ = self.offer("edit", EDIT, accept)
        self.assertIn("Already at", result)
        self.assertEqual(self.disk(), disk)
        self.assertEqual(self.counts, {"shown": 2, "accepted": 2, "saved": 1})

    def test_another_session_saved_during_review(self):
        def concurrent_save(prompt):
            self.offer("edit", EDIT, accept)
            return accept(prompt)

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
                    self.offer("edit", EDIT, accept)
            return call(client, tool, **args)

        with patch.object(capture.replay.Client, "call", race):
            with self.assertRaisesRegex(capture.replay.Stop, "note_append"):
                self.offer(accept)
        self.assertEqual(len(requests), 2)
        self.assertEqual(self.counts["saved"], 1)
        self.assertIn(EDIT, self.disk()[NOTE])
        self.assertNotIn(capture.REHEARSAL.text, self.disk()[NOTE])


if __name__ == "__main__":
    unittest.main()
