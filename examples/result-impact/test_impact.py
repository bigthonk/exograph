"""Exercise the accepted investigation and reverse reads in a disposable home."""

from datetime import timedelta
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import impact
from replay_impact import CHANGE, Fixture, HIDDEN, INITIAL, PROJECTS, STAMP, TODAY, pointer

HERE = Path(__file__).resolve().parent
BINARY = os.environ.get("EXOGRAPH_BIN")


class Pagination(unittest.TestCase):
    target = dict(vault="org", note="source.md", checksum="sha256:test")

    def call(self, tool, args):
        self.assertEqual(tool, "links")
        self.assertEqual(args["direction"], "in")
        self.assertEqual(args["kind"], ["relation"])
        self.assertEqual(args.get("cursor"), self.cursor)
        self.cursor = (self.cursor or "") + "a"
        return True, self.pages.pop(0), 0

    def test_cut_cross_scope_and_page_limit_leave_gaps(self):
        first = dict(edges=[], more=True, cursor="a")
        hidden = {"depth": 1, "kind": "relation", "name": "src", "to": self.target,
                  "from": dict(vault=HIDDEN, note="secret.md")}
        for rest in ([dict(edges=[], more=False, cut=True)],
                     [dict(edges=[hidden], more=False)],
                     [dict(first, cursor="a" * i) for i in range(2, 5)]):
            self.cursor = None
            self.pages = [first, *rest]
            with self.assertRaises(impact.why.CannotInspect):
                list(impact.incoming(self, self.target))
            self.assertFalse(self.pages)


