#!/usr/bin/env python3
"""The 30-day launch scorecard: hand-kept sheets in, a Markdown report out.

    python3 eval/launch_metrics/scorecard.py <folder> --as-of <YYYY-MM-DD>

The folder holds launch.json, counts.csv, people.csv and answers.csv. README.md says what
each column means. Python standard library only. It reads those four files, prints the
report and does nothing else: no network, no other file read, none written.

A sheet has no column for a name, an address, a message or a comment, and every cell is
held to a fixed form. A cell that does not fit stops the run, and the message gives the
file, line and column but never the cell, which may hold what should not be there.
"""

import argparse
import collections
import csv
import datetime
import json
import os
import re
import sys

DAYS = 30           # the scorecard's length; day 1 is the launch day
ANSWER_DAYS = 3     # after a window ends: the day to ask, and two more to hear back
ENOUGH = 10         # answers a result needs before a decision may rest on it

COUNTED = {"visitor": "Visitors", "demo_completion": "Demo completions", "download": "Downloads"}
SHEETS = {
    "counts.csv": ["measure", "source", "channel", "week", "read_on", "count"],
    "people.csv": ["code", "channel", "first_contact", "duplicate_of"],
    "answers.csv": ["id", "code", "received", "question", "answer", "day", "evidence", "replaces"],
}
SETTINGS = {"synthetic": bool, "launch_day": str, "channels": list, "sources": list}
WORD = re.compile(r"[a-z][a-z0-9-]{0,23}")
DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class Question:
    """One thing people are asked. `window` is the first and last day it is about, counted
    from the day of installation, or None when it is not tied to one."""

    def __init__(self, title, asks, window=None, dated=False, proof=False):
        self.title, self.asks, self.window = title, asks, window
        self.dated, self.proof = dated, proof


QUESTIONS = {
    "demo": Question("Demo completion", "reached the end of the public demo"),
    "install": Question("Confirmed install", "had a client on their own machine list Exograph's "
                        "tools or call one", dated=True, proof=True),
    "recall": Question("First cross-session recall", "got back, in a new conversation and within "
                       "seven days of installing, something saved in an earlier one",
                       window=(0, 6), dated=True, proof=True),
    "reuse": Question("Seven-day reuse", "used it for their own work on a day from the 7th to the "
                      "13th after installing", window=(7, 13), dated=True, proof=True),
    "interview": Question("Interviews", "were offered an interview and gave it", dated=True),
    "hosting": Question("Hosting interest", "said yes to the hosting question"),
}

EARLY_NO = "Answers of no or silence from before the window had ended, which settle nothing"
LATE_RECALL = "First recalls seven or more days after installing, counted as no"
OTHER_DAYS = "Days of use outside the window, not counted as seven-day reuse"


class Refused(Exception):
    """The sheets cannot be counted as they are."""


def plus(day, days):
    return day + datetime.timedelta(days=days)


def to_day(text):
    if not DAY.fullmatch(text):
        raise ValueError
    return datetime.date.fromisoformat(text)


# ---- reading ----

def load_settings(folder):
    try:
        with open(os.path.join(folder, "launch.json"), encoding="utf-8") as file:
            settings = json.load(file)
    except (OSError, ValueError, RecursionError):
        raise Refused("launch.json: missing, or not JSON") from None
    if not isinstance(settings, dict) or set(settings) != set(SETTINGS):
        raise Refused("launch.json: needs exactly these keys: " + ", ".join(SETTINGS))
    for key, kind in SETTINGS.items():
        if not isinstance(settings[key], kind):
            raise Refused(f"launch.json: {key} is not a {kind.__name__}")
    try:
        launch = to_day(settings["launch_day"])
        plus(launch, 400)
    except (ValueError, OverflowError):
        raise Refused("launch.json: launch_day is not a day such as 2027-03-01") from None
    for key in ("channels", "sources"):
        words = settings[key]
        if any(not isinstance(word, str) or not WORD.fullmatch(word) for word in words):
            raise Refused(f"launch.json: {key} takes short words of a-z, 0-9 and hyphens")
        if len(set(words)) != len(words):
            raise Refused(f"launch.json: {key} lists a word twice")
    if "unknown" not in settings["channels"]:
        raise Refused("launch.json: channels must include unknown")
    return settings, launch


