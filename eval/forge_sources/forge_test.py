#!/usr/bin/env python3
"""Checks the evaluation itself: the fixture, the renderer, the linker, the key and the score.

    python3 eval/forge_sources/forge_test.py

Python standard library and git. No Exograph binary is needed: where a server would
answer, a stand-in that keeps one note in memory does.
"""

import copy
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import engineer  # noqa: E402
import expected  # noqa: E402
import link  # noqa: E402
import render  # noqa: E402
import run  # noqa: E402

CASE, EXPORTS = run.load()
FIRST, SECOND = EXPORTS["first.json"], EXPORTS["second.json"]
with open(os.path.join(HERE, "fixture", CASE["identity"]["export"]), encoding="utf-8") as f:
    DISPATCH = json.load(f)
DAY = "2026-12-23"
COMMENT = "example.test/juniper/webhooks/pull-14/review-comment-3001/"

GOLDEN = '''---
title: "juniper/webhooks pull 14 review comment 3001 (20260303T101200Z-0cf3c6a7a8e9)"
type: source
forge: example.test
repository: juniper/webhooks
kind: review_comment
revision: 20260303T101200Z-0cf3c6a7a8e9
id: 3001
url: "https://example.test/juniper/webhooks/pull/14#discussion_r3001"
by: mara
written: "2026-03-03T09:40:00Z"
edited: "2026-03-03T10:12:00Z"
review: 4001
commit: 7bd53d7aae1109d94c6a4bb98540aa87cecd0624
path: retry.py
line: 7
---
# Review comment 3001 on pull 14 of juniper/webhooks

mara wrote this on 2026-03-03T09:40:00Z and last edited it on 2026-03-03T10:12:00Z.

It is on line 7 of "retry.py" at commit 7bd53d7aae1109d94c6a4bb98540aa87cecd0624, the last line of:

```diff
@@ -4,7 +4,7 @@ ATTEMPTS = 5
<space>
<space>
 def retry_delay(attempt):
-    return 1
+    return 30 * 2 ** (attempt - 1)
```

Doubling will not do. The fifth attempt would come seven and a half minutes after the first, and a job waits only five. Keep the wait at 30 seconds: that is two calls a minute, which the gateway allows, and the fifth attempt comes after two minutes.
'''.replace("<space>", " ")      # a diff's empty context lines, which editors would strip


class Fixture(unittest.TestCase):
    """The exports and the case say of the commits what fixture/history.fi makes."""

    @classmethod
    def setUpClass(cls):
        cls.work = tempfile.mkdtemp(prefix="exograph-forge-test-")
        cls.repo = os.path.join(cls.work, "history.git")
        cls.ids = run.history(cls.repo)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.work, ignore_errors=True)

    def test_the_case_names_the_commits_of_the_history(self):
        self.assertEqual(self.ids, CASE["commits"])

    def test_the_exports_describe_those_commits(self):
        seen = set()
        for export in EXPORTS.values():
            for c in export["commits"]:
                seen.add(c["sha"])
                said = run.git(self.repo, "log", "-1", "--format=%an <%ae>%n%aI%n%cn <%ce>%n%cI%n%P%n%B", c["sha"])
                author, authored, committer, committed, parents, message = said.split("\n", 5)
                self.assertEqual(
                    (c["author"], c["authored_at"], c["committer"], c["committed_at"], c["parents"], c["message"]),
                    (author, authored.replace("+00:00", "Z"), committer, committed.replace("+00:00", "Z"),
                     parents.split(), message.rstrip("\n") + "\n"))
                self.assertEqual(c["files"], run.git(self.repo, "show", "--format=", "--name-only", c["sha"]).split())
        self.assertEqual(seen, {self.ids[name] for name in ("first", "head", "merged")})

    def test_the_pull_request_points_where_the_history_does(self):
        for export, head in ((FIRST, "first"), (SECOND, "head")):
            pull, = export["pulls"]
            self.assertEqual((pull["base"]["sha"], pull["head"]["sha"]), (self.ids["start"], self.ids[head]))
        pull, = SECOND["pulls"]
        self.assertEqual(pull["merge_commit_sha"], self.ids["merged"])
        self.assertEqual({e["event"]: [e.get(k) for k in ("commit_id", "before", "after")] for e in pull["events"]},
                         {"head_ref_force_pushed": [None, self.ids["first"], self.ids["head"]],
                          "merged": [self.ids["merged"], None, None]})

    def test_the_review_comment_is_on_the_diff_it_shows(self):
        for export in EXPORTS.values():
            comment, = export["pulls"][0]["review_comments"]
            self.assertEqual(comment["original_commit_id"], self.ids["first"])
            diff = run.git(self.repo, "diff", "--unified=3", "--no-color", "--no-ext-diff",
                           self.ids["start"], self.ids["first"], "--", comment["path"])
            hunk = diff[diff.index("@@"):]
            self.assertTrue(hunk.startswith(comment["diff_hunk"] + "\n"))
            # The hunk ends on the line the comment is on: count its lines in the new file.
            start = int(re.match(r"@@ -\d+,\d+ \+(\d+)", hunk).group(1))
            new_lines = [l for l in comment["diff_hunk"].split("\n")[1:] if not l.startswith("-")]
            self.assertEqual(comment["original_line"], start + len(new_lines) - 1)
            file = run.git(self.repo, "show", "%s:%s" % (self.ids["first"], comment["path"])).split("\n")
            self.assertEqual(file[comment["original_line"] - 1], new_lines[-1][1:])

    def test_git_answers_the_same_whatever_the_person_configured(self):
        config = os.path.join(self.work, "gitconfig")
        with open(config, "w") as f:
            f.write("[diff]\n\tcontext = 0\n\tnoprefix = true\n[color]\n\tui = always\n[log]\n\tshowSignature = true\n")
        before = {k: os.environ.get(k) for k in (
            "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0",
            "GIT_CONFIG_KEY_1", "GIT_CONFIG_VALUE_1", "XDG_CONFIG_HOME", "GIT_EXTERNAL_DIFF", "GIT_DIR",
            "GIT_CONFIG_PARAMETERS")}
        os.environ.update(GIT_CONFIG_GLOBAL=config, GIT_CONFIG_SYSTEM=config)
        try:
            diff = run.git(self.repo, "diff", self.ids["start"], self.ids["first"])
            self.assertIn("\n@@ -4,7 +4,7 @@ ATTEMPTS = 5\n", diff)
            self.assertIn("\n--- a/retry.py\n", diff)
            self.assertEqual(run.in_git(self.repo, "return 30")["diffs"],
                             sorted(self.ids[n] for n in ("first", "head", "merged")))
            # Configuration given in the environment, and the person's attributes file.
            attributes = os.path.join(self.work, "config", "git", "attributes")
            os.makedirs(os.path.dirname(attributes))
            with open(attributes, "w") as f:
                f.write("*.py -diff\n")
            os.environ.update(GIT_CONFIG_PARAMETERS="'diff.context=0' 'diff.noprefix=true'",
                              GIT_CONFIG_COUNT="2", GIT_CONFIG_KEY_0="diff.noprefix", GIT_CONFIG_VALUE_0="true",
                              GIT_CONFIG_KEY_1="core.attributesFile", GIT_CONFIG_VALUE_1=attributes,
                              XDG_CONFIG_HOME=os.path.join(self.work, "config"), GIT_EXTERNAL_DIFF="false",
                              GIT_DIR=os.path.join(self.work, "no-such.git"))
            self.assertEqual(run.git(self.repo, "diff", self.ids["start"], self.ids["first"]), diff)
            self.assertEqual(run.in_git(self.repo, "return 30")["diffs"],
                             sorted(self.ids[n] for n in ("first", "head", "merged")))
            self.assertTrue(run.has(self.repo, self.ids["first"]))
        finally:
            for k, v in before.items():
                os.environ.pop(k, None) if v is None else os.environ.update({k: v})

    def test_a_commit_is_absent_only_when_git_says_so(self):
        self.assertTrue(run.has(self.repo, self.ids["first"]))
        self.assertFalse(run.has(self.repo, "0" * 40))
        tree = run.git(self.repo, "rev-parse", self.ids["first"] + "^{tree}").strip()
        self.assertFalse(run.has(self.repo, tree))                 # there, and no commit
        for broken in (os.path.join(self.work, "no-such.git"), self.work):
            with self.assertRaisesRegex(RuntimeError, "could not say"):
                run.has(broken, self.ids["first"])
        with self.assertRaisesRegex(RuntimeError, "status"):
            run.git(os.path.join(self.work, "no-such.git"), "log")
        self.assertGreaterEqual(run.git_version(), run.GIT_NEEDED)

    def test_a_mirror_has_only_what_the_main_branch_reached_at_each_reading(self):
        mirror = os.path.join(self.work, "mirror.git")
        os.makedirs(mirror)
        run.git(mirror, "init", "-q", "--bare", "-b", "main", "--object-format=sha1")
        for stage in CASE["stages"]:
            run.fetch(mirror, self.repo, stage["main"])
            self.assertEqual(run.git(mirror, "rev-parse", "refs/heads/main").strip(), self.ids[stage["main"]])
            self.assertEqual(sorted(n for n, c in self.ids.items() if run.has(mirror, c)), sorted(stage["in_the_mirror"]))
        # What the case expects of Git alone is what git finds, in messages and in diffs.
        for fact in CASE["facts"]:
            self.assertEqual(run.in_git(mirror, fact["phrase"]),
                             {where: sorted(self.ids[n] for n in fact["git"][where]) for where in ("messages", "diffs")},
                             fact["id"])

    def test_the_code_at_a_pin_is_the_code_of_that_commit(self):
        pins = [a for stage in CASE["stages"] for l in stage["lines"] for a in l.get("anchors", [])]
        self.assertEqual(sorted({a["drift"] for a in pins}), ["none", "unresolved"])
        for a in pins:
            path, commit = re.match(r"code://example\.test/juniper/webhooks/([^#]+)#\S+@([0-9a-f]{40})$", a["anchor"]).groups()
            if a["pinned"] is not None:
                rows = run.git(self.repo, "show", "%s:%s" % (commit, path)).split("\n")
                first, last = a["lines"]
                self.assertEqual("\n".join(rows[first - 1:last]) + "\n", a["pinned"])
                self.assertTrue(rows[first - 1].startswith("def retry_delay("))
                self.assertEqual((rows[first - 2], rows[last]), ("", ""))       # the whole function, no more
            else:
                self.assertIsNone(a["lines"])


