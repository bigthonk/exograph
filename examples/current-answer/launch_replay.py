#!/usr/bin/env python3
"""Runs the client on the launch handoff that the memory demo replays.

    python3 examples/current-answer/launch_replay.py --binary target/release/exograph

demo/memory/replay-v1.json gives the writes and the expected answers, with the correction
and without it. Each event is written with note_append by its own actor, and the reader
asks. The writes are stamped today, so this runs on a live server and is not recorded.
"""

import argparse
import datetime
import json
import os
import subprocess
import sys
import tempfile

from current_answer import current_answer
from tool_client import Session

REPLAY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "demo", "memory", "replay-v1.json")
CONFIG = """schema = 2
organisation = "larch"

[people.alice]

[agents.scout]
kind = "ai"
owner = "person:alice"

[agents.relay]
kind = "ai"
owner = "person:alice"
"""


def identity(actor, owner):
    return ["--as", actor] + ([] if actor == owner else ["--for", owner])


def write(binary, root, replay, correction):
    """Writes the root and its events, and gives each line's id in the replay by its id, vault and note in a receipt."""
    source = os.path.join(root, "vaults", replay["vault"], replay["source"]["note"])
    os.makedirs(os.path.dirname(source))
    with open(source, "w", encoding="utf-8") as f:
        f.write(replay["source"]["text"])
    with open(os.path.join(root, "exograph.toml"), "w", encoding="utf-8") as f:
        f.write(CONFIG)
    ids, checksum = {}, None
    for event in replay["events"]:
        if event.get("supersedes") and not correction:
            continue
        line = {k: event[k] for k in ("category", "text", "provenance", "sources", "unsourced") if k in event}
        if event.get("supersedes"):
            line["text"] += " [[%s#^%s]]" % (replay["title"], ids[event["supersedes"]])
        args = {"vault": replay["vault"], "note": replay["note"], "observations": [line],
                **({"expected_checksum": checksum} if checksum else {"title": replay["title"]})}
        done = subprocess.run([binary, "call", "--root", root, *identity(event["actor"], replay["owner"]),
                               "note_append", json.dumps(args)],
                              check=True, stdout=subprocess.PIPE, encoding="utf-8")
        body = json.loads(done.stdout)
        checksum, ids[event["id"]] = body["checksum"], body["written"][0]["line_id"]
    vault, note = replay["vault"], replay["note"]
    return {("%s:%s#^%s" % (vault, note, line_id), vault, note): name for name, line_id in ids.items()}


def ask(binary, replay, correction):
    with tempfile.TemporaryDirectory() as root:
        names = write(binary, root, replay, correction)
        subprocess.run([binary, "sync", "--root", root, "--no-fetch"], check=True, stdout=subprocess.DEVNULL)
        with Session(binary, root, identity(replay["reader"], replay["owner"])) as session:
            answer = current_answer(session, "launch", datetime.date.today().isoformat(), settle=0)
    lists = {name: [names[x["id"], x["vault"], x["note"]] for x in answer[name]]
             for name in ("current", "previous", "upcoming", "unconfirmed", "undated")}
    return {"state": answer["state"], **lists}


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--binary", required=True)
    binary = os.path.abspath(parser.parse_args().binary)
    with open(REPLAY, encoding="utf-8") as f:
        replay = json.load(f)
    for key, correction in (("handoff", True), ("without_correction", False)):
        want = replay["expected"][key]
        want = {"state": "current", "current": [want["current"]], "previous": want["history"],
                "upcoming": [], "unconfirmed": want["unconfirmed"], "undated": []}
        got = ask(binary, replay, correction)
        if got != want:
            sys.exit("launch_replay: %s: got %s, expected %s" % (key, got, want))
        print("%s: %s" % (key, got))


if __name__ == "__main__":
    main()
