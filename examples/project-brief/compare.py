#!/usr/bin/env python3
"""The first page of the brief against a chronological read, on the invented museum of sample.py.

    python3 examples/project-brief/compare.py --binary <exograph>

It makes a temporary root with 300 routine commits, asks a real server and prints a table. No
model runs. A fact counts when all its words stand on the page, which favours the raw reads:
they need not say that a line was replaced, starts later or was written down late.
"""

import argparse
import json
import os
from pathlib import Path
import tempfile

from brief import project_brief
from client import Session
from sample import CALLER, ON, REPO, SINCE, VAULT, write_root

FACTS = {
    "what the guide is for now": ["along tours without stairs"],
    "what it was for before": ["along the shortest tour"],
    "where that was decided": ["Weekly call 2026-03-10", "m3"],
    "the next step rests on the old aim": ["Record the tour of the east stairs", "cf996e795ed0"],
    "rc3 waits for a yes": ["May build rc3 go to visitors"],
    "two languages start on 1 April": ["two languages", "2026-04-01"],
    "the museum closed at five all along": ["closes at five", "2026-03-14"],
    "the cause of the crash is disputed": ["crashed without the bundle"],
}


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def held(text):
    return [name for name, words in FACTS.items() if all(w in text for w in words)]


def reach(entries):
    """Bytes read from the start until every fact has been seen, or None."""
    text = ""
    for entry in entries:
        text += entry + "\n"
        if len(held(text)) == len(FACTS):
            return len(text.encode()) - 1
    return None


def commits(client):
    out, more = [], {}
    while True:
        page = client.call("history", op="log", repo=[REPO], since=SINCE, until=ON, limit=100, **more)
        out += [(x["time"], "%s %s %s" % (x["time"], x["loc"]["commit"], x["subject"])) for x in page["commits"]]
        if not page["more"]:
            return out
        more = {"cursor": page["cursor"]}


def note_lines(client):
    """Every line with a day, whatever its category, as text. This is the whole vault's memory."""
    kinds = [g["key"] for g in client.call("search", query=".", mode="regex", scope=["notes"], vault=[VAULT],
                                           group_by="kind", limit=200)["groups"] if g["key"]]
    page = client.call("search", query=".", mode="regex", scope=["notes"], vault=[VAULT], kind=kinds,
                       limit=200, verbosity="detailed")
    assert not page["more"]
    return [(x["line"].get("written", ""), "%s %s" % (x["loc"]["note"], x["text"][0])) for x in page["hits"]]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--binary", required=True)
    parser.add_argument("--commits", type=int, default=300)
    given = parser.parse_args()
    with tempfile.TemporaryDirectory() as work:
        os.environ["HOME"] = os.environ["XDG_CONFIG_HOME"] = work   # not the settings of whoever runs this
        root = write_root(Path(work) / "root", given.binary, commits=given.commits)

        def session():
            return Session(given.binary, root, CALLER, quiet=True)

        with session() as client:
            page = compact(project_brief(client, VAULT, SINCE, ON, repos=[REPO]))
            rows = [("brief", 1, client.calls, len(page.encode()), held(page), reach([page]))]
        size = len(page.encode())

        # The feed that no tool gives: commits and lines in one list, newest first, as bare text.
        with session() as client:
            feed = [x[1] for x in sorted(commits(client) + note_lines(client), reverse=True)]
            calls = client.calls
        first = "\n".join(feed).encode()[:size].decode("utf-8", "ignore")
        rows.append(("chronological feed, as many bytes", calls, calls, len(first.encode()), held(first), reach(feed)))

        # What an assistant that knows the tools would ask first.
        with session() as client:
            body = compact(client.call("search", query=".", mode="regex", scope=["notes"], vault=[VAULT],
                                       kind=["decision", "supersedes", "goal", "question", "contradiction", "next"],
                                       since=SINCE, verbosity="detailed"))
            rows.append(("one search of the lines since then", 1, client.calls, len(body.encode()), held(body), reach([body])))

    print("| First page | Calls by the assistant | Calls to Exograph | Bytes | Facts of %d | Bytes until all |" % len(FACTS))
    print("| --- | --- | --- | --- | --- | --- |")
    for name, asked, calls, size, facts, until in rows:
        print("| %s | %d | %d | %d | %d | %s |" % (name, asked, calls, size, len(facts), until or "never"))
    for name, _, _, _, facts, _ in rows:
        print("\n%s misses: %s" % (name, "; ".join(x for x in FACTS if x not in facts) or "nothing"))


if __name__ == "__main__":
    main()
