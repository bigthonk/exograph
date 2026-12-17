#!/usr/bin/env python3
"""Turn `cargo clippy --message-format=json` output into one line per hit.

Reads cargo's JSON messages on standard input and writes tab-separated lines:

    lint <TAB> file <TAB> line <TAB> column <TAB> message

One line per primary span, sorted, duplicates removed (with --all-targets the same
source line is reported once for the library and once for its test build). Paths are
the ones cargo prints, relative to the workspace root. Only lints whose name starts
with `clippy::` or that are named with --also are kept; rustc's own warnings are
dropped unless asked for.

    cargo clippy --message-format=json -- -W clippy::unwrap_used | clippy_hits.py
"""
import argparse
import json
import sys


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--also", action="append", default=[], help="a rustc lint name to keep as well")
    ap.add_argument("--only", action="append", default=[], help="keep only these lints (full name, e.g. clippy::unwrap_used)")
    args = ap.parse_args()
    hits = set()
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw.startswith("{"):
            continue
        try:
            msg = json.loads(raw)
        except ValueError:
            continue
        if msg.get("reason") != "compiler-message":
            continue
        m = msg.get("message") or {}
        code = (m.get("code") or {}).get("code")
        if not code:
            continue
        if args.only:
            if code not in args.only:
                continue
        elif not code.startswith("clippy::") and code not in args.also:
            continue
        text = (m.get("message") or "").split("\n")[0]
        for span in m.get("spans") or []:
            if span.get("is_primary"):
                hits.add((code, span["file_name"], span["line_start"], span["column_start"], text))
    for code, file, line, col, text in sorted(hits):
        print(f"{code}\t{file}\t{line}\t{col}\t{text}")


if __name__ == "__main__":
    main()
