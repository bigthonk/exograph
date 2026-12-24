#!/usr/bin/env python3
"""Runs a question set against one or more systems and scores the answers.

    python3 eval/compare/run.py <run dir> <system>[,<system>...] [question ids...]
        [--questions FILE] [--classes CLASS,...] [--sample N] [--sample-seed S] [--max-usd USD]

<run dir> holds questions.json (or give --questions), workspace/ and exo-root-v2/ (see
seed.py and seed2.py), and may hold settings.json with extra settings for other systems.
--classes keeps only those classes; --sample N then takes N questions, stratified by
class (round-robin over the classes, the classes and the questions in each in a fixed
pseudo-random order set by --sample-seed), so the
same N always gives the same questions. Results go to <run dir>/results/<system>.json;
a run over a subset replaces only the rows it ran. Until a system's run ends, its rows are
in <system>.json.partial, written after every question, so a run that dies keeps what it
has paid for and an earlier result is not touched. A table per class is printed. Scoring is exact match or set overlap (score.py); no model judges an answer.

Every run spends real money on the API. --max-usd stops the run before the next question
once the scoring agent's tokens, over all the systems named, have cost that much at the
list prices of prices.json (the upper figure of measures.py). The question that crosses
the limit is finished, so leave room for one. A stopped run becomes the result file only
where there was none; ask for the remaining ids to go on. A model without a price cannot be limited,
and the run is refused.

Besides the rows, a result file holds what the run was: the model and effort, the system
prompt, the tools as the first question's agent was given them, and what the adapter says
of itself (`about()`: versions, set-up time and cost). An adapter with `answer(who,
question)` is an assistant that brings its own loop; it is asked directly and agent.py's
loop is not used, which its file records as `"loop": "its own"`.
"""
import argparse, collections, hashlib, json, os, sys, time
import agent, measures, score
from systems import SYSTEMS


REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def recorded_path(path, run_dir, repo=REPO):
    """How a result file names `path`: relative to the repository or to the run
    directory, else by its file name alone. Result files get committed, and an absolute
    path would publish the home directory of whoever ran the set."""
    path = os.path.abspath(path)
    for base, label in ((repo, ""), (run_dir, "<run dir>/")):
        base = os.path.abspath(base)
        if os.path.commonpath([path, base]) == base:
            return label + os.path.relpath(path, base).replace(os.sep, "/")
    return os.path.basename(path)


def stratified(questions, n, seed):
    by = collections.OrderedDict()
    for q in sorted(questions, key=lambda q: hashlib.sha1(("%s:%s" % (seed, q["id"])).encode()).hexdigest()):
        by.setdefault(q["class"], []).append(q)
    classes = sorted(by, key=lambda c: hashlib.sha1(("%s:%s" % (seed, c)).encode()).hexdigest())
    out, i = [], 0
    while len(out) < n and any(by[c] for c in classes):
        c = classes[i % len(classes)]
        if by[c]:
            out.append(by[c].pop(0))
        i += 1
    order = [q["id"] for q in questions]
    return sorted(out, key=lambda q: order.index(q["id"]))


def table(rows):
    """Per class and in total: exact, overlap, tool calls, tokens, and input tokens per
    exact answer."""
    groups = collections.OrderedDict()
    for x in sorted(rows, key=lambda x: x["class"]):
        groups.setdefault(x["class"], []).append(x)
    groups["TOTAL"] = rows
    lines = ["%-20s %8s %8s %6s %11s %9s %14s" % ("class", "exact", "overlap", "calls", "input tok", "output", "input/correct")]
    for c, xs in groups.items():
        ex = sum(x["exact"] for x in xs)
        inp = sum(x["input_tokens"] for x in xs)
        lines.append("%-20s %4d/%-3d %8.2f %6d %11d %9d %14s" % (
            c, ex, len(xs), sum(x["overlap"] for x in xs) / len(xs), sum(x["tool_calls"] for x in xs), inp,
            sum(x["output_tokens"] for x in xs), ("%d" % (inp / ex)) if ex else "-"))
    return "\n".join(lines)


def failed(e):
    """The row of a question the harness could not finish: kept, and scored as a miss."""
    return {"text": "", "stop": "harness_error: %s" % e, "turns": 0, "tool_calls": 0, "input_tokens": 0, "cached_tokens": 0,
            "cache_write_tokens": 0, "output_tokens": 0, "calls": [], "seconds": 0}


