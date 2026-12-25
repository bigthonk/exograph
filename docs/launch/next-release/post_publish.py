#!/usr/bin/env python3
"""Compares a published release with what was reviewed. It reads public pages and changes nothing.

    python3 docs/launch/next-release/post_publish.py v0.2.0 \\
        --revision <commit of the tag> --sums <the reviewed SHA256SUMS>

Prints one line per check and exits 1 when any fails. It asks GitHub and crates.io without
an account. The files are downloaded to memory and none is run. Python standard library
only, 3.9 or later.
"""

import argparse
import hashlib
import io
import json
import pathlib
import re
import sys
import tarfile
import urllib.error
import urllib.request
import zlib

HERE = pathlib.Path(__file__).resolve().parent
REPO = "bigthonk/exograph"
API = "https://api.github.com/repos/" + REPO
DOWNLOAD = "https://github.com/%s/releases/" % REPO
RAW = "https://raw.githubusercontent.com/"
FORMULA = RAW + "bigthonk/homebrew-tap/HEAD/Formula/exograph.rb"
INSTALL = "curl -fsSL %slatest/download/install.sh | sh" % DOWNLOAD
CRATE = "https://crates.io/api/v1/crates/exograph"
TARGETS = ("aarch64-apple-darwin", "aarch64-unknown-linux-musl",
           "x86_64-apple-darwin", "x86_64-unknown-linux-musl")


def fetch(url):
    """The bytes at a public address, after redirects."""
    # crates.io refuses a client without a name.
    request = urllib.request.Request(url, headers={"User-Agent": "release-check/1"})
    with urllib.request.urlopen(request, timeout=120) as r:
        return r.read()


def sha256(data):
    return hashlib.sha256(data).hexdigest()


# The release that people get now, and have to keep getting after a prerelease.
PUBLIC = json.loads((HERE / "evidence.json").read_text())["builds"]["public"]


def notes_for(tag):
    """The reviewed text of a tag's release. One with a hyphen is a prerelease, as in release.yml."""
    return HERE / ("prerelease-notes.md" if "-" in tag else "release-notes.md")


def lines(text):
    """Text without what a web form changes: line ends, and space at the end."""
    return [line.rstrip() for line in text.strip().splitlines()]


def stamp(archive, stem):
    """The commits that the executable in an archive says it was built from. One is right."""
    try:
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as t:
            binary = t.extractfile(stem + "/exograph").read()
    except (OSError, EOFError, KeyError, AttributeError, tarfile.TarError, zlib.error):
        return set()                    # damaged, or without the program
    return {s.decode() for s in re.findall(rb"exograph-revision=([0-9a-f]{40});", binary)}


def changed(patch, sign):
    """The lines that a patch adds (+) or takes out (-), without blank ones."""
    return [line[1:] for line in patch.splitlines()
            if line.startswith(sign) and not line.startswith(sign * 3) and line[1:].strip()]


def downloads(formula):
    """The versions in a formula, and for each kind of machine the addresses and checksums it gets."""
    found, where = {}, [None, None]
    for line in formula.splitlines():
        if on := re.fullmatch(r" *on_(macos|linux|arm|intel) do", line):
            where = [on[1], None] if on[1] in ("macos", "linux") else [where[0], on[1]]
        elif given := re.fullmatch(r' *(?:url|sha256) "(.*)"', line):
            found.setdefault(tuple(where), []).append(given[1])
    return re.findall(r'^ *version "(.*)"$', formula, re.M), found


def expected(tag, digests):
    """What `downloads` finds in the formula of a release with these files."""
    names = {t: "exograph-%s-%s.tar.gz" % (tag, t) for t in TARGETS}
    return [tag[1:]], {("macos" if "apple" in t else "linux", "arm" if "aarch64" in t else "intel"):
                       [DOWNLOAD + "download/%s/%s" % (tag, n), digests.get(n)] for t, n in names.items()}


