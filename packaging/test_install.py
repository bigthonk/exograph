#!/usr/bin/env python3
"""Installs a built release on this machine with its install.sh, twice: on a clean
machine, and over the original implementation, version 0.1.0, on a root that the
original made and indexed.

    packaging/build.sh <target> <name> dist && packaging/checksums.sh <name> dist
    python3 packaging/test_install.py --release dist --name <name>

`--release` is the directory with the archives, SHA256SUMS and install.sh. The original's
archive is downloaded from its GitHub release and compared with the checksum below;
`--original` names a directory that already has it. Homes, roots and repositories are
made in a temporary directory, and nothing outside it is written. Needs git, sh, tar and
curl or wget. Python standard library only, 3.9 or later.
"""
import argparse
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
ORIGINAL = "v0.1.0"
ORIGINAL_URL = "https://github.com/bigthonk/exograph/releases/download/" + ORIGINAL
# The archives' lines of the SHA256SUMS published with v0.1.0.
ORIGINAL_SUMS = {
    "aarch64-apple-darwin": "1098bc9e50a0a930fcf35e3786a02d07c69dcb6e16c4c81396ccb326263c3de6",
    "aarch64-unknown-linux-musl": "9f8dff0eeda3a7327efcca5defef4f17df3fd4b5c52e0bbba97a9e30a1ee843e",
    "x86_64-apple-darwin": "f01d6f0fd0a94c855cb789bb55043c664baad8064a4391dc0ca71c5c330994b6",
    "x86_64-unknown-linux-musl": "818dbeb7da3e01b9429b8432844cfff0cabf5f85afd4a42a1b214e3672bdadd0",
}


def this_target():
    """The build that install.sh must choose here."""
    system, machine = os.uname().sysname, os.uname().machine
    arch = {"arm64": "aarch64", "amd64": "x86_64"}.get(machine, machine)
    return arch + {"Darwin": "-apple-darwin", "Linux": "-unknown-linux-musl"}[system]


class Machine:
    """A home directory of its own, in which exograph is installed and run."""

    def __init__(self, base, releases):
        self.home = base / "home"
        self.home.mkdir(parents=True)
        self.releases = releases
        self.bin = self.home / ".local/bin/exograph"
        self.root = self.home / "exograph"
        # Nothing of the caller's environment but PATH, so no EXOGRAPH_ setting gets in.
        self.env = {
            "HOME": str(self.home),
            "PATH": "%s:%s" % (self.bin.parent, os.environ["PATH"]),
            "USER": "alice",
            "EXOGRAPH_DOWNLOAD_URL": releases.as_uri(),
        }

    def run(self, *args):
        r = subprocess.run([str(a) for a in args], env=self.env, cwd=self.home, capture_output=True, text=True)
        assert r.returncode == 0, "%s: exit %d\n%s%s" % (args, r.returncode, r.stdout, r.stderr)
        return r.stdout

    def install(self, name, version):
        """Runs the install.sh of release `name`; the binary must then report `version`."""
        out = self.run("sh", self.releases / "download" / name / "install.sh")
        assert "Installing exograph %s (%s)" % (name, this_target()) in out, out
        assert "Installed exograph %s at %s" % (version, self.bin) in out, out
        assert [p.name for p in self.bin.parent.iterdir()] == ["exograph"], "files left beside the binary"
        assert self.run("exograph", "--version") == "exograph %s\n" % version

    def call(self, tool, **arguments):
        return json.loads(self.run("exograph", "call", "--as", "person:alice", tool, json.dumps(arguments)))

    def write(self, note, title, text):
        self.call("note_append", note=note, title=title,
                  observations=[{"category": "fact", "text": text, "provenance": "stated", "unsourced": "Alice said so"}])

    def finds(self, query, scope):
        return [h for h in self.call("search", query=query)["hits"] if h["scope"] == scope]


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=Alice", "-c", "user.email=alice@example.com", *args],
                   check=True, stdout=subprocess.DEVNULL)


