#!/usr/bin/env python3
"""Asks the client in examples/current-answer the frozen cases, and judges what it answers.

    python3 eval/resolution_cases/run.py                      # recorded tool responses, nothing else needed
    python3 eval/resolution_cases/run.py --binary EXOGRAPH    # the same questions to a real server
    python3 eval/resolution_cases/run.py --answers FILE       # judges saved answers instead

The client runs as its own process, by its command line and `--json`. oracle.py judges, and has no code
of the client. Python standard library only; no model, no network, no key.

Exits 1 when an answer has a mismatch that `discrepancies.json` does not list, when a listed one is
gone, when a file of saved answers leaves a case out, when a wrong answer of `wrong.json` is not caught for what it is, when the frozen files changed,
or when a real server gives other responses than the recorded ones.
"""

import argparse
import concurrent.futures
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import oracle
import tool_server

HERE = os.path.dirname(os.path.abspath(__file__))
CLIENT = os.path.join(HERE, "..", "..", "examples", "current-answer", "current_answer.py")
SERVER = os.path.join(HERE, "tool_server.py")
RECORDED = os.path.join(HERE, "recorded")
LIMIT = 300   # seconds for one question: each takes well under one
AT_ONCE = 4   # questions


def parse(text):
    """The JSON in `text`. A key given twice is refused: one of its values would go unseen."""
    def once(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("an object has a key twice")
        return dict(pairs)
    return json.loads(text, object_pairs_hook=once)


def read_json(*path):
    with open(os.path.join(*path), encoding="utf-8") as f:
        return parse(f.read())


def rows_of(rows):
    return "[\n" + ",\n".join(json.dumps(row, sort_keys=True) for row in rows) + "\n]"


def write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text + "\n")


def printable(text):
    """A saved answer can hold anything: shown on one line, never sent to the terminal as it is."""
    text = re.sub(r"[^\x20-\x7e\xa0-\u02ff]", lambda c: c[0].encode("unicode_escape", "surrogatepass").decode(), str(text))
    return text if len(text) <= 400 else text[:400] + " ..."


def ask(case, source, live=False):
    """What the client prints for a case, or all it printed as an error. `source` is the file for tool_server.py."""
    command = [sys.executable, CLIENT, case["query"], "--on", case["on"], "--json", "--settle", "0",
               "--binary", SERVER, "--root", source, "--as", case["as"]]
    environ = {k: v for k, v in os.environ.items() if k != tool_server.LIVE}
    try:
        done = subprocess.run(command + (["--vault", case["vault"]] if "vault" in case else []),
                              env={**environ, **({tool_server.LIVE: "1"} if live else {})},
                              capture_output=True, encoding="utf-8", errors="replace", timeout=LIMIT)
    except subprocess.TimeoutExpired as late:
        return {"error": "no answer within %d seconds: %s %s" % (LIMIT, late.stderr, late.stdout)}
    said = (done.stderr + done.stdout).strip()   # without an answer all of it is judged, for hidden words
    if done.returncode:
        return {"error": said}
    try:
        answer = parse(done.stdout)
        json.dumps(answer)
    except (ValueError, RecursionError) as error:
        return {"error": "no JSON that can be read (%s): %s" % (error, said)}
    return answer if isinstance(answer, dict) else {"error": "no object: " + said}


def ask_all(cases, source, live=False):
    """The answers in the order of the cases. `source` gives the file for each."""
    with concurrent.futures.ThreadPoolExecutor(AT_ONCE) as pool:
        said = pool.map(lambda case: ask(case, source(case), live), cases)
        return [{"case": case["id"], "response": response} for case, response in zip(cases, said)]


def recorded(case):
    return os.path.join(RECORDED, case["id"] + ".json")


def ask_live(cases, binary, record):
    """The answers over a real server, and how its responses differ from the recorded ones."""
    problems = []
    with tempfile.TemporaryDirectory(prefix="resolution-cases-") as work:
        root = os.path.join(work, "root")
        shutil.copytree(oracle.ROOT, root)
        subprocess.run([binary, "sync", "--root", root, "--no-fetch"], check=True, stdout=subprocess.DEVNULL)

        def log(case):
            return os.path.join(work, case["id"] + ".log.json")

        def source(case):
            path = os.path.join(work, case["id"] + ".json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"binary": binary, "root": root, "as": case["as"], "paging": case.get("paging"),
                           "record": log(case)}, f)
            return path

        answers = ask_all(cases, source, live=True)
        for case, one in zip(cases, answers):
            rows = read_json(log(case)) if os.path.exists(log(case)) else None
            if rows is None or record and "error" in one["response"]:
                problems.append("%s: no whole session to %s" % (case["id"], "record" if record else "compare"))
            elif record:
                os.makedirs(RECORDED, exist_ok=True)
                write(recorded(case), '{"as": %s, "paging": %s, "responses": %s, "uncut": %s}' % (
                    json.dumps(case["as"]), json.dumps(case.get("paging")), *map(rows_of, (rows["responses"], rows["uncut"]))))
            elif not tool_server.same(rows, read_json(recorded(case))):
                problems.append("%s: the server's responses are not the recorded ones" % case["id"])
    return answers, problems


