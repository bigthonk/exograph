#!/usr/bin/env python3
"""The check every native crate under rattle/rattle/crates/ passes (issue #10).

Without Bazel (runs anywhere, std only):

    python3 rattle/check.py            # the rules below, for every crate
    python3 rattle/check.py --table    # also print the size table of COMPARISON.md
    python3 rattle/check.py --missing  # Rust-dialect crates with no native crate yet

For each crate folder it checks:

- BUILD.bazel is plain rule calls with literal names, and constants for them, whose rules
  come straight from Rattle or Bazel (no macro or loop that could hide a setting from this
  script), and it is the folder's only package;
- it has one crate rule (a rattle_library, or a rattle_binary for a program)
  and a rattle_test of it, and nothing that turns proving off: no `proved` but a literal
  `proved = True`, and no `unproved` or `unproved_tests`, on any rule;
- the library or binary depends only on Rattle's own targets (`@rattle//...`) and on
  native crates (`//rattle/crates/...`), in a literal list, and an `alias` names only the
  folder's own crate. The Rust-dialect crates (`//crates/...`) are the twins, and only tests link
  them, through `test_deps`;
- NOTES.md exists and has a section on open goals: a heading `## Open`, `## Open goals ...`
  or `## Not proved ...`, as the crates' notes write it;
- src/ has the crate's root (src/lib.rt for a library, src/main.rt for a binary, or the
  rule's `root`), and the root is plain Rattle, not the Rust dialect;
- proofs/ and lemmas/ hold only .antt files, and there is no .rs file anywhere under
  rattle/.

Every folder under rattle/rattle/crates/ must be a crate, and there must be at least one.

With Bazel, on the Rattle builder:

    python3 rattle/check.py --bazel bazel [--bazel-flags=--disk_cache=...]

runs `<command> build <flags>` on every crate's library or binary and `<command> test <flags>` on
every crate's rattle_test, from the repository root. Startup options go in the command
(`--bazel 'bazel --output_base=...'`), and options of the verb in --bazel-flags (with the
`=`, since they start with a dash). A
crate rule builds proved unless told otherwise, and the rules above make sure no crate
tells it otherwise, so a passing build means every
crate is proved. Exits non-zero on the first failure of either half.
"""

import argparse
import ast
import os
import re
import shlex
import subprocess
import sys

RATTLE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RT_CRATES = os.path.join(RATTLE, "rattle", "crates")
RUST_CRATES = os.path.join(RATTLE, "crates")

# Keywords that build a rule without proving it (Rattle's bazel/rules.bzl, REFERENCE.md).
UNPROVING = ("unproved", "unproved_tests")
# The rules that build a crate, and the root each takes by default (bazel/rules.bzl, `_root`).
CRATE_RULES = {"rattle_library": "src/lib.rt", "rattle_binary": "src/main.rt"}
# A file in the Rust dialect says so in an attribute at the start of a line; a comment that
# only names the attribute does not count.
DIALECT = re.compile(r"^#!\[dialect\(Rust\)\]", re.MULTILINE)
BLOCK_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
OPEN_GOALS = re.compile(r"^##[ \t]+(?:open(?:[ \t]+goals\b.*)?|not[ \t]+proved\b.*)[ \t]*$", re.IGNORECASE | re.MULTILINE)
# A fenced code block of Markdown: up to its closing fence, or to the end of the file.
FENCED = re.compile(r"^ {0,3}(`{3,}|~{3,}).*?(?:^ {0,3}\1[`~]*[ \t]*$|\Z)", re.MULTILINE | re.DOTALL)
COMMENTED = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)
# What a library or program may depend on: Rattle's own targets and the native crates. A
# package below a crate's folder is none, since no rule here would read it.
NATIVE_DEP = re.compile(r"@rattle//.+|//rattle/crates/\w+(?::\w+)?")
# Where a BUILD file may load rules from.
RULE_SOURCES = ("@rattle//", "@bazel_tools//")
RATTLE_RULES = "@rattle//bazel:rules.bzl"
BUILTIN_RULES = ("alias", "genrule")


def crate_dirs(root=RT_CRATES):
    """The crate folders under `root`: every folder with a BUILD.bazel, sorted."""
    if not os.path.isdir(root):
        return []
    return sorted(
        name for name in os.listdir(root) if os.path.isfile(os.path.join(root, name, "BUILD.bazel"))
    )


def stray_dirs(root=RT_CRATES):
    """The folders under `root` that have no BUILD.bazel, so that no rule here checks them."""
    if not os.path.isdir(root):
        return []
    crates = crate_dirs(root)
    return sorted(n for n in os.listdir(root) if os.path.isdir(os.path.join(root, n)) and n not in crates)


class Computed:
    """The value of a keyword that is not a literal, so this script cannot know it."""

    def __repr__(self):
        return "a computed value"


