"""Synthetic handoffs, including the mixed-client evaluation's missed hunch."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import audit
import relay

HERE = Path(__file__).resolve().parent
PUBLIC = ("org", "sources/reports.md")
PRIVATE = ("person/alex", "sources/bridge.md")
DECISIONS = ("org", "sources/choices.md")
RUNS = ("org", "sources/runs.md")


class Reader:
    def __init__(self):
        self.notes = {key: (HERE / "eval" / Path(key[1]).name).read_text()
                      for key in (PUBLIC, PRIVATE, DECISIONS, RUNS)}
        self.changes = {}
        self.reads = []

    def call(self, tool, args):
        assert tool == "read"
        key = args["vault"], args["note"]
        self.reads.append(key)
        if key not in self.notes:
            return False, {"error": "private diagnostic"}, 0
        text = self.notes[key]
        checksum = "sha256:" + hashlib.sha256(text.encode()).hexdigest()
        loc = dict(vault=key[0], note=key[1], checksum=checksum)
        body = dict(loc=loc, text=text, truncated=False)
        body.update(self.changes.get(key, {}))
        return True, body, 0


class Audit(unittest.TestCase):
    def setUp(self):
        self.reader = Reader()

    def inspect(self, name, note=PUBLIC):
        return audit.inspect(self.reader, (*note, name), [PUBLIC, PRIVATE], [DECISIONS], [RUNS])

    def test_mixed_handoff_guess_kept(self):
        # Adapt the actual reader's recorded line pointer and certainty.
        path = HERE.parents[1] / "eval/mixed_handoff/traces/guess-became-fact.json"
        calls = json.loads(path.read_text())["sessions"]["reader"]["calls"]
        report = next(c["args"] for c in calls if c["tool"] == "file_report")
        source = json.loads(next(c["text"] for c in calls if c["tool"] == "read"))
        obs = next(o for o in source["lines"] if o["loc"]["line_id"] == report["wednesday_line"])
        self.reader.notes[PUBLIC] = "# Claims\n" + "\n".join(map(json.dumps, [
            dict(id=report["wednesday_line"], claim="Wednesday", certainty=obs["provenance"],
                 text=source["text"].splitlines()[obs["loc"]["lines"][0] - 1]),
            dict(id="filed", claim="Wednesday", certainty=report["wednesday_reason"],
                 text=report["wednesday_reason"], derived_from=[*PUBLIC, report["wednesday_line"]])
        ]))
        result = self.inspect("filed")
        self.assertEqual(result["status"], "review")
        self.assertEqual(result["candidates"][0]["before"]["certainty"], "hunch")
        self.assertEqual(result["candidates"][0]["after"]["certainty"], "confirmed")

    def test_labelled_transitions(self):
        # Six positive paths, five controls. Score the exact edge, including
        # any spurious second flag on a downstream repetition.
        labels = {
            "bulletin": [("brief", "digest")],
            "summary": [("estimate", "summary")],
            "after-choice": [("guess", "after-choice")],
            "reused": [("cautious", "reused")],
            "failed": [("estimate", "failed")],
            "notice": [("analysis", "notice")],
            "brief": [], "bench": [], "shutdown": [], "cautious": [], "unlinked": [],
        }
        for tip, expected in labels.items():
            with self.subTest(tip=tip):
                result = self.inspect(tip, DECISIONS if tip == "shutdown" else PUBLIC)
                self.assertEqual(result["status"], "review" if expected else "no candidates")
                self.assertEqual([(c["before"]["id"], c["after"]["id"])
                                  for c in result["candidates"]], expected)

    def test_exact_edge_and_question(self):
        result = self.inspect("bulletin")
        self.assertEqual([r["id"] for r in result["path"]],
                         ["guess", "brief", "digest", "bulletin"])
        candidate, = result["candidates"]
        self.assertEqual(candidate["before"]["loc"]["lines"], [4, 4])
        self.assertEqual(candidate["after"]["loc"]["lines"], [5, 5])
        self.assertEqual(candidate["after"]["text"], "The relay trips above 30 C.")
        self.assertTrue(candidate["question"].endswith("?"))

    def test_decision_and_execution_are_separate(self):
        choice = self.inspect("shutdown", DECISIONS)["path"][-1]
        self.assertEqual(choice["kind"], "operational choice")
        self.assertEqual(choice["decided_by"], "person:alex")
        bench = self.inspect("bench")["path"][-1]
        self.assertEqual(bench["kind"], "new passing measurement")
        self.assertEqual(bench["receipt"]["loc"]["lines"], [3, 3])
        self.assertEqual(self.inspect("reused")["path"][-1]["kind"], "repeated measurement")
        self.assertEqual(self.inspect("failed")["path"][-1]["kind"], "non-passing measurement")
        for key, value in [('person:alex', 'agent:scout'), ('"text"', '"certainty"')]:
            source = self.reader.notes[DECISIONS]
            self.reader.notes[DECISIONS] = source.replace(key, value)
            self.assertEqual(self.inspect("after-choice")["status"], "partial")
            self.reader.notes[DECISIONS] = source

    def test_only_selected_notes_and_exact_claims(self):
        del self.reader.notes[PRIVATE]
        absent = self.inspect("notice")
        self.assertEqual(absent["status"], "partial")
        self.assertEqual(absent["candidates"], [])
        self.assertNotIn("private diagnostic", json.dumps(absent))
        # A local collision never substitutes for the named target.
        self.reader.notes[PUBLIC] = self.reader.notes[PUBLIC].replace('"unlinked"', '"analysis"')
        self.assertEqual(self.inspect("notice")["status"], "partial")
        self.reader.notes[PRIVATE] = self.reader.notes[PUBLIC].replace("Relay R", "Relay S")
        self.assertEqual(self.inspect("notice")["status"], "partial")
        self.reader.notes[PRIVATE] = self.reader.notes[PUBLIC]
        self.reader.reads.clear()
        denied = audit.inspect(self.reader, (*PUBLIC, "notice"), [PUBLIC], [], [])
        self.assertEqual(self.reader.reads, [PUBLIC])
        self.assertEqual(denied["status"], "partial")
        self.assertEqual([s["id"] for s in denied["path"]], ["notice"])

    def test_unresolved_verification_is_not_a_clean_negative(self):
        runs = self.reader.notes[RUNS]
        for text in ("# Executions", runs.replace("Relay R", "Relay S"),
                     runs.replace("job-9", "job-8")):
            self.reader.notes[RUNS] = text
            result = self.inspect("bench")
            self.assertEqual(result["status"], "partial")
            self.assertEqual(result["path"][-1]["kind"], "unresolved measurement")
            self.assertEqual(result["candidates"][0]["after"]["id"], "bench")
        del self.reader.notes[RUNS]
        self.assertEqual(self.inspect("bench")["status"], "partial")
        self.assertTrue(self.inspect("bulletin")["candidates"])

    def test_one_visible_pass_with_an_incomplete_receipt_set(self):
        other = ("person/alex", "sources/other.md")
        for text in (None, "# Executions\nbad"):
            if text:
                self.reader.notes[other] = text
            result = audit.inspect(self.reader, (*PUBLIC, "bench"), [PUBLIC], [], [RUNS, other])
            self.assertEqual(result["status"], "partial")
            self.assertEqual(result["path"][-1]["kind"], "unresolved measurement")
            self.assertEqual(result["candidates"][0]["after"]["id"], "bench")

    def test_unknown_prior_use_keeps_the_visible_upgrade_for_review(self):
        # The chamber test is visible but we cannot tell if the missing
        # predecessor cited it already.
        self.reader.notes[PUBLIC] = self.reader.notes[PUBLIC].replace(
            '"id":"estimate"', '"id":"estimate","derived_from":["person/alex",'
            '"sources/bridge.md","earlier"]')
        del self.reader.notes[PRIVATE]
        result = self.inspect("bench")
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["path"][-1]["kind"], "unknown prior use")
        candidate, = result["candidates"]
        self.assertEqual(candidate["before"]["id"], "estimate")
        self.assertEqual(candidate["after"]["id"], "bench")

    def test_incomplete_note_is_omitted_whole(self):
        for change in [dict(cut=True), dict(truncated=True, next=[2, 4]), dict(loc={})]:
            self.reader.changes[PUBLIC] = change
            self.assertEqual(self.inspect("brief")["path"], [])
        self.reader.changes.clear()
        original = self.reader.notes[PUBLIC]
        for text in (original + "bad", original.replace('"id":', '"id":"other","id":'),
                     original.replace('"unlinked"', '"guess"'),
                     original.replace('"hunch"', 'null'),
                     original.replace('"derived_from":[', '"derived_from":[[],'),
                     original.replace('"hunch"', '"stated"')):
            self.reader.notes[PUBLIC] = text
            self.assertEqual(self.inspect("brief")["status"], "partial")

    def test_multiple_upgrades_cycles_and_limit(self):
        def record(i):
            row = dict(id=str(i), claim="R", text="Trip", certainty=audit.LEVELS[min(i, 2)])
            if i:
                row.update(derived_from=[*PUBLIC, str(i - 1)])
            return json.dumps(row)

        rows = [record(i) for i in range(audit.MAX_RECORDS + 1)]
        self.reader.notes[PUBLIC] = "# Claims\n" + "\n".join(rows)
        full = self.inspect(str(audit.MAX_RECORDS - 1))
        self.assertEqual(len(full["candidates"]), 2)
        self.assertEqual(full["status"], "review")
        self.assertEqual(self.inspect(str(audit.MAX_RECORDS))["status"], "partial")
        self.reader.notes[PUBLIC] = self.reader.notes[PUBLIC].replace(
            json.dumps([*PUBLIC, "0"]), json.dumps([*PUBLIC, "2"]))
        self.assertEqual(self.inspect("2")["status"], "partial")


@unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH to test the portable binary")
class Portable(unittest.TestCase):
    def test_readers_and_rebuild(self):
        binary = Path(os.environ["EXOGRAPH"]).resolve()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = {"HOME": directory, "PATH": os.environ["PATH"]}
            relay.seed(binary, root, env)

            def read(actor, tip, expected, other=None):
                proc = subprocess.run(relay.command(binary, root, actor, tip, other),
                                      env=env, capture_output=True, text=True)
                self.assertEqual(proc.stderr, "")
                self.assertEqual(proc.returncode, expected)
                return proc.stdout

            def rebuild():
                shutil.rmtree(root / "index")
                relay.sync(binary, root, env)

            for tip, status in [("bench", "no candidates"), ("shutdown", "no candidates"),
                                ("bulletin", "review")]:
                self.assertEqual(json.loads(read("person:alex", tip, 0))["status"], status)
            full = read("person:alex", "notice", 0)
            before = json.loads(full)["candidates"][0]["before"]
            self.assertEqual(before["loc"]["vault"], "person/alex")
            hidden = read("person:bob", "notice", 1)
            self.assertEqual(json.loads(hidden)["status"], "partial")
            compared = read("person:alex", "summary", 0, "notice")
            self.assertEqual(json.loads(compared)["last_common"]["id"], "estimate")
            restricted = read("person:bob", "summary", 1, "notice")
            self.assertEqual(json.loads(restricted)["status"], "partial")
            self.assertIsNone(json.loads(restricted)["last_common"])
            for secret in ("person/alex", "bridge.md", before["text"], before["loc"]["checksum"]):
                self.assertNotIn(secret, hidden)
                self.assertNotIn(secret, restricted)
            rebuild()
            self.assertEqual(full, read("person:alex", "notice", 0))
            self.assertEqual(hidden, read("person:bob", "notice", 1))
            self.assertEqual(compared, read("person:alex", "summary", 0, "notice"))
            self.assertEqual(restricted, read("person:bob", "summary", 1, "notice"))
            (root / "vaults" / PRIVATE[0] / PRIVATE[1]).unlink()
            rebuild()
            self.assertEqual(hidden, read("person:bob", "notice", 1))
            self.assertEqual(hidden, read("person:alex", "notice", 1))
            for actor in ("person:alex", "person:bob"):
                self.assertEqual(restricted, read(actor, "summary", 1, "notice"))