def cell_forms(settings):
    """For each column, a function that turns the cell into its value or raises ValueError."""
    def one_of(words):
        words = {word: word for word in words}

        def parse(text):
            if text not in words:
                raise ValueError
            return words[text]
        return parse

    def shaped(pattern):
        def parse(text):
            if not re.fullmatch(pattern, text):
                raise ValueError
            return text
        return parse

    def optional(parse, *others):
        return lambda text: text if text in others else parse(text)

    code, ident = shaped("P[0-9]{6}"), shaped("A[0-9]{3,5}")
    channel = one_of(settings["channels"])
    weeks = {str(number): number for number in range(1, weeks_in_all() + 1)}

    def week(text):
        if text not in weeks:
            raise ValueError
        return weeks[text]

    return {
        "counts.csv": {"measure": one_of(COUNTED), "source": one_of(settings["sources"]),
                       "channel": channel, "week": week, "read_on": to_day,
                       "count": optional(lambda text: int(shaped("[0-9]{1,12}")(text)), "unknown")},
        "people.csv": {"code": code, "channel": channel, "first_contact": to_day,
                       "duplicate_of": optional(code, "-")},
        "answers.csv": {"id": ident, "code": code, "received": to_day,
                        "question": one_of(QUESTIONS), "answer": one_of(["yes", "no", "no_answer"]),
                        "day": optional(to_day, "-", "unknown"),
                        "evidence": one_of(["shown", "said", "-"]),
                        "replaces": optional(ident, "-")},
    }


HINTS = {
    "measure": "one of " + ", ".join(COUNTED), "question": "one of " + ", ".join(QUESTIONS),
    "source": "one of the sources in launch.json", "channel": "one of the channels in launch.json",
    "week": "a launch week, 1 to 5", "count": "a whole number, or unknown",
    "code": "P and six digits", "duplicate_of": "P and six digits, or -",
    "id": "an answer's id such as A001", "replaces": "an answer's id such as A001, or -",
    "answer": "yes, no or no_answer", "evidence": "shown, said or -",
    "day": "a day such as 2027-03-01, unknown or -",
}


def load_sheet(folder, name, forms):
    """The rows as dicts with a `line`, and how many exact repeats were dropped."""
    columns = SHEETS[name]
    try:
        with open(os.path.join(folder, name), encoding="utf-8-sig", newline="") as file:
            reader = csv.reader(file, strict=True)
            lines = [(reader.line_num, cells) for cells in reader if cells]
    except (OSError, UnicodeDecodeError, csv.Error):
        raise Refused(f"{name}: missing, or not a CSV file in UTF-8") from None
    if not lines or lines[0][1] != columns:
        raise Refused(f"{name}: the first line must be {','.join(columns)}")
    rows, seen, repeats = [], set(), 0
    for number, cells in lines[1:]:
        if len(cells) != len(columns):
            raise Refused(f"{name} line {number}: needs {len(columns)} cells")
        row = {"line": number}
        for column, text in zip(columns, cells):
            try:
                row[column] = forms[column](text)
            except ValueError:
                hint = HINTS.get(column, "a day such as 2027-03-01")
                raise Refused(f"{name} line {number}: {column} must be {hint}") from None
        if tuple(cells) in seen and name != "people.csv":     # there it may be someone else
            repeats += 1
            continue
        seen.add(tuple(cells))
        rows.append(row)
    return rows, repeats


# ---- the launch weeks ----

def weeks_in_all():
    return (DAYS + 6) // 7


def week_span(launch, week):
    """First and last day of a launch week. The last one is cut off at day 30."""
    return plus(launch, 7 * (week - 1)), plus(launch, min(7 * week, DAYS) - 1)


