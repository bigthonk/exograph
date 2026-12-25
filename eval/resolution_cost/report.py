#!/usr/bin/env python3
"""Writes results.md from results.json, and works out the savings.

    python3 eval/resolution_cost/report.py eval/resolution_cost/results.json > eval/resolution_cost/results.md
    python3 eval/resolution_cost/report.py eval/resolution_cost/results.json --summary   # the tables of README.md
"""
import json
import sys

BYTES_PER_TOKEN = 4   # a rule of thumb, used for the estimates and for nothing else
LINES, NOTES = "raw, line by line", "raw, whole notes"
FULL, SHORT = "current-answer JSON", "compact projection"


class Unverified(Exception):
    pass


def saving(case, base, other):
    """The bytes of final context that `other` spares against `base`. Refuses a route whose
    answer was not found right: fewer bytes with a wrong answer are no saving."""
    rows = {r["route"]: r for r in case["routes"]}
    for route in (base, other):
        if rows[route].get("wrong") != []:
            raise Unverified("%s, %d, %s: the answer was not verified" % (case["shape"], case["revisions"], route))
    return rows[base]["model"]["bytes"]["final_context"] - rows[other]["model"]["bytes"]["final_context"]


def shortest_raw(case):
    return min((LINES, NOTES), key=lambda route: next(
        r["model"]["bytes"]["final_context"] for r in case["routes"] if r["route"] == route))


def avoidable(case):
    """What could be left out with the same verified answer, largest first."""
    if any(step["wrong"] != [] for step in case["projection"]):
        raise Unverified("a step of the projection was not verified")
    out = [("raw: line by line, not whole notes", saving(case, LINES, NOTES))]
    out += [("JSON: " + step["removes"], step["bytes"]) for step in case["projection"]]
    return sorted(out, key=lambda x: -x[1])


