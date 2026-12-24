#!/usr/bin/env python3
"""Runs a question set against one or more systems and scores the answers.

    python3 eval/compare/run.py <run dir> <system>[,<system>...] [question ids...]
        [--questions FILE] [--classes CLASS,...] [--sample N] [--sample-seed S] [--max-usd USD]
    python3 eval/compare/run.py <run dir> <system>[,<system>...] --resume [--max-usd USD]

<run dir> holds questions.json (or give --questions), workspace/ and exo-root-v2/ (see
seed.py and seed2.py), and may hold settings.json with extra settings for other systems.
--classes keeps only those classes; --sample N then takes N questions, stratified by
class (round-robin over the classes, the classes and the questions in each in a fixed
pseudo-random order set by --sample-seed), so the
same N always gives the same questions. Results go to <run dir>/results/<system>.json;
a run over a subset replaces only the rows it ran. A table per class is printed. Scoring
is exact match or set overlap (score.py); no model judges an answer.

Every run spends real money on the API. --max-usd limits what the scoring agent may cost
over all the systems of this command, at the list prices of prices.json. Before every
request the runner sets aside an upper estimate of its cost (a token for each character
sent that has not been counted yet, and the longest reply allowed) and stops when that is
not left; a request that got no usable reply counts in full, since it may have been
billed. So a run ends up to about a dollar below its limit. Should a request cost more
than was set aside for it, the run stops there. A model without a price cannot be limited,
and the run is refused. What a tool spends on a model of its own is not counted, and a
process that is killed, not interrupted, leaves no record of the question it was in.

Until every question of a system is answered its rows are in <system>.json.partial, written
after each one, and <system>.json is as it was. The same systems with --resume go on with
what a stopped or broken run left to do, under a limit of its own if one is given, and a
new run of that system is refused until then (or until the partial file is deleted), so no
answer that was paid for is dropped, and Ctrl-C waits until one is saved. A run that broke
while it started is found by the same systems with --resume (`<systems>.starting.json.partial`).
Two commands cannot run one system in one directory at once. The question a run stopped in
is asked again; what it had used is kept in `unfinished`. A run that stopped, for its limit,
its key or the API, or for Ctrl-C, exits with 1. Rows are only put together, by --resume or by a run over a subset, when the model, effort, limits,
prompt, tools, versions, questions, the code of this folder and the inputs run.py can see
(org.json, settings.json, all of the workspace, and what an adapter names) are the same;
otherwise the run is refused before it asks anything.
A system that does not start costs nothing: its questions are recorded as `harness_error`,
unless its file holds answers, which are then left as they are. No `harness_error` takes the
place of a saved answer: the answer stays, what the attempt used goes to `unfinished`, and
the run exits with 1. When the answer is of another configuration, so that it cannot stand
beside the new rows, <system>.json stays as it was and the question is left for --resume.

Every attempt at a question gets an id of its own (`attempt`), and a file holds each attempt
of its configuration that used anything once: as a row, in `unfinished` when it gave no
answer, or in `replaced` when it did and the question was asked anew. measures.py counts the
first two as the cost of the answers. Only a finished run of another configuration starts anew.

Besides the rows, a result file holds what the run was: the model and effort, the system
prompt, the tools as the first question's agent was given them, and what the adapter says
of itself (`about()`: versions, set-up time and cost). An adapter with `answer(who,
question, budget)` is an assistant that brings its own loop; it is asked directly and agent.py's
loop is not used, which its file records as `"loop": "its own"`.
"""
import argparse, collections, contextlib, hashlib, json, math, os, signal, sys, time, uuid
import agent, gitenv, measures, report, score
from systems import SYSTEMS

try:
    import fcntl
except ImportError:  # not on Windows; there nothing keeps two commands apart
    fcntl = None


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
    return {"text": "", "stop": agent.failure(e), "turns": 0, "tool_calls": 0, "input_tokens": 0, "cached_tokens": 0,
            "cache_write_tokens": 0, "output_tokens": 0, "calls": [], "seconds": 0}


def paid(attempt):
    """Whether it used anything, or may have."""
    return any((attempt.get(k) or 0) > 0 for k in ("input_tokens", "cached_tokens", "cache_write_tokens", "output_tokens", "lost_requests", "lost_usd"))


def errored(attempt):
    return (attempt.get("stop") or "").startswith("harness_error")


def answered(result):
    """The rows of a result file that a failure of the harness may not replace, by question:
    the answers, and failures that cost something."""
    return {x["id"]: x for x in result["rows"] if not errored(x) or paid(x)}


def write(path, result):
    with open(path + ".tmp", "w") as f:
        json.dump(result, f, indent=1)
    os.replace(path + ".tmp", path)


STARTING = ".starting.json.partial"
SAME = ("model", "effort", "limits", "code", "asked", "loop", "prompt", "tools", "versions", "inputs")


