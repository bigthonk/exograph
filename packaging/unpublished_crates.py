#!/usr/bin/env python3
"""Prints which crates of rattle/rust/ crates.io does not have in the version of
packaging/version.sh yet, as arguments for cargo: `-p exo_hash -p exo_json ...`, or nothing
when it has them all. .github/workflows/publish.yml publishes these, so a run that stopped
half way can be run again.

    python3 packaging/unpublished_crates.py

A crate whose `publish` is false is left out, which is all of them until the owner says
otherwise in rattle/rust/Cargo.toml. Exit 1 when the index of crates.io does not answer.
Python standard library only, 3.9 or later.
"""
import json
import pathlib
import subprocess
import sys
import urllib.error
import urllib.request

MANIFEST = pathlib.Path(__file__).resolve().parent.parent / "rattle/rust/Cargo.toml"
INDEX = "https://index.crates.io"


def published(name):
    """The versions of a crate that crates.io has, yanked ones too: none can be used again."""
    # https://doc.rust-lang.org/cargo/reference/registry-index.html#index-files, for names
    # of four letters or more, as all of these are.
    url = "%s/%s/%s/%s" % (INDEX, name[:2], name[2:4], name)
    request = urllib.request.Request(url, headers={"User-Agent": "exograph-release"})
    try:
        with urllib.request.urlopen(request, timeout=60) as r:
            return {json.loads(line)["vers"] for line in r.read().decode().splitlines()}
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return set()
        raise


def main():
    r = subprocess.run(["cargo", "metadata", "--format-version", "1", "--no-deps", "--locked",
                        "--manifest-path", str(MANIFEST)], check=True, capture_output=True, text=True)
    # `publish` is null for a crate that may go to any registry, and [] for `publish = false`.
    crates = [p for p in json.loads(r.stdout)["packages"] if p["publish"] is None]
    try:
        new = [p["name"] for p in crates if p["version"] not in published(p["name"])]
    except OSError as e:
        sys.exit("unpublished_crates: %s: %s" % (INDEX, e))
    print("unpublished_crates: %d crates may be published, %d of them are not yet" % (len(crates), len(new)),
          file=sys.stderr)
    print(" ".join("-p " + name for name in sorted(new)))


if __name__ == "__main__":
    main()
