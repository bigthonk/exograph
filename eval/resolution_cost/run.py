#!/usr/bin/env python3
"""How much context does it take to find out what holds after 1, 10 and 100 corrections?

    python3 eval/resolution_cost/run.py --binary rattle/rust/target/release/exograph
        [--revision <commit it was built from>] [--samples 5] [--jobs 4] [--out results.json]

For each history of histories.py it answers one question by each route of routes.py, over MCP
stdio with a real binary. judge.py then works the answer out from what the model was given and
compares it with a key made from the files. Only a route that passes is compared by size. No
model, no network, no key. README.md says what is counted. Python standard library only.

Exits 1, and writes no report, when a route gives another state or citation than the key, when
an answer changes after the index is deleted and rebuilt, when the command prints anything else
than what was counted, when the reader is shown a line of a private vault, or when a shortcut
that must hide a dispute does not.
"""
import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import statistics
import subprocess
import sys
import tempfile

import histories
import judge
import project
import report
import routes
from routes import Failed, compact, sha256, size

REPO = routes.HERE.parents[1]
CASES = [(shape, revisions) for shape in histories.SHAPES for revisions in histories.REVISIONS]
READABLE = {"org", "person/dee", "agent/relay"}   # what the reader may read: the shared vault and its own two, which are empty
STRANGER = ["--as", "agent:carol-bot", "--for", "person:carol"]


def sync(binary, root):
    done = subprocess.run([str(binary), "sync", "--root", str(root), "--no-fetch"], capture_output=True, text=True)
    if done.returncode != 0 or not json.loads(done.stdout)["ok"]:
        raise Failed("sync exited %d: %s%s" % (done.returncode, done.stdout, done.stderr))


def files_sha256(files):
    digest = hashlib.sha256()
    for name in sorted(files):
        data = files[name].encode()
        digest.update(("%s\0%d\0" % (name, len(data))).encode() + data)
    return digest.hexdigest()


def on_disk(root, files):
    """The files of the case as they are now. Nothing may have written to them, or beside them."""
    names = {p.relative_to(root).as_posix() for top in ("vaults", "exograph.toml")
             for p in ([root / top] if (root / top).is_file() else (root / top).rglob("*")) if p.is_file()}
    if names != set(files):
        raise Failed("files came or went during the run: %s" % sorted(names ^ set(files)))
    return files_sha256({name: (root / name).read_bytes().decode() for name in names})


def found(route, given):
    if route in routes.RAW:
        return raw_finding(given)
    return judge.from_answer(given[0])


def raw_finding(given):
    return judge.from_raw(given, histories.DAY, histories.QUERY.split())


def by_tool(calls):
    out = {}
    for call in calls:
        row = out.setdefault(call["tool"], {"calls": 0, "argument_bytes": 0, "result_bytes": 0})
        row["calls"] += 1
        row["argument_bytes"] += size(compact(call["arguments"]))
        row["result_bytes"] += size(call["text"])
    return out


def parts(texts):
    """The bytes of raw results by top-level field. `(framing)` is what is left: braces, commas."""
    out = {}
    for tool, text in texts:
        for key, value in json.loads(text).items():
            name = "%s.%s" % (tool, key)
            out[name] = out.get(name, 0) + size(compact({key: value})) - 2
    out["(framing)"] = sum(size(text) for _, text in texts) - sum(out.values())
    return out


def fields(answer):
    """The bytes of each field over all lines that the current-answer JSON lists, as compact JSON.
    `(framing)` is the braces and commas of the lines."""
    out, total = {}, 0
    for name in project.LISTS:
        for line in answer[name]:
            total += size(compact(line))
            for key, value in line.items():
                out[key] = out.get(key, 0) + size(compact({key: value})) - 2
    return {**out, "(framing)": total - sum(out.values())}


def only_readable(calls):
    """No answer may show or name anything of a vault that the reader may not read."""
    for call in calls:
        body = json.loads(call["text"])
        vaults = {loc["vault"] for loc in routes.mcp.note_locs(body)} | set(body.get("vaults", []))
        if not vaults <= READABLE or histories.SECRET in call["text"]:
            raise Failed("%s %s: the reader was shown something of a private vault: %s" % (
                call["tool"], compact(call["arguments"]), sorted(vaults - READABLE) or histories.SECRET))


