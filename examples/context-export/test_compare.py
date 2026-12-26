"""Offline checks plus a round trip with EXOGRAPH set to the portable binary."""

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

    def approved(self, *args, note="Tern"):
        preview = self.export(*args, note=note)
        self.assertIn("the revision manifest below", preview)
        self.assertNotIn("Only the text above", preview)
        digest = re.search(r"^Digest of the pair: (sha256:[0-9a-f]{64})$", preview, re.M)[1]
        self.export(*args, "--out", self.copy, "--approve", digest, note=note)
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
                run.return_value.stdout = json.dumps(body)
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
