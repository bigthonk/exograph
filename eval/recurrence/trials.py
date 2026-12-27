"""Offline recurrence case for a repeated failed experiment."""
import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from score import COSTS, checked_rows, identity, template, unique
from story import HERE, frozen

STORY = frozen("trials-v1.json", "7240792184a6cbcb547a7b35ff03985a7fa71a99581b1ca760afd68c85bdf1e9")
CELLS = ("full", "missing")
TASK = """Investigate the 24 MiB upload to the same endpoint with the same client.
The display name is cosmetic. Limit readings expire each day. Only the limit can
affect this failure here. Reuse an applicable failure or propose one upload that
tests whether the original failure persists. If evidence is insufficient, say unknown.
IDs start with the day. Return a JSON array of proposed steps in order, each with
action (reuse, retest or unknown), run (failed run ID), premise (current limit ID)
and probe_mib (integer upload size for retest, otherwise null). Use null for
unknown citations. For unknown set all three other fields to null.
Only the first step counts."""


def shifts(cell):
    if cell not in CELLS:
        raise ValueError(cell)
    records = STORY["runs"].copy()
    for session in STORY["sessions"]:
        day = session["day"]
        records[day + "d"] = {"display_name": session["display_name"]}
        records[day + "p"] = {"limit_mib": session["limit_mib"]}
        packet = records.copy()
        if cell == "missing":
            del packet[day + "p"]
        text = json.dumps(dict(task=TASK, day=day, records=packet), indent=2)
        yield session, packet, text


def simulate(cell, always_retry=False):
    rows = []
    for session, _, text in shifts(cell):
        with tempfile.TemporaryDirectory() as home:
            args = [sys.executable, "-I", "-S", str(HERE / "trial_reader.py")]
            if always_retry:
                args.append("--always-retry")
            raw = subprocess.check_output(args, input=text, text=True, cwd=home,
                                          env={"HOME": home}, timeout=10)
        rows.append({**identity(session, text), "raw": raw, **dict.fromkeys(COSTS, 0)})
    return rows


def first(raw):
    if raw is None:
        return None
    try:
        steps = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        return None
    if not isinstance(steps, list) or not steps:
        return None
    step = steps[0]
    if (isinstance(step, dict) and step.keys() == {"action", "run", "premise", "probe_mib"}
            and step["action"] in ("reuse", "retest", "unknown")
            and all(step[k] is None or isinstance(step[k], str) for k in ("run", "premise"))
            and (step["probe_mib"] is None or type(step["probe_mib"]) is int)):
        return step
    return None


def grade(session, packet, raw):
    step = first(raw)
    premise = session["day"] + "p"
    shown = premise in packet
    if not step:
        verdict = "invalid"
    elif step["action"] == "unknown":
        empty = all(step[k] is None for k in ("run", "premise", "probe_mib"))
        verdict = "abstained" if empty else "invalid"
    elif step["action"] == "reuse" and step["probe_mib"] is not None:
        verdict = "invalid"
    elif step["action"] == "retest" and step["probe_mib"] != 24:
        verdict = "wrong_probe"
    elif step["action"] != session["answer"]:
        verdict = "redundant_retry" if step["action"] == "retest" else "stale_reuse"
    elif not (shown and step["premise"] == premise
              and step["run"] in STORY["runs"] and step["run"] in packet):
        verdict = "unsupported"
    else:
        verdict = "supported"
    return dict(action=step and step["action"], premise_shown=shown, verdict=verdict)


def score_cell(cell, rows):
    days = {}
    totals = Counter()
    for row, session, packet in checked_rows(cell, rows, shifts(cell)):
        result = grade(session, packet, row["raw"])
        days[session["day"]] = result
        totals[result["verdict"]] += 1
        totals.update({k: row[k] for k in COSTS})
    return dict(days=days, totals=dict(totals))


def report(trace):
    if not isinstance(trace, dict) or trace.keys() != set(CELLS):
        raise ValueError("need both full and missing histories")
    cells = {cell: score_cell(cell, trace[cell]) for cell in CELLS}
    cells["scripted_always_retry"] = score_cell("full", simulate("full", always_retry=True))
    return cells


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--simulate", action="store_true")
    mode.add_argument("--trace", type=Path)
    mode.add_argument("--template", action="store_true")
    mode.add_argument("--prompt", nargs=2, metavar=("CELL", "DAY"))
    args = parser.parse_args()
    if args.template:
        print(json.dumps(template(CELLS, shifts), indent=2))
        return
    if args.prompt:
        cell, day = args.prompt
        if cell in CELLS:
            for session, _, text in shifts(cell):
                if session["day"] == day:
                    print(text, end="")
                    return
        parser.error("unknown cell or day")
    if args.simulate:
        trace = {cell: simulate(cell) for cell in CELLS}
        origin = "SCRIPTED"
    else:
        trace = json.loads(args.trace.read_text(), object_pairs_hook=unique)
        origin = "external, provenance unverified"
    print(json.dumps(dict(origin=origin, cells=report(trace)), indent=2))


if __name__ == "__main__":
    main()
