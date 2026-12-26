"""Then and now, using the Garden walk and Juniper evaluation questions."""

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import demo
import why

HERE = Path(__file__).resolve().parent


def checksum(text):
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def line_id(text):
    return hashlib.sha256(text.encode()).hexdigest()[:12]


class Replies(unittest.TestCase):
    def call(self, tool, args):
        self.assertEqual(tool, "read")
        key = args.get("anchor") or (args["vault"], args["note"])
        body = self.replies[key]
        return "error" not in body, body, 0

    def test_unavailable_copy_or_target(self):
        def version(note, text):
            return dict(loc=dict(vault="org", note=note, checksum=checksum(text)),
                        text=text, truncated=False)

        copy = version("copy.md", "old\n")
        current = version("sources/rule.md", "new\n")
        served = dict(copy["loc"], note="sources/rule.md")
        obs = dict(loc=dict(vault="org"), sources=[dict(resolved=True)], anchors=[])
        for bad in (dict(error="secret"), dict(copy, cut=True), dict(copy, text="secret"),
                    dict(copy, truncated=True, next=[2, 3]), version("other.md", "old\n"),
                    version("copy.md", "edited\n")):
            for key in (("org", "copy.md"), ("org", "sources/rule.md")):
                with self.subTest(key=key, bad=bad):
                    self.replies = {("org", "copy.md"): copy, ("org", "sources/rule.md"): current}
                    self.replies[key] = bad
                    result = "\n".join(why.comparison(self, obs, [current["loc"]], [served],
                                                      ["copy.md"]))
                    self.assertIn("unavailable", result)
                    for text in ("secret", "Unchanged", "edited", "old", "new", "copy.md"):
                        self.assertNotIn(text, result)

    def test_code_locations_and_errors(self):
        old, new = "a" * 40, "b" * 40
        target = "code://example.test/team/lib/a@b%23c.py#L3@"
        pin = dict(anchor=target + old, head=new, drift="changed")
        loc = dict(repo="example.test/team/lib", path="a@b#c.py", lines=[3, 3])
        before = dict(loc=dict(loc, commit=old), text="first\n", truncated=False)
        after = dict(loc=dict(loc, commit=new), text="second\n", truncated=False)
        self.replies = {target + old: before, target + new: after}
        report = list(why.compare_code(self, pin))
        self.assertIn("- L3 first", report)
        self.assertIn("+ L3 second", report)
        for side in (old, new):
            for bad in (dict(error="secret"), dict(after, cut=True),
                        dict(after, loc=dict(loc, commit="c" * 40)),
                        dict(after, loc=dict(loc, commit=side, lines=[4, 4])),
                        dict(after, loc=dict(loc, commit=side, path="other.py"))):
                with self.subTest(side=side, bad=bad):
                    self.replies = {target + old: before, target + new: after}
                    self.replies[target + side] = bad
                    result = "\n".join(why.compare_code(self, pin))
                    self.assertIn("unavailable", result)
                    for text in ("secret", "first", "second", "Unchanged"):
                        self.assertNotIn(text, result)

    def test_diff_limits_and_line_endings(self):
        def body(text):
            return dict(loc={}, text=text)

        diff = list(why.changes(body("same\nend\n"), body("same\nend")))
        self.assertEqual(diff, ["- L2 end", "+ L2 end [no final newline]"])
        diff = list(why.changes(body(""), body(("x" * 250 + "\n") * 21)))
        self.assertIn("[shortened]", diff[0])
        self.assertEqual(diff[-1], "Diff shortened.")
        self.assertEqual(len(diff), 21)

    def test_same_symbol_and_whole_commit(self):
        old, new = "a" * 40, "b" * 40
        repo = "example.test/team/lib"
        loc = dict(repo=repo, path="a.py", symbol="L10")
        target = f"code://{repo}/a.py#%4C10@"
        pin = dict(anchor=target + old, head=new, drift="none")
        self.replies = {
            target + old: dict(loc=dict(loc, commit=old, lines=[1, 1]),
                               text="def L10(): pass\n", truncated=False),
            target + new: dict(loc=dict(loc, commit=new, lines=[2, 2]),
                               text="def L10(): pass\n", truncated=False),
        }
        self.assertIn("Unchanged text.", list(why.compare_code(self, pin)))
        self.replies[target + new]["loc"]["symbol"] = "other"
        self.assertIn("unavailable", "\n".join(why.compare_code(self, pin)))
        commit = f"code://{repo}@{old}"
        for flags in (dict(truncated=False), dict(truncated=True, next=[2001, 2002]),
                      dict(truncated=False, cut=True)):
            self.replies = {commit: dict(loc=dict(repo=repo, commit=old),
                                         text="first parent patch", **flags)}
            result = "\n".join(why.compare_code(self, dict(pin, anchor=commit)))
            self.assertIn("Tree drift none at " + new, result)
            self.assertNotIn("first parent patch", result)
        malformed = dict(pin, anchor=target[:-1])
        self.assertIn("unavailable", "\n".join(why.compare_code(self, malformed)))


