#!/usr/bin/env python3
"""Installs a built release on this machine with its install.sh, twice: on a clean
machine, where the web UI is asked for its pages too, and over the original
implementation, version 0.1.0, on a root that the original made and indexed.

    packaging/build.sh <target> <name> dist && packaging/checksums.sh <name> dist
    python3 packaging/test_install.py --release dist --name <name>

`--release` is the directory with the archives, SHA256SUMS and install.sh. The original's
archive is downloaded from its GitHub release and compared with the checksum below;
`--original` names a directory that already has it. Homes, roots and repositories are
made in a temporary directory, and nothing outside it is written. Needs git, sh, tar and
curl (wget reads no file:// URL). Python standard library only, 3.9 or later.
"""
import argparse
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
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

# The line of the note that both tests write.
TEAL = "The harbour crane is painted teal."
# The line of the note that the new version writes after an upgrade.
QUAY = "The quay is closed on Mondays."


def check(ok, *said):
    """Not `assert`, which PYTHONOPTIMIZE switches off."""
    if not ok:
        sys.exit("test_install: " + " ".join(str(s) for s in said))


def this_target():
    """The build that install.sh must choose here."""
    system, machine = os.uname().sysname, os.uname().machine
    if system == "Darwin" and machine == "x86_64":
        # Under Rosetta, on Apple silicon, install.sh takes the native build.
        r = subprocess.run(["sh", "-c", "sysctl -n sysctl.proc_translated 2>/dev/null || true"],
                           capture_output=True, text=True)
        machine = "arm64" if r.stdout.strip() == "1" else machine
    arch = {"arm64": "aarch64", "amd64": "x86_64"}.get(machine, machine)
    return arch + {"Darwin": "-apple-darwin", "Linux": "-unknown-linux-musl"}[system]


class Release:
    """One release, laid out as GitHub serves it: <base>/download/<name>/<file>."""

    def __init__(self, base, name, version):
        self.base, self.name, self.version = base, name, version
        self.files = base / "download" / name
        self.archive = "exograph-%s-%s.tar.gz" % (name, this_target())

    def binary(self):
        """The SHA-256 of the executable in this machine's archive."""
        with tarfile.open(self.files / self.archive) as t:
            member = "%s/exograph" % self.archive[:-len(".tar.gz")]
            return hashlib.sha256(t.extractfile(member).read()).hexdigest()


