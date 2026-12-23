#!/usr/bin/env python3
"""Writes the licence texts of every crate linked into the exograph binary, for the
archives packaging/build.sh makes. The same as .github/workflows/third_party_licenses.py,
which release.yml uses for the original implementation, but for crates of exograph's own
workspace, which it leaves out, and a declared licence file in a subfolder, which it
never misses for another of the same name.

    python3 packaging/third_party_licenses.py --target <triple> \\
        --manifest-path rattle/rust/crates/exograph/Cargo.toml --out THIRD-PARTY-LICENSES.txt

It asks `cargo metadata` for the dependency graph on that target, keeps the crates
reached from exograph through normal dependencies (build scripts and proc macros run at
build time and are not in the binary; dev-dependencies are tests only) that are not
exograph's own, and copies each crate's own LICENSE*, LICENCE*, COPYING*, NOTICE* and
UNLICENSE* files from the cargo registry, as published. A crate that ships none is listed with its licence expression
and counted on stderr. Exit 1 when cargo metadata fails or exograph has no dependency at
all, its own crates included.

Python standard library only, 3.9 or later.
"""
import argparse
import json
import os
import re
import subprocess
import sys

NAMES = re.compile(r"^(LICEN[CS]E|COPYING|NOTICE|UNLICENSE)", re.I)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--manifest-path", default="Cargo.toml")
    a = ap.parse_args()
    r = subprocess.run(["cargo", "metadata", "--format-version", "1", "--locked", "--filter-platform", a.target,
                        "--manifest-path", a.manifest_path], capture_output=True, text=True)
    if r.returncode:
        sys.exit("third_party_licenses: cargo metadata failed: %s" % r.stderr.strip()[-2000:])
    meta = json.loads(r.stdout)
    pkgs = {p["id"]: p for p in meta["packages"]}
    nodes = {n["id"]: n for n in meta["resolve"]["nodes"]}
    root = meta["resolve"]["root"]
    seen, todo = set(), [root]
    while todo:
        i = todo.pop()
        if i in seen:
            continue
        seen.add(i)
        for d in nodes[i]["deps"]:
            kinds = {k.get("kind") for k in d["dep_kinds"]}
            macro = any("proc-macro" in t["kind"] for t in pkgs[d["pkg"]]["targets"])
            if None in kinds and not macro:
                todo.append(d["pkg"])
    seen.discard(root)
    if not seen:
        sys.exit("third_party_licenses: no dependencies found")
    seen -= set(meta["workspace_members"])
    out, bare = [], []
    out.append("Third-party software in this build of exograph (%s)\n" % a.target)
    if seen:
        out.append("exograph itself is under the Apache License 2.0 (LICENSE). It links the crates below,\n"
                   "each under its own licence. Each crate's licence files follow, as published.\n")
    else:
        out.append("exograph itself is under the Apache License 2.0 (LICENSE). Its Cargo dependencies are\n"
                   "all in its own repository, but for Rust's standard library, which is not listed here.\n")
    rows = sorted((pkgs[i] for i in seen), key=lambda p: (p["name"], p["version"]))
    for p in rows:
        out.append("  %s %s  (%s)" % (p["name"], p["version"], p.get("license") or "see its licence file"))
    out.append("")
    for p in rows:
        d = os.path.dirname(p["manifest_path"])
        files = sorted(f for f in os.listdir(d) if NAMES.match(f) and os.path.isfile(os.path.join(d, f)))
        lf = p.get("license_file")
        if lf and os.path.isfile(os.path.join(d, lf)) and os.path.normpath(lf) not in files:
            files.append(lf)
        out.append("=" * 78)
        out.append("%s %s" % (p["name"], p["version"]))
        out.append("Licence: %s" % (p.get("license") or "see below"))
        if p.get("repository"):
            out.append("Source: %s" % p["repository"])
        out.append("=" * 78)
        if not files:
            bare.append(p["name"])
            out.append("(No licence file was found at the top of the published crate. Its licence expression is above.)\n")
        for f in files:
            with open(os.path.join(d, f), encoding="utf-8", errors="replace") as fh:
                out.append("--- %s\n" % f)
                out.append(fh.read().rstrip() + "\n")
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(out))
    print("third_party_licenses: %d crates, %d without a licence file%s" % (
        len(rows), len(bare), (": " + ", ".join(bare)) if bare else ""), file=sys.stderr)


if __name__ == "__main__":
    main()
