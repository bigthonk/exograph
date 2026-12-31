#!/usr/bin/env python3
"""Compare two packaged builds on the archived Set 2 tool calls, without a model."""
import argparse
import json
from pathlib import Path
import sys

import retirement as replay


def status_deltas(replies):
    """Report differences limited to release number and transient index lease role.

    Retain the original strict '!' mark even for these. A refusal, a missing
    field or any change to the rest of the response remains unexplained.
    """
    i = 0
    for row in replay.archive():
        for number, call in enumerate(row["calls"], 1):
            a, b = (replies[arm][i] for arm in ("candidate", "original"))
            i += 1
            if call["error"] or call["tool"] != "status" or a == b:
                continue
            try:
                left, right = json.loads(a), json.loads(b)
                details = [[response["server"].pop(k) for k in ("version", "role")] for response in (left, right)]
            except (ValueError, TypeError, KeyError, AttributeError):
                continue
            if left == right and all(role in ("reader", "indexer") for _, role in details):
                yield [row["id"], number, *details]


def check(path):
    """Recompute the gate without the stores. Only per-call outcomes and times are public."""
    reports = []
    for trial in (1, 2):
        def read(name):
            return [json.loads(s) for s in (path / f"{trial}-{name}.jsonl").read_text().splitlines()]

        report = {arm: replay.summarize(read(arm)) for arm in replay.BINS}
        report["responses"] = replay.comparison_report(read("responses"))
        report["status_deltas"] = read("status")
        reports.append(report)
    return reports


def run(args):
    """Preflight once per store, then alternate which executable goes first."""
    work = args.work.resolve(strict=True)
    sources = {arm: replay.verify(work, arm, original_hash=args.original_sha256,
                                  candidate_hash=args.candidate_sha256, candidate_version=args.candidate_version)
               for arm in replay.BINS}
    events = {arm: replay.write_events(run) for arm, (_, run) in sources.items()}
    args.out.mkdir(parents=True)
    for trial, order in enumerate((list(sources), list(reversed(sources))), 1):
        def save(name, rows):
            with (args.out / f"{trial}-{name}.jsonl").open("x") as f:
                for row in rows:
                    print(json.dumps(row, separators=(",", ":")), file=f, flush=True)

        replies = {arm: [] for arm in sources}
        for arm in order:
            binary, root = sources[arm]
            save(arm, replay.replay(binary, root, replies[arm]))
            replay.require(len(replies[arm]) == sum(len(q["calls"]) for q in replay.archive()), "incomplete replay")
        save("responses", replay.paired_replies(replies, events))
        save("status", status_deltas(replies))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--work", type=Path, help="run both passes from these prepared stores, otherwise check saved marks")
    parser.add_argument("--original-sha256")
    parser.add_argument("--candidate-sha256")
    parser.add_argument("--candidate-version")
    args = parser.parse_args()
    if args.work:
        if not (args.original_sha256 and args.candidate_sha256 and args.candidate_version):
            parser.error("live replay requires both SHA-256 digests and the candidate version")
        run(args)
    reports = check(args.out)
    print(json.dumps(reports, indent=2))
    return int(any(report[key]["differences"] for report in reports for key in (*replay.BINS, "responses")))


if __name__ == "__main__":
    sys.exit(main())
