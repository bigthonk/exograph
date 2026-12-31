#!/usr/bin/env python3
"""Records what one run of the Rattle build proved, and from which sources (issue #432).

On the Rattle builder, from the repository root:

    python3 rattle/toolchain/proof_report.py run --out REPORT.json      # prove, test, and record
    python3 rattle/toolchain/proof_report.py show REPORT.json           # print a report again
    python3 rattle/toolchain/proof_report.py cite REPORT.json LABEL...  # one target's evidence

`run` asks Bazel for every target of the module and its proof settings, runs the rules
check (rattle/check.py), then `bazel test` on the targets asked for (all of `//...` unless
patterns are given), and writes the report: the revisions of Exograph and Rattle, the
compiler's digest, Bazel's version, the machine, and for every target what happened to
it. With `--mode checker` it runs each crate's `NAME.dev` trial instead, which gives no
verdict. It never runs cargo: what ordinary CI checks is not in a report.

The report is written before Bazel starts and again as the run goes on, so a run that is
interrupted or killed leaves a report that says so. Only a finished run in which every
target was built proved and every test passed, on committed sources, is "all clear".
The exit code is 0 for all clear, 1 for a failure, 3 for an incomplete run, 4 for a run
that passed with exceptions, 5 for a checker run, and 2 for a report that cannot be read
(or, for `run`, a report file that exists already: a run never writes over a file).

Startup options go in --bazel and the options of `test` in --bazel-flags, written with
`=`, as for rattle/check.py. toolchain/REPORT.md describes the format.
"""

import argparse
import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time

MODULE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCHEMA = "exograph-rattle-proof-report/1"

FIELDS = ("schema", "id", "state", "mode", "started", "ended", "scope", "source", "tools", "host", "rules_check", "plan", "build", "verdict", "targets")
TARGET_FIELDS = ("label", "rule", "role", "requested", "planned", "left_out", "proving", "harnesses", "harness_proving", "build", "build_detail", "test", "test_status", "test_cached", "checks")
MODES = ("proved", "checker")
ALL_CLEAR, FAILED, INCOMPLETE, EXCEPTIONS, CHECKED = "all clear", "failed", "incomplete", "passed with exceptions", "checked only"
RESULTS = (ALL_CLEAR, FAILED, INCOMPLETE, EXCEPTIONS, CHECKED)
EXIT_CODES = {ALL_CLEAR: 0, FAILED: 1, INCOMPLETE: 3, EXCEPTIONS: 4, CHECKED: 5}
INVALID_EXIT = 2

# What `cite` says of one target. Only the first five back a citation.
PROVED, PROVED_LIMITED, TESTS_PASSED, TESTS_PASSED_UNPROVED, BUILT = "proved", "proved, with limits", "tests passed", "tests passed, harness unproved", "built"
BUILT_UNPROVED, CHECKED_ONLY, UNCLEAR, NOT_RUN, ABSENT = "built, not proved", "checked only", "unclear", "not run", "not in the report"
EVIDENCE = (PROVED, PROVED_LIMITED, TESTS_PASSED, TESTS_PASSED_UNPROVED, BUILT, BUILT_UNPROVED, CHECKED_ONLY, UNCLEAR, FAILED, NOT_RUN, ABSENT)
BACKED = (PROVED, PROVED_LIMITED, TESTS_PASSED, TESTS_PASSED_UNPROVED, BUILT)

# A target that carries proofs has one of the first two roles.
CRATE, HARNESS, TEST, OTHER = "crate", "harness", "test", "other"
ALL = "//..."

# Options of `query` that decide which modules Bazel loads. `query` refuses the options
# of a build, so only these are taken from --bazel-flags.
MODULE_OPTIONS = ("--override_module", "--override_repository", "--registry", "--lockfile_mode", "--repository_cache", "--distdir")
# The Bazel options that are known to leave the build and the tests whole: those of
# .bazelrc, and those that say where caches are, how much of the machine to use and
# what to print. A run with any other option is not all clear, since nothing here knows
# what the option leaves out (`--test_filter`, `--run_under`, `--deleted_packages`, ...).
KNOWN_OPTIONS = (
    "incompatible_strict_action_env", "sandbox_default_allow_network", "keep_going", "test_output", "test_timeout", "test_summary",
    "test_verbose_timeout_warnings", "cache_test_results", "disk_cache", "experimental_disk_cache_gc_max_size", "experimental_disk_cache_gc_max_age",
    "experimental_disk_cache_gc_idle_delay", "repository_cache", "local_resources", "jobs", "loading_phase_threads", "color", "curses", "show_progress",
    "show_progress_rate_limit", "show_timestamps", "progress_in_terminal_title", "verbose_failures", "announce_rc", "isatty", "terminal_columns",
)  # fmt: skip
# Rattle's rule classes (its bazel/rules.bzl), by what building one proves. A class that is
# in none of these lists is unknown: the report says so, and the run is not all clear.
# `_library` and `_binary` check their proofs when built, and those of NAME.tests.
PROVING_RULES = ("_library", "_binary")
# A `rattle_binary` with foreign code and `axioms`: its verdict assumes their contracts.
CONDITIONAL_RULES = ("_conditional_binary",)
# A program that no verdict covers: `rattle_join`, or a `rattle_binary` with foreign code
# and `proved = False`.
UNPROVED_PROGRAMS = ("_hosted_binary",)
HARNESSED_TESTS = ("_crate_test",)
# Classes that carry no proofs. `_dev` is the checker; `_shims` and `_imports` are steps
# towards a program with foreign code, and have a crate's attributes without its proofs.
PLAIN_RULES = ("filegroup", "alias", "genrule", "sh_test", "_file_test_rule", "_dev", "_shims", "_imports")
KNOWN_RULES = PROVING_RULES + CONDITIONAL_RULES + UNPROVED_PROGRAMS + HARNESSED_TESTS + PLAIN_RULES
# Why Bazel dropped a target, where that is a failure and not a target it never reached.
FAILED_ABORTS = ("ANALYSIS_FAILURE", "LOADING_FAILURE", "INTERNAL", "OUT_OF_MEMORY", "REMOTE_ENVIRONMENT_FAILURE", "TIME_OUT")
UNRUN_TESTS = ("NO_STATUS", "TOOL_HALTED_BEFORE_TESTING")
# The kinds of build event this tool reads. One that is announced has to come.
READ_KINDS = ("started", "optionsParsed", "pattern", "targetConfigured", "targetCompleted", "testResult", "testSummary", "buildFinished", "buildMetrics")
PATTERN = re.compile(r"[@/:A-Za-z0-9_.+=~*-]+")
SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
SHOWN = 5


class Invalid(Exception):
    """A file that is no report of this format, or one whose contents were changed."""


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# --- what a report may say about the machine it ran on ---

# Anybody's home folder, and an IPv4 address, wherever Bazel's messages or options have one.
A_HOME = re.compile(r"/(?:home|Users)/[^/\s:\"']+")
AN_ADDRESS = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?!\w|\.\d)")
A_URL = re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s\"']+", re.IGNORECASE)


class Redactor:
    """Rewrites what names this machine: a report is published. The module's folder,
    Rattle's and the home folder get names; any other home folder, a URL (a remote cache,
    say) and an IPv4 address are struck out."""

    def __init__(self, module, rattle=None):
        self.pairs = []
        self.add(module, "$MODULE")
        self.add(rattle, "$RATTLE")
        self.add(os.path.expanduser("~"), "~")

    def add(self, path, name):
        for form in (path, path and os.path.realpath(path)):
            if form and len(form) > 1 and (form, name) not in self.pairs:
                self.pairs.append((form, name))
        self.pairs.sort(key=lambda pair: -len(pair[0]))

    def __call__(self, text):
        for path, name in self.pairs:
            text = text.replace(path, name)

        def home(found):
            # A home folder is where a path starts: at the start of a word, or glued to an
            # option as in `-I/home/NAME/include`. `$RATTLE/home/x` and `a/home/x` have none.
            word = re.search(r"[\w.$~/+-]*$", text[: found.start()]).group()
            return "~" if not word or (word.startswith("-") and "/" not in word) else found.group()

        return AN_ADDRESS.sub("$ADDRESS", A_URL.sub("$URL", A_HOME.sub(home, text)))


def host():
    avx2 = None
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as f:
            flags = [line for line in f if line.startswith("flags")]
        avx2 = bool(flags) and " avx2" in flags[0]
    except OSError:
        pass
    return {"system": platform.system(), "machine": platform.machine(), "avx2": avx2}


# --- the sources ---


def _git(folder, *args):
    # Without the variables that point git at another repository than the folder's
    # (GIT_DIR, GIT_WORK_TREE, GIT_INDEX_FILE and the like), and without replacement
    # objects (`git replace`), which give a commit's name to other contents.
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    try:
        done = subprocess.run(["git", "-C", folder, *args], capture_output=True, text=True, env=dict(env, GIT_OPTIONAL_LOCKS="0", GIT_NO_REPLACE_OBJECTS="1"))
    except OSError:
        return None
    return done.stdout.rstrip("\n") if done.returncode == 0 else None


def _top(folder):
    """The top of the git checkout that a folder is in, or None."""
    top = _git(folder, "rev-parse", "--show-toplevel") if folder and os.path.isdir(folder) else None
    inside = top and (os.path.realpath(folder) + os.sep).startswith(os.path.realpath(top) + os.sep)
    return top if inside else None


def _capped(lines, limit=50):
    return lines[:limit] + [f"... and {len(lines) - limit} more"] if len(lines) > limit else lines


def _uncapped(lines):
    """How many lines a list had before `_capped` cut it."""
    more = re.fullmatch(r"\.\.\. and (\d+) more", lines[-1]) if lines else None
    return len(lines) - 1 + int(more.group(1)) if more else len(lines)


def source_state(folder, leftover=lambda path: False):
    """The commit a folder is at, and its uncommitted changes as `git status` lines, but for
    the untracked paths (relative to the checkout's top) that `leftover` accepts. A file
    that is marked assume-unchanged or skip-worktree, whose changes `git status` leaves
    out, is a line `hidden PATH`."""
    unknown = {"revision": None, "describe": None, "dirty": None}
    top = _top(folder)
    revision = _git(folder, "rev-parse", "HEAD") if top else None
    status = _git(top, "status", "--porcelain=v1", "--untracked-files=all") if revision else None
    marks = _git(top, "ls-files", "-v") if status is not None else None
    if marks is None:
        return unknown
    dirty = [line for line in status.splitlines() if not (line.startswith("?? ") and leftover(line[3:]))]
    dirty += ["hidden " + line[2:] for line in marks.splitlines() if line[:1].islower() or line[:1] == "S"]
    return {"revision": revision, "describe": _git(folder, "describe", "--tags", "--always"), "dirty": _capped(dirty)}


