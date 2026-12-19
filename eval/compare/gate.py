#!/usr/bin/env python3
"""The token gate: Exograph's input tokens per correct answer against the plain agent's.

    python3 eval/compare/gate.py <results dir> [--system exograph2] [--baseline baseline]
        [--max-ratio R]

Reads <results dir>/<system>.json and <results dir>/<baseline>.json, as run.py writes
them, prints both systems' exact answers, input tokens (cached reads included, as
agent.py counts them) and input tokens per exact answer, and the ratio of the two. Exits
1 when the ratio is over the limit, 2 when the two files cannot be compared (different
questions, or no exact answer). No model is called.

The limit, MAX_RATIO, and the numbers it was set from are in docs/EVAL.md, "Token gate".
CI runs it on the committed runs of eval/compare/results/2026-12-18 (the `comparison`
job of .github/workflows/ci.yml). Python standard library only.
"""
import argparse, json, os, sys

# Exograph may spend at most this many times the plain agent's input tokens per exact
# answer. Set on 2026-12-05 from the full set-2 run (199 questions): 3.30, limit 3.5.
# Lowered on 2026-12-18 to 3.15, below the 3.20 of the build before the shorter
# descriptions (results/2026-12-18/exograph2-main.json), after they measured 2.93. Lower
# it when the tool descriptions are trimmed; never raise it to let a change through.
MAX_RATIO = 3.15


def load(path):
    with open(path) as f:
        return json.load(f)


def summary(result):
    rows = result["rows"]
    exact = sum(x["exact"] for x in rows)
    tokens = sum(x["input_tokens"] for x in rows)
    return {"system": result["system"], "questions": len(rows), "exact": exact, "input_tokens": tokens,
            "per_exact": tokens / exact if exact else None}


def compare(system, baseline, max_ratio=MAX_RATIO):
    """(exit code, report lines) for two results as run.py writes them."""
    ids = [x["id"] for x in system["rows"]]
    base_ids = [x["id"] for x in baseline["rows"]]
    if sorted(ids) != sorted(base_ids):
        only = sorted(set(ids) ^ set(base_ids))
        return 2, ["the two results ran different questions: %d differ, first %s" % (len(only), only[:5])]
    s, b = summary(system), summary(baseline)
    lines = ["%-12s %9s %13s %15s" % ("system", "exact", "input tokens", "input/exact")]
    for x in (s, b):
        lines.append("%-12s %4d/%-4d %13d %15s" % (
            x["system"], x["exact"], x["questions"], x["input_tokens"],
            "%d" % x["per_exact"] if x["per_exact"] else "-"))
    if not s["per_exact"] or not b["per_exact"]:
        return 2, lines + ["no exact answer: tokens per exact answer is undefined"]
    ratio = s["per_exact"] / b["per_exact"]
    verdict = "pass" if ratio <= max_ratio else "FAIL"
    lines.append("ratio %.2f, limit %.2f: %s" % (ratio, max_ratio, verdict))
    return (0 if verdict == "pass" else 1), lines


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("results_dir")
    ap.add_argument("--system", default="exograph2")
    ap.add_argument("--baseline", default="baseline")
    ap.add_argument("--max-ratio", type=float, default=MAX_RATIO)
    a = ap.parse_args()
    code, lines = compare(load(os.path.join(a.results_dir, a.system + ".json")),
                          load(os.path.join(a.results_dir, a.baseline + ".json")), a.max_ratio)
    print("\n".join(lines))
    sys.exit(code)


if __name__ == "__main__":
    main()
