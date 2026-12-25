"""Check the launch scorecard. No network, no binary, no real data.

    python3 eval/launch_metrics/scorecard_test.py
"""

import contextlib
import datetime
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import scorecard  # noqa: E402

FIXTURE, BLANK = os.path.join(HERE, "fixture"), os.path.join(HERE, "blank")
LAUNCH = "2027-03-01"


def day(number):
    """The date of a day of the launch; day 1 is the launch day."""
    return str(datetime.date.fromisoformat(LAUNCH) + datetime.timedelta(days=number - 1))


def rows_of(text, title):
    """The rows of the first table under a heading, by their first cell."""
    part = text.split(f"# {title}\n", 1)[1].split("\n#", 1)[0]
    rows = [[cell.strip() for cell in line.strip("|").split("|")]
            for line in part.splitlines() if line.startswith("|")]
    return rows[0], {row[0]: row[1:] for row in rows[2:]}


def left_out(text, start):
    _, rows = rows_of(text, "Left out or merged")
    return next(int(cells[0]) for name, cells in rows.items() if name.startswith(start))


class Case(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.folder = holder.name
        self.settings = {"synthetic": True, "launch_day": LAUNCH,
                         "channels": ["search", "social", "unknown"], "sources": ["one", "two"]}
        self.counts, self.people, self.answers = [], [], []

    def person(self, code, contact=1, channel="search", duplicate_of="-"):
        self.people.append(f"{code},{channel},{day(contact)},{duplicate_of}")

    def answer(self, code, received, question, answer="yes", when="-", evidence="-",
               replaces="-"):
        ident = f"A{len(self.answers) + 1:03}"
        when = day(when) if isinstance(when, int) else when
        self.answers.append(
            f"{ident},{code},{day(received)},{question},{answer},{when},{evidence},{replaces}")
        return ident

    def installed(self, code, on=1, contact=None, **more):
        self.person(code, on if contact is None else contact, **more)
        self.answer(code, on if contact is None else max(on, contact), "install", "yes", on, "said")

    def count(self, measure, week, read, count, source="one", channel="search"):
        self.counts.append(f"{measure},{source},{channel},{week},{day(read)},{count}")

    def write(self):
        with open(os.path.join(self.folder, "launch.json"), "w", encoding="utf-8") as file:
            json.dump(self.settings, file)
        for name, rows in (("counts.csv", self.counts), ("people.csv", self.people),
                           ("answers.csv", self.answers)):
            with open(os.path.join(self.folder, name), "w", encoding="utf-8") as file:
                file.write("\n".join([",".join(scorecard.SHEETS[name])] + rows) + "\n")

    def run_on(self, number):
        self.write()
        return scorecard.report(self.folder, datetime.date.fromisoformat(day(number)))

    def refused(self, number=60):
        with self.assertRaises(scorecard.Refused) as caught:
            self.run_on(number)
        return str(caught.exception)

    def state(self, title, number=60):
        """Which column the only person of the mature cohorts is in."""
        head, rows = rows_of(self.run_on(number), title)
        cells = dict(zip(head[1:], rows["**Mature cohorts**"]))
        self.assertEqual(cells["People"], "1")
        return next(name for name, cell in cells.items() if name != "People" and cell == "1")


class Fixture(unittest.TestCase):
    """The key was worked out by hand from the sheets, not taken from the script."""

    @classmethod
    def setUpClass(cls):
        cls.text = scorecard.report(FIXTURE, datetime.date(2027, 3, 30))

    def test_the_committed_report_is_what_the_script_prints(self):
        with open(os.path.join(FIXTURE, "report.md"), encoding="utf-8") as file:
            self.assertEqual(file.read(), self.text)

    def test_mature_cohorts_by_hand(self):
        for title, want in {
            "Demo completion": [18, 5, 1, 12], "Confirmed install": [18, 7, 9, 1, 1],
            "First cross-session recall": [14, 7, 2, 4, 1], "Seven-day reuse": [11, 3, 2, 3, 3],
            "Interviews": [18, 3, 1, 0, 14], "Hosting interest": [18, 4, 3, 11],
        }.items():
            _, rows = rows_of(self.text, title)
            self.assertEqual(rows["**Mature cohorts**"][:-1], [str(n) for n in want], title)

    def test_every_table_adds_up(self):
        for title in ("Demo completion", "Confirmed install", "First cross-session recall",
                      "Seven-day reuse", "Interviews", "Hosting interest"):
            _, rows = rows_of(self.text, title)
            total = rows.pop("**Mature cohorts**")
            for prefix in ("Week", "Of them"):
                some = [cells for name, cells in rows.items()
                        if name.startswith(prefix) and "-" not in cells]
                for place in range(len(total) - 1):
                    self.assertEqual(sum(int(cells[place]) for cells in some), int(total[place]))
            for cells in [total] + [cells for cells in rows.values() if "-" not in cells]:
                self.assertEqual(int(cells[0]), sum(map(int, cells[1:-1])))

    def test_immature_cohorts_on_day_30(self):
        _, reuse = rows_of(self.text, "Seven-day reuse")
        self.assertEqual({name[:6]: cells for name, cells in reuse.items() if "-" in cells}, {
            "Week 3": ["3", "-", "-", "-", "-", "immature until 2027-04-06"],
            "Week 4": ["1", "-", "-", "-", "-", "immature until 2027-04-13"],
            "Week 5": ["1", "-", "-", "-", "-", "immature until 2027-04-15"]})

    def test_the_last_cohort_matures_on_day_46(self):
        for number, open_weeks in ((45, 1), (46, 0)):
            text = scorecard.report(FIXTURE, datetime.date.fromisoformat(day(number)))
            _, reuse = rows_of(text, "Seven-day reuse")
            self.assertEqual(sum("-" in cells for cells in reuse.values()), open_weeks)

    def test_no_code_reaches_the_report(self):
        self.assertIsNone(re.search(r"\b[PA][0-9]{3}", self.text))

    def test_the_report_says_the_data_is_made_up(self):
        self.assertIn("**Synthetic data.**", self.text)


class Blank(unittest.TestCase):
    def test_blank_sheets_need_a_launch_day_and_then_report_nothing_as_zero_use(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in os.listdir(BLANK):
                shutil.copy(os.path.join(BLANK, name), folder)
            with self.assertRaisesRegex(scorecard.Refused, "launch_day"):
                scorecard.report(folder, datetime.date(2027, 3, 30))
            path = os.path.join(folder, "launch.json")
            with open(path, encoding="utf-8") as file:
                text = file.read().replace("YYYY-MM-DD", LAUNCH)
            with open(path, "w", encoding="utf-8") as file:
                file.write(text)
            report = scorecard.report(folder, datetime.date(2027, 3, 30))
        self.assertEqual(report.count("Unknown: no source was recorded."), 3)
        _, rows = rows_of(report, "At a glance")
        self.assertEqual({tuple(cells) for cells in rows.values()},
                         {("nobody", "-", "-", "-", "no")})
        self.assertNotIn("Synthetic", report)


class Windows(Case):
    def test_recall_counts_for_seven_days(self):
        for when, want in ((3, "Said"), (9, "Said"), (10, "No")):
            with self.subTest(when=when):
                self.people, self.answers = [], []
                self.installed("P000001", on=3)
                self.answer("P000001", when, "recall", "yes", when, "said")
                self.assertEqual(self.state("First cross-session recall"), want)

    def test_reuse_counts_from_the_7th_to_the_13th_day(self):
        for when, want in ((9, "Unknown"), (10, "Shown"), (16, "Shown"), (17, "Unknown")):
            with self.subTest(when=when):
                self.people, self.answers = [], []
                self.installed("P000001", on=3)
                self.answer("P000001", 20, "reuse", "yes", when, "shown")
                self.assertEqual(self.state("Seven-day reuse"), want)

    def test_a_no_settles_nothing_until_the_window_has_ended(self):
        for question, title, last in (("recall", "First cross-session recall", 9),
                                      ("reuse", "Seven-day reuse", 16)):
            for received, want in ((last, "Unknown"), (last + 1, "No")):
                with self.subTest(question=question, received=received):
                    self.people, self.answers = [], []
                    self.installed("P000001", on=3)
                    self.answer("P000001", received, question, "no")
                    self.assertEqual(self.state(title), want)

    def test_maturity_of_each_week(self):
        for on, recall, reuse in ((1, 16, 23), (7, 16, 23), (8, 23, 30), (30, 39, 46)):
            for title, first in (("First cross-session recall", recall),
                                 ("Seven-day reuse", reuse), ("Confirmed install", None)):
                first = first or min(7 * ((on + 6) // 7), 30) + 3
                self.people, self.answers = [], []
                self.installed("P000001", on=on)
                for number, people in ((first - 1, "0"), (first, "1")):
                    if number < on:
                        continue
                    with self.subTest(on=on, title=title, number=number):
                        _, rows = rows_of(self.run_on(number), title)
                        self.assertEqual(rows["**Mature cohorts**"][0], people)

    def test_the_notes_say_nothing_about_an_immature_cohort(self):
        self.installed("P000001", on=1)
        self.answer("P000001", 3, "recall", "no")
        self.answer("P000001", 8, "recall", "yes", 8, "shown")
        self.answer("P000001", 8, "reuse", "yes", 4, "said")
        self.answer("P000001", 9, "reuse", "yes", 8, "said")
        starts = ["Answers of no", "First recalls",
                  "Days of use"]
        for number, want in ((15, [0, 0, 0]), (16, [1, 1, 0]), (22, [1, 1, 0]), (23, [1, 1, 1])):
            text = self.run_on(number)
            self.assertEqual([left_out(text, start) for start in starts], want, number)

    def test_the_notes_do_not_reveal_an_immature_install(self):
        self.person("P000001")
        self.answer("P000001", 1, "install", "yes", "unknown", "said")
        self.installed("P000002", on=0, contact=1)
        self.person("P000003", 9)
        self.answer("P000003", 9, "install", "yes", 2, "said")
        starts = ["Installs without", "People who first wrote or installed",
                  "People who first wrote more"]
        for number, want in ((9, [0, 0, 0]), (10, [1, 1, 0]), (16, [1, 1, 0]), (17, [1, 1, 1])):
            text = self.run_on(number)
            self.assertEqual([left_out(text, start) for start in starts], want, number)

    def test_an_early_yes_waits_for_its_cohort(self):
        self.installed("P000001", on=1)
        self.answer("P000001", 9, "reuse", "yes", 8, "shown")
        _, rows = rows_of(self.run_on(22), "Seven-day reuse")
        self.assertEqual(rows["**Mature cohorts**"][:2], ["0", "0"])


class Denominators(Case):
    def test_who_is_left_out(self):
        self.person("P000001")                                      # wrote, no word of installing
        self.installed("P000002", on=1, contact=8)                     # wrote on the 7th day after
        self.installed("P000003", on=1, contact=7)                     # and just in time
        self.installed("P000004", on=0, contact=1)                     # before the launch day
        self.installed("P000005", on=31, contact=30)                   # after day 30
        self.person("P000006", 31)
        self.person("P000007")
        self.answer("P000007", 1, "install", "yes", "unknown", "said")
        self.person("P000008", 0)
        text = self.run_on(60)
        self.assertEqual(rows_of(text, "Seven-day reuse")[1]["**Mature cohorts**"][0], "1")
        self.assertEqual(rows_of(text, "Confirmed install")[1]["**Mature cohorts**"][0], "5")
        for start, want in (("People who first wrote or installed before", 2),
                            ("People who first wrote after day 30", 1),
                            ("People who first wrote more than six days", 1),
                            ("Installs without a day", 1), ("Installs after day 30", 1)):
            self.assertEqual(left_out(text, start), want, start)

    def test_recall_from_someone_who_skipped_the_install_question(self):
        self.person("P000001")
        self.answer("P000001", 3, "install", "no_answer")
        self.answer("P000001", 3, "recall", "yes", 3, "said")
        self.assertEqual(self.state("Confirmed install"), "Unknown")
        text = self.run_on(60)
        self.assertEqual(rows_of(text, "Seven-day reuse")[1]["**Mature cohorts**"][0], "0")
        self.assertEqual(left_out(text, "People with a recall or reuse and no confirmed"), 1)

    def test_a_use_after_a_no_to_installing_makes_the_install_unknown(self):
        for question in ("recall", "reuse"):
            for when in (3, "unknown"):
                with self.subTest(question=question, when=when):
                    self.people, self.answers = [], []
                    self.person("P000001")
                    self.answer("P000001", 1, "install", "no")
                    _, rows = rows_of(self.run_on(60), "At a glance")
                    self.assertEqual(rows["Confirmed install"][1:4], ["0 of 1", "0 of 1", "1"])
                    self.answer("P000001", 3, question, "yes", when, "shown")
                    self.assertEqual(self.state("Confirmed install"), "Unknown")
                    text = self.run_on(60)
                    _, rows = rows_of(text, "At a glance")
                    self.assertEqual(rows["Confirmed install"][1:4], ["0 of 1", "1 of 1", "0"])
                    self.assertIn("Unknown: 1 no, then a use.", text)

    def test_a_use_before_the_launch_day_leaves_the_person_out(self):
        for question in ("recall", "reuse"):
            for install in ("yes", "no_answer", None):
                for on, people in ((0, "0"), (1, "1")):         # the day before, the launch day
                    with self.subTest(question=question, install=install, on=on):
                        self.people, self.answers = [], []
                        self.person("P000001", 2)
                        if install:
                            self.answer("P000001", 2, "install", install, *(
                                ("unknown", "said") if install == "yes" else ()))
                        self.answer("P000001", 2, question, "yes", on, "said")
                        text = self.run_on(60)
                        for one in scorecard.QUESTIONS.values():
                            self.assertEqual(
                                rows_of(text, one.title)[1]["**Mature cohorts**"][0],
                                "0" if one.window else people, one.title)
                        self.assertEqual(left_out(text, "People who first wrote or installed"),
                                         1 - int(people))
                        others = (left_out(text, "Installs without a day")
                                  + left_out(text, "People with a recall or reuse and no"))
                        self.assertEqual(others, int(people))

    def test_downloads_change_nothing_about_people(self):
        self.installed("P000001")
        before = self.run_on(60).split("## What people told us")[1].split("## Left out")[0]
        self.count("download", 1, 8, 100000)
        after = self.run_on(60)
        self.assertEqual(before, after.split("## What people told us")[1].split("## Left out")[0])
        glance = after.split("## At a glance")[1].split("## What sources")[0]
        self.assertNotIn("100000", glance)

    def test_stars_are_no_measure(self):
        self.count("star", 1, 8, 900)
        self.assertIn("counts.csv line 2: measure must be one of", self.refused())

    def test_enough_counts_answers_and_not_silence(self):
        for number in range(1, 11):
            self.installed(f"P{number:06}")
            if number < 10:
                self.answer(f"P{number:06}", 20, "reuse", "no")
        _, rows = rows_of(self.run_on(60), "At a glance")
        self.assertEqual(rows["Seven-day reuse"][1:],
                         ["0 of 10", "1 of 10", "9", "no, under 10 answers"])
        self.answer("P000010", 20, "reuse", "no")
        _, rows = rows_of(self.run_on(60), "At a glance")
        self.assertEqual(rows["Seven-day reuse"][1:], ["0 of 10", "0 of 10", "10", "yes"])

    def test_interviews_are_out_of_those_offered(self):
        for code in ("P000001", "P000002", "P000003"):
            self.person(code)
        self.answer("P000001", 3, "interview", "yes", 3)
        self.answer("P000002", 3, "interview", "no_answer")
        _, rows = rows_of(self.run_on(60), "At a glance")
        self.assertEqual(rows["Interviews"][1:4], ["1 of 2", "2 of 2", "1"])
        self.answer("P000002", 6, "interview", "yes", 6)
        _, rows = rows_of(self.run_on(60), "At a glance")
        self.assertEqual(rows["Interviews"][1:4], ["2 of 2", "2 of 2", "2"])


class Unknowns(Case):
    def test_silence_and_no_question_are_told_apart(self):
        self.installed("P000001")
        self.installed("P000002")
        self.answer("P000001", 20, "reuse", "no_answer")
        text = self.run_on(60)
        self.assertIn("Unknown: 1 no answer, 1 not asked.", text)
        self.assertEqual(rows_of(text, "Seven-day reuse")[1]["**Mature cohorts**"][:5],
                         ["2", "0", "0", "0", "2"])

    def test_why_an_answer_is_unknown(self):
        for given, want in (((5, "no"), "asked too early"), ((5, "no_answer"), "asked too early"),
                            ((20, "yes", 4, "said"), "used on other days only"),
                            ((20, "no_answer"), "no answer"), (None, "not asked")):
            with self.subTest(want):
                self.people, self.answers = [], []
                self.installed("P000001")
                if given:
                    self.answer("P000001", given[0], "reuse", *given[1:])
                self.answer("P000001", 20, "recall", "no")
                self.assertIn(f"\nUnknown: 1 {want}.\n\n### Interviews", self.run_on(60))

    def test_an_undated_recall_counts_only_if_told_before_the_window_ended(self):
        for received, want in ((7, "Shown"), (8, "Unknown")):
            with self.subTest(received=received):
                self.people, self.answers = [], []
                self.installed("P000001")
                self.answer("P000001", received, "recall", "yes", "unknown", "shown")
                self.assertEqual(self.state("First cross-session recall"), want)

    def test_a_late_recall_does_not_settle_an_undated_one(self):
        title, late = "First cross-session recall", "First recalls seven or more days"
        for order in (((8, "unknown"), (10, 10)), ((10, 10), (11, "unknown"))):
            with self.subTest(order=order):
                self.people, self.answers = [], []
                self.installed("P000001")
                told = {when: self.answer("P000001", received, "recall", "yes", when, "said")
                        for received, when in order}
                self.assertEqual(self.state(title), "Unknown")
                text = self.run_on(60)
                self.assertIn("Unknown: 1 yes without a day.", text)
                self.assertEqual(left_out(text, late), 0)
                self.answer("P000001", 12, "recall", "yes", 10, "said", replaces=told["unknown"])
                self.assertEqual(self.state(title), "No")
                self.assertEqual(left_out(self.run_on(60), late), 1)

    def test_a_no_from_after_the_window_settles_an_undated_recall(self):
        self.installed("P000001")
        self.answer("P000001", 8, "recall", "no")
        self.answer("P000001", 10, "recall", "yes", "unknown", "said")
        self.answer("P000001", 12, "recall", "yes", 11, "said")
        self.assertEqual(self.state("First cross-session recall"), "No")
        self.assertEqual(left_out(self.run_on(60), "First recalls seven or more days"), 1)

    def test_a_yes_without_a_day_is_unknown(self):
        self.installed("P000001")
        self.answer("P000001", 20, "reuse", "yes", "unknown", "shown")
        self.assertEqual(self.state("Seven-day reuse"), "Unknown")
        self.assertIn("Unknown: 1 yes without a day.", self.run_on(60))

    def test_a_week_nobody_read_is_unknown_and_not_zero(self):
        self.count("download", 1, 8, 5)
        self.count("download", 3, 22, "unknown")
        text = self.run_on(30)
        self.assertIn("| `one` | `search` | unknown | no reading |", text)
        self.assertIn(f"| `one` | `search` | unknown | no count on {day(22)} |", text)
        self.assertIn("- `one`: 5 in the 1 complete rows. Unknown or incomplete rows: 4.", text)

    def test_a_source_nobody_could_read_has_no_total(self):
        self.count("download", 1, 8, "unknown")
        self.assertIn("- `one`: unknown. Unknown or incomplete rows: 2.", self.run_on(8))

    def test_an_unsplit_total_is_not_set_beside_a_remainder(self):
        self.count("visitor", 1, 8, 900)
        self.count("visitor", 1, 8, 100, channel="unknown")
        self.count("demo_completion", 1, 8, 80, channel="unknown")
        row = f"| `unknown` | 80 | %s | complete, read {day(8)} |"
        self.assertIn(row % "unknown", self.run_on(9))
        self.count("demo_completion", 1, 8, 70)
        self.assertIn(row % "100", self.run_on(9))

    def test_a_channel_the_source_no_longer_splits_is_retired(self):
        self.count("visitor", 1, 8, 900)
        self.count("visitor", 1, 8, 100, channel="unknown")
        self.count("demo_completion", 1, 8, 70)
        self.count("demo_completion", 1, 8, 10, channel="unknown")
        self.count("demo_completion", 1, 9, 0)
        self.count("demo_completion", 1, 9, 90, channel="unknown")
        before, after = self.run_on(8), self.run_on(9)
        self.assertIn(f"| `search` | 70 | 900 | complete, read {day(8)} |", before)
        self.assertIn(f"| `unknown` | 10 | 100 | complete, read {day(8)} |", before)
        self.assertIn("- `one`: 80 in the 2 complete rows.", before)
        self.assertIn(f"| `search` | - | unknown | retired {day(9)} |", after)
        self.assertIn(f"| `unknown` | 90 | unknown | complete, read {day(9)} |", after)
        self.assertIn("- `one`: 90 in the 1 complete rows. Unknown or incomplete rows: 2.", after)
        for name, count, channel in (("visitor", 850, "search"), ("visitor", 90, "unknown"),
                                     ("demo_completion", 60, "unknown")):
            self.count(name, 2, 15, count, channel=channel)     # never split: no row for search
        self.assertIn(f"| `unknown` | 60 | unknown | complete, read {day(15)} |", self.run_on(15))
        self.count("visitor", 1, 10, 0)                         # the visitors follow
        self.count("visitor", 1, 10, 1000, channel="unknown")
        self.assertIn(f"| `unknown` | 90 | 1000 | complete, read {day(9)} |", self.run_on(10))

    def test_completions_do_not_stand_beside_a_retired_channel_of_the_visitors(self):
        for name, count, rest in (("visitor", 900, 100), ("demo_completion", 70, 10)):
            self.count(name, 1, 8, count)
            self.count(name, 1, 8, rest, channel="unknown")
        self.count("visitor", 1, 9, 0)
        self.count("visitor", 1, 9, 1000, channel="unknown")
        text = self.run_on(9)
        self.assertIn(f"| `search` | - | retired {day(9)} |", text)
        self.assertIn(f"| `search` | 70 | unknown | complete, read {day(8)} |", text)
        self.assertIn(f"| `unknown` | 10 | unknown | complete, read {day(8)} |", text)

    def test_a_split_that_leaves_nothing_over_does_not_retire_unknown(self):
        self.count("demo_completion", 1, 8, 80, channel="unknown")
        self.count("demo_completion", 1, 9, 80)
        self.count("demo_completion", 1, 9, 0, channel="unknown")
        text = self.run_on(9)
        self.assertIn(f"| `unknown` | 0 | unknown | complete, read {day(9)} |", text)
        self.assertIn("- `one`: 80 in the 2 complete rows.", text)

    def test_a_first_reading_of_zero_is_a_count(self):
        for name, count, rest in (("visitor", 900, 100), ("demo_completion", 0, 10)):
            self.count(name, 1, 8, count)
            self.count(name, 1, 8, rest, channel="unknown")
        text = self.run_on(9)
        self.assertIn(f"| `search` | 0 | 900 | complete, read {day(8)} |", text)
        self.assertIn(f"| `unknown` | 10 | 100 | complete, read {day(8)} |", text)

    def test_completions_stand_beside_visitors_of_the_same_source_and_week(self):
        self.count("demo_completion", 1, 8, 5)
        self.count("visitor", 1, 8, 50, source="two")
        self.count("visitor", 2, 15, 60)
        self.assertIn(f"| 5 | unknown | complete, read {day(8)} |", self.run_on(10))
        self.count("visitor", 1, 8, 70)
        self.assertIn(f"| 5 | 70 | complete, read {day(8)} |", self.run_on(10))
        self.assertIn("Not added up", self.run_on(10))


class Duplicates(Case):
    def test_a_row_entered_twice_counts_once(self):
        self.installed("P000001")
        self.count("download", 1, 8, 5)
        for rows in (self.answers, self.counts):
            rows.append(rows[0])
        text = self.run_on(60)
        self.assertEqual(left_out(text, "Rows entered twice"), 2)
        self.assertEqual(rows_of(text, "Confirmed install")[1]["**Mature cohorts**"][0], "1")

    def test_one_code_drawn_for_two_people_is_refused(self):
        self.person("P000001")
        self.person("P000001")
        self.assertIn("people.csv line 3: this code has a row already", self.refused())

    def test_two_codes_of_one_person(self):
        self.installed("P000001", on=2)
        self.person("P000002", 3, "social", "P000001")
        self.answer("P000002", 3, "install", "yes", 1, "shown")
        self.answer("P000002", 9, "reuse", "yes", 8, "shown")
        self.assertEqual(self.state("Confirmed install"), "Shown")
        self.assertEqual(self.state("Seven-day reuse"), "Shown")    # day 7 from the earlier one
        text = self.run_on(60)
        self.assertEqual(left_out(text, "Codes merged"), 1)
        self.assertNotIn("from `social`", text)

    def test_duplicate_of_must_point_at_an_earlier_real_code(self):
        for target, contact in (("P000002", 3), ("P000009", 3), ("P000003", 3), ("P000001", 1)):
            with self.subTest(target=target):
                self.people = []
                self.person("P000001", 2)
                self.person("P000003", 2, duplicate_of="P000001")
                self.person("P000002", contact, duplicate_of=target)
                self.assertIn("people.csv line 4", self.refused())

    def test_a_later_reading_replaces_and_a_rival_is_refused(self):
        self.count("download", 1, 6, 3)
        self.count("download", 1, 8, 5)
        text = self.run_on(30)
        self.assertIn(f"| 5 | complete, read {day(8)} |", text)
        self.assertEqual(left_out(text, "Counts replaced"), 1)
        self.assertIn(f"| 3 | incomplete, read {day(6)} |", self.run_on(7))
        self.count("download", 1, 8, 6)
        self.assertIn("counts.csv line 4", self.refused())

    def test_a_count_read_on_the_last_day_of_its_week_is_incomplete(self):
        self.count("download", 5, 30, 3)
        self.assertIn(f"| 3 | incomplete, read {day(30)} |", self.run_on(60))


class Contradictions(Case):
    def test_a_no_after_the_yes_is_refused_until_one_is_replaced(self):
        self.person("P000001")
        wrong = self.answer("P000001", 5, "install", "yes", 4, "said")
        self.answer("P000001", 6, "install", "no")
        self.assertIn("answers.csv lines 2, 3", self.refused())
        self.answer("P000001", 7, "install", "no", replaces=wrong)
        self.assertEqual(self.state("Confirmed install"), "No")

    def test_not_yet_and_then_yes_is_no_contradiction(self):
        self.person("P000001")
        self.answer("P000001", 5, "install", "no")
        self.answer("P000001", 8, "install", "yes", 6, "said")
        self.assertEqual(self.state("Confirmed install"), "Said")

    def test_a_no_on_the_day_of_the_yes_is_refused(self):
        self.person("P000001")
        self.answer("P000001", 5, "install", "no")
        self.answer("P000001", 8, "install", "yes", 5, "said")
        self.assertIn("contradict", self.refused())

    def test_a_recall_without_a_day_that_is_later_denied_is_refused(self):
        self.installed("P000001")
        self.answer("P000001", 3, "recall", "yes", "unknown", "said")
        self.assertEqual(self.state("First cross-session recall"), "Said")
        self.answer("P000001", 8, "recall", "no")
        self.assertIn("contradict", self.refused())

    def test_a_denied_recall_is_refused_whoever_said_it(self):
        self.person("P000001")
        self.answer("P000001", 1, "install", "yes", "unknown", "said")
        self.answer("P000001", 3, "recall", "yes", "unknown", "said")
        self.answer("P000001", 8, "recall", "no")
        self.assertIn("contradict", self.refused())

    def test_use_from_before_a_denied_install_is_refused(self):
        for question in ("recall", "reuse"):
            for on in ("unknown", None):
                with self.subTest(question=question, on=on):
                    self.people, self.answers = [], []
                    self.person("P000001")
                    self.answer("P000001", 5, "install", "no")
                    if on:
                        self.answer("P000001", 8, "install", "yes", on, "said")
                    self.answer("P000001", 8, question, "yes", 6, "said")
                    self.run_on(60)
                    self.answers.pop()
                    self.answer("P000001", 8, question, "yes", 3, "said")
                    self.assertIn("contradict", self.refused())

    def test_reuse_without_a_day_and_denied(self):
        self.installed("P000001")
        self.answer("P000001", 15, "reuse", "yes", "unknown", "said")
        self.answer("P000001", 16, "reuse", "no")
        self.assertIn("contradict", self.refused())

    def test_a_denied_reuse_is_refused_for_someone_who_wrote_in_late_too(self):
        self.installed("P000001", on=1, contact=9)
        self.answer("P000001", 15, "reuse", "yes", 10, "said")
        self.assertEqual(left_out(self.run_on(60), "People who first wrote more than six"), 1)
        self.answer("P000001", 16, "reuse", "no")
        self.assertIn("contradict", self.refused())

    def test_an_install_day_after_an_install_already_told_is_refused(self):
        self.person("P000001")
        self.answer("P000001", 3, "install", "yes", "unknown", "said")
        self.answer("P000001", 8, "install", "yes", 3, "shown")
        self.assertEqual(self.state("Confirmed install"), "Shown")
        self.answers.pop()
        self.answer("P000001", 8, "install", "yes", 4, "shown")
        self.assertIn("contradict", self.refused())

    def test_an_early_reuse_without_a_day_leaves_a_later_no_alone(self):
        self.installed("P000001")
        self.answer("P000001", 5, "reuse", "yes", "unknown", "said")
        self.answer("P000001", 16, "reuse", "no")
        self.assertEqual(self.state("Seven-day reuse"), "No")

    def test_the_earliest_first_recall_stands(self):
        self.installed("P000001")
        self.answer("P000001", 9, "recall", "yes", 9, "shown")
        self.assertEqual(self.state("First cross-session recall"), "No")
        self.answer("P000001", 9, "recall", "yes", 2, "said")
        self.assertEqual(self.state("First cross-session recall"), "Said")

    def test_reuse_shown_and_denied(self):
        self.installed("P000001")
        self.answer("P000001", 9, "reuse", "yes", 9, "shown")
        self.answer("P000001", 16, "reuse", "no")
        self.assertIn("contradict", self.refused())

    def test_the_latest_answer_about_hosting_stands(self):
        self.person("P000001")
        self.answer("P000001", 5, "hosting", "yes")
        self.answer("P000001", 8, "hosting", "no")
        self.assertEqual(self.state("Hosting interest"), "No")
        self.answer("P000001", 8, "hosting", "yes")
        self.assertIn("contradict", self.refused())

    def test_replaces_must_name_an_earlier_answer_of_the_same_kind(self):
        self.installed("P000001")
        self.installed("P000002")
        for code, question, target in (
                ("P000001", "hosting", "A001"), ("P000002", "install", "A001"),
                ("P000001", "install", "A003"), ("P000001", "install", "A099")):
            with self.subTest(code=code, target=target):
                self.answers = self.answers[:2]
                self.answer(code, 9, question, "no", replaces=target)
                self.assertIn("replaces must name", self.refused())
        self.answers = self.answers[:2]
        later = self.answer("P000001", 12, "hosting", "yes")
        self.answer("P000001", 9, "hosting", "no", replaces=later)
        self.assertIn("replaces must name", self.refused())


class AsOf(Case):
    def test_what_came_later_stays_out(self):
        self.installed("P000001")
        first = self.answer("P000001", 16, "reuse", "no")
        self.answer("P000001", 25, "reuse", "yes", 9, "shown", replaces=first)
        self.person("P000002", 24)
        self.assertEqual(self.state("Seven-day reuse", 24), "No")
        self.assertEqual(self.state("Seven-day reuse", 25), "Shown")
        text = self.run_on(23)
        self.assertEqual(left_out(text, "Answers received after"), 1)
        self.assertEqual(left_out(text, "People who first wrote after the report"), 1)

    def test_before_the_launch(self):
        self.assertIn("before the launch day", self.refused(0))


class Sheets(Case):
    def test_impossible_rows_are_refused(self):
        cases = {
            "day before the install": ("P000001", 5, "recall", "yes", 1, "said"),
            "no day, told before the install": ("P000001", 1, "recall", "yes", "unknown", "said"),
            "day after it was received": ("P000001", 5, "recall", "yes", 6, "said"),
            "no day for a yes": ("P000001", 5, "recall", "yes", "-", "said"),
            "a day for a no": ("P000001", 5, "recall", "no", 5, "-"),
            "no evidence": ("P000001", 5, "recall", "yes", 5, "-"),
            "evidence for hosting": ("P000001", 5, "hosting", "yes", "-", "said"),
            "received before first contact": ("P000001", 1, "demo", "yes", "-", "-"),
            "a code nobody has": ("P000009", 5, "demo", "yes", "-", "-"),
        }
        for what, answer in cases.items():
            with self.subTest(what):
                self.people, self.answers = [], []
                self.person("P000001", 2 if what == "received before first contact" else 1)
                self.answer("P000001", 2, "install", "yes", 2, "said")
                self.answer(*answer)
                self.assertRegex(self.refused(), "answers.csv line(s 2,)? 3")

    def test_a_cell_that_does_not_fit_is_not_repeated(self):
        private = "sam@example.test"
        good = {"people.csv": f"P000001,search,{LAUNCH},-",
                "answers.csv": f"A001,P000001,{LAUNCH},demo,yes,-,-,-",
                "counts.csv": f"download,one,search,1,{day(8)},5"}
        for name, row in good.items():
            for place, column in enumerate(scorecard.SHEETS[name]):
                with self.subTest(name=name, column=column):
                    self.people, self.answers, self.counts = [good["people.csv"]], [], []
                    cells = row.split(",")
                    cells[place] = private
                    {"people.csv": self.people, "answers.csv": self.answers,
                     "counts.csv": self.counts}[name][:] = [",".join(cells)]
                    self.write()
                    said, printed = io.StringIO(), io.StringIO()
                    with contextlib.redirect_stderr(said), contextlib.redirect_stdout(printed):
                        code = scorecard.main([self.folder, "--as-of", day(30)])
                    self.assertEqual((code, printed.getvalue()), (1, ""))
                    self.assertIn(f"{name} line 2: {column} must be", said.getvalue())
                    self.assertNotIn(private, said.getvalue())

    def test_a_column_more_is_refused(self):
        self.write()
        path = os.path.join(self.folder, "people.csv")
        with open(path, "w", encoding="utf-8") as file:
            file.write("code,channel,first_contact,duplicate_of,email\n")
        with self.assertRaisesRegex(scorecard.Refused, "the first line must be"):
            scorecard.report(self.folder, datetime.date(2027, 3, 30))
        self.people = [f"P000001,search,{LAUNCH},-,a remark"]
        self.assertIn("people.csv line 2: needs 4 cells", self.refused())

    def test_other_ways_to_write_a_date_are_refused(self):
        for text in ("20270301", "2027-W09-1", "01/03/2027", "2027-02-30", "２027-03-01"):
            with self.subTest(text):
                self.people = [f"P000001,search,{text},-"]
                self.assertIn("first_contact must be a day such as", self.refused())

    def test_settings(self):
        good = dict(self.settings)
        for key, value in (("launch_day", "soon"), ("launch_day", "9999-12-31"),
                           ("channels", ["search"]), ("channels", ["unknown", "Sam Example"]),
                           ("sources", ["one", "one"]), ("synthetic", "no"), ("extra", 1)):
            with self.subTest(key=key, value=value):
                self.settings = {**good, key: value}
                self.assertIn("launch.json", self.refused())

    def test_a_spreadsheet_s_byte_order_mark_and_line_ends_are_fine(self):
        self.installed("P000001")
        self.write()
        for name in scorecard.SHEETS:
            path = os.path.join(self.folder, name)
            with open(path, "rb") as file:
                data = file.read()
            with open(path, "wb") as file:
                file.write(b"\xef\xbb\xbf" + data.replace(b"\n", b"\r\n"))
        text = scorecard.report(self.folder, datetime.date(2027, 3, 30))
        self.assertIn("People who had written in: 1.", text)


class Withdrawal(Case):
    def test_every_weekly_record_can_be_rebuilt_at_its_own_day(self):
        """PROTOCOL.md's steps for someone with two codes. The key was worked out by hand."""
        self.installed("P000001")
        self.answer("P000001", 2, "recall", "yes", 2, "shown")
        self.answer("P000001", 9, "reuse", "yes", 8, "shown")
        self.installed("P000002", on=2)
        self.person("P000003", 9, duplicate_of="P000002")
        self.answer("P000003", 9, "recall", "yes", 3, "said")
        self.answer("P000003", 16, "reuse", "no")
        self.person("P000004", 3)
        self.answer("P000004", 3, "install", "no")
        none = ["-", "-", "-"]
        with_them = [["0 of 3", "2 of 3", "3"], ["1 of 2", "2 of 2", "2"],
                     ["1 of 2", "1 of 2", "2"]]
        without = [["0 of 2", "1 of 2", "2"], ["1 of 1", "1 of 1", "1"],
                   ["1 of 1", "1 of 1", "1"]]

        def records():
            found = {}
            for number in (8, 15, 22, 29, 31, 46):              # the protocol's reports
                _, rows = rows_of(self.run_on(number), "At a glance")
                found[number] = [rows[title][1:4] for title in (
                    "Confirmed install", "First cross-session recall", "Seven-day reuse")]
            return found

        def key(full):
            return {8: [none] * 3, 15: [full[0], none, none], 22: [full[0], full[1], none],
                    29: full, 31: full, 46: full}

        self.assertEqual(records(), key(with_them))
        for sheet in (self.people, self.answers):
            sheet[:] = [row for row in sheet if "P000002" not in row and "P000003" not in row]
        self.assertEqual(records(), key(without))


class Documents(unittest.TestCase):
    def read(self, name):
        with open(os.path.join(HERE, name), encoding="utf-8") as file:
            return file.read()

    def test_links_resolve(self):
        for name in ("README.md", "PROTOCOL.md", "DECISION.md"):
            for target in re.findall(r"\]\(([^)#]+)", self.read(name)):
                if not target.startswith("https://"):
                    self.assertTrue(os.path.exists(os.path.join(HERE, target)), (name, target))

    def test_a_decision_rests_on_nothing_the_sheets_do_not_hold(self):
        for name in ("README.md", "PROTOCOL.md", "DECISION.md"):
            self.assertNotIn("obstacle", self.read(name).lower(), name)
        record = self.read("DECISION.md").split("```")[1]
        self.assertNotIn("how many", record)
        self.assertEqual([line.split("  ")[0] for line in record.splitlines() if "__" in line],
                         ["Confirmed install", "Recall", "Seven-day reuse"])
        self.assertIn("its own `--as-of`", self.read("PROTOCOL.md"))

    def test_the_guide_names_every_column_and_question(self):
        text = self.read("README.md")
        for words in list(scorecard.SHEETS.values()) + [scorecard.QUESTIONS, scorecard.COUNTED]:
            for word in words:
                self.assertIn(f"`{word}`", text)


if __name__ == "__main__":
    unittest.main()
