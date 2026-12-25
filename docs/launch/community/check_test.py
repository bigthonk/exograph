#!/usr/bin/env python3
"""Tests of check.py and of what before-you-post.md says about Exograph.

    python3 docs/launch/community/check_test.py
    EXOGRAPH_BIN=<path to exograph> python3 docs/launch/community/check_test.py

The first form is offline and needs only Python. With EXOGRAPH_BIN the tests also run the
page's commands on invented notes, in temporary folders. They need Git.
"""

import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.parse

import check

BIN = os.environ.get("EXOGRAPH_BIN")
POST = (check.HERE / "before-you-post.md").read_text(encoding="utf-8")


class Pages(unittest.TestCase):
    def setUp(self):
        # Beside the real folder, so that relative links still lead somewhere.
        self.folder = pathlib.Path(tempfile.mkdtemp(prefix=".check-", dir=check.HERE.parent))
        self.addCleanup(shutil.rmtree, self.folder)
        for page in check.HERE.glob("*.md"):
            shutil.copy(page, self.folder)

    def change(self, page, old, new):
        path = self.folder / page
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new), encoding="utf-8")

    def test_the_pages_as_they_are(self):
        self.assertEqual(check.offline(), [])
        self.assertEqual(check.offline(self.folder), [])

    def test_mistakes_are_found(self):
        first = "**1. What did you use?**"
        for page, old, new, said in (
            ("triage.md", "](before-you-post.md#show", "](before-posting.md#show", "no such file"),
            ("feedback.md", "#show-the-problem-with", "#show-a-problem-with", "no such heading"),
            ("welcome.md", "exograph#install", "exograph#installing", "no such heading"),
            ("welcome.md", "community/feedback.md", "community/form.md", "no such file"),
            ("welcome.md", check.REPO + "/blob/main/docs/launch/community/feedback.md",
             "feedback.md", "relative link"),
            ("welcome.md", "https://exograph.ai", "http://exograph.ai", "not an https"),
            ("feedback.md", check.PRIVATE, check.REPO + "/security", "private report"),
            (check.PRIVACY, check.PRIVATE, check.REPO + "/security", "private report"),
            ("first-contribution.md", check.PRIVACY, "feedback.md", check.PRIVACY),
            ("triage.md", "| `bug` |", "| bug |", "table of labels"),
            ("triage.md", "| Label |", "| Name |", "table of labels"),
            ("feedback.md", first, "**1. What do you use?**", "other questions"),
            ("feedback.md", "&body=", "&labels=bug&body=", "only the title and the body"),
        ):
            with self.subTest(page=page, new=new):
                before = (self.folder / page).read_text(encoding="utf-8")
                self.change(page, old, new)
                problems = check.offline(self.folder)
                self.assertTrue(any(p.startswith(page) and said in p for p in problems), problems)
                (self.folder / page).write_text(before, encoding="utf-8")
        (self.folder / "welcome.md").unlink()
        self.assertIn("welcome.md: missing", check.offline(self.folder))

    def test_the_link_reader(self):
        self.assertEqual(check.links("[a](b.md) `[c](d.md)` [`e` f](g.md#h)\n"
                                     "```sh\n[i](j.md)\n```\n[two\nlines](k.md)"),
                         ["b.md", "g.md#h", "k.md"])
        page = "# A `b` [c](d)\n## Who's *in*?\n## A b c\n```\n# no\n```\n"
        self.assertEqual(check.anchors(page), {"a-b-c", "whos-in", "a-b-c-1"})