COMPUTED = Computed()


def _value(node):
    """A literal keyword value (a string, a bool, a list of strings), or COMPUTED."""
    try:
        return ast.literal_eval(node)
    except ValueError:
        return COMPUTED


def rules(build_text):
    """The rule calls of a BUILD file as (kind, {keyword: literal value}), in order: its
    top-level calls, but for `load`. A `**` argument is under the keyword "**".

    Starlark's BUILD files are Python syntax, so `ast` reads them without Bazel."""
    found = []
    for node in ast.parse(build_text).body:
        if _is_call(node) and node.value.func.id != "load":
            found.append((node.value.func.id, {k.arg or "**": _value(k.value) for k in node.value.keywords}))
    return found


def _is_call(node):
    return isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name)


def not_plain(build_text):
    """What in a BUILD file this script cannot vouch for, as phrases."""
    found = []
    body = ast.parse(build_text).body
    loads = [n for n in body if _is_call(n) and n.value.func.id == "load"]
    rattle = {_value(a) for n in loads for a in n.value.args[1:] if _value(n.value.args[0]) == RATTLE_RULES}
    ruled = {"native", *BUILTIN_RULES} | {_value(a) for n in loads for a in n.value.args[1:]}
    for node in body:
        where = f"line {node.lineno}"
        keywords = {k.arg: _value(k.value) for k in node.value.keywords} if _is_call(node) else {}
        if node in loads:
            source = _value(node.value.args[0]) if node.value.args else COMPUTED
            if not isinstance(source, str) or not source.startswith(RULE_SOURCES):
                found.append(f"{where} loads from {source!r}, not from Rattle or Bazel")
            if keywords:
                found.append(f"{where} renames what it loads")
            continue
        callee = node.value.func.id if _is_call(node) else None
        if callee in (*CRATE_RULES, "rattle_test") and callee not in rattle:
            found.append(f"{where} calls {callee}, which is not loaded from {RATTLE_RULES}")
        elif callee and (callee == "native" or callee not in ruled):
            found.append(f"{where} calls {callee}, which is neither loaded nor one of {', '.join(BUILTIN_RULES)}")
        if not _is_call(node) and not isinstance(node, ast.Assign):
            found.append(f"{where} is no plain rule call or constant")
        if _is_call(node) and None in keywords:
            found.append(f"{where} passes ** arguments")
        elif _is_call(node) and not isinstance(keywords.get("name"), str):
            found.append(f"{where} has no literal name")
        named = [n for n in ast.walk(node) if isinstance(n, ast.Name) and n.id in ruled]
        if any(not (_is_call(node) and n is node.value.func) for n in named):
            found.append(f"{where} uses a rule other than in a plain call")
    return found


def is_dialect(text):
    """Whether a source file is in the Rust dialect."""
    return DIALECT.search(BLOCK_COMMENT.sub("", text)) is not None


def _is_native(label):
    return isinstance(label, str) and NATIVE_DEP.fullmatch(label) is not None


def check_crate(folder, root=RT_CRATES):
    """The problems of one crate folder, as sentences. Empty when it passes."""
    path = os.path.join(root, folder)
    problems = []
    with open(os.path.join(path, "BUILD.bazel"), encoding="utf-8") as f:
        text = f.read()
    try:
        calls = rules(text)
    except SyntaxError as error:
        return [f"{folder}: BUILD.bazel does not parse: {error}"]
    problems += [f"{folder}: BUILD.bazel {phrase}" for phrase in not_plain(text)]
    for here, _, files in os.walk(path):
        if here != path and {"BUILD", "BUILD.bazel"} & set(files):
            problems.append(f"{folder}: {os.path.relpath(here, path)} is a package of its own, which nothing here checks")
    crates = [(kind, kw) for kind, kw in calls if kind in CRATE_RULES]
    tests = [kw for kind, kw in calls if kind == "rattle_test"]
    if len(crates) != 1:
        problems.append(f"{folder}: BUILD.bazel has {len(crates)} rattle_library or rattle_binary rules, not 1")
    for kind, kw in calls:
        if kw.get("proved", True) is not True:
            problems.append(f"{folder}: {kind} {kw.get('name')!r} sets proved = {kw['proved']!r}")
        for word in UNPROVING:
            if word in kw:
                problems.append(f"{folder}: {kind} {kw.get('name')!r} sets {word}")
        own = [f"{package}:{c.get('name')}" for _, c in crates for package in ("", f"//rattle/crates/{folder}")]
        if kind == "alias" and kw.get("actual") not in own:
            problems.append(f"{folder}: alias {kw.get('name')!r} points at {kw.get('actual')!r}, not at the folder's own crate")
    if crates:
        kind, crate = crates[0]
        name = crate.get("name")
        if not any(t.get("crate") == f":{name}" for t in tests):
            problems.append(f"{folder}: no rattle_test with crate = \":{name}\"")
        root_file = crate.get("root") or CRATE_RULES[kind]
        if not isinstance(root_file, str) or not os.path.isfile(os.path.join(path, root_file)):
            problems.append(f"{folder}: the crate's root {root_file} is missing")
        else:
            with open(os.path.join(path, root_file), encoding="utf-8") as f:
                if is_dialect(f.read()):
                    problems.append(f"{folder}: the crate's root {root_file} is in the Rust dialect")
        deps = crate.get("deps", [])
        if not isinstance(deps, list):
            problems.append(f"{folder}: {kind} {name!r} has {deps!r} for deps, not a literal list")
            deps = []
        for dep in deps:
            if not _is_native(dep):
                problems.append(f"{folder}: {kind} {name!r} depends on {dep!r}, which is no native crate (a twin belongs in test_deps)")
    notes = os.path.join(path, "NOTES.md")
    if not os.path.isfile(notes):
        problems.append(f"{folder}: NOTES.md is missing")
    else:
        with open(notes, encoding="utf-8") as f:
            if not OPEN_GOALS.search(COMMENTED.sub("", FENCED.sub("", f.read()))):
                problems.append(f"{folder}: NOTES.md has no '## Open goals' (or '## Not proved') section")
    for sub in ("proofs", "lemmas"):
        for here, _, files in os.walk(os.path.join(path, sub)):
            for name in files:
                if not name.endswith(".antt"):
                    rel = os.path.relpath(os.path.join(here, name), path)
                    problems.append(f"{folder}: {rel} in {sub}/ is not .antt")
    return problems