def checks(tag, revision, sums, notes, patch, crate, get, public=PUBLIC):
    """Yields (what, whether it holds, what to look at) for each check."""
    stable = "-" not in tag
    release = json.loads(get(API + "/releases/tags/" + tag))
    yield "the release is published", not release["draft"], "it is a draft"
    yield ("it is %s" % ("a full release" if stable else "a prerelease"),
           release["prerelease"] != stable, "prerelease is %s" % release["prerelease"])
    yield "the tag is at the reviewed commit", json.loads(get(API + "/commits/" + tag))["sha"] == revision, "it is elsewhere"

    archives = {t: "exograph-%s-%s" % (tag, t) for t in TARGETS}
    wanted = {a + ".tar.gz" for a in archives.values()} | {"install.sh", "SHA256SUMS"}
    names = {a["name"] for a in release["assets"]}
    yield "it has the six files", names == wanted, "differs in %s" % sorted(names ^ wanted)

    files = {name: get(DOWNLOAD + "download/%s/%s" % (tag, name)) for name in sorted(names & wanted)}
    yield "SHA256SUMS is the reviewed one", files.get("SHA256SUMS") == sums, "the bytes differ"
    reviewed = {name: digest for digest, name in (line.split() for line in sums.decode().splitlines())}
    wrong = sorted(n for n in wanted - {"SHA256SUMS"} if n not in files or sha256(files[n]) != reviewed.get(n))
    yield "every file has its reviewed checksum", not wrong, "not %s" % wrong
    script = files.get("install.sh", b"")
    yield "install.sh installs this release", b'\nSCRIPT_VERSION="%s"\n' % tag.encode() in script, "it names another"
    odd = [t for t, a in archives.items()
           if a + ".tar.gz" not in files or stamp(files[a + ".tar.gz"], a) != {revision}]
    yield "each executable is stamped with the commit", not odd, "not %s" % odd

    yield "the notes are the reviewed ones", lines(release["body"] or "") == lines(notes), "the text differs"

    latest = json.loads(get(API + "/releases/latest"))["tag_name"]
    formula = get(FORMULA).decode()
    readme = get(RAW + "%s/%s/README.md" % (REPO, tag)).decode().splitlines()
    commands = [line for line in readme if re.search(r"https?://\S*install\.sh", line)]
    yield "the tag's README has the usual install command and no other", commands == [INSTALL], "it has %s" % commands
    if stable:
        lacks = [line for line in changed(patch, "+") if line not in readme]
        stale = [line for line in changed(patch, "-") if line in readme]
        yield ("the tag's README has the patch", not lacks and not stale,
               "it lacks %d new lines and still has %d old ones" % (len(lacks), len(stale)))
        yield "it is the latest release", latest == tag, "latest is " + latest
        yield ("the README's command gets this installer",
               get(DOWNLOAD + "latest/download/install.sh") == script, "it gets another")
        yield "the Homebrew tap has it", downloads(formula) == expected(tag, reviewed), "the formula is another version's"
    else:
        name, files = public["name"], public["files"]
        gone = [line for line in changed(patch, "-") if line not in readme]
        yield ("the tag's README does not have the patch", not gone and not any(tag in line for line in readme),
               "it lacks %d old lines, or names %s" % (len(gone), tag))
        yield "latest is still " + name, latest == name, "latest is " + latest
        yield ("the README's command still gets the installer of " + name,
               sha256(get(DOWNLOAD + "latest/download/install.sh")) == files["install.sh"], "it gets another")
        # Its SHA256SUMS lists the other files, in this order.
        manifest = "".join("%s  %s\n" % (d, n) for n, d in files.items()).encode()
        lost = []
        for file, digest in {**files, "SHA256SUMS": sha256(manifest)}.items():
            try:
                same = sha256(get(DOWNLOAD + "download/%s/%s" % (name, file))) == digest
            except urllib.error.HTTPError:
                same = False
            lost += [] if same else [file]
        yield "every file of %s is as it was" % name, not lost, "not %s" % lost
        yield ("the Homebrew tap still has " + name,
               downloads(formula) == expected(name, files), "the formula is another version's")
    newest = json.loads(get(CRATE))["crate"]["max_version"]
    yield "crates.io has %s, as the notes say" % crate, newest == crate, "it has " + newest


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("tag")
    ap.add_argument("--revision", required=True, help="the full commit id that was reviewed")
    ap.add_argument("--sums", required=True, type=pathlib.Path, help="SHA256SUMS of the reviewed tag run")
    ap.add_argument("--notes", type=pathlib.Path, help="default: release-notes.md, or prerelease-notes.md")
    ap.add_argument("--patch", type=pathlib.Path, default=HERE / "readme.patch")
    ap.add_argument("--crate", default="0.1.0", help="the version crates.io should have")
    a = ap.parse_args()
    failed = 0
    for what, holds, otherwise in checks(a.tag, a.revision, a.sums.read_bytes(), (a.notes or notes_for(a.tag)).read_text(),
                                         a.patch.read_text(), a.crate, fetch):
        print("ok    " + what if holds else "FAIL  %s: %s" % (what, otherwise))
        failed += not holds
    print("%d failed" % failed)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
