#!/usr/bin/env python3
"""Checks the evaluation itself: the writers' rule, and that every check can fail.

    python3 eval/writers/writers_test.py

Python standard library only; no binary is needed. The vault the checks read is written
here by hand, in the form the contract gives, and then damaged one way at a time.
"""

import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import checks  # noqa: E402
import run  # noqa: E402
import writer  # noqa: E402

DAY = "2026-12-22"
PATH = "parts-count.md"
TITLE = "Parts count"


# ---- the writer's rule ----

LANDED = (True, {"checksum": "new", "write_id": "w.1", "author": {"id": "a"}, "written": []})
LOST = writer.Uncertain("timeout")


def error(code):
    return False, {"error": {"code": code, "message": "said so", "checksum": "current"}}


class Script:
    """A memory that answers as told. `mine` says at which looks the note holds the line."""

    def __init__(self, answers, mine=()):
        self.answers, self.mine = list(answers), mine
        self.looks, self.sent = 0, []

    def look(self):
        self.looks += 1
        return "seen %d" % self.looks, "mine" if self.looks in self.mine else ""

    def append(self, checksum):
        self.sent.append(checksum)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def land(script, retries=6, blind=False):
    meets = []
    tries, end = writer.land(script, lambda text: text == "mine", retries, lambda: meets.append(len(script.sent)), blind)
    assert meets == [0, 1], "it meets the others before the first try and after it"
    return [t["outcome"] for t in tries], end


class Rule(unittest.TestCase):
    def test_a_stale_writer_reads_again_and_writes_on_what_it_read(self):
        s = Script([error("stale_checksum"), error("stale_checksum"), LANDED])
        self.assertEqual(land(s), (["stale", "stale", "landed"], "landed"))
        self.assertEqual(s.sent, ["seen 1", "seen 2", "seen 3"])

    def test_retries_are_bounded(self):
        s = Script([error("stale_checksum")] * 20)
        self.assertEqual(land(s, retries=6), (["stale"] * 7, "gave up"))

    def test_an_uncertain_write_that_landed_is_not_sent_again(self):
        for uncertain in (LOST, error("internal")):
            s = Script([uncertain, LANDED], mine=[2])
            self.assertEqual(land(s), (["uncertain"], "found"))
            self.assertEqual(len(s.sent), 1)

    def test_an_uncertain_write_that_did_not_land_is_sent_again_after_a_read(self):
        for uncertain in (LOST, error("internal")):
            s = Script([uncertain, LANDED])
            self.assertEqual(land(s), (["uncertain", "landed"], "landed"))
            self.assertEqual(s.sent, ["seen 1", "seen 2"])

    def test_the_last_uncertain_write_is_settled_before_giving_up(self):
        self.assertEqual(land(Script([LOST], mine=[2]), retries=0), (["uncertain"], "found"))
        self.assertEqual(land(Script([LOST]), retries=0), (["uncertain"], "gave up"))

    def test_a_wrong_request_is_not_repeated(self):
        for code in ("invalid_argument", "refused", "invalid_line", "not_found"):
            self.assertEqual(land(Script([error(code)])), (["refused"], "refused"))

    def test_the_blind_writer_sends_a_landed_line_again(self):
        s = Script([LOST, LANDED], mine=[2])
        self.assertEqual(land(s, blind=True), (["uncertain", "landed"], "landed"))

    def test_a_line_is_known_by_its_words_and_its_writer(self):
        w = run.workers(TITLE)[0]
        line = checks.lines(w, [DAY])[0]
        self.assertTrue(writer.holds("x\n%s\n" % line, w["observation"], w["name"]))
        self.assertFalse(writer.holds(line.replace("(by:cutting@", "(by:packing@"), w["observation"], w["name"]))
        self.assertFalse(writer.holds(line.replace("42 parts", "420 parts"), w["observation"], w["name"]))


# ---- the checks ----

