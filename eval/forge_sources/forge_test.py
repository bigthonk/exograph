#!/usr/bin/env python3
"""Checks the evaluation itself: the fixture, the renderer, the linker, the key and the score.

    python3 eval/forge_sources/forge_test.py

Python standard library and git. No Exograph binary is needed: where a server would
answer, a stand-in that keeps one note in memory does.
"""

import copy
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import expected  # noqa: E402
import link  # noqa: E402
import render  # noqa: E402
import run  # noqa: E402

CASE, EXPORTS = run.load()
FIRST, SECOND = EXPORTS["first.json"], EXPORTS["second.json"]
DAY = "2026-12-23"
COMMENT = "example.test/juniper/webhooks/pull-14/review-comment-3001/"

GOLDEN = '''---
title: "juniper/webhooks pull 14 review comment 3001 (20260303T101200Z-b7f6497f6a37)"
type: source
forge: example.test
repository: juniper/webhooks
kind: review_comment
revision: 20260303T101200Z-b7f6497f6a37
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
            diff = run.git(self.repo, "diff", self.ids["start"], self.ids["first"], "--", comment["path"])
            hunk = diff[diff.index("@@"):]
            self.assertTrue(hunk.startswith(comment["diff_hunk"] + "\n"))
            # The hunk ends on the line the comment is on: count its lines in the new file.
            start = int(re.match(r"@@ -\d+,\d+ \+(\d+)", hunk).group(1))
            new_lines = [l for l in comment["diff_hunk"].split("\n")[1:] if not l.startswith("-")]
            self.assertEqual(comment["original_line"], start + len(new_lines) - 1)
            file = run.git(self.repo, "show", "%s:%s" % (self.ids["first"], comment["path"])).split("\n")
            self.assertEqual(file[comment["original_line"] - 1], new_lines[-1][1:])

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
                self.assertIn("\n\n" + a["pinned"] + "\n", run.git(self.repo, "show", "%s:%s" % (commit, path)))


class Render(unittest.TestCase):
    def test_one_wording_is_this_file(self):
        files, current = render.render(SECOND)
        path = current["pull-14/review-comment-3001"]
        self.assertEqual(path, COMMENT + "20260303T101200Z-b7f6497f6a37.md")
        self.assertEqual(files[path].decode(), GOLDEN)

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

    def test_each_line_cites_the_wording_of_its_own_reading(self):
        new, = self.answers()["rejected"]
        old, = self.answers(0)["rejected"]
        self.assertEqual((new["category"], old["category"]), ("supersedes", "rejected"))
        self.assertEqual([r["line_id"] for r in new["replaces"]], [old["line_id"]])
        was, now = old["sources"][0], new["sources"][0]
        self.assertEqual(new["replaces"][0]["sources"], old["sources"])
        self.assertTrue(was["target"].startswith("sources/forge/" + COMMENT + "20260303T094000Z-"))
        self.assertEqual(now["target"], "sources/forge/" + COMMENT + "20260303T101200Z-b7f6497f6a37.md")
        self.assertEqual((was["later"], now["later"], was["same_time"], now["same_time"]), ([now["target"]], [], [], []))
        self.assertEqual(now["text"], GOLDEN)
        self.assertEqual(now["place"]["checksum"], "sha256:" + hashlib.sha256(GOLDEN.encode()).hexdigest())
        self.assertIn("fifteen minutes", was["text"])
        self.assertEqual(new["anchors"], [{"anchor": "code://example.test/juniper/webhooks/retry.py#L7@" + CASE["commits"]["first"],
                                           "drift": "unresolved", "pinned": None}])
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
        self.assertEqual([(a["drift"], a["pinned"]) for a in decision["anchors"]],
                         [("none", "def retry_delay(attempt):\n    return 30\n")])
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
        """Each of these is a renderer that got one thing wrong; the key must not go along."""
        first, second = self.comment_files()
        with open(first) as f:
            earlier = f.read()
        for path, change, said in (
                (first, lambda t: t.replace("by: mara", "by: theo").replace("mara wrote", "theo wrote"), "front matter by"),
                (second, lambda t: t.replace("discussion_r3001", "discussion_r3002"), "front matter url"),
                (second, lambda t: t.replace("review: 4001", "review: 4002"), "front matter review"),
                (second, lambda t: t.replace("\nedited: ", "\nseen: "), "front matter edited"),
                (second, lambda t: t.replace("commit: 7bd53d7a", "commit: 203ca16a"), "front matter commit"),
                (second, lambda t: t.replace("\nline: 7\n", "\nline: 8\n"), "front matter line"),
                (second, lambda t: t.replace("type: source", "type: note"), "not a source named by its revision"),
                (second, lambda t: t.replace("revision: 20260303T101200Z", "revision: 20260303T101201Z"), "named by its revision"),
                (second, lambda t: t + "PS: ship it anyway.\n", "does not end with the item's own words"),
                (second, lambda t: t.replace("seven and a half minutes", "eight minutes"), "does not end with"),
                (second, lambda t: t.replace("-    return 1\n", ""), "does not end with"),
                (second, lambda t: t.replace("\n---\n#", "\n---\n" + earlier.split("```\n\n")[1] + "#"), "only another reading had"),
                (second, lambda t: earlier, "front matter edited")):
            before = self.rewrite(path, change)
            with self.assertRaisesRegex(RuntimeError, said):
                self.answers()
            self.rewrite(path, lambda t: before)
        self.answers()
        os.remove(second)
        with self.assertRaisesRegex(RuntimeError, "0 files"):
            self.answers()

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
        # The right number of hits from the wrong file, a lost file and a file found twice.
        for phrase, paths in (("fifteen minutes", [at(second)]), ("Harbour Print", []),
                              ("leave it at that", want["leave it at that"] + [at(first)])):
            wrong = dict(found, **{phrase: {"sources": paths}})
            self.assertEqual(len(run.misplaced(want, wrong)), 1, phrase)

    def test_the_score_tells_one_wording_from_the_other(self):
        want = self.answers()
        right = {"lines": copy.deepcopy(want["rejected"]), "passed_over": 0}
        self.assertEqual(run.score(want["rejected"], right), [])
        stale = {"lines": copy.deepcopy(self.answers(0)["rejected"]), "passed_over": 0}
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
                       lambda l: l["replaces"][0]["sources"][0].update(later=[]),
                       lambda l: l["by"].update(actor="person:mara")):
            off = copy.deepcopy(right)
            change(off["lines"][0])
            self.assertTrue(run.score(want["rejected"], off))
        both = {"lines": right["lines"] + copy.deepcopy(want["decision"]), "passed_over": 0}
        self.assertTrue(run.score(want["rejected"], both))
        self.assertEqual(run.score([], {"lines": [], "passed_over": 2}), [])
        self.assertTrue(run.score([], {"lines": [], "passed_over": 0}))
        self.assertTrue(run.score([], {"lines": right["lines"], "passed_over": 2}))


if __name__ == "__main__":
    unittest.main()
