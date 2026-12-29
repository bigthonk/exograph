"""Single-save recovery with the portable Cargo binary. No network or model."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import replay

FULL = json.loads((Path(replay.HERE) / "script.json").read_text())
ALICE = FULL["expect"]["team"][0]["chain"]
BINARY = os.environ.get("EXOGRAPH_BINARY")


class Recovery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not BINARY or not os.path.isabs(BINARY):
            raise RuntimeError("set EXOGRAPH_BINARY to the absolute path of the portable Cargo writer")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.root, self.decoy, self.pending = home / "memory", home / "other", home / "save"
        env = mock.patch.dict(os.environ, HOME=str(home), EXOGRAPH_ROOT=str(self.decoy))
        env.start()
        self.addCleanup(env.stop)
        estimate = next(i for i in FULL["memory"]["lines"] if i["id"] == "estimate")
        self.item = dict(FULL["remember"][0], vault=estimate["vault"], note=estimate["note"])
        for root in (self.root, self.decoy):
            replay.seed(BINARY, root, dict(FULL["memory"], lines=[estimate]))
        before = replay.on_disk(self.decoy)
        self.addCleanup(lambda: self.assertEqual(replay.on_disk(self.decoy), before))
        self.sends = []
        call, run = replay.mcp.Server.call, subprocess.run

        def count(server, tool, args):
            if tool == "note_append":
                self.sends.append(args)
            return call(server, tool, args)

        def count_local(command, **options):
            if "note_append" in command:
                self.sends.append(command)
            return run(command, **options)

        for patch in (mock.patch.object(replay.mcp.Server, "call", count),
                      mock.patch.object(subprocess, "run", count_local)):
            patch.start()
            self.addCleanup(patch.stop)

    def client(self, binary=BINARY, root=None, **options):
        root = root or self.root
        return replay.Client(binary, root, ALICE, fallback_root=root, **options)

    def drop(self, client, *, change=None, commit=True, restart=False):
        call = client.server.call

        def interrupt(tool, args):
            if tool != "note_append":
                return call(tool, args)
            self.assertTrue((self.pending / "before").is_file())
            if commit:
                if change:
                    args = dict(args, observations=[dict(args["observations"][0], **change)])
                ok, self.receipt, _ = call(tool, args)
                self.assertTrue(ok)
            else:
                self.sends.append(args)  # lost before the server saw the request
            client.server.proc.kill()
            client.server.proc.wait(timeout=5)
            if restart:
                raise InterruptedError
            raise EOFError

        client.server.call = interrupt

    def assert_writes(self, sends, copies):
        self.assertEqual(len(self.sends), sends)
        target = replay.on_disk(self.root)["person/alice/" + self.item["note"]]
        self.assertEqual(target.count(self.item["line"]["text"]), copies)

    def test_lost_reply_then_restart(self):
        with self.client() as writer:
            writer.identify(ALICE)
            self.drop(writer, restart=True)
            with self.assertRaises(InterruptedError):
                writer.remember(self.item, recovery=self.pending)
        with self.client() as fresh:
            fresh.identify(ALICE)
            result = fresh.recover(self.item, self.pending)
            self.assertEqual(result["write_id"], self.receipt["write_id"])
            self.assertEqual(result["loc"]["line_id"], self.receipt["written"][0]["line_id"])
            self.assertEqual(result["loc"]["lines"], [self.receipt["written"][0]["line"]] * 2)
            self.assertEqual(fresh.log[-1]["tool"], "read")
            self.assertEqual(fresh.log[-1]["body"]["lines"][0]["write_id"], result["write_id"])
        self.assert_writes(1, 1)

    def test_unsupported_writer_same_version(self):
        wrapper = self.root.parent / "unsupported"
        wrapper.write_text('#!/bin/sh\nif [ "$1" = reconcile-append ]; then exit 2; fi\n'
                           'exec "$EXOGRAPH_TEST_WRITER" "$@"\n')
        wrapper.chmod(0o700)
        with mock.patch.dict(os.environ, EXOGRAPH_TEST_WRITER=BINARY), self.client(wrapper) as c:
            self.assertEqual(subprocess.check_output([wrapper, "--version"]),
                             subprocess.check_output([BINARY, "--version"]))
            c.identify(ALICE)
            with self.assertRaisesRegex(replay.Stop, "inspect.*no retry"):
                c.remember(self.item, recovery=self.pending)
        self.assert_writes(0, 0)

    def test_root_retargeted_after_probe_stops_before_capture(self):
        link = self.root.parent / "alias"
        link.symlink_to(self.root)
        run = subprocess.run

        def switch(command, **options):
            if "reconcile-append" in command:
                self.assertIn("--help", command)
                result = run(command, **options)
                link.unlink()
                link.symlink_to(self.decoy)
                return result
            return run(command, **options)

        with self.client(root=link) as c, mock.patch.object(subprocess, "run", switch):
            c.identify(ALICE)
            with self.assertRaisesRegex(replay.Stop, "inspect.*no retry"):
                c.remember(self.item, recovery=self.pending)
            self.assertTrue(link.samefile(self.decoy))
        self.assert_writes(0, 0)

    def test_failure_saving_context_after_capture_never_sends(self):
        with self.client() as c:
            c.identify(ALICE)
            with mock.patch("builtins.open", side_effect=OSError), self.assertRaisesRegex(replay.Stop, "inspect.*no retry"):
                c.remember(self.item, recovery=self.pending)
        self.assertTrue((self.pending / "before").is_file())
        self.assertFalse((self.pending / "pending.json").exists())
        self.assert_writes(0, 0)

    def test_stale_checksum_ends_the_prepared_attempt(self):
        with self.client() as c:
            c.identify(ALICE)
            call = c.server.call

            def race(tool, args):
                if tool == "note_append" and not self.sends:
                    self.assertTrue((self.pending / "before").is_file())
                    other = dict(self.item["line"], text="Juniper rehearsal moves to Friday")
                    self.assertTrue(call(tool, dict(args, observations=[other]))[0])
                return call(tool, args)

            c.server.call = race
            with mock.patch.object(c, "recover", side_effect=AssertionError):
                result = c.remember(self.item, recovery=self.pending)
            self.assertTrue(result["outcome"].startswith("refused:"))
            self.assertEqual(c.log[-1]["body"]["error"]["code"], "stale_checksum")
        self.assert_writes(2, 0)  # competing write succeeded, approved request refused once

    def test_unresolved_check_cannot_fall_back_to_matching_words_even_on_restart(self):
        run = subprocess.run

        def unresolved(command, **options):
            if command[1:3] == ["reconcile-append", "check"]:
                return subprocess.CompletedProcess(command, 1, b'{"status":"unresolved"}')
            return run(command, **options)

        with mock.patch.object(subprocess, "run", unresolved):
            with self.client() as c:
                c.identify(ALICE)
                self.drop(c)
                with self.assertRaisesRegex(replay.Stop, "inspect.*no retry"):
                    c.remember(self.item, recovery=self.pending)
            with self.client() as fresh:
                fresh.identify(ALICE)
                with self.assertRaisesRegex(replay.Stop, "inspect.*no retry"):
                    fresh.recover(self.item, self.pending)
        self.assert_writes(1, 1)

    def test_lost_reply_checks_the_original_writer_and_target(self):
        with self.client() as c:
            c.identify(ALICE)
            self.drop(c)
            result = c.remember(self.item, recovery=self.pending)
            self.assertTrue(c.local)
            self.assertEqual(result["write_id"], self.receipt["write_id"])
        changed = dict(self.item, line=dict(self.item["line"], date="2026-12-05"))
        for root, item in ((self.root, changed), (self.decoy, self.item)):
            with self.client(root=root) as fresh:
                fresh.identify(ALICE)
                with mock.patch.object(fresh, "reconcile_append", side_effect=AssertionError), \
                        self.assertRaisesRegex(replay.Stop, "inspect.*no retry"):
                    fresh.recover(item, self.pending)
        self.assert_writes(1, 1)

    def test_match_alone_does_not_verify_the_occurrence(self):
        with self.client() as c:
            c.identify(ALICE)
            self.drop(c, restart=True)
            with self.assertRaises(InterruptedError):
                c.remember(self.item, recovery=self.pending)
        with self.client() as fresh:
            fresh.identify(ALICE)
            read = fresh.read_line

            def wrong_write(*args, **kwargs):
                return dict(read(*args, **kwargs), write_id="000000000000.1")

            fresh.read_line = wrong_write
            with self.assertRaisesRegex(replay.Stop, "inspect.*no retry"):
                fresh.recover(self.item, self.pending)
            self.assertEqual(fresh.log[-1]["tool"], "read")
            for reply in ({"status": "matched"}, {"status": "unknown"}, None):
                with mock.patch.object(fresh, "reconcile_append", return_value=reply), \
                        mock.patch.object(fresh, "read_line", side_effect=AssertionError), \
                        self.assertRaisesRegex(replay.Stop, "inspect.*no retry"):
                    fresh.recover(self.item, self.pending)
        self.assert_writes(1, 1)

    def test_missing_baseline_creation_and_unapproved_draft_stop(self):
        with self.client() as c:
            c.identify(ALICE)
            with self.assertRaisesRegex(replay.Stop, "inspect.*no retry"):
                c.recover(self.item, self.pending)
            with self.assertRaisesRegex(replay.Stop, "existing note"):
                c.remember(FULL["remember"][0], recovery=self.pending)
            self.assertEqual(c.remember(dict(self.item, asked=False), recovery=self.pending)["outcome"], "proposed")
            self.assertFalse(self.pending.exists())
            with mock.patch.object(c, "reconcile_append", return_value={"status": "captured"}), \
                    self.assertRaisesRegex(replay.Stop, "inspect.*no retry"):
                c.remember(self.item, recovery=self.pending)  # no baseline file
        self.assert_writes(0, 0)

    def test_project_recovery_cannot_drop_policy_or_local_permission(self):
        policy = dict(mode="ask", chain=ALICE, root=self.root, vault=self.item["vault"], note=self.item["note"])
        project = replay.Project(policy, self.root, policy["vault"], policy["note"])
        with self.client(project=project) as c:
            c.identify(ALICE)
            self.drop(c)
            self.assertIn("write_id", c.remember(self.item, recovery=self.pending))
        for fallback in (self.root, None):
            with replay.Client(BINARY, self.root, ALICE, fallback_root=fallback) as fresh:
                fresh.identify(ALICE)
                with mock.patch.object(fresh, "reconcile_append", side_effect=AssertionError), \
                        self.assertRaisesRegex(replay.Stop, "inspect.*no retry"):
                    fresh.recover(self.item, self.pending)
        self.assert_writes(1, 1)

    def test_local_writer_after_disconnect_has_no_stdio_harness(self):
        with self.client() as c:
            c.identify(ALICE)
            c.search("index readiness")
            c.server.proc.kill()
            c.server.proc.wait(timeout=5)
            cli = c.cli

            def lose_reply(tool, args):
                ok, body = cli(tool, args)
                if tool == "note_append":
                    self.assertTrue(ok)
                    self.assertNotIn("harness", body["author"])
                    raise replay.Uncertain
                return ok, body

            c.cli = lose_reply
            result = c.remember(self.item, recovery=self.pending)
            self.assertIn("write_id", result)
        with self.client() as fresh:
            fresh.identify(ALICE)
            self.assertFalse(fresh.local)
            self.assertEqual(fresh.recover(self.item, self.pending), result)
        self.assert_writes(1, 1)

    def test_same_words_different_evidence(self):
        with self.client() as c:
            c.identify(ALICE)
            self.drop(c, change={"unsourced": "a different decision"})
            with self.assertRaisesRegex(replay.Stop, "inspect.*no retry"):
                c.remember(self.item, recovery=self.pending)
        self.assert_writes(1, 1)

    def test_unchanged_is_not_a_retry_or_a_receipt(self):
        with self.client() as c:
            c.identify(ALICE)
            self.drop(c, commit=False)
            with self.assertRaisesRegex(replay.Stop, "unchanged.*inspect.*no retry"):
                c.remember(self.item, recovery=self.pending)
        self.assert_writes(1, 0)


if __name__ == "__main__":
    unittest.main()
