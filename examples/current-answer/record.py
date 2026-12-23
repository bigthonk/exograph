#!/usr/bin/env python3
"""Records what a real server answers on the fixture, or checks that it still does.

    python3 examples/current-answer/record.py --binary target/release/exograph          # writes responses.json
    python3 examples/current-answer/record.py --binary target/release/exograph --check  # compares with it

Either way each live answer must be the one cases.json expects, and the same call must get
the same response throughout. The fixture is hand-dated notes, so the responses hold nothing of the day or the machine.
"""

import argparse
import os
import sys
import tempfile

from baseline import score
from cases import RESPONSES, expected, load_cases, summary
from current_answer import current_answer
from fixture_root import fixture_root
from tool_client import Recorder, Session


def record(binary, path):
    document = load_cases()
    with fixture_root(binary) as root:
        with Session(binary, root, ["--as", document["as"]]) as session:
            client = Recorder(session)
            for case in document["cases"]:
                answer = current_answer(client, case["query"], case["on"], case.get("project"),
                                        case.get("vault"), waits=())
                if summary(answer, document) != expected(case["expect"]):
                    sys.exit("record: %s: got %s" % (case["id"], summary(answer, document)))
            score(client, document)
            client.save(path)
    return len(client.responses)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if not args.check:
        print("recorded %d responses" % record(args.binary, RESPONSES))
        return
    with tempfile.TemporaryDirectory() as directory:
        fresh = os.path.join(directory, "responses.json")
        count = record(args.binary, fresh)
        with open(fresh, encoding="utf-8") as new, open(RESPONSES, encoding="utf-8") as old:
            if new.read() != old.read():
                sys.exit("record: the server's answers differ from responses.json; if that is meant, "
                         "record again and review the diff")
    print("%d responses are the same as recorded" % count)


if __name__ == "__main__":
    main()