@unittest.skipUnless(os.environ.get("EXOGRAPH"), "set EXOGRAPH to run the live example")
class Comparison(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name) / "root"
        self.root.mkdir()
        self.binary = os.environ["EXOGRAPH"]
        home = patch.dict(os.environ, HOME=work.name, XDG_CONFIG_HOME=work.name)
        home.start()
        self.addCleanup(home.stop)

    def sync(self):
        subprocess.run([self.binary, "sync", "--root", self.root, "--no-fetch"],
                       check=True, stdout=subprocess.DEVNULL)

    def test_revised_then_missing_and_copied(self):
        line, _ = demo.seed(self.binary, self.root)
        vault = self.root / "vaults/org"
        original = (vault / "watering.md").read_bytes()
        copy = vault / "copy.md"
        copy.write_bytes(original.replace(b"title: Watering", b"title: Copy"))
        archive = vault / "archive.md"
        archive.write_bytes(demo.FIRST.encode())
        self.sync()

        def report(actor="person:bob", note="watering.md"):
            cmd = demo.command(self.binary, self.root, actor, line)
            cmd[cmd.index("--note") + 1] = note
            return subprocess.check_output(cmd + ["--then-and-now", "--revision", "archive.md",
                                                  "--markdown"], text=True)

        bob = report()
        self.assertIn("## Then and now", bob)
        self.assertIn("Then (served)  org:sources/walk.md  " + checksum(demo.FIRST), bob)
        self.assertIn("Copy  org:archive.md  " + checksum(demo.FIRST), bob)
        self.assertIn("Now  org:sources/walk.md  " + checksum(demo.SECOND), bob)
        self.assertIn("- L3 m1 Water the beds before nine.", bob)
        self.assertIn("+ L3 m1 Water the beds before eight.", bob)
        self.assertIn("Unchanged", bob)  # the other served version
        self.assertNotIn("# Garden walk", bob)
        self.assertNotIn(checksum(demo.PRIVATE), bob)
        self.assertNotIn("person/alice", bob)
        alice = report("person:alice")
        self.assertIn(checksum(demo.PRIVATE), alice)
        self.assertEqual(alice.split("## Then and now")[1], bob.split("## Then and now")[1])

        copied = report(note="copy.md")
        self.assertIn("No served version", copied)
        self.assertNotIn(checksum(demo.FIRST), copied)
        self.assertNotIn("before nine", copied)
        shutil.rmtree(self.root / "index")
        self.sync()
        self.assertEqual(report(), bob)
        archive.unlink()
        self.sync()
        missing = report()
        self.assertIn("Historical text unavailable", missing)
        self.assertNotIn("before nine", missing)
        self.assertNotIn("+ L3", missing)
        self.assertEqual(original, (vault / "watering.md").read_bytes())

    def test_changed_and_renamed(self):
        for revision in ("doubled", "renamed"):
            root = self.root / revision
            subprocess.run([sys.executable, HERE.parent / "drift-review/sample.py", root,
                            "--binary", self.binary, "--revision", revision], check=True)
            cmd = [sys.executable, HERE / "why.py", "--binary", self.binary, "--root", root,
                   "--as", "person:ines", "--vault", "org", "--note", "retries.md",
                   "--line-id", "36cd3fcafaac"]
            before = subprocess.check_output(cmd, text=True)
            report = subprocess.check_output(cmd + ["--then-and-now"], text=True)
            self.assertTrue(report.startswith(before))
            self.assertIn("retry.py#retry_delay@d4766c6", report)
            self.assertIn("L7     return 30", report)
            if revision == "doubled":
                self.assertIn("retry.py#retry_delay@f70b219", report)
                self.assertIn("+ L14     return 30 * 2 ** (attempt - 1)", report)
                self.assertNotIn("def retry_delay", report)
            else:
                self.assertIn("gone", report)
                self.assertIn("Current target unavailable", report)
                self.assertNotIn("+ L", report)

    def test_whole_file_pin(self):
        root = self.root / "file"
        subprocess.run([sys.executable, HERE.parent / "drift-review/sample.py", root,
                        "--binary", self.binary], check=True)
        anchor = ("code://example.test/juniper/webhooks/retry.py@"
                  "d4766c6a894fea84c36f78a5288e369542cdf78d")
        line = f"[decision] Use this script {anchor} #stated"
        (root / "vaults/org/file.md").write_text(f"# File\n\n- {line}\n", encoding="utf-8")
        with why.connect(self.binary, root, ["--as", "person:ines"]) as server:
            report = why.inspect(server, "org", "file.md", line_id(line), then_and_now=True)
        self.assertIn("Then (cited)  " + anchor, report)
        self.assertIn("Now  code://example.test/juniper/webhooks/retry.py@f70b219", report)
        self.assertIn("- L7     return 30", report)
        self.assertIn("+ L14     return 30 * 2 ** (attempt - 1)", report)

    def test_outgoing_pointers_and_incoming_budget(self):
        decision, _ = demo.seed(self.binary, self.root)
        rejected = "[rejected] A sprinkler #stated"
        reason = "[reason] Not my reason #stated"
        choice = (f"[decision] Water by hand [[Options#^{line_id(rejected)}]] "
                  f"[[Options#^{line_id(reason)}]] #stated")
        path = self.root / "vaults/org/options.md"
        path.write_text(f"# Options\n\n- {rejected}\n- {reason}\n- {choice}\n" + "".join(
            f"- [reason] Guess {n} [[Watering#^{decision}]] #hunch\n" for n in range(4)),
            encoding="utf-8")
        self.sync()
        with why.connect(self.binary, self.root, ["--as", "person:bob"]) as server:
            report = why.inspect(server, "org", "options.md", line_id(choice), then_and_now=True)
            self.assertIn("Explicit rejection", report)
            self.assertNotIn("Not my reason", report)
            self.assertIn("No stated reason", report)
            report = why.inspect(server, "org", "options.md", line_id(rejected), then_and_now=True)
            self.assertIn("Explicit rejection on the selected line", report)
            with patch.object(why, "MAX_PAGES", 1), patch.object(why, "LINK_LIMIT", 3):
                report = why.inspect(server, "org", "watering.md", decision, then_and_now=True)
                self.assertIn("Rationale may be incomplete", report)
                self.assertIn("Unchanged text", report)
            with patch.object(why, "MAX_ITEMS", 2):
                report = why.inspect(server, "org", "watering.md", decision, then_and_now=True)
                self.assertIn("Further linked lines", report)
                self.assertEqual(report.count("Guess (hunch)"), 2)

    def test_rejection_is_not_a_reason(self):
        decision, _ = demo.seed(self.binary, self.root)
        path = self.root / "vaults/org/options.md"
        pointer = f"[[Watering#^{decision}]]"
        path.write_text(f"# Options\n\n- [rejected] A sprinkler {pointer} #stated\n"
                        f"- [reason] Probably cost {pointer} #hunch\n"
                        "- [reason] Not tied to this decision #stated\n", encoding="utf-8")
        self.sync()
        cmd = demo.command(self.binary, self.root, "person:bob", decision)
        cmd.append("--then-and-now")
        report = subprocess.check_output(cmd, text=True)
        self.assertIn("Explicit rejection", report)
        self.assertIn("[rejected] A sprinkler", report)
        self.assertIn("Guess (hunch)", report)
        self.assertIn("No stated reason", report)
        self.assertNotIn("Not tied", report)
        reason = f"[reason] Opening hours {pointer} #stated (2026-02-06)"
        with path.open("a", encoding="utf-8") as note:
            note.write(f"- {reason}\n")
            note.write(f"- [supersedes] Hours changed [[Options#^{line_id(reason)}]] "
                       "#stated (2026-02-07)\n")
        self.sync()
        report = subprocess.check_output(cmd, text=True)
        self.assertIn("Stated reason", report)
        self.assertIn("Opening hours", report)
        self.assertIn("Replaced by  org:options.md#^", report)
        self.assertNotIn("No stated reason", report)


if __name__ == "__main__":
    unittest.main()
