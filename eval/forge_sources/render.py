#!/usr/bin/env python3
"""Turns one reading of a forge into a Markdown collection, one file per wording.

    python3 eval/forge_sources/render.py EXPORT.json DIRECTORY

Python standard library only. It reads a file and writes a new directory: no network, no
account. `examples/import/plan` and `examples/import/apply` (#377, #378) then copy the
directory into `sources/<name>/` of a vault, where notes are never changed.

An export is what `fixture/first.json` shows: the issues, pull requests and commits of
one repository as they were at `fetched_at`. Each text in it becomes one file:

    <forge>/<repository>/issue-12/description/<revision>.md
    <forge>/<repository>/issue-12/comment-2001/<revision>.md
    <forge>/<repository>/pull-14/review-4001/<revision>.md
    <forge>/<repository>/pull-14/review-comment-3001/<revision>.md
    <forge>/<repository>/pull-14/event-5002/<revision>.md
    <forge>/<repository>/commits/<sha>/<revision>.md

A file is one item as one reading gave it: its text, and what the forge says of the text
(who wrote it and when, when it was last edited, and for a review its state and commit).
A revision is `<time>-<hash>`: when the text got this wording (its last edit, or else when
it was written), and the first 12 hex digits of the SHA-256 of the file itself, as it is
with nothing where its revision goes. So the result depends on the export alone, a name
always means the same bytes, and two files of an item differ in more than their names:

- an item the forge gives again unchanged is the same file, and the copy leaves it;
- an edited text is another file beside the first, with a later time, and both stay;
- a text the forge no longer returns is simply not in the new collection, and the copy
  made earlier stays in the vault.

When the forge changes what it says of an item without a new time of edit, the next
reading has a second file with the same time: a review that was dismissed, a text by
somebody whose login was changed, an edit the forge did not date. Both files stay, and
which is the later one cannot be told from their names. A change that leaves the file as
it was is no change: an empty text given as nothing, a last newline more or less.

What is no part of an item is left out. Whether an issue is open, where a branch points
and when the export was read change without any item changing; the forge says such
things as events, and each event is a file of its own.

An export is refused when it has a field this does not know, so that nothing is dropped
in silence, or a value that could not be a path or a line of front matter.
"""

import hashlib
import json
import os
import re
import sys

# Each is matched against the whole value (`fullmatch`): `$` would let a last newline through.
TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")
SHA = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
HOST = re.compile(r"[a-z0-9][a-z0-9.-]*")
SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*")
EVENT = re.compile(r"[a-z][a-z0-9_]*")
PLAIN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./-]*")
CONTROL = re.compile(r"[\x00-\x1f\x7f\u2028\u2029]")

# The fields of each kind of item: all of them are needed, and no other is taken.
DESCRIPTION = ("number", "user", "created_at", "edited_at", "title", "body")
COMMENT = ("id", "user", "created_at", "edited_at", "body")
REVIEW = ("id", "user", "submitted_at", "edited_at", "state", "commit_id", "body")
REVIEW_COMMENT = ("id", "review_id", "user", "created_at", "edited_at", "original_commit_id",
                  "path", "original_line", "diff_hunk", "body")
EVENT_FIELDS = ("id", "event", "actor", "created_at")
EVENT_COMMITS = ("commit_id", "before", "after")      # which of these an event has depends on its kind
COMMIT = ("sha", "author", "authored_at", "committer", "committed_at", "parents", "message", "files")
# Read, checked and not written down: they change while every text stays as it was.
ISSUE_STATE = ("state",)
PULL_STATE = ("state", "base", "head", "merged", "merge_commit_sha")


class Refused(ValueError):
    """The export is not of the form this renders."""


def need(condition, what):
    if not condition:
        raise Refused(what)


