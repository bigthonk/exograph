#!/usr/bin/env python3
"""Runs both commands against a real `exograph serve` on invented code and notes.

    EXOGRAPH_BINARY=... python3 examples/dev-memory/test_dev_memory.py"""
from concurrent.futures import ThreadPoolExecutor
import datetime
import fcntl
import hashlib
import io
import json
import os
from contextlib import redirect_stdout
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import check
import handoff
import links
import memory
import recall
import save
from memory import Session, Stop, REPO, REVIEWS

HERE = Path(__file__).resolve().parent
BINARY = os.environ.get("EXOGRAPH_BINARY") or str(REPO / "rattle/rust/target/release/exograph")
PROJECT = "example.test/lantern/atlas"
VAULT = "person/mara"
NOTE = "vaults/person/mara/decisions/overview.md"
FILES = {
    "src/overview.py": "def repo_markers(anchors):\n    \"\"\"The repositories the overview draws.\"\"\"\n"
                       "    return sorted({a.repo for a in anchors})\n\n\ndef load_rows(path):\n    return open(path)\n",
    "src/palette.py": "GOLD = '#c90'\n\n\ndef load_rows(path):\n    return []\n",
    "src/canvas/__init__.py": "\"\"\"Draws the map.\"\"\"\n",
    "docs/architecture.md": "# How it is built\n\n## Lanterns and tides\n\nA lantern is a saved place.\n",
    "README.md": "# Atlas\n",
    "src/limits.py": "LIMIT = 200\nMAX_LIMIT = 300\nGAP = 'a  b'\n",
    "src/wide.py": "WIDE = '" + "x" * 400_000 + "'\n",
}
ISSUE = ("# Issue 7\n\nm1 mara: Show every indexed repository in the overview, because a repository "
         "nobody wrote about yet is still worth opening.\n")
OLD = {
    "markers": "The overview draws what repo_markers returns",
    "rows": "Rows come from load_rows",
    "canvas": "The Canvas redraws on every pan",
    "tides": "Tides are recomputed at midnight",
    "none": "We meet on Mondays",
}
# Stands in for the server: passes every call on, and says when it passed on a write.
RELAY = """#!%s
import subprocess, sys
server = subprocess.Popen([%r] + sys.argv[1:], stdin=subprocess.PIPE)
for line in sys.stdin.buffer:
    server.stdin.write(line)
    server.stdin.flush()
    if b'"note_append"' in line:
        open(%r, "w").close()
server.stdin.close()
sys.exit(server.wait())
"""
PRIVATE = "Mara is leaving the project in March"


def git(where, *args):
    env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
    return subprocess.run(["git", "-C", str(where), "-c", "user.name=Mara", "-c", "user.email=mara@example.test",
                           *args], check=True, capture_output=True, text=True, env=env).stdout.strip()


def commit(repo, files):
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "change")
    return git(repo, "rev-parse", "HEAD")


def sync(root):
    subprocess.run([BINARY, "sync", "--root", str(root)], check=True, capture_output=True)