class Live(unittest.TestCase):
    """The rules of --live, on answers made up here."""

    def site(self, changes=()):
        names = check.labels((check.HERE / "triage.md").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(names), 5)
        answers = {
            check.REPO + "/security": (200, "", "Report a vulnerability"),
            check.API: (200, "", json.dumps({"has_discussions": False, "has_issues": True})),
            check.API + "/labels?per_page=100":
                (200, "", json.dumps([{"name": name} for name in names])),
            **dict(changes),
        }

        def get(url):
            if url in answers:
                return answers[url]
            if url.partition("?")[0] in check.SIGN_IN:
                return 302, "https://github.com/login?return_to=x", ""
            return 200, "", ""
        return check.live(get=get)

    def test_a_healthy_site(self):
        self.assertEqual(self.site(), [])

    def test_what_is_reported(self):
        settings = {"has_discussions": False, "has_issues": True}
        for url, answer, said in (
            ("https://exograph.ai/demo/", (404, "", ""), "404: https://exograph.ai/demo/"),
            (check.PRIVATE, (404, "", ""), "expected the sign-in page"),
            (check.PRIVATE, (302, "https://github.com/", ""), "expected the sign-in page"),
            (check.REPO + "/security", (200, "", "Overview"), "does not offer a private report"),
            (check.API, (403, "", ""), "could not read the repository's settings"),
            (check.API, (200, "", json.dumps({**settings, "has_discussions": True})),
             "Discussions is on"),
            (check.API, (200, "", json.dumps({**settings, "has_issues": False})), "Issues is off"),
            (check.API + "/labels?per_page=100", (200, "", '[{"name": "bug"}]'),
             "no such label: wontfix"),
            (check.API + "/labels?per_page=100", (500, "", ""), "could not read the labels"),
        ):
            with self.subTest(said=said):
                problems = self.site({url: answer})
                self.assertTrue(any(said in p for p in problems), problems)