@unittest.skipUnless(BINARY, "set EXOGRAPH_BIN to the portable binary")
class Impact(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        home = tempfile.TemporaryDirectory()
        cls.addClassCleanup(home.cleanup)
        cls.home = Path(home.name)
        cls.env = {"HOME": home.name, "PATH": os.environ["PATH"], "TMPDIR": home.name}
        cls.options = ["--binary", Path(BINARY).resolve(), "--state", cls.home / "state"]

        def investigate(*args, data=None):
            done = subprocess.run(
                [sys.executable, "-B", HERE.parent / "investigations/investigate.py",
                 *cls.options, *args], env=cls.env, input=json.dumps(data),
                text=True, capture_output=True, check=True, timeout=90)
            return json.loads(done.stdout)

        request = investigate("approve", investigate("read")["proposal"])
        result = investigate("run", data=request)
        cls.ref, = result["result_refs"]
        cls.pending = cls.home / "pending"
        shutil.copytree(cls.home / "state", cls.pending)
        cls.accepted = investigate("accept", data=result)

    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=self.home)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.fixture = Fixture(self.root, self.accepted["observations"][-1])
        self.fixture.seed()
        self.sync()

    def sync(self):
        subprocess.run([BINARY, "sync", "--root", self.root, "--no-fetch"],
                       env=self.env, check=True, capture_output=True, timeout=30)

    def run_reader(self, projects=PROJECTS, actor="person:alex", code=0, ref=None,
                   options=None, parents=()):
        cmd = [sys.executable, "-B", HERE / "impact.py", *(options or self.options),
               "--root", self.root, "--as", actor, "--result", ref or self.ref]
        for parent in parents:
            cmd.extend(["--for", parent])
        for vault in projects:
            cmd.extend(["--project", vault])
        done = subprocess.run(cmd, capture_output=True, env=self.env, timeout=30)
        self.assertEqual(done.returncode, code, (done.stderr, done.stdout))
        if code == 2:
            self.assertEqual(done.stdout, b"")
            self.assertIn(b"usage:", done.stderr)
            return
        self.assertEqual(done.stderr, b"")
        if actor != "person:bob":
            for private in (b"secret", b"night", b"Page night staff"):
                self.assertNotIn(private, done.stdout)
        return json.loads(done.stdout)

    def test_which_decisions_need_another_look(self):
        self.assertEqual(self.accepted["vault"], "team/dock")
        self.assertNotIn("reviews", self.accepted)
        self.assertEqual(self.accepted["observations"][-1]["counts"], [1, 2, 2])
        before = self.run_reader()
        self.assertEqual(before["status"], "review proposed")
        self.assertTrue(before["disputed"])
        self.assertFalse(before["revoked"])
        self.assertEqual(before["controls"][0]["counts"], [1, 1, 1])
        self.assertEqual(before["finding"]["counts"], [1, 2, 2])
        self.assertEqual(before["finding"]["result"]["result_refs"], [self.ref])
        self.assertEqual([r["project"] for r in before["reviews"]], ["team/mail", "team/orders"])
        self.assertEqual([r["project"] for r in before["reviews"] if len(r["path"]) == 2],
                         ["team/orders"])
        mail, orders = before["reviews"]
        self.assertEqual([loc["note"] for loc in mail["path"]],
                         [self.fixture.source, "risk.md", "retry.md"])
        self.assertEqual(mail["dependency"], "indirect")
        self.assertEqual(mail["changes"][0]["by"]["note"], "changed.md")
        self.assertEqual(orders["dependency"], "direct")
        self.assertEqual(orders["changes"], [])
        self.assertEqual([loc["note"] for loc in orders["path"]], [self.fixture.source, "retry.md"])
        self.assertIn("manual resend", mail["decision"])
        self.assertIn("order", orders["decision"])

        self.fixture.revoke()
        self.sync()

        def snapshot():
            return {p: p.read_bytes() for p in self.home.rglob("*") if p.is_file()}

        original = snapshot()
        after = self.run_reader()
        self.assertEqual(original, snapshot())
        self.assertEqual(after["status"], "review proposed")
        self.assertTrue(after["revoked"])
        self.assertTrue(after["disputed"])
        self.assertEqual(after["withdrawals"][0]["note"], "withdraw.md")
        self.assertEqual(after["controls"], before["controls"])
        self.assertEqual([r["path"] for r in after["reviews"]], [mail["path"], orders["path"]])
        for review in after["reviews"]:
            self.assertEqual(review["status"], "open")
            steps = " ".join(review["proposed"])
            self.assertIn("withdrawn", steps)
            self.assertIn("conflicting control", steps)
            self.assertEqual("changed premise" in steps, review["project"] == "team/mail")
        shutil.rmtree(self.root / "index")
        self.sync()
        self.assertEqual(after, self.run_reader(list(reversed(PROJECTS))))

    def test_exhausted_edge_budget_leaves_coverage_unknown(self):
        for i in range(impact.MAX_EDGES + 1):
            self.fixture.note("team/other", f"mention{i}.md", f"Comment {i}",
                              f"- [status] Comment {i}. {STAMP} {self.fixture.cite} ({INITIAL})")
        self.sync()
        answer = self.run_reader(["team/other"], code=1)
        self.assertEqual(answer["status"], "incomplete")
        self.assertEqual(answer["reviews"], [])

    def test_acting_chain_and_required_scope(self):
        self.assertEqual(self.run_reader(actor="agent:pilot", parents=["person:alex"]),
                         self.run_reader())
        for invalid in ([], ["team/dock"], ["team/mail"] * 9):
            self.run_reader(invalid, code=2)

    def test_scope_and_coverage(self):
        self.assertEqual(self.run_reader(["team/other"])["status"], "none recorded")
        self.assertEqual(len(self.run_reader(["team/mail"])["reviews"]), 1)
        self.assertIn("secret.md", json.dumps(self.run_reader([HIDDEN], actor="person:bob")))
        self.fixture.revoke()
        self.sync()
        selected = self.run_reader()
        hidden = self.run_reader([*PROJECTS, HIDDEN], code=1)
        self.assertEqual(hidden["status"], "incomplete")
        self.assertEqual(len(hidden["reviews"]), 2)
        shutil.rmtree(self.root / "vaults" / HIDDEN)
        self.sync()
        self.assertEqual(selected, self.run_reader())
        self.assertEqual(hidden, self.run_reader([*PROJECTS, HIDDEN], code=1))
        self.assertEqual(hidden, self.run_reader([*PROJECTS, "team/absent"], code=1))
        self.assertIsNone(self.run_reader(["team/mail"], actor="person:eve", code=1)["finding"])
        self.fixture.note("team/other", self.fixture.source, self.fixture.title,
                          "Another experiment.")
        self.sync()
        self.assertEqual(self.run_reader(["team/other"], code=1)["status"], "incomplete")

    def test_direct_and_indirect_paths_to_one_choice(self):
        self.fixture.note("team/mail", "retry.md", "Retry",
                          self.fixture.direct.replace(STAMP, f"{STAMP} src:[[Risk]]"))
        self.sync()
        review, = self.run_reader(["team/mail"])["reviews"]
        self.assertEqual(review["dependency"], "direct")
        other, = review["other_paths"]
        self.assertEqual([loc["note"] for loc in other],
                         [self.fixture.source, "risk.md", "retry.md"])
        self.assertEqual(review["changes"][0]["by"]["note"], "changed.md")

    def test_missing_or_ambiguous_premise_and_inconclusive_control(self):
        self.fixture.note("team/mail", "risk.md", "Risk",
                          f"- [premise] First. {STAMP} {self.fixture.cite} ({INITIAL})\n"
                          f"- [premise] Second. {STAMP} ({INITIAL})")
        self.sync()
        report = self.run_reader(code=1)
        self.assertTrue(report["disputed"])
        self.assertEqual([r["project"] for r in report["reviews"]], ["team/orders"])
        self.fixture.note("team/dock", "control.md", "Control",
                          f"- [control] Counted 1, 1, 2. {STAMP} {self.fixture.cite} ({INITIAL})")
        self.sync()
        report = self.run_reader(["team/orders"], code=1)
        self.assertIsNone(report["disputed"])
        self.assertEqual(len(report["reviews"]), 1)

    def test_withdrawing_a_local_copy_only_affects_that_project(self):
        self.fixture.note("team/mail", "withdraw.md", "Withdrawal",
                          f"- [withdrawal] Wrong environment. {STAMP} "
                          f"{self.fixture.cite} ({CHANGE})")
        self.sync()
        report = self.run_reader()
        self.assertFalse(report["revoked"])
        mail, orders = report["reviews"]
        self.assertIn("withdrawn", " ".join(mail["proposed"]))
        self.assertNotIn("withdrawn", " ".join(orders["proposed"]))

    def test_unverified_result(self):
        pending = [*self.options[:-1], self.pending]
        for answer in (self.run_reader(ref="0" * 32, code=1),
                       self.run_reader(options=pending, code=1)):
            self.assertIsNone(answer["finding"])
            self.assertIsNone(answer["reviews"])
            self.assertIsNone(answer["revoked"])

    def test_only_current_adopted_choices(self):
        self.fixture.note("team/orders", "replacement.md", "New choice",
                          f"- [supersedes] Stop retries. {pointer('Retry', self.fixture.direct)} "
                          f"{STAMP} ({CHANGE})")
        future = (TODAY + timedelta(days=30)).isoformat()
        for i, edit in enumerate((self.fixture.direct.replace("stated", "inferred"),
                                  self.fixture.direct.replace("[decision]", "[alternative]"),
                                  self.fixture.direct.replace(f"({INITIAL})", f"({future})"))):
            self.fixture.note("team/orders", f"other{i}.md", f"Other {i}", edit)
        self.sync()
        self.assertEqual(self.run_reader(["team/orders"])["status"], "none recorded")


if __name__ == "__main__":
    unittest.main()