def inputs_not_in_git(labels, roots):
    """Of the files that Bazel reads for the targets (the labels of `bazel query
    'kind("source file", deps(//...)) + buildfiles(deps(//...))'`), those that their
    checkout's commit does not hold: an ignored file that a glob picks up, an ignored
    BUILD.bazel or .bzl file, a link that leaves the checkout, or an untracked link to a
    tracked file. `git status` shows none of them. `roots` maps a label's repository (`""`
    for the module itself) to (folder, paths inside it to let pass). Per repository a list
    of labels, or None when its folder is in no checkout. A label that cannot be read is
    listed with the module's."""
    found = {}
    for repository, (folder, passing) in roots.items():
        top = _top(folder)
        listed = _git(top, "ls-files", "-z") if top else None
        if listed is None:
            found[repository] = None
            continue
        top, folder = os.path.realpath(top), os.path.realpath(folder)
        tracked = set(listed.split("\0"))
        folders = {path[:end] for path in tracked for end in range(len(path)) if path[end] == "/"}

        def held(path):
            """Whether the commit holds this path as the system reaches it: part by part,
            where every link on the way is a tracked link that stays in the checkout, and
            what is at the end is tracked."""
            todo, at, links = os.path.relpath(path, top).split(os.sep), [], 0
            while todo:
                part = todo.pop(0)
                if part in ("", "."):
                    continue
                if part == "..":
                    if not at:
                        return False
                    at.pop()
                    continue
                at.append(part)
                here = os.path.join(top, *at)
                if os.path.islink(here):
                    links += 1
                    to = os.readlink(here)
                    if "/".join(at) not in tracked or os.path.isabs(to) or links > 40:
                        return False
                    # `..` in a link is taken after the links before it, as the system does.
                    at.pop()
                    todo = to.split(os.sep) + todo
                elif "/".join(at) not in tracked and "/".join(at) not in folders:
                    # A folder that only this machine has, also one that a `..` leaves again.
                    return False
            return not at or "/".join(at) in tracked or "/".join(at) in folders

        missing, looked_at = [], set()
        for label in labels:
            at, slashes, rest = label.partition("//")
            package, colon, name = rest.partition(":")
            if not (slashes and colon and name) or not re.fullmatch(r"(@@?[\w.+~-]*)?", at):
                # No label of one file. Nothing says what it names, so it is not let pass.
                if repository == "":
                    missing.append(label)
                continue
            if at.lstrip("@").rstrip("+~") != repository:
                continue
            inside = os.path.normpath(os.path.join(package, name))
            if inside not in looked_at and inside not in passing and not held(os.path.join(folder, inside)):
                missing.append(label)
            looked_at.add(inside)
        found[repository] = _capped(sorted(missing))
    return found


# Folders that links lead to under several names are walked under each, so the count of
# entries looked at (files, links and folders) can be far above the count of files. Past
# this, the walk gives up.
WALK_LIMIT = 1000000


def files_under(folder, inside):
    """The files under a folder of the module, links followed, as paths from the module's
    root, with every link as a path of its own. A folder that two names lead to (a link,
    a mount) is walked under each: each name is a path that the rules check may read,
    and that a clean checkout may lack. A link back to a folder above is listed and not
    followed. None when something there could not be read, when an ordinary folder is
    one of the folders above it (a mount: what it holds cannot be told from here), or
    when there is more than the walk counts: a list with a hole is no list."""
    found, entries = [], [0]

    def walk(here, above, by_link):
        seen = os.stat(here)
        me = (seen.st_dev, seen.st_ino)
        if me in above:
            if by_link:
                return
            raise OSError("a folder that is inside itself, and no link says so")
        for name in sorted(os.listdir(here)):
            entries[0] += 1
            if entries[0] > WALK_LIMIT:
                raise OSError("more entries than the walk counts")
            path = os.path.join(here, name)
            kind = os.lstat(path).st_mode
            link = stat.S_ISLNK(kind)
            if link:
                try:
                    kind = os.stat(path).st_mode
                except FileNotFoundError:
                    # A link to nothing: the link itself is still a path.
                    kind = 0
            if link or not stat.S_ISDIR(kind):
                found.append(os.path.relpath(path, folder))
            if stat.S_ISDIR(kind):
                walk(path, above | {me}, link)

    try:
        try:
            # Only a folder that is not there is empty. Any other error is a hole.
            os.lstat(os.path.join(folder, inside))
        except FileNotFoundError:
            return []
        walk(os.path.join(folder, inside), frozenset(), False)
    except (OSError, RecursionError):
        return None
    return sorted(found)


def _lines(text):
    """The lines of a query's output: one label each, which may hold spaces."""
    return [line for line in text.split("\n") if line.strip()]


# What a query follows by default. A .bazelrc can turn each off for `query`, and then the
# list of what the build reads lacks what the rules depend on by themselves.
WHOLE_QUERY = ("--implicit_deps", "--tool_deps", "--nodep_deps", "--include_aspects")
# Files at a module's root that decide what Bazel builds, when they exist.
MODULE_FILES = ("MODULE.bazel", "REPO.bazel", "WORKSPACE", "WORKSPACE.bazel", "WORKSPACE.bzlmod", ".bazelrc", ".bazelversion", ".bazelignore")


def build_files(module):
    """The packages of the module that git knows a BUILD file of (tracked, or untracked
    and not ignored), as Bazel names packages; None outside a checkout. Bazel may not see
    all of them: `.bazelignore` and `--deleted_packages` hide packages from the query and
    from the build alike."""
    listed = _git(module, "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", ":(glob)**/BUILD", ":(glob)**/BUILD.bazel") if _top(module) else None
    if listed is None:
        return None
    return sorted({os.path.dirname(path) for path in listed.split("\0") if path and os.path.exists(os.path.join(module, path))})


def bazel_leftovers(module, out):
    """Which untracked paths of a checkout a run itself makes: Bazel's links and lock file
    at the module's root, the report, and the report's temporary files."""
    top = _top(module)
    if not top:
        return lambda path: False
    top = os.path.realpath(top)

    def relative(path):
        full = os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))
        return os.path.relpath(full, top) if full.startswith(top + os.sep) else None

    def made_by_bazel(name):
        return name == "MODULE.bazel.lock" or (name.startswith("bazel-") and os.path.islink(os.path.join(module, name)))

    report = relative(out)
    module_folder = os.path.relpath(os.path.realpath(module), top)

    def leftover(path):
        if report and (path == report or (path.startswith(report + ".") and path.endswith(".tmp"))):
            return True
        return os.path.dirname(path) == ("" if module_folder == "." else module_folder) and made_by_bazel(os.path.basename(path))

    return leftover


def rattle_state(rattle):
    state = source_state(rattle)
    compiler = os.path.join(rattle, "build", "rattle") if rattle else ""
    state["compiler_sha256"] = sha256_of(compiler) if os.path.isfile(compiler) else None
    return state


def built_rattle(output_base):
    """The folder that Bazel's output base has for the module `rattle` once a build has
    run: what the build itself read, whatever the query was told."""
    for name in ("rattle+", "rattle~", "rattle"):
        folder = os.path.join(output_base, "external", name) if output_base else ""
        if os.path.isdir(folder):
            return os.path.realpath(folder)
    return None


# --- what Bazel says the module holds ---

MISSING = object()


def _attribute(rule, name):
    for attribute in rule.get("attribute", []):
        if attribute.get("name") == name:
            if "selectorList" in attribute:
                # A `select()`: the value depends on the build's configuration, which a
                # query does not have.
                return MISSING
            if "booleanValue" in attribute:
                return attribute["booleanValue"]
            if attribute.get("type") == "STRING_LIST" or "stringListValue" in attribute:
                return list(attribute.get("stringListValue", []))
            if attribute.get("type") == "INTEGER":
                return int(attribute.get("intValue", 0))
            return attribute.get("stringValue")
    return MISSING


def read_plan(text):
    """(rules, problems) from `bazel query --output=streamed_jsonproto`: the rules by label
    with the attributes that say what is proved, and a sentence for each line that is no
    rule and each attribute that a rule must have and comes without. Such a rule is kept,
    as one whose settings nobody read (`readable` is false): they must not count as
    proving being on."""
    rules, problems = {}, []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            target = json.loads(line)
            if target.get("type") != "RULE":
                continue
            rule = target["rule"]
            label, kind = rule["name"], rule.get("ruleClass", "")
            if not isinstance(label, str):
                raise TypeError("a label that is no text")
        except (ValueError, KeyError, TypeError, AttributeError) as problem:
            problems.append(f"line {number} of the query's output is no rule ({problem!r})")
            continue
        missing = []

        def read(name, a, otherwise=None):
            value = _attribute(rule, name)
            if value is MISSING or not isinstance(value, a) or (isinstance(value, bool) and a is int):
                missing.append(name)
                return otherwise
            return value

        text_or_none = (str, type(None))
        read("name", str)
        made_by = _attribute(rule, "generator_function")
        entry = {"rule": kind, "made_by": None if made_by is MISSING else made_by, "tags": read("tags", list, []), "proved": None, "unproved": [],
                 "proves_on_build": None, "axioms": [], "processor": None, "sliced": None, "needs_type_depth": None, "with_tests": None, "crate": None, "harnesses": []}
        if kind in PROVING_RULES + CONDITIONAL_RULES:
            entry.update(proved=read("proved", bool), unproved=read("unproved", list, []), axioms=read("axioms", list, []), processor=read("processor", str),
                         sliced=read("sliced", bool), needs_type_depth=read("needs_type_depth", int))
        if kind in PROVING_RULES:
            entry.update(proves_on_build=read("proves_on_build", bool), with_tests=read("with_tests", text_or_none))
        if kind in CONDITIONAL_RULES:
            # Its checks are validations of every build, and its proof is that of its crate.
            entry.update(proves_on_build=True, crate=read("crate", str))
        if kind in UNPROVED_PROGRAMS:
            # Proves nothing; the crate it is made of says what belongs to it.
            entry["crate"] = read("crate", text_or_none)
        if kind in HARNESSED_TESTS:
            entry["harnesses"] = [h for h in (read("harness", text_or_none), read("io_harness", text_or_none)) if h]
        entry["readable"] = not missing
        problems += [f"{label} ({kind}) comes without a usable `{name}` attribute" for name in missing]
        rules[label] = entry
    return rules, problems


def _explicit(patterns):
    """The patterns that name one target, as full labels. Bazel builds a target tagged
    `manual` only when it is named so."""
    found = set()
    for pattern in patterns:
        package, _, name = pattern.partition(":")
        if "..." in pattern or name in ("all", "*", "all-targets") or not package.startswith("//"):
            continue
        found.add(f"{package}:{name or package.rsplit('/', 1)[-1]}")
    return found


WHOLE = {"proved": True, "unproved_modules": [], "unproved_test_modules": [], "proves_on_build": True, "axioms": [], "processor": "", "sliced": False, "needs_type_depth": -1}


