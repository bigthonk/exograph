"""Check which Cargo inputs could change alone without running their consumer."""

import argparse
from fnmatch import fnmatchcase
import io
import os
import posixpath
import re
import subprocess
import sys
import tomllib

import scope


# The content job covers these integration tests on both reduced routes.
CONTENT = {
    "tests/site.rs",
    "rattle/rust/crates/exograph/tests/site.rs",
    "rattle/rust/crates/exo_cli/tests/first_prompt.rs",
}
PROPS = "docs/audits/harness/2026-12-p1-props"


def local(base, path):
    name = posixpath.normpath(posixpath.join(base, path))
    if not path or name.startswith(("/", "../")) or name == "..":
        raise ValueError("empty or external input")
    return name


def git(*args, data=None):
    # No lazy network fetch from a partial clone, filters or checkout of the tree.
    return subprocess.check_output(["git", *args], input=data, stderr=subprocess.PIPE,
                                   env={**os.environ, "GIT_ALLOW_PROTOCOL": ""})


def snapshot(revision):
    tree = git("rev-parse", "--verify", "--end-of-options", revision + "^{tree}").strip()
    files = {}
    for entry in git("ls-tree", "--full-tree", "-rz", tree).split(b"\0"):
        if entry:
            meta, name = entry.split(b"\t", 1)
            mode, _, oid = meta.split()
            if not mode.startswith(b"100"):
                raise ValueError(f"unsupported symlink or submodule {ascii(os.fsdecode(name))}")
            files[os.fsdecode(name)] = oid
    if "Cargo.toml" not in files:
        raise ValueError("missing root manifest")
    return files


def read_blobs(files, paths):
    # Batch by object ID. Neither a Git pathspec nor a filesystem glob sees a filename.
    batch = git("cat-file", "--batch", data=b"".join(files[p] + b"\n" for p in paths))
    blobs = io.BytesIO(batch)
    for name in paths:
        header = blobs.readline().split()
        if header[:2] != [files[name], b"blob"]:
            raise ValueError(f"missing source blob {ascii(name)}")
        yield name, blobs.read(int(header[2])).decode("utf-8")
        if blobs.read(1) != b"\n":
            raise ValueError(f"truncated source blob {ascii(name)}")


def consumers(files):
    """Use the CI packages' conventional source trees and explicit Cargo targets."""
    manifests = {"Cargo.toml": "rust"}
    for path in files:
        if path.startswith(PROPS + "/"):
            manifests[f"{PROPS}/Cargo.toml"] = "props"
        match = re.match(r"(rattle/rust/(?:crates/[^/]+|platform|compat))/", path)
        if match:
            manifests[match[1] + "/Cargo.toml"] = "rewrite"
    for missing in manifests.keys() - files.keys():
        raise ValueError(f"missing package manifest {ascii(missing)}")

    sources = {}
    for manifest, text in read_blobs(files, manifests):
        package = posixpath.dirname(manifest)
        try:
            config = tomllib.loads(text)
            targets = [config.get("lib", {})]
            for kind in ("bin", "test", "bench", "example"):
                targets.extend(config.get(kind, []))
            explicit = {local(package, t["path"]) for t in targets if "path" in t}
            default = posixpath.join(package, "build.rs") in files
            build = config["package"].get("build", default)
            script = None
            if build is not False:
                script = local(package, "build.rs" if build is True else build)
                explicit.add(script)
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise ValueError(f"cannot read Cargo targets in {ascii(manifest)}") from error
        roots = tuple(posixpath.join(package, p)
                      for p in ("src/", "tests/", "benches/", "examples/"))
        # The rewrite also has binaries under cargo/ and skeleton/src/.
        roots += tuple(posixpath.dirname(p) + "/" for p in explicit
                       if posixpath.dirname(p) not in ("", package))
        paths = {p for p in files if p.startswith(roots) and p.endswith(".rs")}
        paths.update(explicit)
        if not paths or paths - files.keys():
            raise ValueError(f"missing Cargo sources for {ascii(manifest)}")
        for name in sorted(paths):
            if name in CONTENT and name != script:
                continue
            if name in sources:
                raise ValueError(f"source shared across packages: {ascii(name)}")
            sources[name] = manifests[manifest], package, name == script
    return sources


# Skip comments and strings containing sample code. Scan only the small set of
# expressions below, without running build scripts or expanding arbitrary macros.
STRING = r'r(?P<hashes>#{0,255})".*?"(?P=hashes)|"(?:[^"\\]|\\.)*"'
TOKEN = re.compile(
    rf'//[^\n]*|/\*.*?\*/|{STRING}|'
    r"""'(?:\\.|[^'\\\n])'|"""
    r'(?P<embed>\binclude(?:_str|_bytes)?\s*!\s*[\[({])|'
    r'\.\s*read(?:_to_string)?\s*\(|'  # Read methods take buffers, not paths.
    r'(?P<call>\b(?:glob|read_dir|read_to_string|read|File::open)\s*\()',
    re.S,
)
LITERAL = re.compile(STRING, re.S)
MANIFEST = re.compile(r'concat\s*!\s*\(\s*env\s*!\s*\(\s*"CARGO_MANIFEST_DIR"\s*\)\s*,\s*')
RERUN = re.compile(r'cargo::?rerun-if-changed=(.*)', re.S)


