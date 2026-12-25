"""The recorded checksums must cover exactly the four archives and installer."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
import tarfile
import tempfile
import unittest

import check


class Candidate(unittest.TestCase):
    def test_matrix(self):
        files = {f"exograph-{check.NAME}-{t}.tar.gz" for t in check.TARGETS}
        files.add("install.sh")
        lines = check.SUMS.read_text().splitlines()
        self.assertEqual(len(lines), 5)
        for line in lines:
            digest, name = line.split()
            self.assertRegex(digest, "^[a-f0-9]{64}$")
            files.remove(name)
        self.assertFalse(files)

    def test_substitution_even_with_consistent_checksums(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            script = directory / "install.sh"
            script.write_bytes(b"substitute")
            sums = directory / "SHA256SUMS"
            sums.write_text(sha256(script.read_bytes()).hexdigest() + "  install.sh\n")
            with self.assertRaisesRegex(ValueError, "SHA256SUMS"):
                check.verify(directory)

    def test_binary_stamps(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            sums = directory / "SHA256SUMS"
            entries = {}
            for bad_target in (None, *check.TARGETS):
                for target in check.TARGETS:
                    stem = f"exograph-{check.NAME}-{target}"
                    path = directory / (stem + ".tar.gz")
                    revision = "unknown" if target == bad_target else check.REVISION
                    binary = f"exograph-revision={revision};".encode()
                    with tarfile.open(path, "w:gz") as archive:
                        info = tarfile.TarInfo(stem + "/exograph")
                        info.size = len(binary)
                        archive.addfile(info, BytesIO(binary))
                    entries[path.name] = sha256(path.read_bytes()).hexdigest()
                sums.write_text("".join(f"{v}  {k}\n" for k, v in entries.items()))
                if bad_target is None:
                    check.verify(directory, sums)
                else:
                    with self.assertRaisesRegex(ValueError, f"wrong revision for {bad_target}"):
                        check.verify(directory, sums)

    def test_corruption(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            sums = directory / "SHA256SUMS"
            sums.write_text(sha256(b"original").hexdigest() + "  install.sh\n")
            (directory / "install.sh").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "wrong SHA-256 for install.sh"):
                check.verify(directory, sums)


if __name__ == "__main__":
    unittest.main()
