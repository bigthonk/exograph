#!/usr/bin/env python3
"""Compare explicit client files with a local Exograph release review, offline."""

import argparse
import ast
import hashlib
import json
import os
import re
import stat
import sys
import warnings

TARGETS = ("x86_64-unknown-linux-musl", "aarch64-unknown-linux-musl",
           "x86_64-apple-darwin", "aarch64-apple-darwin")
REVISION = re.compile("[0-9a-f]{40}")
SHA256 = re.compile("[0-9a-f]{64}")
LIMIT = 1024 * 1024


def regular(path, directory=None):
    """Follow an explicitly supplied client path, never a link inside the inventory."""
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOCTTY
    if directory is not None:
        flags |= os.O_NOFOLLOW
    info = os.stat(path, dir_fd=directory, follow_symlinks=directory is None)
    if not stat.S_ISREG(info.st_mode):
        raise ValueError
    stream = os.fdopen(os.open(path, flags, dir_fd=directory), "rb")
    if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
        stream.close()
        raise ValueError
    return stream


def read_text(path, directory=None):
    with regular(path, directory) as stream:
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise ValueError
    return data.decode("utf-8")


def unique(items):
    if len(dict(items)) != len(items):
        raise ValueError
    return dict(items)


def record(directory, name):
    obj = json.loads(read_text(name, directory), object_pairs_hook=unique)
    if not isinstance(obj, dict):
        raise ValueError
    return obj


def release(directory):
    obj = record(directory, "candidate.json")
    if not (isinstance(obj.get("name"), str)
            and re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+[-.a-zA-Z0-9+]*", obj["name"])
            and isinstance(obj.get("revision"), str) and REVISION.fullmatch(obj["revision"])):
        raise ValueError
    return dict(name=obj["name"], revision=obj["revision"])


def checksums(directory):
    sums = {}
    for line in read_text("SHA256SUMS", directory).splitlines():
        digest, name = line.split()
        if not SHA256.fullmatch(digest) or name in sums:
            raise ValueError
        sums[name] = digest
    return sums


def binary_hash(directory, target, candidate, archive_hash):
    results = os.open("results", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
    try:
        row = record(results, target + ".json")
    finally:
        os.close(results)
    expected = dict(**candidate, target=target, archive_sha256=archive_hash)
    if any(row.get(k) != v for k, v in expected.items()):
        raise ValueError
    digest = row.get("binary_sha256")
    if not isinstance(digest, str) or not SHA256.fullmatch(digest):
        raise ValueError
    return digest


def inventory(path, targets):
    """Keep partial evidence. A missing target cannot invalidate another platform."""
    candidate = None
    archives, binaries = {}, {}
    errors = (OSError, ValueError, RecursionError)
    try:
        directory = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            candidate = release(directory)
            sums = checksums(directory)
            for target in targets:
                name = f"exograph-{candidate['name']}-{target}.tar.gz"
                if name in sums:
                    archives[target] = sums[name]
                    try:
                        binaries[target] = binary_hash(directory, target, candidate, sums[name])
                    except errors:
                        continue
        finally:
            os.close(directory)
    except errors:
        pass
    return candidate, archives, binaries


def helper_pin(path):
    """The resolver installer's literal REV declaration. Never import the file."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        module = ast.parse(read_text(path))
    writes = [n for n in ast.walk(module)
              if isinstance(n, ast.Name) and n.id == "REV" and isinstance(n.ctx, ast.Store)]
    if len(writes) == 1:
        for node in module.body:
            if (isinstance(node, ast.Assign) and node.targets == writes
                    and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
                    and REVISION.fullmatch(node.value.value)):
                return node.value.value
    return None


def inspect(kind, path, expected):
    if kind == "helper":
        try:
            pin = helper_pin(path)
        except (OSError, ValueError, SyntaxError, RecursionError):
            pin = None
        if not pin:
            return dict(status="unknown", reason="no readable literal REV pin")
        if not expected:
            return dict(status="unknown", reason="missing or invalid candidate")
        return dict(status="pin-match" if pin == expected else "pin-mismatch", pin=pin)
    try:
        with regular(path) as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
    except (OSError, ValueError):
        return dict(status="unknown", reason="unreadable or not a regular file")
    if kind == "source":
        return dict(status="source", digest=digest)
    if not expected:
        return dict(status="unknown", reason="missing or inconsistent release evidence",
                    digest=digest)
    return dict(status="matched" if digest == expected else "mismatch", digest=digest)


class Entry(argparse.Action):
    """Retain input order without writing potentially private filenames to the report."""

    def __call__(self, parser, namespace, values, option_string):
        target = values[0] if len(values) == 2 else None
        if target is not None and target not in TARGETS:
            parser.error("expected a release target from " + ", ".join(TARGETS))
        namespace.entries.append((self.dest, target, values[-1]))


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--inventory", required=True, help="release-review directory")
    parser.set_defaults(entries=[])
    for kind, description in (("archive", "compressed release archive"),
                              ("asset", "extracted executable"),
                              ("binary", "executable selected by a client")):
        parser.add_argument("--" + kind, action=Entry, nargs=2, metavar=("TARGET", "FILE"),
                            help=description)
    parser.add_argument("--source", action=Entry, nargs=1, metavar="FILE",
                        help="known checkout script or local build")
    parser.add_argument("--helper", action=Entry, nargs=1, metavar="FILE",
                        help="resolver installer with a literal REV pin")
    args = parser.parse_args()
    if not args.entries:
        parser.error("supply at least one file to inspect")

    candidate, archives, binaries = inventory(
        args.inventory, {target for _, target, _ in args.entries if target})
    rows = []
    for kind, target, path in args.entries:
        if kind == "helper":
            expected = candidate and candidate["revision"]
        elif kind == "archive":
            expected = archives.get(target)
        else:
            expected = binaries.get(target)
        row = dict(kind=kind, **inspect(kind, path, expected))
        if target:
            row["target"] = target
        rows.append(row)

    sources = {r["digest"] for r in rows if r["status"] == "source"}
    assets = [(i, r["digest"]) for i, r in enumerate(rows, 1)
              if r["kind"] == "asset" and "digest" in r]
    for row in rows:
        digest = row.pop("digest", None)
        if row["kind"] == "binary" and digest:
            if digest in sources:
                row["matches_source"] = True
            if assets:
                row["matching_assets"] = [i for i, value in assets if digest == value]
    print(json.dumps(dict(release=candidate, entries=rows), indent=2))
    statuses = {r["status"] for r in rows}
    if "unknown" in statuses or not candidate:
        return 2
    return int(bool(statuses & {"mismatch", "pin-mismatch", "source"}))


if __name__ == "__main__":
    sys.exit(main())
