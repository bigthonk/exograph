"""The continuity lift question through two choices and one scoped reader."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import demo
from test_comparison import checksum, line_id
import why

HERE = Path(__file__).resolve().parent


class Budget(unittest.TestCase):
    def test_requires_compare_and_a_finite_budget(self):
        cmd = [sys.executable, HERE / "why.py", "--root", "unused", "--as", "person:bob",
               "--vault", "org", "--note", "a.md", "--line-id", "a" * 12, "--trace-calls"]
        for flags in (["3"], ["0", "--compare", "org", "b.md", "b" * 12],
                      ["513", "--compare", "org", "b.md", "b" * 12]):
            result = subprocess.run(cmd + flags, capture_output=True, text=True)
            self.assertEqual(result.returncode, 2)
            self.assertIn("--trace-calls", result.stderr)


@unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH to run the live example")
class Paths(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name) / "root"
        self.root.mkdir()
        self.binary = os.environ["EXOGRAPH"]
        home = patch.dict(os.environ, HOME=work.name, XDG_CONFIG_HOME=work.name)
        home.start()
        self.addCleanup(home.stop)
        (self.root / "exograph.toml").write_text(
            'schema = 2\norganisation = "city"\n[people.alice]\n[people.bob]\n')
        self.org = self.root / "vaults/org"
        (self.org / "sources").mkdir(parents=True)
        self.notice = "# Notice\n\nCity Lifts announced the closure.\n"
        (self.org / "sources/notice.md").write_text(self.notice)

    def write(self, name, title, line, vault="org"):
        path = self.root / "vaults" / vault / (name + ".md")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# {title}\n\n- {line}\n")
        return vault, path.name, line_id(line)

    def sync(self):
        subprocess.run([self.binary, "sync", "--root", self.root, "--no-fetch"],
                       check=True, stdout=subprocess.DEVNULL)

    def compare(self, a, b, *flags, actor="person:bob"):
        def run(first, second):
            return subprocess.check_output([
                sys.executable, HERE / "why.py", "--binary", self.binary, "--root", self.root,
                "--as", actor, "--vault", first[0], "--note", first[1], "--line-id", first[2],
                "--compare", *second, *flags], text=True)

        result = run(a, b)
        self.assertEqual(result, run(b, a))
        return result

    def test_lift(self):
        # The Digest and Paper relay the same notice. Scout repeats Digest.
        a = self.write("a", "Bus diversion",
                       "[decision] Move the stop. #stated src:[[Scout]] src:[[Digest]]")
        b = self.write("b", "Staffing",
                       "[decision] Send a porter. #stated src:[[Paper]]")
        self.write("scout", "Scout", "[status] Lift closed. #stated src:[[Digest]]")
        self.write("digest", "Digest", "[status] Lift closed. #stated src:[[Notice]]")
        self.write("paper", "Paper", "[status] Lift closed today. #stated src:[[Notice]]")
        self.sync()
        self.assertNotIn("sources/notice.md", self.compare(a, b))
        flags = ("--trace-calls", "64", "--markdown")
        report = self.compare(a, b, *flags)
        trace = report.split("## Evidence paths")[1]
        self.assertEqual(trace.count("Shared current source"), 1)
        self.assertNotIn("Possible copy", trace)
        self.assertIn("org:sources/notice.md  " + checksum(self.notice), trace)
        self.assertIn(f"A  org:a.md#^{a[2]}", trace)
        self.assertIn(f"B  org:b.md#^{b[2]}", trace)
        self.assertIn("src  org:digest.md#^", trace)
        self.assertIn("src  org:paper.md#^", trace)
        self.assertIn("- [status] Lift closed today. #stated src:[[Notice]]", trace)
        self.assertNotIn("scout.md", trace)
        self.assertIn("Tool calls  15/64", trace)
        self.assertNotIn("Unresolved", trace)
        shutil.rmtree(self.root / "index")
        self.sync()
        self.assertEqual(report, self.compare(a, b, *flags))

        # A real call boundary, including both direct inspections.
        for limit in (1, 7, 11):
            with why.connect(self.binary, self.root, ["--as", "person:bob"]) as server:
                short = why.compare(server, b, a, trace_calls=limit)
                self.assertEqual(server.calls, limit)
                self.assertIn("Call budget exhausted", short)
                self.assertIn("Unresolved", short)
                self.assertNotIn("No shared", short)
                self.assertNotIn("Source target unknown", short)
                self.assertNotIn("Position unknown", short)
        exact = self.compare(a, b, "--trace-calls", "15", "--markdown")
        self.assertEqual(report.replace("15/64", "15/15"), exact)
        with why.connect(self.binary, self.root, ["--as", "person:bob"]) as server:
            with patch.object(why, "LINK_LIMIT", 1):
                paged = why.compare(server, a, b, trace_calls=15)
            self.assertEqual(server.calls, 15)
            self.assertIn("Call budget exhausted", paged)
            self.assertNotIn("No shared", paged)

    def test_same_document_different_markers(self):
        a = self.write("a", "Bus diversion", "[decision] Move it. #stated src:[[Digest]]")
        b = self.write("b", "Staffing", "[decision] Send help. #stated src:[[Paper]]")
        self.write("digest", "Digest", "[status] Closed. #stated src:[[Notice]] @m1")
        self.write("paper", "Paper", "[status] Open. #stated src:[[Notice]] @m2")
        self.sync()
        report = self.compare(a, b, "--trace-calls", "32")
        self.assertNotIn("Shared current source", report)
        self.assertNotIn("Possible copy", report)
        self.assertIn("No shared", report)
        b = self.write("b", "Staffing", "[decision] Send help. #stated (unsourced - meeting)")
        self.sync()
        report = self.compare(a, b, "--trace-calls", "32")
        self.assertIn("Unresolved B  no recorded origin", report)
        self.assertNotIn("No shared", report)

    def test_code_pins_on_two_intermediates(self):
        self.root = self.root.parent / "juniper"
        subprocess.run([sys.executable, HERE.parent / "drift-review/sample.py", self.root,
                        "--binary", self.binary, "--revision", "renamed"], check=True)
        history = json.loads((HERE.parents[1] / "demo/decision/expected.json").read_text())
        old, new = (history[key]["anchor"] for key in ("decision", "correction"))
        a = self.write("a", "Pager", "[decision] Wait. #stated src:[[Latency]]")
        b = self.write("b", "Billing", "[decision] Batch. #stated src:[[Load]]")
        self.write("latency", "Latency", f"[premise] Slow. {old} #stated")
        self.write("load", "Load", f"[premise] Expensive. {old} {new} #stated")
        self.sync()
        report = self.compare(a, b, "--trace-calls", "48", actor="person:ines")
        target, commit = old.split("@")
        self.assertIn(f"Shared code pin  {target}  {commit}", report)
        self.assertIn("Other visible code pin  " + new.replace("@", "  "), report)
        self.assertIn("src  org:latency.md#^", report)
        self.assertIn("src  org:load.md#^", report)
        self.assertNotIn("Unresolved", report)

    def test_copy_decoy_and_unavailable(self):
        a = self.write("a", "Bus diversion", "[decision] Move it. #stated src:[[Notice]]")
        b = self.write("b", "Staffing", "[decision] Send help. #stated src:[[Notice]]",
                       "person/alice")
        private = self.root / "vaults/person/alice/sources/notice.md"
        private.parent.mkdir()
        private.write_text(self.notice)
        self.sync()
        flags = ("--trace-calls", "32")
        alice = self.compare(a, b, *flags, actor="person:alice")
        self.assertIn("Possible copy", alice)
        self.assertNotIn("Shared current source", alice)
        private.write_text("# Notice\n\nA different station.\n")
        self.sync()
        alice = self.compare(a, b, *flags, actor="person:alice")
        self.assertIn("No shared", alice)
        self.assertNotIn("Possible copy", alice)
        bob = self.compare(a, b, *flags)
        self.assertIn("Unresolved", bob)
        for value in (*b, checksum(private.read_text()), "No shared", "Possible copy"):
            self.assertNotIn(value, bob)
        shutil.rmtree(self.root / "vaults/person/alice")
        self.sync()
        self.assertEqual(bob, self.compare(a, b, *flags))

    def test_revision_and_hidden_branch(self):
        # One session also reads a private source at the same relative path.
        private = self.root / "vaults/person/alice/sources/notice.md"
        private.parent.mkdir(parents=True)
        private.write_text(demo.PRIVATE)
        self.sync()
        later = "# Notice\n\nThe lift reopened.\n"
        for title in ("Digest", "Paper"):
            with why.connect(self.binary, self.root, ["--as", "person:alice"]) as server:
                def read(vault):
                    ok, _, _ = server.call("read", dict(vault=vault, note="sources/notice.md"))
                    self.assertTrue(ok)

                read("org")
                if title == "Paper":
                    read("person/alice")
                    (self.org / "sources/notice.md").write_text(later)
                    read("org")
                ok, body, _ = server.call("note_append", dict(
                    vault="org", note=title.lower() + ".md", title=title, observations=[dict(
                        category="premise", text="Check the lift.", provenance="stated",
                        date="2026-03-20", sources=[dict(title="Notice")])]))
                self.assertTrue(ok, body)
        with why.connect(self.binary, self.root, ["--as", "person:alice"]) as server:
            paper = why.inspect(server, "org", "paper.md", body["written"][0]["line_id"])
            self.assertIn(checksum(demo.PRIVATE), paper)
        a = self.write("a", "Bus diversion", "[decision] Move it. #stated src:[[Digest]]")
        b = self.write("b", "Staffing", "[decision] Send help. #stated src:[[Paper]]")
        self.sync()
        flags = ("--trace-calls", "64")
        report = self.compare(a, b, *flags)
        for text in ("person/alice", checksum(demo.PRIVATE), "balloons", "Possible copy"):
            self.assertNotIn(text, report)
        self.assertIn("Shared current source  org:sources/notice.md  " + checksum(later), report)
        shared = "Shared served revision  org:sources/notice.md  "
        self.assertIn(shared + checksum(self.notice), report)
        self.assertNotIn(shared + checksum(later), report)
        self.assertIn("Other visible served revision  org:sources/notice.md  " +
                      checksum(later) + "\n  B  org:b.md", report)
        private.unlink()
        self.sync()
        self.assertEqual(report, self.compare(a, b, *flags))

    def test_cycle_back_to_position(self):
        a = self.write("a", "Bus diversion", "[decision] Move it. #stated src:[[Loop]]")
        self.write("loop", "Loop", "[premise] Closed. #stated src:[[Bus diversion]] src:[[Notice]]")
        b = self.write("b", "Staffing", "[decision] Send help. #stated src:[[Notice]]")
        self.sync()
        report = self.compare(a, b, "--trace-calls", "11")
        self.assertIn("Unresolved A  cycle", report)
        self.assertIn("Shared current source", report)
        self.assertNotIn("Call budget exhausted", report)

    def test_cycle_gap_and_reason(self):
        a = self.write("a", "Bus diversion", "[decision] Move it. #stated")
        self.write("r", "Reason", f"[reason] No lift. [[Bus diversion#^{a[2]}]] "
                   "#stated src:[[Loop]]")
        self.write("loop", "Loop", "[premise] First. #stated src:[[Back]] src:[[Notice]]")
        self.write("back", "Back", "[premise] Second. #stated src:[[Loop]]")
        b = self.write("b", "Staffing", "[decision] Send help. #stated src:[[Notice]]")
        self.sync()
        flags = ("--trace-calls", "48")
        report = self.compare(a, b, *flags)
        self.assertIn("Shared current source", report)
        self.assertIn("reason  org:r.md#^", report)
        self.assertIn("Unresolved", report)
        self.assertIn("cycle", report)
        for text in ("src:[[Missing]]", "src:[[Notice]]\n- [premise] Another. #stated",
                     "src:[[Notice]] #hunch"):
            self.write("loop", "Loop", "[premise] First. " +
                       ("" if "hunch" in text else "#stated ") + text)
            self.sync()
            report = self.compare(a, b, *flags)
            self.assertIn("Unresolved", report)
            self.assertNotIn("Shared current source", report)
            self.assertNotIn("No shared", report)
