"""Exercise the change brief with the portable server in a disposable home."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import brief

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "examples/dev-memory"))
from handoff import Handoff, PROJECT, TEAM
from memory import Session

BINARY = Path(os.environ.get("EXOGRAPH_BINARY", "rattle/rust/target/debug/exograph")).resolve()
FILE = "src/map.py"
DEPENDENT = "src/render.py"
OTHER = "example.test/lantern/other"
EXPECTED = {"direct.md", "current.md", "consumer.md", "reviewed.md", "rename.md"}


def line_id(line):
    return hashlib.sha256(line[2:].encode()).hexdigest()[:12]


def size(answer):
    return len(json.dumps(answer, separators=(",", ":")).encode())


def rev(repo):
    return subprocess.check_output(["git", "-C", repo, "rev-parse", "HEAD"], text=True).strip()


class Brief(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        env = patch.dict(os.environ, dict(HOME=str(base), PATH=os.environ["PATH"],
                                         GIT_CONFIG_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1"), clear=True)
        env.start()
        cls.addClassCleanup(env.stop)
        h = cls.h = Handoff(str(BINARY), base)
        cls.repo = base / "code"
        cls.config = base / "scout.json"
        cls.old = rev(cls.repo)
        h.git("mv", "src/overview.py", "src/interim.py")
        h.git("commit", "-qm", "Move overview")
        h.git("mv", "src/interim.py", FILE)
        (cls.repo / "README.md").write_text("# Updated Atlas\n")
        (cls.repo / "icon.bin").write_bytes(b"\0\1")
        (cls.repo / DEPENDENT).write_text("from .map import repo_markers\n")
        h.git("add", "README.md", "icon.bin", DEPENDENT)
        h.git("commit", "-qm", "Rename overview")
        cls.base = rev(cls.repo)
        shutil.copytree(cls.repo, base / "other")
        with (h.root / "exograph.toml").open("a") as out:
            out.write(f'\n[[repo]]\nurl = "file://{base}/other"\nid = "{OTHER}"\nrefs = ["main"]\n')

        pin = f"code://{PROJECT}/{FILE}#repo_markers@{cls.base}"
        direct = f"- [decision] Show all (reason: everyone counts) {pin} #stated src:[[Issue 7]] @m1 (2020-01-01)"
        old = f"- [rule] Use red {pin} #stated (2020-01-01)"
        legacy = f"- [rule] Use text code://{PROJECT}/legacy.py@{'a' * 40} #stated (2020-01-01)"
        replaces = f"replaces [[legacy.md#^{line_id(legacy)}]] as rule #stated"
        guess = f"- [finding] First guess code://{PROJECT}/README.md@{cls.old} #inferred (2020-01-01)"
        reviewed = "- [decision] Use dots #stated (unsourced - owner fiat, call) (2020-01-01)"
        notes = {
            "direct": direct,
            "old": old,
            "current": f"- [supersedes] Use blue replaces [[old.md#^{line_id(old)}]] as rule #stated (2021-01-01)",
            "consumer": "- [decision] Count markers in [[Direct]] #stated (2020-01-01)",
            "render": f"- [rule] Draw labels code://{PROJECT}/{DEPENDENT}@{cls.base} #stated (2020-01-01)",
            "reviewed": reviewed,
            "reviews/code-links": f"- [linked] [[reviewed.md#^{line_id(reviewed)}]] is about {pin} #stated (2022-01-01)",
            "rename": f"- [rule] Sort names code://{PROJECT}/src/overview.py#L1@{cls.old} #stated (2020-01-01)",
            "challenge": f"- [contradiction] Archived too? [[direct.md#^{line_id(direct)}]] #inferred (2022-01-01)",
            "other": f"- [decision] Other project only {pin.replace(PROJECT, OTHER)} #stated (2020-01-01)",
            "unrelated": f"- [decision] Write a guide code://{PROJECT}/README.md@{cls.old} #stated (2020-01-01)",
            "guess": guess,
            "revised": f"- [supersedes] Second guess [[guess.md#^{line_id(guess)}]] #inferred (2021-01-01)",
            "future": f"- [rule] Later only {pin} #stated (2999-01-01)",
            "legacy": legacy,
            "fork-a": f"- [supersedes] Use icons {replaces} (2021-01-01)",
            "fork-b": f"- [supersedes] Use pictures {replaces} (2022-01-01)",
            "inferred": f"- [decision] Guess code://{PROJECT}/legacy.py@{cls.base} #inferred (2020-01-01)",
        }
        for name, line in notes.items():
            h.source(f"{TEAM}/{name}.md", f"# {name.title()}\n\n{line}\n")
        page = f"code://{PROJECT}/page.py@{cls.base}"
        fillers = "".join(f"- [finding] Guess {n} {page} #inferred (2020-01-01)\n" for n in range(50))
        h.source(f"{TEAM}/paged.md", "# Paged\n\n" + fillers + f"- [rule] Last {page} #stated (2020-01-01)\n")
        h.source("person/mara/hidden.md", f"# Hidden\n\n- [decision] Private only {pin} #stated (2020-01-01)\n")
        h.source("org/policy.md", "# Policy\n\n- [decision] Extras in [[Direct]] #stated (2020-01-01)\n")
        h.source("person/theo/notes.md", "# Notes\n\n- [contradiction] "
                 f"Exclude archived [[direct.md#^{line_id(direct)}]] #inferred (2022-01-01)\n")
        h.sync()

    def invoke(self, *args, base="HEAD", repo=PROJECT, config=None, checkout=None, error=False):
        done = subprocess.run([sys.executable, HERE / "brief.py", "--config", config or self.config,
                               "--repo", repo, "--base", base, *args], cwd=checkout or self.repo,
                              capture_output=True, text=True)
        self.assertEqual(done.returncode != 0, error, done.stderr)
        self.assertNotIn("Private only", done.stdout + done.stderr)
        self.assertNotIn("PATCH_BODY", done.stdout + done.stderr)
        self.assertNotIn("Traceback", done.stderr)
        if error:
            self.assertFalse(done.stdout)
            if "--compare" in args and "--diff" in args:
                self.assertIn("Comparison incomplete", done.stderr)
            return done.stderr
        return json.loads(done.stdout)

    def compare(self, prior, *args, **kwargs):
        saved = self.h.base / "before.json"
        saved.write_text(json.dumps(prior))
        return self.invoke("--diff", "--compare", saved, *args, **kwargs)

    def topic(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.h = Handoff(str(BINARY), root)
        self.repo, self.config = root / "code", root / "scout.json"
        (self.repo / DEPENDENT).write_text("# Render\n")
        self.h.git("add", DEPENDENT)
        self.h.git("commit", "-qm", "Add renderer")
        self.h.sync()
        self.h.git("branch", "topic")
        return rev(self.repo)

    def test_integration(self):
        base = self.topic()
        old, new = "src/overview.py", "src/atlas.py"
        self.h.source(f"{TEAM}/original.md", "# Original\n\n"
                      f"- [rule] Keep labels code://{PROJECT}/{old}@{base} #stated (2020-01-01)\n")
        self.h.sync()
        prior = self.invoke("--path", old, "--path", "theme.py")
        self.h.git("mv", old, new)
        (self.repo / "theme.py").write_text("# Palette\n")
        (self.repo / "README.md").write_text("# Unrelated\n")
        self.h.git("add", "-A")
        self.h.git("commit", "-qm", "Rename the overview and add a theme")
        head = rev(self.repo)
        self.h.git("checkout", "-q", "topic")
        (self.repo / old).write_text("# PATCH_BODY\n")
        self.h.git("commit", "-qam", "Update the overview")
        (self.repo / DEPENDENT).write_text("# staged\n")
        self.h.git("add", DEPENDENT)
        (self.repo / DEPENDENT).write_text("# PATCH_BODY\n")
        (self.repo / "untracked").touch()
        pin = f"code://{PROJECT}/{new}@{head}"
        self.h.source(f"{TEAM}/added.md", "# Added\n\n"
                      f"- [decision] Use contrast {pin} code://{PROJECT}/{DEPENDENT}@{head} #stated (2021-01-01)\n")
        for name, path in (("theme", "theme.py"), ("unrelated", "README.md")):
            self.h.source(f"{TEAM}/{name}.md", f"# Note\n\n- [rule] Check {name} "
                          f"code://{PROJECT}/{path}@{head} #stated (2021-01-01)\n")
        self.h.source("person/mara/hidden.md", f"# Hidden\n\n- [rule] Private only {pin} #stated (2021-01-01)\n")
        self.h.sync()
        saved = self.h.base / "before.json"
        saved.write_text(json.dumps(prior))

        def state():
            return (rev(self.repo), saved.read_bytes(), self.h.files(),
                    {p.relative_to(self.repo): p.read_bytes() for p in self.repo.rglob("*") if p.is_file()})

        before = state()
        args = ("--diff", "--compare", saved, "--integration-base", "main")
        result = self.invoke(*args, base=base)
        self.assertEqual(state(), before)
        self.assertEqual(result["base"], base)
        self.assertEqual(result["indexed"], head)
        self.assertEqual(result["paths"], [old, DEPENDENT])
        self.assertEqual(result["integration"], {"base": head, "upstream_changes": [
            {"path": old, "status": "R", "renamed_to": new}, {"path": "theme.py", "status": "A"}]})
        self.assertFalse(result["gaps"])
        self.assertNotIn("README.md", str(result))
        self.assertNotIn("hidden.md", str(result))
        delta = result["comparison"]
        self.assertEqual(delta["untouched_paths"], ["theme.py"])
        self.assertEqual(delta["new_paths"], [DEPENDENT])
        added, original = result["decisions"]
        theme, = delta["untouched_decisions"]
        self.assertEqual([row["loc"]["note"] for row in (added, original, theme)],
                         ["added.md", "original.md", "theme.md"])
        self.assertEqual(added["via"]["path"], DEPENDENT)
        self.assertEqual(added["applies_to"], [old, DEPENDENT])
        self.assertEqual(theme["applies_to"], ["theme.py"])
        self.assertEqual(delta["new_decisions"], [added["loc"], theme["loc"]])
        self.assertEqual(delta["changed_evidence"], [{"loc": original["loc"], "fields": ["via"]}])
        print(f"integration: {len(delta['new_decisions'])} new, {size(result)} bytes", flush=True)
        shutil.rmtree(self.h.root / "index")
        self.h.sync()
        self.assertEqual(self.invoke(*args, base=base), result)
        self.assertEqual(state(), before)

    def test_integration_history_and_access(self):
        base = self.topic()
        path = "src/overview.py"
        self.h.source("person/mara/hidden.md", "# Hidden\n\n"
                      f"- [rule] Formerly visible code://{PROJECT}/{path}@{base} #stated (2020-01-01)\n")
        self.h.sync()
        public = self.invoke("--path", path)
        private = self.invoke("--path", path, config=self.h.base / "helper.json")
        self.assertIn("hidden.md", str(private))
        self.h.git("commit", "--allow-empty", "-qm", "Intermediate")
        middle = rev(self.repo)
        (self.repo / "README.md").write_text("# Upstream only\n")
        self.h.git("commit", "-qam", "Guide")
        self.h.sync()
        self.h.git("checkout", "-q", "topic")
        (self.repo / path).write_text("# PATCH_BODY\n")
        self.h.git("commit", "-qam", "Topic")
        args = ("--integration-base", "main")
        result = self.compare(public, *args, base=base)
        self.assertEqual(result["paths"], [path])
        self.assertEqual(result["no_visible_pin"], [path])
        self.assertFalse(result["gaps"] or result["integration"]["upstream_changes"])
        self.assertFalse(any(result["comparison"].values()))
        restricted = self.compare(private, *args, base=base)
        self.assertIn("Prior reference unavailable in current lookup", restricted["gaps"])
        self.assertNotIn("hidden.md", str(restricted))
        self.assertNotIn("Formerly visible", str(restricted))
        self.invoke("--diff", *args, error=True)
        self.compare(public, *args, base="main", error=True)
        self.compare(public, "--integration-base", "missing", base=base, error=True)
        self.assertIn("visible index", self.compare(public, "--integration-base", middle, base=base, error=True))
        # Same repo and visible index, but the saved base is on a different branch.
        divergent = self.invoke("--path", path)
        self.assertIn("sole merge base", self.compare(divergent, *args, error=True))
        self.h.git("checkout", "-q", "main")
        self.assertIn("sole merge base", self.compare(public, *args, base=base, error=True))

    def test_integration_from_saved_diff(self):
        base = self.topic()
        old, new = "src/overview.py", "src/map.py"
        self.h.git("checkout", "-q", "topic")
        (self.repo / old).write_text("# PATCH_BODY\n")
        (self.repo / DEPENDENT).write_text("# PATCH_BODY\n")
        self.h.git("commit", "-qam", "Topic")
        prior = self.invoke("--diff", base=base)
        self.h.git("checkout", "-q", "main")
        self.h.git("mv", old, new)
        self.h.git("rm", "-q", DEPENDENT)
        self.h.git("commit", "-qm", "Move overview and retire renderer")
        head = rev(self.repo)
        self.h.source(f"{TEAM}/moved.md", "# Map\n\n"
                      f"- [rule] Include legend code://{PROJECT}/{new}@{head} #stated (2021-01-01)\n")
        self.h.sync()
        self.h.git("checkout", "-q", "topic")
        self.assertFalse(self.compare(prior, base=base)["decisions"])
        result = self.compare(prior, "--integration-base", head, base=base)
        self.assertEqual(result["integration"]["upstream_changes"], [
            {"path": old, "status": "R", "renamed_to": new}, {"path": DEPENDENT, "status": "D"}])
        self.assertIn("Upstream deletion or undetected rename", result["gaps"])
        self.assertEqual(result["no_visible_pin"], [DEPENDENT])
        row, = result["decisions"]
        self.assertEqual(row["loc"]["note"], "moved.md")
        self.assertEqual(row["via"]["renamed_to"], new)
        self.assertEqual(row["applies_to"], [old])
        self.assertEqual(result["comparison"]["new_decisions"], [row["loc"]])

    def test_integration_new_route_to_saved_decision(self):
        base = self.topic()
        self.h.source(f"{TEAM}/both.md", "# Both\n\n- [rule] Draw both "
                      f"code://{PROJECT}/{DEPENDENT}@{base} code://{PROJECT}/src/overview.py@{base} "
                      "#stated (2021-01-01)\n")
        self.h.sync()
        prior = self.invoke("--path", DEPENDENT, "--path", "theme.py")
        self.assertEqual(prior["no_visible_pin"], ["theme.py"])
        self.h.git("mv", "src/overview.py", "theme.py")
        self.h.git("commit", "-qm", "Move palette")
        self.h.sync()
        self.h.git("checkout", "-q", "topic")
        (self.repo / "README.md").write_text("# Topic\n")
        for touched in (False, True):
            if touched:
                (self.repo / DEPENDENT).write_text("# Renderer\n")
            result = self.compare(prior, "--integration-base", "main", base=base)
            self.assertEqual(result["integration"]["upstream_changes"],
                             [{"path": "theme.py", "status": "R", "renamed_from": "src/overview.py"}])
            delta = result["comparison"]
            row, = result["decisions"] if touched else delta["untouched_decisions"]
            self.assertEqual(row["via"]["path"], prior["decisions"][0]["via"]["path"])
            self.assertEqual(row["applies_to"], [DEPENDENT, "theme.py"])
            self.assertEqual(row["integration_only"], ["theme.py"])
            self.assertEqual(delta["changed_evidence"], [{"loc": row["loc"], "fields": ["applies_to"]}])
            self.assertFalse(delta["new_decisions"])

    def test_integration_unchanged_route_and_added_topic_path(self):
        base = self.topic()
        old = "src/overview.py"
        self.h.source(f"{TEAM}/both.md", "# Both\n\n- [rule] Draw both "
                      f"code://{PROJECT}/{old}@{base} code://{PROJECT}/{DEPENDENT}@{base} #stated (2021-01-01)\n")
        self.h.sync()
        prior = self.invoke("--path", old)
        (self.repo / "README.md").write_text("# Guide\n")
        self.h.git("commit", "-qam", "Upstream only")
        self.h.sync()
        self.h.git("checkout", "-q", "topic")
        (self.repo / old).write_text("# Topic\n")
        args = ("--integration-base", "main")
        current = self.compare(prior, *args, base=base)
        self.assertNotEqual(current["decisions"][0]["via"]["pin"]["head"],
                            prior["decisions"][0]["via"]["pin"]["head"])
        self.assertFalse(any(current["comparison"].values()))
        (self.repo / DEPENDENT).write_text("# Additional edit\n")
        result = self.compare(prior, *args, base=base)
        row, = result["decisions"]
        self.assertEqual(row["applies_to"], [old, DEPENDENT])
        self.assertEqual(result["comparison"]["changed_evidence"], [{"loc": row["loc"], "fields": ["applies_to"]}])

    def test_integration_new_reviewed_link_without_rename(self):
        base = self.topic()
        rule = f"- [rule] Draw labels code://{PROJECT}/src/overview.py@{base} #stated (2021-01-01)"
        self.h.source(f"{TEAM}/labels.md", f"# Labels\n\n{rule}\n")
        self.h.sync()
        prior = self.invoke("--path", "src/overview.py", "--path", DEPENDENT)
        self.assertEqual(prior["no_visible_pin"], [DEPENDENT])
        self.h.git("commit", "--allow-empty", "-qm", "Review")
        self.h.source(f"{TEAM}/reviews/code-links.md", "# Links\n\n"
                      f"- [linked] [[labels.md#^{line_id(rule)}]] is about "
                      f"code://{PROJECT}/{DEPENDENT}@{rev(self.repo)} #stated (2022-01-01)\n")
        self.h.sync()
        self.h.git("checkout", "-q", "topic")
        args = ("--integration-base", "main")
        result = self.compare(prior, *args, base=base)
        self.assertFalse(result["gaps"] or result["integration"]["upstream_changes"])
        delta = result["comparison"]
        row, = delta["untouched_decisions"]
        self.assertEqual(row["applies_to"], ["src/overview.py", DEPENDENT])
        self.assertFalse(row["integration_only"] or delta["new_decisions"])
        self.assertEqual(delta["changed_evidence"], [{"loc": row["loc"], "fields": ["applies_to"]}])
        del prior["no_visible_pin"]
        self.assertIn("Prior pin coverage unavailable", self.compare(prior, *args, base=base)["gaps"])

    def test_integration_intermediate_name(self):
        base = self.topic()
        old = "src/overview.py"
        prior = self.invoke("--path", old)
        self.h.git("mv", old, "mid.py")
        self.h.git("commit", "-qm", "Intermediate")
        self.h.source(f"{TEAM}/middle.md", "# Middle\n\n"
                      f"- [rule] Keep legend code://{PROJECT}/mid.py@{rev(self.repo)} #stated (2021-01-01)\n")
        self.h.git("mv", "mid.py", "new.py")
        self.h.git("commit", "-qm", "Final")
        head = rev(self.repo)
        self.h.sync()
        self.h.git("checkout", "-q", "topic")
        self.h.git("replace", head, base)
        (self.repo / old).write_text("# Topic\n")
        result = self.compare(prior, "--integration-base", "main", base=base)
        row, = result["decisions"]
        self.assertEqual(row["via"]["renamed_to"], "mid.py")
        self.assertEqual(row["integration_only"], [old])
        self.assertEqual(result["integration"]["upstream_changes"][0]["renamed_to"], "new.py")

    def test_integration_requires_isolated_topic(self):
        base = self.topic()
        prior = self.invoke("--path", DEPENDENT)
        (self.repo / "README.md").write_text("# Upstream\n")
        self.h.git("commit", "-qam", "Guide")
        self.h.sync()
        self.h.git("checkout", "-q", "topic")
        (self.repo / DEPENDENT).write_text("# Topic\n")
        self.h.git("commit", "-qam", "Topic")

        def reject(reason):
            before = {p: p.read_bytes() for p in self.repo.rglob("*") if p.is_file()}
            self.assertIn(reason, self.compare(prior, "--integration-base", "main", base=base, error=True))
            self.assertEqual({p: p.read_bytes() for p in self.repo.rglob("*") if p.is_file()}, before)

        shallow = self.repo / ".git/shallow"
        shallow.write_text(base + "\n")
        reject("full history")
        shallow.unlink()
        for name in ("CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-apply", "rebase-merge", "sequencer"):
            marker = self.repo / ".git" / name
            marker.touch()
            reject("in progress")
            marker.unlink()
        self.h.git("merge", "--no-commit", "main")
        reject("in progress")
        self.h.git("merge", "--abort")
        self.h.git("checkout", "-qb", "side", base + "^")
        self.h.git("commit", "--allow-empty", "-qm", "Independent ancestor")
        for branch in ("main", "topic"):
            self.h.git("checkout", "-q", branch)
            self.h.git("merge", "--no-ff", "-m", "Join side", "side")
        self.h.sync()
        reject("sole merge base")

    def test_integration_squash_and_unmerged_index(self):
        base = self.topic()
        prior = self.invoke("--path", DEPENDENT)
        (self.repo / "README.md").write_text("# Upstream\n")
        self.h.git("commit", "-qam", "Guide")
        self.h.sync()
        self.h.git("checkout", "-q", "topic")
        self.h.git("merge", "--squash", "main")
        self.assertIn("in progress", self.compare(prior, "--integration-base", "main", base=base, error=True))
        (self.repo / "README.md").write_text("# Different\n")
        self.h.git("commit", "-qam", "Topic guide")
        self.h.git("read-tree", "-m", base, "topic", "main")
        self.assertFalse((self.repo / ".git/SQUASH_MSG").exists())
        self.assertIn("in progress", self.compare(prior, "--integration-base", "main", base=base, error=True))
        self.h.git("checkout", "-qf", "--orphan", "unrelated")
        self.h.git("commit", "-qm", "Other root")
        self.assertIn("common ancestor", self.compare(prior, "--integration-base", "main", base=base, error=True))

    def test_integration_rechecks_index(self):
        base = self.topic()
        saved = self.h.base / "proposal.json"
        saved.write_text(json.dumps(self.invoke("--path", DEPENDENT)))
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(self.repo)
        original = Session.must
        statuses = 0

        def advance(session, tool, **args):
            nonlocal statuses
            result = original(session, tool, **args)
            if tool == "status" and args.get("repo") == [PROJECT]:
                statuses += 1
                if statuses == 2:
                    result["repos"][0]["indexed"] = "f" * 40
            return result

        argv = ["brief.py", "--config", str(self.config), "--repo", PROJECT, "--base", base,
                "--diff", "--compare", str(saved), "--integration-base", "main"]
        with patch.object(sys, "argv", argv), patch.object(Session, "must", advance):
            with self.assertRaisesRegex(SystemExit, "visible index"):
                brief.main()

    def test_compare_after_edit(self):
        prior = self.invoke("--path", FILE, "--path", "README.md", "--limit", "20")
        current = next(r["loc"] for r in prior["decisions"] if r["loc"]["note"] == "current.md")
        new = "src/new name.py"
        self.addCleanup(self.h.sync)
        source = self.h.root / "vaults" / TEAM / "sources/issue-7.md"
        correction = source.parents[1] / "correction.md"
        self.addCleanup(correction.unlink)
        correction.write_text("# Correction\n\n- [supersedes] Use green replaces "
                              f"[[current.md#^{current['line_id']}]] as rule #stated (2023-01-01)\n")
        for path in (source, self.repo / DEPENDENT, self.repo / "icon.bin"):
            self.addCleanup(path.write_bytes, path.read_bytes())
            path.write_bytes(path.read_bytes() + b"# PATCH_BODY\n")
        self.h.git("mv", FILE, new)
        self.addCleanup(self.h.git, "mv", new, FILE)
        self.h.sync()
        before = self.h.files()
        result = self.compare(prior, "--limit", "20")
        self.assertEqual(before, self.h.files())
        self.assertNotIn("Other project", str(result))
        self.assertNotIn("Use blue", str(result))
        self.assertNotIn("Write a guide", str(result))
        self.assertFalse(result["gaps"])
        delta = result.pop("comparison")
        self.assertEqual(result, self.invoke("--diff", "--limit", "20"))
        self.assertEqual(delta["new_paths"], ["icon.bin", new, DEPENDENT])
        self.assertEqual(delta["untouched_paths"], ["README.md"])
        rows = {r["loc"]["note"]: r for r in result["decisions"]}
        self.assertEqual(rows.keys(), EXPECTED - {"current.md"} | {"correction.md", "render.md"})
        self.assertEqual(delta["new_decisions"], [rows[n]["loc"] for n in ("render.md", "correction.md")])
        self.assertEqual(delta["superseded"], [current])
        self.assertEqual(delta["changed_evidence"], [{"loc": rows["direct.md"]["loc"], "fields": ["source_versions"]}])
        self.assertEqual(rows["direct.md"]["source_versions"][0]["vault"], TEAM)
        self.assertEqual(rows["direct.md"]["source_versions"][0]["note"], "sources/issue-7.md")
        self.assertEqual(rows["direct.md"]["source_versions"][0]["checksum"],
                         "sha256:" + hashlib.sha256(source.read_bytes()).hexdigest())
        self.assertEqual(rows["correction.md"]["statement"], "Use green")
        print(f"recheck: {len(rows)} current, {len(delta['new_decisions'])} new, "
              f"{size(dict(result, comparison=delta))} bytes", flush=True)
        shutil.rmtree(self.h.root / "index")
        self.h.sync()
        self.assertEqual(self.compare(prior, "--limit", "20"), dict(result, comparison=delta))
        direct = rows["direct.md"]["loc"]
        correction.write_text(correction.read_text() + "- [supersedes] Limit markers replaces "
                              f"[[direct.md#^{direct['line_id']}]] as decision #stated (2023-01-01)\n")
        self.h.sync()
        again = self.compare(prior, "--limit", "20")
        self.assertEqual(again["comparison"]["superseded"], [current, direct])

    def test_compare_coverage(self):
        prior = self.invoke("--path", FILE)
        self.compare(dict(prior, repo=OTHER), error=True)
        self.compare(dict(prior, base=self.old), error=True)
        self.compare(prior, base="missing", error=True)
        self.compare(dict(prior, decisions=[{}]), error=True)
        self.compare(dict(prior, paths=["../map.py"]), error=True)
        self.compare(dict(prior, extra="x" * 65536), error=True)
        self.compare(None, error=True)
        self.invoke("--path", FILE, "--compare", "missing", error=True)
        self.invoke("--diff", "--compare", "missing", error=True)
        empty = self.compare(prior)
        self.assertEqual(empty["comparison"]["untouched_paths"], [FILE])
        self.assertFalse(empty["gaps"])
        path = self.repo / FILE
        self.addCleanup(path.write_bytes, path.read_bytes())
        path.write_bytes(path.read_bytes() + b"# PATCH_BODY\n")
        unchanged = self.compare(prior)["comparison"]
        self.assertFalse(any(unchanged.values()))
        legacy = self.invoke("--path", FILE)
        for row in legacy["decisions"]:
            del row["source_versions"]
        self.assertIn("Prior source versions unavailable", self.compare(legacy)["gaps"])
        self.assertIn("Prior brief incomplete", self.compare(self.invoke("--path", FILE, "--limit", "1"))["gaps"])
        self.assertIn("Current decisions omitted", self.compare(prior, "--limit", "1")["gaps"])
        self.addCleanup(self.h.sync)
        for name in ("sources/issue-7.md", "reviewed.md"):
            path = self.h.root / "vaults" / TEAM / name
            self.addCleanup(path.write_bytes, path.read_bytes())
            path.unlink()
        self.h.sync()
        result = self.compare(prior)
        self.assertIn("Unresolved source citation", result["gaps"])
        self.assertIn("Prior reference unavailable in current lookup", result["gaps"])
        self.assertNotIn("Use dots", str(result))
        self.assertEqual(result["comparison"]["changed_evidence"][0]["fields"], ["sources", "source_versions"])
        direct = prior["decisions"][0]["loc"]
        correction = self.h.root / "vaults" / TEAM / "amendment.md"
        self.addCleanup(correction.unlink)
        correction.write_text("# Amendment\n\n- [supersedes] Hide archived replaces "
                              f"[[direct.md#^{direct['line_id']}]] as decision #stated (2023-01-01)\n")
        self.h.sync()
        result = self.compare(prior)
        self.assertIn(direct, result["comparison"]["superseded"])
        self.assertIn("Unresolved source citation", result["gaps"])

    def test_compare_current_access_only(self):
        prior = json.loads(subprocess.check_output(
            [sys.executable, HERE / "brief.py", "--config", self.h.base / "helper.json",
             "--repo", PROJECT, "--base", "HEAD", "--path", FILE, "--limit", "20"], cwd=self.repo))
        self.assertIn("hidden.md", str(prior))
        path = self.repo / FILE
        self.addCleanup(path.write_bytes, path.read_bytes())
        path.write_bytes(path.read_bytes() + b"# PATCH_BODY\n")
        result = self.compare(prior)
        self.assertIn("Prior reference unavailable in current lookup", result["gaps"])
        self.assertNotIn("hidden.md", str(result))
        self.assertFalse(result["comparison"]["new_decisions"])

    def test_compare_byte_limit_keeps_only_displayed_citations(self):
        path = self.repo / FILE
        self.addCleanup(path.write_bytes, path.read_bytes())
        path.write_bytes(path.read_bytes() + b"# PATCH_BODY\n")
        prior = self.invoke("--path", "planned")
        prior["no_visible_pin"] = []
        # Synthetic untouched paths take up most of the comparison's byte budget.
        prior["paths"] = [("x" * 194 + "/") * 10 + str(i) for i in range(32)]
        result = self.compare(prior)
        self.assertLessEqual(size(result) + 1, 65536)
        self.assertIn("Current decisions omitted", result["gaps"])
        self.assertTrue(result["decisions"])
        self.assertEqual(result["comparison"]["new_decisions"], [r["loc"] for r in result["decisions"]])
        integrated = self.compare(prior, "--integration-base", "HEAD")
        self.assertLessEqual(size(integrated) + 1, 65536)
        self.assertIn("Current decisions omitted", integrated["gaps"])
        self.assertTrue(integrated["decisions"])
        self.assertEqual(integrated["comparison"]["new_decisions"], [r["loc"] for r in integrated["decisions"]])
        path.write_bytes(path.read_bytes().removesuffix(b"# PATCH_BODY\n"))
        prior["paths"][-1] = FILE
        result = self.compare(prior)
        delta = result["comparison"]
        self.assertLessEqual(size(result) + 1, 65536)
        self.assertIn("Untouched decisions omitted", result["gaps"])
        self.assertTrue(delta["untouched_decisions"])
        self.assertEqual(delta["new_decisions"], [r["loc"] for r in delta["untouched_decisions"]])

    def test_compare_moved_and_repeated_lines(self):
        self.addCleanup(self.h.sync)
        note = self.h.root / "vaults" / TEAM / "render.md"
        self.addCleanup(note.write_bytes, note.read_bytes())
        path = self.repo / DEPENDENT
        self.addCleanup(path.write_bytes, path.read_bytes())
        path.write_bytes(path.read_bytes() + b"# PATCH_BODY\n")
        prior = self.invoke("--path", DEPENDENT)
        note.write_text("\n" + note.read_text())
        self.h.sync()
        result = self.compare(prior)
        self.assertEqual(result["comparison"]["changed_evidence"][0]["fields"], ["loc", "via"])
        self.assertFalse(result["comparison"]["new_decisions"])
        moved = self.invoke("--path", DEPENDENT)
        single = note.read_bytes()
        note.write_text(note.read_text() + note.read_text().splitlines()[-1] + "\n")
        self.h.sync()
        repeated = self.invoke("--path", DEPENDENT)
        self.assertEqual(len(repeated["decisions"]), 2)
        self.assertFalse(any(self.compare(repeated)["comparison"].values()))
        with self.subTest("added copy"):
            delta = self.compare(moved)["comparison"]
            self.assertEqual(delta["new_decisions"], [repeated["decisions"][1]["loc"]])
            self.assertFalse(delta["changed_evidence"])
        with self.subTest("added copy before the exact match"):
            note.write_bytes(single[1:] + single.splitlines()[-1] + b"\n")
            self.h.sync()
            delta = self.compare(moved)["comparison"]
            self.assertEqual([loc["lines"] for loc in delta["new_decisions"]], [[3, 3]])
            self.assertFalse(delta["changed_evidence"])
        with self.subTest("removed copy"):
            note.write_bytes(single)
            self.h.sync()
            self.assertIn("Prior reference unavailable in current lookup", self.compare(repeated)["gaps"])

    def test_compare_missing_reference_on_untouched_path(self):
        prior = self.invoke("--path", FILE, "--path", "README.md", "--limit", "20")
        self.addCleanup(self.h.sync)
        path = self.repo / FILE
        self.addCleanup(path.write_bytes, path.read_bytes())
        path.write_bytes(path.read_bytes() + b"# PATCH_BODY\n")
        self.assertFalse(self.compare(prior)["gaps"])
        note = self.h.root / "vaults" / TEAM / "unrelated.md"
        self.addCleanup(note.write_bytes, note.read_bytes())
        note.unlink()
        self.h.sync()
        result = self.compare(prior)
        self.assertIn("Prior reference unavailable in current lookup", result["gaps"])
        self.assertEqual(result["comparison"]["untouched_paths"], ["README.md"])
        self.assertEqual(result["decisions"], self.invoke("--diff")["decisions"])
        self.assertNotIn("unrelated.md", str(result))

    def test_compare_changes_on_untouched_paths(self):
        prior = self.invoke("--path", FILE, "--path", DEPENDENT, "--path", "planned.py", "--limit", "20")
        self.addCleanup(self.h.sync)
        path = self.repo / DEPENDENT
        self.addCleanup(path.write_bytes, path.read_bytes())
        path.write_bytes(path.read_bytes() + b"# PATCH_BODY\n")
        source = self.h.root / "vaults" / TEAM / "sources/issue-7.md"
        self.addCleanup(source.write_bytes, source.read_bytes())
        source.write_text(source.read_text() + "m2 Updated guidance\n")
        rule = self.h.root / "vaults" / TEAM / "new.md"
        self.addCleanup(rule.unlink)
        rule.write_text(f"# New\n\n- [rule] Label pins code://{PROJECT}/{FILE}@{self.base} #stated (2021-01-01)\n"
                        f"- [rule] Keep legend code://{PROJECT}/planned.py@{self.base} #stated (2021-01-01)\n")
        self.h.sync()
        result = self.compare(prior, "--limit", "20")
        self.assertEqual(result["decisions"], self.invoke("--diff")["decisions"])
        fresh = self.invoke("--path", FILE, "--path", "planned.py", "--limit", "20")
        expected = [row for row in fresh["decisions"] if row["loc"]["note"] in ("new.md", "direct.md")]
        self.assertEqual(len(expected), 3)
        delta = result["comparison"]
        self.assertEqual(delta["new_decisions"], [r["loc"] for r in expected if r["loc"]["note"] == "new.md"])
        self.assertEqual(delta["changed_evidence"], [{"loc": expected[0]["loc"], "fields": ["source_versions"]}])
        self.assertEqual(delta["untouched_decisions"], expected)
        limited = self.compare(prior, "--limit", "1")
        self.assertIn("Untouched decisions omitted", limited["gaps"])
        self.assertEqual(limited["comparison"]["untouched_decisions"], expected[:1])
        self.assertFalse(limited["comparison"]["new_decisions"])

    def test_compare_edited_rule_without_git_changes(self):
        prior = self.invoke("--path", DEPENDENT)
        self.addCleanup(self.h.sync)
        note = self.h.root / "vaults" / TEAM / "render.md"
        self.addCleanup(note.write_bytes, note.read_bytes())
        note.write_text(note.read_text().replace("Draw labels", "Draw icons"))
        self.h.sync()
        result = self.compare(prior)
        self.assertEqual(result["decisions"], [])
        fresh = self.invoke("--path", DEPENDENT)
        self.assertEqual(result["comparison"]["new_decisions"], [fresh["decisions"][0]["loc"]])
        self.assertEqual(result["comparison"]["untouched_decisions"], fresh["decisions"])
        self.assertNotIn("Draw labels", str(result))

    def test_first_five(self):
        # One path, same identity. Score unique relevant note names in the first five rows.
        config = self.h.configs["scout"]
        with Session(config, [config["person"], config["agent"]]) as session:
            baseline = session.must("links", repo=PROJECT, path=FILE, direction="in",
                                    kind=["anchor"], verbosity="detailed", limit=50)
        self.assertFalse(baseline["more"])
        hits = EXPECTED.intersection(e["from"]["note"] for e in baseline["edges"][:5])
        print(f"path only: {len(hits)}/5, {size(baseline)} bytes", flush=True)
        self.assertEqual(hits, {"direct.md"})
        before = self.h.files()
        brief = self.invoke("--path", FILE)
        self.assertEqual(before, self.h.files())
        self.assertEqual(brief["base"], self.base)
        rows = {r["loc"]["note"]: r for r in brief["decisions"][:5]}
        print(f"brief: {len(EXPECTED.intersection(rows))}/5, {size(brief)} bytes", flush=True)
        self.assertEqual(rows.keys(), EXPECTED)
        self.assertEqual(list(rows), ["direct.md", "current.md", "consumer.md", "reviewed.md", "rename.md"])
        self.assertFalse(brief["gaps"])
        self.assertTrue(all(r["loc"]["vault"] == TEAM for r in rows.values()))
        direct = rows["direct.md"]
        self.assertEqual(direct["reason"], "everyone counts")
        self.assertEqual(direct["sources"][0]["at"], "m1")
        self.assertEqual(direct["conflicts"][0]["loc"]["note"], "challenge.md")
        self.assertEqual(len(direct["conflicts"]), 1)
        self.assertEqual(direct["via"]["kind"], "direct")
        self.assertEqual(rows["current.md"]["via"]["kind"], "replacement")
        self.assertEqual(rows["consumer.md"]["via"]["kind"], "indirect")
        self.assertEqual(rows["reviewed.md"]["via"]["kind"], "indirect")
        self.assertEqual(rows["rename.md"]["via"]["pin"]["drift"], "gone")
        self.assertEqual(rows["rename.md"]["via"]["renamed_from"], "src/overview.py")
        self.assertNotIn("Use red", str(brief))
        self.assertNotIn("Other project", str(brief))
        with Session(config, [config["person"], config["agent"]]) as session:
            for row in rows.values():
                note, code = [session.must(call["tool"], **call["arguments"]) for call in row["inspect"]]
                self.assertEqual(note["lines"][0]["loc"]["line_id"], row["loc"]["line_id"])
                self.assertEqual(code["loc"]["repo"], PROJECT)
        shutil.rmtree(self.h.root / "index")
        self.h.sync()
        self.assertEqual(self.invoke("--path", FILE), brief)

    def test_diff_and_limit(self):
        f = self.repo / FILE
        original = f.read_bytes()
        try:
            f.write_bytes(original + b"# PATCH_BODY\n")
            result = self.invoke("--diff", "--limit", "1")
            self.assertEqual(result["paths"], [FILE])
            self.assertEqual(len(result["decisions"]), 1)
            self.assertEqual(result["omitted"], 4)
        finally:
            f.write_bytes(original)

    def test_staged_rename(self):
        new = "src/new name.py"
        self.h.git("mv", FILE, new)
        try:
            result = self.invoke("--diff")
            self.assertEqual(result["paths"], [FILE, new])
            self.assertEqual(result["no_visible_pin"], [new])
            self.assertEqual({r["loc"]["note"] for r in result["decisions"]}, EXPECTED)
        finally:
            self.h.git("mv", new, FILE)

    def test_truncated_rename_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            history = Handoff(str(BINARY), Path(tmp))
            path = "src/overview.py"
            for i in range(9):
                new = f"src/move{i}.py"
                history.git("mv", path, new)
                history.git("commit", "-qm", "Move file")
                path = new
            result = self.invoke("--path", path, checkout=history.base / "code")
            self.assertIn("Incomplete rename chain", result["gaps"])

    def test_unknown_evidence_and_competing_replacements(self):
        result = self.invoke("--path", "legacy.py", "--path", "new.py")
        self.assertEqual(result["no_visible_pin"], ["new.py"])
        self.assertIn("Unresolved code pin", result["gaps"])
        a, b = result["decisions"]
        self.assertEqual([a["statement"], b["statement"]], ["Use icons", "Use pictures"])
        for left, right in [(a, b), (b, a)]:
            self.assertEqual(left["conflicts"][0]["loc"], right["loc"])
            self.assertEqual(left["via"]["pin"]["drift"], "unresolved")

    def test_historical_base(self):
        result = self.invoke("--path", "src/overview.py", base=self.old)
        self.assertEqual(result["indexed"], self.base)
        self.assertEqual(result["base"], self.old)
        self.assertTrue(result["gaps"])
        self.assertEqual([r["loc"]["note"] for r in result["decisions"]], ["rename.md"])

    def test_paged_anchors(self):
        result = self.invoke("--path", "page.py")
        self.assertEqual([r["statement"] for r in result["decisions"]], ["Last"])
        self.assertEqual(result["decisions"][0]["loc"]["lines"], [53, 53])

    def test_other_checkout_with_identical_history(self):
        config = self.config.with_name("other.json")
        config.write_text(json.dumps(dict(self.h.configs["scout"], project=OTHER)))
        result = self.invoke("--path", FILE, repo=OTHER, config=config, checkout=self.h.base / "other")
        self.assertEqual([r["loc"]["note"] for r in result["decisions"]], ["other.md"])

    def test_relations_resolve_only_in_their_own_vault(self):
        config = self.h.configs["scout"]
        with Session(config, [config["person"], config["agent"]]) as session:
            for vault, note in [("org", "policy.md"), ("person/theo", "notes.md")]:
                self.assertIsNotNone(session.note(vault, note))
                links = session.must("links", vault=vault, note=note, direction="out", kind=["relation"])
                self.assertEqual(links["edges"], [])

    def test_drift_and_inferred_replacement(self):
        result = self.invoke("--path", "README.md")
        self.assertEqual([r["statement"] for r in result["decisions"]], ["Write a guide"])
        self.assertEqual(result["decisions"][0]["via"]["pin"]["drift"], "changed")
        self.assertFalse(result["gaps"])

    def test_no_match_and_errors(self):
        result = self.invoke("--path", "new file.py")
        self.assertEqual(result["no_visible_pin"], ["new file.py"])
        self.assertEqual(result["decisions"], [])
        self.assertFalse(result["gaps"])
        self.invoke("--path", FILE, repo=OTHER, error=True)
        self.invoke("--path", FILE, base="unknown-ref", error=True)
        self.invoke("--path", "../map.py", error=True)
        self.invoke("--path", FILE, "--diff", error=True)
        self.invoke("--path", FILE, "--limit", "0", error=True)
        self.invoke("--path", FILE, checkout=self.repo / ".git", error=True)


if __name__ == "__main__":
    unittest.main()