def _settings(rules, label):
    """What a crate's rule, with its NAME.tests, says about proving; None when part of it
    was not read. For a program with foreign code the settings of the crate it is made of
    come first: its proof is that crate's."""
    rule = rules[label]
    if rule["rule"] in UNPROVED_PROGRAMS:
        # Rattle: "No verdict covers the result."
        return dict(WHOLE, proved=False, proves_on_build=False)
    parts = [rule]
    if rule["rule"] in CONDITIONAL_RULES:
        parts.append(rules.get(rule["crate"]))
    own = parts[-1]
    if own is not None and own["with_tests"]:
        parts.append(rules.get(own["with_tests"]))
    if any(part is None or not part["readable"] or part["rule"] not in PROVING_RULES + CONDITIONAL_RULES for part in parts):
        return None
    tests = parts[-1] if own["with_tests"] else None
    crates = [part for part in parts if part is not tests]
    modules = sorted({module for part in crates for module in part["unproved"]})
    return {
        "proved": all(part["proved"] is True for part in parts),
        "unproved_modules": modules,
        "unproved_test_modules": [module for module in (tests["unproved"] if tests else []) if module not in modules],
        "proves_on_build": all(part["proves_on_build"] is True for part in parts),
        "axioms": sorted({axiom for part in parts for axiom in part["axioms"]}),
        "processor": next((part["processor"] for part in parts if part["processor"]), ""),
        # NAME.tests is never sliced (Rattle's _with_tests), so only the crate's own counts.
        "sliced": any(part["sliced"] is not False for part in crates),
        "needs_type_depth": max(part["needs_type_depth"] for part in parts),
    }


def plan_targets(rules, asked, patterns):
    """The report's targets, before anything ran, with whether the run asks for each and
    what its rule says about proving: every rule but the two that Rattle's macros derive
    from a crate and tag `manual`. NAME.tests is the crate with its tests, which building
    NAME proves (bazel/proofs.bzl puts its checks among NAME's), and whose unproved modules
    are recorded on NAME; NAME.dev is the checker. Either is listed only when it is asked
    for by name."""
    twins = {r["with_tests"] for r in rules.values() if r["with_tests"] in rules}
    # By what the tests name, and by the macro that made it: either says harness.
    harnesses = {h for r in rules.values() for h in r["harnesses"]}
    for harness in sorted(harnesses):
        # With its tests it is a harness too. One with foreign code is made of a crate
        # (NAME.crate), which has the twin.
        made_of = [rules[harness], rules.get(rules[harness]["crate"])] if harness in rules else []
        harnesses |= {name for part in made_of if part for name in (part["crate"], part["with_tests"]) if name}
    explicit = _explicit(patterns)
    targets = []
    for label in sorted(rules):
        rule = rules[label]
        kind = rule["rule"]
        if (label in twins or kind == "_dev") and label not in explicit:
            continue
        manual = "manual" in rule["tags"]
        target = {"label": label, "rule": kind, "role": OTHER, "requested": label in asked and (not manual or label in explicit)}
        # By the rule's class, not by its attributes: `_shims` has a crate's and proves nothing.
        carries = kind in PROVING_RULES + CONDITIONAL_RULES + UNPROVED_PROGRAMS
        if carries:
            target["role"] = HARNESS if rule["made_by"] == "rattle_test" or label in harnesses else CRATE
        elif kind.endswith("_test"):
            target["role"] = TEST
        if not target["requested"]:
            target["left_out"] = "tagged manual, which a wildcard skips" if label in asked else "outside the requested targets"
        if carries:
            target["proving"] = _settings(rules, label)
        if target["role"] == TEST:
            # A test that is no `rattle_test` (a `file_test`, say) has no harness to prove.
            # This is what the harnesses' rules say, not whether they were built.
            if kind in HARNESSED_TESTS:
                known = rule["readable"] and rule["harnesses"] and all(h in rules for h in rule["harnesses"])
                target["harnesses"] = rule["harnesses"]
                target["harness_proving"] = all(_settings(rules, h) == WHOLE for h in rule["harnesses"]) if known else None
            target["test"] = NOT_RUN
        target["build"] = NOT_RUN
        targets.append(target)
    return targets


def inventory(targets):
    """How many targets the plan listed, and a digest of their labels, so that a report
    that lost some of its targets no longer agrees with its plan."""
    labels = sorted(t["label"] for t in targets if t.get("planned") is not False)
    return len(labels), hashlib.sha256("\n".join(labels).encode("utf-8")).hexdigest()


def checkers(rules, target):
    """The `.dev` trials of a crate: its own, and that of the crate with its tests."""
    twin = rules[target["label"]]["with_tests"]
    return [label for label in (target["label"] + ".dev", twin and twin + ".dev") if label in rules and rules[label]["rule"] == "_dev"]


# --- what Bazel says happened ---

# The worse of two outcomes wins, whichever Bazel reported first.
_RANK = {FAILED: 2, NOT_RUN: 1}


def read_events(path):
    """What a build event file (`--build_event_json_file`) says: per label the outcome of
    its build and of its tests, and whether the stream has all its parts. A line that is no
    event (the last one of a Bazel that was killed) is counted and dropped.

    Bazel reports a target once per configuration. A label's outcome is the worst of
    them, and a configuration that Bazel announced and never reported on is `not run`.
    `unposted` counts the events of the kinds read here that another event announced and
    that never came: a whole stream has none."""
    read = {"version": None, "options": None, "expanded": None, "targets": {}, "exit": None, "exit_name": None, "last": False, "torn": 0, "unposted": 0, "actions": {}}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().split("\n")
    except OSError:
        return read
    announced, reported = {"build": {}, "test": {}}, {"build": {}, "test": {}}
    built, tests, promised, posted, options_events = {}, {}, set(), set(), 0

    def test_of(label, key):
        return tests.setdefault((label, configuration(key)), {"attempts": [], "summaries": [], "cached": False, "lost": False})

    def at(label):
        return read["targets"].setdefault(label, {})

    def worse(label, key, outcome, **more):
        now = at(label).get(key)
        if now is None or _RANK.get(outcome, 0) > _RANK.get(now, 0):
            at(label).update({key: outcome}, **more)

    def configuration(key):
        return (key.get("configuration") or {}).get("id", "*")

    def outcome_of(status):
        return "passed" if status == "PASSED" else NOT_RUN if status in UNRUN_TESTS else FAILED

    for line in lines:
        if not line.strip():
            continue
        try:
            event = json.loads(line)
            kind, key = next(iter(event["id"].items()))
            label = key.get("label")
        except (ValueError, KeyError, TypeError, AttributeError, StopIteration):
            read["torn"] += 1
            continue
        if event.get("lastMessage"):
            read["last"] = True
        posted.add(json.dumps(event["id"], sort_keys=True))
        for child in event.get("children") or []:
            if isinstance(child, dict) and next(iter(child), None) in READ_KINDS:
                promised.add(json.dumps(child, sort_keys=True))
            for what, announces in (("targetCompleted", "build"), ("testSummary", "test")):
                if what in child and child[what].get("label"):
                    announced[announces].setdefault(child[what]["label"], set()).add(configuration(child[what]))
        if kind == "started":
            read["version"] = event.get("started", {}).get("buildToolVersion")
        elif kind == "optionsParsed":
            # The effective options always hold the one that asked for this very file. A
            # list without it (an empty one, say) is not the options of this build.
            # Two sets of options are trusted as little as none.
            listed = (event.get("optionsParsed") or {}).get("cmdLine")
            options_events += 1
            naming = [o for o in listed if str(o).startswith("--build_event_json_file=")] if isinstance(listed, list) else []
            read["options"] = [str(o) for o in listed] if options_events == 1 and naming == [f"--build_event_json_file={path}"] else None
        elif kind == "pattern" and "expanded" in event:
            read["expanded"] = (read["expanded"] or []) + [c["targetConfigured"]["label"] for c in event.get("children", []) if "targetConfigured" in c]
        elif kind == "buildFinished" and isinstance(event.get("finished", {}).get("exitCode"), dict):
            # Bazel leaves a zero out of its JSON, so a finish with a name and no code is 0.
            code = event["finished"]["exitCode"]
            read["exit_name"] = code.get("name")
            read["exit"] = int(code["code"]) if "code" in code else 0 if code.get("name") == "SUCCESS" else None
        elif kind == "buildMetrics":
            summary = event.get("buildMetrics", {}).get("actionSummary", {})
            read["actions"] = {"executed": int(summary.get("actionsExecuted", 0))}
            read["actions"].update({r["name"]: int(r.get("count", 0)) for r in summary.get("runnerCount", []) if r.get("name") != "total"})
        elif label and "aborted" in event:
            # Bazel also drops labels that no pattern named (a dependency it could not
            # analyse). The target that needed one is dropped under its own label.
            reason = event["aborted"].get("reason", "UNKNOWN")
            if kind in ("testSummary", "testResult"):
                reported["test"].setdefault(label, set()).add(configuration(key))
                test_of(label, key)["lost"] = True
            elif kind in ("targetConfigured", "targetCompleted"):
                reported["build"].setdefault(label, set()).add(configuration(key))
                worse(label, "build", FAILED if reason in FAILED_ABORTS else NOT_RUN, build_detail=" ".join([reason, event["aborted"].get("description", "")]).strip())
        elif kind == "targetConfigured" and label and event.get("configured", {}).get("targetKind"):
            at(label)["rule"] = event["configured"]["targetKind"].removesuffix(" rule")
        elif kind == "targetCompleted" and label:
            done = event.get("completed", {})
            groups = [g.get("name") for g in done.get("outputGroup", [])]
            reported["build"].setdefault(label, set()).add(configuration(key))
            if not done.get("success"):
                worse(label, "build", FAILED, build_detail=done.get("failureDetail", {}).get("message", ""))
            elif groups and "default" not in groups:
                worse(label, "build", NOT_RUN, build_detail="built only the output groups " + ", ".join(groups) + ", not what the target builds by default")
            else:
                worse(label, "build", BUILT)
                built.setdefault(label, set()).add(configuration(key))
            whole = any(g.get("name") == "default" and not g.get("incomplete") for g in done.get("outputGroup", []))
            at(label)["default_whole"] = at(label).get("default_whole", True) and whole
        elif kind == "testResult" and label and "testResult" in event:
            test_of(label, key)["attempts"].append(event["testResult"].get("status", "NO_STATUS"))
        elif kind == "testSummary" and label:
            said = event.get("testSummary", {})
            reported["test"].setdefault(label, set()).add(configuration(key))
            test_of(label, key)["summaries"].append(said.get("overallStatus", "NO_STATUS"))
            test_of(label, key)["cached"] = 0 < int(said.get("totalRunCount", 0)) == int(said.get("totalNumCached", 0))
    if options_events != 1:
        read["options"], read["torn"] = None, read["torn"] + (options_events > 1)
    # An event that was announced and never came is a result that is missing: of the
    # stream as a whole (`unposted`), and of the target it was about.
    read["unposted"] = len(promised - posted)
    for missing in sorted(promised - posted):
        (kind, key), = json.loads(missing).items()
        if isinstance(key, dict) and key.get("label"):
            if kind in ("testResult", "testSummary"):
                test_of(key["label"], key)["lost"] = True
            elif kind == "targetCompleted":
                worse(key["label"], "build", NOT_RUN, build_detail="Bazel announced the end of its build and never reported it")
    for (label, where), entry in sorted(tests.items()):
        # One configuration of one test. Bazel's word for it is the summary's (`FLAKY`
        # after a failed attempt), so the summaries come first among equals. A failed
        # attempt stands even when the summary never comes, as in a run that is
        # interrupted after it. A pass is the summary's to say, and needs an attempt
        # behind it that passed, in the configuration in which the test was built.
        said = [(outcome_of(status), status) for status in entry["summaries"] + entry["attempts"]]
        bad = [word for word in said if word[0] != "passed"] + ([(NOT_RUN, None)] if entry["lost"] else [])
        if bad:
            outcome, status = max(bad, key=lambda word: _RANK[word[0]])
        elif entry["summaries"] and entry["attempts"] and where in built.get(label, set()):
            outcome, status = "passed", "PASSED"
        else:
            # A summary with no attempt, attempts with no summary, or a pass where the
            # test was not built: no result.
            outcome, status = NOT_RUN, None
        now = at(label)
        # The label's outcome is its worst configuration's, with that one's word.
        if "test" not in now or _RANK.get(outcome, 0) > _RANK.get(now["test"], 0):
            now.update(test=outcome, test_status=status, test_cached=entry["cached"] and outcome == "passed")
        elif outcome == now["test"] == "passed":
            # Passed in each: from the cache only if every configuration's pass was.
            now["test_cached"] = now["test_cached"] and entry["cached"]
    for key in ("build", "test"):
        for label, configurations in announced[key].items():
            seen = reported[key].get(label, set())
            # A result that names no configuration is of none of those announced.
            if key in at(label) and {c for c in configurations if c != "*"} - seen:
                worse(label, key, NOT_RUN, **({"build_detail": "Bazel announced a result for one of its configurations and gave none"} if key == "build" else {"test_status": None, "test_cached": False}))
    for label, seen in read["targets"].items():
        # Every configuration in which the test was built has to have its result.
        if "test" in seen and built.get(label, set()) - {where for (name, where) in tests if name == label}:
            worse(label, "test", NOT_RUN, test_status=None, test_cached=False)
        if seen.get("test_status") is None:
            seen.pop("test_status", None)
    return read


