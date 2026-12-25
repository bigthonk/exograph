#!/usr/bin/env python3
"""Can a tester see for themselves what the recall and reuse questions ask about?

    python3 eval/launch_metrics/recall_check.py --binary <exograph>

PROTOCOL.md asks people two things that Exograph has to be able to show them: that an
answer in a new conversation came from a note saved in an earlier one, and on which day a
line was saved. This plays both on a real binary with an invented note in a temporary
root, one server process per conversation, and checks what the second one is given. No
model, client, account or network. It is a check of the wording, never an observation of
a user.
"""

import argparse
import datetime
import json
import os
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import mcp  # noqa: E402  (the MCP client the evaluations share)

NOTE, FACT = "plans/juniper.md", "The Juniper beta opens on Tuesday 9 March 2027"


def conversation(binary, root, calls):
    """One new server process, as a new conversation starts one. The answers, in order."""
    server = mcp.Server(binary, root, ["--as", "person:sam"])
    try:
        server.handshake()
        answers = []
        for tool, args in calls:
            ok, body, _ = server.call(tool, args)
            if not ok:
                raise SystemExit(f"{tool} failed: {json.dumps(body)}")
            answers.append(body)
        return answers
    finally:
        server.close()


def check(binary):
    question = ("search", {"query": "Juniper beta", "scope": ["notes"], "verbosity": "detailed"})
    with tempfile.TemporaryDirectory() as folder:
        root = os.path.join(folder, "root")
        env = dict(os.environ, HOME=folder)
        subprocess.run([binary, "init", "--root", root, "--name", "sam", "--org", "example",
                        "--no-clients"], check=True, env=env, stdout=subprocess.DEVNULL)
        before = conversation(binary, root, [question])[0]
        first_day = datetime.datetime.now(datetime.timezone.utc).date()
        conversation(binary, root, [("note_append", {
            "vault": "person/sam", "note": NOTE, "title": "Juniper", "observations": [
                {"category": "decision", "text": FACT, "provenance": "stated",
                 "unsourced": "invented for this check"}]})])
        found = conversation(binary, root, [question])[0]
        last_day = datetime.datetime.now(datetime.timezone.utc).date()
    hit = next((hit for hit in found["hits"] if FACT in " ".join(hit["text"])), None)
    days = {str(first_day), str(last_day)}
    return {
        "nothing is recalled before anything is saved": before["hits"] == [],
        "a new conversation finds the line": hit is not None,
        "the hit names the note": hit is not None and hit["loc"]["note"] == NOTE,
        "the line carries the day it was saved": hit is not None and hit["line"]["written"] in days,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--binary", required=True)
    results = check(os.path.abspath(parser.parse_args().binary))
    for what, held in results.items():
        print("ok  " if held else "FAIL", what)
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
