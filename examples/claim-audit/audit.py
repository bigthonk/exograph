"""Review a report's certainty or compare two explicitly linked handoffs."""

import argparse
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "reproduction-check"))
import check  # noqa: E402

LEVELS = ("hunch", "inferred", "confirmed")
MAX_RECORDS = 128
UNREADABLE = {}  # Stands for a selected note that could not be read whole.
RELIES, REPLACED, MENTION = "explicit reliance", "independent replacement", "mention"


def valid(row, decision):
    if not isinstance(row, dict):
        return False
    fields = {"id", "claim", "text"}
    if decision:
        fields.add("decided_by")
        if not check.label(row.get("decided_by")) or not row["decided_by"].startswith("person:"):
            return False
        if not check.label(row["decided_by"][7:]):
            return False
    else:
        fields.add("certainty")
        if row.get("certainty") not in LEVELS:
            return False
        if "run" in row:
            fields.add("run")
        if "change" in row:
            if "derived_from" not in row or row["change"] not in ("inference", "correction"):
                return False
            fields.add("change")
    if not all(check.label(row.get(k)) for k in fields):
        return False
    if decision or "derived_from" in row:
        fields.add("derived_from")
        ref = row.get("derived_from")
        if not isinstance(ref, list) or len(ref) != 3 or not all(map(check.label, ref)):
            return False
    return set(row) == fields


def source(server, vault, note, heading):
    """Check a complete source note before exposing even one of its records."""
    if (not note.startswith("sources/") or "\\" in note
            or any(part in ("", ".", "..") for part in note.split("/"))):
        raise ValueError("expected source note")
    target = dict(vault=vault, note=note)
    body = check.why.page(server, "read", dict(target, max_lines=2000))
    text = body["text"]
    loc = dict(target, checksum="sha256:" + hashlib.sha256(text.encode()).hexdigest())
    if body["truncated"] or any(body["loc"].get(k) != v for k, v in loc.items()):
        raise ValueError("incomplete source")
    lines = text.split("\n")
    if lines[0].rstrip("\r") != heading:
        raise ValueError("unexpected note")
    entries = []
    for number, line in enumerate(lines[1:], 2):
        if line.strip():
            row = json.loads(line, object_pairs_hook=check.unique_object)
            if not isinstance(row, dict) or "loc" in row:
                raise ValueError("invalid record")
            entries.append((row, dict(loc, lines=[number, number])))
    return entries


def read(server, vault, note, decision):
    rows = {}
    for row, loc in source(server, vault, note, "# Decisions" if decision else "# Claims"):
        if not valid(row, decision) or row["id"] in rows:
            raise ValueError("invalid or duplicate record")
        rows[row["id"]] = dict(row, loc=loc)
    return rows


def load(server, notes, target, decision):
    if target not in notes:
        try:
            notes[target] = read(server, *target, decision)
        except (check.why.CannotInspect, ValueError, RecursionError):
            notes[target] = UNREADABLE
    return notes[target]


def chain(server, tip, claims, decisions, notes):
    """Only open named sources on the walk, under the original identity."""
    seen = set()
    path = []
    while True:
        vault, note, key = tip
        target = vault, note
        if tip in seen:
            return path, "cycle"
        if len(path) == MAX_RECORDS:
            return path, "record limit"
        seen.add(tip)
        if (target in claims) == (target in decisions):
            return path, "source outside selection or ambiguous role"
        row = load(server, notes, target, target in decisions).get(key)
        if not row or (path and row["claim"] != path[-1]["claim"]):
            return path, "unavailable record"
        path.append({k: v for k, v in row.items() if k != "derived_from"})
        if "derived_from" not in row:
            return path, None
        tip = tuple(row["derived_from"])


def receipt_for(entries):
    if not entries:
        return None
    first = entries[0]["record"]
    if any(check.measurement(e["record"]) != check.measurement(first) for e in entries[1:]):
        return None
    return entries[0]


