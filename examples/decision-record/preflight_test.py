"""Replay the published joint updates with a new decision-record reader at each step."""

from contextlib import nullcontext, redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import preflight
import record

# Both examples have a run.py. Keep the freshness runner's imports local to its fixture.
HERE = Path(__file__).resolve().parent
with patch.object(sys, "path", [str(HERE.parents[1] / "eval/freshness"), *sys.path]), patch.dict(sys.modules):
    sys.modules.pop("run", None)
    import interleave

BINARY = record.find_binary()
USABLE = "usable"
PENDING = "pending_reapproval"
ORPHAN = "orphaned_endorsement"
MISSING = "missing_evidence"


class Preflight(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        isolated = patch.dict(os.environ, dict(PATH=os.environ["PATH"], HOME=tmp.name,
                                               GIT_CONFIG_NOSYSTEM="1"), clear=True)
        isolated.start()
        self.addCleanup(isolated.stop)
        self.root = Path(tmp.name) / "root"
        self.root.mkdir()
        interleave.seed(self.root)
        self.notes = {}

    def index_files(self):
        # Direct file changes, unlike note_append, have no acknowledgement from the indexer.
        subprocess.run([BINARY, "sync", "--root", self.root, "--no-fetch"], check=True,
                       capture_output=True, timeout=30)

    def write(self, step):
        title = interleave.WRITES[step][0]
        args = interleave.prepare(step, self.notes)
        actor = "person:" + interleave.WRITER[title]
        with record.Client(BINARY, self.root, [actor], may_write=True) as client:
            ack = client.must("note_append", **args)
        data = (self.root / "vaults/org" / args["note"]).read_bytes()
        note = interleave.Note(data, ack, self.notes.get(title), args)
        self.notes[title] = note
        return args["note"] + "#^" + note.locations[-1]["line_id"]

    def add(self, title, category, text, date="2026-12-01", **fields):
        note = title.lower() + ".md"
        obs = dict(category=category, text=text, provenance="stated", unsourced="dispatch",
                   date=date, **fields)
        with record.Client(BINARY, self.root, ["person:ana"], may_write=True) as client:
            ack = client.must("note_append", vault="org", note=note, title=title, type="project",
                              observations=[obs])
        return note + "#^" + ack["written"][0]["line_id"]

    def check(self, decision, endorsement, expected, day="2026-12-02", vault="org", actor="person:pat", chain=()):
        def vault_files():
            return {p: p.read_bytes() for p in (self.root / "vaults").rglob("*") if p.is_file()}

        before = vault_files()
        cmd = [sys.executable, str(HERE / "preflight.py"), "--root", str(self.root), "--binary", BINARY,
               "--as", actor, "--vault", vault, "--on", day,
               "--decision", decision, "--endorsement", endorsement]
        for identity in chain:
            cmd.extend(["--for", identity])
        result = subprocess.run(cmd, text=True, capture_output=True, timeout=30)
        self.assertEqual(before, vault_files())
        self.assertEqual(result.returncode, {USABLE: 0, MISSING: 3}.get(expected, 1), result)
        self.assertEqual(result.stderr, "")
        reply = json.loads(result.stdout)
        self.assertEqual(reply["status"], expected, reply)
        self.assertEqual(reply["usable"], expected == USABLE)
        return reply

    def check_injected(self, client, rule, review, day, expected):
        """Run the real argument parser and renderer with a controlled session."""
        argv = ["preflight.py", "--root", str(self.root), "--binary", BINARY, "--as", "person:pat",
                "--vault", "org", "--on", day, "--decision", rule, "--endorsement", review]
        with patch.object(record, "Client", return_value=nullcontext(client)), patch.object(sys, "argv", argv):
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(preflight.main(), {USABLE: 0, MISSING: 3}.get(expected, 1))
            self.assertEqual(json.loads(output.getvalue()),
                             dict(status=expected, usable=expected == USABLE, on=day))

    def test_withdraw_first(self):
        first, old = self.write("original"), self.write("approve")
        self.check(first, old, USABLE)
        self.write("withdraw")
        self.check(first, old, PENDING)
        second = self.write("replace")
        self.check(second, old, PENDING)
        self.check(second, self.write("endorse"), USABLE)

    def test_replace_first(self):
        first, old = self.write("original"), self.write("approve")
        self.check(first, old, USABLE)
        second = self.write("replace")
        self.check(second, old, ORPHAN)
        self.check(first, old, ORPHAN)
        self.write("withdraw")
        self.check(second, old, PENDING)
        new = self.write("endorse")
        self.check(second, new, USABLE)
        self.check(second, old, PENDING)
        self.check(first, old, USABLE, "2026-12-01")
        shutil.rmtree(self.root / "index")
        self.check(second, new, USABLE)

    def test_dismissal_is_not_usable(self):
        rule = self.add("Rule", "decision", "Alder uses gate one.")
        review = self.add("Review", "endorsed", f"Dismissed [[{rule}]]")
        self.check(rule, review, MISSING)

    def test_same_title_date_and_id_in_another_note_are_not_the_target(self):
        first = self.add("Rule", "decision", "Alder uses gate one.")
        approval = self.add("Review", "endorsed", f"Alder approved. [[{first}]]")
        # A file copy preserves the title and every line ID. The pointer names rule.md.
        vault = self.root / "vaults/org"
        shutil.copy(vault / "rule.md", vault / "copy.md")
        self.index_files()
        copy = first.replace("rule.md", "copy.md")
        self.check(first, approval, USABLE)
        self.check(copy, approval, ORPHAN)

    def test_mention_and_unresolved_pointer(self):
        rule = self.write("original")
        mention = self.add("Mention", "reason", f"Alder approved. [[{rule}]]")
        unresolved = self.add("Dangling", "endorsed", "Alder approved. [[Rule#^000000000000]]")
        self.check(rule, mention, MISSING)
        self.check(rule, unresolved, MISSING)

    def test_usage_errors(self):
        rule, review = self.write("original"), self.write("approve")
        cmd = [sys.executable, str(HERE / "preflight.py"), "--root", self.root.name, "--binary", BINARY,
               "--as", "person:pat", "--vault", "org", "--on", "2026-12-02",
               "--decision", rule, "--endorsement", review]
        # Prove this exact executable, relative root and identity work before varying one argument.
        options = dict(cwd=self.root.parent, text=True, capture_output=True, timeout=30)
        self.assertEqual(subprocess.run(cmd, **options).returncode, 0)
        for option, value in [("--decision", "rule.md#^bad"), ("--on", "2026-12-1"),
                              ("--on", "2026-02-30"), ("--binary", str(self.root / "missing")),
                              ("--as", "person:unknown")]:
            with self.subTest(value=value):
                changed = cmd.copy()
                changed[cmd.index(option) + 1] = value
                result = subprocess.run(changed, **options)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn(option, result.stderr)

    def test_backdating_a_second_correction_does_not_move_the_first(self):
        rule = self.write("original")
        review = self.write("approve")
        future = self.add("Next", "supersedes", f"Alder uses gate two. [[{rule}]]",
                          effective_from="2026-12-10")
        self.add("Last", "supersedes", f"Alder uses gate three. [[{future}]]", date="2026-12-02")
        self.check(rule, review, USABLE, "2026-12-05")
        self.check(rule, review, ORPHAN, "2026-12-10")

    def test_correction_with_only_a_stamp(self):
        rule, review = self.write("original"), self.write("approve")
        with (self.root / "vaults/org/rule.md").open("a") as note:
            note.write(f"- [supersedes] Gate two. [[{rule}]] #stated (by:ana 2026-12-02) "
                       "(unsourced - owner fiat, dispatch)\n")
        self.index_files()
        self.check(rule, review, USABLE, "2026-12-01")
        self.check(rule, review, ORPHAN, "2026-12-02")

    def test_compact_validity_in_replies(self):
        rule, review = self.write("original"), self.write("approve")
        with record.Client(BINARY, self.root, ["person:pat"]) as client:
            ask = client.must

            def reply(tool, **args):
                body = ask(tool, **args)
                if tool == "read":
                    body["lines"][0]["valid"] = {"from": "2026-12", "to": "2027"}
                return body

            client.must = reply
            for day, expected in [("2026-12-02", USABLE), ("2027-01-01", PENDING)]:
                reader = preflight.Reader(client, "org", preflight.day(day))
                self.assertEqual(reader.check(preflight.reference(rule), preflight.reference(review)), expected)
                self.check_injected(client, rule, review, day, expected)

    def test_inferred_approval(self):
        rule = self.write("original")
        obs = dict(category="endorsed", text=f"Alder approved. [[{rule}]]", provenance="inferred",
                   date="2026-12-01", sources=[dict(title="Dispatch", at="m1")])
        with record.Client(BINARY, self.root, ["person:ben"], may_write=True) as client:
            ack = client.must("note_append", vault="org", note="review.md", title="Review",
                              type="project", observations=[obs])
        self.check(rule, "review.md#^" + ack["written"][0]["line_id"], MISSING)

    def test_year_and_month_boundaries_in_a_chain(self):
        first = self.add("Rule", "decision", "Alder uses gate one.", date="2026")
        second = self.add("Next", "supersedes", f"Alder uses gate two. [[{first}]]", date="2026-11")
        third = self.add("Last", "supersedes", f"Alder uses gate three. [[{second}]]", date="2026-12")
        old = self.add("Review", "endorsed", f"Alder approved. [[{first}]]", date="2026")
        new = self.add("Approval", "endorsed", f"Alder approved. [[{third}]]",
                       effective_from="2026-12", effective_to="2027")
        self.check(first, old, USABLE, "2026-10-31")
        self.check(first, old, ORPHAN, "2026-11-01")
        self.check(third, new, PENDING, "2026-11-30")
        self.check(third, new, USABLE, "2026-12-01")
        self.check(third, new, PENDING, "2027-01-01")

    def test_periods_include_the_start_and_exclude_the_end(self):
        rule = self.add("Rule", "decision", "Alder uses gate one.",
                        effective_from="2026-12-03", effective_to="2026-12-05")
        review = self.add("Review", "endorsed", f"Alder approved. [[{rule}]]",
                          effective_from="2026-12-02", effective_to="2026-12-06")
        for day, result in enumerate([PENDING, ORPHAN, USABLE, USABLE, ORPHAN, PENDING], 1):
            self.check(rule, review, result, f"2026-12-{day:02}")

    def test_corrections_in_other_notes_while_explicit_periods_are_open(self):
        period = dict(effective_from="2026-12-01", effective_to="2026-12-31")
        rule = self.add("Rule", "decision", "Alder uses gate one.", **period)
        review = self.add("Review", "endorsed", f"Alder approved. [[{rule}]]", **period)
        new = self.add("Update", "supersedes", f"Alder uses gate two. [[{rule}]]",
                       effective_from="2026-12-02")
        self.add("Withdrawal", "supersedes", f"Alder approval withdrawn. [[{review}]]",
                 effective_from="2026-12-03")
        self.check(rule, review, USABLE, "2026-12-01")
        self.check(rule, review, ORPHAN)
        self.check(new, review, ORPHAN)
        self.check(new, review, PENDING, "2026-12-03")
        self.check(new, self.add("Approval", "endorsed", f"Alder approved. [[{new}]]"), USABLE)

    def test_hidden_and_absent_are_indistinguishable(self):
        first, old = self.write("original"), self.write("approve")
        private = self.root / "vaults/person/ana"
        private.mkdir(parents=True, exist_ok=True)
        for note in ("rule.md", "review.md"):
            shutil.copy(self.root / "vaults/org" / note, private)
        self.index_files()
        self.check(first, old, USABLE, vault="person/ana", actor="person:ana")
        hidden = self.check(first, old, MISSING, vault="person/ana")
        absent = self.check(first, "missing.md#^000000000000", MISSING)
        self.assertEqual(hidden, absent)
        self.assertNotIn("Alder", json.dumps(hidden))

    def test_forwarded_chain_keeps_the_intermediate_ceiling(self):
        with (self.root / "exograph.toml").open("a") as config:
            config.write('[agents.first]\nowner = "person:pat"\nceiling = ["person"]\n'
                         '[agents.last]\nowner = "person:pat"\n')
        rule, review = self.write("original"), self.write("approve")
        self.check(rule, review, USABLE, actor="agent:last", chain=["person:pat"])
        self.check(rule, review, MISSING, actor="agent:last", chain=["person:pat", "agent:first"])

    def test_non_decision_history_and_fork(self):
        fact = self.add("Fact", "fact", "Alder uses gate one.")
        correction = self.add("Update", "supersedes", f"Alder uses gate two. [[{fact}]]")
        approval = self.add("Review", "endorsed", f"Alder approved. [[{correction}]]")
        self.check(correction, approval, MISSING)
        rule = self.write("original")
        new = self.write("replace")
        self.add("Fork", "supersedes", f"Alder uses gate three. [[{rule}]]")
        self.check(new, self.add("Another", "endorsed", f"Alder approved. [[{new}]]"), MISSING)

    def test_partial_and_changing_answers_are_not_negative_results(self):
        rule, review = self.write("original"), self.write("approve")
        for problem in ("partial", "wrong checksum", "changed"):
            with self.subTest(problem=problem), record.Client(BINARY, self.root, ["person:pat"]) as client:
                ask = client.must
                reads = 0

                def reply(tool, **args):
                    nonlocal reads
                    body = ask(tool, **args)
                    if tool == "links" and args["note"] == "review.md":
                        if problem == "partial":
                            body["more"] = True
                        if problem == "wrong checksum":
                            body["edges"][0]["to"]["checksum"] = "other"
                    if tool == "read" and args["note"] == "rule.md":
                        reads += 1
                        if problem == "changed" and reads == 2:
                            body["loc"]["checksum"] = "other"
                    return body

                client.must = reply
                reader = preflight.Reader(client, "org", preflight.day("2026-12-02"))
                with self.assertRaises(record.Stop):
                    reader.check(preflight.reference(rule), preflight.reference(review))
                reads = 0
                self.check_injected(client, rule, review, "2026-12-02", MISSING)
                self.assertEqual({call["tool"] for call in client.log}, {"read", "links"})


if __name__ == "__main__":
    unittest.main()
