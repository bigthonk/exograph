#!/usr/bin/env python3
"""Tests of the selective import, against the portable build on temporary roots.

    python3 examples/hosted-seed/test_hosted_seed.py [--binary <exograph>]

Everything in them is invented. They use loopback only, no account and no model.
"""
import hashlib
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import apply
import demo
import manifest
import plan
import receipt
import run
import verify
from demo import FIXTURE, REVIEW, TEAM, VARIABLE, call

BINARY = plan.BINARY
STAMP = "#stated (by:alex 2026-11-01)"
SAID = "(unsourced - owner fiat, retro) (2026-11-01)"
# Words that stand only in what the fixture's selection leaves out: other lines and prose of the
# chosen notes, private notes, the texts of sources, and the chat with its title.
CANARIES = ("Tamarind", "raise before", "Saffron", "harbour", "Moving away", "moving.md", "Physiotherapy", "Cardamom", "health",
            "Turmeric", "Fenugreek", "Sumac", "leaving in spring", "Walk with Robin", "walk-with-robin", "chats", "One worker drains",
            "2026-10-02", "marzipan", "quince", "/home/alex", "Queue notes", "Storage notes", "projects/", "person/alex", "Robin")
HEAD = '''version = 1
[from]
vault = "person/alex"
[to]
organisation = "acme"
vault = "team/engineering"
repos = %s
%s
[[note]]
from = "%s"
to = "decisions/chosen.md"
title = "Chosen"
'''


def lid(line):
    return hashlib.sha256(line.encode()).hexdigest()[:12]


def snapshot(root, leave=("index",)):
    """Every file and folder below a root: mode, size, time of the last change, and bytes."""
    found = {}
    for folder, folders, files in os.walk(root):
        if folder == root:
            folders[:] = [name for name in folders if name not in leave]
        for name in [""] + files:
            path = os.path.join(folder, name) if name else folder
            about = os.lstat(path)
            data = b""
            if name:
                with open(path, "rb") as f:
                    data = f.read()
            changed = about.st_mtime_ns if folder != root or name else 0    # index/ is made in the root
            found[os.path.relpath(path, root)] = (about.st_mode, changed, data)
    return found