class Story:
    """The files of one race in which the seven landed in order, and what they were told."""

    def __init__(self, directory):
        self.directory = directory
        self.first, self.writers = run.foreman(TITLE), run.workers(TITLE)
        self.log, self.reports, self.bodies = [], [], []
        self.start = ("---\ntitle: %s\n---\n# %s\n\n## Observations\n\n%s\n" % (
            TITLE, TITLE, checks.lines(self.first, [DAY])[0])).encode()
        self.content = self.start
        self.append(self.first, None, checks.checksum(self.start))
        for w in self.writers:
            before = checks.checksum(self.content)
            self.content += (checks.lines(w, [DAY])[0] + "\n").encode()
            self.append(w, before, checks.checksum(self.content))
        self.records = {checks.author(w)["id"]: checks.record(checks.author(w)) for w in [self.first] + self.writers}
        versions = [e["after"] for e in self.log]
        for i, (w, e) in enumerate(zip(self.writers, self.log[1:])):
            tries = [{"outcome": "stale", "expected": versions[k], "checksum": versions[k + 1]} for k in range(i)]
            tries.append({"outcome": "landed", "expected": e["before"], "checksum": e["after"],
                          "write_id": e["id"], "author": checks.author(w)})
            self.reports.append({"name": w["name"], "end": "landed", "tries": tries})
        held = self.content.decode().split("\n")
        self.body = {"text": self.content.decode(), "loc": {"checksum": versions[-1]}, "lines": [
            {"loc": {"lines": [held.index(l) + 1] * 2, "line_id": checks.hashlib.sha256(l[2:].encode()).hexdigest()[:12]},
             "write_id": e["id"], "author": checks.author(w)}
            for w, e in zip([self.first] + self.writers, self.log) for l in e["lines"]]}

    def append(self, w, before, after):
        n = len(self.log) + 1
        self.log.append({
            "id": "%012x.1" % n, "session": "%012x" % n, "order": n, "note": PATH, "author": checks.author(w)["id"],
            "before": before, "after": after, "lines": checks.lines(w, [DAY]),
            "served": {"notes": [{"path": PATH, "checksum": before}] if before else []}})

    def problems(self):
        """Writes the files, and runs every check on them."""
        writes = os.path.join(self.directory, ".exograph", "writes", "2026-12")
        authors = os.path.join(self.directory, ".exograph", "authors")
        os.makedirs(writes)
        os.makedirs(authors)
        for e in self.log:
            with open(os.path.join(writes, e["session"] + ".jsonl"), "a") as f:
                f.write(json.dumps(e) + "\n")
        for ident, fields in self.records.items():
            with open(os.path.join(authors, ident + ".md"), "w") as f:
                f.write("---\n%screated: %s\n---\n" % ("".join("%s: %s\n" % x for x in fields.items()), DAY))
        with open(os.path.join(self.directory, PATH), "wb") as f:
            f.write(self.content)
        vault = checks.Vault(self.directory)
        return (checks.check_log(vault) + checks.check_note(vault, PATH, self.start, self.first, self.writers, {DAY})
                + checks.check_reports(vault, PATH, self.start, self.reports)
                + checks.check_first_round(vault, PATH, self.reports)
                + checks.check_read(vault, PATH, [self.first] + self.writers, self.body))


