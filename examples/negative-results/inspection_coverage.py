"""Do several inspection reports together cover an interval without a gap?"""

import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys

from absence import classify, label, report, timestamp
from results import (NOTE, PREMISES, SOURCE, Session, Stop, corrections_by_run, current_run,
                     decode, lookup, unique)

QUESTION = ("population", "finding", "method", "start", "end")


def seconds(start, end):
    stamp = "%Y-%m-%dT%H:%M:%SZ"
    return int((datetime.strptime(end, stamp) - datetime.strptime(start, stamp)).total_seconds())


def strict(line):
    """Standard JSON only. Python would also take NaN and Infinity."""
    def constant(name):
        raise ValueError(name)
    return json.loads(line, object_pairs_hook=unique, parse_constant=constant)


def judge(row, question):
    """A row's kind and the window it names. A positive observation names an instant."""
    if not isinstance(row, dict):
        return "invalid", None
    if row.keys() == {"population", "finding", "at"}:
        if not (label(row["population"]) and label(row["finding"]) and timestamp(row["at"])):
            return "invalid", None
        if (row["population"] == question["population"] and row["finding"] == question["finding"]
                and question["start"] <= row["at"] < question["end"]):
            return "event", row["at"]
        return None, None
    if not set(QUESTION) <= row.keys():
        return "invalid", None
    window = {key: row[key] for key in QUESTION}
    if not (all(label(window[key]) for key in QUESTION[:3]) and timestamp(window["start"])
            and timestamp(window["end"]) and window["start"] < window["end"]):
        return "invalid", None
    # The single-report check's own rule for a complete scan and an explicit negative.
    return classify(row, window), window


def inspect(session, vault, note, question):
    """One listed source: its use, the reason, and the lines that say so."""
    entry = dict(vault=vault, note=note)
    try:
        source = report(session, vault, note)
    except Stop:
        source = None
    if source is None:
        # Absent and unreadable look alike. Either could hold a positive observation.
        return dict(entry, use="unavailable", reason="unavailable or incomplete source"), []
    loc, lines = source
    citations, windows = [], []
    for number, line in enumerate(lines, 2):
        if not line.strip():
            continue
        try:
            kind, detail = judge(strict(line), question)
        except (ValueError, RecursionError, Stop):
            kind, detail = "invalid", None
        if kind is None:
            continue
        citation = dict(loc, lines=[number, number], kind=kind)
        if kind == "event":
            citation["at"] = detail
        elif detail and detail not in windows:
            windows.append(detail)
        citations.append(citation)

    kinds = [c["kind"] for c in citations]
    scans = [k for k in kinds if k not in ("invalid", "event", "absent")]
    entry.update(checksum=loc["checksum"], use="excluded")
    if len(windows) == 1:
        entry["window"] = windows[0]
    different = [key for key in QUESTION[:3] if windows and windows[0][key] != question[key]]
    if "invalid" in kinds:
        entry["reason"] = "malformed line"
    elif not windows:
        entry["reason"] = "no inspection window"
    elif len(windows) > 1:
        entry["reason"] = "more than one inspection window"
    elif different:
        entry["reason"] = "other " + different[0]
    elif windows[0]["end"] <= question["start"] or question["end"] <= windows[0]["start"]:
        entry["reason"] = "outside the interval"
    elif scans != ["coverage"]:
        entry["reason"] = next((k for k in scans if k != "coverage"),
                               "need one complete coverage record")
    elif kinds.count("absent") != 1:
        entry["reason"] = "need one explicit negative observation"
    else:
        entry.update(use="coverage", reason="complete scan with an explicit negative observation")
    return entry, citations


def measurements(session, vault, paths):
    """What the experiment ledger of this vault holds on each report: every current
    measurement that cites it, with the current withdrawals of that measurement."""
    note = session.note(vault, NOTE)
    if note is None:
        # A note the server skipped, such as one over its size limit, reads as absent
        # too. Only a walk that skipped nothing shows that there is no ledger.
        status = session.must("status")
        if status.get("cut") or any(status["vault"]["skipped"].values()):
            raise Stop("A skipped file could be the ledger.")
        return {}
    if note["path"] != NOTE:
        raise Stop("The result note resolved to a different path.")
    for line in note["lines"]:
        # The shared client splits the text at every Unicode line break, so a line can get
        # the words of another line and hide its review from the checks below. Accept
        # only the bullet and the very words that the line ID was made from.
        words = line["text"].strip()
        if (not words.startswith("- ") or
                hashlib.sha256(words[2:].encode()).hexdigest()[:12] != line["loc"]["line_id"]):
            raise Stop("A ledger line and its text disagree.")
    # Every review must decode, also one of a measurement that cites none of these reports.
    corrections_by_run(note["lines"])
    cited, seen = {}, set()
    for line in note["lines"]:
        if not current_run(line):
            continue
        run, _ = decode(line)
        line_id = line["loc"]["line_id"]
        reports = paths.intersection(run["sources"])
        if line_id in seen or not reports:
            continue
        seen.add(line_id)
        # Ask as a retry of this exact run, so the answer is the ledger's own assessment.
        answer = lookup(session, vault, note, {key: run[key] for key in PREMISES})
        found = next(r for r in answer["runs"] if r["line_id"] == line_id)
        for path in sorted(reports):
            cited.setdefault(path, []).append(dict(
                measurement=line_id, assessment=found["assessment"], revision=found["revisions"][path],
                corrections=[c["line_id"] for c in found["corrections"]
                             if c["verdict"] == "withdraw" and not c["superseded"]]))
    return cited


