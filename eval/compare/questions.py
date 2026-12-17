#!/usr/bin/env python3
"""Builds the question set, with answers taken from git and from facts.py.

    python3 eval/compare/questions.py <corpus dir> > questions.json
    python3 eval/compare/questions.py <corpus dir> --set2 <org dir> > questions.json
    python3 eval/compare/questions.py <corpus3 dir> --set3 <org dir> > questions.json

The first is the 30-question set of stage 3. The second is set 2: the same twelve code
and history questions, forty more (`more_code_questions`), and the organisational
questions that orggen.py wrote into <org dir>. The third is set 3: orggen3.py's questions
and code3.py's, over the seventeen repositories of corpus 3.

Python standard library only. No answer comes from any tool under test: code and history
answers are computed here with system git and grep over the checkouts, and the
organisational answers are the planted facts.
"""
import json, os, re, subprocess, sys
from facts import QUESTIONS as ORG

C = os.path.abspath(sys.argv[1])
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
REPOS = ["memchr", "aho-corasick", "click", "pflag", "cobra", "ky", "gson", "cJSON"]

def git(repo, *args):
    return subprocess.run(["git", "-C", os.path.join(C, repo)] + list(args), check=True,
                          capture_output=True, text=True).stdout.strip()

def files_with(repo, pattern, glob, skip=None):
    out = []
    for name in git(repo, "ls-files", glob).splitlines():
        if skip and re.search(skip, name):
            continue
        with open(os.path.join(C, repo, name), errors="replace") as f:
            if re.search(pattern, f.read(), re.M):
                out.append(repo + "/" + name)
    return sorted(out)

def manifest_dependents(pattern, manifest, exclude):
    out = []
    for r in REPOS:
        p = os.path.join(C, r, manifest)
        if r != exclude and os.path.exists(p) and re.search(pattern, open(p).read(), re.M):
            out.append(r)
    return out

def line_of(repo, path, needle):
    for i, line in enumerate(open(os.path.join(C, repo, path), errors="replace"), 1):
        if needle in line:
            return i
    raise SystemExit("needle not found: " + needle)

def blame_author(repo, path, needle):
    n = line_of(repo, path, needle)
    out = git(repo, "blame", "-L", "%d,%d" % (n, n), "--line-porcelain", path)
    return [l[7:] for l in out.splitlines() if l.startswith("author ")][0]

KY_COMMIT = "d9ddb03b444cbb6c10601003ede9269f3885a665"
gone = sorted(set(l for l in git("cobra", "ls-tree", "--name-only", "v1.0.0").splitlines() if l.endswith(".go"))
              - set(l for l in git("cobra", "ls-tree", "--name-only", "HEAD").splitlines() if l.endswith(".go")))

