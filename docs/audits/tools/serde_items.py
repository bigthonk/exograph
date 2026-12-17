#!/usr/bin/env python3
"""List every struct and enum that derives serde's Deserialize, and its container
attributes.

    serde_items.py [pathspec ...]

Prints one line per item:

    code|test <TAB> file:line <TAB> struct|enum <TAB> name <TAB> deny_unknown_fields yes|no <TAB> container #[serde(...)] attributes

Only files git tracks are read (default pathspec: src/*.rs). The attributes are the ones
stacked directly above the item (derive, serde, doc comments, cfg); field attributes are
not read. code|test follows src_grep.py's rule. It reads text, not the compiler's view:
a Deserialize implemented by hand, or derived through a macro, is not listed.
"""
import argparse
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from src_grep import TEST_FILE, test_lines  # noqa: E402

ITEM = re.compile(r"^\s*(pub(\([^)]*\))?\s+)?(struct|enum)\s+([A-Za-z_][A-Za-z0-9_]*)")
ATTR_OR_DOC = re.compile(r"^\s*(#\[|///|//!|//)")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pathspec", nargs="*", default=["src/*.rs"])
    args = ap.parse_args()
    files = subprocess.run(["git", "ls-files", "-z", "--"] + args.pathspec, capture_output=True, check=True).stdout
    for name in sorted(f for f in files.decode().split("\0") if f):
        with open(name, encoding="utf-8", errors="replace") as fh:
            lines = fh.read().split("\n")
        tests = set(range(len(lines))) if TEST_FILE.search(name) else test_lines(lines)
        for idx, line in enumerate(lines):
            m = ITEM.match(line)
            if not m:
                continue
            # Gather the attribute block above the item; an attribute may span lines.
            j = idx - 1
            block = []
            while j >= 0 and (ATTR_OR_DOC.match(lines[j]) or (block and not lines[j].strip().endswith(("}", ";")) and lines[j].strip() and not ITEM.match(lines[j]) and lines[j].strip().endswith((",", "(")))):
                block.insert(0, lines[j].strip())
                j -= 1
            attrs = " ".join(b for b in block if not b.startswith("//"))
            if not re.search(r"derive\([^)]*\bDeserialize\b", attrs):
                continue
            serde = re.findall(r"#\[serde\(([^\]]*)\)\]", attrs)
            deny = "yes" if any("deny_unknown_fields" in s for s in serde) else "no"
            kind = "test" if idx in tests else "code"
            print(f"{kind}\t{name}:{idx + 1}\t{m.group(3)}\t{m.group(4)}\tdeny_unknown_fields {deny}\t{'; '.join(serde) or '-'}")


if __name__ == "__main__":
    main()