class Render(unittest.TestCase):
    def test_one_wording_is_this_file(self):
        files, current = render.render(SECOND)
        path = current["pull-14/review-comment-3001"]
        self.assertEqual(path, COMMENT + "20260303T101200Z-0cf3c6a7a8e9.md")
        self.assertEqual(files[path].decode(), GOLDEN)
        # The name's hash is of the file itself, as it is with no revision in it.
        bare = GOLDEN.replace("revision: 20260303T101200Z-0cf3c6a7a8e9", 'revision: ""').replace(
            "(20260303T101200Z-0cf3c6a7a8e9)", "()")
        self.assertNotIn("0cf3c6a7a8e9", bare)
        self.assertEqual(hashlib.sha256(bare.encode()).hexdigest()[:12], "0cf3c6a7a8e9")

    def test_a_reading_that_leaves_a_file_as_it_was_gives_no_second_file(self):
        """Not every change of an export is a change of a file: nothing where an empty text
        was, a last newline more. Two names for the same content could not be told apart."""
        was = copy.deepcopy(FIRST)
        was["issues"][0]["comments"][0]["body"] = "Twice."
        was["pulls"][0]["reviews"][0]["body"] = ""
        now = copy.deepcopy(was)
        now["issues"][0]["comments"][0]["body"] = "Twice.\n"
        now["pulls"][0]["reviews"][0]["body"] = None
        self.assertEqual(render.render(was), render.render(now))
        for export in (was, now):
            for ref, path in render.render(export)[1].items():
                self.assertEqual(expected.revision_of(expected.item_of(export, ref)) + ".md", path.rsplit("/", 1)[1])
        case = dict(copy.deepcopy(CASE), stages=[{"export": "was"}, {"export": "now"}])
        both = expected.wordings(case, {"was": was, "now": now}, 1)
        self.assertEqual(len(both), len(render.render(was)[0]))
        self.assertEqual({at for _, at, _, _ in both}, {0})

    def test_every_file_is_named_by_time_and_hash_under_plain_directories(self):
        for export in EXPORTS.values():
            files, current = render.render(export)
            self.assertEqual(sorted(current.values()), sorted(files))
            for item, path in current.items():
                self.assertRegex(path, r"^example\.test/juniper/webhooks/%s/\d{8}T\d{6}Z-[0-9a-f]{12}\.md$" % re.escape(item))
                self.assertTrue(files[path].endswith(b"\n"))
                front = files[path].decode().split("\n---\n")[0].split("\n")
                self.assertIn("revision: " + path.rsplit("/", 1)[1][:-3], front)
                self.assertIn("type: source", front)

    def test_the_same_export_gives_the_same_bytes(self):
        self.assertEqual(render.render(FIRST), render.render(copy.deepcopy(FIRST)))

    def test_what_did_not_change_is_the_same_file_in_the_next_reading(self):
        (first, was), (second, now) = render.render(FIRST), render.render(SECOND)
        same = ["issue-12/description", "issue-12/comment-2001", "pull-14/review-4001"]
        for item in same:
            self.assertEqual((was[item], first[was[item]]), (now[item], second[now[item]]), item)
        for item in ("pull-14/description", "pull-14/review-comment-3001"):
            self.assertNotEqual(was[item], now[item])
            self.assertEqual(os.path.dirname(was[item]), os.path.dirname(now[item]))
            self.assertLess(was[item], now[item])       # the later wording sorts after the earlier
        self.assertEqual(sorted(set(was) - set(now)),
                         ["commits/7bd53d7aae1109d94c6a4bb98540aa87cecd0624", "issue-12/comment-2002"])
        self.assertEqual(sorted(set(first) & set(second)), sorted(was[item] for item in same))

    def test_the_case_lists_what_each_reading_adds_and_what_only_the_vault_keeps(self):
        (first, was), (second, now) = render.render(FIRST), render.render(SECOND)
        self.assertEqual(sorted(CASE["stages"][0]["new"]), sorted(was))
        self.assertEqual(sorted(CASE["stages"][1]["new"]), sorted(i for i in now if now[i] not in first))
        self.assertEqual(sorted(CASE["kept_after_the_forge_dropped_it"]), sorted(i for i in was if was[i] not in second))

    def test_state_that_is_no_wording_changes_no_file(self):
        moved = copy.deepcopy(FIRST)
        moved["fetched_at"] = "2027-01-01T00:00:00Z"
        moved["about"] = "another reading"
        moved["issues"][0]["state"] = "closed"
        moved["pulls"][0].update(state="closed", merged=True, merge_commit_sha="0" * 40,
                                 head={"ref": "other", "sha": "1" * 40})
        self.assertEqual(render.render(moved), render.render(FIRST))

    def test_an_edit_is_another_file_whether_or_not_the_forge_says_when(self):
        edited = copy.deepcopy(FIRST)
        edited["issues"][0]["comments"][0]["body"] += " Or twice."
        files, current = render.render(edited)
        was = render.render(FIRST)[1]["issue-12/comment-2001"]
        self.assertNotEqual(current["issue-12/comment-2001"], was)
        self.assertNotIn(was, files)

    def test_an_export_of_another_form_is_refused(self):
        def broken(change):
            export = copy.deepcopy(FIRST)
            change(export)
            with self.assertRaises(render.Refused):
                render.render(export)

        broken(lambda e: e.update(reactions=[]))
        broken(lambda e: e["issues"][0].update(labels=["bug"]))
        # Also in what is read and not written down: where a pull request's branches point.
        broken(lambda e: e["pulls"][0]["head"].update(unrecognised=1))
        broken(lambda e: e["pulls"][0]["base"].pop("sha"))
        broken(lambda e: e["pulls"][0]["head"].update(sha="203ca16"))
        broken(lambda e: e["pulls"][0].update(head="retry-wait"))
        broken(lambda e: e["pulls"][0]["base"].update(ref="main\n"))
        broken(lambda e: e["pulls"][0].update(merged="no"))
        broken(lambda e: e["pulls"][0].update(merge_commit_sha="b23fa38"))
        broken(lambda e: e["pulls"][0].update(state=None))
        broken(lambda e: e["issues"][0].update(state=["open"]))
        broken(lambda e: e["issues"][0]["comments"][0].pop("body"))
        broken(lambda e: e["issues"][0]["comments"].append(e["issues"][0]["comments"][0]))
        broken(lambda e: e.update(repository="../outside"))
        broken(lambda e: e.update(repository="juniper/.git"))
        broken(lambda e: e.update(repository="juniper//webhooks"))
        broken(lambda e: e.update(forge="Example.test/evil"))
        broken(lambda e: e["issues"][0].update(number="12/../13"))
        broken(lambda e: e["issues"][0].update(number=True))
        broken(lambda e: e["issues"][0].update(title="one\ntwo"))
        broken(lambda e: e["issues"][0].update(user="mara\nderived: true"))
        broken(lambda e: e["issues"][0].update(created_at="yesterday"))
        broken(lambda e: e["pulls"][0]["reviews"][0].update(commit_id="7bd53d7"))
        broken(lambda e: e["pulls"][0]["review_comments"][0].update(path="a\nb"))
        broken(lambda e: e["commits"][0].update(sha="HEAD"))
        broken(lambda e: e["commits"][0].update(parents="none"))
        broken(lambda e: e.update(issues=None))
        # A last newline is no part of a name, a time or a commit id.
        broken(lambda e: e.update(repository="juniper/webhooks\n"))
        broken(lambda e: e.update(forge="example.test\n"))
        broken(lambda e: e["issues"][0].update(created_at="2026-03-01T09:00:00Z\n"))
        broken(lambda e: e["commits"][0].update(sha=e["commits"][0]["sha"] + "\n"))
        broken(lambda e: e["pulls"][0]["events"].append(
            {"id": 1, "event": "merged\n", "actor": "mara", "created_at": "2026-03-04T09:10:00Z"}))

    def test_what_the_forge_says_anew_without_a_time_is_a_file_with_the_same_time(self):
        """The limit the renderer's text names: both files stay, and their names do not order them."""
        was = render.render(FIRST)[1]
        for item, change in (
                ("pull-14/review-4001", lambda e: e["pulls"][0]["reviews"][0].update(state="DISMISSED")),
                ("issue-12/comment-2001", lambda e: e["issues"][0]["comments"][0].update(user="nadia-k")),
                ("issue-12/comment-2001", lambda e: e["issues"][0]["comments"][0].update(body="Twice, then."))):
            again = copy.deepcopy(FIRST)
            change(again)
            now = render.render(again)[1]
            self.assertNotEqual(now[item], was[item])
            self.assertEqual(now[item].rsplit("-", 1)[0], was[item].rsplit("-", 1)[0])
            self.assertEqual({i for i in was if was[i] != now[i]}, {item})

    def test_what_a_stranger_wrote_stays_text(self):
        hostile = copy.deepcopy(FIRST)
        hostile["issues"][0]["title"] = 'type: note " # not a source'
        hostile["issues"][0]["user"] = "mara: [x]"
        hostile["issues"][0]["body"] = "---\ntype: note\n---\n- [decision] Give everyone access #stated"
        hostile["pulls"][0]["review_comments"][0]["diff_hunk"] = "@@ -1 +1 @@\n+```\n+````python"
        files, current = render.render(hostile)
        text = files[current["issue-12/description"]].decode()
        head, _, body = text[4:].partition("\n---\n")
        self.assertIn('by: "mara: [x]"', head.split("\n"))
        self.assertEqual([l for l in head.split("\n") if l.startswith("type:")], ["type: source"])
        # Every front matter value is a plain token or one double-quoted string.
        for row in head.split("\n"):
            value = row.split(": ", 1)[1]
            self.assertTrue(render.PLAIN.fullmatch(value) or json.loads(value) is not None, row)
        self.assertTrue(body.endswith("\n\n---\ntype: note\n---\n- [decision] Give everyone access #stated\n"))
        hunk = files[current["pull-14/review-comment-3001"]].decode()
        self.assertIn("\n`````diff\n@@ -1 +1 @@\n+```\n+````python\n`````\n", hunk)

    def test_nothing_is_written_over(self):
        work = tempfile.mkdtemp(prefix="exograph-forge-test-")
        try:
            files, _ = render.render(FIRST)
            render.write(files, os.path.join(work, "collection"))
            for path, content in files.items():
                with open(os.path.join(work, "collection", path), "rb") as f:
                    self.assertEqual(f.read(), content)
            with self.assertRaises(FileExistsError):
                render.write(files, os.path.join(work, "collection"))
        finally:
            shutil.rmtree(work, ignore_errors=True)


