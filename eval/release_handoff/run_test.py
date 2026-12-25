"""Which releases the check accepts, and which version their program must report.

    python3 eval/release_handoff/run_test.py

Needs no release: the archives here hold a program that only says a version.
"""

import hashlib
import io
from pathlib import Path
import tarfile
import tempfile
import unittest

import run

COMMIT = "-dev.0123456789ab"


def release(base, name, says):
    """A release of `name` for this machine, whose program says it is `says`."""
    made = run.install.Release(base, name, run.version_of(name))
    made.files.mkdir(parents=True)
    program = f'#!/bin/sh\necho "exograph {says}"\n'.encode()
    with tarfile.open(made.files / made.archive, "w:gz") as archive:
        member = tarfile.TarInfo(made.archive[:-len(".tar.gz")] + "/exograph")
        member.size, member.mode = len(program), 0o755
        archive.addfile(member, io.BytesIO(program))
    digest = hashlib.sha256((made.files / made.archive).read_bytes()).hexdigest()
    (made.files / "SHA256SUMS").write_text(f"{digest}  {made.archive}\n")
    script = (run.REPO / "install.sh").read_text()
    (made.files / "install.sh").write_text(script.replace("__EXOGRAPH_VERSION__", name))
    return made


class Names(unittest.TestCase):
    def test_a_release_or_a_prerelease_with_or_without_a_commit(self):
        for version in ("0.1.0", "0.2.0", "10.20.30", "0.2.0-rc.1", "0.2.0-rc.0", "1.0.0-rc.12"):
            for commit in ("", COMMIT):
                self.assertEqual(run.version_of("v" + version + commit), version)

    def test_nothing_else(self):
        for name in ("", "v", "0.2.0", "0.2.0-rc.1", "v0.2", "v0.2.0.1", "v0.2.0-", "v0.2.0-rc", "v0.2.0-rc.",
                     "v0.2.0-rc1", "v0.2.0-rc.x", "v0.2.0-rc.1.2", "v0.2.0-rc.01", "v0.02.0", "v0.2.0-RC.1",
                     "v0.2.0-beta.1", "v0.2.0-1", "v0.2.0+build", "v0.2.0-rc.1+build", "v0.2.0-rc.\u0661",
                     "v0.2.0-dev", "v0.2.0-dev.0123", "v0.2.0-dev.0123456789AB", "v0.2.0-dev.0123456789abc",
                     "v0.2.0-dev.0123456789ab-rc.1", "v0.2.0-rc.1-rc.2", " v0.2.0", "v0.2.0-rc.1\n", "v0.2.0/../x"):
            with self.subTest(name), self.assertRaisesRegex(ValueError, "expected vX.Y.Z or vX.Y.Z-rc.N"):
                run.version_of(name)


class Versions(unittest.TestCase):
    def install(self, name, says):
        with tempfile.TemporaryDirectory(prefix="release-handoff-test-") as tmp:
            base = Path(tmp).resolve()
            run.install.Machine(base / "machine").install(release(base / "new", name, says))

    def test_the_program_reports_the_tags_version(self):
        for name, says in (("v0.2.0", "0.2.0"), ("v0.2.0-rc.1", "0.2.0-rc.1"), ("v0.2.0-rc.1" + COMMIT, "0.2.0-rc.1")):
            with self.subTest(name):
                self.install(name, says)

    def test_another_version_is_refused(self):
        for name, says in (("v0.2.0-rc.1", "0.2.0"), ("v0.2.0-rc.1", "0.1.0"), ("v0.2.0-rc.1", "0.2.0-rc.10"),
                           ("v0.2.0-rc.1", "0.2.0-rc.2"), ("v0.2.0", "0.2.0-rc.1"),
                           ("v0.2.0-rc.1" + COMMIT, "0.2.0-rc.1" + COMMIT)):
            with self.subTest(f"{name}: {says}"), self.assertRaises(SystemExit) as refused:
                self.install(name, says)
            self.assertIn("Installed exograph " + says, str(refused.exception))


if __name__ == "__main__":
    unittest.main()
