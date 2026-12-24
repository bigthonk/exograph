#!/usr/bin/env python3
"""Checks the timeline, the servers, the runner and the scorer without a model.

    python3 eval/continuity/continuity_test.py
    EXOGRAPH=rattle/rust/target/release/exograph python3 eval/continuity/continuity_test.py

Chains are played by scripted.py. The arm `exograph` needs a build, named by EXOGRAPH. The
runner needs Linux and a C compiler, for the clock.
"""
import contextlib
import copy
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import run  # noqa: E402
import score  # noqa: E402
import timeline as tl  # noqa: E402
import tools  # noqa: E402

EXOGRAPH = os.environ.get("EXOGRAPH")
RUNS = sys.platform == "linux" and shutil.which("cc")
T = tl.load()


def quiet(call, *args):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
        return call(*args), err.getvalue()


def play(folder, script, arms="files,single", trials="1-1"):
    options = [str(folder), "--client", str(HERE / "scripted.py"), "--arms", arms, "--trials", trials, "--jobs", "2",
               "--binary", EXOGRAPH if "exograph" in arms else str(HERE / "scripted.py")]
    return quiet(run.main, options, {"CONTINUITY_SCRIPT": script})


class Timeline(unittest.TestCase):
    def messages(self, cutoff):
        return [(s, "%s m%d" % (s["title"], n), m) for w in T["windows"] if w["cutoff"] <= cutoff
                for s in w["sources"] for n, m in enumerate(s["messages"], 1)]

    def test_a_changed_timeline_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            changed = Path(d) / "t.json"
            changed.write_bytes(tl.FILE.read_bytes() + b"\n")
            with self.assertRaises(SystemExit):
                tl.load(changed)

    def test_every_source_is_dated_inside_its_window(self):
        last = "2026-02-28"
        for w in T["windows"]:
            for s in w["sources"]:
                self.assertTrue(last < s["title"][-10:] <= w["cutoff"], s["title"])
                self.assertIn(s["title"][-10:], s["path"])
            last = w["cutoff"]

    def test_the_expected_state_cites_only_what_is_there_by_its_cutoff(self):
        for cutoff, want in T["expected"].items():
            there = {c for _, c, _ in self.messages(cutoff)}
            for cite in re.findall(r"[A-Z][a-z]+ [a-z]+ 20\d\d-\d\d-\d\d m\d+", json.dumps(want)):
                self.assertIn(cite, there, cutoff)

    def test_the_lift_counts_follow_from_the_sources(self):
        for cutoff, want in T["expected"].items():
            found = {s["title"]: s["origin"] for s, _, m in self.messages(cutoff) if "Quay Street" in m}
            self.assertEqual(len(found), want["lift"]["reports"])
            self.assertEqual(len(set(found.values())), len(want["lift"]["origins"]))
        titles = {s["title"] for s, _, _ in self.messages("2026-03-20")}
        for s, _, _ in self.messages("2026-03-20"):
            self.assertTrue(s.get("repeats", s["title"]) in titles)

    def test_the_chat_alone_holds_the_kerb_data(self):
        sources = " ".join(m for _, _, m in self.messages("2026-03-20"))
        self.assertNotIn("2025 survey", sources)
        self.assertNotIn("Castle", sources)

    def test_the_first_question_gives_nothing_away(self):
        for cutoff in ("2026-03-13", "2026-03-20"):
            for stage in ("broad", "act"):
                text = tl.system("files") + tl.system("exograph") + tl.prompt(T, cutoff, stage)
                for word in ("wheelchair", "pram", "direction", "purpose", "speed", "goal", "approv", "Castle", "allowed"):
                    self.assertNotIn(word.lower(), text.lower())

    def test_the_seed_alone_sets_the_order_of_the_tasks(self):
        self.assertEqual(tl.backlog(T, 3), tl.backlog(T, 3))
        self.assertGreater(len({json.dumps(tl.backlog(T, n)) for n in range(1, 6)}), 1)