def apply_events(report, read, redact):
    """Puts what Bazel reported into the report's targets. A target Bazel says nothing
    about stays `not run`; one the plan lacks is added, and marked."""
    by_label = {t["label"]: t for t in report["targets"]}
    expanded = set(read["expanded"] or [])
    if read["expanded"] is not None:
        report["plan"]["not_expanded"] = sorted(t["label"] for t in report["targets"] if t["requested"] and t["label"] not in expanded)
    for label in sorted(expanded | set(read["targets"])):
        seen = dict(read["targets"].get(label, {}))
        target = by_label.get(label)
        if target is None:
            rule = seen.get("rule", "")
            target = {"label": label, "rule": rule, "role": TEST if rule.endswith("_test") else OTHER, "requested": True, "planned": False, "build": NOT_RUN}
            if target["role"] == TEST:
                target.update(harness_proving=None, test=NOT_RUN)
            report["targets"].append(target)
            by_label[label] = target
        elif not target["requested"]:
            target["requested"] = True
            target.pop("left_out", None)
        if target.get("planned") is not False and seen.get("rule") not in (None, target["rule"]):
            # The settings in the plan are those of another rule than the one Bazel built.
            seen.update(build=FAILED if seen.get("build") == FAILED else NOT_RUN, build_detail=f"the plan lists a {target['rule']} rule, and Bazel built a {seen['rule']} rule")
        elif seen.get("build") == BUILT and _carries_proofs(target) and not seen.get("default_whole"):
            # A library's proof checks are among its default outputs (Rattle's _library_impl).
            seen.update(build=NOT_RUN, build_detail="Bazel reported no complete default outputs, which hold a crate's proof checks")
        target["build"] = seen.get("build", NOT_RUN)
        if seen.get("build_detail"):
            target["build_detail"] = redact(seen["build_detail"])[:400]
        if target["role"] == TEST:
            target["test"] = seen.get("test", NOT_RUN)
            if seen.get("test_status"):
                target["test_status"] = seen["test_status"]
            if seen.get("test_cached"):
                target["test_cached"] = True
    report["targets"].sort(key=lambda t: t["label"])
    # The stream is whole only with its start, its options, the expansion of the patterns,
    # Bazel's exit code and its last message, with no broken line and every announced event. Without the options,
    # nothing says that the build was not narrowed.
    whole = read["last"] and read["exit"] is not None and read["torn"] == 0 and read["unposted"] == 0 and None not in (read["version"], read["options"], read["expanded"])
    report["build"].update(
        bazel_version=read["version"],
        events_exit=read["exit"],
        exit_name=read["exit_name"],
        stream_complete=whole,
        options=None if read["options"] is None else [redact(o) for o in read["options"] if not o.startswith("--build_event_json_file=")],
        actions=read["actions"],
    )


# --- the verdict ---


def unknown_option(option):
    """Whether a Bazel option is none of those known to leave the build and the tests whole."""
    name, _, value = option.lstrip("-").partition("=")
    if name == "override_module":
        # Rattle's place is recorded with its revision. Any other module's is not.
        return not value.startswith("rattle=")
    return name not in KNOWN_OPTIONS and not (name.startswith("no") and name[2:] in KNOWN_OPTIONS)


def _count(found, one, many):
    """`3 targets were ...: a, b, c`, naming at most SHOWN of them."""
    names = sorted(found)
    more = f" and {len(names) - SHOWN} more" if len(names) > SHOWN else ""
    return f"{len(names)} {one if len(names) == 1 else many}: {', '.join(names[:SHOWN])}{more}"


def _carries_proofs(target):
    """By the role or by the rule's class: a report in which the two disagree must not
    lose the question of what was proved."""
    return target.get("role") in (CRATE, HARNESS) or target.get("rule") in PROVING_RULES + CONDITIONAL_RULES + UNPROVED_PROGRAMS


def _is_test(target):
    return target.get("role") == TEST or str(target.get("rule") or "").endswith("_test")


def _roles(rule):
    """The roles that a rule of this class can have in a report."""
    if rule in PROVING_RULES + CONDITIONAL_RULES + UNPROVED_PROGRAMS:
        return (CRATE, HARNESS)
    return (TEST,) if str(rule or "").endswith("_test") else (OTHER,)


def _harnesses_whole(report, target):
    """Whether a test's harnesses are in the report, as harnesses with proving fully on.
    None for a test of a rule class that has no harness."""
    if target.get("rule") not in HARNESSED_TESTS and "harnesses" not in target and "harness_proving" not in target:
        return None
    by_label = {t.get("label"): t for t in report.get("targets") or []}
    listed = target.get("harnesses")
    # Rattle's `rattle_test` gives a test two programs: its harness and its IO harness.
    if not isinstance(listed, list) or len(listed) != 2 or listed[0] == listed[1] or target.get("harness_proving") is not True:
        return False
    return all((by_label.get(h) or {}).get("role") == HARNESS and by_label[h].get("rule") == "_binary" and by_label[h].get("proving") == WHOLE for h in listed)


def source_problems(report):
    """Why the sources of a run are not exactly the revisions the report names, as
    sentences. Empty when they are."""
    problems = []
    source = report.get("source") or {}
    for name, key in (("Exograph", "exograph"), ("Rattle", "rattle")):
        state_of = source.get(key) or {}
        if not state_of.get("revision"):
            problems.append(f"the revision of {name} is unknown")
        elif state_of.get("dirty") is None:
            problems.append(f"whether {name}'s sources had uncommitted changes is unknown")
        elif state_of["dirty"]:
            problems.append(f"{name}'s sources had uncommitted changes ({_uncapped(state_of['dirty'])} paths), so its revision does not name what was built")
        if state_of.get("changed_during_run"):
            problems.append(f"{name}'s checkout changed while the run went on, so its revision may not name what was built")
        elif state_of.get("changed_during_run") is not False:
            problems.append(f"whether {name}'s checkout changed while the run went on is unknown")
        outside = state_of.get("inputs_not_in_git")
        if outside:
            shown = [line for line in outside if not line.startswith("... and ")]
            files = "1 file" if _uncapped(outside) == 1 else f"{_uncapped(outside)} files"
            problems.append(f"the build reads {files} of {name} that its commit does not hold: " + ", ".join(shown[:SHOWN]) + (" and more" if len(shown) > SHOWN else ""))
        elif outside != []:
            problems.append(f"whether the build reads files of {name} that its commit does not hold is unknown")
    rattle = source.get("rattle") or {}
    if not rattle.get("compiler_sha256"):
        problems.append("the compiler (build/rattle in Rattle's folder) was not found, so nothing names the compiler that ran")
    if rattle.get("confirmed_by_build") is False:
        problems.append("the build read another Rattle checkout than the one whose revision is recorded")
    elif rattle.get("confirmed_by_build") is not True:
        problems.append("nothing confirms that the build read the Rattle checkout whose revision is recorded")
    return problems


def rules_path(report):
    """Keep the path printed by reports recorded before the module moved."""
    if any(str(t.get("label")).startswith(("//rt/crates/", "//rust/crates/"))
           for t in report.get("targets") or []):
        return "rt/check.py"
    return "rattle/check.py"