class DevMemory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shell = mock.patch.dict(os.environ)
        shell.start()
        cls.addClassCleanup(shell.stop)
        for name in [n for n in os.environ if n.startswith("GIT_")]:
            del os.environ[name]        # so that no git here works on a repository of the shell's
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        base = Path(cls.tmp.name)
        (base / "code").mkdir()
        git(base / "code", "init", "-q", "-b", "main")
        cls.base, cls.first = base, commit(base / "code", FILES)
        (base / "seed").mkdir()
        (base / "seed/exograph.toml").write_text(
            'schema = 2\norganisation = "lantern"\n[people.mara]\nteams = ["map"]\n[people.theo]\nteams = ["map"]\n'
            '[agents.helper]\nowner = "person:mara"\n[agents.outsider]\nowner = "person:theo"\n'
            '[[repo]]\nurl = "file://%s"\nid = "%s"\nrefs = ["main"]\n' % (base / "code", PROJECT))
        for vault in ("person/mara", "team/map"):
            source = base / "seed/vaults" / vault / "sources/issue-7.md"
            source.parent.mkdir(parents=True)
            source.write_text(ISSUE)
        sync(base / "seed")
        with Session(cls.config(base / "seed"), ["person:mara"]) as mara:
            mara.must("note_append", vault=VAULT, note="log.md", title="Log", observations=[
                {"category": "fact" if k != "none" else "rule", "text": t, "provenance": "stated",
                 "sources": [{"title": "Issue 7"}], "date": "2026-11-0%d" % n}
                for n, (k, t) in enumerate(OLD.items(), 1)])
            mara.must("note_append", vault=VAULT, note="private.md", title="Private", observations=[
                {"category": "decision", "text": PRIVATE, "provenance": "stated", "unsourced": "to myself"}])

    @classmethod
    def config(cls, root, **more):
        return dict({"project": PROJECT, "root": str(root), "person": "person:mara", "agent": "agent:helper",
                     "vault": VAULT, "capture": "ask", "binary": BINARY}, **more)

    def setUp(self):
        self.root = self.base / self.id().rsplit(".", 1)[1]
        shutil.copytree(self.base / "seed", self.root)
        self.addCleanup(shutil.rmtree, self.root)
        self.cfg = self.config(self.root)

    # ---- helpers

    def finding(self, **more):
        return dict({"category": "finding", "provenance": "inferred",
                     "text": "The overview can only draw a repository that some anchor names",
                     "code": [{"target": "src/overview.py#repo_markers", "shows": "a.repo for a in anchors"}],
                     "related": ["https://github.com/example/atlas/issues/7"]}, **more)

    def proposal(self, *claims, **more):
        decision = {"category": "decision", "provenance": "stated", "text": "The overview shows every indexed repository",
                    "sources": [{"title": "Issue 7", "at": "m1", "quote": "Show every indexed repository"}]}
        return dict({"note": "decisions/overview.md", "title": "Overview",
                     "claims": list(claims) or [decision, self.finding()], "read_not_cited": ["src/palette.py"]}, **more)

    def run_check(self, proposal, vault=VAULT, **config):
        config = dict(self.cfg, **config)
        with Session(config, [config["person"], config["agent"]]) as m:
            args, *rest = check.check(m, proposal, vault)
        return args, check.preview(config, vault, proposal, args, *rest)

    def refused(self, saying, *claims, **more):
        with self.assertRaises(Stop) as why:
            self.run_check(self.proposal(*claims, **more))
        self.assertIn(saying, str(why.exception))

    def send(self, args):
        """Writes checked lines as the assistant, to set up what a test is about."""
        with Session(self.cfg, ["person:mara", "agent:helper"]) as m:
            return m.must("note_append", **args)

    def save(self, proposal, *options, config=None):
        """What the assistant does: the check, and after the person said save, the printed command."""
        preview = self.cli("check.py", *options, stdin=json.dumps(proposal), config=config).stdout
        code = re.search(r"save\.py ([0-9a-f]{16})", preview).group(1)
        return code, self.cli("save.py", code, *options, stdin=json.dumps(proposal), config=config)

    def files(self, root=None):
        root = root or self.root
        return {str(p.relative_to(root)): p.read_bytes()
                for p in sorted((root / "vaults").rglob("*")) if p.is_file() and ".git" not in p.parts}

    def names(self, *roots):
        """What lies at the top of these memories."""
        return {name for root in roots for name in os.listdir(root)}

    def review(self, *answers, config=None):
        """A review with the answers typed in order. Returns what was printed and counted."""
        typed, out = iter(answers), io.StringIO()
        with redirect_stdout(out):
            counts, _ = links.review(config or self.cfg, VAULT, ask=lambda prompt: next(typed, "stop"))
        return out.getvalue(), dict(counts)

    def suggested(self):
        with Session(self.cfg, ["person:mara"]) as m:
            return links.suggestions(m, VAULT)

    def cli(self, script, *args, stdin="", config=None):
        path = self.root / "opt-in.json"
        path.write_text(json.dumps(config or self.cfg))
        return subprocess.run([sys.executable, str(HERE / script), "--config", str(path), *args],
                              input=stdin, capture_output=True, text=True)

    # ---- capture

    def test_a_finding_is_saved_with_its_anchor_issue_and_author(self):
        before = self.files()
        args, preview = self.run_check(self.proposal())
        self.assertEqual(self.files(), before, "a check writes nothing")
        self.assertIn("\u201cShow every indexed repository\u201d", preview)
        self.assertIn("src/overview.py:1-3 at " + self.first[:12], preview)
        self.assertIn("person/mara (private)", preview)
        _, saved = self.save(self.proposal())
        self.assertEqual((saved.returncode, saved.stderr), (0, ""))
        self.assertIn("Saved, and read back:", saved.stdout)
        self.assertIn("person/mara / decisions/overview.md:", saved.stdout)
        with Session(self.cfg, ["person:mara"]) as fresh:
            decision, finding = fresh.note(VAULT, "decisions/overview.md")["lines"]
            anchor = "code://%s/src/overview.py#repo_markers@%s" % (PROJECT, self.first)
            self.assertEqual([a["anchor"] for a in finding["anchors"]], [anchor])
            self.assertEqual(finding["anchors"][0]["drift"], "none")
            self.assertIn("anchors", fresh.must("read", anchor=anchor)["text"])
            self.assertIn("see https://github.com/example/atlas/issues/7", finding["text"])
            self.assertEqual((decision["provenance"], finding["provenance"]), ("stated", "inferred"))
            self.assertEqual(decision["anchors"], [], "a decision stands without code")
            self.assertEqual(finding["author"]["chain"], ["person:mara", "agent:helper"])
            # The palette was read and not cited. The preview says so, and no edge leads to it.
            edges = fresh.must("links", vault=VAULT, note="decisions/overview.md",
                               line_id=finding["loc"]["line_id"], direction="out", limit=50)["edges"]
        self.assertIn("Read, and not cited: src/palette.py", preview)
        paths = {kind: {e["to"].get("path") for e in edges if e["kind"] == kind} for kind in ("anchor", "evidence")}
        self.assertEqual(paths["anchor"], {"src/overview.py"})
        self.assertNotIn("src/palette.py", paths["evidence"])

    def test_a_fresh_reader_gets_from_the_question_to_the_code_and_the_replacement(self):
        self.send(self.run_check(self.proposal())[0])

        def ask():
            with Session(self.cfg, ["person:mara", "agent:helper"]) as fresh:
                hits = fresh.must("search", query="overview indexed repository", scope=["notes"], verbosity="detailed")["hits"]
                line = next(h["line"] for h in hits if h.get("line", {}).get("category") == "decision")
                body = fresh.note(VAULT, line["loc"]["note"])
                now = [l for l in body["lines"] if memory.standing(l)]
                return [(l["category"], memory.claim(l["text"]), [a["anchor"] for a in l["anchors"]]) for l in now]
        self.assertEqual([c for c, _, _ in ask()], ["decision", "finding"])
        with Session(self.cfg, ["person:mara"]) as m:
            old = m.note(VAULT, "decisions/overview.md")["lines"][0]["loc"]
        later = {"category": "decision", "provenance": "stated", "text": "The overview hides archived repositories",
                 "unsourced": "review call", "supersedes": {"note": old["note"], "line_id": old["line_id"]}}
        args, preview = self.run_check(self.proposal(later))
        self.assertIn("replaces  person/mara / decisions/overview.md", preview)
        self.assertNotIn("title", args)
        self.send(args)
        self.assertEqual([(c, t) for c, t, _ in ask()], [
            ("finding", self.finding()["text"]), ("supersedes", "The overview hides archived repositories")])
        self.refused("superseded already", later)

    def test_what_does_not_support_a_claim_is_refused(self):
        code = lambda **c: self.finding(code=[dict({"target": "src/overview.py#repo_markers", "shows": "a.repo"}, **c)])
        self.refused("no line of", code(target="src/palette.py", shows="a.repo for a in anchors"))
        self.refused("has no src/nowhere.py", code(target="src/nowhere.py"))
        self.refused("has no src/overview.py#gone", code(target="src/overview.py#gone"))
        self.refused("no line of", code(target="src/limits.py", shows="LIMIT = 20"))
        self.refused("no line of", code(target="src/limits.py", shows="_LIMIT = 300"))
        self.refused("no line of", code(target="src/limits.py", shows="GAP = 'a b'"))
        self.refused("too long to be served whole", code(target="src/wide.py", shows="WIDE"))
        self.refused("whole commit id", code(commit=self.first[:12]))
        self.refused("has no src/overview.py#repo_markers at 000000000000", code(commit="0" * 40))
        self.refused("both cited and not cited", self.finding(), read_not_cited=["src/overview.py"])
        self.refused("states nothing", self.finding(provenance="stated"))
        self.refused("no evidence", self.finding(code=[]))
        self.refused("does not say", self.finding(sources=[{"title": "Issue 7", "quote": "Hide them"}]))
        self.refused("needs at", self.finding(sources=[{"title": "Issue 7", "at": 1, "quote": "Show"}]))
        self.refused("no one message m2", self.finding(sources=[{"title": "Issue 7", "at": "m2", "quote": "Show"}]))
        self.refused("has no source", self.finding(sources=[{"title": "Log", "quote": "We meet"}]))
        self.refused("unsourced is for", self.finding(code=[], unsourced="chat"))
        self.refused("full URL", self.finding(related=["#7"]))
        self.refused("out of the text", self.finding(text="It is so #stated"))
        self.refused("takes only", self.finding(confidence="high"))
        for wrong in ({"provenance": "observed"}, {"category": "Finding"}, {"date": "yesterday"}, {"date": 2026}):
            self.refused("cannot be", self.finding(**wrong))
        self.refused("note cannot be", note="decisions/overview.txt")
        for path in ("reviews/code-links.md", "Reviews/Code-Links.md", "sources/new.md", "Sources/new.md", ".exograph/new.md", "a/../new.md", "/new.md", "-new.md"):
            self.refused("note cannot be", note=path)
        self.refused("same as an earlier claim", self.finding(), self.finding(text=self.finding()["text"] + "."))

    def test_repeats_are_dropped_and_neighbours_are_shown(self):
        args, _ = self.run_check(self.proposal())
        self.send(args)
        again, preview = self.run_check(self.proposal())
        self.assertIsNone(again)
        self.assertIn("Nothing new to save.", preview)
        self.assertNotIn("save.py", preview)
        reworded = self.finding(text="Only anchors decide which repository the overview can draw")
        args, preview = self.run_check(self.proposal(reworded))
        self.assertIn("also cited by person/mara / decisions/overview.md", preview)
        self.assertIn("compare   person/mara / decisions/overview.md", preview)
        # A preview made before somebody else wrote is refused by the server.
        self.send(self.run_check(self.proposal(self.finding(text="A new thing about the overview")))[0])
        with self.assertRaisesRegex(Stop, "(?i)checksum|changed"):
            self.send(args)

    def test_two_quotes_of_one_source_cite_it_once(self):
        quotes = [{"title": "Issue 7", "quote": q} for q in ("every indexed repository", "still worth opening")]
        args, preview = self.run_check(self.proposal(self.finding(code=[], provenance="stated", sources=quotes)))
        self.assertEqual(args["observations"][0]["sources"], [{"title": "Issue 7"}])
        self.assertTrue(all(q["quote"] in preview for q in quotes))
        self.send(args)

    def test_off_denied_and_shared(self):
        proposal = json.dumps(self.proposal())
        before = self.files()
        off = {k: v for k, v in self.cfg.items() if k != "capture"}
        for config, saying in ((off, "Capture is off"), (dict(self.cfg, capture="always"), 'capture is "off" or "ask"'),
                               (dict(self.cfg, vault="team/map"), "--share team/map"),
                               (dict(self.cfg, vault="person/theo"), "not a vault this session can write to"),
                               (dict(self.cfg, agent="agent:outsider"), "did not answer"),
                               (dict(self.cfg, project="example.test/other/code"), "is not indexed")):
            result = self.cli("check.py", stdin=proposal, config=config)
            self.assertEqual((result.returncode, result.stdout), (1, ""), config)
            self.assertIn(saying, result.stderr)
        with self.assertRaisesRegex(Stop, "development memory is off"):
            memory.load(self.root / "none.json")
        shared = self.cli("check.py", "--share", "team/map", stdin=proposal)
        self.assertIn("SHARED with everyone", shared.stdout)
        self.assertNotIn(PRIVATE, shared.stdout)
        self.assertEqual(self.files(), before)

    def test_a_shared_preview_shows_nothing_of_a_private_vault(self):
        secret = self.finding(text="The overview can only draw a repository until Mara leaves the project")
        self.send(self.run_check(self.proposal(secret, note="secret.md"))[0])
        self.assertIn("until Mara leaves", self.run_check(self.proposal(self.finding()))[1])
        for vault_shown in (self.run_check(self.proposal(self.finding()), vault="team/map")[1],
                            self.cli("check.py", "--share", "team/map", stdin=json.dumps(self.proposal())).stdout):
            self.assertIn("SHARED", vault_shown)
            for part in ("Mara leaves", "secret.md", "person/mara /"):
                self.assertNotIn(part, vault_shown)

    def test_a_shared_preview_names_only_files_of_the_project(self):
        read = ["src/palette.py#vaults/person/mara/layoffs.md", "vaults/person/mara/layoffs.md"]
        shared = self.run_check(self.proposal(self.finding(), read_not_cited=read), vault="team/map")[1]
        self.assertIn("src/palette.py, and 1 not shown here", shared)
        self.assertNotIn("layoffs", shared)
        self.assertIn("layoffs", self.run_check(self.proposal(self.finding(), read_not_cited=read))[1])

    def test_words_are_compared_as_they_are_written(self):
        prose = "The rule is\n  GAP = 'a  b' for all"
        self.assertTrue(memory.holds(prose, "The rule is GAP"))
        self.assertFalse(memory.holds(prose, "GAP = 'a b'"))
        self.assertFalse(memory.holds("One.\n\nTwo.", "One. Two."))
        self.assertFalse(memory.holds("One.\n\nTwo.", "One.  Two."))
        docs = [self.finding(text="For rollback see https://docs.example.org/v%d" % n) for n in (1, 2)]
        self.assertEqual(len(self.run_check(self.proposal(*docs))[0]["observations"]), 2)
        self.refused("related links", self.finding(text="Broken, see https://github.com/example/atlas/issues/7"))
        deeper = "The code is at see https://github.com/example/atlas/pull/7%s"
        parts = [self.finding(text=deeper % part) for part in ("/files", "#issuecomment-1")]
        self.assertEqual(len(self.run_check(self.proposal(*parts))[0]["observations"]), 2)
        wide, tight = (self.finding(text="The separator is 'a%sb'" % gap) for gap in ("  ", " "))
        self.send(self.run_check(self.proposal(wide, note="gap.md", title="Gap"))[0])
        self.assertIn("Nothing new", self.run_check(self.proposal(wide))[1])
        self.assertEqual(len(self.run_check(self.proposal(tight))[0]["observations"]), 1)
        upper, lower = (self.finding(text="The variable is " + name) for name in ("HTTP_PROXY", "http_proxy"))
        self.send(self.run_check(self.proposal(upper))[0])
        args, shown = self.run_check(self.proposal(lower))
        self.assertEqual(len(args["observations"]), 1)
        self.assertIn("compare", shown)
        self.assertEqual(len(self.run_check(self.proposal(upper, lower, note="both.md"))[0]["observations"]), 1)

    def test_a_replacement_does_not_repeat_a_standing_line(self):
        with Session(self.cfg, ["person:mara"]) as m:
            old = m.note(VAULT, "private.md")["lines"][0]["loc"]
        self.send(self.run_check(self.proposal())[0])
        again = dict(self.proposal()["claims"][0], supersedes={"note": old["note"], "line_id": old["line_id"]})
        self.refused("recorded already at", again)
        with Session(self.cfg, ["person:mara"]) as m:       # the same words twice, as by hand
            words = m.note(VAULT, "private.md")["lines"][0]["text"]
            twin = memory.claim(words)
            for name in ("a.md", "z.md"):
                m.must("note_append", vault=VAULT, note=name, title=name, observations=[
                    {"category": "rule", "text": twin, "provenance": "stated", "unsourced": "chat"}])
            lines = {name: m.note(VAULT, name)["lines"][0]["loc"] for name in ("a.md", "z.md")}
        for loc in lines.values():
            self.refused("recorded already at", self.finding(text=twin, supersedes={"note": loc["note"], "line_id": loc["line_id"]}))

    def empty_root(self, name):
        """A memory of its own, set up from nothing, with the project indexed and empty vaults."""
        root = self.root / name
        root.mkdir()
        shutil.copy(self.root / "exograph.toml", root)
        sync(root)
        return root

    def test_an_approved_save_goes_only_to_the_memory_it_was_previewed_for(self):
        one, two = self.empty_root("one"), self.empty_root("two")
        seen = []
        for root in (one, two):
            with Session(self.config(root), ["person:mara", "agent:helper"]) as m:
                seen.append((m.must("status", repo=None)["server"], m.head(), self.files(root)))
        self.assertEqual(seen[0], seen[1], "nothing a client can look at tells them apart")
        mine = self.proposal(self.finding())
        preview = self.cli("check.py", stdin=json.dumps(mine), config=self.config(one)).stdout
        self.assertNotIn("note_append", preview, "no call that some other connection could send")
        code = re.search(r"save\.py ([0-9a-f]{16})", preview).group(1)
        wrong = self.cli("save.py", code, stdin=json.dumps(mine), config=self.config(two))
        self.assertEqual((wrong.returncode, wrong.stdout), (1, ""))
        self.assertIn("not what the preview showed", wrong.stderr)
        self.assertEqual((self.files(one), self.files(two)), (seen[0][2], seen[1][2]))
        # Another memory put in its place, at the same path, is another memory.
        one.rename(self.root / "aside")
        shutil.copytree(self.root / "aside", one)
        moved = self.cli("save.py", code, stdin=json.dumps(mine), config=self.config(one))
        self.assertIn("not what the preview showed", moved.stderr)
        self.assertEqual(self.files(one), seen[0][2])
        shutil.rmtree(one)
        (self.root / "aside").rename(one)
        right = self.cli("save.py", code, stdin=json.dumps(mine), config=self.config(one))
        self.assertEqual((right.returncode, right.stderr), (0, ""))
        self.assertIn(NOTE, self.files(one))
        self.assertEqual(self.files(two), seen[1][2])

    def save_held_at_the_lock(self, config, held, change):
        """An approved save that waits for the write lock of `held` while `change` happens."""
        mine = json.dumps(self.proposal(self.finding()))
        asked, relay = self.root / "asked", self.root / "relay"
        relay.write_text(RELAY % (sys.executable, BINARY, str(asked)))
        relay.chmod(0o755)
        config = dict(config, binary=str(relay))
        code = re.search(r"save\.py ([0-9a-f]{16})", self.cli("check.py", stdin=mine, config=config).stdout).group(1)
        with open(held / ".lock", "w") as lock, ThreadPoolExecutor(1) as other:
            fcntl.flock(lock, fcntl.LOCK_EX)
            saving = other.submit(self.cli, "save.py", code, stdin=mine, config=config)
            while not asked.exists() and not saving.done():
                time.sleep(0.01)
            time.sleep(0.5)             # the server has the call, and gets to the lock
            self.assertFalse(saving.done(), "the save waits")
            change()
            fcntl.flock(lock, fcntl.LOCK_UN)
            return saving.result()

    def two_alike(self):
        """Pairs of memories that look the same: with no vault yet, and with notes."""
        yield self.empty_root("one"), self.empty_root("two")
        yield tuple(Path(shutil.copytree(self.base / "seed", self.root / name)) for name in ("three", "four"))

    def test_a_link_switched_while_a_save_waits_does_not_move_it(self):
        for one, two in self.two_alike():
            with self.subTest(one.name):
                link, before = self.root / ("to-" + one.name), self.files(two)
                link.symlink_to(one)

                def switch():
                    link.unlink()
                    link.symlink_to(two)
                saved = self.save_held_at_the_lock(self.config(link), one, switch)
                self.assertEqual(self.files(two), before, "nothing reaches the other memory")
                self.assertEqual((saved.returncode, saved.stderr), (0, ""))
                self.assertIn("Saved, and read back:", saved.stdout)
                self.assertIn(NOTE, self.files(one))

    def test_a_directory_replaced_while_a_save_waits_gets_nothing(self):
        for one, two in self.two_alike():
            with self.subTest(one.name):
                aside = self.root / ("was-" + one.name)
                before, there = self.files(one), self.names(one, two)
                self.assertEqual(self.files(two), before)

                def replace():
                    one.rename(aside)
                    two.rename(one)
                saved = self.save_held_at_the_lock(self.config(one), one, replace)
                self.assertEqual(self.files(one), before, "nothing reaches the other memory")
                self.assertEqual(self.files(aside), before)
                self.assertEqual((saved.returncode, saved.stdout), (1, ""))
                self.assertIn("Not saved. The directory at root was replaced", saved.stderr)
                self.assertLessEqual(self.names(one, aside), there | {".lock"}, "nothing is left behind")

    def test_a_save_goes_through_a_link_that_stays(self):
        for one, _ in self.two_alike():
            with self.subTest(one.name):
                link, there = self.root / ("to-" + one.name), self.names(one)
                link.symlink_to(one)
                saved = self.save(self.proposal(self.finding()), config=self.config(link))[1]
                self.assertEqual((saved.returncode, saved.stderr), (0, ""))
                self.assertIn(NOTE, self.files(one))
                self.assertLessEqual(self.names(one), there | {".lock", "vaults"}, "nothing is left behind")

    def test_a_directory_replaced_as_the_server_answers_is_not_called_saved(self):
        """What the server had begun when the directory went is claimed for neither place."""
        one, call = self.empty_root("one"), Session.call
        mine = json.dumps(self.proposal(self.finding()))
        code = re.search(r"save\.py ([0-9a-f]{16})", self.cli("check.py", stdin=mine, config=self.config(one)).stdout).group(1)

        def late(session, tool, **args):
            answer = call(session, tool, **args)
            if tool == "note_append":
                one.rename(self.root / "aside")
                self.empty_root("one")
            return answer
        given = {"argv": ["save.py", code, "--config", str(self.root / "opt-in.json")], "stdin": io.StringIO(mine)}
        out = io.StringIO()
        with mock.patch.object(Session, "call", late), mock.patch.multiple(sys, **given), redirect_stdout(out):
            with self.assertRaisesRegex(SystemExit, "was replaced during the save"):
                save.main()
        self.assertEqual(out.getvalue(), "")

    def test_only_what_was_shown_is_saved(self):
        mine = self.proposal(self.finding())
        preview = self.cli("check.py", stdin=json.dumps(mine)).stdout
        code = re.search(r"save\.py ([0-9a-f]{16})", preview).group(1)
        before = self.files()
        edited = self.proposal(self.finding(text="Something else"))
        for proposal, more, config in ((edited, (), None), (mine, ("--share", "team/map"), None),
                                       (mine, (), dict(self.cfg, capture="off"))):
            result = self.cli("save.py", code, *more, stdin=json.dumps(proposal), config=config)
            self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertEqual(self.files(), before)
        self.send(self.run_check(self.proposal(self.finding(text="Written since the preview")))[0])
        self.assertIn("not what the preview showed", self.cli("save.py", code, stdin=json.dumps(mine)).stderr)
        self.assertEqual(self.save(mine)[1].returncode, 0)
        self.assertIn("nothing new", self.cli("save.py", code, stdin=json.dumps(mine)).stderr)
        shared = self.save(mine, "--share", "team/map")[1]
        self.assertIn("team/map / decisions/overview.md:", shared.stdout)

    def test_nothing_of_the_memory_lands_in_the_checkout(self):
        status = lambda: subprocess.run(["git", "status", "--porcelain", "--ignored=no"], cwd=REPO, capture_output=True, text=True).stdout
        before = status()
        self.assertEqual(self.cli("check.py", stdin=json.dumps(self.proposal())).returncode, 0)
        self.assertEqual(self.cli("links.py", "list").returncode, 0)
        self.assertEqual(status(), before)
        ignored = subprocess.run(["git", "check-ignore", "-q", memory.CONFIG], cwd=REPO)
        self.assertEqual(ignored.returncode, 0, "the opt-in file names a private folder")

    # ---- the reason, the versions, and reading back

    REASON = "a repository nobody wrote about yet is still worth opening"

    def decision(self, **more):
        return dict({"category": "decision", "provenance": "stated", "text": "The overview shows every indexed repository",
                     "because": self.REASON, "sources": [{"title": "Issue 7", "at": "m1", "quote": "Show every indexed"}]}, **more)

    def told(self, note="decisions/overview.md", vault=VAULT, config=None, today=None):
        config = dict(self.cfg, **config or {})
        with Session(config, [config["person"], config["agent"]]) as m:
            return recall.recall(m, vault, note, today or datetime.date.today().isoformat())

    def by_hand(self, name, *lines):
        path = self.root / "vaults/person/mara" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n")

    def test_the_handoff_runs_as_its_transcript_says(self):
        other = self.root / "other"
        other.mkdir()
        git(other, "init", "-q")
        names = {"GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other), "GIT_INDEX_FILE": str(other / ".git/index"),
                 "GIT_AUTHOR_NAME": "Else", "GIT_COMMITTER_EMAIL": "else@example.test"}
        state = lambda: {str(p): p.read_bytes() for p in other.rglob("*") if p.is_file()}
        before = state()
        with mock.patch.dict(os.environ, names):
            self.assertEqual(handoff.transcript(BINARY), (HERE / "handoff.md").read_text(encoding="utf-8"))
        self.assertEqual(state(), before, "a repository that the shell's variables name is left alone")

    def test_a_reason_is_kept_only_in_the_words_of_whoever_decided(self):
        args, preview = self.run_check(self.proposal(self.decision()))
        self.assertIn("because   " + self.REASON, preview)
        self.assertNotIn("missing", preview)
        self.assertIn("(reason: %s)" % self.REASON, args["observations"][0]["text"])
        self.refused("gives the reason", self.decision(because="it is prettier"))
        self.refused("A guess at it", self.finding(because=self.REASON))
        self.refused("A guess at it", self.decision(category="fact"))
        for text in ("It is so (reason: none)", "It is so #stated"):
            self.refused("out of the text", self.decision(text=text))
            self.refused("out of the text", self.decision(because=text))
        self.assertIn("missing   a source", self.run_check(self.proposal(self.decision(sources=[], unsourced="call")))[1])
        silent = self.decision()
        del silent["because"]
        self.assertIn("missing   the reason", self.run_check(self.proposal(silent))[1])
        self.refused("without brackets", self.decision(sources=[], unsourced="call (Monday)"))

    def test_a_result_is_what_a_program_printed(self):
        result = {"category": "result", "provenance": "stated", "text": "The overview test passes",
                  "sources": [{"title": "Issue 7", "quote": "every indexed repository"}]}
        preview = self.run_check(self.proposal(result))[1]
        self.assertIn("is        an automated result", preview)
        self.assertIn("missing   the code revision", preview)
        self.assertNotIn("missing", self.run_check(self.proposal(dict(result, code=self.finding()["code"])))[1])
        self.refused("a result is what", dict(result, provenance="inferred"))
        self.refused("unsourced is for", dict(result, sources=[], unsourced="call"))

    def test_the_same_words_with_another_reason_or_label_are_not_dropped(self):
        silent = self.decision()
        del silent["because"]
        self.send(self.run_check(self.proposal(silent))[0])
        self.assertIn("Already recorded", self.run_check(self.proposal(silent))[1])
        self.refused("another reason, source or day", self.decision())
        with Session(self.cfg, ["person:mara"]) as m:
            old = m.note(VAULT, "decisions/overview.md")["lines"][0]["loc"]
        fuller = self.decision(supersedes={"note": old["note"], "line_id": old["line_id"]})
        self.assertEqual(self.save(self.proposal(fuller))[1].returncode, 0)
        self.assertIn("Already recorded", self.run_check(self.proposal(self.decision()))[1])
        self.refused("another kind of line", self.finding(text=self.decision()["text"]))

    def test_the_same_words_as_another_kind_or_on_another_source_are_not_dropped(self):
        fact = {"category": "fact", "provenance": "stated", "text": "The overview test passes",
                "sources": [{"title": "Issue 7", "quote": "overview"}]}
        said = {"category": "rule", "provenance": "stated", "text": "We keep it", "unsourced": "call"}
        self.send(self.run_check(self.proposal(fact, said))[0])
        self.assertIn("Nothing new", self.run_check(self.proposal(fact, said))[1])
        self.by_hand("sources/run.md", "# Run 8", "", "m1 ci: overview ok")
        run = {"sources": [{"title": "Run 8", "at": "m1", "quote": "overview ok"}]}
        self.refused("another kind of line", dict(fact, category="result"))
        self.refused("another reason, source or day", dict(fact, **run))
        self.refused("another reason, source or day", dict({k: v for k, v in said.items() if k != "unsourced"}, **run))
        self.refused("another reason, source or day", dict(fact, category="rule", text="We keep it"))
        self.by_hand("over.md", "# Over", "", "- [rule] @effective[2026-01-01,2026-02-01) We met #stated "
                     "(unsourced - owner fiat, call) (2026-01-01)",
                     "- [rule] @effective:2026-02-01 We talk #stated (unsourced - owner fiat, call) (2026-01-15)")
        sync(self.root)
        for day in ("2026-01-15", "2026-02-01"):
            self.refused("another reason, source or day", dict(said, text="We talk", date=day))
        self.assertIn("Nothing new", self.run_check(self.proposal(dict(said, text="We talk")))[1])
        for more in ({}, {"date": "2026-01-01"}):
            self.refused("another reason, source or day", dict(said, text="We met", **more))
        self.refused("another reason, source or day", dict(said, unsourced="review"))
        self.refused("another reason, source or day", dict(said, date="2026-10-01"))
        self.send(self.run_check(self.proposal(dict(said, text="We stop", date="2099-01-01")))[0])
        self.refused("another reason, source or day", dict(said, text="We stop"))
        self.assertIn("Nothing new", self.run_check(self.proposal(dict(said, text="We stop", date="2099-01-01")))[1])
        self.send(self.run_check(self.proposal(self.finding()))[0])
        more = self.finding(code=self.finding()["code"] + [{"target": "src/palette.py", "shows": "return []"}])
        more["related"] = more["related"] + ["https://github.com/example/atlas/issues/8"]
        shown = self.run_check(self.proposal(more, read_not_cited=[]))[1]
        self.assertIn("which does not name https://github.com/example/atlas/issues/8", shown)
        self.assertNotIn("issues/7", shown)
        self.assertIn("Nothing new", shown)
        self.assertIn("which does not cite code://%s/src/palette.py@" % PROJECT, shown)
        self.assertNotIn("repo_markers@", shown)

    def test_a_cited_source_is_not_also_named_as_uncited(self):
        for name in ("sources/issue-7.md", "Issue 7"):
            self.refused("both cited and not cited", self.decision(), read_not_cited=[name])

    def test_identical_lines_keep_their_own_versions(self):
        source = self.root / "vaults/person/mara/sources/issue-7.md"
        line = {"category": "fact", "text": "A", "provenance": "stated", "sources": [{"title": "Issue 7", "at": "m1"}]}
        seen, checksum = [], None
        for text in (ISSUE, ISSUE + "m2 theo: More.\n"):
            source.write_text(text)
            with Session(self.cfg, ["person:mara", "agent:helper"]) as m:
                seen.append(m.note(VAULT, "sources/issue-7.md")["checksum"][:19])
                checksum = m.must("note_append", vault=VAULT, note="twice.md", observations=[line],
                                  **({"expected_checksum": checksum} if checksum else {"title": "Twice"}))["checksum"]
        first, second = self.told("twice.md").split("twice.md:")[1:]
        self.assertIn("missing   the words of Issue 7 @m1 at " + seen[0], first)
        self.assertIn("now at %s, the version the session that saved this was shown" % seen[1], second)
        self.assertNotIn("missing", second.split("Replaced")[0])

    def test_code_a_line_cites_is_not_listed_as_only_shown(self):
        anchor = "code://%s/src/overview.py#repo_markers@%s" % (PROJECT, self.first)
        whole = "code://%s/src/palette.py@%s" % (PROJECT, self.first)
        with Session(self.cfg, ["person:mara", "agent:helper"]) as m:
            m.must("read", anchor=anchor)
            m.must("read", repo=PROJECT, path="src/palette.py", lines=[1, 1])
            m.must("read", repo=PROJECT, path="src/overview.py", lines=[2, 3])
            m.must("read", repo=PROJECT, path="docs/architecture.md", lines=[2, 3])
            m.must("read", repo=PROJECT, path="src/limits.py", lines=[1, 1])
            m.must("note_append", vault=VAULT, note="cites.md", title="Cites", observations=[
                {"category": "fact", "text": "All of %s %s code://%s/docs/architecture.md#L1-L3@%s" % (
                    anchor, whole, PROJECT, self.first), "provenance": "inferred"}])
        part, other, more = [l for l in self.told("cites.md").splitlines() if " shown  " in l]
        self.assertIn("src/limits.py#L1-L1 at " + self.first[:12], other)
        self.assertIn("does not cite it: no support", other)
        for row, place in ((part, "docs/architecture.md#L2-L3"), (more, "src/overview.py#L2-L3")):
            self.assertIn(place, row)
            self.assertIn("The line cites this file, at the places above", row)

    def test_an_inference_does_not_replace_a_persons_word(self):
        self.send(self.run_check(self.proposal(self.decision(), self.finding()))[0])

        def standing():
            with Session(self.cfg, ["person:mara"]) as m:
                return [l["loc"] for l in m.note(VAULT, "decisions/overview.md")["lines"] if memory.standing(l)]
        decided, found = ({"note": l["note"], "line_id": l["line_id"]} for l in standing())
        cites = {"provenance": "stated", "code": [], "sources": self.decision()["sources"]}
        for wrong in ({}, {"category": "decision"}, {"category": "result", **cites}, {"category": "fact", **cites}):
            self.refused("only another replaces it", self.finding(text="It hides some", supersedes=decided, **wrong))
        self.send(self.run_check(self.proposal(self.finding(text="It draws what repo_markers returns", supersedes=found),
                                               self.decision(text="It shows them all", supersedes=decided)))[0])
        again = {"note": standing()[1]["note"], "line_id": standing()[1]["line_id"]}
        self.refused("only another replaces it", self.finding(text="It hides some", supersedes=again))
        with Session(self.cfg, ["person:mara"]) as m:       # as saved before a replacement said what it is
            m.must("note_append", vault=VAULT, note="older.md", title="Older", observations=[
                {"category": "supersedes", "text": "Mara stays replaces [[private.md#^%s]]" % m.note(VAULT, "private.md")["lines"][0]
                 ["loc"]["line_id"], "provenance": "stated", "unsourced": "call"}])
            older = m.note(VAULT, "older.md")["lines"][0]["loc"]
        self.assertIn("does not say as what", self.told("older.md"))
        self.refused("another kind of line", {"category": "rule", "provenance": "stated", "text": "Mara stays", "unsourced": "call"})
        self.refused("or may be one", self.finding(text="It hides some", supersedes={"note": "older.md", "line_id": older["line_id"]}))
        told = self.told().split("Replaced or over")[0]
        for part in ("It draws what repo_markers returns\n    is        an agent's inference",
                     "It shows them all\n    is        a person's decision"):
            self.assertIn(part, told)

    def test_the_preview_shows_the_stored_lines_word_for_word(self):
        claims = (self.decision(), self.finding(date="2026-11"),
                  self.decision(text="We keep it", sources=[], unsourced="review call"),
                  self.finding(text="Both say so", sources=[{"title": "Issue 7", "quote": "Show"},
                                                            {"title": "sources/issue-7.md", "at": "m1", "quote": "Show"}]))
        before = self.files()
        preview = self.run_check(self.proposal(*claims))[1]
        self.assertEqual(self.files(), before)
        promised = [l[2:] for l in preview.splitlines() if l.startswith("  - [")]
        self.assertEqual(self.save(self.proposal(*claims))[1].stdout.splitlines()[0], "Saved, and read back:")
        kept = [l for l in self.files()[NOTE].decode().splitlines() if l.startswith("- [")]
        self.assertEqual(len(kept), 4)
        day = datetime.date.today().isoformat()
        self.assertEqual([re.sub(r"(by:helper@)[0-9a-f]{8}", r"\1<id>", l) for l in kept], [l.replace("<day>", day) for l in promised])
        for part in ("Show every indexed", "a.repo for a", "src/palette.py"):
            for name in set(self.files()) - set(before):
                self.assertNotIn(part.encode(), self.files()[name], name)

    def test_each_way_to_name_a_place_is_previewed_as_it_is_stored(self):
        self.by_hand("sources/manual.md", "# Manual", "", "m4 One.", "2026-11-28 Two.", "p.41 Three.")
        claims = [self.finding(text=q, sources=[{"title": "Manual", "at": at, "quote": q}])
                  for at, q in (("m4", "One"), ("2026-11-28", "Two"), ("p.41", "Three"))]
        self.assertIn("src:[[Manual]] p.41", self.run_check(self.proposal(*claims))[1])
        self.assertIn("Saved, and read back:", self.save(self.proposal(*claims))[1].stdout)
        told = self.told()
        for part in ("Manual @m4,", "Manual @2026-11-28,", "Manual p.41,", "\u201cp.41 Three.\u201d"):
            self.assertIn(part, told)

    def test_a_reason_keeps_its_links(self):
        why = "it replaces [[Legacy API]] without downtime, as (Mara) said"
        self.save(self.proposal(self.decision(because=why, sources=[], unsourced="call")))
        self.assertIn("because   %s\n" % why, self.told())

    def test_a_replacement_that_replaced_nothing_is_said(self):
        old = self.decision()
        self.save(self.proposal(old, note="old.md", title="Old"))
        path = self.root / "vaults/person/mara/old.md"
        with Session(self.cfg, ["person:mara"]) as m:
            loc = m.note(VAULT, "old.md")["lines"][0]["loc"]
        self.save(self.proposal(self.decision(text="It shows two"), note="kept.md", title="Kept"))
        with Session(self.cfg, ["person:mara"]) as m:
            kept = m.note(VAULT, "kept.md")["lines"][0]["loc"]
        mine = self.proposal(self.decision(text="It shows three", supersedes={"note": "kept.md", "line_id": kept["line_id"]}),
                             self.decision(text="It shows some", supersedes={"note": "old.md", "line_id": loc["line_id"]}))
        code = re.search(r"save\.py ([0-9a-f]{16})", self.cli("check.py", stdin=json.dumps(mine)).stdout).group(1)
        call = Session.call

        def edited(session, tool, **args):
            if tool == "note_append":
                path.write_text(path.read_text().replace("every indexed", "each indexed"))
            return call(session, tool, **args)
        given = {"argv": ["save.py", code, "--config", str(self.root / "opt-in.json")], "stdin": io.StringIO(json.dumps(mine))}
        out = io.StringIO()
        with mock.patch.object(Session, "call", edited), mock.patch.multiple(sys, **given), redirect_stdout(out):
            save.main()
        with Session(self.cfg, ["person:mara"]) as m:
            _, failed = m.note(VAULT, "decisions/overview.md")["lines"]
            self.assertFalse(memory.standing(m.note(VAULT, "kept.md")["lines"][0]))
        first, second = out.getvalue().splitlines()[:2]
        self.assertTrue(first.startswith("Line %d of the note replaced nothing" % failed["loc"]["lines"][0]), first)
        self.assertEqual(second, "Saved, and read back:")
        # Said also when the note cannot be read back after the write.
        with Session(self.cfg, ["person:mara"]) as m:
            loc = m.note(VAULT, "old.md")["lines"][0]["loc"]
        mine = self.proposal(self.decision(text="It shows four", supersedes={"note": "old.md", "line_id": loc["line_id"]}))
        code = re.search(r"save\.py ([0-9a-f]{16})", self.cli("check.py", stdin=json.dumps(mine)).stdout).group(1)

        def lost(session, tool, **args):
            if tool == "note_append":
                path.write_text(path.read_text().replace("each indexed", "any indexed"))
                session.note = mock.Mock(side_effect=Stop("cut"))
            return call(session, tool, **args)
        given["argv"][1], given["stdin"], out = code, io.StringIO(json.dumps(mine)), io.StringIO()
        with mock.patch.object(Session, "call", lost), mock.patch.multiple(sys, **given), redirect_stdout(out):
            save.main()
        first, second = out.getvalue().splitlines()
        self.assertIn("of the note replaced nothing", first)
        self.assertIn("could not be read back", second)

    def test_the_line_read_back_is_the_one_this_save_wrote(self):
        with Session(self.cfg, ["person:mara", "agent:helper"]) as m:
            sent = {"category": "fact", "text": "A", "provenance": "stated", "sources": [{"title": "Issue 7"}]}
            first = m.must("note_append", vault=VAULT, note="twice.md", title="Twice", observations=[sent])
            m.must("note_append", vault=VAULT, note="twice.md", expected_checksum=first["checksum"], observations=[sent])
            said = save.read_back(m, {"vault": VAULT, "observations": [sent]}, first, "agent:helper")
        self.assertIn("twice.md:%d " % first["written"][0]["line"], said)

    def test_a_line_stored_otherwise_is_not_called_as_approved(self):
        self.send(self.run_check(self.proposal(self.finding()))[0])
        with Session(self.cfg, ["person:mara", "agent:helper"]) as m:
            line, = m.note(VAULT, "decisions/overview.md")["lines"]
            body = {"note": "decisions/overview.md", "written": [{"line": line["loc"]["lines"][0], "line_id": line["loc"]["line_id"]}]}
            sent = {"category": "finding", "text": "Something else", "provenance": "inferred"}
            said = save.read_back(m, {"vault": VAULT, "observations": [sent]}, body, "agent:helper")
        self.assertIn("not word for word", said)
        day, sent = "2026-12-26", {"category": "fact", "text": "A", "provenance": "inferred"}
        line = check.stored(sent, "(by:helper@0123abcd %s)" % day, day)
        self.assertTrue(save.as_approved(line, sent, "agent:helper"))
        self.assertFalse(save.as_approved(line, sent, "agent:other"))

    def test_a_save_keeps_the_cited_versions_and_no_search_hit(self):
        self.send(self.run_check(self.proposal(self.finding(text="An overview line nearby"), note="near.md", title="Near"))[0])
        proposal = self.proposal(self.decision(), self.finding())
        code, saved = self.save(proposal)
        self.assertEqual((saved.returncode, saved.stderr), (0, ""))
        self.assertIn("near.md", self.cli("check.py", stdin=json.dumps(self.proposal(self.finding(text="An overview")))).stdout)
        checksum = "sha256:" + hashlib.sha256(ISSUE.encode()).hexdigest()
        with Session(self.cfg, ["person:mara"]) as m:
            for line in m.note(VAULT, "decisions/overview.md")["lines"]:
                edges, _ = m.pages("links", "edges", vault=VAULT, note="decisions/overview.md", line_id=line["loc"]["line_id"],
                                   direction="out", kind=["evidence"])
                self.assertEqual([e["to"] for e in edges], [{"vault": VAULT, "note": "sources/issue-7.md", "checksum": checksum}])
        told = self.told()
        self.assertIn("the version the session that saved this was shown", told)
        self.assertIn("shown     sources/issue-7.md (person/mara) to the session", told.split("[finding]")[1])
        self.assertNotIn("to the session", told.split("[finding]")[0], "what a line cites is not listed as only shown")

    def test_a_changed_source_or_quote_needs_a_new_preview(self):
        mine = self.proposal(self.decision())
        code = re.search(r"save\.py ([0-9a-f]{16})", self.cli("check.py", stdin=json.dumps(mine)).stdout).group(1)
        source, before = self.root / "vaults/person/mara/sources/issue-7.md", self.files()
        source.write_text(ISSUE + "m2 theo: And the archived ones?\n")
        self.assertIn("not what the preview showed", self.cli("save.py", code, stdin=json.dumps(mine)).stderr)
        source.write_text(ISSUE)
        other = json.loads(json.dumps(mine))
        other["claims"][0]["sources"][0]["quote"] = "every indexed repository"
        self.assertIn("not what the preview showed", self.cli("save.py", code, stdin=json.dumps(other)).stderr)
        # Between the second look at the proposal and the write, on the connection that writes.
        call, state = Session.call, {}

        def late(session, tool, **args):
            if state.setdefault("first", session) is not session and tool == "read":
                source.write_text(ISSUE + "m2 theo: And the archived ones?\n")
            return call(session, tool, **args)
        given = {"argv": ["save.py", code, "--config", str(self.root / "opt-in.json")], "stdin": io.StringIO(json.dumps(mine))}
        with mock.patch.object(Session, "call", late), mock.patch.multiple(sys, **given):
            with self.assertRaisesRegex(SystemExit, "Not saved. sources/issue-7.md changed since the preview"):
                save.main()
        source.write_text(ISSUE)
        self.assertEqual(self.files(), before)

        def last(session, tool, **args):
            if tool == "note_append":       # after the last look: the gap the README names
                source.write_text(ISSUE + "m2 theo: And the archived ones?\n")
            return call(session, tool, **args)
        given["stdin"], out = io.StringIO(json.dumps(mine)), io.StringIO()
        with mock.patch.object(Session, "call", last), mock.patch.multiple(sys, **given), redirect_stdout(out):
            save.main()
        self.assertIn("Saved, and read back:", out.getvalue())
        self.assertIn("missing   the words of Issue 7 @m1 at sha256:" + hashlib.sha256(ISSUE.encode()).hexdigest()[:12], self.told())

    def test_a_private_source_does_not_travel_to_a_shared_vault(self):
        self.by_hand("sources/talk.md", "# Private talk", "", "m1 mara: " + PRIVATE)
        self.by_hand("sources/issue-7.md", "# Issue 7", "", "m1 mara: Mine says " + PRIVATE)
        before = self.files()
        for title in ("Private talk", "sources/talk.md", "person/mara/sources/talk.md"):
            claim = self.finding(code=[], sources=[{"title": title, "at": "m1", "quote": "Mara is leaving"}])
            result = self.cli("check.py", "--share", "team/map", stdin=json.dumps(self.proposal(claim)))
            self.assertEqual((result.returncode, result.stdout), (1, ""))
            self.assertIn("One in another vault cannot be cited", result.stderr)
            self.assertNotIn(PRIVATE, result.stderr)
        # The team's own source of the same name is the one that counts.
        shared = lambda quote: self.cli("check.py", "--share", "team/map", stdin=json.dumps(
            self.proposal(self.finding(sources=[{"title": "Issue 7", "quote": quote}]))))
        self.assertIn("does not say", shared("Mine says").stderr)
        self.assertEqual(shared("Show every indexed").returncode, 0)
        self.assertEqual(self.files(), before)

    def test_another_persons_agent_reads_it_back_and_a_private_note_stays_private(self):
        theo = {"person": "person:theo", "agent": "agent:outsider", "capture": "off"}
        self.save(self.proposal(self.decision(), self.finding()), "--share", "team/map")
        told = self.told(vault="team/map", config=theo)
        for part in ("read by person:theo > agent:outsider", "a person's decision", "because   " + self.REASON,
                     "an agent's inference, not a decision", "saved by  person:mara > agent:helper", "approves"):
            self.assertIn(part, told)
        self.save(self.proposal(self.finding()))
        path = self.root / "theo.json"
        path.write_text(json.dumps(dict(self.cfg, **theo)))
        ask = lambda note, vault: subprocess.run([sys.executable, str(HERE / "recall.py"), note, "--vault", vault, "--config", str(path)],
                                                 capture_output=True, text=True)
        self.assertEqual(ask("decisions/overview.md", "team/map").stdout.strip(), told)
        hidden, absent = ask("decisions/overview.md", VAULT), ask("decisions/none.md", VAULT)
        self.assertEqual((hidden.returncode, hidden.stdout), (1, ""))
        self.assertEqual(hidden.stderr.replace("overview", "none"), absent.stderr, "it does not say that there is one")

    def test_what_cannot_be_established_is_said(self):
        self.save(self.proposal(self.decision(), self.finding()))
        source = self.root / "vaults/person/mara/sources/issue-7.md"
        source.write_text(ISSUE.replace("Show every", "Hide every"))
        told = self.told()
        self.assertIn("missing   the words of Issue 7 @m1 at sha256:", told)
        self.assertIn("says now  \u201cm1 mara: Hide every", told)
        self.assertNotIn(", the version the session that saved this was shown\n    says  ", told)
        source.write_text("# Issue 7\n\nm3 mara: Moved.\n")
        self.assertIn("no one message of that number", self.told())
        source.unlink()
        sync(self.root)
        self.assertIn("nothing here has that name now", self.told())
        source.write_text(ISSUE)
        self.send({"vault": VAULT, "note": "unseen.md", "title": "Unseen", "observations": [
            {"category": "fact", "text": "A", "provenance": "stated", "sources": [{"title": "Issue 7", "at": "m1"}]}]})
        self.assertIn("this was: the session that saved this was shown none", self.told("unseen.md"))
        gone = "code://%s/src/overview.py#repo_markers@%s" % (PROJECT, "0" * 40)
        self.by_hand("hand.md", "# Hand", "", "- [decision] A src:[[Issue 7]] @m1 #stated (2026-11-01)", "- [rule] B src:[[Issue 7]] #stated",
                     "- [fact] C %s #inferred" % gone, "- [decision] D #stated (unsourced - owner fiat, call)", "- [fact] E",
                     "- [result] F src:[[Issue 7]] @m1 #stated")
        sync(self.root)
        lines = dict(zip("ABCDEF", self.told("hand.md").split("hand.md:")[1:]))
        self.assertIn("missing   which version of Issue 7 @m1 this was: no save of this line is recorded", lines["A"])
        self.assertIn("missing   the reason", lines["A"])
        self.assertIn("the line cites the whole source", lines["B"])
        self.assertIn("that revision cannot be opened here", lines["C"])
        self.assertIn("missing   a source, so no version of one either", lines["D"])
        self.assertIn("nobody says whose word this is", lines["E"])
        self.assertIn("missing   any evidence", lines["E"])
        self.assertIn("is        an automated result", lines["F"])

    def test_a_save_that_was_shown_two_versions_names_neither(self):
        source = self.root / "vaults/person/mara/sources/issue-7.md"
        with Session(self.cfg, ["person:mara", "agent:helper"]) as m:
            m.note(VAULT, "sources/issue-7.md")
            source.write_text(ISSUE + "m2 theo: More.\n")
            m.note(VAULT, "sources/issue-7.md")
            m.must("note_append", vault=VAULT, note="two.md", title="Two", observations=[
                {"category": "decision", "text": "A", "provenance": "stated", "sources": [{"title": "Issue 7", "at": "m1"}]}])
        self.assertIn("missing   which version of Issue 7 @m1 this was: the session that saved this was shown 2", self.told("two.md"))

    def test_a_correction_shows_and_the_old_line_stays(self):
        self.save(self.proposal(self.decision()))
        with Session(self.cfg, ["person:mara"]) as m:
            old = m.note(VAULT, "decisions/overview.md")["lines"][0]["loc"]
        later = self.decision(text="The overview hides archived repositories", sources=[], unsourced="review call",
                              because="nobody can open them", date="2099-01-01",
                              supersedes={"note": old["note"], "line_id": old["line_id"]})
        self.save(self.proposal(later))
        now, then = self.told(), self.told(today="2099-01-01")
        self.assertIn("Replaced or over, and kept: nothing", now)
        self.assertNotIn("hides archived", now.split("From a later day")[0])
        self.assertIn("from      2099-01-01, so not yet", now.split("From a later day")[1])
        self.assertIn("replaced  2099-01-01, by person/mara / decisions/overview.md", now)
        holds, over = then.split("Replaced or over, and kept")
        self.assertIn("The overview hides archived repositories\n    is        a person's decision\n    because   nobody can open them", holds)
        self.assertNotIn(self.REASON, holds)
        self.assertIn("because   " + self.REASON, over)
        self.assertIn("replaces  ^" + old["line_id"], holds)
        self.assertNotIn("so not yet", then)

    # ---- older notes

    def test_suggestions_are_explained_and_ambiguity_stays_open(self):
        ask, unclear, left = self.suggested()
        self.assertEqual({memory.claim(i["line"]["text"]): i["target"] for i in ask}, {
            OLD["markers"]: "src/overview.py#repo_markers", OLD["canvas"]: "src/canvas/__init__.py",
            OLD["tides"]: "docs/architecture.md#L3"})
        self.assertEqual([(memory.claim(i["line"]["text"]), i["targets"]) for i in unclear],
                         [(OLD["rows"], ["src/overview.py#load_rows", "src/palette.py#load_rows"])])
        self.assertEqual(left, {"naming no code": 2})
        listed = self.cli("links.py", "list").stdout
        for part in (self.first, "return sorted({a.repo for a in anchors})", "the symbol name 'repo_markers' matches this",
                     "does not show what the author of the note had read", "stays unresolved", "3 to review, 1 unresolved"):
            self.assertIn(part, listed)

    def test_no_loose_guess_beside_an_anchored_line(self):
        decision = {"category": "decision", "provenance": "stated", "unsourced": "call", "text": "The Canvas keeps its zoom"}
        self.send(self.run_check(self.proposal(decision, self.finding()))[0])
        self.assertNotIn("The Canvas keeps its zoom", [memory.claim(i["line"]["text"]) for i in self.suggested()[0]])
        self.send(self.run_check(self.proposal(dict(decision, text="load_rows and the Canvas agree")))[0])
        self.assertIn("load_rows and the Canvas agree", [memory.claim(i["line"]["text"]) for i in self.suggested()[1]])

    def test_a_replaced_line_gets_no_suggestion(self):
        old = self.suggested()[0][0]["line"]["loc"]
        later = {"category": "fact", "provenance": "stated", "text": "The overview draws every repository",
                 "sources": [{"title": "Issue 7", "quote": "every indexed repository"}],
                 "supersedes": {"note": old["note"], "line_id": old["line_id"]}}
        self.send(self.run_check(self.proposal(later))[0])
        ask, _, left = self.suggested()
        self.assertNotIn(old["line_id"], [i["line"]["loc"]["line_id"] for i in ask])
        self.assertEqual(left["superseded"], 1)

    def test_accept_correct_reject_and_rerun(self):
        log = self.files()["vaults/person/mara/log.md"]
        shown, counts = self.review("accept", "reject", "correct", "src/overview.py#L1-L3", "accept", "")
        self.assertEqual(counts, {"accept": 1, "reject": 1, "correct": 1, "left": 1})
        self.assertEqual(self.files()["vaults/person/mara/log.md"], log, "the older note is untouched")
        with Session(self.cfg, ["person:mara"]) as m:
            old = {memory.claim(l["text"]): l["loc"]["line_id"] for l in m.note(VAULT, "log.md")["lines"]}
            made = m.note(VAULT, REVIEWS)["lines"]
            back = m.must("links", vault=VAULT, note="log.md", line_id=old[OLD["markers"]], direction="in", kind=["relation"])
        self.assertEqual([e["from"]["note"] for e in back["edges"]], [REVIEWS])
        self.assertEqual([l["category"] for l in made], ["linked", "not_linked", "linked"])
        for line in made:
            self.assertEqual(line["author"]["chain"], ["person:mara"])
            self.assertTrue(line["written"])
        self.assertEqual([[a["anchor"] for a in l["anchors"]] for l in made], [
            ["code://%s/src/overview.py#repo_markers@%s" % (PROJECT, self.first)], [],
            ["code://%s/src/overview.py#L1-L3@%s" % (PROJECT, self.first)]])
        self.assertIn("corrected from <%s/docs/architecture.md#L3>" % PROJECT, made[2]["text"])
        # Asked again, only the ambiguous one is left, also after the code moved on.
        commit(self.base / "code", {"src/new_%s.py" % self.root.name: "X = 1\n"})
        sync(self.root)
        before = self.files()
        ask, unclear, left = self.suggested()
        self.assertEqual((ask, len(unclear), left["already reviewed"]), ([], 1, 3))
        self.assertEqual(self.files(), before)
        with Session(self.cfg, ["person:mara"]) as m:
            counted = links.tally(m, VAULT)
        self.assertEqual({k: counted[k] for k in ("linked by review", "suggestions accepted", "suggestions corrected",
                                                  "suggestions rejected", "decisions with neither", "lines said twice")},
                         {"linked by review": 2, "suggestions accepted": 1, "suggestions corrected": 1,
                          "suggestions rejected": 1, "decisions with neither": 1, "lines said twice": 0})

    def test_only_a_whole_answer_records_anything(self):
        before = self.files()
        for answers in (("",) * 4, ("a", "yes", "y", "accept"), ("correct", "src/none.py", "stop"),
                        ("correct", "src/palette.py", "yes", "stop"), ("stop",)):
            self.review(*answers)
            self.assertEqual(self.files(), before, answers)
        piped = self.cli("links.py", "review", stdin="accept\n")
        self.assertEqual((piped.returncode, piped.stderr.strip()), (1, "A review needs a person at a terminal."))
        # The fourth suggestion is ambiguous: accept means nothing there, a correction does.
        _, counts = self.review("", "", "", "correct", "src/overview.py#load_rows", "accept")
        self.assertEqual(counts, {"left": 3, "correct": 1})
        self.assertIn(b" as of this review for load_rows, chosen by the reviewer", self.files()["vaults/person/mara/" + REVIEWS])
        with Session(self.cfg, ["person:mara"]) as m:
            counted = links.tally(m, VAULT)
        self.assertEqual([counted[k] for k in ("suggestions accepted", "suggestions corrected", "ambiguous, chosen by hand")], [0, 0, 1])

    def test_two_reviewers_do_not_record_the_same_pair_twice(self):
        item = self.suggested()[0][0]
        self.assertIn("Recorded at", links.record(self.cfg, item, item["target"], "reject"))
        before = self.files()
        self.assertIn("Already answered at", links.record(self.cfg, item, item["target"], "accept"))
        self.assertEqual(self.files(), before)

    def test_an_ambiguity_answered_with_another_place_stays_answered(self):
        self.review("", "", "", "correct", "src/overview.py#L6-L7", "accept")
        self.assertEqual(self.suggested()[1], [])

    def test_a_rejection_settles_only_its_own_place(self):
        one = self.suggested()[1][0]
        name = one["targets"][0]
        links.record(self.cfg, dict(one, target=name), name, "reject")
        ask, unclear, _ = self.suggested()
        left = [i for i in ask if i["line"]["loc"] == one["line"]["loc"]]
        self.assertEqual([i["target"] for i in left], [t for t in one["targets"] if t != name])
        self.assertIn("other than what was rejected", left[0]["reason"])
        links.record(self.cfg, left[0], left[0]["target"], "reject")
        self.assertEqual([i for i in sum(self.suggested()[:2], []) if i["line"]["loc"] == one["line"]["loc"]], [])

    def test_a_link_settles_a_name_even_when_more_places_have_it_later(self):
        one = self.suggested()[1][0]
        name = one["targets"][0]
        links.record(self.cfg, dict(one, target=name), name, "accept")      # as when it was the only place
        self.assertEqual([i for i in sum(self.suggested()[:2], []) if i["line"]["loc"] == one["line"]["loc"]], [])

    def test_a_linked_name_stays_settled_when_its_code_moves(self):
        item = self.suggested()[0][0]
        links.record(self.cfg, item, item["target"], "accept")
        with mock.patch.object(links, "matches", lambda *_: [(item["reason"], ["src/moved.py#" + item["target"].split("#")[-1]])]):
            self.assertNotIn(item["line"]["loc"], [i["line"]["loc"] for i in self.suggested()[0]])

    def test_a_nested_project_does_not_answer_for_its_parent(self):
        sub = PROJECT + "/sub"
        toml = self.root / "exograph.toml"
        toml.write_text(toml.read_text() + '[[repo]]\nurl = "file://%s"\nid = "%s"\nrefs = ["main"]\n' % (self.base / "code", sub))
        sync(self.root)
        nested = dict(self.cfg, project=sub)
        waiting = self.suggested()[0][0]            # shown in the parent, not answered yet
        about = waiting["line"]["loc"]["line_id"]
        with Session(nested, ["person:mara"]) as m:
            item = next(i for i in links.suggestions(m, VAULT)[0] if i["line"]["loc"]["line_id"] == about)
        self.assertIn("Recorded", links.record(nested, item, item["target"], "accept"))
        self.assertIn(about, [i["line"]["loc"]["line_id"] for i in self.suggested()[0]], "still offered in the parent")
        self.assertIn("Recorded", links.record(self.cfg, waiting, waiting["target"], "accept"))
        with Session(nested, ["person:mara"]) as m:
            self.assertNotIn(about, [i["line"]["loc"]["line_id"] for i in links.suggestions(m, VAULT)[0]])
        self.assertNotIn(about, [i["line"]["loc"]["line_id"] for i in self.suggested()[0]])

    def test_an_older_suggestion_respects_a_name_settled_since(self):
        unclear = self.suggested()[1][0]
        first, second = unclear["targets"][:2]
        links.record(self.cfg, unclear, second, "correct")
        for answer in ("accept", "reject"):       # shown when `first` was the only place
            self.assertIn("Already answered", links.record(self.cfg, dict(unclear, target=first), first, answer))

    def test_a_correction_respects_an_answer_given_meanwhile(self):
        item = self.suggested()[0][0]
        links.record(self.cfg, item, item["target"], "reject")
        self.assertIn("Already answered", links.record(self.cfg, item, "src/overview.py#L1-L3", "correct"))
        unclear = self.suggested()[1][0]
        links.record(self.cfg, unclear, "src/overview.py#L6-L7", "correct")
        self.assertIn("Already answered", links.record(self.cfg, unclear, "src/palette.py#load_rows", "correct"))

    def test_a_line_replaced_during_the_review_is_not_linked(self):
        item = self.suggested()[0][0]
        old = item["line"]["loc"]
        self.send(self.run_check(self.proposal(self.finding(supersedes={"note": old["note"], "line_id": old["line_id"]})))[0])
        with self.assertRaisesRegex(Stop, "was replaced"):
            links.record(self.cfg, item, item["target"], "accept")

    def test_a_match_that_may_not_be_the_only_one_or_cannot_be_shown_is_not_offered(self):
        found = Session.found

        def more(session, tool, **args):
            body = found(session, tool, **args)
            return dict(body, more=True) if tool == "symbol" and body else body
        with mock.patch.object(Session, "found", more):
            ask, unclear, _ = self.suggested()
        self.assertNotIn(OLD["markers"], [memory.claim(i["line"]["text"]) for i in ask])
        self.assertIn(OLD["markers"], [memory.claim(i["line"]["text"]) for i in unclear])
        before = self.files()
        with mock.patch.object(links, "passage", lambda *_: None):
            shown, _ = self.review("accept", "accept", "accept", "accept")
        self.assertIn("cannot be linked", shown)
        self.assertEqual(self.files(), before)

    def test_a_replacement_of_a_decision_counts_as_one(self):
        with Session(self.cfg, ["person:mara"]) as m:
            old = m.note(VAULT, "private.md")["lines"][0]["loc"]
        later = {"category": "decision", "provenance": "stated", "text": "Mara stays", "unsourced": "to myself",
                 "supersedes": {"note": old["note"], "line_id": old["line_id"]}}
        self.send(self.run_check(self.proposal(later))[0])
        with Session(self.cfg, ["person:mara"]) as m:
            self.assertEqual(links.tally(m, VAULT)["decisions with neither"], 1)
            note = m.note(VAULT, "log.md")
            m.must("note_append", vault=VAULT, note="log.md", expected_checksum=note["checksum"], observations=[
                {"category": "rule", "text": "Mara stays", "provenance": "stated", "unsourced": "chat"}])
            self.assertEqual(links.tally(m, VAULT)["lines said twice"], 1)

    def test_the_evaluation_keeps_its_results(self):
        fresh = [sys.executable, str(REPO / "eval/dev_memory/fresh.py"), "ask", str(self.root), "one", "?"]
        self.assertIn("not made by setup", subprocess.run(fresh, capture_output=True, text=True).stderr)
        (self.root / "mcp.json").write_text("{}")
        (self.root / "memory").mkdir()
        (self.root / "one.jsonl").write_text("kept")
        self.assertIn("is there already", subprocess.run(fresh, capture_output=True, text=True).stderr)
        self.assertEqual((self.root / "one.jsonl").read_text(), "kept")
        for name in ("../one", "/one", ""):
            wrong = subprocess.run(fresh[:-2] + [name, "?"], capture_output=True, text=True)
            self.assertIn("A name is", wrong.stderr)
        self.assertIn("A name is", subprocess.run(fresh + ["--after", "../one"], capture_output=True, text=True).stderr)
        with open(self.root / "lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertIn("is running", subprocess.run(fresh, capture_output=True, text=True).stderr)

    def test_drift_is_reported_and_does_not_replace_a_decision(self):
        self.send(self.run_check(self.proposal())[0])
        code = self.base / ("code-" + self.root.name)
        shutil.copytree(self.base / "code", code)
        self.addCleanup(shutil.rmtree, code)
        toml = self.root / "exograph.toml"
        commit(code, {"src/overview.py": FILES["src/overview.py"].replace("a.repo for a in anchors", "r for r in anchors")})
        toml.write_text(toml.read_text().replace("file://%s\"" % (self.base / "code"), "file://%s\"" % code))
        shutil.rmtree(self.root / "mirrors")
        sync(self.root)
        with Session(self.cfg, ["person:mara"]) as m:
            self.assertEqual(links.tally(m, VAULT)["anchors that drifted"], 1)
            self.assertTrue(all(memory.standing(l) for l in m.note(VAULT, "decisions/overview.md")["lines"]))
        self.refused("no line of", self.finding(text="The overview still reads anchors"))


if __name__ == "__main__":
    unittest.main()