def measurement(step, entries, used, gap, complete):
    receipt = receipt_for(entries)
    if not receipt:
        return "unresolved measurement"
    step["receipt"] = receipt
    if step["run"] in used:
        return "repeated measurement"
    if receipt["record"]["result"] != "pass":
        return "non-passing measurement"
    if not complete:
        return "unresolved measurement"
    return "unknown prior use" if gap else "new passing measurement"


def inspect(server, tip, claims, decisions, runs):
    path, gap = chain(server, tuple(tip), set(map(tuple, claims)), set(map(tuple, decisions)), {})
    return review(path, gap, *check.collect(server, runs, True))


def review(path, gap, receipts, complete):
    path.reverse()
    gaps = [gap] if gap else []
    if not complete:
        gaps.append("incomplete execution notes")
    matching = [r for r in receipts if path and r["record"]["claim"] == path[0]["claim"]]
    by_run = check.index(matching, "run")
    candidates = []
    used = set()
    previous = None
    for step in path:
        if "decided_by" in step:
            step["kind"] = "operational choice"
            continue  # A choice leaves the certainty of its premise alone.

        step["kind"] = step.get("change", "copy" if previous or gap else "origin")
        if "run" in step:
            run = step["run"]
            step["kind"] = measurement(step, by_run.get(run), used, gap, complete)
            if step["kind"] == "unresolved measurement":
                gaps.append("verification unresolved")
            used.add(run)

        if (previous and LEVELS.index(step["certainty"]) > LEVELS.index(previous["certainty"])
                and step["kind"] != "new passing measurement"):
            candidates.append(dict(
                before=previous, after=step,
                question="What new observation supports this increase in certainty, "
                         "and where can the reviewer check it?"))
        previous = step
    status = "partial" if gaps else "review" if candidates else "no candidates"
    return dict(status=status, path=path, gaps=gaps, candidates=candidates)


def reference(step):
    return step["loc"]["vault"], step["loc"]["note"], step["id"]


def first_difference(path, common, shared_runs):
    """Skip choices and copied assertions. Keep the actual edge for review."""
    previous = None
    used = set(shared_runs)
    for step in path:
        if "decided_by" in step:
            continue
        if common:
            if "run" in step:
                used.add(step["run"])
            if reference(step) == reference(common):
                common = None
            previous = step
            continue

        reasons = []
        if previous and step["certainty"] != previous["certainty"]:
            reasons.append("certainty")
        if "change" in step:
            reasons.append(step["change"])
        if "run" in step and step["run"] not in used:
            unresolved = step["kind"] == "unresolved measurement"
            reasons.append("unresolved measurement" if unresolved else "measurement")
        if reasons:
            return dict(before=previous, after=step, reasons=reasons)
        previous = step
    return None