def take(item, where, required, optional=()):
    need(isinstance(item, dict), "%s is not an object" % where)
    missing = [k for k in required if k not in item]
    unknown = sorted(set(item) - set(required) - set(optional))
    need(not missing, "%s lacks %s" % (where, ", ".join(missing)))
    need(not unknown, "%s has the unknown field %s" % (where, ", ".join(unknown)))
    return item


def number(value, where):
    need(isinstance(value, int) and not isinstance(value, bool) and value > 0, "%s is not a positive number" % where)
    return value


def line(value, where):
    """A text of one line, such as a login or a title."""
    need(isinstance(value, str) and value and value.strip() == value and not CONTROL.search(value),
         "%s is not one line of text" % where)
    return value


def text(value, where):
    """A body. A forge gives null for an empty one."""
    need(value is None or isinstance(value, str), "%s is not text" % where)
    need("\x00" not in (value or ""), "%s holds a NUL" % where)
    return value or ""


def time(value, where):
    need(isinstance(value, str) and TIME.fullmatch(value), "%s is not a time like 2026-03-03T10:12:00Z" % where)
    return value


def edited(value, where):
    return None if value is None else time(value, where)


def sha(value, where):
    need(isinstance(value, str) and SHA.fullmatch(value), "%s is not a full commit id" % where)
    return value


def scalar(value):
    """A front matter value: plain when nothing in it could be read as YAML syntax."""
    value = str(value)
    return value if PLAIN.fullmatch(value) else json.dumps(value, ensure_ascii=False)


def fence(block):
    """A code fence longer than any run of backticks in the block."""
    longest = max([len(run) for run in re.findall(r"`+", block)] + [2])
    return "`" * (longest + 1)


