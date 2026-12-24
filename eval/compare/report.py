#!/usr/bin/env python3
"""The published tables, recomputed from result files. No model, no network.

    python3 eval/compare/report.py <results dir> [--questions FILE] [--check] [--sample N]

Reads every result file in <results dir> (JSON with `rows`, as run.py writes them) and
prints three tables: totals (exact answers, input tokens per exact answer rounded to the
nearest token, and the tool calls, output tokens and seconds run.py also records), the
score by question group as docs/landscape/matrix.md groups the classes, and the exact
answers that are NOT_AVAILABLE where that is the expected answer.

--check scores every stored answer again with score.py against the question set
(--questions, default <results dir>/questions.json) and exits 1 when a stored score does
not come out the same, a row's expected answer or class differs from the set's, or the
answer parsed from a row's final message is not the stored one. Rows asked as another
identity than the set names, and rows that hold no final message, are listed but do
not fail.

--sample N keeps the N questions `run.py --sample N` takes (default seed), to compare
a full run with a run over the sample.

A run that has not finished (<system>.json.partial) is named and not in the tables, and
fails --check, as do a file without answers or with two to one question, a file whose
recorded question set is another one, and a directory without any result.

gate.py prints input tokens per exact answer rounded down; this prints them rounded to
the nearest token, as docs/BENCHMARKS.md does. Python standard library only.
"""
import argparse, hashlib, json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import score  # noqa: E402

GROUPS = [("access", ["access-person", "access-delegated", "access-autonomous"]),
          ("authorship", ["authorship", "chain", "kind", "owner"]),
          ("read-set", ["read-set"]),
          ("time", ["as-of", "current", "supersession"]),
          ("history", ["history", "history-past-state"]),
          ("code", ["code", "code-cross-repo", "fact-code"])]
NA = ["NOT_AVAILABLE"]


def load(results_dir):
    """[(file name without .json, result)] for the result files of a directory."""
    out = []
    for name in sorted(os.listdir(results_dir)):
        if not name.endswith(".json"):
            continue
        with open(os.path.join(results_dir, name)) as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("rows"), list):
            out.append((name[:-5], data))
    return out


def fingerprint(questions):
    """Of a question set, wording included. run.py records it as `asked`."""
    return "sha256:" + hashlib.sha256(json.dumps(questions, sort_keys=True).encode()).hexdigest()


def unfinished(results_dir):
    """The files of runs that stopped before their last question (run.py --resume)."""
    return sorted(n for n in os.listdir(results_dir) if n.endswith(".json.partial"))


def total(rows):
    exact = sum(x["exact"] for x in rows)
    tokens = sum(x["input_tokens"] for x in rows)
    # A row rebuilt from a run log has no cached count; it counts as 0.
    return {"questions": len(rows), "exact": exact, "input_tokens": tokens,
            "cached_tokens": sum(x.get("cached_tokens") or 0 for x in rows),
            "output_tokens": sum(x["output_tokens"] for x in rows),
            "tool_calls": sum(x["tool_calls"] for x in rows),
            "seconds": sum(x["seconds"] for x in rows),
            "per_exact": tokens / exact if exact else None}


def groups(rows):
    """[(group, exact, questions, input tokens per exact answer or None)]."""
    out = []
    for name, classes in GROUPS:
        t = total([x for x in rows if x["class"] in classes])
        out.append((name, t["exact"], t["questions"], t["per_exact"]))
    return out


def abstentions(rows):
    """(exact answers, those that are NOT_AVAILABLE as expected, input tokens per other
    exact answer or None)."""
    t = total(rows)
    na = sum(x["exact"] for x in rows if x["want"] == NA)
    real = t["exact"] - na
    return t["exact"], na, (t["input_tokens"] / real if real else None)