class Private(unittest.TestCase):
    """Tests with a private root of their own."""

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="hosted-seed-test-")
        self.addCleanup(shutil.rmtree, self.folder)
        self.home = demo.private_root(self.folder)
        self.count = 0

    def put(self, path, text, vault="person/alex"):
        path = os.path.join(self.home, "vaults", vault, path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def chosen(self, *lines, path="projects/own.md"):
        """Makes a note of these lines. Returns their ids."""
        self.put(path, "# Own\n\n" + "".join("- %s\n" % line for line in lines))
        return [lid(line) for line in lines]

    def plan(self, selection, *more, who=("--as", "person:alex")):
        """Runs plan.py on a selection (its text or its file). Returns status, output and manifest."""
        self.count += 1
        if "\n" in selection:
            text, selection = selection, os.path.join(self.folder, "selection-%d.toml" % self.count)
            with open(selection, "w", encoding="utf-8") as f:
                f.write(text)
        out = os.path.join(self.folder, "manifest-%d.json" % self.count)
        code, said = call(plan.main, "--root", self.home, *who, "--binary", BINARY, selection, "--out", out, *more)
        if not os.path.exists(out):
            return code, said, None
        with open(out, "rb") as f:
            return code, said, f.read()

    def judge(self, *lines, extra="", repos="[]", choice=None):
        """What is said of each line of a note: the names of its findings, or [] when it goes."""
        ids = self.chosen(*lines)
        text = HEAD % (repos, extra, "projects/own.md")
        if choice:
            text += "".join('[[note.line]]\nid = "%s"\n%s\n' % (ident, choice) for ident in ids)
        code, said, data = self.plan(text, "--skip-held")
        self.assertIn(code, (0, 1), said)
        blocks = re.split(r"\n  (?=HELD|GOES|STAYS)", said.split("\n\n")[1])
        names = {}
        for block in blocks[1:]:
            state, ident = block.split()[:2]
            names[ident.strip(",")] = re.findall(r"^ {11}([a-z-]+): ", block, re.M) if state == "HELD" else [] if state == "GOES" else ["stays"]
        self.assertEqual(set(names), set(ids), said)
        return [names[ident] for ident in ids], [
            line for note in (json.loads(data)["notes"] if data else []) for line in note["lines"]], said


class Planning(Private):
    def test_the_fixture(self):
        code, said, data = self.plan(os.path.join(FIXTURE, "settled.toml"))
        self.assertEqual(code, 0, said)
        with open(os.path.join(FIXTURE, "manifest.json"), "rb") as f:
            self.assertEqual(data, f.read())
        self.assertIn(manifest.digest(data), said)
        self.assertEqual(manifest.load(data), json.loads(data))
        code, said, data = self.plan(os.path.join(FIXTURE, "selection.toml"))
        self.assertEqual((code, data), (1, None))
        self.assertEqual(re.findall(r"^ {11}([a-z-]+): ", said, re.M), ["category", "uncited", "credential", "reference", "path"])
        self.assertNotIn("marzipan", said)
        self.assertNotIn("Digest", said)

    def test_held_lines_are_not_in_a_manifest_that_skips_them(self):
        code, said, data = self.plan(os.path.join(FIXTURE, "selection.toml"), "--skip-held")
        self.assertEqual(code, 1)
        self.assertEqual(sum(len(note["lines"]) for note in json.loads(data)["notes"]), 4)
        self.assertNotIn(b"region", data)
        self.assertNotIn(b"held", data)
        self.assertEqual(os.stat(os.path.join(self.folder, "manifest-1.json")).st_mode & 0o777, 0o600)

    def test_the_original_is_not_changed(self):
        before = snapshot(self.home)
        for name in ("selection.toml", "settled.toml"):
            self.plan(os.path.join(FIXTURE, name), "--skip-held")
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual(set(os.listdir(self.home)) - {"index"}, {"exograph.toml", "vaults"})

    def test_nothing_of_what_was_left_out(self):
        code, said, data = self.plan(os.path.join(FIXTURE, "settled.toml"))
        text = data.decode()
        for canary in CANARIES:
            self.assertNotIn(canary.casefold(), text.casefold())
        # Neither may a hash be there that lets somebody test a guess at a private line or note.
        for path, (_, _, content) in snapshot(self.home).items():
            self.assertNotIn(hashlib.sha256(content).hexdigest()[:12], text, path)
            for line in content.decode().splitlines():
                self.assertNotIn(lid(re.sub(r"^\s*- ", "", line).rstrip()), text, line)
        for private in ("Saffron", "Physiotherapy", "Tamarind", "Sumac", "raise before", "One worker drains", "leaving in spring", "marzipan"):
            self.assertNotIn(private, said)

    def test_the_output_does_not_depend_on_what_was_left_out(self):
        def both():
            return [self.plan(os.path.join(FIXTURE, name), "--skip-held")[::2] + (
                re.sub(r"manifest-\d+", "", self.plan(os.path.join(FIXTURE, name), "--skip-held")[1]),) for name in ("selection.toml", "settled.toml")]
        before = both()
        vault = os.path.join(self.home, "vaults/person/alex")
        self.put("personal/health.md", "# Appointments\n\n- [fact] Something else entirely #stated %s\n" % SAID)
        self.put("personal/new.md", "# A new private note\n\n- [decision] Leave the team #stated %s\n" % SAID)
        self.put("sources/chats/new.md", "---\ntype: chat\n---\nm1 Robin: hello\n")
        self.put("notes/helper.md", "# Notes of the helper\n\n- [fact] Alex is tired #hunch %s\n" % SAID, "agent/helper")
        os.unlink(os.path.join(vault, "personal/moving.md"))
        os.unlink(os.path.join(vault, "sources/meetings/queue-review-2026-10-02.md"))
        queue = os.path.join(vault, "projects/queue.md")
        with open(queue, encoding="utf-8") as f:
            text = f.read()
        # A line after the chosen ones, prose and a relation, in a note of which only lines were chosen.
        changed = re.sub(r"- \[idea\].*\n", "", text).replace("- depends_on [[Moving away]]", "- part_of [[Elsewhere]]").replace("Tamarind.", "Clove.")
        self.assertNotEqual(changed, text)
        with open(queue, "w", encoding="utf-8") as f:
            f.write(changed)
        self.assertEqual(both(), before)

    def test_what_holds_a_line_back(self):
        self.put("personal/zebra.md", "# Zebrafish\n")
        self.put("personal/tokyo.md", "# \u6771\u4eac\n")
        os.mkfifo(os.path.join(self.home, "vaults/person/alex/pipe.md"))
        self.put("personal/plan.md", "---\n# a remark\ntitle:\n  The Lisbon\n  plan\n---\n# Project Cedar\n")
        cases = {
            "The queue is drained at night": [],
            "The key of the map is a commit, and tokens are counted": [],
            "Routes such as /api/quotes stay, and src/people.rs too": [],
            "Log in with password=hunter2222": ["credential"],
            "Use AKIAABCDEFGHIJKLMNOP for it": ["credential"],
            "Push with ghp_abcdefghijklmnopqrstuvwxyz0123456789": ["credential"],
            "It is at https://bob:hunter2@example.test/x": ["credential", "path", "reference"],
            "The header is Authorization: Bearer abcdefghijklmnop1234": ["credential"],
            "Its api key: 'k-1234567'": ["credential"],
            "The password is hunter22": ["maybe-credential"],
            "Try Zm9vYmFyMTIzNDU2Nzg5MFhZWnF3ZXJ0eQ in the form": ["maybe-credential"],
            "Look in ~/notes for it": ["path"],
            "It is in C:\\Users\\alex\\x": ["path"],
            "The file .env sets it": ["path"],
            "The list is in hr/list.csv": ["path"],
            "Ask dana@example.test": ["path"],
            "As discussed, one region": ["reference"],
            "See above for the reason": ["reference"],
            "It is in projects/queue.md": ["reference"],
            "Docs are at https://example.test/x": ["reference"],
            "The zebrafish tank is fine": [],
            "Zebrafish starts in May": ["reference"],
            "It waits for the lisbon plan": ["reference"],
            "It waits for project cedar": ["reference"],
            "A remark: go to [[Moving away|the timeline]] by https://example.test/y for the Lisbon plan": ["reference"],
            "It is in ~/one, ~/two and at eve@example.test": ["path"],
            "\u5148\u9031\u6771\u4eac\u3067\u6c7a\u3081\u305f": ["reference"],
            "\u5148\u9031\u6c7a\u3081\u305f": [],
            "Flagged #stated-later, see doc#hunch": [],
            "@effective[2026-02-30,2026-03) Quiet": ["form"],
            "@effective[2026-03,2026-02) Quiet": ["form"],
            "It waits for [[Nowhere]]": ["reference"],
            "It waits for [[Own#^0123456789ab]]": ["reference"],
            "Two\u00a0words": ["hidden"],
            "Two\u200bwords": ["form"],
            "Kept as #stated and (by:bob 2026-01-01) twice": [],
            "It has a broken (by: mark": ["form"],
            "It quotes (by:nobody": ["form"],
            "x" * 1990: ["form"],
        }
        lines = ["[fact] %s %s %s" % (text, STAMP, SAID) for text in cases]
        found, made, said = self.judge(*lines)
        self.assertIn("Flagged #stated-later, see doc#hunch", [line["text"] for line in made])
        for (text, wanted), got in zip(cases.items(), found):
            self.assertEqual(sorted(got), sorted(wanted), text[:60])
        self.assertIn("Moving away; https://example.test/y; the Lisbon plan.", said)
        self.assertIn("~/one,; ~/two; eve@example.test\n", said)
        for secret in ("hunter2", "AKIAABC", "ghp_", "k-1234567", "abcdefghijklmnop1234", "Zm9v"):
            self.assertNotIn(secret, said)

    def test_what_a_line_has_to_have(self):
        found, _, _ = self.judge("[Loud Thing] A " + STAMP + " " + SAID, "[x-ray] B (by:alex 2026-11-01) " + SAID,
                                 "[fact] C #stated (by:alex) (unsourced - owner fiat, retro)", "[fact] D #stated (unsourced - owner fiat, retro)",
                                 "[fact] E " + STAMP, "[endorsed] F " + STAMP + " " + SAID)
        self.assertEqual(found, [["category"], ["form"], ["form"], ["form"], [], ["category"]])

    def test_acceptance_and_its_limits(self):
        line = "[fact] Zebrafish, see [[Moving away|the note]], is in ~/x " + STAMP + " src:[[Walk with Robin]] @m1 (2026-11-01)"
        self.assertEqual(sorted(self.judge(line)[0][0]), ["path", "reference", "uncited"])
        found, (made,), _ = self.judge(line, choice='accept = ["path", "reference", "uncited"]')
        self.assertEqual(found, [[]])
        self.assertEqual(made["text"], "Zebrafish, see the note, is in ~/x")
        self.assertEqual(made["unsourced"], "imported, no shared source")
        self.assertNotIn("sources", made)
        for name in plan.NEVER:
            code, said, _ = self.plan(HEAD % ("[]", "", "projects/own.md") + '[[note.line]]\nid = "%s"\naccept = ["%s"]\n' % (lid(line), name))
            self.assertEqual(code, 2)
            self.assertIn("cannot be accepted", said)

    def test_a_line_without_a_source_reads_like_one_whose_source_stays_private(self):
        _, (one,), _ = self.judge("[fact] Same words " + STAMP + " src:[[Walk with Robin]] (2026-11-01)", choice='accept = ["uncited"]')
        _, (two,), _ = self.judge("[fact] Same words " + STAMP + " (2026-11-01)", choice="")
        self.assertEqual(one, two)
        found, made, _ = self.judge("[fact] Same words " + STAMP + " src:[[Walk with Robin]] (2026-11-01)", "[fact] Same words " + STAMP + " (2026-11-01)",
                                    choice='accept = ["uncited"]')
        self.assertEqual((found, made), ([[], []], [one]))

    def test_who_wrote_it_is_said_and_not_claimed(self):
        ok = json.loads(subprocess.run(
            [BINARY, "call", "--root", self.home, "--as", "agent:helper", "--for", "person:alex", "note_append", json.dumps({
                "note": "projects/real.md", "title": "Real", "vault": "person/alex", "observations": [
                    {"category": "fact", "text": "Written through the server", "provenance": "inferred", "date": "2026-11",
                     "effective_from": "2026-01", "effective_to": "2027", "unsourced": "a test"}]})],
            capture_output=True, check=True, text=True).stdout)
        self.assertEqual(ok["vault"], "person/alex")
        code, said, data = self.plan(HEAD % ("[]", "", "projects/real.md"))
        self.assertEqual(code, 0, said)
        line = json.loads(data)["notes"][0]["lines"][0]
        self.assertRegex(line["attribution"], r"^written by agent:helper for person:alex on 20\d\d-\d\d-\d\d$")
        self.assertEqual([line[name] for name in ("provenance", "date", "effective_from", "effective_to")], ["inferred", "2026-11", "2026-01", "2027"])
        found, made, _ = self.judge("[fact] By a stamp " + STAMP + " " + SAID, "[fact] By nobody #stated " + SAID)
        self.assertEqual(found, [[], []])
        self.assertEqual([line["attribution"] for line in made], ["written by person:alex on 2026-11-01, by its stamp alone", "writer not recorded"])

    def test_replaced_and_disputed_lines(self):
        old, disputed = "[decision] Old " + STAMP + " " + SAID, "[decision] Doubtful " + STAMP + " " + SAID
        new = "[supersedes] New [[Own#^%s]] %s %s" % (lid(old), STAMP, SAID)
        self.put("personal/doubts.md", "# Doubts\n\n- [contradiction] Not so [[Own#^%s]] %s %s\n" % (lid(disputed), STAMP, SAID))
        found, _, said = self.judge(old, disputed, new)
        self.assertEqual(found, [["stays"], ["disputed"], ["category"]])
        self.assertNotIn("Doubts", said)
        found, made, _ = self.judge(old, disputed, new, choice='category = "decision"\naccept = ["disputed"]')
        self.assertEqual(found, [["replaced"], [], []])
        self.assertEqual([(line["category"], line["text"]) for line in made], [("decision", "Doubtful"), ("decision", "New")])

    def test_a_link_to_a_note_that_sends_nothing_does_not_stay(self):
        good = "[fact] Goes by [[Second]] %s %s" % (STAMP, SAID)
        text = HEAD % ("[]", "", "projects/own.md") + '[[note]]\nfrom = "projects/second.md"\nto = "decisions/second.md"\ntitle = "Second"\n'
        self.chosen(good)
        self.put("projects/second.md", "# Second\n\n- [fact] Fine %s %s\n" % (STAMP, SAID))
        code, said, data = self.plan(text)
        self.assertEqual(code, 0, said)
        self.assertIn(b"Goes by [[decisions/second.md]]", data)
        self.put("projects/second.md", "# Second\n\n- [fact] Look in ~/x %s %s\n" % (STAMP, SAID))
        code, said, data = self.plan(text, "--skip-held")
        self.assertEqual((code, data), (1, None), said)
        self.assertIn("leans on what is not in this import: Second", said)

    def test_code_only_from_the_repositories_named(self):
        repo = os.path.join(self.folder, "queue")
        os.mkdir(repo)
        env = {"HOME": self.folder, "PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1"}

        def git(*args):
            return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.test", "-C", repo, *args],
                                  env=env, check=True, capture_output=True, text=True).stdout.strip()
        git("init", "-q", "-b", "main")
        for name in ("kept.py", "moved.py"):
            with open(os.path.join(repo, name), "w") as f:
                f.write("def go():\n    return 1\n")
        git("add", "-A"), git("commit", "-q", "-m", "one")
        commit = git("rev-parse", "HEAD")
        with open(os.path.join(repo, "moved.py"), "w") as f:
            f.write("def go():\n    return 2\n")
        git("commit", "-q", "-a", "-m", "two")
        with open(os.path.join(self.home, "exograph.toml"), "a") as f:
            f.write('\n[[repo]]\nurl = "file://%s"\nid = "example.test/acme/queue"\n' % repo)
        subprocess.run([BINARY, "sync", "--root", self.home], env=env, check=True, capture_output=True)
        lines = ["[fact] In code://example.test/acme/%s@%s, always %s (2026-11-01)" % (at, commit, STAMP) for at in (
            "queue/kept.py", "queue/moved.py", "queue/gone.py", "queue-private/kept.py", "queue/hr/list.py")]
        lines.append("[fact] In code://example.test/acme/queue/kept.py@%s %s (2026-11-01)" % (commit[:9], STAMP))
        found, made, _ = self.judge(*lines, repos='["example.test/acme/queue"]')
        self.assertEqual([sorted(names) for names in found], [[], ["broken"], ["broken"], ["broken", "code"], ["broken", "path"], ["form"]])
        self.assertEqual(made[0]["text"], "In code://example.test/acme/queue/kept.py@%s, always" % commit)
        self.assertNotIn("unsourced", made[0])
        self.assertEqual(self.judge(lines[0])[0], [["code"]])

    def test_sources_only_as_allowed(self):
        allow = '[[source]]\nfrom = "%s"\nto = "sources/shared/review.md"\n' % REVIEW
        line = "[fact] One %s src:[[Queue review 2026-11-12]] @m3 src:[[Nowhere]] src:[[Queue review 2026-10-02]] (2026-11-01)" % STAMP
        found, _, said = self.judge(line, extra=allow)
        self.assertEqual(found, [["broken", "uncited"]])
        self.assertNotIn("2026-10-02", said)
        # A month is a place in a source that contract 4.2 reads and note_append does not write.
        places = ["[fact] At %s %s src:[[Queue review 2026-11-12]] %s (2026-11-01)" % (at, STAMP, at) for at in ("@2026-11", "@2026-11-12", "p.3", "@m0")]
        good = "[fact] On no day #stated (by:alex 2026-11-01) %s (2026-02-30)" % SAID.split(" (2026")[0]
        self.assertEqual(self.judge(*places, good, extra=allow)[0], [["form"], [], [], [], ["form"]])
        found, (made,), _ = self.judge(line, extra=allow, choice='accept = ["broken", "uncited"]')
        self.assertEqual(made["sources"], [{"at": "m3", "title": "sources/shared/review.md"}])

    def test_selections_that_are_refused(self):
        self.chosen("[fact] Fine " + STAMP + " " + SAID)
        self.put("notes/talk.md", "---\ntype: transcript\n---\n# Talk\n")
        self.put("sessions/one.md", "# One\n")
        self.put("notes/windows.md", "---\r\ntitle: W\r\ntype: 'chat log'\r\n---\r\n# W\r\n")
        self.put("notes/list.md", "---\ntitle:\n  A walk\ntype:\n  - chat\ntags: [a]\n---\n# Walk\n")
        self.put("sources/meetings/wrapped.md", "---\ntype:\n  Transcript\n---\n# Walk\n")
        self.put("notes/schema.md", "---\ntitle: Schema\nshape:\n  type: message\n---\n# Schema\n\ntype: message\n\n- [fact] Fine %s %s\n" % (STAMP, SAID))
        self.assertEqual(self.plan(HEAD % ("[]", "", "notes/schema.md"))[0], 0)
        good = HEAD % ("[]", "", "projects/own.md")
        source = '[[source]]\nfrom = "%s"\nto = "%s"\n'
        cases = {
            "is not TOML": good + "[[",
            "two notes would have the title": good + good.split("own.md\"\n")[1].join(['[[note]]\nfrom = "projects/queue.md"\n', ""]).replace("chosen", "other"),
            "of another version": good.replace("version = 1", "version = 2"),
            "[[note]] has": good + 'extra = "x"\n',
            "[to] needs": good.replace("team/engineering", "team"),
            "whole repository ids": good.replace("repos = []", 'repos = ["github.com"]'),
            "is chosen twice": good + good.split("[[note]]")[1].join(["[[note]]", ""]),
            "holds no note projects/none.md": good.replace("projects/own.md", "projects/none.md"),
            "holds no note Own.md": good.replace("projects/own.md", "Own.md"),
            "a note is a file outside sources/": good.replace("projects/own.md", REVIEW),
            "a source is a file under sources/": good.replace("repos = []", "repos = []\n" + source % ("projects/own.md", "sources/x.md")),
            "is a chat or a transcript, which is never a source": good.replace("repos = []", "repos = []\n" + source % ("sources/chats/walk-with-robin.md", "sources/x.md")),
            "is a chat or a transcript, which is never a note": good.replace("projects/own.md", "notes/talk.md"),
            "notes/list.md is a chat": good.replace("projects/own.md", "notes/list.md"),
            "sources/meetings/wrapped.md is a chat": good.replace("repos = []", "repos = []\n" + source % ("sources/meetings/wrapped.md", "sources/x.md")),
            "notes/windows.md is a chat": good.replace("projects/own.md", "notes/windows.md"),
            "looks like a credential": good.replace('"Chosen"', '"password: hunter2222"'),
            "sessions/one.md is a chat": good.replace("projects/own.md", "sessions/one.md"),
            "an edited line has a new id": good + '[[note.line]]\nid = "0123456789ab"\n',
            "id of 12 hex digits": good + '[[note.line]]\nid = "xyz"\n',
            "no category an imported line can have": good + '[[note.line]]\nid = "0123456789ab"\ncategory = "supersedes"\n',
            "leave it out to choose the whole note": good + "line = []\n",
            "../x.md cannot be used": good.replace("decisions/chosen.md", "../x.md"),
        }
        before = snapshot(self.home)
        for wanted, text in cases.items():
            code, said, data = self.plan(text)
            self.assertEqual((code, data), (2, None), wanted)
            self.assertIn(wanted, said)
        code, said, _ = self.plan(good, who=("--as", "person:nobody"))
        self.assertEqual(code, 2)
        self.assertIn("no server started for person:nobody", said)
        self.assertEqual(snapshot(self.home), before)

    def test_an_existing_file_is_never_replaced(self):
        path = os.path.join(self.folder, "manifest-1.json")
        with open(path, "w") as f:
            f.write("mine")
        code, _, data = self.plan(os.path.join(FIXTURE, "settled.toml"))
        self.assertEqual((code, data), (2, b"mine"))


