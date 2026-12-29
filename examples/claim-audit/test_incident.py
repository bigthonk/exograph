"""List the dated decisions around the relay withdrawal, before and after each correction."""

from datetime import date, timedelta
import hashlib
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import audit
import relay
from test_audit import DECISIONS, HERE, PRIVATE, PUBLIC, RUNS, Reader

LOG = ("org", "sources/incident.md")
CASES = json.loads((HERE / "eval/incident.json").read_text())
LEFT, RIGHT = CASES["tips"]
CLAIM = "Relay R trips above 30 C at idle"
WHOLE = ("2026-03-01", "2026-03-05")

# A second reading of the fixture, written by hand: each report's ancestry from
# its origin, what stops the walk above it, and the run each step cites.
ANCESTRY = {
    "cautious": (["estimate", "bench", "cautious"], []),
    "reused": (["estimate", "bench", "cautious", "reused"], []),
    "lab": (["estimate", "bench", "cautious", "reused", "lab"], []),
    "alarm": (["estimate", "bench", "cautious", "alarm"], []),
    "dissent": (["guess", "brief", "dispatch", "counter", "revision", "dissent"], []),
    "field": (["guess", "brief", "field"], []),
    "failed": (["estimate", "failed"], []),
    # Two reports added by the random test. Each stands between a decision and a tip.
    "memo": (["estimate", "bench", "cautious", "reused", "lab", "memo"], []),
    "echo": (["estimate", "bench", "cautious", "alarm", "echo"], []),
    # Its parent is in a vault outside the selection.
    "notice": (["notice"], ["source outside selection or ambiguous role"]),
    "ghost": ([], ["unavailable record"]),  # No such report.
}
STEP_RUN = {"bench": "job-8", "cautious": "job-8", "reused": "job-8", "field": "job-10",
            "failed": "job-9", "echo": "job-12"}
RESULT = {"job-8": "pass", "job-9": "fail", "job-10": "fail", "job-11": "pass",
          "job-12": "pass"}
DAYS = ["2026-03-0%d" % n for n in range(1, 6)]
MORE = ("org", "sources/more.md")  # A second decision log, used by some tests.
UNPLACED = "observation not placed before the decision"
INVERTED = "day contradicts a derivation"


def timing(on, since):
    return ("before withdrawal" if on < since else
            "withdrawal day" if on == since else "after withdrawal")


def uncovered(start, end, as_of):
    """Walk the incident one day at a time. No arithmetic on the ends."""
    spans = []
    current = date.fromisoformat(start)
    while current <= date.fromisoformat(end):
        text = current.isoformat()
        reason = ("before history coverage" if text < WHOLE[0] else
                  "after history coverage" if text > WHOLE[1] else
                  "after the as-of day" if text > as_of else None)
        if reason and spans and spans[-1]["reason"] == reason:
            spans[-1]["through"] = text
        elif reason:
            spans.append({"from": text, "through": text, "reason": reason})
        current += timedelta(days=1)
    return spans


def lineage(bases, node):
    """The records from this one back to where the walk ends, and what stops it.

    `bases` maps a decision triple to what it was derived from: a report, by
    name, or another decision triple. It may also map a report to a decision
    triple. That log then has the report made from the decision instead.
    """
    nodes = []
    while True:
        if node in bases:
            nodes.append(node)
            node = bases[node]
            continue
        steps, stops = ANCESTRY[node]
        for node in reversed(steps):
            if node in bases:
                break
            nodes.append(node)
        else:
            return nodes, stops


def model(rows, bases, as_of, start, end):
    """Judge every dated decision from the tables above and the raw log rows.

    A record stood by the first day of the history if a compared report was
    made from it, else by the earliest day of any dated decision at or after
    it. An observation on a report counts only up to the day by which the next
    record towards the decision stood. It is placed when nothing but dated
    decisions lies between, no decision under this one has a day other than the
    day by which it stood, and the observation is earlier than the nearest.
    """
    seen = [row for row in rows if row["on"] <= as_of]
    first_rows = {}
    for row in sorted((row for row in seen if "withdraw" in row), key=lambda row: row["on"]):
        run = "job-8" if isinstance(row["withdraw"], list) else row["withdraw"]
        first_rows.setdefault(run, row)
    since = {run: row["on"] for run, row in first_rows.items()}
    added = sorted((row for row in seen if "report" in row), key=lambda row: row["on"])
    days, named = {}, {}
    for row in rows:
        if "decision" in row:
            days[tuple(row["decision"])] = row["on"]
            named.setdefault(tuple(row["decision"]), []).append(row)
    known = {key: on for key, on in days.items() if on <= as_of}

    fixed = {record for tip in (LEFT, RIGHT) for record in lineage(bases, tip)[0]}
    stood = dict.fromkeys(fixed, WHOLE[0])
    for key, on in known.items():
        for record in lineage(bases, key)[0]:
            stood[record] = min(stood.get(record, on), on)
    cut = {"start": set(), "branch": set()}

    def cites(key, on):
        """(source, run, state) for each citation under a decision, nearest first."""
        nodes, stops = lineage(bases, key)
        backwards = any(known.get(node, stood.get(node)) != stood.get(node) for node in nodes
                        if isinstance(node, tuple))
        found = []
        for at, node in enumerate(nodes):
            if isinstance(node, tuple):
                continue
            between = nodes[:at]
            limit = stood.get(between[-1], on)
            ordered = not backwards and all(link in known for link in between)
            own = min([on] + [known[link] for link in between if link in known])
            for row in reversed(added):
                if row["report"][2] != node:
                    continue
                if limit < row["on"] <= own:
                    # Only the start of the history, or a decision on another
                    # branch, shows that this copy came too late.
                    cut["start" if between[-1] in fixed else "branch"].add(key)
                if row["on"] <= limit:
                    state = ("placed" if ordered and row["on"] < limit else
                             "same day" if ordered and at == 1 and row["on"] == on else "open")
                    found.append((row, row["run"], state))
            if node in STEP_RUN:
                found.append((node, STEP_RUN[node], "placed"))
        return found, stops + [INVERTED] * backwards

    def first(found, wanted):
        return next((source for source, run, state in found if wanted(run, state)), None)

    verdicts, outside, partial = {}, {}, False
    for key, on in known.items():
        runs = [row["run"] for row in named[key]]
        if not start <= on <= end:
            unread = cites(key, on)[1] if since else []
            outside[key] = on, sorted(runs), unread
            partial = partial or bool(unread)
            continue
        found, stops = cites(key, on)
        spare = []
        for source, run, state in found:
            if (state == "placed" and RESULT[run] == "pass" and run not in since
                    and run not in [r for _, r in spare]):
                spare.append((source, run))
        for target, withdrawn in since.items():
            sure = first(found, lambda run, state: run == target and (
                state == "placed" or state == "same day" and run in runs))
            loose = first(found, lambda run, state: run == target)
            gaps = list(stops)
            if sure is not None:
                verdict = audit.REPLACED if spare else audit.RELIES
            elif stops or loose is not None:
                verdict = "unknown"
                gaps += [UNPLACED] * (loose is not None)
            elif target in runs:
                verdict = audit.MENTION
            else:
                continue
            verdicts[key, target] = dict(
                reliance=verdict, timing=timing(on, withdrawn), gaps=gaps, on=on,
                via=sure if sure is not None else loose, citations=named[key],
                replaced_by=[source for source, _ in spare] if sure is not None else [])
            partial = partial or bool(gaps) or verdict == "unknown"
    undated = {}
    for key in bases:
        later = key in days and key not in stood  # Not made yet, by its row.
        if isinstance(key, tuple) and key not in known and not later and since:
            found, stops = cites(key, as_of)
            reached = sorted(set(since) & {run for _, run, _ in found})
            if reached or stops:
                undated[key] = reached, stops
    restored, last = {}, {}
    for run, withdrawn in since.items():
        later = [row for row in added if row["on"] >= withdrawn and row["run"] not in since
                 and RESULT[row["run"]] == "pass"]
        restored[run] = later[0] if later else None
        relied = {key: entry["on"] for (key, target), entry in verdicts.items()
                  if target == run and entry["reliance"] == audit.RELIES}
        last[run] = {key: on for key, on in relied.items() if on == max(relied.values())}
    spans = uncovered(start, end, as_of)
    relies = any(entry["reliance"] == audit.RELIES for entry in verdicts.values())
    status = ("partial" if partial or undated or spans else "review" if relies else
              "no reliance recorded" if since else "no withdrawal recorded")
    return dict(status=status, verdicts=verdicts, outside=outside, undated=undated,
                restored=restored, last=last, spans=spans, withdrawals=list(first_rows.items()),
                cut=cut)


def plain(source):
    """A cited record by its id, a cited history row by its own fields."""
    if source is None or "id" in source:
        return source and source["id"]
    return {k: v for k, v in source.items() if k not in ("loc", "receipt")}


def observed(incident):
    """The same shape as the model, read from every part of the audit's answer."""
    verdicts = {}
    for e in incident["decisions"]:
        verdicts[tuple(e["decision"]), e["target"]] = dict(
            reliance=e["reliance"], timing=e["timing"], gaps=e["gaps"], on=e["on"],
            via=plain(e["via"]), citations=list(map(plain, e["citations"])),
            replaced_by=list(map(plain, e["replaced_by"])))
    return dict(
        status=incident["status"], verdicts=verdicts,
        outside={tuple(row["decision"]): (row["on"], row["runs"], row["gaps"])
                 for row in incident["outside_interval"]},
        undated={tuple(row["decision"]): (sorted(row["targets"]), row["gaps"])
                 for row in incident["undated"]},
        restored={a["target"]: plain(a["restoration"]) for a in incident["affected"]},
        last={a["target"]: {tuple(row["decision"]): row["on"] for row in a["last_reliance"]}
              for a in incident["affected"]},
        spans=incident["unknown_intervals"],
        withdrawals=[(a["target"], plain(a["withdrawal"])) for a in incident["affected"]])