class Collection:
    def __init__(self, export):
        take(export, "the export", ("forge", "repository", "fetched_at", "issues", "pulls", "commits"), ("about",))
        self.forge = export["forge"]
        need(isinstance(self.forge, str) and HOST.fullmatch(self.forge), "forge is not a host name")
        self.repository = export["repository"]
        need(isinstance(self.repository, str) and self.repository
             and all(SEGMENT.fullmatch(s) for s in self.repository.split("/")), "repository is not a path of plain names")
        time(export["fetched_at"], "fetched_at")
        self.base = "%s/%s" % (self.forge, self.repository)
        self.url = "https://" + self.base
        self.files = {}         # path in the collection -> bytes
        self.current = {}       # "pull-14/review-comment-3001" -> path of the wording this export has
        for kind in ("issues", "pulls", "commits"):
            need(isinstance(export[kind], list), "%s is not a list" % kind)
        for issue in export["issues"]:
            self.thread(issue, "issue", "issues", ISSUE_STATE, ())
        for pull in export["pulls"]:
            self.thread(pull, "pull", "pull", PULL_STATE, ("reviews", "review_comments"))
        for commit in export["commits"]:
            self.commit(commit)

    def add(self, item, kind, stamp, meta, heading, lead, body):
        """One wording as a file. `item` is its directory. The file's name is the time of the
        wording and a hash of the file as `written("")` gives it, so that everything in the
        file, and nothing else, decides whether a reading gives the same file again."""
        def written(revision):
            title = "%s %s (%s)" % (self.repository, item.replace("/", " ").replace("-", " "), revision)
            front = [("title", title), ("type", "source"), ("forge", self.forge), ("repository", self.repository),
                     ("kind", kind), ("revision", revision)] + [(k, v) for k, v in meta if v is not None]
            out = ["---"] + ["%s: %s" % (k, scalar(v)) for k, v in front] + ["---", "# " + heading, ""] + lead + [""]
            return ("\n".join(out) + "\n" + body + ("" if body.endswith("\n") or not body else "\n")).encode()

        revision = "%s-%s" % (re.sub(r"[-:]", "", stamp), hashlib.sha256(written("")).hexdigest()[:12])
        path = "%s/%s/%s.md" % (self.base, item, revision)
        need(item not in self.current, "%s is in the export twice" % item)
        self.current[item] = path
        self.files[path] = written(revision)

    def thread(self, thread, kind, url_part, state, more):
        lists = ("comments", "events") + more
        where = "%s %r" % (kind, thread.get("number") if isinstance(thread, dict) else None)
        take(thread, where, DESCRIPTION + state + lists)
        # What is read and not written down is of a known form all the same.
        line(thread["state"], where + ": state")
        if kind == "pull":
            for side in ("base", "head"):
                take(thread[side], "%s: %s" % (where, side), ("ref", "sha"))
                line(thread[side]["ref"], "%s: %s.ref" % (where, side))
                sha(thread[side]["sha"], "%s: %s.sha" % (where, side))
            need(isinstance(thread["merged"], bool), "%s: merged is not true or false" % where)
            if thread["merge_commit_sha"] is not None:
                sha(thread["merge_commit_sha"], where + ": merge_commit_sha")
        n = number(thread["number"], where + ": number")
        name, url = "%s-%d" % (kind, n), "%s/%s/%d" % (self.url, url_part, n)
        label = "%s %d of %s" % (kind, n, self.repository)
        user, created = line(thread["user"], where + ": user"), time(thread["created_at"], where + ": created_at")
        last = edited(thread["edited_at"], where + ": edited_at")
        title, body = line(thread["title"], where + ": title"), text(thread["body"], where + ": body")
        self.add(name + "/description", "description", last or created,
                 [("id", n), ("url", url), ("by", user), ("written", created), ("edited", last)],
                 "Description of %s" % label, [said(user, "opened this", created, last), "", "Title: " + title], body)
        for key in lists:
            need(isinstance(thread[key], list), "%s: %s is not a list" % (where, key))
        for c in thread["comments"]:
            at = "%s: comment %r" % (where, c.get("id") if isinstance(c, dict) else None)
            take(c, at, COMMENT)
            ident, by = number(c["id"], at + ": id"), line(c["user"], at + ": user")
            created, last = time(c["created_at"], at + ": created_at"), edited(c["edited_at"], at + ": edited_at")
            self.add("%s/comment-%d" % (name, ident), "comment", last or created,
                     [("id", ident), ("url", "%s#issuecomment-%d" % (url, ident)), ("by", by),
                      ("written", created), ("edited", last)],
                     "Comment %d on %s" % (ident, label), [said(by, "wrote this", created, last)],
                     text(c["body"], at + ": body"))
        for r in thread.get("reviews", []):
            at = "%s: review %r" % (where, r.get("id") if isinstance(r, dict) else None)
            take(r, at, REVIEW)
            ident, by = number(r["id"], at + ": id"), line(r["user"], at + ": user")
            created, last = time(r["submitted_at"], at + ": submitted_at"), edited(r["edited_at"], at + ": edited_at")
            state, commit = line(r["state"], at + ": state"), sha(r["commit_id"], at + ": commit_id")
            self.add("%s/review-%d" % (name, ident), "review", last or created,
                     [("id", ident), ("url", "%s#pullrequestreview-%d" % (url, ident)), ("by", by),
                      ("written", created), ("edited", last), ("state", state), ("commit", commit)],
                     "Review %d of %s" % (ident, label),
                     [said(by, "submitted this", created, last), "", "State: %s, on commit %s." % (state, commit)],
                     text(r["body"], at + ": body"))
        for c in thread.get("review_comments", []):
            at = "%s: review comment %r" % (where, c.get("id") if isinstance(c, dict) else None)
            take(c, at, REVIEW_COMMENT)
            ident, by = number(c["id"], at + ": id"), line(c["user"], at + ": user")
            created, last = time(c["created_at"], at + ": created_at"), edited(c["edited_at"], at + ": edited_at")
            commit, path = sha(c["original_commit_id"], at + ": original_commit_id"), line(c["path"], at + ": path")
            row, hunk = number(c["original_line"], at + ": original_line"), text(c["diff_hunk"], at + ": diff_hunk")
            number(c["review_id"], at + ": review_id")
            marks = fence(hunk)
            self.add("%s/review-comment-%d" % (name, ident), "review_comment", last or created,
                     [("id", ident), ("url", "%s#discussion_r%d" % (url, ident)), ("by", by), ("written", created),
                      ("edited", last), ("review", c["review_id"]), ("commit", commit), ("path", path), ("line", row)],
                     "Review comment %d on %s" % (ident, label),
                     [said(by, "wrote this", created, last), "",
                      "It is on line %d of %s at commit %s, the last line of:" % (
                          row, json.dumps(path, ensure_ascii=False), commit),
                      "", marks + "diff"] + hunk.split("\n") + [marks],
                     text(c["body"], at + ": body"))
        for e in thread["events"]:
            at = "%s: event %r" % (where, e.get("id") if isinstance(e, dict) else None)
            take(e, at, EVENT_FIELDS, EVENT_COMMITS)
            ident, by = number(e["id"], at + ": id"), line(e["actor"], at + ": actor")
            when = time(e["created_at"], at + ": created_at")
            need(isinstance(e["event"], str) and EVENT.fullmatch(e["event"]), at + ": event is not a name")
            commits = [(k, sha(e[k], "%s: %s" % (at, k))) for k in EVENT_COMMITS if k in e]
            self.add("%s/event-%d" % (name, ident), "event", when,
                     [("id", ident), ("url", "%s#event-%d" % (url, ident)), ("by", by), ("written", when),
                      ("event", e["event"])] + [("commit" if k == "commit_id" else k, v) for k, v in commits],
                     "Event %d on %s: %s" % (ident, label, e["event"]),
                     ["%s, %s." % (by, when)] + ["%s: %s" % (k, v) for k, v in commits], "")

    def commit(self, c):
        at = "commit %r" % (c.get("sha") if isinstance(c, dict) else None)
        take(c, at, COMMIT)
        ident = sha(c["sha"], at + ": sha")
        author, committer = line(c["author"], at + ": author"), line(c["committer"], at + ": committer")
        authored, committed = time(c["authored_at"], at + ": authored_at"), time(c["committed_at"], at + ": committed_at")
        for key in ("parents", "files"):
            need(isinstance(c[key], list), "%s: %s is not a list" % (at, key))
        parents = [sha(p, at + ": a parent") for p in c["parents"]]
        files = [line(f, at + ": a file") for f in c["files"]]
        self.add("commits/" + ident, "commit", committed,
                 [("id", ident), ("url", "%s/commit/%s" % (self.url, ident)), ("by", author), ("written", committed),
                  ("commit", ident)],
                 "Commit %s of %s" % (ident, self.repository),
                 ["Author: %s, %s" % (author, authored), "Committer: %s, %s" % (committer, committed),
                  "Parents: %s" % (", ".join(parents) or "none"),
                  "Files: %s" % (", ".join(json.dumps(f, ensure_ascii=False) for f in files) or "none")],
                 text(c["message"], at + ": message"))


def said(user, did, created, last):
    return "%s %s on %s%s." % (user, did, created, " and last edited it on %s" % last if last else "")


def render(export):
    """(path -> bytes, item -> path): the collection, and where each item's present wording is."""
    collection = Collection(export)
    return collection.files, collection.current


def write(files, directory):
    """The collection as a new directory. Nothing is ever written over."""
    os.makedirs(directory)
    for path, content in sorted(files.items()):
        target = os.path.join(directory, *path.split("/"))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "xb") as f:
            f.write(content)


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__.split("\n")[2].strip().replace("python3", "usage: python3"))
    with open(sys.argv[1], encoding="utf-8") as f:
        export = json.load(f)
    try:
        files, _ = render(export)
    except Refused as e:
        sys.exit("refused: %s" % e)
    write(files, sys.argv[2])
    print("%d files in %s" % (len(files), sys.argv[2]))


if __name__ == "__main__":
    main()
