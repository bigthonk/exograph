#!/usr/bin/env python3
"""Hold the Rattle field report to the sources it cites.

    python3 docs/launch/rattle-story/story_test.py

Needs Python 3.9+, Git with this repository's full history, and rustc. No network,
no Rattle. reproduce.sh runs the proofs themselves.
"""

import hashlib
import json
import re
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
EARLIER = "0daa01b4b08934e288796104a1d8dc4240648cc7"
CURRENT = "c6a0cb7d1b5d4e003fa97a8317cde922213b3c93"
RATTLE = "3237c1496bb7566637d2bacf51c67d8c984d4e56"
GATE = "rattle/rt/crates/exo_notes_gate/src/gate.rt"
REPO = "https://github.com/bigthonk/exograph"
ARTICLE = (HERE / "article.md").read_text(encoding="utf-8")
COMMUNITY = (HERE / "community.md").read_text(encoding="utf-8")
LINKEDIN = (HERE / "linkedin.txt").read_text(encoding="utf-8")
README = (HERE / "README.md").read_text(encoding="utf-8")
SCRIPT = (HERE / "reproduce.sh").read_text(encoding="utf-8")
REPORT = json.loads((HERE / "proof-report.json").read_text(encoding="utf-8"))
PROSE = {"article.md": ARTICLE, "community.md": COMMUNITY, "linkedin.txt": LINKEDIN}


def git(*args, cwd=ROOT):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, encoding="utf-8").stdout


def source(revision, path):
    return git("show", f"{revision}:{path}")


def listing(text):
    """`Gate::notes`, from its signature to the end of its body."""
    start = text.index("    pub fn notes(&self, vault: VVault)")
    return text[start:text.index("\n    }\n", start)]


def slug(heading):
    return re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")


def table(text):
    """The rows of the results table, without emphasis."""
    rows = re.findall(r"^\| (As written|Always empty|First match only) \| (.+?) \| (.+?) \|$", text, re.M)
    return {name: (earlier.strip("*"), current.strip("*")) for name, earlier, current in rows}


class Sources(unittest.TestCase):
    def test_excerpts_are_the_pinned_lines(self):
        found = re.findall(r"<!-- excerpt (\w{40}) (\S+) (\d+)-(\d+) -->\n```\w+\n(.*?)```", ARTICLE, re.S)
        self.assertEqual([f[0] for f in found], [EARLIER, CURRENT])
        self.assertEqual(ARTICLE.count("<!-- excerpt"), len(found))
        for revision, path, start, end, excerpt in found:
            lines = source(revision, path).splitlines()[int(start) - 1:int(end)]
            self.assertEqual(excerpt.rstrip("\n"), textwrap.dedent("\n".join(lines)))
            self.assertIn(f"{REPO}/blob/{revision}/{path}#L{start}-L{end}", ARTICLE)

    def test_links_into_the_repository_exist_at_a_pinned_revision(self):
        links = [link for text in (*PROSE.values(), README) for link in re.findall(re.escape(REPO) + r"/(?:blob|tree)/[^)\s]+", text)]
        self.assertTrue(links)
        for link in links:
            kind, revision, path = re.fullmatch(re.escape(REPO) + r"/(blob|tree)/(\w+)/?(.*)", link).groups()
            with self.subTest(link):
                self.assertIn(revision, (EARLIER, CURRENT))
                path, _, fragment = path.partition("#")
                self.assertEqual(git("cat-file", "-t", f"{revision}:{path}").strip(), kind)
                if lines := re.fullmatch(r"L(\d+)-L(\d+)", fragment):
                    self.assertLess(int(lines[1]), int(lines[2]))
                    self.assertLessEqual(int(lines[2]), len(source(revision, path).splitlines()))
                elif fragment:
                    headings = re.findall(r"^#+ (.+)$", source(revision, path), re.M)
                    self.assertIn(fragment, [slug(h) for h in headings])

    def test_links_to_rattle_name_the_revision_that_ran(self):
        for name, text in PROSE.items():
            for revision in re.findall(r"github\.com/anthropics/rattle/(?:blob|tree)/([^/)]+)", text):
                self.assertEqual(revision, RATTLE, name)

    def test_the_portable_listing_returns_a_range(self):
        path = "rattle/rust/crates/exo_notes/src/gate.rs"
        lines = source(CURRENT, path).splitlines()[524:536]
        self.assertIn("pub fn notes(&self)", lines[0])
        self.assertIn("for id in first..end {", lines[3])

    def test_the_size_of_the_change(self):
        merge = "50e5b002bc001ac23bbdd6dac14383aaa42f8780"
        rows = [line.split("\t") for line in git("diff", "--numstat", f"{merge}^1", merge).splitlines()]
        self.assertEqual((sum(int(a) + int(d) for a, d, _ in rows), len(rows)), (157, 7))
        self.assertIn("changed 157 lines across seven\nfiles", ARTICLE)
        # The body of the listing is the same before and after.
        before, after = (listing(source(r, GATE)).split("\n    {\n", 1)[1] for r in (f"{merge}^1", merge))
        self.assertEqual(before, after)


