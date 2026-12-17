#!/usr/bin/env python3
"""Tier 1 of the evaluation: oracle checks, no LLM.

    python3 eval/oracle.py <root> [--only search,log,blame,links,more] [--repo <id>] [--out report.json]

Python standard library only. Against a synced root (eval/setup_root.py) it asks the
release binary over MCP stdio and compares with an oracle that does not use the index:

  search  generated literal, regex and words queries per repository, paged to exhaustion,
          against a brute-force scan of every file at the head, read with `git cat-file`.
          Case-sensitive literals are also compared with `git grep -F`.
  log     `history {op: log, path}`, as ordered lists, twice. With the default of
          contract 7.8 row 57 (`first_parent: false` when a path is given): every commit
          with one parent or none that changed the path and every merge whose path
          differs from every parent, worked out here from `git log --format='%H %ct %P'`
          and `git diff-tree -m`, by committer time descending and then commit id
          (contract 3.2). With `first_parent: true`: `git log --first-parent
          --format=%H -- <path>`.
  blame   `history {op: blame, path}` against `git blame --porcelain`, line by line.
  links   package edges of `links` against the manifests, read here by a second, simpler
          reader.
  more    smaller samples of what the four above leave out: the text of a hit, the path
          filter and per-path counts of `search`, `search` in the tree of an old commit,
          `read` of whole files, `log` in a date range and over every non-merge commit,
          `activity` by month, `pickaxe` against `git log -G` with and without a path,
          the files of a commit against `git diff-tree`, and the children of `map`
          against `git ls-tree`.

Scoring is exact match per query; where a list differs, the overlap is reported. A
mismatch is never dropped: it is printed with what was missing and what was extra.
An answer that differs from git's is EXPLAINED only where git itself shows why (blame
and pickaxe, see docs/EVAL.md); anything else is a MISMATCH.

Every answer is also checked against the response shapes of the contract (eval/mcp.py).

The last line is the verdict, and the exit status is 1 when any answer is a MISMATCH or
breaks a shape, so a script or a CI job can rely on it.
"""

import argparse
import json
import os
import random
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mcp  # noqa: E402
import setup_root  # noqa: E402

BINARY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "target", "release", "exograph")
MAX_TEXT_BYTES = 2097152          # the default of [index] max_text_bytes
QUERIES_PER_REPO = 52
LOG_PATHS_PER_REPO = 22
BLAME_FILES_PER_REPO = 8
MAX_ORACLE_HITS = 4000            # a generated query with more matching lines is drawn again


def git(mirror, *args, text=True):
    out = subprocess.run(["git", "-C", mirror] + list(args), stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, check=True).stdout
    return out.decode("utf-8", "surrogateescape") if text else out


DIFF_TREE_HEADER = re.compile(r"^([0-9a-f]{40}|[0-9a-f]{64})(?: \(from (?:[0-9a-f]{40}|[0-9a-f]{64})\))?$")


