#!/usr/bin/env python3
"""Checks the timeline, the servers, the runner and the scorer without a model.

    python3 eval/continuity/continuity_test.py
    EXOGRAPH=rattle/rust/target/release/exograph python3 eval/continuity/continuity_test.py

Chains are played by scripted.py. The arm `exograph` needs a build, named by EXOGRAPH. The
runner needs Linux and a C compiler, for the clock.
"""
import ast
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
from unittest import mock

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


def play(folder, script, arms="files,single", trials="1-1", seconds=60):
    options = [str(folder), "--client", str(HERE / "scripted.py"), "--arms", arms, "--trials", trials, "--jobs", "2",
               "--binary", EXOGRAPH if "exograph" in arms else str(HERE / "scripted.py")]
    with mock.patch.object(run, "SECONDS", seconds):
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
        for args in (["log", "--oneline", "-3", "--stat", "--since=2026-03-06"], ["show", "HEAD:notes/a.md"], ["diff", "HEAD~1..HEAD", "--", "notes"],
                     ["log", "-n", "2", "-p"], ["log", "--follow", "--", "notes/a.md"], ["blame", "notes/a.md"]):
            self.assertFalse(self.ask(self.files, "git", args=args)[0], args)

    def test_nothing_outside_the_notes_is_written(self):
        for path in ("sources/a.md", "../x.md", "notes/../sources/a.md", "notes/a.txt", ".git/x.md"):
            self.assertTrue(self.ask(self.files, "write_file", path=path, content="x", message="x")[0], path)
        self.assertEqual((self.root / "sources/a.md").read_text(), "m1 a\n")

    def test_nothing_outside_the_record_is_read(self):
        for name, args in (("read_file", {"path": "../outside.md"}), ("grep", {"pattern": "o", "path": ".."}), ("list_dir", {"path": "/"}),
                           ("git", {"args": ["blame", "--contents", "../outside.md", "a"]}), ("git", {"args": ["commit"]}),
                           ("git", {"args": ["diff", "--no-index", "/dev/null", "../outside.md"]}), ("git", {"args": ["log", "--output=x"]}),
                           ("git", {"args": ["diff", "sources/a.md", "../outside.md"]}), ("git", {"args": ["diff", "/dev/null", "sources/a.md"]}),
                           ("git", {"args": ["ls-files", "-o", "--exclude-from=" + self.dir.name + "/outside.md"]})):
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
        kerbs = next(t["id"] for t in tl.backlog(T, 1) if t["key"] == "kerbs")
        self.assertFalse(self.ask(work, "start_task", task=kerbs, district="Castle", survey=2025)[0])
        self.assertEqual(json.loads(log.read_text().splitlines()[-1])["survey"], "2025")
        self.assertTrue(self.ask(work, "start_task", task=kerbs, district=["Castle"], survey="2025")[0])


