#!/usr/bin/env python3
"""Plants the facts of facts.py into the baseline workspace of comparison set 1.

    python3 eval/compare/seed.py <run dir> <corpus dir>

Baseline: <run dir>/workspace/notes/*.md, plain Markdown, one dated and signed line per
event, beside repos/ (links to the checkouts). A folder has no access control and no
record of what a writer read, so the private fact is simply there and `read` is dropped.

Until commit cd019a2 this script also planted the same facts into an Exograph root of
config `schema = 1`, through `note_append` in a session started as each writer. That
config was withdrawn before the first release
(docs/decisions/2026-12-11-schema-1-withdrawn.md), so the Exograph rows of
eval/compare/results/2026-12-03/ are rerun from the tree of that commit, with the
binary built there. Comparison sets 2 and 3 seed Exograph with seed2.py.
"""
import os, sys
from facts import EVENTS

if len(sys.argv) != 3:
    sys.exit(__doc__)
run_dir, corpus = [os.path.abspath(a) for a in sys.argv[1:3]]

# baseline
ws = os.path.join(run_dir, "workspace")
os.makedirs(os.path.join(ws, "repos"), exist_ok=True)
for r in sorted(os.listdir(corpus)):
    link = os.path.join(ws, "repos", r)
    if not os.path.lexists(link):
        os.symlink(os.path.join(corpus, r), link)
seen = set()
for e in EVENTS:
    p = os.path.join(ws, "notes", e["note"])
    os.makedirs(os.path.dirname(p), exist_ok=True)
    if e["note"] not in seen:
        seen.add(e["note"])
        open(p, "w").write("# %s\n\n" % e["title"])
    who = " for ".join(reversed(e["chain"][1:])) + " for " + e["chain"][0] if e.get("chain") else e["by"]
    open(p, "a").write("- [%s] %s (by: %s, %s)\n" % (e["category"], e["text"], who, e["date"]))