def rs_files(root):
    """Every .rs file under `root` (the audit reads tracked .rs files; rt/ has none)."""
    found = []
    for here, _, files in os.walk(root):
        found.extend(os.path.join(here, name) for name in files if name.endswith(".rs"))
    return sorted(found)


def targets(folder, root=RT_CRATES):
    """The Bazel labels of a crate: (library or binary, [rattle_tests])."""
    with open(os.path.join(root, folder, "BUILD.bazel"), encoding="utf-8") as f:
        calls = rules(f.read())
    library = next(kw["name"] for kind, kw in calls if kind in CRATE_RULES)
    tests = [kw["name"] for kind, kw in calls if kind == "rattle_test"]
    package = f"//rattle/crates/{folder}"
    return f"{package}:{library}", [f"{package}:{t}" for t in tests]


def _lines(path):
    with open(path, encoding="utf-8") as f:
        return sum(1 for _ in f)


def _is_test_file(rel):
    """Test code under src/ by its name: the tests module, differential tests, test vectors
    and fixtures. `cfg_test_modules` finds the rest from their declarations."""
    parts = rel.replace(os.sep, "/").split("/")
    stem = parts[-1].rsplit(".", 1)[0]
    return (
        "tests" in parts[:-1]
        or stem.startswith("test")
        or stem.endswith(("_test", "_tests"))
        or "differential" in stem
        or "fixtures" in stem
        or "vectors" in stem
    )


# `#[cfg(test)]`, then white space, line comments and other attributes, then `mod NAME;`.
CFG_TEST = r"^([ \t]*)#\[cfg\(test\)\](?:\s|//[^\n]*\n|#\[[^\n]*\][ \t]*(?://[^\n]*)?$)*(?:pub(?:\([\w:]+\))?\s+)?mod\s+(\w+)\s*"
CFG_TEST_MOD = re.compile(CFG_TEST + ";", re.MULTILINE)
# The same with the module's body in place, up to the closing brace at the attribute's indent.
CFG_TEST_INLINE = re.compile(CFG_TEST + r"\{(?:[^\n]*\}[ \t]*(?://[^\n]*)?$|.*?^\1\}[^\n]*$)", re.MULTILINE | re.DOTALL)


def cfg_test_modules(src):
    """The files of modules declared under `#[cfg(test)]` in `src`, relative to it: each
    `#[cfg(test)] mod NAME;` gives NAME.rt beside it (or under its folder) and NAME/."""
    found = set()
    for here, _, files in os.walk(src):
        for name in files:
            if not name.endswith(".rt"):
                continue
            full = os.path.join(here, name)
            stem = name[: -len(".rt")]
            base = os.path.relpath(here if stem in ("lib", "main", "mod") else os.path.join(here, stem), src)
            with open(full, encoding="utf-8") as f:
                text = f.read()
            for _, name_of in CFG_TEST_MOD.findall(text):
                module = os.path.normpath(os.path.join(base, name_of)).replace(os.sep, "/")
                found.update((module + ".rt", module + "/"))
    return found