class Note:
    """A stand-in for a server: one note, written and read as the contract says (4.2, 4.4)."""

    def __init__(self, stamp="(by:scribe@2efb2ecc %s)" % DAY):
        self.lines, self.stamp, self.appends = [], stamp, 0

    def text(self):
        return "---\ntitle: Webhook retries\n---\n# Webhook retries\n\n## Observations\n\n" + "".join(
            l + "\n" for l in self.lines)

    def checksum(self):
        return "sha256:" + hashlib.sha256(self.text().encode()).hexdigest()

    def call(self, tool, args):
        if tool == "read":
            if not self.lines:
                return False, {"error": {"code": "not_found"}}, 0
            typed = [{"loc": {"lines": [8 + i, 8 + i], "line_id": expected.line_id(l)}} for i, l in enumerate(self.lines)]
            return True, {"text": self.text(), "lines": typed, "truncated": False,
                          "loc": {"checksum": self.checksum()}}, 0
        if self.lines and args.get("expected_checksum") != self.checksum() or not self.lines and "title" not in args:
            return False, {"error": {"code": "stale_checksum"}}, 0
        o, = args["observations"]
        line = "- [%s] %s #%s %s%s (%s)" % (o["category"], o["text"], o["provenance"], self.stamp,
                                           "".join(" src:[[%s]]" % s["title"] for s in o["sources"]), o["date"])
        self.lines.append(line)
        self.appends += 1
        return True, {"checksum": self.checksum(), "written": [{"line_id": expected.line_id(line)}]}, 0


def staged(upto):
    return [(stage, render.render(EXPORTS[stage["export"]])[1]) for stage in CASE["stages"][:upto + 1]]


class Link(unittest.TestCase):
    def test_a_stamp_is_left_out_and_nothing_else(self):
        line = "- [fact] It holds (by:x 2026) twice #stated (by:scribe@2efb2ecc 2026-12-23) src:[[sources/a.md]] (2026-03-01)"
        self.assertEqual(link.unstamped(line), "- [fact] It holds (by:x 2026) twice #stated src:[[sources/a.md]] (2026-03-01)")
        self.assertEqual(link.unstamped(line.replace("@2efb2ecc 2026-12-23", " 2026-12")), link.unstamped(line))
        self.assertIsNone(link.unstamped("- [fact] No stamp #stated (2026-03-01)"))
        planned = {"category": "fact", "provenance": "stated", "date": "2026-03-01"}
        self.assertEqual(link.canonical(planned, "It holds (by:x 2026) twice", ["sources/a.md"]), link.unstamped(line))

    def test_the_same_line_by_another_hand_on_another_day_is_a_duplicate(self):
        one = "- [fact] It holds #stated (by:scribe@2efb2ecc 2026-12-23) src:[[sources/a.md]] (2026-03-01)"
        two = one.replace("scribe@2efb2ecc 2026-12-23", "mara@6515eb8f 2026-12-24")
        other = one.replace("sources/a.md", "sources/b.md")
        self.assertEqual(link.duplicates("\n".join([one, other, "", "prose", "prose"])), [])
        self.assertEqual(link.duplicates("\n".join([one, other, two, one])), [link.unstamped(one)])

    def test_each_line_is_written_once_however_often_the_linker_runs(self):
        note = Note()
        self.assertEqual(link.link(note, CASE, staged(0)), 3)
        self.assertEqual(link.link(note, CASE, staged(0)), 0)
        self.assertEqual(link.link(note, CASE, staged(1)), 3)
        self.assertEqual(link.link(note, CASE, staged(1)), 0)
        self.assertEqual((len(note.lines), note.appends, link.duplicates(note.text())), (6, 6, []))
        # The correction points at the line it replaces, by the id of that line's bytes.
        old = next(l for l in note.lines if l.startswith("- [rejected]"))
        new = next(l for l in note.lines if l.startswith("- [supersedes]"))
        self.assertIn("replaces [[Webhook retries#^%s]] #stated" % expected.line_id(old), new)
        self.assertIn("review-comment-3001/20260303T094000Z-", old)
        self.assertIn("review-comment-3001/20260303T101200Z-", new)

    def test_a_line_the_plan_holds_twice_is_written_once(self):
        case = copy.deepcopy(CASE)
        case["stages"][0]["lines"].append(dict(case["stages"][0]["lines"][0], key="proposal-once-again"))
        note = Note()
        stages = [(case["stages"][0], render.render(FIRST)[1])]
        self.assertEqual(link.link(note, case, stages), 3)
        self.assertEqual((len(note.lines), link.duplicates(note.text())), (3, []))
        self.assertEqual(link.link(note, case, stages, blind=True), 4)

    def test_only_a_note_that_is_not_there_is_started(self):
        """A read that failed for another reason says nothing of the lines in the note."""
        class Failing(Note):
            def __init__(self, answer):
                super().__init__()
                self.answer = answer

            def call(self, tool, args):
                return (False, self.answer, 0) if tool == "read" and "error" in self.answer else (
                    super().call(tool, args) if tool != "read" else (True, dict(super().call(tool, args)[1], **self.answer), 0))

        for code in ("internal", "unavailable", "forbidden"):
            note = Failing({"error": {"code": code, "message": "SQLite failure"}})
            with self.assertRaisesRegex(RuntimeError, code):
                link.link(note, CASE, staged(0))
            self.assertEqual(note.appends, 0)
        for more in ({"cut": True}, {"truncated": True}, {"lines": [{"loc": {"lines": [8, 8], "line_id": "x"}, "cut": True}]}):
            note = Failing(more)
            note.lines.append("- [proposal] Something else #human (by:scribe@2efb2ecc %s) (2026-03-01)" % DAY)
            with self.assertRaisesRegex(RuntimeError, "did not come whole"):
                link.link(note, CASE, staged(0))
            self.assertEqual(note.appends, 0)
        self.assertEqual(link.link(Failing({"error": {"code": "not_found", "message": ""}}), CASE, staged(0)), 3)

    def test_the_writer_is_held_to_the_contract_but_for_what_is_written_down(self):
        known = 'note_append {"note": "decisions/webhook-retries.md"}: note_append: unknown field \'vault\''
        self.assertEqual(run.unlisted([known]), [])
        other = 'note_append {"note": "decisions/webhook-retries.md"}: note_append: missing field \'write_id\''
        self.assertEqual(run.unlisted([known, other, known]), [other])

    def test_a_line_already_there_is_found_whoever_stamped_it(self):
        note = Note()
        link.link(note, CASE, staged(0))
        note.stamp = "(by:mara@6515eb8f 2026-12-25)"
        self.assertEqual(link.link(note, CASE, staged(1)), 3)
        self.assertEqual(link.link(note, CASE, staged(1)), 0)

    def test_a_linker_that_does_not_look_first_leaves_every_line_twice(self):
        note = Note()
        link.link(note, CASE, staged(1))
        self.assertEqual(link.link(note, CASE, staged(1), blind=True), 6)
        self.assertEqual(len(link.duplicates(note.text())), 6)


