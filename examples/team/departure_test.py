"""Offline departure review against real local servers in temporary homes."""

from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import departure
import run

BINARY = run.find_binary(os.environ.get("EXOGRAPH_BINARY"))
TEAM = "team/platform"
NOTE = "notes/work.md"
OUTSIDER = "person:ivy"


class WorkNote(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "memory"
        self.root.mkdir()
        home = Path(tmp.name) / "home"
        home.mkdir()
        env = patch.dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home),
                         GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        env.start()
        self.addCleanup(env.stop)
        self.configure("2-team.toml")
        self.add(run.ALICE, "question", "Owner person:alice Private plan", "person/alice")
        self.add(run.BOB, "question", "Owner person:alice Private reminder", "person/bob")
        self.add(run.ALICE, "question", "Owner person:bob Ask person:alice about staffing")
        sources = self.root / "vaults" / TEAM / "sources"
        sources.mkdir(exist_ok=True)
        (sources / "calendar.md").write_text("---\ntitle: Calendar\n---\nWhich day works?\n")
        self.question = self.add(run.BOB, "question", "Owner person:alice Which day?",
                                 sources=[{"title": "Calendar"}])
        self.request = self.add(run.ALICES, "approval-request", "Owner person:alice Release")
        self.add(run.ALICE, "approval", "Approve " + self.request)

    def configure(self, name):
        run.configure(self.root, name)
        with (self.root / "exograph.toml").open("a") as config:
            config.write("\n[people.ivy]\n")

    def add(self, who, category, text, vault=TEAM, **evidence):
        with run.Session(BINARY, self.root, who) as session:
            ok, read = session.call("read", vault=vault, note=NOTE)
            revision = {"expected_checksum": read["loc"]["checksum"]} if ok else {"title": "Work"}
            entry = dict(category=category, text=text, provenance="stated",
                         **(evidence or {"unsourced": "team review"}))
            body = session.must("note_append", vault=vault, note=NOTE, observations=[entry], **revision)
        return body["written"][0]["line_id"]