def check(rows, questions):
    """(problems, notes): what fails the check, and what is only reported."""
    by_id = {q["id"]: q for q in questions}
    ids = [x["id"] for x in rows]
    problems, other_asker, no_text = [] if rows else ["no answers"], [], 0
    problems += ["%s: answered %d times" % (i, ids.count(i)) for i in sorted(set(ids)) if ids.count(i) > 1]
    for x in rows:
        q = by_id.get(x["id"])
        if q is None:
            problems.append("%s: not in the question set" % x["id"])
            continue
        if x["want"] != q["answer"] or x["class"] != q["class"]:
            problems.append("%s: expected answer or class differs from the set's" % x["id"])
        exact, overlap = score.score(q, x["given"])
        if exact != x["exact"] or abs(overlap - x["overlap"]) > 0.0006:
            problems.append("%s: stored exact=%s overlap=%s, scored again exact=%s overlap=%.3f" % (
                x["id"], x["exact"], x["overlap"], exact, overlap))
        if isinstance(x.get("text"), str):
            if score.parse(x["text"]) != x["given"]:
                problems.append("%s: the final message does not give the stored answer" % x["id"])
        else:
            no_text += 1
        if (x["as"], x.get("for")) != (q["as"], q.get("for")):
            other_asker.append(x["id"])
    notes = []
    if other_asker:
        notes.append("%d rows asked as another identity than the set names: %s" % (len(other_asker), " ".join(other_asker)))
    if no_text:
        notes.append("%d rows hold no final message (rebuilt from a run log): the stored answer was scored" % no_text)
    return problems, notes


def whole(v):
    return "%d" % round(v) if v is not None else "-"


def report(results, questions=None, do_check=False, sample=None):
    """(exit code, lines)."""
    if sample:
        import run  # imported here: it loads every adapter
        keep = set(q["id"] for q in run.stratified(questions, sample, "0"))
        results = [(name, dict(r, rows=[x for x in r["rows"] if x["id"] in keep])) for name, r in results]
    results = sorted(results, key=lambda nr: (-len(nr[1]["rows"]), -total(nr[1]["rows"])["exact"], nr[0]))
    lines = ["%-34s %9s %13s %13s %10s %7s %8s %13s" % (
        "file", "exact", "input tokens", "cached", "output", "calls", "seconds", "input/exact")]
    for name, r in results:
        t = total(r["rows"])
        lines.append("%-34s %4d/%-4d %13d %13d %10d %7d %8.0f %13s" % (
            name, t["exact"], t["questions"], t["input_tokens"], t["cached_tokens"], t["output_tokens"],
            t["tool_calls"], t["seconds"], whole(t["per_exact"])))
    lines += ["", "exact answers and input tokens per exact answer, by question group",
              "%-34s" % "file" + "".join(" %16s" % g for g, _ in GROUPS)]
    for name, r in results:
        lines.append("%-34s" % name + "".join(" %16s" % ("%d/%d %s" % (e, n, whole(p))) for _, e, n, p in groups(r["rows"])))
    lines += ["", "%-34s %9s %15s %8s %14s" % ("file", "exact", "NOT_AVAILABLE", "other", "input/other")]
    for name, r in results:
        e, na, per = abstentions(r["rows"])
        lines.append("%-34s %9d %15d %8d %14s" % (name, e, na, e - na, whole(per)))
    code = 0
    if do_check:
        lines.append("")
        for name, r in results:
            problems, notes = check(r["rows"], questions)
            if r.get("asked", fingerprint(questions)) != fingerprint(questions):
                problems.append("asked another question set than this one, or in other words")
            lines.append("%-34s %s" % (name, "FAIL" if problems else "every stored score comes out the same"))
            lines += ["    " + p for p in problems + notes]
            code = code or (1 if problems else 0)
    return code, lines


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("results_dir")
    ap.add_argument("--questions", help="question set file (default <results dir>/questions.json)")
    ap.add_argument("--check", action="store_true", help="score every stored answer again")
    ap.add_argument("--sample", type=int, help="keep the N questions `run.py --sample N` takes")
    a = ap.parse_args()
    questions = None
    if a.check or a.sample:
        with open(a.questions or os.path.join(a.results_dir, "questions.json")) as f:
            questions = json.load(f)["questions"]
    results, stopped = load(a.results_dir), unfinished(a.results_dir)
    code, lines = report(results, questions, a.check, a.sample)
    lines += ["%s: %d input and %d output tokens of %s are not in the tables" % (n, sum(x["input_tokens"] for x in r[k]), sum(x["output_tokens"] for x in r[k]), what)
              for n, r in results for k, what in (("unfinished", "attempts that gave no answer"), ("replaced", "answers that were asked for again")) if r.get(k)]
    lines += ["UNFINISHED, not in the tables: " + n for n in stopped] + ([] if results else ["no result file in " + a.results_dir])
    if a.check and (stopped or not results):
        code = 1
    print("\n".join(lines))
    sys.exit(code)


if __name__ == "__main__":
    main()
