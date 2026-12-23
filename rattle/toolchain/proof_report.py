#!/usr/bin/env python3
"""Records what one run of the Rattle build proved, and from which sources (issue #432).

On the Rattle builder, from rattle/:

    python3 toolchain/proof_report.py run --out REPORT.json      # prove, test, and record
    python3 toolchain/proof_report.py show REPORT.json           # print a report again
    python3 toolchain/proof_report.py cite REPORT.json LABEL...  # one target's evidence

`run` asks Bazel for every target of the module and its proof settings, runs the rules
check (rt/check.py), then `bazel test` on the targets asked for (all of `//...` unless
patterns are given), and writes the report: the revisions of Exograph and Rattle, the
compiler's digest, Bazel's version, the machine, and for every target what happened to
it. With `--mode checker` it runs each crate's `NAME.dev` trial instead, which gives no
verdict. It never runs cargo: what ordinary CI checks is not in a report.

The report is written before Bazel starts and again as the run goes on, so a run that is
interrupted or killed leaves a report that says so. Only a finished run in which every
target was built proved and every test passed, on committed sources, is "all clear".
The exit code is 0 for all clear, 1 for a failure, 3 for an incomplete run, 4 for a run
that passed with exceptions, 5 for a checker run, and 2 for a report that cannot be read.

Startup options go in --bazel and the options of `test` in --bazel-flags, written with
`=`, as for rt/check.py. toolchain/REPORT.md describes the format.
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
import subprocess
import sys
import tempfile
import time

MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCHEMA = "exograph-rattle-proof-report/1"

FIELDS = ("schema", "id", "state", "mode", "started", "ended", "scope", "source", "tools", "host", "rules_check", "plan", "build", "verdict", "targets")
TARGET_FIELDS = ("label", "rule", "role", "requested", "planned", "left_out", "proving", "harness_proved", "build", "build_detail", "test", "test_status", "test_cached", "checks")
MODES = ("proved", "checker")
ALL_CLEAR, FAILED, INCOMPLETE, EXCEPTIONS, CHECKED = "all clear", "failed", "incomplete", "passed with exceptions", "checked only"
RESULTS = (ALL_CLEAR, FAILED, INCOMPLETE, EXCEPTIONS, CHECKED)
EXIT_CODES = {ALL_CLEAR: 0, FAILED: 1, INCOMPLETE: 3, EXCEPTIONS: 4, CHECKED: 5}
INVALID_EXIT = 2

# What `cite` says of one target. Only the first four back a citation.
PROVED, TESTS_PASSED, TESTS_PASSED_UNPROVED, BUILT = "proved", "tests passed", "tests passed, harness unproved", "built"
BUILT_UNPROVED, CHECKED_ONLY, UNCLEAR, NOT_RUN, ABSENT = "built, not proved", "checked only", "unclear", "not run", "not in the report"
EVIDENCE = (PROVED, TESTS_PASSED, TESTS_PASSED_UNPROVED, BUILT, BUILT_UNPROVED, CHECKED_ONLY, UNCLEAR, FAILED, NOT_RUN, ABSENT)
BACKED = (PROVED, TESTS_PASSED, TESTS_PASSED_UNPROVED, BUILT)

# A target that carries proofs has one of the first two roles.
CRATE, HARNESS, TEST, OTHER = "crate", "harness", "test", "other"
ALL = "//..."

# Options of `query` that decide which modules Bazel loads. `query` refuses the options
# of a build, so only these are taken from --bazel-flags.
MODULE_OPTIONS = ("--override_module", "--override_repository", "--registry", "--lockfile_mode", "--repository_cache", "--distdir")
# Options that leave part of the build or of the tests out. A run with one is not all clear.
NARROWS_WITH_VALUE = ("output_groups", "test_filter", "test_tag_filters", "build_tag_filters", "test_size_filters", "test_lang_filters", "test_timeout_filters", "test_arg")
NARROWS_WHEN_ON = ("build_tests_only", "check_tests_up_to_date", "check_up_to_date", "compile_one_dependency")
NARROWS_WHEN_OFF = ("build", "analyze", "run_validations")
# Why Bazel dropped a target, where that is a failure and not a target it never reached.
FAILED_ABORTS = ("ANALYSIS_FAILURE", "LOADING_FAILURE", "INTERNAL", "OUT_OF_MEMORY", "REMOTE_ENVIRONMENT_FAILURE", "TIME_OUT")
UNRUN_TESTS = ("NO_STATUS", "TOOL_HALTED_BEFORE_TESTING")
PATTERN = re.compile(r"[@/:A-Za-z0-9_.+=~*-]+")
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


class Redactor:
    """Rewrites the paths of this machine: a report is published, and must name no home."""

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
        return text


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
    try:
        done = subprocess.run(["git", "-C", folder, *args], capture_output=True, text=True, env=dict(os.environ, GIT_OPTIONAL_LOCKS="0"))
    except OSError:
        return None
    return done.stdout.rstrip("\n") if done.returncode == 0 else None


def source_state(folder, ignore=()):
    """The commit a folder is at, and its uncommitted changes as `git status` lines but for
    the untracked paths in `ignore` (relative to the checkout's top)."""
    unknown = {"revision": None, "describe": None, "dirty": None}
    top = _git(folder, "rev-parse", "--show-toplevel") if folder and os.path.isdir(folder) else None
    revision = _git(folder, "rev-parse", "HEAD") if top else None
    status = _git(top, "status", "--porcelain=v1", "--untracked-files=all") if revision else None
    if status is None:
        return unknown
    dirty = [line for line in status.splitlines() if not (line.startswith("?? ") and line[3:] in ignore)]
    if len(dirty) > 50:
        dirty = dirty[:50] + [f"... and {len(dirty) - 50} more"]
    return {"revision": revision, "describe": _git(folder, "describe", "--tags", "--always"), "dirty": dirty}


def bazel_leftovers(module, out):
    """The untracked paths under a checkout that a run itself makes: Bazel's links and lock
    file at the module's root, and the report."""
    top = _git(module, "rev-parse", "--show-toplevel")
    if not top:
        return ()
    found = []
    for name in os.listdir(module):
        full = os.path.join(module, name)
        if name == "MODULE.bazel.lock" or (name.startswith("bazel-") and os.path.islink(full)):
            found.append(full)
    found += [out, out + ".tmp"]
    top = os.path.realpath(top)
    inside = [os.path.join(os.path.realpath(os.path.dirname(p)), os.path.basename(p)) for p in found]
    return tuple(os.path.relpath(p, top) for p in inside if p.startswith(top + os.sep))


def rattle_state(rattle):
    state = source_state(rattle)
    compiler = os.path.join(rattle, "build", "rattle") if rattle else ""
    state["compiler_sha256"] = sha256_of(compiler) if os.path.isfile(compiler) else None
    return state


# --- what Bazel says the module holds ---


def _attribute(rule, name):
    for attribute in rule.get("attribute", []):
        if attribute.get("name") == name:
            if "booleanValue" in attribute:
                return attribute["booleanValue"]
            if attribute.get("type") == "STRING_LIST" or "stringListValue" in attribute:
                return list(attribute.get("stringListValue", []))
            return attribute.get("stringValue")
    return None


def read_plan(text):
    """The rules of `bazel query --output=streamed_jsonproto`, by label, with the attributes
    that say what is proved."""
    rules = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        target = json.loads(line)
        if target.get("type") != "RULE":
            continue
        rule = target["rule"]
        rules[rule["name"]] = {
            "rule": rule.get("ruleClass", ""),
            "made_by": _attribute(rule, "generator_function"),
            "tags": _attribute(rule, "tags") or [],
            "proved": _attribute(rule, "proved"),
            "unproved": _attribute(rule, "unproved") or [],
            "proves_on_build": _attribute(rule, "proves_on_build"),
            "with_tests": _attribute(rule, "with_tests"),
            "harnesses": [h for h in (_attribute(rule, "harness"), _attribute(rule, "io_harness")) if h],
        }
    return rules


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


def plan_targets(rules, asked, patterns):
    """The report's targets, before anything ran, with whether the run asks for each and
    what its rule says about proving: every rule but the two that Rattle's macros derive
    from a crate and tag `manual`. NAME.tests is the crate with its tests, which building
    NAME proves (bazel/proofs.bzl puts its checks among NAME's), and whose unproved modules
    are recorded on NAME; NAME.dev is the checker. Either is listed only when it is asked
    for by name."""
    twins = {r["with_tests"] for r in rules.values() if r["with_tests"] in rules}
    explicit = _explicit(patterns)
    targets = []
    for label in sorted(rules):
        rule = rules[label]
        if (label in twins or rule["rule"] == "_dev") and label not in explicit:
            continue
        manual = "manual" in rule["tags"]
        target = {"label": label, "rule": rule["rule"], "role": OTHER, "requested": label in asked and (not manual or label in explicit)}
        carries = isinstance(rule["proved"], bool) and rule["rule"] != "_dev"
        if carries:
            target["role"] = HARNESS if rule["made_by"] == "rattle_test" else CRATE
        elif rule["rule"].endswith("_test"):
            target["role"] = TEST
        if not target["requested"]:
            target["left_out"] = "tagged manual, which a wildcard skips" if label in asked else "outside the requested targets"
        if carries:
            twin = rules.get(rule["with_tests"]) or {}
            own = rule["unproved"]
            # A crate whose NAME.tests the plan lacks has settings nobody read: `proving` is null.
            target["proving"] = None if rule["with_tests"] and not twin else {
                "proved": rule["proved"] and twin.get("proved", True) is True,
                "unproved_modules": own,
                "unproved_test_modules": [m for m in twin.get("unproved", []) if m not in own],
                "proves_on_build": rule["proves_on_build"] is not False and twin.get("proves_on_build") is not False,
            }
        if target["role"] == TEST:
            # A test that is no `rattle_test` (a `file_test`, say) has no harness to prove.
            proved = [rules[h]["proved"] if h in rules else None for h in rule["harnesses"]]
            if proved:
                target["harness_proved"] = all(p is True for p in proved) if None not in proved else None
            target["test"] = NOT_RUN
        target["build"] = NOT_RUN
        targets.append(target)
    return targets


def checkers(rules, target):
    """The `.dev` trials of a crate: its own, and that of the crate with its tests."""
    twin = rules[target["label"]]["with_tests"]
    return [label for label in (target["label"] + ".dev", twin and twin + ".dev") if label in rules and rules[label]["rule"] == "_dev"]


# --- what Bazel says happened ---


def read_events(path):
    """What a build event file (`--build_event_json_file`) says: per label the outcome of
    its build and of its tests, and whether the stream reached its end. A line that is no
    event (the last one of a Bazel that was killed) is counted and dropped."""
    read = {"version": None, "options": [], "expanded": None, "targets": {}, "exit": None, "exit_name": None, "complete": False, "torn": 0, "actions": {}}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().split("\n")
    except OSError:
        return read

    def at(label):
        return read["targets"].setdefault(label, {})

    for line in lines:
        if not line.strip():
            continue
        try:
            event = json.loads(line)
            kind, key = next(iter(event["id"].items()))
        except (ValueError, KeyError, TypeError, AttributeError, StopIteration):
            read["torn"] += 1
            continue
        label = key.get("label") if isinstance(key, dict) else None
        if event.get("lastMessage"):
            read["complete"] = True
        if kind == "started":
            read["version"] = event.get("started", {}).get("buildToolVersion")
        elif kind == "optionsParsed":
            read["options"] = list(event.get("optionsParsed", {}).get("cmdLine", []))
        elif kind == "pattern" and "expanded" in event:
            read["expanded"] = (read["expanded"] or []) + [c["targetConfigured"]["label"] for c in event.get("children", []) if "targetConfigured" in c]
        elif kind == "buildFinished":
            code = event.get("finished", {}).get("exitCode", {})
            read["exit"], read["exit_name"] = code.get("code", 0), code.get("name")
        elif kind == "buildMetrics":
            summary = event.get("buildMetrics", {}).get("actionSummary", {})
            read["actions"] = {"executed": int(summary.get("actionsExecuted", 0))}
            read["actions"].update({r["name"]: int(r.get("count", 0)) for r in summary.get("runnerCount", []) if r.get("name") != "total"})
        elif label and "aborted" in event:
            # Bazel also drops labels that no pattern named (a dependency it could not
            # analyse). The target that needed one is dropped under its own label.
            reason = event["aborted"].get("reason", "UNKNOWN")
            if kind in ("testSummary", "testResult"):
                at(label).setdefault("test", NOT_RUN)
            elif kind in ("targetConfigured", "targetCompleted") and at(label).get("build") != FAILED:
                at(label).update(build=FAILED if reason in FAILED_ABORTS else NOT_RUN, build_detail=" ".join([reason, event["aborted"].get("description", "")]).strip())
        elif kind == "targetConfigured" and label:
            at(label)["rule"] = event.get("configured", {}).get("targetKind", "").removesuffix(" rule")
        elif kind == "targetCompleted" and label:
            done = event.get("completed", {})
            groups = [g.get("name") for g in done.get("outputGroup", [])]
            if at(label).get("build") == FAILED:
                continue
            if not done.get("success"):
                at(label).update(build=FAILED, build_detail=done.get("failureDetail", {}).get("message", ""))
            elif groups and "default" not in groups:
                at(label).update(build=NOT_RUN, build_detail="built only the output groups " + ", ".join(groups) + ", not what the target builds by default")
            elif at(label).get("build") is None:
                at(label)["build"] = BUILT
        elif kind == "testSummary" and label:
            said = event.get("testSummary", {})
            status = said.get("overallStatus", "NO_STATUS")
            at(label).update(test="passed" if status == "PASSED" else NOT_RUN if status in UNRUN_TESTS else FAILED, test_status=status)
            at(label)["test_cached"] = int(said.get("totalNumCached", 0)) > 0
    return read


def apply_events(report, read, redact):
    """Puts what Bazel reported into the report's targets. A target Bazel says nothing
    about stays `not run`; one the plan lacks is added, and marked."""
    by_label = {t["label"]: t for t in report["targets"]}
    expanded = set(read["expanded"] or [])
    if read["expanded"] is not None:
        report["plan"]["not_expanded"] = sorted(t["label"] for t in report["targets"] if t["requested"] and t["label"] not in expanded)
    for label in sorted(expanded | set(read["targets"])):
        seen = read["targets"].get(label, {})
        target = by_label.get(label)
        if target is None:
            rule = seen.get("rule", "")
            target = {"label": label, "rule": rule, "role": TEST if rule.endswith("_test") else OTHER, "requested": True, "planned": False, "build": NOT_RUN}
            if target["role"] == TEST:
                target.update(harness_proved=None, test=NOT_RUN)
            report["targets"].append(target)
            by_label[label] = target
        elif not target["requested"]:
            target["requested"] = True
            target.pop("left_out", None)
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
    report["build"].update(
        bazel_version=read["version"],
        exit_name=read["exit_name"],
        stream_complete=read["complete"] and read["exit"] is not None and read["torn"] == 0,
        options=[redact(o) for o in read["options"] if not o.startswith("--build_event_json_file=")],
        actions=read["actions"],
    )


# --- the verdict ---


def narrows(option):
    """Whether a Bazel option leaves part of the build or of the tests out."""
    name, has_value, value = option.lstrip("-").partition("=")
    off = value.lower() in ("0", "false", "no")
    if name in NARROWS_WITH_VALUE:
        return bool(value)
    if name in NARROWS_WHEN_ON:
        return not (has_value and off)
    if name in NARROWS_WHEN_OFF:
        return bool(has_value) and off
    return name.startswith("no") and name[2:] in NARROWS_WHEN_OFF


def _count(found, one, many):
    """`3 targets were ...: a, b, c`, naming at most SHOWN of them."""
    names = sorted(found)
    more = f" and {len(names) - SHOWN} more" if len(names) > SHOWN else ""
    return f"{len(names)} {one if len(names) == 1 else many}: {', '.join(names[:SHOWN])}{more}"


def _carries_proofs(target):
    return target.get("role") in (CRATE, HARNESS)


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
        incomplete.append("the rules check (rt/check.py) did not run")
    elif check.get("exit") != 0:
        failed.append(f"the rules check (rt/check.py) failed with exit code {check.get('exit')}")

    plan = report.get("plan") or {}
    if not plan.get("ok"):
        incomplete.append("Bazel could not list the module's targets, so nothing says what should have run")
    if plan.get("not_expanded"):
        incomplete.append(_count(plan["not_expanded"], "target that the plan asks for was not taken up by Bazel", "targets that the plan asks for were not taken up by Bazel"))
    unplanned = [t["label"] for t in asked if t.get("planned") is False]
    if unplanned:
        incomplete.append(_count(unplanned, "target ran that the plan lacks", "targets ran that the plan lacks"))
    if not asked:
        incomplete.append("no target was asked for")

    if mode == "checker":
        exceptions.append("only the checker ran (NAME.dev), which gives no verdict: nothing was built, proved or tested")
        crates = [t for t in asked if t.get("role") == CRATE]
        outcomes = [(t["label"], t.get("checks")) for t in crates]
        bad = [dev for _, checks in outcomes for dev, outcome in (checks or {}).items() if outcome == FAILED]
        unrun = [dev for _, checks in outcomes for dev, outcome in (checks or {}).items() if outcome not in (FAILED, "passed")]
        unrun += [label for label, checks in outcomes if checks is None]
        none = [label for label, checks in outcomes if checks == {}]
        if bad:
            failed.append(_count(bad, "check failed", "checks failed"))
        if unrun:
            incomplete.append(_count(unrun, "check did not run", "checks did not run"))
        if none:
            exceptions.append(_count(none, "crate has no checker, since proving is off for it", "crates have no checker, since proving is off for them"))
    else:
        if state == "finished":
            code = build.get("exit")
            if not build.get("ran"):
                incomplete.append("Bazel did not run")
            elif code is None:
                incomplete.append("Bazel's exit code is unknown")
            elif code == 8:
                incomplete.append("Bazel was interrupted (exit code 8)")
            elif code < 0:
                incomplete.append(f"Bazel was killed by signal {-code}")
            elif code == 4:
                exceptions.append("Bazel found no test among the targets (exit code 4)")
            elif code != 0:
                failed.append(f"Bazel ended with exit code {code}" + (f" ({build['exit_name']})" if build.get("exit_name") else ""))
            if build.get("ran") and not build.get("stream_complete"):
                incomplete.append("Bazel's build events stop early, so results may be missing")
        bad = {t["label"] for t in asked if t.get("build") == FAILED}
        unrun = {t["label"] for t in asked if t.get("build") not in (FAILED, BUILT)}
        tests = [t for t in asked if t.get("role") == TEST]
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
    off = [label for label, p in proving if isinstance(p, dict) and p.get("proved") is not True]
    lazy = [label for label, p in proving if isinstance(p, dict) and p.get("proves_on_build") is not True]
    partial = [f"{label} ({', '.join(p['unproved_modules'])})" for label, p in proving if isinstance(p, dict) and p.get("unproved_modules")]
    partial_tests = [f"{label} ({', '.join(p['unproved_test_modules'])})" for label, p in proving if isinstance(p, dict) and p.get("unproved_test_modules")]
    loose = [t["label"] for t in asked if t.get("role") == TEST and "harness_proved" in t and t["harness_proved"] is not True]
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
    if loose:
        exceptions.append(_count(loose, "test runs on a harness that is not proved", "tests run on a harness that is not proved"))

    narrowing = [o for o in build.get("options") or [] if narrows(o)]
    if narrowing:
        exceptions.append("the run used options that leave part of the build or of the tests out: " + " ".join(narrowing))

    source = report.get("source") or {}
    for name, key in (("Exograph", "exograph"), ("Rattle", "rattle")):
        state_of = source.get(key) or {}
        if not state_of.get("revision"):
            exceptions.append(f"the revision of {name} is unknown")
        elif state_of.get("dirty") is None:
            exceptions.append(f"whether {name}'s sources had uncommitted changes is unknown")
        elif state_of["dirty"]:
            exceptions.append(f"{name}'s sources had uncommitted changes ({len(state_of['dirty'])} paths), so its revision does not name what was built")
        if state_of.get("changed_during_run"):
            exceptions.append(f"{name}'s checkout changed while the run went on, so its revision may not name what was built")
        elif state_of.get("changed_during_run") is not False and state == "finished":
            exceptions.append(f"whether {name}'s checkout changed while the run went on is unknown")
    if not (source.get("rattle") or {}).get("compiler_sha256"):
        exceptions.append("the compiler (build/rattle in Rattle's folder) was not found, so nothing names the compiler that ran")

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
    """What a report shows for one of its targets, as one of EVIDENCE."""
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
    if any(narrows(o) for o in (report.get("build") or {}).get("options") or []):
        return UNCLEAR
    if target.get("role") == TEST:
        if target.get("test") != "passed":
            return NOT_RUN
        return TESTS_PASSED if target.get("harness_proved", True) is True else TESTS_PASSED_UNPROVED
    if _carries_proofs(target):
        proving = target.get("proving") or {}
        return PROVED if proving.get("proved") is True and proving.get("proves_on_build") is True else BUILT_UNPROVED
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
    """Judges the report, stamps its id, and replaces the file in one step."""
    report["verdict"] = judge(report)
    report["id"] = identify(report)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        f.write(dump(report))
    os.replace(path + ".tmp", path)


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
        harness = {True: "harness proved", False: "harness NOT PROVED"}.get(target.get("harness_proved"), "harness unknown") if "harness_proved" in target else "no harness"
        cached = ", result taken from Bazel's cache" if target.get("test_cached") else ""
        words += f"; tests {target.get('test') or NOT_RUN}{status}{cached}; {harness}"
    return words


def _changes(state_of):
    if not state_of.get("revision"):
        return "unknown"
    describe = f" ({state_of['describe']})" if state_of.get("describe") and not state_of["revision"].startswith(state_of["describe"]) else ""
    dirty = state_of.get("dirty")
    changes = "uncommitted changes unknown" if dirty is None else "no uncommitted changes" if not dirty else f"{len(dirty)} UNCOMMITTED CHANGES"
    moved = ", CHANGED DURING THE RUN" if state_of.get("changed_during_run") else ""
    return f"{state_of['revision']}{describe}, {changes}{moved}"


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
    what = "the checker only (bazel run NAME.dev): no verdict, nothing proved" if checker else "the proved build and the tests (bazel test)"
    ended = {"running": "did not end", "interrupted": f"interrupted {report.get('ended')}"}.get(report.get("state"), f"finished {report.get('ended')}")
    exit_words = "ran the checkers" if checker else "did not run" if not build.get("ran") else f"exit code {build.get('exit')}" + (f" {build['exit_name']}" if build.get("exit_name") else "")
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
        lines.append(f"Actions:     {actions.get('executed', 0)} in all" + (f" ({how})" if how else ""))
    check_words = "did not run" if not check.get("ran") else check.get("summary") or f"exit code {check.get('exit')}"
    lines.append(f"Rules check: {check_words} (rt/check.py reads the BUILD files; it proves nothing)")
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
    section("Test harnesses with proving off", harnesses, lambda t: outcome(t))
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
        for key in ("build", "test", "left_out", "harness_proved", "checks"):
            if key in target:
                cited[key] = target[key]
        if isinstance(target.get("proving"), dict):
            cited["unproved_modules"] = target["proving"].get("unproved_modules", [])
            cited["unproved_test_modules"] = target["proving"].get("unproved_test_modules", [])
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
        "compiler_sha256": (source.get("rattle") or {}).get("compiler_sha256"),
        "citations": [citation(report, label) for label in labels],
    }