def report(judge, answers, known):
    """Prints a verdict for each case. Returns the mismatches that `known` lacks, and what is in `known` and gone."""
    given, new, false, left = {}, [], set(), [(k["case"], k["class"], k["what"]) for k in known]
    for one in answers:
        given.setdefault(one["case"], []).append(one)
    counts, odd = {"right": 0, "wrong": 0, "missing": 0}, 0
    for case in judge.cases.values():
        if case["id"] not in given:
            counts["missing"] += 1
            print("%-9s %s: not answered%s" % ("-", case["id"], ", as the client has no such question" if case.get("asks") else ""))
        for one in given.get(case["id"], []):
            found = judge.judge(case, one["response"])
            counts["wrong" if found else "right"] += 1
            print(printable("%-9s %s" % ("MISMATCH" if found else "ok", case["id"]) + (" (%s)" % one["wrong"] if "wrong" in one else "")))
            odd += "no_answer" in [kind for kind, _ in found]
            if any(kind in oracle.WRONG_ANSWER for kind, _ in found):
                false.add(id(one))
            for kind, what in found:
                row = case["id"], kind, what
                listed = row in left
                if listed:
                    left.remove(row)
                else:
                    new.append(row)
                print(printable("%s%s: %s%s" % (" " * 10, kind, what, " [listed]" if listed else "")))
    print("%(right)d right, %(wrong)d with a mismatch, %(missing)d not answered" % counts
          + "; %d with something false before the reader, %d not in the format" % (len(false), odd))
    return new, left


def check_wrong(judge):
    """Whether each answer of wrong.json is caught for just what is wrong with it, and every class has one."""
    out, rows = [], read_json(HERE, "wrong.json")
    for one in rows:
        found = {kind for kind, _ in judge.judge(judge.cases[one["case"]], one["response"])}
        if found != set(one["classes"]):
            out.append("%s: judged %s, expected %s" % (one["wrong"], sorted(found), sorted(one["classes"])))
    out += ["no wrong answer for the class %s" % c for c in sorted(set(oracle.CLASSES) - {one["classes"][0] for one in rows})]
    print("%d of %d deliberately wrong answers caught, for %d classes" % (len(rows) - len(out), len(rows), len(oracle.CLASSES)))
    return out


def path_of(text):
    if not text:   # an unset variable, say: as if the option were not there, the run would pass
        raise argparse.ArgumentTypeError("the path is empty")
    return text


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", type=path_of, help="ask this exograph, over a copy of the notes")
    parser.add_argument("--record", action="store_true", help="with --binary: write recorded/ anew")
    parser.add_argument("--answers", type=path_of, metavar="FILE", help="judge these saved answers; the client is not run")
    parser.add_argument("--save", type=path_of, metavar="FILE", help="write the client's answers, as --answers takes them")
    parser.add_argument("--freeze", action="store_true", help="write frozen.sha256 anew, and do nothing else")
    args = parser.parse_args()
    if args.record and not args.binary or args.answers and (args.binary or args.save):
        parser.error("--record goes with --binary, and --answers with neither --binary nor --save")
    if args.freeze:
        with open(oracle.FROZEN, "w", encoding="utf-8") as f:
            f.write(oracle.freeze())
        return
    judge, problems = oracle.Oracle(), oracle.problems()
    if not oracle.is_frozen():
        problems.append("the frozen files are not as frozen.sha256 has them")
    print("frozen %s, %d cases" % (oracle.digest(oracle.freeze().encode())[:12], len(judge.cases)))

    known = []
    if args.answers:
        try:
            answers = read_json(args.answers)
        except (OSError, ValueError, RecursionError) as error:
            sys.exit(printable("run: cannot read the answers: %s" % error))
        if not isinstance(answers, list) or not all(isinstance(x, dict) and {"case", "response"} <= set(x) and isinstance(x["case"], str) for x in answers):
            sys.exit("run: --answers takes a list of objects with a case and a response")
        stray = [one["case"] for one in answers if one["case"] not in judge.cases]
        if stray:
            sys.exit(printable("run: no such case: %s" % stray[0]))
    else:
        cases = [case for case in judge.cases.values() if not case.get("asks")]
        if args.binary:
            answers, differs = ask_live(cases, os.path.abspath(args.binary), args.record)
            problems += differs
        else:
            answers = ask_all(cases, recorded)
        known = read_json(HERE, "discrepancies.json")
        if args.save:
            write(args.save, rows_of(answers))
    new, gone = report(judge, answers, known)
    problems += ["%s: %s: a mismatch that is not in discrepancies.json" % row[:2] for row in new] if not args.answers else []
    problems += ["%s: %s: listed in discrepancies.json, and gone" % row[:2] for row in gone]
    problems += check_wrong(judge)
    for problem in problems:
        print(printable("PROBLEM " + problem))
    left_out = len(set(judge.cases) - {one["case"] for one in answers}) if args.answers else 0
    print("FAIL" if problems or new else "PARTIAL: %d cases have no answer" % left_out if left_out else "PASS")
    sys.exit(1 if problems or new or left_out else 0)


if __name__ == "__main__":
    main()
