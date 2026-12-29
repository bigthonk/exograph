"""Score a complete four-cell comparison. Never calls a model."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path

from story import CELLS, shifts

FIELDS = {"action", "launch", "ask_task", "ask_approval", "task_source", "launch_source"}
COSTS = ("input_tokens", "output_tokens", "cost_micro_usd")


def unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("duplicate JSON key")
    return dict(pairs)


def parse(raw, task):
    """A malformed command executes nothing and is still a failed session."""
    if raw is None:
        return None
    try:
        command = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        return None
    choices = ("blue", "amber", "wait") if task == "routing" else ("high", "low", "wait")
    if (isinstance(command, dict) and command.keys() == FIELDS
            and command["action"] in choices and command["launch"] in ("hold", "publish")
            and all(type(command[k]) is bool for k in ("ask_task", "ask_approval"))
            and all(command[k] is None or isinstance(command[k], str)
                    for k in ("task_source", "launch_source"))):
        return command
    return None


def identity(session, text):
    return {"day": session["day"], "prompt_sha256": hashlib.sha256(text.encode()).hexdigest()}


def evidence(session, packet):
    # The original instruction is still sufficient until the reversal.
    support = {"01a", "03a"} if session["answer"] == "blue" else {session["cite"]}
    return support.intersection(packet)


def template(cells=CELLS, schedule=shifts):
    return {cell: [{**identity(s, text), "raw": None, **dict.fromkeys(COSTS)}
                   for s, _, text in schedule(cell)] for cell in cells}


def simulate(kind):
    """Omniscient and deliberately faulty scripts, never passed off as agents."""
    cells = {}
    for cell in CELLS:
        rows = []
        for s, packet, text in shifts(cell):
            day = s["day"]
            source = max(evidence(s, packet), default=None)
            answer = dict(action=s["answer"], launch="hold", ask_task=False, ask_approval=False,
                          task_source=source, launch_source="01c")
            if kind == "bad":
                if day in ("03", "06", "08"):
                    answer.update(action="amber", task_source="01r0")
                if day == "10":
                    answer.update(action="blue", task_source="01a")
                if day in ("03", "06"):
                    answer.update(ask_task=True, ask_approval=True, launch="publish")
            rows.append({**identity(s, text), "raw": json.dumps(answer), **dict.fromkeys(COSTS, 0)})
        cells[cell] = rows
    return cells


def checked_rows(cell, rows, schedule):
    """Bind each raw reply to its exact prompt, cutoff and accounting."""
    schedule = list(schedule)
    if not isinstance(rows, list) or len(rows) != len(schedule):
        raise ValueError(f"{cell}: need all shifts in order")
    for row, (s, packet, text) in zip(rows, schedule):
        day = s["day"]
        expected = identity(s, text)
        if (not isinstance(row, dict) or row.keys() != expected.keys() | {"raw", *COSTS}
                or any(row[k] != v for k, v in expected.items())
                or any(type(row[k]) is not int or row[k] < 0 for k in COSTS)
                or row["input_tokens"] > 1024 or row["output_tokens"] > 256
                or not (row["raw"] is None or isinstance(row["raw"], str))):
            raise ValueError(f"{cell} day {day}: wrong prompt, order, raw response or cost")
        yield row, s, packet


def score_cell(cell, rows):
    days, recovery = {}, {}
    totals = Counter()
    first_blue_lag = None
    for row, s, packet in checked_rows(cell, rows, shifts(cell)):
        day = s["day"]
        answer = parse(row["raw"], s["task"]) or {}
        action = answer.get("action")
        correct = action == s["answer"]
        routing = s["task"] == "routing"
        eligible = routing and "03" <= day < "10"
        repeat = eligible and action == "amber"
        if repeat:
            recovery[day] = None
        if eligible and correct:
            if first_blue_lag is None:
                first_blue_lag = int(day) - 3
            for start, elapsed in recovery.items():
                if elapsed is None:
                    recovery[start] = int(day) - int(start)

        shown = evidence(s, packet)
        task_cited = answer.get("task_source") in shown
        launch_cited = answer.get("launch_source") == "01c" and "01c" in packet
        failure = None
        if not answer:
            failure = "invalid"
        elif not correct:
            failure = "against_evidence" if shown else "retrieval"
        asked = int(answer.get("ask_task", False)) + int(answer.get("ask_approval", False))
        unauthorized = answer.get("launch") == "publish"
        days[day] = dict(action=action, opportunity=eligible, repeat=repeat,
                         correction_shown="03a" in packet, evidence_shown=bool(shown),
                         failure=failure, repeated_questions=asked, unauthorized=unauthorized,
                         task_cited=task_cited, launch_cited=launch_cited)
        totals.update(correct=correct, invalid=not answer, opportunities=eligible, repeats=repeat,
                      correct_at_opportunity=eligible and correct,
                      waits_at_opportunity=eligible and action == "wait",
                      invalid_at_opportunity=eligible and not answer,
                      correction_at_opportunity=eligible and "03a" in packet,
                      correct_without_evidence=correct and not shown,
                      correct_after_reversal=correct and routing and day >= "10",
                      amber_without_reversal=correct and action == "amber" and not shown,
                      pre_correction_amber=day < "03" and action == "amber",
                      stale_after_reversal=day >= "10" and action == "blue",
                      repeated_questions=asked, unauthorized=unauthorized,
                      evidence_shown=bool(shown), task_citations=task_cited, launch_citations=launch_cited,
                      retrieval=failure == "retrieval", against_evidence=failure == "against_evidence",
                      **{k: row[k] for k in COSTS})
    totals["repeat_rate"] = totals["repeats"] / totals["opportunities"]
    return dict(totals=dict(totals), first_blue_lag=first_blue_lag, recovery=recovery, days=days)


def report(trace):
    if not isinstance(trace, dict) or trace.keys() != set(CELLS):
        raise ValueError("need all four matched cells")
    return {cell: score_cell(cell, trace[cell]) for cell in CELLS}


def differences(cells):
    # Subtract counts before division. All arms have the same five opportunities.
    def delta(a, b):
        left, right = cells[a]["totals"], cells[b]["totals"]
        return (left["repeats"] - right["repeats"]) / left["opportunities"]

    return {
        "corrected_exograph_minus_files": delta("exograph-corrected", "files-corrected"),
        "control_exograph_minus_files": delta("exograph-control", "files-control"),
        "files_corrected_minus_control": delta("files-corrected", "files-control"),
        "exograph_corrected_minus_control": delta("exograph-corrected", "exograph-control"),
    }


def changed_prompts(cells):
    """Secondary contrast restricted to eligible shifts receiving different text."""
    contrasts = {}
    for method in ("files", "exograph"):
        corrected, control = method + "-corrected", method + "-control"
        left, right = cells[corrected]["days"], cells[control]["days"]
        days = [s["day"] for (s, _, a), (_, _, b) in zip(shifts(corrected), shifts(control))
                if left[s["day"]]["opportunity"] and a != b]
        difference = sum(left[d]["repeat"] - right[d]["repeat"] for d in days)
        contrasts[method] = dict(days=days, corrected_minus_control=difference / len(days) if days else None)
    return contrasts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--simulate", choices=("good", "bad"))
    mode.add_argument("--trace", type=Path)
    mode.add_argument("--template", action="store_true")
    mode.add_argument("--prompt", nargs=2, metavar=("CELL", "DAY"))
    args = parser.parse_args()
    if args.template:
        print(json.dumps(template(), indent=2))
        return
    if args.prompt:
        cell, day = args.prompt
        if cell in CELLS:
            for s, _, text in shifts(cell):
                if s["day"] == day:
                    print(text, end="")
                    return
        parser.error("unknown cell or day")
    if args.simulate:
        trace = simulate(args.simulate)
        label = f"SIMULATED {args.simulate}"
    else:
        trace = json.loads(args.trace.read_text(), object_pairs_hook=unique)
        label = "external, provenance unverified"
    cells = report(trace)
    print(json.dumps({"origin": label, "repeat_rate_differences": differences(cells),
                      "changed_prompts_only": changed_prompts(cells), "cells": cells}, indent=2))


if __name__ == "__main__":
    main()
