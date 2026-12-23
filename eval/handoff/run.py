#!/usr/bin/env python3
"""Scores a cold handoff: can an agent that shares no chat with the last one carry on?

    python3 eval/handoff/run.py [--binary target/release/exograph] [--seed N]
                                [--case FILE]... [--out report.json] [--keep DIR]

Python standard library only. No model, no network, no key. Two cases are run: the
committed one (`case.json`) and one drawn from a seed nobody has seen (`unseen.py`); the
seed is printed, and `--seed` draws the same case again. `--case` adds a case file.

For each case, in a root of its own:

1. each writer session is one `exograph serve` over stdio, closed before the next starts;
2. `reader.py`, another process, gets its identity and the questions as text, and answers
   them over a stdio session as another agent, with no rebuild of the index before it;
3. each answer must be exactly the citation `expected.py` works out from the files;
4. the index is deleted and rebuilt, and a new reader must get the same responses, of the
   same lengths;
5. the control: the same memory as it was before the last correction. Scored the same way,
   the question about the current decision must fail and no other, and the answer to it
   must be the decision the correction replaced.

Exits 1 when any of that does not hold. Calls and response bytes are measured, not judged.
"""

import argparse
import datetime
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import expected  # noqa: E402
import mcp  # noqa: E402
import reader  # noqa: E402
import unseen  # noqa: E402

REPO_ROOT = os.path.dirname(os.path.dirname(HERE))


# ---- the writers ----

def config(case):
    lines = ["schema = 2", "organisation = %s" % json.dumps(case["organisation"])]
    for name, person in case["people"].items():
        lines += ["", "[people.%s]" % name, "teams = %s" % json.dumps(person["teams"])]
    for name, agent in case["agents"].items():
        lines += ["", "[agents.%s]" % name, "kind = %s" % json.dumps(agent["kind"]),
                  "owner = %s" % json.dumps(agent["owner"])]
    return "\n".join(lines) + "\n"


def sync(binary, root):
    done = subprocess.run([binary, "sync", "--root", root, "--no-fetch"],
                          capture_output=True, text=True, timeout=reader.LIMIT)
    if done.returncode != 0:
        raise RuntimeError("exograph sync failed: %s%s" % (done.stdout, done.stderr))