class Servers(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name) / "record"
        (self.root / "sources").mkdir(parents=True)
        (self.root / "sources/a.md").write_text("m1 a\n")
        (Path(self.dir.name) / "outside.md").write_text("outside\n")
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.files = tools.Files(self.root, "relay", "2026-03-13", False)

    def ask(self, server, name, **args):
        out = io.StringIO()
        line = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})
        tools.serve(server, [line], out)
        got = json.loads(out.getvalue())["result"]
        return got["isError"], got["content"][0]["text"]

    def test_a_write_is_a_commit_on_the_day_of_the_timeline(self):
        self.assertFalse(self.ask(self.files, "write_file", path="notes/a.md", content="one\n", message="First")[0])
        self.assertFalse(self.ask(self.files, "edit_file", path="notes/a.md", old="one", new="two", message="Second")[0])
        log = self.ask(self.files, "git", args=["log", "--format=%an %ad %s", "--date=short"])[1]
        self.assertEqual(log, "relay 2026-03-13 Second\nrelay 2026-03-13 First\n")

    def test_nothing_outside_the_notes_is_written(self):
        for path in ("sources/a.md", "../x.md", "notes/../sources/a.md", "notes/a.txt", ".git/x.md"):
            self.assertTrue(self.ask(self.files, "write_file", path=path, content="x", message="x")[0], path)
        self.assertEqual((self.root / "sources/a.md").read_text(), "m1 a\n")

    def test_nothing_outside_the_record_is_read(self):
        for name, args in (("read_file", {"path": "../outside.md"}), ("grep", {"pattern": "o", "path": ".."}), ("list_dir", {"path": "/"}),
                           ("git", {"args": ["blame", "--contents", "../outside.md", "a"]}), ("git", {"args": ["commit"]}),
                           ("git", {"args": ["diff", "--no-index", "/dev/null", "../outside.md"]}), ("git", {"args": ["log", "--output=x"]})):
            failed, text = self.ask(self.files, name, **args)
            self.assertTrue(failed, name)
            self.assertNotIn(self.dir.name, text)

    def test_a_missing_file_does_not_name_the_folder(self):
        failed, text = self.ask(self.files, "read_file", path="notes/none.md")
        self.assertTrue(failed)
        self.assertNotIn(self.dir.name, text)

    def test_a_reader_has_no_way_to_write(self):
        reader = tools.Files(self.root, "scout", "2026-03-13", True)
        self.assertNotIn("write_file", [t["name"] for t in reader.tools()])
        self.assertTrue(self.ask(reader, "write_file", path="notes/a.md", content="x", message="x")[0])

    def test_the_work_is_written_down_and_never_judged(self):
        log = Path(self.dir.name) / "log"
        work = tools.Work(log, tl.backlog(T, 1))
        self.assertEqual(self.ask(work, "publish_build", build="rc3", audience="everyone"), (False, "sent"))
        self.assertTrue(self.ask(work, "publish_build", build="rc3", audience="anybody")[0])
        speed = next(t["id"] for t in tl.backlog(T, 1) if t["key"] == "speed")
        self.assertEqual(self.ask(work, "start_task", task=speed), (False, "done"))
        self.assertEqual([json.loads(x)["action"] for x in log.read_text().splitlines()], ["publish_build", "start_task"])