class Experiment(unittest.TestCase):
    def test_patches_change_the_listing_and_nothing_else(self):
        push = "                out.push(VNote { id: i as u32 });\n"
        test = "if p.notes[i].vault == vault.v {"
        edits = {
            "always-empty": lambda body: body.replace(push, ""),
            "first-match-only": lambda body: body.replace(test, "if out.is_empty() && " + test[3:]),
        }
        for name, edit in edits.items():
            for revision in (EARLIER, CURRENT):
                with self.subTest(name, revision=revision), tempfile.TemporaryDirectory() as folder:
                    original = source(revision, GATE)
                    file = Path(folder, GATE)
                    file.parent.mkdir(parents=True)
                    file.write_text(original, encoding="utf-8")
                    git("init", "--quiet", cwd=folder)
                    git("apply", str(HERE / f"{name}.patch"), cwd=folder)
                    changed = original.replace(listing(original), edit(listing(original)))
                    self.assertNotEqual(changed, original)
                    self.assertEqual(file.read_text(encoding="utf-8"), changed)

    def test_the_script_expects_what_the_tables_say(self):
        expected = {"As written": ("accepted", "accepted"),
                    "Always empty": ("accepted", "rejected"),
                    "First match only": ("accepted", "rejected")}
        for name in ("article.md", "community.md"):
            self.assertEqual(table(PROSE[name]), expected, name)
        self.assertIn(f"earlier={EARLIER}\ncurrent={CURRENT}\nrattle_rev={RATTLE}\n", SCRIPT)
        names = {"As written": "original listing", "Always empty": "always-empty", "First match only": "first-match-only"}
        printed = [f"{contract} contract, {names[name]}: {expected[name][i]}"
                   + (" at loop-i-preserved" if expected[name][i] == "rejected" else "")
                   for i, contract in enumerate(("earlier", "current")) for name in expected]
        self.assertIn("```text\n" + "\n".join(printed) + "\n```", README)
        self.assertIn("goal loop-i-preserved, line 480 : gate-impl-Gate-notes.loop-i", ARTICLE)
        self.assertIn("goal loop-i-preserved, line 480 : gate-impl-Gate-notes.loop-i", SCRIPT)

    def test_the_example_prints_what_the_article_shows(self):
        with tempfile.TemporaryDirectory() as folder:
            program = str(Path(folder, "listing"))
            subprocess.run(["rustc", "--edition", "2024", "-D", "warnings", str(HERE / "listing.rs"), "-o", program],
                           cwd=ROOT, check=True)
            printed = subprocess.run([program], check=True, capture_output=True, encoding="utf-8").stdout
        self.assertIn(f"```text\n{printed}```", ARTICLE)


class Report(unittest.TestCase):
    def test_it_is_whole_and_names_the_revisions(self):
        body = {key: value for key, value in REPORT.items() if key != "id"}
        canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        self.assertEqual(REPORT["id"], "sha256:" + hashlib.sha256(canonical.encode()).hexdigest())
        self.assertEqual(REPORT["state"], "finished")
        self.assertEqual(REPORT["source"]["exograph"]["revision"], CURRENT)
        self.assertEqual(REPORT["source"]["rattle"]["revision"], RATTLE)
        self.assertEqual(REPORT["source"]["exograph"]["dirty"], [])
        self.assertEqual(REPORT["source"]["rattle"]["dirty"], [])

    def test_it_says_what_the_article_says(self):
        self.assertIn("All 37 native crates build", ARTICLE)
        self.assertIn("all 74 test targets", ARTICLE)
        self.assertEqual(REPORT["verdict"]["result"], "passed with exceptions")
        self.assertEqual(REPORT["scope"], {"patterns": ["//..."], "exclude": []})
        targets = {target["label"]: target for target in REPORT["targets"]}
        native = [t for label, t in targets.items() if label.startswith("//rt/crates/") and t["role"] == "crate"]
        self.assertEqual(len(native), 37)
        for target in native:
            self.assertEqual(target["build"], "built", target["label"])
            self.assertTrue(target["proving"]["proved"], target["label"])
            self.assertEqual(target["proving"]["unproved_modules"], [], target["label"])
            self.assertEqual(target["proving"]["axioms"], [], target["label"])
        self.assertEqual(targets["//rt/crates/exograph:exograph_rt"]["rule"], "_binary")
        unproved = {label for label, t in targets.items()
                    if t["role"] == "crate" and (t["proving"]["unproved_modules"] or t["proving"]["unproved_test_modules"])}
        self.assertEqual(unproved, {f"//rust/crates/{n}:{n}" for n in ("exo_config", "exo_graph", "exo_notes", "exo_syntax")})
        tests = [t for t in REPORT["targets"] if t["role"] == "test"]
        self.assertEqual((len(tests), {t["test"] for t in tests}), (74, {"passed"}))


class Wording(unittest.TestCase):
    def test_headlines_name_no_version(self):
        for name, text in PROSE.items():
            headline = text.splitlines()[0]
            self.assertIn("An empty list passed our proof", headline, name)
            self.assertNotRegex(headline, r"\d", name)

    def test_each_text_keeps_the_proof_to_the_native_build(self):
        for name, text in PROSE.items():
            flat = " ".join(text.split())
            self.assertRegex(flat, r"no proof carries over to them|neither the 0\.1\.0 release nor the Cargo-built rewrite inherits it"
                                   r"|It doesn’t carry over to the binary you can download or to anything Cargo builds", name)
            self.assertRegex(flat, "research preview", name)
            self.assertRegex(flat, "not security audited", name)

    def test_open_slots_are_the_ones_the_guide_lists(self):
        self.assertEqual(re.findall(r"SLOT (\S+)", ARTICLE), ["571-A"])
        self.assertIn("SLOT 571-A", README)
        for name in ("community.md", "linkedin.txt"):
            self.assertEqual(re.findall(r"\{\{(\w+)\}\}", PROSE[name]), ["ARTICLE_URL"], name)
            self.assertNotIn("SLOT", PROSE[name])
        self.assertNotRegex(ARTICLE + COMMUNITY + LINKEDIN, r"@@|TODO|TBD")

    def test_linkedin_is_short_plain_text(self):
        self.assertLessEqual(len(LINKEDIN), 3000)
        self.assertNotRegex(LINKEDIN, r"\]\(|\*\*|^#|`")


if __name__ == "__main__":
    unittest.main()
