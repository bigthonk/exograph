#!/usr/bin/env python3
"""Tests of pages.py on small repositories made here. No network beyond this machine.

    python3 scripts/pages/pages_test.py
"""

import contextlib
import http.server
import io
import os
import pathlib
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest import mock

import pages

PAGE = """<!doctype html><html lang="en"><head><title>{0}</title>
<link rel="canonical" href="https://exograph.ai/{0}">
<meta property="og:url" content="https://exograph.ai/{0}">
<meta property="og:image" content="https://exograph.ai/social/card.png">
</head><body>{0}</body></html>
"""
SITE = {
    "index.html": PAGE.format(""),
    "atlas/index.html": PAGE.format("atlas/"),
    "early-access/index.html": PAGE.format("early-access/"),
    "start/index.html": PAGE.format("start/"),
    "launch-hero/atlas.svg": "<svg/>",
    "robots.txt": "User-agent: *",
    "sitemap.xml": "<urlset/>",
    "demo/index.html": PAGE.format("demo/"),
    "scenarios/index.html": "<!doctype html><title>Stories</title>",
    "favicon.svg": "<svg xmlns='http://www.w3.org/2000/svg'/>",
    "style.css": "body { color: black }\n",
    "social/card.png": b"\x89PNG\r\n\x1a\n\xff\x00",
}
KEPT_BACK = {
    "README.md": "source",
    "demo/README.md": "source",
    "demo/replay.test.mjs": "test",
    "layout-tests/homepage.mjs": "test",
    "tests/fixture.html": "names bigthonk.github.io",
    "social/card.svg": "<svg/>",
}


class Repository(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        self.repo = self.root / "repo"
        self.git("init", "-q", str(self.repo), at=self.root)
        self.exports = 0

    def git(self, *args, at=None):
        who = ["-c", "user.name=Test", "-c", "user.email=test@example.test", "-c", "commit.gpgsign=false"]
        done = subprocess.run(["git", *who, *args], cwd=at or self.repo, check=True, capture_output=True)
        return done.stdout.decode().strip()

    def write(self, changes):
        for name, content in changes.items():
            path = self.repo / "site" / name
            if content is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content if isinstance(content, bytes) else content.encode())

    def commit(self, changes):
        self.write(changes)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "change")
        return self.git("rev-parse", "HEAD")

    def export(self, revision="HEAD"):
        self.exports += 1
        out = self.root / f"export-{self.exports}"
        return out, *pages.export(self.repo, revision, out)

    def problems_with(self, changes):
        """What the export says of the good site with these changes."""
        self.commit(SITE | changes)
        return self.export()[2]


class Export(Repository):
    def test_holds_the_public_files_and_the_revision(self):
        head = self.commit(SITE | KEPT_BACK)
        out, commit, problems = self.export()
        self.assertEqual(problems, [])
        self.assertEqual(commit, head)
        self.assertEqual(pages.files(out), sorted([*SITE, "revision.txt"]))
        self.assertEqual((out / "revision.txt").read_text(), head + "\n")
        self.assertEqual((out / "social/card.png").read_bytes(), SITE["social/card.png"])

    def test_reads_the_commit_and_not_the_working_tree(self):
        first = self.commit(SITE)
        self.commit({"style.css": "later"})
        self.write({"style.css": "not committed", "notes.txt": "not committed"})
        out, commit, problems = self.export(first)
        self.assertEqual((commit, problems), (first, []))
        self.assertEqual((out / "style.css").read_text(), SITE["style.css"])
        self.assertFalse((out / "notes.txt").exists())

    def test_refuses_a_folder_with_something_in_it(self):
        self.commit(SITE)
        out = self.root / "full"
        out.mkdir()
        (out / "old.html").write_text("old")
        with self.assertRaises(pages.Failure):
            pages.export(self.repo, "HEAD", out)

    def test_refuses_what_is_not_a_public_file(self):
        for name in ("key.pem", ".env", "demo/.hidden.html", "notes", "revision.txt"):
            with self.subTest(name):
                problems = self.problems_with({name: "x"})
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(f"site/{name}: ", problems[0])
                self.commit({name: None})

    def test_refuses_a_link_out_of_the_site(self):
        self.write(SITE)
        os.symlink("/etc/hostname", self.repo / "site/host.txt")
        out, _, problems = (self.commit({}), *self.export())[1:]
        self.assertEqual(problems, ["site/host.txt: not a regular file"])
        self.assertFalse((out / "host.txt").exists())

    def test_refuses_a_missing_route_or_picture(self):
        self.commit(SITE)
        for name in ("scenarios/index.html", "atlas/index.html", "start/index.html",
                     "early-access/index.html", "launch-hero/atlas.svg", "sitemap.xml", "robots.txt"):
            with self.subTest(name):
                self.commit({name: None})
                self.assertEqual(self.export()[2], [f"{name}: missing from the export"])
                self.commit({name: SITE[name]})