PATHS = "Answer with paths written as <repository>/<path inside it>."
qs = [
    {"id": "c1", "class": "code", "q": "Which file defines the C function cJSON_Parse? " + PATHS,
     "answer": files_with("cJSON", r"^CJSON_PUBLIC\(cJSON \*\) cJSON_Parse\(const char", "*.c"), "kind": "path"},
    {"id": "c2", "class": "code-cross-repo", "q": "Which of the repositories, other than pflag itself, declare a dependency on github.com/spf13/pflag in their manifest? Answer with repository names.",
     "answer": manifest_dependents(r"spf13/pflag", "go.mod", "pflag")},
    {"id": "c3", "class": "code-cross-repo", "q": "Which non-test Go files in the cobra repository call pflag's NewFlagSet function? " + PATHS,
     "answer": files_with("cobra", r"\bNewFlagSet\(", "*.go", skip=r"_test\.go$"), "kind": "path"},
    {"id": "c4", "class": "code", "q": "Which file in the click repository defines the class Group? " + PATHS,
     "answer": files_with("click", r"^class Group\(", "src/*.py"), "kind": "path"},
    {"id": "c5", "class": "code-cross-repo", "q": "Which of the repositories, other than memchr itself, declare a dependency on the memchr crate in their Cargo.toml? Answer with repository names.",
     "answer": manifest_dependents(r"^memchr\s*=|^\[dependencies\.memchr\]", "Cargo.toml", "memchr")},
    {"id": "c6", "class": "code", "q": "Which file in the gson repository defines the public class JsonParser? " + PATHS,
     "answer": files_with("gson", r"public final class JsonParser\b|public class JsonParser\b", "*JsonParser.java"), "kind": "path"},
    {"id": "h1", "class": "history", "q": "Who is the author of the most recent commit that changed command.go in the cobra repository? Answer with the author name as git records it.",
     "answer": [git("cobra", "log", "-1", "--format=%an", "--", "command.go")]},
    {"id": "h2", "class": "history", "q": "What is the commit id of the most recent commit that changed flag.go in the pflag repository? Answer with the commit hash (at least 10 hex characters).",
     "answer": [git("pflag", "log", "-1", "--format=%H", "--", "flag.go")], "kind": "sha"},
    {"id": "h3", "class": "history", "q": "Which files did commit %s in the ky repository change? %s" % (KY_COMMIT[:12], PATHS),
     "answer": sorted("ky/" + l for l in git("ky", "show", "--name-only", "--format=", KY_COMMIT).splitlines() if l), "kind": "path"},
    {"id": "h4", "class": "history", "q": "Which commit in the cJSON repository first introduced the identifier cJSON_ParseWithLength? Answer with the commit hash (at least 10 hex characters).",
     "answer": [git("cJSON", "log", "-ScJSON_ParseWithLength", "--reverse", "--format=%H").splitlines()[0]], "kind": "sha"},
    {"id": "h5", "class": "history-past-state", "q": "Which .go files at the top level of the cobra repository existed at tag v1.0.0 and no longer exist at the current head? " + PATHS,
     "answer": ["cobra/" + g for g in gone], "kind": "path"},
    {"id": "h6", "class": "history", "q": "In cobra's command.go at the current head, who is the author of the commit that last changed the line that declares `func (c *Command) ExecuteC() (cmd *Command, err error) {`? Answer with the author name as git records it.",
     "answer": [blame_author("cobra", "command.go", "func (c *Command) ExecuteC() (cmd *Command, err error) {")]},
]
for q in qs:
    q["as"] = "alice"
    assert q["answer"], q["id"]
heads = {r: git(r, "rev-parse", "HEAD") for r in REPOS}


# ---- set 2: forty more code and history questions, and the generated organisation ----

# Source files per repository, as orggen.SYMBOLS reads them, and where tests live.
SOURCE = {"memchr": r"^src/.*\.rs$", "aho-corasick": r"^src/.*\.rs$", "click": r"^src/click/.*\.py$",
          "pflag": r"^[^/]+\.go$", "cobra": r"^[^/]+\.go$", "ky": r"^source/.*\.ts$",
          "gson": r"^gson/src/main/java/.*\.java$", "cJSON": r"^[^/]+\.[ch]$"}
NOT_TEST = r"(^|/)tests?/|_test\.go$|\.test\.ts$|(^|/)test_|(^|/)tests?\.\w+$"


def is_ancestor(repo, a, b):
    return subprocess.run(["git", "-C", os.path.join(C, repo), "merge-base", "--is-ancestor", a, b]).returncode == 0


