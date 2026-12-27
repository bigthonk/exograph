"""Offline checks plus a round trip with EXOGRAPH set to the portable binary."""

from functools import partial
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import compare
import context_export as ce
import exchange
from access_change import CORRECTION, line_id
from fixture_root import FIXTURE, NOTE
from record import DAY, SAMPLE

HERE = Path(__file__).resolve().parent


def snapshot(folder):
    return {p: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
            for p in folder.rglob("*")}


class Packet(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.home = self.folder / "sender"
        self.home.mkdir()
        self.copy = self.home / "packet.md"
        self.manifest = self.home / "packet.md.revisions.json"
        self.source = ["--replay"]

    def command(self, program, *args, answer="", code=0, day=DAY):
        run = subprocess.run([sys.executable, "-B", HERE / program, *self.source, "--on", day, *args],
                             cwd=self.home, env={"HOME": str(self.home), "PATH": os.defpath},
                             input=answer, capture_output=True, encoding="utf-8")
        self.assertEqual(run.returncode, code, run.stdout + run.stderr)
        if program == "compare.py":
            self.assertEqual(run.stderr, "")
        return run.stdout

    def export(self, *args, note="Tern", **kwargs):
        return self.command("context_export.py", note, "--copied", DAY, "--manifest", *args, **kwargs)

    def approved(self, *args, note="Tern", day=DAY):
        preview = self.export(*args, note=note, day=day)
        self.assertIn("the revision manifest below", preview)
        self.assertNotIn("Only the text above", preview)
        digest = re.search(r"^Digest of the pair: (sha256:[0-9a-f]{64})$", preview, re.M)[1]
        self.export(*args, "--out", self.copy, "--approve", digest, note=note, day=day)
        self.assertIn(self.manifest.read_text(), preview)
        return digest

    def compare(self, digest, note="Tern", code=0, day=DAY):
        before = snapshot(self.folder)
        out = self.command("compare.py", note, "--copy", self.copy, "--manifest", self.manifest,
                           "--approved", digest, day=day, code=code)
        self.assertEqual(snapshot(self.folder), before)
        return out.splitlines()

    def test_preview_approval_and_scope(self):
        self.export("--out", self.copy, answer="no\n", code=1)
        plain = "sha256:" + hashlib.sha256(Path(SAMPLE).read_bytes()).hexdigest()
        self.export("--out", self.copy, "--approve", plain, code=1)
        self.assertEqual(list(self.home.iterdir()), [])
        approved = self.approved()
        self.assertEqual(self.copy.read_bytes(), Path(SAMPLE).read_bytes())
        self.assertEqual(self.manifest.stat().st_mode & 0o777, 0o600)
        self.assertIn("test guesses", self.export())
        text = self.manifest.read_text()
        for absent in ("mira", "Tern", "tablet", "code:", "survey", "/", "Gannet", "projects"):
            self.assertNotIn(absent, text)
        self.assertEqual(self.compare(approved), ["L%d unchanged" % n for n in (20, 17, 14, 22, 18, 15, 19)])
        self.assertEqual(self.compare(approved, "projects/gannet.md", 2), [
            "L%d unverifiable" % n for n in (20, 17, 14, 22, 18, 15, 19)])

    def test_just_the_reviewed_items(self):
        approved = self.approved("--decision", "aea5d5944a75")
        self.assertEqual(self.compare(approved), ["L20 unchanged"])
        self.assertEqual(self.compare(approved, code=2, day="2026-11-11"), ["L20 unverifiable"])

    def recipient(self, approved, *args, note="Tern", **kwargs):
        return self.command("compare.py", note, "--copy", self.copy, "--manifest", self.manifest,
                            "--approved", approved, "--recipient", *args, **kwargs)

    def report(self, approved, expected, **kwargs):
        before = snapshot(self.folder)
        rows = self.recipient(approved, **kwargs).splitlines()
        self.assertEqual(snapshot(self.folder), before)
        self.assertEqual(rows[0], "PREVIEW")
        self.assertEqual(len(rows), len(expected) + 1)
        ids = []
        for row, status in zip(rows[1:], expected):
            self.assertRegex(row, r"^[0-9a-f]{24} " + status + "$")
            ids.append(row.split()[0])
        self.assertEqual(len(set(ids)), len(ids))
        return ids

    def test_recipient_rechecks_evidence_and_previews_only_requested_ids(self):
        approved = self.approved()
        missing = "missing_confirmation"
        ids = self.report(approved, ["verified", missing, missing, missing, missing, "verified", missing],
                          code=2)
        self.assertEqual(self.report(approved, [missing] * 7, note="projects/gannet.md", code=2), ids)
        self.assertEqual(self.report(approved, ["withheld"] * 7, note="projects/petrel.md", code=2), ids)
        request = self.home / "request.txt"
        for unknown in ("private/path", "0" * 24, ids[0], ids[1]):
            self.assertEqual(self.recipient(approved, "--refresh", ids[1], "--refresh", unknown,
                                            "--out", request, answer="export\n", code=2),
                             "Invalid refresh selection\n")
            self.assertFalse(request.exists())
        args = ["--refresh", ids[4], "--refresh", ids[1], "--out", request]
        exact = "refresh %s\nrefresh %s\n" % (ids[1], ids[4])
        preview = self.recipient(approved, *args, answer="no\n", code=1)
        self.assertTrue(preview.startswith("PREVIEW\n" + exact))
        self.assertFalse(request.exists())
        self.recipient(approved, *args, answer="export\n")
        self.assertEqual(request.read_text(), exact)
        self.assertEqual(request.stat().st_mode & 0o777, 0o600)
        self.recipient(approved, "--refresh", ids[2], "--out", request, answer="export\n", code=2)
        self.assertEqual(request.read_text(), exact)

    def test_recipient_binds_ids_to_approved_subset_before_read(self):
        approved = self.approved("--decision", "aea5d5944a75")
        ids = self.report(approved, ["verified"])
        self.assertEqual(self.report(approved, ["missing_confirmation"], day="2026-11-11", code=2), ids)
        self.assertNotIn(ids[0], self.manifest.read_text())
        with mock.patch.object(compare.LocalRead, "call") as read:
            for path in (self.copy, self.manifest):
                original = path.read_bytes()
                path.write_bytes(original + b" ")
                with mock.patch("sys.stdout", io.StringIO()) as out:
                    self.assertEqual(compare.main(self.live_args(approved) + ["--recipient"]), 2)
                self.assertEqual(out.getvalue(), "Packet unverifiable\n")
                path.write_bytes(original)
            read.assert_not_called()
        self.copy.unlink()
        self.manifest.unlink()
        other = self.approved()
        self.assertNotIn(ids[0], self.recipient(other, code=2))
        self.assertEqual(self.recipient(other, "--refresh", ids[0], code=2),
                         "Invalid refresh selection\n")

    def invite(self, approved, name="invite", code=0):
        path = self.home / name
        run = subprocess.run([sys.executable, "-B", HERE / "exchange.py", "--approved", approved,
                              "--out", path], cwd=self.home, env={"HOME": str(self.home)},
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, code, run.stderr)
        if code == 0:
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        else:
            self.assertFalse(path.exists())
        return path

    def resolve(self, approved, invite, request, note="Tern", **kwargs):
        return self.command("compare.py", note, "--copy", self.copy, "--manifest", self.manifest,
                            "--approved", approved, "--exchange", invite, "--resolve", request, **kwargs)

    def export_preview(self, out, note, name="fixed.md"):
        decision = re.search(r"--decision ([0-9a-f]{12})", out)[1]
        digest = re.search(r"Digest of the pair: (sha256:[0-9a-f]{64})", out)[1]
        # Keep the two test processes on the same copy day even across midnight.
        copied = re.search(r"copied word for word from an Exograph memory on ([0-9-]+)", out)[1]
        fixed = self.home / name
        self.command("context_export.py", note, "--decision", decision, "--manifest",
                     "--copied", copied, "--out", fixed, "--approve", digest)
        self.assertIn(fixed.read_text(), out)
        return fixed, digest

    def reply(self, out, fixed, digest):
        tag = re.search(r"^Reply tag: ([0-9a-f]{24}\.[0-9a-f]{64})$", out, re.M)[1]
        return ["--reply", shutil.copy(fixed, self.home),
                shutil.copy(str(fixed) + ".revisions.json", self.home), digest, tag]

    def recheck(self, approved, request, *args, note="Tern", code=2):
        before = snapshot(self.folder)
        result = self.recipient(approved, "--recheck", request, *args, note=note, code=code)
        self.assertEqual(snapshot(self.folder), before)
        return result

    def test_replay_corrected_action_can_be_exported_with_the_preview_digest(self):
        approved = self.approved("--decision", "af4ef2ae67c7", day="2026-11-11")
        invite = self.invite(approved)
        sender = self.home, self.copy, self.manifest
        self.home = self.folder / "recipient"
        self.home.mkdir()
        self.copy = Path(shutil.copy(self.copy, self.home))
        self.manifest = Path(shutil.copy(self.manifest, self.home))
        ticket = Path(shutil.copy(invite, self.home))
        entry, = self.report(approved, ["outdated"], code=1)
        request = self.home / "request"
        self.recipient(approved, "--refresh", entry, "--exchange", ticket, "--retain", "--out", request,
                       answer="export\n")
        self.assertEqual(self.resolve(approved, ticket, request, code=2), "Invalid or spent request\n")
        receiver = self.home, self.copy, self.manifest
        ticket.unlink()
        self.home, self.copy, self.manifest = sender
        out = self.resolve(approved, invite, shutil.copy(request, self.home))
        self.assertIn("L16 replaced", out)
        self.assertIn("Rehearse a full day offline", out)
        self.assertNotIn("Load test the sync", out)
        self.copy, digest = self.export_preview(out, "Tern")
        self.manifest = self.home / "fixed.md.revisions.json"
        self.report(digest, ["verified"])
        fixed = self.copy
        self.home, self.copy, self.manifest = receiver
        reply = self.reply(out, fixed, digest)
        # This independently verified correction dropped the load test's source.
        self.assertEqual(self.recheck(approved, request, *reply), entry + " still_unknown\n")

    def test_only_the_retained_request_and_bound_replies_can_be_rechecked(self):
        approved = self.approved()
        entries = [row.split()[0] for row in self.recipient(approved, code=2).splitlines()[1:]]
        invite = self.invite(approved)
        second = self.invite(approved, "second")
        sender = self.home, self.copy, self.manifest
        self.home = self.folder / "recipient"
        self.home.mkdir()
        self.copy = Path(shutil.copy(self.copy, self.home))
        self.manifest = Path(shutil.copy(self.manifest, self.home))
        receiver = self.home, self.copy, self.manifest
        request = self.home / "request"
        other = self.home / "other"
        args = ["--retain", "--refresh", entries[1], "--refresh", entries[4]]
        self.recipient(approved, *args, "--exchange", invite, "--out", request, answer="no\n", code=1)
        self.assertFalse((self.home / ".context-export").exists())
        for ticket, path in ((invite, request), (second, other)):
            self.recipient(approved, *args, "--exchange", ticket, "--out", path, answer="export\n")
        for path in (self.home / ".context-export").iterdir():
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.home, self.copy, self.manifest = sender
        out = self.resolve(approved, invite, shutil.copy(request, self.home))
        fixed, digest = self.export_preview(out, "Tern")
        self.home, self.copy, self.manifest = receiver
        reply = self.reply(out, fixed, digest)
        self.assertEqual(self.recheck(approved, request, *reply),
                         "".join(entries[i] + " still_unknown\n" for i in (1, 4)))
        invalid = "Packet unverifiable\n"
        self.assertEqual(self.recheck(approved, other, *reply), invalid)
        self.assertEqual(self.recheck(approved, request, *reply, *reply), invalid)
        self.assertEqual(self.recheck(approved, request, *reply[:-1],
                                     reply[-1].replace(entries[1], entries[4])), invalid)
        # Even a key holder cannot substitute another claim in this very note.
        key = exchange.invitation_key(invite.read_bytes(), approved)
        secret = exchange.reply_key(key, request.read_bytes())
        swapped = exchange.reply_tag(secret, entries[4], digest)
        self.assertEqual(self.recheck(approved, request, *reply[:-1], swapped), invalid)
        self.assertEqual(self.recheck(approved, request, *reply, note="Gannet"), invalid)
        self.home, self.copy, self.manifest = sender
        self.assertEqual(self.recheck(approved, request, *reply), invalid)
        self.home, self.copy, self.manifest = receiver
        original = request.read_bytes()
        request.write_bytes(original[:-1])
        self.assertEqual(self.recheck(approved, request, *reply), invalid)
        request.write_bytes(original)
        Path(reply[1]).write_text("private")
        self.assertEqual(self.recheck(approved, request, *reply), invalid)

    def two_replies(self, position):
        approved = self.approved()
        invite = self.invite(approved)
        sender = self.home, self.copy, self.manifest
        self.home = self.folder / "receiver"
        self.home.mkdir()
        self.copy = Path(shutil.copy(self.copy, self.home))
        self.manifest = Path(shutil.copy(self.manifest, self.home))
        receiver = self.home, self.copy, self.manifest
        early = "2026-11-01"
        ids = self.report(approved, ["missing_confirmation"] * 7, day=early, code=2)
        request = self.home / "request"
        self.recipient(approved, "--exchange", invite, "--refresh", ids[position], "--refresh", ids[5],
                       "--retain", "--out", request, answer="export\n", day=early)
        self.home, self.copy, self.manifest = sender
        out = self.resolve(approved, invite, shutil.copy(request, self.home))
        _, first, second = out.split("LOCAL PREVIEW")
        one = self.export_preview(first, "Tern", "one.md")
        two = self.export_preview(second, "Tern", "two.md")
        self.home, self.copy, self.manifest = receiver
        replies = self.reply(second, *two) + self.reply(first, *one)
        return approved, request, replies, ids

    def test_two_bound_replies_verify_after_their_start_dates(self):
        approved, request, replies, ids = self.two_replies(0)
        self.assertEqual(self.recheck(approved, request, *replies, code=0),
                         ids[0] + " addressed\n" + ids[5] + " addressed\n")
        receipt, = (self.home / ".context-export").iterdir()
        receipt.write_bytes(receipt.read_bytes().replace(b"r", b"v", 1))
        self.assertEqual(self.recheck(approved, request, *replies), "Packet unverifiable\n")

    def replay_recheck(self, approved, request, replies, code):
        argv = ["--replay", "--on", DAY, "Tern", "--copy", self.copy, "--manifest", self.manifest,
                "--approved", approved, "--recipient", "--recheck", request, *replies]
        with mock.patch.dict(os.environ, HOME=str(self.home)), \
                mock.patch("sys.stdout", io.StringIO()) as out, \
                mock.patch("sys.stderr", io.StringIO()) as err:
            self.assertEqual(compare.main(list(map(str, argv))), code)
        self.assertEqual(err.getvalue(), "")
        return out.getvalue()

    def test_recheck_loses_a_source_between_recorded_pages(self):
        approved, request, replies, ids = self.two_replies(0)
        read = ce.Replay.call
        removed = False

        def interleave(client, tool, args):
            nonlocal removed
            ok, page = read(client, tool, args)
            # L15 cites the source. Lose it as the reader moves on to L16.
            if page["loc"]["lines"][0] == 16:
                removed = True
            if removed:
                for obs in page["lines"]:
                    for source in obs["sources"]:
                        if source["target"] == "Tern kickoff":
                            source["resolved"] = False
            return ok, page

        with mock.patch.object(ce, "read_note", partial(ce.read_note, page=5)), \
                mock.patch.object(ce.Replay, "call", interleave):
            result = self.replay_recheck(approved, request, replies, 2)
        self.assertEqual(result, f"{ids[0]} addressed\n{ids[5]} still_unknown\n")

    def test_recheck_restarts_a_mixed_revision_once(self):
        approved, request, replies, ids = self.two_replies(0)
        read = ce.Replay.call
        _, whole = ce.Replay(ce.RESPONSES).call("read", {
            "note": "Tern", "verbosity": "detailed", "max_lines": ce.PAGE})
        earlier = ce.digest(whole["text"].replace("ringing kit", "tools").encode())
        self.assertNotEqual(earlier, whole["loc"]["checksum"])
        starts = 0

        def interleave(client, tool, args):
            nonlocal starts
            ok, page = read(client, tool, args)
            if "lines" not in args:
                starts += 1
                if starts == 1:
                    page["loc"]["checksum"] = earlier
            return ok, page

        with mock.patch.object(ce, "read_note", partial(ce.read_note, page=5)), \
                mock.patch.object(ce.Replay, "call", interleave):
            result = self.replay_recheck(approved, request, replies, 0)
        self.assertEqual(result, f"{ids[0]} addressed\n{ids[5]} addressed\n")
        self.assertEqual(starts, 3)

    def test_recheck_pins_the_compared_code_revision(self):
        approved, request, replies, ids = self.two_replies(4)
        # Both passes would independently say "addressed". A different
        # visible code revision still needs a new check, only for its ID.
        replay = ce.Replay(ce.RESPONSES)
        pages = []
        for head in ("a", "b"):
            _, page = replay.call("read", {"note": "Tern", "verbosity": "detailed", "max_lines": ce.PAGE})
            anchor = next(obs["anchors"][0] for obs in page["lines"] if obs["anchors"])
            anchor.update(drift="none", head=head * 40)
            page["drift"] = []
            pages.append((True, page))
        for initial, code, state in ((pages[1], 0, "addressed"), (pages[0], 2, "still_unknown")):
            with mock.patch.object(ce.Replay, "call", side_effect=[initial, pages[1]]):
                result = self.replay_recheck(approved, request, replies, code)
            self.assertEqual(result, f"{ids[4]} {state}\n{ids[5]} addressed\n")

    def test_reference_order_is_not_revision_drift(self):
        note = ce.read_note(ce.Replay(ce.RESPONSES), "Tern")
        obs = note.at[15].obs
        obs["sources"].append({"target": "Order", "at": "m1", "resolved": True})
        for scope in (note, None):
            before = compare.observation_digest(obs, scope)
            obs["sources"].reverse()
            self.assertEqual(compare.observation_digest(obs, scope), before)
            obs["sources"][0]["at"] = "m3"
            self.assertNotEqual(compare.observation_digest(obs, scope), before)

    def test_correction_cannot_hide_an_unresolved_pointer(self):
        note = ce.read_note(ce.Replay(ce.RESPONSES), "Tern")
        old, new = note.at[16], note.at[20]
        # Model a previous correction whose target has since disappeared.
        old.obs.update(category="supersedes", pointers=[
            {"type": "supersedes", "target": "Tern", "line_id": "0" * 12, "resolved": False}])
        new.obs["sources"] = old.obs["sources"]
        selection = ce.Selection(note, DAY)
        current = {ce.digest(line.text.encode()): [line] for line in (old, new)}
        item = {"hash": ce.digest(old.text.encode())}
        revised = {"hash": ce.digest(new.text.encode()), "kind": selection.kind(new)}
        pair = {"revision": note.checksum, "items": [revised]}
        self.assertEqual(compare.status(revised, current, selection, True, True), "verified")
        self.assertEqual(compare.repair_status(item, pair, current, selection), "still_unknown")

    @unittest.skipUnless(os.name == "posix", "POSIX directory permissions")
    def test_existing_pending_directory_must_be_private(self):
        approved = self.approved()
        pending = self.home / ".context-export"
        pending.mkdir()
        pending.chmod(0o755)
        self.invite(approved, code=2)
        self.assertEqual(list(pending.iterdir()), [])
        pending.chmod(0o700)
        invite = self.invite(approved)
        entry = self.recipient(approved, code=2).splitlines()[2].split()[0]
        request = self.home / "request"
        self.recipient(approved, "--refresh", entry, "--exchange", invite, "--out", request,
                       answer="export\n")
        pending.chmod(0o755)
        self.assertEqual(self.resolve(approved, invite, request, code=2), "Invalid or spent request\n")
        pending.chmod(0o700)
        self.assertIn("L17 unchanged", self.resolve(approved, invite, request))

    def test_one_return_per_exchange_and_only_for_the_approved_pair(self):
        approved = self.approved()
        invite = self.invite(approved)
        other = self.invite(approved, "other")
        ids = [row.split()[0] for row in self.recipient(approved, code=2).splitlines()[1:]]
        request = self.home / "request"
        args = ["--exchange", invite, "--refresh", ids[1], "--refresh", ids[4], "--out", request]
        self.recipient(approved, *args, answer="no\n", code=1)
        self.assertFalse(request.exists())
        preview = self.recipient(approved, *args, answer="export\n")
        original = request.read_text()
        self.assertTrue(preview.startswith("PREVIEW\n" + original))
        self.assertRegex(original, r"^refresh %s\nrefresh %s\nexchange [a-f0-9]{64}\n\Z"
                         % (ids[1], ids[4]))
        self.assertEqual(request.stat().st_mode & 0o777, 0o600)
        invalid = "Invalid or spent request\n"
        self.assertEqual(self.resolve(approved, other, request, code=2), invalid)
        key = exchange.invitation_key(invite.read_bytes(), approved)
        untagged = "refresh %s\nrefresh %s\n" % (ids[1], ids[4])
        for altered in ("", untagged, original.replace(ids[1], ids[2]), original.replace(ids[1], "0" * 24),
                        original.replace(ids[1], ids[4]), original.split("\n", 1)[1],
                        original + "private/path\n", original[:-1], "x" * 65536,
                        exchange.request(key, approved, [ids[1], "0" * 24]),
                        exchange.request(key, approved, [ids[1], ids[1]]),
                        exchange.request(key, approved, [ids[4], ids[1]])):
            request.write_text(altered)
            self.assertEqual(self.resolve(approved, invite, request, code=2), invalid)
        request.write_text(original)
        pair = self.copy, self.manifest
        self.copy, self.manifest = self.home / "short.md", self.home / "short.md.revisions.json"
        short = self.approved("--decision", "aea5d5944a75")
        self.assertEqual(self.resolve(short, invite, request, code=2), invalid)
        self.copy, self.manifest = pair
        out = self.resolve(approved, invite, request)
        self.assertIn("L17 unchanged", out)
        self.assertIn("L18 unchanged", out)
        self.assertNotIn("spare tablet", out)
        self.assertEqual(self.resolve(approved, invite, request, code=2), invalid)
        # A second valid selection for the same exchange is also spent.
        request.unlink()
        self.recipient(approved, "--refresh", ids[2], "--exchange", invite, "--out", request,
                       answer="export\n")
        self.assertEqual(self.resolve(approved, invite, request, code=2), invalid)

    def test_sender_refuses_a_wider_preview_and_spends_even_on_denial(self):
        approved = self.approved()
        ids = [row.split()[0] for row in self.recipient(approved, code=2).splitlines()[1:]]
        request = self.home / "request"
        for note in ("Tern", "projects/petrel.md"):
            invite = self.invite(approved, Path(note).name)
            self.recipient(approved, "--refresh", ids[2], "--exchange", invite, "--out", request,
                           answer="export\n")
            out = self.resolve(approved, invite, request, note=note, code=2)
            if note == "Tern":
                self.assertIn("L14 unchanged", out)
                self.assertIn("No safe single-item preview", out)
                self.assertNotIn("network", out)
            else:
                self.assertEqual(out, "Cannot verify locally\n")
            self.assertEqual(self.resolve(approved, invite, request, code=2), "Invalid or spent request\n")
            request.unlink()

    def test_recipient_uses_only_scoped_read_and_checks_code_drift(self):
        approved = self.approved("--decision", "29d845d197ca")
        chain = ["--for", "person:mira", "--for", "agent:assistant"]
        args = self.live_args(approved) + ["--recipient", *chain, "--on", DAY]
        args[args.index("person:jonas")] = "agent:wren"
        read = {"note": "Tern", "verbosity": "detailed", "max_lines": ce.PAGE}
        _, body = ce.Replay(ce.RESPONSES).call("read", read)
        obs = next(item for item in body["lines"] if item["category"] == "file")
        for drift, state, code in (("none", "verified", 0), ("changed", "outdated", 1),
                                   ("gone", "outdated", 1), ("unresolved", "missing_confirmation", 2)):
            obs["anchors"][0]["drift"] = drift
            with mock.patch.object(subprocess, "run") as run, mock.patch("sys.stdout", io.StringIO()) as out:
                run.return_value = subprocess.CompletedProcess([], 0, json.dumps(body))
                self.assertEqual(compare.main(args), code)
                run.assert_called_once()
                self.assertEqual(run.call_args.args[0], [
                    "exograph", "call", "--root", str(self.home), "--as", "agent:wren",
                    *chain, "read", json.dumps(read)])
                self.assertRegex(out.getvalue(), r"^PREVIEW\n[0-9a-f]{24} " + state + r"\n\Z")
        report = self.home / "report.txt"
        preview = self.recipient(approved, "--out", report, code=1)
        self.assertFalse(report.exists())
        self.assertIn("Cancelled", preview)
        self.recipient(approved, "--out", report, answer="export\n", code=2)
        self.assertEqual(report.read_text(), preview.splitlines()[1] + "\n")

    def test_recipient_requires_evidence_even_for_a_stated_line(self):
        approved = self.approved("--decision", "aea5d5944a75")
        args = self.live_args(approved) + ["--recipient", "--on", DAY]
        _, body = ce.Replay(ce.RESPONSES).call("read", {
            "note": "Tern", "verbosity": "detailed", "max_lines": ce.PAGE})
        obs = next(item for item in body["lines"] if item["category"] == "supersedes")
        del obs["unsourced"]
        with mock.patch.object(subprocess, "run") as run, mock.patch("sys.stdout", io.StringIO()) as out:
            run.return_value = subprocess.CompletedProcess([], 0, json.dumps(body))
            self.assertEqual(compare.main(args), 2)
            self.assertRegex(out.getvalue(), r"^PREVIEW\n[0-9a-f]{24} missing_confirmation\n\Z")

    def test_sidecar_is_never_overwritten(self):
        self.manifest.write_text("mine")
        self.export("--out", self.copy, answer="export\n", code=2)
        self.assertFalse(self.copy.exists())
        self.assertEqual(self.manifest.read_text(), "mine")

    def test_failed_second_write_removes_only_the_new_manifest(self):
        def race(path, text):
            if path == str(self.copy):
                self.copy.write_text("another writer")
            write(path, text)

        write = ce.write
        with mock.patch.object(ce, "write", side_effect=race), mock.patch("sys.stderr", io.StringIO()):
            code = ce.main(["--replay", "Tern", "--on", DAY, "--out", str(self.copy), "--manifest"],
                           stdin=io.StringIO("export\n"), stdout=io.StringIO())
        self.assertEqual(code, 2)
        self.assertFalse(self.manifest.exists())
        self.assertEqual(self.copy.read_text(), "another writer")

    def live_args(self, approved):
        return ["Tern", "--copy", str(self.copy), "--manifest", str(self.manifest),
                "--approved", approved, "--root", str(self.home), "--as", "person:jonas"]

    def test_partial_read_is_no_evidence_of_removal(self):
        args = self.live_args(self.approved())
        partial = {"loc": {"note": "projects/tern.md", "vault": "team/survey",
                           "checksum": "sha256:" + "0" * 64}, "text": "", "truncated": True,
                   "next": [2, 3]}
        with mock.patch.object(compare.LocalRead, "call", side_effect=[
                (True, partial), (False, {"error": {"message": "private"}})]), \
                mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(compare.main(args), 2)
        self.assertEqual(out.getvalue().splitlines(), [
            "L%d unverifiable" % n for n in (20, 17, 14, 22, 18, 15, 19)])

    def test_incomplete_detailed_answer_is_no_evidence_of_removal(self):
        args = self.live_args(self.approved("--decision", "aea5d5944a75"))
        # Another revision without observation metadata, or only part of its text.
        text = "## Observations\n"
        loc = {"note": "projects/tern.md", "vault": "team/survey",
               "checksum": ce.digest(text.encode())}
        for fields in ({"text": text}, {"text": "", "lines": []}):
            body = {"loc": loc, "truncated": False, **fields}
            with mock.patch.object(subprocess, "run") as run, mock.patch("sys.stdout", io.StringIO()) as out:
                run.return_value = subprocess.CompletedProcess([], 0, json.dumps(body))
                self.assertEqual(compare.main(args), 2)
                self.assertEqual(out.getvalue(), "L20 unverifiable\n")

    def test_stalled_read_is_unverifiable(self):
        args = self.live_args(self.approved("--decision", "aea5d5944a75"))
        with mock.patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("read", 30)) as run, \
                mock.patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(compare.main(args), 2)
            self.assertEqual(run.call_args.kwargs.get("timeout"), 30)
            self.assertEqual(out.getvalue(), "L20 unverifiable\n")

    def test_tampering_is_refused_before_any_read(self):
        approved = self.approved()
        self.source = ["--root", self.home, "--as", "person:mira", "--binary", "missing-binary"]
        original = self.manifest.read_bytes()
        for ref in ["../../secret", "https://example.test", "0" * 64]:
            altered = json.loads(original)
            altered["items"][0]["hash"] = ref
            self.manifest.write_text(json.dumps(altered))
            self.assertEqual(self.compare(approved, code=2), ["Packet unverifiable"])
        self.manifest.write_bytes(original)
        self.copy.write_bytes(self.copy.read_bytes().replace(b"tablet", b"secret"))
        self.assertEqual(self.compare(approved, code=2), ["Packet unverifiable"])

    def test_invalid_fields_are_refused_even_with_matching_digest(self):
        self.approved()
        original = self.manifest.read_bytes()
        for key, value in (("version", True), ("revision", "unknown"), ("location", "/secret"), ("line", -1),
                           ("kind", "secret"), ("hash", "../../secret"), ("hash", "https://example.test")):
            with self.subTest(key=key, value=value):
                data = json.loads(original)
                target = data if key in data else data["items"][0]
                target[key] = value
                self.manifest.write_text(json.dumps(data))
                digest = ce.digest(self.manifest.read_bytes())
                self.assertEqual(self.compare(digest, code=2), ["Packet unverifiable"])

    @unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH for the live round trip")
    def test_recheck_restored_source_and_new_revocation(self):
        binary = str(Path(os.environ["EXOGRAPH"]).resolve())
        root = self.folder / "root"
        shutil.copytree(FIXTURE, root)
        note = (root / NOTE).with_name("gannet.md")
        plan = note.parent.parent / "sources/gannet-plan.md"
        saved = plan.read_bytes()
        order = plan.with_name("order.md")
        order.write_text("---\ntitle: Order\n---\n# Order\n")
        original = note.read_text().replace("[[Gannet plan]] @m2", "[[Order]] @m2")
        note.write_text(original)
        self.source = ["--binary", binary, "--root", root, "--as", "person:mira"]
        approved = self.approved(note="Gannet")
        sender = self.home, self.copy, self.manifest
        invite = self.invite(approved)
        second = self.invite(approved, "second")
        self.home = self.folder / "recipient"
        self.home.mkdir()
        self.copy = Path(shutil.copy(self.copy, self.home))
        self.manifest = Path(shutil.copy(self.manifest, self.home))
        receiver = self.home, self.copy, self.manifest
        self.source[-1] = "person:jonas"
        plan.unlink()
        first, asked = self.report(approved, ["verified", "withheld"], note="Gannet", code=2)
        request, other = self.home / "request", self.home / "other"
        for ticket, path in ((invite, request), (second, other)):
            self.recipient(approved, "--refresh", asked, "--exchange", shutil.copy(ticket, self.home),
                           "--retain", "--out", path, note="Gannet", answer="export\n")
            (self.home / ticket.name).unlink()
        self.home, self.copy, self.manifest = sender
        # Rephrase the very same decision, keeping its unavailable citation.
        note.write_text(original + (
            "- [supersedes] This month, move ringing records to the shared drive [[Gannet#^%s]] #stated "
            "(by:mira 2026-11-20) src:[[Gannet plan]] @m1 (2026-11-20)\n"
            % line_id(original, "[decision]")))
        # The other caller can produce a real, tagged preview for the same note.
        out = self.resolve(approved, second, shutil.copy(other, self.home), note="Gannet")
        fixed, digest = self.export_preview(out, "Gannet")
        self.home, self.copy, self.manifest = receiver
        wrong = self.reply(out, fixed, digest)
        self.assertEqual(self.recheck(approved, other, *wrong, note="Gannet"), "Packet unverifiable\n")
        self.home, self.copy, self.manifest = sender
        fixed.unlink()
        Path(str(fixed) + ".revisions.json").unlink()
        self.source[-1] = "person:mira"
        out = self.resolve(approved, invite, shutil.copy(request, self.home), note="Gannet")
        fixed, digest = self.export_preview(out, "Gannet")
        # Same issuer, note and valid reply tag, but a verified next action in
        # place of the requested decision. Only the lineage check distinguishes it.
        self.copy = self.home / "unrelated.md"
        self.manifest = self.home / "unrelated.md.revisions.json"
        unrelated = self.approved("--decision", line_id(original, "[next]"), note="Gannet")
        key = exchange.invitation_key(invite.read_bytes(), approved)
        tag = exchange.reply_tag(exchange.reply_key(key, request.read_bytes()), asked, unrelated)
        wrong = ["--reply", shutil.copy(self.copy, receiver[0]), shutil.copy(self.manifest, receiver[0]),
                 unrelated, tag]
        invite.unlink()
        self.home, self.copy, self.manifest = receiver
        self.source[-1] = "person:jonas"
        reply = self.reply(out, fixed, digest)
        self.assertEqual(self.recheck(approved, request, *wrong, note="Gannet"), "Packet unverifiable\n")
        corrected = note.read_text()
        note.write_text(re.sub(r"^- \[next\].*\n", "", corrected, flags=re.M))
        self.assertEqual(self.recheck(approved, request, *wrong, note="Gannet"), "Packet unverifiable\n")
        note.write_text(corrected)
        self.assertEqual(self.recheck(approved, request, *reply, note="projects/gannet.md"),
                         "Packet unverifiable\n")
        self.source[3] = self.folder / "other-root"
        self.assertEqual(self.recheck(approved, request, *reply, note="Gannet"), "Packet unverifiable\n")
        self.source[3] = root
        for change in (("--for", "person:mira"), ("--vault", "team/survey")):
            self.assertEqual(self.recheck(approved, request, *reply, *change, note="Gannet"),
                             "Packet unverifiable\n")
        self.assertEqual(self.recheck(approved, request, *reply, note="Gannet"),
                         asked + " still_unknown\n")
        # Restore just the source, leaving the replacement packet unchanged.
        plan.write_bytes(saved)
        self.assertEqual(self.recheck(approved, request, *reply, note="Gannet", code=0),
                         asked + " addressed\n")
        self.check_during_repair(approved, request, reply, first, asked, note, plan, order)
        # An older local root cannot establish withdrawal of the correction.
        note.write_text(original)
        self.assertEqual(self.recheck(approved, request, *reply, note="Gannet"),
                         asked + " still_unknown\n")
        # The sender's preview cannot settle a second, competing correction.
        note.write_text(corrected + corrected[len(original):].replace("the shared drive", "a binder"))
        self.assertEqual(self.recheck(approved, request, *reply, note="Gannet"),
                         asked + " still_unknown\n")
        note.write_text(corrected)
        order.unlink()
        self.assertEqual(self.recheck(approved, request, *reply, note="Gannet", code=1),
                         first + " newly_changed\n" + asked + " addressed\n")
        plan.unlink()
        self.assertEqual(self.recheck(approved, request, *reply, note="Gannet"),
                         first + " newly_changed\n" + asked + " still_unknown\n")
        self.source[-1] = "person:mira"
        self.assertEqual(self.recheck(approved, request, *reply, note="Gannet"), "Packet unverifiable\n")
        self.source[-1] = "person:jonas"
        note.unlink()
        self.assertEqual(self.recheck(approved, request, *reply, note="Gannet"),
                         first + " still_unknown\n" + asked + " still_unknown\n")

    def check_during_repair(self, approved, request, reply, first, asked, note, plan, order):
        """Change the fixture after a particular real, scoped page has been served."""
        config = self.source[3] / "exograph.toml"
        saved = {path: path.read_bytes() for path in (config, note, plan, order)}
        long_note = note.read_text() + "\n" * ce.PAGE
        later = ("- [supersedes] Keep records on paper [[Gannet#^%s]] #stated "
                 "(by:mira 2026-11-25) src:[[Gannet plan]] @m1 (2026-11-25)\n"
                 % line_id(long_note, "[supersedes]"))
        denied = config.read_text().replace('[people.jonas]\nteams = ["survey"]', '[people.jonas]')
        argv = [*self.source, "--on", DAY, "Gannet", "--copy", self.copy, "--manifest", self.manifest,
                "--approved", approved, "--recipient", "--recheck", request, *reply]
        homes = [self.folder / "sender", self.home]
        before = [snapshot(home) for home in homes]
        self.assertRegex(request.read_text(), r"^refresh %s\nexchange [a-f0-9]{64}\n\Z" % asked)
        read = compare.LocalRead.page

        def check(after, change, code, expected, repeat=False):
            calls = []

            def interleave(client, tool, args):
                self.assertEqual((client.who, tool), ("person:jonas", "read"))
                self.assertIn(args["note"], ("Gannet", "projects/gannet.md"))
                calls.append("lines" in args)
                self.assertLessEqual(len(calls), 7)
                result = read(client, tool, args)
                if len(calls) == after or (repeat and "lines" not in args):
                    change()
                return result

            note.write_text(long_note)
            try:
                with mock.patch.dict(os.environ, HOME=str(self.home)), \
                        mock.patch.object(compare.LocalRead, "page", interleave), \
                        mock.patch("sys.stdout", io.StringIO()) as out, \
                        mock.patch("sys.stderr", io.StringIO()) as err:
                    actual = compare.main(list(map(str, argv)))
                self.assertEqual((actual, out.getvalue(), err.getvalue()), (code, expected, ""))
                self.assertEqual(calls[:after], [False, True, False, True][:after])
                self.assertEqual([snapshot(home) for home in homes], before)
            finally:
                for path, data in saved.items():
                    path.write_bytes(data)

        # Source resolution can change behind a stable note checksum.
        check(1, plan.unlink, 2, asked + " still_unknown\n")
        check(3, plan.unlink, 2, asked + " still_unknown\n")
        check(1, order.unlink, 1, first + " newly_changed\n" + asked + " addressed\n")
        for after in (1, 2):
            check(after, lambda: note.write_text(long_note + later), 1, asked + " newly_changed\n")
            check(after, lambda: note.write_text(long_note + "Unrelated prose.\n"), 0, asked + " addressed\n")
        unknown = first + " still_unknown\n" + asked + " still_unknown\n"
        check(3, lambda: config.write_text(denied), 2, unknown)
        check(4, lambda: config.write_text(denied), 2, unknown)
        check(3, lambda: note.write_text(long_note + later), 2, unknown)
        check(3, lambda: note.write_text(long_note + "Unrelated prose.\n"), 2, unknown)
        check(1, lambda: note.write_text(note.read_text() + "More.\n"), 2, unknown, repeat=True)

    @unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH for the live round trip")
    def test_repair_across_homes(self):
        binary = str(Path(os.environ["EXOGRAPH"]).resolve())
        root = self.folder / "root"
        shutil.copytree(FIXTURE, root)
        note = (root / NOTE).with_name("gannet.md")
        original = note.read_text()
        self.source = ["--binary", binary, "--root", root, "--as", "person:mira"]
        approved = self.approved(note="Gannet")
        invite = self.invite(approved)
        sender = self.home, self.copy, self.manifest
        self.home = self.folder / "recipient"
        self.home.mkdir()
        self.copy = Path(shutil.copy(self.copy, self.home))
        self.manifest = Path(shutil.copy(self.manifest, self.home))
        ticket = Path(shutil.copy(invite, self.home))
        self.source[-1] = "person:jonas"
        ids = self.report(approved, ["verified"] * 2, note="Gannet")
        config = root / "exograph.toml"
        allowed = config.read_text()
        config.write_text(allowed.replace('[people.jonas]\nteams = ["survey"]', '[people.jonas]'))
        self.assertEqual(self.report(approved, ["withheld"] * 2, note="Gannet", code=2), ids)
        request = self.home / "request"
        args = ["--refresh", ids[1], "--exchange", ticket, "--retain", "--out", request]
        config.write_text(allowed)
        self.assertEqual(self.recipient(approved, *args, note="Gannet", answer="export\n", code=2),
                         "Invalid refresh selection\n")
        self.assertFalse(request.exists())
        # Losing just the source is enough, even though the note itself is readable.
        (note.parent.parent / "sources/gannet-plan.md").unlink()
        self.assertEqual(self.report(approved, ["withheld"] * 2, note="Gannet", code=2), ids)
        self.recipient(approved, *args, note="Gannet", answer="export\n")
        self.assertRegex(request.read_text(), r"^refresh %s\nexchange [a-f0-9]{64}\n\Z" % ids[1])
        self.assertEqual(self.resolve(approved, ticket, request, note="Gannet", code=2),
                         "Invalid or spent request\n")
        recipient = self.home
        original_pair = self.copy, self.manifest
        before = snapshot(recipient)
        self.home, self.copy, self.manifest = sender
        self.source[-1] = "person:mira"
        forged = self.home / "forged"
        forged.write_text(request.read_text().replace(ids[1], ids[0]))
        self.assertEqual(self.resolve(approved, invite, forged, note="Gannet", code=2),
                         "Invalid or spent request\n")
        returned = Path(shutil.copy(request, self.home))
        note.write_text(original + (
            "- [supersedes] Keep records on paper [[Gannet#^%s]] #stated (by:mira 2026-11-20) "
            "(unsourced - owner fiat, standup 2026-11-20)\n"
            "- [decision] Unrelated discovery #stated (by:mira 2026-11-21) "
            "(unsourced - owner fiat, standup 2026-11-21)\n" % line_id(original, "[decision]")))
        config.write_text(allowed.replace('[people.jonas]\nteams = ["survey"]', '[people.jonas]'))
        files = set(self.home.iterdir())
        out = self.resolve(approved, invite, returned, note="Gannet")
        self.assertEqual(set(self.home.iterdir()), files)
        self.assertEqual(snapshot(recipient), before)
        self.assertIn("L11 replaced", out)
        self.assertIn("Keep records on paper", out)
        for absent in ("Unrelated discovery", "ring pliers", "withheld", "jonas"):
            self.assertNotIn(absent, out)
        self.assertEqual(self.resolve(approved, invite, returned, note="Gannet", code=2),
                         "Invalid or spent request\n")
        # Only a separate export may write the new pair. Check the actual preview digest.
        fixed, digest = self.export_preview(out, "Gannet")
        self.assertEqual(snapshot(recipient), before)
        self.home = recipient
        self.copy, self.manifest = original_pair
        self.source[-1] = "person:jonas"
        reply = self.reply(out, fixed, digest)
        self.assertEqual(self.recheck(approved, request, *reply, note="Gannet"), ids[1] + " still_unknown\n")
        self.copy, self.manifest = map(Path, reply[1:3])
        self.report(digest, ["withheld"], note="Gannet", code=2)
        config.write_text(allowed)
        self.report(digest, ["verified"], note="Gannet")
        self.copy, self.manifest = original_pair
        self.assertEqual(self.recheck(approved, request, *reply, note="Gannet"), ids[1] + " still_unknown\n")

    @unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH for the live round trip")
    def test_recipient_round_trip(self):
        binary = str(Path(os.environ["EXOGRAPH"]).resolve())
        root = self.folder / "root"
        shutil.copytree(FIXTURE, root)
        config = root / "exograph.toml"
        config.write_text(config.read_text() +
                          '\n[agents.assistant]\nowner = "person:jonas"\nceiling = ["org"]\n'
                          '\n[agents.checker]\nowner = "person:jonas"\n')
        note = (root / NOTE).with_name("gannet.md")
        question = "- [question] Who checks? #stated (by:jonas 2026-11-09) src:[[Gannet plan]] @m2 (2026-11-09)\n"
        text = (note.read_text() + question +
                "- [rejected] Count twice #stated (by:mira 2026-11-10) "
                "(unsourced - owner fiat, standup 2026-11-10) (2026-11-10)\n"
                "- [todo] Check again #inferred (by:wren 2026-11-10) src:[[Gannet plan]] @m1 (2026-11-10)\n"
                "- [fact] Omitted label #stated (by:mira 2026-11-10) src:[[Hidden source]] (2026-11-10)\n")
        note.write_text(text)
        self.source = ["--binary", binary, "--root", root, "--as", "person:mira"]
        approved = self.approved(note="Gannet")
        self.assertNotIn("Omitted label", self.copy.read_text())
        self.home = self.folder / "recipient"
        self.home.mkdir()
        self.copy = Path(shutil.copy(self.copy, self.home))
        self.manifest = Path(shutil.copy(self.manifest, self.home))
        self.source[-1] = "person:jonas"
        missing = "missing_confirmation"
        initial = ["verified", "verified", missing, "verified", missing]
        ids = self.report(approved, initial, note="Gannet", code=2)
        direct = self.source
        self.source = [*direct[:-1], "agent:checker", "--for", "person:jonas"]
        self.assertEqual(self.report(approved, initial, note="Gannet", code=2), ids)
        self.source += ["--for", "agent:assistant"]
        self.assertEqual(self.report(approved, ["withheld"] * 5, note="Gannet", code=2), ids)
        self.source = direct
        correction = ("- [supersedes] New private label [[Gannet#^%s]] #stated "
                      "(by:mira 2026-11-20) (unsourced - owner fiat, standup 2026-11-20)\n"
                      % line_id(text, "[decision]"))
        note.write_text(text.replace(question, "") + correction)
        (note.parent.parent / "sources/gannet-plan.md").unlink()
        changed = ["withheld", "outdated", "outdated", "verified", missing]
        self.assertEqual(self.report(approved, changed, note="Gannet", code=2), ids)
        self.assertEqual(self.recipient(approved, "--refresh", ids[1], note="Gannet"),
                         "PREVIEW\nrefresh %s\n" % ids[1])
        config.write_text(config.read_text().replace('[people.jonas]\nteams = ["survey"]', '[people.jonas]'))
        self.assertEqual(self.report(approved, ["withheld"] * 5, note="Gannet", code=2), ids)
        self.source[-1] = "person:mira"
        self.assertEqual(self.report(approved, changed, note="Gannet", code=2), ids)
        note.unlink()
        self.assertEqual(self.report(approved, ["withheld"] * 5, note="Gannet", code=2), ids)

    @unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH for the live round trip")
    def test_round_trip(self):
        binary = str(Path(os.environ["EXOGRAPH"]).resolve())
        root = self.folder / "root"
        shutil.copytree(FIXTURE, root)
        # A second packet from a different vault, still visible after the team change.
        public = root / "vaults/org/projects/gannet.md"
        public.parent.mkdir(parents=True)
        (root / NOTE).with_name("gannet.md").rename(public)
        public.write_text(public.read_text().replace("[next]", "[next] @effective[2026-11,2027-01)"))
        self.source = ["--binary", binary, "--root", root, "--as", "person:mira"]
        self.copy, self.manifest = self.home / "other.md", self.home / "other.md.revisions.json"
        other = self.approved(note="Gannet")
        other_files = self.copy, self.manifest
        self.copy, self.manifest = self.home / "packet.md", self.home / "packet.md.revisions.json"
        approved = self.approved()
        self.home = self.folder / "recipient"
        self.home.mkdir()
        self.copy = Path(shutil.copy(self.copy, self.home))
        self.manifest = Path(shutil.copy(self.manifest, self.home))
        self.source[-1] = "person:jonas"
        initial = ["L%d unchanged" % n for n in (20, 17, 14, 22, 18, 15, 19)]
        self.assertEqual(self.compare(approved), initial)

        note = root / NOTE
        text = note.read_text()
        # Move the observations to a second page without changing their words.
        text = text.replace("## Observations", "\n" * ce.PAGE + "## Observations")
        note.write_text(text)
        self.assertEqual(self.compare(approved), initial)
        correction = CORRECTION % line_id(text, "[supersedes] Rehearse a full day offline")
        text = re.sub(r"^- \[question\].*\n", "", text, flags=re.M)
        note.write_text(text.replace("\n## Relations", correction + "\n## Relations"))
        subprocess.run([binary, "sync", "--root", root, "--no-fetch"], check=True,
                       env={"HOME": str(self.home), "PATH": os.defpath}, capture_output=True)
        changed = ["L20 replaced", "L17 withdrawn"] + initial[2:]
        self.assertEqual(self.compare(approved, code=1), changed)

        config = root / "exograph.toml"
        config.write_text(config.read_text().replace('[people.jonas]\nteams = ["survey"]', '[people.jonas]'))
        denied = ["L%d unverifiable" % n for n in (20, 17, 14, 22, 18, 15, 19)]
        self.assertEqual(self.compare(approved, code=2), denied)
        self.source[-1] = "person:mira"
        self.assertEqual(self.compare(approved, code=1), changed)
        note.write_bytes(note.read_bytes().replace(b"tablet", b"\xff"))
        self.assertEqual(self.compare(approved, code=2), denied)
        note.unlink()
        self.assertEqual(self.compare(approved, code=2), denied)
        self.source[-1] = "person:jonas"
        self.copy, self.manifest = [Path(shutil.copy(path, self.home)) for path in other_files]
        self.assertEqual(self.compare(other, "Gannet"), ["L12 unchanged", "L11 unchanged"])
        original = public.read_text()
        decision = line_id(original, "[decision]")
        correction = ("- [supersedes] Keep the records here [[Gannet#^%s]] #stated "
                      "(by:jonas 2026-11-30) (unsourced - owner fiat, standup 2026-11-30)\n" % decision)
        duplicate = next(line for line in original.splitlines() if line.startswith("- [decision]"))
        for extra in (duplicate, correction.replace("supersedes", "contradiction"),
                      correction.replace("#stated", "#inferred")):
            public.write_text(original + extra)
            self.assertEqual(self.compare(other, "Gannet", 2), ["L12 unchanged", "L11 unverifiable"])
        public.write_text(original + correction)
        self.assertEqual(self.compare(other, "Gannet", 1, "2027-01-01"),
                         ["L12 withdrawn", "L11 replaced"])


if __name__ == "__main__":
    unittest.main()
