"""The Garden walk question from eval/evidence_scope, for one line and two readers."""

import hashlib
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import demo
import why


def checksum(text):
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


@unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH to run the live example")
class GardenWalk(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.root = Path(directory.name)
        cls.binary = os.environ["EXOGRAPH"]
        cls.line, cls.new = demo.seed(cls.binary, cls.root)

    def report(self, caller, *options):
        cmd = demo.command(self.binary, self.root, caller, self.line)
        return subprocess.check_output(cmd + list(options), text=True)

    def test_page_sizes(self):
        expected = self.report("person:alice").rstrip()
        with why.connect(self.binary, self.root, ["--as", "person:alice"]) as server:
            for limit in (1, 2):
                with patch.object(why, "READ_LINES", 5), patch.object(why, "LINK_LIMIT", limit):
                    self.assertEqual(why.inspect(server, "org", "watering.md", self.line), expected)

    def test_unavailable(self):
        cmd = demo.command(self.binary, self.root, "person:bob", "000000000000")
        result = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")
        self.assertIn("Unavailable", result.stderr)

    def test_cited_and_served(self):
        for options in ([], ["--markdown"]):
            report = self.report("person:alice", *options)
            for value in ("Water the beds before eight.", self.line, "schedule.md", self.new):
                self.assertIn(value, report)
            stamp = re.search(r"\(by:scout@([a-f0-9]{8}) (\d{4}-\d\d-\d\d)\)", report)
            self.assertIsNotNone(stamp)
            rows = [row.strip() for row in report.splitlines()]
            self.assertIn(f"Author  agent:scout (ai, record, local identity, id {stamp[1]})", rows)
            self.assertIn("Acting chain  person:alice > agent:scout", rows)
            self.assertIn("Observation date  2026-02-04", rows)
            self.assertIn("Written  " + stamp[2], rows)
            self.assertIn("Provenance  inferred", rows)
            if options:
                self.assertIn("## Explicit citations", report)
            before, served = report.split("Served to the writer’s session")
            citations = before.split("Explicit citations")[1].split("Superseded by")[0]
            self.assertIn("Garden walk", citations)
            self.assertIn("@m1", citations)
            self.assertIn(checksum(demo.SECOND), citations)
            self.assertNotIn(checksum(demo.FIRST), citations)
            self.assertNotIn(checksum(demo.PRIVATE), citations)
            for version in (demo.FIRST, demo.SECOND, demo.PRIVATE):
                row, = [line for line in served.splitlines() if checksum(version) in line]
                vault = "person/alice" if version == demo.PRIVATE else "org"
                warning = " (source changed since this version)" if version == demo.FIRST else ""
                self.assertEqual(row.strip(), f"{vault}:{demo.SOURCE}  {checksum(version)}{warning}")

            bob = self.report("person:bob", *options)
            self.assertNotIn("person/alice", bob)
            self.assertNotIn(checksum(demo.PRIVATE), bob)
            # Nothing marks or counts a location Bob cannot see.
            self.assertEqual(bob, "".join(line for line in report.splitlines(True)
                                         if "person/alice" not in line))


class Pages(unittest.TestCase):
    def setUp(self):
        self.quote = "- [decision] Check <b>\x1b[31mred"
        self.line = hashlib.sha256(self.quote[2:].encode()).hexdigest()[:12]
        self.loc = dict(note="plan.md", vault="org", checksum="a")
        self.at = dict(self.loc, line_id=self.line, lines=[1, 1])
        self.obs = dict(loc=self.at, provenance=None, sources=[], anchors=[], author=dict(
            actor="person:alex", kind="unknown", origin="implicit", identity_trust="local",
            chain=["person:alex"], id="01234567"))
        self.read = dict(loc=self.loc, text=self.quote, truncated=False, lines=[self.obs])
        self.first = dict(self.read, loc=dict(self.loc, lines=[1, 1]), truncated=True,
                          next=[2, 2])
        self.links = dict(edges=[], more=False)
        self.by = dict(actor="person:alex", kind="unknown")

    def edge(self, target, kind="evidence", **fields):
        return {"from": self.at, "by": self.by, "depth": 1, "kind": kind, "to": target, **fields}

    def call(self, tool, args):
        self.assertIn(tool, ("read", "links"))
        self.assertEqual((args["vault"], args["note"]), ("org", "plan.md"))
        response = next(self.answers)
        return "error" not in response, response, 0

    def inspect(self, *answers):
        self.answers = iter(answers)
        return why.inspect(self, "org", "plan.md", self.line, markdown=True)

    def test_duplicate_on_later_page(self):
        other = dict(self.obs, loc=dict(self.at, lines=[2, 2]))
        with self.assertRaisesRegex(why.CannotInspect, "Duplicate ID"):
            self.inspect(self.first, dict(self.read, loc=dict(self.loc, lines=[2, 2]),
                                          lines=[other]))

    def test_note_changed(self):
        second = dict(loc=dict(self.loc, lines=[2, 2], checksum="b"), truncated=False,
                      text="A different line.", lines=[])
        with self.assertRaisesRegex(why.CannotInspect, "note changed between reads"):
            self.inspect(self.first, second, self.links)

    def test_incomplete(self):
        wrong = {**self.edge(self.loc), "from": dict(self.at, checksum="b")}
        for responses in [
            [dict(self.read, cut=True)],
            [dict(self.read, lines=[dict(self.obs, cut=True)])],
            [dict(self.read, text="different")],
            [dict(self.read, next=[2, 2])],
            [dict(self.read, loc=dict(self.loc, lines=[1, 2]))],
            [dict(self.first, next=[2, 4]),
             dict(self.first, loc=dict(self.loc, lines=[2, 2]), next=[3, 3], lines=[])],
            [self.first, dict(loc=dict(self.loc, lines=[2, 2]), text=self.quote,
                              truncated=False), self.links],
            [dict(self.first, next=[2, 3]),
             dict(self.read, loc=dict(self.loc, lines=[2, 2]), lines=[])],
            [self.read, dict(self.links, cut=True)],
            [self.read, dict(self.links, edges=[wrong])],
            [self.read, dict(self.links, edges=[self.edge(
                self.loc, by=dict(self.by, actor="person:bob"))])],
            [self.read, dict(self.links, edges=[self.edge(
                self.loc, by=dict(self.by, kind="ai"))])],
            [self.read, dict(self.links, edges=[self.edge(self.loc, depth=2)])],
            [self.read, dict(self.links, more=True, cursor="again"),
             dict(self.links, more=True, cursor="again")],
            [self.read, {"error": {"code": "cursor_expired"}}],
            [self.read, dict(self.links, more=True)],
            [self.read, dict(self.links, cursor="next")],
        ]:
            with self.subTest(responses=responses), self.assertRaisesRegex(
                    why.CannotInspect, "Incomplete"):
                self.inspect(*responses)

    @patch.object(why, "MAX_PAGES", 1)
    def test_limits_even_if_match_found(self):
        with self.assertRaisesRegex(why.CannotInspect, "read page limit"):
            self.inspect(self.first)
        with self.assertRaisesRegex(why.CannotInspect, "links page limit"):
            self.inspect(self.read, dict(self.links, more=True, cursor="next"))

    def test_no_record(self):
        report = self.inspect(self.read, self.links)
        self.assertIn("implicit", report)
        self.assertIn("Provenance  unknown", report)
        self.assertIn("Unknown. No locations returned.", report)
        self.assertIn(r"    - [decision] Check <b>\x1b[31mred", report)
        self.assertNotIn("\x1b", report)

    def test_multiple_titles_and_one_target(self):
        self.obs["sources"] = [dict(target="Overview", at="p.41", resolved=True),
                               dict(target="Budget", at="2026-01-01", resolved=True)]
        edge = self.edge(dict(self.loc, note="sources/budget.md"), "relation", name="src")
        report = self.inspect(self.read, dict(self.links, edges=[edge]))
        self.assertIn("Overview p.41", report)
        self.assertIn("Budget @2026-01-01", report)
        self.assertIn("Fewer targets than resolved titles", report)
        self.assertIn("org:sources/budget.md", report)
        self.obs["sources"][1]["resolved"] = False
        extra = self.edge(dict(self.loc, note="sources/overview.md"), "relation", name="src")
        with self.assertRaisesRegex(why.CannotInspect, "Source resolution changed"):
            self.inspect(self.read, dict(self.links, edges=[edge, extra]))

    def test_anchor_encoding(self):
        commit = "f" * 40
        loc = dict(repo="example.test/team/my project", path="src/a#b%\u00a0λ.rs", commit=commit)
        prefix = "code://example.test/team/my%20project/src/a%23b%25%C2%A0λ.rs#"
        for name, fragment in [("operator #\t%", "operator%20#%09%25"),
                               ("L10", "%4C10"), ("L2-L4", "%4C2-L4")]:
            self.assertEqual(why.location(dict(loc, symbol=name)), prefix + fragment + "@" + commit)

    def test_invisible_path_characters_round_trip(self):
        commit = "f" * 40
        file = dict(repo="example.test/team/lib", path="src/a\u200bb.rs", commit=commit)
        edge = self.edge(file)
        self.obs["anchors"] = [dict(anchor="code://example.test/team/lib/src/a\u200bb.rs@" + commit,
                                    drift="none", basis="blob")]
        for markdown in (False, True):
            self.answers = iter([self.read, dict(self.links, edges=[edge])])
            report = why.inspect(self, "org", "plan.md", self.line, markdown)
            anchor = "code://example.test/team/lib/src/a%E2%80%8Bb.rs@" + commit
            self.assertEqual(report.count(anchor), 2)

    def test_distinct_note_paths(self):
        paths = ["sources/a\u00a0b.md", r"sources/a\xa0b.md", "a\x1b.md"]
        edges = [self.edge(dict(self.loc, note=path)) for path in paths]
        for markdown in (False, True):
            self.answers = iter([self.read, dict(self.links, edges=edges)])
            report = why.inspect(self, "org", "plan.md", self.line, markdown)
            self.assertIn(r'org:"sources/a\u00a0b.md"  a', report)
            self.assertIn(r'org:"sources/a\\xa0b.md"  a', report)
            self.assertIn(r'org:"a\u001b.md"  a', report)
            self.assertNotIn("\x1b", report)

    def test_unresolved_and_code(self):
        commit = "a" * 40
        anchor = f"code://example.test/team/lib/lib.rs#L1@{commit}"
        self.obs.update(sources=[dict(target="Missing note", resolved=False)],
                        anchors=[dict(anchor=anchor, drift="gone", basis="lines")])
        repo = dict(repo="example.test/team/lib", commit=commit)
        locations = [repo, dict(repo, path="lib.rs", symbol="run"),
                     dict(repo, path="lib.rs", lines=[2, 4]), {"repo": "example.test/other"}]
        edges = [self.edge(loc) for loc in locations]
        cited, served = self.inspect(self.read, dict(self.links, edges=edges)).split(
            "Served to the writer’s session")
        self.assertIn("Missing note (unresolved)", cited)
        self.assertIn(anchor + " (drift gone, basis lines)", cited)
        self.assertIn("code://example.test/team/lib@" + commit, served)
        self.assertIn("code://example.test/team/lib/lib.rs#run@" + commit, served)
        self.assertIn("code://example.test/team/lib/lib.rs#L2-L4@" + commit, served)
        self.assertIn("Repository  example.test/other", served)


if __name__ == "__main__":
    unittest.main()