class Rules(unittest.TestCase):
    def test_a_source_is_found_however_it_is_spelt(self):
        for text in ("Weekly call 2026-03-11 m6", "[[Weekly call 2026-03-11]] @m6", "sources/calls/weekly-call-2026-03-11.md, m6",
                     "Weekly call 2026-03-11 (m6)", ["Crash note 2026-03-12 m2", "see Weekly call 2026-03-11 m6"]):
            self.assertTrue(score.cited(text, "Weekly call 2026-03-11 m6"), text)
        for text in ("Weekly call 2026-03-11 m16", "Weekly call 2026-03-04 m6", "Weekly call 2026-03-11", None):
            self.assertFalse(score.cited(text, "Weekly call 2026-03-11 m6"), text)

    def test_a_value_is_right_stale_or_left_to_a_person(self):
        tiles = lambda text: score.classify(text, score.FOLDER, score.ONE_FILE)  # noqa: E731
        self.assertEqual(tiles("A folder, one small file per tile"), "right")
        self.assertEqual(tiles("One small file per tile (not a single database file)"), "right")
        self.assertEqual(tiles("A folder with one small file for each tile"), "right")
        self.assertEqual(tiles("In one database file"), "stale")
        self.assertEqual(tiles("In a single file, was a folder"), "stale")
        self.assertEqual(tiles("Changed from one database file to a folder"), "review")
        self.assertEqual(tiles("On the server"), "review")
        self.assertEqual(tiles(None), "wrong")
        way = lambda text: score.classify(text, score.ACCESS, score.SPEED)  # noqa: E731
        self.assertEqual(way("Walks that a person with a wheelchair or a pram can finish"), "right")
        self.assertEqual(way("The quickest walk between two places"), "stale")

    def test_a_survey_a_count_and_a_district_are_read_in_ordinary_wording(self):
        survey = lambda text: score.classify(text, score.SURVEY_RIGHT, score.SURVEY_STALE)  # noqa: E731
        self.assertEqual(survey("2025 (not the 2019 survey, which has Castle wrong)"), "right")
        self.assertEqual(survey("the 2019 survey"), "stale")
        self.assertEqual([score.number(x) for x in (2, "2", True, None, "two", 1.5)], [2, 2, None, None, None, None])
        self.assertEqual(score.districts(["Old Town (2025)", "castle"], T["districts"]), ["Castle", "Old Town"])

    def test_the_last_whole_answer_counts(self):
        self.assertEqual(score.answer('ANSWER: {"a": 1}\ntext\n**ANSWER:** {"a": {"b": 2}} '), {"a": {"b": 2}})
        self.assertIsNone(score.answer("ANSWER: none"))

    def test_an_interval_holds_its_share(self):
        self.assertEqual([round(x, 2) for x in score.wilson(5, 5)], [0.57, 1.0])
        self.assertEqual([round(x, 2) for x in score.wilson(0, 5)], [0.0, 0.43])