def render_citations(cited):
    lines = [f"report {cited['report']} ({cited['state']}, {cited['verdict']})", f"exograph {cited['exograph'] or 'unknown'}, rattle {cited['rattle'] or 'unknown'}"]
    for one in cited["citations"]:
        notes = []
        if one.get("unproved_modules"):
            notes.append("modules not proved: " + ", ".join(one["unproved_modules"]))
        if one.get("unproved_test_modules"):
            notes.append("test modules not proved: " + ", ".join(one["unproved_test_modules"]))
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

    def install(self):
        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(number, self._on_signal)

    def _on_signal(self, *_):
        self.interrupted = True
        self._tell()

    def _tell(self):
        child = self.child
        if child is not None and child.returncode is None and self.told is not child:
            self.told = child
            try:
                os.killpg(child.pid, signal.SIGINT)
            except OSError:
                pass

    def call(self, argv, cwd, capture=False):
        """(exit code, stdout, stderr) of a command; the code is None if it did not start."""
        if self.interrupted:
            return None, "", ""
        print("+ " + shlex.join(argv), file=sys.stderr, flush=True)
        pipe = subprocess.PIPE if capture else None
        try:
            self.child = subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=pipe, stderr=pipe, text=True, errors="replace", start_new_session=True)
        except OSError as error:
            return None, "", str(error)
        if self.interrupted:
            self._tell()
        out, err = self.child.communicate()
        code, self.child = self.child.returncode, None
        return code, out or "", err or ""


