#!/usr/bin/env python3
"""Compare ranked history, as_of search and supersession traversal over MCP."""

import argparse
from hashlib import sha256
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
    hits = []
    for _ in range(100):
        ok, page, _ = server.call("search", args)
        if (not ok or "org" not in page.get("vaults", []) or len(page["hits"]) > args["limit"]
                or any(page.get(k) for k in ("cut", "partial", "unindexed", "skipped", "match"))
                or any(hit.get("cut") for hit in page["hits"])):
            raise RuntimeError(f"incomplete search for {query}: {page}")
        hits.extend(page["hits"])
        if not page["more"]:
            return hits
        args["cursor"] = page["cursor"]
    raise RuntimeError(f"too many pages for {query}")


def cite(loc):
    first, last = loc["lines"]
    if first != last or not loc.get("line_id"):
        raise RuntimeError(f"expected a single observation: {loc}")
    return f"{loc['vault']}/{loc['note']}:{first}"


def follow(server, hits):
    """Read each observation once, including replacements with no matching words."""
    pending = [hit["loc"] for hit in hits]
    observations = {}
    while pending:
        loc = pending.pop()
        key = cite(loc)
        if key in observations:
            check(key, loc, observations[key][0]["loc"])
            continue
        args = {k: loc[k] for k in ("vault", "note", "lines")}
        ok, body, _ = server.call("read", dict(args, verbosity="detailed"))
        if not ok or body["truncated"] or body.get("cut"):
            raise RuntimeError(f"incomplete read of {key}: {body}")
        line, = body["lines"]
        if line["loc"] != loc:
            raise RuntimeError(f"stale citation at {key}")
        # The span location can omit the ID carried by the observation.
        check(key + " read location", body["loc"],
              loc if "line_id" in body["loc"] else dict(args, checksum=loc["checksum"]))
        replacements = line.get("superseded_by", [])
        summary = [{"line": loc["lines"][0], "by": replacements}] if replacements else []
        check(key + " read pointers", body.get("superseded", []), summary)
        pending.extend(replacements)
        observations[key] = line, body["text"]
    return observations


def effective(observations, day):
    # The server reports full calendar days. A future pointer is visible already.
    answers = {}
    for key, (line, text) in observations.items():
        valid = line.get("valid")
        if valid and valid["from"] <= day and ("to" not in valid or day < valid["to"]):
            answers[key] = text.rstrip("\r\n")
    return answers


def check(label, got, want):
    if got != want:
        raise AssertionError(f"{label}: got {got!r}, expected {want!r}")


def check_observations(case, observations):
    """Check reads against the original fixture, independently of search and sync."""
    check(case["query"] + " visited", set(observations), set(case["valid"]))
    outgoing = {key: [] for key in observations}
    for key, (line, text) in observations.items():
        path, number = key.rsplit(":", 1)
        raw = (HERE / "root" / "vaults" / path).read_bytes()
        source = raw.splitlines(keepends=True)[int(number) - 1]
        check(key + " text", text, source.decode())
        check(key + " checksum", line["loc"]["checksum"], "sha256:" + sha256(raw).hexdigest())
        line_id = sha256(source.strip().removeprefix(b"- ")).hexdigest()[:12]
        check(key + " line ID", line["loc"]["line_id"], line_id)
        check(key + " validity", line["valid"], case["valid"][key])
        pointers = [cite(loc) for loc in line.get("superseded_by", [])]
        check(key + " pointers", pointers, case["superseded_by"].get(key, []))
        # Each replacement points back to the original note title and line ID.
        for replacement in case["superseded_by"].get(key, []):
            title = next(s.removeprefix("title: ") for s in raw.decode().splitlines()
                         if s.startswith("title: "))
            outgoing[replacement].append({
                "type": "supersedes", "target": title, "line_id": line_id, "resolved": True,
            })
    for key, (line, _) in observations.items():
        check(key + " outgoing pointers", line["pointers"], outgoing[key])


def check_hits(hits, observations):
    for hit in hits:
        key = cite(hit["loc"])
        line, text = observations[key]
        check(key + " search location", hit["loc"], line["loc"])
        check(key + " search text", hit["text"], text.splitlines())
        check(key + " search observation", hit["line"], line)
        check(key + " search pointers", hit.get("superseded_by", []), line.get("superseded_by", []))


def evaluate(server, cases, verbose):
    results = []
    first_hits = dated_hits = total = 0
    for case in cases:
        query = case["query"]
        history = search(server, query)
        ranked = [cite(hit["loc"]) for hit in history]
        check(query, ranked, case["history"])
        observations = follow(server, history)
        check_observations(case, observations)
        check_hits(history, observations)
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
            check_hits(dated, observations)
            check(label + " traversal", (status, sorted(answers)), (expected_status, sorted(expected)))
            total += 1
            first_hits += ranked[:1] == expected
            dated_hits += sorted(matches) == sorted(expected)
            results.append((dated, answers))
            if verbose:
                print(f"  {day}  dated={matches}  {status}")
                for key, text in sorted(answers.items()):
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
