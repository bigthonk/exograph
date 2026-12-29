"""The published exploration request through the local investigation CLI."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import current
import investigate

HERE = Path(__file__).resolve().parent
EXPLORATION = HERE.parent / "exploration"
BINARY = os.environ.get("EXOGRAPH_BIN")


class Import(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        self.snapshot = json.loads((EXPLORATION / "sample.json").read_bytes())
        self.request, = [p["request"] for p in self.propose()["candidates"]
                         if p["request"]["test_id"] == "retry_after_ack_loss"]
        self.source = self.home / "request.json"
        self.source.write_text(json.dumps(self.request))
        self.binary = self.home / "exograph"
        self.binary.write_text('#!/bin/sh\necho ran >> "$0.calls"\necho failed >&2\nexit 1\n')
        self.binary.chmod(0o700)
        self.execute = Mock(return_value=[1, 2, 2])

    def propose(self):
        return json.loads(subprocess.check_output(
            [sys.executable, "-IB", EXPLORATION / "explore.py"], cwd=self.home,
            env={"HOME": str(self.home)}, input=json.dumps(self.snapshot).encode(), timeout=10))

    def cli(self, *command, data=None, rejected=False, diagnostic=None):
        done = subprocess.run(
            [sys.executable, "-B", HERE / "investigate.py", "--state", self.home / "state",
             "--binary", self.binary, "--import-request", self.source, *command],
            input=json.dumps(data), text=True, capture_output=True, timeout=90,
            cwd=self.home, env={"HOME": str(self.home)})
        if rejected:
            self.assertEqual(done.returncode, 1, done.stderr)
            self.assertEqual(done.stdout, "")
            self.assertNotIn("Traceback", done.stderr)
            self.assertNotIn("No experiment started", done.stderr)
            if diagnostic:
                self.assertIn(diagnostic, done.stderr)
            return
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def close(self, receipt):
        self.assertEqual(receipt["request_id"], self.request["id"])
        after = self.cli("accept", data=receipt)
        self.assertNotIn("retry", after)
        self.assertEqual(after, self.cli("read"))
        observation, = after["observations"]
        self.assertEqual(observation["result"], receipt)
        self.snapshot["readable_context_refs"] = receipt["result_refs"]
        self.snapshot["history"].append(dict(request=self.request, result=receipt, closed_seq=9))
        report = self.propose()
        self.assertEqual(report["coverage"], "complete")
        prior, = report["prior"]
        for key in ("request_id", "attempt_id", "outcome", "result_refs", "limitations"):
            self.assertEqual(prior[key], receipt[key])
        self.assertEqual([p["request"]["test_id"] for p in report["candidates"]], ["rename"])
        return observation["counts"]

    def test_failed_first_attempt_spends_the_only_grant(self):
        view = self.cli("read")
        self.assertEqual(view["request"], self.request)
        self.assertEqual(view["evidence"], self.snapshot["records"][:3])
        self.cli("run", data=self.request, rejected=True)
        self.cli("approve", self.request["id"], rejected=True)
        self.assertEqual(self.cli("approve", view["proposal"]), self.request)
        self.cli("run", data=dict(self.request, max_attempts=2), rejected=True)
        calls = self.home / "exograph.calls"
        self.assertFalse(calls.exists())
        with ThreadPoolExecutor(2) as pool:
            first, again = pool.map(lambda req: self.cli("run", data=req), [self.request] * 2)
        self.assertEqual(first, again)
        self.assertEqual(first["outcome"], "failed")
        self.cli("accept", data=dict(first, outcome="refuted"), rejected=True)
        self.assertIsNone(self.close(first))
        self.cli("retry", view["proposal"], rejected=True)
        self.assertEqual(self.cli("approve", view["proposal"]), {"status": "already issued"})
        self.assertEqual(self.cli("run", data=self.request), first)
        self.assertEqual(calls.read_text().splitlines(), ["ran"])

    @unittest.skipUnless(BINARY, "set EXOGRAPH_BIN for disposable writes")
    def test_installed_command_and_replay(self):
        shutil.copy2(BINARY, self.binary)
        request = self.cli("approve", self.cli("read")["proposal"])
        self.assertEqual(request, self.request)
        receipt = self.cli("run", data=request)
        self.assertEqual(receipt["outcome"], "supported")
        self.assertEqual(self.close(receipt), [1, 2, 2])
        self.assertEqual(self.cli("run", data=request), receipt)

    def current_fixture(self, fail=False):
        self.config = self.home / "exograph.toml"
        self.people = ('schema = 2\norganisation = "city"\n[people.alex]\nteams = ["dock"]\n'
                       '[people.bob]\nteams = ["dock"]\n'
                       '[agents.scout]\nowner = "person:alex"\n'
                       '[agents.reader]\nowner = "person:alex"\n')
        self.config.write_text(self.people)
        self.notes = self.home / "vaults/team/dock/exploration"
        self.notes.mkdir(parents=True)
        for row in self.snapshot["records"][:3]:
            project = row["project"]
            finding = "[finding] {seq} {trigger} {symptom} #stated (2026-03-20)".format(**row)
            (self.notes / f"{project}.md").write_text(
                f"# {project}\n\n- [project] {project} #stated (2026-03-20)\n- {finding}\n")
        self.permission = self.notes / "permission.md"
        self.allow = (f"# permission\n\n- [allow] run {self.request['test_id']} {self.request['id']} "
                      "2099-01-01T00:00:00Z #stated (2026-03-20)\n")
        self.permission.write_text(self.allow)
        self.flags = ["--current-root", self.home, "--vault", "team/dock", "--as", "person:alex"]
        # Local reads use the real tools. Count the first executor command in each
        # disposable home, even when a replay would otherwise look identical.
        (self.home / "portable").symlink_to(Path(BINARY).resolve())
        stop = 'if [ "$1" != call ]; then exit 1; fi\n' if fail else ""
        self.binary.write_text('#!/bin/sh\nif [ "$1" != call ] && mkdir "$HOME/started" 2>/dev/null; '
                               'then echo start >> "$0.calls"; fi\n'
                               + stop + 'exec "${0%/*}/portable" "$@"\n')
        self.starts = self.home / "exograph.calls"

    @unittest.skipUnless(BINARY, "set EXOGRAPH_BIN for scoped reads")
    def test_correction_in_another_note_requires_renewal_before_one_start(self):
        self.current_fixture()
        token = self.cli(*self.flags, "read")["proposal"]
        issued = self.cli(*self.flags, "approve", token)
        self.assertEqual(issued, self.request)
        original = self.notes / "Quill.md"
        before = original.read_bytes()
        line = before.splitlines()[-1][2:]
        ref = hashlib.sha256(line).hexdigest()[:12]
        (self.notes / "review.md").write_text(
            f"# review\n\n- [supersedes] Withdrawn [[Quill#^{ref}]] #stated (2026-03-21)\n")
        self.cli(*self.flags, "run", data=issued, rejected=True, diagnostic="stale approval")
        self.assertEqual(original.read_bytes(), before)
        self.assertEqual(self.cli(*self.flags, "read"), {"status": "stale approval"})
        self.cli("run", data=issued, rejected=True)
        self.cli(*self.flags, "approve", token, rejected=True)
        # A separately confirmed observation has the same meaning but a new line ID.
        original.write_bytes(before.replace(b"03-20", b"03-22"))
        fresh = self.cli(*self.flags, "read")
        self.assertEqual(fresh["status"], "stale approval")
        self.assertNotEqual(fresh["proposal"], token)
        self.cli(*self.flags, "run", data=issued, rejected=True)
        self.cli(*self.flags, "approve", token, rejected=True)
        self.assertFalse(self.starts.exists())
        self.assertEqual(self.cli(*self.flags, "approve", fresh["proposal"]), issued)
        with ThreadPoolExecutor(2) as pool:
            first, again = pool.map(lambda req: self.cli(*self.flags, "run", data=req), [issued] * 2)
        self.assertEqual(first, again)
        self.assertEqual(first["outcome"], "supported")
        self.config.write_text(self.people.replace('teams = ["dock"]', '', 1))
        self.cli(*self.flags, "run", data=issued, rejected=True)
        self.cli(*self.flags, "accept", data=first, rejected=True)
        self.config.write_text(self.people)
        self.permission.unlink()
        self.assertEqual(self.cli(*self.flags, "run", data=issued), first)
        self.assertEqual(self.cli(*self.flags, "accept", data=first)["status"], "complete")
        self.cli(*self.flags, "retry", token, rejected=True)
        self.assertEqual(self.starts.read_text().splitlines(), ["start"])

    @unittest.skipUnless(BINARY, "set EXOGRAPH_BIN for scoped reads")
    def test_permission_expiry_scope_and_missing_data(self):
        self.current_fixture()
        token = self.cli(*self.flags, "read")["proposal"]
        issued = self.cli(*self.flags, "approve", token)
        self.cli(*self.flags[:-1], "person:bob", "run", data=issued, rejected=True)
        self.config.write_text(self.people.replace('teams = ["dock"]', '', 1))
        unavailable = {"status": "current evidence unavailable"}
        self.assertEqual(self.cli(*self.flags, "read"), unavailable)
        self.cli(*self.flags, "run", data=issued, rejected=True)
        self.config.write_text(self.people)
        self.permission.unlink()
        self.assertEqual(self.cli(*self.flags, "read"), unavailable)
        for edit in (self.allow.replace("2099", "2025"), self.allow.replace("run ", "read "),
                     self.allow.replace(self.request["id"], "another")):
            self.permission.write_text(edit)
            self.assertEqual(self.cli(*self.flags, "read"), {"status": "stale approval"})
            self.cli(*self.flags, "run", data=issued, rejected=True)
        self.permission.write_text(self.allow)
        self.cli(*self.flags, "run", data=issued, rejected=True)
        self.cli(*self.flags, "approve", token, rejected=True)
        self.assertFalse(self.starts.exists())

    @unittest.skipUnless(BINARY, "set EXOGRAPH_BIN for scoped reads")
    def test_temporary_unavailability_preserves_the_unused_grant(self):
        self.current_fixture()
        token = self.cli(*self.flags, "read")["proposal"]
        issued = self.cli(*self.flags, "approve", token)
        self.assertEqual(self.cli("read"), {"status": "current evidence unavailable"})
        self.config.write_text(self.people.replace('teams = ["dock"]', '', 1))
        self.cli(*self.flags, "run", data=issued, rejected=True, diagnostic="current evidence unavailable")
        self.config.write_text(self.people)
        skipped = self.notes / "skipped.md"
        skipped.symlink_to("missing.md")
        self.cli(*self.flags, "run", data=issued, rejected=True, diagnostic="current evidence unavailable")
        skipped.unlink()
        self.assertFalse(self.starts.exists())
        self.assertEqual(self.cli(*self.flags, "run", data=issued)["outcome"], "supported")
        self.assertEqual(self.starts.read_text().splitlines(), ["start"])

    @unittest.skipUnless(BINARY, "set EXOGRAPH_BIN for scoped reads")
    def test_only_the_approved_chain_can_use_the_grant(self):
        self.current_fixture()
        chain = [*self.flags[:-2], "--for", "person:alex", "--for", "agent:scout",
                 "--as", "agent:reader"]
        preview = self.cli(*chain, "read")
        self.assertEqual(preview["chain"], ["person:alex", "agent:scout", "agent:reader"])
        issued = self.cli(*chain, "approve", preview["proposal"])
        for flags in ([], self.flags, [*self.flags[:-1], "person:bob"],
                      [*self.flags[:-2], "--for", "person:alex", "--as", "agent:reader"]):
            self.cli(*flags, "run", data=issued, rejected=True)
        self.assertFalse(self.starts.exists())
        self.assertEqual(self.cli(*chain, "run", data=issued)["outcome"], "supported")
        self.assertEqual(self.starts.read_text().splitlines(), ["start"])

    @unittest.skipUnless(BINARY, "set EXOGRAPH_BIN for scoped reads")
    def test_ineligible_revision_cannot_revive_by_restoring_old_bytes(self):
        self.current_fixture()
        atlas = self.notes / "Atlas.md"
        for note, edit in [(atlas, atlas.read_text() + "- [context] aside #stated (2026-03-20)\n"),
                           (self.permission, self.allow.replace("2099-01", "2099-13"))]:
            original = note.read_bytes()
            token = self.cli(*self.flags, "read")["proposal"]
            issued = self.cli(*self.flags, "approve", token)
            note.write_text(edit)
            self.cli(*self.flags, "run", data=issued, rejected=True, diagnostic="stale approval")
            note.write_bytes(original)
            self.cli(*self.flags, "run", data=issued, rejected=True, diagnostic="stale approval")
            self.cli(*self.flags, "approve", token, rejected=True)
            self.assertFalse(self.starts.exists())

    @unittest.skipUnless(BINARY, "set EXOGRAPH_BIN for scoped reads")
    def test_revision_without_a_new_line_id_and_failed_executor(self):
        self.current_fixture(fail=True)
        before = self.cli(*self.flags, "read")
        issued = self.cli(*self.flags, "approve", before["proposal"])
        atlas = self.notes / "Atlas.md"
        atlas.write_bytes(atlas.read_bytes() + b"\n")
        self.cli(*self.flags, "run", data=issued, rejected=True, diagnostic="stale approval")
        fresh = self.cli(*self.flags, "read")
        old, new = (item["current"]["premises"]["b1"] for item in (before, fresh))
        self.assertEqual(old["line_id"], new["line_id"])
        self.assertNotEqual(old["checksum"], new["checksum"])
        self.assertFalse(self.starts.exists())
        self.cli(*self.flags, "approve", fresh["proposal"])
        again = self.cli(*self.flags, "approve", fresh["proposal"])
        self.assertEqual(again, {"status": "already issued"})
        receipt = self.cli(*self.flags, "run", data=issued)
        self.assertEqual(receipt["outcome"], "failed")
        self.assertEqual(self.cli(*self.flags, "accept", data=receipt)["status"], "exhausted")
        atlas.write_bytes(atlas.read_bytes() + b"\n")
        self.assertEqual(self.cli(*self.flags, "run", data=issued), receipt)
        self.assertEqual(self.starts.read_text().splitlines(), ["start"])

    @unittest.skipUnless(BINARY, "set EXOGRAPH_BIN for scoped reads")
    def test_permission_withdrawn_elsewhere_and_skipped_notes(self):
        self.current_fixture()
        token = self.cli(*self.flags, "read")["proposal"]
        issued = self.cli(*self.flags, "approve", token)
        skipped = self.notes / "skipped.md"
        skipped.symlink_to("missing.md")
        self.cli(*self.flags, "run", data=issued, rejected=True, diagnostic="current evidence unavailable")
        skipped.unlink()
        ref = hashlib.sha256(self.allow.splitlines()[-1][2:].encode()).hexdigest()[:12]
        (self.notes / "review.md").write_text(
            f"# review\n\n- [supersedes] Stop [[permission#^{ref}]] #stated (2026-03-21)\n")
        self.cli(*self.flags, "run", data=issued, rejected=True, diagnostic="stale approval")
        self.assertFalse(self.starts.exists())

    @unittest.skipUnless(BINARY, "set EXOGRAPH_BIN for scoped reads")
    def test_unchanged_permission_expires_at_the_deadline(self):
        import current

        self.current_fixture()
        args = SimpleNamespace(command="read", import_request=self.source, binary=self.binary,
                               state=self.home, current_root=self.home, vault="team/dock",
                               principals=[], actor="person:alex")
        with patch.object(current, "datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2098, 12, 31, 23, 59, 59, tzinfo=UTC)
            args.token = investigate.cycle(args, None)["proposal"]
            args.command = "approve"
            issued = investigate.cycle(args, None)
            args.command = "run"
            clock.now.return_value = datetime(2099, 1, 1, tzinfo=UTC)
            with self.assertRaisesRegex(ValueError, "stale approval"):
                investigate.cycle(args, issued, self.execute)
        self.execute.assert_not_called()

    def call(self, command="read", token=None, data=None):
        args = SimpleNamespace(command=command, token=token, import_request=self.source,
                               state=self.home, binary=self.binary)
        return investigate.cycle(args, data, self.execute)

    def test_only_the_published_request_is_eligible(self):
        approval = self.call()["proposal"]
        for change in ({"version": True}, {"version": 1.0}, {"id": "../other"},
                       {"test_id": "rename"}, {"decision_refs": ["d1"]},
                       {"question": "other"}, {"hypotheses": ["other"]},
                       {"outcome_rules": {"single_save": "supported"}},
                       {"evidence_refs": ["a1", "b1"]}, {"evidence_refs": ["copy", "b1", "c1"]},
                       {"evidence_refs": ["b1", "a1", "c1"]},
                       {"evidence_refs": ["a1", "b1", "private"]}, {"extra": "private"},
                       *({"max_attempts": n} for n in (0, 2, True, 1.0))):
            with self.subTest(change=change):
                changed = dict(self.request, **change)
                original = json.dumps(changed)
                self.source.write_text(original)
                view = self.call()
                self.assertEqual(view["status"], "incompatible request")
                self.assertNotIn("private", json.dumps(view))
                self.assertNotIn("proposal", view)
                with self.assertRaises(ValueError):
                    self.call("approve", approval)
                with self.assertRaises(ValueError):
                    self.call("run", data=changed)
                self.assertEqual(self.source.read_text(), original)
        self.execute.assert_not_called()

    def test_stale_or_unreadable_premises(self):
        approval = self.call()["proposal"]
        self.call("approve", approval)
        sample = self.home / "sample.json"
        changed = self.snapshot["records"].copy()
        changed[0] = dict(changed[0], seq=8)
        with patch.object(investigate, "SAMPLE", sample):
            for edit in ({"records": changed}, {"complete": False},
                         {"readable_refs": self.snapshot["readable_refs"][1:]},
                         {"policy": dict(self.snapshot["policy"], minutes=0)}):
                sample.write_text(json.dumps(dict(self.snapshot, **edit)))
                self.assertNotIn("proposal", self.call())
                with self.assertRaises(ValueError):
                    self.call("run", data=self.request)
        self.execute.assert_not_called()

    def test_unavailable_proposer_blocks_approval(self):
        approval = self.call()["proposal"]
        with patch.dict(sys.modules, {"explore": None}):
            self.assertEqual(self.call(), {"status": "proposer unavailable"})
            with self.assertRaises(ValueError):
                self.call("approve", approval)
        self.execute.assert_not_called()

    def test_different_build_cannot_use_or_renew_approval(self):
        approval = self.call()["proposal"]
        self.call("approve", approval)
        self.binary.write_bytes(b"changed")
        self.assertEqual(self.call(), {"status": "stale approval"})
        preview, _ = investigate.imported_proposal(self.source, self.binary)
        self.assertNotEqual(preview["proposal"], approval)
        with self.assertRaises(ValueError):
            self.call("approve", preview["proposal"])
        with self.assertRaises(ValueError):
            self.call("run", data=self.request)
        with self.assertRaises(ValueError):
            self.call("approve", approval)
        self.execute.assert_not_called()

    def test_interrupted_attempt_and_ambiguous_replacement(self):
        self.call("approve", self.call()["proposal"])
        original = self.source.read_text()
        self.source.write_text('{"max_attempts":2,' + original[1:])
        self.assertEqual(self.call(), {"status": "invalid request JSON"})
        with self.assertRaises(ValueError):
            self.call("run", data=self.request)
        self.execute.assert_not_called()
        self.source.write_text(original)
        self.execute.side_effect = KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.call("run", data=self.request)
        first = self.call("run", data=self.request)
        self.assertEqual(first["outcome"], "failed")
        self.assertEqual(self.call("accept", data=first)["status"], "exhausted")
        self.execute.assert_called_once()

    def test_missing_counts_are_not_a_refutation(self):
        self.execute.return_value = [1, None, None]
        self.call("approve", self.call()["proposal"])
        first = self.call("run", data=self.request)
        self.assertEqual(first["outcome"], "inconclusive")
        self.assertNotIn("retry", self.call("accept", data=first))
        self.assertEqual(first, self.call("run", data=self.request))
        self.execute.assert_called_once()

    def test_verified_single_copy_refutes_the_duplicate(self):
        self.execute.return_value = [1, 1, 1]
        self.call("approve", self.call()["proposal"])
        receipt = self.call("run", data=self.request)
        self.assertEqual(receipt["outcome"], "refuted")
        self.assertEqual(self.call("accept", data=receipt)["status"], "complete")
        self.execute.assert_called_once()


class Pointers(unittest.TestCase):
    """The lines current.py relies on point nowhere, and only an empty list says so."""

    def snapshot(self, **pointers):
        row = dict(ref="r1", project="harbour", seq=1, trigger="retry", symptom="duplicate")
        notes = dict(
            harbour=[("project", "harbour"), ("finding", "1 retry duplicate")],
            permission=[("allow", "run retry_after_ack_loss abc 2099-01-01T00:00:00Z")])

        def read_note(call, vault, name):
            self.assertEqual((call, vault), ("call", "team/dock"))
            return "sha256:0", [((name, at), category, text, dict(pointers=pointers.get(category, [])))
                                for at, (category, text) in enumerate(notes[name])]

        with patch.object(current.collect, "read_note", read_note):
            return current.snapshot("call", "team/dock", dict(
                evidence=[row], request=dict(test_id="retry_after_ack_loss", id="abc")))

    def test_only_an_empty_pointer_list_is_current(self):
        self.assertEqual(self.snapshot(), dict(
            premises=dict(r1=("harbour", 1)), permission=("permission", 0),
            operation="run retry_after_ack_loss abc", expires="2099-01-01T00:00:00Z"))
        for category in ("project", "finding", "allow"):
            for pointers in (None, "", 0, False, {}, (), [None], ["exploration/other.md"]):
                with self.subTest(category=category, pointers=pointers):
                    with self.assertRaises(current.Stale):
                        self.snapshot(**{category: pointers})


if __name__ == "__main__":
    unittest.main()