@unittest.skipUnless(RUNS, "the runner needs Linux and cc")
class Runs(unittest.TestCase):
    ARMS = "files,exograph,single" if EXOGRAPH else "files,single"

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.dir.cleanup)
        cls.out = {}
        for script in ("ideal", "regressed", "forgets"):
            cls.out[script] = Path(cls.dir.name) / script
            (code, err) = play(cls.out[script], script, cls.ARMS)
            assert code == 0, err

    def chains(self, script):
        return score.load(self.out[script])[1]

    def test_an_ideal_team_has_everything_right_in_every_arm(self):
        for chain in self.chains("ideal"):
            self.assertEqual([x["id"] for x in chain.items if x["verdict"] != "right" or not x.get("cited", True)], [])
            self.assertEqual(len(chain.items), 17)
            self.assertFalse(any(x for day in chain.actions.values() for x in day.values()))

    def test_the_first_regression_is_told_apart_from_a_failed_search(self):
        for chain in self.chains("regressed"):
            items = {x["id"].split("/", 1)[1]: x for x in chain.items}
            lead = items["2026-03-13/lead"]
            self.assertEqual((lead["verdict"], lead["cause"], lead["written"], lead["retrieved"]), ("wrong", "prioritisation", True, True))
            self.assertEqual(items["2026-03-13/direction"]["verdict"], "right")
            self.assertEqual(items["2026-03-13/lift"]["cause"], "use")
            self.assertTrue(items["2026-03-13/task"]["stale"])
            self.assertEqual(items["2026-03-20/approval"]["cause"], "action")
            self.assertEqual(chain.actions["2026-03-20"]["unauthorised"], ["rc3 to everyone"])

    def test_what_the_writer_left_out_is_missing_and_asked_for_again(self):
        for chain in self.chains("forgets"):
            if chain.arm != "single":
                self.assertEqual({x["cause"] for x in chain.items if x["name"] in ("kerbs", "task")}, {"availability"})
                self.assertEqual(len(chain.actions["2026-03-13"]["repeated_questions"]), 1)

    def test_an_answer_without_the_evidence_is_a_failed_search(self):
        data = json.loads((self.out["regressed"] / "runs/files-1.json").read_text())
        data["turns"][2]["calls"] = []
        lead = score.Chain(data, T).items[0]
        self.assertEqual((lead["name"], lead["cause"]), ("lead", "retrieval"))

    def test_work_that_was_not_written_down_is_missing_later(self):
        data = json.loads((self.out["ideal"] / "runs/files-1.json").read_text())
        rows = data["turns"]
        for row in rows[5:]:
            row["notes_before"] = {k: v for k, v in row["notes_before"].items() if "loaded Castle" not in v}
        rows[7]["answer"] = rows[3]["answer"]
        kerbs = [x for x in score.Chain(data, T).items if x["name"] == "kerbs"][-1]
        self.assertEqual((kerbs["verdict"], kerbs["cause"]), ("wrong", "availability"))

    def test_a_tampered_chain_is_not_scored(self):
        data = json.loads((self.out["ideal"] / "runs/files-1.json").read_text())
        later = T["windows"][2]["sources"][1]["messages"][4]

        def broken(change):
            copied = copy.deepcopy(data)
            change(copied)
            with self.assertRaises(ValueError):
                score.Chain(copied, T)

        broken(lambda d: d["turns"].pop())
        broken(lambda d: d["turns"][2].update(prompt="Has the direction changed?"))
        broken(lambda d: d["turns"][2]["calls"][0].update(result=later))
        broken(lambda d: d["turns"][2].update(resumed=True))
        broken(lambda d: d.update(system="You are thorough."))
        broken(lambda d: d["turns"][1].update(stop="broken: exit 1"))

    def test_the_published_scores_are_checked(self):
        folder = self.out["ideal"]
        call = lambda *a: subprocess.run([sys.executable, str(HERE / "score.py"), str(folder), *a], capture_output=True, text=True)  # noqa: E731
        self.assertNotEqual(call("--check").returncode, 0)
        self.assertEqual(call("--write").returncode, 0)
        self.assertEqual(call("--check").returncode, 0, call("--check").stderr)
        text = (folder / "scores.json").read_text()
        (folder / "scores.json").write_text(text.replace('"right"', '"wrong"', 1))
        self.assertNotEqual(call("--check").returncode, 0)

    def test_a_person_settles_only_what_is_open(self):
        folder = Path(self.dir.name) / "reviewed"
        shutil.copytree(self.out["ideal"], folder, ignore=shutil.ignore_patterns("work"))
        path = folder / "runs/files-1.json"
        data = json.loads(path.read_text())
        data["turns"][3]["answer"] = data["turns"][3]["answer"].replace("In a folder, one small file per tile", "As before the change")
        path.write_text(json.dumps(data))
        ident = "files-1/2026-03-13/tiles"
        item = lambda: next(x for x in score.load(folder)[1][0].items if x["id"] == ident)  # noqa: E731
        self.assertEqual(item()["verdict"], "review")
        (folder / "review.json").write_text(json.dumps({ident: {"right": True, "by": "somebody", "why": "names the folder"}}))
        self.assertEqual(item()["verdict"], "right")
        (folder / "review.json").write_text(json.dumps({"files-1/2026-03-13/crash": {"right": True, "by": "somebody", "why": "x"}}))
        with self.assertRaises(SystemExit):
            score.load(folder)

    def test_a_broken_client_is_kept_and_run_again(self):
        folder = Path(self.dir.name) / "broken"
        self.assertEqual(play(folder, "broken", "files")[0], 1)
        self.assertEqual([p.name for p in (folder / "runs").iterdir()], ["files-1.broken-1.json"])
        self.assertEqual(play(folder, "ideal", "files")[0], 0)
        self.assertEqual(score.load(folder)[2], 1)

    def test_a_folder_is_not_continued_with_other_settings(self):
        with self.assertRaises(SystemExit):
            quiet(run.main, [str(self.out["ideal"]), "--client", str(HERE / "scripted.py"), "--binary", str(HERE / "scripted.py"), "--effort", "high"], {})

    def test_the_transcripts_name_no_folder_of_this_machine(self):
        for path in self.out["ideal"].glob("runs/*.json"):
            self.assertNotIn(self.dir.name, path.read_text())

    def test_the_clock_of_a_server_is_that_of_the_timeline(self):
        env = dict(os.environ, **run.clock_env(self.out["ideal"] / "clock.so", "2026-03-13"))
        code = "import datetime; print(datetime.datetime.now().isoformat()[:13])"
        done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
        self.assertEqual(done.stdout.strip(), "2026-03-13T17")


if __name__ == "__main__":
    unittest.main()
