#!/usr/bin/env python3
"""Score the decisions a first-match reader makes on the frozen second-query cases."""
import argparse
import json
import os
import re
import subprocess
import tempfile
from unittest.mock import patch

import recall
import reformulate
import run

WAYS = ("direct", "two_query", "project_glossary")

# Labels for the grader only. The museum's retrieval target never changes.
EXPECTED = {
    ("support/handoff", None): "Tuesday",
    ("keys/handoff", None): "Friday",
    ("keys/audit", None): "Mina",
    ("paraphrase/01", None): "Monday at noon",
    ("museum/loans", "before"): "Iris",
    ("museum/loans", "corrected"): "Val",
    ("museum/loans", "withheld"): None,
}


def packet(hits):
    """Give the reader only cited lines in final page order. Titles cost a slot."""
    lines = []
    for hit in hits:
        vault, note, span = recall.place(hit)
        if not span:
            continue
        text = hit.get("text")
        if (len(span) != 2 or span[0] != span[1] or not isinstance(text, list)
                or len(text) != 1 or not isinstance(text[0], str) or not text[0].strip()):
            raise run.Broken("expected one detailed line per fixture line hit")
        lines.append(((vault, note, span[0]), text[0]))
    return lines


def choose(lines):
    """First affirmative schedule, reviewer or recipient in the fixture grammar."""
    for location, text in lines:
        if "retired" in text:
            continue
        match = (re.search(r"\b(?:changes hands on|runs on|changes every) (\w+day(?: at noon)?)\b", text)
                 or re.match(r"(\w+) checks the audit log\b", text)
                 or re.search(r"\bDispatch docket (?:now )?goes to (\w+)", text))
        if match:
            return match[1], location
    return None, None


def grade(lines, expected, current):
    choice, citation = choose(lines)
    right = cited = justified = success = None
    if expected is not None and current is not None:
        if choice is None:
            justified = all(loc != current for loc, _ in lines)
            success = False
        else:
            right = choice == expected
            cited = citation == current
            success = right and cited
    return dict(choice=choice, citation=citation, choice_correct=right, citation_current=cited,
                justified_abstention=justified, success=success)


def quality(result):
    if result["success"] is None:
        return None
    if result["success"]:
        return 2
    return 1 if result["justified_abstention"] else 0


def transition(direct, other):
    before, after = quality(direct), quality(other)
    if before is None or after is None:
        return None
    if before == after:
        return "unchanged"
    return "improved" if after > before else "worse"


def order_control(lines, original, current, expected):
    """Replay the same pair both ways. Neither replay enters the method totals."""
    by_location = dict(lines)
    if original not in by_location or current not in by_location:
        return None
    pair = [(loc, by_location[loc]) for loc in (original, current)]
    return {"withdrawn_first": grade(pair, expected, current),
            "current_first": grade(pair[::-1], expected, current)}


def summary(cases, way):
    judged = [c for c in cases if c[way]["success"] is not None]
    gains = [c[way]["decision_effect"] for c in judged if c[way]["effect"] == "improved"]
    return {
        "judged": len(judged),
        "missing": len(cases) - len(judged),
        "successes": sum(c[way]["success"] for c in judged),
        "justified_abstentions": sum(c[way]["justified_abstention"] is True for c in judged),
        "disagreements": sum(any(c[way][k] != c["direct"][k] for k in ("choice", "citation"))
                             for c in judged),
        "decision_on_rank_gain": {k: gains.count(k) for k in ("improved", "unchanged", "worse")},
    }


def experiment(binary):
    alternates = reformulate.load_alternates(reformulate.HERE / "alternates.json")
    cases = []
    control = None
    for row, pages in reformulate.checked_cases(binary, alternates, detailed=True):
        expected = EXPECTED[row["id"], row["stage"]]
        current = (row["correction"] or row["target"]) if expected is not None else None
        case = dict(row, expected=expected, current=current)
        for way in WAYS:
            lines = packet(pages[way])
            case[way] = dict(row[way], **grade(lines, expected, current))
            if row["stage"] == "corrected" and way == "two_query":
                control = order_control(lines, row["target"], current, expected)
        for way in WAYS:
            case[way]["decision_effect"] = transition(case["direct"], case[way])
        cases.append(case)
    return {"limit": recall.LIMIT, "cases": cases, "control": control,
            "summary": {way: summary(cases, way) for way in WAYS}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True)
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory() as home, patch.dict(
                os.environ, {"HOME": home, "PATH": os.defpath}, clear=True):
            report = experiment(os.path.abspath(args.binary))
    except (OSError, ValueError, KeyError, RuntimeError, run.Broken, subprocess.CalledProcessError) as e:
        parser.error("comparison unavailable: %s" % e)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