@unittest.skipUnless(BIN, "EXOGRAPH_BIN names no binary")
class Program(unittest.TestCase):
    def setUp(self):
        # No symbolic link on the way: Exograph prints the resolved path.
        self.home = pathlib.Path(tempfile.mkdtemp(prefix="exograph-community-")).resolve()
        self.addCleanup(shutil.rmtree, self.home)
        (self.home / "bin").mkdir()
        (self.home / "bin" / "exograph").symlink_to(pathlib.Path(BIN).resolve())
        (self.home / "work").mkdir()
        self.env = {
            "PATH": f"{self.home / 'bin'}{os.pathsep}{os.environ['PATH']}",
            "HOME": str(self.home), "TMPDIR": str(self.home / "work"),
            "GIT_CONFIG_NOSYSTEM": "1", "LC_ALL": "C",
        }

    def run_(self, *command, ok=True, **more):
        done = subprocess.run(command, cwd=self.home / "work", env=self.env, text=True,
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=60, **more)
        if ok:
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done

    def test_the_invented_example(self):
        """The block runs as printed, finds one line, and leaves the home folder alone."""
        block = re.search(r"^```sh\n(.*?)^```$", POST, re.S | re.M).group(1)
        before = sorted(p.name for p in self.home.iterdir())
        done = self.run_("sh", "-e", "-c", block)
        answer = json.loads(done.stdout[done.stdout.rindex("\n{\n"):])
        self.assertEqual([hit["loc"]["note"] for hit in answer["hits"]], ["kestrel.md"])
        # 0.1.0 and a source build differ in where they keep the index, both inside `memory`.
        self.assertEqual(sorted(p.name for p in self.home.iterdir()), before)
        made, = (self.home / "work").iterdir()
        self.assertEqual([p.name for p in made.iterdir()], ["memory"])

    def outputs(self):
        """What each row of the table prints, on a memory full of names to look for."""
        repo = self.home / "work" / "quux"
        repo.mkdir()
        (repo / "a.rs").write_text("fn quuxcode() {}\n")
        for args in (["init", "-q"], ["add", "."],
                     ["-c", "user.name=Zed", "-c", "user.email=zed@example.test",
                      "commit", "-qm", "First"]):
            self.run_("git", "-C", str(repo), *args)

        def exograph(*args, ok=True):
            done = self.run_("exograph", *args, ok=ok)
            return done.stdout + done.stderr

        def call(tool, **args):
            return exograph("call", "--root", "memory", "--as", "person:zorblax",
                            tool, json.dumps(args), ok=False)
        out = {"exograph --version": exograph("--version")}
        out["exograph init"] = exograph("init", "--root", "memory", "--name", "zorblax",
                                        "--org", "glimmer", "--repo", str(repo), "--no-clients")
        config = self.home / "work/memory/exograph.toml"
        text = config.read_text()
        self.assertIn("[people.zorblax]\n", text)
        config.write_text(text.replace("[people.zorblax]\n",
                                       '[people.zorblax]\nteams = ["payroll"]\n'))
        out["exograph.toml"] = config.read_text()
        line = {"category": "fact", "text": "The wugs hibernate", "provenance": "stated",
                "unsourced": "invented"}
        self.assertIn("written", call("note_append", note="plinth.md", title="Plinth",
                                      observations=[line]))
        # Before the first sync an answer names what is not indexed yet.
        out["search"] = call("search", query="wugs hibernate")
        out["exograph sync"] = exograph("sync", "--root", "memory")
        out["search"] += call("search", query="wugs hibernate", verbosity="detailed")
        out["search"] += call("search", query="quuxcode", verbosity="detailed")
        self.assertIn("quuxcode", out["search"])
        out["read"] = call("read", note="plinth.md", verbosity="detailed")
        repo_id = json.loads(call("status", verbosity="detailed"))["repos"][0]["repo"]
        code = call("read", repo=repo_id, path="a.rs")
        self.assertIn("quuxcode", code)
        out["read"] += code
        out["status"] = call("status") + call("status", verbosity="detailed")
        done = self.run_("exograph", "credential", "issue", "--root", "memory",
                         "--as", "person:zorblax")
        self.token = json.loads(done.stdout)["token"]
        out["exograph credential issue"] = done.stdout + done.stderr
        out["exograph credential list"] = exograph("credential", "list", "--root", "memory")
        out["exograph repo list"] = exograph("repo", "list", "--root", "memory", ok=False)
        out["exograph ui"] = self.ui()
        # Release 0.1.0 has neither of the last two.
        for name, command in (("exograph repo list", "repo"), ("exograph ui", "ui")):
            if f'unknown command "{command}"' in out[name]:
                del out[name]
        return out

    def ui(self):
        path = self.home / "ui.out"
        with path.open("w") as to:
            server = subprocess.Popen(["exograph", "ui", "--root", "memory", "--port", "0"],
                                      cwd=self.home / "work", env=self.env, stdout=to,
                                      stderr=to, stdin=subprocess.DEVNULL)
        try:
            for _ in range(300):
                if "#token=" in path.read_text() or server.poll() is not None:
                    break
                time.sleep(0.1)
        finally:
            server.send_signal(signal.SIGTERM)
            server.wait(timeout=30)
        return path.read_text()

    def test_the_table(self):
        """Each yes and no in the table is what this build prints."""
        table = re.search(r"^\| Output \| Names \| Folder paths \| Notes \| Token \|\n"
                          r"\|[ -|]+\|\n((?:\|.*\|\n)+)", POST, re.M).group(1)
        said = {}
        for row in table.splitlines():
            name, *cells = [cell.strip() for cell in row.strip("|").split("|")]
            self.assertTrue(set(cells) <= {"yes", "no"} and len(cells) == 4, row)
            said[name.strip("`")] = cells
        printed = self.outputs()
        self.assertEqual(set(said) - set(printed) - {"exograph repo list", "exograph ui"}, set())
        self.assertEqual(set(printed) - set(said), set())
        for name, text in printed.items():
            found = [
                any(name in text for name in ("zorblax", "glimmer", "payroll")),
                any(str(path) in text for path in (self.home, pathlib.Path(BIN).resolve())),
                "plinth" in text.lower() or "wugs" in text,
                self.token in text or re.search(r"#token=\S{8}", text) is not None,
            ]
            with self.subTest(output=name):
                self.assertEqual(said[name], ["yes" if f else "no" for f in found], text)


if __name__ == "__main__":
    unittest.main()
