#!/usr/bin/env python3
"""Put four questions to plain search and to ask, over real stdio, on a temporary studio.

    python3 examples/ask-mcp/compare.py --binary rattle/rust/target/debug/exograph
"""

import argparse
import json
from pathlib import Path
import subprocess
import sys

import setup_path  # noqa: F401
import studio
from investigate import subject
from tool_client import Session

INIT = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "compare", "version": "1"}}


def ask(binary, root, questions, day=studio.DAY):
    """The replies of one server to several questions, as (answer, bytes of its text)."""
    frames = [{"id": 0, "method": "initialize", "params": INIT}, {"method": "notifications/initialized"}]
    frames += [{"id": n, "method": "tools/call", "params": {"name": "ask", "arguments": {"question": q, "day": day}}}
               for n, q in enumerate(questions, 1)]
    out = subprocess.run([sys.executable, str(Path(__file__).with_name("server.py")), "--binary", binary, "--root", root,
                          "--as", "person:alice"], input="".join(json.dumps({"jsonrpc": "2.0", **f}) + "\n" for f in frames),
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, check=True, timeout=120).stdout
    replies = [json.loads(line) for line in out.splitlines()]
    if [r["id"] for r in replies] != list(range(len(questions) + 1)):
        raise RuntimeError("not one reply to each question")
    results = [r["result"] for r in replies[1:]]
    return [(r["structuredContent"], len(r["content"][0]["text"].encode())) for r in results]


def search(client, question):
    """The observation lines that one search for the same words gives, best first, and its size."""
    ok, body = client.call("search", {"scope": ["notes"], "query": " ".join(subject(question)[0]), "verbosity": "detailed"})
    assert ok
    return [(h["text"][0], bool(h.get("superseded_by"))) for h in body["hits"] if "line" in h and "matched" not in h], len(json.dumps(body).encode())


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", default="exograph")
    binary = parser.parse_args().binary
    failed = False
    with studio.studio(binary) as root:
        answers = ask(binary, root, [case[0] for case in studio.CASES.values()])
        with Session(binary, root, ["--as", "person:alice"]) as client:
            for (case, (question, found_by_search, status, lines, sentence)), (answer, size) in zip(studio.CASES.items(), answers):
                hits, found = search(client, question)
                print("%s: %s" % (case, question))
                print("  search, %d bytes, %d full match%s" % (found, len(hits), "" if len(hits) == 1 else "es"))
                for text, replaced in hits:
                    print("    %s%s" % (text.split(" #stated")[0], "  (marked as replaced)" if replaced else ""))
                print("  ask, %d bytes: %s" % (size, answer["status"]))
                for item in answer["evidence"]:
                    extra = "" if item["quote"] in [t for t, _ in hits] else "  (not found by the search)"
                    print("    %s %s: %s%s" % (item["id"], item["role"], item["quote"].split(" #stated")[0], extra))
                for sentence in answer["follows"]:
                    print("    > " + sentence)
                failed |= ({text for text, _ in hits} != found_by_search or answer["status"] != status
                           or {(e["quote"], e["role"]) for e in answer["evidence"]} != lines
                           or (sentence is not None and sentence not in answer["follows"]))
    print("FAILED" if failed else "PASS")
    return failed


if __name__ == "__main__":
    sys.exit(main())