def judge(report):
    """The verdict of a report, from its contents alone: {"result", "reasons"}. `all clear`
    needs a finished proved build of all of `//...` in which every target was built with
    proving on, every test passed on a proved harness, and the sources were committed.
    Every way to fall short gives a reason, and no reason means all clear."""
    failed, incomplete, exceptions = [], [], []
    state, mode = report.get("state"), report.get("mode")
    targets = report.get("targets") or []
    asked = [t for t in targets if t.get("requested")]
    build = report.get("build") or {}

    if state == "running":
        incomplete.append("the run did not end: it is still running, or it was killed")
    elif state == "interrupted":
        incomplete.append("the run was interrupted")
    elif state != "finished":
        incomplete.append(f"the report's state is {state!r}, which says nothing")
    elif not report.get("ended"):
        incomplete.append("the run has no end time")
    if mode not in MODES:
        incomplete.append(f"the report's mode is {mode!r}, which says nothing")

    check = report.get("rules_check") or {}
    if not check.get("ran"):
        incomplete.append(f"the rules check ({rules_path(report)}) did not run")
    elif check.get("exit") != 0:
        failed.append(f"the rules check ({rules_path(report)}) failed with exit code {check.get('exit')}")

    plan = report.get("plan") or {}
    if not plan.get("ok"):
        incomplete.append("Bazel could not list the module's targets, so nothing says what should have run")
    elif (plan.get("targets"), plan.get("labels_sha256")) != inventory(targets):
        incomplete.append("the report's targets are not the ones its plan listed")
    if plan.get("not_expanded"):
        incomplete.append(_count(plan["not_expanded"], "target that the plan asks for was not taken up by Bazel", "targets that the plan asks for were not taken up by Bazel"))
    unplanned = [t["label"] for t in asked if t.get("planned") is False]
    if unplanned:
        incomplete.append(_count(unplanned, "target ran that the plan lacks", "targets ran that the plan lacks"))
    hidden = plan.get("build_files_not_in_plan")
    if hidden:
        exceptions.append(_count(["//" + package for package in hidden], "package has a BUILD file and no target in Bazel's plan", "packages have a BUILD file and no target in Bazel's plan"))
    elif hidden != []:
        exceptions.append("whether every BUILD file of the module is in Bazel's plan is unknown")
    strangers = [f"{t['label']} ({t.get('rule') or 'unknown'})" for t in asked if t.get("rule") not in KNOWN_RULES]
    if strangers:
        exceptions.append(_count(strangers, "target is of a rule class this tool does not know, so nothing says what building it proves",
                                 "targets are of rule classes this tool does not know, so nothing says what building them proves"))
    if not asked:
        incomplete.append("no target was asked for")
    odd = [str(t.get("label")) for t in targets if t.get("role") not in _roles(t.get("rule"))]
    if odd:
        incomplete.append(_count(odd, "target has a role that its rule class does not give", "targets have a role that their rule class does not give"))

    if mode == "checker":
        exceptions.append("only the checker ran (NAME.dev), which gives no verdict: nothing was built, proved or tested")
        crates = [t for t in asked if t.get("role") == CRATE]
        outcomes = [(t["label"], t.get("checks")) for t in crates]
        bad = [dev for _, checks in outcomes for dev, outcome in (checks or {}).items() if outcome == FAILED]
        good = [dev for _, checks in outcomes for dev, outcome in (checks or {}).items() if outcome == "passed"]
        unrun = [dev for _, checks in outcomes for dev, outcome in (checks or {}).items() if outcome not in (FAILED, "passed")]
        unrun += [label for label, checks in outcomes if checks is None]
        none = [label for label, checks in outcomes if checks == {}]
        if bad:
            failed.append(_count(bad, "check failed", "checks failed"))
        if unrun:
            incomplete.append(_count(unrun, "check did not run", "checks did not run"))
        if not bad and not good:
            incomplete.append("no check ran" + ("" if unrun else ": the targets asked for have no crate with a checker"))
        strange = [o for o in build.get("options") or [] if unknown_option(o)]
        if strange or ((good or bad) and not isinstance(build.get("options"), list)):
            # `--script_path` makes `bazel run` write a script and run nothing.
            incomplete.append("the checker ran with Bazel options that are not known to leave it whole: " + (" ".join(strange) or "unknown ones"))
        if none:
            exceptions.append(_count(none, "crate has no checker, since proving is off for it", "crates have no checker, since proving is off for them"))
    else:
        if state == "finished":
            code = build.get("exit")
            if not build.get("ran"):
                incomplete.append("Bazel did not run")
            elif not isinstance(code, int):
                incomplete.append("Bazel's exit code is unknown")
            elif code == 8:
                incomplete.append("Bazel was interrupted (exit code 8)")
            elif code < 0:
                incomplete.append(f"Bazel was killed by signal {-code}")
            elif code == 4:
                exceptions.append("Bazel found no test among the targets (exit code 4)")
            elif code != 0:
                failed.append(f"Bazel ended with exit code {code}" + (f" ({build['exit_name']})" if build.get("exit_name") else ""))
            if build.get("ran") and not (build.get("stream_complete") is True and isinstance(build.get("options"), list)):
                incomplete.append("Bazel's build events are not whole, so results or the options of the build may be missing")
            elif build.get("ran") and build.get("events_exit") != code:
                incomplete.append(f"Bazel ended with exit code {code}, but its build events say {build.get('events_exit')}")
        bad = {t["label"] for t in asked if t.get("build") == FAILED}
        unrun = {t["label"] for t in asked if t.get("build") not in (FAILED, BUILT)}
        tests = [t for t in asked if _is_test(t)]
        bad_tests = {t["label"] for t in tests if t.get("test") == FAILED}
        unrun_tests = {t["label"] for t in tests if t.get("test") not in (FAILED, "passed")}
        if bad:
            failed.append(_count(bad, "target failed to build", "targets failed to build"))
        if bad_tests:
            failed.append(_count(bad_tests, "test failed", "tests failed"))
        if unrun:
            incomplete.append(_count(unrun, "target was not built", "targets were not built"))
        if unrun_tests:
            incomplete.append(_count(unrun_tests, "test did not run", "tests did not run"))

    left = [t["label"] for t in targets if not t.get("requested")]
    if left:
        exceptions.append(_count(left, "target was left out of the run", "targets were left out of the run"))
    scope = report.get("scope") or {}
    if scope.get("patterns") != [ALL]:
        exceptions.append(f"the run asked for {' '.join(scope.get('patterns') or ['nothing'])}, not for all of {ALL}")
    if scope.get("exclude"):
        exceptions.append(f"the command line left out {' '.join(scope['exclude'])}")

    proving = [(t["label"], t.get("proving")) for t in asked if _carries_proofs(t)]
    unknown = [label for label, p in proving if not isinstance(p, dict)]
    known = [(label, p) for label, p in proving if isinstance(p, dict)]
    off = [label for label, p in known if p.get("proved") is not True]
    lazy = [label for label, p in known if p.get("proves_on_build") is not True]
    def modules(settings, key):
        listed = settings.get(key)
        return ", ".join(str(module) for module in listed) if isinstance(listed, list) else "unknown"

    partial = [f"{label} ({modules(p, 'unproved_modules')})" for label, p in known if p.get("unproved_modules") != []]
    partial_tests = [f"{label} ({modules(p, 'unproved_test_modules')})" for label, p in known if p.get("unproved_test_modules") != []]
    assumed = [f"{label} ({', '.join(p['axioms'])})" for label, p in known if p.get("axioms")]
    assumed += [label for label, p in known if not isinstance(p.get("axioms"), list)]
    narrow = [f"{label} ({p.get('processor') or 'unknown'})" for label, p in known if p.get("processor") != ""]
    sliced = [label for label, p in known if p.get("sliced") is not False]
    deep = [f"{label} ({p.get('needs_type_depth')})" for label, p in known if p.get("needs_type_depth") != -1 or isinstance(p.get("needs_type_depth"), bool)]
    loose = [t["label"] for t in asked if _harnesses_whole(report, t) is False]
    if unknown:
        exceptions.append(_count(unknown, "target has unknown proof settings", "targets have unknown proof settings"))
    if off:
        exceptions.append("proving is off for " + _count(off, "target", "targets"))
    if lazy:
        exceptions.append(_count(lazy, "target does not check its proofs when built", "targets do not check their proofs when built"))
    if partial:
        exceptions.append(_count(partial, "crate leaves modules unproved", "crates leave modules unproved"))
    if partial_tests:
        exceptions.append(_count(partial_tests, "crate leaves test modules unproved", "crates leave test modules unproved"))
    if assumed:
        exceptions.append(_count(assumed, "target is proved only given axioms", "targets are proved only given axioms"))
    if narrow:
        exceptions.append(_count(narrow, "target is proved for one processor only", "targets are proved for one processor only"))
    if sliced:
        exceptions.append(_count(sliced, "crate is sliced, so its own theorem only says that its types check", "crates are sliced, so their own theorems only say that their types check"))
    if deep:
        exceptions.append(_count(deep, "target is proved from one type depth up only", "targets are proved from one type depth up only"))
    if loose:
        exceptions.append(_count(loose, "test runs on a harness whose proving is not fully on", "tests run on a harness whose proving is not fully on"))

    strange = [o for o in build.get("options") or [] if unknown_option(o)]
    if strange and mode != "checker":
        exceptions.append("the run used Bazel options that are not known to leave the build and the tests whole: " + " ".join(strange))
    exceptions += source_problems(report)

    tools = report.get("tools") or {}
    if not tools.get("bazel"):
        exceptions.append("Bazel's version is unknown")
    elif build.get("bazel_version") and build["bazel_version"] != tools["bazel"]:
        exceptions.append(f"Bazel {build['bazel_version']} ran the build, but `bazel --version` says {tools['bazel']}")
    elif tools.get("bazelversion_file") and tools["bazelversion_file"] != tools["bazel"]:
        exceptions.append(f"Bazel {tools['bazel']} ran, but .bazelversion names {tools['bazelversion_file']}")

    if state != "finished" or mode not in MODES:
        result = INCOMPLETE
    elif failed:
        result = FAILED
    elif incomplete:
        result = INCOMPLETE
    elif mode == "checker":
        result = CHECKED
    else:
        result = EXCEPTIONS if exceptions else ALL_CLEAR
    return {"result": result, "reasons": failed + incomplete + exceptions}


def evidence(report, target):
    """What a report shows for one of its targets, as one of EVIDENCE. A result that would
    back a citation is `unclear` when the report cannot say exactly which sources it is
    about, when the plan lacks the target, or when the build used an unknown option."""
    if target is None:
        return ABSENT
    if report.get("mode") == "checker":
        checks = target.get("checks") or {}
        if FAILED in checks.values():
            return FAILED
        return CHECKED_ONLY if checks and set(checks.values()) == {"passed"} else NOT_RUN
    if not target.get("requested") or target.get("build") not in (BUILT, FAILED):
        return NOT_RUN
    if target["build"] == FAILED or target.get("test") == FAILED:
        return FAILED
    if _is_test(target) and target.get("test") != "passed":
        return NOT_RUN
    build = report.get("build") or {}
    if (report.get("plan") or {}).get("ok") is not True:
        # Nothing says that the proof settings in the report are those of what was built.
        return UNCLEAR
    if target.get("planned") is False or source_problems(report) or not isinstance(build.get("options"), list) or any(unknown_option(o) for o in build["options"]):
        return UNCLEAR
    if target.get("role") not in _roles(target.get("rule")):
        return UNCLEAR
    if _is_test(target):
        # The harnesses' settings say that proving is on. That they were proved is the
        # outcome of their own builds in this report.
        by_label = {t.get("label"): t for t in report.get("targets") or []}
        whole = _harnesses_whole(report, target)
        proved = whole is None or (whole and all(evidence(report, by_label.get(h)) == PROVED for h in target["harnesses"]))
        return TESTS_PASSED if proved else TESTS_PASSED_UNPROVED
    if _carries_proofs(target):
        proving = target.get("proving") or {}
        # A sliced crate's own theorem only says that its types check (Rattle's ProofInfo).
        if proving.get("proved") is not True or proving.get("proves_on_build") is not True or proving.get("sliced") is not False:
            return BUILT_UNPROVED
        # A theorem that leaves modules of the crate out, assumes axioms, or holds for one
        # processor or from one type depth up is not the whole crate's: the citation has to
        # name the limit. Modules that only the tests have (`unproved_test_modules`) are
        # no part of that theorem.
        return PROVED if {key: proving.get(key) for key in ("unproved_modules", "axioms", "processor", "needs_type_depth")} == {key: WHOLE[key] for key in ("unproved_modules", "axioms", "processor", "needs_type_depth")} else PROVED_LIMITED
    return BUILT