def code():
    """A digest of the harness: its loop, scoring, adapters and what they import."""
    here, total = os.path.dirname(os.path.abspath(__file__)), hashlib.sha256()
    for name in sorted(n for n in os.listdir(here) if n.endswith(".py") and not n.endswith("_test.py") and not n.startswith("test_")):
        with open(os.path.join(here, name), "rb") as f:
            total.update(name.encode() + b"\0" + hashlib.sha256(f.read()).digest())
    return "sha256:" + total.hexdigest()


def inputs(run_dir, workspace):
    """Digests of what the systems are run on, as far as run.py can see it."""
    found = {}
    for name in ("org.json", "settings.json"):
        if os.path.exists(os.path.join(run_dir, name)):
            found[name] = "sha256:" + gitenv.tree(os.path.join(run_dir, name))
    for name in sorted(os.listdir(workspace)) if os.path.isdir(workspace) else []:
        inside = ["repos/" + r for r in sorted(os.listdir(os.path.join(workspace, name)))] if name == "repos" else [name]
        found.update({n: "sha256:" + gitenv.tree(os.path.join(workspace, n)) for n in inside})
    return found


def start(results, partials):
    """Writes the first partial file of every system, all of them or none: they are in one
    file until the last is written, and `started` finishes what broke in between."""
    journal = os.path.join(results, "+".join(partials) + STARTING)
    write(journal, partials)
    for name, content in partials.items():
        write(os.path.join(results, name + ".json.partial"), content)
    os.remove(journal)


def started(results, names):
    """Finishes a start that broke, before anything was asked, for the systems in it."""
    for n in sorted(os.listdir(results)):
        systems = n[:-len(STARTING)].split("+") if n.endswith(STARTING) else []
        if set(systems) & set(names):
            if not set(systems) <= set(names):
                sys.exit("a run of %s broke while it started; name all of them with --resume" % ",".join(systems))
            with open(os.path.join(results, n)) as f:
                start(results, json.load(f))


def describe(name, system, questions, seen, repos=agent.REPOS):
    """What produced the rows of one file, besides the rows. `system` is None for one that
    does not start: such a file is like no other but one of the same kind."""
    native = hasattr(system or SYSTEMS[name], "answer")
    about = system.about() if hasattr(system, "about") else {}
    return {"system": name, "model": agent.MODEL, "effort": agent.EFFORT, "limits": agent.limits(), "code": code(), "asked": report.fingerprint(questions),
            "loop": "its own" if native else "agent.py", "prompt": getattr(system, "PROMPT", None) if native else agent.SYSTEM.replace("{repos}", repos),
            "tools": None if system is None else [] if native else system.tools(), "versions": about.get("versions", {}), "inputs": dict(seen, **about.get("inputs", {})), "setup": about.get("setup", {})}


