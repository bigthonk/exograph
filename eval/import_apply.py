#!/usr/bin/env python3
"""#378. Can a new session answer a question from notes I had before Exograph?

    cargo build --locked --manifest-path Cargo.toml -p exograph
    cargo build --locked --manifest-path examples/import/Cargo.toml --examples
    python3 eval/import_apply.py

Python standard library only; no model and no network. An invented notebook says when a
sluice was repaired. The question is asked of a new session of the real server before
the import, where it must fail, after it, and after the same import again. The index is
brought up to date before each question; that the server does so by itself is tested in
examples/import/tests/import_apply.rs. The last line is PASS or FAIL.
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from mcp import Server

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / "target/debug/exograph"
TOOLS = ROOT / "examples/import/target/debug/examples"
PARAGRAPH = "The sluice at Quillmere was repaired on 14 May, and the herons came back in June."
QUERY = "When was the Quillmere sluice repaired"


def ask(root):
    """The paragraph, read through the best hit of a new session; None without a hit."""
    subprocess.run([SERVER, "sync", "--no-fetch", "--root", root],
                   check=True, stdout=subprocess.DEVNULL)
    server = Server(str(SERVER), str(root), ["--as", "person:alex"], check_shapes=True)
    try:
        server.handshake()
        ok, body, _ = server.call("search", {"query": QUERY, "scope": ["notes"]})
        if not ok:
            raise RuntimeError(body)
        if not body["hits"]:
            return None
        ok, body, _ = server.call("read", {"note": body["hits"][0]["loc"]["note"]})
        if not ok or PARAGRAPH not in json.dumps(body):
            raise RuntimeError(body)
        return PARAGRAPH
    finally:
        server.close()
        if server.violations:
            raise RuntimeError(server.violations)


def main():
    with tempfile.TemporaryDirectory() as temp:
        base = Path(temp).resolve()
        notebook, root = base / "notebook", base / "root"
        vault = root / "vaults/person/alex"
        (notebook / "field").mkdir(parents=True)
        vault.mkdir(parents=True)
        (notebook / "field/Sluice.md").write_text("# Sluice\n\n%s\n" % PARAGRAPH)
        (notebook / "index.md").write_text("# Index\nSee [[Sluice]].\n")
        (root / "exograph.toml").write_text('schema = 2\norganisation = "alex"\n\n[people.alex]\n')

        def copy():
            plan = subprocess.run([TOOLS / "import", notebook, vault, "notebook"],
                                  check=True, capture_output=True).stdout
            subprocess.run([TOOLS / "import-apply", "-", notebook, vault, "--copy"],
                           input=plan, check=True, stdout=subprocess.DEVNULL)
            return sorted((str(p), p.stat().st_mtime_ns) for p in vault.rglob("*"))

        before = ask(root)
        first = copy()
        after = ask(root)
        second = copy()
        again = ask(root)
    print("before the import:     ", before or "no answer")
    print("after it:              ", after or "no answer")
    print("after importing again: ", again or "no answer",
          "(nothing changed)" if first == second else "(THE VAULT CHANGED)")
    passed = before is None and after and again and first == second
    print("PASS" if passed else "FAIL")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
