"""Two recorded positions, through the same caller's stdio session."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import demo
from test_comparison import checksum, line_id
import why
from disagreement import fixtures  # why adds eval/ to the module path

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]


class Incomplete(unittest.TestCase):
    def test_cut_links_or_pin_cannot_make_a_difference(self):
        target = "code://example.test/team/lib/a.py"
        pin = target + "@" + "a" * 40
        other = target + "@" + "b" * 40
        a, b = [("org", i + ".md", line_id("[decision] Plan " + i)) for i in "ab"]

        def call(tool, args):
            if tool == "links":
                return True, dict(edges=[], more=False, cut=cut == args["note"]), 0
            if "note" in args:
                note = args["note"]
                quote = "- [decision] Plan " + note[0]
                loc = dict(vault="org", note=note, checksum=checksum(quote))
                author = dict(actor="person:alex", kind="human", chain=[], id="12345678",
                              identity_trust="local", origin="record")
                sources = [dict(target="Radio", resolved=True)] if cut == note else []
                obs = dict(loc=dict(loc, lines=[1, 1], line_id=line_id(quote[2:])),
                           author=author, provenance="stated", sources=sources,
                           anchors=[dict(anchor=pin if note == "a.md" else other)])
                return True, dict(loc=loc, text=quote, lines=[obs], truncated=False), 0
            commit = args["anchor"].split("@")[1]
            loc = dict(repo="example.test/team/lib", path="a.py", commit=commit)
            return True, dict(loc=loc, text="partial", truncated=False,
                              cut=cut == args["anchor"]), 0

        for cut in ("a.md", other):
            with self.subTest(cut=cut):
                report = why.compare(Mock(call=call), a, b)
                self.assertIn("Plan a", report)
                self.assertIn("Plan b", report)
                if cut == "a.md":
                    self.assertIn("Source links unknown", report)
                    self.assertIn("Linked reasons unknown", report)
                self.assertIn("First visible divergence  Unknown", report)
                for text in ("Unique to", "Changed revisions", "partial", "Pinned lines"):
                    self.assertNotIn(text, report)

    def test_same_reference(self):
        ref = ("org", "plan.md", "0123456789ab")
        with self.assertRaisesRegex(why.CannotInspect, "distinct"):
            why.compare(None, ref, ref)


@unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH to run the live example")
class Positions(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name) / "root"
        self.binary = os.environ["EXOGRAPH"]
        home = patch.dict(os.environ, HOME=work.name, XDG_CONFIG_HOME=work.name)
        home.start()
        self.addCleanup(home.stop)

    def sync(self):
        subprocess.run([self.binary, "sync", "--root", self.root, "--no-fetch"],
                       check=True, stdout=subprocess.DEVNULL)

    def compare(self, actor, a, b, *flags):
        def run(first, second):
            vault, note, ident = first
            return subprocess.check_output([
                sys.executable, HERE / "why.py", "--binary", self.binary, "--root", self.root,
                "--as", actor, "--vault", vault, "--note", note, "--line-id", ident,
                "--compare", *second, *flags], text=True)

        result = run(a, b)
        self.assertEqual(result, run(b, a))
        return result

    def test_alder(self):
        # The two independent claims in eval/disagreement cite different messages.
        self.root.mkdir()
        claims = fixtures.seed(self.root)["Alder"]["current"]
        self.sync()
        refs = [(c["loc"]["vault"], c["loc"]["note"], c["loc"]["line_id"]) for c in claims]
        self.assertEqual([ref[2] for ref in refs], ["ef2f9be4a739", "aba751323ff6"])  # README
        report = self.compare("person:dee", *refs)
        for claim in claims:
            self.assertIn(claim["quote"], report)
            self.assertIn(claim["author"]["actor"], report)
        self.assertIn("Unique to A  org:sources/radio.md @m1", report)
        self.assertIn("Unique to B  org:sources/radio.md @m2", report)
        self.assertIn("First visible divergence  org:sources/radio.md @m1", report)
        self.assertIn("Served revision unknown", report)
        self.assertNotIn("Shared revision", report)

        # Citing the very same message still pins no revision of the note.
        other = "[decision] Hold the ferry. #stated src:[[Radio]] @m1"
        (self.root / "vaults/org/hold.md").write_text(f"# Hold\n\n- {other}\n")
        self.sync()
        report = self.compare("person:dee", refs[0], ("org", "hold.md", line_id(other)))
        self.assertIn("Shared citation, served revision unknown  org:sources/radio.md @m1", report)
        self.assertIn("First visible divergence  Unknown", report)
        self.assertNotIn(claims[0]["source"]["checksum"], report)
        self.assertNotIn("Unique to", report)

    def test_two_pins_and_direct_reasons(self):
        subprocess.run([sys.executable, HERE.parent / "drift-review/sample.py", self.root,
                        "--binary", self.binary, "--revision", "renamed"], check=True)
        history = json.loads((PROJECT / "demo/decision/expected.json").read_text())
        old, new = (history[key]["anchor"] for key in ("decision", "correction"))
        shared = old.replace("#retry_delay", "#L1")
        unique = old.replace("#retry_delay", "#L6-L7")
        guess = old.replace("#retry_delay", "#L3")
        a = f"[decision] Retry at fixed intervals. {shared} #stated"
        b = f"[decision] Increase the delay. {shared} {unique} #stated"
        lines = [a, b, f"[reason] Predictable [[Plans#^{line_id(a)}]] {old} #stated",
                 f"[reason] Reduce load [[Plans#^{line_id(b)}]] {new} #stated",
                 f"[reason] Guess [[Plans#^{line_id(b)}]] {guess} #hunch"]
        path = self.root / "vaults/org/plans.md"
        path.write_text("# Plans\n\n" + "".join(f"- {line}\n" for line in lines))
        self.sync()
        refs = [("org", "plans.md", line_id(line)) for line in (a, b)]
        report = self.compare("person:ines", *refs, "--markdown")
        for line in lines:
            self.assertIn("    - " + line, report)
        self.assertIn("Stated reason (unverified)", report)
        self.assertIn("Guess (hunch)", report)
        self.assertNotIn("#L3", report.split("## Recorded premises")[1])
        self.assertIn("Shared revision  " + shared, report)
        self.assertIn("Changed revisions  " + old.split("@")[0], report)
        self.assertIn("Unique to ", report)
        self.assertIn("L7     return 30", report)
        self.assertIn("L14     return 30 * 2", report)
        self.assertNotIn("renamed", report)
        shutil.rmtree(self.root / "index")
        self.sync()
        self.assertEqual(report, self.compare("person:ines", *refs, "--markdown"))

        # Same immutable input, two reasons.
        lines = [f"[decision] {plan} {shared} #stated" for plan in ("Pause.", "Continue.")]
        reasons = [f"[reason] {why_text} [[Plans#^{line_id(plan)}]] #stated"
                   for plan, why_text in zip(lines, ("Budget.", "Timing."))]
        path.write_text("# Plans\n\n" + "".join(f"- {line}\n" for line in lines + reasons))
        self.sync()
        refs = [("org", "plans.md", line_id(line)) for line in lines]
        report = self.compare("person:ines", *refs)
        self.assertIn("Shared revision  " + shared, report)
        self.assertIn("First visible divergence  The stated reason records differ.", report)
        self.assertNotIn("Unique to", report)
        self.assertNotIn("Changed revisions", report)

    def test_unsourced_and_one_sided_reason(self):
        self.root.mkdir()
        demo.seed(self.binary, self.root)
        vault = self.root / "vaults/org"
        line = "[decision] Pause. #stated (unsourced - meeting)"
        other = "[decision] Continue. #stated (unsourced - meeting)"
        reason = f"[reason] Budget. [[Pause#^{line_id(line)}]] #stated"
        (vault / "a.md").write_text(f"# Pause\n\n- {line}\n")
        (vault / "b.md").write_text(f"# Next\n\n- {other}\n- {line}\n")
        self.sync()
        a = ("org", "a.md", line_id(line))
        b = ("org", "b.md", line_id(other))
        report = self.compare("person:bob", a, b)
        self.assertIn("The position lines differ.", report)
        self.assertNotIn("Incomplete comparison", report)
        (vault / "reason.md").write_text(f"# Limits\n\n- {reason}\n")
        self.sync()
        report = self.compare("person:bob", a, ("org", "b.md", line_id(line)))
        self.assertIn("Stated reason returned only for A", report)
        self.assertNotIn("None found", report)

    def test_position_and_reason_have_separate_histories(self):
        self.root.mkdir()
        demo.seed(self.binary, self.root)
        vault = self.root / "vaults/org"

        def write(note, category, text, source):
            (vault / demo.SOURCE).write_bytes(source.encode())
            with why.connect(self.binary, self.root, ["--as", "person:bob"]) as server:
                ok, _, _ = server.call("read", dict(vault="org", note=demo.SOURCE))
                self.assertTrue(ok)
                ok, body, _ = server.call("note_append", dict(
                    vault="org", note=note + ".md", title=note, observations=[dict(
                        category=category, text=text, provenance="stated", date="2026-02-06",
                        sources=[dict(title="Garden walk", at="m1")])]))
                self.assertTrue(ok, body)
                return "org", note + ".md", body["written"][0]["line_id"]

        a = write("Early", "decision", "Before seven.", demo.FIRST)
        b = write("Late", "decision", "After seven.", demo.FIRST)
        write("Light", "reason", f"Sunrise. [[Early#^{a[2]}]]", demo.SECOND)
        report = self.compare("person:bob", a, b)
        self.assertIn("Shared served revision  org:sources/walk.md @m1  " +
                      checksum(demo.FIRST), report)
        self.assertNotIn("Different served revisions", report)
        self.assertIn("Stated reason returned only for A", report)

        manual = "[decision] At dawn. #stated src:[[Garden walk]] @m1"
        (vault / "Dawn.md").write_text(f"# Dawn\n\n- {manual}\n")
        self.sync()
        write("Heat", "reason", f"Cool air. [[Dawn#^{line_id(manual)}]]", demo.SECOND)
        report = self.compare("person:bob", ("org", "Dawn.md", line_id(manual)), b)
        self.assertIn("Served revision unknown", report)
        self.assertIn("Different served revisions  org:sources/walk.md @m1", report)
        self.assertIn("A reason  " + checksum(demo.SECOND), report)
        self.assertIn("B position  " + checksum(demo.FIRST), report)

    def test_restricted_position_and_served_history(self):
        self.root.mkdir()
        line, _ = demo.seed(self.binary, self.root)
        a = ("org", "watering.md", line)
        private = "[decision] Buy balloons. #stated"
        path = self.root / "vaults/person/alice/party.md"
        path.write_text(f"# Party\n\n- {private}\n")
        b = ("person/alice", "party.md", line_id(private))
        self.sync()
        alice = self.compare("person:alice", a, b)
        self.assertIn(private, alice)
        bob = self.compare("person:bob", a, b)
        self.assertIn("Water the beds before eight.", bob)
        self.assertIn("Position unknown", bob)
        self.assertIn("First visible divergence  Unknown", bob)
        for value in (*b, private, checksum(demo.PRIVATE), "Unique", "Changed revisions"):
            self.assertNotIn(value, bob)
        path.unlink()
        self.sync()
        self.assertEqual(bob, self.compare("person:bob", a, b))

        with why.connect(self.binary, self.root, ["--as", "person:bob"]) as server:
            server.call("read", dict(vault="org", note=demo.SOURCE))
            ok, body, _ = server.call("note_append", dict(
                vault="org", note="late.md", title="Late", observations=[dict(
                    category="decision", text="Water after lunch.", provenance="stated",
                    date="2026-02-06", sources=[dict(title="Garden walk", at="m1")])]))
            self.assertTrue(ok, body)
        c = ("org", "late.md", body["written"][0]["line_id"])
        report = self.compare("person:bob", a, c)
        self.assertIn("Shared served revision  org:sources/walk.md @m1  " +
                      checksum(demo.SECOND), report)
        self.assertIn("Different served revisions  org:sources/walk.md @m1", report)
        self.assertIn(checksum(demo.FIRST), report)
        self.assertNotIn("Changed revisions", report)
        self.assertNotIn(checksum(demo.PRIVATE), report)