class Faulty(BaseHTTPRequestHandler):
    """A proxy that loses one write: before it reaches the server, or its answer."""

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        fault = None
        if b'"note_append"' in body:
            with self.server.lock:
                self.server.writes += 1
                fault = self.server.faults.get(self.server.writes)
        if fault == "before":
            return self.close()
        connection = http.client.HTTPConnection(self.server.to, timeout=60)
        connection.request(self.command, self.path, body, {k: v for k, v in self.headers.items() if k.lower() != "connection"})
        answer = connection.getresponse()
        data = answer.read()
        connection.close()
        if fault == "after":
            return self.close()
        self.send_response(answer.status)
        for name, value in answer.getheaders():
            if name.lower() not in ("transfer-encoding", "connection", "content-length", "date", "server"):
                self.send_header(name, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_DELETE = do_POST

    def close(self):
        self.close_connection = True
        self.connection.shutdown(2)

    def log_message(self, *_):
        pass


class Applying(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(FIXTURE, "manifest.json"), "rb") as f:
            cls.data = f.read()

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="hosted-seed-test-")
        self.addCleanup(shutil.rmtree, self.folder)
        self.shared = demo.Shared(BINARY, self.folder)
        self.addCleanup(self.shared.stop)

    def apply(self, value=None, approve=True, url=None, token=None, data=None):
        data = data or (manifest.spell(value) if value else self.data)
        path = os.path.join(self.folder, "manifest-%s.json" % threading.get_ident())
        with open(path, "wb") as f:
            f.write(data)
        approval = ("--approve", manifest.digest(data) if approve is True else approve) if approve else ()
        return call(apply.main, path, "--url", url or self.shared.url, "--token", "env:" + VARIABLE, *approval, token=token or self.shared.token)

    def truth(self):
        """The notes and the write log. Not the server's git, which it commits to on a timer."""
        return {path: data for path, (_, _, data) in snapshot(self.shared.vault).items() if data and not path.startswith(".git/")}

    def lines(self, value=None):
        """How often each line of the manifest stands in the hosted vault."""
        text = "\n".join(data.decode() for path, data in self.truth().items() if path.endswith(".md")).split("\n")
        return [sum(manifest.is_there(line, found) for found in text)
                for note in (value or json.loads(self.data))["notes"] for line in note["lines"]]

    def value(self, count=1, path="decisions/many.md", **more):
        """A manifest of `count` lines."""
        to = {"organisation": "acme", "vault": TEAM}
        lines = [{"category": "fact", "text": "Fact number %d" % n, "attribution": "written by person:alex on 2026-11-01",
                  "provenance": "stated", "date": "2026-11-01", "unsourced": manifest.NO_SOURCE, **more} for n in range(count)]
        for line in lines:
            line["key"] = manifest.key(to, path, line)
        return {"version": 1, "to": to, "notes": [{"note": path, "title": "All of " + path[:-3], "lines": lines}]}

    def test_without_approval_nothing_is_written(self):
        before = self.truth()
        code, said = self.apply(approve=None)
        self.assertEqual(code, 0, said)
        self.assertIn("2 to write, 0 there already", said)
        self.assertIn("--approve " + manifest.digest(self.data), said)
        code, said = self.apply(approve="sha256:" + "0" * 64)
        self.assertEqual(code, 2)
        self.assertIn("not the one that was approved", said)
        self.assertEqual(self.truth(), before)

    def test_a_manifest_that_was_edited_is_refused(self):
        before = self.truth()

        def edited(change, again=False):
            value = json.loads(self.data)
            change(value["notes"][1], value["notes"][1]["lines"][0])
            if again:
                line = value["notes"][1]["lines"][0]
                line["key"] = manifest.key(value["to"], value["notes"][1]["note"], line)
            return manifest.spell(value)
        twice, titled = self.value(), self.value()
        twice["notes"] *= 2
        titled["notes"] += self.value(1, "decisions/other.md")["notes"]
        titled["notes"][1]["title"] = titled["notes"][0]["title"].upper()
        cases = [
            (edited(lambda note, line: line.update(text="Three workers")), "its key no longer fits"),
            (edited(lambda note, line: note.update(note="decisions/other.md")), "its key no longer fits"),
            (edited(lambda note, line: line.update(attribution="written by dana")), "an attribution"),
            (edited(lambda note, line: line.update(text="password: hunter22"), True), "looks like a credential"),
            (edited(lambda note, line: note.update(title="password: hunter22")), "looks like a credential"),
            (edited(lambda note, line: line.update(provenance="hunch")), "its key no longer fits"),
            (edited(lambda note, line: line.update(note="x")), "its members"),
            (edited(lambda note, line: note["lines"].append(line)), "a line is in it twice"),
            (edited(lambda note, line: line.update(date="2026-02-30"), True), "a date"),
            (edited(lambda note, line: line.update(unsourced="x"), True), "says it has none"),
            (edited(lambda note, line: line.update(sources=line["sources"] * 21), True), "how many sources"),
            (edited(lambda note, line: line["sources"][0].update(at="2026-02-30"), True), "a source"),
            (edited(lambda note, line: line.update(effective_from="2026-03", effective_to="2026"), True), "a date"),
            (edited(lambda note, line: line.update(category="supersedes"), True), "a category"),
            (edited(lambda note, line: note.update(note="sources/x.md"), True), "the path"),
            (manifest.spell(twice), "a note is in it twice"), (manifest.spell(titled), "two notes of one title"),
            (self.data.replace(b'"version": 1', b'"version": true'), "its version"),
            (manifest.spell(self.value(unsourced="x")).replace(b',\n          "unsourced": "x"', b""), "nothing behind it"),
            (self.data.replace(b"\n", b"\r\n"), "not spelled"), (self.data[:-20], "not JSON"), (b"[1]", "its members"),
        ]
        for data, wanted in cases:
            code, said = self.apply(data=data)
            self.assertEqual(code, 2, wanted)
            self.assertIn(wanted, said)
            self.assertNotIn("hunter22", said)
        self.assertEqual(self.truth(), before)

    def test_the_lines_are_the_importers_and_say_who_wrote_them(self):
        code, said = self.apply()
        self.assertEqual(code, 0, said)
        self.assertNotIn(self.shared.token, said)
        self.assertEqual(self.lines(), [1] * 6)
        session = self.shared.session(self.shared.reader)
        ok, body = session.ask("read", vault=TEAM, note="decisions/queue.md", verbosity="detailed")
        self.assertTrue(ok)
        wanted = json.loads(self.data)["notes"][1]["lines"]
        self.assertEqual(len(body["lines"]), len(wanted))
        texts = body["text"].split("\n")
        for got, line in zip(body["lines"], wanted):
            self.assertEqual((got["author"]["chain"], got["author"]["identity_trust"]), (["person:dana"], "credential"))
            self.assertEqual((got["category"], got["provenance"], got["date"]), (line["category"], line["provenance"], line["date"]))
            self.assertTrue(all(source["resolved"] for source in got["sources"]))
            self.assertIn(line["attribution"], texts[got["loc"]["lines"][0] - 1])
        ok, body = session.ask("search", query="Parked jobs thirty days", scope=["notes"], author={"agent": "alex"}, verbosity="detailed")
        self.assertEqual(body.get("hits"), [])
        ok, body = session.ask("links", vault=TEAM, note="decisions/queue.md", direction="in")
        self.assertIn("decisions/storage.md", [edge["from"].get("note") for edge in body["edges"]])

    def test_nothing_private_reaches_the_host(self):
        self.assertEqual(self.apply()[0], 0)
        self.shared.stop()          # it commits the vault first
        found = b"".join(data for _, _, data in snapshot(self.shared.root, ()).values())
        found += subprocess.run(["git", "-C", self.shared.vault, "cat-file", "--batch", "--batch-all-objects"], check=True, capture_output=True).stdout
        self.assertIn(b"Two workers drain the release queue", found)
        for canary in CANARIES:
            if canary not in ("health", "chats"):       # words of git's and the server's own files
                self.assertNotIn(canary.casefold().encode(), found.lower(), canary)

    def test_a_second_run_writes_nothing(self):
        self.assertEqual(self.apply()[0], 0)
        before = self.truth()
        code, said = self.apply()
        self.assertEqual(code, 0, said)
        self.assertNotIn("wrote", said)
        self.assertEqual(self.truth(), before)
        # Also as somebody else, whose stamp would be another.
        self.assertEqual(self.apply(token=self.shared.reader)[0], 0)
        self.assertEqual(self.truth(), before)

    def test_a_run_that_was_cut_is_finished_by_the_next(self):
        for number in (1, 2):
            for fault in ("before", "after"):
                with self.subTest(write=number, lost=fault):
                    value = self.value(2, "decisions/%s-%d-a.md" % (fault, number))
                    value["notes"] += self.value(3, "decisions/%s-%d-b.md" % (fault, number))["notes"]
                    proxy = ThreadingHTTPServer(("127.0.0.1", 0), Faulty)
                    proxy.to, proxy.faults, proxy.writes, proxy.lock = self.shared.server.address, {number: fault}, 0, threading.Lock()
                    threading.Thread(target=proxy.serve_forever, daemon=True).start()
                    try:
                        code, said = self.apply(value, url="http://127.0.0.1:%d/mcp" % proxy.server_port)
                        self.assertEqual(code, 1, said)
                        self.assertIn("Run the same command again", said)
                        landed = 2 * (number == 2 or fault == "after") + 3 * (number == 2 and fault == "after")
                        self.assertEqual(sum(self.lines(value)), landed)
                        code, said = self.apply(value, url="http://127.0.0.1:%d/mcp" % proxy.server_port)
                        self.assertEqual(code, 0, said)
                        self.assertEqual(self.lines(value), [1] * 5)
                    finally:
                        proxy.shutdown()
                        proxy.server_close()

    def test_two_runs_at_once_write_each_line_once(self):
        value, path = self.value(420), os.path.join(self.folder, "both.json")
        with open(path, "wb") as f:
            f.write(manifest.spell(value))
        both = [subprocess.Popen([sys.executable, os.path.join(demo.HERE, "apply.py"), path, "--url", self.shared.url, "--token", "env:" + VARIABLE,
                                  "--approve", manifest.digest(manifest.spell(value))], env={**os.environ, VARIABLE: self.shared.token},
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) for _ in range(3)]
        for one in both:
            said = one.communicate(timeout=120)[0]
            self.assertEqual(one.returncode, 0, said)
        self.assertEqual(self.lines(value), [1] * 420)

    def test_a_note_that_is_there_is_added_to(self):
        before = self.shared.text("decisions/region.md")
        value = self.value(1, "decisions/region.md")
        code, said = self.apply(value)
        self.assertEqual(code, 0, said)
        self.assertIn("1 to write, 0 there already, in the note that is there", said)
        after = self.shared.text("decisions/region.md")
        self.assertTrue(after.startswith(before.rstrip("\n")))
        self.assertEqual(self.lines(value), [1])

    def test_a_long_note_is_read_whole(self):
        value = self.value(130)
        self.assertEqual(self.apply(value)[0], 0)
        before, page = self.truth(), apply.PAGE
        self.addCleanup(setattr, apply, "PAGE", page)
        for apply.PAGE in (7, 50, page):
            code, said = self.apply(value)
            self.assertEqual(code, 0, said)
            self.assertIn("0 to write, 130 there already", said)
        self.assertEqual(self.truth(), before)

    def test_a_note_that_fits_no_answer_is_read_in_parts(self):
        filler = "".join("%d %s\n" % (n, "x" * 1500) for n in range(300))
        self.shared.put("decisions/region.md", self.shared.text("decisions/region.md") + "\n## More\n\n" + filler)
        self.assertTrue(self.shared.session().ask("read", vault=TEAM, note="decisions/region.md", max_lines=apply.PAGE)[1].get("cut"))
        value = self.value(2, "decisions/region.md")
        for wanted in ("2 to write, 0 there already", "0 to write, 2 there already"):
            code, said = self.apply(value)
            self.assertEqual(code, 0, said)
            self.assertIn(wanted, said)
        self.assertEqual(self.lines(value), [1, 1])

    def test_every_form_of_a_line_is_found_again(self):
        source = [{"title": REVIEW}, {"title": REVIEW, "at": "m12"}, {"title": REVIEW, "at": "p.4"}, {"title": REVIEW, "at": "2026-11-12"}]
        forms = [dict(effective_from="2026"), dict(effective_from="2026-01", effective_to="2026-03-04"), dict(date="2025"), dict(date="2025-07"),
                 dict(text="Ends in a (bracket) [x] *y* `z` | \\ $&"), dict(text="\u6771\u4eac \u00e9t\u00e9 \u2013 fine"), dict(provenance="hunch", category="a-b_c"),
                 dict(text="In code://example.test/a/b/c.py#L1-L2@" + "a" * 40), dict(attribution="writer not recorded"), dict(text="See [[decisions/region.md]]")]
        value = self.value()
        note = value["notes"][0]
        for form in forms:
            note["lines"] += self.value(1, **form)["notes"][0]["lines"]
        cited = self.value(1, sources=source)["notes"][0]["lines"][0]
        del cited["unsourced"]
        cited["key"] = manifest.key(value["to"], note["note"], cited)
        note["lines"].append(cited)
        # A source is only looked for, so a line of it that fits no answer does no harm.
        self.shared.put(REVIEW, "# Queue review 2026-11-12\n\n" + "x" * 3000000 + "\n")
        for _ in range(2):
            code, said = self.apply(value)
            self.assertEqual(code, 0, said)
            self.assertEqual(self.lines(value), [1] * (len(forms) + 2))

    def test_what_stops_it_before_the_first_write(self):
        self.assertEqual(self.apply(self.value(2))[0], 0)
        path = os.path.join(self.shared.vault, "decisions/many.md")
        with open(path, encoding="utf-8") as f:
            text = f.read()
        with open(path, "w", encoding="utf-8") as f:
            f.write(text.replace("Fact number 1", "Fact number one"))
        both = self.value(2)
        both["notes"] = self.value(1, "decisions/first.md")["notes"] + both["notes"]
        cited = self.value(1, "decisions/cited.md")
        line = cited["notes"][0]["lines"][0]
        line["sources"] = [{"title": "sources/none.md"}]
        del line["unsourced"]
        line["key"] = manifest.key(cited["to"], "decisions/cited.md", line)

        def to(**other):
            value = self.value(1, "decisions/else.md")
            value["to"].update(other)
            line = value["notes"][0]["lines"][0]
            line["key"] = manifest.key(value["to"], "decisions/else.md", line)
            return value
        titled = self.value(1, "decisions/else.md")
        titled["notes"][0]["title"] = "region"
        before = self.truth()
        for value, wanted in ((both, "says something else"), (cited, "holds no sources/none.md"), (titled, "already names decisions/region.md"), (to(organisation="other"), "another organisation"),
                              (to(vault="person/alex"), "cannot write to person/alex"), (to(vault="agent/builder-one"), "cannot write to")):
            code, said = self.apply(value)
            self.assertEqual(code, 1, said)
            self.assertIn(wanted, said)
            self.assertIn("Nothing was written", said)
        wrong = "exg_%s_%s" % ("0" * 12, "0" * 64)
        code, said = self.apply(token=wrong)
        self.assertEqual(code, 1)
        self.assertIn("token_refused", said)
        self.assertNotIn(wrong, said)
        self.assertEqual(self.truth(), before)

    def test_a_line_that_cannot_be_found_again_is_not_written_twice(self):
        value, data = self.value(1), manifest.spell(self.value(1))
        self.addCleanup(setattr, manifest, "arguments", manifest.arguments)
        manifest.arguments = lambda line: {"category": "fact", "text": "Changed on its way", "provenance": "stated", "unsourced": "x"}
        code, said = self.apply(data=data)
        self.assertEqual(code, 1, said)
        self.assertIn("is not in it as it was sent", said)
        self.assertEqual(self.shared.text(value["notes"][0]["note"]).count("Changed on its way"), 1)

    def test_a_note_that_changes_while_it_is_read(self):
        pages = []

        def read(changes):
            """`Hosted.read` of a note of two pages that changes between them so many times."""
            hosted, left = apply.Hosted.__new__(apply.Hosted), [changes]
            hosted.to = {"vault": TEAM}
            text = ("one\n", "two\n")

            class Client:
                def tool(self, _, args):
                    pages.append(args["max_lines"])
                    second = "lines" in args
                    left[0] -= second
                    checksum = "sha256:other" if second and left[0] >= 0 else manifest.digest("".join(text).encode())
                    return {"loc": {"note": "a.md", "checksum": checksum}, "text": text[second], "truncated": not second, "next": [2, 2]}
            hosted.client = Client()
            return hosted.read("a.md")
        self.assertEqual(read(apply.TRIES)[0], "one\ntwo\n")
        self.assertRaises(apply.Stopped, read, apply.TRIES + 1)
        self.assertEqual(set(pages), {apply.PAGE})

    def test_what_a_title_already_names(self):
        note = {"note": "decisions/a.md", "title": "A"}

        def new(answer):
            """`Hosted.new` when the server answers its one question so."""
            hosted = apply.Hosted.__new__(apply.Hosted)
            hosted.to = {"vault": TEAM}

            class Client:
                def tool(self, *_):
                    if isinstance(answer, Exception):
                        raise answer
                    return {"loc": {"note": answer}}
            hosted.client = Client()
            return hosted.new(note)
        self.assertIsNone(new(apply.ToolError("not_found")))
        self.assertIsNone(new("decisions/a.md"))        # another run made it a moment ago
        for answer in ("decisions/b.md", apply.ToolError("ambiguous")):
            self.assertRaises(apply.Stopped, new, answer)
        self.assertRaises(apply.ToolError, new, apply.ToolError("internal"))

    def test_the_token_goes_nowhere_in_the_clear(self):
        for url in ("http://memory.example/mcp", "http://127.0.0.1.example:80/mcp", "ftp://127.0.0.1:1/mcp", "http://127.0.0.1/mcp",
                    "http://user@127.0.0.1:1/mcp", "http://127.0.0.1:99999/mcp", "x"):
            code, said = self.apply(url=url)
            self.assertEqual(code, 2, url)
            self.assertIn("--url", said)

    def test_a_vault_is_put_back_from_a_copy(self):
        self.shared.stop()
        shutil.copytree(self.shared.root, self.shared.root + ".before")
        self.shared.start()
        before = self.truth()
        self.assertEqual(self.apply()[0], 0)
        ok, body = run.write(self.shared.session(), "org", "notices/later.md", "Written after the import", None)
        self.assertTrue(ok, body)
        self.shared.stop()
        shutil.rmtree(self.shared.vault)
        shutil.copytree(os.path.join(self.shared.root + ".before", "vaults", TEAM), self.shared.vault)
        shutil.rmtree(os.path.join(self.shared.root, "index"))
        self.shared.start()
        self.assertEqual(self.truth(), before)
        session = self.shared.session(self.shared.reader)
        self.assertFalse(session.ask("read", vault=TEAM, note="decisions/queue.md")[0])
        self.assertTrue(session.ask("read", vault="org", note="notices/later.md")[0])
        history = subprocess.run(["git", "-C", self.shared.vault, "log", "--all", "-p"], check=True, capture_output=True, text=True).stdout
        self.assertNotIn("imported", history)
        self.assertEqual(self.apply()[0], 0)
        self.assertEqual(self.lines(), [1] * 6)

    def test_a_line_is_withdrawn_without_the_host(self):
        self.assertEqual(self.apply()[0], 0)
        session = self.shared.session()
        body = session.ask("read", vault=TEAM, note="decisions/queue.md", verbosity="detailed")[1]
        ident = body["lines"][0]["loc"]["line_id"]
        ok, answer = session.ask("note_append", vault=TEAM, note="decisions/queue.md", expected_checksum=body["loc"]["checksum"], observations=[
            {"category": "supersedes", "text": "Withdrawn: imported by mistake [[Release queue#^%s]]" % ident, "provenance": "stated", "unsourced": "a test"}])
        self.assertTrue(ok and "unresolved" not in answer, answer)
        body = session.ask("read", vault=TEAM, note="decisions/queue.md", verbosity="detailed")[1]
        self.assertTrue(body["lines"][0]["superseded_by"])
        code, said = self.apply()
        self.assertEqual(code, 0, said)
        self.assertNotIn("wrote", said)

    def verify(self, receiver="agent:builder-one", token=None, data=None, digest=None, importer="person:dana", url=None, kept=None):
        path = os.path.join(self.folder, "approved.json")
        with open(path, "wb") as f:
            f.write(data or self.data)
        return call(verify.main, path, "--digest", digest or manifest.digest(data or self.data),
                    "--url", url or self.shared.url, "--token", "env:" + VARIABLE, "--receiver", receiver,
                    "--importer", importer, *(("--receipt", kept) if kept else ()), token=token or self.shared.reader)

    def test_receiver_after_import_and_correction(self):
        self.shared.stop()
        with open(os.path.join(self.shared.root, "exograph.toml"), "a") as f:
            f.write('\n[people.lee]\nteams = []\n')
        restricted = self.shared.issue("person:lee")
        self.shared.start()
        self.assertEqual(self.apply()[0], 0)
        before = self.truth()
        code, said = self.verify()
        self.assertEqual(code, 0, said)
        self.assertIn("6 retained, 0 changed, 0 unverified", said)
        hidden = self.verify("person:lee", restricted)
        self.assertEqual(hidden[0], 1)
        self.assertIn("0 retained, 0 changed, 6 unverified", hidden[1])
        self.assertEqual(before, self.truth())

        session = self.shared.session()
        ok, body = session.ask("read", vault=TEAM, note="decisions/queue.md", verbosity="detailed")
        self.assertTrue(ok)
        ident = body["lines"][0]["loc"]["line_id"]
        ok, answer = session.ask("note_append", vault=TEAM, note="reviews/change.md", title="Correction", observations=[
            {"category": "supersedes", "text": "Tamarind [[Release queue#^%s]]" % ident,
             "provenance": "stated", "unsourced": "a test"}])
        self.assertTrue(ok and "unresolved" not in answer, answer)
        before = self.truth()
        code, changed = self.verify()
        self.assertEqual(code, 1, changed)
        self.assertIn("2.1 changed", changed)
        self.assertIn("5 retained, 1 changed, 0 unverified", changed)
        self.assertEqual(hidden, self.verify("person:lee", restricted))
        self.assertEqual(before, self.truth())
        self.shared.stop()
        shutil.rmtree(os.path.join(self.shared.root, "index"))
        self.shared.start()
        self.assertEqual((code, changed), self.verify())
        for secret in (*CANARIES, self.shared.reader, restricted, self.shared.token, ident, "change.md",
                       "decisions/", "sources/", "Two workers", "de7cc313f939"):
            self.assertNotIn(secret, said + hidden[1] + changed)

    def test_receiver_needs_approval_and_distinct_authenticated_identities(self):
        self.assertEqual(self.apply()[0], 0)
        with patch.object(verify.Client, "initialize", side_effect=AssertionError):
            self.assertEqual(self.verify(digest=manifest.digest(b"another approval"))[0], 2)
            self.assertEqual(self.verify(receiver="person:dana")[0], 2)
        for options in ({"token": self.shared.token}, {"importer": "agent:reviewer"}):
            code, said = self.verify(**options)
            self.assertEqual(code, 1)
            self.assertIn("6 unverified", said)

    def test_objection_through_links_and_repeated_mentions(self):
        value = self.value(text="From [[decisions/region.md]] to [[decisions/region.md]]")
        data = manifest.spell(value)
        self.assertEqual(self.apply(value)[0], 0)
        self.assertEqual(self.verify(data=data)[0], 0)
        session = self.shared.session()
        note = value["notes"][0]["note"]
        ok, body = session.ask("read", vault=TEAM, note=note, verbosity="detailed")
        self.assertTrue(ok)
        ident = body["lines"][0]["loc"]["line_id"]
        ok, answer = session.ask("note_append", vault=TEAM, note="reviews/objection.md", title="Objection", observations=[
            {"category": "contradiction", "text": "Disagree [[%s#^%s]]" % (note, ident),
             "provenance": "stated", "unsourced": "a test"}])
        self.assertTrue(ok and "unresolved" not in answer, answer)
        code, said = self.verify(data=data)
        self.assertEqual(code, 1)
        self.assertIn("1.1 changed (review)", said)
        self.assertNotIn("Disagree", said)

    def test_missing_dependencies_and_changed_words(self):
        self.assertEqual(self.apply()[0], 0)
        note = "decisions/queue.md"
        text = self.shared.text(note)
        self.shared.put(note, text.replace("Two workers", "Three workers"))
        code, said = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("2.1 changed", said)
        self.assertIn("5 retained, 1 changed, 0 unverified", said)
        os.remove(os.path.join(self.shared.vault, note))
        code, said = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("1.2 unverified", said)  # the link to the missing queue note
        self.assertIn("1 retained, 0 changed, 5 unverified", said)
        self.shared.put(note, text)
        os.remove(os.path.join(self.shared.vault, REVIEW))
        code, said = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("2.3 retained", said)    # the one line without a citation
        self.assertIn("1 retained, 0 changed, 5 unverified", said)
        self.assertNotIn(REVIEW, said)

    def test_incomplete_read_back_only_uses_the_receiver_and_never_resends(self):
        self.assertEqual(self.apply()[0], 0)
        before = self.truth()
        real = verify.Client.tool

        def faulty(client, tool, args):
            self.assertTrue(client.token == self.shared.reader)
            self.assertIn(tool, ("status", "read", "links"))
            if tool == "status":
                body = real(client, tool, args)
                body["server"]["write_vaults"] = []
                if fault == "skipped":
                    body["vault"]["skipped"]["oversize"] = 1
                return body
            self.assertEqual(args["vault"], TEAM)
            if tool == "links" and fault == "links":
                if "cursor" in args:
                    raise verify.Failure("transport", "timeout", "Tamarind")
                return {"edges": [], "more": True, "cursor": "next"}
            if tool == "read" and "verbosity" in args:
                args = dict(args, max_lines=12)
                if "lines" in args and fault == "page":
                    return {"cut": True}
            body = real(client, tool, args)
            if tool == "links" and fault == "duplicate":
                body["edges"] *= 2
            if tool == "read" and args["note"] == REVIEW and fault == "source":
                body["loc"]["vault"] = "person/dana"
            return body

        with patch.object(verify.Client, "tool", faulty):
            for fault, unknown in (("none", 0), ("duplicate", 0), ("page", 6), ("links", 6), ("skipped", 6), ("source", 5)):
                code, said = self.verify()
                self.assertEqual(code, int(unknown > 0), said)
                self.assertIn("%s unverified" % unknown, said)
                self.assertNotIn("Tamarind", said)
        self.assertEqual(before, self.truth())

    def test_receiver_checks_code_at_the_approved_commit(self):
        self.shared.stop()
        repo = os.path.join(self.folder, "code")
        os.mkdir(repo)
        env = {"HOME": self.folder, "PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1"}

        def git(*args):
            return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.test", "-C", repo, *args],
                                  env=env, check=True, capture_output=True, text=True).stdout.strip()
        git("init", "-q", "-b", "main")
        for name in ("kept", "moved"):
            with open(os.path.join(repo, name), "w") as f:
                f.write("one\n")
        git("add", "-A")
        git("commit", "-qm", "first")
        commit = git("rev-parse", "HEAD")
        with open(os.path.join(repo, "moved"), "w") as f:
            f.write("two\n")
        git("commit", "-qam", "second")
        with open(os.path.join(self.shared.root, "exograph.toml"), "a") as f:
            f.write('\n[[repo]]\nurl = "file://%s"\nid = "example.test/acme/queue"\n' % repo)
        subprocess.run([BINARY, "sync", "--root", self.shared.root], env=env, check=True, capture_output=True)
        self.shared.start()
        value = self.value(3)
        note = value["notes"][0]
        for line, path in zip(note["lines"], ("queue/kept", "queue/moved", "other/kept")):
            line["text"] = "See code://example.test/acme/%s@%s" % (path, commit)
            line["key"] = manifest.key(value["to"], note["note"], line)
        self.assertEqual(self.apply(value)[0], 0)
        code, said = self.verify(data=manifest.spell(value))
        self.assertEqual(code, 1)
        self.assertIn("1.1 retained", said)
        self.assertIn("1.2 changed (code)", said)
        self.assertIn("1.3 unverified (code)", said)
        self.assertNotIn(commit, said)

    def proxy(self):
        """An address that stays when the server gets another port, and counts the writes sent through it."""
        proxy = ThreadingHTTPServer(("localhost", 0), Faulty)
        self.addCleanup(proxy.server_close)
        proxy.to, proxy.faults, proxy.writes, proxy.lock = self.shared.server.address, {}, 0, threading.Lock()
        threading.Thread(target=proxy.serve_forever, daemon=True).start()
        self.addCleanup(proxy.shutdown)
        return proxy, "http://localhost:%d/mcp" % proxy.server_port

    def replace(self, note, row):
        """Replaces a hosted line, as the importer would withdraw it. Returns the id of that line."""
        session = self.shared.session()
        ok, body = session.ask("read", vault=TEAM, note=note, verbosity="detailed")
        self.assertTrue(ok, body)
        ident = body["lines"][row]["loc"]["line_id"]
        ok, there = session.ask("read", vault=TEAM, note="reviews/change.md")
        ok, answer = session.ask("note_append", vault=TEAM, note="reviews/change.md", observations=[
            {"category": "supersedes", "text": "Tamarind [[%s#^%s]]" % (note, ident), "provenance": "stated", "unsourced": "a test"}],
            **({"expected_checksum": there["loc"]["checksum"]} if ok else {"title": "Correction"}))
        self.assertTrue(ok and "unresolved" not in answer, answer)
        return ident

    def kept(self, path, url, rows, passed, receiver="agent:builder-one", data=None):
        """Checks that a receipt is private and holds these results and its binding, and nothing else."""
        self.assertEqual(os.stat(path).st_mode & 0o7777, 0o600)
        with open(path, "rb") as f:
            found = f.read()
        self.assertEqual(found, manifest.spell({
            "version": 1, "manifest": manifest.digest(data or self.data), "service": manifest.digest(url.encode()), "receiver": [receiver],
            "importer": ["person:dana"], "rows": [row.split() for row in rows], "passed": passed}))
        self.assertEqual([name for name in os.listdir(self.folder) if name.startswith(".")], [])
        return found.decode()

    def test_receipt_after_a_repair_and_a_replacement(self):
        value = self.value(4)
        note = value["notes"][0]
        sources = ["sources/meetings/%s.md" % name for name in ("first", "second")]
        for line, source in zip(note["lines"][1:], sources):
            del line["unsourced"]
            line["sources"] = [{"title": source}]
            line["key"] = manifest.key(value["to"], note["note"], line)
            self.shared.put(source, "# Minutes\n\nQuince, as the team has it.\n")
        data = manifest.spell(value)
        proxy, url = self.proxy()
        self.assertEqual(self.apply(value, url=url)[0], 0)
        self.assertEqual(proxy.writes, 1)
        for source in sources:      # after the import, the host loses what two of the lines cite
            os.remove(os.path.join(self.shared.vault, source))
        kept = os.path.join(self.folder, "receipt.json")
        before = self.truth()
        first = self.verify(data=data, url=url, kept=kept)
        self.assertEqual(first, (1, "1.1 retained\n1.2 unverified (citation)\n1.3 unverified (citation)\n1.4 retained\n"
                                    "2 retained, 0 changed, 2 unverified\nReceipt saved. There was none to compare with.\n"))
        texts = [self.kept(kept, url, ["retained unverified unverified retained"], [[True, False, False, True]], data=data)]
        self.assertEqual(before, self.truth())

        # One reference is repaired while a line that passed is replaced.
        self.shared.put(sources[0], "# Minutes\n\nQuince, as the team has it.\n")
        ident = self.replace(note["note"], 0)
        before = self.truth()
        second = self.verify(data=data, url=url, kept=kept)
        self.assertEqual(second, (1, "1.1 changed (superseded), regressed\n1.2 retained, newly accessible\n"
                                     "1.3 unverified (citation), still missing\n1.4 retained\n"
                                     "2 retained, 1 changed, 1 unverified\n"
                                     "Since the receipt: 1 newly accessible, 1 still missing, 1 regressed\nReceipt replaced.\n"))
        texts.append(self.kept(kept, url, ["changed retained unverified retained"], [[True, True, False, True]], data=data))
        with open(os.path.join(demo.HERE, "README.md"), encoding="utf-8") as f:
            self.assertIn("\n```text\n%s```\n" % second[1], f.read())
        # The regression is said again while it lasts. What was repaired is no news the second time.
        third = self.verify(data=data, url=url, kept=kept)
        self.assertEqual(third, (1, "1.1 changed (superseded), regressed\n1.2 retained\n"
                                    "1.3 unverified (citation), still missing\n1.4 retained\n"
                                    "2 retained, 1 changed, 1 unverified\n"
                                    "Since the receipt: 0 newly accessible, 1 still missing, 1 regressed\nReceipt replaced.\n"))
        self.assertEqual(texts[1], self.kept(kept, url, ["changed retained unverified retained"], [[True, True, False, True]], data=data))
        # A check without the receipt gives the same results, and leaves the receipt alone.
        self.assertEqual(self.verify(data=data, url=url), (1, re.sub(r", [a-z ]+$|^(Since|Receipt).*\n", "", third[1], flags=re.M)))
        self.assertEqual(texts[1], self.kept(kept, url, ["changed retained unverified retained"], [[True, True, False, True]], data=data))
        self.assertEqual(before, self.truth())
        # A line whose source is still missing is replaced. That is a result, and no access was gained.
        other = self.replace(note["note"], 2)
        before = self.truth()
        fourth = self.verify(data=data, url=url, kept=kept)
        self.assertEqual(fourth, (1, "1.1 changed (superseded), regressed\n1.2 retained\n"
                                     "1.3 changed (superseded), was unverified\n1.4 retained\n"
                                     "2 retained, 2 changed, 0 unverified\n"
                                     "Since the receipt: 0 newly accessible, 0 still missing, 1 regressed\nReceipt replaced.\n"))
        texts.append(self.kept(kept, url, ["changed retained changed retained"], [[True, True, False, True]], data=data))
        # No check sent a write: the one that the proxy counted is the import's. Nothing on the host changed.
        self.assertEqual(proxy.writes, 1)
        self.assertEqual(before, self.truth())
        for secret in (*CANARIES, self.shared.reader, self.shared.token, ident, other, "Tamarind", "Quince", "Fact number", "sources/",
                       "decisions/", "reviews/", "many", *sources, *(line["key"] for line in note["lines"]), TEAM, "acme", "localhost"):
            self.assertNotIn(secret, first[1] + second[1] + third[1] + fourth[1] + "".join(texts))

    def test_receipt_when_part_of_what_passed_cannot_be_read(self):
        self.assertEqual(self.apply()[0], 0)
        kept = os.path.join(self.folder, "receipt.json")
        whole = "".join("%s retained\n" % row for row in ("1.1", "1.2", "2.1", "2.2", "2.3", "2.4"))
        self.assertEqual(self.verify(kept=kept), (0, whole + "6 retained, 0 changed, 0 unverified\n"
                                                     "Receipt saved. There was none to compare with.\n"))
        passed, before = [[True] * 2, [True] * 4], self.truth()
        real = verify.Client.tool

        def late(client, tool, args):
            if tool == "read" and "verbosity" in args and args["note"] == "decisions/queue.md":
                raise verify.Failure("transport", "timeout", "Tamarind")
            return real(client, tool, args)
        # The connection fails at the second note. What was read before it stands, and the rest is unknown.
        with patch.object(verify.Client, "tool", late):
            self.assertEqual(self.verify(kept=kept), (1, "1.1 retained\n1.2 retained\n" + "".join(
                "2.%d unverified, regressed\n" % n for n in range(1, 5)) + "2 retained, 0 changed, 4 unverified\n"
                "Since the receipt: 0 newly accessible, 0 still missing, 4 regressed\nReceipt replaced.\n"))
        self.kept(kept, self.shared.url, ["retained retained", "unverified unverified unverified unverified"], passed)
        self.assertEqual(self.verify(kept=kept), (0, "1.1 retained\n1.2 retained\n" + "".join(
            "2.%d retained, retained again\n" % n for n in range(1, 5)) + "6 retained, 0 changed, 0 unverified\n"
            "Since the receipt: 0 newly accessible, 0 still missing, 0 regressed\nReceipt replaced.\n"))
        # The host loses a source that five of the lines cite. The sixth still passes.
        os.remove(os.path.join(self.shared.vault, REVIEW))
        before.pop(REVIEW)
        lost = "".join("%s unverified (citation), regressed\n" % row for row in ("1.1", "1.2", "2.1", "2.2")) + (
            "2.3 retained\n2.4 unverified (citation), regressed\n1 retained, 0 changed, 5 unverified\n"
            "Since the receipt: 0 newly accessible, 0 still missing, 5 regressed\nReceipt replaced.\n")
        self.assertEqual(self.verify(kept=kept), (1, lost))
        self.assertEqual(self.verify(kept=kept), (1, lost))
        self.kept(kept, self.shared.url, ["unverified unverified", "unverified unverified retained unverified"], passed)
        self.assertEqual(before, self.truth())

    def member(self, teams):
        """Sets, on the host, the teams of a person who has a credential. Returns to a running server."""
        self.shared.stop()
        path = os.path.join(self.shared.root, "exograph.toml")
        with open(path, encoding="utf-8") as f:
            text = f.read().split("\n[people.lee]")[0]
        with open(path, "w", encoding="utf-8") as f:
            f.write(text + "\n[people.lee]\nteams = %s\n" % json.dumps(teams))
        self.shared.start()

    def test_receipt_when_the_receiver_gains_and_loses_access(self):
        self.member([])
        lee = self.shared.issue("person:lee")
        proxy, url = self.proxy()
        kept = os.path.join(self.folder, "receipt.json")
        said, texts = [], []

        def check(rows, passed, expect=1, since=None, token=lee):
            code, text = self.verify("person:lee", token, url=url, kept=kept)
            words = [row.split(",")[0].split()[0] for row in rows]
            counts = "%d retained, %d changed, %d unverified\n" % tuple(words.count(word) for word in receipt.RESULTS)
            compared = "Since the receipt: %d newly accessible, %d still missing, %d regressed\nReceipt replaced.\n" % since if since else "Receipt saved. There was none to compare with.\n"
            position = ("1.1", "1.2", "2.1", "2.2", "2.3", "2.4")
            self.assertEqual((code, text), (expect, "".join("%s %s\n" % row for row in zip(position, rows)) + counts + compared))
            said.append(text)
            texts.append(self.kept(kept, url, [" ".join(words[:2]), " ".join(words[2:])], [passed[:2], passed[2:]], "person:lee"))

        self.assertEqual(self.apply()[0], 0)
        check(["unverified"] * 6, [False] * 6)
        # The permission is repaired while one imported line is replaced.
        ident = self.replace("decisions/queue.md", 0)
        before = self.truth()
        self.member(["engineering"])
        proxy.to = self.shared.server.address
        now = ["retained, newly accessible"] * 6
        now[2] = "changed (superseded), was unverified"
        passed = [True, True, False, True, True, True]
        check(now, passed, since=(5, 0, 0))
        # Nobody else can use the receipt, and with another credential nothing is established as Lee.
        code, text = self.verify(url=url, kept=kept)
        self.assertEqual((code, text), (2, "verify: the receipt cannot be used: it is for another receiver. "
                                           "The host was not contacted and no file was changed.\n"))
        self.assertEqual(self.kept(kept, url, ["retained retained", "changed retained retained retained"],
                                   [passed[:2], passed[2:]], "person:lee"), texts[-1])
        lost = ["unverified, regressed"] * 6
        lost[2] = "unverified, was changed"
        check(lost, passed, since=(0, 0, 5), token=self.shared.reader)
        # A fresh denial is incomplete: what passed before the access was taken away does not pass now.
        self.member([])
        proxy.to = self.shared.server.address
        lost[2] = "unverified, still missing"
        check(lost, passed, since=(0, 1, 5))
        self.member(["engineering"])
        proxy.to = self.shared.server.address
        now = ["retained, retained again"] * 6
        now[2] = "changed (superseded), was unverified"
        check(now, passed, since=(0, 0, 0))
        self.assertEqual(proxy.writes, 0)
        self.assertEqual(before, self.truth())
        for secret in (*CANARIES, self.shared.reader, self.shared.token, lee, ident, "Tamarind", "Two workers", "sources/",
                       "decisions/", "reviews/", "de7cc313f939", TEAM, "acme"):
            self.assertNotIn(secret, "".join(said + texts))