def estimate(count):
    return "~" + number(-(-count // BYTES_PER_TOKEN))


def number(n):
    return format(n, ",")


def table(head, rows):
    def row(cells):
        return "| " + " | ".join(map(str, cells)) + " |"
    return "\n".join([row(head), row(["---"] * len(head)), *map(row, rows)])


def label(case):
    return "%s, %d" % (case["shape"], case["revisions"])


def each_route(result):
    for case in result["cases"]:
        for row in case["routes"]:
            yield case, row, row["model"]["bytes"]


def percent(part, whole):
    return "%.0f%%" % (100 * part / whole)


def summary(result):
    """The two tables of README.md."""
    cases = result["cases"]
    routes = [r["route"] for r in cases[0]["routes"]]
    sizes = {(label(c), r["route"]): b for c, r, b in each_route(result)}
    last = [c for c in cases if c["revisions"] == max(x["revisions"] for x in cases)]
    for case in cases:
        saving(case, LINES, NOTES), saving(case, FULL, SHORT)
    return "\n\n".join([
        table(["History", *routes], [[label(c), *(number(sizes[label(c), r]["final_context"]) for r in routes)]
                                     for c in cases]),
        table(["Avoidable cost, in bytes", *map(label, last)],
              [[what, *(number(dict(avoidable(c))[what]) for c in last)] for what, _ in avoidable(last[0])])])


def render(result):
    cases, binary = result["cases"], result["binary"]
    for case in cases:   # nothing is printed of a report with an answer that was not verified
        saving(case, LINES, NOTES), saving(case, NOTES, SHORT), saving(case, FULL, SHORT), avoidable(case)
    names = list(dict.fromkeys(name for case in cases for name in case["answer_fields"]))
    long = [case for case in cases if case["revisions"] == max(c["revisions"] for c in cases)]
    longest = long[0]
    listed = sum(longest["answer_fields"].values())
    raw = {r["route"]: r["result_parts"] for r in longest["routes"] if "result_parts" in r}
    pieces = sorted({p for r in raw.values() for p in r}, key=lambda p: -max(r.get(p, 0) for r in raw.values()))
    timing = result["timing"]

    def span(x):
        return "%.0f (%.0f to %.0f)" % (x["median"], x["min"], x["max"])

    return "\n\n".join([
        "# Results: context spent on corrections and disputes",
        "Written by `report.py` from `results.json`. Do not edit. [README.md](README.md) says what is counted.",
        "- Binary: `%s`, sha256 `%s`, built from `%s` (as given, not checked)\n- Question: %s\n"
        "- Query `%s` on %s, reader `%s`" % (
            binary["version"], binary["sha256"], binary["revision_as_given"] or "not given",
            result["question"], result["query"], result["day"], result["reader"]),
        "## What the model sees",
        "Bytes, measured. The final context is the sum of the three columns before it.",
        table(["History", "Route", "Tool calls", "Definitions", "Calls", "Results", "Final context"],
              [[label(c), r["route"], r["model"]["tool_calls"], *(number(b[k]) for k in (
                  "definitions", "calls", "results", "final_context"))] for c, r, b in each_route(result)]),
        "## What the compact projection saves",
        "Final context, in bytes. Both sides of each comparison gave the state and citations of the key, "
        "but for one thing: raw, whole notes does not tell on whose behalf a line was written.",
        table(["History", "Against the shortest raw route", "Against the current-answer JSON"],
              [[label(c), *("%s (%s)" % (number(saving(c, base, SHORT)), percent(
                  saving(c, base, SHORT), next(b["final_context"] for d, r, b in each_route(result)
                                               if d is c and r["route"] == base)))
                            for base in (shortest_raw(c), FULL))] for c in cases]),
        "## What the server does for it",
        "Not in the model's context on the last two routes.",
        table(["History", "Route", "`search`", "`read`", "`links`", "Calls", "Bytes returned"],
              [[label(c), r["route"], *(r["backend"]["by_tool"].get(t, {"calls": 0})["calls"] for t in (
                  "search", "read", "links")), r["backend"]["calls"], number(r["backend"]["bytes"])]
               for c, r, _ in each_route(result)]),
        "## The largest avoidable costs",
        "Bytes that can go with the same verified answer, for each history. The steps on the JSON are "
        "taken in the order of `project.py`, so they add up. The raw row is the whole difference between "
        "the two raw routes: one more search, both of them detailed, and a read for each line.",
        table(["Cost", *map(label, cases)],
              [[what, *(number(dict(avoidable(c))[what]) for c in cases)] for what, _ in avoidable(longest)]),
        "### Where the bytes of a long history are",
        "The current-answer JSON of `%s`, by field over all %s bytes of the lines it lists, without indentation:" % (
            label(longest), number(listed)),
        table(["Field", "Bytes", "Share"],
              [[name, number(longest["answer_fields"][name]), percent(longest["answer_fields"][name], listed)]
               for name in sorted(names, key=lambda n: -longest["answer_fields"].get(n, 0))
               if name in longest["answer_fields"]]),
        "The results of the raw routes on the same history, by tool and field:",
        table(["Part", *raw], [[p, *(number(r.get(p, 0)) for r in raw.values())] for p in pieces]),
        "## Shortcuts that are no savings",
        "Each looks right on a settled history and gives one answer to a dispute.",
        table(["History", "Shortcut", "Result bytes", "State it gives", "Checked against the key"],
              [[label(c), s["shortcut"], number(s["result_bytes"]), s["state"],
                "refused: " + "; ".join(s["wrong"]) if s["wrong"] else "agrees"]
               for c in cases for s in c["shortcuts"]]),
        "## Timing",
        "Milliseconds, median (fastest to slowest) of %d runs one after another on a shared %s machine with %s "
        "CPUs, Python %s. The total of a raw route runs from starting the server to its last answer. That of "
        "the other two is the whole command, with starting Python and the pipe. Each run gave the "
        "model just what the checked run gave. The time in tool calls of these two is from another run of the client "
        "without the command. The calls of the command itself are not seen: if it had to ask again it would wait half "
        "a second first, which would show in the slowest time. No model is in any of this, nor the 7 seconds that "
        "the client waits by default between its two passes (`--settle 0`)." % (
            timing["samples"], timing["system"], timing["cpus"], timing["python"]),
        table(["History", "Route", "Total", "In tool calls"],
              [["%s, %d" % (t["shape"], t["revisions"]), t["route"], span(t["total"]), span(t["in_tool_calls"])]
               for t in timing["rows"]]),
        "## Estimated tokens",
        "**Not measured.** No tokenizer and no model was run: this is bytes divided by %d, rounded up. "
        "It has no place beside the tokens of the paid runs (`docs/EVAL.md`)." % BYTES_PER_TOKEN,
        table(["History", "Route", "Definitions", "Calls", "Results", "Final context"],
              [[label(c), r["route"], *(estimate(b[k]) for k in ("definitions", "calls", "results", "final_context"))]
               for c, r, b in each_route(result)]),
    ])


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8") as file:
        print((summary if "--summary" in sys.argv[2:] else render)(json.load(file)))