class Checks(unittest.TestCase):
    def after(self, damage):
        with tempfile.TemporaryDirectory() as d:
            story = Story(d)
            damage(story)
            return story.problems()

    def caught(self, damage, text, who=()):
        """The damage is found, by the check that is there for it, and blamed on `who`."""
        problems = self.after(damage)
        self.assertTrue(any(text in t for _, t in problems), problems)
        self.assertEqual({n for n, _ in problems if n}, set(who), problems)

    def test_a_right_story_has_no_problem(self):
        self.assertEqual(self.after(lambda s: None), [])

    def test_a_lost_observation(self):
        def damage(s):
            s.content = s.content.replace((checks.lines(s.writers[2], [DAY])[0] + "\n").encode(), b"")
        self.caught(damage, "in the note 0 times", ["welding"])
        self.caught(damage, "not what its log adds up to", ["welding"])

    def test_an_observation_written_twice(self):
        def damage(s):
            before = checks.checksum(s.content)
            s.content += (checks.lines(s.writers[2], [DAY])[0] + "\n").encode()
            s.append(s.writers[2], before, checks.checksum(s.content))
        self.caught(damage, "in the note 2 times", ["welding"])
        self.caught(damage, "was written 2 times", ["welding"])

    def test_a_changed_byte_of_the_first_version(self):
        def damage(s):
            s.content = s.content.replace(b"title: Parts", b"title: parts")
        self.caught(damage, "not what its log adds up to")

    def test_two_writes_on_one_version(self):
        def damage(s):
            s.log[3]["before"] = s.log[2]["before"]
        self.caught(damage, "not made on the version before it", ["welding"])

    def test_a_write_on_a_version_never_read(self):
        self.caught(lambda s: s.log[4]["served"].update(notes=[]), "its session never read")

    def test_a_write_credited_to_another(self):
        def damage(s):
            s.log[4]["author"] = s.log[5]["author"]
        self.caught(damage, "is credited to", ["painting"])

    def test_a_missing_and_a_wrong_author_record(self):
        packing = checks.author(run.workers(TITLE)[-1])["id"]
        self.caught(lambda s: s.records.pop(packing), "author record is None", ["packing"])
        self.caught(lambda s: s.records[packing].update(chain="agent:packing"), "author record is", ["packing"])

    def test_a_log_entry_for_a_line_nobody_wrote(self):
        def damage(s):
            before = checks.checksum(s.content)
            s.append(s.writers[0], before, checks.checksum(s.content + b"- [fact] Other\n"))
            s.log[-1]["lines"] = ["- [fact] Other"]
        self.caught(damage, "nobody was to write")

    def test_the_write_order(self):
        self.caught(lambda s: s.log[-1].update(order=9), "write order")
        self.caught(lambda s: s.log[-1].update(id=s.log[-2]["id"]), "a write id is in the log twice",
                    ["inspection", "packing"])     # what both were told no longer fits the log

    def test_two_writes_of_one_session(self):
        self.caught(lambda s: s.log[-1].update(session=s.log[-2]["session"]), "share a session")

    def test_what_the_first_round_must_give(self):
        def two_winners(s):
            s.reports[1]["tries"][0] = dict(s.reports[1]["tries"][1])
        self.caught(two_winners, "not one success and 6 stale answers", ["drilling"])

        def timeout(s):
            s.reports[6]["tries"][0] = {"outcome": "uncertain", "expected": s.log[0]["after"], "why": "timeout"}
        self.caught(timeout, "not one success and 6 stale answers")

        def another_checksum(s):
            s.reports[3]["tries"][0]["checksum"] = s.log[4]["after"]
        self.caught(another_checksum, "not told the winner's checksum", ["painting"])

        def another_start(s):
            s.reports[3]["tries"][0]["expected"] = "sha256:0"
        self.caught(another_start, "common version", ["painting"])

    def test_what_a_writer_was_told(self):
        def another_write(s):
            s.reports[5]["tries"][-1]["write_id"] = "000000000000.1"
        self.caught(another_write, "it was told of write", ["inspection"])

        def its_own_checksum(s):
            s.reports[5]["tries"][1]["checksum"] = s.reports[5]["tries"][1]["expected"]
        self.caught(its_own_checksum, "a stale answer gave", ["inspection"])

        def gave_up(s):
            s.reports[5].update(end="gave up")
        self.caught(gave_up, "it gave up", ["inspection"])

    def test_what_read_says_later(self):
        self.caught(lambda s: s.body.update(text=s.body["text"] + "\n"), "does not serve the file")
        self.caught(lambda s: s.body["lines"].pop(), "gives 7 observations, the log 8")
        self.caught(lambda s: s.body["lines"][3].pop("write_id"), "gives the observation {")
        self.caught(lambda s: s.body["lines"][3].update(author=s.body["lines"][4]["author"]), "gives the observation {")


if __name__ == "__main__":
    unittest.main()
