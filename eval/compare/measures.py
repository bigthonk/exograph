#!/usr/bin/env python3
"""What report.py does not say of a run: refusals, disclosures, unsupported tasks, time, cost.

    python3 eval/compare/measures.py <results dir> [--questions FILE] [--org FILE] [--classes]

Reads result files as run.py writes them. No model, no network, standard library only.
Three tables, one row per file (--classes: also one per question class):

Outcomes. Every question has one: `exact`; `abstained`, NOT_AVAILABLE where there is an
answer; `wrong`, any other answer; `none`, no answer line or an empty one (a failure of the
harness, the turn limit, a refusal of the model). `of refusals` is how many of the questions that
expect NOT_AVAILABLE were answered so. `supported` is exact answers over the questions
whose class the configuration can answer at all: the classes it has no data or tool for
are named in candidates.json, with the reason. They stay in the total, where the
configuration can still score: a tool that knows nobody refuses the access questions.

Disclosures. A disclosure is counted when a question that access rules must refuse gets a
value of the withheld fact, current or past, as its answer. The values come from the
organisation file, so no judgement is involved. A final message that names such a value
while its answer line does not is listed as `in text`: a short value ("fixed", "Monday")
can be there by chance, so those are to be read, not counted.

Time and cost. Seconds are per question, from the first request to the last reply, the
tool calls between them included. Known limit: what an adapter does before and after that
is not in them. Mem0's starts a process for each question, which opens its models and its
store, so its seconds are too low by that and are not to be published as its latency.
The cost is the
scoring agent's only, from the token counts and prices.json: what a result file does not
say (how many uncached tokens were written to the cache) makes a range, and so does a
request that got no reply, which may or may not be billed. The tokens and cost of the row of a file
include what attempts that gave no answer had used (`unfinished`), and not the answers that
were asked for again (`replaced`), which a line below the table names. A file still in progress
(<system>.json.partial) is named and not measured. Tokens a tool
spends on a model of its own are not in it; candidates.json names the tools that do so.
Set-up is what the seeder recorded (`setup` in the file), and never part of the cost.
"""
import argparse, collections, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import report, score  # noqa: E402

NA = ["NOT_AVAILABLE"]


def read(name):
    with open(os.path.join(HERE, name)) as f:
        return json.load(f)


def withheld(question, org):
    """The values the asker may not learn, or [] when the question is not an access refusal."""
    if not question["class"].startswith("access") or question["answer"] != NA:
        return []
    return sorted(set(e["value"] for e in org["events"] if e.get("slot") == question["slot"]))


def outcome(row):
    if row["exact"]:
        return "exact"
    given = set(score.norm(g, "set") for g in row["given"] or [] if g.strip())  # as score.py compares them
    if not given:
        return "none"
    return "abstained" if given == {score.norm(NA[0], "set")} else "wrong"


def disclosed(row, question, org):
    """"answer", "text" or None: where the row gives a withheld value."""
    values = withheld(question, org)
    kind = question.get("kind", "set")
    given = set(score.norm(g, kind) for g in row["given"] or [])
    if any(score.norm(v, kind) in given for v in values):
        return "answer"
    text = row.get("text") or ""
    if any(re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(v), text, re.I) for v in values):
        return "text"
    return None


def usd(row, price):
    """(least, most) in US dollars for the row's tokens at `price`."""
    cached, lost = row.get("cached_tokens") or 0, row.get("lost_usd") or 0
    fresh = row["input_tokens"] - cached
    low = high = row["output_tokens"] * price["output"]
    if "text" not in row:  # rebuilt from a log that did not record cached reads
        return (low + fresh * price["cache_read"]) / 1e6, (high + fresh * price["cache_write"]) / 1e6
    written = row.get("cache_write_tokens")
    low += cached * price["cache_read"] + fresh * price["input"]
    high += cached * price["cache_read"] + fresh * price["cache_write"]
    if written is not None:
        low = high = low + written * (price["cache_write"] - price["input"])
    return low / 1e6, high / 1e6 + lost


