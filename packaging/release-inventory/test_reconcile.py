"""Offline CLI checks against a synthetic release-review directory."""

import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest

COMMAND = Path(__file__).with_name("reconcile.py").resolve()
X86 = "x86_64-unknown-linux-musl"
ARM = "aarch64-unknown-linux-musl"
MACS = ("aarch64-apple-darwin", "x86_64-apple-darwin")
REV = "a" * 40
NAME = "v1.2.3"


def sha(data):
    return hashlib.sha256(data).hexdigest()


class Reconcile(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        self.inventory = self.home / "review"
        (self.inventory / "results").mkdir(parents=True)
        self.candidate = self.inventory / "candidate.json"
        self.candidate.write_text(json.dumps(dict(name=NAME, revision=REV)))
        self.manifest = self.inventory / "SHA256SUMS"
        self.sums = []
        for target in (X86, ARM, *MACS):
            data = f"#!/bin/sh\ntouch ran\necho exograph 1.2.3\n# {target}\n".encode()
            stem = f"exograph-{NAME}-{target}"
            archive = self.home / (stem + ".tar.gz")
            with tarfile.open(archive, "w:gz") as out:
                member = tarfile.TarInfo(stem + "/exograph")
                member.size = len(data)
                out.addfile(member, io.BytesIO(data))
            with tarfile.open(archive) as source:
                binary = source.extractfile(stem + "/exograph").read()
            (self.home / target).write_bytes(binary)
            (self.home / target).chmod(0o755)
            digest = sha(archive.read_bytes())
            self.sums.append(f"{digest}  {archive.name}\n")
            result = dict(name=NAME, target=target, revision=REV,
                          archive_sha256=digest, binary_sha256=sha(binary))
            (self.inventory / "results" / (target + ".json")).write_text(json.dumps(result))
        self.manifest.write_text("".join(self.sums))

    def inspect(self, code, *args):
        proc = subprocess.run(
            [sys.executable, "-I", COMMAND, "--inventory", "review", *args],
            cwd=self.home, env={"HOME": str(self.home), "PATH": os.defpath},
            capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(proc.returncode, code, proc.stderr or proc.stdout)
        self.assertEqual(proc.stderr, "")
        self.assertNotIn(str(self.home), proc.stdout)
        self.assertFalse((self.home / "ran").exists())
        return json.loads(proc.stdout)

    def test_local_archive_extraction_and_symlink(self):
        archive = f"exograph-{NAME}-{X86}.tar.gz"
        link = self.home / "installed"
        link.symlink_to(X86)
        report = self.inspect(0, "--archive", X86, archive, "--asset", X86, X86,
                              "--binary", X86, "installed")
        self.assertEqual(report["release"], dict(name=NAME, revision=REV))
        self.assertEqual([r["status"] for r in report["entries"]], ["matched"] * 3)
        self.assertEqual(report["entries"][2]["matching_assets"], [2])
        self.assertEqual(link.readlink(), Path(X86))
        (self.home / archive).write_bytes(b"other archive")
        report = self.inspect(1, "--archive", X86, archive, "--binary", X86, "installed")
        self.assertEqual([r["status"] for r in report["entries"]], ["mismatch", "matched"])

    def test_same_version_other_bytes_and_two_targets(self):
        other = (self.home / X86).read_bytes() + b"# different build\n"
        (self.home / "other").write_bytes(other)
        report = self.inspect(1, "--asset", X86, "other", "--binary", X86, "other",
                              "--binary", ARM, ARM, "--asset", ARM, ARM, "--binary", X86, ARM)
        self.assertEqual([r["status"] for r in report["entries"]],
                         ["mismatch", "mismatch", "matched", "matched", "mismatch"])
        self.assertEqual(report["entries"][1]["matching_assets"], [1])
        self.assertEqual(report["entries"][-1]["matching_assets"], [4])
        self.assertEqual(report["entries"][-1]["target"], X86)

    def test_macos_targets_and_explicit_helper_link(self):
        (self.home / "installer.py").write_text(f'REV = "{REV}"\n')
        (self.home / "link").symlink_to("installer.py")
        report = self.inspect(0, "--binary", MACS[0], MACS[0], "--binary", MACS[1], MACS[1],
                              "--helper", "link")
        self.assertEqual([r["status"] for r in report["entries"]],
                         ["matched", "matched", "pin-match"])

    def test_unknown_target_is_a_usage_error(self):
        proc = subprocess.run(
            [sys.executable, "-I", COMMAND, "--inventory", "review", "--binary", "../bad", X86],
            cwd=self.home, env={"HOME": str(self.home), "PATH": os.defpath},
            capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("expected a release target", proc.stderr)
        self.assertNotIn("../bad", proc.stderr)

    def test_absent_or_ambiguous_manifest(self):
        self.manifest.unlink()
        for text in (None, self.sums[1], self.sums[0] * 2, "invalid"):
            if text is not None:
                self.manifest.write_text(text)
            report = self.inspect(2, "--binary", X86, X86, "--asset", X86, X86)
            self.assertEqual(report["entries"][0]["status"], "unknown")
            self.assertEqual(report["entries"][0]["matching_assets"], [2])

    def test_wrong_result_never_becomes_binary_evidence(self):
        path = self.inventory / "results" / (X86 + ".json")
        good = json.loads(path.read_text())
        for key, value in (("revision", "b" * 40), ("name", "v0.1.0"), ("target", ARM),
                           ("archive_sha256", "1" * 64), ("binary_sha256", None)):
            path.write_text(json.dumps({**good, key: value}))
            report = self.inspect(2, "--asset", X86, X86, "--binary", ARM, ARM)
            self.assertEqual([r["status"] for r in report["entries"]], ["unknown", "matched"])

    def test_duplicate_result_fields_or_oversized_record(self):
        path = self.inventory / "results" / (X86 + ".json")
        text = path.read_text()
        for bad in ('{"binary_sha256":"other",' + text[1:], text + " " * 1048576):
            path.write_text(bad)
            report = self.inspect(2, "--binary", X86, X86)
            self.assertEqual(report["entries"][0]["status"], "unknown")

    def test_declared_source_and_build(self):
        (self.home / "build").write_bytes(b"checkout build")
        (self.home / "installed").write_bytes(b"checkout build")
        report = self.inspect(1, "--source", "build", "--binary", X86, "installed")
        self.assertEqual(report["entries"][0]["status"], "source")
        self.assertTrue(report["entries"][1]["matches_source"])
        self.assertEqual(report["entries"][1]["status"], "mismatch")

    def test_pin_is_separate_from_binary(self):
        helper = self.home / "installer.py"
        helper.write_text('REV = "' + "b" * 40 + '"\nopen("ran", "w")\n')
        report = self.inspect(1, "--binary", X86, X86, "--helper", "installer.py")
        self.assertEqual([r["status"] for r in report["entries"]], ["matched", "pin-mismatch"])
        helper.write_text(f'REV = "{REV}"\n')
        self.assertEqual(self.inspect(0, "--helper", helper)["entries"][0]["status"], "pin-match")
        for extra in ("REV = dynamic()", f'REV = "{REV}"\nREV = "{REV}"', "# no pin", "???"):
            helper.write_text(extra)
            self.assertEqual(self.inspect(2, "--helper", helper)["entries"][0]["status"], "unknown")

    def test_unavailable_files_and_private_paths(self):
        (self.home / "dangling").symlink_to("absent")
        os.mkfifo(self.home / "pipe")
        report = self.inspect(2, "--binary", X86, "dangling", "--source", "pipe",
                              "--helper", "private-name", "--binary", ARM, ARM)
        self.assertNotIn("private-name", str(report))
        self.assertEqual([r["status"] for r in report["entries"]],
                         ["unknown", "unknown", "unknown", "matched"])

    def test_inventory_does_not_follow_links(self):
        for path in (self.manifest, self.inventory / "results" / (X86 + ".json")):
            outside = self.home / path.name
            path.rename(outside)
            path.symlink_to(outside)
            report = self.inspect(2, "--binary", X86, X86)
            self.assertEqual(report["entries"][0]["status"], "unknown")
            outside.replace(path)
        results = self.inventory / "results"
        results.rename(self.home / "outside-results")
        results.symlink_to("../outside-results")
        report = self.inspect(2, "--binary", X86, X86)
        self.assertEqual(report["entries"][0]["status"], "unknown")
        self.candidate.rename(self.home / "outside")
        self.candidate.symlink_to("../outside")
        report = self.inspect(2, "--binary", X86, X86)
        self.assertIsNone(report["release"])
        self.assertEqual(report["entries"][0]["status"], "unknown")

    def test_missing_candidate_and_ambiguous_json(self):
        helper = self.home / "installer.py"
        helper.write_text(f'REV = "{REV}"\n')
        self.candidate.unlink()
        duplicate = '{"name":"v0.1.0", "name":"%s", "revision":"%s"}' % (NAME, REV)
        for text in (None, duplicate, "[]", "{"):
            if text is not None:
                self.candidate.write_text(text)
            report = self.inspect(2, "--helper", helper, "--binary", X86, X86)
            self.assertIsNone(report["release"])
            self.assertEqual([r["status"] for r in report["entries"]], ["unknown", "unknown"])

    def test_mismatch_survives_incomplete_evidence(self):
        (self.inventory / "results" / (X86 + ".json")).unlink()
        report = self.inspect(2, "--binary", X86, X86, "--binary", ARM, X86)
        self.assertEqual([r["status"] for r in report["entries"]], ["unknown", "mismatch"])


if __name__ == "__main__":
    unittest.main()