def write(path, result):
    with open(path + ".tmp", "w") as f:
        json.dump(result, f, indent=1)
    os.replace(path + ".tmp", path)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("run_dir")
    ap.add_argument("systems")
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--questions", help="question set file (default <run dir>/questions.json)")
    ap.add_argument("--classes", help="comma-separated classes to keep")
    ap.add_argument("--sample", type=int, help="take N questions, stratified by class")
    ap.add_argument("--sample-seed", default="0")
    ap.add_argument("--max-usd", type=float, help="stop before the next question once the run has cost this much")
    a = ap.parse_args()
    price = measures.read("prices.json")["models"].get(agent.MODEL)
    if a.max_usd is not None and not price:
        sys.exit("no price for %s in prices.json: --max-usd cannot hold" % agent.MODEL)

    run_dir = os.path.abspath(a.run_dir)
    names = a.systems.split(",")
    unknown = [n for n in names if n not in SYSTEMS]
    if unknown:
        # Before any question is asked: a run spends money on the systems named first.
        sys.exit("no such system: %s (known: %s)" % (", ".join(unknown), ", ".join(sorted(SYSTEMS))))
    here = os.path.dirname(os.path.abspath(__file__))
    cfg = {"workspace": os.path.join(run_dir, "workspace"),
           "exograph": os.path.join(here, "..", "..", "target", "release", "exograph"), "run_dir": run_dir}
    extra = os.path.join(run_dir, "settings.json")
    if os.path.exists(extra):
        cfg.update(json.load(open(extra)))
    qfile = os.path.abspath(a.questions) if a.questions else os.path.join(run_dir, "questions.json")
    every = json.load(open(qfile))["questions"]
    questions = [q for q in every if not a.ids or q["id"] in a.ids]
    if a.classes:
        keep = set(a.classes.split(","))
        questions = [q for q in questions if q["class"] in keep]
    if a.sample:
        questions = stratified(questions, a.sample, a.sample_seed)
    subset = len(questions) < len(every)
    print("%d questions from %s" % (len(questions), qfile), flush=True)
    os.makedirs(os.path.join(run_dir, "results"), exist_ok=True)

    spent = 0.0
    for name in names:
        path = os.path.join(run_dir, "results", name + ".json")
        order = [q["id"] for q in every]
        kept = []
        if subset and os.path.exists(path):  # a partial rerun replaces only the rows it ran
            with open(path) as f:
                kept = [x for x in json.load(f)["rows"] if x["id"] in order]
        rows, stopped = [], False
        result = {"system": name, "model": agent.MODEL, "effort": agent.EFFORT, "questions": recorded_path(qfile, run_dir)}
        for q in questions:
            if a.max_usd is not None and spent >= a.max_usd:
                print("%s: stopped before %s, %.2f USD spent of %.2f" % (name, q["id"], spent, a.max_usd), flush=True)
                stopped = True
                break
            system = SYSTEMS[name](q["as"], dict(cfg, acting_for=q.get("for"), acts=q.get("acts")))
            who = q["as"] + (" (an AI agent acting for the user \"%s\")" % q["for"] if q.get("for") else "")
            native = hasattr(system, "answer")
            try:
                if "tools" not in result:  # once, from the first adapter that answers
                    result.update(loop="its own" if native else "agent.py", about=system.about() if hasattr(system, "about") else {},
                                  prompt=system.PROMPT if native else agent.SYSTEM, tools=[] if native else system.tools())
                r = system.answer(who, q["q"]) if native else agent.run(system, who, q["q"])
            except Exception as e:
                r = failed(e)
            finally:
                system.close()
            given = score.parse(r["text"])
            exact, overlap = score.score(q, given)
            rows.append(dict(r, id=q["id"], **{"class": q["class"], "as": q["as"], "for": q.get("for"), "want": q["answer"],
                                               "given": given, "exact": exact, "overlap": round(overlap, 3)}))
            spent += measures.usd(rows[-1], price)[1] if price else 0
            print("%-9s %-4s %-18s exact=%d overlap=%.2f calls=%-2d in=%-7d out=%-5d %5.1fs  %s" % (
                name, q["id"], q["class"], exact, overlap, r["tool_calls"], r["input_tokens"], r["output_tokens"], r["seconds"],
                json.dumps(given)[:90]), flush=True)
            done = set(x["id"] for x in rows)
            merged = sorted([x for x in kept if x["id"] not in done] + rows, key=lambda x: order.index(x["id"]))
            write(path + ".partial", dict(result, when=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), rows=merged))
        if not rows:
            continue
        if stopped and not subset and os.path.exists(path):
            print("%s: %s was there before and is kept; this run is in %s.partial" % (name, path, path), flush=True)
        else:
            os.replace(path + ".partial", path)
        print("\n%s, this run:\n%s" % (name, table(rows)), flush=True)
        rows = merged
        n = len(rows)
        print("%s: exact %d/%d, mean overlap %.2f, tool calls %d, input tokens %d (cached %d), output tokens %d, seconds %.0f\n" % (
            name, sum(x["exact"] for x in rows), n, sum(x["overlap"] for x in rows) / n, sum(x["tool_calls"] for x in rows),
            sum(x["input_tokens"] for x in rows), sum(x["cached_tokens"] for x in rows), sum(x["output_tokens"] for x in rows),
            sum(x["seconds"] for x in rows)), flush=True)
        if subset:
            print("%s, every row in %s:\n%s\n" % (name, path, table(rows)), flush=True)


if __name__ == "__main__":
    main()