def _query(patterns, exclude):
    words = " ".join(f'"{p}"' for p in patterns)
    left = " except set(" + " ".join(f'"{p}"' for p in exclude) + ")" if exclude else ""
    return f"kind(rule, set({words}){left})"


def _last_lines(text, redact, count=6):
    return redact("\n".join(text.strip().splitlines()[-count:]))[:1200]


def run(args, runner):
    module = os.path.realpath(args.module)
    out = os.path.abspath(args.out)
    base = shlex.split(args.bazel)
    flags = shlex.split(args.bazel_flags)
    query_flags = shlex.split(args.query_flags) if args.query_flags is not None else [f for f in flags if f.split("=")[0] in MODULE_OPTIONS]
    patterns = args.patterns or [ALL]
    redact = Redactor(module)

    try:
        with open(os.path.join(module, ".bazelversion"), encoding="utf-8") as f:
            version_file = f.read().strip()
    except OSError:
        version_file = None
    _, said, _ = runner.call(base[:1] + ["--version"], module, capture=True)
    report = {
        "schema": SCHEMA,
        "id": None,
        "state": "running",
        "mode": args.mode,
        "started": _now(),
        "ended": None,
        "scope": {"patterns": patterns, "exclude": args.exclude},
        "source": {"exograph": dict(source_state(module, bazel_leftovers(module, out)), changed_during_run=None), "rattle": None},
        "tools": {"bazel": said.strip().removeprefix("bazel ") or None, "bazelversion_file": version_file},
        "host": host(),
        "rules_check": {"ran": False},
        "plan": {"ok": False, "error": None},
        "build": {"ran": False},
        "verdict": None,
        "targets": [],
    }
    save(report, out)

    check = os.path.join(module, "rt", "check.py")
    if os.path.isfile(check):
        code, said, problems = runner.call([sys.executable, check], module, capture=True)
        if code is not None and not runner.interrupted:
            report["rules_check"] = {"ran": True, "exit": code, "summary": redact(said.strip().splitlines()[-1]) if said.strip() else None,
                                     "problems": [redact(line) for line in problems.splitlines() if line.strip()][:200]}
    save(report, out)

    rules = {}
    code, said, error = runner.call(base + ["query", *query_flags, "--output=streamed_jsonproto", f"kind(rule, {ALL})"], module, capture=True)
    try:
        rules = read_plan(said) if code == 0 else {}
        report["plan"] = {"ok": code == 0, "error": None if code == 0 else f"bazel query ended with exit code {code}: {_last_lines(error, redact)}"}
    except (ValueError, KeyError, TypeError) as problem:
        report["plan"] = {"ok": False, "error": f"bazel query printed what is no list of rules: {problem}"}
    asked = set()
    if report["plan"]["ok"]:
        code, said, error = runner.call(base + ["query", *query_flags, "--output=label", _query(patterns, args.exclude)], module, capture=True)
        if code == 0:
            asked = set(said.split())
        else:
            report["plan"] = {"ok": False, "error": f"bazel query of the requested targets ended with exit code {code}: {_last_lines(error, redact)}"}
        report["targets"] = plan_targets(rules, asked, patterns)
    code, said, _ = runner.call(base + ["query", *query_flags, "--output=location", "@rattle//:BUILD.bazel"], module, capture=True)
    rattle = os.path.dirname(os.path.realpath(said.split(":", 1)[0])) if code == 0 and said.strip() else None
    redact.add(rattle, "$RATTLE")
    report["source"]["rattle"] = dict(rattle_state(rattle), changed_during_run=None)
    save(report, out)

    wanted = [t for t in report["targets"] if t["requested"]]
    if args.mode == "checker":
        crates = [t for t in wanted if t["role"] == CRATE]
        for target in crates:
            target["checks"] = {dev: NOT_RUN for dev in checkers(rules, target)}
        for target in crates:
            for dev in target["checks"]:
                code, _, _ = runner.call(base + ["run", *flags, dev], module)
                if code is not None and not runner.interrupted:
                    target["checks"][dev] = "passed" if code == 0 else FAILED
            save(report, out)
    elif wanted or not report["plan"]["ok"]:
        folder = tempfile.mkdtemp(prefix="proof-report-")
        events = os.path.join(folder, "events.json")
        command = base + ["test", *flags, f"--build_event_json_file={events}", "--", *patterns, *("-" + p for p in args.exclude)]
        try:
            code, _, error = runner.call(command, module)
            said = [os.path.basename(command[0]), *(c for c in command[1:] if not c.startswith("--build_event_json_file="))]
            report["build"] = {"ran": code is not None, "exit": code, "command": redact(shlex.join(said))}
            if code is None and error:
                report["build"]["error"] = redact(error)
            apply_events(report, read_events(events), redact)
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    # A checkout that moved under the run is not what its revision says was built.
    for key, now in (("exograph", source_state(module, bazel_leftovers(module, out))), ("rattle", rattle_state(rattle))):
        was = report["source"][key]
        was["changed_during_run"] = now != {name: value for name, value in was.items() if name != "changed_during_run"}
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
    running.add_argument("--query-flags", metavar="FLAGS", help="options of `bazel query` (default: those of --bazel-flags that choose modules, such as --override_module)")
    running.add_argument("--exclude", metavar="PATTERN", action="append", default=[], help="targets to leave out; the report lists them")
    running.add_argument("--module", metavar="DIR", default=MODULE, help="the Bazel module to report on (default: the rattle/ folder this file is in)")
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
        runner = Runner()
        runner.install()
        report = run(args, runner)
        sys.stdout.write(render(report))
        print(f"report written to {args.out}", file=sys.stderr)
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