@contextlib.contextmanager
def alone(run_dir, names):
    """Holds one lock per system for as long as the command runs. The system lets go of a
    lock when its process ends, however it ends."""
    held = []
    try:
        for name in names if fcntl else []:
            held.append(open(os.path.join(run_dir, ".%s.lock" % name), "w"))
            try:
                fcntl.flock(held[-1], fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                sys.exit("%s: another command is running it in this directory" % name)
        yield
    finally:
        for f in held:
            f.close()


def positive(text):
    if int(text) < 1:
        raise argparse.ArgumentTypeError("at least 1")
    return int(text)


def usd_limit(text):
    value = float(text)
    if not (math.isfinite(value) and value > 0):
        raise argparse.ArgumentTypeError("a limit is an amount above 0")
    return value


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("run_dir")
    ap.add_argument("systems")
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--questions", help="question set file (default <run dir>/questions.json)")
    ap.add_argument("--classes", help="comma-separated classes to keep")
    ap.add_argument("--sample", type=positive, help="take N questions, stratified by class")
    ap.add_argument("--sample-seed", default="0")
    ap.add_argument("--max-usd", type=usd_limit, help="stop before the next question once the run has cost this much")
    ap.add_argument("--resume", action="store_true", help="go on with the questions a stopped run left")
    a = ap.parse_args()
    if a.resume and (a.ids or a.classes or a.sample):
        ap.error("--resume asks the questions the stopped run left, and no others")
    price = measures.read("prices.json")["models"].get(agent.MODEL)
    if a.max_usd is not None and not price:
        sys.exit("no price for %s in prices.json: --max-usd cannot hold" % agent.MODEL)

    run_dir = os.path.abspath(a.run_dir)
    names = a.systems.split(",")
    unknown = [n for n in names if n not in SYSTEMS]
    if len(set(names)) < len(names):
        sys.exit("a system is named twice")
    if unknown:
        # Before any question is asked: a run spends money on the systems named first.
        sys.exit("no such system: %s (known: %s)" % (", ".join(unknown), ", ".join(sorted(SYSTEMS))))
    with alone(run_dir, names):
        mine = signal.getsignal(signal.SIGINT) is signal.default_int_handler  # and not when the caller has it ignored
        if mine:
            signal.signal(signal.SIGINT, agent.interrupts)
        try:
            return go(a, run_dir, names, price)
        finally:
            agent.interrupts.held = agent.interrupts.pending = False
            if mine:
                signal.signal(signal.SIGINT, signal.default_int_handler)


def go(a, run_dir, names, price):
    here = os.path.dirname(os.path.abspath(__file__))
    cfg = {"workspace": os.path.join(run_dir, "workspace"),
           "exograph": os.path.join(here, "..", "..", "target", "release", "exograph"), "run_dir": run_dir}
    extra = os.path.join(run_dir, "settings.json")
    if os.path.exists(extra):
        cfg.update(json.load(open(extra)))
    qfile = os.path.abspath(a.questions) if a.questions else os.path.join(run_dir, "questions.json")
    with open(qfile) as source:
        dataset = json.load(source)
    every = dataset["questions"]
    repos = ", ".join(dataset.get("heads", {})) or agent.REPOS
    if len(set(q["id"] for q in every)) < len(every):
        sys.exit("%s has two questions with one id" % qfile)
    questions = [q for q in every if not a.ids or q["id"] in a.ids]
    if a.classes:
        keep = set(a.classes.split(","))
        questions = [q for q in questions if q["class"] in keep]
    if a.sample:
        questions = stratified(questions, a.sample, a.sample_seed)
    if not questions:
        sys.exit("no question of %s is asked for" % qfile)
    subset = len(questions) < len(every)
    os.makedirs(os.path.join(run_dir, "results"), exist_ok=True)
    started(os.path.join(run_dir, "results"), names)
    paths = {n: os.path.join(run_dir, "results", n + ".json") for n in names}
    for n in names:  # all of them before any question is asked
        if not a.resume and os.path.exists(paths[n] + ".partial"):
            sys.exit("%s: a run stopped with its answers in %s.partial; go on with --resume, or delete that file" % (n, paths[n]))
    if a.resume:
        left = [n for n in names if os.path.exists(paths[n] + ".partial")]
        for n in names:
            if n not in left:
                print("%s: nothing left to ask" % n, flush=True)
        names = left
    else:
        print("%d questions from %s" % (len(questions), qfile), flush=True)

    if any(not hasattr(SYSTEMS[n], "answer") for n in names):
        agent._key()  # a missing key is found before the first question, not in each of them
    seen, jobs, broken, kept = inputs(cfg["run_dir"], cfg["workspace"]), [], {}, {}
    for name in names:
        path, partial = paths[name], paths[name] + ".partial"
        old = first = None
        # Described as the first asker of the set is given it, whichever questions this run asks.
        try:
            first = SYSTEMS[name](every[0]["as"], dict(cfg, acting_for=every[0].get("for"), acts=every[0].get("acts")))
            about = describe(name, first, every, seen, repos)
        except Exception as e:  # its questions are recorded as failures of the harness, and no model is asked
            broken[name], about = e, describe(name, None, every, seen, repos)
            print("%s does not start: %s" % (name, agent.failure(e)), flush=True)
        finally:
            if first is not None:
                first.close()
        about["questions"] = recorded_path(qfile, run_dir)
        # A run over a subset replaces only the rows it ran. A system that does not start replaces no answers.
        if a.resume or ((subset or name in broken) and os.path.exists(path)):
            with open(partial if a.resume else path) as f:
                old = json.load(f)
        if old:
            other = [k for k in SAME if old.get(k) != about[k]]
            if other:
                sys.exit("%s: the rows of %s come from another configuration (%s); run the whole set, or use another run directory" % (
                    name, partial if a.resume else path, ", ".join(other)))
            about.update({k: old[k] for k in ("setup", "when") if k in old})
        # The answers that are there: `same` may stand beside the rows of this run, `others` may not.
        same, others, files = answered(old) if old else {}, set(), [old] if old else []
        if os.path.exists(path):
            with open(path) as f:
                saved = json.load(f)
            if all(saved.get(k) == about[k] for k in SAME):
                same = dict(answered(saved), **same)
                files.append(saved)
            else:
                others = set(answered(saved)) - set(same)
        # Both files may hold an attempt; by its id it is one.
        history = {k: {x["attempt"]: x for f in files for x in f.get(k, [])} for k in ("unfinished", "replaced")}
        about.update({k: list(v.values()) for k, v in history.items() if v})
        kept[name] = same, others, history, [x for f in files for x in f["rows"]]
        jobs.append((name, about, old["rows"] if old else [], [q for q in every if q["id"] in old["left"]] if a.resume else questions))
    if jobs:  # so that --resume knows what was asked for, also of a system not reached
        start(os.path.join(run_dir, "results"), {name: dict(about, left=[q["id"] for q in todo], rows=before) for name, about, before, todo in jobs})

    budget, halted, spoiled = agent.Budget(price, a.max_usd), False, False
    for name, about, before, todo in jobs:
        path, partial = paths[name], paths[name] + ".partial"
        rows, stored, merged, again = [], {}, before, []
        same, others, history, earlier = kept[name]

        def keep(kind, x):
            history[kind][x["attempt"]] = x
            about[kind] = list(history[kind].values())
        for at, q in enumerate(todo):
            system, attempt = None, uuid.uuid4().hex
            who = q["as"] + (" (an AI agent acting for the user \"%s\")" % q["for"] if q.get("for") else "")
            try:
                try:
                    if name in broken:
                        raise broken[name]
                    system = SYSTEMS[name](q["as"], dict(cfg, acting_for=q.get("for"), acts=q.get("acts")))
                    r = system.answer(who, q["q"], budget) if hasattr(system, "answer") else agent.run(system, who, q["q"], budget, repos=repos)
                    agent.interrupts.hold()  # agent.run has it held already
                except (agent.Stop, KeyboardInterrupt) as e:
                    agent.interrupts.hold()
                    halted = True
                    if getattr(e, "out", None) and (e.out["turns"] or e.out["lost_requests"]):
                        keep("unfinished", dict(e.out, id=q["id"], attempt=attempt))
                    write(partial, dict(about, left=again + [x["id"] for x in todo[at:]], rows=merged))
                    print("%s: stopped at %s: %s; go on with --resume" % (name, q["id"], str(e) or "interrupted"), flush=True)
                    break
                except Exception as e:
                    agent.interrupts.hold()
                    r = failed(e)
                given = score.parse(r["text"])
                exact, overlap = score.score(q, given)
                rows.append(dict(r, id=q["id"], attempt=attempt, **{"class": q["class"], "as": q["as"], "for": q.get("for"), "want": q["answer"],
                                                   "given": given, "exact": exact, "overlap": round(overlap, 3)}))
                stored[q["id"]] = rows[-1]
                stays = errored(r) and (q["id"] in same or q["id"] in others)
                if stays:
                    spoiled = True
                    keep("unfinished", rows[-1])
                    if q["id"] in same:
                        stored[q["id"]] = same[q["id"]]
                    else:
                        del stored[q["id"]]
                        again.append(q["id"])
                for x in earlier:
                    if x["id"] == q["id"] and paid(x) and x["attempt"] != stored.get(q["id"], {}).get("attempt"):
                        keep("unfinished" if errored(x) else "replaced", x)
                order = [q["id"] for q in every]
                merged = sorted([x for x in before if x["id"] not in stored] + list(stored.values()), key=lambda x: order.index(x["id"]))
                about["when"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                write(partial, dict(about, left=again + [x["id"] for x in todo[at + 1:]], rows=merged))
            finally:  # after the answer is saved
                if system is not None:
                    system.close()
            print("%-9s %-4s %-18s exact=%d overlap=%.2f calls=%-2d in=%-7d out=%-5d %5.1fs  %s" % (
                name, q["id"], q["class"], exact, overlap, r["tool_calls"], r["input_tokens"], r["output_tokens"], r["seconds"],
                json.dumps(given)[:90]), flush=True)
            if stays:
                print("%s: %s failed (%s); its saved answer stays" % (name, q["id"], r["stop"]), flush=True)
            try:
                agent.interrupts.release()
            except KeyboardInterrupt:
                halted = True
                print("%s: stopped after %s: interrupted; go on with --resume" % (name, q["id"]), flush=True)
                break
        if rows:
            print("\n%s, this run:\n%s" % (name, table(rows)), flush=True)
        if halted:
            break
        if again:
            print("%s: %s is as it was, since its answer to %s is of another configuration and there is no new one; go on with --resume" % (
                name, path, ", ".join(again)), flush=True)
            continue
        write(path, dict(about, rows=merged))
        os.remove(partial)
        rows = merged
        n = len(rows)
        print("%s: exact %d/%d, mean overlap %.2f, tool calls %d, input tokens %d (cached %d), output tokens %d, seconds %.0f\n" % (
            name, sum(x["exact"] for x in rows), n, sum(x["overlap"] for x in rows) / n, sum(x["tool_calls"] for x in rows),
            sum(x["input_tokens"] for x in rows), sum(x["cached_tokens"] for x in rows), sum(x["output_tokens"] for x in rows),
            sum(x["seconds"] for x in rows)), flush=True)
        if subset or a.resume:
            print("%s, every row in %s:\n%s\n" % (name, path, table(rows)), flush=True)
    return 1 if halted or spoiled else 0


if __name__ == "__main__":
    sys.exit(main())