class Machine:
    """A home directory of its own, in which exograph is installed and run."""

    def __init__(self, base):
        self.home = base / "home"
        self.home.mkdir(parents=True)
        (base / "tmp").mkdir()
        self.bin = self.home / ".local/bin/exograph"
        self.root = self.home / "exograph"
        # Nothing of the caller's environment but PATH, so no EXOGRAPH_ or GIT_ setting
        # gets in, and git reads no configuration but the repository's.
        self.env = {
            "HOME": str(self.home),
            "PATH": "%s:%s" % (self.bin.parent, os.environ["PATH"]),
            "USER": "alice",
            "TMPDIR": str(base / "tmp"),
            "GIT_CONFIG_NOSYSTEM": "1",
        }

    def run(self, *args, **env):
        r = subprocess.run([str(a) for a in args], env={**self.env, **env}, cwd=self.home,
                           capture_output=True, text=True)
        check(r.returncode == 0, args, "exit", r.returncode, "\n" + r.stdout + r.stderr)
        return r.stdout

    def git(self, repo, *args):
        self.run("git", "-C", repo, "-c", "user.name=Alice", "-c", "user.email=alice@example.com", *args)

    def install(self, release):
        """Runs the release's install.sh, which must leave the archive's own executable."""
        out = self.run("sh", release.files / "install.sh", EXOGRAPH_DOWNLOAD_URL=release.base.as_uri())
        check("Installing exograph %s (%s)" % (release.name, this_target()) in out, out)
        check("Installed exograph %s at %s" % (release.version, self.bin) in out, out)
        check([p.name for p in self.bin.parent.iterdir()] == ["exograph"], "files left beside the binary")
        # Two releases can report one version, so the bytes say which is installed.
        self.archive = release.files / release.archive
        check(self.digest() == release.binary(), self.bin, "is not the executable of", release.archive)
        check(self.run("exograph", "--version") == "exograph %s\n" % release.version, "another version is reported")
        return out

    def digest(self):
        return hashlib.sha256(self.bin.read_bytes()).hexdigest()

    def call(self, tool, **arguments):
        return json.loads(self.run("exograph", "call", "--as", "person:alice", tool, json.dumps(arguments)))

    def write(self, note, title, text):
        self.call("note_append", note=note, title=title,
                  observations=[{"category": "fact", "text": text, "provenance": "stated",
                                 "unsourced": "Alice said so"}])

    def sync(self, *flags):
        check(json.loads(self.run("exograph", "sync", *flags))["ok"], "sync is not ok")

    def sqlite_files(self):
        """Catch sidecars by name and SQLite databases even under a new name."""
        files = {}
        for path in (self.root / "index").rglob("*"):
            if path.is_file():
                data = path.read_bytes()
                if ".sqlite" in path.name or data.startswith(b"SQLite format 3\0"):
                    files[path.relative_to(self.root)] = hashlib.sha256(data).digest()
        return files

    def portable_index(self, legacy):
        index = self.root / "index/rattle-v1"
        for name in ("vault/index", "vault/stamp"):
            path = index / name
            check(path.is_file() and path.stat().st_size, "missing or empty", path)
        check(self.sqlite_files() == legacy, "portable build added, removed or changed SQLite files")

    def web_ui(self):
        """The installed executable must serve the built web UI, and its API."""
        server = subprocess.Popen(["exograph", "ui", "--root", str(self.root), "--as", "person:alice",
                                   "--port", "0"], env=self.env, cwd=self.home, text=True,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        # Ends the read below when the server says nothing, and the server in any case.
        timer = threading.Timer(60, server.kill)
        timer.start()
        try:
            said, link = "", None
            while link is None:
                line = server.stderr.readline()
                check(line, "exograph ui gave no link:\n" + said)
                said += line
                link = re.search(r"(http://127\.0\.0\.1:\d+)/#token=(\S+)", line)
            # Reads on, so that a full pipe cannot stop the server.
            threading.Thread(target=server.stderr.read, daemon=True).start()
            # No proxy of the caller's: the server is on this machine.
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

            def get(path, media, **headers):
                request = urllib.request.Request(link[1] + path, headers=headers)
                with opener.open(request, timeout=30) as r:
                    kind, text = r.headers.get("Content-Type", "").split(";")[0], r.read().decode()
                check(kind == media and text.strip(), path, "is", kind, "of", len(text), "characters")
                return text

            page = get("/", "text/html")
            check('<div id="root">' in page, "the web UI is not built in:\n" + page)
            files = re.findall(r'"(/assets/[^"]+)"', page)
            check({f.rsplit(".", 1)[1] for f in files} >= {"js", "css"}, "no script or no style in", page)
            for f in files:
                get(f, "text/css" if f.endswith(".css") else "text/javascript")
            # The archive has the notices that the web UI serves.
            with tarfile.open(self.archive) as t:
                stem = self.archive.name[:-len(".tar.gz")]
                notices = t.extractfile(stem + "/THIRD-PARTY-LICENSES.txt").read().decode()
                guide = t.extractfile(stem + "/README.md").read().decode()
            check("./exograph demo" in guide, "missing archive quickstart")
            for link in re.findall(r"\]\(([^)]+)\)", guide):
                check(link.startswith("https://"), "archive guide links outside the archive:", link)
            check(get("/licenses.txt", "text/plain").strip() in notices, "the archive lacks the notices of the web UI")
            session = get("/api/session", "application/json", Authorization="Bearer " + link[2])
            check("person:alice" in session, session)
        finally:
            timer.cancel()
            server.kill()
            server.wait()

    def must_find(self, query, scope, file):
        """The one hit for `query` must be in `file`, of the vault or of the repository."""
        hits = self.call("search", query=query)["hits"]
        found = [(h["scope"], h["loc"].get("note", h["loc"].get("path"))) for h in hits]
        check(found == [(scope, file)], query, "is found in", found, "not in", (scope, file))


def clean_install(base, new):
    m = Machine(base)
    out = m.install(new)
    check("exograph demo" in out, out)
    demo = m.run("exograph", "demo")
    check(re.search(r"^Current +The launch is Friday\.", demo, re.MULTILINE), demo)
    check(not m.root.exists(), "demo created the user's memory")
    m.run("exograph", "init", "--name", "alice", "--no-clients")
    check(not m.sqlite_files(), "portable init created SQLite files")
    check(m.call("status")["server"]["version"] == new.version, "status reports another version")
    m.write("harbour.md", "Harbour", TEAL)
    m.sync()
    m.must_find("teal", "notes", "harbour.md")
    m.portable_index({})
    m.web_ui()
    m.portable_index({})


def upgrade(base, old, new):
    m = Machine(base)
    out = m.install(old)
    check("exograph demo" not in out, out)
    original = m.digest()
    code = m.home / "code"
    code.mkdir()
    m.git(code, "init", "--quiet", "--initial-branch=main")
    (code / "lib.rs").write_text("pub fn larkspur_total() -> u32 {\n    7\n}\n")
    m.git(code, "add", "lib.rs")
    m.git(code, "commit", "--quiet", "--message=Add larkspur_total")
    m.run("exograph", "init", "--name", "alice", "--no-clients", "--repo", code)
    m.write("harbour.md", "Harbour", TEAL)
    m.sync()
    m.must_find("teal", "notes", "harbour.md")
    m.must_find("larkspur_total", "code", "lib.rs")
    legacy = m.sqlite_files()
    check(pathlib.Path("index/catalog-v1.sqlite") in legacy and
          any(p.is_relative_to("index/shards") and p.suffix == ".sqlite" for p in legacy),
          "expected an original catalog and shard before upgrade")
    kept = [m.root / "exograph.toml", *(m.root / "vaults").rglob("harbour.md")]
    check(len(kept) == 2, "one note should be on disk:", kept)
    before = [p.read_bytes() for p in kept]

    m.install(new)
    check(m.digest() != original, "the original's executable is still installed")
    check([p.read_bytes() for p in kept] == before, "installing changed the root")
    # The root is used as it is: no init, and no step between the two versions. The rewrite
    # keeps an index of its own beside the original's. Notes are read and found at once, and
    # a repository after the first index, which `sync` or a running server makes.
    check(m.call("status")["server"]["version"] == new.version, "status reports another version")
    check(TEAL in json.dumps(m.call("read", note="harbour.md")), "the original's note is not read")
    m.must_find("teal", "notes", "harbour.md")
    m.sync("--no-fetch")
    m.must_find("teal", "notes", "harbour.md")
    m.must_find("larkspur_total", "code", "lib.rs")
    m.portable_index(legacy)
    check(any(p.is_file() and p.stat().st_size for p in (m.root / "index/rattle-v1/repos").rglob("state")),
          "missing portable repository index")
    m.write("quay.md", "Quay", QUAY)
    m.sync("--no-fetch")
    m.must_find("Mondays", "notes", "quay.md")
    m.must_find("teal", "notes", "harbour.md")
    m.must_find("larkspur_total", "code", "lib.rs")
    check([p.read_bytes() for p in kept] == before, "the new version changed the original's files")
    m.portable_index(legacy)

    # And back: the original still has its index, and finds what it found, with no sync.
    # The note the rewrite wrote is in the vault, where the original reads it.
    m.install(old)
    m.must_find("teal", "notes", "harbour.md")
    m.must_find("larkspur_total", "code", "lib.rs")
    check(QUAY in json.dumps(m.call("read", note="quay.md")), "the original does not read the new note")
    m.sync("--no-fetch")
    m.must_find("Mondays", "notes", "quay.md")
    m.must_find("teal", "notes", "harbour.md")
    m.must_find("larkspur_total", "code", "lib.rs")


def original_release(base, directory):
    old = Release(base, ORIGINAL, ORIGINAL[1:])
    old.files.mkdir(parents=True)
    archive = old.files / old.archive
    if directory:
        shutil.copy(directory / old.archive, archive)
    else:
        with urllib.request.urlopen("%s/%s" % (ORIGINAL_URL, old.archive), timeout=120) as r:
            archive.write_bytes(r.read())
    expected, actual = ORIGINAL_SUMS[this_target()], hashlib.sha256(archive.read_bytes()).hexdigest()
    check(actual == expected, old.archive, "has SHA-256", actual, "not", expected)
    (old.files / "SHA256SUMS").write_text("%s  %s\n" % (expected, old.archive))
    script = (HERE.parent / "install.sh").read_text()
    (old.files / "install.sh").write_text(script.replace("__EXOGRAPH_VERSION__", ORIGINAL))
    return old


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--release", required=True, type=pathlib.Path)
    ap.add_argument("--name", required=True, help="the release's name, such as v0.2.0")
    ap.add_argument("--original", type=pathlib.Path, help="a directory with the archive of " + ORIGINAL)
    a = ap.parse_args()
    version = subprocess.run([str(HERE / "version.sh")], check=True, capture_output=True, text=True).stdout.strip()
    subprocess.run([str(HERE / "version.sh"), "--check", a.name], check=True)
    with tempfile.TemporaryDirectory(prefix="exograph-install-") as tmp:
        base = pathlib.Path(tmp).resolve()
        new = Release(base / "new", a.name, version)
        shutil.copytree(a.release, new.files)
        clean_install(base / "clean", new)
        print("clean install of %s (%s): ok" % (a.name, this_target()))
        old = original_release(base / "old", a.original)
        upgrade(base / "upgrade", old, new)
        print("upgrade from the original %s to %s (%s): ok" % (ORIGINAL, a.name, this_target()))


if __name__ == "__main__":
    main()
