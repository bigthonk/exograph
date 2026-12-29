"""Several synthetic inspection reports, read as different people through local stdio."""

import hashlib
import json
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

import inspection_coverage as coverage

HERE = Path(__file__).resolve().parent
BINARY = os.environ.get("EXOGRAPH_BINARY", "exograph")
TEAM = "team/maps"


def at(hour, minute=0, second=0):
    return "2026-03-19T%02d:%02d:%02dZ" % (hour, minute, second)


QUESTION = dict(population="retry-17 on shard a", finding="durable duplicate",
                method="ledger scan after rebuild", start=at(10), end=at(13))


def scan(start, end, **changes):
    """A complete inspection of one window and its explicit negative observation."""
    window = dict(QUESTION, start=start, end=end, **changes)
    return [dict(window, status="complete", pages=2, read=[2, 1]), dict(window, observation="absent")]


def seen(when, **changes):
    return dict(dict(population=QUESTION["population"], finding=QUESTION["finding"], at=when),
                **changes)


def span(start, end, **more):
    return dict(start=start, end=end, **more)


def text_of(rows):
    lines = [json.dumps(row) if isinstance(row, dict) else row for row in rows]
    return "# Inspection\n" + "".join(line + "\n" for line in lines)


def checksum(text):
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


class Shelf:
    """Whole reports as `read` gives them, in a vault without an experiment ledger."""

    def __init__(self, files, **status):
        self.files = files
        self.status = dict(status, vault=dict(skipped=dict(oversize=0, unreadable=0)))

    def found(self, tool, vault, note, max_lines):
        text = self.files.get((vault, note))
        if text is None:
            return None
        return dict(text=text, truncated=False,
                    loc=dict(vault=vault, note=note, checksum=checksum(text)))

    def note(self, vault, path):
        return None

    def must(self, tool):
        return self.status


class Windows(unittest.TestCase):
    def test_every_second_against_a_count(self):
        rng = random.Random(1364)
        for _ in range(400):
            first, last = sorted(rng.sample(range(5, 35), 2))
            windows = []
            for who in range(rng.randrange(6)):
                start, end = sorted(rng.sample(range(40), 2))
                windows.append((at(10, 0, start), at(10, 0, end), who))
            covered, uncovered, overlaps = coverage.cover(at(10, 0, first), at(10, 0, last), windows)
            for spans in (covered, uncovered, overlaps):
                self.assertTrue(all(a["start"] < a["end"] for a in spans))
                self.assertTrue(all(a["end"] <= b["start"] for a, b in zip(spans, spans[1:])))
            for spans in (covered, uncovered):
                self.assertTrue(all(a["end"] < b["start"] for a, b in zip(spans, spans[1:])))
            for second in range(40):
                stamp = at(10, 0, second)
                inside = first <= second < last
                over = sorted(who for start, end, who in windows if start <= stamp < end)

                def holds(spans):
                    return [s for s in spans if s["start"] <= stamp < s["end"]]
                self.assertEqual(len(holds(covered)), int(inside and bool(over)))
                self.assertEqual(len(holds(uncovered)), int(inside and not over))
                shared = holds(overlaps)
                self.assertEqual(len(shared), int(inside and len(over) > 1))
                if shared:
                    self.assertEqual(shared[0]["reports"], over)

    def test_random_reports_against_a_count(self):
        # The expected answer is counted second by second from how each report was
        # made, never from its text.
        rng = random.Random(4631)
        sorts = ["complete"] * 5 + ["other population", "other finding", "other method", "timeout",
                                    "restricted", "page gap", "no negative", "two windows",
                                    "malformed", "missing"]
        first, last = 10, 30
        question = dict(QUESTION, start=at(10, 0, first), end=at(10, 0, last))
        statuses = set()
        for _ in range(600):
            files, sources, covered, positive, blocked = {}, [], set(), False, False
            for number in range(rng.randrange(1, 6)):
                sort = rng.choice(sorts)
                start, end = sorted(rng.sample(range(40), 2))
                rows = scan(at(10, 0, start), at(10, 0, end))
                if sort.startswith("other "):
                    rows = scan(at(10, 0, start), at(10, 0, end), **{sort[6:]: "another"})
                elif sort in ("timeout", "restricted"):
                    rows[0]["status"] = sort
                elif sort == "page gap":
                    rows[0]["read"] = [1]
                elif sort == "no negative":
                    rows.pop()
                elif sort == "two windows":
                    rows += scan(at(10, 0, 0), at(10, 1, 0))
                elif sort == "malformed":
                    rows.append(dict(seen(at(10, 0, 15)), note="late"))
                for _ in range(rng.choice([0, 0, 0, 1])):
                    when = rng.randrange(40)
                    other = rng.choice([{}, {}, dict(population="another"), dict(finding="another")])
                    rows.insert(rng.randrange(len(rows) + 1), seen(at(10, 0, when), **other))
                    if sort != "missing" and not other and first <= when < last:
                        positive = True
                source = (TEAM, "sources/r%d.md" % number)
                sources.append(source)
                if sort == "missing":
                    blocked = True
                    continue
                files[source] = text_of(rows)
                blocked = blocked or sort == "malformed"
                if sort == "complete":
                    covered.update(range(start, end))
            open_seconds = [s for s in range(first, last) if s not in covered]
            expected = ("contradicted" if positive else
                        "unknown" if blocked or open_seconds else "supported")
            answer = coverage.explain(Shelf(files), sources, question)
            self.assertEqual(answer["status"], expected, (files, answer))
            statuses.add(expected)
            self.assertEqual(sum(s["seconds"] for s in answer["uncovered"]), len(open_seconds))
            for second in open_seconds:
                self.assertTrue(any(s["start"] <= at(10, 0, second) < s["end"]
                                    for s in answer["uncovered"]))
            self.assertEqual(bool(answer["conflicts"]), positive)
        self.assertEqual(statuses, {"supported", "unknown", "contradicted"})

    def test_cut_status_cannot_show_that_there_is_no_ledger(self):
        source = (TEAM, "sources/whole.md")
        files = {source: text_of(scan(QUESTION["start"], QUESTION["end"]))}
        self.assertEqual(coverage.explain(Shelf(files), [source], QUESTION)["status"], "supported")
        answer = coverage.explain(Shelf(files, cut=True), [source], QUESTION)
        self.assertEqual((answer["status"], answer["covered"]), ("unknown", []))
        self.assertEqual(answer["reports"][0]["reason"], "withdrawals could not be checked")

    def test_rows(self):
        window = dict(QUESTION, start=at(10), end=at(11))
        cases = [
            (seen(at(10)), "event"), (seen(at(12, 59, 59)), "event"), (seen(at(13)), None),
            (seen(at(9, 59, 59)), None), (seen(at(11), population="retry-18"), None),
            (seen(at(11), finding="loss"), None), (seen("2026-03-19 11:00"), "invalid"),
            (seen(at(11), method=QUESTION["method"]), "invalid"), (seen(at(11), population=""), "invalid"),
            ([], "invalid"), (dict(window, observation="absent"), "absent"),
            (dict(window, observation="present"), "invalid"),
            (dict(window, observation="absent", pages=1), "invalid"),
            (dict(window, status="complete", pages=1, read=[1]), "coverage"),
            (dict(window, status="complete", pages=2, read=[1]), "page gap"),
            (dict(window, status="timeout", pages=1, read=[1]), "coverage timeout"),
            (dict(window, status="restricted", pages=1, read=[1]), "coverage restricted"),
            (dict(window, status="partial", pages=1, read=[1]), "incomplete coverage"),
            (dict(window, end=at(10), observation="absent"), "invalid"),
            (dict(window, start="2026-03-19T10:00:00+00:00", observation="absent"), "invalid"),
            (dict(window, method=" scan", observation="absent"), "invalid"),
            (dict(window, population=7, observation="absent"), "invalid"),
            ({k: v for k, v in window.items() if k != "method"} | dict(observation="absent"), "invalid"),
        ]
        for row, kind in cases:
            with self.subTest(row=row):
                self.assertEqual(coverage.judge(row, QUESTION)[0], kind)