class Addresses(Repository):
    def test_refuses_the_old_address_in_any_text(self):
        for name in ("robots.txt", "sitemap.xml", "agents/guide.md", "copy.js", "demo/demo.css"):
            with self.subTest(name):
                problems = self.problems_with({name: "https://BigThonk.github.io/exograph/"})
                self.assertEqual(problems, [f"{name}: names the old address bigthonk.github.io"])
                self.commit({name: None})

    def test_refuses_a_page_that_gives_another_address(self):
        good = SITE["demo/index.html"]
        for wrong in ("https://exograph.ai/", "http://exograph.ai/demo/", "https://www.exograph.ai/demo/",
                      "https://exograph.ai/demo/index.html", ""):
            for what in ('rel="canonical" href="', 'property="og:url" content="'):
                with self.subTest(what + wrong):
                    page = good.replace(what + "https://exograph.ai/demo/", what + wrong)
                    self.assertNotEqual(page, good)
                    problems = self.problems_with({"demo/index.html": page})
                    self.assertEqual(len(problems), 1, problems)
                    self.assertIn(f"is '{wrong}', not https://exograph.ai/demo/", problems[0])

    def test_refuses_a_picture_that_is_not_exported(self):
        for wrong in ("https://exograph.ai/social/other.png", "social/card.png"):
            page = SITE["index.html"].replace("https://exograph.ai/social/card.png", wrong)
            problems = self.problems_with({"index.html": page})
            self.assertEqual(problems, [f"index.html: og:image is '{wrong}', which the export does not hold"])

    def test_looks_at_every_name_for_a_picture(self):
        for name in ("og:image", "og:image:url", "og:image:secure_url", "twitter:image", "twitter:image:src"):
            tag = f'<meta name="{name}" content="https://exograph.ai/none.png">'
            problems = self.problems_with({"scenarios/index.html": tag})
            self.assertEqual(problems, [
                f"scenarios/index.html: {name} is 'https://exograph.ai/none.png', which the export does not hold"])

    def test_launch_pages_must_give_their_address_and_picture(self):
        for name in ("index.html", "atlas/index.html", "start/index.html", "early-access/index.html"):
            with self.subTest(name):
                problems = self.problems_with({name: "<!doctype html><title>Page</title>"})
                self.assertEqual(problems, [f"{name}: has no {what}" for what in ("canonical", "og:url", "og:image")])