def literal(token):
    if token.startswith("r"):
        return token[token.index('"') + 1:token.rindex('"')]
    if "\\" in token:
        raise ValueError("escaped path")
    return token[1:-1]


def argument(code, start):
    expr = code[start:].lstrip()
    prefix = MANIFEST.match(expr)
    path = LITERAL.match(expr, prefix.end() if prefix else 0)
    if not path:
        raise ValueError("computed path")
    value = literal(path[0])
    tail = expr[path.end():]
    if prefix:
        if not value.startswith("/") or not re.match(r"\s*,?\s*\)", tail):
            raise ValueError("unsupported concat!")
        value = value[1:]
        tail = tail[tail.index(")") + 1:]
    if not re.match(r"\s*,?\s*[\])}]", tail):
        raise ValueError("computed path")
    return value, bool(prefix)


def dependencies(token, source, package, build):
    if token["embed"]:
        path, manifest = argument(token.string, token.end())
        yield package if manifest else posixpath.dirname(source), path, "file"
    elif build and token["call"]:
        path, _ = argument(token.string, token.end())
        call = token[0].split("(")[0].strip()
        yield package, path, {"glob": "glob", "read_dir": "tree"}.get(call, "file")
    elif build and token[0].startswith(('"', 'r')) and "rerun-if-changed" in token[0]:
        computed = False
        for line in literal(token[0]).splitlines():
            if "rerun-if-changed" in line:
                rerun = RERUN.fullmatch(line)
                if not rerun or "{" in line or "}" in line:
                    computed = True
                else:
                    yield package, rerun[1], "tree"
        if computed:
            raise ValueError("computed rerun-if-changed")


def matches(parts, pattern):
    """Match whole path components. Only ** can cross a slash."""
    positions = {0}
    for component in pattern:
        if not positions:
            return False
        if component == "**":
            positions = range(min(positions), len(parts) + 1)
        else:
            positions = {i + 1 for i in positions
                         if i < len(parts) and fnmatchcase(parts[i], component)}
    return len(parts) in positions


def expand(files, source, base, path, kind):
    name = local(base, path)
    if kind == "glob":
        pattern = name.split("/")
        found = [p for p in files if matches(p.split("/"), pattern)]
    elif kind == "tree":
        found = [p for p in files if name == "." or p == name or p.startswith(name + "/")]
    elif name in files:
        found = [name]
    elif name == "ui/dist/embed.rs" and source in {
        "src/mcp/api/assets.rs", "rattle/rust/crates/exo_cli/src/api/assets.rs"
    }:
        # Both Web paths generate this before compiling with the UI feature.
        return []
    else:
        found = []
    if not found:
        raise ValueError(f"no tracked input for {ascii(name)}")
    return found


def audit(files):
    sources = consumers(files)
    gaps = set()
    errors = []
    count = 0

    def check(name, job, source):
        # Even if introducing the dependency runs full CI today,
        # tomorrow's single-file edit must run its consumer too.
        route = scope.route([name])
        if route != "full":
            gaps.add((name, route, job, source))

    for source, text in read_blobs(files, sources):
        job, package, build = sources[source]
        check(source, job, posixpath.join(package, "Cargo.toml"))
        for token in TOKEN.finditer(text):
            try:
                for item in dependencies(token, source, package, build):
                    try:
                        names = expand(files, source, *item)
                    except ValueError as error:
                        errors.append(f"{ascii(source)}: {error}")
                        continue
                    count += len(names)
                    for name in names:
                        check(name, job, source)
            except ValueError as error:
                errors.append(f"{ascii(source)}: {error}")
    for name, route, job, source in sorted(gaps):
        print(f"{ascii(name)} selects {route}, consumer {job} ({ascii(source)}) requires full")
    for error in errors:
        print(f"incomplete: {error}", file=sys.stderr)
    print(f"{len(sources)} Rust sources, {count} tracked input references, {len(gaps)} route gaps")
    return 2 if errors else int(bool(gaps))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision", nargs="?", default="HEAD",
                        help="Git tree to audit (default HEAD)")
    try:
        return audit(snapshot(parser.parse_args().revision))
    except (OSError, subprocess.CalledProcessError):
        print("incomplete: cannot read the requested Git tree or its blobs", file=sys.stderr)
    except ValueError as error:
        print(f"incomplete: {error}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