def start(binary, root, case):
    """The root with its config and the meetings and chats the lines will cite."""
    os.makedirs(root)
    with open(os.path.join(root, "exograph.toml"), "w") as f:
        f.write(config(case))
    for s in case["sources"]:
        path = os.path.join(root, "vaults", *case["vault"].split("/"), *s["path"].split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write("---\ntitle: %s\ntype: source\n---\n# %s\n\n" % (s["title"], s["title"]))
            f.writelines("m%d %s\n" % (i, m) for i, m in enumerate(s["messages"], 1))
    sync(binary, root)


def write(binary, root, case, s, ids):
    """One writer session. `ids` holds the pointer to each line written so far, with the id
    `note_append` gave for it. `expected.py` works the ids out for itself, so a wrong
    one in a pointer makes a line it does not find."""
    server = mcp.Server(binary, root, ["--as", s["as"]] + [x for f in s["for"] for x in ("--for", f)])
    timer = reader.kill_after(reader.LIMIT, server)
    try:
        server.handshake(s["client"]["name"], s["client"]["version"])
        for w in s["writes"]:
            args = {"vault": case["vault"], "note": w["note"]}
            ok, before, _ = server.call("read", dict(args))
            if ok:
                args["expected_checksum"] = before["loc"]["checksum"]
            else:
                args.update(title=w["title"], type=w["type"])
            args["observations"] = [{
                "category": l["category"], "provenance": l["provenance"], "date": l["date"], "sources": l["sources"],
                "text": l["text"].replace("{replaces}", ids.get(l.get("replaces"), "")),
            } for l in w["lines"]]
            if s.get("model"):
                args["model"] = s["model"]
            ok, body, _ = server.call("note_append", args)
            if not ok:
                raise RuntimeError("note_append: %s" % json.dumps(body))
            title = expected.titles(case)[w["note"]]
            for l, written in zip(w["lines"], body["written"]):
                ids[l["key"]] = "[[%s#^%s]]" % (title, written["line_id"])
    finally:
        code = server.close()
        timer.cancel()
    if code != 0:
        raise RuntimeError("a writer's server exited with status %r" % code)


def seed(binary, root, control, case):
    """Writes the case into `root`; `control` is the root as it was before the last
    session, the one that corrects the decision. Returns the dates it was written on."""
    days = {str(datetime.date.today())}
    start(binary, root, case)
    ids = {}
    for s in case["sessions"][:-1]:
        write(binary, root, case, s, ids)
    shutil.copytree(root, control, symlinks=True)
    write(binary, root, case, case["sessions"][-1], ids)
    # `root` is left as it is: the next agent's server starts on the index it finds there.
    rebuild(binary, control)
    return days | {str(datetime.date.today())}


def rebuild(binary, root):
    index = os.path.join(root, "index")
    if not os.listdir(index):
        raise RuntimeError("%s is empty: there is no index to delete" % index)
    shutil.rmtree(index)
    sync(binary, root)


# ---- the reader and the score ----

def ask(binary, root, case):
    """A new process with a new server, given the questions as text."""
    task = dict(case["reader"], questions=[q["text"] for q in case["questions"]])
    done = subprocess.run([sys.executable, os.path.join(HERE, "reader.py"), "--binary", binary, "--root", root],
                          input=json.dumps(task), capture_output=True, text=True)
    if done.returncode != 0:
        raise RuntimeError("the reader failed: %s" % done.stderr)
    out = json.loads(done.stdout)
    if len(out["answers"]) != len(case["questions"]):
        raise RuntimeError("%d questions, %d answers" % (len(case["questions"]), len(out["answers"])))
    for q, a in zip(case["questions"], out["answers"]):
        a["id"] = q["id"]
    return out


def differences(want, got, path=""):
    """Where two JSON values differ, as readable lines."""
    if isinstance(want, dict) and isinstance(got, dict):
        return [d for k in sorted(set(want) | set(got))
                for d in differences(want.get(k), got.get(k), "%s.%s" % (path, k) if path else k)]
    if isinstance(want, list) and isinstance(got, list) and len(want) == len(got):
        return [d for i, (w, g) in enumerate(zip(want, got)) for d in differences(w, g, "%s[%d]" % (path, i))]
    return [] if want == got else ["%s: expected %s, got %s" % (path, json.dumps(want), json.dumps(got))]


def score(want, answer):
    """What is wrong with one answer; nothing when it is exactly the expected citations.
    `want` is `expected.answers` for the question, `answer` the reader's."""
    order = lambda lines: sorted(lines, key=lambda l: l["line_id"])     # noqa: E731
    want_ids, got_ids = [[l["line_id"] for l in order(x)] for x in (want, answer["lines"])]
    if want_ids != got_ids:
        said = "; ".join(l["place"]["text"] for l in answer["lines"]) or "unknown"
        return ["expected the lines %r, got %r: %s" % (want_ids, got_ids, said)]
    if not want and not answer["passed_over"]:
        return ["unknown, but the search returned nothing at all: it was not put to the test"]
    return differences(order(want), order(answer["lines"]))


def score_all(want, answers):
    """question id -> what is wrong with its answer."""
    got = {a["id"]: a for a in answers}
    if sorted(got) != sorted(want) or len(got) != len(answers):
        raise RuntimeError("asked %r, answered %r" % (sorted(want), [a["id"] for a in answers]))
    return {q: score(want[q], got[q]) for q in want}


def without_checksums(value):
    """The control's notes lack a line, so their checksums differ by design."""
    if isinstance(value, dict):
        return {k: without_checksums(v) for k, v in value.items() if k != "checksum"}
    return [without_checksums(v) for v in value] if isinstance(value, list) else value


def control_problems(case, wrong):
    """The control must fail on the questions the last session answers, and only there."""
    last = {l["key"] for w in case["sessions"][-1]["writes"] for l in w["lines"]}
    want = sorted(q["id"] for q in case["questions"] if last & set(q["expect"]))
    failed = sorted(q for q, problems in wrong.items() if problems)
    if failed == want:
        return []
    return ["control: without the correction %r must fail; %r did" % (want, failed)]


def run_case(binary, case, work):
    """The report on one case. What stops it halfway is a problem like any other."""
    try:
        unfit = expected.check_case(case)
        if not unfit:
            return ask_and_score(binary, case, work)
        problems = ["the case: " + p for p in unfit]
    except Exception as e:
        problems = ["%s: %s" % (type(e).__name__, e)]
    return {"case": case, "problems": problems}


def ask_and_score(binary, case, work):
    problems = []
    root, control = os.path.join(work, "root"), os.path.join(work, "control")
    days = seed(binary, root, control, case)
    want = expected.answers(root, case, days)

    first = ask(binary, root, case)
    wrong = score_all(want, first["answers"])
    problems += ["%s: %s" % (q, p) for q, ps in wrong.items() for p in ps]

    rebuild(binary, root)
    again = ask(binary, root, case)
    if again != first:
        problems.append("the answers after deleting and rebuilding the index are not the same")

    bare = ask(binary, control, case)
    control_wrong = score_all(without_checksums(want), without_checksums(bare["answers"]))
    problems += control_problems(case, control_wrong)
    earlier = expected.before_the_correction(case)
    problems += ["control: %s: %s" % (q, p) for q, ps in score_all(
        expected.answers(control, earlier, days), bare["answers"]).items() for p in ps]
    problems += missed(expected.hits(root, case, days), first["answers"])
    problems += missed(expected.hits(control, earlier, days), bare["answers"])
    problems += misplaced(expected.superseded(root, case, days), first["answers"])
    problems += misplaced(expected.superseded(control, earlier, days), bare["answers"])
    problems += ["reader: " + v for v in first["violations"]] + ["control reader: " + v for v in bare["violations"]]

    rows = [{"id": a["id"], "text": q["text"], "right": not wrong[a["id"]],
             "lines": [l["place"]["text"] for l in a["lines"]],
             "calls": len(a["calls"]), "response_bytes": sum(c["bytes"] for c in a["calls"]),
             "control_right": not control_wrong[a["id"]]}
            for q, a in zip(case["questions"], first["answers"])]
    return {"case": case, "questions": rows, "calls": sum(r["calls"] for r in rows),
            "response_bytes": sum(r["response_bytes"] for r in rows),
            "same_after_rebuild": again == first, "answers": first["answers"],
            "control": control_wrong, "problems": problems}


def missed(want, answers):
    """Lines that hold every word of a question and are not among the hits of its search.
    The answer may still be right, reached through another line."""
    return ["%s: search left out %r" % (a["id"], sorted(set(want[a["id"]]) - set(a["held"])))
            for a in answers if set(want[a["id"]]) - set(a["held"])]


def misplaced(want, answers):
    """Lines the reader came across that are said to be superseded by others than they are."""
    return ["%s: line %s is superseded by %r, not by %r" % (a["id"], line, want.get(line), by)
            for a in answers for line, by in a["superseded"].items() if want.get(line) != by]


def show(result):
    case = result["case"]
    if "questions" not in result:
        print("%s: not scored" % (case.get("id") if isinstance(case, dict) else "a case that is no object"))
    else:
        print("%s: %d writer sessions, then %s for %s" % (
            case.get("id"), len(case["sessions"]), case["reader"]["as"], " > ".join(case["reader"]["for"]) or "itself"))
    for r in result.get("questions", []):
        print("  %-5s %-56s %2d calls %7d bytes   control %s" % (
            "right" if r["right"] else "WRONG", r["text"][:56], r["calls"], r["response_bytes"],
            "right" if r["control_right"] else "wrong"))
        for l in r["lines"] or ["(unknown)"]:
            print("        %s" % l)
    if "questions" in result:
        print("  %d of %d right, %d calls, %d response bytes; %s after rebuilding the index" % (
            sum(r["right"] for r in result["questions"]), len(result["questions"]), result["calls"],
            result["response_bytes"], "the same" if result["same_after_rebuild"] else "DIFFERENT"))
    for p in result["problems"]:
        print("  PROBLEM %s" % p)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", default=os.path.join(REPO_ROOT, "target", "release", "exograph"))
    parser.add_argument("--seed", type=int, help="of the unseen case; default: a new one each run")
    parser.add_argument("--case", action="append", default=[], help="another case file to run")
    parser.add_argument("--out", help="write the report, with every call and answer, as JSON")
    parser.add_argument("--keep", help="build the roots in this new directory and leave them there")
    args = parser.parse_args()
    binary = os.path.abspath(args.binary)
    number = args.seed if args.seed is not None else random.SystemRandom().randrange(10 ** 9)

    cases = []
    for path in [os.path.join(HERE, "case.json")] + args.case:
        with open(path) as f:
            cases.append(json.load(f))
    cases.append(unseen.case(number))
    version = subprocess.run([binary, "--version"], capture_output=True, text=True, check=True).stdout.strip()
    print("%s; unseen case: --seed %d" % (version, number))

    work = os.path.abspath(args.keep) if args.keep else tempfile.mkdtemp(prefix="exograph-handoff-")
    try:
        results = [run_case(binary, case, os.path.join(work, str(i))) for i, case in enumerate(cases)]
    finally:
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)
    for result in results:
        show(result)
    if args.out:
        with open(args.out, "w") as f:
            json.dump({"version": version, "seed": number, "results": results}, f, indent=1)
            f.write("\n")
    failed = any(r["problems"] for r in results)
    print("FAIL" if failed else "PASS")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
