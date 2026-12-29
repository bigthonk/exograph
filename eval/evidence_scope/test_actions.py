"""Can a reviewer credit one decision, without crediting every reader of the result?"""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import actions
import run

BINARY = os.environ.get("EXOGRAPH_BINARY", "exograph")
TEAM = "team/review"


@contextmanager
def session(root, caller):
    server = run.stdio(BINARY, root, caller)
    try:
        yield server
    finally:
        server.close()
        server.proc.stdout.close()


def append(server, note, category, text, before=None):
    args = dict(expected_checksum=before) if before else dict(title=note)
    return run.ask(server, "note_append", dict(
        vault="org", note=note + ".md", verbosity="detailed", **args,
        observations=[dict(category=category, text=text, date="2026-02-05",
                           provenance="stated", unsourced="garden trial")]))


class Decisions(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.enterContext(patch.dict(os.environ, clear=True, PATH=os.environ["PATH"],
                                     HOME=home.name, XDG_CONFIG_HOME=home.name))
        self.root = Path(home.name) / "root"
        (self.root / "vaults/org").mkdir(parents=True)
        self.receipt = self.root / "vaults" / TEAM / "sources/inspection.md"
        self.receipt.parent.mkdir(parents=True)
        (self.root / "exograph.toml").write_text(
            'schema = 2\norganisation = "garden"\n[people.ines]\n[people.bob]\n'
            '[people.ren]\nteams = ["review"]\n[people.alice]\n'
            '[agents.scout]\nowner = "person:alice"\n', encoding="utf-8")
        run.sync(BINARY, self.root)
        with session(self.root, ["--as", "person:ines"]) as author:
            walk = append(author, "Walk", "fact", "Water before eight.")
        self.pin = dict(vault="org", note="Walk.md", checksum=walk["checksum"],
                        line_id=walk["written"][0]["line_id"])
        self.pointer = "[[Walk#^" + self.pin["line_id"] + "]]"

        # The dispatch inventory binds each attempt to its single decision write.
        self.writes = {}
        for name in ("First", "Second", "OnlyRead", "OnlyCited"):
            with session(self.root, run.SCOUT) as scout:
                if name != "OnlyCited":
                    source = run.ask(scout, "read", dict(vault="org", note="Walk.md",
                                                         verbosity="detailed"))
                    line, = source["lines"]
                    self.assertEqual(dict(source["loc"], line_id=line["loc"]["line_id"]), self.pin)
                text = "Set timer to seven."
                if name != "OnlyRead":
                    text += " " + self.pointer
                self.writes[name] = append(scout, name, "decision", text)["write_id"]
        self.assertEqual(len({write.split(".")[0] for write in self.writes.values()}), 4)

        # A separate inspection of the timer change, followed by two snapshots.
        scope = dict(issue="17", worker="agent:scout", attempt=self.writes["First"],
                     evidence=self.pin)
        self.edit = dict(id="timer", change="pull-11", minute=4, expected="seven",
                         evidence=self.pin)
        self.check = dict(**scope, artifact="timer", revision="merge-11",
                          by="person:ren", independent=True, minute=8, observed="seven")
        self.undo = dict(self.check, revision="merge-12", reverts="merge-11",
                         minute=10, observed="absent")
        self.trial = dict(**scope, by="person:ren", independent=True, actions=[self.edit],
                          check=self.check, reversal=self.undo)
        self.nonuse = dict(self.trial, actions=[], check=None, reversal=None)

    def inspect(self, actor="ren", names=("First",)):
        with session(self.root, ["--as", "person:" + actor]) as reader:
            return [actions.inspect(reader, "17", name + ".md", self.pin) for name in names]

    def publish(self, trial):
        self.receipt.write_text("# Inspection\n\n" + json.dumps(trial) + "\n", encoding="utf-8")
        run.sync(BINARY, self.root)

    def test_controls(self):
        self.publish(self.trial)
        first, second, read, cited = self.inspect(names=self.writes)
        cases = []

        def case(label, actual, served=True, cited=True, used=None, kept=None, reversed_=None):
            cases.append((label, actual, (served, cited, used, kept, reversed_)))

        case("later reversal", first, used=True, kept=True, reversed_=True)
        case("other session", second)
        case("served only", read, cited=False)
        case("cited only", cited, served=False)

        with session(self.root, ["--as", "person:ren"]) as reader:
            decision = actions.decision(reader, "17", "First.md", self.pin)

        def grade(**changes):
            return actions.grade(decision, dict(self.trial, **changes))

        case("missing delivery", actions.grade(decision._replace(served=False), self.trial),
             served=False)
        case("missing citation", actions.grade(decision._replace(cited=False), self.trial),
             cited=False)
        case("no receipt", actions.grade(decision, None))
        case("partial inspection", grade(actions=None))
        case("confirmed non-use", actions.grade(decision, self.nonuse), used=False)
        for name, served, cited, used in [("Second", True, True, False),
                                        ("OnlyRead", True, False, False),
                                        ("OnlyCited", False, True, None)]:
            self.publish(dict(self.nonuse, attempt=self.writes[name]))
            result, = self.inspect(names=[name])
            case(name + " empty inspection", result, served=served, cited=cited, used=used)
        case("other task's non-use", grade(issue="18", actions=[]))
        case("ambiguous actions", grade(actions=[self.edit, self.edit]))
        case("same edit for another task", grade(issue="18"))
        case("other actor", grade(worker="agent:other"))
        case("self report", grade(by="agent:scout"))
        case("unverified observer", grade(independent=False))
        for field in self.pin:
            wrong = dict(self.pin, **{field: "other"})
            case("different " + field, grade(evidence=wrong))
        for key, value in dict(evidence=None, minute=1, change="pull-12", id="hose",
                               expected="nine").items():
            case("unrelated edit " + key, grade(actions=[dict(self.edit, **{key: value})]))
        case("same minute", grade(actions=[dict(self.edit, minute=3)]))
        case("attempt end", grade(actions=[dict(self.edit, minute=5)]),
             used=True, kept=True, reversed_=True)
        case("after attempt", grade(actions=[dict(self.edit, minute=6)]))
        case("no check", grade(check=None), used=True)
        case("check before edit", grade(check=dict(self.check, minute=3)), used=True)
        case("at acceptance", grade(check=dict(self.check, minute=7)),
             used=True, kept=True, reversed_=True)
        case("removed at review", grade(check=dict(self.check, observed="absent")),
             used=True, kept=False)
        for key, value in dict(revision="head-11", artifact="hose", independent=False,
                               minute=6, attempt=self.writes["Second"], observed=None).items():
            case("bad check " + key, grade(check=dict(self.check, **{key: value})), used=True)
        case("retained", grade(reversal=None), used=True, kept=True)
        case("still present", grade(reversal=dict(self.undo, observed="seven")),
             used=True, kept=True, reversed_=False)
        case("simultaneous checks", grade(check=dict(self.check, minute=10)),
             used=True, kept=True)
        case("early reversal", grade(reversal=dict(self.undo, minute=8)), used=True, kept=True)
        for key, value in dict(reverts="merge-10", minute=9, by="person:ines",
                               issue="18", revision="merge-11", observed=None).items():
            case("bad reversal " + key, grade(reversal=dict(self.undo, **{key: value})),
                 used=True, kept=True)

        negatives = [expected for _, _, expected in cases if expected[2] is not True]
        naive = sum(served and cited for served, cited, *_ in negatives)
        print(f"served plus cited as use would falsely credit {naive}/{len(negatives)}")
        for i, stage in enumerate(actions.Stages._fields):
            controls = [actual[i] for _, actual, expected in cases if expected[i] is not True]
            print(f"{stage} false attribution {controls.count(True)}/{len(controls)}")
        for label, actual, expected in cases:
            with self.subTest(label):
                self.assertEqual(actual, expected)

    def test_replacement(self):
        self.publish(self.trial)
        before, = self.inspect()
        self.assertTrue(before.used)
        with session(self.root, ["--as", "person:ines"]) as author:
            correction = append(author, "Walk", "supersedes", "After nine. " + self.pointer,
                                self.pin["checksum"])
        # The evidence edge keeps the old checksum. The mention now resolves in the new note.
        after, = self.inspect()
        self.assertEqual(after, (True, True, None, None, None))
        stale = dict(self.pin, checksum=correction["checksum"])
        new = dict(stale, line_id=correction["written"][0]["line_id"])
        # A later write actually saw the new note, but points back to its obsolete line.
        with session(self.root, run.SCOUT) as scout:
            run.ask(scout, "read", dict(vault="org", note="Walk.md", verbosity="detailed"))
            late = append(scout, "Late", "decision", "Set timer to seven. " + self.pointer)
        self.publish(dict(self.trial, evidence=stale, attempt=late["write_id"],
                          actions=[dict(self.edit, evidence=stale)]))
        with session(self.root, ["--as", "person:ren"]) as reader:
            self.assertEqual(actions.inspect(reader, "17", "First.md", new),
                             (False, False, None, None, None))
            self.assertEqual(actions.inspect(reader, "17", "Late.md", stale),
                             (True, True, None, None, None))

    def restricted(self):
        # Compare every tool reply as well as the result, excluding transport timing.
        with session(self.root, ["--as", "person:bob"]) as bob:
            replies = []
            call = bob.call

            def capture(tool, args):
                ok, body, elapsed = call(tool, args)
                replies.append((ok, body))
                return ok, body, elapsed

            with patch.object(bob, "call", capture):
                result = actions.inspect(bob, "17", "First.md", self.pin)
                run.ask(bob, "links", dict(vault=TEAM, note="sources/inspection.md"),
                        error="not_found")
                search = run.ask(bob, "search", dict(query="Inspection", scope=["notes"]))
                self.assertEqual(search["hits"], [])
            self.assertEqual(result, (True, True, None, None, None))
            return replies

    def test_hidden_activity_looks_absent(self):
        absent = self.restricted()
        self.assertEqual(self.inspect(), [(True, True, None, None, None)])
        for trial, expected in [(self.trial, (True, True, True, True, True)),
                                (self.nonuse, (True, True, False, None, None))]:
            self.publish(trial)
            self.assertEqual(self.inspect(), [expected])
            with session(self.root, ["--as", "person:ren"]) as ren:
                run.ask(ren, "links", dict(vault=TEAM, note="sources/inspection.md"))
                search = run.ask(ren, "search", dict(query="Inspection", scope=["notes"]))
                places = {(h["loc"]["vault"], h["loc"]["note"]) for h in search["hits"]}
                self.assertEqual(places, {(TEAM, "sources/inspection.md")})
            self.assertEqual(self.restricted(), absent)
            shutil.rmtree(self.root / "index")
            run.sync(BINARY, self.root)
            self.assertEqual(self.restricted(), absent)
            self.assertEqual(self.inspect(), [expected])


if __name__ == "__main__":
    unittest.main()