class Incident(unittest.TestCase):
    def setUp(self):
        self.reader = Reader()
        self.log = (HERE / "eval/incident.md").read_text()
        self.reader.notes[LOG] = self.log

    def compare(self, day="2026-03-05", incident=WHOLE, decisions=(DECISIONS,), left=LEFT,
                right=RIGHT, claims=(PUBLIC,)):
        return audit.compare(self.reader, (*PUBLIC, left), (*PUBLIC, right), list(claims),
                             list(decisions), [RUNS], day, LOG, incident)

    def review(self, *args, **kwargs):
        result = self.compare(*args, **kwargs)
        incident = result["incident"]
        self.assertEqual(result["status"] == "partial",
                         incident["status"] in ("partial", "unknown"))
        listed = [dict(on=e["on"], decision=e["decision"], target=e["target"], timing=e["timing"])
                  for e in incident["decisions"] if e["reliance"] == audit.RELIES]
        self.assertEqual(incident["review"], listed)
        return incident

    def rewrite(self, *rows, drop=()):
        """Write the log as it would stand with rows added or left out."""
        lines = [line for line in self.log.splitlines()[3:]
                 if not any(text in line for text in drop)]
        lines += [json.dumps(row) for row in rows]
        header = json.loads(self.log.splitlines()[2])
        header["events"] = len(lines)
        self.reader.notes[LOG] = "\n".join(["# Evidence history", "", json.dumps(header),
                                            *lines]) + "\n"

    def decide(self, name, base, note=PUBLIC, log=DECISIONS):
        row = dict(id=name, claim=CLAIM, decided_by="person:alex", text="Act on " + base + ".",
                   derived_from=[*note, base])
        self.reader.notes[log] = (self.reader.notes.get(log, "# Decisions\n")
                                  + json.dumps(row) + "\n")

    def reopen(self, value):
        """Every citation anywhere in an answer must match its source line."""
        if isinstance(value, dict):
            if "loc" in value:
                receipt = "record" in value
                self.assert_source(dict(value["record"], loc=value["loc"]) if receipt else value)
            value = list(value.values())
        if isinstance(value, list):
            for item in value:
                self.reopen(item)

    def assert_source(self, entry, extra=()):
        loc = entry["loc"]
        text = self.reader.notes[loc["vault"], loc["note"]]
        self.assertEqual(loc["checksum"], "sha256:" + hashlib.sha256(text.encode()).hexdigest())
        start, end = loc["lines"]
        self.assertEqual(start, end)
        row = json.loads(text.splitlines()[start - 1])
        row.pop("derived_from", None)
        self.assertEqual(row, {k: v for k, v in entry.items()
                               if k not in ("loc", "receipt", "kind", *extra)})
        if entry.get("receipt"):
            receipt = entry["receipt"]
            self.assertEqual(receipt["record"]["run"], entry["run"])
            self.assert_source(dict(receipt["record"], loc=receipt["loc"]))

    def assert_unknown(self, result, gap="incomplete evidence history"):
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["incident"], {
            "from": WHOLE[0], "through": WHOLE[1], "as_of": result["support"]["as_of"],
            "status": "unknown", "gap": gap, "review": None})

    def test_labelled_days(self):
        for case in CASES["cases"]:
            with self.subTest(day=case["day"]):
                incident = self.review(case["day"], (CASES["from"], case["day"]))
                self.assertEqual(incident["status"], case["status"])
                self.assertEqual({e["decision"][2]: e["reliance"] for e in incident["decisions"]},
                                 case["decisions"])
                self.assertEqual([r["decision"][2] for r in incident["review"]],
                                 [name for name, reliance in case["decisions"].items()
                                  if reliance == audit.RELIES])
                self.assertEqual(incident["gaps"] + incident["unknown_intervals"]
                                 + incident["undated"] + incident["outside_interval"], [])
                self.assertEqual(len(incident["affected"]), int(case["day"] > "2026-03-01"))
                for affected in incident["affected"]:
                    self.assertEqual(affected["target"], "job-8")
                    self.assertEqual(affected["withdrawal"]["on"], "2026-03-02")
                    self.assertEqual([r["decision"][2] for r in affected["last_reliance"]],
                                     case["last"])
                    restoration = affected["restoration"]
                    self.assertEqual(restoration and restoration["run"], case["restoration"])

    def test_every_citation_reopens_at_its_line(self):
        incident = self.review()
        affected, = incident["affected"]
        self.assert_source(affected["withdrawal"])
        self.assertIn("alarm channel", affected["withdrawal"]["reason"])
        self.assert_source(affected["restoration"])
        self.assertEqual(affected["restoration"]["loc"]["lines"], [9, 9])
        via = {}
        for entry in incident["decisions"]:
            name = entry["decision"][2]
            self.assertEqual(entry["record"]["id"], name)
            self.assertEqual(entry["record"]["loc"]["note"], DECISIONS[1])
            self.assert_source(entry["record"])
            for row in entry["citations"]:
                self.assertEqual((row["on"], row["decision"]), (entry["on"], entry["decision"]))
                self.assert_source(row)
            for cite in entry["replaced_by"] + [entry["via"]] * bool(entry["via"]):
                self.assert_source(cite)
            via[name] = entry["via"] and (entry["via"]["loc"]["note"], entry["via"]["loc"]["lines"],
                                          entry["via"]["run"])
            self.assertEqual([c["run"] for c in entry["replaced_by"]],
                             ["job-11"] * (name == "resume"))
        # The nearest citation: the lab's own dated copy comes before older records.
        copy = (LOG[1], [6, 6], "job-8")
        self.assertEqual(via, {"hold": (PUBLIC[1], [10, 10], "job-8"), "derate": copy,
                               "inspect": None, "resume": copy})
        self.assertEqual(incident["decisions"][1]["record"]["decided_by"], "person:bob")
        self.assertEqual(incident["unselected_logs"], [])
        self.reopen(incident)

    def test_review_list_before_and_after_a_late_correction(self):
        # The log as it stood before anyone recorded the withdrawal.
        self.rewrite(drop=['"withdraw"'])
        before = self.review()
        self.assertEqual(before["status"], "no withdrawal recorded")
        self.assertEqual((before["review"], before["affected"], before["decisions"]), ([], [], []))
        self.reader.notes[LOG] = self.log
        after = self.review()
        self.assertEqual([(r["decision"][2], r["timing"]) for r in after["review"]],
                         [("hold", "before withdrawal"), ("derate", "after withdrawal")])
        # Replaying the corrected log to the day before gives the earlier list.
        early = self.review("2026-03-01", ("2026-03-01", "2026-03-01"))
        self.assertEqual((early["status"], early["review"]), (before["status"], before["review"]))

    def test_a_later_withdrawal_takes_the_replacement_away(self):
        self.rewrite(dict(on="2026-03-05", withdraw="job-11", reason="Probe disconnected."))
        incident = self.review()
        self.assertEqual([a["target"] for a in incident["affected"]], ["job-8", "job-11"])
        self.assertEqual([a["restoration"] for a in incident["affected"]], [None, None])
        resume = [(e["target"], e["reliance"], e["timing"], e["replaced_by"])
                  for e in incident["decisions"] if e["decision"][2] == "resume"]
        self.assertEqual(resume, [("job-8", audit.RELIES, "after withdrawal", []),
                                  ("job-11", audit.RELIES, "withdrawal day", [])])
        self.assertEqual([[r["decision"][2] for r in a["last_reliance"]]
                          for a in incident["affected"]], [["resume"], ["resume"]])
        # One day earlier the same log still shows the probe standing.
        self.assertEqual(self.review("2026-03-04", ("2026-03-01", "2026-03-04"))["review"],
                         self.review()["review"][:2])

    def test_decisions_on_either_side_of_the_gap(self):
        incident = self.review(incident=("2026-03-02", "2026-03-04"))
        self.assertEqual(incident["status"], "review")
        self.assertEqual([r["decision"][2] for r in incident["review"]], ["derate"])
        self.assertEqual({e["decision"][2] for e in incident["decisions"]}, {"derate", "inspect"})
        self.assertEqual(incident["outside_interval"], [
            dict(on="2026-03-01", decision=[*DECISIONS, "hold"], runs=["job-8"], gaps=[]),
            dict(on="2026-03-05", decision=[*DECISIONS, "resume"], runs=["job-11"],
                 gaps=[])])
        self.assertEqual(self.reader.reads.count(DECISIONS), 1)
        # A later day is not on record yet. It is neither listed nor outside.
        early = self.review("2026-03-03", ("2026-03-02", "2026-03-03"))
        self.assertEqual([r["decision"][2] for r in early["outside_interval"]], ["hold"])

    def test_unknown_intervals(self):
        spans = lambda *rows: [{"from": a, "through": b, "reason": c} for a, b, c in rows]
        cases = [
            (("2026-02-27", "2026-03-06"), "2026-03-03", spans(
                ("2026-02-27", "2026-02-28", "before history coverage"),
                ("2026-03-04", "2026-03-05", "after the as-of day"),
                ("2026-03-06", "2026-03-06", "after history coverage"))),
            (("2026-02-01", "2026-02-10"), "2026-03-05", spans(
                ("2026-02-01", "2026-02-10", "before history coverage"))),
            (("2026-03-04", "2026-03-05"), "2026-03-02", spans(
                ("2026-03-04", "2026-03-05", "after the as-of day"))),
            (("0001-01-01", "9999-12-31"), "2026-03-05", spans(
                ("0001-01-01", "2026-02-28", "before history coverage"),
                ("2026-03-06", "9999-12-31", "after history coverage"))),
            (WHOLE, "2026-03-05", []),
        ]
        for interval, day, expected in cases:
            with self.subTest(interval=interval, day=day):
                incident = self.review(day, interval)
                self.assertEqual(incident["unknown_intervals"], expected)
                self.assertEqual(incident["status"], "partial" if expected else "review")
                self.assertEqual(incident["gaps"],
                                 ["incident outside the dated record"] * bool(expected))
        # The visible part is still listed beside the unknown days.
        incident = self.review("2026-03-03", ("2026-02-27", "2026-03-06"))
        self.assertEqual([r["decision"][2] for r in incident["review"]], ["hold", "derate"])
        grid = ["2026-02-27", "2026-02-28", *DAYS, "2026-03-06", "2026-03-07"]
        for start in grid:
            for end in grid[grid.index(start):]:
                for day in DAYS:
                    self.assertEqual(
                        audit.unverified(start, end, {"from": WHOLE[0], "through": WHOLE[1]}, day),
                        uncovered(start, end, day), (start, end, day))

    def test_unreadable_decisions_are_unknown_not_absent(self):
        texts = [e["record"]["text"] for e in self.review()["decisions"]]
        whole = self.reader.notes[DECISIONS]

        def assert_unseen(incident, gaps):
            self.assertEqual(incident["status"], "partial")
            self.assertEqual(incident["gaps"], gaps)
            self.assertEqual(incident["review"], [])
            self.assertEqual([(e["decision"][2], e["reliance"], e["record"], e["via"])
                              for e in incident["decisions"]],
                             [(name, "unknown", None, None)
                              for name in ("hold", "derate", "inspect", "resume")])
            for entry in incident["decisions"]:
                self.assertTrue(entry["gaps"])
                self.assert_source(entry["citations"][0])
            for text in texts + ["private diagnostic"]:
                self.assertNotIn(text, json.dumps(incident))

        both = ["incomplete decision basis", "unavailable decision log"]
        del self.reader.notes[DECISIONS]
        assert_unseen(self.review(), both)
        for text in (whole + "bad", whole.replace("person:alex", "agent:scout"),
                     whole.replace("# Decisions", "# Claims")):
            self.reader.notes[DECISIONS] = text
            assert_unseen(self.review(), both)
        self.reader.notes[DECISIONS] = whole
        for damage in (dict(cut=True), dict(truncated=True, next=[3, 4]), dict(loc={})):
            self.reader.changes[DECISIONS] = damage
            assert_unseen(self.review(), both)
        self.reader.changes.clear()
        unselected = self.review(decisions=())
        assert_unseen(unselected, ["decision log outside selection", "incomplete decision basis",
                                   "no decision log selected"])
        self.assertEqual(unselected["unselected_logs"], [list(DECISIONS)])
        # Selecting the log as a report log as well leaves its role ambiguous.
        assert_unseen(self.review(claims=(PUBLIC, DECISIONS)), both)
        # Before any withdrawal there is nothing to rest on, so nothing is unknown
        # and the decision log is not opened.
        del self.reader.notes[DECISIONS]
        self.reader.reads.clear()
        self.assertEqual(self.review("2026-03-01", ("2026-03-01", "2026-03-01"))["status"],
                         "no withdrawal recorded")
        self.assertNotIn(DECISIONS, self.reader.reads)
        self.assertIn(LOG, self.reader.reads)

    def test_a_dated_row_must_lead_to_a_decision_on_this_claim(self):
        other = dict(id="elsewhere", claim="Relay S trips", decided_by="person:alex",
                     text="Swap relay S.", derived_from=[*PUBLIC, "lab"])
        self.reader.notes[DECISIONS] += json.dumps(other) + "\n"
        # Under another claim the label job-8 names another execution.
        self.reader.notes[PUBLIC] += json.dumps(dict(
            id="s", claim="Relay S trips", certainty="hunch", text="Relay S might trip.",
            run="job-8")) + "\n"
        other["derived_from"] = [*PUBLIC, "s"]
        other["id"] = "apart"
        self.reader.notes[DECISIONS] += json.dumps(other) + "\n"
        for triple, reason in (([*DECISIONS, "ghost"], "unavailable record"),
                               ([*PUBLIC, "lab"], "not a decision on this claim"),
                               ([*DECISIONS, "elsewhere"], "not a decision on this claim"),
                               ([*DECISIONS, "apart"], "not a decision on this claim"),
                               ([*PRIVATE, "analysis"],
                                "source outside selection or ambiguous role")):
            with self.subTest(triple=triple):
                self.rewrite(dict(on="2026-03-03", decision=triple, run="job-11"))
                incident = self.review()
                self.assertEqual(incident["status"], "partial")
                entry, = [e for e in incident["decisions"] if e["decision"] == triple]
                self.assertEqual((entry["reliance"], entry["target"]), ("unknown", "job-8"))
                self.assertEqual(entry["gaps"], [reason])
                self.assertIn("unknown", [e["reliance"] for e in incident["decisions"]])
                self.assertEqual([r["decision"][2] for r in incident["review"]],
                                 ["hold", "derate"])
                self.assertNotIn("Swap relay S", json.dumps(entry) * (triple[2] == "elsewhere"))
                # Left undated, the two decisions on the other claim are not this review's.
                self.assertEqual(incident["undated"], [])

    def test_hidden_ancestry(self):
        # `notice` descends from a vault outside the selection.
        self.decide("page", "notice")
        self.rewrite(dict(on="2026-03-03", decision=[*DECISIONS, "page"], run="job-9"))
        incident = self.review()
        entry, = [e for e in incident["decisions"] if e["decision"][2] == "page"]
        self.assertEqual((entry["reliance"], entry["via"]), ("unknown", None))
        self.assertEqual(entry["record"]["id"], "page")
        self.assertEqual(incident["gaps"], ["incomplete decision basis"])
        # With the whole path in reach, the same decision cites no withdrawn run.
        full = self.review(claims=(PUBLIC, PRIVATE))
        self.assertEqual(full["status"], "review")
        self.assertNotIn("page", [e["decision"][2] for e in full["decisions"]])
        # A visible citation stays for review when an older link is missing.
        self.reader.notes[PUBLIC] = self.reader.notes[PUBLIC].replace(
            '"id":"estimate"', '"id":"estimate","derived_from":["org","sources/reports.md",'
            '"earlier"]')
        result = self.compare(decisions=(DECISIONS,))
        self.assertEqual(result["incident"]["status"], "unknown")
        self.assertEqual(result["incident"]["gap"], "incomplete comparison")

    def test_visible_reliance_with_an_older_gap_stays_for_review(self):
        # The decision's own ancestry has a gap that the two reports do not share.
        self.reader.notes[PUBLIC] += json.dumps(dict(
            id="relayed", claim=CLAIM, certainty="confirmed", text="Chamber result, relayed.",
            run="job-8", derived_from=[*PUBLIC, "earlier"])) + "\n"
        self.decide("fuse", "relayed")
        self.rewrite(dict(on="2026-03-03", decision=[*DECISIONS, "fuse"], run="job-8"))
        incident = self.review()
        entry, = [e for e in incident["decisions"] if e["decision"][2] == "fuse"]
        self.assertEqual((entry["reliance"], entry["via"]["id"]), (audit.RELIES, "relayed"))
        self.assertEqual(entry["gaps"], ["unavailable record"])
        self.assertEqual(incident["status"], "partial")
        self.assertIn("fuse", [r["decision"][2] for r in incident["review"]])

    def test_an_unresolved_receipt_is_no_replacement(self):
        self.reader.notes[PUBLIC] += json.dumps(dict(
            id="rumour", claim=CLAIM, certainty="confirmed", text="Another rig agreed.",
            run="job-77", derived_from=[*PUBLIC, "reused"])) + "\n"
        self.decide("bypass", "rumour")
        self.rewrite(dict(on="2026-03-03", decision=[*DECISIONS, "bypass"], run="job-77"))
        incident = self.review()
        entry, = [e for e in incident["decisions"] if e["decision"][2] == "bypass"]
        self.assertEqual((entry["reliance"], entry["replaced_by"]), (audit.RELIES, []))
        self.assertEqual(entry["gaps"], ["verification unresolved"])
        self.assertEqual(incident["status"], "partial")
        # A failing run on the same ancestry is no replacement either.
        self.reader.notes[PUBLIC] = self.reader.notes[PUBLIC].replace("job-77", "job-9")
        self.rewrite(dict(on="2026-03-03", decision=[*DECISIONS, "bypass"], run="job-9"))
        incident = self.review()
        entry, = [e for e in incident["decisions"] if e["decision"][2] == "bypass"]
        self.assertEqual((entry["reliance"], entry["replaced_by"], entry["gaps"]),
                         (audit.RELIES, [], []))
        self.assertEqual(incident["status"], "review")
        # A standing pass recorded in the ancestry does replace it.
        self.reader.notes[PUBLIC] = self.reader.notes[PUBLIC].replace(
            '"run": "job-9", "derived_from"', '"run": "job-11", "derived_from"')
        self.rewrite(dict(on="2026-03-03", decision=[*DECISIONS, "bypass"], run="job-11"))
        entry, = [e for e in self.review()["decisions"] if e["decision"][2] == "bypass"]
        self.assertEqual(entry["reliance"], audit.REPLACED)
        self.assertEqual([(c["id"], c["run"]) for c in entry["replaced_by"]],
                         [("rumour", "job-11")])
        self.assert_source(entry["replaced_by"][0])
        # A decision that only names the withdrawn run has nothing to replace.
        self.reader.notes[PUBLIC] = self.reader.notes[PUBLIC].replace(
            '"derived_from": ["org", "sources/reports.md", "reused"]',
            '"derived_from": ["org", "sources/reports.md", "guess"]')
        self.rewrite(dict(on="2026-03-03", decision=[*DECISIONS, "bypass"], run="job-8"))
        entry, = [e for e in self.review()["decisions"] if e["decision"][2] == "bypass"]
        self.assertEqual((entry["reliance"], entry["via"], entry["replaced_by"]),
                         (audit.MENTION, None, []))

    def test_undated_decisions_cannot_be_placed(self):
        self.decide("quiet", "reused")
        self.decide("aside", "dissent")
        self.decide("page", "notice")
        self.decide("later", "lab")
        self.rewrite(dict(on="2026-03-05", decision=[*DECISIONS, "later"], run="job-8"))
        incident = self.review("2026-03-04", ("2026-03-01", "2026-03-04"))
        self.assertEqual(incident["status"], "partial")
        self.assertEqual(incident["gaps"], ["undated decision"])
        self.assertEqual([(u["decision"], u["targets"], u["gaps"]) for u in incident["undated"]], [
            ([*DECISIONS, "quiet"], ["job-8"], []),
            ([*DECISIONS, "page"], [], ["source outside selection or ambiguous role"])])
        for row in incident["undated"]:
            self.assert_source(row["record"])
        self.assertEqual([r["decision"][2] for r in incident["review"]], ["hold", "derate"])
        self.assertNotIn("quiet", [e["decision"][2] for e in incident["decisions"]])
        # With nothing withdrawn yet, an undated decision has nothing to rest on.
        early = self.review("2026-03-01", ("2026-03-01", "2026-03-01"))
        self.assertEqual((early["status"], early["undated"]), ("no withdrawal recorded", []))
        # A second selected log is read whole too.
        extra = ("org", "sources/more.md")
        row = dict(id="spare", claim=CLAIM, decided_by="person:bob", text="Order a spare.",
                   derived_from=[*PUBLIC, "alarm"])
        self.reader.notes[extra] = "# Decisions\n" + json.dumps(row) + "\n"
        incident = self.review(decisions=(DECISIONS, extra))
        self.assertEqual([u["decision"][2] for u in incident["undated"]],
                         ["quiet", "page", "spare"])
        del self.reader.notes[extra]
        incident = self.review(decisions=(DECISIONS, extra))
        self.assertEqual(incident["gaps"], ["unavailable decision log", "undated decision"])

    def test_a_later_probe_does_not_reach_back_through_an_earlier_decision(self):
        # `carry` continues `derate`, which was decided the day before the probe.
        self.decide("carry", "derate", DECISIONS)
        self.rewrite(dict(on="2026-03-05", decision=[*DECISIONS, "carry"], run="job-8"))
        incident = self.review(incident=("2026-03-05", "2026-03-05"))
        found = {e["decision"][2]: (e["reliance"], [c["run"] for c in e["replaced_by"]])
                 for e in incident["decisions"]}
        self.assertEqual(found, {"carry": (audit.RELIES, []),
                                 "resume": (audit.REPLACED, ["job-11"])})
        self.assertEqual([r["decision"][2] for r in incident["review"]], ["carry"])
        self.assertEqual(incident["status"], "review")
        # The lab's copy on `derate`'s own day is not placed, whatever `carry` names.
        # The reliance shows through the records that were there before.
        for run in ("job-8", "job-12"):
            self.rewrite(dict(on="2026-03-05", decision=[*DECISIONS, "carry"], run=run))
            carry, = [e for e in self.review()["decisions"] if e["decision"][2] == "carry"]
            self.assertEqual((carry["reliance"], carry["via"]["id"], carry["gaps"]),
                             (audit.RELIES, "reused", []))
        # A decision in between that nobody dated places nothing behind it.
        self.decide("loose", "lab")
        self.decide("onward", "loose", DECISIONS)
        self.rewrite(dict(on="2026-03-05", decision=[*DECISIONS, "onward"], run="job-8"))
        incident = self.review()
        onward, = [e for e in incident["decisions"] if e["decision"][2] == "onward"]
        self.assertEqual((onward["reliance"], onward["replaced_by"], onward["via"]["id"]),
                         (audit.RELIES, [], "reused"))
        self.assertEqual([u["decision"][2] for u in incident["undated"]], ["carry", "loose"])
        # Dated a day after the probe, the same link carries it.
        self.rewrite(dict(on="2026-03-05", decision=[*DECISIONS, "onward"], run="job-8"),
                     dict(on="2026-03-05", decision=[*DECISIONS, "loose"], run="job-11"))
        incident = self.review()
        found = {e["decision"][2]: e["reliance"] for e in incident["decisions"]}
        self.assertEqual((found["onward"], found["loose"]), (audit.REPLACED, audit.REPLACED))
        # Dated on the probe's own day, it does not.
        self.rewrite(dict(on="2026-03-05", decision=[*DECISIONS, "onward"], run="job-8"),
                     dict(on="2026-03-04", decision=[*DECISIONS, "loose"], run="job-11"))
        self.assertEqual({e["decision"][2]: e["reliance"] for e in self.review()["decisions"]}
                         ["onward"], audit.RELIES)

    def test_an_undated_link_stays_undated_behind_a_dated_one(self):
        # third (5 March) <- second (no day) <- first (5 March) <- lab, probe on 4 March.
        self.decide("first", "lab")
        self.decide("second", "first", DECISIONS)
        self.decide("third", "second", DECISIONS)
        self.rewrite(dict(on="2026-03-05", decision=[*DECISIONS, "first"], run="job-11"),
                     dict(on="2026-03-05", decision=[*DECISIONS, "third"], run="job-8"))
        incident = self.review(incident=("2026-03-05", "2026-03-05"))
        found = {e["decision"][2]: (e["reliance"], [c["run"] for c in e["replaced_by"]])
                 for e in incident["decisions"]}
        self.assertEqual((found["first"], found["third"]),
                         ((audit.REPLACED, ["job-11"]), (audit.RELIES, [])))
        self.assertEqual([u["decision"][2] for u in incident["undated"]], ["second"])
        # With a day for the link in the middle, the probe is placed for all three.
        self.rewrite(dict(on="2026-03-05", decision=[*DECISIONS, "first"], run="job-11"),
                     dict(on="2026-03-05", decision=[*DECISIONS, "second"], run="job-11"),
                     dict(on="2026-03-05", decision=[*DECISIONS, "third"], run="job-8"))
        incident = self.review(incident=("2026-03-05", "2026-03-05"))
        self.assertEqual({e["reliance"] for e in incident["decisions"]}, {audit.REPLACED})
        self.assertEqual(incident["status"], "no reliance recorded")

    def test_a_decision_dated_before_its_source_places_nothing(self):
        self.decide("loose", "lab")
        self.decide("onward", "loose", DECISIONS)
        self.log = self.log.replace('"through":"2026-03-05"', '"through":"2026-03-07"')
        self.rewrite(dict(on="2026-03-05", decision=[*DECISIONS, "onward"], run="job-8"),
                     dict(on="2026-03-06", decision=[*DECISIONS, "loose"], run="job-11"))
        # On 5 March the later day is not on record. `loose` stands, since `onward`
        # was made from it, and has no day. On 6 March the two days contradict
        # the derivation.
        for day, gaps, missing, undated in (
                ("2026-03-05", [], ["undated decision"], ["loose"]),
                ("2026-03-06", [INVERTED], ["incomplete decision basis"], [])):
            incident = self.review(day, ("2026-03-05", "2026-03-05"))
            onward, = [e for e in incident["decisions"] if e["decision"][2] == "onward"]
            self.assertEqual((onward["reliance"], onward["replaced_by"], onward["gaps"]),
                             (audit.RELIES, [], gaps))
            self.assertEqual((incident["status"], incident["gaps"]), ("partial", missing))
            self.assertEqual([u["decision"][2] for u in incident["undated"]], undated)
            self.assertEqual([r["decision"][2] for r in incident["review"]], ["onward"])

    def test_a_decision_dated_after_the_as_of_day_is_not_there_yet(self):
        self.decide("solo", "lab")
        self.log = self.log.replace('"through":"2026-03-05"', '"through":"2026-03-07"')
        self.rewrite(dict(on="2026-03-06", decision=[*DECISIONS, "solo"], run="job-8"))
        incident = self.review("2026-03-05", ("2026-03-05", "2026-03-05"))
        self.assertEqual((incident["status"], incident["gaps"], incident["undated"]),
                         ("no reliance recorded", [], []))
        self.assertEqual([e["decision"][2] for e in incident["decisions"]], ["resume"])
        incident = self.review("2026-03-06", ("2026-03-06", "2026-03-06"))
        self.assertEqual([(e["decision"][2], e["reliance"]) for e in incident["decisions"]],
                         [("solo", audit.REPLACED)])

    def test_days_out_of_order_leave_every_target_open(self):
        # `derate`, dated 3 March, is now made from `resume`, dated 5 March. The
        # only withdrawal is of the probe, which the row of `derate` does not name.
        lines = self.reader.notes[DECISIONS].splitlines()
        at, = [n for n, line in enumerate(lines) if '"id":"derate"' in line]
        lines[at] = lines[at].replace('["org","sources/reports.md","lab"]',
                                      '["org","sources/choices.md","resume"]')
        self.assertIn('"resume"', lines[at])
        self.reader.notes[DECISIONS] = "\n".join(lines) + "\n"
        self.rewrite(dict(on="2026-03-05", withdraw="job-11", reason="Probe disconnected."),
                     drop=('"withdraw"',))
        incident = self.review(incident=("2026-03-03", "2026-03-03"))
        self.assertEqual([a["target"] for a in incident["affected"]], ["job-11"])
        self.assertEqual([(e["decision"][2], e["target"], e["reliance"], e["via"], e["gaps"])
                          for e in incident["decisions"]],
                         [("derate", "job-11", "unknown", None, [INVERTED])])
        self.assertEqual((incident["status"], incident["gaps"], incident["review"]),
                         ("partial", ["incomplete decision basis"], []))

    def test_a_decision_outside_the_interval_can_show_a_day_is_wrong(self):
        self.decide("first", "lab")
        self.decide("second", "first", DECISIONS)
        self.decide("aside", "first", DECISIONS)
        rows = [dict(on="2026-03-05", decision=[*DECISIONS, "first"], run="job-11"),
                dict(on="2026-03-05", decision=[*DECISIONS, "second"], run="job-8")]
        day = ("2026-03-05", "2026-03-05")
        self.rewrite(*rows)
        incident = self.review(incident=day)
        self.assertEqual({e["decision"][2]: (e["reliance"], e["gaps"])
                          for e in incident["decisions"]},
                         dict.fromkeys(("first", "second", "resume"), (audit.REPLACED, [])))
        # `aside` was made from `first` three days before the day given for `first`.
        # The probe of 4 March may then be later than `first`.
        self.rewrite(*rows, dict(on="2026-03-02", decision=[*DECISIONS, "aside"], run="job-8"))
        incident = self.review(incident=day)
        self.assertEqual({e["decision"][2]: (e["reliance"], e["replaced_by"], e["gaps"])
                          for e in incident["decisions"]},
                         {"first": (audit.RELIES, [], [INVERTED]),
                          "second": (audit.RELIES, [], [INVERTED]),
                          "resume": (audit.REPLACED, incident["decisions"][1]["replaced_by"], [])})
        self.assertEqual((incident["status"], incident["gaps"]),
                         ("partial", ["incomplete decision basis"]))
        self.assertEqual([(r["decision"][2], r["gaps"]) for r in incident["outside_interval"]
                          if r["decision"][2] == "aside"], [("aside", [INVERTED])])
        # With both days outside the interval, neither can be said to be outside.
        incident = self.review(incident=("2026-03-04", "2026-03-04"))
        self.assertEqual({r["decision"][2]: r["gaps"] for r in incident["outside_interval"]},
                         {"hold": [], "derate": [], "inspect": [], "resume": [],
                          "aside": [INVERTED], "first": [INVERTED], "second": [INVERTED]})
        self.assertEqual((incident["status"], incident["gaps"], incident["decisions"]),
                         ("partial", ["incomplete decision basis"], []))

    def test_a_report_that_stood_before_a_probe_does_not_carry_it(self):
        memo = dict(id="memo", claim=CLAIM, certainty="inferred", text="Copied from the lab.",
                    derived_from=[*PUBLIC, "lab"])
        self.reader.notes[PUBLIC] += json.dumps(memo) + "\n"
        self.decide("early", "memo")
        self.decide("carry", "memo")
        rows = [dict(on="2026-03-05", decision=[*DECISIONS, "carry"], run="job-11"),
                dict(on="2026-03-05", withdraw="job-11", reason="Probe disconnected.")]
        day = ("2026-03-05", "2026-03-05")

        def carry(*more):
            self.rewrite(*rows, *more)
            incident = self.review(incident=day)
            return incident, {e["target"]: (e["reliance"], plain(e["via"]), e["gaps"])
                              for e in incident["decisions"] if e["decision"][2] == "carry"}

        # Nothing says when the memo was written: before the probe of 4 March or after.
        incident, found = carry()
        probe = found["job-11"][1]
        self.assertEqual((probe["on"], probe["report"][2]), ("2026-03-04", "lab"))
        self.assertEqual(found, {"job-8": (audit.RELIES, "reused", []),
                                 "job-11": ("unknown", probe, [UNPLACED])})
        self.assertEqual(incident["status"], "partial")
        # A decision made from the memo on 1 March shows that it stood before the probe.
        incident, found = carry(dict(on="2026-03-01", decision=[*DECISIONS, "early"],
                                     run="job-8"))
        self.assertEqual(found, {"job-8": (audit.RELIES, "reused", []),
                                 "job-11": (audit.MENTION, None, [])})
        self.assertEqual((incident["status"], incident["gaps"]), ("review", []))
        last = {a["target"]: [r["decision"][2] for r in a["last_reliance"]]
                for a in incident["affected"]}
        self.assertEqual(last, {"job-8": ["carry", "resume"], "job-11": ["resume"]})
        # A dated row that names the memo itself is no decision and orders nothing.
        incident, found = carry(dict(on="2026-03-01", decision=[*PUBLIC, "memo"], run="job-8"))
        self.assertEqual(found["job-11"], ("unknown", probe, [UNPLACED]))
        # One made on the probe's own day does not: the log has no order within a day.
        for on in ("2026-03-04", "2026-03-05"):
            incident, found = carry(dict(on=on, decision=[*DECISIONS, "early"], run="job-8"))
            self.assertEqual(found["job-11"], ("unknown", probe, [UNPLACED]))
        # Nor does a day that is not yet on record.
        self.rewrite(*rows, dict(on="2026-03-01", decision=[*DECISIONS, "early"], run="job-8"))
        self.log = self.reader.notes[LOG].replace('"on": "2026-03-01", "decision": ["org", '
                                                  '"sources/choices.md", "early"]',
                                                  '"on": "2026-03-06", "decision": ["org", '
                                                  '"sources/choices.md", "early"]')
        self.assertIn('"2026-03-06"', self.log)
        self.reader.notes[LOG] = self.log.replace('"through": "2026-03-05"',
                                                  '"through": "2026-03-06"')
        self.assertIn('"through": "2026-03-06"', self.reader.notes[LOG])
        entry, = [e for e in self.review(incident=day)["decisions"]
                  if (e["decision"][2], e["target"]) == ("carry", "job-11")]
        self.assertEqual((entry["reliance"], entry["gaps"]), ("unknown", [UNPLACED]))

    def test_a_walk_cut_short_still_bounds_what_lies_behind_it(self):
        # carry <- u <- memo <- lab, and k6 <- ... <- k0 <- u. The walk from `k6`
        # stops at the record limit before the memo. It still shows that `u`
        # stood on 1 March, so nothing behind `u` can carry the probe of 4 March.
        memo = dict(id="memo", claim=CLAIM, certainty="inferred", text="Copied from the lab.",
                    derived_from=[*PUBLIC, "lab"])
        self.reader.notes[PUBLIC] += json.dumps(memo) + "\n"
        self.decide("u", "memo")
        self.decide("carry", "u", DECISIONS)
        for n, source in enumerate(["u", *("k%d" % n for n in range(6))]):
            self.decide("k%d" % n, source, DECISIONS)
        rows = [dict(on="2026-03-05", decision=[*DECISIONS, "carry"], run="job-11"),
                dict(on="2026-03-05", withdraw="job-11", reason="Probe disconnected.")]
        day = ("2026-03-05", "2026-03-05")

        def carry(*more):
            self.rewrite(*rows, *more)
            with patch.object(audit, "MAX_RECORDS", 8):
                incident = self.review(incident=day)
            return incident, {e["target"]: (e["reliance"], e["gaps"])
                              for e in incident["decisions"] if e["decision"][2] == "carry"}

        incident, found = carry()
        self.assertEqual(found, {"job-8": (audit.RELIES, []), "job-11": ("unknown", [UNPLACED])})
        incident, found = carry(dict(on="2026-03-01", decision=[*DECISIONS, "k6"], run="job-8"))
        self.assertEqual(found, {"job-8": (audit.RELIES, []), "job-11": (audit.MENTION, [])})
        self.assertEqual([r["gaps"] for r in incident["outside_interval"]
                          if r["decision"][2] == "k6"], [["record limit"]])
        self.assertEqual(incident["status"], "partial")

    def test_a_day_shown_by_a_cut_walk_reaches_the_records_another_walk_shows(self):
        # k6 <- ... <- k0 <- u <- resume, and carry <- u. The walk from `k6` stops
        # at the record limit on `u`. It shows that `u` stood on 1 March, and
        # the walks from `carry` and `u` show that `u` was made from `resume`. So
        # `resume` stood on 1 March too, before the probe and before its own day.
        self.decide("u", "resume", DECISIONS)
        self.decide("carry", "u", DECISIONS)
        for n, source in enumerate(["u", *("k%d" % n for n in range(6))]):
            self.decide("k%d" % n, source, DECISIONS)
        carry = dict(on="2026-03-05", decision=[*DECISIONS, "carry"], run="job-8")
        k6 = dict(on="2026-03-01", decision=[*DECISIONS, "k6"], run="job-8")

        def review(*rows):
            self.rewrite(*rows)
            with patch.object(audit, "MAX_RECORDS", 8):
                incident = self.review()
            self.assertEqual([a["target"] for a in incident["affected"]], ["job-8"])
            return incident, {e["decision"][2]: (e["reliance"], e["replaced_by"], e["gaps"])
                              for e in incident["decisions"]}

        # Without the day of `k6` the days agree, and the probe replaces the reading.
        incident, found = review(carry)
        self.assertEqual([c["run"] for c in found["resume"][1]], ["job-11"])
        self.assertEqual((found["resume"][0], found["resume"][2]), (audit.REPLACED, []))
        self.assertEqual(found["carry"], (audit.RELIES, [], []))
        self.assertEqual([r["decision"][2] for r in incident["review"]],
                         ["hold", "derate", "carry"])
        # The link from `u` to `resume` counts whichever walk shows it: the walk
        # from `carry`, or the walk from `u` itself, which has no day.
        for rows, relying in (((carry, k6), ["carry", "resume"]), ((k6,), ["resume"])):
            incident, found = review(*rows)
            self.assertEqual(found["resume"], (audit.RELIES, [], [INVERTED]))
            self.assertEqual(found["k6"], ("unknown", [], ["record limit", INVERTED]))
            self.assertEqual(found.get("carry"), (audit.RELIES, [], [INVERTED])
                             if "carry" in relying else None)
            self.assertEqual([(r["decision"][2], r["target"]) for r in incident["review"]],
                             [(name, "job-8") for name in ["hold", "derate", *relying]])
            affected, = incident["affected"]
            self.assertEqual([r["decision"][2] for r in affected["last_reliance"]], relying)
            self.assertEqual(incident["status"], "partial")
            self.assertEqual({u["decision"][2]: INVERTED in u["gaps"]
                              for u in incident["undated"]},
                             dict.fromkeys(["u", *("k%d" % n for n in range(6)),
                                            *(["carry"] if "carry" not in relying else [])],
                                           True))
        # The day goes on over every link shown, not just the first: u <- v <- resume.
        self.setUp()
        self.decide("v", "resume", DECISIONS)
        self.decide("u", "v", DECISIONS)
        for n, source in enumerate(["u", *("k%d" % n for n in range(6))]):
            self.decide("k%d" % n, source, DECISIONS)
        incident, found = review(k6)
        self.assertEqual(found["resume"], (audit.RELIES, [], [INVERTED]))
        self.assertEqual(found["k6"], ("unknown", [], ["record limit", INVERTED]))

    def test_a_day_goes_round_a_cycle_once(self):
        # k6 <- ... <- k0 <- x <- y <- x. The walk from `k6` stops on `x`, and the
        # walks from `x` and `y` show the cycle. The day of `k6` goes round it and ends.
        self.decide("x", "y", DECISIONS)
        self.decide("y", "x", DECISIONS)
        for n, source in enumerate(["x", *("k%d" % n for n in range(6))]):
            self.decide("k%d" % n, source, DECISIONS)
        self.rewrite(dict(on="2026-03-01", decision=[*DECISIONS, "k6"], run="job-8"),
                     dict(on="2026-03-03", decision=[*DECISIONS, "x"], run="job-8"),
                     dict(on="2026-03-05", decision=[*DECISIONS, "y"], run="job-8"))
        with patch.object(audit, "MAX_RECORDS", 8):
            incident = self.review()
        found = {e["decision"][2]: (e["reliance"], e["gaps"]) for e in incident["decisions"]}
        self.assertEqual({name: found[name] for name in ("k6", "x", "y")},
                         {"k6": ("unknown", ["record limit", INVERTED]),
                          "x": ("unknown", ["cycle", INVERTED]),
                          "y": ("unknown", ["cycle", INVERTED])})
        self.assertEqual([r["decision"][2] for r in incident["review"]], ["hold", "derate"])
        # On one day the two contradict nothing. The search for a wrong day ends too.
        self.rewrite(dict(on="2026-03-03", decision=[*DECISIONS, "x"], run="job-8"),
                     dict(on="2026-03-03", decision=[*DECISIONS, "y"], run="job-8"))
        with patch.object(audit, "MAX_RECORDS", 8):
            incident = self.review()
        found = {e["decision"][2]: (e["reliance"], e["gaps"]) for e in incident["decisions"]}
        self.assertEqual((found["x"], found["y"]), (("unknown", ["cycle"]),) * 2)

    def test_a_walk_cut_short_keeps_a_contradiction_another_walk_shows(self):
        # d6 <- ... <- d1 <- derate (all 3 March) <- lab <- hold (5 March). The walk
        # from `d6` stops at the record limit on the lab's report, before `hold`.
        # The walk from `derate` shows the day of `hold`, which contradicts them all.
        self.repoint(PUBLIC, "lab", (*DECISIONS, "hold"))
        log = self.log.replace('{"on":"2026-03-01","decision":["org","sources/choices.md","hold"]',
                               '{"on":"2026-03-05","decision":["org","sources/choices.md","hold"]')
        log = log.replace('{"on":"2026-03-04","report":["org","sources/reports.md","lab"]',
                          '{"on":"2026-03-02","report":["org","sources/reports.md","lab"]')
        self.assertEqual(sum(a != b for a, b in zip(log.splitlines(), self.log.splitlines())), 2)
        self.log = log
        names = ["d%d" % n for n in range(1, 7)]
        for name, source in zip(names, ["derate", *names]):
            self.decide(name, source, DECISIONS)
        rows = [dict(on="2026-03-05", withdraw="job-11", reason="Probe disconnected."),
                *(dict(on="2026-03-03", decision=[*DECISIONS, name], run="job-11")
                  for name in names)]

        def sixth():
            self.rewrite(*rows)
            with patch.object(audit, "MAX_RECORDS", 8):
                incident = self.review(incident=("2026-03-03", "2026-03-03"))
            self.assertEqual([a["target"] for a in incident["affected"]], ["job-8", "job-11"])
            return incident, {e["target"]: (e["reliance"], e["gaps"])
                              for e in incident["decisions"] if e["decision"][2] == "d6"}

        incident, found = sixth()
        cut = ["record limit", INVERTED, UNPLACED]
        self.assertEqual(found, {"job-8": ("unknown", cut), "job-11": ("unknown", cut)})
        self.assertNotIn("d6", [r["decision"][2] for r in incident["review"]])
        last = {a["target"]: [r["decision"][2] for r in a["last_reliance"]]
                for a in incident["affected"]}
        self.assertEqual(last, {"job-8": ["d1", "d2", "d3", "d4", "derate"], "job-11": []})
        self.assertEqual([r["target"] for r in incident["review"]], ["job-8"] * 5)
        self.assertEqual(incident["status"], "partial")
        # With `hold` on the first day the days agree. The cut walk then shows a
        # reliance on the probe, which stays for review with its gap.
        self.log = self.log.replace(
            '{"on":"2026-03-05","decision":["org","sources/choices.md","hold"]',
            '{"on":"2026-03-01","decision":["org","sources/choices.md","hold"]')
        incident, found = sixth()
        self.assertEqual(found, {"job-8": ("unknown", ["record limit", UNPLACED]),
                                 "job-11": (audit.RELIES, ["record limit"])})
        self.assertIn(dict(on="2026-03-03", decision=[*DECISIONS, "d6"]),
                      incident["affected"][1]["last_reliance"])

    def test_an_unread_decision_outside_the_interval_is_a_gap(self):
        self.decide("far", "ghost")
        self.rewrite(dict(on="2026-03-02", decision=[*DECISIONS, "far"], run="job-8"))
        incident = self.review(incident=("2026-03-05", "2026-03-05"))
        self.assertEqual({r["decision"][2]: r["gaps"] for r in incident["outside_interval"]},
                         {"hold": [], "derate": [], "inspect": [],
                          "far": ["unavailable record"]})
        self.assertNotIn("verification unresolved", json.dumps(incident))
        self.assertEqual((incident["status"], incident["gaps"]),
                         ("partial", ["incomplete decision basis"]))
        self.assertEqual([e["decision"][2] for e in incident["decisions"]], ["resume"])
        # A dated row for a report is no decision, inside the interval or outside.
        self.rewrite(dict(on="2026-03-02", decision=[*PUBLIC, "cautious"], run="job-8"))
        incident = self.review(incident=("2026-03-05", "2026-03-05"))
        self.assertEqual([r["gaps"] for r in incident["outside_interval"]
                          if r["decision"][2] == "cautious"],
                         [["not a decision on this claim"]])
        self.assertEqual((incident["status"], incident["gaps"], incident["unselected_logs"]),
                         ("partial", ["decision log outside selection",
                                      "incomplete decision basis", "undated decision"],
                          [list(PUBLIC)]))
        self.assertEqual([u["decision"][2] for u in incident["undated"]], ["far"])
        # Before any withdrawal there is nothing to order, and nothing is opened.
        self.rewrite(dict(on="2026-03-02", decision=[*DECISIONS, "far"], run="job-8"),
                     drop=('"withdraw"',))
        reads = len(self.reader.reads)
        quiet = self.review(incident=("2026-03-05", "2026-03-05"))
        self.assertEqual((quiet["status"], quiet["gaps"]), ("no withdrawal recorded", []))
        self.assertEqual({r["decision"][2]: r["gaps"] for r in quiet["outside_interval"]},
                         dict.fromkeys(("hold", "derate", "inspect", "far"), []))
        self.assertNotIn(DECISIONS, self.reader.reads[reads:])

    def test_one_id_in_two_logs_is_two_decisions(self):
        self.decide("carry", "cautious")
        self.decide("carry", "dissent", log=MORE)
        third = ("org", "sources/third.md")
        self.decide("carry", "alarm", log=third)
        logs = (DECISIONS, MORE, third)
        self.rewrite(*(dict(on="2026-03-05", decision=[*log, "carry"], run="job-8")
                       for log in logs))
        incident = self.review(decisions=logs)
        found = {tuple(e["decision"]): (e["reliance"], e["record"]["loc"]["note"],
                                        e["record"]["text"])
                 for e in incident["decisions"] if e["decision"][2] == "carry"}
        self.assertEqual(found, {
            (*DECISIONS, "carry"): (audit.RELIES, DECISIONS[1], "Act on cautious."),
            (*MORE, "carry"): (audit.MENTION, MORE[1], "Act on dissent."),
            (*third, "carry"): (audit.RELIES, third[1], "Act on alarm.")})
        self.assertEqual([a["last_reliance"] for a in incident["affected"]],
                         [[dict(on="2026-03-05", decision=[*DECISIONS, "carry"]),
                           dict(on="2026-03-05", decision=[*third, "carry"])]])
        self.assertEqual([r["decision"] for r in incident["review"]][-2:],
                         [[*DECISIONS, "carry"], [*third, "carry"]])

    def test_the_demo_finds_every_decision_by_name(self):
        ids = [json.loads(line)["id"]
               for line in (HERE / "eval/choices.md").read_text().splitlines()
               if line.startswith("{")]
        self.assertEqual(sorted(ids), sorted(relay.DECISIONS))
        for name in ids + ["lab"]:
            cmd = relay.command("exograph", "root", "person:alex", name, name)
            note = "sources/choices.md" if name in ids else "sources/reports.md"
            for flag in ("--tip", "--compare"):
                self.assertEqual(cmd[cmd.index(flag) + 1:][:3], ["org", note, name])

    def repoint(self, note, name, source):
        """Give one record another source, as the note would stand with it."""
        lines = self.reader.notes[note].splitlines()
        at, = [n for n, line in enumerate(lines) if '"id":"%s"' % name in line]
        row = json.loads(lines[at])
        row["derived_from"] = list(source)
        lines[at] = json.dumps(row, separators=(",", ":"))
        self.reader.notes[note] = "\n".join(lines) + "\n"

    def test_a_compared_report_stood_at_the_start_and_carries_no_later_probe(self):
        # The field report now copies the lab's. Both are compared, so the history
        # holds that both stood on its first day, before the probe of 4 March.
        self.repoint(PUBLIC, "alarm", (*PUBLIC, "lab"))
        self.decide("carry", "alarm")
        rows = [dict(on="2026-03-05", decision=[*DECISIONS, "carry"], run="job-8"),
                dict(on="2026-03-05", decision=[*DECISIONS, "carry"], run="job-11")]
        self.rewrite(*rows)
        result = self.compare(incident=("2026-03-05", "2026-03-05"))
        self.assertEqual(result["support"]["right"]["status"], "unsupported")
        incident = result["incident"]
        found = {e["decision"][2]: (e["reliance"], [c["run"] for c in e["replaced_by"]])
                 for e in incident["decisions"]}
        self.assertEqual(found, {"carry": (audit.RELIES, []),
                                 "resume": (audit.REPLACED, ["job-11"])})
        self.assertEqual((incident["status"], [r["decision"][2] for r in incident["review"]]),
                         ("review", ["carry"]))
        # If the probe is withdrawn too, `carry` only names it.
        self.rewrite(*rows, dict(on="2026-03-05", withdraw="job-11", reason="Probe disconnected."))
        incident = self.review(incident=("2026-03-05", "2026-03-05"))
        self.assertEqual([(e["target"], e["reliance"], e["via"], e["gaps"])
                          for e in incident["decisions"] if e["decision"][2] == "carry"],
                         [("job-8", audit.RELIES, incident["decisions"][0]["via"], []),
                          ("job-11", audit.MENTION, None, [])])
        self.assertEqual((incident["status"], incident["gaps"]), ("review", []))

    def test_a_compared_report_made_from_a_decision_fixes_its_day(self):
        # The field report is now made from `resume`. The history holds that the
        # report and all above it stood on 1 March. The row dates `resume` 5 March.
        self.repoint(PUBLIC, "alarm", (*DECISIONS, "resume"))
        day = ("2026-03-05", "2026-03-05")
        incident = self.review(incident=day)
        self.assertEqual([(e["decision"][2], e["reliance"], e["replaced_by"], e["gaps"])
                          for e in incident["decisions"]],
                         [("resume", audit.RELIES, [], [INVERTED])])
        self.assertEqual((incident["status"], incident["gaps"]),
                         ("partial", ["incomplete decision basis"]))
        # A day earlier that row is not on record, and `resume` has no day at all.
        early = self.review("2026-03-04", ("2026-03-04", "2026-03-04"))
        self.assertEqual((early["decisions"], early["gaps"]), ([], ["undated decision"]))
        self.assertEqual([(u["decision"][2], u["gaps"]) for u in early["undated"]],
                         [("resume", [])])
        # Dated on the first day it agrees with the history. The probe came later.
        self.log = self.log.replace('{"on":"2026-03-05","decision":["org","sources/choices.md",'
                                    '"resume"]', '{"on":"2026-03-01","decision":["org",'
                                    '"sources/choices.md","resume"]')
        self.reader.notes[LOG] = self.log
        self.assertIn('"2026-03-01","decision":["org","sources/choices.md","resume"]', self.log)
        incident = self.review(incident=("2026-03-01", "2026-03-01"))
        self.assertEqual({e["decision"][2]: (e["reliance"], e["replaced_by"], e["gaps"])
                          for e in incident["decisions"]},
                         dict.fromkeys(("hold", "resume"), (audit.RELIES, [], [])))
        self.assertEqual((incident["status"], incident["gaps"]), ("review", []))

    def test_a_day_out_of_order_above_a_report_places_nothing_on_it(self):
        # derate (3 March) <- lab <- hold (5 March) <- cautious. The lab's copy of
        # the probe is dated 2 March, before both, and withdrawn on 5 March.
        self.repoint(PUBLIC, "lab", (*DECISIONS, "hold"))
        log = self.log.replace('{"on":"2026-03-01","decision":["org","sources/choices.md","hold"]',
                               '{"on":"2026-03-05","decision":["org","sources/choices.md","hold"]')
        log = log.replace('{"on":"2026-03-04","report":["org","sources/reports.md","lab"]',
                          '{"on":"2026-03-02","report":["org","sources/reports.md","lab"]')
        self.assertEqual(sum(a != b for a, b in zip(log.splitlines(), self.log.splitlines())), 2)
        self.log = log
        gone = dict(on="2026-03-05", withdraw="job-11", reason="Probe disconnected.")
        day = ("2026-03-03", "2026-03-03")

        def derate(*rows):
            self.rewrite(gone, *rows)
            incident = self.review(incident=day)
            return incident, {e["target"]: (e["reliance"], e["gaps"])
                              for e in incident["decisions"] if e["decision"][2] == "derate"}

        for rows in ([], [dict(on="2026-03-03", decision=[*DECISIONS, "derate"], run="job-11")]):
            incident, found = derate(*rows)
            self.assertEqual(found, {"job-8": (audit.RELIES, [INVERTED]),
                                     "job-11": ("unknown", [INVERTED, UNPLACED])})
            self.assertEqual(incident["status"], "partial")
            self.assertEqual([a["last_reliance"] for a in incident["affected"]],
                             [[dict(on="2026-03-03", decision=[*DECISIONS, "derate"])], []])
        # The lab's copy on the very day of `derate`, named by its row, fares no better.
        log = self.log.replace('{"on":"2026-03-02","report":["org","sources/reports.md","lab"]',
                               '{"on":"2026-03-03","report":["org","sources/reports.md","lab"]')
        self.assertNotEqual(log, self.log)
        self.log = log
        incident, found = derate(dict(on="2026-03-03", decision=[*DECISIONS, "derate"],
                                      run="job-11"))
        self.assertEqual(found["job-11"], ("unknown", [INVERTED, UNPLACED]))
        # With `hold` on the first day, where the history has it, the days agree.
        self.log = self.log.replace(
            '{"on":"2026-03-05","decision":["org","sources/choices.md","hold"]',
            '{"on":"2026-03-01","decision":["org","sources/choices.md","hold"]')
        incident, found = derate(dict(on="2026-03-03", decision=[*DECISIONS, "derate"],
                                      run="job-11"))
        self.assertEqual(found, {"job-8": (audit.RELIES, []), "job-11": (audit.RELIES, [])})
        self.log = self.log.replace(
            '{"on":"2026-03-03","report":["org","sources/reports.md","lab"]',
            '{"on":"2026-03-02","report":["org","sources/reports.md","lab"]')
        incident, found = derate()
        self.assertEqual(found, {"job-8": (audit.RELIES, []), "job-11": (audit.RELIES, [])})
        self.assertEqual(incident["status"], "review")

    def test_a_log_the_history_names_must_be_selected(self):
        more = MORE
        rows = self.reader.notes[DECISIONS].splitlines()
        hold = next(row for row in rows if '"id":"hold"' in row)
        self.reader.notes[DECISIONS] = "\n".join(row for row in rows if row != hold) + "\n"
        quiet = dict(id="quiet", claim=CLAIM, decided_by="person:bob", text="Stay quiet.",
                     derived_from=[*PUBLIC, "cautious"])
        self.reader.notes[more] = "# Decisions\n" + hold + "\n" + json.dumps(quiet) + "\n"
        self.log = self.log.replace('["org","sources/choices.md","hold"]',
                                    '["org","sources/more.md","hold"]')
        self.reader.notes[LOG] = self.log
        day = ("2026-03-05", "2026-03-05")
        incident = self.review(incident=day)
        self.assertEqual(incident["status"], "partial")
        self.assertEqual(incident["gaps"], ["decision log outside selection",
                                            "incomplete decision basis"])
        self.assertEqual(incident["unselected_logs"], [list(more)])
        self.assertEqual(incident["outside_interval"][0], dict(
            on="2026-03-01", decision=[*more, "hold"], runs=["job-8"],
            gaps=["source outside selection or ambiguous role"]))
        self.assertNotIn(more, self.reader.reads)
        self.assertNotIn("Stay quiet", json.dumps(incident))
        both = self.review(incident=day, decisions=(DECISIONS, more))
        self.assertEqual((both["gaps"], both["unselected_logs"]), (["undated decision"], []))
        self.assertEqual([u["decision"] for u in both["undated"]], [[*more, "quiet"]])
        # A row dated after the as-of day still names its log.
        self.rewrite(dict(on="2026-03-05", decision=["org", "sources/later.md", "x"], run="job-8"))
        early = self.review("2026-03-03", ("2026-03-02", "2026-03-03"),
                            decisions=(DECISIONS, more))
        self.assertEqual(early["unselected_logs"], [["org", "sources/later.md"]])
        self.assertEqual(self.review("2026-03-01", ("2026-03-01", "2026-03-01"))["gaps"], [])

    def test_a_same_day_copy_is_not_placed(self):
        # A copied run that the decision's row does not name may have come after it.
        self.log = self.log.replace('"on":"2026-03-03","decision":["org","sources/choices.md",'
                                    '"derate"]', '"on":"2026-03-04","decision":["org",'
                                    '"sources/choices.md","derate"]')
        self.rewrite(dict(on="2026-03-05", withdraw="job-11", reason="Probe disconnected."))
        incident = self.review(incident=("2026-03-04", "2026-03-04"))
        self.assertEqual([(e["target"], e["reliance"], e["gaps"]) for e in incident["decisions"]],
                         [("job-8", audit.RELIES, []), ("job-11", "unknown", [UNPLACED])])
        self.assertEqual(incident["decisions"][1]["via"]["on"], "2026-03-04")
        self.assertEqual(incident["status"], "partial")
        self.assertEqual([r["target"] for r in incident["review"]], ["job-8"])
        # Named in the decision's own row, the same run is an explicit reliance.
        self.rewrite(dict(on="2026-03-05", withdraw="job-11", reason="Probe disconnected."),
                     dict(on="2026-03-04", decision=[*DECISIONS, "derate"], run="job-11"))
        incident = self.review(incident=("2026-03-04", "2026-03-04"))
        self.assertEqual([(e["target"], e["reliance"], e["gaps"]) for e in incident["decisions"]],
                         [("job-8", audit.RELIES, []), ("job-11", audit.RELIES, [])])
        self.assertEqual(incident["status"], "review")

    def test_no_order_within_a_day(self):
        self.decide("rush", "lab")
        self.decide("prompt", "lab")
        self.rewrite(dict(on="2026-03-04", decision=[*DECISIONS, "rush"], run="job-11"),
                     dict(on="2026-03-02", decision=[*DECISIONS, "prompt"], run="job-8"))
        incident = self.review()
        found = {e["decision"][2]: (e["reliance"], e["timing"]) for e in incident["decisions"]}
        # The probe was logged the same day: nothing shows that it came first.
        self.assertEqual(found["rush"], (audit.RELIES, "after withdrawal"))
        self.assertEqual(found["prompt"], (audit.RELIES, "withdrawal day"))
        self.assertEqual(found["resume"], (audit.REPLACED, "after withdrawal"))
        self.assertEqual([r["decision"][2] for r in incident["affected"][0]["last_reliance"]],
                         ["rush"])
        # Two decisions on the last day are both last.
        self.decide("twin", "reused")
        self.rewrite(dict(on="2026-03-03", decision=[*DECISIONS, "twin"], run="job-8"))
        last = self.review()["affected"][0]["last_reliance"]
        self.assertEqual([r["decision"][2] for r in last], ["derate", "twin"])
        # After the probe, a decision on a report that never cited it still relies.
        self.decide("stale", "cautious")
        self.rewrite(dict(on="2026-03-05", decision=[*DECISIONS, "stale"], run="job-8"))
        affected, = self.review()["affected"]
        self.assertEqual(affected["restoration"]["on"], "2026-03-04")
        self.assertEqual(affected["last_reliance"],
                         [dict(on="2026-03-05", decision=[*DECISIONS, "stale"])])
        self.reader.reads.clear()
        with self.assertRaises(ValueError):
            self.compare(incident=("2026-03-05", "2026-03-04"))
        self.assertEqual(self.reader.reads, [])

    def test_a_same_day_copy_counts_only_right_under_a_decision_with_a_sound_day(self):
        self.decide("rush", "lab")
        self.decide("relay", "rush", DECISIONS)
        gone = dict(on="2026-03-05", withdraw="job-11", reason="Probe disconnected.")

        def found(*rows):
            self.rewrite(gone, *rows)
            return {(e["decision"][2], e["target"]): (e["reliance"], e["gaps"])
                    for e in self.review()["decisions"]}

        def row(on, name, run):
            return dict(on=on, decision=[*DECISIONS, name], run=run)

        # The probe of 4 March is on the lab report. `rush` is made from that report.
        self.assertEqual(found(row("2026-03-04", "rush", "job-11"))["rush", "job-11"],
                         (audit.RELIES, []))
        self.assertEqual(found(row("2026-03-04", "rush", "job-9"))["rush", "job-11"],
                         ("unknown", [UNPLACED]))
        # `relay` is made from `rush` that same day. Its row cannot order the other two.
        both = found(row("2026-03-04", "rush", "job-9"), row("2026-03-04", "relay", "job-11"))
        self.assertEqual((both["rush", "job-11"], both["relay", "job-11"]),
                         (("unknown", [UNPLACED]), ("unknown", [UNPLACED])))
        # A day later the probe is placed for both.
        both = found(row("2026-03-05", "rush", "job-9"), row("2026-03-05", "relay", "job-11"))
        self.assertEqual((both["rush", "job-11"], both["relay", "job-11"]),
                         ((audit.RELIES, []), (audit.RELIES, [])))
        # `rush` is dated after `relay`, which was made from it. Then even a copy
        # from before both days is not placed, whatever the row names.
        early = dict(on="2026-03-02", report=[*PUBLIC, "lab"], run="job-9", text="Second try.")
        lost = dict(on="2026-03-03", withdraw="job-9", reason="Wrong relay.")
        both = found(early, lost, row("2026-03-05", "rush", "job-9"),
                     row("2026-03-03", "relay", "job-9"))
        self.assertEqual((both["rush", "job-9"], both["relay", "job-9"]),
                         (("unknown", [INVERTED, UNPLACED]), ("unknown", [INVERTED, UNPLACED])))
        both = found(early, lost, row("2026-03-05", "rush", "job-9"),
                     row("2026-03-05", "relay", "job-9"))
        self.assertEqual((both["rush", "job-9"], both["relay", "job-9"]),
                         ((audit.RELIES, []), (audit.RELIES, [])))

    def test_a_report_copying_a_run_later_carries_it_to_later_decisions(self):
        self.decide("mute", "alarm")
        self.decide("early", "alarm")
        self.rewrite(dict(on="2026-03-04", report=[*PUBLIC, RIGHT], run="job-11", text="Copied."),
                     dict(on="2026-03-05", withdraw="job-11", reason="Probe disconnected."),
                     dict(on="2026-03-05", decision=[*DECISIONS, "mute"], run="job-11"),
                     dict(on="2026-03-03", decision=[*DECISIONS, "early"], run="job-8"))
        found = {}
        for entry in self.review()["decisions"]:
            found.setdefault(entry["decision"][2], []).append((entry["target"], entry["reliance"]))
        self.assertEqual(found["mute"], [("job-8", audit.RELIES), ("job-11", audit.RELIES)])
        self.assertEqual(found["early"], [("job-8", audit.RELIES)])

    def test_decision_rows_are_validated_with_the_whole_log(self):
        row = dict(on="2026-03-03", decision=[*DECISIONS, "derate"], run="job-9")
        for bad in (dict(row, text="Derate."), dict(row, decision="derate"),
                    dict(row, decision=[*DECISIONS]), dict(row, decision=[*DECISIONS, " x"]),
                    dict(row, run=""), dict(row, on="2026-03-04"), dict(row, run="job-8"),
                    dict(row, on="2026-03-06", decision=[*DECISIONS, "new"]),
                    dict(row, report=[*PUBLIC, LEFT])):
            with self.subTest(bad=bad):
                self.rewrite(bad)
                for day in ("2026-03-01", "2026-03-05"):
                    self.assert_unknown(self.compare(day))
        self.rewrite(row)
        self.assertEqual(self.review()["status"], "review")
        self.reader.notes[LOG] = self.log.replace('"events":7', '"events":6')
        self.assert_unknown(self.compare())
        self.reader.notes[LOG] = self.log
        self.assert_unknown(self.compare("2026-03-06"), "outside history coverage")
        self.assert_unknown(self.compare(right="loop-a"), "incomplete comparison")
        del self.reader.notes[LOG]
        self.assert_unknown(self.compare())
        with self.assertRaises(ValueError):
            self.compare(incident=("2026-03-05", "2026-03-01"))
        with self.assertRaises(ValueError):
            self.compare(incident=("2026-03-01", "2026-03-32"))

    def test_an_unresolved_later_receipt_leaves_the_review_unknown(self):
        runs = self.reader.notes[RUNS]
        self.reader.notes[RUNS] = runs.replace("job-11", "elsewhere")
        self.assertEqual(self.review("2026-03-03", ("2026-03-01", "2026-03-03"))["status"],
                         "review")
        self.assert_unknown(self.compare(), "unresolved observation")

    def test_unmeasured_premise(self):
        log = self.log.replace('"lab"', '"bulletin"').replace('"alarm"', '"dissent"')
        log = log.replace('"bench"', '"guess"').replace('"job-8"', '"job-10"')
        self.log = log.replace('"decision":["org","sources/choices.md","hold"]',
                               '"decision":["org","sources/choices.md","shutdown"]')
        self.rewrite(drop=['"job-11"', '"report"', '"derate"'])
        origin = [*PUBLIC, "guess"]
        incident = self.review(left="bulletin", right="dissent")
        affected, = incident["affected"]
        self.assertEqual((affected["target"], affected["restoration"]), (origin, None))
        self.assertEqual([(e["decision"][2], e["target"], e["reliance"], e["via"]["id"])
                          for e in incident["decisions"]],
                         [("shutdown", origin, audit.RELIES, "guess"),
                          ("inspect", origin, audit.RELIES, "guess")])
        self.assertEqual(incident["review"][0]["timing"], "before withdrawal")
        self.assert_source(incident["decisions"][0]["via"])
        self.rewrite(drop=['"job-11"', '"report"', '"derate"', '"shutdown"'])
        incident = self.review(left="bulletin", right="dissent")
        self.assertEqual([(u["decision"][2], u["targets"]) for u in incident["undated"]],
                         [("shutdown", [origin])])

    def test_a_decision_row_makes_no_run_withdrawable(self):
        # Only the two reports' own citations do. A decision may be about another
        # claim, where the same label names another execution.
        self.decide("probe", "field")
        for rows in ([dict(on="2026-03-03", decision=[*DECISIONS, "probe"], run="job-10"),
                      dict(on="2026-03-04", withdraw="job-10", reason="Wrong relay.")],
                     [dict(on="2026-03-01", decision=[*DECISIONS, "elsewhere"], run="job-11"),
                      dict(on="2026-03-02", withdraw="job-11", reason="Wrong relay.")]):
            self.rewrite(*rows)
            for day in ("2026-03-01", "2026-03-05"):
                self.assert_unknown(self.compare(day))
            self.rewrite(rows[0])
            incident = self.review()
            self.assertEqual([a["target"] for a in incident["affected"]], ["job-8"])
            self.assertEqual([(e["decision"][2], e["reliance"]) for e in incident["decisions"]
                              if e["decision"][2] == "resume"], [("resume", audit.REPLACED)])

    def test_decision_rows_leave_the_support_report_alone(self):
        plain = ("org", "sources/history.md")
        self.reader.notes[plain] = (HERE / "eval/history.md").read_text()
        for day in DAYS:
            old = audit.compare(self.reader, (*PUBLIC, LEFT), (*PUBLIC, RIGHT), [PUBLIC], [],
                                [RUNS], day, plain)
            new = self.compare(day, None)
            self.assertNotIn("incident", new)
            keys = ("status", "left", "right", "shared_runs", "withdrawn_runs", "premise")
            self.assertEqual([old["support"][k] for k in keys], [new["support"][k] for k in keys])
            strip = lambda rows: [{k: v for k, v in row.items() if k != "loc"} for row in rows]
            for kind in ("withdrawals", "observations"):
                self.assertEqual(strip(old["support"][kind]), strip(new["support"][kind]))
            # A history that dates no decision cannot place the ones in the log.
            self.reader.notes[LOG] = self.reader.notes[plain]
            bare = self.review(day, (WHOLE[0], day))
            self.assertEqual((bare["decisions"], bare["review"]), ([], []))
            withdrawn = day > "2026-03-01"
            self.assertEqual(bare["status"], "partial" if withdrawn else "no withdrawal recorded")
            self.assertEqual([(u["decision"][2], u["targets"]) for u in bare["undated"]],
                             [(name, ["job-8"]) for name in ("hold", "derate", "resume")
                              if withdrawn])
            # With no decision resting on the run, the same history gives a negative.
            whole = self.reader.notes[DECISIONS]
            self.reader.notes[DECISIONS] = "\n".join(whole.splitlines()[:3]) + "\n"
            bare = self.review(day, (WHOLE[0], day))
            self.assertEqual(bare["status"], "no reliance recorded" if withdrawn
                             else "no withdrawal recorded")
            self.assertEqual(bare["gaps"] + bare["undated"] + bare["decisions"], [])
            self.reader.notes[DECISIONS] = whole
            self.reader.notes[LOG] = self.log

    def test_usage_errors(self):
        for script, args, message in (
                ("relay.py", ["--compare", "alarm", "--incident", *WHOLE],
                 "--incident requires --as-of"),
                ("relay.py", ["--compare", "alarm", "--as-of", WHOLE[1], "--incident",
                              *WHOLE[::-1]], "FROM no later than THROUGH"),
                ("relay.py", ["--compare", "alarm", "--as-of", WHOLE[1], "--incident",
                              "2026-03-01", "2026-03-32"], "invalid day value"),
                ("relay.py", ["--compare", "alarm", "--as-of", "2026-3-5", "--incident",
                              *WHOLE], "invalid day value"),
                ("audit.py", ["--root", "unused", "--as", "person:alex", "--tip", *PUBLIC, LEFT,
                              "--compare", *PUBLIC, RIGHT, "--incident", *WHOLE],
                 "--incident requires --as-of"),
                ("audit.py", ["--root", "unused", "--as", "person:alex", "--tip", *PUBLIC, LEFT,
                              "--compare", *PUBLIC, RIGHT, "--as-of", WHOLE[1], "--history", *LOG,
                              "--incident", *WHOLE[::-1]], "FROM no later than THROUGH"),
                ("audit.py", ["--root", "unused", "--as", "person:alex", "--tip", *PUBLIC, LEFT,
                              "--compare", *PUBLIC, RIGHT, "--as-of", WHOLE[1], "--history", *LOG,
                              "--incident", "2026-03-01", "March"], "invalid day value")):
            cmd = [sys.executable, "-B", HERE / script, "--binary", "unused", *args]
            proc = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 2)
            self.assertIn(message, proc.stderr)
            self.assertEqual(proc.stdout, "")

    def test_random_logs_against_the_second_model(self):
        rng = random.Random(1368)
        pool = {"d%d" % n: base for n, base in enumerate(
            sorted(ANCESTRY) * 2 + ["lab", "alarm", "memo", "echo"] * 3)}
        # Decisions that continue an earlier decision, up to three links deep.
        for n in range(12):
            pool["c%d" % n] = rng.choice(sorted(pool))
        self.reader.notes[RUNS] += self.reader.notes[RUNS].splitlines()[-1].replace(
            "job-11", "job-12") + "\n"
        for name, parent, extra in (("memo", "lab", {}), ("echo", "alarm", {"run": "job-12"})):
            self.reader.notes[PUBLIC] += json.dumps(dict(
                id=name, claim=CLAIM, certainty="inferred", text="Copied from " + parent + ".",
                derived_from=[*PUBLIC, parent], **extra)) + "\n"
        reports = self.reader.notes[PUBLIC]
        header = json.loads(self.log.splitlines()[2])
        kinds = ("relies", "replaced", "mention", "unknown", "undated", "two last",
                 "unplaced", "decision from a decision", "days out of order",
                 "copy behind another report", "twins judged differently",
                 "cut by another branch", "cut by the start", "unread outside",
                 "out of order outside", "report made from a decision")
        seen = dict.fromkeys(kinds, 0)
        statuses = set()
        for _ in range(600):
            rows, days = [], {}
            if rng.randrange(4):
                rows.append(dict(on=rng.choice(DAYS[:3]), reason="Wrong channel.",
                                 withdraw=rng.choice([[*PUBLIC, "bench"], "job-8"])))
            names = set(rng.sample(sorted(pool), rng.randrange(7)))
            for name in sorted(names):
                while pool[name] in pool:
                    name = pool[name]
                    names.add(name)
            bases = {(*DECISIONS, name): (*DECISIONS, pool[name]) if pool[name] in pool
                     else pool[name] for name in sorted(names)}
            # The same id in a second log is another decision with its own basis.
            for name in rng.sample(sorted(names), rng.randrange(min(3, len(names) + 1))):
                bases[(*MORE, name)] = rng.choice([*ANCESTRY, *sorted(bases)])
            self.reader.notes[PUBLIC] = reports
            made, shape = None, rng.randrange(6)
            if shape < 4:
                # One compared report is made from a decision in this log, or from
                # the other report. The history holds that its source stood on
                # the first day.
                tip = rng.choice([LEFT, RIGHT]) if shape < 2 else RIGHT
                source = [*DECISIONS, "g"] if shape < 2 else [*PUBLIC, LEFT]
                at = '"derived_from":["org","sources/reports.md","%s"]' % ANCESTRY[tip][0][-2]
                line, = [line for line in reports.splitlines() if '"id":"%s"' % tip in line]
                self.assertIn(at, line)
                self.reader.notes[PUBLIC] = reports.replace(line, line.replace(
                    at, '"derived_from":' + json.dumps(source, separators=(",", ":"))))
                self.assertNotEqual(self.reader.notes[PUBLIC], reports)
                bases[tip] = LEFT
            if shape < 2:
                made = tuple(source)
                bases[made], bases[tip] = ANCESTRY[tip][0][-2], made
                if rng.randrange(3):
                    days[made] = rng.choice([DAYS[0]] * 3 + DAYS)
                    rows.append(dict(on=days[made], decision=list(made), run="job-9"))
            keys = sorted(key for key in bases if isinstance(key, tuple))
            self.reader.notes[DECISIONS] = self.reader.notes[MORE] = "# Decisions\n"

            def decide(key):
                base = bases[key]
                self.decide(key[2], base[2] if base in keys else base,
                            base[:2] if base in keys else PUBLIC, key[:2])

            for key in keys:
                decide(key)
            for _ in range(rng.randrange(16)):
                on, kind = rng.choice(DAYS), rng.randrange(8)
                if kind < 2:
                    rows.append(dict(on=on, report=[*PUBLIC, rng.choice([LEFT, RIGHT])],
                                     run=rng.choice([*RESULT, "job-11", "job-12"]), text="Seen."))
                elif kind == 2:
                    target = rng.choice([[*PUBLIC, "bench"], *sorted(RESULT)])
                    known = {"job-8"} | {row["run"] for row in rows
                                         if "report" in row and row["on"] <= on}
                    if isinstance(target, list) or target in known:
                        rows.append(dict(on=on, withdraw=target, reason="Withdrawn."))
                elif keys:
                    key = rng.choice(keys)
                    row = dict(on=days.setdefault(key, on), decision=list(key),
                               run=rng.choice(sorted(RESULT)))
                    if row["run"] not in {r["run"] for r in rows
                                          if r.get("decision") == row["decision"]}:
                        rows.append(row)
            if keys and rng.randrange(3) == 0:
                # A copy on the very day of a decision, withdrawn then or later.
                key, on = rng.choice(keys), rng.choice(DAYS)
                run = "job-1%d" % rng.randrange(3)
                if not any(row.get("withdraw") == run for row in rows):
                    rows.append(dict(on=on, report=[*PUBLIC, rng.choice([LEFT, RIGHT])], run=run,
                                     text="Copied."))
                    rows.append(dict(on=rng.choice([d for d in DAYS if d >= on]), withdraw=run,
                                     reason="Withdrawn."))
                    if key not in days:
                        rows.append(dict(on=days.setdefault(key, on), decision=list(key),
                                         run=rng.choice(["job-9", run])))
            if keys and rng.randrange(2):
                # A copy that a decision names, and another decision made from the
                # same record on an earlier day: the record may have stood before it.
                apart = [key for key in keys if bases[key] not in (LEFT, RIGHT)
                         and {LEFT, RIGHT} & set(lineage(bases, key)[0])]
                key, on = rng.choice(apart or keys), rng.choice(DAYS[1:])
                run = "job-1%d" % rng.randrange(3)
                if key not in days and not any(row.get("withdraw") == run for row in rows):
                    tips = ([tip for tip in (LEFT, RIGHT) if tip in lineage(bases, key)[0]]
                            or [LEFT, RIGHT])
                    rows.append(dict(on=on, report=[*PUBLIC, rng.choice(tips)], run=run,
                                     text="Copied."))
                    rows.append(dict(on=rng.choice([d for d in DAYS if d >= on]), withdraw=run,
                                     reason="Withdrawn."))
                    rows.append(dict(on=days.setdefault(key, rng.choice(
                        [d for d in DAYS if d >= on])), decision=list(key), run=run))
                    twin = (*DECISIONS, "s")
                    bases[twin] = bases[key]
                    keys.append(twin)
                    decide(twin)
                    rows.append(dict(on=days.setdefault(twin, rng.choice(
                        [d for d in DAYS if d <= on])), decision=list(twin), run="job-9"))
            rng.shuffle(rows)
            self.reader.notes[LOG] = "\n".join(
                ["# Evidence history", json.dumps(dict(header, events=len(rows))),
                 *map(json.dumps, rows)]) + "\n"
            for day in DAYS:
                start, end = sorted(rng.choice(["2026-02-28", *DAYS, "2026-03-06"])
                                    for _ in range(2))
                if rng.randrange(2):
                    start, end = WHOLE[0], day
                incident = self.review(day, (start, end), decisions=(DECISIONS, MORE))
                expected = model(rows, bases, day, start, end)
                cut = expected.pop("cut")
                self.assertEqual(observed(incident), expected, (rows, bases, day, start, end))
                self.reopen(incident)
                for entry in incident["decisions"]:
                    self.assertEqual(entry["record"]["id"], entry["decision"][2])
                    self.assertEqual((entry["record"]["loc"]["vault"],
                                      entry["record"]["loc"]["note"]),
                                     tuple(entry["decision"][:2]))
                statuses.add(expected["status"])
                verdicts = expected["verdicts"]
                found = {entry["reliance"] for entry in verdicts.values()}
                gaps = [gap for entry in verdicts.values() for gap in entry["gaps"]]
                unread = [set(gaps) for _, _, gaps in expected["outside"].values()]
                count = dict.fromkeys(kinds, False)
                count["relies"] = audit.RELIES in found
                count["replaced"] = audit.REPLACED in found
                count["mention"] = audit.MENTION in found
                count["unknown"] = "unknown" in found
                count["undated"] = bool(expected["undated"])
                count["two last"] = any(len(keys) > 1 for keys in expected["last"].values())
                count["unplaced"] = UNPLACED in gaps
                count["days out of order"] = INVERTED in gaps
                count["decision from a decision"] = any(isinstance(bases[key], tuple)
                                                        for key, _ in verdicts)
                # The nearest citation is a dated copy on a compared report that
                # the decision reaches only through another report.
                count["copy behind another report"] = any(
                    bases[key] in ("memo", "echo") and entry["via"] is not None
                    and "report" in entry["via"] for (key, _), entry in verdicts.items())
                # One id in two logs, both judged for one target, not alike.
                count["twins judged differently"] = any(
                    verdicts.get((MORE + key[2:], target), entry)["reliance"]
                    != entry["reliance"] for (key, target), entry in verdicts.items())
                # A copy within the days of the decision's own chain, left out by
                # a decision on another branch or by the start of the history.
                judged = {key for key, _ in verdicts}
                count["cut by another branch"] = bool(cut["branch"] & judged)
                count["cut by the start"] = bool(cut["start"] & judged)
                count["unread outside"] = any(gaps - {INVERTED} for gaps in unread)
                count["out of order outside"] = any(INVERTED in gaps for gaps in unread)
                count["report made from a decision"] = any(
                    made in lineage(bases, key)[0][1:] for key, _ in verdicts)
                for kind in kinds:
                    seen[kind] += count[kind]
        self.assertEqual(statuses, {"partial", "review", "no reliance recorded",
                                    "no withdrawal recorded"})
        for kind, count in seen.items():
            self.assertGreater(count, 40, (kind, seen))


@unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH to test the portable binary")
class PortableIncident(unittest.TestCase):
    def test_replay_and_private_decisions(self):
        binary = Path(os.environ["EXOGRAPH"]).resolve()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = {"HOME": directory, "PATH": os.environ["PATH"]}
            relay.seed(binary, root, env)

            def run(actor, day, expected, vault="org", start=CASES["from"]):
                cmd = relay.command(binary, root, actor, LEFT, RIGHT, day, (start, day))
                cmd[cmd.index("--decisions") + 1] = vault
                proc = subprocess.run(cmd, env=env, capture_output=True, text=True)
                self.assertEqual(proc.returncode, expected, proc.stderr)
                return proc.stdout

            def rebuild():
                shutil.rmtree(root / "index")
                relay.sync(binary, root, env)

            # The demo opens each dated decision by its name.
            for name in relay.DECISIONS:
                proc = subprocess.run(relay.command(binary, root, "person:alex", name), env=env,
                                      capture_output=True, text=True)
                tip = json.loads(proc.stdout)["path"][-1]
                self.assertEqual((proc.returncode, tip["id"], tip["kind"], tip["loc"]["note"]),
                                 (0, name, "operational choice", "sources/choices.md"))
            for case in CASES["cases"]:
                incident = json.loads(run("person:alex", case["day"], 0))["incident"]
                self.assertEqual(incident["status"], case["status"])
                self.assertEqual({e["decision"][2]: e["reliance"] for e in incident["decisions"]},
                                 case["decisions"])
                self.assertEqual([r["decision"][2] for a in incident["affected"]
                                  for r in a["last_reliance"]], case["last"])
            self.assertEqual(json.loads(run("person:bob", "2026-03-05", 0))["incident"], incident)
            run("person:alex", "2026-03-05", 2, start="2026-03-06")

            # Move the decision log into Alex's vault and point the dated rows at it.
            hidden = root / "vaults/person/alex/sources/choices.md"
            (root / "vaults/org/sources/choices.md").rename(hidden)
            log = root / "vaults/org/sources/incident.md"
            log.write_text(log.read_text().replace('"decision":["org"',
                                                   '"decision":["person/alex"'))
            rebuild()
            day = "2026-03-05"
            allowed = run("person:alex", day, 0, "person/alex")
            denied = run("person:bob", day, 1, "person/alex")
            seen = json.loads(allowed)["incident"]
            self.assertEqual([r["decision"] for r in seen["review"]],
                             [["person/alex", "sources/choices.md", name]
                              for name in ("hold", "derate")])
            unseen = json.loads(denied)["incident"]
            self.assertEqual(unseen["status"], "partial")
            self.assertEqual(unseen["review"], [])
            self.assertEqual(unseen["gaps"],
                             ["incomplete decision basis", "unavailable decision log"])
            self.assertEqual([(e["reliance"], e["record"]) for e in unseen["decisions"]],
                             [("unknown", None)] * 4)
            for entry in seen["decisions"]:
                self.assertIn(json.dumps(entry["record"]["text"]), allowed)
                for secret in (entry["record"]["text"], entry["record"]["loc"]["checksum"]):
                    self.assertNotIn(secret, denied)
            # Bob reaches the withdrawal and the dated rows in the shared log.
            self.assertEqual(unseen["affected"], [dict(a, last_reliance=[])
                                                  for a in seen["affected"]])
            rebuild()
            self.assertEqual(allowed, run("person:alex", day, 0, "person/alex"))
            self.assertEqual(denied, run("person:bob", day, 1, "person/alex"))
            hidden.unlink()
            rebuild()
            for actor in ("person:alex", "person:bob"):
                self.assertEqual(denied, run(actor, day, 1, "person/alex"))
