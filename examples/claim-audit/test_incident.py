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
UNPLACED = "observation not placed before the decision"
INVERTED = "decision dated before its source"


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


def model(rows, bases, as_of, start, end):
    """Judge every dated decision from the tables above and the raw log rows.

    `bases` maps a decision to the report it was derived from, or to another
    decision. An observation is placed for a decision when it is on that very
    report, every decision between the two has a day on record, no day runs
    backwards and the observation is dated before all of them. It is possible
    when it is dated no later than any of the days that do not run backwards.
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
            days[row["decision"][2]] = row["on"]
            named.setdefault(row["decision"][2], []).append(row)
    known = {name: on for name, on in days.items() if on <= as_of}

    def cites(name, on):
        """(source, run, placed) for each citation under a decision, nearest first."""
        links = [name]
        while bases[links[-1]] in bases:
            links.append(bases[links[-1]])
        made, backwards = [on], False
        for link in links[1:]:
            if known.get(link, "") > min(day for day in made if day):
                backwards = True  # This source is dated after a decision made from it.
                made.append(None)
            else:
                made.append(known.get(link))
        latest = min(day for day in made if day)
        steps, stops = ANCESTRY[bases[links[-1]]]
        found = []
        for step in reversed(steps):
            direct = step == steps[-1]
            found += [(row, row["run"], direct and all(made) and row["on"] < latest)
                      for row in reversed(added)
                      if row["report"][2] == step and row["on"] <= latest]
            if step in STEP_RUN:
                found.append((step, STEP_RUN[step], True))
        return found, stops + [INVERTED] * backwards

    def first(found, wanted):
        return next((source for source, run, placed in found if wanted(run, placed)), None)

    verdicts, outside, partial = {}, {}, False
    for name, on in known.items():
        runs = [row["run"] for row in named[name]]
        if not start <= on <= end:
            outside[name] = on, sorted(runs)
            continue
        found, stops = cites(name, on)
        hidden = bool(set(stops) - {INVERTED})
        spare = []
        for source, run, placed in found:
            if (placed and RESULT[run] == "pass" and run not in since
                    and run not in [r for _, r in spare]):
                spare.append((source, run))
        for target, withdrawn in since.items():
            sure = first(found, lambda run, placed: run == target and (placed or run in runs))
            loose = first(found, lambda run, placed: run == target)
            gaps = list(stops)
            if sure is not None:
                verdict = audit.REPLACED if spare else audit.RELIES
            elif hidden or loose is not None:
                verdict = "unknown"
                gaps += [UNPLACED] * (loose is not None)
            elif target in runs:
                verdict = audit.MENTION
            else:
                continue
            verdicts[name, target] = dict(
                reliance=verdict, timing=timing(on, withdrawn), gaps=gaps, on=on,
                via=sure if sure is not None else loose, citations=named[name],
                replaced_by=[source for source, _ in spare] if sure is not None else [])
            partial = partial or bool(gaps) or verdict == "unknown"
    undated = {}
    for name in bases:
        if name not in days and since:
            found, stops = cites(name, as_of)
            reached = sorted(set(since) & {run for _, run, _ in found})
            if reached or set(stops) - {INVERTED}:
                undated[name] = reached, stops
    restored, last = {}, {}
    for run, withdrawn in since.items():
        later = [row for row in added if row["on"] >= withdrawn and row["run"] not in since
                 and RESULT[row["run"]] == "pass"]
        restored[run] = later[0] if later else None
        relied = {name: entry["on"] for (name, target), entry in verdicts.items()
                  if target == run and entry["reliance"] == audit.RELIES}
        last[run] = {name: on for name, on in relied.items() if on == max(relied.values())}
    spans = uncovered(start, end, as_of)
    relies = any(entry["reliance"] == audit.RELIES for entry in verdicts.values())
    status = ("partial" if partial or undated or spans else "review" if relies else
              "no reliance recorded" if since else "no withdrawal recorded")
    return dict(status=status, verdicts=verdicts, outside=outside, undated=undated,
                restored=restored, last=last, spans=spans, withdrawals=list(first_rows.items()))


def plain(source):
    """A cited record by its id, a cited history row by its own fields."""
    if source is None or "id" in source:
        return source and source["id"]
    return {k: v for k, v in source.items() if k not in ("loc", "receipt")}


def observed(incident):
    """The same shape as the model, read from every part of the audit's answer."""
    verdicts = {}
    for e in incident["decisions"]:
        verdicts[e["decision"][2], e["target"]] = dict(
            reliance=e["reliance"], timing=e["timing"], gaps=e["gaps"], on=e["on"],
            via=plain(e["via"]), citations=list(map(plain, e["citations"])),
            replaced_by=list(map(plain, e["replaced_by"])))
    return dict(
        status=incident["status"], verdicts=verdicts,
        outside={row["decision"][2]: (row["on"], row["runs"])
                 for row in incident["outside_interval"]},
        undated={row["decision"][2]: (sorted(row["targets"]), row["gaps"])
                 for row in incident["undated"]},
        restored={a["target"]: plain(a["restoration"]) for a in incident["affected"]},
        last={a["target"]: {row["decision"][2]: row["on"] for row in a["last_reliance"]}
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
        listed = [(e["on"], e["decision"][2], e["target"], e["timing"])
                  for e in incident["decisions"] if e["reliance"] == audit.RELIES]
        self.assertEqual(listed, [(r["on"], r["decision"][2], r["target"], r["timing"])
                                  for r in incident["review"]])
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

    def decide(self, name, base, note=PUBLIC):
        row = dict(id=name, claim=CLAIM, decided_by="person:alex", text="Act on " + base + ".",
                   derived_from=[*note, base])
        self.reader.notes[DECISIONS] += json.dumps(row) + "\n"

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
            dict(on="2026-03-01", decision=[*DECISIONS, "hold"], runs=["job-8"]),
            dict(on="2026-03-05", decision=[*DECISIONS, "resume"], runs=["job-11"])])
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
        # The lab's copy on `derate`'s own day is not placed, but `carry` names the run.
        carry, = [e for e in incident["decisions"] if e["decision"][2] == "carry"]
        self.assertEqual((carry["via"]["on"], carry["via"]["run"]), ("2026-03-03", "job-8"))
        self.rewrite(dict(on="2026-03-05", decision=[*DECISIONS, "carry"], run="job-12"))
        carry, = [e for e in self.review()["decisions"] if e["decision"][2] == "carry"]
        self.assertEqual((carry["reliance"], carry["via"]["id"]), (audit.RELIES, "reused"))
        # A decision in between that nobody dated places nothing behind it.
        self.decide("loose", "lab")
        self.decide("onward", "loose", DECISIONS)
        self.rewrite(dict(on="2026-03-05", decision=[*DECISIONS, "onward"], run="job-8"))
        incident = self.review()
        onward, = [e for e in incident["decisions"] if e["decision"][2] == "onward"]
        self.assertEqual((onward["reliance"], onward["replaced_by"], onward["via"]["on"]),
                         (audit.RELIES, [], "2026-03-03"))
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
        # On 5 March the later day is not on record: the link is simply undated.
        # On 6 March the two days contradict the derivation, and that is a gap.
        for day, gaps in (("2026-03-05", []), ("2026-03-06", [INVERTED])):
            incident = self.review(day, ("2026-03-05", "2026-03-05"))
            onward, = [e for e in incident["decisions"] if e["decision"][2] == "onward"]
            self.assertEqual((onward["reliance"], onward["replaced_by"], onward["gaps"]),
                             (audit.RELIES, [], gaps))
            self.assertEqual(incident["status"], "partial" if gaps else "review")
            self.assertEqual(incident["gaps"], ["incomplete decision basis"] * bool(gaps))
            self.assertEqual([r["decision"][2] for r in incident["review"]], ["onward"])

    def test_a_report_in_between_carries_no_later_probe(self):
        # The field report now copies the lab's. Nothing dates that copy.
        self.reader.notes[PUBLIC] = self.reader.notes[PUBLIC].replace(
            '"change":"inference","derived_from":["org","sources/reports.md","cautious"]}',
            '"change":"inference","derived_from":["org","sources/reports.md","lab"]}')
        self.decide("carry", "alarm")
        self.rewrite(dict(on="2026-03-05", decision=[*DECISIONS, "carry"], run="job-8"))
        result = self.compare(incident=("2026-03-05", "2026-03-05"))
        self.assertEqual(result["support"]["right"]["status"], "unsupported")
        incident = result["incident"]
        found = {e["decision"][2]: (e["reliance"], [c["run"] for c in e["replaced_by"]])
                 for e in incident["decisions"]}
        self.assertEqual(found, {"carry": (audit.RELIES, []),
                                 "resume": (audit.REPLACED, ["job-11"])})
        self.assertEqual((incident["status"], [r["decision"][2] for r in incident["review"]]),
                         ("review", ["carry"]))
        # If the probe is withdrawn too, `carry` may or may not have had it.
        self.rewrite(dict(on="2026-03-05", decision=[*DECISIONS, "carry"], run="job-8"),
                     dict(on="2026-03-05", withdraw="job-11", reason="Probe disconnected."))
        incident = self.review(incident=("2026-03-05", "2026-03-05"))
        self.assertEqual([(e["target"], e["reliance"], e["gaps"]) for e in incident["decisions"]
                          if e["decision"][2] == "carry"],
                         [("job-8", audit.RELIES, []), ("job-11", "unknown", [UNPLACED])])
        self.assertEqual(incident["status"], "partial")

    def test_a_log_the_history_names_must_be_selected(self):
        more = ("org", "sources/more.md")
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
        self.assertEqual(incident["gaps"], ["decision log outside selection"])
        self.assertEqual(incident["unselected_logs"], [list(more)])
        self.assertEqual(incident["outside_interval"][0]["decision"], [*more, "hold"])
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
        header = json.loads(self.log.splitlines()[2])
        seen = {"relies": 0, "replaced": 0, "mention": 0, "unknown": 0, "undated": 0, "last": 0,
                "unplaced": 0, "linked": 0, "inverted": 0, "behind": 0}
        statuses = set()
        for _ in range(600):
            rows, days = [], {}
            if rng.randrange(4):
                rows.append(dict(on=rng.choice(DAYS[:3]), reason="Wrong channel.",
                                 withdraw=rng.choice([[*PUBLIC, "bench"], "job-8"])))
            bases = {name: pool[name] for name in rng.sample(sorted(pool), rng.randrange(7))}
            for name in list(bases):
                while pool[name] in pool:
                    name = pool[name]
                    bases[name] = pool[name]
            self.reader.notes[DECISIONS] = "# Decisions\n"
            for name, base in bases.items():
                self.decide(name, base, DECISIONS if base in pool else PUBLIC)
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
                elif bases:
                    name = rng.choice(sorted(bases))
                    row = dict(on=days.setdefault(name, on), decision=[*DECISIONS, name],
                               run=rng.choice(sorted(RESULT)))
                    if row["run"] not in {r["run"] for r in rows
                                          if r.get("decision") == row["decision"]}:
                        rows.append(row)
            if bases and rng.randrange(3) == 0:
                # A copy on the very day of a decision, withdrawn then or later.
                name, on = rng.choice(sorted(bases)), rng.choice(DAYS)
                run = "job-1%d" % rng.randrange(3)
                if not any(row.get("withdraw") == run for row in rows):
                    rows.append(dict(on=on, report=[*PUBLIC, rng.choice([LEFT, RIGHT])], run=run,
                                     text="Copied."))
                    rows.append(dict(on=rng.choice([d for d in DAYS if d >= on]), withdraw=run,
                                     reason="Withdrawn."))
                    if name not in days:
                        rows.append(dict(on=days.setdefault(name, on),
                                         decision=[*DECISIONS, name], run="job-9"))
            rng.shuffle(rows)
            self.reader.notes[LOG] = "\n".join(
                ["# Evidence history", json.dumps(dict(header, events=len(rows))),
                 *map(json.dumps, rows)]) + "\n"
            for day in DAYS:
                start, end = sorted(rng.choice(["2026-02-28", *DAYS, "2026-03-06"])
                                    for _ in range(2))
                if rng.randrange(2):
                    start, end = WHOLE[0], day
                incident = self.review(day, (start, end))
                expected = model(rows, bases, day, start, end)
                self.assertEqual(observed(incident), expected, (rows, bases, day, start, end))
                self.reopen(incident)
                for entry in incident["decisions"]:
                    self.assertEqual(entry["record"]["id"], entry["decision"][2])
                statuses.add(expected["status"])
                kinds = [entry["reliance"] for entry in expected["verdicts"].values()]
                seen["unplaced"] += any(UNPLACED in entry["gaps"]
                                        for entry in expected["verdicts"].values())
                seen["linked"] += any(name[0] == "c" for name, _ in expected["verdicts"])
                seen["inverted"] += any(INVERTED in entry["gaps"]
                                        for entry in expected["verdicts"].values())
                seen["behind"] += any(bases[name] in ("memo", "echo") and entry["via"] is not None
                                      and "report" in entry["via"]
                                      for (name, _), entry in expected["verdicts"].items())
                seen["relies"] += audit.RELIES in kinds
                seen["replaced"] += audit.REPLACED in kinds
                seen["mention"] += audit.MENTION in kinds
                seen["unknown"] += "unknown" in kinds
                seen["undated"] += bool(expected["undated"])
                seen["last"] += any(len(names) > 1 for names in expected["last"].values())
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