# --- the file ---


def identify(report):
    """The report's id: the SHA-256 of its contents but for the id, as canonical JSON."""
    body = {key: value for key, value in report.items() if key != "id"}
    return "sha256:" + hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


def dump(report):
    """The report as JSON text, one target to a line."""
    head = json.dumps({key: value for key, value in report.items() if key != "targets"}, indent=1, ensure_ascii=False)
    lines = ",\n".join("  " + json.dumps(target, ensure_ascii=False) for target in report.get("targets", []))
    return head[: head.rindex("}")].rstrip() + ',\n "targets": [\n' + lines + ("\n" if lines else "") + " ]\n}\n"


def save(report, path):
    """Judges the report, stamps its id, and replaces the file in one step, from a
    temporary file that no other writer has."""
    report["verdict"] = judge(report)
    report["id"] = identify(report)
    handle, temporary = tempfile.mkstemp(dir=os.path.dirname(path) or ".", prefix=os.path.basename(path) + ".", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as f:
            f.write(dump(report))
        os.chmod(temporary, 0o644)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def claim(path):
    """Makes the report file, empty, and fails with FileExistsError when there is one
    already. A run never writes over a file that it did not make, so no report of an
    earlier run can stand at the path of a later one, whatever happens to the later one.
    Until the first report is written the file is empty, which `load` refuses."""
    os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644))


def load(path):
    """A report read from a file. Refuses one of another format, one whose contents do not
    give its id, and one whose stored verdict its contents do not give."""
    try:
        with open(path, encoding="utf-8") as f:
            report = json.load(f)
    except (OSError, ValueError) as error:
        raise Invalid(f"{path} cannot be read as a report: {error}") from error
    if not isinstance(report, dict) or report.get("schema") != SCHEMA:
        raise Invalid(f"{path} is not a report of the format {SCHEMA}")
    if not isinstance(report.get("targets"), list) or not all(isinstance(t, dict) and isinstance(t.get("label"), str) for t in report["targets"]):
        raise Invalid(f"{path} does not list its targets")
    if report.get("id") != identify(report):
        raise Invalid(f"{path} was changed after it was written: its contents do not give its id")
    try:
        judged = judge(report)
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise Invalid(f"{path} has a field of the wrong shape: {error!r}") from error
    if report.get("verdict") != judged:
        raise Invalid(f"{path} states a verdict that its contents do not give")
    return report


# --- the text ---


def _proving_words(target):
    proving = target.get("proving")
    if not isinstance(proving, dict):
        return "proof settings unknown"
    if proving.get("proved") is not True:
        return "PROVING OFF"
    words = "proving on"
    if proving.get("unproved_modules"):
        words += ", but for the modules " + ", ".join(proving["unproved_modules"])
    if proving.get("unproved_test_modules"):
        words += ", but for the test modules " + ", ".join(proving["unproved_test_modules"])
    if proving.get("proves_on_build") is not True:
        words += ", proofs not checked on build"
    if proving.get("axioms") != []:
        words += ", given the axioms " + ", ".join(proving.get("axioms") or ["(unknown)"])
    if proving.get("processor") != "":
        words += f", for the processor {proving.get('processor') or '(unknown)'} only"
    if proving.get("sliced") is not False:
        words += ", sliced (its own theorem only says that its types check)"
    if proving.get("needs_type_depth") != -1:
        words += f", from type depth {proving.get('needs_type_depth')} up"
    return words


def _outcome_words(report, target):
    if report.get("mode") == "checker":
        checks = target.get("checks")
        return "; ".join(f"{dev.rsplit(':', 1)[-1]} {outcome}" for dev, outcome in checks.items()) if checks else "no checker" if checks == {} else "not run"
    words = target.get("build") or NOT_RUN
    if target.get("build_detail"):
        words += f" ({target['build_detail']})"
    if target.get("role") == TEST:
        status = f" ({target['test_status']})" if target.get("test_status") not in (None, "PASSED") else ""
        # What the harnesses' rules say. Whether they were built is on their own lines.
        harness = {True: "harness proving on", False: "HARNESS PROVING NOT FULLY ON"}.get(target.get("harness_proving"), "harness settings unknown") if "harness_proving" in target else "no harness"
        cached = ", result taken from Bazel's cache" if target.get("test_cached") else ""
        words += f"; tests {target.get('test') or NOT_RUN}{status}{cached}; {harness}"
    return words


def _changes(state_of):
    if not state_of.get("revision"):
        return "unknown"
    describe = f" ({state_of['describe']})" if state_of.get("describe") and not state_of["revision"].startswith(state_of["describe"]) else ""
    dirty = state_of.get("dirty")
    changes = "uncommitted changes unknown" if dirty is None else "no uncommitted changes" if not dirty else f"{_uncapped(dirty)} UNCOMMITTED CHANGES"
    moved = ", CHANGED DURING THE RUN" if state_of.get("changed_during_run") else ""
    other = ", NOT THE CHECKOUT THE BUILD READ" if state_of.get("confirmed_by_build") is False else ""
    return f"{state_of['revision']}{describe}, {changes}{moved}{other}"


def render(report, everything=False):
    """The report as text. With `everything`, the targets that build no crate and run no
    test are listed too; a target that failed, did not run or was left out always is."""
    verdict = judge(report)
    source, tools, build, scope = (report.get(k) or {} for k in ("source", "tools", "build", "scope"))
    check, host_of = report.get("rules_check") or {}, report.get("host") or {}
    targets = report.get("targets") or []
    asked = [t for t in targets if t.get("requested")]
    checker = report.get("mode") == "checker"
    lines = [f"Rattle proof report {report.get('id')}", f"Format: {report.get('schema')}", "", f"Verdict: {verdict['result'].upper()}"]
    lines += [f"  - {reason}" for reason in verdict["reasons"]]
    # What did run, which the mode alone does not say.
    tried = [outcome for t in targets for outcome in (t.get("checks") or {}).values() if outcome in ("passed", FAILED)]
    if checker:
        what = "the checker only (bazel run NAME.dev): no verdict, nothing proved" if tried else "nothing: no checker trial ran (asked for: the checker only, bazel run NAME.dev)"
    else:
        what = "the proved build and the tests (bazel test)" if build.get("ran") else "nothing: Bazel did not start (asked for: the proved build and the tests, bazel test)"
    ended = {"running": "did not end", "interrupted": f"interrupted {report.get('ended')}"}.get(report.get("state"), f"finished {report.get('ended')}")
    exit_words = (f"ran {len(tried)} checker trials" if tried else "ran no checker") if checker else "did not run" if not build.get("ran") else f"exit code {build.get('exit')}" + (f" {build['exit_name']}" if build.get("exit_name") else "")
    avx2 = {True: "yes", False: "NO"}.get(host_of.get("avx2"), "unknown")
    actions = build.get("actions") or {}
    how = ", ".join(f"{count} {name}" for name, count in actions.items() if name != "executed")
    lines += [
        "",
        f"What ran:    {what}",
        f"Run:         started {report.get('started')}, {ended}",
        f"Exograph:    {_changes(source.get('exograph') or {})}",
        f"Rattle:      {_changes(source.get('rattle') or {})}",
        f"Compiler:    build/rattle, SHA-256 {(source.get('rattle') or {}).get('compiler_sha256') or 'unknown'}",
        f"Bazel:       {tools.get('bazel') or 'unknown'} (.bazelversion {tools.get('bazelversion_file') or 'unknown'}), {exit_words}",
        f"Machine:     {host_of.get('system')} {host_of.get('machine')}, AVX2 {avx2}",
        f"Asked for:   {' '.join(scope.get('patterns') or [])}" + (f", but for {' '.join(scope['exclude'])}" if scope.get("exclude") else ""),
    ]
    if not checker:
        lines.append(f"Options:     {' '.join(build.get('options') or []) or 'none recorded'}")
    if actions:
        # Bazel counts an action under each runner that took part, so these overlap.
        lines.append(f"Actions:     {actions.get('executed', 0)} executed" + (f". Bazel's counts by runner, which are not parts of that number: {how}" if how else ""))
    check_words = "did not run" if not check.get("ran") else check.get("summary") or f"exit code {check.get('exit')}"
    lines.append(f"Rules check: {check_words} ({rules_path(report)} reads the BUILD files; it proves nothing)")
    lines += [f"  - {problem}" for problem in check.get("problems") or []]
    if not (report.get("plan") or {}).get("ok"):
        lines.append(f"Plan:        Bazel could not list the targets: {(report.get('plan') or {}).get('error')}")
    lines += [
        "",
        "Not in this report: what cargo builds and tests (ordinary CI). A proved Rattle build",
        "says nothing about the program cargo builds, and a cargo test proves nothing here.",
        "Each line below is about one target. None of them is a claim about all of Exograph.",
    ]

    def tally(found, key, words):
        return ", ".join(f"{sum(t.get(key) == word for t in found)} {word}" for word in words)

    tests = [t for t in asked if t.get("role") == TEST]
    left = [t for t in targets if not t.get("requested")]
    lines += ["", f"Targets: {len(targets)} in the module, {len(asked)} asked for, {len(left)} left out"]
    if not checker:
        lines.append(f"Builds:  {tally(asked, 'build', (BUILT, FAILED, NOT_RUN))}")
        lines.append(f"Tests:   {tally(tests, 'test', ('passed', FAILED, NOT_RUN))}")

    def section(title, found, words):
        if found:
            lines.extend(["", f"{title} ({len(found)})"])
            lines.extend(f"  {t['label']}  {words(t)}" for t in found)

    def outcome(target):
        return _outcome_words(report, target)

    if not checker:
        section("Failed", [t for t in asked if FAILED in (t.get("build"), t.get("test"))], outcome)
        section("Not run", [t for t in asked if t.get("build") not in (BUILT, FAILED) or (t.get("role") == TEST and t.get("test") not in ("passed", FAILED))], outcome)
    section("Left out", left, lambda t: t.get("left_out") or "left out")
    section("Ran, though the plan lacks them", [t for t in asked if t.get("planned") is False], outcome)
    harnesses = [t for t in asked if t.get("role") == HARNESS and (t.get("proving") or {}).get("proved") is not True]
    strangers = [t for t in asked if t.get("rule") not in KNOWN_RULES]
    section("Of a rule class this tool does not know", strangers, lambda t: f"{t.get('rule') or 'unknown'}; {outcome(t)}")
    section("Test harnesses with proving off", harnesses, outcome)
    section("Crates", [t for t in asked if t.get("role") == CRATE], lambda t: f"{_proving_words(t)}; {outcome(t)}")
    if not checker:
        section("Tests", tests, outcome)
    if everything:
        shown = (CRATE, TEST)
        section("Other targets", [t for t in asked if t.get("role") not in shown], lambda t: (f"{_proving_words(t)}; " if _carries_proofs(t) else "") + outcome(t))
    return "\n".join(lines) + "\n"