class Served(Repository):
    def setUp(self):
        super().setUp()
        self.commit(SITE)
        self.out, _, problems = self.export()
        self.assertEqual(problems, [])

    def serve(self, folder):
        """The address of a server on `folder`, which stands in for the live site."""
        def handler(*args):
            return pages.Quiet(*args, directory=str(folder))
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}/"

    def other(self, changes):
        """A later export with `changes`, served."""
        self.commit(changes)
        out = self.export()[0]
        return out, self.serve(out)

    def copy(self):
        """The same export, served from a folder of its own."""
        out = self.root / "copy"
        shutil.copytree(self.out, out)
        return out, self.serve(out)

    def test_an_export_passes_on_a_local_server(self):
        self.assertEqual(pages.check_local(self.out), [])

    def test_an_older_site_fails(self):
        _, base = self.other({"style.css": "older"})
        self.assertEqual(pages.look(self.out, base, live=False), [
            f"{base}revision.txt: does not serve the exported file",
            f"{base}style.css: does not serve the exported file",
        ])

    def test_a_missing_page_fails_at_each_of_its_addresses(self):
        out, base = self.copy()
        (out / "demo/index.html").unlink()
        (out / "demo").rmdir()
        self.assertEqual(pages.look(self.out, base, live=False), [
            f"{base}{name}: answered 404, expected 200" for name in ("demo/index.html", "demo/", "demo")
        ])

    def test_a_published_source_file_fails(self):
        out, base = self.copy()
        (out / "README.md").write_text("source")
        self.assertEqual(pages.look(self.out, base, live=False, absent=["README.md", "demo/README.md"]),
                         [f"{base}README.md: answered 200, expected 404"])

    def test_a_page_served_as_another_kind_fails(self):
        _, base = self.copy()
        with mock.patch.dict(pages.Quiet.extensions_map, {".html": "text/plain"}):
            problems = pages.look(self.out, base, live=False)
        self.assertIn(f"{base}demo/: served as text/plain, expected text/html", problems)

    def test_no_answer_fails(self):
        problems = pages.look(self.out, "http://127.0.0.1:1/", live=False, absent=["README.md"])
        self.assertGreater(len(problems), len(pages.files(self.out)))
        self.assertTrue(all("gave no answer" in problem for problem in problems), problems)
        self.assertIn("README.md", problems[-1])

    def test_an_answer_cut_short_fails(self):
        def cut(handler):
            handler.send_response(200)
            handler.send_header("Content-Length", "100")
            handler.end_headers()
            handler.wfile.write(b"part")
        with mock.patch.object(pages.Quiet, "do_GET", cut):
            problems = pages.look(self.out, self.serve(self.out), live=False)
        self.assertTrue(problems and all("gave no answer" in problem for problem in problems), problems)

    def test_the_live_check_follows_the_redirects(self):
        _, base = self.other({"style.css": SITE["style.css"] + " "})
        right = {base + "demo": base + "demo/"}
        wrong = {base + "scenarios": base + "demo/"}
        with mock.patch.object(pages, "REDIRECTS", right):
            self.assertEqual(len(pages.look(self.out, base, live=True)), 2)
        with mock.patch.object(pages, "REDIRECTS", right | wrong):
            problems = pages.look(self.out, base, live=True)
        self.assertEqual(problems[2:], [f"{base}scenarios: ended at {base}scenarios/, expected {base}demo/"])

    def test_the_live_check_waits_until_the_site_is_right(self):
        answers = [["old"], ["old"], []]
        with mock.patch.object(pages, "look", side_effect=lambda *a, **k: answers.pop(0)), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(pages.check_live(self.out, wait=60, pause=0), [])
        self.assertEqual(answers, [])
        with mock.patch.object(pages, "look", return_value=["old"]) as look:
            self.assertEqual(pages.check_live(self.out, wait=0, absent=["README.md"]), ["old"])
        look.assert_called_once_with(self.out, "https://exograph.ai/", live=True, absent=["README.md"])

    def test_compare_names_what_changes(self):
        """The live site is an older commit: one file differs, one is new, one goes away."""
        self.commit({"style.css": "older", "favicon.svg": None, "gone.html": "x", "gone.test.mjs": "x"})
        live = self.export()[0]
        self.commit({"style.css": "newer", "favicon.svg": "<svg/>", "gone.html": None})
        out = self.export()[0]
        lines = pages.compare(self.repo, out, self.serve(live))
        self.assertEqual([line for line in lines if not line.startswith("same ")], [
            "removed  gone.html", "new      favicon.svg", "changed  revision.txt", "changed  style.css"])
        self.assertIn("same     index.html", lines)

    def test_compare_says_when_it_cannot_know_what_is_removed(self):
        live, base = self.copy()
        for content in (None, "no-such-commit"):
            with self.subTest(content):
                (live / "revision.txt").unlink()
                if content:
                    (live / "revision.txt").write_text(content)
                lines = pages.compare(self.repo, self.out, base)
                self.assertTrue(lines[0].startswith("unknown  which files would be removed ("), lines)
                (live / "revision.txt").write_text("")


class CommandLine(Repository):
    def run_in_repo(self, *args):
        before = os.getcwd()
        os.chdir(self.repo)
        try:
            with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
                return pages.main([str(arg) for arg in args]), out.getvalue() + err.getvalue()
        finally:
            os.chdir(before)

    def test_exit_statuses(self):
        self.commit(SITE | KEPT_BACK)
        out = self.root / "out"
        self.assertEqual(self.run_in_repo("export", "HEAD", out)[0], 0)
        self.assertEqual(self.run_in_repo("check", out)[0], 0)
        (out / "README.md").write_text("source")
        status, said = self.run_in_repo("check", out)
        self.assertEqual(status, 1)
        self.assertIn("/README.md: answered 200, expected 404", said)
        (out / "README.md").unlink()
        with mock.patch.object(pages, "look", return_value=[]) as look:
            self.assertEqual(self.run_in_repo("check", out, "--live")[0], 0)
        look.assert_called_once_with(str(out), "https://exograph.ai/", live=True, absent=sorted(KEPT_BACK))
        self.assertEqual(self.run_in_repo("export", "HEAD", out)[0], 2)
        self.assertEqual(self.run_in_repo("export", "no-such-commit", self.root / "none")[0], 2)
        self.assertEqual(self.run_in_repo("check", self.repo)[0], 2)
        # Not every file system takes a name that is not UTF-8, so it goes to the index only.
        blob = self.git("rev-parse", "HEAD:site/style.css").encode()
        subprocess.run(["git", "update-index", "-z", "--index-info"], cwd=self.repo, check=True,
                       input=b"100644 " + blob + b"\tsite/\xff.txt\0")
        self.git("commit", "-q", "-m", "odd name")
        self.assertEqual(self.run_in_repo("export", "HEAD", self.root / "odd")[0], 2)
        self.git("read-tree", "HEAD^")
        self.commit({"index.html": SITE["index.html"].replace("exograph.ai", "bigthonk.github.io/exograph")})
        status, said = self.run_in_repo("export", "HEAD", self.root / "stale")
        self.assertEqual(status, 1)
        self.assertIn("FAILED index.html: names the old address", said)


if __name__ == "__main__":
    unittest.main()
