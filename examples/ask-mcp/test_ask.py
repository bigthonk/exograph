"""End-to-end tests over real stdio, offline. Set EXOGRAPH to the portable Rust executable."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import setup_path  # noqa: F401
import assist
import compare
import investigate
import studio
from fixture_root import id_of
from studio import DAY, SEALED, ref, said
from tool_client import Session

HERE = Path(__file__).resolve().parent
BINARY = os.environ.get("EXOGRAPH", "exograph")
MODEL = {"vault": "org", "use_model": True}
ALICE, BOB = ("--as", "person:alice"), ("--as", "person:bob")

SMALL = said("fact", "Shelf holds 9 kg", "ada", "2026-01-01", "[[Desk book]]")
DOUBT = said("contradiction", "Measured at 5 kg %s" % ref("Shelf", SMALL), "bo", "2026-01-05", "[[March meeting]]")
MIDDLE = said("fact", "Boxes of 8 kg are fine", "ada", "2026-01-02", "[[Shelf#^%s]]" % id_of(SMALL))
GUESS = "- [fact] Fans may be loud #inferred (by:ada 2026-01-01) src:[[Desk book]] (2026-01-01)"
OAK = said("fact", "Benches seat four", "ada", "2026-01-01", "[[Desk book]]")
PADLOCK = said("supersedes", "It has a padlock %s" % ref("Gate", studio.SHUT), "ada", "2026-02-20", "[[March meeting]]")
MORE = {
    **studio.NOTES,
    "org/gate.md": ("Gate", "\n".join((studio.SHUT, studio.OPEN, PADLOCK))),
    "org/van.md": ("Van", said("decision", "Vans bring a spare", "cy", "2026-03-01", "[[Gate#^%s]]" % id_of(PADLOCK))),
    "org/summary.md": ("Summary", said("report", "Both say so", "cy", "2026-02-06", "[[Digest]]", "[[Paper]]")),
    "org/tours.md": ("Tours", said("decision", "Tours skip weekends", "cy", "2026-02-07", "[[Summary]]")),
    "org/winch.md": ("Winch", said("decision", "Winch users need gloves [[Hoist#^000000000000]]", "cy", "2026-02-07", "[[Desk book]]")),
    "org/shelf.md": ("Shelf", SMALL + "\n" + DOUBT),
    "org/boxes.md": ("Boxes", MIDDLE),
    "org/crates.md": ("Crates", said("decision", "Crates follow boxes", "cy", "2026-01-03", "[[Boxes]]")),
    "org/trolley.md": ("Trolley", said("decision", "Trolley loads follow %s" % ref("Hoist", studio.LIFTS_80), "cy", "2026-02-02", "[[Desk book]]")),
    "org/ropes.md": ("Ropes", said("decision", "Ropes suit the lift", "cy", "2026-02-02", "[[Hoist]]")),
    "org/loop.md": ("Loop", said("report", "Lanterns glow", "cy", "2026-02-02", "[[Loop back]]")),
    "org/back.md": ("Loop back", said("report", "They do", "cy", "2026-02-02", "[[Loop]]")),
    "org/stool.md": ("Stool", said("decision", "Stools are oak", "cy", "2026-02-02", "[[Old clay]]")),
    "org/bench.md": ("Bench", OAK + "\n" + said("supersedes", "Benches seat three %s" % ref("Bench", OAK), "bo", "2026-02-01",
                                                "[[Bench#^%s]]" % id_of(OAK), "[[March meeting]]")),
    "org/fan.md": ("Fan", GUESS),
    "org/quiet.md": ("Quiet", said("rule", "Quiet hours start at nine", "cy", "2026-02-02", "[[Fan]]")),
    "org/review.md": ("Review", "- [endorsed] Checked %s #stated (by:bo 2026-01-04) (2026-01-04)" % ref("Boxes", MIDDLE)),
    "org/lamp.md": ("Lamp", said("rule", "Lamps are off at ten", "cy", "2026-02-02", "[[Review]]")),
    "org/ramp.md": ("Ramp", said("decision", "Ramps stay out", "cy", "2026-04-02", *("[[Hoist#^%s]]" % id_of(x) for x in (studio.LIFTS_80, studio.LIFTS_50)))),
    "org/apron.md": ("Apron", said("rule", "Aprons are blue", "cy", "2027-02-02", "[[Desk book]]")),
}


def digest(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(Path(root, "vaults").rglob("*.md")) if ".exograph" not in p.parts}


class Client:
    """One server over stdio, with stdin kept open as a real client does."""

    def __init__(self, root, *extra, who=ALICE, binary=BINARY):
        self.proc = subprocess.Popen(
            [sys.executable, str(HERE / "server.py"), "--root", root, "--binary", binary, *who, *extra],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.timer = threading.Timer(25, self.proc.kill)
        self.timer.start()
        self.last = 0

    def __enter__(self):
        self.send("initialize", compare.INIT, id=0)
        assert self.reply()["id"] == 0
        self.send("notifications/initialized")
        return self

    def __exit__(self, *_):
        self.proc.stdin.close()
        self.proc.stdout.read()
        self.proc.wait()
        self.proc.stdout.close()
        self.timer.cancel()

    def send(self, method, params=None, **more):
        print(json.dumps({"jsonrpc": "2.0", "method": method, **({} if params is None else {"params": params}), **more}),
              file=self.proc.stdin, flush=True)

    def reply(self):
        return json.loads(self.proc.stdout.readline())

    def start(self, question, **args):
        self.last += 1
        self.send("tools/call", {"name": "ask", "arguments": {"question": question, "day": DAY, **args}}, id=self.last)
        return self.last

    def ask(self, question, **args):
        ident, reply = self.start(question, **args), self.reply()
        assert reply["id"] == ident, reply
        answer = reply["result"]["structuredContent"]
        assert json.loads(reply["result"]["content"][0]["text"]) == answer
        return answer


def plain(answer):
    """An answer without what may differ between two roots with the same visible notes."""
    return json.dumps(answer, sort_keys=True)


class Studio(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        made = studio.studio(BINARY, MORE)
        cls.root = made.__enter__()
        cls.addClassCleanup(made.__exit__, None, None, None)
        cls.before = digest(cls.root)

    def ask(self, question, *extra, who=ALICE, root=None, binary=BINARY, **args):
        with Client(root or self.root, *extra, who=who, binary=binary) as client:
            return client.ask(question, **args)

    def quotes(self, answer, ids):
        by = {e["id"]: e["quote"] for e in answer["evidence"]}
        return [by[i] for i in ids]


class Rules(Studio):
    def test_corrected(self):
        a = self.ask("Where is the kiln key?")
        self.assertEqual((a["status"], a["assistance"]), ("current", {"status": "off", "request_sent": False}))
        self.assertEqual(self.quotes(a, a["cites"]), [studio.RECEPTION])
        old, = [e for e in a["evidence"] if e["role"] == "previous"]
        self.assertEqual((old["quote"], old["replaced_by"]), (studio.PORTER, a["cites"]))
        self.assertEqual(self.ask("Where is the kiln key?", day="2026-03-01")["evidence"][0]["quote"], studio.PORTER)

    def test_correction_that_cites_what_it_replaces(self):
        a = self.ask("How many do benches seat?")
        self.assertEqual((a["status"], a["basis"]), ("current", []))

    def test_inherited_error(self):
        for question in ("Which pallets may go up?", "What do trolley loads follow?"):   # cited, and named by its id
            a = self.ask(question)
            self.assertEqual(a["status"], "review", question)
            self.assertEqual([(b["path"], b["standing"]) for b in a["basis"]], [(["E1", "E2"], "replaced")])
            self.assertEqual(self.quotes(a, ["E2", "E3"]), [studio.LIFTS_80, studio.LIFTS_50])
        early = self.ask("Which pallets may go up?", day="2026-03-31")   # the day before the correction
        self.assertEqual((early["status"], early["basis"][0]["standing"]), ("current", "holds"))

    def test_a_line_and_its_correction_as_a_basis(self):
        a = self.ask("Do ramps stay out?")
        self.assertEqual(sorted(b["standing"] for b in a["basis"]), ["holds", "replaced"])
        self.assertEqual({e["quote"]: e["role"] for e in a["evidence"][1:]}, {studio.LIFTS_80: "basis", studio.LIFTS_50: "basis"})

    def test_endorsement_as_a_basis(self):
        a = self.ask("When are lamps off?")   # by a review of the boxes, which rest on the disputed shelf
        self.assertEqual([(len(b["path"]), b["standing"]) for b in a["basis"]], [(2, "holds"), (3, "holds"), (4, "disputed")])
        self.assertEqual((a["status"], [g for g in a["gaps"] if g["why"] in investigate.UNREAD]), ("review", []))

    def test_only_an_endorsement_that_a_human_stated_is_a_sound_basis(self):
        fact = said("fact", "Kettles hold two litres", "ada", "2026-01-01", "[[Desk book]]")
        tea = said("decision", "Tea breaks use the kettle", "cy", "2026-02-01", "[[Kettle check]]")
        for tag, who, day, status, standing in (
                ("#stated", "bo", "2026-01-04", "current", "holds"),   # the control: stated by a human, and it holds
                ("#inferred", "bo", "2026-01-04", "review", "unconfirmed"), ("#stated", "robot", "2026-01-04", "review", "unconfirmed"),
                ("#stated", "bo", "2026-07-04", "review", "unsettled")):   # not yet
            check = "- [endorsed] Looks right %s %s (by:%s %s) (%s)" % (ref("Kettle", fact), tag, who, day, day)
            notes = {**studio.NOTES, "org/kettle.md": ("Kettle", fact), "org/check.md": ("Kettle check", check), "org/tea.md": ("Tea", tea)}
            with studio.studio(BINARY, notes) as root:
                a = self.ask("What do tea breaks use?", root=root)   # the fact itself is sound each time
                self.assertEqual((a["status"], [(len(b["path"]), b["standing"]) for b in a["basis"]]), (status, [(2, standing), (3, "holds")]), check)
                self.assertEqual(self.quotes(a, a["basis"][0]["path"]), [tea, check])

    def test_error_two_steps_back(self):
        a = self.ask("What do crates follow?")
        self.assertEqual(a["status"], "review")
        self.assertEqual([(len(b["path"]), b["standing"]) for b in a["basis"]], [(2, "holds"), (3, "disputed")])
        self.assertIn(DOUBT, [e["quote"] for e in a["evidence"]])

    def test_correction_with_an_open_objection(self):
        a = self.ask("What do vans bring?")   # it cites the padlock. Nobody settled that the gate is open.
        self.assertEqual((a["status"], [b["standing"] for b in a["basis"]][0]), ("review", "disputed"))
        both = self.quotes(a, [a["contrary"][0]["line"], a["contrary"][0]["against"]])
        self.assertEqual(both, [studio.OPEN, studio.SHUT])   # also the replaced line, or the objection makes no sense
        b = self.ask("Is the yard gate open on Sundays?")
        old, = [e for e in b["evidence"] if e["quote"] == studio.SHUT]
        self.assertEqual((b["status"], old["role"]), ("disputed", "previous"))
        still = said("supersedes", "One can walk in %s" % ref("Gate", studio.OPEN), "bo", "2026-02-25", "[[Sunday visit]]")
        notes = {**MORE, "org/gate.md": ("Gate", "\n".join((studio.SHUT, studio.OPEN, PADLOCK, still)))}
        with studio.studio(BINARY, notes) as root:   # both sides were replaced, and the dispute goes on
            c = self.ask("What do vans bring?", root=root)
            self.assertEqual((c["status"], c["basis"][0]["standing"]), ("review", "disputed"))
            self.assertEqual(self.quotes(c, [c["contrary"][0]["line"], c["contrary"][0]["against"]]), [studio.OPEN, studio.SHUT])

    def test_origin_shared_further_back(self):
        a = self.ask("Do tours skip weekends?")
        origin, = a["origins"]
        self.assertEqual((origin["shared"], origin["lines"][0]["citations"], len(origin["cited_by"])), (True, 1, 2))
        self.assertEqual(a["status"], "current")

    def test_disputed_and_shared(self):
        with studio.studio(BINARY) as root:
            a = self.ask("Is the yard gate open on Sundays?", root=root)
        self.assertEqual((a["status"], a["cites"]), ("disputed", ["E1", "E2"]))
        self.assertEqual(a["contrary"], [{"line": "E2", "against": "E1"}])
        council, visit = a["origins"]
        self.assertEqual((council["at"], council["shared"], council["lines"][0]["citations"]), ("org:sources/council.md", True, 2))
        self.assertEqual((visit["at"], visit["shared"]), ("org:sources/visit.md", False))
        self.assertTrue(any("cites 2 places, which lead to 1 recorded origin." in x for x in a["follows"]))

    def test_missing_is_not_negative(self):
        missing = self.ask("Is the green glaze safe for food?")
        ended = self.ask("When do evening classes run?")
        self.assertEqual([(a["status"], a["cites"]) for a in (missing, ended)], [("nothing_found", []), ("ended", ["E1"])])
        self.assertEqual(missing["follows"], [])
        self.assertIn("does not mean that the answer is no", missing["says"])
        partly = self.ask("Do evening classes run in Berlin?")
        self.assertEqual((partly["status"], partly["evidence"]), ("nothing_found", []))
        self.assertEqual(partly["nearest"][0]["without"], ["Berlin"])
        for a in (self.ask("kiln key", binary=sys.executable), self.ask("kiln key", vault="org/none"), self.ask("kiln key", project="None")):
            self.assertEqual((a["status"], a["evidence"], a["follows"]), ("not_checked", [], []))
        self.assertEqual(self.ask("When are aprons blue?")["status"], "unsettled")
        twice = {"org/%s/a.md" % d: ("Launch", said("decision", "Launch is on day %s" % d, "ada", "2026-01-01", "[[Desk book]]")) for d in "xy"}
        with studio.studio(BINARY, {**studio.NOTES, **twice}) as root:
            a = self.ask("Which day is the launch?", root=root)
            self.assertEqual((a["status"], a["reason"], a["evidence"]), ("unsettled", "same_name", []))
            self.assertEqual(a["choices"], [{"vault": "org", "project": "x/a.md"}, {"vault": "org", "project": "y/a.md"}])
            self.assertNotIn("--", a["says"])
            self.assertEqual(self.ask("Which day is the launch?", root=root, **a["choices"][0])["status"], "current")

    def test_a_match_that_is_no_answer_is_not_missing_data(self):
        log = "- [endorsed] Shelf inspection completed [[Shelf#^000000000000]] #stated (by:bo 2026-01-04) (2026-01-04)"
        whole = {"at": "org:log.md line 3", "quote": log, "without": []}
        with studio.studio(BINARY, {**studio.NOTES, "org/log.md": ("Log", log)}) as root:
            for question, more in (("Was the shelf inspection completed?", {}), ("Was the log shelf inspection completed?", {}),   # by its title too
                                   ("Was the shelf inspection completed?", {"project": "Log"})):
                a = self.ask(question, root=root, **more)   # a record, and no answer: what it endorses is not there
                self.assertEqual((a["status"], a["reason"], a["evidence"], a["cites"]), ("unsettled", "endorsement_only", [], []), question)
                self.assertEqual(a["nearest"], [whole])
                self.assertEqual(a["follows"], ["Do not answer from this alone. See reason and nearest."])
                for words in ("no line holds", "missing data", "nothing matches"):
                    self.assertNotIn(words, a["says"])
            a = self.ask("Was the shelf inspection completed in Berlin?", root=root)   # no line has all the words
            self.assertEqual((a["status"], a["reason"], a["follows"]), ("nothing_found", "leads_only", []))
            self.assertEqual(a["nearest"], [{**whole, "without": ["Berlin"]}])   # the same line, now as a lead with some of them
            self.assertIn("no line holds all of these words", a["says"])
            a = self.ask("Is the green glaze safe for food?", root=root)   # and none has any
            self.assertEqual((a["status"], a["reason"], a["nearest"]), ("nothing_found", "no_evidence", []))

    def test_gaps(self):
        for question, why in (("Do lanterns glow?", "its citations lead back to itself"),
                              ("Do ropes suit the lift?", "a note is cited as a whole and has 2 recorded lines, 1 of them with a replacement"),
                              ("Do winch users need gloves?", "a citation leads nowhere this reader can see, or two lead to one place"),
                              ("Are stools oak?", "a citation leads nowhere this reader can see, or two lead to one place")):
            a = self.ask(question)
            self.assertEqual(a["status"], "current")
            self.assertIn(why, [g["why"] for g in a["gaps"]])
            self.assertIn("See gaps", a["follows"][-1])
        a = self.ask("When do quiet hours start?")
        self.assertEqual((a["status"], a["basis"][0]["standing"]), ("review", "unconfirmed"))

    def test_skipped_notes_are_told(self):
        with studio.studio(BINARY) as root:
            Path(root, "vaults/org/link.md").symlink_to("clay.md")
            a = self.ask("Is the green glaze safe for food?", root=root)
            self.assertEqual(a["coverage"]["skipped"], 1)
            self.assertIn("skipped 1", a["limits"][-1])

    def test_changed_code(self):
        with tempfile.TemporaryDirectory() as directory:
            repo, root = Path(directory, "repo"), Path(directory, "root")
            for path in (repo, root):
                path.mkdir()
            env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
            env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)

            def git(*args):
                return subprocess.check_output(["git", "-c", "user.name=T", "-c", "user.email=t@example.test", *args],
                                               cwd=repo, env=env, text=True).strip()
            git("init", "-q", "-b", "main")
            for text in ("Monday\n", "Friday\n"):
                (repo / "plan").write_text(text)
                git("add", "plan")
                git("commit", "-qm", text)
            git("clone", "-q", "--bare", ".", str(root / "mirrors/example.test/team/desk.git"))
            anchor = "code://example.test/team/desk/plan#L1@" + git("rev-parse", "HEAD~1")
            studio.write(root, {"org/desk.md": ("Desk", "- [decision] Vans leave Monday %s #stated (by:ada 2026-01-01) (2026-01-01)" % anchor)})
            with (root / "exograph.toml").open("a") as config:
                config.write('[[repo]]\nid = "example.test/team/desk"\nurl = %s\nrefs = ["main"]\n' % json.dumps(str(repo)))
            subprocess.run([BINARY, "sync", "--root", str(root), "--no-fetch"], check=True, capture_output=True)
            a = self.ask("When do vans leave?", root=str(root))
            self.assertEqual((a["status"], a["basis"][0]["standing"], a["basis"][0]["code"]), ("review", "code_changed", anchor))
            self.assertEqual(a["origins"][0]["at"], "code://example.test/team/desk/plan")

    def test_access(self):
        questions = ["Where do clay orders go?", "Who does wheel repairs?", "Are stools oak?", "What is %s?" % SEALED]
        self.assertIn(SEALED, plain(self.ask(questions[0])))
        self.assertEqual(self.ask(questions[1])["status"], "disputed")
        self.assertNotIn(SEALED, plain(self.ask(questions[0], vault="org")))
        with studio.studio(BINARY, {k: v for k, v in MORE.items() if not k.startswith("person/")}) as without:
            for question in questions:
                hidden, absent = (self.ask(question, who=BOB, root=root) for root in (self.root, without))
                self.assertEqual(hidden, absent)   # nothing tells Bob that there is more
                self.assertNotIn("person/alice", plain(hidden))
        for hidden, absent in ({"vault": "person/alice"}, {"vault": "person/nobody"}), ({"project": "Old clay"}, {"project": "Old hat"}):
            self.assertEqual(self.ask("Where do clay orders go?", who=BOB, **hidden), self.ask("Where do clay orders go?", who=BOB, **absent))


    def test_same_words_are_no_dispute(self):
        long = "The %s doors face the yard at the %s entrance"
        many = " ".join("w%d" % n for n in range(45))
        lines = [said("fact", long % (many, side), "ada", "2026-01-01", "[[Desk book]]") for side in ("north", "south")]
        more = said("fact", long % (many, "north") + " and the south", "ada", "2026-01-01", "[[Desk book]]")
        huge = said("fact", " ".join("v%d" % n for n in range(80)), "ada", "2026-01-01", "[[Desk book]]")
        cites = [said("decision", text, "cy", "2026-02-01", "[[Doors#^%s]]" % id_of(line)) for text, line in (("Vans stop there", lines[0]), ("Carts wait", huge))]
        with studio.studio(BINARY, {**studio.NOTES, "org/doors.md": ("Doors", "\n".join((*lines, more, huge))), "org/vans.md": ("Vans", "\n".join(cites))}) as root:
            a = self.ask("Where do vans stop?", root=root)
            self.assertEqual((a["status"], [b["standing"] for b in a["basis"]]), ("current", ["holds"]))
            a = self.ask("Where do carts wait?", root=root)   # it has more words than one search takes
            self.assertEqual((a["status"], [b["standing"] for b in a["basis"]]), ("current", ["holds"]))
        loud = GUESS.replace("loud", "loud indoors")
        fan = "\n".join((GUESS, loud, "- [endorsed] Yes %s #stated (by:bo 2026-01-03) (2026-01-03)" % ref("Fan", loud)))
        quiet = said("rule", "Quiet hours start at nine", "cy", "2026-02-02", "[[Fan#^%s]]" % id_of(GUESS))
        with studio.studio(BINARY, {**studio.NOTES, "org/fan.md": ("Fan", fan), "org/quiet.md": ("Quiet", quiet)}) as root:
            a = self.ask("When do quiet hours start?", root=root)   # only the other line was endorsed
            self.assertEqual((a["status"], a["basis"][0]["standing"]), ("review", "unconfirmed"))

    def test_undated_objection_is_shown(self):
        doubt = "- [contradiction] Measured at 5 kg %s #stated src:[[March meeting]]" % ref("Shelf", SMALL)
        alike = said("fact", "Shelf holds 9 kg indoors", "ada", "2026-01-01", "[[Desk book]]")   # it has all words of SMALL
        with studio.studio(BINARY, {**studio.NOTES, "org/shelf.md": ("Shelf", "\n".join((SMALL, doubt, alike))), "org/boxes.md": ("Boxes", MIDDLE)}) as root:
            a = self.ask("Are boxes fine?", root=root)
            self.assertNotIn(alike, [e["quote"] for e in a["evidence"]])
            self.assertEqual((a["status"], a["basis"][0]["standing"]), ("review", "unsettled"))
            shown, = [e for e in a["evidence"] if e["quote"] == doubt]
            self.assertEqual(a["contrary"], [{"line": shown["id"], "against": "E2"}])

    def test_a_correction_in_another_note_while_the_question_is_read(self):
        clay = studio.NOTES["org/clay.md"][1]
        depot = said("supersedes", "They go to the depot %s" % ref("Clay", clay), "bo", "2026-05-01", "[[March meeting]]")
        real, reads = investigate.Tracer.read, []
        with studio.studio(BINARY) as root:
            def read(tracer, loc):
                if not reads:   # the dates were worked out, twice. The note of the decision stays as it is.
                    Path(root, "vaults/org/orders.md").write_bytes(("# Orders\n\n%s\n" % depot).encode())
                reads.append(loc["note"])
                return real(tracer, loc)
            with patch.object(investigate.Tracer, "read", read), patch.object(investigate.time, "sleep"):
                a = investigate.investigate((BINARY, root, ["--as", "person:bob"]), {"question": "Where do clay orders go?"}, DAY, threading.Event())
        old, = [e for e in a["evidence"] if e["quote"] == clay]
        self.assertEqual((a["status"], self.quotes(a, a["cites"]), old["role"], old["replaced_by"]), ("current", [depot], "previous", a["cites"]))
        self.assertEqual(reads, ["clay.md", "orders.md", "clay.md"])   # it was asked again from the start

    def test_a_failed_trace_is_no_answer(self):
        args, launch = {"question": "Which pallets may go up?"}, (BINARY, self.root, list(ALICE))
        real = investigate.Reading.call
        for tool in ("read", "links"):
            seen = []

            def call(client, name, args):
                if name == tool and args.get("max_lines" if tool == "read" else "kind") in (2000, ["relation", "anchor"]):
                    seen.append(name)
                    return False, {"error": {"code": "not_indexed", "message": "/secret/path"}}
                return real(client, name, args)
            with patch.object(investigate.Reading, "call", call), patch.object(investigate.time, "sleep"):
                a = investigate.investigate(launch, args, DAY, threading.Event())
            self.assertEqual((a["status"], a["reason"], len(seen)), ("not_checked", "failed", investigate.TRIES))
            self.assertNotIn("secret", plain(a))
        def late(client, name, args):
            return (False, {"error": {"code": "internal", "message": ""}}) if set(args) == {"vault", "note", "lines"} else real(client, name, args)
        with patch.object(investigate.Reading, "call", late), patch.object(investigate.time, "sleep"):
            a = investigate.investigate(launch, {"question": "Do evening classes run in Berlin?"}, DAY, threading.Event())
        self.assertEqual(a["status"], "not_checked")
        for limit, most, why in (("MAX_RECORDS", 1, investigate.TOO_MANY), ("MAX_STANDINGS", 0, investigate.NO_STANDING),
                                 ("MAX_TRACED", 0, investigate.TOO_MANY)):
            with patch.object(investigate, limit, most):
                a = investigate.investigate(launch, args, DAY, threading.Event())
                self.assertEqual((a["status"], a["gaps"][0]["why"]), ("review", why))


class Model(Studio):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.kept, self.policy = Path(work.name, "kept"), Path(work.name, "policy.json")
        self.addCleanup(lambda: self.assertEqual(digest(self.root), self.before))   # no memory was written

    def allow(self, act="good", **more):
        self.policy.write_text(json.dumps({
            "name": "stub", "command": [sys.executable, str(HERE / "stub_model.py"), str(self.kept), act], "vaults": ["org"],
            "max_bytes": 20000, "timeout_seconds": 20, "env": [], **more}))
        return "--model-policy", str(self.policy)

    def requests(self):
        return [json.loads(x) for x in self.kept.read_text().splitlines()] if self.kept.exists() else []

    def test_no_request_without_both_consents(self):
        a = self.ask("Where is the kiln key?", *self.allow())
        self.assertEqual(a["assistance"], {"status": "off", "request_sent": False})
        b = self.ask("Where is the kiln key?", use_model=True)
        self.assertEqual((b["assistance"]["status"], b["assistance"]["reason"]), ("refused", "no_policy"))
        for answer in (a, b):
            answer.pop("assistance")
        self.assertEqual(a, b)
        for consent in ({}, {"use_model": False}):   # a policy and a vault that it allows are not the call's consent
            c = self.ask("Where is the kiln key?", *self.allow(), vault="org", **consent)
            self.assertEqual((c["status"], c["assistance"]), ("current", {"status": "off", "request_sent": False}))
            self.assertFalse(self.kept.exists())   # the program got no byte
        with Client(self.root, *self.allow()) as client:   # consent withdrawn while the server runs
            self.policy.unlink()
            self.assertEqual(client.ask("Where is the kiln key?", **MODEL)["assistance"]["reason"], "bad_policy")
        self.assertEqual(self.requests(), [])

    def test_answered(self):
        a = self.ask("Which pallets may go up?", *self.allow(), **MODEL)
        got, (sent,) = a["assistance"], self.requests()
        self.assertEqual((got["status"], got["request_sent"], got["model"], got["authorizes"]), ("answered", True, "stub", []))
        self.assertEqual(got["inferences"], [{"text": "This may follow from E1.", "cites": ["E1"], "confidence": "low", "kind": "inference"}])
        self.assertTrue(got["uncertainty"])
        self.assertEqual((got["sent"], [e["id"] for e in sent["evidence"]]), (["E1", "E2", "E3"],) * 2)
        self.assertEqual(sent["basis"], [{"line": "E1", "path": ["E1", "E2"], "standing": "replaced"}])
        self.assertEqual(got["request_bytes"], len(self.kept.read_bytes()) - 1)
        self.assertEqual((sent["status"], sent["gaps"]), ("review", []))
        without = self.ask("Which pallets may go up?", vault="org")
        self.assertEqual({k: v for k, v in a.items() if k != "assistance"}, {k: v for k, v in without.items() if k != "assistance"})

    def test_only_an_allowed_vault(self):
        question = "Where do clay orders go?"
        self.assertIn(SEALED, plain(self.ask(question)))   # alice may read it herself
        for args in ({}, {"vault": "person/alice"}, {"vault": "team/none"}):
            got = self.ask(question, *self.allow(), use_model=True, **args)["assistance"]
            self.assertEqual((got["status"], got["reason"], got["request_sent"], got["sent"]), ("refused", "vault_not_allowed", False, []))
        got = self.ask("Is the green glaze safe?", *self.allow(), **MODEL)["assistance"]
        self.assertEqual((got["reason"], got["request_sent"]), ("nothing_to_send", False))
        self.assertEqual(self.requests(), [])
        self.assertEqual(self.ask(question, *self.allow(), **MODEL)["assistance"]["status"], "answered")
        for secret in (SEALED, "person/alice", "org:", "clay.md", "checksum"):
            self.assertNotIn(secret, self.kept.read_text())

    def test_the_request_does_not_depend_on_other_vaults(self):
        def old(what, who, start, *cites):
            return said("rule", "Glaze comes from " + what, who, start, *cites, effective="@effective[%s,2026-04-01) " % start)
        public = {"org/glaze.md": ("Shop", old("Mill Lane", "ada", "2026-01-10", "[[Desk book]]") + "\n" + old("the pier", "ada", "2026-03-10"))}
        private = ["", old("a", "alice", "2026-02-01", "[[Desk book]]"), said("decision", "Glaze comes from " + SEALED, "alice", "2026-01-02"),
                   "\n".join(old("shop %d" % n, "alice", "2026-01-%02d" % n) for n in range(1, 15))]
        for text in private:   # nothing, an old line, one that holds, and more than are traced
            with studio.studio(BINARY, {**studio.NOTES, **public, "person/alice/glaze.md": ("Mine", text)}) as root:
                self.ask("Where does glaze come from?", *self.allow(), root=root, about="glaze comes", **MODEL)
        first, *others = self.kept.read_bytes().splitlines()   # the bytes, not what they decode to
        self.assertEqual(others, [first] * 3)

    def test_budget(self):
        full = self.ask("Where is the kiln key?", *self.allow(), **MODEL)["assistance"]["request_bytes"]
        exact = self.ask("Where is the kiln key?", *self.allow(max_bytes=full), **MODEL)["assistance"]
        self.assertEqual((exact["status"], exact["sent"]), ("answered", ["E1", "E2"]))
        none = self.ask("Where is the kiln key?", *self.allow(max_bytes=full - 1), **MODEL)["assistance"]
        self.assertEqual((none["status"], none["reason"], none["request_sent"], none["sent"]), ("refused", "over_budget", False, []))
        self.assertEqual(len(self.requests()), 2)

    def test_a_line_that_is_not_shown_is_not_named(self):
        with patch.object(investigate, "MAX_STANDINGS", 0):
            a = investigate.investigate((BINARY, self.root, list(ALICE)), {"question": "Do tours skip weekends?"}, DAY, threading.Event())
        self.assertIn("org:digest.md#^", plain([a["basis"], a["origins"]]))
        self.allow()
        data, why = assist.request(a, assist.load(self.policy), "org")
        self.assertEqual((why, b"org:" in data, b"digest.md" in data), (None, False, False))
        sent = json.loads(data)
        self.assertIn(investigate.NO_STANDING, [g["why"] for g in sent["gaps"]])
        # Each step of a path stays, without a name: the line does not rest on itself.
        self.assertEqual([(b["path"], b["standing"]) for b in sent["basis"]], [(["E1", None], "unread")] + [(["E1", None, None], "unread")] * 2)
        self.assertEqual([len(b["path"]) for b in sent["basis"]], [len(b["path"]) for b in a["basis"]])
        self.assertEqual([o["cited_by"] for o in sent["origins"]], [[None, None]])
        self.assertIn("null in a list of ids stands for a line that is not shown here", sent["instructions"])
        self.assertEqual(assist.request({**a, "status": "not_checked"}, assist.load(self.policy), "org"), (None, "not_checked"))

    def test_a_withdrawn_plan_is_not_said_to_have_held(self):
        plan = said("decision", "Kiln firing moves to Fridays", "ada", "2026-03-01", "[[Desk book]]", effective="@effective[2027-01-01,) ")
        back = said("supersedes", "Kiln firing stays on Mondays %s" % ref("Firing", plan), "bo", "2026-06-10", "[[March meeting]]")
        with studio.studio(BINARY, {**studio.NOTES, "org/firing.md": ("Firing", plan + "\n" + back)}) as root:
            a = self.ask("When is kiln firing?", *self.allow(), root=root, day="2026-12-01", **MODEL)
        self.assertEqual((a["status"], a["follows"][1], a["assistance"]["status"]), ("current", "E2 does not hold: withdrawn on 2026-06-10.", "answered"))
        sent, = self.requests()
        self.assertEqual([(e["quote"], e["role"], e["from"], e["ended"]) for e in sent["evidence"]],
                         [(back, "current", "2026-06-10", None), (plan, "previous", "2027-01-01", {"how": "withdrawn", "on": "2026-06-10"})])
        told = " ".join(sent["instructions"].split())
        self.assertNotIn("held before", told)
        self.assertIn("previous does not hold on the day", told)
        self.assertIn("withdrawn: taken back before its first day, so it never held.", told)
        for how in ("withdrawn", "to be withdrawn", "replaced", "unconfirmed replacement", "ended"):   # all that the rules give
            self.assertIn(" %s: " % how, told)

    def test_a_reply_counts_only_after_the_whole_request(self):
        a = investigate.investigate((BINARY, self.root, list(ALICE)), {"question": "Where is the kiln key?", "vault": "org"}, DAY, threading.Event())
        reader, writer = os.pipe()
        os.set_blocking(writer, False)
        room = 0   # of a pipe: what a program can be given without reading any of it
        try:
            while True:
                room += os.write(writer, bytes(4096))
        except BlockingIOError:
            os.close(reader)
            os.close(writer)
        big, closed = {**a, "question": a["question"] + " x" * room}, Path(str(self.kept) + ".closed")

        def ask(act):
            self.allow(act, max_bytes=1_000_000)
            closed.unlink(missing_ok=True)
            return assist.assist(big, str(self.policy), "org", threading.Event())
        got = ask("good")   # the control: a long request that is read is answered
        self.assertEqual((got["status"], got["written_bytes"], got["request_bytes"] > room), ("answered", got["request_bytes"], True))
        self.assertEqual(self.kept.read_bytes(), assist.request(big, assist.load(self.policy), "org")[0] + b"\n")
        got = ask("deaf")   # it took one byte, closed its input and replied as if it had read it all
        self.assertEqual((got["status"], got["reason"], got["request_sent"], got["sent"]), ("failed", "partly_delivered", True, ["E1", "E2"]))
        self.assertEqual((got["inferences"], got["uncertainty"], closed.exists()), ([], None, True))
        self.assertTrue(0 < got["written_bytes"] < got["request_bytes"], got)
        real = os.write

        def late(pipe, data):   # the program has closed its input before the first byte is written
            end = time.monotonic() + 15
            while not closed.exists() and time.monotonic() < end:
                time.sleep(0.01)
            return real(pipe, data)
        with patch.object(assist.os, "write", late):
            got = ask("closed")
        self.assertEqual((got["status"], got["reason"], got["request_sent"], got["sent"], got["request_bytes"], got["written_bytes"]),
                         ("failed", "not_delivered", False, [], 0, 0))
        self.assertEqual((got["inferences"], got["uncertainty"], closed.exists()), ([], None, True))
        self.assertNotIn("may follow", json.dumps(got))

    def test_what_the_rules_found_is_told(self):
        with studio.studio(BINARY) as root:
            a = self.ask("Is the yard gate open on Sundays?", *self.allow(), root=root, **MODEL)
        sent, = self.requests()
        self.assertEqual([(o["id"], o["lines"], o["cited_by"], o["shared"]) for o in sent["origins"]],
                         [("O1", ["E1"], ["E3", "E4"], True), ("O2", ["E2"], ["E2"], False)])
        self.assertEqual([o["id"] for o in a["origins"]], ["O1", "O2"])   # the same names in both
        self.assertEqual((sent["status"], sent["gaps"], sent["basis"][0]), ("disputed", [], {"line": "E1", "path": ["E1", "E3"], "standing": "holds"}))

    def test_references_in_text(self):
        given = "What does E990 say? See E98 [[Desk book]] and https://example.test/a."
        for text, fine in (("E1 says so", True), ("E99 says so", False), ("E98 says so", False), ("e990 says so", False),
                           ("the [[Desk book]] says so", True), ("the [[Desk]] says so", False), ("at https://example.test/a, yes", True),
                           ("at https://example.test/", False), ("line #^83ee61277fb9", False), ("83ee61277fb9", False),
                           ("see _E99_", False), ("from O1", True), ("from O2", False), ("see **E1**", True), ("HTTPS://example.test/b", False), ("83EE61277FB9", False),
                           ("in org:secret.md", False), ("ftp://example.test/b", False)):
            raw = json.dumps({"inferences": [{"text": text, "cites": ["E1"], "confidence": "low"}], "uncertainty": "Some."}).encode()
            self.assertEqual(assist.judge(raw, {"E1"}, {"O1"}, given)[1], None if fine else "invented_citation", text)

    def test_bad_replies_are_refused_whole(self):
        for act, status, reason in (
                ("invented", "rejected", "invented_citation"), ("invented_in_text", "rejected", "invented_citation"),
                ("invented_link", "rejected", "invented_citation"), ("no_citation", "rejected", "no_citation"),
                ("action", "rejected", "wrong_shape"), ("certain", "rejected", "wrong_shape"), ("junk", "rejected", "not_json"),
                ("fail", "failed", "program_failed"), ("endless", "failed", "reply_too_long")):
            with self.subTest(act):
                a = self.ask("Where is the kiln key?", *self.allow(act), **MODEL)
                got = a["assistance"]
                self.assertEqual((got["status"], got["reason"], got["request_sent"]), (status, reason, True))
                self.assertEqual((got["inferences"], got["uncertainty"], a["status"]), ([], None, "current"))
                for words in ("may follow", "E99", "Secret plan", "private diagnostic", "model was here"):
                    self.assertNotIn(words, plain(a))
        self.assertEqual(len(self.requests()), 9)   # each asked once: no second try

    def test_timeout_and_cancel(self):
        begun = time.monotonic()
        a = self.ask("Where is the kiln key?", *self.allow("hang", timeout_seconds=1), **MODEL)
        self.assertEqual((a["status"], a["assistance"]["status"], a["assistance"]["reason"]), ("current", "failed", "timeout"))
        self.assertLess(time.monotonic() - begun, 20)
        with Client(self.root, *self.allow("hang")) as client:
            ident = client.start("Where is the kiln key?", **MODEL)
            end = time.monotonic() + 15
            while len(self.requests()) < 2:
                self.assertLess(time.monotonic(), end, "the second request never came")
                time.sleep(0.02)
            client.send("notifications/cancelled", {"requestId": ident})
            self.assertEqual(client.ask("Where is the kiln key?")["status"], "current")   # and no reply to the first
        time.sleep(2.5)
        self.assertFalse(Path(str(self.kept) + ".late").exists())   # what the program started ended with it

    def test_environment(self):
        os.environ["ASK_TEST_KEY"] = "x"
        self.addCleanup(os.environ.pop, "ASK_TEST_KEY")
        for names in ([], ["ASK_TEST_KEY"]):
            self.assertEqual(self.ask("kiln key", *self.allow(env=names), **MODEL)["assistance"]["status"], "answered")
            seen = json.loads(Path(str(self.kept) + ".env").read_text())
            self.assertEqual(("ASK_TEST_KEY" in seen["env"], "HOME" in seen["env"], seen["files"]), (bool(names), False, []))
        got = self.ask("kiln key", *self.allow(env=["ASK_TEST_ABSENT"]), **MODEL)["assistance"]
        self.assertEqual((got["reason"], got["request_sent"]), ("missing_environment", False))

    def test_policy(self):
        self.allow()
        assist.load(self.policy)
        good = json.loads(self.policy.read_text())
        bad = [{k: v for k, v in good.items() if k != name} for name in good]
        bad += [{**good, k: v} for k, v in (("command", ["python3"]), ("command", []), ("vaults", []), ("vaults", ["*"]), ("vaults", "org"),
                                            ("max_bytes", 0), ("max_bytes", True), ("timeout_seconds", 0), ("env", ["A=b"]), ("more", 1))]
        for text in [json.dumps(x) for x in bad] + ["", "[]", '{"vaults": ["org"], ' + json.dumps(good)[1:]]:
            self.policy.write_text(text)
            with self.assertRaises(assist.PolicyError, msg=text):
                assist.load(self.policy)
        run = subprocess.run([sys.executable, str(HERE / "server.py"), "--root", self.root, *ALICE, "--model-policy", str(self.policy)],
                             input="", capture_output=True, text=True)
        self.assertEqual(run.returncode, 2)


class Protocol(Studio):
    def test_tools(self):
        with Session(BINARY, self.root, ALICE) as server:
            tools = [t["name"] for t in server._request("tools/list", {})["tools"]]
            self.assertEqual((len(tools), "ask" in tools), (8, False))
        with Client(self.root) as client:
            client.send("tools/list", id="t")
            tool, = client.reply()["result"]["tools"]
            self.assertEqual((tool["name"], tool["annotations"]), ("ask", {"readOnlyHint": True, "openWorldHint": False}))

    def test_invalid(self):
        with Client(self.root) as client:
            for args in ({}, {"question": 1}, {"question": " "}, {"question": "What is it?"}, {"question": "key", "day": "2026-02-30"},
                         {"question": "key", "vault": "*"}, {"question": "key", "root": "/"}, {"question": "key", "use_model": "yes"},
                         {"question": "x" * 5000}, {"question": " ".join("w%d" % n for n in range(65))}):
                client.send("tools/call", {"name": "ask", "arguments": args}, id="bad")
                self.assertEqual(client.reply()["error"]["code"], -32602, args)
            client.send("tools/call", {"name": "note_append", "arguments": {}}, id="bad")
            self.assertEqual(client.reply()["error"]["code"], -32602)
            self.assertEqual(client.ask("What is it?", about="kiln key")["status"], "current")
        with subprocess.Popen([sys.executable, str(HERE / "server.py"), "--root", self.root, *ALICE], text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as raw:
            out, _ = raw.communicate('nonsense\n{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}\n', timeout=30)
        self.assertEqual([json.loads(x)["error"]["code"] for x in out.splitlines()], [-32700, -32002])

    def test_queue(self):
        with Client(self.root) as client:
            idents = [client.start("Where is the kiln key?") for _ in range(20)]
            client.send("ping", id="p")
            replies = [client.reply() for _ in range(21)]
            self.assertEqual({r["id"] for r in replies}, {*idents, "p"})
            refused = [r for r in replies if "error" in r]
            self.assertTrue(refused and all(r["error"]["code"] == -32000 for r in refused))


if __name__ == "__main__":
    unittest.main()