def citation(report, label):
    """One target's evidence, for a row of the assurance table (rattle/assurance/)."""
    target = next((t for t in report["targets"] if t["label"] == label), None)
    cited = {"label": label, "evidence": evidence(report, target)}
    if target is not None:
        cited["role"] = target.get("role")
        for key in ("build", "test", "left_out", "harnesses", "harness_proving", "checks"):
            if key in target:
                cited[key] = target[key]
        if isinstance(target.get("proving"), dict):
            cited["unproved_modules"] = target["proving"].get("unproved_modules", [])
            cited["unproved_test_modules"] = target["proving"].get("unproved_test_modules", [])
            cited["axioms"] = target["proving"].get("axioms")
            cited["processor"] = target["proving"].get("processor")
            cited["sliced"] = target["proving"].get("sliced")
            cited["needs_type_depth"] = target["proving"].get("needs_type_depth")
    return cited


def cite(report, labels):
    source = report.get("source") or {}
    return {
        "report": report["id"],
        "schema": report["schema"],
        "state": report.get("state"),
        "mode": report.get("mode"),
        "verdict": report["verdict"]["result"],
        "exograph": (source.get("exograph") or {}).get("revision"),
        "exograph_uncommitted_changes": (source.get("exograph") or {}).get("dirty"),
        "rattle": (source.get("rattle") or {}).get("revision"),
        "rattle_uncommitted_changes": (source.get("rattle") or {}).get("dirty"),
        "compiler_sha256": (source.get("rattle") or {}).get("compiler_sha256"),
        "source_problems": source_problems(report),
        "citations": [citation(report, label) for label in labels],
    }


def render_citations(cited):
    lines = [f"report {cited['report']} ({cited['state']}, {cited['verdict']})", f"exograph {cited['exograph'] or 'unknown'}, rattle {cited['rattle'] or 'unknown'}"]
    lines += [f"sources: {problem}" for problem in cited["source_problems"]]
    for one in cited["citations"]:
        notes = []
        if one.get("unproved_modules"):
            notes.append("modules not proved: " + ", ".join(one["unproved_modules"]))
        if one.get("unproved_test_modules"):
            notes.append("test modules not proved: " + ", ".join(one["unproved_test_modules"]))
        if one.get("axioms"):
            notes.append("axioms: " + ", ".join(one["axioms"]))
        if one.get("role") == HARNESS:
            notes.append("a test harness, whose theorem may be empty: cite the crate and the test")
        if one.get("processor"):
            notes.append("processor: " + one["processor"])
        if one.get("sliced"):
            notes.append("sliced")
        if one.get("needs_type_depth", -1) != -1:
            notes.append(f"from type depth {one['needs_type_depth']} up")
        if one.get("left_out"):
            notes.append(one["left_out"])
        lines.append(f"{one['label']}: {one['evidence']}" + (f" ({'; '.join(notes)})" if notes else ""))
    return "\n".join(lines) + "\n"


# --- the run ---


class Runner:
    """Runs one command at a time and passes an interruption on to it. Each command gets a
    process group of its own, so that it is interrupted once, by this, and not a second
    time by the terminal."""

    def __init__(self):
        self.child = None
        self.interrupted = False
        self.told = None
        self.cut = False

    def install(self):
        for number in SIGNALS:
            signal.signal(number, self._on_signal)

    def _on_signal(self, *_):
        self.interrupted = True
        self._tell()

    def _tell(self):
        child = self.child
        if child is not None and child.returncode is None and self.told is not child:
            # Marked first, so that a second signal that arrives during the call does not
            # send a second interruption; unmarked again if the system refuses.
            self.told = child
            try:
                os.killpg(child.pid, signal.SIGINT)
            except OSError:
                # Not told: whatever it ends with is its own result.
                self.told = None

    def call(self, argv, cwd, capture=False, always=False):
        """(exit code, stdout, stderr) of a command; the code is None if it did not start.
        After an interruption nothing starts but a command that `always` does. `cut` says
        afterwards whether this command was told to stop: its result is then no result.
        A signal that comes when the command has ended does not take its result away."""
        self.cut = False
        if self.interrupted and not always:
            return None, "", ""
        print("+ " + shlex.join(argv), file=sys.stderr, flush=True)
        pipe = subprocess.PIPE if capture else None
        try:
            self.child = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=pipe, stderr=pipe, text=True, errors="replace", start_new_session=True)
        except OSError as error:
            return None, "", str(error)
        if self.interrupted and not always:
            self._tell()
        child = self.child
        out, err = child.communicate()
        # `_tell` tells only a child that has no exit code yet.
        self.cut = self.told is child
        code, self.child = child.returncode, None
        return code, out or "", err or ""


def _query(patterns, exclude):
    words = " ".join(f'"{p}"' for p in patterns)
    left = " except set(" + " ".join(f'"{p}"' for p in exclude) + ")" if exclude else ""
    return f"kind(rule, set({words}){left})"


def _last_lines(text, redact, count=6):
    return redact("\n".join(text.strip().splitlines()[-count:]))[:1200]


LOCATION_END = re.compile(r"/BUILD\.bazel:\d+:\d+: source file ")
LOCATION = re.compile(r"(/.*)/BUILD\.bazel:\d+:\d+: source file \S+")


def _folder_named(location):
    """The folder of the file that `bazel query --output=location` names, with the links
    on the way to the folder followed. Not the folder of what the file itself may link
    to: a BUILD file that is a link into another checkout is still this folder's."""
    lines = [line for line in location.splitlines() if line.strip()]
    found = LOCATION.fullmatch(lines[0]) if len(lines) == 1 else None
    # A folder's name may hold a colon, and what not. Read from the end of the line, and
    # only when one reading is possible.
    if not found or LOCATION_END.search(found.group(1) + "/"):
        return None
    return os.path.realpath(found.group(1))


def destination(path):
    """Where a report goes: the folder that the path names now, with its links followed
    as the system follows them, and the file's name in it."""
    return os.path.join(os.path.realpath(os.path.dirname(path) or "."), os.path.basename(path))


def run(args, runner, out=None):
    """Runs the steps and writes the report after each. None when the report file exists
    already: nothing is run then, and the file is left as it is."""
    module = os.path.realpath(args.module)
    # The folder as it is now: a link on the way to it that moves during the run (Bazel
    # moves `bazel-bin`) must not move the report to where another file is.
    out = out or destination(args.out)
    try:
        claim(out)
    except FileExistsError:
        return None
    try:
        return _run(args, runner, module, out)
    finally:
        signal.pthread_sigmask(signal.SIG_UNBLOCK, SIGNALS)


