#!/usr/bin/env python3
"""Checks the evaluation itself: the writers' rule, and that what it judges can fail.

    python3 eval/writers/writers_test.py

Python standard library only. Set EXOGRAPH to a binary to include the live race.
The offline checks use a synthetic vault damaged one way at a time.
"""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import checks  # noqa: E402
import origins  # noqa: E402
import recovery  # noqa: E402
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
        self.looks, self.ended, self.sent = 0, 0, []

    def end(self):
        self.ended += 1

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
    meets, tries = [], []
    end = writer.land(script, lambda text: text == "mine", retries, lambda: meets.append(len(script.sent)), tries, blind)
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
            self.assertEqual((len(s.sent), s.ended), (1, 1))

    def test_an_uncertain_write_that_did_not_land_is_sent_again_after_a_read(self):
        for uncertain in (LOST, error("internal")):
            s = Script([uncertain, LANDED])
            self.assertEqual(land(s), (["uncertain", "landed"], "landed"))
            self.assertEqual(s.sent, ["seen 1", "seen 2"])

    def test_an_answer_without_its_fields_is_uncertain(self):
        for answer in ((True, {"checksum": "new"}), (True, None), (False, None),
                       (False, {"error": {"code": "stale_checksum"}})):
            s = Script([answer, LANDED], mine=[2])
            self.assertEqual((land(s), s.ended), ((["uncertain"], "found"), 1))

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


# ---- the client, and what happens when the server fails it ----

SERVER = """#!%s
import json, os, signal, sys, time

# writer.main makes the writer the group leader. Its ID stays reserved
# while we are in the group, even if it dies before this script starts.
client = os.getpgrp()

def kill_client():
    if client > 1 and os.getppid() == client:
        try:
            os.kill(client, signal.SIGKILL)
        except ProcessLookupError:
            pass
    sys.exit(1)

here = os.path.dirname(os.path.abspath(__file__))
if sys.argv[1] != "serve":
    sys.exit(0)
for line in sys.stdin:
    m = json.loads(line)
    if "id" not in m:
        continue
    step = "ready"
    own = "/steps-" + sys.argv[-1].split(":")[-1]
    if m["method"] == "tools/call" and os.path.exists(here + own):
        with open(here + own) as f:
            step = json.load(f)[m["params"]["name"]]
    elif m["method"] == "tools/call" or os.path.exists(here + "/slow-start"):
        with open(here + "/steps") as f:
            steps = json.load(f)
        step = steps.pop(0) if steps else "die"
        with open(here + "/steps", "w") as f:
            json.dump(steps, f)
    if step == "kill the client":
        kill_client()
    if step == "die":
        sys.exit(1)
    after = None
    if isinstance(step, list):
        step, after = step
    if after == "slowly":
        time.sleep(1.5)
    if step == "hang":
        time.sleep(600)
    result = {} if step == "ready" else {"structuredContent": step, "isError": "error" in step,
                                         "content": [{"type": "text", "text": json.dumps(step)}]}
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": result}), flush=True)
    if after == "then kill the client":
        time.sleep(0.5)
        kill_client()
""" % sys.executable
READ = {"loc": {"checksum": "seen"}, "text": "", "truncated": False}
STALE, INTERNAL = error("stale_checksum")[1], error("internal")[1]


class Pipe(list):
    """A writer's end of its pipe, when everyone else is always at the barrier."""
    send, close = list.append, lambda self: None
    poll, recv = lambda self, _: True, lambda self: "go"


