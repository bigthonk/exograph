"""Build a synthetic disagreement and record a measurement in a temporary home."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "gap-priority"))
import demo  # noqa: E402

DEPTH = demo.observation("question", "measurable: Is the depth at South berth on 2026-04-03 "
                         "at least 300 cm?")
BERTH = demo.observation("decision", "Choose berth " + demo.pointer("Checks", DEPTH))


def seed(root):
    packet = json.loads((HERE / "south.json").read_text())
    demo.seed(root)
    demo.note(root, "Logs", *packet["case"]["observations"].values())
    demo.note(root, "Checks", DEPTH)
    demo.note(root, "Choices", BERTH)
    return packet


def run(binary, root, packet, *identity):
    return subprocess.run(
        [sys.executable, "-IB", HERE / "derive.py", "--root", root, "--binary", binary,
         "--policy", HERE.parent / "decision-policy/policy.json",
         *(identity or ("--as", "person:reader"))],
        input=json.dumps(packet), capture_output=True, text=True, timeout=60,
        env=demo.environment(root))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as home:
        root = Path(home)
        packet = seed(root)
        demo.sync(args.binary, root)
        before = run(args.binary, root, packet)
        before.check_returncode()
        demo.note(root, "Checks", DEPTH, demo.answer(DEPTH, "no", day=3))
        demo.sync(args.binary, root)
        after = run(args.binary, root, packet)
        after.check_returncode()
        first, second = json.loads(before.stdout), json.loads(after.stdout)
        candidate, = first["candidates"]
        if second["candidates"] or second["resolved"][candidate["question_ref"]]["state"] != "no":
            sys.exit("Expected the depth question to be resolved by a recorded no.")
        print(json.dumps(dict(before=first, after=second), indent=2))