def measure(binary, root, route):
    """One route in a session of its own: what the model sees, and what the server did for it."""
    with routes.Session(binary, root) as session:
        definitions = session.definitions()
        sent, given = routes.take(session, route)
    only_readable(session.calls)
    model = {"definitions": size(definitions), "calls": sum(map(size, sent)), "results": sum(map(size, given))}
    row = {"route": route,
           "model": {"tool_calls": len(sent), "bytes": {**model, "final_context": sum(model.values())},
                     "results_sha256": sha256(given)},
           "backend": {"calls": len(session.calls), "bytes": sum(size(c["text"]) for c in session.calls),
                       "by_tool": by_tool(session.calls),
                       # every request and answer, in order
                       "transcript_sha256": sha256([[c["tool"], c["arguments"], c["text"]] for c in session.calls])}}
    if route in routes.RAW:
        row["result_parts"] = parts([(c["tool"], c["text"]) for c in session.calls])
    return row, given


def as_printed(binary, root, command):
    """What the command that the model is charged for prints, run as it stands from the repository."""
    done = subprocess.run(["sh", "-c", command], cwd=REPO, capture_output=True, timeout=120,
                          env={**os.environ, "EXOGRAPH": str(binary), "ROOT": str(root)})
    if done.returncode != 0:
        raise Failed("%s: %s" % (command, done.stderr.decode()[-500:]))
    return done.stdout.decode()


def steps(key, full):
    """The current-answer JSON after each step of the projection, each checked against the key."""
    out, before = [], size(full)
    for name, answer in project.staged(json.loads(full)):
        text = project.dumps(answer) + "\n"
        out.append({"removes": name, "bytes": before - size(text), "leaves": size(text),
                    "wrong": judge.differences(key, judge.from_answer(text))})
        before = size(text)
    return out


def shortcuts(binary, root, key, shape):
    out = []
    for name, (shortcut, raw) in routes.SHORTCUTS.items():
        with routes.Session(binary, root) as session:
            given = shortcut(session)
        got = raw_finding(given) if raw else judge.from_answer(given[0], claims_only=True)
        wrong = judge.differences(key, got)
        # On a settled history it must look right, or it would not tempt anyone; in a dispute it
        # must give the one answer that the checks are there to refuse.
        if shape == "settled" and wrong or shape == "disputed" and not (wrong and got["state"] == "current"):
            raise Failed("the shortcut %r no longer shows what it is for: %s" % (name, wrong or got["state"]))
        out.append({"shortcut": name, "result_bytes": sum(map(size, given)), "state": got["state"], "wrong": wrong})
    return out


def verify(binary, shape, revisions):
    """One case, checked and counted, on a root of its own."""
    history, key = histories.build(shape, revisions)
    with tempfile.TemporaryDirectory(prefix="resolution-cost-") as directory:
        root = Path(directory).resolve()
        history.write(root)
        sync(binary, root)
        with routes.Session(binary, root, caller=STRANGER) as other:   # else its absence would show nothing
            if not other.ask("search", query=histories.SECRET, scope=["notes"])["hits"]:
                raise Failed("the private line is not in the index at all")
        rows, texts = [], {}
        for route in routes.ROUTES:
            row, given = measure(binary, root, route)
            row["wrong"] = judge.differences(key, found(route, given))
            rows.append(row)
            texts[route] = given
        for route, (command, _) in routes.LOCAL.items():
            if as_printed(binary, root, command) != texts[route][0]:
                raise Failed("%s: the command prints another answer than the one counted" % route)
        full = texts["current-answer JSON"][0]
        case = {"shape": shape, "revisions": revisions, "state": key["state"],
                "files_sha256": files_sha256(history.files), "routes": rows, "projection": steps(key, full),
                "answer_fields": fields(json.loads(full)), "shortcuts": shortcuts(binary, root, key, shape)}
        shutil.rmtree(root / "index")
        sync(binary, root)
        for route in routes.ROUTES:
            if measure(binary, root, route) != ({k: v for k, v in rows[routes.ROUTES.index(route)].items()
                                                 if k != "wrong"}, texts[route]):
                raise Failed("%s: another answer after the index was rebuilt" % route)
        if on_disk(root, history.files) != case["files_sha256"]:
            raise Failed("the run changed the notes")
    for what in rows + case["projection"]:
        if what["wrong"]:
            raise Failed("%s, %d: %s: %s" % (shape, revisions, what.get("route") or "without " + what["removes"],
                                             "; ".join(what["wrong"])))
    return case