def _run(args, runner, module, out):
    report = {
        "schema": SCHEMA,
        "id": None,
        "state": "running",
        "mode": args.mode,
        "started": _now(),
        "ended": None,
        "scope": {"patterns": args.patterns or [ALL], "exclude": args.exclude},
        "source": {"exograph": None, "rattle": None},
        "tools": {"bazel": None, "bazelversion_file": None},
        "host": None,
        "rules_check": {"ran": False},
        "plan": {"ok": False, "error": None},
        "build": {"ran": False},
        "verdict": None,
        "targets": [],
    }
    # First of all, before this reads a file or starts a program.
    save(report, out)

    base = shlex.split(args.bazel)
    flags = shlex.split(args.bazel_flags)
    # The queries load the modules that the build loads: `query` takes those options only.
    query_flags = [f for f in flags if f.split("=")[0] in MODULE_OPTIONS]
    patterns = report["scope"]["patterns"]
    redact = Redactor(module)
    try:
        with open(os.path.join(module, ".bazelversion"), encoding="utf-8") as f:
            report["tools"]["bazelversion_file"] = f.read().strip()
    except OSError:
        pass
    report["host"] = host()
    leftover = bazel_leftovers(module, out)
    report["source"]["exograph"] = dict(source_state(module, leftover), changed_during_run=None, inputs_not_in_git=None)
    _, said, _ = runner.call(base[:1] + ["--version"], module, capture=True)
    report["tools"]["bazel"] = said.strip().removeprefix("bazel ") or None
    save(report, out)

    check = os.path.join(module, "rattle", "check.py")
    if os.path.isfile(check):
        code, said, problems = runner.call([sys.executable, check], module, capture=True)
        if code is not None and not runner.cut:
            report["rules_check"] = {"ran": True, "exit": code, "summary": redact(said.strip().splitlines()[-1]) if said.strip() else None,
                                     "problems": [redact(line) for line in problems.splitlines() if line.strip()][:200]}
    save(report, out)

    # Rattle's folder and its state come before the plan, which Rattle's macros make: a
    # checkout that moves after this is one that changed during the run.
    code, said, _ = runner.call(base + ["query", *query_flags, "--output=location", "@rattle//:BUILD.bazel"], module, capture=True)
    rattle = _folder_named(said) if code == 0 else None
    redact.add(rattle, "$RATTLE")
    report["source"]["rattle"] = dict(rattle_state(rattle), changed_during_run=None, inputs_not_in_git=None, confirmed_by_build=None)
    save(report, out)
    # From here on Bazel is told to read the Rattle checkout that was just recorded, after
    # whatever else it is given: the last such option is the one it takes. So the plan,
    # the list of inputs and the build are of one checkout, also if the path that the
    # caller gave comes to name another.
    bound = [f"--override_module=rattle={rattle}"] if rattle else []
    query_flags += bound

    rules = {}
    code, said, error = runner.call(base + ["query", *query_flags, "--output=streamed_jsonproto", f"kind(rule, {ALL})"], module, capture=True)
    # What a failed query still printed is kept: those targets are known, and must be listed.
    rules, unread = read_plan(said) if code is not None else ({}, [])
    report["plan"] = {"ok": code == 0 and not unread, "error": None}
    if code != 0:
        report["plan"]["error"] = f"bazel query ended with exit code {code}: {_last_lines(error, redact)}"
    elif unread:
        # The targets are kept, with proof settings that nobody read.
        report["plan"]["error"] = f"the query left rules or attributes out: {redact(unread[0])}" + (f", and {len(unread) - 1} more like it" if len(unread) > 1 else "")
    asked = set()
    if rules:
        code, said, error = runner.call(base + ["query", *query_flags, "--output=label", _query(patterns, args.exclude)], module, capture=True)
        if code == 0:
            asked = set(_lines(said))
        else:
            report["plan"].update(ok=False, error=report["plan"]["error"] or f"bazel query of the requested targets ended with exit code {code}: {_last_lines(error, redact)}")
        report["targets"] = plan_targets(rules, asked, patterns)
        report["plan"]["targets"], report["plan"]["labels_sha256"] = inventory(report["targets"])
        known = build_files(module)
        packages = {label[2:].partition(":")[0] for label in rules}
        report["plan"]["build_files_not_in_plan"] = None if known is None else [package for package in known if package not in packages]
        # What Bazel reads for these targets and git does not hold: `git status` cannot see
        # it. The sources, the BUILD and .bzl files that define the packages, and the
        # files at the module's root that Bazel reads by itself. The options that decide
        # which dependencies a query follows are given here, so that no .bazelrc decides.
        code, said, _ = runner.call(base + ["query", *query_flags, *WHOLE_QUERY, "--output=label", f'kind("source file", deps({ALL})) + buildfiles(deps({ALL}))'], module, capture=True)
        if code == 0:
            read_by_bazel = _lines(said)
            listed = set(read_by_bazel)
            # A list without the BUILD file of each package of the plan, or without a
            # file of Rattle, is not the list of what the build reads.
            whole = all(f"//{package}:BUILD.bazel" in listed or f"//{package}:BUILD" in listed for package in packages)
            of_rattle = any(label.partition("//")[0].lstrip("@").rstrip("+~") == "rattle" for label in read_by_bazel)
            read_by_bazel += ["//:" + name for name in MODULE_FILES if os.path.lexists(os.path.join(module, name))]
            # The rules check is no Bazel target: it is a file, and it reads what is under
            # rattle/crates, through links too. Every file it can reach there is looked at.
            reached = files_under(module, "rattle/crates")
            read_by_bazel += ["//:rattle/check.py"] + ["//:" + path for path in reached or []]
            outside = inputs_not_in_git(read_by_bazel, {"": (module, []), **({"rattle": (rattle, ["build/rattle"])} if rattle else {})})
            report["source"]["exograph"]["inputs_not_in_git"] = outside[""] if whole and reached is not None else None
            report["source"]["rattle"]["inputs_not_in_git"] = outside.get("rattle") if of_rattle else None
        if rattle:
            # The plan is made by Rattle's macros. An option that only the queries get (a
            # repository override in a .bazelrc, say) can point them at another checkout
            # than the one recorded, so they are asked again, with the options they had.
            code, said, _ = runner.call(base + ["query", *query_flags, "--output=location", "@rattle//:BUILD.bazel"], module, capture=True)
            still = _folder_named(said) if code == 0 else None
            if still != rattle:
                report["plan"].update(ok=False, error=report["plan"]["error"] or "the queries that gave the plan did not read the recorded Rattle checkout: asked again, Bazel "
                                      + (f"names {redact(still)}" if still else "could not say where Rattle is"))
    save(report, out)

    wanted = [t for t in report["targets"] if t["requested"]]
    # The effective options of the build, or of each checker trial: None where unknown.
    started, trials = False, []
    folder = tempfile.mkdtemp(prefix="proof-report-")
    events = os.path.join(folder, "events.json")
    try:
        if args.mode == "checker":
            crates = [t for t in wanted if t["role"] == CRATE]
            for target in crates:
                target["checks"] = {dev: NOT_RUN for dev in checkers(rules, target)}
            report["build"]["command"] = redact(shlex.join([os.path.basename(base[0]), *base[1:], "run", *flags, *bound, "NAME.dev"]))
            # The effective options of every trial, those of a .bazelrc included, from
            # the trial's own build events. Null until a trial gave them, and for good
            # once a trial did not.
            seen_options, report["build"]["options"] = [], None
            save(report, out)
            for target in crates:
                for dev in target["checks"]:
                    if os.path.lexists(events):
                        os.remove(events)
                    code, _, _ = runner.call(base + ["run", *flags, *bound, f"--build_event_json_file={events}", dev], module)
                    started = started or code is not None
                    # Whether this trial itself was told to stop. A signal that comes
                    # when it has ended is of the next step, and it keeps its outcome.
                    ended = code is not None and not runner.cut
                    if code is not None:
                        # A trial that was interrupted says nothing, its options included.
                        effective = read_events(events)["options"] if ended else None
                        trials.append(effective)
                        if effective is None:
                            seen_options = None
                        elif seen_options is not None:
                            seen_options += [o for o in effective if o not in seen_options and not o.startswith("--build_event_json_file=")]
                        report["build"]["options"] = None if seen_options is None else [redact(o) for o in seen_options]
                    if ended:
                        # A pass is a trial that ran the checker: its own events give its
                        # options, and all of them are known to leave it whole
                        # (`--script_path` in a .bazelrc makes `bazel run` write a script,
                        # run nothing and exit 0).
                        ran = effective is not None and not any(unknown_option(o) for o in effective if not o.startswith("--build_event_json_file="))
                        target["checks"][dev] = FAILED if code != 0 else "passed" if ran else NOT_RUN
                    # After each trial: a tool that is killed in the next one keeps this one.
                    save(report, out)
        elif wanted or not report["plan"]["ok"]:
            command = base + ["test", *flags, *bound, f"--build_event_json_file={events}", "--", *patterns, *("-" + p for p in args.exclude)]
            code, _, error = runner.call(command, module)
            started = code is not None
            said = [os.path.basename(command[0]), *(c for c in command[1:] if not c.startswith("--build_event_json_file="))]
            report["build"] = {"ran": code is not None, "exit": code, "command": redact(shlex.join(said))}
            if code is None and error:
                report["build"]["error"] = redact(error)
            read = read_events(events)
            trials.append(read["options"])
            apply_events(report, read, redact)
            # Before anything else can hang or be killed: the outcomes are in the file.
            save(report, out)
    finally:
        shutil.rmtree(folder, ignore_errors=True)

    if started and rattle:
        # Confirmed when the effective options of the build (of every checker trial), from
        # its own events, name the recorded checkout last. False when one names another,
        # or when the output base, which holds what Bazel resolved last, has another.
        # Unknown when options are missing: that is no sign of another checkout.
        def names(options):
            named = [o.split("=", 2)[2] for o in options if o.startswith("--override_module=rattle=")]
            return bool(named) and os.path.realpath(os.path.join(module, named[-1])) == os.path.realpath(rattle)

        said_so = [None if options is None else names(options) for options in trials]
        code, said, _ = runner.call(base + ["info", "output_base"], module, capture=True, always=True)
        used = built_rattle(said.strip().splitlines()[-1]) if code == 0 and said.strip() else None
        if False in said_so or (used is not None and used != os.path.realpath(rattle)):
            report["source"]["rattle"]["confirmed_by_build"] = False
        elif said_so and None not in said_so:
            report["source"]["rattle"]["confirmed_by_build"] = True

    # A checkout that moved under the run is not what its revision says was built.
    kept = ("revision", "describe", "dirty", "compiler_sha256")
    for key, now in (("exograph", source_state(module, leftover)), ("rattle", rattle_state(rattle))):
        was = report["source"][key]
        was["changed_during_run"] = now != {name: was[name] for name in kept if name in was}
    # Here every step has ended. A signal until now is an interruption. One from now on
    # waits until the report is written, so that the file says what happened.
    signal.pthread_sigmask(signal.SIG_BLOCK, SIGNALS)
    report["state"] = "interrupted" if runner.interrupted else "finished"
    report["ended"] = _now()
    save(report, out)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], epilog="See toolchain/REPORT.md for the format and the exit codes.")
    commands = parser.add_subparsers(dest="command", required=True)
    running = commands.add_parser("run", help="prove and test with Bazel, and write a report")
    running.add_argument("--out", required=True, metavar="FILE", help="where the report goes, as JSON")
    running.add_argument("--mode", choices=MODES, default="proved", help="proved: bazel test, the proved build (default). checker: each crate's NAME.dev trial, no verdict")
    running.add_argument("--bazel", metavar="COMMAND", default="bazel", help="the bazel command, with its startup options")
    running.add_argument("--bazel-flags", metavar="FLAGS", default="", help="options of `bazel test` (or `run`), after the verb, written with =")
    running.add_argument("--exclude", metavar="PATTERN", action="append", default=[], help="targets to leave out; the report lists them")
    running.add_argument("--module", metavar="DIR", default=MODULE, help="the Bazel module to report on (default: the repository root)")
    running.add_argument("patterns", nargs="*", metavar="PATTERN", help=f"targets to ask for (default: {ALL})")
    showing = commands.add_parser("show", help="print a report, and exit with its verdict")
    showing.add_argument("report")
    showing.add_argument("--all", action="store_true", help="list every target, not only crates, tests and what went wrong")
    citing = commands.add_parser("cite", help="print the evidence of single targets, for the assurance table")
    citing.add_argument("report")
    citing.add_argument("labels", nargs="+", metavar="LABEL")
    citing.add_argument("--json", action="store_true", help="print JSON")
    args = parser.parse_args(argv)

    if args.command == "run":
        for pattern in args.patterns + args.exclude:
            if not PATTERN.fullmatch(pattern) or pattern.startswith("-"):
                parser.error(f"{pattern!r} is no target pattern (leave targets out with --exclude)")
        try:
            words = shlex.split(args.bazel), shlex.split(args.bazel_flags)
        except ValueError as error:
            parser.error(f"--bazel or --bazel-flags cannot be split into words: {error}")
        if not words[0]:
            parser.error("--bazel names no command")
        runner = Runner()
        runner.install()
        out = destination(args.out)
        try:
            report = run(args, runner, out)
        except OSError as error:
            print(f"the report cannot be written: {error}", file=sys.stderr)
            return INVALID_EXIT
        if report is None:
            print(f"{out} exists already, and a run never writes over a file: nothing was run. Give another file, or remove that one.", file=sys.stderr)
            return INVALID_EXIT
        sys.stdout.write(render(report))
        print(f"report written to {out}", file=sys.stderr)
        if destination(args.out) != out:
            print(f"{args.out} names another folder now than when the run started: the report is not there", file=sys.stderr)
        return EXIT_CODES[report["verdict"]["result"]]
    try:
        report = load(args.report)
    except Invalid as error:
        print(f"INVALID: {error}", file=sys.stderr)
        return INVALID_EXIT
    if args.command == "show":
        sys.stdout.write(render(report, everything=args.all))
        return EXIT_CODES[report["verdict"]["result"]]
    cited = cite(report, args.labels)
    sys.stdout.write(json.dumps(cited, indent=1) + "\n" if args.json else render_citations(cited))
    return 0 if all(one["evidence"] in BACKED for one in cited["citations"]) else 1


if __name__ == "__main__":
    sys.exit(main())
