"""capture-1 and capture-2 tests: direct choices, assistant proposals, adoption and boundaries."""
from collections import Counter
import copy
from dataclasses import replace
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import capture

BINARY = capture.find_binary(os.environ.get("EXOGRAPH_BINARY"))
EDIT = "Tuesday is the Juniper rollback rehearsal"
WEDNESDAY = "The Juniper rollback rehearsal is on Wednesday"
NOTE = "person/alice/decisions/juniper/rollback-rehearsal.md"
SOURCE_FILE = f"person/alice/{capture.PROPOSAL_SOURCE_PATH}"


def accept(prompt, verb="save"):
    match = re.search(rf"Type ({verb} \d+-[0-9a-f]{{4}}) to ", prompt)
    if not match:
        raise AssertionError(f"Expected {verb} confirmation code in prompt:\n{prompt}")
    return match.group(1)


def accept_proposal(prompt):
    return accept(prompt, "propose")


def accept_adoption(prompt):
    return accept(prompt, "adopt")


class Capture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = os.path.join(tmp.name, "empty")
        capture._init_disposable_root(BINARY, self.root)
        self.counts = Counter()

    def seed_source(self, root=None, content=capture.PROPOSAL_SOURCE_TEXT):
        capture._seed_proposal_source(BINARY, root or self.root, content=content)

    def offer(self, *replies, **options):
        answers, prompts = iter(replies), []

        def ask(prompt):
            prompts.append(prompt)
            reply = next(answers)
            if isinstance(reply, BaseException):
                raise reply
            return reply(prompt) if callable(reply) else reply

        args = dict(enabled_project="juniper", handoff=True)
        if not any(k in options for k in ("decision", "proposal", "adoption")):
            args["decision"] = capture.REHEARSAL
        args.update(options)
        result = capture.offer(BINARY, self.root, self.counts, ask=ask, **args)
        return result, prompts

    def disk(self):
        return capture.replay.on_disk(self.root)

    def inspect(self, project="juniper", topic="rollback-rehearsal", **kwargs):
        return capture.inspect_topic(BINARY, self.root, project, topic, **kwargs)

    def altered(self, tool, change):
        """Change real replies of one tool. Each changed reply must still pass the shape checker."""
        real_call = capture.replay.Client.call_when_ready
        changed = []

        def call(client, name, **args):
            ok, body = real_call(client, name, **args)
            if name == tool and ok:
                reply = copy.deepcopy(body)
                if change(reply):
                    self.assertFalse(capture.replay.mcp.check(tool, args, True, reply))
                    changed.append(args)
                    body = reply
            return ok, body

        return patch.object(capture.replay.Client, "call_when_ready", call), changed

    def assert_unavailable(self, seen):
        self.assertEqual(seen["status"], "unavailable")
        for key in ("decisions", "direct_choices", "adopted_proposals", "assistant_proposals",
                    "unknown", "entries"):
            self.assertIsNone(seen[key], key)

    # ---- existing capture-1 invariants (direct user choice)

    def test_disabled_or_not_at_handoff(self):
        with patch.object(capture.replay, "Client", side_effect=AssertionError("contacted server")):
            for options in (
                {"enabled_project": None},
                {"enabled_project": "spruce"},
                {"handoff": False},
                {"decision": None},
                {"proposal": capture.PROPOSAL, "enabled_project": "spruce"},
                {"proposal": capture.PROPOSAL, "handoff": False},
                {"adoption": capture.ProposalAdoption("juniper", "rollback-rehearsal", "0123456789ab"),
                 "handoff": False},
            ):
                self.assertEqual(self.offer(**options), (None, []))
        self.assertEqual(self.counts, {})
        self.assertEqual(self.disk(), {})

    def test_piped_save_does_not_run(self):
        for extra in ([], ["--mode", "proposal"], ["--mode", "adopt"]):
            run = subprocess.run(
                [sys.executable, capture.__file__, "--enable", "juniper", "--binary", BINARY, *extra],
                input="save\n", text=True, capture_output=True,
            )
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
        self.seed_source()
        calls = []
        call = capture.replay.Client.call

        def record(client, tool, **args):
            calls.append((tool, args))
            return call(client, tool, **args)

        with patch.object(capture.replay.Client, "call", record):
            self.offer("edit", EDIT, "dismiss")
            self.offer("I saw this", proposal=capture.PROPOSAL)
            self.offer("edit", WEDNESDAY, proposal=capture.PROPOSAL)
        self.assertEqual({tool for tool, _ in calls}, {"status", "read"})
        self.assertNotIn(capture.REHEARSAL.text, str(calls))
        self.assertNotIn(EDIT, str(calls))
        self.assertNotIn(WEDNESDAY, str(calls))

    def check_preview_and_note(self, prompt, text):
        self.assertEqual(prompt.splitlines()[:-1], [
            "Save this direct user decision?",
            f"  {text}",
            "  Role: direct user choice (records a human decision)",
            "  Attribution: chosen by person:alice; recorded by person:alice > agent:codex",
            "  Destination: person/alice / decisions/juniper/rollback-rehearsal.md (new note)",
            "  Category: decision",
            "  Source: unsourced (the user, during this task)",
            "  Uncertainty: stated",
        ])
        disk = self.disk()
        self.assertEqual(list(disk), [NOTE])
        normalized = re.sub(r" \(\d{4}-\d\d-\d\d\)\n\Z", " (DAY)\n", disk[NOTE])
        self.assertEqual(
            normalized,
            "---\ntitle: juniper rollback-rehearsal\ntype: note\nderived: true\n"
            "author: codex\ncreated: DAY\n---\n# juniper rollback-rehearsal\n\n"
            f"## Observations\n\n- [decision] {text} #stated (by:codex) "
            "(unsourced - owner fiat, the user, during this task) (DAY)\n",
        )

    def test_accept(self):
        result, prompts = self.offer(accept)
        self.assertEqual(len(prompts), 1)
        self.check_preview_and_note(prompts[0], "The Juniper rollback rehearsal is on Tuesday")
        self.assertIn("person/alice decisions/juniper/rollback-rehearsal.md line 12", result)
        self.assertEqual(self.counts, {"shown": 1, "accepted": 1, "saved": 1})
        seen = self.inspect()
        self.assertEqual(seen["status"], "recorded")
        self.assertEqual(seen["decisions"], 1)
        self.assertEqual(seen["direct_choices"], 1)
        self.assertEqual(seen["adopted_proposals"], 0)
        self.assertEqual(seen["assistant_proposals"], 0)
        self.assertEqual([e["role"] for e in seen["entries"]], [capture.ROLE_DIRECT])
        self.assertEqual(seen["entries"][0]["decided_by"], "person:alice")
        self.assertEqual(seen["entries"][0]["recorded_by"], "agent:codex")

    def test_read_back_must_match(self):
        read_line = capture.read_line_strict

        def changed(client, loc):
            return dict(read_line(client, loc), provenance="inferred")

        with patch.object(capture, "read_line_strict", changed):
            with self.assertRaisesRegex(capture.replay.Stop, "differs"):
                self.offer(accept)
        self.assertEqual(self.counts["saved"], 0)
        self.assertEqual(self.offer()[1], [])

    def test_read_back_future_effective_line_is_rejected(self):
        read_line = capture.read_line_strict

        def future_valid(client, loc):
            return dict(read_line(client, loc), valid={"from": "2099-01-01"})

        with patch.object(capture, "read_line_strict", future_valid):
            with self.assertRaisesRegex(capture.replay.Stop, "not current"):
                self.offer(accept)
        self.assertEqual(self.counts["saved"], 0)

    def test_read_back_nested_cut_observation_is_rejected(self):
        real_call = capture.replay.Client.call_when_ready

        def cut_read_back(client, tool, **args):
            ok, body = real_call(client, tool, **args)
            if tool == "read" and ok and args.get("lines") and body.get("lines"):
                cut_lines = [dict(body["lines"][0], cut=True)]
                body = dict(body, lines=cut_lines)
            return ok, body

        with patch.object(capture.replay.Client, "call_when_ready", cut_read_back):
            with self.assertRaisesRegex(capture.replay.Incomplete, "cut"):
                self.offer(accept)
        self.assertEqual(self.counts["saved"], 0)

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
        read_line = capture.read_line_strict

        def changed(client, loc):
            return dict(read_line(client, loc), write_id="000000000000.2")

        with patch.object(capture, "read_line_strict", changed):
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
        read_line = capture.read_line_strict

        def undated(client, loc):
            line = read_line(client, loc)
            del line["date"]
            return line

        with patch.object(capture, "read_line_strict", undated):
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
        for response in ("dismiss", "", "yes", "I saw this", EOFError(), KeyboardInterrupt()):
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

        capture.offer(
            BINARY, self.root, self.counts, enabled_project="juniper", handoff=True,
            decision=capture.REHEARSAL, ask=concurrent_save,
        )
        self.assertEqual(self.counts["saved"], 1)
        self.assertIn(EDIT, self.disk()[NOTE])
        self.assertEqual(self.disk()[NOTE].count("- [decision]"), 1)

    def test_note_created_after_last_check(self):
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

    # ---- assistant proposals (sourced under sources/, supporting proposer + wording)

    def test_assistant_proposal_requires_verified_supporting_source(self):
        # Without a source file under sources/, proposal capture fails closed.
        with self.assertRaisesRegex(capture.replay.Stop, "No source"):
            self.offer(accept_proposal, proposal=capture.PROPOSAL)

        self.seed_source()
        # Citing m2 ("person:alice: I saw this.") contradicts proposer and wording.
        with self.assertRaisesRegex(capture.replay.Stop, "does not attribute this proposal wording"):
            self.offer(accept_proposal, proposal=replace(capture.PROPOSAL, source_at="m2"))

        # Missing message anchor in an existing source fails closed.
        missing_at = replace(capture.PROPOSAL, source_at="m99")
        with self.assertRaisesRegex(capture.replay.Stop, "exactly one line starting with m99"):
            self.offer(accept_proposal, proposal=missing_at)

        # Citing a derived note instead of sources/ fails closed.
        self.offer(accept, decision=capture.OwnerDecision("juniper", "other-topic", "Some note"))
        derived_ref = replace(capture.PROPOSAL, source_title="decisions/juniper/other-topic.md")
        with self.assertRaisesRegex(capture.replay.Stop, "not under sources/"):
            self.offer(accept_proposal, proposal=derived_ref)

    def test_assistant_proposal_preview_and_save_counts_zero_decisions(self):
        self.seed_source()
        result, prompts = self.offer(accept_proposal, proposal=capture.PROPOSAL)
        self.assertEqual(len(prompts), 1)
        lines = prompts[0].splitlines()[:-1]
        self.assertEqual(lines[:6], [
            "Save this assistant proposal (NOT a decision)?",
            "  The Juniper rollback rehearsal is on Tuesday",
            "  Role: assistant proposal (records an unapproved suggestion; not a human decision)",
            "  Attribution: proposed by agent:codex; recorded by person:alice > agent:codex (not chosen by person:alice)",
            "  Destination: person/alice / decisions/juniper/rollback-rehearsal.md (new note)",
            "  Category: proposal",
        ])
        self.assertRegex(
            lines[6],
            r"^  Source: sources/juniper-handoff\.md @m1 \(sha256:[0-9a-f]{12}\): "
            r"m1 agent:codex: Proposed: The Juniper rollback rehearsal is on Tuesday\.$",
        )
        self.assertEqual(lines[7], "  Uncertainty: hunch")
        self.assertIn("person/alice decisions/juniper/rollback-rehearsal.md line 12", result)
        self.assertEqual(self.counts, {"shown": 1, "accepted": 1, "saved": 1})

        # Recorded proposal uses src:[[...]] @m1 and NEVER claims owner fiat.
        disk_text = self.disk()[NOTE]
        self.assertIn("src:[[Juniper handoff]] @m1", disk_text)
        self.assertNotIn("owner fiat", disk_text)
        self.assertNotIn("unsourced", disk_text)

        seen = self.inspect()
        self.assertEqual(seen["status"], "recorded")
        self.assertEqual(seen["decisions"], 0)
        self.assertEqual(seen["direct_choices"], 0)
        self.assertEqual(seen["adopted_proposals"], 0)
        self.assertEqual(seen["assistant_proposals"], 1)
        self.assertEqual(seen["unknown"], 0)
        entry = seen["entries"][0]
        self.assertEqual(entry["role"], capture.ROLE_PROPOSAL)
        self.assertEqual(entry["text"], capture.PROPOSAL.text)
        self.assertEqual(entry["proposed_by"], "agent:codex")
        self.assertEqual(entry["source_title"], capture.PROPOSAL_SOURCE_TITLE)
        self.assertEqual(entry["source_at"], capture.PROPOSAL_SOURCE_AT)
        self.assertIsNone(entry["unsourced"])
        self.assertIsNone(entry["decided_by"])
        self.assertEqual(entry["adopted_by"], [])

        # Repeating the exact same proposal shows no new prompt.
        again, again_prompts = self.offer(proposal=capture.PROPOSAL)
        self.assertEqual(again_prompts, [])
        self.assertIn("Already at", again)

    def test_mixed_case_agent_identity_handling(self):
        # AGENT_RE, source_supports_proposal, proposal_metadata and classify_note
        # all accept contract-valid mixed-case agent identities (eval/mcp.py AGENT_IDENTITY).
        quote = f"m1 agent:codexA: Proposed: {capture.PROPOSAL.text}."
        self.assertTrue(
            capture.source_supports_proposal(
                quote, source_at="m1", proposed_by="agent:codexA", text=capture.PROPOSAL.text,
            )
        )
        prop_raw = (
            f"- [proposal] {capture.PROPOSAL.text} #hunch (by:codexA@121ada94 2026-12-29) "
            f"src:[[{capture.PROPOSAL_SOURCE_TITLE}]] @m1 (2026-12-29)"
        )
        pid = capture.hashlib.sha256(prop_raw.removeprefix("- ").encode()).hexdigest()[:12]
        adopt_raw = (
            f"- [decision] {capture.PROPOSAL.text} [[juniper rollback-rehearsal#^{pid}]] "
            f"#stated (by:codexA@121ada94 2026-12-29) "
            f"(unsourced - owner fiat, {capture.ADOPTION_SOURCE}) (2026-12-29)"
        )
        aid = capture.hashlib.sha256(adopt_raw.removeprefix("- ").encode()).hexdigest()[:12]
        note_path = "decisions/juniper/rollback-rehearsal.md"
        note_text = [
            "---", "title: juniper rollback-rehearsal", "---",
            prop_raw, adopt_raw,
        ]
        author = {
            "origin": "record", "kind": "ai", "actor": "agent:codexA",
            "id": "121ada94", "chain": ["person:alice", "agent:codexA"],
        }
        note_data = {
            "vault": capture.VAULT, "note": note_path, "checksum": "sha256:" + "0" * 64,
            "text": note_text,
            "lines": [
                {
                    "loc": {"vault": capture.VAULT, "note": note_path, "lines": [4, 4], "line_id": pid},
                    "category": "proposal", "provenance": "hunch", "author": author,
                    "written": "2026-12-29", "date": "2026-12-29",
                    "sources": [{"target": capture.PROPOSAL_SOURCE_TITLE, "at": "m1", "resolved": True}],
                    "valid": {"from": "2026-12-29"},
                },
                {
                    "loc": {"vault": capture.VAULT, "note": note_path, "lines": [5, 5], "line_id": aid},
                    "category": "decision", "provenance": "stated", "author": author,
                    "written": "2026-12-29", "date": "2026-12-29",
                    "sources": [], "unsourced": capture.ADOPTION_SOURCE,
                    "valid": {"from": "2026-12-29"},
                },
            ],
        }
        edges = [{
            "kind": "relation", "name": "mentions",
            "from": {"vault": capture.VAULT, "note": note_path, "line_id": aid,
                     "checksum": note_data["checksum"]},
            "to": {"vault": capture.VAULT, "note": note_path, "line_id": pid,
                   "checksum": note_data["checksum"]},
        }]
        title_ok, entries = capture.classify_note(note_data, edges, expected_title="juniper rollback-rehearsal")
        self.assertTrue(title_ok)
        self.assertEqual([e["role"] for e in entries], [capture.ROLE_PROPOSAL, capture.ROLE_ADOPTION])
        self.assertEqual(entries[0]["proposed_by"], "agent:codexA")
        record = capture.ProposalRecord(
            vault=capture.VAULT, note=note_path, title="juniper rollback-rehearsal",
            line=4, line_id=pid, text=capture.PROPOSAL.text, author=author,
            source_title=capture.PROPOSAL_SOURCE_TITLE, source_at="m1",
            written="2026-12-29", date="2026-12-29",
        )
        self.assertEqual(capture.proposal_metadata(record)[4], "agent:codexA")

    def test_ambiguous_acknowledgements_cannot_save_or_adopt(self):
        self.seed_source()
        ambiguous = (
            "I saw this", "seen", "noted", "ok", "okay", "thanks", "got it",
            "yes", "looks good", "save", "propose", "adopt", "dismiss", "",
        )
        for reply in ambiguous:
            result, _ = self.offer(reply, proposal=capture.PROPOSAL)
            self.assertEqual(result, "Skipped.")
        self.assertEqual(list(self.disk()), [SOURCE_FILE])
        self.assertEqual(self.inspect()["status"], "missing")
        self.assertEqual(self.inspect()["decisions"], 0)

        self.offer(accept_proposal, proposal=capture.PROPOSAL)
        pid = self.inspect()["entries"][0]["line_id"]
        disk_before = self.disk()
        for reply in ambiguous:
            result, _ = self.offer(
                reply,
                adoption=capture.ProposalAdoption("juniper", "rollback-rehearsal", pid),
            )
            self.assertEqual(result, "Skipped.")
        self.assertEqual(self.disk(), disk_before)
        seen = self.inspect()
        self.assertEqual(seen["status"], "recorded")
        self.assertEqual(seen["decisions"], 0)
        self.assertEqual(seen["assistant_proposals"], 1)
        self.assertEqual([e["role"] for e in seen["entries"]], [capture.ROLE_PROPOSAL])

    def test_explicit_subsequent_adoption_preserves_original_proposal_and_survives_rebuild(self):
        self.seed_source()
        self.offer(accept_proposal, proposal=capture.PROPOSAL)
        before = self.inspect()
        pid = before["entries"][0]["line_id"]
        rev = before["checksum"][:19]
        original_line = self.disk()[NOTE].splitlines()[-1]

        result, prompts = self.offer(
            accept_adoption,
            adoption=capture.ProposalAdoption("juniper", "rollback-rehearsal", pid),
        )
        self.assertEqual(len(prompts), 1)
        lines = prompts[0].splitlines()[:-1]
        self.assertEqual(lines[:4], [
            "Adopt this assistant proposal as your decision?",
            "  The Juniper rollback rehearsal is on Tuesday",
            f"  Role: explicit adoption (records a human decision; preserves original proposal #^{pid} as a proposal)",
            f"  Original proposal: proposed by agent:codex (hunch, src:[[Juniper handoff]] @m1) "
            f"at person/alice / decisions/juniper/rollback-rehearsal.md line 12 #^{pid}",
        ])
        self.assertRegex(
            lines[4],
            r"^  Proposal source: sources/juniper-handoff\.md @m1 \(sha256:[0-9a-f]{12}\): "
            r"m1 agent:codex: Proposed: The Juniper rollback rehearsal is on Tuesday\.$",
        )
        self.assertEqual(lines[5:], [
            "  Attribution: adopted by person:alice; recorded by person:alice > agent:codex",
            f"  Destination: person/alice / decisions/juniper/rollback-rehearsal.md (revision {rev})",
            "  Category: decision",
            "  Source: unsourced (user adopted assistant proposal, during review)",
            "  Uncertainty: stated",
        ])
        self.assertIn("person/alice decisions/juniper/rollback-rehearsal.md line 13", result)

        disk_lines = self.disk()[NOTE].splitlines()
        self.assertEqual(disk_lines[-2], original_line)
        self.assertIn(f"[[juniper rollback-rehearsal#^{pid}]]", disk_lines[-1])

        after = self.inspect()
        self.assertEqual(after["status"], "recorded")
        self.assertEqual(after["decisions"], 1)
        self.assertEqual(after["direct_choices"], 0)
        self.assertEqual(after["adopted_proposals"], 1)
        self.assertEqual(after["assistant_proposals"], 1)
        self.assertEqual(after["unknown"], 0)
        self.assertEqual([e["role"] for e in after["entries"]], [capture.ROLE_PROPOSAL, capture.ROLE_ADOPTION])
        self.assertEqual(after["entries"][0]["line_id"], pid)
        self.assertEqual(after["entries"][0]["adopted_by"], [after["entries"][1]["line_id"]])
        self.assertEqual(after["entries"][1]["adopted_from"], pid)
        self.assertEqual(after["entries"][1]["proposed_by"], "agent:codex")
        self.assertEqual(after["entries"][1]["decided_by"], "person:alice")

        # Delete and rebuild <root>/index, and confirm identical read-back.
        capture._rebuild_index(BINARY, self.root)
        rebuilt = self.inspect()
        self.assertEqual(rebuilt, after)

        # Subsequent handoffs do not prompt or write a second decision.
        self.assertEqual(self.offer(decision=capture.REHEARSAL)[1], [])
        self.assertEqual(self.offer(proposal=capture.PROPOSAL)[1], [])
        self.assertEqual(
            self.offer(adoption=capture.ProposalAdoption("juniper", "rollback-rehearsal", pid))[1],
            [],
        )

    def test_adoption_blocks_if_proposal_source_was_withdrawn_or_changed(self):
        self.seed_source()
        self.offer(accept_proposal, proposal=capture.PROPOSAL)
        pid = self.inspect()["entries"][0]["line_id"]
        adoption = capture.ProposalAdoption("juniper", "rollback-rehearsal", pid)

        # Replace m1 with a withdrawal and sync without touching the destination note.
        self.seed_source(
            content="# Juniper handoff\n\nm1 agent:codex: Withdrew the Tuesday suggestion.\n"
        )
        with self.assertRaisesRegex(capture.replay.Stop, "does not attribute this proposal wording"):
            self.offer(accept_adoption, adoption=adoption)
        self.assertEqual(self.inspect()["decisions"], 0)

        # Restore m1, start adoption review, then withdraw m1 while the prompt is open.
        self.seed_source()

        def withdraw_during_review(prompt):
            self.seed_source(
                content="# Juniper handoff\n\nm1 agent:codex: Withdrew the Tuesday suggestion.\n"
            )
            return accept_adoption(prompt)

        with self.assertRaisesRegex(capture.replay.Stop, "does not attribute this proposal wording"):
            self.offer(withdraw_during_review, adoption=adoption)
        self.assertEqual(self.inspect()["decisions"], 0)

    def test_direct_human_adoption_of_assistant_proposal(self):
        self.seed_source()
        self.offer(accept_proposal, proposal=capture.PROPOSAL)
        pid = self.inspect()["entries"][0]["line_id"]
        _, prompts = self.offer(
            accept_adoption,
            adoption=capture.ProposalAdoption("juniper", "rollback-rehearsal", pid),
            chain=["person:alice"],
        )
        self.assertIn("Attribution: adopted by person:alice; recorded by person:alice", prompts[0])
        seen = self.inspect(chain=["person:alice"])
        self.assertEqual(seen["decisions"], 1)
        self.assertEqual(seen["adopted_proposals"], 1)
        self.assertEqual(seen["entries"][0]["author"]["kind"], "ai")
        self.assertEqual(seen["entries"][1]["author"]["kind"], "human")
        self.assertEqual(seen["entries"][1]["author"]["chain"], ["person:alice"])

    def test_edited_proposal_unsupported_by_source_is_rejected_and_never_becomes_decision(self):
        self.seed_source()
        # Editing Tuesday to Wednesday against m1 (Tuesday) cancels without saving
        # either a misattributed proposal or a decision.
        result, prompts = self.offer("edit", WEDNESDAY, proposal=capture.PROPOSAL)
        self.assertEqual(result, "Skipped.")
        self.assertEqual(len(prompts), 2)  # initial preview + edit prompt; no second preview
        self.assertEqual(list(self.disk()), [SOURCE_FILE])
        self.assertEqual(self.inspect()["status"], "missing")
        self.assertEqual(self.inspect()["decisions"], 0)
        self.assertEqual(self.inspect()["assistant_proposals"], 0)

    def test_edit_after_adoption_preview_cancels_adoption_and_requires_fresh_direct_confirmation(self):
        self.seed_source()
        self.offer(accept_proposal, proposal=capture.PROPOSAL)
        pid = self.inspect()["entries"][0]["line_id"]
        adoption = capture.ProposalAdoption("juniper", "rollback-rehearsal", pid)

        stale = []

        def edit_with_capture(prompt):
            stale.append(accept_adoption(prompt))
            return "edit"

        self.offer(edit_with_capture, WEDNESDAY, lambda _: stale[0], adoption=adoption)
        self.offer("edit", WEDNESDAY, "I saw this", adoption=adoption)
        self.assertEqual(self.inspect()["decisions"], 0)
        self.assertEqual(self.inspect()["assistant_proposals"], 1)

        _, prompts = self.offer("edit", WEDNESDAY, accept, adoption=adoption)
        self.assertIn("Save this direct user decision?", prompts[-1])
        self.assertIn(f"editing cancelled adoption of proposal #^{pid}", prompts[-1])
        self.assertIn("Type save 2-", prompts[-1])

        seen = self.inspect()
        self.assertEqual(seen["status"], "recorded")
        self.assertEqual(seen["decisions"], 1)
        self.assertEqual(seen["direct_choices"], 1)
        self.assertEqual(seen["adopted_proposals"], 0)
        self.assertEqual(seen["assistant_proposals"], 1)
        self.assertEqual([e["role"] for e in seen["entries"]], [capture.ROLE_PROPOSAL, capture.ROLE_DIRECT])
        self.assertEqual(seen["entries"][0]["text"], capture.PROPOSAL.text)
        self.assertEqual(seen["entries"][0]["adopted_by"], [])
        self.assertEqual(seen["entries"][1]["text"], WEDNESDAY)
        self.assertIsNone(seen["entries"][1]["adopted_from"])

    # ---- confirmation bindings, launch pinning and race safety

    def test_confirmation_binding_rejects_mismatched_text_or_destination(self):
        note, title = capture.topic_note("juniper", "rollback-rehearsal")
        launch = capture.launch_binding(BINARY, self.root)
        response, approval = capture.review(
            note,
            capture.REHEARSAL.text,
            lambda p: accept(p),
            launch=launch,
            role=capture.ROLE_DIRECT,
            chain=capture.CHAIN,
            vault=capture.VAULT,
        )
        self.assertEqual(response, "accepted")
        self.assertIsNotNone(approval)

        with self.assertRaisesRegex(capture.replay.Stop, "binding"):
            capture.commit_approval(
                BINARY, self.root, self.counts,
                replace(approval, text=WEDNESDAY),
                title=title, expected_note=note,
            )
        with self.assertRaisesRegex(capture.replay.Stop, "destination note"):
            capture.commit_approval(
                BINARY, self.root, self.counts,
                approval,
                title=title, expected_note="decisions/juniper/other.md",
            )
        with self.assertRaisesRegex(capture.replay.Stop, "destination vault"):
            capture.commit_approval(
                BINARY, self.root, self.counts,
                replace(approval, vault="org"),
                title=title, expected_note=note,
            )
        with self.assertRaisesRegex(capture.replay.Stop, "attribution chain"):
            capture.commit_approval(
                BINARY, self.root, self.counts,
                approval,
                title=title, chain=["person:alice"], expected_note=note,
            )
        with self.assertRaisesRegex(capture.replay.Stop, "title"):
            capture.commit_approval(
                BINARY, self.root, self.counts,
                approval,
                title="juniper unrelated", expected_note=note,
            )
        with self.assertRaisesRegex(capture.replay.Stop, "source evidence|binding"):
            capture.commit_approval(
                BINARY, self.root, self.counts,
                replace(approval, role=capture.ROLE_PROPOSAL),
                title=title, expected_note=note,
            )
        self.assertEqual(self.disk(), {})

    def test_offer_rejects_mismatched_argument_types(self):
        with patch.object(capture.replay, "Client", side_effect=AssertionError("contacted server")):
            with self.assertRaisesRegex(TypeError, "OwnerDecision"):
                self.offer(accept, decision=capture.PROPOSAL)
            with self.assertRaisesRegex(TypeError, "AssistantProposal"):
                self.offer(accept_proposal, proposal=capture.REHEARSAL)
            with self.assertRaisesRegex(TypeError, "ProposalAdoption"):
                self.offer(accept_adoption, adoption=capture.PROPOSAL)

    def test_adoption_rejects_source_citation_mismatch_between_proposal_and_evidence(self):
        self.seed_source()
        self.offer(accept_proposal, proposal=capture.PROPOSAL)
        before = self.inspect()
        entry = before["entries"][0]
        note, title = capture.topic_note("juniper", "rollback-rehearsal")
        launch = capture.launch_binding(BINARY, self.root)

        # Withdraw m1 and add m3 with the original proposal text.
        self.seed_source(
            content=(
                "# Juniper handoff\n\n"
                "m1 agent:codex: Withdrew the Tuesday suggestion.\n"
                f"m3 agent:codex: Proposed: {entry['text']}.\n"
            )
        )
        with capture.replay.Client(BINARY, self.root, capture.CHAIN) as client:
            client.identify(capture.CHAIN)
            m3_source = capture.read_source_strict(
                client, capture.VAULT, capture.PROPOSAL_SOURCE_TITLE, "m3",
                proposed_by="agent:codex", text=entry["text"],
            )
        m1_proposal = capture.ProposalRecord(
            vault=capture.VAULT, note=note, title=title,
            line=entry["line"], line_id=entry["line_id"], text=entry["text"],
            author=entry["author"], source_title=entry["source_title"],
            source_at="m1", written=entry["written"], date=entry["date"],
        )
        with self.assertRaisesRegex(ValueError, "proposal citation"):
            capture.review(
                note, entry["text"], accept_adoption, launch=launch,
                role=capture.ROLE_ADOPTION, chain=capture.CHAIN, vault=capture.VAULT,
                expected_checksum=before["checksum"], proposal=m1_proposal, source=m3_source,
            )
        code = "adopt 1-cafe"
        meta = capture.proposal_metadata(m1_proposal)
        src_ev = capture.source_tuple(m3_source)
        mismatched_approval = capture.Approval(
            launch=launch, chain=tuple(capture.CHAIN), role=capture.ROLE_ADOPTION,
            vault=capture.VAULT, note=note, text=entry["text"],
            expected_checksum=before["checksum"], proposal_id=entry["line_id"],
            proposal_meta=meta, source_evidence=src_ev, confirm_code=code,
            binding=capture.confirmation_binding(
                launch, capture.CHAIN, capture.ROLE_ADOPTION, capture.VAULT,
                note, entry["text"], before["checksum"], entry["line_id"], meta, src_ev, code,
            ),
        )
        with self.assertRaisesRegex(capture.replay.Stop, "proposal citation"):
            capture.commit_approval(
                BINARY, self.root, self.counts, mismatched_approval, title=title, expected_note=note,
            )
        self.assertEqual(self.inspect()["decisions"], 0)

    def test_removing_proposal_source_after_adoption_reports_unavailable_not_zero(self):
        self.seed_source()
        self.offer(accept_proposal, proposal=capture.PROPOSAL)
        pid = self.inspect()["entries"][0]["line_id"]
        self.offer(
            accept_adoption,
            adoption=capture.ProposalAdoption("juniper", "rollback-rehearsal", pid),
        )
        self.assertEqual(self.inspect()["decisions"], 1)

        # Delete the cited source file and rebuild the index.
        os.unlink(os.path.join(self.root, "vaults", SOURCE_FILE))
        capture._rebuild_index(BINARY, self.root)

        seen = self.inspect()
        self.assertEqual(seen["status"], "unavailable")
        self.assertIsNone(seen["decisions"])
        self.assertIsNone(seen["entries"])

    def test_source_withdrawal_after_duplicate_search_is_caught(self):
        self.seed_source()
        self.offer(accept_proposal, proposal=capture.PROPOSAL)
        pid = self.inspect()["entries"][0]["line_id"]
        adoption = capture.ProposalAdoption("juniper", "rollback-rehearsal", pid)

        real_find_dup = capture.find_duplicate

        def withdraw_after_dup(client, vault, line):
            res = real_find_dup(client, vault, line)
            source_path = os.path.join(self.root, "vaults", SOURCE_FILE)
            with open(source_path, "w", encoding="utf-8") as f:
                f.write("# Juniper handoff\n\nm1 agent:codex: Withdrew the Tuesday suggestion.\n")
            return res

        with patch.object(capture, "find_duplicate", withdraw_after_dup):
            with self.assertRaisesRegex(capture.replay.Stop, "does not attribute this proposal wording"):
                self.offer(accept_adoption, adoption=adoption)
        self.assertEqual(self.counts["saved"], 1)  # only the proposal; adoption did not land
        self.assertEqual(self.inspect()["decisions"], 0)

    def test_append_reply_contract_cut_and_revision_consistency(self):
        real_call = capture.replay.Client.call

        # 1. Missing checksum in append result.
        def drop_checksum(client, tool, **args):
            ok, body = real_call(client, tool, **args)
            if tool == "note_append" and ok:
                body = dict(body)
                body.pop("checksum", None)
            return ok, body

        with patch.object(capture.replay.Client, "call", drop_checksum):
            with self.assertRaisesRegex(capture.replay.Stop, "contract"):
                self.offer(accept)
        self.assertEqual(self.counts["saved"], 0)

        # 2. Nested cut=True on written[0] in append result.
        with tempfile.TemporaryDirectory() as tmp:
            root2 = os.path.join(tmp, "cut-append")
            capture._init_disposable_root(BINARY, root2)
            counts2 = Counter()

            def cut_written(client, tool, **args):
                ok, body = real_call(client, tool, **args)
                if tool == "note_append" and ok:
                    body = dict(body, written=[dict(body["written"][0], cut=True)])
                return ok, body

            with patch.object(capture.replay.Client, "call", cut_written):
                with self.assertRaisesRegex(capture.replay.Stop, "cut"):
                    capture.offer(
                        BINARY, root2, counts2, decision=capture.REHEARSAL,
                        enabled_project="juniper", handoff=True, ask=accept,
                    )
            self.assertEqual(counts2["saved"], 0)

        # 3. Adoption read-back with mismatched revisions between adoption and original proposal.
        with tempfile.TemporaryDirectory() as tmp:
            root3 = os.path.join(tmp, "rev-mismatch")
            capture._init_disposable_root(BINARY, root3, with_proposal_source=True)
            counts3 = Counter()
            capture.offer(
                BINARY, root3, counts3, proposal=capture.PROPOSAL,
                enabled_project="juniper", handoff=True, ask=accept_proposal,
            )
            pid = capture.inspect_topic(BINARY, root3, "juniper", "rollback-rehearsal")["entries"][0]["line_id"]
            real_read_line = capture.read_line_strict
            calls = []

            def skew_orig_revision(client, loc):
                res = real_read_line(client, loc)
                calls.append(loc["line_id"])
                if loc["line_id"] == pid:
                    skewed_loc = dict(res["loc"], checksum="sha256:" + "f" * 64)
                    res = dict(res, loc=skewed_loc)
                return res

            with patch.object(capture, "read_line_strict", skew_orig_revision):
                with self.assertRaisesRegex(capture.replay.Stop, "same revision"):
                    capture.offer(
                        BINARY, root3, counts3,
                        adoption=capture.ProposalAdoption("juniper", "rollback-rehearsal", pid),
                        enabled_project="juniper", handoff=True, ask=accept_adoption,
                    )
            self.assertEqual(counts3["saved"], 1)  # only the proposal counted as saved

    def test_missing_observation_loc_lines_raises_incomplete_not_keyerror(self):
        self.offer(accept)
        real_call = capture.replay.Client.call_when_ready

        def drop_obs_lines(client, tool, **args):
            ok, body = real_call(client, tool, **args)
            if tool == "read" and ok and isinstance(body, dict) and body.get("lines"):
                obs = dict(body["lines"][0])
                obs_loc = dict(obs["loc"])
                obs_loc.pop("lines", None)
                obs["loc"] = obs_loc
                body = dict(body, lines=[obs])
            return ok, body

        with patch.object(capture.replay.Client, "call_when_ready", drop_obs_lines):
            seen = self.inspect()
            self.assertEqual(seen["status"], "unavailable")
            self.assertIsNone(seen["decisions"])
            with self.assertRaisesRegex(capture.replay.Incomplete, "line span"):
                self.offer(accept, decision=capture.OwnerDecision("juniper", "rollback-rehearsal", WEDNESDAY))

    def test_adoption_binding_rejects_mismatched_original_proposer_note_and_source_quote(self):
        self.seed_source()
        self.offer(accept_proposal, proposal=capture.PROPOSAL)
        before = self.inspect()
        entry = before["entries"][0]
        note, title = capture.topic_note("juniper", "rollback-rehearsal")
        launch = capture.launch_binding(BINARY, self.root)
        with capture.replay.Client(BINARY, self.root, capture.CHAIN) as client:
            client.identify(capture.CHAIN)
            real_source = capture.read_source_strict(
                client, capture.VAULT, entry["source_title"], entry["source_at"],
                proposed_by="agent:codex", text=entry["text"],
            )

        # 1. Wrong displayed proposer (`agent:other`).
        wrong_proposer_record = capture.ProposalRecord(
            vault=capture.VAULT,
            note=note,
            title=title,
            line=entry["line"],
            line_id=entry["line_id"],
            text=entry["text"],
            author={"actor": "agent:other", "id": entry["author"]["id"]},
            source_title=entry["source_title"],
            source_at=entry["source_at"],
            written=entry["written"],
            date=entry["date"],
        )
        other_source = replace(
            real_source,
            quote=f"m1 agent:other: Proposed: {entry['text']}.",
        )
        response, approval = capture.review(
            note,
            entry["text"],
            accept_adoption,
            launch=launch,
            role=capture.ROLE_ADOPTION,
            chain=capture.CHAIN,
            vault=capture.VAULT,
            expected_checksum=before["checksum"],
            proposal=wrong_proposer_record,
            source=other_source,
        )
        self.assertEqual(response, "accepted")
        with self.assertRaisesRegex(capture.replay.Stop, "attribution or location"):
            capture.commit_approval(
                BINARY, self.root, self.counts, approval, title=title, expected_note=note,
            )

        # 2. Wrong displayed original note path (`decisions/juniper/other.md`).
        wrong_note_record = capture.ProposalRecord(
            vault=capture.VAULT,
            note="decisions/juniper/other.md",
            title=title,
            line=entry["line"],
            line_id=entry["line_id"],
            text=entry["text"],
            author=entry["author"],
            source_title=entry["source_title"],
            source_at=entry["source_at"],
            written=entry["written"],
            date=entry["date"],
        )
        response, approval_wrong_note = capture.review(
            note,
            entry["text"],
            accept_adoption,
            launch=launch,
            role=capture.ROLE_ADOPTION,
            chain=capture.CHAIN,
            vault=capture.VAULT,
            expected_checksum=before["checksum"],
            proposal=wrong_note_record,
            source=real_source,
        )
        self.assertEqual(response, "accepted")
        with self.assertRaisesRegex(capture.replay.Stop, "destination or ID"):
            capture.commit_approval(
                BINARY, self.root, self.counts, approval_wrong_note, title=title, expected_note=note,
            )

        # 3. Genuine source checksum but substituted displayed quotation on a proposal preview.
        substituted_quote = replace(
            real_source,
            quote=f"m1 agent:codex: Proposal: {entry['text']}",  # differs from real quote
        )
        response, approval_bad_quote = capture.review(
            "decisions/juniper/other.md",
            entry["text"],
            accept_proposal,
            launch=launch,
            role=capture.ROLE_PROPOSAL,
            chain=capture.CHAIN,
            vault=capture.VAULT,
            source=substituted_quote,
        )
        self.assertEqual(response, "accepted")
        with self.assertRaisesRegex(capture.replay.Stop, "displayed preview"):
            capture.commit_approval(
                BINARY, self.root, self.counts, approval_bad_quote,
                title="juniper other", expected_note="decisions/juniper/other.md",
            )
        self.assertEqual(self.inspect()["decisions"], 0)

    def test_confirmation_cannot_write_to_swapped_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root_b = os.path.join(tmp, "root-b")
            moved_a = os.path.join(tmp, "root-a-moved")
            capture._init_disposable_root(BINARY, root_b)

            def swap_root(prompt):
                os.rename(self.root, moved_a)
                os.rename(root_b, self.root)
                return accept(prompt)

            with self.assertRaisesRegex(capture.replay.Stop, "memory root"):
                self.offer(swap_root)
            self.assertEqual(self.disk(), {})
            self.assertEqual(capture.replay.on_disk(moved_a), {})

    def test_symlink_dotdot_root_redirect_is_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            dir_b = os.path.join(tmp, "b")
            dir_c = os.path.join(tmp, "c")
            os.makedirs(os.path.join(dir_b, "sub"))
            os.makedirs(os.path.join(dir_c, "sub"))
            mem_b = os.path.join(dir_b, "memory")
            mem_c = os.path.join(dir_c, "memory")
            capture._init_disposable_root(BINARY, mem_b)
            capture._init_disposable_root(BINARY, mem_c)

            alias = os.path.join(tmp, "alias")
            os.symlink(os.path.join(dir_b, "sub"), alias)
            dotdot_root = os.path.join(alias, "..", "memory")

            def redirect_alias(prompt):
                os.unlink(alias)
                os.symlink(os.path.join(dir_c, "sub"), alias)
                return accept(prompt)

            with self.assertRaisesRegex(capture.replay.Stop, "memory root"):
                capture.offer(
                    BINARY, dotdot_root, self.counts,
                    decision=capture.REHEARSAL, enabled_project="juniper", handoff=True,
                    ask=redirect_alias,
                )
            self.assertEqual(capture.replay.on_disk(mem_b), {})
            self.assertEqual(capture.replay.on_disk(mem_c), {})

    def test_find_binary_resolves_symlink_before_dotdot(self):
        with tempfile.TemporaryDirectory() as tmp:
            dir_b = os.path.join(tmp, "b")
            os.makedirs(os.path.join(dir_b, "sub"))
            bin_b = os.path.join(dir_b, "exograph")
            bin_sibling = os.path.join(tmp, "exograph")
            for p in (bin_b, bin_sibling):
                with open(p, "wb") as f:
                    f.write(b"#!/bin/sh\n")
            alias = os.path.join(tmp, "alias")
            os.symlink(os.path.join(dir_b, "sub"), alias)
            resolved = capture.find_binary(os.path.join(alias, "..", "exograph"))
            self.assertEqual(resolved, os.path.realpath(bin_b))

    def test_mutable_chain_cannot_change_attribution_during_review(self):
        mutable_chain = ["person:alice", "agent:codex"]

        def mutate_chain(prompt):
            mutable_chain.pop()
            return accept(prompt)

        _, prompts = self.offer(mutate_chain, chain=mutable_chain)
        self.assertIn("recorded by person:alice > agent:codex", prompts[0])
        seen = self.inspect()
        self.assertEqual(seen["entries"][0]["author"]["chain"], ["person:alice", "agent:codex"])

    def test_adoption_requires_existing_checksum_and_never_creates_note(self):
        note, title = capture.topic_note("juniper", "rollback-rehearsal")
        launch = capture.launch_binding(BINARY, self.root)
        fake_proposal = capture.ProposalRecord(
            vault=capture.VAULT,
            note=note,
            title=title,
            line=12,
            line_id="0123456789ab",
            text=capture.PROPOSAL.text,
            author={"actor": "agent:codex", "id": "70f0e60b"},
            source_title=capture.PROPOSAL_SOURCE_TITLE,
            source_at=capture.PROPOSAL_SOURCE_AT,
            written="2026-12-29",
            date="2026-12-29",
        )
        fake_source = capture.SourceEvidence(
            title=capture.PROPOSAL_SOURCE_TITLE,
            path=capture.PROPOSAL_SOURCE_PATH,
            at=capture.PROPOSAL_SOURCE_AT,
            checksum="sha256:" + "0" * 64,
            quote=f"m1 agent:codex: Proposed: {capture.PROPOSAL.text}.",
        )
        with self.assertRaisesRegex(ValueError, "checksum"):
            capture.review(
                note,
                capture.PROPOSAL.text,
                accept_adoption,
                launch=launch,
                role=capture.ROLE_ADOPTION,
                chain=capture.CHAIN,
                vault=capture.VAULT,
                expected_checksum=None,
                proposal=fake_proposal,
                source=fake_source,
            )
        code = "adopt 1-beef"
        meta = capture.proposal_metadata(fake_proposal)
        src_ev = capture.source_tuple(fake_source)
        bad_approval = capture.Approval(
            launch=launch,
            chain=tuple(capture.CHAIN),
            role=capture.ROLE_ADOPTION,
            vault=capture.VAULT,
            note=note,
            text=capture.PROPOSAL.text,
            expected_checksum=None,
            proposal_id="0123456789ab",
            proposal_meta=meta,
            source_evidence=src_ev,
            confirm_code=code,
            binding=capture.confirmation_binding(
                launch, capture.CHAIN, capture.ROLE_ADOPTION, capture.VAULT,
                note, capture.PROPOSAL.text, None, "0123456789ab", meta, src_ev, code,
            ),
        )
        with self.assertRaisesRegex(capture.replay.Stop, "checksum"):
            capture.commit_approval(
                BINARY, self.root, self.counts, bad_approval, title=title, expected_note=note,
            )
        self.assertEqual(self.disk(), {})

    def test_incomplete_observation_list_and_omitted_text_lines_fail_closed(self):
        self.seed_source()
        self.offer(accept_proposal, proposal=capture.PROPOSAL)
        pid = self.inspect()["entries"][0]["line_id"]
        self.offer(
            accept_adoption,
            adoption=capture.ProposalAdoption("juniper", "rollback-rehearsal", pid),
        )
        real_call = capture.replay.Client.call_when_ready

        # Case 1: decision dropped from `lines` only.
        def drop_decision_from_lines(client, tool, **args):
            ok, body = real_call(client, tool, **args)
            if tool == "read" and ok and isinstance(body, dict) and body.get("lines"):
                body = dict(body, lines=[l for l in body["lines"] if l.get("category") == "proposal"])
            return ok, body

        with patch.object(capture.replay.Client, "call_when_ready", drop_decision_from_lines):
            seen = self.inspect()
            self.assertEqual(seen["status"], "unavailable")
            self.assertIsNone(seen["decisions"])
            with self.assertRaisesRegex(capture.replay.Incomplete, "incomplete"):
                self.offer(accept, decision=capture.OwnerDecision("juniper", "rollback-rehearsal", WEDNESDAY))

        # Case 2: decision dropped from BOTH `text` and `lines` while retaining original checksum.
        def drop_decision_from_text_and_lines(client, tool, **args):
            ok, body = real_call(client, tool, **args)
            if tool == "read" and ok and isinstance(body, dict) and body.get("lines"):
                kept_text = "\n".join(body["text"].splitlines()[:-1]) + "\n"
                body = dict(
                    body,
                    text=kept_text,
                    lines=[l for l in body["lines"] if l.get("category") == "proposal"],
                )
            return ok, body

        with patch.object(capture.replay.Client, "call_when_ready", drop_decision_from_text_and_lines):
            seen = self.inspect()
            self.assertEqual(seen["status"], "unavailable")
            self.assertIsNone(seen["decisions"])
            with self.assertRaisesRegex(capture.replay.Incomplete, "checksum"):
                self.offer(accept, decision=capture.OwnerDecision("juniper", "rollback-rehearsal", WEDNESDAY))

    def test_malformed_read_errors_and_non_object_replies_return_unavailable(self):
        self.offer(accept)
        real_call = capture.replay.Client.call_when_ready

        # 1. Truncated read without `next`.
        def truncated_without_next(client, tool, **args):
            ok, body = real_call(client, tool, **args)
            if tool == "read" and ok:
                body = dict(body, truncated=True)
                body.pop("next", None)
            return ok, body

        with patch.object(capture.replay.Client, "call_when_ready", truncated_without_next):
            seen = self.inspect()
        self.assertEqual(seen["status"], "unavailable")
        self.assertIsNone(seen["decisions"])

        # 2. Malformed `not_found` error missing `message` must NOT become `missing`.
        def malformed_not_found(client, tool, **args):
            if tool == "read":
                return False, {"error": {"code": "not_found"}}
            return real_call(client, tool, **args)

        with patch.object(capture.replay.Client, "call_when_ready", malformed_not_found):
            seen = self.inspect()
        self.assertEqual(seen["status"], "unavailable")
        self.assertIsNone(seen["decisions"])

        # 3. Non-object (JSON array) read reply returns `unavailable` instead of crashing.
        def array_reply(client, tool, **args):
            if tool == "read":
                return True, []
            return real_call(client, tool, **args)

        with patch.object(capture.replay.Client, "call_when_ready", array_reply):
            seen = self.inspect()
        self.assertEqual(seen["status"], "unavailable")
        self.assertIsNone(seen["decisions"])

    def test_malformed_cut_or_empty_links_returns_unavailable(self):
        self.seed_source()
        self.offer(accept_proposal, proposal=capture.PROPOSAL)
        pid = self.inspect()["entries"][0]["line_id"]
        self.offer(
            accept_adoption,
            adoption=capture.ProposalAdoption("juniper", "rollback-rehearsal", pid),
        )
        real_call = capture.replay.Client.call_when_ready

        # 1. Missing `edges` key in links reply.
        def missing_edges(client, tool, **args):
            if tool == "links":
                return True, {"vaults": [capture.VAULT], "more": False}
            return real_call(client, tool, **args)

        with patch.object(capture.replay.Client, "call_when_ready", missing_edges):
            seen = self.inspect()
        self.assertEqual(seen["status"], "unavailable")
        self.assertIsNone(seen["decisions"])

        # 2. Nested `cut: true` inside an edge.
        def nested_cut_edge(client, tool, **args):
            ok, body = real_call(client, tool, **args)
            if tool == "links" and ok and body.get("edges"):
                cut_edges = [dict(body["edges"][0], cut=True), *body["edges"][1:]]
                body = dict(body, edges=cut_edges)
            return ok, body

        with patch.object(capture.replay.Client, "call_when_ready", nested_cut_edge):
            seen = self.inspect()
        self.assertEqual(seen["status"], "unavailable")
        self.assertIsNone(seen["decisions"])

        # 3. Empty `edges=[]` despite a canonical adoption line -> unavailable (never decisions=0).
        def empty_edges(client, tool, **args):
            if tool == "links":
                return True, {"vaults": [capture.VAULT], "more": False, "edges": []}
            return real_call(client, tool, **args)

        with patch.object(capture.replay.Client, "call_when_ready", empty_edges):
            seen = self.inspect()
        self.assertEqual(seen["status"], "unavailable")
        self.assertIsNone(seen["decisions"])

    def test_incomplete_search_hits_fail_closed_in_duplicate_check(self):
        self.offer(accept, decision=capture.OwnerDecision("juniper", "other-topic", capture.REHEARSAL.text))
        real_call = capture.replay.Client.call_when_ready

        # 1. Search hit missing `line` raises Incomplete (not KeyError).
        def drop_hit_line(client, tool, **args):
            ok, body = real_call(client, tool, **args)
            if tool == "search" and ok and body.get("hits"):
                hit = dict(body["hits"][0])
                hit.pop("line", None)
                body = dict(body, hits=[hit])
            return ok, body

        with patch.object(capture.replay.Client, "call_when_ready", drop_hit_line):
            with self.assertRaisesRegex(capture.replay.Incomplete, "detailed fields"):
                self.offer(accept)

        # 2. Search hit with empty or whitespace-only `text` raises Incomplete.
        for bad_text in ([], [""], ["   "]):
            def bad_hit_text(client, tool, _bad=bad_text, **args):
                ok, body = real_call(client, tool, **args)
                if tool == "search" and ok and body.get("hits"):
                    hit = dict(body["hits"][0], text=_bad)
                    body = dict(body, hits=[hit])
                return ok, body

            with patch.object(capture.replay.Client, "call_when_ready", bad_hit_text):
                with self.assertRaisesRegex(capture.replay.Incomplete, "detailed fields"):
                    self.offer(accept)
        self.assertNotIn(NOTE, self.disk())

    def test_future_effective_observations_are_not_current(self):
        with capture.replay.Client(BINARY, self.root, capture.CHAIN) as client:
            client.identify(capture.CHAIN)
            client.must(
                "note_append",
                vault=capture.VAULT,
                note="decisions/juniper/rollback-rehearsal.md",
                title="juniper rollback-rehearsal",
                observations=[{
                    "category": "decision",
                    "text": capture.REHEARSAL.text,
                    "provenance": "stated",
                    "unsourced": capture.DIRECT_SOURCE,
                    "effective_from": "2099-01-01",
                }],
            )
        seen = self.inspect()
        self.assertEqual(seen["status"], "recorded")
        self.assertEqual(seen["decisions"], 0)
        self.assertFalse(seen["entries"][0]["current"])

        with tempfile.TemporaryDirectory() as tmp:
            root2 = os.path.join(tmp, "future-proposal")
            capture._init_disposable_root(BINARY, root2, with_proposal_source=True)
            with capture.replay.Client(BINARY, root2, capture.CHAIN) as client:
                client.identify(capture.CHAIN)
                body = client.must(
                    "note_append",
                    vault=capture.VAULT,
                    note="decisions/juniper/rollback-rehearsal.md",
                    title="juniper rollback-rehearsal",
                    observations=[{
                        "category": "proposal",
                        "text": capture.PROPOSAL.text,
                        "provenance": "hunch",
                        "sources": [{"title": capture.PROPOSAL_SOURCE_TITLE, "at": capture.PROPOSAL_SOURCE_AT}],
                        "effective_from": "2099-01-01",
                    }],
                )
            future_pid = body["written"][0]["line_id"]
            seen2 = capture.inspect_topic(BINARY, root2, "juniper", "rollback-rehearsal")
            self.assertEqual(seen2["assistant_proposals"], 0)
            self.assertFalse(seen2["entries"][0]["current"])
            result = capture.offer(
                BINARY, root2, Counter(),
                adoption=capture.ProposalAdoption("juniper", "rollback-rehearsal", future_pid),
                enabled_project="juniper", handoff=True, ask=accept_adoption,
            )
            self.assertIn("Review the existing note", result)

    def test_delete_index_fails_if_index_is_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty_root = os.path.join(tmp, "no-index")
            os.makedirs(empty_root)
            with self.assertRaisesRegex(RuntimeError, "no index to delete"):
                capture._delete_index(empty_root)

    def test_concurrent_change_during_adoption_review_blocks_write(self):
        self.seed_source()
        self.offer(accept_proposal, proposal=capture.PROPOSAL)
        pid = self.inspect()["entries"][0]["line_id"]
        adoption = capture.ProposalAdoption("juniper", "rollback-rehearsal", pid)

        def concurrent_decision(prompt):
            self.offer(accept, decision=capture.OwnerDecision("juniper", "rollback-rehearsal", WEDNESDAY))
            return accept_adoption(prompt)

        result, _ = self.offer(concurrent_decision, adoption=adoption)
        self.assertIn("changed during review", result)
        seen = self.inspect()
        self.assertEqual(seen["decisions"], 1)
        self.assertEqual(seen["direct_choices"], 1)
        self.assertEqual(seen["adopted_proposals"], 0)

    def test_stale_checksum_race_during_adoption_append(self):
        self.seed_source()
        self.offer(accept_proposal, proposal=capture.PROPOSAL)
        pid = self.inspect()["entries"][0]["line_id"]
        adoption = capture.ProposalAdoption("juniper", "rollback-rehearsal", pid)

        call = capture.replay.Client.call
        append_calls = []

        def race(client, tool, **args):
            if tool == "note_append":
                append_calls.append(args)
                if len(append_calls) == 1:
                    self.offer(
                        accept,
                        decision=capture.OwnerDecision("juniper", "rollback-rehearsal", WEDNESDAY),
                    )
            return call(client, tool, **args)

        with patch.object(capture.replay.Client, "call", race):
            with self.assertRaisesRegex(capture.replay.Stop, "note_append"):
                self.offer(accept_adoption, adoption=adoption)
        seen = self.inspect()
        self.assertEqual(seen["decisions"], 1)
        self.assertEqual(seen["direct_choices"], 1)
        self.assertEqual(seen["adopted_proposals"], 0)

    def test_pointer_smuggling_and_tampered_adoption_rejected(self):
        self.seed_source()
        smuggled = f"{WEDNESDAY} [[juniper rollback-rehearsal#^0123456789ab]]"
        with self.assertRaisesRegex(ValueError, "wiki links"):
            self.offer(accept, decision=capture.OwnerDecision("juniper", "rollback-rehearsal", smuggled))
        with self.assertRaisesRegex(ValueError, "wiki links"):
            self.offer(accept_proposal, proposal=capture.AssistantProposal("juniper", "rollback-rehearsal", smuggled))

        self.offer(accept_proposal, proposal=capture.PROPOSAL)
        before = self.inspect()
        pid = before["entries"][0]["line_id"]
        with capture.replay.Client(BINARY, self.root, capture.CHAIN) as client:
            client.identify(capture.CHAIN)
            client.must(
                "note_append",
                vault=capture.VAULT,
                note="decisions/juniper/rollback-rehearsal.md",
                expected_checksum=before["checksum"],
                observations=[{
                    "category": "decision",
                    "text": f"{WEDNESDAY} [[juniper rollback-rehearsal#^{pid}]]",
                    "provenance": "stated",
                    "unsourced": capture.ADOPTION_SOURCE,
                }],
            )
        seen = self.inspect()
        self.assertEqual(seen["status"], "recorded")
        self.assertEqual(seen["decisions"], 0)
        self.assertEqual(seen["adopted_proposals"], 0)
        self.assertEqual(seen["unknown"], 1)
        self.assertEqual([e["role"] for e in seen["entries"]], [capture.ROLE_PROPOSAL, capture.ROLE_UNKNOWN])

    def test_missing_proposal_cannot_be_adopted(self):
        self.seed_source()
        with self.assertRaisesRegex(capture.replay.Stop, "No proposal note"):
            self.offer(
                accept_adoption,
                adoption=capture.ProposalAdoption("juniper", "rollback-rehearsal", "0123456789ab"),
            )
        self.offer(accept_proposal, proposal=capture.PROPOSAL)
        with self.assertRaisesRegex(capture.replay.Stop, "No active assistant proposal"):
            self.offer(
                accept_adoption,
                adoption=capture.ProposalAdoption("juniper", "rollback-rehearsal", "0123456789ab"),
            )

    def test_proposal_attribution_requires_matching_active_agent(self):
        self.seed_source()
        with self.assertRaisesRegex(capture.replay.Stop, "active proposing agent"):
            self.offer(accept_proposal, proposal=capture.PROPOSAL, chain=["person:alice"])
        wrong_agent = capture.AssistantProposal(
            "juniper", "rollback-rehearsal", capture.PROPOSAL.text, proposed_by="agent:claude-code",
        )
        with self.assertRaisesRegex(capture.replay.Stop, "active proposing agent"):
            self.offer(accept_proposal, proposal=wrong_agent)

    # ---- evidence that is gone or of another revision is never a verified count

    def adopt_seeded_proposal(self):
        self.seed_source()
        self.offer(accept_proposal, proposal=capture.PROPOSAL)
        pid = self.inspect()["entries"][0]["line_id"]
        self.offer(
            accept_adoption,
            adoption=capture.ProposalAdoption("juniper", "rollback-rehearsal", pid),
        )
        seen = self.inspect()
        self.assertEqual((seen["status"], seen["decisions"], seen["assistant_proposals"]), ("recorded", 1, 1))
        return pid

    def test_adoption_whose_proposal_is_gone_reports_unavailable_not_zero(self):
        pid = self.adopt_seeded_proposal()

        # Delete only the proposal line from the Markdown file and rebuild the index.
        path = os.path.join(self.root, "vaults", NOTE)
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines(keepends=True)
        kept = [line for line in lines if not line.startswith("- [proposal] ")]
        self.assertEqual(len(kept), len(lines) - 1)
        with open(path, "w", encoding="utf-8") as f:
            f.writelines(kept)
        capture._rebuild_index(BINARY, self.root)
        disk = self.disk()
        self.assertIn(f"[[juniper rollback-rehearsal#^{pid}]]", disk[NOTE])
        self.assertNotIn("- [proposal] ", disk[NOTE])

        self.assert_unavailable(self.inspect())
        # No path that reads the note takes the surviving line for a verified state.
        for options in (
            dict(decision=capture.OwnerDecision("juniper", "rollback-rehearsal", WEDNESDAY)),
            dict(proposal=capture.PROPOSAL),
            dict(adoption=capture.ProposalAdoption("juniper", "rollback-rehearsal", pid)),
        ):
            with self.assertRaisesRegex(capture.replay.Incomplete, "is not in the note"):
                self.offer(accept, **options)
        self.assertEqual(self.disk(), disk)

    def test_cited_message_changed_or_gone_after_adoption_reports_unavailable(self):
        self.adopt_seeded_proposal()
        tuesday = capture.PROPOSAL.text
        edits = {
            "removed": "# Juniper handoff\n\nm2 person:alice: I saw this.\n",
            "withdrawn": "# Juniper handoff\n\nm1 agent:codex: Withdrew the Tuesday suggestion.\n",
            "other speaker": f"# Juniper handoff\n\nm1 person:alice: Proposed: {tuesday}.\n",
            "other wording": f"# Juniper handoff\n\nm1 agent:codex: Proposed: {WEDNESDAY}.\n",
            "said twice": capture.PROPOSAL_SOURCE_TEXT + f"m1 agent:codex: Proposed: {WEDNESDAY}.\n",
        }
        for name, content in edits.items():
            with self.subTest(name):
                self.seed_source(content=content)
                # The source title is intact: the proposal line still cites a resolved source.
                with capture.replay.Client(BINARY, self.root, capture.CHAIN) as client:
                    client.identify(capture.CHAIN)
                    note = capture.read_note_strict(
                        client, capture.VAULT, "decisions/juniper/rollback-rehearsal.md"
                    )
                self.assertEqual(
                    [line["sources"] for line in note["lines"]],
                    [[{"target": capture.PROPOSAL_SOURCE_TITLE, "at": "m1", "resolved": True}], []],
                )
                self.assert_unavailable(self.inspect())

                # With the message back, the same note reads as before.
                self.seed_source()
                seen = self.inspect()
                self.assertEqual(seen["status"], "recorded")
                self.assertEqual(seen["decisions"], 1)
                self.assertEqual(
                    [e["role"] for e in seen["entries"]], [capture.ROLE_PROPOSAL, capture.ROLE_ADOPTION]
                )

    def test_proposal_whose_cited_message_changed_is_not_read_back_as_a_proposal(self):
        self.seed_source()
        self.offer(accept_proposal, proposal=capture.PROPOSAL)
        self.assertEqual(self.inspect()["assistant_proposals"], 1)
        for content in (
            "# Juniper handoff\n\nm2 person:alice: I saw this.\n",
            "# Juniper handoff\n\nm1 agent:codex: Withdrew the Tuesday suggestion.\n",
        ):
            self.seed_source(content=content)
            seen = self.inspect()
            self.assertEqual(seen["status"], "recorded")
            self.assertEqual(seen["decisions"], 0)
            self.assertEqual(seen["assistant_proposals"], 0)
            self.assertEqual(seen["unknown"], 1)
            self.assertEqual([e["role"] for e in seen["entries"]], [capture.ROLE_UNKNOWN])

    def test_source_that_cannot_be_read_is_not_taken_for_a_changed_message(self):
        self.seed_source()
        self.offer(accept_proposal, proposal=capture.PROPOSAL)
        self.offer(accept, decision=capture.OwnerDecision("juniper", "other-topic", WEDNESDAY))
        real_call = capture.replay.Client.call_when_ready
        refused = []

        # A read of the source that fails is no evidence about what the message says:
        # the proposal is neither verified nor shown as one whose message changed.
        def refuse_source(client, tool, **args):
            if tool == "read" and args.get("note") == capture.PROPOSAL_SOURCE_TITLE:
                refused.append(args)
                return False, {"error": {"code": "internal", "message": "try again"}}
            return real_call(client, tool, **args)

        with patch.object(capture.replay.Client, "call_when_ready", refuse_source):
            self.assert_unavailable(self.inspect())
            self.assertEqual(len(refused), 1)
            # A note that cites no source is read as before.
            self.assertEqual(self.inspect(topic="other-topic")["decisions"], 1)
            self.assertEqual(len(refused), 1)
        self.assertEqual(self.inspect()["assistant_proposals"], 1)

    def test_observation_of_another_revision_fails_closed(self):
        self.offer(accept)
        self.assertEqual(self.inspect()["decisions"], 1)
        stale = "sha256:" + "0" * 64

        def stale_and_expired(reply):
            for obs in reply.get("lines") or []:
                obs["loc"]["checksum"] = stale
                obs["valid"]["to"] = "2000-01-01"
            return bool(reply.get("lines"))

        def stale_only(reply):
            for obs in reply.get("lines") or []:
                obs["loc"]["checksum"] = stale
            return bool(reply.get("lines"))

        disk = self.disk()
        for change in (stale_and_expired, stale_only):
            with self.subTest(change.__name__):
                patched, changed = self.altered("read", change)
                with patched:
                    self.assert_unavailable(self.inspect())
                    with self.assertRaisesRegex(capture.replay.Incomplete, "revision that was read"):
                        self.offer(
                            accept,
                            decision=capture.OwnerDecision("juniper", "rollback-rehearsal", WEDNESDAY),
                        )
                self.assertEqual(len(changed), 2)
        self.assertEqual(self.disk(), disk)
        self.assertEqual(self.inspect()["decisions"], 1)

    def test_link_endpoint_of_another_revision_fails_closed(self):
        for end in ("from", "to"):
            with self.subTest(end), tempfile.TemporaryDirectory() as tmp:
                root = os.path.join(tmp, "stale-" + end)
                capture._init_disposable_root(BINARY, root, with_proposal_source=True)
                counts = Counter()
                capture.offer(
                    BINARY, root, counts, proposal=capture.PROPOSAL,
                    enabled_project="juniper", handoff=True, ask=accept_proposal,
                )
                before = capture.inspect_topic(BINARY, root, "juniper", "rollback-rehearsal")
                pid = before["entries"][0]["line_id"]

                def previous_revision(reply, end=end, previous=before["checksum"]):
                    mentions = [e for e in reply["edges"] if e.get("name") == "mentions"]
                    for edge in mentions:
                        edge[end]["checksum"] = previous
                    return bool(mentions)

                patched, changed = self.altered("links", previous_revision)
                with patched:
                    # The write path: the append lands, and is not counted as a verified save.
                    with self.assertRaisesRegex(capture.replay.Stop, "did not resolve to the original proposal"):
                        capture.offer(
                            BINARY, root, counts,
                            adoption=capture.ProposalAdoption("juniper", "rollback-rehearsal", pid),
                            enabled_project="juniper", handoff=True, ask=accept_adoption,
                        )
                    self.assertEqual(counts, {"shown": 2, "accepted": 2, "saved": 1})
                    self.assertEqual([args.get("line_id") for args in changed], [changed[0]["line_id"]])
                    self.assertRegex(changed[0]["line_id"], r"^[0-9a-f]{12}$")
                    # The inspection path.
                    self.assert_unavailable(capture.inspect_topic(BINARY, root, "juniper", "rollback-rehearsal"))
                    self.assertEqual(len(changed), 2)
                    self.assertNotIn("line_id", changed[1])

                # The same memory, read without the change: both endpoints are of the note's revision.
                after = capture.inspect_topic(BINARY, root, "juniper", "rollback-rehearsal")
                self.assertEqual((after["status"], after["decisions"]), ("recorded", 1))
                self.assertNotEqual(after["checksum"], before["checksum"])

    def test_links_from_other_notes_keep_a_topic_readable(self):
        pid = self.adopt_seeded_proposal()
        with capture.replay.Client(BINARY, self.root, capture.CHAIN) as client:
            client.identify(capture.CHAIN)
            client.must(
                "note_append",
                vault=capture.VAULT,
                note="decisions/juniper/see-also.md",
                title="juniper see-also",
                observations=[{
                    "category": "note",
                    "text": f"See [[juniper rollback-rehearsal]] and [[juniper rollback-rehearsal#^{pid}]]",
                    "provenance": "stated",
                    "unsourced": capture.DIRECT_SOURCE,
                }],
            )
        seen = self.inspect()
        self.assertEqual((seen["status"], seen["decisions"], seen["unknown"]), ("recorded", 1, 0))

    def test_duplicate_hit_without_complete_location_fails_closed_before_append(self):
        other = capture.OwnerDecision("juniper", "other-topic", capture.REHEARSAL.text)
        self.offer(accept, decision=other)
        disk = self.disk()

        def strip(*keys, markers=()):
            def change(reply):
                hits = [h for h in reply.get("hits") or [] if "line" in h]
                for hit in hits:
                    for key in keys:
                        hit["loc"].pop(key)
                        hit["line"]["loc"].pop(key)
                    for key in markers:
                        hit.pop(key)
                return bool(hits)
            return change

        cases = (
            ("line_id", strip("line_id"), "line span or line ID"),
            ("lines", strip("lines"), "line span or line ID"),
            ("both", strip("line_id", "lines"), "line span or line ID"),
            ("no typed line", strip("line_id", markers=("line", "by")), "without its line"),
        )
        for name, change, message in cases:
            with self.subTest(name):
                patched, changed = self.altered("search", change)
                with patched:
                    with self.assertRaisesRegex(capture.replay.Incomplete, message):
                        self.offer(accept)
                self.assertEqual(len(changed), 1)
                self.assertEqual(self.disk(), disk)
                self.assertEqual(self.counts["saved"], 1)

        # The same search, unchanged, finds the entry and still writes no second copy.
        result, _ = self.offer(accept)
        self.assertIn("Already at person/alice decisions/juniper/other-topic.md line 12", result)
        self.assertEqual(self.disk(), disk)

    def test_ordinary_note_hits_do_not_block_a_save(self):
        # A source may quote the very entry. Its lines are text, not observations.
        quoted = (
            f"- [decision] {capture.REHEARSAL.text} #stated (by:codex@0a1b2c3d 2026-12-01) "
            f"(unsourced - owner fiat, {capture.DIRECT_SOURCE}) (2026-12-01)"
        )
        self.seed_source(content=capture.PROPOSAL_SOURCE_TEXT + quoted + "\n")
        seen = []

        def watch(reply):
            seen.extend(reply.get("hits") or [])
            return False

        patched, _ = self.altered("search", watch)
        with patched:
            result, _ = self.offer(accept)
        self.assertIn("Saved at person/alice decisions/juniper/rollback-rehearsal.md line 12", result)
        self.assertEqual(
            sorted(hit["text"][0] for hit in seen if "line" not in hit and "line_id" not in hit["loc"]),
            sorted(capture.PROPOSAL_SOURCE_TEXT.splitlines()[:1] + capture.PROPOSAL_SOURCE_TEXT.splitlines()[2:]
                   + [quoted]),
        )
        self.assertEqual(self.inspect()["decisions"], 1)

    # ---- access boundaries & missing data vs negative result

    def test_access_boundaries_and_missing_vs_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = os.path.join(tmp, "team")
            capture._init_disposable_root(BINARY, root, with_bob=True)
            counts = Counter()

            with self.assertRaisesRegex(capture.replay.Stop, "private vault"):
                capture.offer(
                    BINARY, root, counts, decision=capture.REHEARSAL,
                    enabled_project="juniper", handoff=True, ask=accept, vault="org",
                )
            with self.assertRaisesRegex(capture.replay.Stop, "person caller"):
                capture.offer(
                    BINARY, root, counts, decision=capture.REHEARSAL,
                    enabled_project="juniper", handoff=True, ask=accept, chain=["agent:codex"],
                )

            capture.offer(
                BINARY, root, counts, decision=capture.REHEARSAL,
                enabled_project="juniper", handoff=True, ask=accept,
            )
            self.assertEqual(counts["saved"], 1)
            alice_seen = capture.inspect_topic(BINARY, root, "juniper", "rollback-rehearsal")
            self.assertEqual(alice_seen["status"], "recorded")
            self.assertEqual(alice_seen["decisions"], 1)
            self.assertEqual([e["text"] for e in alice_seen["entries"]], [capture.REHEARSAL.text])

            bob_chain = ["person:bob", "agent:bob-codex"]
            bob_alice = capture.inspect_topic(
                BINARY, root, "juniper", "rollback-rehearsal",
                chain=bob_chain, vault="person/alice",
            )
            self.assertEqual(bob_alice["status"], "unavailable")
            self.assertIsNone(bob_alice["decisions"])
            self.assertIsNone(bob_alice["assistant_proposals"])
            self.assertIsNone(bob_alice["entries"])
            self.assertNotIn("Tuesday", json.dumps(bob_alice))

            bob_own = capture.inspect_topic(
                BINARY, root, "juniper", "rollback-rehearsal",
                chain=bob_chain, vault="person/bob",
            )
            self.assertEqual(bob_own["status"], "missing")
            self.assertEqual(bob_own["decisions"], 0)
            self.assertEqual(bob_own["assistant_proposals"], 0)
            self.assertEqual(bob_own["entries"], [])

            with self.assertRaisesRegex(capture.replay.Stop, "private vault"):
                capture.offer(
                    BINARY, root, counts,
                    adoption=capture.ProposalAdoption("juniper", "rollback-rehearsal", "0123456789ab"),
                    enabled_project="juniper", handoff=True, ask=accept_adoption,
                    chain=bob_chain, vault="person/alice",
                )

    def test_cli_replay_in_isolated_home(self):
        with tempfile.TemporaryDirectory() as home:
            env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": home}
            run = subprocess.run(
                [sys.executable, capture.__file__, "--replay", "--json", "--binary", BINARY],
                env=env, text=True, capture_output=True, check=True,
            )
        summary = json.loads(run.stdout)
        self.assertEqual(summary["direct_selection"]["decisions"], 1)
        self.assertEqual(summary["direct_selection"]["texts"], [capture.REHEARSAL.text])
        self.assertEqual(summary["i_saw_this_proposal"]["decisions"], 0)
        self.assertEqual(summary["i_saw_this_adoption"]["decisions"], 0)
        self.assertEqual(summary["explicit_adoption"]["decisions"], 1)
        self.assertTrue(summary["explicit_adoption"]["rebuild_identical"])
        self.assertEqual(summary["edit_after_proposal_preview"]["status"], "missing")
        self.assertEqual(summary["edit_after_proposal_preview"]["decisions"], 0)
        self.assertEqual(summary["edit_after_proposal_preview"]["proposals"], 0)
        self.assertEqual(summary["edit_after_adoption_stale_code"]["decisions"], 0)
        self.assertEqual(summary["edit_after_adoption_direct_choice"]["decisions"], 1)
        self.assertEqual(summary["edit_after_adoption_direct_choice"]["adopted_proposals"], 0)
        self.assertEqual(summary["edit_after_adoption_direct_choice"]["texts"], [capture.PROPOSAL.text, WEDNESDAY])
        self.assertEqual(summary["access_boundary_other_user"]["status"], "unavailable")
        self.assertIsNone(summary["access_boundary_other_user"]["decisions"])
        self.assertIsNone(summary["access_boundary_other_user"]["roles"])
        self.assertEqual(summary["missing_own_vault"]["status"], "missing")
        self.assertEqual(summary["missing_own_vault"]["roles"], [])


if __name__ == "__main__":
    unittest.main()