def sizes(folder, root=RT_CRATES):
    """Line counts of a crate: plain Rattle code, Rust-dialect code, tests, specs, proofs."""
    path = os.path.join(root, folder)
    plain = dialect = tests = specs = proofs = 0
    src = os.path.join(path, "src")
    test_modules = cfg_test_modules(src)
    for here, _, files in os.walk(src):
        for name in files:
            if not name.endswith(".rt"):
                continue
            full = os.path.join(here, name)
            count = _lines(full)
            rel = os.path.relpath(full, src).replace(os.sep, "/")
            if _is_test_file(rel) or rel in test_modules or any(rel.startswith(m) for m in test_modules if m.endswith("/")):
                tests += count
                continue
            with open(full, encoding="utf-8") as f:
                text = f.read()
            inline = sum(m.group().count("\n") + 1 for m in CFG_TEST_INLINE.finditer(text))
            tests += inline
            if is_dialect(text):
                dialect += count - inline
            else:
                plain += count - inline
    for sub in ("specs", "proofs"):
        total = 0
        for here, _, files in os.walk(os.path.join(path, sub)):
            total += sum(_lines(os.path.join(here, n)) for n in files if n.endswith(".antt"))
        if sub == "specs":
            specs = total
        else:
            proofs = total
    return plain, dialect, tests, specs, proofs


def rt_deps(folder, root=RT_CRATES):
    """The native crates that the library or binary itself names in `deps` (not its tests), by
    folder name, sorted."""
    with open(os.path.join(root, folder, "BUILD.bazel"), encoding="utf-8") as f:
        calls = rules(f.read())
    deps = next((kw.get("deps", []) for kind, kw in calls if kind in CRATE_RULES), [])
    prefix = "//rattle/crates/"
    return sorted({d[len(prefix) :].split(":")[0].split("/")[0] for d in deps if d.startswith(prefix)})


def table(root=RT_CRATES):
    """The size table of COMPARISON.md, as Markdown."""
    rows = [
        "| Crate | Plain Rattle | Rust dialect | Tests | Specs | Proofs | Library calls native crates |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    total = [0, 0, 0, 0, 0]
    for folder in crate_dirs(root):
        counts = sizes(folder, root)
        total = [a + b for a, b in zip(total, counts)]
        deps = ", ".join(f"`{d}`" for d in rt_deps(folder, root)) or "none"
        rows.append(f"| `{folder}` | " + " | ".join(f"{n:,}" for n in counts) + f" | {deps} |")
    rows.append("| **total** | " + " | ".join(f"**{n:,}**" for n in total) + " | |")
    return "\n".join(rows)


def missing(rt_root=RT_CRATES, rust_root=RUST_CRATES):
    """Rust-dialect crates that have no native crate of the same folder name yet."""
    have = set(crate_dirs(rt_root))
    return [name for name in crate_dirs(rust_root) if name not in have]


def run_bazel(command, folders, root=RT_CRATES, flags=""):
    """`command build flags` every library or binary, then `command test flags` every rattle_test,
    from the repository root."""
    libraries, tests = [], []
    for folder in folders:
        library, crate_tests = targets(folder, root)
        libraries.append(library)
        tests.extend(crate_tests)
    base = shlex.split(command)
    extra = shlex.split(flags)
    for verb, labels in (("build", libraries), ("test", tests)):
        print(f"+ {command} {verb} {' '.join(extra + labels)}", flush=True)
        code = subprocess.call(base + [verb] + extra + labels, cwd=RATTLE)
        if code != 0:
            print(f"{verb} failed with exit code {code}", file=sys.stderr)
            return code
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--table", action="store_true", help="print the size table of COMPARISON.md, when there is no problem")
    parser.add_argument("--missing", action="store_true", help="list Rust-dialect crates with no native crate")
    parser.add_argument("--bazel", metavar="COMMAND", help="then build and test every crate with this bazel command")
    parser.add_argument("--bazel-flags", metavar="FLAGS", default="", help="options for build and test, after the verb")
    args = parser.parse_args(argv)

    folders = crate_dirs()
    problems = [] if folders else ["no native crate under rattle/crates/"]
    problems += [f"{folder}: no BUILD.bazel, so nothing builds or checks it" for folder in stray_dirs()]
    problems += [p for folder in folders for p in check_crate(folder)]
    problems += [f"{os.path.relpath(p, RATTLE)}: no .rs file belongs under rattle/" for p in rs_files(os.path.join(RATTLE, "rattle"))]
    for problem in problems:
        print(problem, file=sys.stderr)
    print(f"{len(folders)} native crates, {len(problems)} problems")
    if args.table and not problems:
        print(table())
    if args.missing:
        left = missing()
        print(f"{len(left)} Rust-dialect crates have no native crate: {', '.join(left) or 'none'}")
    if problems:
        return 1
    if args.bazel:
        return run_bazel(args.bazel, folders, flags=args.bazel_flags)
    return 0


if __name__ == "__main__":
    sys.exit(main())