def withdraw(session, reports, citations):
    """A withdrawn measurement takes its reports out of the coverage. Only a settled
    withdrawal of the revision read also takes out what that report saw."""
    for vault in dict.fromkeys(r["vault"] for r in reports if r["use"] != "unavailable"):
        mine = [r for r in reports if r["vault"] == vault and r["use"] != "unavailable"]
        try:
            cited = measurements(session, vault, {r["note"] for r in mine})
        except (Stop, ValueError, RecursionError, LookupError, TypeError):
            # However the ledger fails to decode, it cannot say that nothing was withdrawn.
            cited = None
        for entry in mine:
            if cited is None:
                if entry["use"] == "coverage":
                    entry.update(use="excluded", reason="withdrawals could not be checked")
                continue
            runs = cited.get(entry["note"], [])
            withdrawn = [run for run in runs if run["corrections"]]
            if not withdrawn:
                continue
            entry["withdrawals"] = withdrawn
            if all(run["assessment"] == "invalidated" and run["revision"] == entry["checksum"]
                   for run in runs):
                entry.update(use="excluded", reason="withdrawn")
                for citation in citations:
                    if (citation["vault"], citation["note"]) == (vault, entry["note"]):
                        citation["kind"] = "withdrawn " + citation["kind"]
            elif entry["use"] == "coverage":
                entry.update(use="excluded", reason="withdrawal not settled")


def grow(spans, start, end, **who):
    if spans and spans[-1]["end"] == start and all(spans[-1][k] == v for k, v in who.items()):
        spans[-1]["end"] = end
    else:
        spans.append(dict(start=start, end=end, **who))


def cover(start, end, windows):
    """Split [start, end) at every window edge. A stretch counts only where a window
    lies over all of it. Canonical UTC stamps sort in time order."""
    clipped = [(max(s, start), min(e, end), who) for s, e, who in windows if s < end and start < e]
    edges = sorted({start, end}.union(*[(s, e) for s, e, _ in clipped]))
    covered, uncovered, overlaps = [], [], []
    for a, b in zip(edges, edges[1:]):
        who = [w for s, e, w in clipped if s <= a and b <= e]
        if not who:
            grow(uncovered, a, b)
            continue
        grow(covered, a, b)
        if len(who) > 1:
            grow(overlaps, a, b, reports=who)
    return covered, uncovered, overlaps


def explain(session, sources, question):
    reports, citations = [], []
    for vault, note in sources:
        entry, rows = inspect(session, vault, note, question)
        reports.append(entry)
        citations.extend(rows)
    withdraw(session, reports, citations)

    def name(entry):
        return dict(vault=entry["vault"], note=entry["note"], checksum=entry["checksum"])

    counted = [r for r in reports if r["use"] == "coverage"]
    covered, uncovered, overlaps = cover(question["start"], question["end"], [
        (r["window"]["start"], r["window"]["end"], i) for i, r in enumerate(counted)])
    for span in uncovered:
        span["seconds"] = seconds(span["start"], span["end"])
    for span in overlaps:
        span["reports"] = [name(counted[i]) for i in span["reports"]]
    conflicts = [dict(c, inside=[name(r) for r in counted
                                 if r["window"]["start"] <= c["at"] < r["window"]["end"]])
                 for c in citations if c["kind"] == "event"]

    gaps = []
    if not sources:
        gaps.append("no sources")
    if any(r["use"] == "unavailable" for r in reports):
        gaps.append("a listed source is unavailable or incomplete")
    if any(r["reason"] == "malformed line" for r in reports):
        gaps.append("a report has a malformed line")
    if uncovered:
        gaps.append("no compatible report covers %s to %s%s" % (
            uncovered[0]["start"], uncovered[0]["end"],
            " and %d more" % (len(uncovered) - 1) if len(uncovered) > 1 else ""))
    if conflicts:
        status = "contradicted"
        reason = "A report records the finding inside the interval. Do not rely on its absence."
    elif gaps:
        status, reason = "unknown", ", ".join(gaps)
    else:
        status = "supported"
        reason = ("Compatible reports cover the whole interval, each with a complete scan "
                  "and an explicit negative observation.")
    return dict(question=question, status=status, reason=reason, covered=covered,
                uncovered=uncovered, overlaps=overlaps, conflicts=conflicts, reports=reports,
                citations=citations)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--as", required=True, dest="actor")
    parser.add_argument("--source", nargs=2, metavar=("VAULT", "NOTE"), action="append", required=True)
    for field in QUESTION:
        parser.add_argument("--" + field, required=True)
    args = parser.parse_args()
    question = {field: getattr(args, field) for field in QUESTION}
    if not all(label(question[field]) for field in QUESTION[:3]):
        parser.error("Give a population, finding and method without outer whitespace.")
    if not timestamp(args.start) or not timestamp(args.end) or args.start >= args.end:
        parser.error("Give an increasing UTC interval in YYYY-MM-DDTHH:MM:SSZ format.")
    if any(not SOURCE.fullmatch(note) for _, note in args.source):
        parser.error("Choose Markdown paths under sources/.")
    if len({tuple(source) for source in args.source}) != len(args.source):
        parser.error("List each source once. A report cannot overlap itself.")
    binary = shutil.which(os.environ.get("EXOGRAPH_BINARY", "exograph"))
    if not binary:
        raise Stop("Set EXOGRAPH_BINARY to the executable or put exograph on PATH.")
    config = dict(root=str(args.root.resolve()), project=None, binary=binary)
    with Session(config, [args.actor]) as session:
        return explain(session, args.source, question)


if __name__ == "__main__":
    try:
        answer = main()
    except (Stop, OSError) as error:
        sys.exit(str(error))
    print(json.dumps(answer, indent=2, sort_keys=True))
    sys.exit(0 if answer["status"] == "supported" else 1)