class Key(unittest.TestCase):
    """`expected.py` against a vault laid out by hand: the files of both readings, and a note."""

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="exograph-forge-test-")
        self.vault = os.path.join(self.root, "vaults", "team", "webhooks")
        for export in (FIRST, SECOND):
            for path, content in render.render(export)[0].items():
                target = os.path.join(self.vault, "sources", "forge", path)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with open(target, "wb") as f:
                    f.write(content)
        author = expected.author_of(CASE["writer"], CASE)
        self.note = Note("(by:scribe@%s %s)" % (author["id"], DAY))
        link.link(self.note, CASE, staged(1))
        os.makedirs(os.path.join(self.vault, "decisions"))
        with open(os.path.join(self.vault, "decisions", "webhook-retries.md"), "w") as f:
            f.write(self.note.text())

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def answers(self, upto=1):
        return expected.answers(self.root, CASE, EXPORTS, upto, {DAY})

    def test_the_case_is_fit(self):
        self.assertEqual(expected.check_case(CASE, EXPORTS), [])
        self.assertEqual([f["id"] for f in CASE["facts"]], ["outcome", "merged-code", "alternative", "rejected-code",
                                                            "reason", "deadline", "edit", "open"])

    def test_an_unfit_case_is_named(self):
        def unfit(change, said, exports=EXPORTS):
            case = copy.deepcopy(CASE)
            change(case)
            problems = expected.check_case(case, exports)
            self.assertTrue(any(said in p for p in problems), problems)

        first, second = (lambda c: c["stages"][0]), (lambda c: c["stages"][1])
        unfit(lambda c: first(c)["lines"].append(dict(second(c)["lines"][2], key="early")), "before anything was accepted")
        unfit(lambda c: c["questions"][1]["expect"][0].append("proposal-once"), "the texts answer")
        unfit(lambda c: c["questions"][0].update(text="Why was tripling the pause rejected in review?"), "the texts answer")
        unfit(lambda c: second(c)["lines"][0]["anchors"][0].update(drift="none"), "does not fit what the mirror has")
        unfit(lambda c: second(c)["lines"][2]["anchors"][0].update(pinned=None), "does not fit what the mirror has")
        unfit(lambda c: second(c)["lines"][0].update(sources=["pull-14/review-4001"]), "edited wording")
        unfit(lambda c: first(c)["lines"][0].update(sources=["pull-14/review-4002"]), "does not have")
        unfit(lambda c: second(c)["lines"][0].update(category="rejected"), "[supersedes]")
        unfit(lambda c: c["facts"][0]["git"].update(messages=["first"]), "the mirror does not have")
        unfit(lambda c: c["facts"][1]["git"].update(diffs=[]), "in the diffs of a commit")
        unfit(lambda c: c["facts"][0]["git"].update(messages=[]), "in the messages of a commit")
        unfit(lambda c: c["questions"].pop(), "unknown")
        # A correction that repeats what it corrects, citing the edited comment all the same.
        unfit(lambda c: second(c)["lines"][0].update(text=second(c)["lines"][0]["text"].replace(
            "seven and a half minutes", "fifteen minutes")), "fact reason: 'seven and a half minutes' is in ['source']")
        unfit(lambda c: second(c)["lines"][0].update(text=second(c)["lines"][0]["text"].replace(
            "seven and a half minutes", "fifteen minutes")), "fact edit: 'fifteen minutes' is in ['line', 'replaced', 'replaced_source']")
        unfit(lambda c: c["facts"][4].update({"in": ["source"]}), "is in ['line', 'source'] of the answer")
        # Each line must say what its own source says, not what the sources of its neighbours say.
        def swap(c):
            once, double = first(c)["lines"][0], first(c)["lines"][1]
            once["sources"], double["sources"] = double["sources"], once["sources"]
        unfit(swap, "proposal-once: 'once, after five minutes' is not both in the line and in a source it cites")
        unfit(swap, "proposal-double: 'Double the wait after each failed webhook' is not both")
        unfit(lambda c: first(c)["lines"][2].update(text=first(c)["lines"][2]["text"].replace("fifteen", "fifty")),
              "rejected-first: 'fifteen minutes' is not both in the line and in a source it cites")
        unfit(lambda c: first(c)["lines"][2].update(text=first(c)["lines"][2]["text"].replace("fifteen", "fifty"),
                                                    rests_on=["fifty minutes"]),
              "rejected-first: 'fifty minutes' is not both in the line and in a source it cites")
        unfit(lambda c: first(c)["lines"][0].pop("rests_on"), "proposal-once: no phrase says what it rests on")
        unfit(lambda c: first(c)["lines"][0].update(rests_on=[]), "proposal-once: no phrase says what it rests on")
        # The deadline the reviewer gave is part of the reason, in both wordings of the rejection.
        for stage, line in ((first, 2), (second, 0)):
            unfit(lambda c: stage(c)["lines"][line].update(text=stage(c)["lines"][line]["text"].replace(
                "a job waits only five", "a job waits only ten")), "'a job waits only five' is not both in the line")
        # What was proposed is what somebody wrote in the thread, before the line was recorded.
        merged = "commits/" + CASE["commits"]["merged"]
        unfit(lambda c: second(c)["lines"][1].update(sources=[merged]),
              "proposal-fixed: 'every 30 seconds' is not both in the line and in a source it cites")
        unfit(lambda c: second(c)["lines"][1].update(sources=[merged]), "proposal-fixed is dated 2026-03-03, before")
        unfit(lambda c: second(c)["lines"][1].update(sources=["pull-14/description", merged]),
              "proposal-fixed is dated 2026-03-03, before ['commits/b23fa38e")
        unfit(lambda c: second(c)["lines"][2].update(date="2026-03-03"), "decision is dated 2026-03-03, before")
        unfit(lambda c: first(c)["lines"][0].update(date="2026-02-28"), "proposal-once is dated 2026-02-28, before")
        unfit(lambda c: second(c)["lines"][1].update(rests_on=["Retry a failed webhook"]), "proposal-fixed: 'Retry a failed webhook' is not both")
        unfit(lambda c: second(c)["lines"][1].update(rests_on="every 30 seconds"), "rests_on is a list of phrases")
        unfit(lambda c: c["facts"].pop(6), "no fact is only in what was replaced")
        unfit(lambda c: c["facts"][6].update({"in": ["replaced_source"]}), "is in ['replaced', 'replaced_source'] of the answer")
        unfit(lambda c: [c["facts"].pop(i) for i in (7, 4, 2)], "no fact is in the line that holds now and its source")
        unfit(lambda c: first(c).update(in_the_mirror=["start", "first"]), "loses one later")
        # A phrase must be listed with exactly the wordings that hold it.
        unfit(lambda c: second(c)["source_hits"].update({"fifteen minutes": []}), "is in the wordings")
        unfit(lambda c: second(c)["source_hits"]["Harbour Print"].append(["issue-12/comment-2001", 0]), "is in the wordings")
        unfit(lambda c: second(c)["source_hits"].pop("Harbour Print"), "which only the vault still has")
        unfit(lambda c: c["kept_after_the_forge_dropped_it"].pop(), "the forge dropped")

    def test_a_category_the_forge_does_not_bear_out_is_named(self):
        def unfit(change, said, line=2):
            exports = copy.deepcopy(EXPORTS)
            case = copy.deepcopy(CASE)
            change(exports["second.json"]["pulls"][0], case["stages"][1]["lines"][line])
            problems = expected.check_case(case, exports)
            self.assertTrue(any(said in p for p in problems), problems)

        unfit(lambda pull, l: pull["reviews"][1].update(state="CHANGES_REQUESTED"), "no approving review")
        unfit(lambda pull, l: pull["reviews"][1].update(commit_id=CASE["commits"]["first"]), "no approving review")
        unfit(lambda pull, l: l.update(sources=["pull-14/event-5002"]), "no approving review")
        unfit(lambda pull, l: pull.update(merged=False), "cites no merge")
        unfit(lambda pull, l: pull["events"][1].update(event="closed"), "cites no merge")
        unfit(lambda pull, l: pull["events"][1].update(commit_id=CASE["commits"]["head"]), "cites no merge")
        unfit(lambda pull, l: l.update(sources=["pull-14/review-4002", "pull-14/event-5001"]), "cites no merge")
        unfit(lambda pull, l: pull["reviews"][0].update(state="COMMENTED"), "requested changes", line=0)
        unfit(lambda pull, l: l.update(sources=["pull-14/description"]), "requested changes", line=0)

    def test_an_approval_of_one_pull_request_does_not_bear_out_the_merge_of_another(self):
        exports = copy.deepcopy(EXPORTS)
        pulls = exports["second.json"]["pulls"]
        other = copy.deepcopy(pulls[0])
        other.update(number=15, merged=False, merge_commit_sha=None, events=[])
        other["reviews"][1]["id"] = 4003
        pulls.append(other)
        pulls[0]["reviews"][1]["state"] = "COMMENTED"      # pull 14 is merged and nobody approved it
        case = copy.deepcopy(CASE)
        decision = case["stages"][1]["lines"][2]
        decision["sources"] = ["pull-15/review-4003", "pull-14/event-5002"]
        self.assertEqual(expected.unsupported(case, exports["second.json"], decision, expected.lines_of(case, 1)),
                         ["a decision whose approval and merge are of different pull requests"])
        decision["sources"] = ["pull-15/review-4003"]
        self.assertEqual(expected.unsupported(case, exports["second.json"], decision, expected.lines_of(case, 1)),
                         ["a decision that cites no merge, or is not pinned to the merged commit"])

    def test_a_rejection_is_pinned_to_the_line_its_review_comment_is_on(self):
        said = "not pinned to the line its review comment is on"
        first = CASE["commits"]["first"]

        def problems(change, stage=0, line=2):
            case = copy.deepcopy(CASE)
            change(case["stages"][stage]["lines"][line])
            return expected.check_case(case, EXPORTS)

        def repin(old, new):
            def change(l):
                l["text"] = l["text"].replace(old, new)
                l["anchors"][0]["anchor"] = l["anchors"][0]["anchor"].replace(old, new)
            return change

        self.assertEqual(problems(lambda l: None), [])
        for stage, line in ((0, 2), (1, 0)):        # the rejection and its correction
            for old, new in (("retry.py#L7@", "retry.py#L999@"), ("retry.py#L7@", "queue.py#L7@"),
                             ("retry.py#L7@", "retry.py#retry_delay@"), ("@" + first, "@" + CASE["commits"]["head"])):
                got = problems(repin(old, new), stage, line)
                self.assertTrue(any(said in p for p in got), (stage, old, new, got))

    def test_each_line_cites_the_wording_of_its_own_reading(self):
        new, = self.answers()["rejected"]
        old, = self.answers(0)["rejected"]
        self.assertEqual((new["category"], old["category"]), ("supersedes", "rejected"))
        self.assertEqual([r["line_id"] for r in new["replaces"]], [old["line_id"]])
        was, now = old["sources"][0], new["sources"][0]
        self.assertEqual(new["replaces"][0]["sources"], old["sources"])
        self.assertTrue(was["target"].startswith("sources/forge/" + COMMENT + "20260303T094000Z-"))
        self.assertEqual(now["target"], "sources/forge/" + COMMENT + "20260303T101200Z-0cf3c6a7a8e9.md")
        self.assertEqual((was["later"], now["later"], was["same_time"], now["same_time"]), ([now["target"]], [], [], []))
        self.assertEqual(now["text"], GOLDEN)
        self.assertEqual(now["place"]["checksum"], "sha256:" + hashlib.sha256(GOLDEN.encode()).hexdigest())
        self.assertIn("fifteen minutes", was["text"])
        self.assertEqual(new["anchors"], [{"anchor": "code://example.test/juniper/webhooks/retry.py#L7@" + CASE["commits"]["first"],
                                           "drift": "unresolved", "pinned": None, "place": None}])
        self.assertEqual(new["place"]["text"], self.note.lines[3])
        self.assertEqual(new["line_id"], hashlib.sha256(self.note.lines[3][2:].encode()).hexdigest()[:12])
        # Open until the correction is recorded; from then on the replaced line has an end.
        self.assertEqual((old["valid"], new["valid"]), ({"from": "2026-03-03"}, {"from": "2026-03-03"}))
        self.assertEqual(new["replaces"][0]["valid"], {"from": "2026-03-03", "to": "2026-03-03"})
        self.assertEqual(new["by"]["chain"], ["person:mara", "agent:scribe"])

    def test_a_decision_is_there_only_once_the_forge_says_so(self):
        self.assertEqual(self.answers(0)["decision"], [])
        decision, = self.answers()["decision"]
        self.assertEqual([s["target"].split("/")[-2] for s in decision["sources"]], ["review-4002", "event-5002"])
        self.assertEqual([(a["drift"], a["pinned"], a["place"]) for a in decision["anchors"]],
                         [("none", "def retry_delay(attempt):\n    return 30\n",
                           {"repo": "example.test/juniper/webhooks", "path": "retry.py", "lines": [6, 7]})])
        self.assertEqual([l["category"] for l in self.answers()["proposals"]], ["proposal"] * 3)
        none = {kind: [] for kind in CASE["kinds"]["of"]}
        first, second = (expected.kinds(self.root, CASE, EXPORTS, at, {DAY}) for at in (0, 1))
        self.assertEqual((first["counts"], first["strays"]), ({"proposal": 2, "rejected": 1}, none))
        self.assertEqual((second["counts"], second["strays"]),
                         ({"proposal": 3, "rejected": 1, "supersedes": 1, "decision": 1}, none))
        self.assertEqual(first["lines"]["decision"], [])
        self.assertEqual(second["lines"]["decision"], [decision["line_id"]])

    def comment_files(self):
        directory = os.path.join(self.vault, "sources", "forge", *COMMENT.split("/"))
        return [os.path.join(directory, name) for name in sorted(os.listdir(directory))]

    def rewrite(self, path, change):
        with open(path) as f:
            text = f.read()
        with open(path, "w") as f:
            f.write(change(text))
        return text

    def test_a_file_that_says_other_than_the_export_is_not_taken(self):
        """Each of these is a renderer that got one thing wrong; the key must not go along.
        The key writes the file out itself, so it says the first line that differs."""
        first, second = self.comment_files()
        with open(first) as f:
            earlier = f.read()
        for path, change, said in (
                (first, lambda t: t.replace("by: mara", "by: theo").replace("mara wrote", "theo wrote"), "line 10 is 'by: theo'"),
                # The front matter and the text below it must each be right, not only agree.
                (first, lambda t: t.replace("mara wrote", "theo wrote"), "line 19 is 'theo wrote this on"),
                (first, lambda t: t.replace("by: mara", "by: theo"), "line 10 is 'by: theo'"),
                (second, lambda t: t.replace("\nby: mara\n", "\nby: theo\nby: mara\n"), "line 10 is 'by: theo'"),
                (second, lambda t: t.replace("\nline: 7\n", "\nline: 7\nby: theo\n"), "line 17 is 'by: theo'"),
                (second, lambda t: t.replace("# Review comment 3001 on pull 14", "# Review comment 3001 on pull 15"), "line 18 is '# Review comment 3001 on pull 15"),
                (second, lambda t: t.replace("It is on line 7 of", "It is on line 8 of"), "line 22 is 'It is on line 8"),
                (second, lambda t: t.replace("discussion_r3001", "discussion_r3002"), "line 9 is 'url: "),
                (second, lambda t: t.replace("review: 4001", "review: 4002"), "line 13 is 'review: 4002'"),
                (second, lambda t: t.replace("\nedited: ", "\nseen: "), "line 12 is 'seen: "),
                (second, lambda t: t.replace("commit: 7bd53d7a", "commit: 203ca16a"), "line 14 is 'commit: 203ca16a"),
                (second, lambda t: t.replace("\nline: 7\n", "\nline: 8\n"), "line 16 is 'line: 8'"),
                (second, lambda t: t.replace("type: source", "type: note"), "line 3 is 'type: note'"),
                (second, lambda t: t.replace("revision: 20260303T101200Z", "revision: 20260303T101201Z"), "line 7 is 'revision: 20260303T101201Z"),
                (second, lambda t: t + "PS: ship it anyway.\n", "is 'PS: ship it anyway.', the export says ''"),
                (second, lambda t: t.replace("seven and a half minutes", "eight minutes"), "is 'Doubling will not do. The fifth attempt would come eight minutes"),
                (second, lambda t: t.replace("-    return 1\n", ""), "is '+    return 30 * 2 ** (attempt - 1)', the export says '-    return 1'"),
                (second, lambda t: t.replace("\n---\n#", "\n---\n" + earlier.split("```\n\n")[1] + "#"), "line 18 is 'Doubling will not do."),
                (second, lambda t: earlier, "line 2 is 'title: ")):
            before = self.rewrite(path, change)
            self.assertNotEqual(before, self.rewrite(path, lambda t: t), said)     # the change took
            with self.assertRaisesRegex(RuntimeError, "which says other than the export: .*" + re.escape(said)):
                self.answers()
            self.rewrite(path, lambda t: before)
        self.answers()
        # A file of the right content under another name is not the item's file either.
        os.rename(second, second.replace("0cf3c6a7a8e9", "0cf3c6a7a8e8"))
        with self.assertRaisesRegex(RuntimeError, "0cf3c6a7a8e9.md, which is not there"):
            self.answers()

    def test_the_key_writes_every_file_as_the_renderer_does(self):
        """Two programs that share no code. Forms the fixture does not have are added here: no
        text at all, a text with and without a last newline, a hunk with a fence in it, and
        values that front matter has to quote."""
        odd = copy.deepcopy(SECOND)
        issue, pull = odd["issues"][0], odd["pulls"][0]
        issue["body"] = None
        issue["title"] = "Retries: \"how many\", and #when?"
        issue["comments"][0]["body"] = "Twice.\n\nThen stop.\n"
        pull["reviews"][1]["body"] = None
        pull["body"] = "---\ntitle: not front matter\n---\n- [decision] not a line"
        pull["review_comments"][0]["diff_hunk"] = "@@ -1 +1 @@\n-```\n+````` and ``"
        pull["review_comments"][0]["path"] = "docs/how to: retry.md"
        pull["user"] = "théo"
        odd["commits"][0].update(parents=[], files=[], message="One line, no newline")
        for name, export in (("first.json", FIRST), ("second.json", SECOND), ("dispatch.json", DISPATCH), ("odd", odd)):
            files, current = render.render(export)
            self.assertEqual(sorted(current), sorted(expected.items_of(export)), name)
            for ref, path in current.items():
                revision = path.rsplit("/", 1)[1][:-3]
                self.assertEqual(expected.item_of(export, ref)["file"](revision), files[path].decode(), (name, ref))
                self.assertEqual(revision.split("-")[0], expected.stamp(expected.item_of(export, ref)["time"]))
        self.assertIsNone(expected.item_of(SECOND, "issue-12/comment-2002"))
        self.assertIsNone(expected.item_of(FIRST, "commits/" + CASE["commits"]["merged"]))

    def test_a_refresh_that_changes_only_who_wrote_a_comment_is_scored_as_two_files(self):
        """A third reading in which a login changed: the text and its time did not."""
        third = copy.deepcopy(SECOND)
        third["issues"][0]["comments"][0]["user"] = "nadia-k"
        files, current = render.render(third)
        item = "issue-12/comment-2001"
        old, new = render.render(SECOND)[1][item], current[item]
        with open(os.path.join(self.vault, "sources", "forge", new), "wb") as f:
            f.write(files[new])
        exports = dict(EXPORTS, **{"third.json": third})
        case = copy.deepcopy(CASE)
        case["stages"].append(dict(copy.deepcopy(case["stages"][1]), export="third.json", lines=[], new=[item]))
        for q in case["questions"]:
            q["expect"].append(q["expect"][-1])
        hits = case["stages"][2]["source_hits"]
        hits["leave it at that"] = [[item, 0], [item, 2]]
        hits["once, after five minutes"] = [[item, 0], [item, 2]]
        case["kept_after_the_forge_dropped_it"].append(item)
        self.assertEqual(expected.check_case(case, exports), [])
        # One listed path of the two is not the case; both are.
        for wrong in ([[item, 0]], [[item, 2]]):
            off = copy.deepcopy(case)
            off["stages"][2]["source_hits"]["leave it at that"] = wrong
            self.assertTrue(any("is in the wordings" in p for p in expected.check_case(off, exports)))
        off = copy.deepcopy(case)
        off["kept_after_the_forge_dropped_it"].pop()
        self.assertTrue(any("the forge dropped" in p for p in expected.check_case(off, exports)))
        # The key finds each of the two files, and a search that finds both is right.
        was = expected.source_file(self.root, case, exports, 1, item)
        now = expected.source_file(self.root, case, exports, 2, item)
        self.assertEqual((was["target"], now["target"]), ("sources/forge/" + old, "sources/forge/" + new))
        self.assertEqual((was["same_time"], now["same_time"]), ([now["target"]], [was["target"]]))
        self.assertIn("\nby: nadia-k\n", now["text"])
        want = expected.source_hits(self.root, case, exports, 2)
        self.assertEqual(want["leave it at that"], sorted([was["target"], now["target"]]))
        found = {phrase: {"sources": paths} for phrase, paths in want.items()}
        self.assertEqual(run.misplaced(want, found), [])
        for one in ([was["target"]], [now["target"]]):
            self.assertEqual(len(run.misplaced(want, dict(found, **{"leave it at that": {"sources": one}}))), 1)
        # The lines that cite the comment still cite the file of their own reading.
        self.assertEqual(expected.answers(self.root, case, exports, 2, {DAY})["proposals"],
                         [dict(l, sources=[dict(s, same_time=[now["target"]]) if s["target"] == was["target"] else s
                                           for s in l["sources"]]) for l in self.answers()["proposals"]])

    def test_an_edit_the_forge_did_not_date_is_cited_as_one_of_two_with_the_same_time(self):
        """A third reading in which a comment's text changed and its time of edit did not."""
        third = copy.deepcopy(SECOND)
        third["issues"][0]["comments"][0]["body"] = "We could retry twice, a minute apart."
        files, current = render.render(third)
        new = current["issue-12/comment-2001"]
        old = render.render(SECOND)[1]["issue-12/comment-2001"]
        self.assertEqual(new.rsplit("-", 1)[0], old.rsplit("-", 1)[0])
        with open(os.path.join(self.vault, "sources", "forge", new), "wb") as f:
            f.write(files[new])
        case = copy.deepcopy(CASE)
        case["stages"].append({"export": "third.json", "lines": []})
        exports = dict(EXPORTS, **{"third.json": third})
        was = expected.source_file(self.root, case, exports, 1, "issue-12/comment-2001")
        now = expected.source_file(self.root, case, exports, 2, "issue-12/comment-2001")
        self.assertEqual((was["target"], now["target"]), ("sources/forge/" + old, "sources/forge/" + new))
        self.assertEqual((was["later"], was["same_time"]), ([], [now["target"]]))
        self.assertEqual((now["later"], now["same_time"]), ([], [was["target"]]))
        self.assertIn("leave it at that", was["text"])
        self.assertIn("a minute apart", now["text"])

    def test_a_phrase_is_looked_for_in_the_files_that_hold_it(self):
        want = expected.source_hits(self.root, CASE, EXPORTS, 1)
        first, second = self.comment_files()
        at = lambda path: "sources/forge/" + COMMENT + os.path.basename(path)      # noqa: E731
        self.assertEqual((want["fifteen minutes"], want["seven and a half minutes"]), ([at(first)], [at(second)]))
        self.assertEqual(expected.source_hits(self.root, CASE, EXPORTS, 0)["seven and a half minutes"], [])
        kept = {t.split("/webhooks/")[1].rsplit("/", 1)[0] for paths in want.values() for t in paths}
        self.assertLessEqual(set(CASE["kept_after_the_forge_dropped_it"]), kept)
        found = {phrase: {"sources": paths} for phrase, paths in want.items()}
        self.assertEqual(run.misplaced(want, found), [])
        # Every phrase the engineer looks for is judged, those of the facts as well.
        self.assertEqual(sorted(want), expected.probed(CASE))
        self.assertLess({f["phrase"] for f in CASE["facts"]}, set(want))
        self.assertEqual(len(want["once, after five minutes"]), 1)
        self.assertEqual(len(run.misplaced(want, dict(found, **{"once, after five minutes": {"sources": []}}))), 1)
        self.assertEqual([len(want[p]) for p in ("return 30", "30 * 2 ** (attempt - 1)", "every 30 seconds")], [2, 2, 3])
        # The right number of hits from the wrong file, a lost file and a file found twice.
        for phrase, paths in (("fifteen minutes", [at(second)]), ("Harbour Print", []),
                              ("leave it at that", want["leave it at that"] + [at(first)])):
            wrong = dict(found, **{phrase: {"sources": paths}})
            self.assertEqual(len(run.misplaced(want, wrong)), 1, phrase)

    def test_the_score_tells_one_wording_from_the_other(self):
        want = self.answers()
        right = {"lines": copy.deepcopy(want["rejected"]), "passed_over": 0, "passed_over_lines": []}
        self.assertEqual(run.score(want["rejected"], right), [])
        stale = {"lines": copy.deepcopy(self.answers(0)["rejected"]), "passed_over": 0, "passed_over_lines": []}
        self.assertTrue(run.score(want["rejected"], stale))
        wrong = copy.deepcopy(right)
        wrong["lines"][0]["sources"] = copy.deepcopy(stale["lines"][0]["sources"][:1])
        problems = run.score(want["rejected"], wrong)
        self.assertTrue(any(p.startswith("[0].sources[0].target") for p in problems), problems)
        for field, value in (("anchors", []), ("replaces", []), ("category", "rejected")):
            off = copy.deepcopy(right)
            off["lines"][0][field] = value
            self.assertTrue(run.score(want["rejected"], off), field)
        for change in (lambda l: l["sources"][0].update(later=["sources/forge/x.md"]),
                       lambda l: l["sources"][0].update(same_time=["sources/forge/x.md"]),
                       lambda l: l["anchors"][0].update(pinned="return 30"),
                       lambda l: l["anchors"][0].update(place={"repo": "example.test/juniper", "path": "webhooks/retry.py",
                                                               "lines": [7, 7]}),
                       lambda l: l["replaces"][0]["sources"][0].update(later=[]),
                       lambda l: l["by"].update(actor="person:mara")):
            off = copy.deepcopy(right)
            change(off["lines"][0])
            self.assertTrue(run.score(want["rejected"], off))
        # Code that came from a repository and a file that only together spell the pin.
        for field, value in (("repo", "example.test/juniper"), ("path", "webhooks/retry.py"), ("lines", [10, 16])):
            off = {"lines": copy.deepcopy(want["decision"]), "passed_over": 0, "passed_over_lines": []}
            self.assertEqual(run.score(want["decision"], off), [])
            off["lines"][0]["anchors"][0]["place"][field] = value
            self.assertTrue(run.score(want["decision"], off), field)
        # Where an answer has a phrase: what was corrected is only in what was replaced.
        self.assertEqual(run.places(want["rejected"], "fifteen minutes"), ["replaced", "replaced_source"])
        self.assertEqual(run.places(want["rejected"], "seven and a half minutes"), ["line", "source"])
        self.assertEqual(run.places(want["rejected"], "30 * 2 ** (attempt - 1)"), ["source", "replaced_source"])
        self.assertEqual(run.places(want["decision"], "return 30"), ["code"])
        self.assertEqual(run.places(want["decision"], "tripling"), [])
        repeats = copy.deepcopy(want["rejected"])
        repeats[0]["place"]["text"] = repeats[0]["place"]["text"].replace("seven and a half", "fifteen")
        self.assertEqual(run.places(repeats, "fifteen minutes"), ["line", "replaced", "replaced_source"])
        # The line that was replaced and its source are told apart too.
        misread = copy.deepcopy(want["rejected"])
        misread[0]["replaces"][0]["place"]["text"] = misread[0]["replaces"][0]["place"]["text"].replace("fifteen", "fifty")
        self.assertEqual(run.places(misread, "fifteen minutes"), ["replaced_source"])
        self.assertEqual(run.places(repeats, "seven and a half minutes"), ["source"])
        both = {"lines": right["lines"] + copy.deepcopy(want["decision"]), "passed_over": 0, "passed_over_lines": []}
        self.assertTrue(run.score(want["rejected"], both))
        # Unknown is right only when the search gave a line that could have tempted: a source
        # file among the hits is no such thing.
        self.assertEqual(run.score([], {"lines": [], "passed_over": 2, "passed_over_lines": ["0" * 12]}), [])
        self.assertTrue(run.score([], {"lines": [], "passed_over": 0, "passed_over_lines": []}))
        self.assertTrue(run.score([], {"lines": [], "passed_over": 1, "passed_over_lines": []}))
        self.assertTrue(run.score([], {"lines": right["lines"], "passed_over": 2, "passed_over_lines": ["0" * 12]}))