def week_of(launch, day):
    number = (day - launch).days
    return number // 7 + 1 if 0 <= number < DAYS else None


# ---- people and their answers ----

class Person:
    def __init__(self, row):
        self.code, self.channel, self.contact = row["code"], row["channel"], row["first_contact"]
        self.answers = {question: [] for question in QUESTIONS}
        self.installed = False
        self.install_day = None
        self.first_day = None       # the earliest day known of an install or a use
        self.used = False


def gather(people_rows, answer_rows, as_of, notes):
    """The people known on `as_of`, with duplicates merged and replaced answers gone."""
    rows = {}
    for row in people_rows:
        if row["code"] in rows:
            raise Refused(f"people.csv line {row['line']}: this code has a row already. Delete "
                          "this one if it is the same person, and draw a new code if it is not")
        rows[row["code"]] = row
    main = {}
    for code, row in rows.items():
        target = row["duplicate_of"]
        if target == "-":
            main[code] = code
            continue
        if target == code or target not in rows or rows[target]["duplicate_of"] != "-":
            raise Refused(f"people.csv line {row['line']}: duplicate_of must name a code that has "
                          "a row and is no duplicate itself")
        if rows[target]["first_contact"] > row["first_contact"]:
            raise Refused(f"people.csv line {row['line']}: the code with the earlier first_contact "
                          "is the one to keep")
        main[code] = target

    people = {code: Person(row) for code, row in rows.items()
              if main[code] == code and row["first_contact"] <= as_of}
    notes["Codes merged into another code of the same person"] = sum(
        main[code] != code and row["first_contact"] <= as_of for code, row in rows.items())
    notes["People who first wrote after the report's day"] = sum(
        main[code] == code and row["first_contact"] > as_of for code, row in rows.items())

    earlier, replaced = {}, set()
    for row in answer_rows:
        where = f"answers.csv line {row['line']}"
        if row["id"] in earlier:
            raise Refused(f"{where}: this id has another row that differs")
        if row["code"] not in rows:
            raise Refused(f"{where}: this code has no row in people.csv")
        if row["received"] < rows[row["code"]]["first_contact"]:
            raise Refused(f"{where}: received before the person's first_contact")
        check_answer(where, row)
        if row["replaces"] != "-":
            old = earlier.get(row["replaces"])
            if (old is None or main[old["code"]] != main[row["code"]]
                    or old["question"] != row["question"] or old["received"] > row["received"]):
                raise Refused(f"{where}: replaces must name an answer above it, by the same person "
                              "to the same question, received no later")
            if row["received"] <= as_of:
                replaced.add(old["id"])
        earlier[row["id"]] = row
    known = [row for row in answer_rows if row["received"] <= as_of]
    for row in known:
        if row["id"] not in replaced:
            people[main[row["code"]]].answers[row["question"]].append(row)
    notes["Answers replaced by a later one"] = len(replaced)
    notes["Answers received after the report's day"] = len(answer_rows) - len(known)
    return list(people.values())


def check_answer(where, row):
    question, yes = QUESTIONS[row["question"]], row["answer"] == "yes"
    if (row["day"] != "-") != (yes and question.dated):
        raise Refused(f"{where}: day is for a yes to " + ", ".join(
            name for name, one in QUESTIONS.items() if one.dated) + ", and - otherwise")
    if (row["evidence"] != "-") != (yes and question.proof):
        raise Refused(f"{where}: evidence is for a yes to " + ", ".join(
            name for name, one in QUESTIONS.items() if one.proof) + ", and - otherwise")
    if dated(row) and row["day"] > row["received"]:
        raise Refused(f"{where}: day is after the answer was received")


def dated(row):
    return isinstance(row["day"], datetime.date)


def contradiction(rows):
    lines = ", ".join(str(row["line"]) for row in sorted(rows, key=lambda row: row["line"]))
    return Refused(f"answers.csv lines {lines}: these answers contradict each other. Add the right "
                   "one with replaces set to the wrong one's id")


