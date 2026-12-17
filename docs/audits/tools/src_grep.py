#!/usr/bin/env python3
"""Search the crate's tracked Rust sources and say whether each hit is test code.

    src_grep.py [-i] '<python regular expression>' [pathspec ...]

Prints one line per matching line:

    code|test <TAB> file:line:text

Only files git tracks are read (default pathspec: src/*.rs). A hit is `test` when the
file is a test file by name (tests.rs, *_tests.rs, testkit.rs, or under tests/), or when
the line is inside an item that carries #[cfg(test)]: the attribute's item is followed
by brace matching to its end. Comment lines (//, ///, //!) are skipped unless
--comments is given. The split is a heuristic over text, not the compiler's view; the
P0 findings file records how it was checked against clippy's two runs.
"""
import argparse
import re
import subprocess
import sys

TEST_FILE = re.compile(r"(^|/)(tests\.rs|[a-z0-9_]*_tests\.rs|testkit\.rs)$|^tests/")


def test_lines(lines):
    """The set of 0-based line numbers inside #[cfg(test)] items."""
    inside = set()
    i = 0
    n = len(lines)
    while i < n:
        if re.match(r"\s*#\[cfg\((all\()?test\b", lines[i]):
            j = i + 1
            # Skip further attributes and doc comments of the same item.
            while j < n and re.match(r"\s*(#\[|///|//)", lines[j]):
                j += 1
            depth = 0
            opened = False
            k = j
            while k < n:
                code = re.sub(r'"(\\.|[^"\\])*"', '""', lines[k])
                code = re.sub(r"//.*", "", code)
                for ch in code:
                    if ch == "{":
                        depth += 1
                        opened = True
                    elif ch == "}":
                        depth -= 1
                if not opened and code.rstrip().endswith(";"):
                    break
                if opened and depth <= 0:
                    break
                k += 1
            inside.update(range(i, min(k, n - 1) + 1))
            i = k + 1
        else:
            i += 1
    return inside


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-i", action="store_true", help="ignore case")
    ap.add_argument("--comments", action="store_true", help="search comment lines too")
    ap.add_argument("pattern")
    ap.add_argument("pathspec", nargs="*", default=["src/*.rs"])
    args = ap.parse_args()
    rx = re.compile(args.pattern, re.I if args.i else 0)
    files = subprocess.run(["git", "ls-files", "-z", "--"] + args.pathspec, capture_output=True, check=True).stdout
    for name in sorted(f for f in files.decode().split("\0") if f):
        try:
            with open(name, encoding="utf-8", errors="replace") as fh:
                lines = fh.read().split("\n")
        except OSError as e:
            print(f"src_grep: {name}: {e}", file=sys.stderr)
            continue
        whole = bool(TEST_FILE.search(name))
        inside = set() if whole else test_lines(lines)
        for idx, line in enumerate(lines):
            if not args.comments and re.match(r"\s*//", line):
                continue
            if rx.search(line):
                kind = "test" if whole or idx in inside else "code"
                print(f"{kind}\t{name}:{idx + 1}:{line.strip()[:240]}")


if __name__ == "__main__":
    main()
