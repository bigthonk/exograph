"""Check the unpacked exograph-release artifact of run 51730738049 offline."""

import hashlib
from pathlib import Path
import sys
import tarfile

REVISION = "57d5d5685eea0df479f9e1d4ec7f440a34df5cda"
NAME = "v0.1.0-dev." + REVISION[:12]
SUMS = Path(__file__).with_name("SHA256SUMS")
TARGETS = (
    "aarch64-apple-darwin",
    "aarch64-unknown-linux-musl",
    "x86_64-apple-darwin",
    "x86_64-unknown-linux-musl",
)


def verify(directory, reference=SUMS):
    if (directory / "SHA256SUMS").read_bytes() != reference.read_bytes():
        raise ValueError("SHA256SUMS differs from run 51730738049")
    for line in reference.read_text().splitlines():
        digest, name = line.split()
        path = directory / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"wrong SHA-256 for {name}")

    for target in TARGETS:
        stem = f"exograph-{NAME}-{target}"
        with tarfile.open(directory / (stem + ".tar.gz"), "r:gz") as archive:
            binary = archive.extractfile(stem + "/exograph").read()
        if f"exograph-revision={REVISION};".encode() not in binary:
            raise ValueError(f"wrong revision for {target}")
        print(hashlib.sha256(binary).hexdigest(), target)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python3 check.py <unpacked artifact directory>")
    verify(Path(sys.argv[1]))