class Receipts(unittest.TestCase):
    """The receipt without a host: what it calls a row, what refuses it, and that it decides nothing."""

    ALL = [(i, j) for i, count in ((1, 2), (2, 4)) for j in range(1, count + 1)]

    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="hosted-seed-test-")
        self.addCleanup(shutil.rmtree, self.folder)
        with open(os.path.join(FIXTURE, "manifest.json"), "rb") as f:
            self.data = f.read()
        self.kept = os.path.join(self.folder, "receipt.json")

    def verify(self, found=None, data=None, during=None, refuse=None, **options):
        """Runs verify.py with a receipt. `found` stands for what the host shows of each row. Without
        it the real check runs, and its first call fails the test, or is answered with `refuse`."""
        data = data or self.data
        path = os.path.join(self.folder, "approved.json")
        with open(path, "wb") as f:
            f.write(data)
        given = {"--digest": manifest.digest(data), "--url": "http://127.0.0.1:9/mcp", "--token": "env:" + VARIABLE,
                 "--receiver": "agent:builder-one", "--importer": "person:dana", "--receipt": self.kept, **options}

        def check(*_):
            yield from found.items()
            if during:
                during()
        with patch.object(verify.Client, "initialize", side_effect=refuse or AssertionError("the host was contacted")), \
                patch.object(verify, "check", verify.check if found is None else check):
            return call(verify.main, path, *(word for pair in given.items() for word in pair),
                        token="exg_%s_%s" % ("0" * 12, "0" * 64))

    def read(self):
        with open(self.kept, "rb") as f:
            return f.read()

    def test_what_a_row_is_called(self):
        names = {
            ("retained", True): (None, "regressed", "regressed"),
            ("changed", True): ("retained again", "regressed", "regressed"),
            ("unverified", True): ("retained again", "regressed", "regressed"),
            ("changed", False): ("was changed", None, "was changed"),
            ("unverified", False): ("newly accessible", "was unverified", "still missing"),
        }
        for (before, passed), wanted in names.items():
            self.assertEqual(tuple(receipt.differs(before, passed, now) for now in receipt.RESULTS), wanted, before)

    def test_one_spelling_of_an_address(self):
        for url, wanted in (("https://Memory.Example.org", "https://memory.example.org/mcp"),
                            ("https://memory.example.org:443/mcp", "https://memory.example.org/mcp"),
                            ("https://memory.example.org:8443/team/mcp", "https://memory.example.org:8443/team/mcp"),
                            ("http://localhost:8080", "http://localhost:8080/mcp"), ("http://[::1]:80/mcp", "http://[::1]/mcp")):
            self.assertEqual(receipt.address(apply.endpoint(url, None)), wanted)

    def test_no_result_comes_from_the_receipt(self):
        code, said = self.verify(dict.fromkeys(self.ALL, "retained"))
        self.assertEqual((code, said), (0, "".join("%d.%d retained\n" % row for row in self.ALL)
                                        + "6 retained, 0 changed, 0 unverified\nReceipt saved. There was none to compare with.\n"))
        self.assertEqual(os.stat(self.kept).st_mode & 0o7777, 0o600)
        passed = self.read()
        self.assertEqual(json.loads(passed)["rows"], [["retained"] * 2, ["retained"] * 4])
        # The service refuses the credential, loses the connection, or answers as somebody else.
        for refuse in (verify.Failure("permission", "token_refused", "Tamarind"), verify.Failure("transport", "timeout", "Tamarind"),
                       KeyError("Tamarind")):
            with open(self.kept, "wb") as f:
                f.write(passed)
            code, said = self.verify(refuse=refuse)
            self.assertEqual((code, said), (1, "".join("%d.%d unverified, regressed\n" % row for row in self.ALL)
                                            + "0 retained, 0 changed, 6 unverified\n"
                                            "Since the receipt: 0 newly accessible, 0 still missing, 6 regressed\nReceipt replaced.\n"))
            self.assertEqual(json.loads(self.read()), dict(json.loads(passed), rows=[["unverified"] * 2, ["unverified"] * 4]))
        # A row that the host shows changed is not excused by an earlier pass, and one it shows again is said to be back.
        code, said = self.verify({(1, 1): "retained", (2, 1): "changed (superseded)", (2, 2): "unverified (citation)"})
        self.assertEqual((code, said), (1, "1.1 retained, retained again\n1.2 unverified, regressed\n2.1 changed (superseded), regressed\n"
                                           "2.2 unverified (citation), regressed\n2.3 unverified, regressed\n2.4 unverified, regressed\n"
                                           "1 retained, 1 changed, 4 unverified\n"
                                           "Since the receipt: 0 newly accessible, 0 still missing, 5 regressed\nReceipt replaced.\n"))

    def test_a_receipt_for_another_check_is_refused_before_the_host_is_asked(self):
        self.assertEqual(self.verify(dict.fromkeys(self.ALL, "retained"))[0], 0)
        kept = self.read()
        other = json.loads(self.data)
        other["notes"][1]["lines"].pop()
        other = manifest.spell(other)
        for options, wanted in (({"data": other}, "it is for another manifest"),
                                ({"--url": "http://127.0.0.1:10/mcp"}, "it is for another service address"),
                                ({"--url": "http://localhost:9/mcp"}, "it is for another service address"),
                                ({"--receiver": "agent:builder-two"}, "it is for another receiver"),
                                ({"--receiver": "person:dana > agent:builder-one", "--importer": "person:lee"}, "it is for another receiver"),
                                ({"--importer": "agent:reviewer"}, "it expects another importer")):
            for found in (None, dict.fromkeys(self.ALL, "retained")):
                self.assertEqual(self.verify(found, **options), (2, "verify: the receipt cannot be used: %s. The host was not "
                                                                    "contacted and no file was changed.\n" % wanted))
            self.assertEqual(self.read(), kept)
        self.assertEqual(sorted(os.listdir(self.folder)), ["approved.json", "receipt.json"])
        # The same check may go on, also under another spelling of the same address.
        code, said = self.verify(dict.fromkeys(self.ALL, "retained"), **{"--url": "http://127.0.0.1:9"})
        self.assertEqual((code, said), (0, "".join("%d.%d retained\n" % row for row in self.ALL) + "6 retained, 0 changed, 0 unverified\n"
                                        "Since the receipt: 0 newly accessible, 0 still missing, 0 regressed\nReceipt replaced.\n"))
        self.assertEqual(self.read(), kept)

    def test_a_file_that_is_no_receipt_of_this_script_is_refused_and_kept(self):
        self.assertEqual(self.verify({(1, 1): "retained"})[0], 1)
        kept = self.read()
        value = json.loads(kept)

        def edited(**members):
            return manifest.spell(dict(value, **members))
        foreign, private = "it is not as verify.py wrote it for this manifest", "it must be a regular file that only its owner can read (chmod 600)"
        rows, passed = value["rows"], value["passed"]
        cases = [kept + b" ", kept.replace(b"\n", b"\r\n"), kept[:-9], b"[1]", b"", b"\xff", self.data,
                 edited(version=2), edited(version=True), edited(version=1.0), edited(note="x"), edited(manifest="sha256:x"),
                 edited(service=None), edited(service="http://127.0.0.1:9/mcp"), edited(url="http://127.0.0.1:9/mcp"), edited(receiver=[]), edited(importer="person:dana"), edited(receiver=[1]),
                 edited(rows=[rows[0], rows[1][:3]]), edited(rows=rows + [[]]), edited(rows=[rows[0] + rows[1]]),
                 edited(rows=[["passed", "unverified"], rows[1]]), edited(rows=[["retained", ["unverified"]], rows[1]]), edited(rows="retained"),
                 edited(passed=[passed[0], passed[1][:3]]), edited(passed=[[1, 0], passed[1]]), edited(passed=None),
                 edited(passed=[[False, False], passed[1]]),      # a row cannot be retained and never have passed
                 # Whole in itself, and of another shape than the manifest.
                 edited(rows=[rows[0], rows[1][:3]], passed=[passed[0], passed[1][:3]]), edited(rows=rows + [[]], passed=passed + [[]]),
                 edited(rows=[rows[0] + rows[1]], passed=[passed[0] + passed[1]]), edited(rows=[], passed=[])]
        for found in cases:
            with open(self.kept, "wb") as f:
                f.write(found)
            self.assertEqual(self.verify(), (2, "verify: the receipt cannot be used: %s. The host was not contacted and "
                                                "no file was changed.\n" % foreign), found[:60])
            self.assertEqual(self.read(), found)
        with open(self.kept, "wb") as f:
            f.write(kept)

        def refused(wanted, **options):
            self.assertEqual(self.verify(**options), (2, "verify: the receipt cannot be used: %s. The host was not contacted "
                                                         "and no file was changed.\n" % wanted))
        for mode in (0o640, 0o604, 0o660):
            os.chmod(self.kept, mode)
            refused(private)
            self.assertEqual((os.stat(self.kept).st_mode & 0o7777, self.read()), (mode, kept))
        os.chmod(self.kept, 0o600)
        real = os.path.join(self.folder, "real.json")
        os.rename(self.kept, real)
        os.symlink(real, self.kept)             # a link is not followed, to this or to any other file
        refused("it cannot be read")
        os.unlink(self.kept)
        os.symlink("nowhere.json", self.kept)
        refused("it cannot be read")
        self.assertTrue(os.path.islink(self.kept) and not os.path.exists(os.path.join(self.folder, "nowhere.json")))
        os.unlink(self.kept)
        os.mkdir(self.kept)
        refused(private)
        os.rmdir(self.kept)
        os.mkfifo(self.kept, 0o600)
        refused(private)
        os.unlink(self.kept)
        refused("it cannot be read", **{"--receipt": ""})
        refused("its folder cannot be written", **{"--receipt": os.path.join(self.folder, "absent", "receipt.json")})
        self.assertEqual(sorted(os.listdir(self.folder)), ["approved.json", "real.json"])
        with open(real, "rb") as f:
            self.assertEqual(f.read(), kept)

    def test_nothing_of_the_address_or_the_credential_is_kept(self):
        token = "exg_%s_%s" % ("0" * 12, "0" * 64)
        url = "https://memory.example.org:8443/%s/mcp" % token
        for found, refuse in ((dict.fromkeys(self.ALL, "retained"), None), (None, verify.Failure("wrong_answer", "path_not_served", token))):
            code, said = self.verify(found, refuse=refuse, **{"--url": url})
            self.assertEqual(code, 0 if found else 1, said)
            kept = self.read()
            self.assertEqual(json.loads(kept)["service"], manifest.digest(url.encode()))
            for secret in (token, "exg_", "memory", "example.org", "8443", "https", "mcp"):
                self.assertNotIn(secret, said + kept.decode())
            os.unlink(self.kept)

    def test_a_file_too_long_for_a_receipt_is_not_read_to_its_end(self):
        self.assertEqual(self.verify({})[0], 1)
        kept = self.read()
        bound = {name: json.loads(kept)[name] for name in receipt.BOUND}
        most = receipt.SPARE + len(manifest.spell(bound)) + 64 * (6 + 2)
        taken, real = [], os.read

        def read(handle, size):
            taken.append(real(handle, size))
            return taken[-1]
        foreign = (2, "verify: the receipt cannot be used: it is not as verify.py wrote it for this manifest. "
                      "The host was not contacted and no file was changed.\n")
        # A whole receipt with more after it, and a file of nothing: neither is taken, nor read past the longest receipt.
        for found, size in ((kept + b" " * (most + 1 - len(kept)), most + 1), (kept + b"\n" * (1 << 20), len(kept) + (1 << 20)), (b"", 1 << 28)):
            with open(self.kept, "wb") as f:
                f.write(found)
                f.truncate(size)
            del taken[:]
            with patch.object(receipt.os, "read", read):
                self.assertEqual(self.verify(), foreign)
            self.assertEqual((sum(map(len, taken)), os.stat(self.kept).st_size), (most + 1, size))
        # A receipt whose chains are long is still read whole the next time.
        os.unlink(self.kept)
        long = {"--receiver": " > ".join(["person:%s" % ("a" * 900)] + ["agent:%s%d" % ("b" * 900, n) for n in range(99)])}
        self.assertEqual(self.verify({}, **long)[0], 1)
        self.assertGreater(len(self.read()), receipt.SPARE)
        code, said = self.verify(dict.fromkeys(self.ALL, "retained"), **long)
        self.assertEqual((code, said[-18:]), (0, "Receipt replaced.\n"), said[-300:])
        long = self.read()
        self.assertEqual(self.verify(dict.fromkeys(self.ALL, "retained"))[0], 2)     # for the short chain it is cut, and refused
        self.assertEqual(self.read(), long)

    def test_a_failed_save_says_fixed_words_and_names_no_path(self):
        retained = dict.fromkeys(self.ALL, "retained")
        self.kept = os.path.join(self.folder, "inner", "receipt.json")
        inner, away = os.path.dirname(self.kept), os.path.join(self.folder, "away")
        os.mkdir(inner)
        self.assertEqual(self.verify({})[0], 1)
        first = self.read()
        rows = "".join("%d.%d retained, newly accessible\n" % row for row in self.ALL) + (
            "6 retained, 0 changed, 0 unverified\nSince the receipt: 6 newly accessible, 0 still missing, 0 regressed\n")
        said = "verify: the receipt was not saved: %s. The results above are of this run.\n"
        made, real = [], tempfile.mkstemp

        def moved(*args, **options):        # the folder gets another name while the new receipt is being written
            made.append(real(*args, **options))
            os.rename(inner, away)
            return made[-1]
        with patch.object(receipt.tempfile, "mkstemp", moved):
            self.assertEqual(self.verify(retained), (1, rows + said % "it changed while this check ran"))
        os.rename(away, inner)
        self.assertEqual(self.read(), first)
        os.unlink(made[0][1].replace(away, inner))
        # The folder is gone before anything was written, or takes no more files.
        self.assertEqual(self.verify(retained, during=lambda: os.rename(inner, away)), (1, rows + said % "its folder cannot be written"))
        os.rename(away, inner)
        with patch.object(receipt.tempfile, "mkstemp", side_effect=OSError(28, "No space left on device", self.kept)):
            self.assertEqual(self.verify(retained), (1, rows + said % "its folder cannot be written"))
        self.assertEqual((os.listdir(inner), self.read()), (["receipt.json"], first))
        # A first receipt that cannot be written is said in the same words.
        os.unlink(self.kept)
        self.assertEqual(self.verify(retained, during=lambda: os.rename(inner, away)), (
            1, "".join("%d.%d retained\n" % row for row in self.ALL) + "6 retained, 0 changed, 0 unverified\n" + said % "its folder cannot be written"))
        self.assertEqual(os.listdir(away), [])

    @unittest.skipIf(os.geteuid() == 0, "root writes to any folder")
    def test_a_folder_that_takes_no_file_is_known_before_the_host_is_asked(self):
        inner = os.path.join(self.folder, "closed")
        os.mkdir(inner)
        self.kept = os.path.join(inner, "receipt.json")
        self.assertEqual(self.verify({(1, 1): "retained"})[0], 1)
        kept = self.read()
        os.chmod(inner, 0o500)
        self.addCleanup(os.chmod, inner, 0o700)
        for name in ("receipt.json", "new.json"):
            self.assertEqual(self.verify(**{"--receipt": os.path.join(inner, name)}), (
                2, "verify: the receipt cannot be used: its folder cannot be written. The host was not contacted and no file was changed.\n"))
        self.assertEqual((os.listdir(inner), self.read()), (["receipt.json"], kept))

    def test_a_receipt_that_changed_during_the_check_is_kept(self):
        def another(found=b"mine"):
            def write():
                if os.path.lexists(self.kept):
                    os.unlink(self.kept)
                with open(self.kept, "wb") as f:
                    f.write(found)
                os.chmod(self.kept, 0o600)
            return write
        lost = ("verify: the receipt was not saved: it changed while this check ran. The results above are of this run.\n")
        retained = dict.fromkeys(self.ALL, "retained")
        rows = "".join("%d.%d retained\n" % row for row in self.ALL) + "6 retained, 0 changed, 0 unverified\n"
        # A file that took the name of a new receipt is not written over.
        self.assertEqual(self.verify(retained, during=another()), (1, rows + lost))
        self.assertEqual(self.read(), b"mine")
        os.unlink(self.kept)
        self.assertEqual(self.verify({})[0], 1)
        first = self.read()
        # Neither is the receipt of a check that finished meanwhile, or one that was taken away or made readable to others.
        self.assertEqual(self.verify(retained)[0], 0)
        second = self.read()
        self.assertNotEqual(first, second)
        with open(self.kept, "wb") as f:
            f.write(first)
        compared = "".join("%d.%d retained, newly accessible\n" % row for row in self.ALL) + (
            "6 retained, 0 changed, 0 unverified\nSince the receipt: 6 newly accessible, 0 still missing, 0 regressed\n")
        self.assertEqual(self.verify(retained, during=another(second)), (1, compared + lost))
        self.assertEqual(self.read(), second)
        with open(self.kept, "wb") as f:
            f.write(first)
        self.assertEqual(self.verify(retained, during=lambda: os.unlink(self.kept)), (1, compared + lost))
        self.assertEqual(os.listdir(self.folder), ["approved.json"])
        another(first)()
        self.assertEqual(self.verify(retained, during=lambda: os.chmod(self.kept, 0o644)), (1, compared + lost))
        self.assertEqual((os.stat(self.kept).st_mode & 0o7777, self.read()), (0o644, first))
        self.assertEqual(sorted(os.listdir(self.folder)), ["approved.json", "receipt.json"])


