#!/usr/bin/env python3
"""Can a fresh session distinguish an open dispute from an explicit replacement?"""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from fixtures import seed

HERE = Path(__file__).resolve().parent


def environment(home):
    """Preserve runtime lookup and locale without passing credentials or user config."""
    keep = ("PATH", "SYSTEMROOT", "LANG", "LC_ALL", "LC_CTYPE", "LD_LIBRARY_PATH",
            "DYLD_LIBRARY_PATH", "DYLD_FALLBACK_LIBRARY_PATH")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    return dict(env, HOME=home, TMPDIR=home, TMP=home, TEMP=home)


def ask(binary, root, topics):
    with tempfile.TemporaryDirectory() as home:
        result = subprocess.check_output(
            [sys.executable, HERE / "reader.py", binary, root],
            input=json.dumps(list(topics)), text=True, timeout=90, env=environment(home))
    return json.loads(result)


def check(want, got, path):
    """Name the first bad field, including missing or extra occurrences."""
    if isinstance(want, dict) and isinstance(got, dict):
        if want.keys() != got.keys():
            raise AssertionError(f"{path}: different fields {want.keys() ^ got.keys()}")
        for name, value in want.items():
            check(value, got[name], f"{path}.{name}")
    elif isinstance(want, list) and isinstance(got, list):
        if len(want) != len(got):
            raise AssertionError(f"{path}: expected {len(want)} items, got {len(got)}")
        for i, (a, b) in enumerate(zip(want, got)):
            check(a, b, f"{path}[{i}]")
    elif type(want) is not type(got) or want != got:
        raise AssertionError(f"{path}: expected {want!r}, got {got!r}")


def evaluate(binary, root, names=None):
    expected = seed(root, names)
    for phase in ("initial", "rebuilt"):
        if phase == "rebuilt":
            shutil.rmtree(root / "index")
        with tempfile.TemporaryDirectory() as home:
            sync = subprocess.check_output([binary, "sync", "--root", root, "--no-fetch"],
                                           timeout=60, env=environment(home))
        check(True, json.loads(sync)["ok"], "sync")
        result = ask(binary, root, expected)
        check(expected, result["answers"], phase)
        if phase == "initial":
            first = result
        else:
            check(first, result, "replay")
    return first


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=HERE.parents[1] / "target/release/exograph")
    parser.add_argument("--out", type=Path, help="write the scored answers and MCP calls as JSON")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="disagreement-") as directory:
        result = evaluate(args.binary.resolve(), Path(directory))
    for topic, answer in result["answers"].items():
        print(topic, answer["status"])
        for group in ("current", "reviews", "previous"):
            for row in answer[group]:
                loc = row["loc"]
                print(f"  {group} {loc['vault']}/{loc['note']}:{loc['lines'][0]} "
                      f"#{loc['line_id']} {row['quote']}")
                print(f"    {row['author']['actor']} cites {row['source']['note']} {row['message']}")
    if args.out:
        args.out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(f"PASS ({len(result['answers'])} cases, {len(result['calls'])} calls, identical after rebuild)")


if __name__ == "__main__":
    main()