def refuse_denied(yes, no):
    """A no means "not up to now": it contradicts a yes from before it, not one from after."""
    for one in yes:
        when = one["day"] if dated(one) else one["received"]
        against = [row for row in no if row["received"] >= when]
        if against:
            raise contradiction([one] + against)


def open_state(person, name):
    """What is known of a question that has no window: a state, and why if it is unknown."""
    rows = person.answers[name]
    yes = [row for row in rows if row["answer"] == "yes"]
    no = [row for row in rows if row["answer"] == "no"]
    if name == "hosting" and yes and no:        # an opinion may change: the latest stands
        last = max(row["received"] for row in yes + no)
        yes, no = ([row for row in some if row["received"] == last] for some in (yes, no))
        if yes and no:
            raise contradiction(yes + no)
    refuse_denied(yes, no)
    if yes:
        return strongest(yes), None
    if name == "install" and no and person.used:    # each no left is from before the use
        return "unknown", "no, then a use"
    if no:
        return "no", None
    if name == "interview" and not rows:        # known not to have happened
        return "not offered", None
    if name == "interview":
        return "unknown", "still open"
    return "unknown", "no answer" if rows else "not asked"


def window_state(person, name, notes):
    """The same for a question about the days `window` after the installation."""
    first, last = (plus(person.install_day, days) for days in QUESTIONS[name].window)
    rows = person.answers[name]
    yes = [row for row in rows if row["answer"] == "yes"]
    # A first recall told before the window ended fell inside it, whatever the day was.
    inside = [row for row in yes if (first <= row["day"] <= last if dated(row) else
                                     name == "recall" and row["received"] <= last)]
    others = [row for row in yes if dated(row) and row not in inside]
    undated = len(yes) - len(inside) - len(others)
    late = [row for row in rows if row["answer"] != "yes" and row["received"] > last]
    no = [row for row in late if row["answer"] == "no"]
    early = len(rows) - len(yes) - len(late)
    notes[EARLY_NO] += early
    if name == "reuse":
        notes[OTHER_DAYS] += len({row["day"] for row in others})
    if inside:
        return strongest(inside), None
    # An undated recall may be the first one, unless a no from after the window came before it.
    if name == "recall" and others and (no or not undated):
        notes[LATE_RECALL] += 1
        return "no", None
    if no:
        return "no", None
    if undated:
        return "unknown", "yes without a day"
    if late:
        return "unknown", "no answer"
    if early:
        return "unknown", "asked too early"
    return "unknown", "used on other days only" if others else "not asked"


def strongest(rows):
    evidence = {row["evidence"] for row in rows}
    return "shown" if "shown" in evidence else "said" if "said" in evidence else "yes"


def place_install(person):
    """Find the day of installation, and refuse answers that cannot all be true."""
    def said(name, answer):
        return [row for row in person.answers[name] if row["answer"] == answer]

    installs, used = said("install", "yes"), said("recall", "yes") + said("reuse", "yes")
    days = [row["day"] for row in installs if dated(row)]
    person.installed, person.install_day = bool(installs), min(days, default=None)
    person.first_day = min((row["day"] for row in installs + used if dated(row)), default=None)
    person.used = bool(used)
    refuse_denied(installs + used, said("install", "no"))   # who used it had installed it
    refuse_denied(said("recall", "yes"), said("recall", "no"))
    if days:
        before = [row for row in installs + used
                  if (row["day"] if dated(row) else row["received"]) < person.install_day]
        if before:
            raise contradiction(before + [row for row in installs
                                          if row["day"] == person.install_day])
        refuse_denied_reuse(person)