def more_code_questions(org_dir):
    """About forty questions over all eight repositories, every answer from system git or
    from the files at the heads. A candidate whose answer is not unique is dropped."""
    import random
    from orggen import Corpus
    corpus = Corpus(C)
    rng = random.Random(20261204)
    taken = set()
    if org_dir:  # symbols already used by the organisation's tickets are left to fact-code questions
        for s in json.load(open(os.path.join(org_dir, "org.json")))["slots"]:
            if s.get("symbol"):
                taken.add((s["repo"], s["symbol"]))
    out = []

    def add(cls, q, answer, kind=None):
        assert answer and all(answer), q
        item = {"id": "k%02d" % (len(out) + 1), "class": cls, "q": q, "answer": answer}
        if kind:
            item["kind"] = kind
        out.append(item)

    def sources(repo):
        return [f for f in corpus.files(repo) if re.search(SOURCE[repo], f) and not re.search(NOT_TEST, f)]

    symbols = dict((r, [x for x in corpus.symbols(r) if (r, x[0]) not in taken]) for r in REPOS)
    # where a definition lives: one per repository
    for r in REPOS:
        name, path, word = rng.choice(symbols[r])
        symbols[r] = [x for x in symbols[r] if x[0] != name]
        add("code", "Which file in the %s repository defines the %s %s? %s" % (r, word, name, PATHS), [r + "/" + path], "path")
    # callers: four repositories whose definitions are functions
    n = 0
    for r in rng.sample([r for r in REPOS if r not in ("gson", "ky")], 6):
        cands = [x for x in symbols[r] if 1 <= len(corpus.callers(r, x[0], x[1])) <= 6]
        if not cands or n >= 4:
            continue
        name, path, word = rng.choice(cands)
        symbols[r] = [x for x in symbols[r] if x[0] != name]
        add("code", "Which files of the %s repository, other than the one defining it and leaving out tests, examples, benchmarks, documentation and C header files, call the function %s? %s"
            % (r, name, PATHS), corpus.callers(r, name, path), "path")
        n += 1
    # cross-repository: required versions and the files that use the other library
    add("code-cross-repo", "Which version of github.com/spf13/pflag does cobra's go.mod require at the current head? Answer with the version as written in go.mod.",
        [re.search(r"github\.com/spf13/pflag (v[\w.\-]+)", corpus.text("cobra", "go.mod")).group(1)])
    add("code-cross-repo", "Which version of the memchr crate does aho-corasick's Cargo.toml require at the current head? Answer with the version string as written there.",
        [re.search(r'^memchr = \{ version = "([^"]+)"', corpus.text("aho-corasick", "Cargo.toml"), re.M).group(1)])
    users = sorted("cobra/" + f for f in sources("cobra") if '"github.com/spf13/pflag"' in corpus.text("cobra", f))
    add("code-cross-repo", "Which non-test Go files at the top level of the cobra repository import github.com/spf13/pflag? " + PATHS, users, "path")
    # the last author, and the last commit, of a path
    for r in REPOS:
        path = rng.choice(sorted(sources(r)))
        add("history", "Who is the author of the most recent commit that changed %s in the %s repository? Answer with the author name as git records it." % (path, r),
            [git(r, "log", "-1", "--format=%an", "--", path)])
    for r in rng.sample(REPOS, 4):
        path = rng.choice(sorted(sources(r)))
        add("history", "What is the commit id of the most recent commit that changed %s in the %s repository? Answer with the commit hash (at least 10 hex characters)." % (path, r),
            [git(r, "log", "-1", "--format=%H", "--", path)], "sha")
    # the files a commit changed
    for r in rng.sample(REPOS, 4):
        commits = git(r, "rev-list", "--no-merges", "--max-count=400", "HEAD").splitlines()
        for _ in range(50):
            h = rng.choice(commits)
            files = [l for l in git(r, "show", "--name-only", "--format=", h).splitlines() if l]
            if 2 <= len(files) <= 5:
                break
        add("history", "Which files did commit %s in the %s repository change? %s" % (h[:12], r, PATHS), sorted(r + "/" + f for f in files), "path")
    # the commit that first introduced an identifier: kept only if that commit is an
    # ancestor of every other commit that changed the identifier's count
    n = 0
    for r in rng.sample(REPOS, 8):
        if n >= 4:
            break
        for name, path, word in rng.sample(symbols[r], len(symbols[r])):
            hits = git(r, "log", "-S" + name, "--reverse", "--format=%H").splitlines()
            if hits and all(is_ancestor(r, hits[0], h) for h in hits[1:]):
                add("history", "Which commit in the %s repository first introduced the identifier %s? Answer with the commit hash (at least 10 hex characters)." % (r, name), [hits[0]], "sha")
                symbols[r] = [x for x in symbols[r] if x[0] != name]
                n += 1
                break
    # files that existed at a tag and are gone at the head, or are new since the tag
    n = 0
    for r in rng.sample(REPOS, 8):
        if n >= 4:
            break
        tags = [t for t in git(r, "tag", "--sort=creatordate").splitlines() if not re.search(r"rc|-0$|beta|alpha", t)]
        head = set(f for f in corpus.files(r) if re.search(SOURCE[r], f) and not re.search(NOT_TEST, f))
        for t in rng.sample(tags, len(tags)):
            then = set(f for f in git(r, "ls-tree", "-r", "--name-only", t).splitlines() if re.search(SOURCE[r], f) and not re.search(NOT_TEST, f))
            gone, new = sorted(then - head), sorted(head - then)
            if n % 2 == 0 and 1 <= len(gone) <= 8:
                add("history-past-state", "Which non-test source files of the %s repository (%s) existed at tag %s and no longer exist at the current head? %s"
                    % (r, SOURCE_WORDS[r], t, PATHS), [r + "/" + f for f in gone], "path")
                n += 1
                break
            if n % 2 == 1 and 1 <= len(new) <= 8:
                add("history-past-state", "Which non-test source files of the %s repository (%s) exist at the current head but did not exist at tag %s? %s"
                    % (r, SOURCE_WORDS[r], t, PATHS), [r + "/" + f for f in new], "path")
                n += 1
                break
    # blame: the line must occur once in its file
    for r in rng.sample(REPOS, 4):
        for _ in range(100):
            path = rng.choice(sorted(sources(r)))
            lines = corpus.text(r, path).split("\n")
            cands = [l for l in lines if 30 <= len(l.strip()) <= 100 and "`" not in l and re.search(r"\w+\(", l) and lines.count(l) == 1]
            if cands:
                break
        line = rng.choice(cands)
        n_line = lines.index(line) + 1
        out_b = git(r, "blame", "-L", "%d,%d" % (n_line, n_line), "--line-porcelain", path)
        who = [l[7:] for l in out_b.splitlines() if l.startswith("author ")][0]
        add("history", "In %s of the %s repository at the current head, who is the author of the commit that last changed the line `%s`? Answer with the author name as git records it."
            % (path, r, line.strip()), [who])
    for q in out:
        q["as"] = "alice"
    return out