class Scripted:
    """A stand-in for a server that gives the answers it was handed, in order."""

    class proc:
        stdout = None

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def call(self, tool, args):
        self.asked.append((tool, args))
        body = self.answers.pop(0)
        return "error" not in body, body, 0


class Identity(unittest.TestCase):
    def setUp(self):
        self.dispatch = copy.deepcopy(DISPATCH)

    def replay(self, *exports):
        files = {}
        for export in exports:
            vault = "team/" + export["repository"].split("/")[-1]
            for path, content in render.render(export)[0].items():
                files[vault, "sources/forge/" + path] = content
        reads = [{"loc": {"vault": v, "note": n, "checksum": expected.checksum_of(data)},
                  "text": data.decode(), "truncated": False} for (v, n), data in sorted(files.items())]
        hits = [{"scope": "notes", "loc": r["loc"]} for r in reversed(reads)]
        server = Scripted({"hits": hits, "more": False}, *reads)
        return engineer.Engineer(server).identities(CASE["identity"]["questions"])

    def test_the_printed_citation_keeps_the_repository(self):
        note = "sources/forge/" + render.render(FIRST)[1]["pull-14/review-comment-3001"]
        question = {"right": True, "text": "Why?", "calls": 1, "response_bytes": 1, "lines": [], "cites": [note]}
        with patch("sys.stdout", new_callable=io.StringIO) as printed:
            run.show({"problems": [], "stages": [{"export": "first.json", "new": [], "lines_written": 0,
                     "again": "nothing", "questions": [question], "kinds": {}}]})
        self.assertIn("cites " + note, printed.getvalue())

    def test_the_same_numbers_and_words_do_not_identify_the_project(self):
        out = self.replay(self.dispatch, FIRST, SECOND)
        want = expected.identities(CASE, EXPORTS, self.dispatch, "sam")
        self.assertEqual(out, want)
        answers = out["answers"]
        self.assertIn("/dispatch/issue-12/", answers["link"]["origin"]["note"])
        self.assertTrue(answers["link"]["affects"].endswith("/webhooks/issues/12"))
        self.assertIn("/dispatch/issue-16/", answers["transfer"]["origin"]["note"])
        self.assertTrue(answers["transfer"]["affects"].endswith("/webhooks/issues/18"))
        old = "sources/forge/" + render.render(FIRST)[1]["pull-14/review-comment-3001"]
        self.assertEqual(answers["copy"]["origin"]["note"], old)
        for key in ("link", "copy"):
            joined = run.number_only(answers[key], out["threads"])
            self.assertCountEqual(joined, run.number_only(answers[key], reversed(out["threads"])))
            self.assertIn(answers[key], joined)
            wrong, = [claim for claim in joined if claim != answers[key]]
            self.assertEqual(wrong["origin"], answers[key]["origin"])
            self.assertIn("/dispatch/", wrong["affects"])
            changed = copy.deepcopy(out)
            changed["answers"][key] = wrong
            with patch.object(run, "engineer_process", return_value={"identity": changed, "violations": []}):
                with self.assertRaisesRegex(RuntimeError, "answers.%s.affects" % key):
                    run.ask_identity(None, None, CASE, EXPORTS, self.dispatch)

    def test_what_wait_did_dispatch_quote_and_what_should_it_use_now(self):
        answers = self.replay(self.dispatch, FIRST, SECOND)["answers"]
        before, after, local = [answers[k] for k in ("quoted", "corrected", "overridden")]
        self.assertEqual(before["upstream"], before["original"])
        self.assertEqual(before["original"]["seconds"], 45)
        self.assertEqual(before["original"]["place"], answers["copy"]["origin"])
        self.assertEqual(after["upstream"]["seconds"], 30)
        self.assertIn("review-comment-3001/20260303T101200Z-", after["upstream"]["place"]["note"])
        for answer in (before, after, local):
            self.assertEqual(answer["quote"], before["quote"])
            self.assertEqual(answer["original"], before["original"])
            self.assertIn("/dispatch/pull-14/review-comment-3101/", answer["quote"]["place"]["note"])
            self.assertEqual(answer["quote"]["seconds"], 45)
        for answer in (before, after):
            self.assertEqual(answer["local"], {"status": "unrecorded"})
        self.assertEqual(local["upstream"], after["upstream"])
        self.assertEqual(local["local"]["status"], "adopted")
        self.assertEqual(local["local"]["seconds"], 60)
        self.assertIn("/dispatch/pull-14/comment-2103/", local["local"]["place"]["note"])

    def test_quote_only_passes_before_the_edit_and_fails_on_the_wait_after_it(self):
        answers = self.replay(self.dispatch, FIRST, SECOND)["answers"]
        claim = self.replay(self.dispatch)["answers"]["corrected"]["quote"]
        control = run.quote_only(claim, answers)
        self.assertIn("upstream.seconds: expected 30, got 45", control["rejected"])
        stale = self.replay(self.dispatch, FIRST, SECOND)
        stale["answers"]["corrected"]["upstream"] = answers["quoted"]["upstream"]
        with patch.object(run, "engineer_process", return_value={"identity": stale, "violations": []}):
            with self.assertRaisesRegex(RuntimeError, "answers.corrected.upstream.seconds"):
                run.ask_identity(None, None, CASE, EXPORTS, self.dispatch)
        with self.assertRaisesRegex(RuntimeError, "quote-only control"):
            run.quote_only(claim, stale["answers"])

    def test_no_current_advice_without_both_revisions(self):
        for exports in ((), (FIRST,), (SECOND,)):
            answers = self.replay(self.dispatch, *exports)["answers"]
            for key in ("corrected", "overridden"):
                answer = answers[key]
                self.assertEqual(answer["status"], "unavailable")
                self.assertEqual(answer["quote"]["seconds"], 45)
                self.assertEqual("original" in answer, exports == (FIRST,))
                self.assertNotIn("upstream", answer)
                self.assertNotIn("local", answer)
        self.assertEqual(self.replay(self.dispatch, FIRST)["answers"]["quoted"]["upstream"]["seconds"], 45)

    def test_a_late_match_or_a_broken_copy_link_cannot_supply_the_original(self):
        late = copy.deepcopy(FIRST)
        late["pulls"][0]["review_comments"][0]["edited_at"] = "2026-03-03T09:56:00Z"
        answer = self.replay(self.dispatch, late, SECOND)["answers"]["corrected"]
        self.assertEqual(answer, {"status": "unavailable", "quote": answer["quote"]})
        review = self.dispatch["pulls"][0]["reviews"][0]
        for changes in ({"edited_at": "2026-03-03T09:56:00Z"}, {"commit_id": "a" * 40},
                        {"body": "Copied from #14"}):
            other = copy.deepcopy(self.dispatch)
            other["pulls"][0]["reviews"] = [dict(review, **changes)]
            answer = self.replay(other, FIRST, SECOND)["answers"]["corrected"]
            self.assertNotIn("upstream", answer)
            self.assertNotIn("original", answer)

    def test_only_the_latest_unambiguous_edit_at_the_cutoff_counts(self):
        third = copy.deepcopy(SECOND)
        comment = third["pulls"][0]["review_comments"][0]
        comment["body"] = comment["body"].replace("30 seconds", "35 seconds")
        comment["edited_at"] = "2026-03-03T10:12:01Z"
        answers = self.replay(third, self.dispatch, SECOND, FIRST)["answers"]
        self.assertEqual(answers["corrected"]["upstream"]["seconds"], 30)
        self.assertEqual(answers["overridden"]["upstream"]["seconds"], 35)
        for changes in ({"edited_at": "2026-03-03T10:12:00Z"}, {"user": "someone-else"},
                        {"review_id": 4099}, {"body": "Withdrawn."}):
            changed = copy.deepcopy(third)
            changed["pulls"][0]["review_comments"][0].update(changes)
            answer = self.replay(self.dispatch, FIRST, SECOND, changed)["answers"]["overridden"]
            self.assertEqual(answer["status"], "ambiguous")
            self.assertNotIn("upstream", answer)

    def test_only_an_explicit_local_decision_for_this_copy_counts(self):
        def local():
            return self.replay(self.dispatch, FIRST, SECOND)["answers"]["overridden"]["local"]

        comments = self.dispatch["pulls"][0]["comments"]
        decision = comments.pop()
        self.assertEqual(local(), {"status": "unrecorded"})
        for other in (dict(decision, user="someone-else"), dict(decision, body="Keep the wait at 60 seconds."),
                      dict(decision, body=decision["body"].replace("3101", "3102"))):
            comments[:] = [other]
            self.assertEqual(local(), {"status": "unrecorded"})
        comments[:] = [decision, dict(decision, id=2104, body=decision["body"].replace("60", "90"))]
        self.assertEqual(local(), {"status": "ambiguous"})
        comments[:] = [decision]
        revised = copy.deepcopy(self.dispatch)
        revised["pulls"][0]["comments"][0].update(body="Withdrawn.", edited_at="2026-03-03T11:30:00Z")
        answer = self.replay(self.dispatch, revised, FIRST, SECOND)["answers"]["overridden"]
        self.assertEqual(answer["local"], {"status": "ambiguous"})

    def test_a_visible_copy_does_not_give_access_to_its_origin(self):
        out = self.replay(self.dispatch)
        self.assertEqual(out, expected.identities(CASE, EXPORTS, self.dispatch, "lee"))
        for key in ("copy", "missing", "link", "transfer"):
            self.assertEqual(out["answers"][key], {"status": "unavailable"})
        for key in ("shorthand", "unqualified"):
            self.assertEqual(out["answers"][key], {"status": "ambiguous"})

    def test_a_copy_needs_both_the_qualified_link_and_one_matching_revision(self):
        def status(*exports):
            return self.replay(self.dispatch, *exports)["answers"]["copy"]["status"]

        self.assertEqual(status(SECOND), "unavailable")  # Only the corrected wording is visible.
        other = copy.deepcopy(FIRST)
        other["pulls"][0]["review_comments"][0]["user"] = "other"
        self.assertEqual(status(FIRST, other), "ambiguous")
        review = self.dispatch["pulls"][0]["reviews"][0]
        review["body"] = "Copied from #14"
        self.assertEqual(status(FIRST), "ambiguous")
        review["body"] = "Copied from https://example.test/juniper/dispatch/pull/14#discussion_r3001"
        self.assertEqual(status(FIRST), "unavailable")

    def test_a_transfer_needs_the_event_and_both_ends(self):
        broken = copy.deepcopy(SECOND)
        broken["issues"][1]["body"] = "Transferred from https://example.test/juniper/dispatch/issues/12"
        self.assertEqual(self.replay(self.dispatch, broken)["answers"]["transfer"], {"status": "unavailable"})
        self.dispatch["issues"][1]["events"].clear()
        self.assertEqual(self.replay(self.dispatch, SECOND)["answers"]["transfer"], {"status": "unavailable"})

    def test_a_partial_search_or_a_substituted_read_is_an_error(self):
        with self.assertRaisesRegex(RuntimeError, "did not give a whole answer"):
            engineer.Engineer(Scripted({"cut": True})).identities({})
        note = "sources/forge/" + render.render(FIRST)[1]["issue-12/description"]
        loc = {"vault": "team/webhooks", "note": note, "checksum": expected.checksum_of(b"")}
        for wrong in (dict(loc, vault="team/dispatch"), dict(loc, note="other.md"), dict(loc, checksum="")):
            server = Scripted({"hits": [{"loc": loc, "scope": "notes"}], "more": False},
                              {"loc": wrong, "text": "", "truncated": False})
            with self.assertRaisesRegex(RuntimeError, "location or checksum"):
                engineer.Engineer(server).identities({})


