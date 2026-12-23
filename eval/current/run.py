#!/usr/bin/env python3
"""Compare ranked history, as_of search and supersession traversal over MCP."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import mcp


def search(server, query, **filters):
    # Even a client asking for one hit at a time needs every page for conflicts.
    args = dict(query=query, scope=["notes"], verbosity="detailed", limit=1, **filters)
    hits, page = mcp.paged(server, "search", args, "hits")
    if page.get("partial") or page.get("unindexed") or any(h.get("cut") for h in hits):
        raise RuntimeError(f"incomplete search for {query}")
    return hits


def cite(loc):
    return f"{loc['vault']}/{loc['note']}:{loc['lines'][0]}"


def follow(server, hits):
    """Read each observation once, including replacements with no matching words."""
    pending = [hit["loc"] for hit in hits if "line_id" in hit["loc"]]
    seen = set()
    while pending:
        loc = pending.pop()
        key = cite(loc)
        if key in seen:
            continue
        seen.add(key)
        args = {k: loc[k] for k in ("vault", "note", "lines")}
        ok, body, _ = server.call("read", dict(args, verbosity="detailed"))
        if not ok or body["truncated"] or body.get("cut"):
            raise RuntimeError(f"incomplete read of {key}: {body}")
        line, = body["lines"]
        if line["loc"] != loc:
            raise RuntimeError(f"stale citation at {key}")
        pending.extend(line.get("superseded_by", []))
        yield line, body["text"].rstrip("\n")


def effective(observations, day):
    # The server reports full calendar days. A future pointer is visible already.
    answers = {}
    for line, text in observations:
        valid = line.get("valid")
        if valid and valid["from"] <= day and ("to" not in valid or day < valid["to"]):
            answers[cite(line["loc"])] = text
    return answers


def check(label, got, want):
    if got != want:
        raise AssertionError(f"{label}: got {got!r}, expected {want!r}")


def evaluate(server, cases, verbose):
    results = []
    first_hits = dated_hits = total = 0
    for case in cases:
        query = case["query"]
        history = search(server, query)
        ranked = [cite(hit["loc"]) for hit in history]
        check(query, ranked, case["history"])
        observations = list(follow(server, history))
        results.append((history, observations))
        if verbose:
            print(f"{case['question']}  history={ranked}")
        for row in case["dates"]:
            day = row["as_of"]
            label = f"{query} {day}"
            dated = search(server, query, as_of=day)
            matches = [cite(hit["loc"]) for hit in dated]
            answers = effective(observations, day)
            # The only simultaneous answers in this corpus contradict each other.
            status = "conflict" if len(answers) > 1 else "effective"
            expected_status = "conflict" if "conflict" in row else "effective"
            expected = row[expected_status]
            check(label + " dated", matches, row.get("dated", expected))
            check(label + " traversal", (status, sorted(answers)), (expected_status, sorted(expected)))
            total += 1
            first_hits += ranked[:1] == expected
            dated_hits += sorted(matches) == sorted(expected)
            results.append((dated, answers))
            if verbose:
                print(f"  {day}  dated={matches}  {status}")
            for key, text in sorted(answers.items()):
                path, number = key.rsplit(":", 1)
                source = (HERE / "root" / "vaults" / path).read_text().splitlines()
                check(key, text, source[int(number) - 1])
                if verbose:
                    print(f"    {key}  {text}")
    check("contract violations", server.violations, [])
    if verbose:
        print(f"Exact citations: first hit {first_hits}/{total}, as_of {dated_hits}/{total}, "
              f"traversal {total}/{total}")
    return results


def run(binary, root, cases, verbose):
    subprocess.run([binary, "sync", "--root", root, "--no-fetch"], check=True,
                   stdout=subprocess.DEVNULL)
    server = mcp.Server(binary, root, ["--as", "agent:reader", "--for", "person:alex"],
                        check_shapes=True)
    try:
        server.handshake()
        return evaluate(server, cases, verbose)
    finally:
        server.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default=HERE.parents[1] / "target/release/exograph")
    args = parser.parse_args()
    cases = json.loads((HERE / "cases.json").read_text())
    with tempfile.TemporaryDirectory() as tmp:
        root = shutil.copytree(HERE / "root", Path(tmp) / "root")
        first = run(args.binary, root, cases, True)
        shutil.rmtree(root / "index")
        check("rebuild", run(args.binary, root, cases, False), first)
    print(f"PASS: {sum(len(c['dates']) for c in cases)} dated cases, identical after rebuild")


if __name__ == "__main__":
    main()