def time_all(binary, work, samples, cases):
    """Every route of every case, one after another and never two at once, in turn. A run counts
    only if it gave the model just what the checked run gave it."""
    checked = {(c["shape"], c["revisions"], r["route"]): r["model"]["results_sha256"] for c in cases for r in c["routes"]}
    roots = {}
    for shape, revisions in CASES:
        root = roots[shape, revisions] = work / ("%s-%d" % (shape, revisions))
        histories.build(shape, revisions)[0].write(root)
        sync(binary, root)
    taken = {}
    for _ in range(samples):
        for case, root in roots.items():
            for route in routes.ROUTES:
                *times, given = routes.timed(binary, root, route)
                if sha256(given) != checked[(*case, route)]:
                    raise Failed("%s, %d, %s: a timed run gave another answer than the checked one" % (*case, route))
                taken.setdefault((*case, route), []).append(times)
    return {"samples": samples, "unit": "milliseconds", "rows": [
        {"shape": shape, "revisions": revisions, "route": route,
         "total": spread([t for t, _ in times]), "in_tool_calls": spread([t for _, t in times])}
        for (shape, revisions, route), times in taken.items()]}


def spread(seconds):
    return {"median": round(1000 * statistics.median(seconds), 1),
            "min": round(1000 * min(seconds), 1), "max": round(1000 * max(seconds), 1)}


def run(binary, work, samples, jobs, revision):
    with concurrent.futures.ProcessPoolExecutor(max_workers=jobs) as pool:
        # the longest first, so that none is left over at the end
        order = sorted(CASES, key=lambda case: -case[1])
        done = dict(zip(order, pool.map(verify, [binary] * len(order), *zip(*order))))
    version = subprocess.run([str(binary), "--version"], capture_output=True, text=True, check=True).stdout.strip()
    cases = [done[case] for case in CASES]
    return {
        "binary": {"name": binary.name, "version": version, "revision_as_given": revision,
                   "sha256": hashlib.sha256(binary.read_bytes()).hexdigest()},
        "question": histories.QUESTION, "query": histories.QUERY, "day": histories.DAY,
        "reader": " ".join(histories.READER),
        "commands": {name: command for name, (command, _) in routes.LOCAL.items()},
        "cases": cases,
        "timing": {"python": platform.python_version(), "system": platform.system(), "cpus": os.cpu_count(),
                   **time_all(binary, work, samples, cases)},
        "measured_tokens": None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--binary", type=Path, required=True, help="the Cargo build to measure")
    parser.add_argument("--revision", help="the commit it was built from, copied into the report and not checked")
    parser.add_argument("--samples", type=int, default=5, help="timed runs of each route; default %(default)s")
    parser.add_argument("--jobs", type=int, default=4, help="cases checked at once; timing is always one at a time")
    parser.add_argument("--out", type=Path, help="write the report here as JSON")
    args = parser.parse_args()
    if args.samples < 1 or args.jobs < 1:
        parser.error("--samples and --jobs are at least 1")
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.unlink(missing_ok=True)   # a run that fails must not leave an older report
    for name in list(os.environ):
        if name.startswith(("GIT_", "EXOGRAPH_")):
            del os.environ[name]
    with tempfile.TemporaryDirectory(prefix="resolution-cost-") as tmp:
        os.environ.update(HOME=tmp, XDG_CONFIG_HOME=tmp, GIT_CONFIG_NOSYSTEM="1")
        try:
            result = run(args.binary.resolve(), Path(tmp).resolve(), args.samples, args.jobs, args.revision)
        except (Failed, OSError, RuntimeError, subprocess.SubprocessError) as error:
            sys.exit("FAIL\n%s" % error)
    if args.out:
        args.out.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(report.render(result))
    print("PASS: every route gave the state and citations of the key, before and after the index was rebuilt")


if __name__ == "__main__":
    main()