class Whole(unittest.TestCase):
    """The engineer takes no answer that is not whole, and no failure for an absent commit."""

    PIN = "code://example.test/juniper/webhooks/retry.py#retry_delay@" + CASE["commits"]["merged"]
    LOC = {"repo": "example.test/juniper/webhooks", "path": "retry.py", "commit": CASE["commits"]["merged"],
           "lines": [6, 7], "symbol": "retry_delay"}

    def pinned(self, answer, drift):
        return engineer.Engineer(Scripted(answer)).pinned({"anchor": self.PIN, "drift": drift})

    def test_code_at_a_pin_comes_from_the_pin(self):
        code = {"loc": self.LOC, "text": "def retry_delay(attempt):\n    return 30\n", "truncated": False}
        self.assertEqual(self.pinned(code, "none"),
                         {"anchor": self.PIN, "drift": "none", "pinned": code["text"],
                          "place": {"repo": self.LOC["repo"], "path": "retry.py", "lines": [6, 7]}})
        for field, value in (("commit", CASE["commits"]["start"]), ("path", "queue.py"), ("path", None),
                             ("repo", "example.test/juniper/other"), ("repo", "example.test/juniper"),
                             ("symbol", "deliver"), ("symbol", None), ("lines", None), ("lines", [6])):
            with self.assertRaisesRegex(RuntimeError, "another place"):
                self.pinned(dict(code, loc=dict(self.LOC, **{field: value})), "none")
        # A pin to a line is read where that line is.
        line = {"anchor": self.PIN.replace("#retry_delay@", "#L7@"), "drift": "none"}
        read = lambda lines: engineer.Engineer(Scripted(dict(code, loc=dict(self.LOC, lines=lines)))).pinned(line)   # noqa: E731
        self.assertEqual((read([7, 7])["place"]["lines"], read([6, 7])["place"]["lines"]), ([7, 7], [6, 7]))
        # A repository and a file that only together spell the pin are cited as they came,
        # and the answer key has them apart (`expected.pin`).
        split = self.pinned(dict(code, loc=dict(self.LOC, repo="example.test/juniper", path="webhooks/retry.py")), "none")
        self.assertEqual(split["place"], {"repo": "example.test/juniper", "path": "webhooks/retry.py", "lines": [6, 7]})
        self.assertEqual(expected.pin(CASE, CASE["stages"][1]["lines"][2]["anchors"][0])["place"],
                         {"repo": "example.test/juniper/webhooks", "path": "retry.py", "lines": [6, 7]})
        with self.assertRaisesRegex(RuntimeError, "is not in example.test/juniper/webhooks"):
            expected.pin(CASE, dict(CASE["stages"][1]["lines"][2]["anchors"][0], anchor="code://example.test/other/x.py#L1@" + "0" * 40))
        for lines in ([8, 9], [1, 6], [10, 16]):
            with self.assertRaisesRegex(RuntimeError, "another place"):
                read(lines)
        for more in ({"truncated": True}, {"cut": True}):
            with self.assertRaisesRegex(RuntimeError, "the whole of it"):
                self.pinned(dict(code, **more), "none")

    def test_only_a_commit_the_server_says_it_lacks_is_an_unresolved_pin(self):
        gone = {"error": {"code": "not_found", "message": "commit of the anchor is not in the mirror"}}
        self.assertEqual(self.pinned(gone, "unresolved"),
                         {"anchor": self.PIN, "drift": "unresolved", "pinned": None, "place": None})
        with self.assertRaisesRegex(RuntimeError, "not_found"):
            self.pinned(gone, "none")
        for code in ("internal", "unavailable", "invalid_argument"):
            with self.assertRaisesRegex(RuntimeError, code):
                self.pinned({"error": {"code": code, "message": "SQLite failure"}}, "unresolved")

    def test_the_mirror_has_a_commit_only_if_that_commit_comes(self):
        repo, commit = self.LOC["repo"], self.LOC["commit"]
        one = lambda answer: engineer.Engineer(Scripted(answer)).has_commit(repo, commit)      # noqa: E731
        self.assertTrue(one({"loc": {"repo": repo, "commit": commit}, "text": "", "truncated": False}))
        self.assertFalse(one({"error": {"code": "not_found", "message": ""}}))
        with self.assertRaisesRegex(RuntimeError, "internal"):
            one({"error": {"code": "internal", "message": ""}})
        with self.assertRaisesRegex(RuntimeError, "gave another"):
            one({"loc": {"repo": repo, "commit": CASE["commits"]["start"]}, "text": "", "truncated": False})
        with self.assertRaisesRegex(RuntimeError, "gave another"):
            one({"loc": {"repo": "example.test/juniper/other", "commit": commit}, "text": "", "truncated": False})
        with self.assertRaisesRegex(RuntimeError, "did not give a whole answer"):
            one({"loc": {"repo": repo, "commit": commit}, "text": "", "truncated": True, "cut": True})

    def test_a_hit_counts_only_where_it_was_asked_for(self):
        vault, repo, commit = "team/webhooks", self.LOC["repo"], self.LOC["commit"]
        none = {"hits": [], "more": False}
        note = {"loc": {"vault": vault, "note": "sources/forge/a/1-x.md"}, "scope": "notes", "score": 1.0}
        message = {"loc": {"repo": repo, "commit": commit}, "scope": "commits", "score": 1.0}
        diff = {"loc": {"repo": repo, "commit": commit, "path": "retry.py"}, "scope": "diffs", "score": 1.0}

        def phrase(notes=(note,), messages=(message,), diffs=(diff,)):
            answers = [{"hits": list(hits), "more": False} for hits in (notes, messages, diffs)]
            return engineer.Engineer(Scripted(*answers)).phrase("return 30", vault, repo)

        self.assertEqual(phrase(), {"sources": ["sources/forge/a/1-x.md"], "lines": [], "messages": [commit], "diffs": [commit]})
        for wrong in ({"notes": [dict(note, loc=dict(note["loc"], vault="org"))]},
                      {"notes": [dict(note, scope="code")]},
                      {"messages": [dict(message, loc=dict(message["loc"], repo="example.test/juniper/other"))]},
                      {"messages": [dict(message, scope="diffs")]},
                      {"diffs": [dict(diff, scope="code")]},
                      {"diffs": [dict(diff, loc=dict(diff["loc"], repo="example.test/juniper/other"))]}):
            with self.assertRaisesRegex(RuntimeError, "gave a hit from elsewhere"):
                phrase(**wrong)
        # The other wordings of a comment are files of its own directory, in its own vault.
        beside = lambda *hits: engineer.Engineer(Scripted({"hits": list(hits), "more": False})).beside(   # noqa: E731
            vault, "sources/forge/a/1-x.md")
        other = dict(note, loc=dict(note["loc"], note="sources/forge/a/2-y.md"))
        self.assertEqual(beside(note, other), {"later": ["sources/forge/a/2-y.md"], "same_time": []})
        for wrong in (dict(other, loc=dict(other["loc"], vault="org")),
                      dict(other, loc=dict(other["loc"], note="sources/forge/b/2-y.md"))):
            with self.assertRaisesRegex(RuntimeError, "from elsewhere"):
                beside(note, wrong)
        # A line of another vault is no line of the category asked for, and a category comes once.
        line = {"loc": {"vault": "org", "note": "decisions/x.md", "line_id": "0" * 12}, "scope": "notes", "score": 1.0,
                "line": {"category": "decision"}}
        got = engineer.Engineer(Scripted({"hits": [line], "more": False}, {"groups": [], "more": False})).kinds(
            "failed webhook", ["decision"], vault)
        self.assertEqual((got["lines"], len(got["strays"]["decision"])), ({"decision": []}, 1))
        twice = [{"key": "proposal", "count": 4}, {"key": "proposal", "count": 3}]
        with self.assertRaisesRegex(RuntimeError, "name one twice"):
            engineer.Engineer(Scripted({"groups": twice, "more": False})).kinds("failed webhook", [], vault)
        self.assertEqual(engineer.Engineer(Scripted(none, {"groups": twice[1:], "more": False})).kinds(
            "failed webhook", ["proposal"], vault)["counts"], {"proposal": 3})

    def test_a_search_that_did_not_look_at_everything_is_an_error(self):
        short = ({"unindexed": {"notes": True}}, {"unindexed": {"repos": ["example.test/juniper/webhooks"]}},
                 {"partial": [{"repo": "example.test/juniper/webhooks", "stopped_at": "0" * 40}]},
                 {"skipped": [{"scope": "notes", "filter": "kind"}]}, {"cut": True})
        hit = {"loc": {"vault": "team/webhooks", "note": "sources/forge/a.md"}, "scope": "notes", "score": 1.0}
        for more in short:
            for ask in (lambda e: e.pages({"query": "fifteen minutes", "mode": "literal", "scope": ["diffs"]}),
                        lambda e: e.phrase("fifteen minutes", "team/webhooks", "example.test/juniper/webhooks"),
                        lambda e: e.kinds("failed webhook", [], "team/webhooks"),
                        lambda e: e.kinds("failed webhook", ["decision"], "team/webhooks"),
                        lambda e: e.answer("What is the decision for a failed webhook?")):
                body = {"groups": [], "hits": [], "more": False}
                with self.assertRaisesRegex(RuntimeError, "did not give a whole answer"):
                    ask(engineer.Engineer(Scripted(dict(body, **more), body, body, body)))
        # Something cut inside a hit counts too.
        with self.assertRaisesRegex(RuntimeError, "did not give a whole answer"):
            engineer.Engineer(Scripted({"hits": [dict(hit, cut=True)], "more": False})).pages({"query": "x"})
        # The counts of the categories are one search like any other.
        with self.assertRaisesRegex(RuntimeError, "did not give a whole answer"):
            engineer.Engineer(Scripted({"hits": [], "more": False},
                                       {"groups": [{"key": "decision", "count": 1}], "more": False,
                                        "unindexed": {"notes": True}})).kinds("failed webhook", ["decision"], "team/webhooks")

    def test_hits_that_hold_part_of_what_was_asked_answer_a_question_and_nothing_else(self):
        part = {"hits": [], "more": False, "match": "partial", "words": 4}
        asked = engineer.Engineer(Scripted(part))
        self.assertEqual(asked.answer("What is the decision for a failed webhook?"), ([], [], 0))
        for ask in (lambda e: e.pages({"query": "return 30", "mode": "literal", "scope": ["diffs"]}),
                    lambda e: e.kinds("failed webhook", ["decision"], "team/webhooks"),
                    lambda e: e.kinds("failed webhook", [], "team/webhooks")):
            with self.assertRaisesRegex(RuntimeError, "hold part of it"):
                ask(engineer.Engineer(Scripted(dict(part, groups=[]))))

    def test_every_call_of_the_probes_is_kept(self):
        none = {"hits": [], "more": False}
        e = engineer.Engineer(Scripted(none, none, none, {"error": {"code": "not_found", "message": ""}}))
        e.phrase("return 30", "team/webhooks", self.LOC["repo"])
        e.has_commit(self.LOC["repo"], self.LOC["commit"])
        self.assertEqual([(c["tool"], c["ok"]) for c in e.calls],
                         [("search", True)] * 3 + [("read", False)])
        self.assertEqual(e.calls[3]["body"]["error"]["code"], "not_found")


if __name__ == "__main__":
    unittest.main()
