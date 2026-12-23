#!/usr/bin/env python3
"""What the first search hit alone gets right on cases.json, with and without a date.

    python3 examples/current-answer/baseline.py            # recorded responses
    python3 examples/current-answer/baseline.py --binary target/release/exograph

The reader scored here takes the first observation line of the search as the answer, and
"unknown" when there is none. A named project narrows the search to that note where the
name means one. It is right when the case expects exactly that line as current, or
expects "unknown" and the search found no line.
"""

import argparse
import json
import os

from tool_client import Replay, Session
from fixture_root import fixture_root

HERE = os.path.dirname(os.path.abspath(__file__))
RESPONSES = os.path.join(HERE, "responses.json")


def load_cases():
    with open(os.path.join(HERE, "cases.json"), encoding="utf-8") as f:
        return json.load(f)


def first_hit(client, case, dated):
    args = {"query": case["query"], "scope": ["notes"], "limit": 200}
    if "vault" in case:
        args["vault"] = [case["vault"]]
    if "project" in case:
        target = {"note": case["project"], "lines": [1, 1]}
        if "vault" in case:
            target["vault"] = case["vault"]
        ok, body = client.call("read", target)
        if ok:
            args["vault"], args["path"] = [body["loc"]["vault"]], body["loc"]["note"]
    if dated:
        args["as_of"] = case["on"]
    ok, body = client.call("search", args)
    if not ok:
        raise RuntimeError(body)
    for hit in body["hits"]:
        if "line_id" in hit["loc"]:
            return "%s:%s#^%s" % (hit["loc"]["vault"], hit["loc"]["note"], hit["loc"]["line_id"])
    return None


def right(document, case, hit):
    expect = case["expect"]
    if hit is None:
        return expect["state"] == "unknown"
    return (expect["state"] == "current"
            and [document["lines"][a] for a in expect["current"]] == [hit])


def score(client, document):
    """case id -> (plain search is right, dated search is right)"""
    return {case["id"]: tuple(right(document, case, first_hit(client, case, dated))
                              for dated in (False, True))
            for case in document["cases"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", help="ask this exograph binary, on a fresh fixture root")
    args = parser.parse_args()
    document = load_cases()
    if args.binary:
        with fixture_root(args.binary) as root:
            with Session(args.binary, root, ["--as", document["as"]]) as session:
                scores = score(session, document)
    else:
        scores = score(Replay(RESPONSES), document)
    print("%-32s %-6s %s" % ("case", "plain", "dated"))
    for name, (plain, dated) in scores.items():
        print("%-32s %-6s %s" % (name, "right" if plain else "WRONG", "right" if dated else "WRONG"))
    print("%-32s %d/%d  %d/%d" % ("right", sum(p for p, _ in scores.values()), len(scores),
                                  sum(d for _, d in scores.values()), len(scores)))


if __name__ == "__main__":
    main()