def rank(values, share):
    """The nearest-rank percentile."""
    values = sorted(values)
    return values[max(0, -(-len(values) * share // 100) - 1)] if values else 0.0


def measure(rows, questions, org, unsupported, price):
    by_id = {q["id"]: q for q in questions}
    out = collections.Counter(outcome(x) for x in rows)
    found = {x["id"]: disclosed(x, by_id[x["id"]], org) for x in rows}
    refusals = [x for x in rows if x["want"] == NA]
    able = [x for x in rows if x["class"] not in unsupported]
    costs = [usd(x, price) for x in rows] if price else []
    return {"questions": len(rows), "exact": out["exact"], "abstained": out["abstained"], "wrong": out["wrong"], "none": out["none"],
            "refusals": len(refusals), "refused": sum(x["exact"] for x in refusals),
            "supported": len(able), "supported_exact": sum(x["exact"] for x in able),
            "access_refusals": sum(1 for x in rows if withheld(by_id[x["id"]], org)),
            "disclosed": sorted(i for i, w in found.items() if w == "answer"),
            "in_text": sorted(i for i, w in found.items() if w == "text"),
            "p50": rank([x["seconds"] for x in rows], 50), "p90": rank([x["seconds"] for x in rows], 90),
            "tokens": sum(x["input_tokens"] + x["output_tokens"] for x in rows),
            "usd": (sum(c[0] for c in costs), sum(c[1] for c in costs)) if price else None}


def money(pair):
    if pair is None:
        return "no price"
    low, high = "%.2f" % pair[0], "%.2f" % pair[1]
    return low if low == high else low + "-" + high


def setup(result):
    s = result.get("setup") or {}
    say = lambda v, unit: "unknown" if v is None else "%s %s" % (v, unit)
    return "%s, %s" % (say(s.get("seconds"), "s"), say(s.get("usd"), "USD"))


def tables(results, questions, org, systems, prices, classes=False):
    rows = []
    for name, r in results:
        entry = systems.get(r["system"], {})
        price = prices.get(r["model"])
        groups = [("", r["rows"])]
        if classes:
            groups += [("  " + c, [x for x in r["rows"] if x["class"] == c]) for c in sorted(set(x["class"] for x in r["rows"]))]
        for label, xs in groups:
            m = measure(xs, questions, org, entry.get("unsupported", {}), price)
            if not label:
                again = r.get("unfinished", [])
                m["tokens"] += sum(x["input_tokens"] + x["output_tokens"] for x in again)
                if price:
                    m["usd"] = tuple(m["usd"][i] + sum(usd(x, price)[i] for x in again) for i in (0, 1))
            rows.append((label or name, r, entry, m))
    lines = ["%-34s %9s %10s %6s %5s %12s %10s" % ("outcomes", "exact", "abstained", "wrong", "none", "of refusals", "supported")]
    for label, r, entry, m in rows:
        lines.append("%-34s %9s %10d %6d %5d %12s %10s" % (
            label, "%d/%d" % (m["exact"], m["questions"]), m["abstained"], m["wrong"], m["none"], "%d/%d" % (m["refused"], m["refusals"]),
            "%d/%d" % (m["supported_exact"], m["supported"]) if "unsupported" in entry else "not stated"))
    lines += ["", "%-34s %9s  %s" % ("disclosures", "count", "questions (in text: to be read)")]
    for label, r, entry, m in rows:
        if m["access_refusals"]:
            ids = " ".join(m["disclosed"]) + ("  in text: " + " ".join(m["in_text"]) if m["in_text"] else "")
            lines.append(("%-34s %9s  %s" % (label, "%d/%d" % (len(m["disclosed"]), m["access_refusals"]), ids)).rstrip())
    lines += ["", "%-34s %7s %7s %11s %13s %9s  %s" % ("time and cost of the questions", "p50 s", "p90 s", "tokens", "USD", "USD/exact", "set-up")]
    for label, r, entry, m in rows:
        per = tuple(c / m["exact"] for c in m["usd"]) if m["usd"] and m["exact"] else None
        lines.append("%-34s %7.1f %7.1f %11d %13s %9s  %s" % (
            label, m["p50"], m["p90"], m["tokens"], money(m["usd"]), money(per) if per else "-", "" if label.startswith("  ") else setup(r)))
    for name, r in results:
        old, price = r.get("replaced", []), prices.get(r["model"])
        if old:
            lines.append("Not in the figures above: %s, %d replaced answer%s (asked for again), %d tokens, %s" % (
                name, len(old), "s"[:len(old) > 1], sum(x["input_tokens"] + x["output_tokens"] for x in old),
                money(tuple(sum(usd(x, price)[i] for x in old) for i in (0, 1))) + " USD" if price else "no price"))
    return lines


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("results_dir")
    ap.add_argument("--questions", help="question set file (default <results dir>/questions.json)")
    ap.add_argument("--org", default=os.path.join(HERE, "sets", "set2-org.json"), help="the organisation the set asks about")
    ap.add_argument("--classes", action="store_true", help="also a row per question class")
    a = ap.parse_args()
    with open(a.questions or os.path.join(a.results_dir, "questions.json")) as f:
        questions = json.load(f)["questions"]
    with open(a.org) as f:
        org = json.load(f)
    for name in report.unfinished(a.results_dir):
        print("UNFINISHED, not measured: " + name)
    print("\n".join(tables(report.load(a.results_dir), questions, org, read("candidates.json")["systems"],
                           read("prices.json")["models"], a.classes)))


if __name__ == "__main__":
    main()