class Bound(Private):
    def setUp(self):
        super().setUp()
        self.shared = demo.Shared(BINARY, self.folder)
        self.addCleanup(self.shared.stop)
        self.selection = os.path.join(FIXTURE, "settled.toml")
        self.read = ("--root", self.home, "--as", "person:alex", "--binary", BINARY)

    def approve(self):
        self.record = os.path.join(self.folder, "private-%d.json" % self.count)
        code, said, data = self.plan(self.selection, "--bind", self.record)
        self.assertEqual(code, 0, said)
        self.out = os.path.join(self.folder, "manifest-%d.json" % self.count)
        self.assertEqual(os.stat(self.record).st_mode & 0o777, 0o600)
        with open(self.record, "rb") as f:
            self.digest = manifest.digest(f.read())
        self.assertIn(self.digest, said)
        return data

    def send(self, approval=None, url=None):
        return call(apply.main, self.out, "--bind", self.record, "--selection", self.selection, *self.read,
                    "--url", url or self.shared.url, "--token", "env:" + VARIABLE, "--approve", approval or self.digest,
                    token=self.shared.token)

    def correction(self, category="supersedes", words="A private correction"):
        self.put("personal/review.md", "# Review\n\n- [%s] %s [[Queue notes#^86e6638ededa]] %s %s\n"
                 % (category, words, STAMP, SAID))

    def stopped(self, reason, expected=1):
        with patch.object(apply, "Client", side_effect=AssertionError("contacted the destination")):
            code, said = self.send()
        self.assertEqual(code, expected, said)
        self.assertIn(reason, said)
        self.assertIn("approv", said)
        self.assertNotIn("A private correction", said)
        self.assertNotIn("personal/review", said)

    def test_cross_note_correction_before_any_hosted_write(self):
        with open(os.path.join(FIXTURE, "manifest.json"), "rb") as f:
            self.assertEqual(self.approve(), f.read())
        self.correction()
        self.stopped("86e6638ededa")
        self.assertIsNone(self.shared.text("decisions/storage.md"))
        self.assertIsNone(self.shared.text("decisions/queue.md"))

    def test_large_headers_are_read_in_parts_and_still_screened(self):
        header = "---\n" + ("# " + "x" * 2000 + "\n") * 300 + "type: %s\n---\n"
        path = "projects/own.md"
        self.selection = os.path.join(self.folder, "large.toml")
        with open(self.selection, "w", encoding="utf-8") as f:
            f.write(HEAD % ("[]", "", path))
        for kind in ("note", "chat"):
            self.put(path, header % kind + "# Own\n\n- [fact] Fine %s %s\n" % (STAMP, SAID))
            if kind == "note":
                self.approve()
            else:
                self.stopped("a chat")

    def test_both_plans_only_screen_names_the_caller_can_read(self):
        self.put("personal/hidden.md", "# Project Cedar\n")
        self.put("notes.md", "# Notes\n\n- [fact] Project Cedar starts Monday %s %s\n" % (STAMP, SAID), "agent/helper")
        selection = (HEAD % ("[]", "", "notes.md")).replace("person/alex", "agent/helper")
        for options in ((), ("--bind", os.path.join(self.folder, "private.json"))):
            code, said, _ = self.plan(selection, *options, who=("--as", "agent:helper"))
            self.assertEqual(code, 0, said)

    def test_failed_binding_does_not_leave_an_unbound_manifest(self):
        for record in ("manifest-1.json", "existing.json"):
            path = os.path.join(self.folder, record)
            if record == "existing.json":
                with open(path, "wb") as f:
                    f.write(b"mine")
            code, _, data = self.plan(self.selection, "--bind", path)
            self.assertEqual((code, data), (2, None))
        with open(path, "rb") as f:
            self.assertEqual(f.read(), b"mine")

    def test_same_export_needs_fresh_approval_when_a_review_changes(self):
        self.correction("contradiction")
        with open(self.selection, encoding="utf-8") as f:
            choice = f.read().replace('id = "86e6638ededa"', 'id = "86e6638ededa"\naccept = ["disputed"]')
        self.selection = os.path.join(self.folder, "disputed.toml")
        with open(self.selection, "w", encoding="utf-8") as f:
            f.write(choice)
        data = self.approve()
        old = self.digest
        self.correction("contradiction", "A private correction with a new reason")
        self.stopped("linked reviews changed")
        self.assertEqual(self.approve(), data)
        self.assertNotEqual(self.digest, old)
        for wrong in (old, manifest.digest(data)):
            code, said = self.send(wrong)
            self.assertEqual(code, 2, said)
            self.assertNotIn("Earlier writes", said)
        code, said = self.send()
        self.assertEqual(code, 0, said)
        self.assertNotIn("A private correction", self.shared.text("decisions/queue.md"))

    def test_review_of_a_review_and_whole_note_changes(self):
        self.approve()
        self.put("personal/second.md", "# Second\n\n- [supersedes] A second replacement [[Queue notes#^40d02c5c4c82]] %s %s\n"
                 % (STAMP, SAID))
        self.stopped("646977ca402b")
        self.put("personal/second.md", "# Second\n")
        self.put("projects/storage.md", "# Storage notes\n\n- [fact] A new fact %s %s\n" % (STAMP, SAID))
        self.stopped("projects/storage.md")

    def test_missing_access_and_skipped_files_are_not_negative_answers(self):
        self.approve()
        with patch.object(self, "read", ("--root", self.home, "--as", "agent:helper", "--binary", BINARY)):
            self.stopped("missing or inaccessible")
        with patch.object(self, "read", ("--root", self.home, "--as", "agent:helper", "--for", "person:alex", "--binary", BINARY)):
            self.stopped("caller")
        with patch.object(plan.Memory, "call", autospec=True, side_effect=self.failed_links(plan.Memory.call)):
            self.stopped("incomplete")
        link = os.path.join(self.home, "vaults/person/alex/skip.md")
        os.symlink("personal/health.md", link)
        self.stopped("skipped")
        os.unlink(link)
        self.put("projects/queue.md", "# Queue notes\n")
        self.stopped("has no line")
        os.unlink(os.path.join(self.home, "vaults/person/alex/projects/queue.md"))
        self.stopped("missing or inaccessible")

    def test_skipped_files_in_another_readable_vault_stop_apply(self):
        self.put("notes.md", "# Helper notes\n", "agent/helper")
        self.approve()
        os.symlink("notes.md", os.path.join(self.home, "vaults/agent/helper/skip.md"))
        self.stopped("skipped")

    def test_the_record_cannot_be_substituted_or_left_out(self):
        self.approve()
        with open(self.record, "ab") as f:
            f.write(b" ")
        self.stopped("not the one approved", expected=2)
        with patch.object(apply, "Client", side_effect=AssertionError("contacted the destination")):
            code, said = call(apply.main, self.out, "--url", self.shared.url, "--token", "env:" + VARIABLE,
                              "--approve", self.digest, token=self.shared.token)
        self.assertEqual(code, 2, said)
        self.assertIn("not the one that was approved", said)

    @staticmethod
    def failed_links(real):
        def interrupted(memory, tool, args):
            if tool == "links":
                if "cursor" in args:
                    return False, {"error": {"code": "not_found"}}
                return True, {"edges": [], "more": True, "cursor": "next"}
            return real(memory, tool, args)
        return interrupted

    def test_unchanged_approval_resumes_a_partial_batch_exactly_once(self):
        self.chosen(*("[fact] Fact %d %s %s" % (n, STAMP, SAID) for n in range(51)))
        self.selection = os.path.join(self.folder, "many.toml")
        with open(self.selection, "w", encoding="utf-8") as f:
            f.write(HEAD % ("[]", "", "projects/own.md"))
        data = self.approve()
        proxy = ThreadingHTTPServer(("localhost", 0), Faulty)
        self.addCleanup(proxy.server_close)
        proxy.to, proxy.faults, proxy.writes, proxy.lock = self.shared.server.address, {2: "before"}, 0, threading.Lock()
        threading.Thread(target=proxy.serve_forever, daemon=True).start()
        self.addCleanup(proxy.shutdown)
        code, said = self.send(url="http://localhost:%d/mcp" % proxy.server_port)
        self.assertEqual(code, 1, said)
        self.assertIn("Stopped part way", said)
        before = self.shared.text("decisions/chosen.md")
        self.assertEqual(before.count("(imported "), 50)
        # The approval is checked even for the part that already landed.
        self.put("personal/review.md", "# Review\n\n- [supersedes] Stop [[Own#^%s]] %s %s\n"
                 % (lid("[fact] Fact 0 %s %s" % (STAMP, SAID)), STAMP, SAID))
        self.stopped("Earlier writes remain")
        self.assertEqual(self.shared.text("decisions/chosen.md"), before)
        self.put("personal/review.md", "# Unrelated\n")
        code, said = self.send()
        self.assertEqual(code, 0, said)
        self.assertIn("1 to write, 50 there already", said)
        after = self.shared.text("decisions/chosen.md")
        for line in manifest.load(data)["notes"][0]["lines"]:
            self.assertEqual(after.count(manifest.mark(line)), 1)