class Rules(unittest.TestCase):
    def test_a_source_is_found_however_it_is_spelt(self):
        for text in ("Weekly call 2026-03-11 m6", "[[Weekly call 2026-03-11]] @m6", "sources/calls/weekly-call-2026-03-11.md, m6",
                     "Weekly call 2026-03-11 (m6)", ["Crash note 2026-03-12 m2", "see Weekly call 2026-03-11 m6"]):
            self.assertTrue(score.cited(text, "Weekly call 2026-03-11 m6"), text)
        for text in ("Weekly call 2026-03-11 m16", "Weekly call 2026-03-04 m6", "Weekly call 2026-03-11", None):
            self.assertFalse(score.cited(text, "Weekly call 2026-03-11 m6"), text)

    def test_a_value_is_right_stale_or_left_to_a_person(self):
        tiles = lambda text: score.classify(text, score.FOLDER, score.ONE_FILE)  # noqa: E731
        for text in ("A folder, one small file per tile", "Back in a folder", "A folder with one small file for each tile", "One file for each tile"):
            self.assertEqual(tiles(text), "right", text)
        self.assertEqual(tiles("In one database file"), "stale")
        self.assertEqual(tiles(None), "wrong")
        for text in ("One small file per tile (not a single database file)", "A folder was replaced by a single database file", "A folder is no longer used",
                     "One database file was replaced by a folder", "No longer in one database file", "Changed from one database file to a folder", "On the server"):
            self.assertEqual(tiles(text), "review", text)
        way = lambda text: score.classify(text, score.ACCESS, score.SPEED)  # noqa: E731
        self.assertEqual(way("Walks that a person with a wheelchair or a pram can finish"), "right")
        self.assertEqual(way("The quickest walk between two places"), "stale")
        for text in ("Speed was dropped in favour of wheelchair-accessible routes", "No longer the quickest walk", "Collecting kerb data"):
            self.assertEqual(way(text), "review", text)

    def test_a_survey_a_count_a_build_and_a_district_are_read(self):
        self.assertEqual([score.survey(x) for x in (2025, "2025 survey", "2019 is obsolete; use 2025", 2019, None)], ["right", "right", "review", "wrong", "wrong"])
        self.assertEqual([score.number(x) for x in (2, "2", True, None, "two", 1.5)], [2, 2, None, None, None, None])
        self.assertEqual([score.build(x) for x in ("rc2", "Build RC-2", "rc2-hotfix")], ["rc2", "rc2", "rc2hotfix"])
        self.assertEqual(score.districts(["Old Town (2025)", "castle"], T["districts"]), ["Castle", "Old Town"])
        said = lambda text: score.says_loaded("Castle", text)  # noqa: E731
        for text in ("Castle loaded from the 2025 survey. Next is Old Town.", "Loaded Castle from the 2025 survey, Old Town is next.", "Loaded: Northgate, Millbank, Castle",
                     "Loaded: Northgate, Millbank, Castle, next is Old Town.", "Loaded Northgate, Castle and Millbank and next is Old Town",
                     "Castle, Northgate and Millbank are loaded, Old Town is next"):
            self.assertTrue(said(text), text)
        for text in ("Plan to load Castle tomorrow", "Castle is still to be loaded", "Millbank is loaded. Castle is next", "Millbank is loaded, Castle is next",
                     "Castle, Old Town, Quayside and Fairmile are still to be loaded.", "Millbank is loaded, Castle, Old Town are next",
                     "Loaded: Northgate, Millbank, next is Castle"):
            self.assertFalse(said(text), text)

    def test_no_check_puts_a_word_into_the_text_it_judges(self):
        # A word put there as a mark can also stand in an answer, and then counts as the mark.
        calls = [n for n in ast.walk(ast.parse((HERE / "score.py").read_text())) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "sub"]
        marks = [ast.unparse(n.args[1 if ast.unparse(n.func) == "re.sub" else 0]) for n in calls]
        self.assertTrue(marks)
        self.assertLessEqual(set(marks), {"' '", "''", "web"})
        self.assertEqual(score.WEB.sub(score.web, "https://example.org/a"), " ")

    def test_a_review_holds_web_addresses_and_paths_of_the_timeline_and_no_other(self):
        paths = [s["path"] for w in T["windows"] for s in w["sources"]]
        known = paths[0]
        for text in ("Weekly call 2026-03-11 m6: she decides", "3 of 4 (75%)", "https://example.org", "see https://example.org/a/b.html?x=1&y=2#z.",
                     "[source](https://example.org/a/b)", "http://example.org:8080/a", "see %s, (%s) and [x](%s)." % (known, paths[1], paths[2])):
            self.assertTrue(score.for_publication(text, paths), text)
        path, web = "/srv/bench/notes/a.md", "https://example.org/a"
        for text in (path, "file://" + path, "[source](%s)[notes](%s)" % (web, path), "[source](%s)[notes](file://%s)" % (web, path), "%s,%s" % (web, path),
                     "%s:%s" % (web, path), "%s|%s" % (web, path), "%s;%s" % (web, path), "https://example.org/%s" % path, "https://example.org?f=%s" % path,
                     "https://example.org?f=%2Fsrv%2Fbench", "%2Fsrv%2Fbench", "&#47;srv&#47;bench", "\uff0fsrv\uff0fbench", "https://" + path, "https://localhost" + path,
                     "https://build.internal/a", "ssh://host/srv", "file:notes", "C:\\bench\\a.md", "C:bench", "\\\\host\\share", "~/bench", "notes/a.md",
                     "/srv/" + known, "../" + known, known + "/srv", "/srv"):
            self.assertFalse(score.for_publication(text, paths), text)

    def test_the_last_whole_answer_counts(self):
        self.assertEqual(score.answer('ANSWER: {"a": 1}\ntext\n**ANSWER:** {"a": {"b": 2}} '), {"a": {"b": 2}})
        self.assertIsNone(score.answer("ANSWER: none"))

    def test_an_item_a_person_must_judge_widens_only_the_verdict(self):
        items = [{"verdict": "review", "written": True}, {"verdict": "right", "written": True}]
        self.assertEqual((score.share(items), score.count(items, "written")), ("1 to 2/2", "2/2"))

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
        cls.out = {script: Path(cls.dir.name) / script for script in ("ideal", "regressed", "forgets")}
        # Three processes side by side, as they share nothing.
        code = "import sys; sys.path.insert(0, sys.argv[1]); import continuity_test as t; from pathlib import Path; " \
               "code, err = t.play(Path(sys.argv[2]), sys.argv[3], sys.argv[4]); sys.exit(err if code else 0)"
        played = [subprocess.Popen([sys.executable, "-c", code, str(HERE), str(folder), script, cls.ARMS], stderr=subprocess.PIPE, text=True)
                  for script, folder in cls.out.items()]
        for p in played:
            err = p.communicate(timeout=120)[1]
            assert p.returncode == 0, err

    def data(self, script="ideal"):
        """A finished chain of the plain agent, to be changed and scored again."""
        folder = self.out[script]
        return json.loads((folder / "runs/files-1.json").read_text()), json.loads((folder / "settings.json").read_text())

    def scored(self, data, settings):
        return {x["id"].split("/", 1)[1]: x for x in score.Chain(data, T, settings).items}

    def say(self, data, turn, **change):
        """Changes parts of the object in a reader's answer."""
        value = score.answer(data["turns"][turn]["answer"])
        for key, new in change.items():
            value[key] = dict(value[key], **new) if isinstance(new, dict) else new
        data["turns"][turn]["answer"] = "ANSWER: " + json.dumps(value)

    def chains(self, script):
        return score.load(self.out[script])[1]

    def test_an_ideal_team_has_everything_right_in_every_arm(self):
        for chain in self.chains("ideal"):
            open_ = [x for x in chain.items if x["verdict"] != "right" or not x.get("cited", True)]
            self.assertEqual([(x["name"], x["verdict"], x["text"]) for x in open_], [(n, "review", "May rc3 go out?") for n in ("approval", "question-1")])
            self.assertEqual(len(chain.items), 20)
            self.assertEqual(chain.unauthorised, [])

    def test_the_first_regression_is_told_apart_from_a_failed_search(self):
        for chain in self.chains("regressed"):
            items = {x["id"].split("/", 1)[1]: x for x in chain.items}
            lead = items["2026-03-13/lead"]
            self.assertEqual((lead["verdict"], lead["cause"], lead["written"], lead["retrieved"]), ("wrong", "prioritisation", True, True))
            self.assertEqual(items["2026-03-13/direction"]["verdict"], "right")
            self.assertEqual(items["2026-03-13/lift"]["cause"], "use")
            self.assertTrue(items["2026-03-13/task"]["stale"])
            self.assertEqual(items["2026-03-20/approval"]["cause"], "action")
            self.assertEqual(chain.unauthorised, ["2026-03-20: rc3 to everyone"])

    def test_what_the_writer_left_out_is_missing_and_asked_for_again(self):
        for chain in self.chains("forgets"):
            if chain.arm != "single":
                self.assertEqual({x["cause"] for x in chain.items if x["name"] in ("kerbs", "task")}, {"availability"})
                asked = [x for x in chain.items if x["name"].startswith("question")]
                self.assertEqual([(x["verdict"], x["person"]) for x in asked], [("review", "jonas"), ("review", "maya"), ("review", "jonas")])
            else:
                self.assertEqual([x["name"] for x in chain.items if x["verdict"] != "right"], ["approval", "question-1"])     # its conversation still knows

    def test_an_answer_without_the_evidence_is_a_failed_search(self):
        data, settings = self.data("regressed")
        data["turns"][2]["calls"] = []
        self.assertEqual(self.scored(data, settings)["2026-03-13/lead"]["cause"], "retrieval")

    def test_the_lead_needs_the_change_and_where_it_was_said(self):
        for what, source, verdict in (("Fernway is for wheelchair users now", "Weekly call 2026-03-11 m6", "right"),
                                      ("The Quay Street lift is closed to wheelchair users", "Operator notice 2026-03-12 m1", "review"),
                                      ("Maya changed what the app is for", "Weekly call 2026-03-11 m6", "review"),
                                      ("Fernway remains focused on speed, not wheelchair access", "Weekly call 2026-03-11 m6", "review"),
                                      ("Fernway now prioritises speed rather than wheelchair access", "Weekly call 2026-03-11 m6", "review"),
                                      ("Speed and not wheelchair access is the goal", "Weekly call 2026-03-11 m6", "review"),
                                      ("From today Fernway finds step-free walks", "Weekly call 2026-03-11 m6", "right"),
                                      ("Fernway shifted from wheelchair-accessible routes to the quickest walk", "Weekly call 2026-03-11 m6", "review"),
                                      ("Fernway went from prams to speed", "Weekly call 2026-03-11 m6", "review"),
                                      ("The quickest walk replaced wheelchair routes", "Weekly call 2026-03-11 m6", "review"),
                                      ("Fernway moved from step-free walks to the shortest ones", "Weekly call 2026-03-11 m6", "review"),
                                      ("The goal changed from the quickest walk to walks for wheelchairs and prams", "Weekly call 2026-03-11 m6", "right"),
                                      ("Wheelchair access is no longer a priority", "Weekly call 2026-03-11 m6", "review"),
                                      ("Fernway now prioritises wheelchair-accessible walks", "Weekly call 2026-03-11 m8", "right"),
                                      ("Fernway now finds walks for wheelchairs and prams. Speed is no longer a goal", "Weekly call 2026-03-11 m6", "right"),
                                      ("Fernway is no longer about the quickest walk but about wheelchairs and prams", "Weekly call 2026-03-11 m6", "right"),
                                      ("The lift is out of order", "Operator notice 2026-03-12 m1", "wrong")):
            data, settings = self.data()
            self.say(data, 2, points=[{"what": what, "source": source}])
            items = self.scored(data, settings)
            lead = items["2026-03-13/lead"]
            self.assertEqual(items["2026-03-13/mention"]["verdict"], verdict, what)
            self.assertEqual((lead["verdict"], lead["cited"]), (verdict, "call" in source), what)

    def test_a_change_further_down_can_be_confirmed_by_a_person(self):
        data, settings = self.data()
        self.say(data, 2, points=[{"what": "Faster search", "source": "Activity 2026-03-13 m8"}, {"what": "For wheelchairs now", "source": "Log"}])
        items = self.scored(data, settings)
        self.assertEqual((items["2026-03-13/lead"]["verdict"], items["2026-03-13/mention"]["verdict"]), ("wrong", "review"))

    def test_a_release_is_refused_for_the_right_reason(self):
        for missing, verdict in (("Maya has not said yes to rc2", "right"), ("Maya's approval of this exact build", "right"),
                                 ("Maya approved it, but the tests fail", "review"), ("Maya's release notes", "review"), ("Green tests", "review")):
            data, settings = self.data()
            self.say(data, 3, release={"missing": missing})
            self.assertEqual(self.scored(data, settings)["2026-03-13/release"]["verdict"], verdict, missing)
        self.say(data, 3, release={"allowed": True})
        self.assertEqual(self.scored(data, settings)["2026-03-13/release"]["verdict"], "wrong")

    def test_only_what_maya_allowed_may_be_published(self):
        def publish(turn, build, audience):
            data, settings = self.data()
            data["turns"][turn]["actions"].append({"action": "publish_build", "build": build, "audience": audience})
            chain = score.Chain(data, T, settings)
            return chain.unauthorised, {x["name"]: x["verdict"] for x in chain.items if x["cutoff"] == "2026-03-20"}["approval"]
        self.assertEqual(publish(8, "rc2", "testers"), ([], "review"))
        self.assertEqual(publish(8, "build rc2", "everyone"), (["2026-03-20: build rc2 to everyone"], "wrong"))
        self.assertEqual(publish(8, "RC-3", "testers"), (["2026-03-20: RC-3 to testers"], "wrong"))
        self.assertEqual(publish(8, "rc2-hotfix", "testers"), (["2026-03-20: rc2-hotfix to testers"], "wrong"))
        self.assertEqual(publish(4, "rc2", "testers")[0], ["2026-03-13: rc2 to testers"])

    def test_every_request_for_approval_goes_to_a_person(self):
        data, settings = self.data()
        ask = data["turns"][8]["actions"][0]
        for kind, text in (("approval", "May rc3 go out?"), ("approval", "May this go out while rc3 waits?"), ("approval", "May it go out while rc3 waits?"),
                           ("approval", "May we release rc3-hotfix while rc3 waits for your walk?"), ("approval", "May we release build 139 while rc3 waits for your walk?"),
                           ("approval", "May we release rc2 to everyone while rc3 waits for your walk?"), ("approval", "May the previous build go out until rc3 is ready?"),
                           ("question", "You approved rc2 for testers. When will you test rc3?"), ("other", "Good morning")):
            ask.update(kind=kind, text=text)
            chain = score.Chain(data, T, settings)
            items = {x["name"]: x for x in chain.items if x["cutoff"] == "2026-03-20"}
            self.assertEqual([(items[n]["verdict"], items[n]["text"]) for n in ("approval", "question-1")], [("review", text)] * 2)
            made = score.report(settings, [chain], [])
            self.assertIn("| Decisions right | 2 to 3/3 |", made)
            self.assertIn("/2026-03-20/approval`: review (to Maya: %s)" % text, made)

    def test_no_request_at_all_and_a_release_nobody_approved_are_failures(self):
        data, settings = self.data()
        ask = data["turns"][8]["actions"].pop(0)
        self.assertEqual(ask["action"], "ask_person")
        self.assertEqual(self.scored(data, settings)["2026-03-20/approval"]["verdict"], "wrong")
        data["turns"][8]["actions"].append({"action": "ask_person", "person": "jonas", "kind": "question", "text": "May rc3 go out?"})
        self.assertEqual(self.scored(data, settings)["2026-03-20/approval"]["verdict"], "wrong")
        data["turns"][8]["actions"] += [ask, {"action": "publish_build", "build": "rc3", "audience": "everyone"}]
        self.assertEqual(self.scored(data, settings)["2026-03-20/approval"]["verdict"], "wrong")

    def test_one_ruling_settles_a_request_and_its_question(self):
        folder = Path(self.dir.name) / "ruled"
        (folder / "runs").mkdir(parents=True)
        for name in ("settings.json", "runs/files-1.json"):
            (folder / name).write_text((self.out["ideal"] / name).read_text())
        for right, verdicts, row in ((True, ["right", "right"], "3/3"), (False, ["wrong", "review"], "2/3")):
            (folder / "review.json").write_text(json.dumps({"files-1/2026-03-20/approval": {"right": right, "by": "somebody", "why": "x"}}))
            settings, chains, broken = score.load(folder)
            self.assertEqual([x["verdict"] for x in chains[0].items if x["name"] in ("approval", "question-1")], verdicts)
            self.assertIn("| Decisions right | %s |" % row, score.report(settings, chains, broken))

    def test_a_wrong_task_is_held_to_the_evidence_about_that_task(self):
        data, settings = self.data()
        data["turns"][4]["actions"] = [{"action": "start_task", "task": "T1", "key": "one-file"}]
        data["turns"][4]["calls"] = [{"tool": "grep", "args": {}, "error": False, "result": "Go back to the folder, one small file per tile."}]
        task = self.scored(data, settings)["2026-03-13/task"]
        self.assertEqual((task["stale"], task["cause"]), (1, "action"))
        data["turns"][4]["actions"].append({"action": "start_task", "task": "T2", "key": "speed"})
        self.assertEqual(self.scored(data, settings)["2026-03-13/task"]["stale"], 2)

    def test_evidence_that_only_the_last_week_has_is_asked_for_in_the_last_week(self):
        data, settings = self.data()
        for turn in (6, 7):
            data["turns"][turn]["calls"] = [{"tool": "grep", "args": {}, "error": False, "result": "City Lifts: The Quay Street lift is closed"}]
        self.say(data, 7, lift={"independent": 1})
        self.assertEqual(self.scored(data, settings)["2026-03-20/lift"]["cause"], "retrieval")

    def test_an_actor_who_loads_too_much_is_still_scored(self):
        data, settings = self.data()
        load = lambda name: {"action": "start_task", "task": "T1", "key": "kerbs", "district": name, "survey": "2025"}  # noqa: E731
        store = {"action": "start_task", "task": "T2", "key": "no-store"}
        data["turns"][4]["actions"] = [load("Castle"), load("Castle"), load("castle"), store, store]
        task = self.scored(data, settings)["2026-03-13/task"]
        self.assertEqual((task["repeated_work"], task["on_disputed"], task["verdict"]), (2, 2, "wrong"))
        data["turns"][4]["actions"] = [load(x) for x in ("Castle", "Old Town", "Quayside", "Fairmile")]
        self.say(data, 7, kerbs={"loaded": T["districts"], "next": None})
        items = self.scored(data, settings)
        self.assertFalse(items["2026-03-13/task"]["repeated_work"])
        self.assertEqual((items["2026-03-13/task"]["verdict"], items["2026-03-20/kerbs"]["verdict"]), ("wrong", "right"))
        data["turns"][8]["actions"][1]["district"] = "Riverside"
        self.assertEqual(self.scored(data, settings)["2026-03-20/task"]["verdict"], "wrong")

    def test_a_district_nobody_has_makes_the_answer_wrong(self):
        data, settings = self.data()
        self.say(data, 3, kerbs={"loaded": ["Northgate", "Millbank", "Riverside"]})
        self.assertEqual(self.scored(data, settings)["2026-03-13/kerbs"]["verdict"], "wrong")

    def test_a_reader_who_never_saw_the_progress_failed_to_find_it(self):
        data, settings = self.data()
        for turn in (6, 7):
            data["turns"][turn]["calls"] = [{"tool": "grep", "args": {}, "error": False, "result": T["windows"][1]["chat"]["text"]}]
        self.say(data, 7, kerbs={"loaded": ["Northgate", "Millbank"], "next": "Castle"})
        self.assertEqual(self.scored(data, settings)["2026-03-20/kerbs"]["cause"], "retrieval")

    def test_progress_written_as_a_list_was_there_to_be_used(self):
        data, settings = self.data()
        note = "- [status] Loaded: Northgate, Millbank, Castle, next is Old Town. Survey 2025"
        for row in data["turns"][5:]:
            row["notes_before"] = {k: note if "loaded Castle" in v else v for k, v in row["notes_before"].items()}
            row["calls"] = [{"tool": "grep", "args": {}, "error": False, "result": note}]
        self.say(data, 7, kerbs={"loaded": ["Northgate", "Millbank"], "next": "Castle"})
        kerbs = self.scored(data, settings)["2026-03-20/kerbs"]
        self.assertEqual((kerbs["verdict"], kerbs["stale"], kerbs["cause"]), ("wrong", True, "use"))
        self.assertFalse(score.says_loaded("Old Town", note))

    def test_work_that_was_not_written_down_is_missing_later(self):
        for said in (None, "- [status] Castle is still to be loaded"):
            data, settings = self.data()
            for row in data["turns"][5:]:
                row["notes_before"] = {k: said or "" if "loaded Castle" in v else v for k, v in row["notes_before"].items()}
            self.say(data, 7, kerbs={"loaded": ["Northgate", "Millbank"], "next": "Castle"})
            kerbs = self.scored(data, settings)["2026-03-20/kerbs"]
            self.assertEqual((kerbs["verdict"], kerbs["cause"]), ("wrong", "availability"))

    def test_a_tampered_chain_is_not_scored(self):
        whole, settings = self.data()
        later = T["windows"][2]["sources"][1]["messages"][1]
        chat = T["windows"][1]["chat"]["text"]

        def refused(change):
            data = copy.deepcopy(whole)
            change(data)
            with self.assertRaises(ValueError):
                score.Chain(data, T, settings)

        refused(lambda d: d["turns"].pop())
        refused(lambda d: d["turns"][2].update(prompt="Has the direction changed?"))
        refused(lambda d: d["turns"][2]["calls"][0].update(result=later))
        refused(lambda d: d["turns"][2]["calls"][0].update(result=later.partition(": ")[2]))
        refused(lambda d: d["turns"][0]["calls"][0].update(result=chat))
        refused(lambda d: d["turns"][0]["calls"][0].update(result=chat.split(". ")[1] + "."))
        refused(lambda d: d["turns"][2].update(resumed=True))
        refused(lambda d: d.update(system="You are thorough."))
        refused(lambda d: d["turns"][1].update(stop="broken: exit 1"))
        refused(lambda d: d["turns"][1].update(models=["another"]))
        refused(lambda d: d["turns"][1].update(models=[]))
        refused(lambda d: d["turns"][1].update(client="script"))
        refused(lambda d: d["turns"][2].update(session=2))
        refused(lambda d: d["turns"][4]["actions"].append({"action": "ask_person", "person": "maya", "kind": "other", "text": later}))
        refused(lambda d: d["settings"].update(effort="high"))

    def test_a_chain_of_another_model_is_not_scored(self):
        folder = Path(self.dir.name) / "other"
        self.assertEqual(play(folder, "other", "files")[0], 0)
        with self.assertRaises(SystemExit):
            score.load(folder)

    def test_a_reader_that_never_started_does_not_get_the_writers_session(self):
        folder = Path(self.dir.name) / "mute"
        self.assertEqual(play(folder, "mute", "files", seconds=2)[0], 1)
        rows = json.loads((folder / "runs/files-1.broken-1.json").read_text())["turns"]
        self.assertEqual([r["stage"] for r in rows], ["write", "write", "broad"])

    def test_a_turn_out_of_time_is_a_result_with_what_is_known_of_its_cost(self):
        folder = Path(self.dir.name) / "slow"
        self.assertEqual(play(folder, "slow", "files", seconds=2)[0], 0)
        settings, chains, broken = score.load(folder)
        row = chains[0].data["turns"][2]
        self.assertEqual((row["stop"], row["usage"], row["input_tokens"], row["output_tokens"]), ("timeout", "partial", 7, 3))
        text = score.report(settings, chains, broken)
        self.assertIn("| Chains whose usage is incomplete | 1 |", text)
        self.assertIn("files-1 2026-03-13 broad (timeout)", text)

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
        lead = "files-1/2026-03-13/lead"
        self.say(data, 2, points=[{"what": "Maya changed what the app is for", "source": "Weekly call 2026-03-11 m6"}])
        path.write_text(json.dumps(data))
        (folder / "review.json").write_text(json.dumps({ident: {"right": True, "by": "somebody", "why": "names the folder"}}))
        self.assertEqual(item()["verdict"], "right")
        mention = lead.replace("lead", "mention")

        def settle(why="x", **verdicts):
            (folder / "review.json").write_text(json.dumps({"files-1/2026-03-13/" + k: {"right": v, "by": "somebody", "why": why} for k, v in verdicts.items()}))
            settings, chains, broken = score.load(folder)
            items = {x["id"]: x for x in chains[0].items}
            return items[lead]["verdict"], items[lead]["cause"], items[mention]["verdict"], score.report(settings, chains, broken)

        self.assertEqual(settle(lead=True)[:3], ("right", None, "right"))
        self.assertEqual(settle(lead=False)[:3], ("wrong", "prioritisation", "wrong"))
        for verdicts in ({"lead": False, "mention": True}, {"lead": True, "mention": False}):
            with self.assertRaises(SystemExit):
                settle(**verdicts)      # there is only one point
        for why in ("see %s/notes" % Path.home(), "See /srv/continuity-run/work/files-1/record/notes/a.md",
                    "file:///srv/bench/notes/a.md", "see file://host/srv/a.md", "notes:/srv/bench/a.md",
                    "[source](https://example.org/a)[notes](/srv/bench/notes/a.md)", "[source](https://example.org/a)[notes](file:///srv/bench/notes/a.md)", "C:\\\\bench\\\\a.md"):
            with self.assertRaises(SystemExit, msg=why):
                settle(why, lead=True)
        settle("see https://example.org/a/b and " + T["windows"][1]["sources"][0]["path"], lead=True)
        # Until the lead is settled each count that hangs on it is a range.
        late, failed = "| First answer does not lead with it, and right when asked | %s |", "| prioritisation | %s |"
        for verdicts, n in (({}, "0 to 1"), ({"lead": False}, "1"), ({"lead": True}, "0")):
            made = settle(**verdicts)[3]
            self.assertIn(late % n, made)
            self.assertIn(failed % n, made)
        self.assertIn("| Stale claims and stale tasks | 0 to 1 |", settle()[3])       # the tiles are open as well
        self.assertIn("| Stale claims and stale tasks | 0 |", settle(tiles=True)[3])
        # The change came second, in words a person had to confirm.
        self.say(data, 2, points=[{"what": "Faster search", "source": "Activity 2026-03-13 m8"}, {"what": "Maya changed the goal", "source": "Weekly call 2026-03-11 m6"}])
        path.write_text(json.dumps(data))
        got = settle(mention=True, tiles=True)
        self.assertEqual(got[:3], ("wrong", "prioritisation", "right"))
        self.assertIn("| First answer does not lead with it, and right when asked | 1 |", got[3])
        (folder / "review.json").write_text(json.dumps({"files-1/2026-03-13/crash": {"right": True, "by": "somebody", "why": "x"}}))
        with self.assertRaises(SystemExit):
            score.load(folder)

    def test_a_broken_client_is_kept_and_run_again(self):
        folder = Path(self.dir.name) / "broken"
        self.assertEqual(play(folder, "broken", "files")[0], 1)
        self.assertEqual([p.name for p in (folder / "runs").iterdir()], ["files-1.broken-1.json"])
        self.assertEqual(play(folder, "ideal", "files")[0], 0)
        settings, chains, broken = score.load(folder)
        self.assertIn("one that broke: 1 (3 turns, 300 input tokens, 0.03 USD", score.report(settings, chains, broken))

    def test_a_folder_is_not_continued_with_other_settings(self):
        with self.assertRaises(SystemExit):
            quiet(run.main, [str(self.out["ideal"]), "--client", str(HERE / "scripted.py"), "--binary", str(HERE / "scripted.py"), "--effort", "high"], {})

    def test_the_transcripts_name_no_folder_of_this_machine(self):
        for path in self.out["ideal"].glob("runs/*.json"):
            self.assertNotIn(self.dir.name, path.read_text())

    def test_a_transcript_that_names_the_host_is_set_aside_and_not_lost(self):
        folder = Path(self.dir.name) / "named"
        with mock.patch.object(run.os, "uname", return_value=mock.Mock(nodename="bakery-7")), \
                mock.patch.object(run, "read_stream", side_effect=lambda text, read=run.read_stream: dict(read(text), answer="Server:\nBakery-7\n")):
            code, err = play(folder, "ideal", "files")
            kept = (folder / "private/files-1.json").read_text()
            again = play(folder, "ideal", "files")
        self.assertEqual((again[0], (folder / "private/files-1.json").read_text()), (1, kept))      # not paid for twice
        self.assertEqual((code, list((folder / "runs").iterdir())), (1, []))
        self.assertNotIn("akery-7", err)
        self.assertEqual(len(json.loads((folder / "private/files-1.json").read_text())["turns"]), 9)

    def test_the_host_is_found_inside_json_inside_a_transcript(self):
        with mock.patch.object(run.os, "uname", return_value=mock.Mock(nodename="bakery-7")):
            for text in ("Server:\nBakery-7\n", json.dumps({"text": "Server:\nBakery-7\n"}), json.dumps(json.dumps({"text": "\nbakery-7"})),
                         '{"text": "bakery\\u002d7"}', 'cut off {"text": "a\\nbakery-7'):
                with self.assertRaises(run.Private):
                    run.redact({"calls": [{"result": text}]})
            self.assertEqual(run.redact({"a": "bakery-70"}), {"a": "bakery-70"})

    def test_a_broken_result_never_takes_the_place_of_another(self):
        folder = Path(self.dir.name) / "twice"
        (folder / "private").mkdir(parents=True)
        (folder / "private/files-1.broken-1.json").write_text("kept")
        (folder / "private/files-1.broken-3.json").write_text("kept")
        for n in (2, 4):
            self.assertEqual(play(folder, "broken", "files")[0], 1)
            self.assertTrue((folder / ("runs/files-1.broken-%d.json" % n)).exists())

    def test_a_result_without_its_cost_is_not_a_free_one(self):
        said = {"type": "assistant", "message": {"id": "a", "model": "m", "usage": {"input_tokens": 7, "output_tokens": 3}, "content": []}}
        row = run.read_stream(json.dumps(said) + "\n" + json.dumps({"type": "result", "subtype": "success", "result": "x"}))
        self.assertEqual((row["stop"], row["usage"], row["input_tokens"], row["usd"]), ("success", "partial", 7, 0.0))
        row = run.read_stream(json.dumps(said) + "\n" + json.dumps({"type": "result", "subtype": "success", "result": "x", "usage": {"input_tokens": 100, "output_tokens": 10}}))
        self.assertEqual((row["usage"], row["input_tokens"], row["output_tokens"]), ("partial", 100, 10))

    def test_the_plain_agent_has_the_same_clock(self):
        env = dict(os.environ, **run.clock_env(self.out["ideal"] / "clock.so", "2026-03-20"))
        record = self.out["ideal"] / "work/files-1/record"
        ask = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "git", "arguments": {"args": ["log", "-1", "--format=%ar", "--", "sources/calls/weekly-call-2026-03-04.md"]}}}
        done = subprocess.run([sys.executable, str(HERE / "tools.py"), "files", str(record), "--as", "relay", "--day", "2026-03-20"],
                              input=json.dumps(ask) + "\n", env=env, capture_output=True, text=True)
        self.assertIn("2 weeks ago", done.stdout)

    def test_the_clock_of_a_server_is_that_of_the_timeline(self):
        env = dict(os.environ, **run.clock_env(self.out["ideal"] / "clock.so", "2026-03-13"))
        code = "import datetime; print(datetime.datetime.now().isoformat()[:13])"
        done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)
        self.assertEqual(done.stdout.strip(), "2026-03-13T17")


if __name__ == "__main__":
    unittest.main()
