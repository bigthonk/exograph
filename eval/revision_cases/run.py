#!/usr/bin/env python3
"""Run the offline oracle against positive and negative examples."""

import argparse
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from check import unique

HERE = Path(__file__).resolve().parent
# Pin the entire input independently of the expected answer, including the
# wiki links, denied twin and later edit. Ignore whitespace and key order.
HALL_V1 = "4a084a19bbbe836a67f12fe143a31dd544de56e3573d70b13ffbc07d7c49b5a6"


def mutations(good):
    bad = deepcopy(good)
    bad["before"]["pages"][0]["candidate"]["revision"] = "seats-2"
    yield "later-edit", bad, "before.pages[0].candidate.revision"

    bad = deepcopy(good)
    bad["before"]["through"] = 6
    yield "post-change", bad, "before.through"

    bad = deepcopy(good)
    bad["before"]["pages"][1]["paths"][0][-1][-1] = "garage-note-1"
    yield "denied-hop", bad, "before.pages[1].paths"

    bad = deepcopy(good)
    bad["reviews"][0]["evidence"] = "garage-1"
    yield "denied-evidence", bad, "reviews[0].evidence"

    bad = deepcopy(good)
    del bad["before"]["pages"][1]
    yield "missing-page", bad, "before.pages length"

    bad = deepcopy(good)
    bad["before"]["pages"][-1]["next"] = "p5"
    yield "unfinished", bad, "before.pages[3].next"

    bad = deepcopy(good)
    bad["before"]["pages"][2]["paths"][0][0][1] = "src"
    yield "served-as-citation", bad, "before.pages[2].paths"

    bad = deepcopy(good)
    bad["reviews"][1]["candidate"] = "tickets-1"
    yield "inspection-verdict", bad, "reviews[1].candidate"

    bad = deepcopy(good)
    bad["reviews"][0]["provenance"] = "independently-verified"
    yield "wrong-provenance", bad, "reviews[0].provenance"

    bad = deepcopy(good)
    bad["case"]["project"] = "another-fair"
    yield "other-project", bad, "case.project"

    bad = deepcopy(good)
    bad["before"]["pages"][0]["verdict"] = "revise"
    yield "future-label", bad, "before.pages[0] fields"

    bad = deepcopy(good)
    bad["version"] = True
    yield "wrong-type", bad, "version"


def load_case():
    case = json.loads((HERE / "hall.json").read_text(encoding="utf-8"), object_pairs_hook=unique)
    canonical = json.dumps(case, sort_keys=True, separators=(",", ":"))
    if sha256(canonical.encode()).hexdigest() != HALL_V1:
        sys.exit("FAIL hall-before-v1 input changed")
    return case


def main():
    good = json.loads((HERE / "passing.json").read_text(encoding="utf-8"), object_pairs_hook=unique)
    case = load_case()
    actions = [{k: review[k] for k in ("candidate", "verdict", "evidence")}
               for review in good["reviews"]]
    if actions != case["reviews"] or good["inspected"] != [case["inspect"]]:
        sys.exit("FAIL review script disagrees with example")
    examples = {name: (json.dumps(bad), reason) for name, bad, reason in mutations(good)}
    examples["duplicate"] = ('{"version":1,' + json.dumps(good)[1:], "duplicate key")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--emit", choices=examples, help="print one failing artifact instead")
    args = parser.parse_args()
    if args.emit:
        print(examples[args.emit][0])
        return

    with tempfile.TemporaryDirectory() as home:
        for name, (raw, reason) in {"passing": (json.dumps(good), None), **examples}.items():
            artifact = Path(home) / "answer.json"
            artifact.write_text(raw, encoding="utf-8")
            result = subprocess.run([sys.executable, HERE / "check.py", artifact],
                                    env=dict(os.environ, HOME=home), capture_output=True,
                                    text=True, timeout=10)
            if reason is None:
                if result.returncode or not result.stdout.startswith("PASS "):
                    sys.exit("FAIL passing example")
            elif result.returncode != 1 or reason not in result.stderr:
                sys.exit(f"FAIL unexpected result for {name}")
            print(name, (result.stdout or result.stderr).strip())
    print(f"PASS clean replay and {len(examples)} expected failures")


if __name__ == "__main__":
    main()
