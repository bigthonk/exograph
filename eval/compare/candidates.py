#!/usr/bin/env python3
"""Writes docs/landscape/eligibility.md from candidates.json, or checks that it is current.

    python3 eval/compare/candidates.py [--check]

candidates.json holds two things: `candidates`, every way of giving an agent memory that
was considered for the comparison, and `systems`, what measures.py needs to know of each
scored configuration (the question classes it has no data or tool for, and whether it
spends tokens on a model of its own). Edit that file, not the page.
"""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE = os.path.join(HERE, "..", "..", "docs", "landscape", "eligibility.md")
FIELDS = ("name", "group", "decision", "status", "version", "licence", "access", "reset", "tasks", "cost", "why", "sources")
DECISIONS = ("included", "eligible", "excluded")

HEAD = """# Who could be compared: the candidates and their eligibility

<!-- Written by eval/compare/candidates.py from eval/compare/candidates.json. Edit that file. -->

Read on %(read)s from each project's own repository, documentation and package, linked
under each candidate. This page extends the eleven systems of [matrix.md](matrix.md) and
scores nothing itself.

- **Included**: an adapter is in `eval/compare/`.
- **Eligible**: it could be run under the rules below, and no adapter exists yet.
- **Excluded**: it cannot be run under them, for the reason given.
- **Untested** means that nobody here has run it on the questions. It says nothing about how
  well the tool works.

To be eligible, a candidate must be available without a sales contact or a hosted account
that would hold the corpus, run at a version that can be named, start each run from a state
that can be put back, and be told apart from what is already scored. Costs are estimates
for the 199 questions of set 2 with `claude-opus-5-5` at low effort, at the list prices of
%(read)s (`eval/compare/prices.json`), from the token counts of the committed runs.
"""

TAIL = """
## What cannot be held constant

The question set, the expected answers, the scoring, the model, its effort, the limit of 24
turns and the 12,000 characters shown of a tool result are the same for every system that
`eval/compare/agent.py` drives. These differ, and a table that puts the tracks side by side
has to say so:

- **Native assistants bring their own loop**: their system prompt, tools, turn limit and
  handling of long results are not those of `agent.py`. A difference in score or tokens is
  that of the whole assistant, not of its memory.
- **Access is not one thing.** Exograph, Krimto, PipesHub, Cognee and mcp-memory-service
  enforce it themselves; for Basic Memory, Graphiti and the vector baseline the adapter does,
  so the access questions measure the adapter; the plain agents have none.
- **Models inside a tool.** What a tool spends on a model of its own is not in the token
  counts. `candidates.json` names the scored tools that do so.
- **Retained state.** The included configurations keep nothing from one question to the next:
  the shell's scratch folder is deleted with the question, and the index is only read. A tool that learns from its own sessions would have to
  be put back before every question.
"""


def load():
    with open(os.path.join(HERE, "candidates.json"), encoding="utf-8") as f:
        return json.load(f)


def link(s):
    if s.startswith("docs/landscape/"):
        return "[%s](%s)" % (s, s[len("docs/landscape/"):])
    return "[%s](../../%s)" % (s, s) if s.startswith("eval/") else "<%s>" % s


def page(data):
    out = [HEAD % data, "## The table", "", "| Candidate | Kind | Version | Licence | Tasks it can support | Estimated cost of the questions | Decision | Status |",
           "|---|---|---|---|---|---|---|---|"]
    order = sorted(data["candidates"], key=lambda c: DECISIONS.index(c["decision"]))
    for c in order:
        cells = [c["name"], c["group"], c["version"], c["licence"], c["tasks"], c["cost"], "**%s**" % c["decision"].capitalize(), c["status"].capitalize()]
        out.append("| " + " | ".join(cells) + " |")
    out += ["", "## Access, reset and reasons"]
    for c in order:
        out += ["", "### " + c["name"], "", "- **%s.** %s." % (c["decision"].capitalize(), c["why"].rstrip(".")),
                "- **Access:** %s." % c["access"].rstrip("."), "- **Reset:** %s." % c["reset"].rstrip("."),
                "- **Sources:** " + ", ".join(link(s) for s in c["sources"])]
    return "\n".join(out) + "\n" + TAIL


def main():
    text = page(load())
    if "--check" in sys.argv[1:]:
        with open(PAGE, encoding="utf-8") as f:
            if f.read() != text:
                sys.exit("docs/landscape/eligibility.md is not what candidates.json gives; run candidates.py")
        return
    with open(PAGE, "w", encoding="utf-8") as f:
        f.write(text)


if __name__ == "__main__":
    main()