def refuse_denied_reuse(person):
    """Once the window has ended, a yes and a no answer the same question."""
    first, last = (plus(person.install_day, days) for days in QUESTIONS["reuse"].window)
    yes, no = ([row for row in person.answers["reuse"] if row["answer"] == answer]
               for answer in ("yes", "no"))
    yes = [row for row in yes
           if (first <= row["day"] <= last if dated(row) else row["received"] > last)]
    no = [row for row in no if row["received"] > last]
    if yes and no:
        raise contradiction(yes + no)


# ---- cohorts ----

class Cohorts:
    """The answers to one question, by launch week and channel."""

    def __init__(self, name, launch, as_of):
        self.question, self.launch, self.as_of = QUESTIONS[name], launch, as_of
        self.members = {week: [] for week in range(1, weeks_in_all() + 1)}

    def readable_from(self, week):
        end = week_span(self.launch, week)[1]
        return plus(end, (self.question.window[1] if self.question.window else 0) + ANSWER_DAYS)

    def mature(self, week):
        return self.readable_from(week) <= self.as_of

    def ready(self):
        return [one for week, some in self.members.items() if self.mature(week) for one in some]


def make_cohorts(people, launch, as_of, notes):
    cohorts = {name: Cohorts(name, launch, as_of) for name in QUESTIONS}
    before = "People who first wrote or installed before the launch day, left out of every table"
    after = "People who first wrote after day 30, left out of the tables by first contact"
    late = ("People who first wrote more than six days after installing, left out of recall and "
            "reuse")
    unplaced = "People with a recall or reuse and no confirmed install, left out of both"
    undated = "Installs without a day, left out of recall and reuse"
    outside = "Installs after day 30, left out of recall and reuse"
    for label in (before, after, late, unplaced, undated, outside,
                  LATE_RECALL, OTHER_DAYS, EARLY_NO):
        notes[label] = 0
    for person in people:
        place_install(person)
        states = {name: open_state(person, name)
                  for name, question in QUESTIONS.items() if not question.window}
        week = week_of(launch, person.contact)
        # What an immature cohort answered must not show in the notes either.
        told = notes if week is None or cohorts["install"].mature(week) else collections.Counter()
        if person.contact < launch or (person.first_day and person.first_day < launch):
            told[before] += 1
            continue
        if week is None:
            notes[after] += 1
        else:
            for name, state in states.items():
                cohorts[name].members[week].append((person.channel, *state))
        if not person.installed:
            told[unplaced] += person.used
            continue
        if person.install_day is None:
            told[undated] += 1
        elif week_of(launch, person.install_day) is None:
            told[outside] += 1
        elif person.contact > plus(person.install_day, 6):
            told[late] += 1
        else:
            week = week_of(launch, person.install_day)
            for name in ("recall", "reuse"):
                seen = notes if cohorts[name].mature(week) else collections.Counter()
                cohorts[name].members[week].append(
                    (person.channel, *window_state(person, name, seen)))
    return cohorts


# ---- counts from sources ----

def latest_counts(rows, launch, as_of, notes):
    """The last reading of every (measure, source, channel, week) up to `as_of`. A named
    channel whose last reading is a 0 after an earlier one is retired: `unknown` holds it now."""
    readings = {}
    for row in rows:
        where = f"counts.csv line {row['line']}"
        if row["read_on"] < week_span(launch, row["week"])[0]:
            raise Refused(f"{where}: read_on is before the week begins")
        key = (row["measure"], row["source"], row["channel"], row["week"])
        by_day = readings.setdefault(key, {})
        if row["read_on"] in by_day:
            raise Refused(f"{where}: another row gives a different count for the same week and "
                          "read_on")
        by_day[row["read_on"]] = row["count"]
    latest, older = {}, 0
    for key, by_day in readings.items():
        days = [day for day in by_day if day <= as_of]
        if days:
            count = by_day[max(days)]
            retired = count == 0 and len(days) > 1 and key[2] != "unknown"
            latest[key] = (max(days), "retired" if retired else count)
            older += len(days) - 1
    notes["Counts replaced by a later reading of the same week"] = older
    notes["Counts read after the report's day"] = sum(row["read_on"] > as_of for row in rows)
    return latest


