#!/usr/bin/env python3
"""Say, for each hit of src_grep.py, which function it is in and whether that code runs
on the async runtime.

    src_grep.py '<pattern>' | async_context.py          one line per hit
    async_context.py --regions [pathspec ...]           the async regions themselves

Per hit it prints:

    code|test <TAB> file:line <TAB> enclosing fn <TAB> context <TAB> text

where context is one of

    async-fn      the innermost enclosing body is an `async fn`
    async-block   ... an `async { }` or `async move { }` block
    offloaded     ... a closure passed to spawn_blocking or thread::spawn (it runs on
                  another thread, even when it is written inside async code)
    sync          none of these: an ordinary function. It still blocks the runtime if an
                  async caller calls it; this tool does not follow calls.

A closure that is not handed to spawn_blocking or thread::spawn inherits the context of
the code around it. --regions lists every async fn, async block and offloaded closure
(code or test, kind, file:start-end, number of lines, name; a region starts at the line
of its opening brace), so the bodies can be read and their callees followed by hand.

How it works: it matches braces line by line, with string literals, char literals and
`//` comments removed, and names each `{` by the text before it since the last `;`, `{`
or `}` (at most 2,000 characters back). It reads text, not the compiler's view. A raw
string or block comment holding an unbalanced brace would shift it.
"""
import argparse
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from src_grep import TEST_FILE, test_lines  # noqa: E402

STRIP = [
    (re.compile(r'r#*"[^"]*"#*'), '""'),
    (re.compile(r'"(\\.|[^"\\])*"'), '""'),
    (re.compile(r"'(\\.|[^'\\])'"), "' '"),
    (re.compile(r"/\*.*?\*/"), ""),
    (re.compile(r"//.*"), ""),
]
FN = re.compile(r"\bfn\s+([A-Za-z_][A-Za-z0-9_]*)")
ASYNC_FN = re.compile(r"\basync\s+(unsafe\s+)?(extern\s+\"[^\"]*\"\s+)?fn\b")
ASYNC_BLOCK = re.compile(r"\basync(\s+move)?\s*$")
CLOSURE = re.compile(r"(\|[^|]*\||\|\|)\s*(->\s*[^{]+)?$")
OFFLOAD = re.compile(r"spawn_blocking|thread::spawn|thread::Builder|\.spawn_scoped|\bscope\.spawn|\bs\.spawn")


def strip(line):
    for rx, rep in STRIP:
        line = rx.sub(rep, line)
    return line


def regions(lines):
    """Return (per-line stack snapshot, list of closed regions).

    A region is (kind, name, start line, end line), lines 1-based; kind is fn, async-fn,
    async-block, offloaded, closure or block.
    """
    stack = []          # [kind, name, start]
    before = []         # stack (as tuple) at the start of each line
    closed = []
    header = ""         # text since the last ; { }
    current_fn = ""
    for idx, raw in enumerate(lines):
        before.append(tuple(tuple(s) for s in stack))
        code = strip(raw)
        for ch in code:
            if ch == "{":
                h = header.strip()
                m = FN.search(h)
                off = OFFLOAD.search(h)
                if m:
                    kind = "async-fn" if ASYNC_FN.search(h) else "fn"
                    name = m.group(1)
                elif ASYNC_BLOCK.search(h):
                    kind, name = "async-block", ""
                elif off and "|" in h[off.end():]:
                    # spawn_blocking(move || { or spawn_blocking(move || match x {
                    kind, name = "offloaded", ""
                elif CLOSURE.search(h):
                    kind, name = "closure", ""
                else:
                    kind, name = "block", ""
                stack.append([kind, name, idx + 1])
                header = ""
            elif ch == "}":
                if stack:
                    kind, name, start = stack.pop()
                    closed.append((kind, name, start, idx + 1))
                header = ""
            elif ch == ";":
                header = ""
            else:
                header += ch
        header = (header + " ")[-2000:]
    return before, closed


def context_of(stack):
    """Innermost fn name and the context of a line, given the stack at that line."""
    fn_name = ""
    ctx = None
    for kind, name, _start in reversed(stack):
        if ctx is None:
            if kind in ("async-fn", "async-block", "offloaded"):
                ctx = kind
            elif kind == "fn":
                ctx = "sync"
        if not fn_name and kind in ("fn", "async-fn"):
            fn_name = name
        if ctx and fn_name:
            break
    return fn_name or "-", ctx or "sync"


_cache = {}


def analyse(name):
    """(stack per line, closed regions, set of 0-based test lines) of one file."""
    if name not in _cache:
        try:
            with open(name, encoding="utf-8", errors="replace") as fh:
                lines = fh.read().split("\n")
        except OSError as e:
            print(f"async_context: {name}: {e}", file=sys.stderr)
            lines = []
        tests = set(range(len(lines))) if TEST_FILE.search(name) else test_lines(lines)
        _cache[name] = regions(lines) + (tests,)
    return _cache[name]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--regions", action="store_true", help="list the async regions instead of reading hits")
    ap.add_argument("pathspec", nargs="*", default=["src/*.rs"])
    args = ap.parse_args()
    if args.regions:
        files = subprocess.run(["git", "ls-files", "-z", "--"] + args.pathspec, capture_output=True, check=True).stdout
        for name in sorted(f for f in files.decode().split("\0") if f):
            before, closed, tests = analyse(name)
            for kind, rname, start, end in sorted(closed, key=lambda r: r[2]):
                if kind in ("async-fn", "async-block", "offloaded"):
                    fn_name, _ = context_of(before[start - 1]) if start - 1 < len(before) else ("-", "")
                    label = rname if kind == "async-fn" else f"in {fn_name}"
                    where = "test" if start - 1 in tests else "code"
                    print(f"{where}\t{kind}\t{name}:{start}-{end}\t{end - start + 1}\t{label}")
        return
    for raw in sys.stdin:
        raw = raw.rstrip("\n")
        parts = raw.split("\t", 1)
        if len(parts) != 2:
            continue
        kind, rest = parts
        m = re.match(r"([^:]+):(\d+):(.*)", rest)
        if not m:
            continue
        name, line, text = m.group(1), int(m.group(2)), m.group(3)
        before, _, _ = analyse(name)
        stack = before[line - 1] if 0 < line <= len(before) else ()
        fn_name, ctx = context_of(stack)
        print(f"{kind}\t{name}:{line}\t{fn_name}\t{ctx}\t{text}")


if __name__ == "__main__":
    main()