class Reports(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "root"
        self.root.mkdir()
        self.env = dict(PATH=os.environ["PATH"], HOME=temp.name, EXOGRAPH_BINARY=BINARY)
        (self.root / "exograph.toml").write_text(
            'schema = 2\norganisation = "fernway"\n'
            '[people.jonas]\nteams = ["maps"]\n'
            '[people.tomas]\nteams = ["maps"]\n[people.lee]\n'
        )

    def sync(self):
        subprocess.run([BINARY, "sync", "--root", self.root, "--no-fetch"],
                       env=self.env, check=True, stdout=subprocess.DEVNULL)

    def write(self, name, *rows, vault=TEAM, sync=True):
        source = (vault, "sources/%s.md" % name)
        path = self.root.joinpath("vaults", *source)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text_of(rows))
        if sync:
            self.sync()
        return source

    def three(self, **middle):
        """Three inspections that meet end to start."""
        a = self.write("a", *scan(at(10), at(11)), sync=False)
        b = self.write("b", *scan(middle.pop("start", at(11)), at(12), **middle), sync=False)
        return a, b, self.write("c", *scan(at(12), at(13)))

    def run_helper(self, script, flags, sources, actor):
        cmd = [sys.executable, HERE / script, "--root", self.root, "--as", "person:" + actor]
        for key, value in flags.items():
            cmd.extend(["--" + key, value])
        for source in sources:
            cmd.extend(["--source", *source])
        return subprocess.run(cmd, env=self.env, capture_output=True, text=True, timeout=60)

    def ask(self, *sources, actor="jonas", question=QUESTION, invalid=False):
        result = self.run_helper("inspection_coverage.py", question, sources, actor)
        self.assertNotIn("Traceback", result.stderr)
        if invalid:
            self.assertEqual(result.returncode, 2)
            self.assertFalse(result.stdout)
            return result.stderr
        answer = json.loads(result.stdout)
        # Only a supported absence may let a calling script go on.
        self.assertEqual(result.returncode, 0 if answer["status"] == "supported" else 1, result.stderr)
        self.assertEqual(answer["question"], question)
        return answer

    def name(self, source):
        path = self.root.joinpath("vaults", *source)
        return dict(vault=source[0], note=source[1], checksum=checksum(path.read_text()))

    def uses(self, answer):
        return [(r["note"][8:-3], r["use"], r["reason"]) for r in answer["reports"]]

    def results(self, action, data, *extra, person="jonas", vault=TEAM):
        cmd = [sys.executable, HERE / "results.py", action, "--root", self.root,
               "--as", "person:" + person, "--vault", vault, *extra]
        result = subprocess.run(cmd, input=json.dumps(data), text=True, env=self.env,
                                capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def save(self, data, person="jonas", vault=TEAM):
        preview = self.results("preview", data, person=person, vault=vault)
        return self.results("save", data, "--confirm", preview["confirmation"], person=person,
                            vault=vault)

    def record(self, *sources, person="jonas", trial="first", vault=TEAM):
        """The measurement that rests on these reports, in the existing ledger."""
        return self.save(dict(
            hypothesis="Retry 17 left a durable duplicate", model="Finch 1.0",
            conditions={"shard": "a"}, sample=1, minimum=1, outcome="refuted",
            sources=[note for _, note in sources], result="no duplicate, %s trial" % trial,
        ), person, vault)

    def review(self, saved, verdict="withdraw", person="jonas", vault=TEAM):
        evidence = self.root / "vaults" / vault / "sources/shard.md"
        if not evidence.exists():
            evidence.write_text("# Shard\n\nThe scan read shard b.\n")
            self.sync()
        return self.save(dict(line_id=saved["line_id"], verdict=verdict,
                              reason="The scan read shard b", sources=["sources/shard.md"]), person, vault)

    def test_adjacent_full_windows(self):
        a, b, c = self.three()
        answer = self.ask(a, b, c)
        self.assertEqual(answer["status"], "supported")
        self.assertEqual(answer["covered"], [span(at(10), at(13))])
        self.assertEqual([answer[k] for k in ("uncovered", "overlaps", "conflicts")], [[], [], []])
        self.assertEqual(answer["reports"], [
            dict(self.name(source), use="coverage", window=dict(QUESTION, start=at(hour), end=at(hour + 1)),
                 reason="complete scan with an explicit negative observation")
            for hour, source in ((10, a), (11, b), (12, c))])
        self.assertEqual(answer["citations"], [
            dict(self.name(source), kind=kind, lines=[line, line])
            for source in (a, b, c) for line, kind in ((2, "coverage"), (3, "absent"))])
        self.assertEqual(self.ask(c, a, b, actor="tomas")["covered"], answer["covered"])
        # A wider inspection also speaks for the part of it that was asked about.
        inner = dict(QUESTION, start=at(10, 30), end=at(12, 30))
        self.assertEqual(self.ask(a, b, c, question=inner)["covered"], [span(at(10, 30), at(12, 30))])
        # Windows that only meet do not overlap, and neither end alone answers.
        self.assertEqual(self.ask(a, c)["uncovered"], [span(at(11), at(12), seconds=3600)])

    def test_one_unit_gap(self):
        a, b, c = self.three(start=at(11, 0, 1))
        answer = self.ask(a, b, c)
        self.assertEqual(answer["status"], "unknown")
        self.assertEqual(answer["uncovered"], [span(at(11), at(11, 0, 1), seconds=1)])
        self.assertEqual(answer["covered"], [span(at(10), at(11)), span(at(11, 0, 1), at(13))])
        self.assertIn("%s to %s" % (at(11), at(11, 0, 1)), answer["reason"])
        self.assertTrue(all(use == "coverage" for _, use, _ in self.uses(answer)))
        # One second short at either end of the interval is a gap as well.
        late = dict(QUESTION, end=at(13, 0, 1))
        self.assertEqual(self.ask(a, b, c, question=late)["uncovered"][-1],
                         span(at(13), at(13, 0, 1), seconds=1))
        early = dict(QUESTION, start=at(9, 59, 59), end=at(11))
        self.assertEqual(self.ask(a, question=early)["uncovered"], [span(at(9, 59, 59), at(10), seconds=1)])
        self.assertEqual(self.ask(a, question=dict(QUESTION, end=at(11)))["status"], "supported")

    def test_single_report_check_cannot_tell_a_gap_from_adjacent_windows(self):
        # The same windows in the single-report format: each report is exact and complete,
        # yet the existing check answers alike whether or not they meet.
        def single(start):
            sources = []
            for name, first, last in (("a", at(10), at(11)), ("b", start, at(12)), ("c", at(12), at(13))):
                window = dict(scope=QUESTION["population"], finding=QUESTION["finding"],
                              start=first, end=last)
                sources.append(self.write("single-" + name, dict(window, status="complete", pages=1, read=[1]),
                                          dict(window, observation="absent"), sync=name == "c"))
            flags = dict(scope=QUESTION["population"], finding=QUESTION["finding"],
                         start=QUESTION["start"], end=QUESTION["end"])
            answer = json.loads(self.run_helper("absence.py", flags, sources, "jonas").stdout)
            return answer["status"], answer["reason"]

        self.assertEqual(single(at(11)), single(at(11, 0, 1)))
        self.assertEqual(single(at(11))[0], "unknown")
        self.assertEqual(self.ask(*self.three())["status"], "supported")
        self.assertEqual(self.ask(*self.three(start=at(11, 0, 1)))["status"], "unknown")

    def test_overlapping_duplicate(self):
        a = self.write("a", *scan(at(10), at(11, 30)), sync=False)
        b = self.write("b", *scan(at(11), at(12)), sync=False)
        copy = self.write("copy", *scan(at(11), at(12)))
        answer = self.ask(a, b, copy)
        # A second report of a window that was already covered closes no gap.
        self.assertEqual(answer["status"], "unknown")
        self.assertEqual(answer["covered"], [span(at(10), at(12))])
        self.assertEqual(answer["uncovered"], [span(at(12), at(13), seconds=3600)])
        self.assertEqual(answer["overlaps"], [
            span(at(11), at(11, 30), reports=[self.name(a), self.name(b), self.name(copy)]),
            span(at(11, 30), at(12), reports=[self.name(b), self.name(copy)])])
        self.assertEqual(self.name(b)["checksum"], self.name(copy)["checksum"])
        self.assertEqual(self.ask(a, b)["uncovered"], answer["uncovered"])
        c = self.write("c", *scan(at(12), at(13)))
        full = self.ask(a, b, copy, c)
        self.assertEqual(full["status"], "supported")
        self.assertEqual(full["overlaps"], answer["overlaps"])
        self.assertIn("once", self.ask(a, b, b, c, invalid=True))

    def test_excluded_population_finding_and_method(self):
        for field in ("population", "finding", "method"):
            with self.subTest(field=field):
                a, b, c = self.three(**{field: "retry-18 on shard a"})
                answer = self.ask(a, b, c)
                self.assertEqual(answer["status"], "unknown")
                self.assertEqual(answer["uncovered"], [span(at(11), at(12), seconds=3600)])
                self.assertEqual(self.uses(answer)[1], ("b", "excluded", "other " + field))
                self.assertEqual(answer["reports"][1]["window"][field], "retry-18 on shard a")
                self.assertEqual([c["note"] for c in answer["citations"]].count(b[1]), 2)
        # What another population saw says nothing here, and its scan closes no gap.
        a, b, c = self.three()
        other = self.write("other", *scan(at(10), at(13), population="retry-18 on shard a"),
                           seen(at(11, 30), population="retry-18 on shard a"))
        answer = self.ask(a, b, c, other)
        self.assertEqual(answer["status"], "supported")
        self.assertEqual(self.uses(answer)[3], ("other", "excluded", "other population"))
        self.assertEqual(self.ask(other)["covered"], [])
        outside = self.write("outside", *scan(at(13), at(14)))
        self.assertEqual(self.uses(self.ask(a, outside))[1], ("outside", "excluded", "outside the interval"))

    def test_positive_observation_inside_a_covered_window(self):
        a, b, c = self.three()
        late = self.write("late", seen(at(11, 40)), seen(at(13)), seen(at(9, 59, 59)))
        answer = self.ask(a, b, c, late)
        self.assertEqual(answer["status"], "contradicted")
        # The coverage is still complete: the conflict is with the report that saw nothing.
        self.assertEqual(answer["uncovered"], [])
        self.assertEqual(answer["conflicts"], [
            dict(self.name(late), kind="event", lines=[2, 2], at=at(11, 40), inside=[self.name(b)])])
        self.assertEqual(self.uses(answer)[3], ("late", "excluded", "no inspection window"))
        # A positive observation stands whatever method saw it, and beside any gap.
        self.assertEqual(self.ask(a, late)["status"], "contradicted")
        self.assertEqual(self.ask(late, ("person/lee", "sources/none.md"))["status"], "contradicted")
        own = self.write("b", *scan(at(11), at(12), method="live tail"), seen(at(11)))
        answer = self.ask(a, own, c)
        self.assertEqual(answer["status"], "contradicted")
        self.assertEqual(answer["conflicts"][0]["inside"], [])
        self.assertEqual(self.ask(a, own, c, question=dict(QUESTION, start=at(11, 0, 1)))["status"],
                         "unknown")

    def test_endpoint_observations_do_not_cover_the_time_between(self):
        first = self.write("first", *scan(at(10), at(10, 0, 1)), sync=False)
        last = self.write("last", *scan(at(12, 59, 59), at(13)))
        answer = self.ask(first, last)
        self.assertEqual(answer["status"], "unknown")
        self.assertEqual(answer["covered"], [span(at(10), at(10, 0, 1)), span(at(12, 59, 59), at(13))])
        self.assertEqual(answer["uncovered"], [span(at(10, 0, 1), at(12, 59, 59), seconds=10798)])
        # A bare negative at each end names no scanned window at all.
        window = dict(QUESTION)
        for name in ("first", "last"):
            self.write(name, dict(window, observation="absent"))
        answer = self.ask(first, last)
        self.assertEqual(answer["covered"], [])
        self.assertEqual(self.uses(answer)[0], ("first", "excluded", "need one complete coverage record"))

    def test_incomplete_inspections_give_no_coverage(self):
        full, negative = scan(at(11), at(12))
        for rows, reason in [
            ([dict(full, status="timeout"), negative], "coverage timeout"),
            ([dict(full, status="restricted"), negative], "coverage restricted"),
            ([dict(full, status="unfinished"), negative], "incomplete coverage"),
            ([dict(full, read=[1]), negative], "page gap"),
            ([full, negative, dict(full, status="timeout")], "coverage timeout"),
            ([full, full, negative], "need one complete coverage record"),
            ([full], "need one explicit negative observation"),
            ([full, negative, negative], "need one explicit negative observation"),
            ([full, dict(negative, end=at(12, 0, 1))], "more than one inspection window"),
            ([full, negative, *scan(at(12), at(13))], "more than one inspection window"),
            ([], "no inspection window"),
        ]:
            with self.subTest(reason=reason, rows=len(rows)):
                a, b, c = self.three()
                b = self.write("b", *rows)
                answer = self.ask(a, b, c)
                self.assertEqual(answer["status"], "unknown")
                self.assertEqual(answer["uncovered"], [span(at(11), at(12), seconds=3600)])
                self.assertEqual(self.uses(answer)[1], ("b", "excluded", reason))
                # A failed scan saw no event. Another complete inspection may cover its window.
                again = self.write("again", *scan(at(10, 30), at(12, 30)))
                self.assertEqual(self.ask(a, b, c, again)["status"], "supported")

    def test_missing_data_is_not_a_negative_result(self):
        a, b, c = self.three()
        private = self.write("extra", seen(at(11, 40)), vault="person/jonas")
        self.assertEqual(self.ask(a, b, c, private)["status"], "contradicted")
        hidden = self.ask(a, b, c, private, actor="tomas")
        absent = self.ask(a, b, c, ("person/jonas", "sources/absent.md"), actor="tomas")
        self.assertEqual(hidden["status"], "unknown")
        self.assertEqual(hidden["uncovered"], [])
        self.assertEqual(hidden["reports"][3], dict(vault=private[0], note=private[1], use="unavailable",
                                                    reason="unavailable or incomplete source"))
        self.assertIn("unavailable", hidden["reason"])
        self.assertEqual(json.dumps(hidden).replace("extra.md", "absent.md"), json.dumps(absent))
        self.assertNotIn(private[1], json.dumps(hidden["citations"]))
        # Someone outside the team learns nothing, whatever the reports hold.
        outsider = self.ask(a, b, c, actor="lee")
        self.assertEqual([outsider[k] for k in ("covered", "citations", "conflicts")], [[], [], []])
        self.assertEqual({r["use"] for r in outsider["reports"]}, {"unavailable"})
        self.assertNotIn("checksum", json.dumps(outsider))

    def test_unread_lines_withhold_the_answer(self):
        a, b, c = self.three()
        scanned = json.dumps(scan(at(11), at(12))[0])
        for rows in ([dict(seen(at(11, 40)), receipt="late")], ['{"at":1,"at":2}'], ["not JSON"],
                     [dict(QUESTION, start=at(11), end=at(12))], [seen("2026-03-19T11:40:00")],
                     [scanned.replace("[2, 1]", "[NaN, 1]")], [scanned.replace('"complete"', "Infinity")],
                     [scanned.replace('"pages": 2', '"pages": -Infinity')]):
            with self.subTest(rows=rows):
                broken = self.write("broken", *rows)
                answer = self.ask(a, b, c, broken)
                self.assertEqual(answer["status"], "unknown")
                self.assertEqual(answer["uncovered"], [])
                self.assertEqual(self.uses(answer)[3], ("broken", "excluded", "malformed line"))
                self.assertIn("malformed", answer["reason"])
                self.assertEqual(answer["citations"][-1], dict(self.name(broken), kind="invalid", lines=[2, 2]))
        # A report in the single-report format names no population or method.
        old = dict(scope=QUESTION["population"], finding=QUESTION["finding"], start=at(10), end=at(13))
        self.write("broken", dict(old, status="complete", pages=1, read=[1]), dict(old, observation="absent"))
        self.assertEqual(self.uses(self.ask(a, b, c, broken))[3], ("broken", "excluded", "malformed line"))
        # A read that ends early could hide a later event.
        for rows in ([*[""] * 2000, seen(at(11, 40))], [" " * 300000, seen(at(11, 40))]):
            long = self.write("long", *scan(at(10), at(13)), *rows)
            answer = self.ask(a, b, c, long)
            self.assertEqual((answer["status"], self.uses(answer)[3][1]), ("unknown", "unavailable"))
        heading = self.write("heading", *scan(at(10), at(13)))
        path = self.root.joinpath("vaults", *heading)
        path.write_text(path.read_text().replace("# Inspection", "# Summary"))
        self.sync()
        self.assertEqual(self.uses(self.ask(heading))[0][1], "unavailable")

    def test_withdrawn_measurement_leaves_a_gap(self):
        a, b, c = self.three()
        saved = self.record(b)
        self.assertEqual(self.ask(a, b, c)["status"], "supported")
        review = self.review(saved)
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file() and "index" not in p.parts}
        answer = self.ask(a, b, c, actor="tomas")
        self.assertEqual(answer["status"], "unknown")
        self.assertEqual(answer["uncovered"], [span(at(11), at(12), seconds=3600)])
        self.assertEqual(answer["reports"][1], dict(
            self.name(b), use="excluded", reason="withdrawn", window=dict(QUESTION, start=at(11), end=at(12)),
            withdrawals=[dict(measurement=saved["line_id"], assessment="invalidated",
                              revision=self.name(b)["checksum"], corrections=[review["line_id"]])]))
        self.assertEqual([c["kind"] for c in answer["citations"] if c["note"] == b[1]],
                         ["withdrawn coverage", "withdrawn absent"])
        # Another complete inspection of that hour can stand in for the withdrawn one.
        full, negative = scan(at(11), at(12))
        again = self.write("again", dict(full, pages=3, read=[1, 2, 3]), negative)
        self.assertNotEqual(self.name(again)["checksum"], self.name(b)["checksum"])
        self.assertEqual(self.ask(a, b, c, again)["status"], "supported")
        (self.root / "vaults" / TEAM / again[1]).unlink()
        shutil.rmtree(self.root / "index")
        self.sync()
        self.assertEqual(self.ask(a, b, c, actor="tomas"), answer)
        after = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file() and "index" not in p.parts}
        self.assertEqual(before, after)

    def test_only_a_settled_withdrawal_removes_what_a_report_saw(self):
        a, b, c = self.three()
        alarm = self.write("alarm", *scan(at(11), at(12)), seen(at(11, 40)))
        saved = self.record(alarm)
        self.assertEqual(self.ask(a, b, c, alarm)["status"], "contradicted")
        # Tomas did not write the measurement. His withdrawal leaves it disputed.
        self.review(saved, person="tomas")
        answer = self.ask(a, b, c, alarm)
        self.assertEqual(answer["status"], "contradicted")
        self.assertEqual(self.uses(answer)[3], ("alarm", "excluded", "withdrawal not settled"))
        self.assertEqual(answer["reports"][3]["withdrawals"][0]["assessment"], "disputed")
        self.assertEqual(answer["conflicts"][0]["inside"], [self.name(b)])
        self.review(saved)
        answer = self.ask(a, b, c, alarm)
        self.assertEqual(answer["status"], "supported")
        self.assertEqual(self.uses(answer)[3], ("alarm", "excluded", "withdrawn"))
        self.assertEqual([c["kind"] for c in answer["citations"]][-3:],
                         ["withdrawn coverage", "withdrawn absent", "withdrawn event"])
        self.assertEqual(self.ask(a, alarm, c)["uncovered"], [span(at(11), at(12), seconds=3600)])
        # The withdrawal was of the report as pinned. A later revision was never reviewed.
        self.write("alarm", *scan(at(11), at(12)), seen(at(11, 40)), seen(at(11, 50)))
        answer = self.ask(a, b, c, alarm)
        self.assertEqual(answer["status"], "contradicted")
        self.assertEqual(self.uses(answer)[3], ("alarm", "excluded", "withdrawal not settled"))
        self.assertEqual(len(answer["conflicts"]), 2)
        # Nothing in a withdrawn report counts, not even a line that cannot be read.
        garbled = self.write("garbled", seen(at(10, 20)), "not JSON")
        saved = self.record(garbled, trial="garbled")
        answer = self.ask(a, b, c, garbled)
        self.assertEqual((answer["status"], self.uses(answer)[3]),
                         ("contradicted", ("garbled", "excluded", "malformed line")))
        self.review(saved)
        answer = self.ask(a, b, c, garbled)
        self.assertEqual((answer["status"], self.uses(answer)[3]),
                         ("supported", ("garbled", "excluded", "withdrawn")))
        self.assertEqual([c["kind"] for c in answer["citations"]][-2:],
                         ["withdrawn event", "withdrawn invalid"])

    def test_every_measurement_that_cites_a_report_counts(self):
        a, b, c = self.three()
        alarm = self.write("alarm", *scan(at(11), at(12)), seen(at(11, 40)))
        first = self.record(alarm, b)
        second = self.record(alarm, person="tomas", trial="second")
        # An upheld measurement is no withdrawal.
        self.review(second, verdict="uphold")
        self.assertEqual(self.uses(self.ask(a, alarm, c))[1][1], "coverage")
        # One of two measurements withdrawn: no coverage from any report it cites,
        # while the other measurement still stands behind what the report saw.
        self.review(first)
        answer = self.ask(a, alarm, b, c)
        self.assertEqual(answer["status"], "contradicted")
        self.assertEqual(self.uses(answer)[1:3], [("alarm", "excluded", "withdrawal not settled"),
                                                  ("b", "excluded", "withdrawn")])
        self.assertEqual(answer["uncovered"], [span(at(11), at(12), seconds=3600)])
        self.assertEqual(len(answer["reports"][1]["withdrawals"]), 1)
        # Tomas withdraws his own measurement, which Jonas upheld: still disputed.
        self.review(second, person="tomas")
        self.assertEqual(self.ask(a, alarm, b, c)["status"], "contradicted")

    def test_refreshed_review_and_copied_measurement(self):
        a, b, c = self.three()
        saved = self.record(b)
        old = self.review(saved)
        # The evidence of the withdrawal changed, so the ledger cannot verify it for now.
        (self.root / "vaults" / TEAM / "sources/shard.md").write_text("# Shard\n\nShard b, all hour.\n")
        self.sync()
        entry = self.ask(a, b, c)["reports"][1]
        self.assertEqual((entry["reason"], entry["withdrawals"][0]["assessment"]),
                         ("withdrawal not settled", "unknown"))
        new = self.review(saved)
        self.assertNotEqual(new["line_id"], old["line_id"])
        entry = self.ask(a, b, c)["reports"][1]
        self.assertEqual(entry["reason"], "withdrawn")
        self.assertEqual(entry["withdrawals"][0]["corrections"], [new["line_id"]])
        # Two identical measurement lines share an ID. The ledger cannot say which
        # one was withdrawn, and neither can this helper.
        note = self.root / "vaults" / TEAM / coverage.NOTE
        text = note.read_text()
        run, = [line for line in text.splitlines() if line.startswith("- [experiment-v1]")]
        note.write_text(text.replace(run, run + "\n" + run))
        self.sync()
        answer = self.ask(a, b, c)
        self.assertEqual(answer["uncovered"], [span(at(11), at(12), seconds=3600)])
        self.assertEqual(answer["reports"][1]["reason"], "withdrawal not settled")
        self.assertEqual([w["assessment"] for w in answer["reports"][1]["withdrawals"]], ["unknown"])

    def test_superseded_ledger_lines_are_history(self):
        a, b, c = self.three()
        saved = self.record(b)
        review = self.review(saved)
        note = self.root / "vaults" / TEAM / coverage.NOTE

        def supersede(receipt):
            pointer = "[[%s#^%s]]" % (coverage.NOTE, receipt["line_id"])
            with note.open("a") as stream:
                stream.write("- [supersedes] Recheck %s #stated src:[[%s]]\n" % (pointer, b[1]))
            self.sync()

        self.assertEqual(self.ask(a, b, c)["reports"][1]["reason"], "withdrawn")
        supersede(review)
        answer = self.ask(a, b, c)
        self.assertEqual(answer["status"], "supported")
        self.assertNotIn("withdrawals", answer["reports"][1])
        reissued = self.review(saved)
        entry = self.ask(a, b, c)["reports"][1]
        self.assertEqual((entry["reason"], entry["withdrawals"][0]["corrections"]),
                         ("withdrawn", [reissued["line_id"]]))
        # A replaced measurement no longer speaks for the report, as in `lookup`.
        supersede(saved)
        answer = self.ask(a, b, c)
        self.assertEqual(answer["status"], "supported")
        self.assertNotIn("withdrawals", answer["reports"][1])

    def test_each_vault_has_its_own_ledger(self):
        own = "person/jonas"
        a, _, c = self.three()
        b = self.write("b", *scan(at(11), at(12)), vault=own)
        self.assertEqual(self.ask(a, b, c)["status"], "supported")
        review = self.review(self.record(b, vault=own), vault=own)
        answer = self.ask(a, b, c)
        self.assertEqual(answer["uncovered"], [span(at(11), at(12), seconds=3600)])
        self.assertEqual(self.uses(answer), [
            ("a", "coverage", "complete scan with an explicit negative observation"),
            ("b", "excluded", "withdrawn"),
            ("c", "coverage", "complete scan with an explicit negative observation")])
        # Tomas cannot read that vault. He learns neither the window nor the withdrawal.
        hidden = self.ask(a, b, c, actor="tomas")
        self.assertEqual(hidden["reports"][1], dict(vault=own, note=b[1], use="unavailable",
                                                    reason="unavailable or incomplete source"))
        self.assertNotIn(review["line_id"], json.dumps(hidden))
        self.assertEqual(hidden["covered"], [span(at(10), at(11)), span(at(12), at(13))])
        # A ledger that cannot be decoded takes the coverage of its own vault only.
        self.record(a)
        note = self.root / "vaults" / TEAM / coverage.NOTE
        note.write_text(note.read_text().replace('{"conditions"', '{conditions'))
        again = self.write("again", *scan(at(10), at(13)), vault=own)
        answer = self.ask(a, again, c)
        self.assertEqual(answer["status"], "supported")
        self.assertEqual([use for _, use, _ in self.uses(answer)], ["excluded", "coverage", "excluded"])

    def test_unreadable_ledger_gives_no_coverage(self):
        a, b, c = self.three()
        alarm = self.write("alarm", seen(at(11, 40)))
        self.review(self.record(c))
        first_hour = dict(QUESTION, end=at(11))
        self.assertEqual(self.ask(a, question=first_hour)["status"], "supported")
        note = self.root / "vaults" / TEAM / coverage.NOTE
        text = note.read_text()
        # Neither broken line is about report a. A ledger that cannot be decoded
        # whole still cannot say that nothing was withdrawn.
        for old, new in (('[experiment-v1] {"conditions"', "[experiment-v1] {conditions"),
                         ('experiment-review-v1 {"line_id"', "experiment-review-v1 {line_id")):
            with self.subTest(line=new):
                self.assertEqual(text.count(old), 1)
                note.write_text(text.replace(old, new))
                self.sync()
                answer = self.ask(a, question=first_hour)
                self.assertEqual((answer["status"], answer["covered"]), ("unknown", []))
                answer = self.ask(a, b, c)
                self.assertEqual(answer["covered"], [])
                self.assertEqual({r["reason"] for r in answer["reports"]},
                                 {"withdrawals could not be checked"})
                # What a report of that vault saw still stands.
                answer = self.ask(a, b, c, alarm)
                self.assertEqual(answer["status"], "contradicted")
                self.assertEqual(answer["conflicts"][0]["inside"], [])

    def test_usage_notes(self):
        # Replay the commands of COVERAGE.md in order and hold its words to the answers.
        blocks = re.findall(r"```sh\n(.*?)```", (HERE / "COVERAGE.md").read_text(), re.S)
        self.assertEqual(len(blocks), 3)
        (self.root / "vaults" / TEAM / "sources").mkdir(parents=True)
        env = dict(self.env, root=str(self.root), work=self.env["HOME"])
        result = subprocess.run(["bash", "-c", "\n".join(blocks)], cwd=HERE.parents[1], env=env,
                                capture_output=True, text=True, timeout=120)
        self.assertFalse(result.stderr)
        first, gap, late = map(json.loads, re.findall(r"^\{\n.*?^\}$", result.stdout, re.M | re.S))
        self.assertEqual([a["status"] for a in (first, gap, late)], ["supported", "unknown", "contradicted"])
        self.assertEqual((first["covered"], first["uncovered"]), ([span(at(10), at(13))], []))
        self.assertEqual(gap["uncovered"], [span(at(11), at(11, 0, 1), seconds=1)])
        self.assertEqual([r["use"] for r in gap["reports"]], ["coverage"] * 3)
        conflict, = late["conflicts"]
        self.assertEqual((conflict["note"], conflict["lines"], conflict["at"]),
                         ("sources/scan-12.md", [4, 4], at(11, 40)))
        self.assertEqual([r["note"] for r in conflict["inside"]], ["sources/scan-11.md"])
        self.assertEqual(late["uncovered"], [])

    def test_line_break_in_the_ledger_cannot_hide_a_withdrawal(self):
        a, b, c = self.three()
        saved = self.record(b)
        note = self.root / "vaults" / TEAM / coverage.NOTE
        text = note.read_text()
        for mark, rest in (("\u2028", "continued"), ("\r", "continued"), ("\x0c", "continued"),
                           ("\x85", "continued"), ("\u2028", "- continued"), ("\r", "- [note] more")):
            with self.subTest(mark=mark, rest=rest):
                # The client numbers lines by every Unicode line break, the server by
                # line feeds. The review that follows would carry the wrong words.
                with note.open("w", newline="") as stream:
                    stream.write(text + "- context" + mark + rest + "\n")
                self.sync()
                self.review(saved)
                answer = self.ask(a, b, c)
                self.assertEqual((answer["status"], answer["covered"]), ("unknown", []))
                self.assertEqual({r["reason"] for r in answer["reports"]},
                                 {"withdrawals could not be checked"})
        # The same with a line made to pass for the review: its words without the bullet,
        # after a line break that only the client sees.
        note.write_text(text)
        self.sync()
        self.review(saved)
        withdrawn = self.ask(a, b, c)
        self.assertEqual(self.uses(withdrawn)[1], ("b", "excluded", "withdrawn"))
        lines = note.read_text().splitlines(keepends=True)
        self.assertTrue(lines[-1].startswith("- [contradiction] experiment-review-v1 "))
        for copy in (lines[-1][2:], lines[-1]):
            with self.subTest(bullet=copy == lines[-1]):
                with note.open("w", newline="") as stream:
                    stream.write("".join(lines[:-1]) + "context\u2028" + copy + lines[-1])
                self.sync()
                answer = self.ask(a, b, c)
                self.assertEqual(answer["status"], "unknown")
                self.assertTrue(any(gap["start"] <= at(11) and at(12) <= gap["end"]
                                    for gap in answer["uncovered"]))
                self.assertNotEqual(self.uses(answer)[1][1], "coverage")
        note.write_text(text)
        self.sync()
        self.assertEqual(self.ask(a, b, c)["status"], "supported")

    def test_skipped_ledger_is_not_an_absent_ledger(self):
        a, b, c = self.three()
        self.review(self.record(b))
        withdrawn = self.ask(a, b, c)
        self.assertEqual(self.uses(withdrawn)[1], ("b", "excluded", "withdrawn"))
        note = self.root / "vaults" / TEAM / coverage.NOTE
        kept = self.root / "kept.md"
        note.rename(kept)
        self.sync()
        # No ledger and nothing skipped: nothing was withdrawn.
        self.assertEqual(self.ask(a, b, c)["status"], "supported")
        # The server serves neither a link nor a note over its size limit, and says
        # `not_found` for both. The withdrawal may be in there.
        note.symlink_to(kept)
        cases = [("link", lambda: None),
                 ("size", lambda: (note.unlink(), note.write_text(kept.read_text() + "x" * (9 << 20))))]
        for name, change in cases:
            with self.subTest(case=name):
                change()
                self.sync()
                answer = self.ask(a, b, c)
                self.assertEqual((answer["status"], answer["covered"]), ("unknown", []))
                self.assertEqual({r["reason"] for r in answer["reports"]},
                                 {"withdrawals could not be checked"})
        note.unlink()
        kept.rename(note)
        self.sync()
        self.assertEqual(self.ask(a, b, c), withdrawn)

    def test_invalid_request(self):
        a = self.write("a", *scan(at(10), at(13)))
        self.assertEqual(self.ask(a)["status"], "supported")
        for change in (dict(start=at(13)), dict(start="2026-02-30T00:00:00Z"), dict(end="today"),
                       dict(population=" all"), dict(method=""), dict(finding="two\nlines")):
            with self.subTest(change=change):
                self.ask(a, question=dict(QUESTION, **change), invalid=True)
        self.ask((TEAM, "sources/../a.md"), invalid=True)
        self.ask(invalid=True)
        self.env["EXOGRAPH_BINARY"] = str(self.root / "missing")
        result = self.run_helper("inspection_coverage.py", QUESTION, [a], "jonas")
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("EXOGRAPH_BINARY", result.stderr)


if __name__ == "__main__":
    unittest.main()