# ---- the report ----

def table(head, rows):
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    return lines + ["| " + " | ".join(str(cell) for cell in row) + " |" for row in rows]


def week_name(launch, week):
    first, last = week_span(launch, week)
    return f"Week {week}, {first} to {last}"


def tally(members, columns):
    return [len(members)] + [sum(state == column for _, state, _ in members) for column in columns]


def columns_of(question):
    if question.proof:
        return ["shown", "said", "no", "unknown"]
    plain = ["yes", "no", "unknown"]
    return plain + ["not offered"] if question is QUESTIONS["interview"] else plain


def glance(cohorts):
    rows = []
    for cohort in cohorts.values():
        question = cohort.question
        ready = [one for one in cohort.ready() if one[1] != "not offered"]
        sure = sum(state in ("shown", "yes") for _, state, _ in ready)
        most = len(ready) - sum(state == "no" for _, state, _ in ready)
        answered = sum(state != "unknown" for _, state, _ in ready)
        weeks = [week for week in cohort.members if cohort.mature(week)]
        if not ready:
            rows.append([question.title, "nobody" if weeks else "none mature yet"]
                        + ["-", "-", "-", "no"])
            continue
        rows.append([question.title, f"weeks 1 to {weeks[-1]}" if weeks[-1] > 1 else "week 1",
                     f"{sure} of {len(ready)}", f"{most} of {len(ready)}",
                     answered,
                     "yes" if answered >= ENOUGH else f"no, under {ENOUGH} answers"])
    return table(["Of the people who wrote in", "Cohorts read", "At least", "At most", "Answers",
                  "Enough to decide on"], rows)


def people_section(cohort):
    question, launch = cohort.question, cohort.launch
    columns = columns_of(question)
    by = "installation" if question.window else "first contact"
    out = [f"### {question.title}", "",
           f"People who {question.asks}. Cohorts by day of {by}.", ""]
    rows = []
    for week, members in cohort.members.items():
        if week_span(launch, week)[0] > cohort.as_of:
            continue
        cells = (tally(members, columns) + ["mature"] if cohort.mature(week) else
                 [len(members)] + ["-"] * len(columns)
                 + [f"immature until {cohort.readable_from(week)}"])
        rows.append([week_name(launch, week)] + cells)
    ready = cohort.ready()
    rows.append(["**Mature cohorts**"] + tally(ready, columns) + [""])
    for channel in sorted({channel for channel, _, _ in ready}):
        rows.append([f"Of them, from `{channel}`"]
                    + tally([one for one in ready if one[0] == channel], columns) + [""])
    out += table(["Cohort", "People"] + [column.capitalize() for column in columns] + ["State"],
                 rows)
    reasons = {}
    for _, state, reason in ready:
        if state == "unknown":
            reasons[reason] = reasons.get(reason, 0) + 1
    if reasons:
        out += ["", "Unknown: " + ", ".join(
            f"{count} {reason}" for reason, count in sorted(reasons.items())) + "."]
    return out + [""]