def day(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError("expected YYYY-MM-DD")
    return value


def history_events(entries, tips, common, baseline_runs):
    """Validate the whole declared interval, including rows beyond the cutoff."""
    if not entries:
        raise ValueError("missing coverage")
    (header, loc), *rows = entries
    if (set(header) != {"from", "through", "events", "tips", "premise"}
            or day(header["from"]) > day(header["through"])
            or type(header["events"]) is not int or header["events"] != len(rows)
            or tips[0] == tips[1] or header["tips"] not in (tips, tips[::-1])
            or header["premise"] not in common):
        raise ValueError("incomplete coverage")
    events = []
    for row, at in rows:
        if not header["from"] <= day(row.get("on")) <= header["through"]:
            raise ValueError("event outside coverage")
        if "withdraw" in row:
            if (set(row) != {"on", "withdraw", "reason"} or not check.label(row["reason"])
                    or not (row["withdraw"] == header["premise"] or check.label(row["withdraw"]))):
                raise ValueError("invalid withdrawal")
        elif "decision" in row:
            ref = row["decision"]
            if (set(row) != {"on", "decision", "run"} or not check.label(row["run"])
                    or not isinstance(ref, list) or len(ref) != 3
                    or not all(map(check.label, ref))):
                raise ValueError("invalid decision citation")
        elif (set(row) != {"on", "report", "run", "text"} or row["report"] not in tips
              or not check.label(row["run"]) or not check.label(row["text"])):
            raise ValueError("invalid observation")
        events.append(dict(row, loc=at))

    # Validate references throughout the log. A withdrawal wins a same-day
    # tie, so first collect all observations made that day.
    events.sort(key=lambda e: (e["on"], "withdraw" in e))
    cited = set(baseline_runs)
    days, pairs = {}, set()
    for event in events:
        if "decision" in event:
            # One day per decision, and each run it cited once.
            pair = tuple(event["decision"]), event["run"]
            if days.setdefault(pair[0], event["on"]) != event["on"] or pair in pairs:
                raise ValueError("conflicting decision citation")
            pairs.add(pair)
        elif "report" in event:
            cited.add(event["run"])
        elif event["withdraw"] != header["premise"] and event["withdraw"] not in cited:
            raise ValueError("unknown withdrawal target")
    return dict(header, loc=loc), events


def unknown(as_of, gap, **evidence):
    return dict(as_of=as_of, status="unknown", left=None, right=None, gap=gap, **evidence)


def support_as_of(as_of, entries, left, right, receipts):
    """Project later evidence onto two fixed reports without rewriting either path."""
    paths = (left, right)
    if any("certainty" not in path[-1] for path in paths):
        raise ValueError("expected two assertions")
    tips = [list(reference(path[-1])) for path in paths]
    other = {reference(s) for s in right if "certainty" in s}
    common = [list(reference(s)) for s in left if reference(s) in other]
    evidence = {s["run"]: s["receipt"] for path in paths for s in path if "run" in s}
    coverage, events = history_events(entries, tips, common, evidence)
    if not coverage["from"] <= as_of <= coverage["through"]:
        return unknown(as_of, "outside history coverage", coverage=coverage), events
    premise = next(s for s in left if list(reference(s)) == coverage["premise"])
    matching = [r for r in receipts if r["record"]["claim"] == premise["claim"]]
    by_run = check.index(matching, "run")
    uses = [{s["run"] for s in path if "run" in s} for path in paths]
    observations, withdrawals = [], []
    withdrawn = set()
    premise_active = "run" not in premise or premise["receipt"]["record"]["result"] == "pass"
    for event in events:
        if event["on"] > as_of:
            break
        if "decision" in event:
            continue  # A decision adds no evidence. The incident review reads it.
        if "withdraw" in event:
            withdrawals.append(event)
            if event["withdraw"] == coverage["premise"]:
                premise_active = False
                if "run" in premise:
                    withdrawn.add(premise["run"])
            else:
                withdrawn.add(event["withdraw"])
        else:
            run = event["run"]
            receipt = receipt_for(by_run.get(run))
            observations.append(dict(event, receipt=receipt))
            uses[tips.index(event["report"])].add(run)
            evidence[run] = receipt

    if premise.get("run") in withdrawn:
        premise_active = False
    trace = dict(coverage=coverage, premise=premise, premise_active=premise_active,
                 withdrawals=withdrawals, withdrawn_runs=sorted(withdrawn), observations=observations)
    if None in evidence.values():
        return unknown(as_of, "unresolved observation", **trace), events
    passing = {run for run, entry in evidence.items()
               if run not in withdrawn and entry["record"]["result"] == "pass"}
    shared = uses[0] & uses[1] & passing

    def side(runs):
        independent = sorted((runs & passing) - shared)
        status = ("independently supported" if independent else
                  "disputed" if premise_active or shared else "unsupported")
        return dict(status=status, independent_runs=independent)

    a, b = map(side, uses)
    remaining = [s["status"] for s in (a, b) if s["status"] != "unsupported"]
    status = ("unsupported" if not remaining else
              "disputed" if len(remaining) == 2 else remaining[0])
    support = dict(as_of=as_of, status=status, shared_runs=sorted(shared), left=a, right=b, **trace)
    return support, events


def shift(value, days):
    return (date.fromisoformat(value) + timedelta(days=days)).isoformat()


def unverified(start, end, coverage, as_of):
    """Days of the incident that the dated log cannot speak for on this day."""
    spans = []
    if start < coverage["from"]:
        spans.append((start, min(end, shift(coverage["from"], -1)), "before history coverage"))
    if as_of < min(end, coverage["through"]):
        spans.append((max(start, shift(as_of, 1)), min(end, coverage["through"]),
                      "after the as-of day"))
    if coverage["through"] < end:
        spans.append((max(start, shift(coverage["through"], 1)), end, "after history coverage"))
    return [{"from": a, "through": b, "reason": reason} for a, b, reason in spans if a <= b]


def surviving(source, withdrawn):
    receipt = source.get("receipt")
    return bool(receipt and source["run"] not in withdrawn
                and receipt["record"]["result"] == "pass")


def basis(path, observations, on, days, stood, inverted):
    """Each citation under a decision, nearest first, with how the log places it.

    `stood` gives the day by which a record stood: the start of the history for
    the compared reports and their ancestors, else the earliest day of any dated
    decision made from the record, or its own. An observation joins a report on
    its day and travels only into records made later. So one dated after the
    day by which the next record towards the decision stood is left out.

    A dated decision whose day is not the day by which it stood contradicts a
    derivation. `inverted` says that one stands at or behind this decision, and
    then nothing under this decision is placed. Otherwise an
    observation is "placed" when the decision reaches its report through dated
    decisions alone and its day is before each of theirs. On the decision's own
    day, on the very report it was derived from, it is "same day". Any other is
    "open": it may have come after the record that would carry it. A claim
    record's own run carries no date and always counts.
    """
    steps = list(reversed(path))
    limits, possible = [], on
    for step in steps:
        limits.append(possible)
        possible = min(possible, stood.get(reference(step), possible))
    certain = "" if inverted else on
    cites = []
    for index, (step, limit) in enumerate(zip(steps, limits)):
        ref = reference(step)
        if "decided_by" in step:
            certain = min(certain, days.get(ref, ""))
            continue
        for o in reversed(observations):
            if o["report"] == list(ref) and o["on"] <= limit:
                # Next to a decision with a sound day, a copy that is not
                # earlier can only be of that day.
                cites.append((o, "placed" if o["on"] < certain else
                              "same day" if index == 1 and certain else "open"))
        if "run" in step:
            cites.append((step, "placed"))
        certain = ""
    return cites


def incident_review(interval, support, events, walk, logs, ledger, fixed):
    """Sort dated decisions by what their own records cite. Infer no action."""
    start, end = interval
    as_of, coverage, premise = support["as_of"], support["coverage"], support["premise"]
    observations, withdrawn = support["observations"], set(support["withdrawn_runs"])
    origin = tuple(coverage["premise"])
    affected = {}
    for row in support["withdrawals"]:
        target = row["withdraw"]
        if target == coverage["premise"]:
            target = premise.get("run", origin)  # An unmeasured premise has no run.
        affected.setdefault(target, row)
    order = list(affected)

    def shown(target):
        return list(target) if target == origin else target

    dated = {}
    for event in events:
        if "decision" in event:
            dated.setdefault(tuple(event["decision"]), []).append(event)
    days = {key: rows[0]["on"] for key, rows in dated.items() if rows[0]["on"] <= as_of}
    # The history holds that both reports and their ancestors stood at its start.
    # Every dated decision the reader can open orders the records under it too,
    # whether or not its day is inside the interval.
    walks, stood = {}, dict.fromkeys(fixed, coverage["from"])
    for key in days if affected else ():
        walks[key] = walk(key)
    # A decision nobody dated has no day to give. Its walk still shows links.
    for log in sorted(logs) if affected else ():
        for name, record in (ledger(log) or {}).items():
            key = (*log, name)
            if key not in walks and record["claim"] == premise["claim"]:
                walks[key] = walk(key)
    # A walk may stop at the record limit. So no walk speaks for itself alone:
    # each day goes on along every link that any walk shows, and a day that
    # contradicts a derivation counts for every decision that leads to it.
    made_from, decided = {}, set()
    for key, (reviewed, _) in walks.items():
        refs = list(map(reference, reviewed["path"]))
        made_from.update(zip(refs[1:], refs))
        if key in days and refs and "decided_by" in reviewed["path"][-1]:
            decided.add(key)
            for ref in refs:
                stood[ref] = min(stood.get(ref, days[key]), days[key])
    for ref, on in sorted(stood.items(), key=lambda item: item[1]):
        while ref in made_from:
            ref = made_from[ref]
            if ref in stood and stood[ref] <= on:
                break  # A day as early went on from here already.
            stood[ref] = on
    wrong = {key for key in decided if stood[key] != days[key]}

    def contradicted(path):
        """Whether a wrong day stands on this path or behind its end in another walk."""
        seen, ref = set(), reference(path[-1]) if path else None
        while ref is not None and ref not in seen:
            if ref in wrong:
                return True
            seen.add(ref)
            ref = made_from.get(ref)
        return False

    def reach(path, on, named=()):
        """Targets the ancestry cites for certain, those it may cite, and standing passes."""
        inverted = contradicted(path)
        cites = basis(path, observations, on, days, stood, inverted)
        sure = {origin: premise} if origin in map(reference, path) else {}
        loose, fresh = {}, {}
        for cite, state in cites:
            # A run the decision's own dated row names needs no order within its day.
            certain = state == "placed" or state == "same day" and cite["run"] in named
            (sure if certain else loose).setdefault(cite["run"], cite)
            if state == "placed" and surviving(cite, withdrawn):
                fresh.setdefault(cite["run"], cite)
        return sure, loose, fresh, ["day contradicts a derivation"] * inverted

    entries, outside, gaps = [], [], []
    for key, rows in sorted(dated.items()):
        on = rows[0]["on"]
        if on > as_of:
            continue
        inside = start <= on <= end
        if not inside:
            outside.append(dict(on=on, decision=list(key), runs=sorted(r["run"] for r in rows),
                                gaps=[]))
        if not affected:
            continue
        reviewed, hidden = walks[key]
        path, missing = reviewed["path"], list(reviewed["gaps"])
        if path and ("decided_by" not in path[-1] or path[-1]["claim"] != premise["claim"]):
            # Say nothing more about a record this review was not asked to judge.
            path, hidden = [], "not a decision on this claim"
            missing = [hidden]
        named = {row["run"] for row in rows}
        sure, loose, fresh, inverted = reach(path, on, named)
        if not inside:
            # Not judged. Unread, it may be made from a record that a decision inside
            # rests on, and a day that contradicts its derivation may not be outside.
            outside[-1]["gaps"] += [hidden] * bool(hidden) + inverted
            if outside[-1]["gaps"]:
                gaps.append("incomplete decision basis")
            continue
        # Days that contradict the derivation leave every target open, cited or not.
        missing += inverted
        hidden = hidden or bool(inverted)
        for target, withdrawal in affected.items():
            unplaced = []
            if target in sure:
                reliance = REPLACED if fresh else RELIES
            elif hidden or target in loose:
                reliance = "unknown"
                unplaced = ["observation not placed before the decision"] * (target in loose)
            elif target in named:
                reliance = MENTION
            else:
                continue
            timing = ("before withdrawal" if on < withdrawal["on"] else
                      "withdrawal day" if on == withdrawal["on"] else "after withdrawal")
            entries.append(dict(
                on=on, decision=list(key), target=shown(target), reliance=reliance,
                timing=timing, record=path[-1] if path else None, citations=rows,
                via=sure.get(target, loose.get(target)), gaps=missing + unplaced,
                replaced_by=list(fresh.values()) if target in sure else []))
            if missing or reliance == "unknown":
                gaps.append("incomplete decision basis")

    # A decision nobody dated cannot be placed inside or outside the interval.
    undated = []
    if affected and not logs:
        gaps.append("no decision log selected")
    # The history itself names these logs. Unopened, they may hold more decisions.
    stray = sorted({key[:2] for key in dated} - set(logs)) if affected else []
    if stray:
        gaps.append("decision log outside selection")
    for log in sorted(logs) if affected else ():
        records = ledger(log)
        if records is None:
            gaps.append("unavailable decision log")
            continue
        for name, record in records.items():
            key = (*log, name)
            # A row dated after the as-of day says the decision came later. That
            # cannot hold for one that something on record by then was made from.
            later = key in dated and key not in stood
            if key in days or later or record["claim"] != premise["claim"]:
                continue
            reviewed, hidden = walks[key]
            sure, loose, _, inverted = reach(reviewed["path"], as_of)
            targets = [t for t in affected if t in sure or t in loose]
            if targets or hidden or inverted:
                undated.append(dict(decision=list(key), record=reviewed["path"][-1],
                                    targets=list(map(shown, targets)),
                                    gaps=reviewed["gaps"] + inverted))
                gaps.append("undated decision")

    spans = unverified(start, end, coverage, as_of)
    if spans:
        gaps.append("incident outside the dated record")
    targets = list(map(shown, order))
    outside.sort(key=lambda row: (row["on"], row["decision"]))
    entries.sort(key=lambda e: (e["on"], e["decision"], targets.index(e["target"])))
    listed = []
    for target, withdrawal in zip(targets, affected.values()):
        relied = [e for e in entries if e["target"] == target and e["reliance"] == RELIES]
        last = max((e["on"] for e in relied), default=None)
        listed.append(dict(
            target=target, withdrawal=withdrawal,
            restoration=next((o for o in observations if o["on"] >= withdrawal["on"]
                              and surviving(o, withdrawn)), None),
            last_reliance=[dict(on=e["on"], decision=e["decision"])
                           for e in relied if e["on"] == last]))
    flagged = [{k: e[k] for k in ("on", "decision", "target", "timing")}
               for e in entries if e["reliance"] == RELIES]
    status = ("partial" if gaps else "review" if flagged else
              "no reliance recorded" if affected else "no withdrawal recorded")
    return {"from": start, "through": end, "as_of": as_of, "status": status,
            "gaps": sorted(set(gaps)), "unknown_intervals": spans, "affected": listed,
            "decisions": entries, "review": flagged, "outside_interval": outside,
            "undated": undated, "unselected_logs": list(map(list, stray))}


def compare(server, tip, other, claims, decisions, runs, as_of=None, history=None,
            incident=None):
    if incident is not None and (as_of is None or not day(incident[0]) <= day(incident[1])):
        raise ValueError("expected a day and an interval")
    notes = {}
    claims, decisions = set(map(tuple, claims)), set(map(tuple, decisions))
    receipts, complete = check.collect(server, runs, True)

    def walk(start):
        path, gap = chain(server, tuple(start), claims, decisions, notes)
        return review(path, gap, receipts, complete), gap

    def ledger(target):
        """Every record of a selected decision log, or None if it cannot be read whole."""
        records = UNREADABLE if target in claims else load(server, notes, target, True)
        return None if records is UNREADABLE else records

    def review_tip(start):
        return dict(walk(start)[0], first_difference=None)

    def done():
        if incident is not None and "incident" not in result:
            # Without a known support trace nothing here is a negative result.
            result["incident"] = {"from": incident[0], "through": incident[1], "as_of": as_of,
                                  "status": "unknown", "gap": result["support"]["gap"],
                                  "review": None}
        return result

    left, right = review_tip(tip), review_tip(other)
    result = dict(status="partial", left=left, right=right, last_common=None, shared_runs=[])
    if as_of is not None:
        result["support"] = unknown(as_of, "incomplete comparison")
    a, b = left["path"], right["path"]
    if not a or not b or any("cycle" in side["gaps"] for side in (left, right)):
        return done()
    partial = left["gaps"] or right["gaps"]
    if a[-1]["claim"] != b[-1]["claim"]:
        if as_of is not None:
            result["support"]["gap"] = "different claims"
        elif not partial:
            result["status"] = "different claims"
        return done()

    # A shared ancestor may be visible even if an older link is unavailable
    # or the two walks hit the record limit at different places.
    ancestors = {reference(step) for step in a if "certainty" in step}
    common = next((step for step in reversed(b) if reference(step) in ancestors), None)
    shared = {s["run"] for s in a if "run" in s} & {s["run"] for s in b if "run" in s}
    result.update(last_common=common, shared_runs=sorted(shared))
    if not partial:
        result["status"] = ("shared premise" if common else
                            "shared measurement" if shared else "no common origin")
    if common or not partial:
        for report in (left, right):
            report["first_difference"] = first_difference(report["path"], common, shared)
    if as_of is not None and not partial:
        try:
            if not history:
                raise ValueError("missing history")
            entries = source(server, *history, "# Evidence history")
            result["support"], events = support_as_of(day(as_of), entries, a, b, receipts)
        except (check.why.CannotInspect, ValueError, RecursionError):
            result["support"]["gap"] = "incomplete evidence history"
        if result["support"]["status"] == "unknown":
            result["status"] = "partial"
        elif incident is not None:
            result["incident"] = incident_review(incident, result["support"], events, walk,
                                                 decisions, ledger, map(reference, a + b))
            if result["incident"]["status"] == "partial":
                result["status"] = "partial"
    return done()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", default="exograph")
    parser.add_argument("--root", required=True)
    parser.add_argument("--as", dest="actor", required=True)
    parser.add_argument("--for", dest="parents", action="append", default=[])
    parser.add_argument("--tip", nargs=3, metavar=("VAULT", "NOTE", "ID"), required=True)
    parser.add_argument("--compare", nargs=3, metavar=("VAULT", "NOTE", "ID"),
                        help="compare the tip with this second report")
    parser.add_argument("--as-of", type=day, metavar="YYYY-MM-DD",
                        help="check remaining support through this day")
    parser.add_argument("--history", nargs=2, metavar=("VAULT", "NOTE"),
                        help="trusted evidence history for the two reports")
    parser.add_argument("--incident", nargs=2, type=day, metavar=("FROM", "THROUGH"),
                        help="list dated decisions that cite a withdrawn run in these days")
    for flag, help_text in [("--claims", "report log in scope"),
                            ("--decisions", "trusted human decision log"),
                            ("--runs", "trusted execution receipts")]:
        parser.add_argument(flag, nargs=2, metavar=("VAULT", "NOTE"), action="append",
                            default=[], help=help_text)
    args = parser.parse_args()
    if (args.as_of or args.history) and not (args.as_of and args.history and args.compare):
        parser.error("--as-of and --history require each other and --compare")
    if args.incident and (not args.as_of or args.incident[0] > args.incident[1]):
        parser.error("--incident requires --as-of and FROM no later than THROUGH")
    caller = ["--as", args.actor] + [x for p in args.parents for x in ("--for", p)]
    try:
        with check.why.connect(args.binary, args.root, caller) as server:
            if args.compare:
                result = compare(server, args.tip, args.compare, args.claims, args.decisions,
                                 args.runs, args.as_of, args.history, args.incident)
            else:
                result = inspect(server, args.tip, args.claims, args.decisions, args.runs)
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, IndexError, RecursionError):
        print("Unavailable. Check the server and inputs.", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True, indent=2))
    return int(result["status"] == "partial")


if __name__ == "__main__":
    sys.exit(main())
