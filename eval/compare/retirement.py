#!/usr/bin/env python3
"""Free release preflight and replay. See retirement/README.md for setup."""
import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import statistics
import subprocess
import sys
import time

import access2
import reach
import seed2
from systems import ExographV2, ServerClosed

HERE = Path(__file__).resolve().parent
ARCHIVE = HERE / "results/2026-12-18"
DATA = HERE / "retirement"
SETS = {
    2: (ARCHIVE / "questions.json", "7963dbd0e680f3fd28d2370895a4a36a8abb3b024624cc75b95d82058e8cf368",
        "fb0bdd541b25189a0cb01e0aee7a2db5405e0f1749278c19ad9197ec569c31da"),
    3: (HERE / "sets/set3-questions.json", "7df367d35508c773db2382dd9ff64024d3b9f2ad2174e6606da81b658c124b2e",
        "26d56b566e16235a6b034eaf10e53594f47900240c34cc484e752a927165371b"),
}
BINS = {"candidate": "package/exograph", "original": "original/exograph"}
HASHES = {"candidate": "b55f12fc4f1cb677e513bc470d901d63b56cc8f46c44068d440ff5e41106fc9e",
          "original": "c84538f54de549aef9691474ddc03fbc3ca1285b0d90ac7721fcfbc3230d9d43"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def pinned(path, digest):
    data = path.read_bytes()
    require(sha256(data).hexdigest() == digest, f"{path.name}: SHA-256 mismatch")
    return data


def dataset(n):
    path, digest, org_digest = SETS[n]
    org = json.loads(pinned(HERE / f"sets/set{n}-org.json", org_digest))
    data = json.loads(pinned(path, digest))
    require(org["heads"] == data["heads"], "corpus differs from organisation")
    return data["questions"], org


def archive():
    data = pinned(ARCHIVE / "exograph2.json", "a960bfc1b950ca33fbbbd50c14aa721f72e01b35d21abfa7ee41214baea49f68")
    return json.loads(data)["rows"]


def check_index(report, heads):
    require(report["ok"] and len(report["repos"]) == len(heads), "incomplete sync")
    for row in report["repos"]:
        name = row["repo"].split("/")[-1]
        require(not row["error"] and not row["missing_refs"] and len(row["refs"]) == 1,
                f"{name}: missing index or ref (use a named branch at the pin)")
        ref = row["refs"][0]
        require(not ref["moved"] and ref["new_head"] == heads[name], f"{name}: index moved or wrong head")
    require({r["repo"].split("/")[-1] for r in report["repos"]} == set(heads), "wrong repositories")


def check_corpus(work, n, heads):
    corpus = work / ("corpus" if n == 2 else "corpus3")
    require({p.name for p in corpus.iterdir()} == set(heads), "wrong corpus membership")
    for name, sha in heads.items():
        path = corpus / name
        require(seed2.git(path, "rev-parse", "HEAD").strip() == sha and
                seed2.git(path, "branch", "--show-current").strip() and
                not seed2.git(path, "status", "--porcelain"), f"{name}: wrong, detached or dirty checkout")
    return corpus


def check_chains(notes, model):
    trailers = seed2.git(notes, "log", "--reverse", "--format=%(trailers:key=Chain,valueonly,separator=%x00)")
    expected = [" > ".join(seed2.ident(model, name) for name in e["chain"]) for e in model["events"]]
    require(trailers.splitlines() == expected, "wrong Chain trailers, rebuild the plain workspace")


def verify(work, arm, n=2, original_hash=HASHES["original"], *,
           candidate_hash=HASHES["candidate"], candidate_version="0.1.0"):
    binary = (work / BINS[arm]).resolve(strict=True)
    pinned(binary, candidate_hash if arm == "candidate" else original_hash)
    version = candidate_version if arm == "candidate" else "0.1.0"
    require(subprocess.check_output([binary, "--version"], text=True).strip() == "exograph " + version,
            "unexpected version")
    run = work / (("pinned" if arm == "candidate" else "original") if n == 2 else f"set3-{arm}")
    _, model = dataset(n)
    pinned(run / "questions.json", SETS[n][1])
    pinned(run / "org.json", SETS[n][2])
    ids = [line.split()[0] for line in (run / "seed.log").read_text().splitlines() if line.startswith("x")]
    require(ids == [e["id"] for e in model["events"]], f"{arm}: incomplete seed")
    corpus = check_corpus(work, n, model["heads"])
    root = run / "exo-root-v2"
    require((root / "exograph.toml").read_text() == seed2.exograph_config(model, str(corpus)),
            "unexpected roster or repository configuration")
    marker = "rattle-v1/vault/index" if arm == "candidate" else "catalog-v1.sqlite"
    require((root / "index" / marker).is_file(), f"{arm}: wrong index format")
    for name in model["heads"]:
        path = run / "workspace/repos" / name
        require(path.resolve() == (corpus / name).resolve(), f"{name}: wrong checkout")
    notes = run / "workspace/notes"
    require(int(seed2.git(notes, "rev-list", "--count", "HEAD")) == len(ids)
            and not seed2.git(notes, "status", "--porcelain"), "incomplete plain workspace")
    check_chains(notes, model)
    check_index(json.loads(subprocess.check_output([binary, "sync", "--root", root, "--no-fetch"])), model["heads"])
    if n == 2:
        subprocess.run([sys.executable, HERE.parent / "rewrite/checked.py", binary, HERE / "access2.py",
                        run, binary], check=True, stdout=sys.stderr)
    return binary, run


def session(binary, run, q, model):
    cfg = dict(exograph=str(binary), run_dir=str(run), acting_for=q.get("for"), acts=q.get("acts"))
    system = ExographV2(q["as"], cfg)
    chain = (q.get("for", "").split(" > ") if q.get("for") else []) + [q["as"]]
    try:
        require(system.p.args[0] == str(binary), "unexpected executable")
        require(bool(system.refused) == (not reach.reach(model["org"], chain)),
                f"{q['id']}: unexpected session outcome")
        return system
    except Exception:
        system.close()
        raise


def replay(binary, run, responses=None):
    questions, model = dataset(2)
    events = {e["id"]: e for e in model["events"]}
    for q, old in zip(questions, archive()):
        system = session(binary, run, q, model)
        flags, micros = [], []
        try:
            tools = {t["name"] for t in system.tools()}
            require("note_append" not in tools, "unexpected write access")
            for call in old["calls"]:
                require(call["tool"] in tools, f"{q['id']}: missing tool")
                args = dict(call["args"])
                # These handles belong to the store or page that produced them.
                if "line_id" in args:
                    event = events[q["refs"][0]]
                    doc = json.loads(system.call("read", dict(vault=args["vault"], note=args["note"],
                                                              verbosity="detailed")))
                    args["line_id"] = access2.line_of(doc, event["text"])["loc"]["line_id"]
                if "cursor" in args:
                    args["cursor"] = json.loads(text)["cursor"]
                start = time.monotonic_ns()
                try:
                    text = system.call(call["tool"], args)
                    flags.append("0")
                except ServerClosed:
                    raise
                except RuntimeError as error:
                    flags.append("1")
                    text = str(error)
                micros.append((time.monotonic_ns() - start) // 1000)
                if responses is not None:
                    responses.append(text)
        finally:
            system.close()
        yield [q["id"], "".join(flags), micros]


def write_events(run):
    """Each seed operation minted its own handle for the same event."""
    rows = [line.split() for line in (run / "seed.log").read_text().splitlines() if line.startswith("x")]
    events = {row[-1]: row[0] for row in rows}
    require(len(events) == len(rows), "duplicate write handle")
    return events


def compare_response(tool, left, right, candidate, original):
    def normalized(text, events):
        result = json.loads(text)
        for hit in result.get("hits", []):
            line = hit.get("line") or {}
            if line.get("write_id") is not None:
                require(line["write_id"] in events, "unknown write handle")
                line["write_id"] = events[line["write_id"]]
        return json.dumps(result, sort_keys=True)

    if tool == "search" and normalized(left, candidate) != normalized(right, original):
        return "!"
    if left == right:
        return "="
    return "w" if tool == "search" else "!"


def compare(work, original_hash):
    replies, events = {}, {}
    for arm in BINS:
        binary, run = verify(work, arm, original_hash=original_hash)
        events[arm] = write_events(run)
        replies[arm] = []
        report = summarize(list(replay(binary, run, replies[arm])))
        require(not report["differences"], f"{arm}: tool outcomes differ from archive")
        require(len(replies[arm]) == report["calls"], f"{arm}: incomplete responses")
    yield from paired_replies(replies, events)


def paired_replies(replies, events):
    # Compare exactly the calls from the archive, excluding fresh handle lookups.
    pairs = iter(zip(replies["candidate"], replies["original"]))
    for row in archive():
        marks = []
        for call in row["calls"]:
            tool = None if call["error"] else call["tool"]
            marks.append(compare_response(tool, *next(pairs), events["candidate"], events["original"]))
        yield [row["id"], "".join(marks)]


def comparison_report(rows):
    expected = archive()
    require(len(rows) == len(expected), "incomplete comparison")
    differences = []
    for (qid, marks), row in zip(rows, expected):
        require(qid == row["id"] and isinstance(marks, str) and len(marks) == len(row["calls"])
                and set(marks) <= set("=w!"), "invalid comparison row")
        for mark, call in zip(marks, row["calls"]):
            require(mark != "w" or (call["tool"] == "search" and not call["error"]),
                    f"{qid}: only successful searches can have normalized replies")
        if "!" in marks:
            differences.append(qid)
    return dict(identical=sum(m.count("=") for _, m in rows),
                normalized=sum(m.count("w") for _, m in rows), differences=differences)


def summarize(rows):
    expected = archive()
    require(len(rows) == len(expected), "incomplete replay")
    times, differences = [], []
    for (qid, flags, micros), row in zip(rows, expected):
        want = "".join("1" if c["error"] else "0" for c in row["calls"])
        require(qid == row["id"] and len(flags) == len(micros) == len(want)
                and all(type(t) is int and t >= 0 for t in micros), "invalid replay row")
        if flags != want:
            differences.append(qid)
        times.extend(micros)
    return dict(ids=len(rows), calls=len(times), differences=differences,
                median_us=statistics.median(times), p95_us=sorted(times)[math.ceil(.95 * len(times)) - 1])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--replay", choices=BINS, help="write fresh measurements to stdout")
    mode.add_argument("--compare", action="store_true", help="compare fresh Set 2 tool responses")
    parser.add_argument("--work", type=Path, default=Path("target/571"))
    parser.add_argument("--original-sha256", default=HASHES["original"], help="local rebuild for --replay or --compare")
    args = parser.parse_args()
    if args.compare:
        rows = list(compare(args.work.resolve(), args.original_sha256))
        for row in rows:
            print(json.dumps(row, separators=(",", ":")))
        report = comparison_report(rows)
        print(report, file=sys.stderr)
        return int(bool(report["differences"]))
    if args.replay:
        work = args.work.resolve()
        binary, run = verify(work, args.replay, original_hash=args.original_sha256)
        rows = list(replay(binary, run))
        for row in rows:
            print(json.dumps(row, separators=(",", ":")))
        report = summarize(rows)
        print(report, file=sys.stderr)
        return int(bool(report["differences"]))
    for arm in BINS:
        rows = [json.loads(line) for line in (DATA / f"{arm}.jsonl").read_text().splitlines()]
        report = summarize(rows)
        print(arm, report)
        require(not report["differences"], "tool outcomes differ from archive")
    report = comparison_report([json.loads(line) for line in (DATA / "responses.jsonl").read_text().splitlines()])
    print("responses", report)
    require(not report["differences"], "tool responses differ between arms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