def counts_section(measure, latest, launch, as_of):
    out = [f"### {COUNTED[measure]}", ""]
    series = sorted({key[1:3] for key in latest if key[0] == measure})
    if not series:
        return out + ["Unknown: no source was recorded.", ""]
    rows, totals = [], {}
    demo = measure == "demo_completion"
    begun = [week for week in range(1, weeks_in_all() + 1) if week_span(launch, week)[0] <= as_of]

    def look(name, source, channel, week):
        """The count to print, its state, and the number if the week is complete."""
        read_on, count = latest.get((name, source, channel, week), (None, "unknown"))
        end = week_span(launch, week)[1]
        if count == "retired":
            return "-", f"retired {read_on}", None
        if count == "unknown":
            return count, "no reading" if read_on is None else f"no count on {read_on}", None
        if read_on <= end:
            return count, f"incomplete, read {read_on}", None
        return count, f"complete, read {read_on}", count

    def split(name, source, week):
        return {key[2] for key, (_, count) in latest.items()
                if key[:2] == (name, source) and key[3] == week and count != "retired"}

    for source, channel in series:
        for week in begun:
            count, state, whole = look(measure, source, channel, week)
            visitors = [look("visitor", source, channel, week)[2]] if demo else []
            # `unknown` is what a source did not split, so it depends on what it did split.
            if count == "-" or channel == "unknown" and split(measure, source, week) != split(
                    "visitor", source, week):
                visitors = [None] * len(visitors)
            rows.append([week_name(launch, week), f"`{source}`", f"`{channel}`", count]
                        + ["unknown" if one is None else one for one in visitors] + [state])
            if count != "-":
                totals.setdefault(source, []).append(whole)
    out += table(["Week", "Source", "Channel", "Count"]
                 + (["Visitors, same source and week"] if demo else []) + ["State"], rows) + [""]
    if measure == "visitor":
        return out + ["Not added up: one person can be in several weeks, channels and sources.", ""]
    for source, counts in sorted(totals.items()):
        known = [count for count in counts if count is not None]
        total = f"{sum(known)} in the {len(known)} complete rows" if known else "unknown"
        out.append(f"- `{source}`: {total}. "
                   f"Unknown or incomplete rows: {len(counts) - len(known)}.")
    return out + ["", "Sources are not added to each other: they can count the same event.", ""]


def report(folder, as_of):
    settings, launch = load_settings(folder)
    if as_of < launch:
        raise Refused("--as-of is before the launch day")
    forms, notes, sheets, repeats = cell_forms(settings), {}, {}, 0
    for name in SHEETS:
        sheets[name], dropped = load_sheet(folder, name, forms[name])
        repeats += dropped
    notes["Rows entered twice in the sheets, whatever their day, counted once"] = repeats
    latest = latest_counts(sheets["counts.csv"], launch, as_of, notes)
    people = gather(sheets["people.csv"], sheets["answers.csv"], as_of, notes)
    cohorts = make_cohorts(people, launch, as_of, notes)
    out = ["# Launch scorecard", ""]
    if settings["synthetic"]:
        out += ["> **Synthetic data.** Every number below is made up. It says nothing about "
                "Exograph or its users.", ""]
    out += [f"Launch day {launch}. Counted up to the end of {as_of}, day "
            f"{(as_of - launch).days + 1}. The scorecard covers days 1 to {DAYS}.", "",
            "## At a glance", "", *glance(cohorts), "",
            "\"At least\" is what was shown, or a plain yes where nothing can be shown. "
            "\"At most\" adds those who only said so and every unknown. "
            "Interviews are out of those offered one. The people who write in chose to, so "
            "neither number is a rate for everyone who installed.", "",
            "## What sources counted", "",
            "Events, not people. No line leads from here to the people below: a download is not an "
            "installation, and nothing here says what anyone did next.", ""]
    for measure in COUNTED:
        out += counts_section(measure, latest, launch, as_of)
    out += ["## What people told us", "",
            f"People who had written in: {len(people)}. An immature cohort is not split up and is "
            "in no total.", ""]
    for cohort in cohorts.values():
        out += people_section(cohort)
    out += ["## Left out or merged", "",
            "What an immature cohort answered is not in these numbers.", "",
            *table(["What", "Number"], notes.items()), ""]
    return "\n".join(out)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Print the launch scorecard of a folder.")
    parser.add_argument("folder")
    parser.add_argument("--as-of", required=True, metavar="YYYY-MM-DD",
                        help="the last whole day to count")
    options = parser.parse_args(argv)
    try:
        as_of = to_day(options.as_of)
    except ValueError:
        parser.error("--as-of must be a day such as 2027-03-30")
    try:
        text = report(options.folder, as_of)
    except Refused as problem:
        print(f"scorecard: {problem}", file=sys.stderr)
        return 1
    print(text, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