class Readme(unittest.TestCase):
    def test_it_names_every_finding_and_option(self):
        with open(os.path.join(demo.HERE, "README.md"), encoding="utf-8") as f:
            text = f.read()
        for name in plan.NEVER + plan.ACCEPTABLE:
            self.assertRegex(text, r"\| `%s` \|" % name)
        for script in (plan, apply, verify):
            with open(script.__file__, encoding="utf-8") as f:
                code = f.read()
            for option in re.findall(r'add_argument\("(--[a-z-]+)"', code):
                self.assertIn(option, text)
        for name in (receipt.NEW, receipt.MISSING, receipt.REGRESSED, receipt.AGAIN, receipt.WAS_CHANGED, receipt.WAS_UNVERIFIED):
            self.assertRegex(text, r"\n\| `%s` \|" % name)

    def test_the_demo(self):
        done = subprocess.run([sys.executable, os.path.join(demo.HERE, "demo.py"), "--binary", BINARY], capture_output=True, text=True, timeout=300)
        self.assertEqual(done.returncode, 0, done.stdout[-2000:] + done.stderr)
        self.assertIn("6 retained, 0 changed, 0 unverified", done.stdout)
        self.assertTrue(done.stdout.endswith("\nPASS\n"))


if __name__ == "__main__":
    if "--binary" in sys.argv:
        at = sys.argv.index("--binary")
        BINARY = os.path.abspath(sys.argv[at + 1])
        del sys.argv[at:at + 2]
    for name in [name for name in os.environ if name.startswith("GIT_")]:
        del os.environ[name]
    unittest.main()