def clean_install(base, releases, name, version):
    m = Machine(base, releases)
    m.install(name, version)
    m.run("exograph", "init", "--name", "alice", "--no-clients")
    assert m.call("status")["server"]["version"] == version
    m.write("harbour.md", "Harbour", "The harbour crane is painted teal.")
    m.run("exograph", "sync")
    assert m.finds("teal", "notes"), "the note is not found"


def upgrade(base, releases, name, version):
    m = Machine(base, releases)
    m.install(ORIGINAL, ORIGINAL[1:])
    code = m.home / "code"
    code.mkdir()
    git(code, "init", "--quiet", "--initial-branch=main")
    (code / "lib.rs").write_text("pub fn larkspur_total() -> u32 {\n    7\n}\n")
    git(code, "add", "lib.rs")
    git(code, "commit", "--quiet", "--message=Add larkspur_total")
    m.run("exograph", "init", "--name", "alice", "--no-clients", "--repo", code)
    m.write("harbour.md", "Harbour", "The harbour crane is painted teal.")
    assert json.loads(m.run("exograph", "sync"))["ok"]
    assert m.finds("teal", "notes") and m.finds("larkspur_total", "code"), "the original does not find its own root"
    kept = [m.root / "exograph.toml", *(p for p in (m.root / "vaults").rglob("harbour.md"))]
    assert len(kept) == 2, kept
    before = [p.read_bytes() for p in kept]

    m.install(name, version)
    assert [p.read_bytes() for p in kept] == before, "installing changed the root"
    # The root is used as it is: no init, and no step between the two versions.
    assert m.call("status")["server"]["version"] == version
    assert json.loads(m.run("exograph", "sync", "--no-fetch"))["ok"]
    assert m.finds("teal", "notes"), "the original's note is not found"
    assert m.finds("larkspur_total", "code"), "the original's mirror is not indexed"
    assert "teal" in json.dumps(m.call("read", note="harbour.md"))
    m.write("quay.md", "Quay", "The quay is closed on Mondays.")
    m.run("exograph", "sync", "--no-fetch")
    assert m.finds("Mondays", "notes"), "a new note is not found"
    assert [p.read_bytes() for p in kept] == before, "the new version changed the original's files"


def lay_out(releases, name, source, original):
    """`<releases>/download/<tag>/` for both releases, as GitHub serves them."""
    new = releases / "download" / name
    shutil.copytree(source, new)
    old = releases / "download" / ORIGINAL
    old.mkdir()
    archive = "exograph-%s-%s.tar.gz" % (ORIGINAL, this_target())
    if original:
        shutil.copy(original / archive, old / archive)
    else:
        with urllib.request.urlopen("%s/%s" % (ORIGINAL_URL, archive), timeout=120) as r:
            (old / archive).write_bytes(r.read())
    expected = ORIGINAL_SUMS[this_target()]
    actual = hashlib.sha256((old / archive).read_bytes()).hexdigest()
    assert actual == expected, "%s has SHA-256 %s, not %s" % (archive, actual, expected)
    (old / "SHA256SUMS").write_text("%s  %s\n" % (expected, archive))
    script = (HERE.parent / "install.sh").read_text()
    (old / "install.sh").write_text(script.replace("__EXOGRAPH_VERSION__", ORIGINAL))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", required=True, type=pathlib.Path)
    ap.add_argument("--name", required=True, help="the release's name, such as v0.2.0")
    ap.add_argument("--original", type=pathlib.Path, help="a directory with the archive of " + ORIGINAL)
    a = ap.parse_args()
    version = subprocess.run([str(HERE / "version.sh")], check=True, capture_output=True, text=True).stdout.strip()
    with tempfile.TemporaryDirectory(prefix="exograph-install-") as tmp:
        base = pathlib.Path(tmp).resolve()
        releases = base / "releases"
        lay_out(releases, a.name, a.release, a.original)
        clean_install(base / "clean", releases, a.name, version)
        print("clean install of %s (%s): ok" % (a.name, this_target()))
        upgrade(base / "upgrade", releases, a.name, version)
        print("upgrade from the original %s to %s (%s): ok" % (ORIGINAL, a.name, this_target()))


if __name__ == "__main__":
    main()