class Repo:
    """The head tree of one mirror, read with git and nothing else."""

    def __init__(self, root, repo_id, rev="HEAD"):
        self.id = repo_id
        self.root = root
        self.mirror = os.path.join(root, "mirrors", repo_id + ".git")
        self.head = git(self.mirror, "rev-parse", rev + "^{commit}").strip()
        self.entries = []   # (mode, type, oid, size, path)
        for record in git(self.mirror, "ls-tree", "-r", "-z", "--long", self.head, text=False).split(b"\0"):
            if not record:
                continue
            meta, path = record.split(b"\t", 1)
            mode, kind, oid, size = meta.split()
            self.entries.append((mode.decode(), kind.decode(), oid.decode(),
                                 int(size) if size != b"-" else 0, path))
        self._files = None
        self._commits = None
        self._differing = {}

    def commits(self):
        """Every commit the head reaches: id -> (committer time, parent ids)."""
        if self._commits is None:
            self._commits = {}
            for line in git(self.mirror, "log", "--format=%H %ct %P", self.head).split("\n"):
                if line:
                    parts = line.split()
                    self._commits[parts[0]] = (int(parts[1]), parts[2:])
        return self._commits

    def differing_parents(self, path):
        """commit -> the number of its parents from which `path` (a file or a directory)
        differs, for every commit the head reaches. A commit without a parent counts
        one when it holds the path. From `git diff-tree`, which compares trees: content
        and file mode, no rename detection."""
        if path not in self._differing:
            ids = list(self.commits())
            proc = subprocess.Popen(
                ["git", "-C", self.mirror, "--literal-pathspecs", "diff-tree", "--stdin", "-m", "-r", "--root",
                 "--no-renames", "--name-only", "--", path],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            out, _ = proc.communicate("".join(c + "\n" for c in ids).encode())
            if proc.returncode != 0:
                raise RuntimeError("git diff-tree --stdin failed for %s" % path)
            # One header per commit and parent with a difference: `<commit>` for a commit
            # with one parent or none, `<commit> (from <parent>)` for a merge.
            count = dict.fromkeys(ids, 0)
            for line in out.decode("utf-8", "surrogateescape").split("\n"):
                m = DIFF_TREE_HEADER.match(line)
                if m and m.group(1) in count:
                    count[m.group(1)] += 1
            self._differing[path] = count
        return self._differing[path]

    def changed_path(self, path, within=None):
        """The log of a path under `first_parent: false`, as tools-v2.json words it: every
        commit with at most one parent that changed the path, and every merge whose path
        differs from every parent; by committer time descending, then commit id (contract
        3.2). `within` limits it to a set of commits."""
        commits, differing = self.commits(), self.differing_parents(path)
        found = []
        for c, (when, parents) in commits.items():
            if within is not None and c not in within:
                continue
            if differing[c] == max(1, len(parents)):
                found.append((-when, c))
        return [c for _, c in sorted(found)]

    def blobs(self, oids):
        proc = subprocess.Popen(["git", "-C", self.mirror, "cat-file", "--batch"],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        out, _ = proc.communicate(("\n".join(oids) + "\n").encode())
        pos, result = 0, {}
        for oid in oids:
            end = out.index(b"\n", pos)
            size = int(out[pos:end].split()[2])
            result[oid] = out[end + 1:end + 1 + size]
            pos = end + 1 + size + 1
        return result

    def files(self):
        """path -> list of lines, for every file the index should hold as text; and the
        files it should skip, by reason. The rules are the documented ones: over
        max_text_bytes, a NUL in the first 8000 bytes, not UTF-8, a path that is not
        UTF-8. Lines are cut at LF, and a CR before it is not part of the line."""
        if self._files is not None:
            return self._files
        text, skipped = {}, {"oversize": [], "binary": [], "not_utf8": [], "path": [], "not_a_file": []}
        wanted = []
        for mode, kind, oid, size, path in self.entries:
            try:
                name = path.decode("utf-8")
            except UnicodeDecodeError:
                skipped["path"].append(repr(path))
                continue
            if kind != "blob" or mode == "120000":
                skipped["not_a_file"].append(name)
            elif size > MAX_TEXT_BYTES:
                skipped["oversize"].append(name)
            else:
                wanted.append((name, oid))
        data = self.blobs(sorted({oid for _, oid in wanted}))
        for name, oid in wanted:
            raw = data[oid]
            if b"\0" in raw[:8000]:
                skipped["binary"].append(name)
                continue
            try:
                content = raw.decode("utf-8")
            except UnicodeDecodeError:
                skipped["not_utf8"].append(name)
                continue
            lines = content.split("\n")
            if lines and lines[-1] == "":
                lines.pop()
            text[name] = [l[:-1] if l.endswith("\r") else l for l in lines]
        self._files = (text, skipped)
        return self._files


# ---- search ----

TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]{3,}")
# Expressions with no run of three literal characters: the index cannot narrow them and
# every text file is scanned. The first one under the cap of a repository is used.
NO_LITERAL_RUN = [r"[0-9]+\.[0-9]+\.[0-9]+", r"[0-9]{4}-[0-9]{2}", r"[A-Z][0-9][A-Z]", r"[xyz]{3}", r"\bQ[a-z]?\b"]


def matcher(query, mode, case_sensitive):
    """What a line must satisfy, as the tool's documentation says it: a literal is a
    substring, a regular expression is run on each line by itself."""
    flags = 0 if case_sensitive else re.IGNORECASE
    if mode == "literal":
        return re.compile(re.escape(query), flags)
    if mode == "regex":
        return re.compile(query, flags)
    raise ValueError(mode)


def oracle_hits(files, query, mode, case_sensitive):
    if mode == "words":
        # Every word occurs somewhere in the file; the hits are the lines with any word.
        words = [matcher(w, "literal", case_sensitive) for w in query.split()]
        hits = set()
        for path, lines in files.items():
            if all(any(w.search(l) for l in lines) for w in words):
                hits.update((path, n + 1) for n, l in enumerate(lines) if any(w.search(l) for w in words))
        return hits
    m = matcher(query, mode, case_sensitive)
    return {(path, n + 1) for path, lines in files.items() for n, l in enumerate(lines) if m.search(l)}


def generate_queries(repo, files, rng, plan=None):
    """Candidate queries drawn from the repository's own text, in a fixed order for a
    fixed head. Yields (query, mode, case_sensitive, kind)."""
    paths = sorted(files)
    line_count = {}
    for path in paths:
        for line in files[path]:
            for tok in set(TOKEN.findall(line)):
                line_count[tok] = line_count.get(tok, 0) + 1
    tokens = sorted(line_count)
    rare = [t for t in tokens if line_count[t] <= 3]
    medium = [t for t in tokens if 4 <= line_count[t] <= 50]
    frequent = [t for t in tokens if 51 <= line_count[t] <= 1500] or medium
    long_lines = [(p, n) for p in paths for n, l in enumerate(files[p]) if 12 <= len(l.strip()) <= 300]

    def phrase():
        p, n = rng.choice(long_lines)
        line = files[p][n].strip()
        size = rng.randint(6, min(24, len(line)))
        start = rng.randint(0, len(line) - size)
        return line[start:start + size]

    def same_line_pair():
        for _ in range(200):
            p, n = rng.choice(long_lines)
            toks = TOKEN.findall(files[p][n])
            if len(toks) >= 2 and toks[0] != toks[-1]:
                return toks[0], toks[-1]
        return rng.choice(medium), rng.choice(medium)

    def same_file_pair():
        for _ in range(200):
            p = rng.choice(paths)
            toks = sorted({t for l in files[p] for t in TOKEN.findall(l) if line_count[t] <= 200})
            if len(toks) >= 2:
                return rng.sample(toks, 2)
        return rng.sample(medium, 2)

    plan = plan or (
        [("literal", False, "rare token")] * 5 + [("literal", False, "medium token")] * 5
        + [("literal", False, "frequent token")] * 4 + [("literal", True, "token, case-sensitive")] * 8
        + [("literal", False, "phrase")] * 4 + [("literal", True, "phrase, case-sensitive")] * 4
        + [("literal", True, "two characters")] * 3 + [("literal", False, "no match")] * 2
        + [("regex", True, r"\bT\b")] * 2 + [("regex", False, r"T\w*\(")] * 2
        + [("regex", True, "T[A-Za-z_]+")] * 2 + [("regex", False, "(A|B)")] * 2
        + [("regex", True, "A.*B")] * 2 + [("regex", True, "no literal run")] * 1
        + [("regex", False, "^\\s*T")] * 2
        + [("words", False, "two words")] * 4
    )
    nonsense = iter(["zzqqxxnomatch", "Qq7vvJx0notthere"])
    for mode, cs, kind in plan:
        for attempt in range(50):
            if kind == "rare token":
                q = rng.choice(rare)
            elif kind == "medium token":
                q = rng.choice(medium)
            elif kind == "frequent token":
                q = rng.choice(frequent)
            elif kind == "token, case-sensitive":
                q = rng.choice(medium + rare[:len(medium)])
            elif kind.startswith("phrase"):
                q = phrase()
            elif kind == "two characters":
                q = phrase()[:2]
                if len(q.strip()) < 2:
                    continue
            elif kind == "no match":
                q = next(nonsense)
            elif kind == r"\bT\b":
                q = r"\b%s\b" % rng.choice(medium)
            elif kind == r"T\w*\(":
                q = r"%s\w*\(" % rng.choice(medium)[:6]
            elif kind == "T[A-Za-z_]+":
                q = "%s[A-Za-z_]+" % rng.choice(medium)[:5]
            elif kind == "(A|B)":
                q = "(%s|%s)" % (rng.choice(medium), rng.choice(rare))
            elif kind == "A.*B":
                q = "%s.*%s" % same_line_pair()
            elif kind == "no literal run":
                q = NO_LITERAL_RUN[attempt % len(NO_LITERAL_RUN)]
            elif kind == "^\\s*T":
                q = r"^\s*%s" % rng.choice(medium)
            else:
                q = "%s %s" % tuple(same_file_pair())
            expected = oracle_hits(files, q, mode, cs)
            if len(expected) <= MAX_ORACLE_HITS:
                yield q, mode, cs, kind, expected
                break
        else:
            raise RuntimeError("no query of kind %r under the cap for %s" % (kind, repo.id))


def check_search(server, repo, report):
    files, skipped = repo.files()
    rng = random.Random("search:" + repo.id + ":" + repo.head)
    result = {"queries": 0, "exact": 0, "git_grep_compared": 0, "git_grep_exact": 0,
              "expected_lines": 0, "returned_lines": 0, "mismatches": [], "seconds": [],
              "text_files": len(files), "skipped": {k: len(v) for k, v in skipped.items()}}
    for q, mode, cs, kind, expected in generate_queries(repo, files, rng):
        args = {"query": q, "mode": mode, "case_sensitive": cs, "scope": ["code"],
                "repo": [repo.id], "limit": 200}
        start = time.perf_counter()
        hits, _ = mcp.paged(server, "search", args, "hits")
        result["seconds"].append(time.perf_counter() - start)
        got = [(h["loc"]["path"], h["loc"]["lines"][0]) for h in hits]
        problems = []
        if len(set(got)) != len(got):
            problems.append("%d duplicate hits" % (len(got) - len(set(got))))
        if any(h["loc"]["commit"] != repo.head or h["loc"]["lines"][0] != h["loc"]["lines"][1]
               or h["scope"] != "code" for h in hits):
            problems.append("a hit is not one line of the head")
        got = set(got)
        result["queries"] += 1
        result["expected_lines"] += len(expected)
        result["returned_lines"] += len(got)
        if got != expected:
            problems.append("missing %d, extra %d" % (len(expected - got), len(got - expected)))
        if mode == "literal" and cs and "\n" not in q:
            grep = git_grep(repo, q, set(files))
            result["git_grep_compared"] += 1
            if grep == got:
                result["git_grep_exact"] += 1
            else:
                problems.append("git grep: missing %d, extra %d" % (len(grep - got), len(got - grep)))
        if problems:
            result["mismatches"].append({
                "query": q, "mode": mode, "case_sensitive": cs, "kind": kind, "problems": problems,
                "expected": len(expected), "returned": len(got),
                "missing": sorted(expected - got)[:5], "extra": sorted(got - expected)[:5]})
        else:
            result["exact"] += 1
    report["search"][repo.id] = result


def git_grep(repo, query, indexed):
    """(path, line) of every line `git grep -F` finds at the head, in the files the
    index holds as text."""
    proc = subprocess.run(["git", "-C", repo.mirror, "grep", "-n", "-z", "-I", "-F", "-e", query, repo.head],
                          stdout=subprocess.PIPE)
    hits = set()
    prefix = (repo.head + ":").encode()
    # Records are `<rev>:<path> NUL <line> NUL <text> LF`; the text may hold anything
    # but a line feed.
    for record in proc.stdout.split(b"\n"):
        if not record.startswith(prefix):
            continue
        parts = record.split(b"\0", 2)
        if len(parts) < 3:
            continue
        try:
            path = parts[0][len(prefix):].decode("utf-8")
        except UnicodeDecodeError:
            continue
        if path in indexed:
            hits.add((path, int(parts[1])))
    return hits


# ---- history ----

GLOB_CHARS = set("*?[]\\")


def log_paths(repo, rng):
    """Files and directories at the head, and a few paths that no longer exist."""
    files = sorted(p.decode("utf-8") for _, k, _, _, p in repo.entries if k == "blob" and _utf8(p))
    files = [p for p in files if not (set(p) & GLOB_CHARS)]
    dirs = sorted({os.path.dirname(p) for p in files if "/" in p})
    past = git(repo.mirror, "log", "--first-parent", "--diff-filter=D", "--name-only", "--format=", repo.head)
    gone = sorted({p for p in past.split("\n") if p and not (set(p) & GLOB_CHARS) and p not in files})
    chosen = rng.sample(files, min(13, len(files))) + rng.sample(dirs, min(5, len(dirs)))
    chosen += rng.sample(gone, min(LOG_PATHS_PER_REPO - len(chosen), len(gone)))
    while len(chosen) < LOG_PATHS_PER_REPO:
        extra = rng.choice(files)
        if extra not in chosen:
            chosen.append(extra)
    return chosen


def _utf8(raw):
    try:
        raw.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def check_log(server, repo, report):
    """`log` given a path, under both values of `first_parent`.

    The default is `first_parent: false` (contract 7.8 row 57). Its oracle is
    `Repo.changed_path`. The same list is worked out a second way where git can: the
    commits with one parent or none are those of `git log --full-history --no-merges --
    <path>`, and a disagreement between the two is a mismatch.

    Plain `git log -- <path>` is also compared, as a set, and is not scored: git prunes
    a side branch whose change to the path the merge did not keep (it follows only the
    parent the merge is the same as), and `first_parent: false` lists those commits.
    What is counted is in how many paths the two sets are the same, and that every
    commit git lists is in the answer."""
    rng = random.Random("log:" + repo.id + ":" + repo.head)
    result = {"paths": 0, "exact": 0, "commits_expected": 0, "merges_expected": 0,
              "same_set_as_plain_git_log": 0, "commits_plain_git_log_prunes": 0,
              "first_parent_exact": 0, "first_parent_commits_expected": 0, "mismatches": []}
    commits_of = repo.commits()
    for path in log_paths(repo, rng):
        expected = repo.changed_path(path)
        asked, _ = mcp.paged(server, "history", {"op": "log", "repo": [repo.id], "path": path, "limit": 200},
                             "commits")
        got = [c["loc"]["commit"] for c in asked]
        full = set(git(repo.mirror, "--literal-pathspecs", "log", "--full-history", "--no-merges",
                       "--format=%H", repo.head, "--", path).split())
        plain = set(git(repo.mirror, "--literal-pathspecs", "log", "--format=%H", repo.head, "--", path).split())
        ours = {c for c in expected if len(commits_of[c][1]) < 2}
        result["paths"] += 1
        result["commits_expected"] += len(expected)
        result["merges_expected"] += len(expected) - len(ours)
        result["same_set_as_plain_git_log"] += set(got) == plain
        result["commits_plain_git_log_prunes"] += len(set(got) - plain)
        if got == expected and ours == full and plain <= set(got):
            result["exact"] += 1
        else:
            result["mismatches"].append({
                "path": path, "expected": len(expected), "returned": len(got),
                "same_set": set(got) == set(expected),
                "missing": [c for c in expected if c not in set(got)][:5],
                "extra": [c for c in got if c not in set(expected)][:5],
                "oracle_differs_from_git_log_full_history": len(ours ^ full),
                "in_plain_git_log_and_not_returned": sorted(plain - set(got))[:5]})
        first = git(repo.mirror, "--literal-pathspecs", "log", "--first-parent", "--format=%H",
                    repo.head, "--", path).split()
        asked, _ = mcp.paged(server, "history", {"op": "log", "repo": [repo.id], "path": path,
                                                 "first_parent": True, "limit": 200}, "commits")
        got = [c["loc"]["commit"] for c in asked]
        result["first_parent_commits_expected"] += len(first)
        if got == first:
            result["first_parent_exact"] += 1
        else:
            result["mismatches"].append({
                "path": path, "first_parent": True, "expected": len(first), "returned": len(got),
                "same_set": set(got) == set(first),
                "missing": [c for c in first if c not in set(got)][:5],
                "extra": [c for c in got if c not in set(first)][:5]})
    report["log"][repo.id] = result


BLAME_HEADER = re.compile(r"^([0-9a-f]{40}) \d+ (\d+)(?: \d+)?$")


def git_blame(repo, path, *options):
    out = git(repo.mirror, *(["blame", "--porcelain"] + list(options) + [repo.head, "--", path]))
    lines = {}
    for line in out.split("\n"):
        m = BLAME_HEADER.match(line)
        if m:
            lines[int(m.group(2))] = m.group(1)
    return lines


_ADDED = {}


def added_lines(repo, commit, path):
    """The text of every line `commit` added to `path` against any of its parents (the
    whole file for a root commit), without rename detection, under either of git's two
    usual diff algorithms."""
    key = (repo.id, commit, path)
    if key not in _ADDED:
        lines = set()
        for algorithm in ("histogram", "myers"):
            out = git(repo.mirror, "--literal-pathspecs", "diff-tree", "-p", "-m", "--root", "--no-renames",
                      "-U0", "--diff-algorithm=" + algorithm, commit, "--", path)
            for line in out.split("\n"):
                if line.startswith("+") and not line.startswith("+++ "):
                    lines.add(line[1:].rstrip("\r"))
        _ADDED[key] = lines
    return _ADDED[key]


_HELD = {}


def held_lines(repo, commit, path):
    """The text of every line of `path` as `commit` has it."""
    key = (repo.id, commit, path)
    if key not in _HELD:
        proc = subprocess.run(["git", "-C", repo.mirror, "cat-file", "blob", "%s:%s" % (commit, path)],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        text = proc.stdout.decode("utf-8", "surrogateescape") if proc.returncode == 0 else ""
        _HELD[key] = {l.rstrip("\r") for l in text.split("\n")}
    return _HELD[key]


def check_blame(server, repo, report):
    files, _ = repo.files()
    rng = random.Random("blame:" + repo.id + ":" + repo.head)
    candidates = sorted(p for p, lines in files.items() if 20 <= len(lines) <= 3000 and not (set(p) & GLOB_CHARS))
    result = {"files": 0, "exact": 0, "explained_files": 0, "malformed": 0, "lines": 0, "lines_agree": 0,
              "lines_differ": 0, "lines_differ_explained": 0, "lines_cut": 0, "files_renamed": 0,
              "mismatches": []}
    for path in rng.sample(candidates, min(BLAME_FILES_PER_REPO, len(candidates))):
        expected = git_blame(repo, path)
        spans, _ = mcp.paged(server, "history", {"op": "blame", "repo": [repo.id], "path": path, "limit": 200},
                             "blame")
        got, problems, at, cut = {}, [], 1, set()
        for span in spans:
            first, last = span["lines"]
            if first != at:
                problems.append("spans are not contiguous at line %d" % at)
            at = last + 1
            for n in range(first, last + 1):
                got[n] = span["commit"]["loc"]["commit"]
                if span.get("cut"):
                    cut.add(n)
        if at - 1 != len(files[path]):
            problems.append("spans cover %d of %d lines" % (at - 1, len(files[path])))
        agree = sum(1 for n, c in expected.items() if got.get(n) == c)
        # git follows a file across renames and exograph, by contract 6.4, does not.
        # A file that was never renamed has the same history under both rules.
        followed = git(repo.mirror, "log", "--follow", "--format=%H", repo.head, "--", path).split()
        plain = git(repo.mirror, "log", "--format=%H", repo.head, "--", path).split()
        renamed = followed != plain
        # Where the two disagree, is exograph's answer one git itself supports? It is when
        # the commit it names added a line with exactly that text at that path, read
        # without rename detection: another alignment of repeated lines (a brace, a
        # blank line), or the commit that brought the file to this path.
        # A span the blame's limit on work cut (contract 7.8 row 94) names the commit
        # the blame stopped at: its lines are unchanged since that commit and may be
        # older. Such a line is explained when the file as that commit has it holds a
        # line with exactly that text.
        differing = [n for n in sorted(expected) if got.get(n) != expected[n]]
        explained = sum(1 for n in differing if got.get(n) and (
            files[path][n - 1] in held_lines(repo, got[n], path) if n in cut
            else files[path][n - 1] in added_lines(repo, got[n], path)))
        result["lines_cut"] += len(cut)
        result["files"] += 1
        result["files_renamed"] += renamed
        result["lines"] += len(expected)
        result["lines_agree"] += agree
        result["lines_differ"] += len(differing)
        result["lines_differ_explained"] += explained
        if problems:
            result["malformed"] += 1
        if got == expected and not problems:
            result["exact"] += 1
        else:
            if not differing or explained == len(differing):
                result["explained_files"] += 0 if problems else 1
            result["mismatches"].append({
                "path": path, "lines": len(expected), "agree": agree, "renamed_in_history": renamed,
                "differ": len(differing), "differ_explained": explained, "problems": problems,
                "first_differences": [(n, expected[n], got.get(n)) for n in sorted(expected)
                                      if got.get(n) != expected[n]][:3]})
    report["blame"][repo.id] = result


# ---- further checks: filters, old trees, read, ranges, pickaxe, map ----

def tally(result, name, ok, detail):
    part = result.setdefault(name, {"asked": 0, "exact": 0, "mismatches": []})
    part["asked"] += 1
    if ok:
        part["exact"] += 1
    else:
        part["mismatches"].append(detail)


def hit_set(hits):
    return {(h["loc"]["path"], h["loc"]["lines"][0]) for h in hits}


def diff_detail(args, expected, got):
    return {"args": args, "expected": len(expected), "returned": len(got),
            "missing": sorted(expected - got)[:5], "extra": sorted(got - expected)[:5]}


def histogram_touches(repo, commit, literal, path=None):
    """Whether git's histogram patch of `commit` against its first parent adds or removes
    a line that holds `literal`, in the whole commit or under `path`."""
    parents = git(repo.mirror, "log", "-1", "--format=%P", commit).split()
    base = [parents[0], commit] if parents else ["--root", commit]
    out = git(repo.mirror, "--literal-pathspecs", "diff-tree", "-p", "-r", "--no-renames",
              "--diff-algorithm=histogram", "--no-commit-id", *(base + (["--", path] if path else [])))
    return any(l[:1] in "+-" and not l.startswith(("+++ ", "--- ")) and literal in l for l in out.split("\n"))


def tally_pickaxe(server, repo, result, name, args, expected, literal, path):
    commits, _ = mcp.paged(server, "history", args, "commits")
    got = [c["loc"]["commit"] for c in commits]
    # `git log -G` diffs with git's default algorithm whatever --diff-algorithm says
    # (git 2.39), and exograph with histogram. A line that moved inside a file is
    # context under one and removed and added under the other. A commit only one of
    # the two lists is explained when git's own histogram patch settles it
    # exograph's way.
    differing = set(got) ^ set(expected)
    explained = [c for c in differing if histogram_touches(repo, c, literal, path) == (c in set(got))]
    if got != expected and len(explained) == len(differing) and \
            [c for c in got if c not in differing] == [c for c in expected if c not in differing]:
        tally(result, name + ", differing only by diff algorithm", True, None)
    else:
        tally(result, name, got == expected,
              {"args": args, "expected": len(expected), "returned": len(got),
               "missing": [c for c in expected if c not in set(got)][:3],
               "extra": [c for c in got if c not in set(expected)][:3]})


def check_more(server, repo, report, old_commit):
    files, _ = repo.files()
    rng = random.Random("more:" + repo.id + ":" + repo.head)
    result = {}
    small = [("literal", False, "medium token"), ("literal", True, "token, case-sensitive"),
             ("regex", True, r"\bT\b"), ("words", False, "two words")]

    # search, detailed: the text of a hit is the line, verbatim
    for q, mode, cs, kind, expected in generate_queries(repo, files, rng, small):
        args = {"query": q, "mode": mode, "case_sensitive": cs, "scope": ["code"], "repo": [repo.id],
                "limit": 200, "verbosity": "detailed"}
        hits, _ = mcp.paged(server, "search", args, "hits")
        wrong = [h["loc"] for h in hits
                 if h.get("text") != [files.get(h["loc"]["path"], [])[h["loc"]["lines"][0] - 1]]]
        tally(result, "search text verbatim", not wrong and hit_set(hits) == expected,
              {"args": args, "wrong_text": wrong[:3], "expected": len(expected), "returned": len(hits)})

    # search with a path filter, and counted per path
    dirs = sorted({os.path.dirname(p) for p in files if "/" in p and not (set(p) & GLOB_CHARS)})
    for q, mode, cs, kind, expected in generate_queries(repo, files, rng, small[:3]):
        if not dirs:
            break
        d = rng.choice(dirs)
        args = {"query": q, "mode": mode, "case_sensitive": cs, "scope": ["code"], "repo": [repo.id],
                "path": d, "limit": 200}
        hits, _ = mcp.paged(server, "search", args, "hits")
        under = {(p, n) for p, n in expected if p.startswith(d + "/")}
        tally(result, "search path filter", hit_set(hits) == under, diff_detail(args, under, hit_set(hits)))
        args = {"query": q, "mode": mode, "case_sensitive": cs, "scope": ["code"], "repo": [repo.id],
                "group_by": "path", "limit": 200}
        groups, _ = mcp.paged(server, "search", args, "groups")
        counts = {}
        for p, _n in expected:
            counts[p] = counts.get(p, 0) + 1
        got = {g["key"]: g["count"] for g in groups}
        tally(result, "search group_by path", got == counts,
              {"args": args, "expected_groups": len(counts), "returned_groups": len(got)})

    # search in the tree of an old commit, which the index does not hold
    old = Repo(repo.root, repo.id, old_commit)
    old_files, _ = old.files()
    for q, mode, cs, kind, expected in generate_queries(old, old_files, rng, small):
        args = {"query": q, "mode": mode, "case_sensitive": cs, "scope": ["code"], "repo": [repo.id],
                "as_of": old.head, "limit": 200}
        hits, _ = mcp.paged(server, "search", args, "hits")
        at_old = all(h["loc"]["commit"] == old.head for h in hits)
        tally(result, "search as_of an old commit", at_old and hit_set(hits) == expected,
              diff_detail(args, expected, hit_set(hits)))

    # read: a file paged to its end is the file
    readable = sorted(p for p in files if not (set(p) & GLOB_CHARS))
    for path in rng.sample(readable, min(6, len(readable))):
        want = git(repo.mirror, "cat-file", "blob", "%s:%s" % (repo.head, path), text=False).decode("utf-8")
        args, text, pages = {"repo": repo.id, "path": path, "max_lines": 500}, "", 0
        while True:
            ok, body, _ = server.call("read", args)
            pages += 1
            if not ok:
                text = None
                break
            text += body["text"]
            if not body["truncated"]:
                break
            args = {"repo": repo.id, "path": path, "max_lines": 500, "lines": body["next"]}
        tally(result, "read a whole file", text == want,
              {"path": path, "pages": pages, "bytes": len(want), "returned": None if text is None else len(text)})

    # history: a date range on the first-parent chain, with and without a path
    chain = [l.split() for l in git(repo.mirror, "log", "--first-parent", "--format=%H %ct", repo.head).split("\n") if l]
    chain = [(c, int(t)) for c, t in chain]
    day = lambda t: time.strftime("%Y-%m-%d", time.gmtime(t))
    for with_path in (False, True):
        a, b = sorted(rng.sample(range(len(chain)), 2))
        since, until = day(chain[b][1]), day(chain[a][1])
        if since > until:
            since, until = until, since
        start = time.mktime(time.strptime(since + " UTC", "%Y-%m-%d %Z")) - time.timezone
        end = time.mktime(time.strptime(until + " UTC", "%Y-%m-%d %Z")) - time.timezone + 86399
        first = next((i for i, (_, t) in enumerate(chain) if t <= end), len(chain))
        last = next((i for i, (_, t) in enumerate(chain) if t < start), len(chain))
        expected = [c for c, _ in chain[first:last]]
        args = {"op": "log", "repo": [repo.id], "since": since, "until": until, "limit": 200}
        if with_path and dirs:
            # Given a path the default is `first_parent: false` (contract 7.8 row 57):
            # the commits the upper bound reaches and the lower bound does not, where
            # each bound is the commit its date resolves to on the first-parent chain.
            args["path"] = rng.choice(dirs)
            if first == len(chain):
                expected = []
            else:
                bounds = [chain[first][0]] + (["^" + chain[last][0]] if last < len(chain) else [])
                within = set(git(repo.mirror, "rev-list", *bounds).split())
                expected = repo.changed_path(args["path"], within)
        commits, _ = mcp.paged(server, "history", args, "commits")
        got = [c["loc"]["commit"] for c in commits]
        tally(result, "log in a date range", got == expected,
              {"args": args, "expected": len(expected), "returned": len(got),
               "missing": [c for c in expected if c not in set(got)][:3],
               "extra": [c for c in got if c not in set(expected)][:3]})

    # history: every non-merge commit, by committer time and then id
    rows = [l.split() for l in git(repo.mirror, "log", "--no-merges", "--format=%H %ct", repo.head).split("\n") if l]
    expected = [c for c, _ in sorted(rows, key=lambda r: (-int(r[1]), r[0]))]
    args = {"op": "log", "repo": [repo.id], "first_parent": False, "limit": 200}
    commits, _ = mcp.paged(server, "history", args, "commits")
    got = [c["loc"]["commit"] for c in commits]
    tally(result, "log of every non-merge commit", got == expected,
          {"args": args, "expected": len(expected), "returned": len(got), "same_set": set(got) == set(expected)})

    # history: activity by month, on the first-parent chain
    months = {}
    for _, t in chain:
        key = time.strftime("%Y-%m", time.gmtime(t))
        months[key] = months.get(key, 0) + 1
    groups, _ = mcp.paged(server, "history", {"op": "activity", "repo": [repo.id], "group_by": "month",
                                               "limit": 200}, "groups")
    got = {g["key"]: g["commits"] for g in groups}
    tally(result, "activity by month", got == months,
          {"expected_months": len(months), "returned_months": len(got),
           "differs": sorted(k for k in set(months) | set(got) if months.get(k) != got.get(k))[:5]})

    # history: pickaxe against `git log -G`, on the first-parent chain and, given a path,
    # over every non-merge commit (the default of contract 7.8 row 57)
    for q, mode, cs, kind, where in generate_queries(repo, files, rng, [("literal", True, "medium token")] * 3):
        # Without rename detection, as contract 6.4 has it: a renamed file is a delete
        # and an add, so every line of it was removed and added by that commit.
        expected = git(repo.mirror, "log", "--first-parent", "--no-renames", "--format=%H",
                       "-G" + re.escape(q), repo.head).split()
        args = {"op": "pickaxe", "repo": [repo.id], "query": q, "limit": 200}
        tally_pickaxe(server, repo, result, "pickaxe", args, expected, q, None)
        # One file that holds the token today. `git log -G` shows no merge, and neither
        # does pickaxe; the order is committer time descending, then commit id.
        path = sorted(p for p, _ in where if not (set(p) & GLOB_CHARS))[:1]
        if path:
            rows = [l.split() for l in git(
                repo.mirror, "--literal-pathspecs", "log", "--full-history", "--no-merges", "--no-renames",
                "--format=%H %ct", "-G" + re.escape(q), repo.head, "--", path[0]).split("\n") if l]
            expected = [c for c, _ in sorted(rows, key=lambda r: (-int(r[1]), r[0]))]
            args = {"op": "pickaxe", "repo": [repo.id], "query": q, "path": path[0], "limit": 200}
            tally_pickaxe(server, repo, result, "pickaxe with a path", args, expected, q, path[0])

    # a commit's changed files against `git diff-tree`
    for commit, _ in rng.sample(chain, min(5, len(chain))):
        parents = git(repo.mirror, "log", "-1", "--format=%P", commit).split()
        base = [parents[0], commit] if parents else ["--root", commit]
        status = {}
        out = git(repo.mirror, "diff-tree", "-r", "--no-renames", "--name-status", "-z", "--no-commit-id",
                  *base, text=False).split(b"\0")
        for i in range(0, len(out) - 1, 2):
            status[out[i + 1].decode("utf-8", "replace")] = out[i].decode()
        ok, body, _ = server.call("read", {"repo": repo.id, "commit": commit, "max_lines": 1,
                                           "verbosity": "detailed"})
        got = {f["path"]: f["status"] for f in body.get("commit", {}).get("files", [])} if ok else None
        tally(result, "files of a commit", got == status,
              {"commit": commit, "expected": len(status), "returned": None if got is None else len(got),
               "error": None if ok else body})

    # map: the children of the repository, with their file counts and sizes
    want = {}
    for mode, kind, oid, size, raw in repo.entries:
        if kind != "blob" or not _utf8(raw):
            continue
        path = raw.decode("utf-8")
        top = path.split("/", 1)[0]
        node = want.setdefault(top, {"kind": "dir" if "/" in path else "file", "files": 0, "bytes": 0})
        node["files"] += 1
        node["bytes"] += size
    ok, body, _ = server.call("map", {"node": repo.id, "budget_tokens": 20000})
    got = {c["node"][len(repo.id) + 1:]: {"kind": c["kind"], "files": c["files"], "bytes": c["bytes"]}
           for c in body.get("children", [])} if ok else None
    tally(result, "map of the repository", ok and not body["truncated"] and got == want,
          {"expected_children": len(want), "returned": None if got is None else len(got),
           "differs": sorted(k for k in set(want) | set(got or {}) if want.get(k) != (got or {}).get(k))[:5]})
    report["more"][repo.id] = result


# ---- links ----

def cargo_manifest(text):
    """(package name or None, required package names) of a Cargo.toml, by a line reader
    that knows sections, `name = "..."`, `dep = ...` and `package = "..."`."""
    section, name, requires = "", None, set()
    dep_table = re.compile(r"^(workspace\.)?((dev-|build-)?dependencies)$|^target\..*\.((dev-|build-)?dependencies)$")
    dep_inline = re.compile(r"^((workspace\.)?(dev-|build-)?dependencies|target\..*\.(dev-|build-)?dependencies)\.(.+)$")
    current = None    # a [dependencies.foo] table
    for raw in text.split("\n"):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^\[+([^\]]+)\]+", line)
        if m:
            section = m.group(1).strip()
            sub = dep_inline.match(section)
            current = sub.group(5).strip().strip('"') if sub else None
            if current:
                requires.add(current)
            continue
        m = re.match(r'^("?[A-Za-z0-9_.-]+"?)\s*=\s*(.*)$', line)
        if not m:
            continue
        key, value = m.group(1).strip('"'), m.group(2)
        if section == "package" and key == "name":
            name = value.split("#")[0].strip().strip('"')
        elif dep_table.match(section):
            renamed = re.search(r'package\s*=\s*"([^"]+)"', value)
            requires.add(renamed.group(1) if renamed else key)
        elif current and key == "package":
            requires.discard(current)
            requires.add(value.split("#")[0].strip().strip('"'))
    return name, requires


def go_manifest(text):
    name, requires, block = None, set(), False
    for raw in text.split("\n"):
        line = raw.split("//")[0].strip()
        if line.startswith("module "):
            name = line.split()[1].strip('"')
        elif line.startswith("require ("):
            block = True
        elif block and line == ")":
            block = False
        elif block and line:
            requires.add(line.split()[0].strip('"'))
        elif line.startswith("require "):
            requires.add(line.split()[1].strip('"'))
    return name, requires


def npm_manifest(text):
    data = json.loads(text)
    requires = set()
    for key in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
        requires.update((data.get(key) or {}).keys())
    return data.get("name"), requires


def maven_manifest(text):
    root = ET.fromstring(text)
    ns = root.tag[:root.tag.index("}") + 1] if root.tag.startswith("{") else ""

    def child(node, name):
        found = node.find(ns + name)
        return found.text.strip() if found is not None and found.text else None

    parent = root.find(ns + "parent")
    group = child(root, "groupId") or (child(parent, "groupId") if parent is not None else None)
    artifact = child(root, "artifactId")
    requires = set()
    deps = root.find(ns + "dependencies")
    for dep in (deps if deps is not None else []):
        g, a = child(dep, "groupId"), child(dep, "artifactId")
        if g and a:
            requires.add("%s:%s" % (g, a))
    return ("%s:%s" % (group, artifact) if group and artifact else None), requires


def pyproject_manifest(text):
    name = None
    m = re.search(r'^\[project\]\s*$(.*?)(^\[|\Z)', text, re.S | re.M)
    if m:
        n = re.search(r'^name\s*=\s*"([^"]+)"', m.group(1), re.M)
        name = n.group(1) if n else None
    requires = set()
    for dep in re.findall(r'^\s*"([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:[<>=!~;\[ ].*)?",?\s*$', text, re.M):
        requires.add(dep)
    return name, requires


READERS = [
    ("cargo", lambda p: os.path.basename(p) == "Cargo.toml", cargo_manifest),
    ("go", lambda p: os.path.basename(p) == "go.mod", go_manifest),
    ("npm", lambda p: os.path.basename(p) == "package.json", npm_manifest),
    ("maven", lambda p: os.path.basename(p) == "pom.xml", maven_manifest),
    ("pypi", lambda p: os.path.basename(p) == "pyproject.toml", pyproject_manifest),
]


def normal(ecosystem, name):
    if ecosystem == "cargo":
        return name.replace("_", "-")
    if ecosystem == "pypi":
        return re.sub(r"[-_.]+", "-", name).lower()
    return name


def check_links(server, repos, report):
    provides, requires, unreadable = {}, [], []
    for repo in repos:
        files, _ = repo.files()
        for path, lines in sorted(files.items()):
            for ecosystem, is_manifest, reader in READERS:
                if not is_manifest(path):
                    continue
                try:
                    name, needs = reader("\n".join(lines))
                except Exception as e:  # a manifest this simple reader cannot read
                    unreadable.append("%s/%s: %s" % (repo.id, path, e))
                    continue
                if name:
                    provides.setdefault((ecosystem, normal(ecosystem, name)), set()).add(repo.id)
                requires += [(repo.id, path, ecosystem, normal(ecosystem, n)) for n in needs]
    expected = set()
    for consumer, path, ecosystem, name in requires:
        providers = provides.get((ecosystem, name), set())
        if consumer in providers:
            continue    # a repository that provides the package itself gets no edge
        for provider in providers:
            expected.add((consumer, path, name, provider))
    got_out, got_in = set(), set()
    for repo in repos:
        for direction, bucket in (("out", got_out), ("in", got_in)):
            edges, _ = mcp.paged(server, "links", {"repo": repo.id, "direction": direction,
                                                   "kind": ["package"], "limit": 200}, "edges")
            for e in edges:
                eco = "cargo" if e["from"]["path"].endswith("Cargo.toml") else \
                      "pypi" if e["from"]["path"].endswith("pyproject.toml") else ""
                bucket.add((e["from"]["repo"], e["from"]["path"], normal(eco, e["name"]), e["to"]["repo"]))
                if e["label"] != {"provenance": "extracted", "resolver": "manifest", "tier": 1}:
                    report["links"].setdefault("label_problems", []).append(e)
    report["links"].update({
        "manifests_read": len({(r, p) for r, p, _, _ in requires}),
        "packages_provided": len(provides), "requirements": len(requires),
        "expected_edges": len(expected), "returned_out": len(got_out), "returned_in": len(got_in),
        "exact_out": got_out == expected, "exact_in": got_in == expected,
        "missing": sorted(expected - got_out), "extra": sorted(got_out - expected),
        "in_differs_from_out": sorted(got_in ^ got_out), "unreadable_manifests": unreadable,
        "edges": sorted(expected),
    })


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("root")
    parser.add_argument("--binary", default=BINARY)
    parser.add_argument("--only", default="search,log,blame,links,more")
    parser.add_argument("--repo")
    parser.add_argument("--out")
    args = parser.parse_args()
    root = os.path.abspath(args.root)
    only = set(args.only.split(","))

    # The caller is the session's (eval/setup_root.py), and every answer is checked
    # against the contract's shapes as it comes in.
    server = mcp.Server(args.binary, root, caller=setup_root.CALLER, check_shapes=True)
    server.handshake()
    ok, status, _ = server.call("status", {"verbosity": "detailed"})
    repos = [Repo(root, r["repo"]) for r in status["repos"]]
    for repo, row in zip(repos, status["repos"]):
        if row.get("indexed") != repo.head:
            sys.exit("%s: the index is at %s and the mirror at %s; sync first" % (repo.id, row.get("indexed"), repo.head))
    report = {"search": {}, "log": {}, "blame": {}, "links": {}, "more": {}}
    OLD = setup_root.OLD
    for repo in repos:
        if args.repo and repo.id != args.repo:
            continue
        if "search" in only:
            check_search(server, repo, report)
            r = report["search"][repo.id]
            print("search %-36s %d/%d exact (git grep %d/%d), %d expected lines" % (
                repo.id, r["exact"], r["queries"], r["git_grep_exact"], r["git_grep_compared"], r["expected_lines"]))
        if "log" in only:
            check_log(server, repo, report)
            r = report["log"][repo.id]
            print("log    %-36s %d/%d exact, %d commits; first_parent: true %d/%d exact, %d commits; "
                  "same set as plain git log in %d/%d" % (
                      repo.id, r["exact"], r["paths"], r["commits_expected"], r["first_parent_exact"],
                      r["paths"], r["first_parent_commits_expected"], r["same_set_as_plain_git_log"],
                      r["paths"]))
        if "blame" in only:
            check_blame(server, repo, report)
            r = report["blame"][repo.id]
            print("blame  %-36s %d/%d files exact, %d/%d lines agree; of %d that differ %d are explained; "
                  "%d files renamed in their history; %d lines in spans the blame cut" % (
                      repo.id, r["exact"], r["files"], r["lines_agree"], r["lines"], r["lines_differ"],
                      r["lines_differ_explained"], r["files_renamed"], r["lines_cut"]))
        if "more" in only:
            check_more(server, repo, report, OLD[repo.id])
            print("more   %-36s %s" % (repo.id, ", ".join(
                "%s %d/%d" % (name, part["exact"], part["asked"])
                for name, part in sorted(report["more"][repo.id].items()))))
    if "links" in only and not args.repo:
        check_links(server, repos, report)
        r = report["links"]
        print("links  %d expected package edges from %d manifests; out exact: %s, in exact: %s" % (
            r["expected_edges"], r["manifests_read"], r["exact_out"], r["exact_in"]))
    calls = server.calls
    status_code = server.close()

    totals = {}
    mismatches = explained_answers = 0
    sums = {"search": ("git_grep_compared", "git_grep_exact", "expected_lines", "returned_lines"),
            "log": ("commits_expected", "merges_expected", "same_set_as_plain_git_log",
                    "commits_plain_git_log_prunes", "first_parent_exact", "first_parent_commits_expected"),
            "blame": ("explained_files", "malformed", "files_renamed", "lines", "lines_agree",
                      "lines_differ", "lines_differ_explained", "lines_cut")}
    for part in ("search", "log", "blame"):
        rows = report[part].values()
        unit = {"search": "queries", "log": "paths", "blame": "files"}[part]
        totals[part] = {"asked": sum(r[unit] for r in rows), "exact": sum(r["exact"] for r in rows)}
        for key in sums[part]:
            totals[part][key] = sum(r[key] for r in rows)
        for repo_id, r in report[part].items():
            for m in r["mismatches"]:
                explained = part == "blame" and not m["problems"] and m["differ"] == m["differ_explained"]
                explained_answers += explained
                mismatches += not explained
                print("%s %s %s %s" % ("EXPLAINED" if explained else "MISMATCH", part, repo_id,
                                       json.dumps(m)[:600]))
    if report["links"]:
        for key in ("missing", "extra", "in_differs_from_out", "unreadable_manifests", "label_problems"):
            for item in report["links"].get(key, []):
                mismatches += 1
                print("MISMATCH links %s %s" % (key, json.dumps(item)[:600]))
    more = {}
    for repo_id, parts in report["more"].items():
        for name, part in parts.items():
            total = more.setdefault(name, {"asked": 0, "exact": 0})
            total["asked"] += part["asked"]
            total["exact"] += part["exact"]
            if name.endswith(", differing only by diff algorithm"):
                explained_answers += part["exact"]
            for m in part["mismatches"]:
                mismatches += 1
                print("MISMATCH %s %s %s" % (name, repo_id, json.dumps(m)[:700]))
    totals["more"] = more
    for violation in server.violations[:50]:
        print("SHAPE " + violation)
    if status_code != 0:
        mismatches += 1
        print("MISMATCH the server exited with status %r" % status_code)
    totals["calls"] = calls
    totals["shape_violations"] = len(server.violations)
    totals["explained"] = explained_answers
    totals["mismatches"] = mismatches
    report["totals"] = totals
    report["shape_violations"] = server.violations
    print(json.dumps(totals))
    if args.out:
        with open(args.out, "w") as f:
            json.dump(report, f, indent=1, sort_keys=True)
    failed = mismatches or server.violations
    print("%s: %d calls, %d answers differ from git and are explained, %d mismatches, "
          "%d answers break a contract shape" % (
              "FAIL" if failed else "PASS", calls, explained_answers, mismatches, len(server.violations)))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