class Client(unittest.TestCase):
    """The client against a server that answers `steps`, one per call, across restarts."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.binary = os.path.join(self.dir.name, "server")
        with open(self.binary, "w") as f:
            f.write(SERVER)
        os.chmod(self.binary, 0o755)

    def task(self, steps):
        with open(os.path.join(self.dir.name, "steps"), "w") as f:
            json.dump(steps, f)
        w = run.workers(TITLE)[0]
        return {"binary": self.binary, "root": self.dir.name, "caller": [], "client": w["client"], "deadline": 0.5,
                "vault": "v", "note": PATH, "observation": w["observation"], "name": "cutting", "retries": 6,
                "patience": 1}

    def report(self, steps):
        """What the writer's process would send."""
        pipe = Pipe()
        setpgrp, os.setpgrp = os.setpgrp, lambda: None
        try:
            writer.main(self.task(steps), pipe)
        finally:
            os.setpgrp = setpgrp
        [report] = [said for said in pipe if said != "ready"]
        return report

    def test_the_server_is_gone_after_an_uncertain_write(self):
        for step, why in ((INTERNAL, "internal: said so"), ("hang", "timeout"), ("die", "no answer")):
            memory = writer.Memory(self.task([READ, step]))
            memory.look()
            proc = memory.server.proc
            it = writer.attempt(memory, "seen")
            self.assertEqual((it["outcome"], it["why"][:len(why)]), ("uncertain", why))
            self.assertIsNone(memory.server)
            self.assertIsNotNone(proc.returncode)

    def test_a_read_without_an_answer_is_made_again(self):
        r = self.report([READ, STALE, "hang", "die", READ, LANDED[1]])
        self.assertEqual((r["end"], len(r["tries"]), len(r["lost_reads"])), ("landed", 2, 2))

    def test_the_tries_are_kept_when_the_reads_fail(self):
        r = self.report([READ, STALE, "hang", "hang", "hang"])
        self.assertEqual((r["end"], r["lost_reads"]), ("failed", ["timeout"] * 3))
        self.assertEqual([t["outcome"] for t in r["tries"]], ["stale"])
        m = run.measure([r])
        self.assertEqual((m["retries"], m["timeouts"], m["lost_reads"]), (0, 3, 3))

    def test_lost_reads_count_when_nobody_came_to_write(self):
        r = self.report(["hang"] * 3)
        self.assertEqual((r["tries"], run.measure([r])["timeouts"]), ([], 3))

    def test_a_binary_that_is_not_there(self):
        done = subprocess.run([sys.executable, os.path.join(HERE, "run.py"), "--binary", self.binary + "-not"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout.split("\n")[-2]), (1, "FAIL"), done.stderr)

    def test_a_read_answered_as_its_time_ran_out_is_made_again(self):
        memory = writer.Memory(self.task([READ, READ]))
        call = memory.call

        def late(*args):
            answer = call(*args)
            if not memory.lost_reads:
                memory.end()
            return answer
        memory.call = late
        self.assertEqual(memory.look()[0], "seen")
        self.assertIsNotNone(memory.server)
        self.assertEqual(memory.lost_reads, ["timeout"])
        memory.end()

    def pair(self, cutting, drilling):
        """Two real writer processes, each with a server that gives its own (read, write)."""
        self.task([])
        for name, (read, write) in (("cutting", cutting), ("drilling", drilling)):
            with open(os.path.join(self.dir.name, "steps-" + name), "w") as f:
                json.dump({"read": read, "note_append": write}, f)
        workers = [dict(w, chain=["agent:" + w["name"]]) for w in run.workers(TITLE)[:2]]
        began = time.monotonic()
        one, other = run.together(self.binary, self.dir.name, [(w, PATH, {}) for w in workers], 5)
        self.assertLess(time.monotonic() - began, 40, "it waited for a dead writer")
        self.assertEqual((one["end"], one["why"]), ("failed", "the process died"))
        self.assertEqual(other["end"], "failed")
        return [t["outcome"] for t in other["tries"]]

    def test_a_writer_killed_while_it_writes(self):
        self.assertEqual(self.pair((READ, "kill the client"), (READ, STALE)), ["stale"])

    def test_a_writer_killed_while_it_waits_at_the_first_barrier(self):
        self.assertEqual(self.pair(([READ, "then kill the client"], STALE), ([READ, "slowly"], STALE)), [])

    def test_a_writer_killed_while_it_waits_at_the_second_barrier(self):
        self.assertEqual(self.pair((READ, [STALE, "then kill the client"]), (READ, [STALE, "slowly"])), ["stale"])

    def test_orphaned_server_sends_no_signal(self):
        # The client starts the server in its group and exits. Only then do we
        # send the request through the inherited pipes. Record even a kill of PID 1.
        client = """
import os, runpy, sys
os.setpgrp()
if os.fork():
    sys.exit(0)
os.kill = lambda pid, sig: print("signal", pid, sig, file=sys.stderr)
sys.argv = sys.argv[1:]
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
finally:
    print("done", file=sys.stderr)
"""
        for step in ("kill the client", [READ, "then kill the client"]):
            with self.subTest(step=step):
                self.task([step])
                with subprocess.Popen([sys.executable, "-c", client, self.binary, "serve"],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                      text=True) as proc:
                    self.assertEqual(proc.wait(timeout=10), 0)
                    _, err = proc.communicate('{"id":1,"method":"tools/call"}\n', timeout=10)
                self.assertEqual(err, "done\n")
                with open(os.path.join(self.dir.name, "steps")) as f:
                    self.assertEqual(json.load(f), [])

    def test_a_server_that_never_starts_has_a_deadline_too(self):
        open(os.path.join(self.dir.name, "slow-start"), "w").close()
        self.assertEqual(self.report(["hang"] * 3)["lost_reads"], ["timeout"] * 3)

    def test_a_run_that_breaks_down_still_says_so_and_reports(self):
        self.task([])
        out = os.path.join(self.dir.name, "report.json")
        done = subprocess.run([sys.executable, os.path.join(HERE, "run.py"), "--binary", self.binary, "--notes", "1",
                               "--deadline", "1", "--out", out], capture_output=True, text=True, timeout=120)
        self.assertEqual((done.returncode, done.stdout.split("\n")[-2]), (1, "FAIL"), done.stderr)
        with open(out) as f:
            self.assertTrue(all(p["problems"] for p in json.load(f)["parts"]))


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
                          "write_id": e["id"], "author": checks.author(w),
                          "written": [{"line": self.start.count(b"\n") + 1 + i, "line_id": checks.line_id(l)}
                                      for l in e["lines"]]})
            self.reports.append({"name": w["name"], "end": "landed", "tries": tries})
        held = self.content.decode().split("\n")
        self.body = {"text": self.content.decode(), "loc": {"checksum": versions[-1]}, "lines": [
            {"loc": {"lines": [held.index(l) + 1] * 2, "line_id": checks.line_id(l)},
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
                + checks.check_reports(vault, PATH, self.start, self.writers, self.reports)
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

    def test_a_log_that_does_not_begin_with_the_common_version(self):
        self.caught(lambda s: s.log[0].update(after="sha256:0"), "does not begin with the note",
                    run.STATIONS[1:])       # each was told that a version the log lacks is stale

    def test_a_write_that_did_more_than_add_its_line(self):
        self.caught(lambda s: s.log[-1].update(after="sha256:0"), "did not add its lines and nothing else", ["packing"])

    def test_a_first_winner_that_is_not_first_in_the_log(self):
        def damage(s):
            s.reports[0]["tries"][0]["write_id"] = s.log[2]["id"]
        self.caught(damage, "not the first write in the log", ["cutting"])

    def test_a_line_that_landed_though_its_writer_was_told_it_is_stale(self):
        def damage(s):
            r = s.reports[3]
            r["end"] = "found"
            r["tries"][-1] = {"outcome": "stale", "expected": s.log[4]["before"], "checksum": s.log[4]["after"]}
        self.caught(damage, "but it was told stale", ["painting"])

        def uncertain(s):
            s.reports[3].update(end="found")
            s.reports[3]["tries"][-1] = {"outcome": "uncertain", "expected": s.log[4]["before"], "why": "timeout"}
        self.assertEqual(self.after(uncertain), [])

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

        def another_line(s):
            s.reports[5]["tries"][-1]["written"][0]["line"] -= 1
        self.caught(another_line, "it was told that its line is", ["inspection"])

        def another_author(s):
            s.reports[5]["tries"][-1]["author"] = dict(checks.author(s.writers[5]), kind="human")
        self.caught(another_author, "it was told that its author is", ["inspection"])

        def its_own_checksum(s):
            s.reports[5]["tries"][1]["checksum"] = s.reports[5]["tries"][1]["expected"]
        self.caught(its_own_checksum, "no later version", ["inspection"])

        def an_earlier_checksum(s):
            s.reports[5]["tries"][3]["checksum"] = s.log[1]["after"]
        self.caught(an_earlier_checksum, "no later version", ["inspection"])

        def gave_up(s):
            s.reports[5].update(end="gave up")
        self.caught(gave_up, "it gave up", ["inspection"])

    def test_what_read_says_later(self):
        self.caught(lambda s: s.body.update(text=s.body["text"] + "\n"), "does not serve the file")
        self.caught(lambda s: s.body["lines"].pop(), "gives 7 observations, the log 8")
        self.caught(lambda s: s.body["lines"][3].pop("write_id"), "gives the observation {")
        self.caught(lambda s: s.body["lines"][3].update(author=s.body["lines"][4]["author"]), "gives the observation {")


def told(name, *outcomes, end="landed"):
    return {"name": name, "end": end, "lost_reads": [], "tries": [
        {"outcome": o, "sent": 0, "answered": 1} for o in outcomes]}


class Origins(unittest.TestCase):
    """A reader who sees the reports in reverse order and only two receipts."""

    def setUp(self):
        workers = origins.assign(run.workers("Uncertain count"))[::-1]
        lines = [checks.lines(w, [DAY])[0] for w in workers]
        text = "".join(line + "\n" for line in lines)
        loc = dict(vault=run.VAULT, note=origins.NOTE, checksum=checks.checksum(text.encode()))
        observations = [
            dict(author=checks.author(w), loc=dict(loc, lines=[n, n], line_id=checks.line_id(line)),
                 sources=[dict(target="Reports", at=w["observation"]["sources"][0]["at"], resolved=True)])
            for n, (w, line) in enumerate(zip(workers, lines), 1)]
        self.body = dict(text=text, truncated=False, loc=loc, lines=observations)
        self.sources = {name: (origins.HERE / name).read_text() for name in ("runs.md", "reports.md")}

    def call(self, tool, args):
        self.assertEqual(tool, "read")
        vault, note = args["vault"], args["note"]
        if vault == "person/alice":
            self.assertEqual(note, "sources/other.md")
            return False, {"error": {"code": "not_found"}}
        self.assertEqual(vault, run.VAULT)
        text = self.sources[note.split("/")[-1]]
        loc = dict(vault=vault, note=note, checksum=checks.checksum(text.encode()))
        return True, dict(text=text, truncated=False, loc=loc)

    def observe(self):
        return origins.observe(self, run.VAULT, (True, self.body))

    def test_count_by_author_fails_even_among_resolved_reports(self):
        result = self.observe()
        self.assertEqual(origins.grade(result, run.VAULT, self.body["text"]), [])
        self.assertEqual((result["authors"], result["known_authors"]), (7, 5))
        self.assertEqual(result["origins"], ["job-17", "job-18"])
        self.assertEqual(result["unknown"], ["outside", "rumour"])
        [group] = result["comparisons"]
        self.assertEqual(group["status"], "disputed")
        self.assertEqual(group["outcomes"]["fail"]["job-18"][0]["lines"], [3, 3])
        self.assertEqual([r["record"]["report"] for r in result["reports"] if r["execution"] == "job-17"],
                         ["bench", "digest", "relay", "watch"])

    def test_a_report_in_the_source_alone_cannot_supply_a_missing_original(self):
        self.body["lines"].pop()  # bench never landed
        result = self.observe()
        self.assertIn("digest", result["unknown"])
        self.assertIn("relay", result["unknown"])
        self.assertTrue(origins.grade(result, run.VAULT, self.body["text"]))

    def test_missing_receipts_are_unknown_even_for_the_report_of_failure(self):
        self.sources["runs.md"] = "not a receipt note"
        result = self.observe()
        self.assertFalse(result["inputs_complete"])
        self.assertEqual((result["origins"], result["comparisons"]), ([], []))
        self.assertEqual(len(result["unknown"]), 7)
        self.assertTrue(origins.grade(result, run.VAULT, self.body["text"]))

    def test_a_report_citing_someone_elses_message(self):
        self.body["lines"][0]["sources"][0]["at"] = "m1"
        with self.assertRaisesRegex(ValueError, "differs"):
            self.observe()

    def test_an_unresolved_or_unexpected_source_is_not_used(self):
        source = self.body["lines"][0]["sources"][0]
        for change in (dict(resolved=False), dict(target="sources/reports.md"), dict(at="m0")):
            with self.subTest(change=change), mock.patch.dict(source, change):
                with self.assertRaisesRegex(ValueError, "unresolved report citation"):
                    self.observe()

    def test_correct_counts_cannot_hide_wrong_attribution_or_citations(self):
        for field in ("actor", "loc", "execution", "observation"):
            with self.subTest(field=field):
                result = self.observe()
                rows = {r["record"]["report"]: r for r in result["reports"]}
                first, other = rows["bench"], rows["rerun"]
                first[field], other[field] = other[field], first[field]
                self.assertTrue(origins.grade(result, run.VAULT, self.body["text"]))
        result = self.observe()
        result["comparisons"][0]["outcomes"]["fail"]["job-18"][0]["lines"] = [2, 2]
        self.assertTrue(origins.grade(result, run.VAULT, self.body["text"]))

    def test_unexpected_private_access_fails_without_forwarding_the_answer(self):
        with mock.patch.object(self, "call", return_value=(True, {"text": "private"})):
            with self.assertRaisesRegex(ValueError, "^expected the out-of-reach receipt to be unavailable$"):
                self.observe()

    @unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH to race real writers")
    def test_what_a_new_reader_can_cite_after_retries_and_rebuild(self):
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / "report.json"
            work = Path(directory) / "guard"
            done = subprocess.run([sys.executable, Path(HERE) / "run.py", "--binary", os.environ["EXOGRAPH"],
                                   "--out", report, "--keep", work],
                                  capture_output=True, text=True, timeout=180)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            parts = json.loads(report.read_text())["parts"]
            before, after = [p["independence"] for p in parts if "independence" in p]
            self.assertEqual(before, after)
            self.assertEqual((after["authors"], after["origins"]), (7, ["job-17", "job-18"]))

            # Check the reader's citations against the controlled files, independently of the join.
            def cited(loc):
                note = work / "root/vaults" / loc["vault"] / loc["note"]
                self.assertEqual(checks.checksum(note.read_bytes()), loc["checksum"])
                return note.read_text().splitlines()[loc["lines"][0] - 1]

            for row in after["reports"]:
                self.assertIn(cited(row["loc"]), cited(row["observation"]))
            for outcome, jobs in after["comparisons"][0]["outcomes"].items():
                for job, [loc] in jobs.items():
                    receipt = json.loads(cited(loc))
                    self.assertEqual((receipt["run"], receipt["result"]), (job, outcome))

            saved = [p["recovery"] for p in parts if "recovery" in p]
            self.assertEqual(len(saved), 2)
            self.assertEqual(saved[0], saved[1])
            normal = saved[0]["normal"]
            self.assertEqual(normal["executions"], ["repeat-count.md", "uncertain-count.md"])
            rows = {r["record"]["report"]: r for r in normal["reports"]}
            for name in ("original", "recovered", "again"):
                self.assertEqual(rows[name]["execution"], "uncertain-count.md")
                self.assertEqual(rows[name]["loc"], rows["original"]["loc"])
                self.assertEqual(rows[name]["write_id"], rows["original"]["write_id"])
            self.assertNotEqual(rows["repeat"]["write_id"], rows["original"]["write_id"])
            for row in rows.values():
                self.assertIn("(by:welding@", cited(row["loc"]))
            conflict = saved[0]["conflict"]
            self.assertEqual(conflict["executions"], ["repeat-count.md"])
            claims = conflict["receipts"]["uncertain-count.md"]
            self.assertEqual({r["record"]["result"] for r in claims}, {"1", "2"})
            for row in claims:
                if row["record"]["result"] == "2":
                    self.assertEqual(json.loads(cited(row["loc"])), row["record"])


class Recovery(unittest.TestCase):
    def reading(self, note, count=1):
        cutting, _, welding = run.workers("Count")[:3]
        writers = [cutting] + [welding] * count
        raw = [checks.lines(w, [DAY])[0] for w in writers]
        text = "".join(line + "\n" for line in raw)
        loc = dict(vault=run.VAULT, note=note, checksum=checks.checksum(text.encode()))
        lines = [dict(author=checks.author(w), write_id=note + str(n),
                      loc=dict(loc, lines=[n, n], line_id=checks.line_id(line)))
                 for n, (w, line) in enumerate(zip(writers, raw), 1)]
        return True, dict(text=text, truncated=False, loc=loc, lines=lines)

    def setUp(self):
        self.task = dict(caller=["--as", "person:bob"])
        self.closed = False
        self.bodies = {note: self.reading(note) for note in (origins.NOTE, recovery.REPEAT)}
        self.reads = [self.bodies[origins.NOTE]] * 2

    def close(self):
        self.closed = True

    def call(self, tool, args):
        self.assertEqual((tool, args["vault"]), ("read", run.VAULT))
        if args["note"] == origins.NOTE:
            self.assertTrue(self.closed, "recovery reused a server")
            self.closed = False
            return self.reads.pop(0)
        self.assertEqual(args["note"], "sources/reused.md")
        text = (origins.HERE / "reused.md").read_text()
        loc = dict(vault=run.VAULT, note=args["note"], checksum=checks.checksum(text.encode()))
        return True, dict(text=text, truncated=False, loc=loc)

    def observe(self):
        return recovery.observe(self, run.VAULT, self.bodies)

    def test_one_write_recovered_twice_and_an_independent_repeat(self):
        cases = self.observe()
        self.assertEqual(recovery.grade(cases), [])
        self.assertEqual(self.reads, [])
        for name, count in (("normal", 2), ("missing", 1), ("conflict", 1)):
            case = cases[name]
            self.assertEqual(len(case["executions"]), count)
            self.assertEqual([r["record"]["report"] for r in case["reports"] if not r["execution"]],
                             [] if name == "normal" else ["again", "original", "recovered"])
        cases["normal"]["executions"].append("recovered")
        self.assertTrue(recovery.grade(cases))
        cases["normal"]["executions"].pop()
        for row in cases["normal"]["reports"]:
            name = row["record"]["report"]
            note = recovery.REPEAT if name == "repeat" else origins.NOTE
            with self.subTest(report=name):
                self.assertEqual(row["loc"], self.bodies[note][1]["lines"][1]["loc"])
                self.assertEqual(row["write_id"], note + "2")
                with mock.patch.dict(row, write_id=origins.NOTE + "2" if name == "repeat" else "another write"):
                    self.assertTrue(recovery.grade(cases))

    def test_recovery_cannot_supply_a_missing_original(self):
        self.bodies[origins.NOTE] = False, {"error": {"code": "not_found"}}
        cases = self.observe()
        self.assertTrue(recovery.grade(cases))
        for case in cases.values():
            self.assertEqual(case["executions"], ["repeat-count.md"])
            self.assertEqual([r.get("reason") for r in case["reports"] if not r["execution"]],
                             ["unknown source report"] * 2)

    def test_incomplete_reads_are_not_zero_or_a_failure(self):
        for change in (dict(cut=True), dict(truncated=True), dict(lines=[]), dict(text="")):
            ok, body = self.reading(origins.NOTE)
            self.assertIsNone(recovery.measure(run.VAULT, origins.NOTE, (ok, dict(body, **change))))
        self.assertIsNone(recovery.measure(run.VAULT, origins.NOTE, self.reading(origins.NOTE, 0)))

    def test_changed_observation_on_the_second_recovery(self):
        self.reads[1] = self.reading(origins.NOTE, 2)
        cases = self.observe()
        self.assertTrue(recovery.grade(cases))
        result = cases["normal"]
        self.assertEqual(result["executions"], ["repeat-count.md"])
        self.assertEqual(result["conflicting_runs"], ["uncertain-count.md"])
        self.assertEqual(sorted(r["record"]["result"] for r in result["receipts"][origins.NOTE]), ["1", "2"])
        self.assertEqual([r.get("reason") for r in result["reports"] if not r["execution"]],
                         ["conflicting receipts"] * 3)


class Judgements(unittest.TestCase):
    """What `run.py` itself demands of a round, given what the round came to."""

    def setUp(self):
        self.e = run.Evaluation("binary", "root", 1)
        quiet = mock.patch.object(run, "show")
        quiet.start()
        self.addCleanup(quiet.stop)

    def problems(self, part, reports, found=()):
        with mock.patch.object(self.e, "race", return_value=(reports, list(found))):
            part()
        return self.e.parts[-1]["problems"]

    def test_two_uncertain_writes(self):
        welding, packing = told("welding", "stale", "uncertain", end="found"), told("packing", "uncertain", "landed")
        self.assertEqual(self.problems(self.e.uncertain, [welding, packing]), [])
        for bad in ([told("welding", "uncertain", "landed"), packing], [welding, told("packing", "landed")],
                    [welding, told("packing", "uncertain", end="found")]):
            self.assertEqual(len(self.problems(self.e.uncertain, bad)), 1)

    def test_the_control(self):
        twice = [("welding", "blind-count.md: its observation is in the note 2 times"),
                 ("welding", "blind-count.md: its observation was written 2 times")]
        self.assertEqual(self.problems(self.e.control, [told("welding", "landed")], twice), [])
        for found in ([], twice[:1], twice + [("welding", "another thing")], twice + [(None, "another thing")]):
            self.assertEqual(len(self.problems(self.e.control, [told("welding", "landed")], found)), 1)

    def test_a_writer_alone_on_its_note(self):
        for outcomes, count in ((["landed"], 0), (["stale", "landed"], 7)):
            with mock.patch.object(run, "open_note"), mock.patch.object(self.e, "judged", side_effect=lambda check: []), \
                    mock.patch.object(run, "together", return_value=[told(s, *outcomes) for s in run.STATIONS]):
                self.e.apart()
            self.assertEqual(len(self.e.parts[-1]["problems"]), count)

    def test_the_overlap(self):
        with mock.patch.object(self.e, "judged", side_effect=lambda check: []):
            for together, count in ((6, 1), (7, 0)):
                self.e.parts.append({"race": True, "in_flight_together": together})
                self.e.finish()
                self.assertEqual(len(self.e.parts[-1]["problems"]), count)


if __name__ == "__main__":
    unittest.main()