SOURCE_WORDS = {"memchr": "Rust files under src/", "aho-corasick": "Rust files under src/",
                "click": "Python files under src/click/", "pflag": "Go files at the top level",
                "cobra": "Go files at the top level", "ky": "TypeScript files under source/",
                "gson": "Java files under gson/src/main/java/", "cJSON": ".c and .h files at the top level"}

if "--set2" in sys.argv:
    # set 2: the twelve code and history questions above, forty more, and the
    # organisation generated by orggen.py into <org dir>
    org_dir = sys.argv[sys.argv.index("--set2") + 1]
    org_q = json.load(open(os.path.join(org_dir, "org-questions.json")))
    assert org_q["heads"] == heads, "the corpus heads differ from those orggen.py saw"
    code_qs = qs + more_code_questions(org_dir)
    # Code and history questions are asked by a member of the generated organisation:
    # "alice" belongs to set 1, and a system with access control rightly refuses her.
    asker = sorted(json.load(open(os.path.join(org_dir, "org.json")))["org"]["people"])[0]
    for q in code_qs:
        q["as"] = asker
    json.dump({"heads": heads, "questions": code_qs + org_q["questions"]}, sys.stdout, indent=1)
elif "--set3" in sys.argv:
    # set 3: the organisational questions orggen3.py wrote into <org dir>, then the code
    # questions of code3.py (groups E and F and the set-2 code regression sample)
    import code3
    org_dir = sys.argv[sys.argv.index("--set3") + 1]
    org_q = json.load(open(os.path.join(org_dir, "org-questions.json")))
    model = json.load(open(os.path.join(org_dir, "org.json")))
    heads3 = dict((r, git(r, "rev-parse", "HEAD")) for r in model["heads"])
    assert org_q["heads"] == heads3, "the corpus heads differ from those orggen3.py saw"
    code_qs = code3.build(C, org_dir, os.path.join(os.path.dirname(os.path.abspath(__file__)), "sets", "set2-questions.json"))
    asker = sorted(model["org"]["people"])[0]
    for q in code_qs:
        q["as"] = asker
    json.dump({"heads": heads3, "deferred": org_q["deferred"], "questions": org_q["questions"] + code_qs}, sys.stdout, indent=1)
else:
    json.dump({"heads": heads, "questions": qs + ORG}, sys.stdout, indent=1)