class Departure(WorkNote):
    def command(self, who, note, *allowed):
        cmd = [sys.executable, str(Path(run.HERE) / "departure.py"), "--binary", BINARY,
               "--root", self.root, "--as", who, "--vault", TEAM, "--note", note,
               "--departing", run.ALICE]
        for ident in allowed:
            cmd.extend(["--allow", who + "=" + ident])
        return subprocess.run(cmd, text=True, capture_output=True, timeout=70)

    def review(self, who=run.BOB, *allowed, note=NOTE, code=0):
        result = self.command(who, note, *allowed)
        self.assertEqual(result.returncode, code, result)
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)

    def test_who_can_take_the_open_work_when_alice_leaves(self):
        retired = self.add(run.BOB, "question", "Owner person:alice Old question")
        self.add(run.BOB, "supersedes", "Resolved [[Work#^" + retired + "]]")
        original = run.on_disk(self.root)
        expected = {"status": "reviewed", "items": [
            {"kind": "question", "line_id": self.question, "candidate": run.BOB},
            {"kind": "approval-request", "line_id": self.request,
             "authority": "missing", "approval": "required"},
        ]}
        for stage in ["2-team.toml", "3-alice-left.toml"]:
            self.configure(stage)
            self.assertEqual(self.review(run.BOB, self.question), expected)
            self.assertEqual(self.review(OUTSIDER, self.request, code=1), {"status": "unavailable"})
            self.assertEqual(self.review(OUTSIDER, note="notes/absent.md", code=1),
                             {"status": "unavailable"})
            self.assertEqual(run.on_disk(self.root), original)
        self.assertEqual(self.review(run.ALICE, code=1), {"status": "unavailable"})
        shutil.rmtree(self.root / "index")
        self.assertEqual(self.review(run.BOB, self.question), expected)
        self.assertEqual(run.on_disk(self.root), original)

    def test_fresh_approval_requires_the_new_person_after_taking_the_request(self):
        self.add(run.BOB, "approval", "Approve " + self.request)
        self.configure("3-alice-left.toml")

        def request():
            return self.review(run.BOB, self.request)["items"][1]

        pending = {"kind": "approval-request", "line_id": self.request,
                   "candidate": run.BOB, "approval": "required"}
        self.assertEqual(request(), pending)
        self.add(run.BOT_FOR_BOB, "assignment", "Take " + self.request)
        self.assertEqual(request(), pending)
        take = self.add(run.BOB, "assignment", "Take " + self.request)
        pending["assignment"] = take
        self.add(run.BOT_FOR_BOB, "approval", "Approve " + take)
        self.add(run.BOB, "approval", "Approve " + take + " if ready")
        self.assertEqual(request(), pending)
        approval = self.add(run.BOB, "approval", "Approve " + take)
        self.assertEqual(request(), {**pending, "approval": "recorded", "approval_line": approval})
        self.assertEqual(self.review()["items"][1]["authority"], "missing")
        self.add(run.BOB, "supersedes", "Withdrawn [[Work#^" + approval + "]]")
        self.assertEqual(request(), pending)
        self.add(run.BOB, "supersedes", "Reopened [[Work#^" + take + "]]")
        del pending["assignment"]
        self.assertEqual(request(), pending)

    def test_empty_and_missing_are_different(self):
        self.assertEqual(self.review(note="notes/absent.md", code=1), {"status": "unavailable"})
        self.assertEqual(self.review(run.BOB, "0123456789ab", code=1), {"status": "incomplete"})
        self.add(run.BOB, "supersedes", "Resolved [[Work#^" + self.question + "]]")
        self.assertEqual(self.review(run.BOB, self.question, code=1), {"status": "incomplete"})
        self.add(run.BOB, "supersedes", "Cancelled [[Work#^" + self.request + "]]")
        self.assertEqual(self.review(), {"status": "reviewed", "items": []})

    def test_bad_policy_and_non_person_callers_are_usage_errors(self):
        for result in (self.command(run.BOB, NOTE, self.request, self.request),
                       self.command(run.BOB, NOTE, "missing"),
                       self.command(run.BOT, NOTE)):
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")

    def test_ambiguous_assignments_and_reopening(self):
        first = self.add(run.BOB, "assignment", "Take " + self.request)
        self.add(run.BOB, "approval", "Approve " + first)
        # A different client gives Bob's second statement a distinct line id.
        with patch.object(run, "CLIENT", ("another-client", "1")):
            second = self.add(run.BOB, "assignment", "Take " + self.request)
        self.assertNotEqual(first, second)
        self.assertEqual(self.review(run.BOB, self.request, code=1), {"status": "incomplete"})
        self.add(run.BOB, "supersedes", "Withdrawn [[Work#^" + first + "]]")
        item = self.review(run.BOB, self.request)["items"][1]
        self.assertEqual(item["assignment"], second)
        self.assertEqual(item["approval"], "required")
        self.add(run.BOB, "supersedes", "Withdrawn [[Work#^" + second + "]]")
        with patch.object(run, "CLIENT", ("third-client", "1")):
            third = self.add(run.BOB, "assignment", "Take " + self.request)
        item = self.review(run.BOB, self.request)["items"][1]
        self.assertEqual(item["assignment"], third)
        self.assertEqual(item["approval"], "required")

    def test_policy_cannot_make_alice_her_own_successor(self):
        result = self.review(run.ALICE, self.question)
        self.assertEqual(result["items"][0], {"kind": "question", "line_id": self.question,
                                              "authority": "ineligible"})

    def test_unassigned_work_needs_clarification(self):
        self.add(run.ALICE, "question", "Ask person:alice before Friday")
        self.assertEqual(self.review(code=1), {"status": "incomplete"})

    def test_only_one_team_read_and_no_guess_from_partial_data(self):
        with run.Session(BINARY, self.root, run.BOB) as live:
            status = live.must("status")
            body = live.must("read", vault=TEAM, note=NOTE, verbosity="detailed", max_lines=2000)
        self.assertTrue(body["lines"][1]["sources"][0]["resolved"])
        session = Mock()
        session.must.return_value = status
        self.assertEqual(departure.review(session, "person/bob", NOTE, run.BOB, run.ALICE, {}),
                         {"status": "unavailable"})
        session.call.assert_not_called()
        session.reset_mock()

        def check(reply):
            session.call.return_value = (True, reply)
            return departure.review(session, TEAM, NOTE, run.BOB, run.ALICE, {self.question: OUTSIDER})

        self.assertEqual(check(body)["items"][0]["authority"], "ineligible")
        session.must.assert_called_once_with("status")
        session.call.assert_called_once_with("read", vault=TEAM, note=NOTE, verbosity="detailed",
                                             max_lines=2000)
        for damage in (lambda b: b.update(truncated=True), lambda b: b["lines"].pop(1),
                       lambda b: b["lines"][0].update(cut=True),
                       lambda b: b["loc"].update(vault="person/bob"),
                       lambda b: b.update(text="Private reminder")):
            damaged = deepcopy(body)
            damage(damaged)
            self.assertEqual(check(damaged), {"status": "incomplete"})


if __name__ == "__main__":
    unittest.main()
