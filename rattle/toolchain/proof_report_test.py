#!/usr/bin/env python3
"""Tests of proof_report.py against a made-up Bazel module and a stand-in for Bazel:
python3 rattle/toolchain/proof_report_test.py

Nothing here needs Bazel or Rattle. The stand-in answers `query`, `test`, `run` and `info` from a
scenario file, writes the build events a real Bazel 9 writes, and can hang until it is
interrupted or killed."""

import argparse
import contextlib
import copy
import hashlib
import io
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import proof_report  # noqa: E402

TOOL = os.path.join(HERE, "proof_report.py")

FAKE_BAZEL = r'''#!/usr/bin/env python3
import json, os, signal, sys, time
with open(os.environ["FAKE_BAZEL"], encoding="utf-8") as f:
    s = json.load(f)
args = sys.argv[1:]
with open(s["log"], "a", encoding="utf-8") as f:
    f.write(json.dumps(args) + "\n")
def hang():
    with open(s["ready"], "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))
    time.sleep(600)
if args == ["--version"]:
    if s.get("hang_version"):
        hang()
    print("bazel 9.3.1")
    sys.exit(0)
verb = next(a for a in args if not a.startswith("-"))
rest = args[args.index(verb) + 1:]
if verb == "info":
    if s.get("hang_info"):
        hang()
    print(s["output_base"])
    sys.exit(0)
if verb == "query":
    output = next(a for a in rest if a.startswith("--output=")).split("=", 1)[1]
    if output == "streamed_jsonproto":
        sys.stdout.write(s["universe"])
        sys.stderr.write(s.get("universe_error", ""))
        sys.exit(s.get("universe_exit", 0))
    if output == "label" and rest[-1].startswith('kind("source file"'):
        if s.get("sources") is None:
            sys.exit(7)
        print("\n".join(s["sources"]))
    elif output == "label":
        print("\n".join(s["requested"]))
    if output == "location":
        with open(s["log"], encoding="utf-8") as f:
            asked = sum('"--output=location"' in line for line in f)
        where = s["rattle"] if asked == 1 else s.get("rattle_later", s["rattle"])
        if where is None:
            sys.exit(7)
        print(where + "/BUILD.bazel:1:1: source file @rattle//:BUILD.bazel")
    sys.exit(0)
if verb == "test":
    path = next(a for a in rest if a.startswith("--build_event_json_file=")).split("=", 1)[1]
    for edited in s.get("edit", []):
        with open(edited, "a", encoding="utf-8") as f:
            f.write("// edited while Bazel ran\n")
    def stop(*_):
        with open(path, "a", encoding="utf-8") as f:
            for event in s.get("on_interrupt", []):
                f.write(json.dumps(event) + "\n")
        sys.exit(8)
    signal.signal(signal.SIGINT, stop)
    given = rest[:rest.index("--")]
    with open(path, "w", encoding="utf-8") as f:
        for i, event in enumerate(s["events"]):
            if i == s.get("hang_at"):
                f.write(s.get("torn", ""))
                f.flush()
                hang()
            listed = (event or {}).get("optionsParsed", {}).get("cmdLine")
            while listed and "@GIVEN@" in listed:
                # As Bazel does: the effective options hold the ones it was given.
                at = listed.index("@GIVEN@")
                listed = event["optionsParsed"]["cmdLine"] = listed[:at] + given + listed[at + 1:]
            f.write(json.dumps(event) + "\n")
            f.flush()
    sys.exit(s.get("test_exit", 0))
if verb == "run":
    label = next(a for a in rest if not a.startswith("-"))
    signal.signal(signal.SIGINT, lambda *_: sys.exit(8))
    if label == s.get("hang_run"):
        hang()
    path = next(a for a in rest if a.startswith("--build_event_json_file=")).split("=", 1)[1]
    if not s.get("run_without_options") and label != s.get("run_without_options_for"):
        # The effective options: what a .bazelrc gives to `run`, then what it was given.
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps({"id": {"optionsParsed": {}}, "optionsParsed": {"cmdLine": s.get("run_rc", []) + [a for a in rest if a.startswith("-")]}}) + "\n")
    sys.exit(s.get("dev", {}).get(label, 0))
sys.exit(2)
'''

FAKE_CHECK = "import sys\nprint('2 native crates, 0 problems')\n"


SELECT = object()


def rule(label, kind, made_by, made_as, tags=(), **attributes):
    """One line of `bazel query --output=streamed_jsonproto`, as Bazel 9.3.1 writes a rule."""
    listed = [
        {"name": "name", "type": "STRING", "stringValue": label.rsplit(":", 1)[-1], "explicitlySpecified": True},
        {"name": "generator_function", "type": "STRING", "stringValue": made_by, "explicitlySpecified": True},
        {"name": "generator_name", "type": "STRING", "stringValue": made_as, "explicitlySpecified": True},
        {"name": "tags", "type": "STRING_LIST", **({"stringListValue": list(tags)} if tags else {})},
    ]
    for name, value in attributes.items():
        if value is SELECT:
            # An attribute that a `select()` sets has no value in a query.
            listed.append({"name": name, "type": "STRING", "selectorList": {"type": "STRING", "elements": [{"entries": [{"label": "//conditions:default", "stringValue": "x86-64-v4"}]}]}})
        elif name == "processor":
            # A string that is not set comes as an empty one.
            listed.append({"name": name, "type": "STRING", "stringValue": value or "", "explicitlySpecified": bool(value), "nodep": False})
        elif isinstance(value, bool):
            listed.append({"name": name, "type": "BOOLEAN", "intValue": int(value), "stringValue": str(value).lower(), "booleanValue": value})
        elif isinstance(value, int):
            listed.append({"name": name, "type": "INTEGER", "intValue": value})
        elif isinstance(value, list):
            listed.append({"name": name, "type": "STRING_LIST", **({"stringListValue": value} if value else {})})
        else:
            # Bazel lists an attribute that has no value too, without one.
            listed.append({"name": name, "type": "LABEL", **({"stringValue": value} if value is not None else {})})
    return {"type": "RULE", "rule": {"name": label, "ruleClass": kind, "location": "/home/someone/BUILD.bazel:3:15", "attribute": listed}}


def crate(package, name, proved=True, unproved=(), unproved_tests=(), test_proved=True, tags=(), axioms=(), kind="_library", processor=None, sliced=False, depth=-1):
    """The rules that a `rattle_library` (or `rattle_binary`) and its `rattle_test` come to
    (Rattle's bazel/rules.bzl)."""
    at = f"//{package}:{name}"
    test = f"{name}_test"
    macro = "rattle_library" if kind == "_library" else "rattle_binary"
    own = {"proved": proved, "proves_on_build": True, "axioms": list(axioms), "processor": processor, "sliced": sliced, "needs_type_depth": depth}
    harness_own = {"unproved": [], "proved": test_proved, "proves_on_build": True, "axioms": [], "processor": processor, "sliced": False, "needs_type_depth": depth}
    found = [
        rule(at, kind, macro, name, tags, unproved=list(unproved), with_tests=at + ".tests", **own),
        rule(at + ".tests", "_library", macro, name, ["manual"], unproved=list(unproved) + list(unproved_tests), with_tests=None, **dict(own, sliced=False)),
        rule(at + "_files", "filegroup", macro, name),
        rule(f"//{package}:{test}", "_crate_test", "rattle_test", test, ["runs_program"],
             crate=at + ".tests", harness=f"//{package}:{test}_harness", io_harness=f"//{package}:{test}_io_harness"),
    ]
    if proved:
        found.append(rule(at + ".dev", "_dev", macro, name, ["manual"], unproved=list(unproved), with_tests=None, **own))
        found.append(rule(at + ".tests.dev", "_dev", macro, name, ["manual"], unproved=list(unproved) + list(unproved_tests), with_tests=None, **own))
    for harness in (f"//{package}:{test}_harness", f"//{package}:{test}_io_harness"):
        found.append(rule(harness, "_binary", "rattle_test", test, with_tests=harness + ".tests", **harness_own))
        found.append(rule(harness + ".tests", "_library", "rattle_test", test, ["manual"], with_tests=None, **harness_own))
        found.append(rule(harness + "_files", "filegroup", "rattle_test", test))
    return found


def labels_of(rules, manual=False):
    return [r["rule"]["name"] for r in rules if manual or "manual" not in next(a for a in r["rule"]["attribute"] if a["name"] == "tags").get("stringListValue", [])]


def configured(label, kind):
    return {"id": {"targetConfigured": {"label": label}}, "children": [{"targetCompleted": {"label": label, "configuration": {"id": "c1"}}}], "configured": {"targetKind": kind + " rule"}}


def in_configuration(event, configuration):
    """The same event, as Bazel reports it for another configuration."""
    event = copy.deepcopy(event)
    next(iter(event["id"].values()))["configuration"] = {"id": configuration}
    return event


def completed(label, success=True, groups=("default",), test=False):
    done = {"outputGroup": [{"name": g, "fileSets": [{"id": "0"}]} for g in groups]}
    if success:
        done["success"] = True
    else:
        done["failureDetail"] = {"message": "Checking the theorem of " + label + " failed: /home/someone/.cache/bz/sandbox/7/goal"}
    event = {"id": {"targetCompleted": {"label": label, "configuration": {"id": "c1"}}}, "completed": done}
    if test and success:
        # A test that was built announces its one attempt and its summary.
        event["children"] = [attempt(label)["id"], {"testSummary": {"label": label, "configuration": {"id": "c1"}}}]
    return event


def attempt(label, status="PASSED", number=1):
    return {"id": {"testResult": {"label": label, "run": 1, "shard": 1, "attempt": number, "configuration": {"id": "c1"}}}, "testResult": {"status": status}}


def passing(label):
    """What Bazel reports for a test that was built and passed."""
    return [completed(label, test=True), attempt(label), summary(label)]


def summary(label, status="PASSED", cached=0):
    return {"id": {"testSummary": {"label": label, "configuration": {"id": "c1"}}},
            "testSummary": {"overallStatus": status, "totalRunCount": 1, "runCount": 1, "attemptCount": 1, "totalNumCached": cached}}


def aborted(what, label, reason="USER_INTERRUPTED"):
    return {"id": {what: {"label": label, "configuration": {"id": "c1"}}}, "aborted": {"reason": reason, "description": ""}}


STARTED = {"id": {"started": {}}, "started": {"uuid": "u", "buildToolVersion": "9.3.1", "command": "test"}}


def options(*effective):
    # What a .bazelrc gives, and then what the command line gave: the stand-in puts the
    # options it really got where `@GIVEN@` is, the one that names the event file among them.
    return {"id": {"optionsParsed": {}}, "optionsParsed": {"cmdLine": ["--keep_going", *effective, "@GIVEN@"], "explicitCmdLine": list(effective)}}


def finished(code=0, name="SUCCESS"):
    return {"id": {"buildFinished": {}}, "finished": {"overallSuccess": code == 0, "exitCode": {"name": name, **({"code": code} if code else {})}}}


METRICS = {"id": {"buildMetrics": {}}, "lastMessage": True,
           "buildMetrics": {"actionSummary": {"actionsCreated": "40", "actionsExecuted": "12",
                                              "runnerCount": [{"name": "total", "count": 12}, {"name": "disk cache hit", "count": 9}, {"name": "linux-sandbox", "count": 3}]}}}


def events(rules, fail=(), fail_tests=(), opts=(), stop_before=None, exit_code=None):
    """The build events of a `bazel test` of these rules, in the order Bazel 9.3.1 writes them."""
    asked = labels_of(rules)
    kinds = {r["rule"]["name"]: r["rule"]["ruleClass"] for r in rules}
    out = [STARTED, options(*opts), {"id": {"pattern": {"pattern": ["//..."]}}, "children": [{"targetConfigured": {"label": l}} for l in asked], "expanded": {}}]
    out += [configured(l, kinds[l]) for l in asked]
    for label in asked:
        if label == stop_before:
            return out
        is_test = kinds[label].endswith("_test")
        out.append(completed(label, success=label not in fail, test=is_test))
        if is_test:
            status = "FAILED_TO_BUILD" if label in fail else "FAILED" if label in fail_tests else "PASSED"
            if label not in fail:
                out.append(attempt(label, status))
            out.append(summary(label, status))
    code = exit_code if exit_code is not None else 1 if fail else 3 if fail_tests else 0
    return out + [finished(code, {0: "SUCCESS", 1: "BUILD_FAILURE", 3: "TESTS_FAILED"}.get(code, "OTHER")), METRICS]


class Module(unittest.TestCase):
    """A made-up Bazel module in a git checkout, a Rattle checkout beside it, and the stand-in."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.top = os.path.realpath(self.dir.name)
        self.repo = os.path.join(self.top, "exograph")
        self.module = self.repo
        self.rattle = os.path.join(self.top, "upstream", "rattle")
        self.write(os.path.join(self.module, "MODULE.bazel"), 'module(name = "demo")\n')
        self.write(os.path.join(self.module, ".bazelversion"), "9.3.1\n")
        self.write(os.path.join(self.module, "rattle", "check.py"), FAKE_CHECK)
        self.write(os.path.join(self.module, "rattle", "crates", "one", "BUILD.bazel"), "# one\n")
        self.write(os.path.join(self.module, "rattle", "crates", "one", "src", "lib.rt"), "pub fn one() -> u32 { 1 }\n")
        self.write(os.path.join(self.module, "crates", "two", "BUILD.bazel"), "# two\n")
        self.write(os.path.join(self.rattle, "BUILD.bazel"), "")
        self.write(os.path.join(self.rattle, "build", "rattle"), "the compiler\n")
        self.write(os.path.join(self.top, "upstream", ".gitignore"), "rattle/build/\n")
        self.commit(self.repo)
        self.commit(os.path.join(self.top, "upstream"))
        self.fake = os.path.join(self.top, "fake-bazel")
        self.write(self.fake, FAKE_BAZEL)
        os.chmod(self.fake, 0o755)
        self.scenario_file = os.path.join(self.top, "scenario.json")
        self.out = os.path.join(self.top, "report.json")
        self.rules = crate("rattle/crates/one", "one_rt") + crate("crates/two", "two")
        self.output_base = os.path.join(self.top, "output-base")
        os.makedirs(os.path.join(self.output_base, "external"))
        self.build_reads(self.rattle)
        self.scenario = {"log": os.path.join(self.top, "bazel.log"), "ready": os.path.join(self.top, "ready"), "rattle": self.rattle, "output_base": self.output_base,
                         "requested": labels_of(self.rules, manual=True), "events": events(self.rules),
                         "sources": ["//rattle/crates/one:src/lib.rt", "//rattle/crates/one:BUILD.bazel", "@rattle//:build/rattle", "@rattle//:BUILD.bazel", "@bazel_tools//tools:x"]}

    def build_reads(self, rattle):
        """Points the output base's `rattle+` at the checkout that the build reads, as Bazel does."""
        link = os.path.join(self.output_base, "external", "rattle+")
        if os.path.islink(link):
            os.remove(link)
        os.symlink(rattle, link)

    def tearDown(self):
        self.dir.cleanup()

    def write(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def git(self, folder, *args):
        env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
        return subprocess.run(["git", "-C", folder, "-c", "commit.gpgsign=false", *args], check=True, capture_output=True, text=True, env=env).stdout.strip()

    def commit(self, folder):
        self.git(folder, "init", "-q")
        self.git(folder, "add", "-A")
        self.git(folder, "commit", "-q", "-m", "start")

    def command(self, *args):
        self.scenario["universe"] = "".join(json.dumps(r) + "\n" for r in self.rules)
        if self.scenario.get("sources") is not None and not self.scenario.get("sources_exact"):
            # As Bazel's `buildfiles` does: the BUILD file of every package of the plan.
            for package in sorted({r["rule"]["name"][2:].partition(":")[0] for r in self.rules}):
                build = os.path.join(self.module, package, "BUILD.bazel")
                if not os.path.lexists(build):
                    self.write(build, f"# {package}\n")
                    self.git(self.repo, "add", build)
                    self.git(self.repo, "commit", "-q", "-m", "a package", "--", build)
                if f"//{package}:BUILD.bazel" not in self.scenario["sources"]:
                    self.scenario["sources"].append(f"//{package}:BUILD.bazel")
        with open(self.scenario_file, "w", encoding="utf-8") as f:
            json.dump(self.scenario, f)
        return [sys.executable, TOOL, "run", "--module", self.module, "--bazel", shlex.quote(self.fake), "--out", self.out, *args]

    def env(self):
        return dict(os.environ, FAKE_BAZEL=self.scenario_file)

    def run_tool(self, *args, again=True):
        # A run never writes over a report, so a second run of a test removes the first's.
        if again and os.path.lexists(self.out):
            os.remove(self.out)
        done = subprocess.run(self.command(*args), capture_output=True, text=True, env=self.env(), timeout=120)
        return done.returncode, done.stdout + done.stderr

    def report(self):
        return proof_report.load(self.out)

    def show(self, *args):
        done = subprocess.run([sys.executable, TOOL, "show", self.out, *args], capture_output=True, text=True, timeout=60)
        return done.returncode, done.stdout + done.stderr

    def target(self, label):
        return next(t for t in self.report()["targets"] if t["label"] == label)

    def bazel_calls(self):
        with open(self.scenario["log"], encoding="utf-8") as f:
            return [json.loads(line) for line in f]

    def start_and_wait_for_hang(self, *args):
        if os.path.lexists(self.out):
            os.remove(self.out)
        tool = subprocess.Popen(self.command(*args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=self.env())
        self.addCleanup(tool.stdout.close)
        deadline = time.time() + 60
        while not self.stand_in():
            self.assertLess(time.time(), deadline, "the stand-in never reached its hang")
            self.assertIsNone(tool.poll(), "the tool ended before the stand-in hung")
            time.sleep(0.05)
        return tool

    def stand_in(self):
        """The process id of the stand-in once it hangs, and 0 before."""
        try:
            with open(self.scenario["ready"], encoding="utf-8") as f:
                return int(f.read() or 0)
        except OSError:
            return 0


class CompleteRuns(Module):
    def test_a_complete_run_of_a_fully_proved_module_is_all_clear(self):
        code, said = self.run_tool()
        self.assertEqual(code, 0, said)
        self.assertIn("ALL CLEAR", said)
        report = self.report()
        self.assertEqual((report["state"], report["mode"], report["verdict"]["result"]), ("finished", "proved", "all clear"))
        self.assertEqual(report["verdict"]["reasons"], [])
        requested = [t for t in report["targets"] if t["requested"]]
        self.assertEqual(sorted(t["label"] for t in requested), sorted(labels_of(self.rules)))
        self.assertEqual({t["build"] for t in requested}, {"built"})
        self.assertEqual([t["test"] for t in requested if t["role"] == "test"], ["passed", "passed"])
        self.assertEqual(self.show()[0], 0)

    def test_a_test_result_from_bazels_cache_is_marked(self):
        changed = events(self.rules)
        for event in changed:
            if event["id"].get("testSummary", {}).get("label") == "//crates/two:two_test":
                event["testSummary"]["totalNumCached"] = 1
        self.scenario["events"] = changed
        code, said = self.run_tool()
        self.assertEqual(code, 0, said)
        self.assertEqual(self.target("//crates/two:two_test")["test_cached"], True)
        self.assertNotIn("test_cached", self.target("//rattle/crates/one:one_rt_test"))
        self.assertIn("taken from Bazel's cache", said)

    def test_a_tests_twin_asked_for_by_name_is_a_target(self):
        twin = "//rattle/crates/one:one_rt.tests"
        self.scenario["requested"] = [twin]
        self.scenario["events"] = [STARTED, options(), {"id": {"pattern": {"pattern": [twin]}}, "children": [{"targetConfigured": {"label": twin}}], "expanded": {}},
                                   configured(twin, "_library"), completed(twin), finished(4, "NO_TESTS_FOUND"), METRICS]
        self.scenario["test_exit"] = 4
        code, said = self.run_tool(twin)
        self.assertEqual(code, 4, said)
        target = self.target(twin)
        self.assertEqual((target["role"], target["requested"], target["build"], target.get("planned", True)), ("crate", True, "built", True))
        self.assertEqual(self.report()["plan"]["not_expanded"], [])

    def test_it_records_the_revisions_the_compiler_bazel_and_the_machine(self):
        self.run_tool()
        report = self.report()
        self.assertEqual(report["source"]["exograph"]["revision"], self.git(self.repo, "rev-parse", "HEAD"))
        self.assertEqual(report["source"]["exograph"]["dirty"], [])
        self.assertEqual(report["source"]["rattle"]["revision"], self.git(self.rattle, "rev-parse", "HEAD"))
        self.assertEqual(report["source"]["rattle"]["dirty"], [])
        self.assertEqual(report["source"]["rattle"]["compiler_sha256"], hashlib.sha256(b"the compiler\n").hexdigest())
        self.assertEqual(report["tools"], {"bazel": "9.3.1", "bazelversion_file": "9.3.1"})
        self.assertEqual(report["build"]["bazel_version"], "9.3.1")
        self.assertEqual(set(report["host"]), {"system", "machine", "avx2"})
        self.assertEqual(report["build"]["actions"], {"executed": 12, "disk cache hit": 9, "linux-sandbox": 3})
        self.assertEqual(report["rules_check"]["summary"], "2 native crates, 0 problems")
        text = self.show()[1]
        for expected in (report["source"]["exograph"]["revision"], report["source"]["rattle"]["revision"], report["source"]["rattle"]["compiler_sha256"], "9.3.1", report["id"]):
            self.assertIn(expected, text)

    def test_the_report_names_no_host_and_no_home_path(self):
        home = os.path.join(self.top, "home")
        os.makedirs(home)
        self.scenario["events"] = events(self.rules, opts=[f"--disk_cache={home}/cache", f"--override_module=rattle={self.rattle}"])
        done = subprocess.run(self.command(f"--bazel-flags=--disk_cache={home}/cache --override_module=rattle={self.rattle}"),
                              capture_output=True, text=True, env=dict(self.env(), HOME=home), timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        with open(self.out, encoding="utf-8") as f:
            text = f.read()
        for secret in (self.top, home, "/home/someone", os.uname().nodename):
            self.assertNotIn(secret, text)
        self.assertIn("--disk_cache=~/cache", self.report()["build"]["options"])
        self.assertIn("--override_module=rattle=$RATTLE", self.report()["build"]["options"])

    def test_bazel_gets_the_flags_and_the_query_only_those_that_choose_modules(self):
        self.run_tool("--bazel-flags=--disk_cache=/c --override_module=rattle=/r", "--exclude", "//crates/two/...", "//rattle/crates/...", "//crates/...")
        calls = self.bazel_calls()
        queries = [c for c in calls if "query" in c]
        self.assertEqual(len(queries), 5)
        for query in queries:
            self.assertIn("--override_module=rattle=/r", query)
            self.assertNotIn("--disk_cache=/c", query)
        self.assertIn('kind(rule, set("//rattle/crates/..." "//crates/...") except set("//crates/two/..."))', [q[-1] for q in queries])
        test = next(c for c in calls if "test" in c)
        self.assertEqual(test[:3], ["test", "--disk_cache=/c", "--override_module=rattle=/r"])
        self.assertEqual(test[-4:], ["--", "//rattle/crates/...", "//crates/...", "-//crates/two/..."])

    def test_a_failed_target_and_a_failed_test_are_kept(self):
        self.scenario["events"] = events(self.rules, fail=["//rattle/crates/one:one_rt"], fail_tests=["//crates/two:two_test"])
        self.scenario["test_exit"] = 1
        code, said = self.run_tool()
        self.assertEqual(code, 1, said)
        self.assertIn("FAILED", said)
        self.assertNotIn("ALL CLEAR", said)
        self.assertEqual(self.target("//rattle/crates/one:one_rt")["build"], "failed")
        self.assertIn("Checking the theorem", self.target("//rattle/crates/one:one_rt")["build_detail"])
        self.assertEqual((self.target("//crates/two:two_test")["test"], self.target("//crates/two:two_test")["test_status"]), ("failed", "FAILED"))
        self.assertEqual(self.target("//crates/two:two")["build"], "built")
        self.assertIn("//rattle/crates/one:one_rt", said)
        self.assertIn("//crates/two:two_test", said)

    def test_a_target_bazel_never_reported_is_not_run_and_not_all_clear(self):
        kept = [e for e in events(self.rules) if e["id"].get("targetCompleted", {}).get("label") != "//crates/two:two"]
        self.scenario["events"] = kept
        code, said = self.run_tool()
        self.assertEqual(code, 3, said)
        self.assertIn("INCOMPLETE", said)
        self.assertEqual(self.target("//crates/two:two")["build"], "not run")

    def test_proof_disabled_test_modules_and_harnesses_are_listed(self):
        self.rules = crate("rattle/crates/one", "one_rt") + crate("crates/two", "two", unproved_tests=["tests", "reference_rows"], test_proved=False)
        self.scenario["events"] = events(self.rules)
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertIn("PASSED WITH EXCEPTIONS", said)
        self.assertNotIn("ALL CLEAR", said)
        two = self.target("//crates/two:two")
        self.assertEqual(two["proving"], {"proved": True, "unproved_modules": [], "unproved_test_modules": ["tests", "reference_rows"], "proves_on_build": True, "axioms": [], "processor": "", "sliced": False,
                                          "needs_type_depth": -1})
        self.assertEqual(self.target("//crates/two:two_test")["harness_proving"], False)
        self.assertEqual(self.target("//crates/two:two_test")["harnesses"], ["//crates/two:two_test_harness", "//crates/two:two_test_io_harness"])
        self.assertEqual(self.target("//rattle/crates/one:one_rt_test")["harness_proving"], True)
        self.assertIn("HARNESS PROVING NOT FULLY ON", said)
        self.assertIn("tests, reference_rows", said)
        self.assertIn("//crates/two:two_test_harness", said)

    def test_a_test_that_has_no_harness_is_not_held_to_one(self):
        plain = rule("//rattle/crates/one:one_vs_two", "sh_test", "file_test", "one_vs_two")
        self.rules = self.rules + [plain]
        self.scenario["requested"] = labels_of(self.rules, manual=True)
        self.scenario["events"] = events(self.rules)
        code, said = self.run_tool()
        self.assertEqual(code, 0, said)
        target = self.target("//rattle/crates/one:one_vs_two")
        self.assertEqual((target["role"], target["test"]), ("test", "passed"))
        self.assertNotIn("harness_proving", target)
        self.assertIn("//rattle/crates/one:one_vs_two  built; tests passed; no harness", said)
        self.assertEqual(proof_report.evidence(self.report(), target), "tests passed")

    def test_a_crate_with_proving_off_is_an_exception(self):
        self.rules = crate("rattle/crates/one", "one_rt", proved=False, test_proved=False) + crate("crates/two", "two", unproved=["slow"])
        self.scenario["events"] = events(self.rules)
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertEqual(self.target("//rattle/crates/one:one_rt")["proving"]["proved"], False)
        self.assertEqual(self.target("//crates/two:two")["proving"]["unproved_modules"], ["slow"])
        self.assertIn("proving is off", said)

    def test_targets_left_out_are_listed_and_the_run_is_not_all_clear(self):
        self.scenario["requested"] = labels_of(crate("rattle/crates/one", "one_rt"), manual=True)
        self.scenario["events"] = events(crate("rattle/crates/one", "one_rt"))
        code, said = self.run_tool("--exclude", "//crates/two/...")
        self.assertEqual(code, 4, said)
        two = self.target("//crates/two:two")
        self.assertEqual((two["requested"], two["build"], two["left_out"]), (False, "not run", "outside the requested targets"))
        self.assertEqual(self.report()["scope"], {"patterns": ["//..."], "exclude": ["//crates/two/..."]})
        self.assertIn("//crates/two:two", said)

    def test_a_crate_tagged_manual_is_left_out_but_the_derived_manual_rules_are_not_targets(self):
        self.rules = crate("rattle/crates/one", "one_rt") + crate("crates/two", "two", tags=["manual"])
        self.scenario["requested"] = labels_of(self.rules, manual=True)
        self.scenario["events"] = events(self.rules)
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertEqual(self.target("//crates/two:two")["left_out"], "tagged manual, which a wildcard skips")
        listed = [t["label"] for t in self.report()["targets"]]
        self.assertFalse([label for label in listed if label.endswith((".tests", ".dev"))])
        self.assertEqual(self.report()["verdict"]["reasons"], ["1 target was left out of the run: //crates/two:two"])

    def test_uncommitted_changes_keep_a_run_from_all_clear(self):
        self.write(os.path.join(self.module, "rattle", "crates", "one", "src", "new.rt"), "pub fn new() -> u32 { 1 }\n")
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertEqual(self.report()["source"]["exograph"]["dirty"], ["?? rattle/crates/one/src/new.rt"])
        self.assertIn("uncommitted", said)

    def test_a_checkout_that_changes_during_the_run_keeps_it_from_all_clear(self):
        for name, edited in (("Exograph", os.path.join(self.module, "MODULE.bazel")), ("Rattle", os.path.join(self.rattle, "BUILD.bazel")),
                             ("Rattle", os.path.join(self.rattle, "build", "rattle"))):
            with self.subTest(edited=edited):
                self.scenario["edit"] = [edited]
                code, said = self.run_tool()
                self.assertEqual(code, 4, said)
                self.assertIn(f"{name}'s checkout changed while the run went on", said)
                self.assertEqual(self.report()["source"][name.lower()]["changed_during_run"], True)
                self.assertEqual(self.report()["source"][name.lower()]["dirty"], [])
                self.git(self.repo, "checkout", "-q", "--", ".")
                self.git(self.rattle, "checkout", "-q", "--", ".")
                self.write(os.path.join(self.rattle, "build", "rattle"), "the compiler\n")

    def test_a_crate_whose_tests_twin_the_plan_lacks_has_unknown_proving(self):
        self.rules = [r for r in self.rules if r["rule"]["name"] != "//rattle/crates/one:one_rt.tests"]
        self.scenario["events"] = events(self.rules)
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertIsNone(self.target("//rattle/crates/one:one_rt")["proving"])
        self.assertIn("unknown proof settings", said)

    def test_what_bazel_and_the_report_leave_behind_is_not_a_change(self):
        os.symlink(self.top, os.path.join(self.module, "bazel-bin"))
        self.write(os.path.join(self.module, "MODULE.bazel.lock"), "{}\n")
        self.out = os.path.join(self.module, "toolchain", "report.json")
        os.makedirs(os.path.dirname(self.out))
        code, said = self.run_tool()
        self.assertEqual(code, 0, said)
        self.assertEqual(self.report()["source"]["exograph"]["dirty"], [])

    def test_a_rattle_checkout_without_git_or_compiler_is_said(self):
        loose = os.path.join(self.top, "loose")
        self.write(os.path.join(loose, "BUILD.bazel"), "")
        self.scenario["rattle"] = loose
        self.build_reads(loose)
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertEqual(self.report()["source"]["rattle"],
                         {"revision": None, "describe": None, "dirty": None, "compiler_sha256": None, "changed_during_run": False, "inputs_not_in_git": None,
                          "confirmed_by_build": True})
        self.assertIn("revision of Rattle is unknown", said)
        self.assertIn("compiler", said)

    def test_an_option_that_is_not_known_to_leave_the_run_whole_is_an_exception(self):
        # Among them: a wrapper that can skip the test program, packages hidden from the
        # query and the build alike, and an option that nobody here has heard of.
        for option in ("--output_groups=code", "--test_filter=one", "--build_tests_only", "--norun_validations", "--run_validations=false", "--test_tag_filters=-slow",
                       "--run_under=/bin/true", "--deleted_packages=rattle/crates/one", "--nobuild", "--override_module=other=/elsewhere", "--an_option_of_a_later_bazel"):
            with self.subTest(option=option):
                self.scenario["events"] = events(self.rules, opts=[option])
                code, said = self.run_tool()
                self.assertEqual(code, 4, said)
                self.assertIn("not known to leave the build and the tests whole: " + option, said)
                self.assertNotIn("ALL CLEAR", said)
                self.assertEqual(proof_report.evidence(self.report(), self.target("//rattle/crates/one:one_rt")), "unclear")

    def test_the_options_of_an_ordinary_builder_run_are_no_exception(self):
        ordinary = ["--incompatible_strict_action_env", "--nosandbox_default_allow_network", "--test_output=errors", "--test_timeout=600,1800,10800,10800",
                    f"--override_module=rattle={self.rattle}", "--disk_cache=/c", "--experimental_disk_cache_gc_max_size=100G", "--local_resources=cpu=8",
                    "--local_resources=memory=16384", "--cache_test_results=0", "--nocache_test_results", "--jobs=4"]
        self.scenario["events"] = events(self.rules, opts=ordinary)
        code, said = self.run_tool()
        self.assertEqual(code, 0, said)

    def test_a_run_whose_options_are_not_known_backs_no_citation(self):
        # The wrapper is on the command line, and the events that would say so are gone.
        self.scenario["events"] = [e for e in events(self.rules, opts=["--run_under=/bin/true"]) if "optionsParsed" not in e["id"]]
        code, said = self.run_tool("--bazel-flags=--run_under=/bin/true")
        self.assertEqual(code, 3, said)
        self.assertIsNone(self.report()["build"]["options"])
        self.assertIn("Options:     none recorded", said)
        self.assertEqual(proof_report.evidence(self.report(), self.target("//rattle/crates/one:one_rt_test")), "unclear")
        self.assertEqual(proof_report.evidence(self.report(), self.target("//rattle/crates/one:one_rt")), "unclear")
        # Options that lack the one this tool itself gave are not those of this build.
        for said_by_bazel in ({}, {"cmdLine": []}, {"cmdLine": ["--keep_going"]}):
            with self.subTest(options=said_by_bazel):
                self.scenario["events"] = [{"id": {"optionsParsed": {}}, "optionsParsed": said_by_bazel} if "optionsParsed" in e["id"] else e for e in events(self.rules)]
                code, said = self.run_tool()
                self.assertEqual(code, 3, said)
                self.assertIsNone(self.report()["build"]["options"])
        # Nor are options that name another event file than the one this run made.
        another = options("--build_event_json_file=/tmp/events.json")
        another["optionsParsed"]["cmdLine"].remove("@GIVEN@")
        # Two sets, three sets of which the last alone would do, and one that names the file twice.
        for others in ([another], [options(), options()], [options("--run_under=/bin/true"), options("--bogus"), options()], [options("@GIVEN@")]):
            listed = events(self.rules)
            at = next(i for i, e in enumerate(listed) if "optionsParsed" in e["id"])
            self.scenario["events"] = listed[:at] + others + listed[at + 1:]
            code, said = self.run_tool()
            self.assertEqual(code, 3, said)
            self.assertIsNone(self.report()["build"]["options"])
            self.assertEqual(proof_report.evidence(self.report(), self.target("//rattle/crates/one:one_rt")), "unclear")

    def test_an_option_on_the_command_line_reaches_the_report_through_bazels_own_events(self):
        # The stand-in, like Bazel, reports the options it was really given.
        code, said = self.run_tool("--bazel-flags=--run_under=/bin/true")
        self.assertEqual(code, 4, said)
        self.assertIn("not known to leave the build and the tests whole: --run_under=/bin/true", said)

    def test_events_without_their_options_start_or_expansion_are_incomplete(self):
        # Without the options nothing says that the build was not narrowed.
        for kind in ("optionsParsed", "started", "pattern"):
            with self.subTest(missing=kind):
                self.scenario["events"] = [e for e in events(self.rules) if kind not in e["id"]]
                code, said = self.run_tool()
                self.assertEqual(code, 3, said)
                self.assertEqual(self.report()["build"]["stream_complete"], False)
                self.assertIn("build events are not whole", said)

    def test_an_exit_code_that_bazels_events_contradict_is_incomplete(self):
        self.scenario["events"] = events(self.rules, exit_code=1)
        self.scenario["test_exit"] = 0
        code, said = self.run_tool()
        self.assertEqual(code, 3, said)
        self.assertEqual((self.report()["build"]["exit"], self.report()["build"]["events_exit"]), (0, 1))
        self.assertIn("exit code 0, but its build events say 1", said)
        self.assertNotIn("ALL CLEAR", said)

    def test_a_query_that_leaves_proof_attributes_out_gives_no_plan_and_keeps_the_targets(self):
        # `--proto:output_rule_attrs` can strip the attributes. Settings nobody read must
        # not count as proving being on, and the targets must not vanish with them.
        two = "//crates/two:two"
        for label, name in ((two, "proved"), (two, "unproved"), (two, "proves_on_build"), (two, "axioms"), (two, "processor"), (two, "with_tests"),
                            (two, "sliced"), (two, "needs_type_depth"),
                            (two + ".tests", "unproved"), (two + "_test", "harness"), (two + "_test", "io_harness"), (two + "_test_harness", "proved"),
                            (two + "_files", "tags"), (two, "name")):
            with self.subTest(label=label, attribute=name):
                stripped = copy.deepcopy(self.rules)
                for one in stripped:
                    if one["rule"]["name"] == label:
                        one["rule"]["attribute"] = [a for a in one["rule"]["attribute"] if a["name"] != name]
                rules, problems = proof_report.read_plan("".join(json.dumps(r) + "\n" for r in stripped))
                self.assertEqual(len(problems), 1)
                self.assertIn(f"`{name}`", problems[0])
                self.assertEqual(sorted(rules), sorted(r["rule"]["name"] for r in self.rules))
        self.assertEqual(proof_report.read_plan("".join(json.dumps(r) + "\n" for r in self.rules))[1], [])
        stripped = copy.deepcopy(self.rules)
        for one in stripped:
            if one["rule"]["name"] in (two, two + "_test"):
                one["rule"]["attribute"] = [a for a in one["rule"]["attribute"] if a["name"] not in ("axioms", "harness")]
        whole, self.rules = self.rules, stripped
        code, said = self.run_tool()
        self.assertEqual(code, 3, said)
        self.assertIn("the query left rules or attributes out", self.report()["plan"]["error"])
        self.assertNotIn("ALL CLEAR", said)
        self.assertEqual(len(self.report()["targets"]), 14)
        self.assertIsNone(self.target(two)["proving"])
        self.assertIsNone(self.target(two + "_test")["harness_proving"])
        self.assertEqual(self.target(two)["build"], "built")
        self.assertIn("1 target has unknown proof settings: //crates/two:two", said)
        self.rules = whole

    def test_a_build_that_read_another_rattle_checkout_is_said(self):
        other = os.path.join(self.top, "other", "rattle")
        self.write(os.path.join(other, "BUILD.bazel"), "")
        self.build_reads(other)
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertEqual(self.report()["source"]["rattle"]["confirmed_by_build"], False)
        self.assertIn("the build read another Rattle checkout than the one whose revision is recorded", said)
        self.assertIn("NOT THE CHECKOUT THE BUILD READ", said)
        self.assertEqual(proof_report.evidence(self.report(), self.target("//rattle/crates/one:one_rt")), "unclear")
        # With no word from the output base, the build's own options still say it.
        os.remove(os.path.join(self.output_base, "external", "rattle+"))
        code, said = self.run_tool()
        self.assertEqual(code, 0, said)
        self.assertEqual(self.report()["source"]["rattle"]["confirmed_by_build"], True)

    def test_a_crate_proved_given_axioms_is_an_exception(self):
        self.rules = crate("rattle/crates/one", "one_rt") + crate("crates/two", "two", axioms=["Prim.Axiom.lem"], kind="_binary")
        self.scenario["events"] = events(self.rules)
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertEqual(self.target("//crates/two:two")["proving"]["axioms"], ["Prim.Axiom.lem"])
        self.assertIn("1 target is proved only given axioms: //crates/two:two (Prim.Axiom.lem)", said)
        self.assertIn("given the axioms Prim.Axiom.lem", said)
        self.assertEqual(proof_report.evidence(self.report(), self.target("//crates/two:two")), "proved, with limits")
        self.assertEqual(proof_report.evidence(self.report(), self.target("//rattle/crates/one:one_rt")), "proved")

    def program_with_foreign_code(self, proved, unproved=()):
        """The rules that a `rattle_binary` with `cc_deps` comes to: its crate, shims and
        imports, and the program, which is conditional with foreign `axioms` and hosted,
        with no verdict, when it says `proved = False`."""
        at = "//rattle/crates/app:app"
        own = {"proved": proved, "proves_on_build": True, "axioms": [], "processor": None, "unproved": list(unproved), "sliced": False, "needs_type_depth": -1}
        found = [
            rule(at + ".crate", "_library", "rattle_binary", "app", with_tests=at + ".tests", **own),
            rule(at + ".tests", "_library", "rattle_binary", "app", ["manual"], with_tests=None, **own),
            rule(at + ".shims", "_shims", "rattle_binary", "app", with_tests=None, **own),
            rule(at + ".imports", "_imports", "rattle_binary", "app", crate=at + ".crate"),
            rule(at + "_files", "filegroup", "rattle_binary", "app"),
        ]
        if proved:
            # The macro passes the program only some of the crate's attributes: not `unproved`.
            return found + [rule(at, "_conditional_binary", "rattle_binary", "app", crate=at + ".crate", proved=True, unproved=[], axioms=["app::ffi::*"], processor=None,
                                 sliced=False, needs_type_depth=-1)]
        return found + [rule(at, "_hosted_binary", "rattle_binary", "app", crate=at + ".crate")]

    def test_a_program_with_foreign_code_is_conditional_and_its_shims_prove_nothing(self):
        self.rules = self.rules + self.program_with_foreign_code(proved=True)
        self.scenario["requested"] = labels_of(self.rules, manual=True)
        self.scenario["events"] = events(self.rules)
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        report = self.report()
        self.assertTrue(report["plan"]["ok"], report["plan"])
        app, shims = self.target("//rattle/crates/app:app"), self.target("//rattle/crates/app:app.shims")
        self.assertEqual((app["role"], app["proving"]["axioms"]), ("crate", ["app::ffi::*"]))
        self.assertEqual(proof_report.evidence(report, app), "proved, with limits")
        # `_shims` has a crate's attributes, `proved` among them, and only writes a file.
        self.assertEqual((shims["role"], "proving" in shims), ("other", False))
        self.assertEqual(proof_report.evidence(report, shims), "built")
        self.assertEqual(report["verdict"]["reasons"], ["1 target is proved only given axioms: //rattle/crates/app:app (app::ffi::*)"])

    def test_a_program_that_no_verdict_covers_is_an_exception(self):
        self.rules = self.rules + self.program_with_foreign_code(proved=False)
        self.scenario["requested"] = labels_of(self.rules, manual=True)
        self.scenario["events"] = events(self.rules)
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertIn("proving is off for 2 targets: //rattle/crates/app:app, //rattle/crates/app:app.crate", said)
        self.assertEqual(proof_report.evidence(self.report(), self.target("//rattle/crates/app:app")), "built, not proved")

    def test_a_rule_class_this_tool_does_not_know_is_an_exception(self):
        self.rules = self.rules + [rule("//rattle/crates/one:joined", "_some_new_program", "rattle_new", "joined", proved=True, unproved=[])]
        self.scenario["requested"] = labels_of(self.rules, manual=True)
        self.scenario["events"] = events(self.rules)
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertIn("1 target is of a rule class this tool does not know, so nothing says what building it proves: //rattle/crates/one:joined (_some_new_program)", said)
        self.assertEqual(self.target("//rattle/crates/one:joined")["role"], "other")

    def test_a_program_with_foreign_code_has_the_limits_of_the_crate_it_is_made_of(self):
        self.rules = self.rules + self.program_with_foreign_code(proved=True, unproved=["unused"])
        self.scenario["requested"] = labels_of(self.rules, manual=True)
        self.scenario["events"] = events(self.rules)
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        app = self.target("//rattle/crates/app:app")
        self.assertEqual((app["proving"]["unproved_modules"], app["proving"]["axioms"]), (["unused"], ["app::ffi::*"]))
        cited = proof_report.citation(self.report(), "//rattle/crates/app:app")
        self.assertEqual((cited["evidence"], cited["unproved_modules"], cited["axioms"]), ("proved, with limits", ["unused"], ["app::ffi::*"]))

    def test_a_sliced_crate_is_not_proved_by_its_own_build(self):
        # Its theorem only says that its types check: a program's verdict proves what it reaches.
        self.rules = crate("rattle/crates/one", "one_rt", sliced=True) + crate("crates/two", "two", depth=2048)
        self.scenario["events"] = events(self.rules)
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertIn("1 crate is sliced, so its own theorem only says that its types check: //rattle/crates/one:one_rt", said)
        self.assertEqual(proof_report.evidence(self.report(), self.target("//rattle/crates/one:one_rt")), "built, not proved")
        self.assertIn("3 targets are proved from one type depth up only: //crates/two:two (2048)", said)
        self.assertEqual(proof_report.evidence(self.report(), self.target("//crates/two:two")), "proved, with limits")
        self.assertIn("from type depth 2048 up", proof_report.render_citations(proof_report.cite(self.report(), ["//crates/two:two"])))

    def test_a_crate_proved_for_one_processor_is_an_exception(self):
        self.rules = crate("rattle/crates/one", "one_rt", processor="x86-64-v4+vbmi2+vnni+vpopcntdq") + crate("crates/two", "two")
        self.scenario["events"] = events(self.rules)
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertIn("3 targets are proved for one processor only: //rattle/crates/one:one_rt (x86-64-v4+vbmi2+vnni+vpopcntdq)", said)
        self.assertEqual(proof_report.evidence(self.report(), self.target("//rattle/crates/one:one_rt")), "proved, with limits")
        self.assertEqual(proof_report.evidence(self.report(), self.target("//rattle/crates/one:one_rt_test")), "tests passed, harness unproved")

    def test_a_processor_that_a_select_sets_is_not_read_as_no_processor(self):
        # A query has no configuration, so it cannot say which processor the build proves for.
        self.rules = crate("rattle/crates/one", "one_rt", processor=SELECT) + crate("crates/two", "two")
        self.scenario["events"] = events(self.rules)
        code, said = self.run_tool()
        self.assertEqual(code, 3, said)
        self.assertIn("comes without a usable `processor` attribute", self.report()["plan"]["error"])
        self.assertIsNone(self.target("//rattle/crates/one:one_rt")["proving"])
        # No target of a plan that is not ok is backed, the fully read ones included.
        for label in ("//rattle/crates/one:one_rt", "//crates/two:two", "//crates/two:two_test"):
            self.assertEqual(proof_report.evidence(self.report(), self.target(label)), "unclear")
        self.assertEqual(self.target("//crates/two:two")["proving"], proof_report.WHOLE)

    def test_a_crate_that_leaves_modules_unproved_is_proved_with_limits(self):
        self.rules = crate("rattle/crates/one", "one_rt", unproved_tests=["tests"]) + crate("crates/two", "two", unproved=["slow"])
        self.scenario["events"] = events(self.rules)
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertEqual(proof_report.evidence(self.report(), self.target("//crates/two:two")), "proved, with limits")
        # Modules that only the tests have are no part of the crate's own theorem.
        self.assertEqual(proof_report.evidence(self.report(), self.target("//rattle/crates/one:one_rt")), "proved")

    def test_a_build_file_that_bazel_does_not_see_is_an_exception(self):
        # `.bazelignore` hides a package from the query and from the build alike.
        self.write(os.path.join(self.module, "rattle", "crates", "hidden", "BUILD.bazel"), "# three\n")
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-q", "-m", "a package")
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertEqual(self.report()["plan"]["build_files_not_in_plan"], ["rattle/crates/hidden"])
        self.assertIn("1 package has a BUILD file and no target in Bazel's plan: //rattle/crates/hidden", said)

    def test_a_file_that_the_build_reads_and_git_does_not_hold_is_said(self):
        # An ignored file that a glob picks up: `git status` shows nothing.
        self.write(os.path.join(self.repo, ".gitignore"), "*.gen.rt\n")
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-q", "-m", "ignore")
        self.write(os.path.join(self.module, "rattle", "crates", "one", "src", "made.gen.rt"), "pub fn made() {}\n")
        outside = os.path.join(self.top, "elsewhere.rt")
        self.write(outside, "pub fn elsewhere() {}\n")
        self.scenario["sources"] += ["//rattle/crates/one:src/made.gen.rt"]
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertEqual(self.report()["source"]["exograph"]["dirty"], [])
        self.assertEqual(self.report()["source"]["exograph"]["inputs_not_in_git"], ["//rattle/crates/one:src/made.gen.rt"])
        self.assertEqual(self.report()["source"]["rattle"]["inputs_not_in_git"], [])
        self.assertIn("the build reads 1 file of Exograph that its commit does not hold: //rattle/crates/one:src/made.gen.rt", said)
        self.assertEqual(proof_report.evidence(self.report(), self.target("//rattle/crates/one:one_rt")), "unclear")
        # A tracked link that leaves the checkout, and a query that fails.
        os.remove(os.path.join(self.module, "rattle", "crates", "one", "src", "made.gen.rt"))
        os.symlink(outside, os.path.join(self.rattle, "linked.rt"))
        self.git(self.rattle, "add", "-A")
        self.git(self.rattle, "commit", "-q", "-m", "a link")
        self.scenario["sources"] = ["@rattle//:linked.rt", "@@rattle+//:BUILD.bazel", "@rattle//:build/rattle"]
        code, said = self.run_tool()
        self.assertEqual(self.report()["source"]["rattle"]["inputs_not_in_git"], ["@rattle//:linked.rt"])
        self.scenario["sources"] = None
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertIn("whether the build reads files of Exograph that its commit does not hold is unknown", said)

    def test_an_ignored_link_or_build_file_that_bazel_reads_is_said(self):
        # None of these shows in `git status`, and each changes what a clean checkout builds.
        self.write(os.path.join(self.repo, ".gitignore"), "*.gen.rt\nBUILD.bazel.local\n.bazelignore\nlocal.bzl\n")
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-q", "-m", "ignore")
        one = os.path.join(self.module, "rattle", "crates", "one")
        # An ignored link to a tracked file: its target is in the commit, the name is not.
        os.symlink("lib.rt", os.path.join(one, "src", "extra.gen.rt"))
        self.write(os.path.join(one, "local.bzl"), "X = 1\n")
        self.write(os.path.join(self.module, ".bazelignore"), "rust\n")
        self.assertEqual(self.git(self.repo, "status", "--porcelain"), "")
        self.scenario["sources"] += ["//rattle/crates/one:src/extra.gen.rt", "//rattle/crates/one:local.bzl"]
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertEqual(self.report()["source"]["exograph"]["inputs_not_in_git"], ["//:.bazelignore", "//rattle/crates/one:local.bzl", "//rattle/crates/one:src/extra.gen.rt"])
        query = next(call[-1] for call in self.bazel_calls() if "query" in call and call[-1].startswith('kind("source file"'))
        self.assertEqual(query, 'kind("source file", deps(//...)) + buildfiles(deps(//...))')

    def test_a_link_is_followed_as_the_system_follows_it(self):
        # `entry.rt` is a tracked link to `jump/../real.rt`. With `jump` an ignored link
        # to a folder elsewhere, the system opens that folder's neighbour, not `real.rt`.
        self.write(os.path.join(self.repo, ".gitignore"), "jump\n")
        src = os.path.join(self.module, "rattle", "crates", "one", "src")
        self.write(os.path.join(src, "real.rt"), "pub fn real() {}\n")
        os.symlink("jump/../real.rt", os.path.join(src, "entry.rt"))
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-q", "-m", "a link through a folder")
        self.write(os.path.join(self.top, "elsewhere", "real.rt"), "pub fn other() {}\n")
        os.makedirs(os.path.join(self.top, "elsewhere", "inner"))
        os.symlink(os.path.join(self.top, "elsewhere", "inner"), os.path.join(src, "jump"))
        self.assertEqual(self.git(self.repo, "status", "--porcelain"), "")
        with open(os.path.join(src, "entry.rt"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "pub fn other() {}\n")
        self.scenario["sources"] += ["//rattle/crates/one:src/entry.rt", "//rattle/crates/one:src/real.rt"]
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertIn("//rattle/crates/one:src/entry.rt", self.report()["source"]["exograph"]["inputs_not_in_git"])
        self.assertNotIn("//rattle/crates/one:src/real.rt", self.report()["source"]["exograph"]["inputs_not_in_git"])
        # With `jump` a tracked folder, the same link stays in the commit.
        os.remove(os.path.join(src, "jump"))
        self.write(os.path.join(self.repo, ".gitignore"), "")
        self.write(os.path.join(src, "jump", "inner.rt"), "\n")
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-q", "-m", "a folder")
        self.scenario["sources"] += ["//rattle/crates/one:src/jump/inner.rt"]
        code, said = self.run_tool()
        self.assertEqual(code, 0, said)

    def test_a_file_name_with_a_space_is_one_label(self):
        self.write(os.path.join(self.repo, ".gitignore"), "* copy\n")
        src = os.path.join(self.module, "rattle", "crates", "one", "src")
        self.write(os.path.join(src, "data"), "1\n")
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-q", "-m", "data")
        self.write(os.path.join(src, "data copy"), "2\n")
        self.assertEqual(self.git(self.repo, "status", "--porcelain"), "")
        self.scenario["sources"] += ["//rattle/crates/one:src/data", "//rattle/crates/one:src/data copy"]
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertEqual(self.report()["source"]["exograph"]["inputs_not_in_git"], ["//rattle/crates/one:src/data copy"])
        # A line that is no label of a file is not let pass.
        found = proof_report.inputs_not_in_git(["what is this", "//rattle/crates/one:src/data", "//no/colon"], {"": (self.module, [])})
        self.assertEqual(found, {"": ["//no/colon", "what is this"]})

    def test_a_list_of_inputs_that_lacks_what_it_must_hold_is_no_list(self):
        # A .bazelrc that narrows `query` (--noimplicit_deps, say), or a query that
        # prints nothing: the list is not the list of what the build reads.
        self.scenario["sources_exact"] = True
        for sources, lacking in (([], ("Exograph", "Rattle")), (["//rattle/crates/one:BUILD.bazel", "@rattle//:BUILD.bazel"], ("Exograph",)),
                                 (["//rattle/crates/one:BUILD.bazel", "//crates/two:BUILD.bazel"], ("Rattle",))):
            with self.subTest(sources=sources):
                self.scenario["sources"] = sources
                code, said = self.run_tool()
                self.assertEqual(code, 4, said)
                for name in lacking:
                    self.assertIn(f"whether the build reads files of {name} that its commit does not hold is unknown", said)
        query = next(call for call in self.bazel_calls() if "query" in call and call[-1].startswith('kind("source file"'))
        for option in ("--implicit_deps", "--tool_deps", "--nodep_deps", "--include_aspects"):
            self.assertIn(option, query)

    def test_what_only_the_rules_check_reads_is_compared_with_git_too(self):
        # rattle/check.py is no Bazel target, and it reads files that no rule lists.
        self.write(os.path.join(self.repo, ".gitignore"), "NOTES.md\n")
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-q", "-m", "ignore")
        self.write(os.path.join(self.module, "rattle", "crates", "one", "NOTES.md"), "## Open goals\n")
        self.assertEqual(self.git(self.repo, "status", "--porcelain"), "")
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertEqual(self.report()["source"]["exograph"]["inputs_not_in_git"], ["//:rattle/crates/one/NOTES.md"])
        os.remove(os.path.join(self.module, "rattle", "crates", "one", "NOTES.md"))
        self.write(os.path.join(self.repo, ".gitignore"), "check.py\n")
        self.git(self.repo, "rm", "-q", "--cached", "rattle/check.py")
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-q", "-m", "the check is local")
        self.assertEqual(self.git(self.repo, "status", "--porcelain"), "")
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertEqual(self.report()["source"]["exograph"]["inputs_not_in_git"], ["//:rattle/check.py"])

    def test_a_link_that_the_rules_check_follows_has_to_end_in_the_commit(self):
        # No Bazel rule lists NOTES.md, and git status is clean: the link is tracked.
        self.write(os.path.join(self.top, "notes-elsewhere.md"), "## Open goals\n")
        one = os.path.join(self.module, "rattle", "crates", "one")
        os.symlink(os.path.join(self.top, "notes-elsewhere.md"), os.path.join(one, "NOTES.md"))
        self.write(os.path.join(one, "PLAN.md"), "plan\n")
        os.symlink("PLAN.md", os.path.join(one, "TODO.md"))
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-q", "-m", "linked notes")
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertEqual(self.report()["source"]["exograph"]["inputs_not_in_git"], ["//:rattle/crates/one/NOTES.md"])

    def test_a_crate_folder_that_is_a_link_is_walked_as_the_rules_check_walks_it(self):
        # rattle/crates/linked is a tracked link to a folder of the same checkout, where git
        # ignores a NOTES.md that the rules check reads through the link.
        self.write(os.path.join(self.repo, ".gitignore"), "NOTES.md\n")
        shared = os.path.join(self.module, "shared", "native", "linked")
        self.write(os.path.join(shared, "src", "lib.rt"), "pub fn linked() {}\n")
        os.symlink("../../shared/native/linked", os.path.join(self.module, "rattle", "crates", "linked"))
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-q", "-m", "a crate behind a link")
        code, said = self.run_tool()
        self.assertEqual(code, 0, said)
        self.write(os.path.join(shared, "NOTES.md"), "## Open goals\n")
        self.assertEqual(self.git(self.repo, "status", "--porcelain"), "")
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertEqual(self.report()["source"]["exograph"]["inputs_not_in_git"], ["//:rattle/crates/linked/NOTES.md"])
        # A link that leads back up is walked once.
        os.remove(os.path.join(shared, "NOTES.md"))
        os.symlink("..", os.path.join(self.module, "rattle", "crates", "one", "up"))
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-q", "-m", "a loop")
        code, said = self.run_tool()
        self.assertEqual(code, 0, said)

    def test_a_second_name_for_a_crate_folder_has_to_be_in_the_commit(self):
        # An ignored link rattle/crates/copy -> one: the rules check finds two crates, and a
        # clean checkout has one. The folder was walked as `one`; the link is looked at
        # all the same.
        self.write(os.path.join(self.repo, ".gitignore"), "*copy\n")
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-q", "-m", "ignore")
        # One name that the walk meets before `one`, and one that it meets after.
        os.symlink("one", os.path.join(self.module, "rattle", "crates", "copy"))
        os.symlink("one", os.path.join(self.module, "rattle", "crates", "zcopy"))
        self.assertEqual(self.git(self.repo, "status", "--porcelain"), "")
        found = proof_report.files_under(self.module, "rattle/crates")
        both = [name + part for name in ("rattle/crates/copy", "rattle/crates/zcopy") for part in ("", "/BUILD.bazel", "/src/lib.rt")]
        self.assertEqual([path for path in found if "copy" in path], both)
        # A link that cannot be looked at leaves a hole, and a list with a hole is none.
        real_lstat = os.lstat

        def lstat(path, **how):
            if str(path).endswith("zcopy"):
                raise OSError(5, "Input/output error")
            return real_lstat(path, **how)

        with mock.patch.object(os, "lstat", lstat):
            self.assertIsNone(proof_report.files_under(self.module, "rattle/crates"))
        # So does the folder at the top, when it cannot be looked at. Only one that is
        # not there is empty.
        for failing in ("lstat", "stat", "listdir"):
            real = getattr(os, failing)

            def fails(path, *more, real=real, **how):
                if str(path).endswith(os.path.join("rattle", "crates")):
                    raise OSError(5, "Input/output error")
                return real(path, *more, **how)

            with mock.patch.object(os, failing, fails):
                self.assertIsNone(proof_report.files_under(self.module, "rattle/crates"), failing)
        self.assertEqual(proof_report.files_under(self.module, "rattle/none"), [])
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertEqual(self.report()["source"]["exograph"]["inputs_not_in_git"], ["//:" + path for path in both])

    def test_a_folder_that_is_another_folder_under_a_second_name_is_walked_too(self):
        # No link: a mount of `one` over `two`, say. Both are ordinary folders that are
        # one folder to the system, and git sees nothing. The rules check reads each
        # under its own name, and a file that only one of the names has in git is found.
        base = os.path.join(self.module, "rattle", "crates")
        self.write(os.path.join(base, "two", "BUILD.bazel"), "")
        self.write(os.path.join(base, "two", "NOTES.md"), "")
        real_stat = os.stat

        def same(path, **how):
            seen = real_stat(path, **how)
            if str(path) == os.path.join(base, "two"):
                first = real_stat(os.path.join(base, "one"))
                return os.stat_result((seen.st_mode, first.st_ino, first.st_dev, *tuple(seen)[3:10]))
            return seen

        with mock.patch.object(os, "stat", same):
            found = proof_report.files_under(self.module, "rattle/crates")
        self.assertIn("rattle/crates/one/BUILD.bazel", found)
        self.assertEqual([path for path in found if "/two/" in path], ["rattle/crates/two/BUILD.bazel", "rattle/crates/two/NOTES.md"])
        # A folder inside itself ends the walk there, and the link that makes it is listed.
        os.symlink("..", os.path.join(base, "two", "back"))
        found = proof_report.files_under(self.module, "rattle/crates")
        self.assertEqual([path for path in found if "/two/" in path], ["rattle/crates/two/BUILD.bazel", "rattle/crates/two/NOTES.md", "rattle/crates/two/back"])
        with mock.patch.object(proof_report, "WALK_LIMIT", 2):
            self.assertIsNone(proof_report.files_under(self.module, "rattle/crates"))
        # The limit counts folders too: ten empty ones are ten entries.
        for number in range(10):
            os.mkdir(os.path.join(self.module, "rattle", "empty", str(number)) if number else os.path.join(self.module, "rattle", "empty"))
        self.assertEqual(proof_report.files_under(self.module, "rattle/empty"), [])
        with mock.patch.object(proof_report, "WALK_LIMIT", 2):
            self.assertIsNone(proof_report.files_under(self.module, "rattle/empty"))

    def test_an_ordinary_folder_that_is_a_folder_above_it_leaves_the_inputs_unknown(self):
        # A mount of rattle/crates onto an ignored, empty rattle/crates/local: the rules check
        # finds a crate `local` there that a clean checkout lacks. No link says where
        # this leads, and what the folder holds under that name cannot be told.
        base = os.path.join(self.module, "rattle", "crates")
        os.mkdir(os.path.join(base, "local"))
        self.assertIsNotNone(proof_report.files_under(self.module, "rattle/crates"))
        real_stat = os.stat

        def same(path, **how):
            seen = real_stat(path, **how)
            if str(path) == os.path.join(base, "local"):
                top = real_stat(base)
                return os.stat_result((seen.st_mode, top.st_ino, top.st_dev, *tuple(seen)[3:10]))
            return seen

        with mock.patch.object(os, "stat", same):
            self.assertIsNone(proof_report.files_under(self.module, "rattle/crates"))

    def test_a_folder_that_cannot_be_read_leaves_the_inputs_unknown(self):
        locked = os.path.join(self.module, "rattle", "crates", "one", "locked")
        os.mkdir(locked, 0o000)
        self.addCleanup(lambda: os.path.isdir(locked) and os.chmod(locked, 0o700))
        if os.access(locked, os.R_OK):
            self.skipTest("this user reads every folder")
        self.assertIsNone(proof_report.files_under(self.module, "rattle/crates"))
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertIsNone(self.report()["source"]["exograph"]["inputs_not_in_git"])
        self.assertIn("whether the build reads files of Exograph that its commit does not hold is unknown", said)
        self.assertEqual(proof_report.evidence(self.report(), self.target("//rattle/crates/one:one_rt")), "unclear")

    def test_a_folder_on_the_way_has_to_be_in_the_commit(self):
        # `check.py` is a tracked link to `scratch/../actual_check.py`. The system needs
        # the folder `scratch` to follow it, and a clean checkout has none.
        rt = os.path.join(self.module, "rattle")
        os.rename(os.path.join(rt, "check.py"), os.path.join(rt, "actual_check.py"))
        os.symlink("scratch/../actual_check.py", os.path.join(rt, "check.py"))
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-q", "-m", "a link through a folder")
        os.mkdir(os.path.join(rt, "scratch"))
        self.assertEqual(self.git(self.repo, "status", "--porcelain"), "")
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertEqual(self.report()["source"]["exograph"]["inputs_not_in_git"], ["//:rattle/check.py"])
        self.assertEqual(self.report()["rules_check"]["exit"], 0)

    def test_only_the_compiler_itself_may_be_untracked(self):
        # Not another name for it: a clean checkout has no such file.
        self.write(os.path.join(self.top, "upstream", ".gitignore"), "rattle/build/\nlocal-tool\n")
        self.git(os.path.join(self.top, "upstream"), "add", "-A")
        self.git(os.path.join(self.top, "upstream"), "commit", "-q", "-m", "ignore")
        os.symlink("build/rattle", os.path.join(self.rattle, "local-tool"))
        self.scenario["sources"] += ["@rattle//:local-tool"]
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertEqual(self.report()["source"]["rattle"]["inputs_not_in_git"], ["@rattle//:local-tool"])

    def test_a_replaced_commit_does_not_lend_its_name(self):
        # `git replace` gives a commit's name to other contents. The tool reads without it.
        first = self.git(self.repo, "rev-parse", "HEAD")
        self.write(os.path.join(self.module, "rattle", "crates", "one", "src", "lib.rt"), "pub fn one() -> u32 { 2 }\n")
        self.git(self.repo, "add", "-A")
        self.git(self.repo, "commit", "-q", "-m", "two")
        second = self.git(self.repo, "rev-parse", "HEAD")
        self.git(self.repo, "replace", first, second)
        self.git(self.repo, "checkout", "-q", "--detach", first)
        self.assertEqual(self.git(self.repo, "status", "--porcelain"), "")
        state = proof_report.source_state(self.module, lambda path: False)
        self.assertEqual(state["revision"], first)
        self.assertNotEqual(state["dirty"], [])

    def test_a_tracked_link_to_a_tracked_file_is_held_by_the_commit(self):
        # As Rattle's own checkout has them: a folder that is a link to another folder.
        self.write(os.path.join(self.top, "upstream", "antt", "lib", "Text.antt"), "-- text\n")
        os.symlink("../antt/lib", os.path.join(self.rattle, "lib"))
        self.git(self.rattle, "add", "-A")
        self.git(self.rattle, "commit", "-q", "-m", "a linked folder")
        self.scenario["sources"] += ["@rattle//:lib/Text.antt", "@rattle//:lib"]
        code, said = self.run_tool()
        self.assertEqual(code, 0, said)
        self.assertEqual(self.report()["source"]["rattle"]["inputs_not_in_git"], [])

    def test_a_change_that_git_was_told_not_to_show_is_said(self):
        hidden = os.path.join(self.module, "rattle", "crates", "one", "src", "lib.rt")
        self.git(self.repo, "update-index", "--assume-unchanged", "rattle/crates/one/src/lib.rt")
        self.write(hidden, "pub fn one() -> u32 { 2 }\n")
        self.assertEqual(self.git(self.repo, "status", "--porcelain"), "")
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertEqual(self.report()["source"]["exograph"]["dirty"], ["hidden rattle/crates/one/src/lib.rt"])

    def test_git_variables_of_the_caller_do_not_point_at_another_repository(self):
        other = os.path.join(self.top, "third")
        self.write(os.path.join(other, "file"), "x\n")
        self.commit(other)
        self.write(os.path.join(self.module, "rattle", "crates", "one", "src", "new.rt"), "// not committed\n")
        done = subprocess.run(self.command(), capture_output=True, text=True, timeout=120,
                              env=dict(self.env(), GIT_DIR=os.path.join(other, ".git"), GIT_WORK_TREE=other, GIT_INDEX_FILE=os.path.join(other, ".git", "index")))
        self.assertEqual(done.returncode, 4, done.stdout + done.stderr)
        self.assertEqual(self.report()["source"]["exograph"]["revision"], self.git(self.repo, "rev-parse", "HEAD"))
        self.assertEqual(self.report()["source"]["exograph"]["dirty"], ["?? rattle/crates/one/src/new.rt"])

    def test_rattle_is_looked_at_before_the_plan_is_read(self):
        # The plan is what Rattle's macros make of the BUILD files, so a Rattle that moves
        # after the plan was read has to count as one that changed during the run.
        self.run_tool()
        outputs = [next(a for a in call if a.startswith("--output=")) for call in self.bazel_calls() if "query" in call]
        self.assertEqual(outputs, ["--output=location", "--output=streamed_jsonproto", "--output=label", "--output=label", "--output=location"])

    def test_the_build_is_told_to_read_the_recorded_rattle_checkout(self):
        # A .bazelrc line for `build` that the queries do not get names another checkout.
        # The tool's own option comes after it, and Bazel takes the last.
        other = os.path.join(self.top, "other", "rattle")
        self.write(os.path.join(other, "BUILD.bazel"), "")
        self.scenario["events"] = events(self.rules, opts=[f"--override_module=rattle={other}"])
        code, said = self.run_tool()
        self.assertEqual(code, 0, said)
        test = next(call for call in self.bazel_calls() if "test" in call)
        self.assertEqual(test[test.index("--") - 2], f"--override_module=rattle={self.rattle}")
        self.assertEqual(self.report()["build"]["options"][-1], "--override_module=rattle=$RATTLE")
        self.assertEqual(self.report()["source"]["rattle"]["confirmed_by_build"], True)
        # Events whose options name another checkout last are of a build that read it.
        listed = events(self.rules)
        at = next(i for i, e in enumerate(listed) if "optionsParsed" in e["id"])
        listed[at]["optionsParsed"]["cmdLine"].append(f"--override_module=rattle={other}")
        self.scenario["events"] = listed
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        self.assertEqual(self.report()["source"]["rattle"]["confirmed_by_build"], False)
        # And events without options confirm nothing, whatever the output base holds. That
        # is not known, which is no sign of another checkout.
        self.scenario["events"] = [e for e in events(self.rules) if "optionsParsed" not in e["id"]]
        code, said = self.run_tool()
        self.assertEqual(code, 3, said)
        self.assertIsNone(self.report()["source"]["rattle"]["confirmed_by_build"])
        self.assertIn("nothing confirms that the build read the Rattle checkout", said)
        self.assertNotIn("the build read another Rattle checkout", said)

    def test_the_plan_and_the_inputs_are_of_the_recorded_rattle_checkout_too(self):
        # The path that the caller gave may come to name another checkout (a link that an
        # installation moves) between the first query and the others. Every query after
        # the one that found Rattle is told to read what was recorded, as the build is.
        self.run_tool(f"--bazel-flags=--override_module=rattle={self.top}/current --disk_cache=/c")
        calls = self.bazel_calls()
        queries = [call for call in calls if "query" in call]
        bound = f"--override_module=rattle={self.rattle}"
        self.assertNotIn(bound, queries[0])
        self.assertEqual([call[-3] for call in queries[1:3]], [bound, bound])
        self.assertIn(bound, queries[3])
        for call in queries[1:] + [next(call for call in calls if "test" in call)]:
            named = [option for option in call if option.startswith("--override_module=rattle=")]
            self.assertEqual(named[-1], bound)

    def test_queries_that_read_another_rattle_checkout_give_no_plan(self):
        # An option that only the queries get, a repository override in a .bazelrc say,
        # which the build's events never show. Asked again after the plan, with the same
        # options, Bazel names another checkout than the one recorded, or none.
        other = os.path.join(self.top, "other", "rattle")
        self.write(os.path.join(other, "BUILD.bazel"), "")
        # A checkout whose BUILD file is a link to the recorded one's is another checkout
        # all the same: its macros are its own.
        shared = os.path.join(self.top, "shared", "rattle")
        os.makedirs(shared)
        os.symlink(os.path.join(self.rattle, "BUILD.bazel"), os.path.join(shared, "BUILD.bazel"))
        # A folder in the recorded checkout, with a colon in its name: read up to the first
        # colon, its BUILD file would be taken for one in the recorded checkout.
        inside = os.path.join(self.rattle, "snapshot:old")
        for later, words in ((other, "asked again, Bazel names "), (shared, "asked again, Bazel names "), (inside, "asked again, Bazel names "),
                             (None, "asked again, Bazel could not say where Rattle is")):
            with self.subTest(later=later):
                self.scenario["rattle_later"] = later
                if os.path.exists(self.scenario["log"]):
                    os.remove(self.scenario["log"])
                code, said = self.run_tool()
                self.assertEqual(code, 3, said)
                self.assertEqual(self.report()["plan"]["ok"], False)
                self.assertIn("the queries that gave the plan did not read the recorded Rattle checkout: " + words, self.report()["plan"]["error"])
                if later:
                    self.assertTrue(self.report()["plan"]["error"].endswith(os.sep + os.path.basename(later)), self.report()["plan"]["error"])
                self.assertIn("Bazel could not list the module's targets", said)
                # The build itself went well, and read the recorded checkout. Its proof
                # settings are of the plan, though, and the plan backs nothing.
                self.assertEqual(self.report()["source"]["rattle"]["confirmed_by_build"], True)
                for label in ("//rattle/crates/one:one_rt", "//rattle/crates/one:one_rt_test", "//rattle/crates/one:one_rt_test_harness"):
                    self.assertEqual(proof_report.evidence(self.report(), self.target(label)), "unclear")
                cited = subprocess.run([sys.executable, TOOL, "cite", self.out, "//rattle/crates/one:one_rt"], capture_output=True, text=True, timeout=60)
                self.assertEqual((cited.returncode, "//rattle/crates/one:one_rt: unclear" in cited.stdout), (1, True), cited.stdout)

    def test_the_folder_that_bazel_names_is_read_from_the_end_of_its_answer(self):
        named = proof_report._folder_named
        self.assertEqual(named("/work/rattle/BUILD.bazel:1:1: source file @rattle//:BUILD.bazel\n"), "/work/rattle")
        self.assertEqual(named("/work/rattle/snapshot:old/BUILD.bazel:1:1: source file @rattle//:BUILD.bazel\n"), "/work/rattle/snapshot:old")
        self.assertEqual(named("/work/a b/BUILD.bazel:12:3: source file @@rattle+//:BUILD.bazel"), "/work/a b")
        for unclear in ("", "\n", "rattle/BUILD.bazel:1:1: source file @rattle//:BUILD.bazel", "/work/rattle/BUILD.bazel", "/work/rattle/BUILD:1:1: source file @rattle//:BUILD",
                        "/work/rattle/BUILD.bazel:1:1: source file @rattle//:BUILD.bazel\n/work/other/BUILD.bazel:1:1: source file @rattle//:BUILD.bazel\n",
                        "/work/a/BUILD.bazel:1:1: source file x/BUILD.bazel:1:1: source file @rattle//:BUILD.bazel",
                        "/work/rattle/BUILD.bazel:1:1: source file @rattle//:BUILD.bazel and more"):
            self.assertIsNone(named(unclear), unclear)

    def test_a_crate_without_complete_default_outputs_is_not_built(self):
        # A library's proof checks are among its default outputs.
        for group in ([], [{"name": "default", "incomplete": True, "fileSets": [{"id": "0"}]}]):
            with self.subTest(group=group):
                changed = events(self.rules)
                for event in changed:
                    if event["id"].get("targetCompleted", {}).get("label") == "//rattle/crates/one:one_rt":
                        event["completed"]["outputGroup"] = group
                self.scenario["events"] = changed
                code, said = self.run_tool()
                self.assertEqual(code, 3, said)
                self.assertEqual(self.target("//rattle/crates/one:one_rt")["build"], "not run")
                self.assertIn("no complete default outputs", said)

    def test_a_failed_test_attempt_stands_when_the_summary_never_comes(self):
        cut = [e for e in events(self.rules) if e["id"].get("testSummary", {}).get("label") != "//rattle/crates/one:one_rt_test"]
        cut.insert(-2, {"id": {"testResult": {"label": "//rattle/crates/one:one_rt_test", "run": 1, "shard": 1, "attempt": 1, "configuration": {"id": "c1"}}},
                        "testResult": {"status": "FAILED"}})
        self.scenario["events"] = cut
        self.scenario["test_exit"] = 3
        code, said = self.run_tool()
        self.assertEqual(code, 1, said)
        self.assertEqual((self.target("//rattle/crates/one:one_rt_test")["test"], self.target("//rattle/crates/one:one_rt_test")["test_status"]), ("failed", "FAILED"))

    def test_a_rule_that_bazel_built_as_another_kind_is_not_built(self):
        changed = events(self.rules)
        for event in changed:
            if event["id"].get("targetConfigured", {}).get("label") == "//rattle/crates/one:one_rt":
                event["configured"]["targetKind"] = "_binary rule"
        self.scenario["events"] = changed
        code, said = self.run_tool()
        self.assertEqual(code, 3, said)
        self.assertEqual(self.target("//rattle/crates/one:one_rt")["build"], "not run")
        self.assertIn("the plan lists a _library rule, and Bazel built a _binary rule", said)

    def test_a_failure_message_names_nobodys_home_folder(self):
        self.scenario["events"] = events(self.rules, fail=["//rattle/crates/one:one_rt"])
        self.scenario["test_exit"] = 1
        code, said = self.run_tool()
        self.assertEqual(code, 1, said)
        detail = self.target("//rattle/crates/one:one_rt")["build_detail"]
        self.assertIn("~/.cache/bz/sandbox/7/goal", detail)
        with open(self.out, encoding="utf-8") as f:
            self.assertNotIn("/home/", f.read())

    def test_an_address_or_a_url_in_an_option_is_struck_out(self):
        redact = proof_report.Redactor(self.module, self.rattle)
        self.assertEqual(redact("--remote_cache=grpcs://cache.internal.example:9092/x --bes_backend=192.0.2.7:443"), "--remote_cache=$URL --bes_backend=$ADDRESS:443")
        self.assertEqual(redact(f"{self.rattle}/home/x /Users/someone/.cache /home/a-b/c bazel 9.3.1"), "$RATTLE/home/x ~/.cache ~/c bazel 9.3.1")
        self.assertEqual(redact("cc -I/home/someone/include -L=/home/someone/lib a/home/kept"), "cc -I~/include -L=~/lib a/home/kept")
        self.assertEqual(redact("no connection to 192.0.2.7. Fetching HTTPS://Cache.Example/x failed"), "no connection to $ADDRESS. Fetching $URL failed")
        self.assertEqual(redact("reading @/home/someone/arguments [/home/someone/x] </home/someone/y>"), "reading @~/arguments [~/x] <~/y>")

    def test_a_long_list_of_changes_keeps_its_count(self):
        dirty = proof_report._capped([f"?? file{number}" for number in range(100)])
        self.assertEqual((len(dirty), proof_report._uncapped(dirty), proof_report._uncapped(dirty[:7]), proof_report._uncapped([])), (51, 100, 7, 0))
        code, said = self.run_tool()
        report = self.report()
        report["source"]["exograph"]["dirty"] = dirty
        self.assertIn("Exograph's sources had uncommitted changes (100 paths)", proof_report.judge(report)["reasons"][0])
        self.assertIn("100 UNCOMMITTED CHANGES", proof_report.render(report))

    def test_a_target_built_without_its_default_outputs_is_not_built(self):
        changed = events(self.rules, opts=["--output_groups=code"])
        for event in changed:
            if event["id"].get("targetCompleted", {}).get("label") == "//rattle/crates/one:one_rt":
                event["completed"]["outputGroup"] = [{"name": "code"}]
        self.scenario["events"] = changed
        code, said = self.run_tool()
        self.assertEqual(code, 3, said)
        self.assertEqual(self.target("//rattle/crates/one:one_rt")["build"], "not run")
        self.assertIn("code", self.target("//rattle/crates/one:one_rt")["build_detail"])

    def test_a_failing_rules_check_fails_the_run(self):
        self.write(os.path.join(self.module, "rattle", "check.py"), "import sys\nprint('one: sets proved = False', file=sys.stderr)\nprint('2 native crates, 1 problems')\nsys.exit(1)\n")
        self.git(self.repo, "commit", "-q", "-am", "break")
        code, said = self.run_tool()
        self.assertEqual(code, 1, said)
        self.assertEqual(self.report()["rules_check"]["problems"], ["one: sets proved = False"])

    def test_a_signal_right_after_the_rules_check_has_ended_keeps_its_failure(self):
        self.write(os.path.join(self.module, "rattle", "check.py"), "import sys\nprint('one: sets proved = False', file=sys.stderr)\nprint('2 native crates, 1 problems')\nsys.exit(1)\n")
        self.git(self.repo, "commit", "-q", "-am", "break")
        self.command()
        args = argparse.Namespace(module=self.module, out=self.out, bazel=shlex.quote(self.fake), bazel_flags="", mode="proved", exclude=[], patterns=[])
        runner = proof_report.Runner()
        before = {number: signal.getsignal(number) for number in proof_report.SIGNALS}
        self.addCleanup(lambda: [signal.signal(number, handler) for number, handler in before.items()])
        runner.install()
        real_call, checks = runner.call, []

        def call(argv, *more, **how):
            result = real_call(argv, *more, **how)
            if argv[-1].endswith("check.py"):
                checks.append(result[0])
                os.kill(os.getpid(), signal.SIGTERM)
            return result

        runner.call = call
        with mock.patch.dict(os.environ, FAKE_BAZEL=self.scenario_file), contextlib.redirect_stderr(io.StringIO()):
            report = proof_report.run(args, runner)
        self.assertEqual(checks, [1])
        self.assertEqual(report["state"], "interrupted")
        self.assertEqual((report["rules_check"]["ran"], report["rules_check"]["exit"], report["rules_check"]["problems"]), (True, 1, ["one: sets proved = False"]))
        self.assertEqual(report["build"]["ran"], False)

    def test_what_a_failed_query_still_listed_is_kept(self):
        # With --keep_going a query prints the packages it could load and exits non-zero.
        self.scenario["universe_exit"] = 3
        self.scenario["universe_error"] = "ERROR: no such package 'rattle/crates/gone'\n"
        self.scenario["events"] = [None]
        self.scenario["hang_at"] = 0
        tool = self.start_and_wait_for_hang()
        tool.send_signal(signal.SIGINT)
        said = tool.communicate(timeout=60)[0]
        self.assertEqual(tool.returncode, 3, said)
        report = self.report()
        self.assertEqual((report["plan"]["ok"], len(report["targets"])), (False, 14))
        self.assertIn("no such package", report["plan"]["error"])
        self.assertEqual({t["build"] for t in report["targets"]}, {"not run"})
        # A line that is no rule costs the plan, not the rules around it.
        rules, problems = proof_report.read_plan(json.dumps(self.rules[0]) + "\n{\"type\": \"RULE\", \"rule\"\n" + json.dumps(self.rules[1]) + "\n")
        self.assertEqual((len(rules), len(problems)), (2, 1))
        self.assertIn("line 2", problems[0])

    def test_a_plan_bazel_cannot_give_is_never_all_clear(self):
        self.scenario["universe_exit"] = 7
        self.scenario["universe_error"] = "ERROR: no such package 'rattle/crates/gone'\n"
        self.rules = []
        code, said = self.run_tool()
        self.assertEqual(code, 3, said)
        self.assertIn("no such package", self.report()["plan"]["error"])
        self.assertNotIn("ALL CLEAR", said)

    def test_a_target_the_plan_lacks_is_kept_and_the_run_is_incomplete(self):
        extra = crate("rattle/crates/three", "three_rt")
        self.scenario["events"] = events(self.rules + extra)
        code, said = self.run_tool()
        self.assertEqual(code, 3, said)
        self.assertEqual(self.target("//rattle/crates/three:three_rt")["build"], "built")
        self.assertEqual(self.target("//rattle/crates/three:three_rt")["planned"], False)
        # A crate whose proof settings nobody read backs no citation.
        self.assertEqual(proof_report.evidence(self.report(), self.target("//rattle/crates/three:three_rt")), "unclear")
        self.assertEqual(proof_report.evidence(self.report(), self.target("//rattle/crates/three:three_rt_test")), "unclear")

    def test_a_report_that_cannot_be_written_is_said_before_anything_runs(self):
        self.out = os.path.join(self.top, "no-such-folder", "report.json")
        code, said = self.run_tool()
        self.assertEqual(code, 2, said)
        self.assertIn("the report cannot be written", said)
        self.assertFalse(os.path.exists(self.scenario["log"]))

    def test_no_targets_is_not_all_clear(self):
        self.rules = []
        self.scenario["requested"] = []
        code, said = self.run_tool()
        self.assertEqual(code, 3, said)


class InterruptedRuns(Module):
    def interrupted_scenario(self):
        """Bazel has built the first crate and hangs in the second; on SIGINT it says what it
        dropped and ends with its exit code 8, as a real Bazel does."""
        full = events(self.rules)
        cut = events(self.rules, stop_before="//crates/two:two")
        self.scenario["events"] = cut + [None]
        self.scenario["hang_at"] = len(cut)
        left = [l for l in labels_of(self.rules) if not any(e["id"].get("targetCompleted", {}).get("label") == l for e in cut)]
        self.scenario["on_interrupt"] = [aborted("targetCompleted", l) for l in left] + [finished(8, "INTERRUPTED"), METRICS]
        return full, left

    def test_an_interrupted_run_keeps_what_ran_and_what_did_not(self):
        _, left = self.interrupted_scenario()
        tool = self.start_and_wait_for_hang()
        tool.send_signal(signal.SIGINT)
        said = tool.communicate(timeout=60)[0]
        self.assertEqual(tool.returncode, 3, said)
        self.assertIn("INCOMPLETE", said)
        self.assertNotIn("ALL CLEAR", said)
        report = self.report()
        self.assertEqual((report["state"], report["verdict"]["result"], report["build"]["exit"]), ("interrupted", "incomplete", 8))
        self.assertEqual(self.target("//rattle/crates/one:one_rt")["build"], "built")
        self.assertEqual(self.target("//rattle/crates/one:one_rt_test")["test"], "passed")
        for label in left:
            self.assertEqual(self.target(label)["build"], "not run", label)
            self.assertIn(label, said)
        self.assertEqual(self.target("//crates/two:two_test")["test"], "not run")
        self.assertEqual(self.show()[0], 3)
        # What did finish stays citable: the sources were confirmed after the interruption.
        self.assertEqual(report["source"]["rattle"]["confirmed_by_build"], True)
        self.assertEqual(proof_report.evidence(report, self.target("//rattle/crates/one:one_rt")), "proved")
        self.assertEqual(proof_report.evidence(report, self.target("//rattle/crates/one:one_rt_test")), "tests passed")
        self.assertEqual(proof_report.evidence(report, self.target("//crates/two:two")), "not run")

    def test_sigterm_is_an_interruption_too(self):
        self.interrupted_scenario()
        tool = self.start_and_wait_for_hang()
        tool.send_signal(signal.SIGTERM)
        said = tool.communicate(timeout=60)[0]
        self.assertEqual(tool.returncode, 3, said)
        self.assertEqual(self.report()["state"], "interrupted")

    def test_a_killed_run_leaves_a_report_that_says_it_did_not_end(self):
        self.interrupted_scenario()
        tool = self.start_and_wait_for_hang()
        tool.kill()
        os.kill(self.stand_in(), signal.SIGKILL)
        tool.communicate(timeout=60)
        report = self.report()
        self.assertEqual((report["state"], report["verdict"]["result"]), ("running", "incomplete"))
        self.assertEqual({t["build"] for t in report["targets"]}, {"not run"})
        self.assertEqual(sorted(t["label"] for t in report["targets"] if t["requested"]), sorted(labels_of(self.rules)))
        code, said = self.show()
        self.assertEqual(code, 3, said)
        self.assertIn("did not end", said)
        self.assertNotIn("ALL CLEAR", said)

    def test_a_run_killed_before_bazel_answers_leaves_a_report_that_did_not_end(self):
        self.scenario["hang_version"] = True
        tool = self.start_and_wait_for_hang()
        tool.kill()
        os.kill(self.stand_in(), signal.SIGKILL)
        tool.communicate(timeout=60)
        code, said = self.show()
        self.assertEqual(code, 3, said)
        self.assertIn("did not end", said)

    def test_a_run_never_writes_over_a_report(self):
        # Not over a report of an earlier run, whatever it says, and not over any other
        # file: so no older all clear can stand where a later run was killed, or failed.
        code, said = self.run_tool()
        self.assertEqual((code, self.show()[0]), (0, 0), said)
        before = self.report()["id"]
        os.remove(self.scenario["log"])
        self.scenario["events"] = events(self.rules, fail=["//rattle/crates/one:one_rt"])
        code, said = self.run_tool(again=False)
        self.assertEqual(code, 2, said)
        self.assertIn("exists already, and a run never writes over a file: nothing was run", said)
        self.assertFalse(os.path.exists(self.scenario["log"]))
        self.assertEqual(self.report()["id"], before)
        self.assertEqual(os.listdir(self.top).count("report.json"), 1)
        self.assertEqual([name for name in os.listdir(self.top) if name.startswith("report.json.")], [])

    def test_the_report_stays_in_the_folder_it_was_started_in(self):
        # `--out` goes through a link that moves while Bazel runs, as `bazel-bin` does,
        # to a folder that has a report of that name already.
        first, second = os.path.join(self.top, "base-a"), os.path.join(self.top, "base-b")
        os.mkdir(first)
        os.mkdir(second)
        self.out = os.path.join(second, "report.json")
        code, said = self.run_tool()
        self.assertEqual((code, self.show()[0]), (0, 0), said)
        older = self.report()["id"]
        link = os.path.join(self.top, "bin")
        os.symlink(first, link)
        self.interrupted_scenario()
        tool = subprocess.Popen(self.command()[:-1] + [os.path.join(link, "report.json")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=self.env())
        self.addCleanup(tool.stdout.close)
        deadline = time.time() + 60
        while not self.stand_in():
            self.assertLess(time.time(), deadline, "the stand-in never reached its hang")
            time.sleep(0.05)
        os.remove(link)
        os.symlink(second, link)
        tool.send_signal(signal.SIGINT)
        said = tool.communicate(timeout=60)[0]
        self.assertEqual(self.report()["id"], older)
        written = proof_report.load(os.path.join(first, "report.json"))
        self.assertEqual(written["state"], "interrupted")
        # The tool says where the report is, which is not where the path now leads.
        self.assertIn(f"report written to {os.path.join(first, 'report.json')}\n", said)
        self.assertIn(f"{os.path.join(link, 'report.json')} names another folder now than when the run started", said)
        self.assertIn(f"Rattle proof report {written['id']}\n", said)
        # `..` after a link is taken as the system takes it: the folder above the link's target.
        os.makedirs(os.path.join(self.top, "deep", "inner"))
        os.remove(link)
        os.symlink(os.path.join(self.top, "deep", "inner"), link)
        self.assertEqual(proof_report.destination(os.path.join(link, "..", "r.json")), os.path.join(self.top, "deep", "r.json"))

    def test_a_run_that_cannot_write_its_first_report_leaves_no_report(self):
        # The disk is full, say. The file that the run made is empty, and no report.
        self.command()
        args = argparse.Namespace(module=self.module, out=self.out, bazel=shlex.quote(self.fake), bazel_flags="", mode="proved", exclude=[], patterns=[])

        def full(report, path):
            raise OSError(28, "No space left on device")

        with mock.patch.object(proof_report, "save", full), self.assertRaises(OSError):
            proof_report.run(args, proof_report.Runner())
        self.assertEqual(os.path.getsize(self.out), 0)
        code, said = self.show()
        self.assertEqual(code, 2, said)
        self.assertIn("INVALID", said)
        # And the next run does not take the name either.
        code, said = self.run_tool(again=False)
        self.assertEqual(code, 2, said)

    def test_a_run_killed_at_its_very_start_leaves_no_report_or_one_that_did_not_end(self):
        # The tool waits forever for the first file it reads.
        os.remove(os.path.join(self.module, ".bazelversion"))
        os.mkfifo(os.path.join(self.module, ".bazelversion"))
        tool = subprocess.Popen(self.command(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=self.env())
        self.addCleanup(tool.stdout.close)
        deadline = time.time() + 60
        while not os.path.exists(self.out) or not os.path.getsize(self.out):
            self.assertLess(time.time(), deadline, "the first report never came")
            time.sleep(0.05)
        tool.kill()
        tool.communicate(timeout=60)
        code, said = self.show()
        self.assertEqual(code, 3, said)
        self.assertIn("did not end", said)

    def test_a_signal_during_the_last_look_at_the_sources_is_an_interruption(self):
        self.command()
        args = argparse.Namespace(module=self.module, out=self.out, bazel=shlex.quote(self.fake), bazel_flags="", mode="proved", exclude=[], patterns=[])
        runner = proof_report.Runner()
        before = {number: signal.getsignal(number) for number in proof_report.SIGNALS}
        self.addCleanup(lambda: [signal.signal(number, handler) for number, handler in before.items()])
        runner.install()
        real_state, calls = proof_report.rattle_state, []

        def rattle_state(folder):
            calls.append(folder)
            if len(calls) == 2:
                os.kill(os.getpid(), signal.SIGTERM)
            return real_state(folder)

        with mock.patch.dict(os.environ, FAKE_BAZEL=self.scenario_file), mock.patch.object(proof_report, "rattle_state", rattle_state), contextlib.redirect_stderr(io.StringIO()):
            report = proof_report.run(args, runner)
        self.assertEqual(len(calls), 2)
        self.assertEqual((report["state"], report["verdict"]["result"]), ("interrupted", "incomplete"))
        self.assertEqual(self.report()["state"], "interrupted")

    def test_the_outcomes_are_in_the_file_before_the_last_steps(self):
        # Bazel has ended with a failure, and the step after it hangs and is killed.
        self.scenario["events"] = events(self.rules, fail=["//rattle/crates/one:one_rt"])
        self.scenario["test_exit"] = 1
        self.scenario["hang_info"] = True
        tool = self.start_and_wait_for_hang()
        tool.kill()
        os.kill(self.stand_in(), signal.SIGKILL)
        tool.communicate(timeout=60)
        report = self.report()
        self.assertEqual((report["state"], report["verdict"]["result"]), ("running", "incomplete"))
        self.assertEqual((self.target("//rattle/crates/one:one_rt")["build"], self.target("//crates/two:two")["build"]), ("failed", "built"))
        self.assertIn("//rattle/crates/one:one_rt", self.show()[1])

    def test_a_second_run_does_not_write_the_file_of_one_that_is_going_on(self):
        self.interrupted_scenario()
        tool = self.start_and_wait_for_hang()
        before = self.report()["id"]
        code, said = self.run_tool(again=False)
        self.assertEqual(code, 2, said)
        self.assertIn("exists already", said)
        self.assertEqual(self.report()["id"], before)
        tool.send_signal(signal.SIGINT)
        tool.communicate(timeout=60)
        self.assertEqual(self.report()["state"], "interrupted")
        self.assertEqual([name for name in os.listdir(self.top) if name.startswith("report.json")], ["report.json"])

    def test_a_signal_while_the_last_report_is_written_waits_for_it(self):
        # The run has ended by then: the file says `finished`, and it is whole.
        self.command()
        args = argparse.Namespace(module=self.module, out=self.out, bazel=shlex.quote(self.fake), bazel_flags="", mode="proved", exclude=[], patterns=[])
        runner = proof_report.Runner()
        before = {number: signal.getsignal(number) for number in proof_report.SIGNALS}
        self.addCleanup(lambda: [signal.signal(number, handler) for number, handler in before.items()])
        runner.install()
        real_save, seen = proof_report.save, []

        def save(report, path):
            if report["state"] == "finished":
                os.kill(os.getpid(), signal.SIGTERM)
                seen.append(runner.interrupted)
            real_save(report, path)

        with mock.patch.dict(os.environ, FAKE_BAZEL=self.scenario_file), mock.patch.object(proof_report, "save", save), contextlib.redirect_stderr(io.StringIO()):
            report = proof_report.run(args, runner)
        self.assertEqual(seen, [False])
        self.assertTrue(runner.interrupted)
        self.assertEqual((report["state"], report["verdict"]["result"]), ("finished", "all clear"))
        self.assertEqual(self.report()["id"], report["id"])

    def test_a_bazel_that_dies_mid_stream_is_incomplete_even_if_every_target_was_seen(self):
        full = events(self.rules)
        self.scenario["events"] = full[:-2]
        self.scenario["test_exit"] = 0
        code, said = self.run_tool()
        self.assertEqual(code, 3, said)
        self.assertEqual(self.report()["build"]["stream_complete"], False)
        self.assertIn("build events", said)

    def test_a_torn_last_line_is_dropped_not_trusted(self):
        cut = events(self.rules, stop_before="//crates/two:two")
        self.scenario["events"] = cut + [None]
        self.scenario["hang_at"] = len(cut)
        self.scenario["torn"] = json.dumps(completed("//crates/two:two"))[:-9]
        tool = self.start_and_wait_for_hang()
        tool.send_signal(signal.SIGINT)
        said = tool.communicate(timeout=60)[0]
        self.assertEqual(tool.returncode, 3, said)
        self.assertEqual(self.target("//crates/two:two")["build"], "not run")

    def test_an_interruption_before_bazel_starts_leaves_every_target_unrun(self):
        self.scenario["events"] = [None]
        self.scenario["hang_at"] = 0
        tool = self.start_and_wait_for_hang()
        tool.send_signal(signal.SIGINT)
        said = tool.communicate(timeout=60)[0]
        self.assertEqual(tool.returncode, 3, said)
        self.assertEqual({t["build"] for t in self.report()["targets"]}, {"not run"})


class CheckerRuns(Module):
    def test_a_checker_run_is_never_all_clear_and_builds_nothing(self):
        code, said = self.run_tool("--mode", "checker")
        self.assertEqual(code, 5, said)
        self.assertIn("CHECKED ONLY", said)
        self.assertNotIn("ALL CLEAR", said)
        report = self.report()
        self.assertEqual((report["mode"], report["verdict"]["result"], report["build"]["ran"]), ("checker", "checked only", False))
        self.assertEqual({t["build"] for t in report["targets"]}, {"not run"})
        self.assertEqual(self.target("//rattle/crates/one:one_rt")["checks"], {"//rattle/crates/one:one_rt.dev": "passed", "//rattle/crates/one:one_rt.tests.dev": "passed"})
        self.assertFalse([c for c in self.bazel_calls() if "test" in c or "build" in c])
        self.assertEqual(sum("run" in c for c in self.bazel_calls()), 4)

    # Checker trials run in label order. The portable //crates target
    # now precedes the native //rattle/crates target.
    def test_a_failed_check_fails_and_an_interrupted_one_is_incomplete(self):
        self.scenario["dev"] = {"//crates/two:two.tests.dev": 1}
        code, said = self.run_tool("--mode", "checker")
        self.assertEqual(code, 1, said)
        self.assertEqual(self.target("//crates/two:two")["checks"]["//crates/two:two.tests.dev"], "failed")
        self.scenario["dev"] = {}
        self.scenario["hang_run"] = "//rattle/crates/one:one_rt.dev"
        tool = self.start_and_wait_for_hang("--mode", "checker")
        tool.send_signal(signal.SIGINT)
        said = tool.communicate(timeout=60)[0]
        self.assertEqual(tool.returncode, 3, said)
        self.assertEqual(self.target("//rattle/crates/one:one_rt")["checks"], {"//rattle/crates/one:one_rt.dev": "not run", "//rattle/crates/one:one_rt.tests.dev": "not run"})
        self.assertEqual(self.target("//crates/two:two")["checks"]["//crates/two:two.dev"], "passed")
        # The trial that was interrupted gave no options: with it, nothing confirms the
        # checkout, though the two before it named the right one.
        self.assertIsNone(self.report()["build"]["options"])
        self.assertIsNone(self.report()["source"]["rattle"]["confirmed_by_build"])

    def test_a_checker_run_that_is_killed_keeps_the_trials_that_ended(self):
        self.scenario["dev"] = {"//crates/two:two.dev": 1}
        self.scenario["hang_run"] = "//crates/two:two.tests.dev"
        tool = self.start_and_wait_for_hang("--mode", "checker")
        tool.kill()
        os.kill(self.stand_in(), signal.SIGKILL)
        tool.communicate(timeout=60)
        self.assertEqual(self.report()["state"], "running")
        self.assertEqual(self.target("//crates/two:two")["checks"], {"//crates/two:two.dev": "failed", "//crates/two:two.tests.dev": "not run"})
        self.assertEqual(self.target("//rattle/crates/one:one_rt")["checks"], {"//rattle/crates/one:one_rt.dev": "not run", "//rattle/crates/one:one_rt.tests.dev": "not run"})
        code, said = self.show()
        self.assertEqual(code, 3, said)
        self.assertIn("1 check failed: //crates/two:two.dev", said)

    def test_a_signal_while_a_trials_events_are_read_keeps_the_trials_failure(self):
        # The trial had ended, with a failure, when the signal came.
        self.scenario["dev"] = {"//crates/two:two.dev": 1}
        self.command()
        args = argparse.Namespace(module=self.module, out=self.out, bazel=shlex.quote(self.fake), bazel_flags="", mode="checker", exclude=[], patterns=[])
        runner = proof_report.Runner()
        before = {number: signal.getsignal(number) for number in proof_report.SIGNALS}
        self.addCleanup(lambda: [signal.signal(number, handler) for number, handler in before.items()])
        runner.install()
        real_read, calls = proof_report.read_events, []

        def read_events(path):
            calls.append(path)
            if len(calls) == 1:
                os.kill(os.getpid(), signal.SIGTERM)
            return real_read(path)

        with mock.patch.dict(os.environ, FAKE_BAZEL=self.scenario_file), mock.patch.object(proof_report, "read_events", read_events), contextlib.redirect_stderr(io.StringIO()):
            report = proof_report.run(args, runner)
        self.assertEqual(len(calls), 1)
        self.assertEqual((report["state"], report["verdict"]["result"]), ("interrupted", "incomplete"))
        self.assertEqual(self.target("//crates/two:two")["checks"], {"//crates/two:two.dev": "failed", "//crates/two:two.tests.dev": "not run"})
        self.assertIn("1 check failed: //crates/two:two.dev", report["verdict"]["reasons"])

    def test_a_signal_right_after_a_trial_has_ended_keeps_the_trials_failure(self):
        # The checker had exited, with a failure, and no child was told to stop.
        self.scenario["dev"] = {"//crates/two:two.dev": 1}
        self.command()
        args = argparse.Namespace(module=self.module, out=self.out, bazel=shlex.quote(self.fake), bazel_flags="", mode="checker", exclude=[], patterns=[])
        runner = proof_report.Runner()
        before = {number: signal.getsignal(number) for number in proof_report.SIGNALS}
        self.addCleanup(lambda: [signal.signal(number, handler) for number, handler in before.items()])
        runner.install()
        real_call, trials = runner.call, []

        def call(argv, *more, **how):
            result = real_call(argv, *more, **how)
            if "run" in argv and result[0] is not None:
                trials.append(result[0])
                os.kill(os.getpid(), signal.SIGTERM)
            return result

        runner.call = call
        with mock.patch.dict(os.environ, FAKE_BAZEL=self.scenario_file), contextlib.redirect_stderr(io.StringIO()):
            report = proof_report.run(args, runner)
        self.assertEqual(trials, [1])
        self.assertEqual((report["state"], report["verdict"]["result"]), ("interrupted", "incomplete"))
        self.assertEqual(self.target("//crates/two:two")["checks"], {"//crates/two:two.dev": "failed", "//crates/two:two.tests.dev": "not run"})
        self.assertIn("1 check failed: //crates/two:two.dev", report["verdict"]["reasons"])

    def test_a_crate_with_proving_off_has_no_checker(self):
        self.rules = crate("rattle/crates/one", "one_rt", proved=False, test_proved=False) + crate("crates/two", "two")
        self.scenario["requested"] = labels_of(self.rules, manual=True)
        code, said = self.run_tool("--mode", "checker")
        self.assertEqual(code, 5, said)
        self.assertEqual(self.target("//rattle/crates/one:one_rt")["checks"], {})
        self.assertIn("1 crate has no checker", said)

    def test_a_checker_run_in_which_no_check_ran_is_incomplete(self):
        for requested in (["//rattle/crates/one:one_rt_files"], labels_of(crate("rattle/crates/one", "one_rt", proved=False, test_proved=False), manual=True)):
            with self.subTest(requested=requested[0]):
                if len(requested) > 1:
                    self.rules = crate("rattle/crates/one", "one_rt", proved=False, test_proved=False)
                self.scenario["requested"] = requested
                code, said = self.run_tool("--mode", "checker", "//rattle/crates/one/...")
                self.assertEqual(code, 3, said)
                self.assertIn("no check ran", said)
                self.assertIn("What ran:    nothing: no checker trial ran", said)
                self.assertIn("ran no checker", said)
                self.assertNotIn("CHECKED ONLY", said)
                self.assertFalse([c for c in self.bazel_calls() if "run" in c])

    def test_a_checker_run_records_its_command(self):
        self.run_tool("--mode", "checker", "--bazel-flags=--disk_cache=/c")
        self.assertEqual(self.report()["build"], {"ran": False, "command": "fake-bazel run --disk_cache=/c --override_module=rattle=$RATTLE NAME.dev",
                                                  "options": ["--disk_cache=/c", "--override_module=rattle=$RATTLE"]})
        self.assertEqual(self.report()["source"]["rattle"]["confirmed_by_build"], True)

    def test_a_checker_run_with_an_option_that_may_skip_the_checker_is_incomplete(self):
        # `bazel run --script_path=FILE` writes a script, runs nothing and exits 0.
        code, said = self.run_tool("--mode", "checker", "--bazel-flags=--script_path=/tmp/checker-script")
        self.assertEqual(code, 3, said)
        self.assertIn("not known to leave it whole: --script_path=/tmp/checker-script", said)
        self.assertNotIn("CHECKED ONLY", said)
        # The same from a .bazelrc, which the command line does not show: every trial's
        # own events give the options it really had.
        self.scenario["run_rc"] = ["--script_path=/tmp/checker-script"]
        code, said = self.run_tool("--mode", "checker")
        self.assertEqual(code, 3, said)
        self.assertIn("not known to leave it whole: --script_path=/tmp/checker-script", said)
        self.assertNotIn("CHECKED ONLY", said)
        # No trial is a pass: nothing says that a checker ran.
        for label in ("//rattle/crates/one:one_rt", "//crates/two:two"):
            self.assertEqual(set(self.target(label)["checks"].values()), {"not run"})
            self.assertEqual(proof_report.evidence(self.report(), self.target(label)), "not run")
        self.assertIn("4 checks did not run", said)
        self.assertIn("ran no checker", said)
        self.assertIn("  - no check ran\n", said)
        self.assertNotIn("have no crate with a checker", said)
        # A trial that fails is a failure all the same.
        self.scenario["dev"] = {"//rattle/crates/one:one_rt.dev": 1}
        code, said = self.run_tool("--mode", "checker")
        self.assertEqual(code, 1, said)
        self.assertEqual(self.target("//rattle/crates/one:one_rt")["checks"], {"//rattle/crates/one:one_rt.dev": "failed", "//rattle/crates/one:one_rt.tests.dev": "not run"})
        self.scenario.pop("dev")
        # A trial that leaves no options behind is not known to have run the checker.
        self.scenario.pop("run_rc")
        self.scenario["run_without_options"] = True
        code, said = self.run_tool("--mode", "checker")
        self.assertEqual(code, 3, said)
        self.assertIsNone(self.report()["build"]["options"])
        self.assertEqual(set(self.target("//rattle/crates/one:one_rt")["checks"].values()), {"not run"})
        self.assertNotIn("CHECKED ONLY", said)
        self.assertIsNone(self.report()["source"]["rattle"]["confirmed_by_build"])
        # One trial without options is enough to leave the checkout unconfirmed.
        self.scenario.pop("run_without_options")
        self.scenario["run_without_options_for"] = "//rattle/crates/one:one_rt.dev"
        code, said = self.run_tool("--mode", "checker")
        self.assertEqual(code, 3, said)
        self.assertEqual(self.target("//rattle/crates/one:one_rt")["checks"], {"//rattle/crates/one:one_rt.dev": "not run", "//rattle/crates/one:one_rt.tests.dev": "passed"})
        self.assertIsNone(self.report()["build"]["options"])
        self.assertIsNone(self.report()["source"]["rattle"]["confirmed_by_build"])


class Running(unittest.TestCase):
    """The runner on its own: one command, and a signal while it runs."""

    def run_one(self, kill):
        runner = proof_report.Runner()
        before = {number: signal.getsignal(number) for number in proof_report.SIGNALS}
        self.addCleanup(lambda: [signal.signal(number, handler) for number, handler in before.items()])
        runner.install()
        with tempfile.TemporaryDirectory() as folder:
            mark = os.path.join(folder, "started")
            # Exits 1 by itself, a moment after the signal that it never gets.
            child = f"import os, sys, time\nopen({mark!r}, 'w').close()\nwhile os.path.exists({mark!r}):\n    time.sleep(0.02)\nsys.exit(1)\n"
            real_communicate = subprocess.Popen.communicate

            def communicate(process, *more, **how):
                deadline = time.monotonic() + 60
                while not os.path.exists(mark):
                    if process.poll() is not None or time.monotonic() > deadline:
                        raise AssertionError("the command did not start")
                    time.sleep(0.02)
                os.kill(os.getpid(), signal.SIGTERM)
                os.remove(mark)
                return real_communicate(process, *more, **how)

            with mock.patch.object(subprocess.Popen, "communicate", communicate), mock.patch.object(os, "killpg", kill), contextlib.redirect_stderr(io.StringIO()):
                code = runner.call([sys.executable, "-c", child], folder)[0]
        return runner, code

    def test_a_command_that_could_not_be_told_to_stop_keeps_its_result(self):
        def refused(*_):
            raise PermissionError(1, "Operation not permitted")

        runner, code = self.run_one(refused)
        self.assertEqual((code, runner.interrupted, runner.cut), (1, True, False))
        # After the interruption nothing else starts.
        self.assertEqual(runner.call([sys.executable, "-c", "pass"], os.getcwd()), (None, "", ""))

    def test_a_second_signal_during_the_first_does_not_interrupt_twice(self):
        told, runners = [], []

        def kill(group, number):
            told.append(number)
            if len(told) == 1:
                # Another signal arrives while the first is being passed on.
                runners[0]._on_signal(signal.SIGHUP, None)

        real_init = proof_report.Runner.__init__

        def init(runner):
            real_init(runner)
            runners.append(runner)

        with mock.patch.object(proof_report.Runner, "__init__", init):
            runner, code = self.run_one(kill)
        self.assertEqual((told, runner.interrupted, runner.cut), ([signal.SIGINT], True, True))

    def test_a_command_that_was_told_to_stop_has_no_result(self):
        told = []
        runner, code = self.run_one(lambda group, number: told.append(number))
        self.assertEqual((told, runner.interrupted, runner.cut), ([signal.SIGINT], True, True))
        self.assertEqual(code, 1)


class Judging(Module):
    """No change to a complete, all-clear report may leave it all clear, except one that
    makes no claim weaker."""

    def complete(self):
        code, said = self.run_tool()
        self.assertEqual(code, 0, said)
        return self.report()

    def test_every_weakening_of_a_complete_report_loses_the_all_clear(self):
        report = self.complete()
        self.assertEqual(proof_report.judge(report)["result"], "all clear")

        def first(role):
            return next(i for i, t in enumerate(report["targets"]) if t["requested"] and t["role"] == role)

        crate_at, test_at, harness_at, other_at = first("crate"), first("test"), first("harness"), first("other")
        changes = {
            "still running": lambda r: r.update(state="running"),
            "interrupted": lambda r: r.update(state="interrupted"),
            "an unknown state": lambda r: r.update(state="done"),
            "checker mode": lambda r: r.update(mode="checker"),
            "no end time": lambda r: r.update(ended=None),
            "bazel did not run": lambda r: r["build"].update(ran=False),
            "bazel exit 1": lambda r: r["build"].update(exit=1),
            "bazel exit unknown": lambda r: r["build"].update(exit=None),
            "bazel interrupted": lambda r: r["build"].update(exit=8),
            "stream cut": lambda r: r["build"].update(stream_complete=False),
            "narrowing option": lambda r: r["build"]["options"].append("--test_filter=x"),
            "a test wrapper": lambda r: r["build"]["options"].append("--run_under=/bin/true"),
            "no options": lambda r: r["build"].pop("options") and r["build"].update(stream_complete=False),
            "options unknown": lambda r: r["build"].update(options=None, stream_complete=False),
            "options unknown in a stream said to be whole": lambda r: r["build"].update(options=None),
            "a stream not said to be whole": lambda r: r["build"].pop("stream_complete"),
            "events with another exit code": lambda r: r["build"].update(events_exit=1),
            "events with no exit code": lambda r: r["build"].pop("events_exit"),
            "no plan": lambda r: r["plan"].update(ok=False),
            "plan and bazel disagree": lambda r: r["plan"].update(not_expanded=["//x:y"]),
            "rules check did not run": lambda r: r["rules_check"].update(ran=False),
            "rules check failed": lambda r: r["rules_check"].update(exit=1),
            "no targets": lambda r: r.update(targets=[]),
            "the targets of one package gone": lambda r: r.update(targets=[t for t in r["targets"] if "/two:" not in t["label"]]),
            "one target gone": lambda r: r["targets"].pop(crate_at),
            "a plan with another count": lambda r: r["plan"].update(targets=r["plan"]["targets"] - 1),
            "a plan without its labels": lambda r: r["plan"].pop("labels_sha256"),
            "a build file outside the plan": lambda r: r["plan"].update(build_files_not_in_plan=["rattle/crates/hidden"]),
            "build files unknown": lambda r: r["plan"].update(build_files_not_in_plan=None),
            "no word on build files": lambda r: r["plan"].pop("build_files_not_in_plan"),
            "an unknown rule class": lambda r: r["targets"][crate_at].update(rule="_new_program"),
            "no rule class": lambda r: r["targets"][crate_at].pop("rule"),
            "a crate not run": lambda r: r["targets"][crate_at].update(build="not run"),
            "a crate failed": lambda r: r["targets"][crate_at].update(build="failed"),
            "a crate with an unknown outcome": lambda r: r["targets"][crate_at].update(build="fine"),
            "a crate left out": lambda r: r["targets"][crate_at].update(requested=False, left_out="outside the requested targets"),
            "a crate unplanned": lambda r: r["targets"][crate_at].update(planned=False),
            "a crate unproved": lambda r: r["targets"][crate_at]["proving"].update(proved=False),
            "a crate with unknown proving": lambda r: r["targets"][crate_at].update(proving=None),
            "an unproved module": lambda r: r["targets"][crate_at]["proving"].update(unproved_modules=["m"]),
            "an unproved test module": lambda r: r["targets"][crate_at]["proving"].update(unproved_test_modules=["tests"]),
            "proofs not checked on build": lambda r: r["targets"][crate_at]["proving"].update(proves_on_build=False),
            "a test not run": lambda r: r["targets"][test_at].update(test="not run"),
            "a test failed": lambda r: r["targets"][test_at].update(test="failed"),
            "a test with no result": lambda r: r["targets"][test_at].update(test=None),
            "an unproved harness": lambda r: r["targets"][test_at].update(harness_proving=False),
            "a harness with unknown settings": lambda r: r["targets"][test_at].update(harness_proving=None),
            "axioms": lambda r: r["targets"][crate_at]["proving"].update(axioms=["Prim.Axiom.lem"]),
            "no word on axioms": lambda r: r["targets"][crate_at]["proving"].pop("axioms"),
            "one processor": lambda r: r["targets"][crate_at]["proving"].update(processor="x86-64-v3"),
            "sliced": lambda r: r["targets"][crate_at]["proving"].update(sliced=True),
            "no word on slicing": lambda r: r["targets"][crate_at]["proving"].pop("sliced"),
            "a type depth": lambda r: r["targets"][crate_at]["proving"].update(needs_type_depth=2048),
            "no word on the type depth": lambda r: r["targets"][crate_at]["proving"].pop("needs_type_depth"),
            "no word on unproved modules": lambda r: r["targets"][crate_at]["proving"].pop("unproved_modules"),
            "no word on unproved test modules": lambda r: r["targets"][crate_at]["proving"].pop("unproved_test_modules"),
            "a crate with no role and no settings": lambda r: (r["targets"][crate_at].pop("role"), r["targets"][crate_at].update(proving=None)),
            "a crate called another role, with no settings": lambda r: r["targets"][crate_at].update(role="other", proving=None),
            "no word on the harnesses of a test": lambda r: r["targets"][test_at].pop("harness_proving"),
            "a failed test with no role": lambda r: (r["targets"][test_at].pop("role"), r["targets"][test_at].update(test="failed", test_status="FAILED")),
            "a failed test called a crate": lambda r: r["targets"][test_at].update(role="crate", test="failed"),
            "a test with no role": lambda r: r["targets"][test_at].pop("role"),
            "a test without its list of harnesses": lambda r: r["targets"][test_at].pop("harnesses"),
            "a test with no harness": lambda r: r["targets"][test_at].update(harnesses=[]),
            "a test on a harness that the report lacks": lambda r: r["targets"][test_at].update(harnesses=["//missing:harness"]),
            "a test on a harness that is a plain target": lambda r: r["targets"][test_at].update(harnesses=[r["targets"][other_at]["label"]] * 2),
            "a test on its crate in a harness's place": lambda r: r["targets"][test_at].update(harnesses=[r["targets"][test_at]["harnesses"][0], r["targets"][crate_at]["label"]]),
            "a test on one harness twice": lambda r: r["targets"][test_at].update(harnesses=r["targets"][test_at]["harnesses"][:1] * 2),
            "a test on one harness of its two": lambda r: r["targets"][test_at].update(harnesses=r["targets"][test_at]["harnesses"][:1]),
            "a harness of a test with proving off": lambda r: r["targets"][harness_at]["proving"].update(proved=False),
            "a plain target called a crate": lambda r: r["targets"][other_at].update(role="crate"),
            "no word on the processor": lambda r: r["targets"][crate_at]["proving"].pop("processor"),
            "exograph revision unknown": lambda r: r["source"]["exograph"].update(revision=None),
            "exograph dirty": lambda r: r["source"]["exograph"].update(dirty=[" M rattle/x"]),
            "exograph dirt unknown": lambda r: r["source"]["exograph"].update(dirty=None),
            "rattle revision unknown": lambda r: r["source"]["rattle"].update(revision=None),
            "rattle dirty": lambda r: r["source"]["rattle"].update(dirty=["?? x"]),
            "compiler unknown": lambda r: r["source"]["rattle"].update(compiler_sha256=None),
            "an input of exograph outside git": lambda r: r["source"]["exograph"].update(inputs_not_in_git=["//a:made.rt"]),
            "an input of rattle outside git": lambda r: r["source"]["rattle"].update(inputs_not_in_git=["@rattle//a:made.rt"]),
            "inputs unknown": lambda r: r["source"]["exograph"].update(inputs_not_in_git=None),
            "no word on inputs": lambda r: r["source"]["rattle"].pop("inputs_not_in_git"),
            "a hidden change": lambda r: r["source"]["exograph"].update(dirty=["hidden rattle/x"]),
            "another rattle checkout built": lambda r: r["source"]["rattle"].update(confirmed_by_build=False),
            "rattle checkout unconfirmed": lambda r: r["source"]["rattle"].update(confirmed_by_build=None),
            "no rattle": lambda r: r["source"].update(rattle=None),
            "no exograph": lambda r: r["source"].update(exograph=None),
            "exograph changed during the run": lambda r: r["source"]["exograph"].update(changed_during_run=True),
            "rattle changed during the run": lambda r: r["source"]["rattle"].update(changed_during_run=True),
            "unknown whether rattle changed": lambda r: r["source"]["rattle"].update(changed_during_run=None),
            "no word on whether exograph changed": lambda r: r["source"]["exograph"].pop("changed_during_run"),
            "scope narrowed": lambda r: r["scope"].update(patterns=["//rattle/crates/..."]),
            "scope with exclusions": lambda r: r["scope"].update(exclude=["//rattle/crates/one/..."]),
            "bazel version unknown": lambda r: r["tools"].update(bazel=None),
        }
        self.assertGreaterEqual(len(changes), 90)
        for name, change in changes.items():
            with self.subTest(change=name):
                changed = copy.deepcopy(report)
                change(changed)
                judged = proof_report.judge(changed)
                self.assertNotEqual(judged["result"], "all clear")
                self.assertTrue(judged["reasons"])

    def test_a_bazel_that_was_killed_is_incomplete_not_failed(self):
        report = self.complete()
        for code, result in ((-9, "incomplete"), (8, "incomplete"), (1, "failed"), (37, "failed"), (4, "passed with exceptions")):
            with self.subTest(code=code):
                report["build"].update(exit=code, events_exit=code)
                self.assertEqual(proof_report.judge(report)["result"], result)

    def test_an_edited_report_is_refused(self):
        report = self.complete()
        with open(self.out, encoding="utf-8") as f:
            text = f.read()
        self.assertIn('"build": "built"', text)
        for edited in (text.replace(report["source"]["exograph"]["revision"], "0" * 40), text.replace('"state": "finished"', '"state": "running"'),
                       text.replace('"schema": "exograph-rattle-proof-report/1"', '"schema": "exograph-rattle-proof-report/2"'), text[: len(text) // 2], "[]"):
            with self.subTest(edited=edited[:40]):
                with open(self.out, "w", encoding="utf-8") as f:
                    f.write(edited)
                with self.assertRaises(proof_report.Invalid):
                    proof_report.load(self.out)
                code, said = self.show()
                self.assertEqual(code, 2, said)
                self.assertNotIn("ALL CLEAR", said)

    def test_a_report_with_a_field_of_the_wrong_shape_is_refused(self):
        report = self.complete()
        for key, value in (("build", 5), ("source", []), ("scope", "//..."), ("plan", [1]), ("rules_check", "ok"), ("tools", 9)):
            with self.subTest(key=key):
                changed = dict(report, **{key: value})
                changed["id"] = proof_report.identify(changed)
                with open(self.out, "w", encoding="utf-8") as f:
                    f.write(proof_report.dump(changed))
                with self.assertRaises(proof_report.Invalid):
                    proof_report.load(self.out)

    def test_a_stored_verdict_that_the_contents_do_not_give_is_refused(self):
        self.scenario["events"] = events(self.rules, fail=["//rattle/crates/one:one_rt"])
        self.scenario["test_exit"] = 1
        self.run_tool()
        report = self.report()
        report["verdict"] = {"result": "all clear", "reasons": []}
        report["id"] = proof_report.identify(report)
        with open(self.out, "w", encoding="utf-8") as f:
            f.write(proof_report.dump(report))
        with self.assertRaises(proof_report.Invalid):
            proof_report.load(self.out)


class Citing(Module):
    """What the assurance table (rattle/assurance/) takes from a report: one target's evidence."""

    def cite(self, *args):
        done = subprocess.run([sys.executable, TOOL, "cite", self.out, *args], capture_output=True, text=True, timeout=60)
        return done.returncode, done.stdout + done.stderr

    def test_a_citation_gives_one_targets_evidence_with_the_revisions(self):
        self.rules = crate("rattle/crates/one", "one_rt") + crate("crates/two", "two", unproved_tests=["tests"], test_proved=False)
        self.scenario["events"] = events(self.rules)
        self.run_tool()
        # A harness is what a test names as its harness, also when the query does not say
        # which macro made it.
        for one in self.rules:
            if one["rule"]["name"].endswith("_harness"):
                one["rule"]["attribute"] = [a for a in one["rule"]["attribute"] if a["name"] != "generator_function"]
        self.run_tool()
        self.assertEqual(self.target("//rattle/crates/one:one_rt_test_io_harness")["role"], "harness")
        # So is the harness with its tests, a library, when it is asked for by name.
        for one in self.rules:
            one["rule"]["attribute"] = [a for a in one["rule"]["attribute"] if a["name"] != "generator_function"]
        twin = "//rattle/crates/one:one_rt_test_io_harness.tests"
        rules, problems = proof_report.read_plan("".join(json.dumps(one) + "\n" for one in self.rules))
        self.assertEqual(problems, [])
        roles = {t["label"]: t["role"] for t in proof_report.plan_targets(rules, {twin}, [twin])}
        self.assertEqual((roles[twin], roles["//rattle/crates/one:one_rt_test_harness"], roles["//rattle/crates/one:one_rt"]), ("harness", "harness", "crate"))
        # A harness with foreign code is made of NAME.crate, a library, and that one has
        # the twin: under a program whose verdict is conditional (foreign axioms), and
        # under one that proves nothing (`proved = False`).
        at = "//rattle/crates/app:app_test"
        own = {"proved": True, "proves_on_build": True, "axioms": [], "processor": None, "unproved": [], "sliced": False, "needs_type_depth": -1}
        off = dict(own, proved=False)
        # The macro makes a conditional program only with foreign axioms.
        conditional = {**{k: v for k, v in own.items() if k != "proves_on_build"}, "axioms": ["app::ffi::*"]}
        for proved in (True, False):
            with self.subTest(proved=proved):
                foreign = [rule(at, "_crate_test", None, "app_test", harness=at + "_harness", io_harness=at + "_io_harness")]
                for harness in (at + "_harness", at + "_io_harness"):
                    part = own if proved else off
                    foreign += [
                        rule(harness, "_conditional_binary", None, "app_test", crate=harness + ".crate", **conditional) if proved
                        else rule(harness, "_hosted_binary", None, "app_test", crate=harness + ".crate"),
                        rule(harness + ".crate", "_library", None, "app_test", with_tests=harness + ".tests", **part),
                        rule(harness + ".tests", "_library", None, "app_test", ["manual"], with_tests=None, **part),
                    ]
                for one in foreign:
                    one["rule"]["attribute"] = [a for a in one["rule"]["attribute"] if a["name"] != "generator_function"]
                rules, problems = proof_report.read_plan("".join(json.dumps(one) + "\n" for one in foreign))
                self.assertEqual(problems, [])
                asked = {harness + part for harness in (at + "_harness", at + "_io_harness") for part in ("", ".crate", ".tests")}
                roles = {t["label"]: t["role"] for t in proof_report.plan_targets(rules, asked, sorted(asked))}
                self.assertEqual({label: roles.get(label) for label in asked}, dict.fromkeys(asked, "harness"))
                self.assertEqual(roles[at], "test")
        # A harness is cited as what it is: its theorem may be empty.
        code, said = self.cite("//rattle/crates/one:one_rt_test_io_harness")
        self.assertIn("//rattle/crates/one:one_rt_test_io_harness: proved (a test harness, whose theorem may be empty: cite the crate and the test)", said)
        self.assertEqual(json.loads(self.cite("--json", "//rattle/crates/one:one_rt_test_io_harness")[1])["citations"][0]["role"], "harness")
        code, said = self.cite("--json", "//rattle/crates/one:one_rt", "//rattle/crates/one:one_rt_test", "//crates/two:two", "//crates/two:two_test")
        self.assertEqual(code, 0, said)
        cited = json.loads(said)
        report = self.report()
        self.assertEqual((cited["report"], cited["schema"], cited["state"], cited["verdict"]), (report["id"], proof_report.SCHEMA, "finished", "passed with exceptions"))
        self.assertEqual(cited["exograph"], report["source"]["exograph"]["revision"])
        self.assertEqual(cited["rattle"], report["source"]["rattle"]["revision"])
        by_label = {c["label"]: c for c in cited["citations"]}
        self.assertEqual(by_label["//rattle/crates/one:one_rt"]["evidence"], "proved")
        self.assertEqual(by_label["//rattle/crates/one:one_rt_test"]["evidence"], "tests passed")
        self.assertEqual(by_label["//crates/two:two"]["evidence"], "proved")
        self.assertEqual(by_label["//crates/two:two"]["unproved_test_modules"], ["tests"])
        self.assertEqual(by_label["//crates/two:two_test"]["evidence"], "tests passed, harness unproved")

    def test_sources_that_the_revisions_do_not_name_back_no_citation(self):
        self.write(os.path.join(self.rattle, "library", "std", "lib.rt"), "// not committed\n")
        code, said = self.run_tool()
        self.assertEqual(code, 4, said)
        code, said = self.cite("//rattle/crates/one:one_rt", "//rattle/crates/one:one_rt_test")
        self.assertEqual(code, 1, said)
        self.assertIn("//rattle/crates/one:one_rt: unclear", said)
        self.assertIn("//rattle/crates/one:one_rt_test: unclear", said)
        self.assertIn("sources: Rattle's sources had uncommitted changes", said)
        cited = json.loads(self.cite("--json", "//rattle/crates/one:one_rt")[1])
        self.assertEqual(cited["rattle_uncommitted_changes"], ["?? rattle/library/std/lib.rt"])
        self.assertEqual(len(cited["source_problems"]), 1)

    def test_a_test_is_backed_by_proved_harnesses_only_if_this_run_built_them(self):
        code, said = self.run_tool()
        self.assertEqual(code, 0, said)
        report = self.report()
        test = self.target("//rattle/crates/one:one_rt_test")
        self.assertEqual(proof_report.evidence(report, test), "tests passed")
        self.assertEqual(json.loads(self.cite("--json", test["label"])[1])["source_problems"], [])
        for change in ({"build": "not run"}, {"requested": False}, {"proving": dict(report["targets"][0]["proving"], proved=False)}):
            changed = copy.deepcopy(report)
            next(t for t in changed["targets"] if t["label"] == "//rattle/crates/one:one_rt_test_io_harness").update(change)
            self.assertEqual(proof_report.evidence(changed, test), "tests passed, harness unproved", change)
        changed = copy.deepcopy(report)
        changed["targets"] = [t for t in changed["targets"] if t["label"] != "//rattle/crates/one:one_rt_test_harness"]
        self.assertEqual(proof_report.evidence(changed, test), "tests passed, harness unproved")

    def test_a_citation_of_anything_unbacked_fails(self):
        self.scenario["requested"] = labels_of(crate("rattle/crates/one", "one_rt"), manual=True)
        self.scenario["events"] = events(crate("rattle/crates/one", "one_rt"), fail=["//rattle/crates/one:one_rt", "//rattle/crates/one:one_rt_test"])
        self.scenario["test_exit"] = 1
        self.run_tool("//rattle/crates/one/...")
        for label, evidence in (("//rattle/crates/one:one_rt", "failed"), ("//crates/two:two", "not run"), ("//crates/nine:nine", "not in the report"),
                                ("//rattle/crates/one:one_rt_test", "failed")):
            with self.subTest(label=label):
                code, said = self.cite(label)
                self.assertEqual(code, 1, said)
                self.assertIn(f"{label}: {evidence}", said)

    def test_a_checker_run_backs_no_citation(self):
        self.run_tool("--mode", "checker")
        code, said = self.cite("//rattle/crates/one:one_rt")
        self.assertEqual(code, 1, said)
        self.assertIn("//rattle/crates/one:one_rt: checked only", said)

    def test_a_crate_built_with_proving_off_is_not_proved(self):
        self.rules = crate("rattle/crates/one", "one_rt", proved=False, test_proved=False)
        self.scenario["requested"] = labels_of(self.rules, manual=True)
        self.scenario["events"] = events(self.rules)
        self.run_tool()
        code, said = self.cite("//rattle/crates/one:one_rt")
        self.assertEqual(code, 1, said)
        self.assertIn("//rattle/crates/one:one_rt: built, not proved", said)


class Events(unittest.TestCase):
    def read(self, listed, torn=""):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
            f.write("".join(json.dumps(e) + "\n" for e in listed) + torn)
        self.addCleanup(os.remove, f.name)
        return proof_report.read_events(f.name)

    def test_a_missing_file_is_an_empty_incomplete_stream(self):
        read = proof_report.read_events(os.path.join(tempfile.gettempdir(), "no-such-events.json"))
        self.assertEqual((read["last"], read["options"], read["targets"], read["exit"]), (False, None, {}, None))

    def test_abort_reasons_that_are_failures(self):
        read = self.read([aborted("targetCompleted", "//a:a", "ANALYSIS_FAILURE"), aborted("targetConfigured", "//a:b", "LOADING_FAILURE"),
                          aborted("targetCompleted", "//a:c", "SKIPPED"), aborted("testSummary", "//a:c_test", "USER_INTERRUPTED")])
        self.assertEqual(read["targets"]["//a:a"]["build"], "failed")
        self.assertEqual(read["targets"]["//a:b"]["build"], "failed")
        self.assertEqual((read["targets"]["//a:c"]["build"], read["targets"]["//a:c"]["build_detail"]), ("not run", "SKIPPED"))
        self.assertEqual(read["targets"]["//a:c_test"]["test"], "not run")

    def test_a_dropped_dependency_is_no_target(self):
        read = self.read([aborted("configuredLabel", "//a:a.tests", "ANALYSIS_FAILURE"), aborted("unconfiguredLabel", "@rattle//library/std:std", "LOADING_FAILURE"),
                          aborted("targetCompleted", "//a:a", "ANALYSIS_FAILURE")])
        self.assertEqual(sorted(read["targets"]), ["//a:a"])

    def test_one_failed_configuration_fails_the_target(self):
        other = completed("//a:a")
        other["id"]["targetCompleted"]["configuration"]["id"] = "c2"
        for order in ([completed("//a:a", success=False), other], [other, completed("//a:a", success=False)]):
            self.assertEqual(self.read(order)["targets"]["//a:a"]["build"], "failed")

    def test_the_worst_test_result_of_the_configurations_stands(self):
        # Whichever Bazel reports first: a pass in one configuration does not hide a
        # failure, or a test that did not run, in another.
        for status, outcome in (("FLAKY", "failed"), ("FAILED", "failed"), ("NO_STATUS", "not run")):
            bad, good = summary("//a:a_test", status), in_configuration(summary("//a:a_test"), "c2")
            for order in ([bad, good], [good, bad]):
                with self.subTest(status=status, first=order[0]["id"]["testSummary"]["configuration"]["id"]):
                    self.assertEqual(self.read(order)["targets"]["//a:a_test"]["test"], outcome)
        self.assertEqual(self.read([summary("//a:a_test", "FAILED"), aborted("testSummary", "//a:a_test")])["targets"]["//a:a_test"]["test"], "failed")

    def test_a_configuration_that_bazel_announced_and_never_reported_is_not_run(self):
        announced = configured("//a:a", "_library")
        announced["children"].append({"targetCompleted": {"label": "//a:a", "configuration": {"id": "c2"}}})
        self.assertEqual(self.read([announced, completed("//a:a")])["targets"]["//a:a"]["build"], "not run")
        self.assertEqual(self.read([announced, completed("//a:a"), in_configuration(completed("//a:a"), "c2")])["targets"]["//a:a"]["build"], "built")
        test = completed("//a:a_test")
        test["children"] = [{"testSummary": {"label": "//a:a_test", "configuration": {"id": c}}} for c in ("c1", "c2")]
        one = [test, attempt("//a:a_test"), summary("//a:a_test")]
        self.assertEqual(self.read(one)["targets"]["//a:a_test"]["test"], "not run")
        other = [in_configuration(event, "c2") for event in (completed("//a:a_test"), attempt("//a:a_test"), summary("//a:a_test"))]
        self.assertEqual(self.read(one + other)["targets"]["//a:a_test"]["test"], "passed")
        # Built in two configurations and tested in one.
        self.assertEqual(self.read(passing("//a:a_test") + other[:1])["targets"]["//a:a_test"]["test"], "not run")

    def test_a_result_that_names_no_configuration_is_of_none_of_those_announced(self):
        announced = configured("//a:a", "_library")
        announced["children"].append({"targetCompleted": {"label": "//a:a", "configuration": {"id": "c2"}}})
        nameless = completed("//a:a")
        del nameless["id"]["targetCompleted"]["configuration"]
        self.assertEqual(self.read([announced, nameless])["targets"]["//a:a"]["build"], "not run")
        test = completed("//a:a_test")
        test["children"] = [{"testSummary": {"label": "//a:a_test", "configuration": {"id": c}}} for c in ("c1", "c2")]
        nameless = summary("//a:a_test")
        del nameless["id"]["testSummary"]["configuration"]
        self.assertEqual(self.read([test, nameless])["targets"]["//a:a_test"]["test"], "not run")

    def test_a_failed_attempt_is_a_failure_whatever_comes_after(self):
        a = "//a:a_test"
        self.assertEqual(self.read([attempt(a, "FAILED")])["targets"][a]["test"], "failed")
        self.assertEqual(self.read([attempt(a, "TIMEOUT"), aborted("testSummary", a)])["targets"][a]["test"], "failed")
        self.assertEqual(self.read([attempt(a, "FAILED"), in_configuration(summary(a), "c2")])["targets"][a]["test"], "failed")
        # A passed attempt alone is no result: the summary gives that.
        self.assertEqual(self.read([attempt(a)])["targets"][a], {"test": "not run", "test_cached": False})
        # Also when the test passed, summary and all, in another configuration it was built in.
        lone = [in_configuration(event, "c2") for event in (completed(a), attempt(a))]
        self.assertEqual(self.read(passing(a) + lone)["targets"][a]["test"], "not run")
        self.assertEqual(self.read(lone + passing(a))["targets"][a]["test"], "not run")
        self.assertEqual(self.read(passing(a))["targets"][a], {"build": "built", "default_whole": True, "test": "passed", "test_status": "PASSED", "test_cached": False})
        # Nor is a summary alone: a pass has an attempt behind it.
        self.assertEqual(self.read([completed(a), summary(a)])["targets"][a]["test"], "not run")
        # An attempt that Bazel says did not run is no pass, whatever the summary says.
        for status in ("TOOL_HALTED_BEFORE_TESTING", "NO_STATUS"):
            self.assertEqual(self.read([completed(a), attempt(a, status), summary(a)])["targets"][a]["test"], "not run")
        # Bazel's word for a failed attempt and a passing retry is the summary's.
        flaky = self.read([completed(a), attempt(a, "FAILED"), attempt(a, "PASSED", 2), summary(a, "FLAKY")])["targets"][a]
        self.assertEqual((flaky["test"], flaky["test_status"]), ("failed", "FLAKY"))

    def test_the_word_for_a_test_is_that_of_the_outcome_it_has(self):
        a = "//a:a_test"
        failed = [completed(a), attempt(a, "FAILED"), summary(a, "FAILED")]
        unrun = [in_configuration(event, "c2") for event in (completed(a), attempt(a, "NO_STATUS"), summary(a, "NO_STATUS"))]
        passed = [in_configuration(event, "c2") for event in passing(a)]
        lone_failure = [in_configuration(event, "c2") for event in (completed(a), attempt(a, "TIMEOUT"))]
        for order in (failed + unrun, unrun + failed):
            seen = self.read(order)["targets"][a]
            self.assertEqual((seen["test"], seen["test_status"]), ("failed", "FAILED"))
        for order in (passing(a) + lone_failure, lone_failure + passing(a)):
            seen = self.read(order)["targets"][a]
            self.assertEqual((seen["test"], seen["test_status"]), ("failed", "TIMEOUT"))
        seen = self.read(failed + passed)["targets"][a]
        self.assertEqual((seen["test"], seen["test_status"]), ("failed", "FAILED"))
        # A test that is not run for want of a result has no word of Bazel's.
        seen = self.read(passing(a) + unrun[:1])["targets"][a]
        self.assertEqual((seen["test"], seen.get("test_status")), ("not run", None))

    def test_a_result_from_the_cache_is_said_of_the_outcome_it_belongs_to(self):
        a = "//a:a_test"
        cached = [completed(a), attempt(a), summary(a, cached=1)]
        failed = [in_configuration(event, "c2") for event in (completed(a), attempt(a, "TIMEOUT"), summary(a, "TIMEOUT"))]
        fresh = [in_configuration(event, "c2") for event in passing(a)]
        for order in (cached + failed, failed + cached):
            seen = self.read(order)["targets"][a]
            self.assertEqual((seen["test"], seen["test_status"], seen["test_cached"]), ("failed", "TIMEOUT", False))
        self.assertEqual(self.read(cached)["targets"][a]["test_cached"], True)
        # Two runs of which one came from the cache: the test was run.
        half, second = summary(a, cached=1), attempt(a)
        half["testSummary"].update(totalRunCount=2, runCount=2)
        second["id"]["testResult"]["run"] = 2
        seen = self.read([completed(a), attempt(a), second, half])["targets"][a]
        self.assertEqual((seen["test"], seen["test_cached"]), ("passed", False))
        for order in (cached + fresh, fresh + cached):
            self.assertEqual(self.read(order)["targets"][a]["test_cached"], False)

    def test_a_test_result_is_of_the_configuration_that_was_built(self):
        a = "//a:a_test"
        elsewhere = [in_configuration(event, "c2") for event in (attempt(a), summary(a))]
        self.assertEqual(self.read([completed(a)] + elsewhere)["targets"][a]["test"], "not run")
        self.assertEqual(self.read(elsewhere)["targets"][a]["test"], "not run")
        self.assertEqual(self.read([completed(a, success=False), attempt(a), summary(a)])["targets"][a]["test"], "not run")
        self.assertEqual(self.read(passing(a))["targets"][a]["test"], "passed")

    def test_a_test_that_lost_an_announced_attempt_has_no_result(self):
        # The stream is not whole, and the test it was about is not run: the lost attempt
        # may have been a failure. Another test of the same stream keeps its pass.
        a, b = "//a:a_test", "//a:b_test"
        lost = [completed(a, test=True), summary(a)]
        read = self.read(lost + passing(b))
        self.assertEqual((read["unposted"], read["targets"][a]["test"], read["targets"][b]["test"]), (1, "not run", "passed"))
        self.assertNotIn("test_status", read["targets"][a])
        read = self.read([configured("//a:a", "_library")])
        self.assertEqual((read["unposted"], read["targets"]["//a:a"]["build"]), (1, "not run"))

    def test_an_event_that_was_announced_and_never_came_is_counted(self):
        parent = completed("//a:a_test", test=True)
        parent["children"].append({"progress": {"opaqueCount": 3}})
        self.assertEqual(self.read([parent, summary("//a:a_test")])["unposted"], 1)
        # Only the kinds this tool reads: the progress event is not waited for.
        self.assertEqual(self.read([parent, attempt("//a:a_test"), summary("//a:a_test")])["unposted"], 0)

    def test_a_finish_without_a_number_is_exit_code_zero_and_one_without_a_code_is_none(self):
        self.assertEqual(self.read([finished()])["exit"], 0)
        self.assertIsNone(self.read([{"id": {"buildFinished": {}}, "aborted": {"reason": "INTERNAL"}}])["exit"])
        self.assertIsNone(self.read([{"id": {"buildFinished": {}}, "finished": {}}])["exit"])
        self.assertIsNone(self.read([{"id": {"buildFinished": {}}, "finished": {"exitCode": {}}}])["exit"])
        self.assertEqual(self.read([finished(1, "BUILD_FAILURE")])["exit"], 1)

    def test_test_statuses(self):
        for status, outcome in (("PASSED", "passed"), ("FLAKY", "failed"), ("TIMEOUT", "failed"), ("FAILED", "failed"), ("INCOMPLETE", "failed"),
                                ("REMOTE_FAILURE", "failed"), ("FAILED_TO_BUILD", "failed"), ("TOOL_HALTED_BEFORE_TESTING", "not run"), ("NO_STATUS", "not run"),
                                ("SOMETHING_NEW", "failed")):
            with self.subTest(status=status):
                seen = self.read([completed("//a:a_test"), attempt("//a:a_test"), summary("//a:a_test", status)])["targets"]["//a:a_test"]
                self.assertEqual((seen["test"], seen.get("test_status")), (outcome, None if outcome == "not run" and status == "PASSED" else status))

    def test_a_line_that_is_not_an_event_marks_the_stream(self):
        read = self.read([STARTED, completed("//a:a")], torn='{"id": {"targetCompleted": {"label": "//a:b"')
        self.assertEqual((read["torn"], sorted(read["targets"])), (1, ["//a:a"]))


class RealShapes(unittest.TestCase):
    """testdata/ holds what Bazel 9.3.1 printed on the builder for `//rust/crates/exo_hash/...`
    of this module: the rules of `bazel query --output=streamed_jsonproto` with all their
    attributes, and the build events of `bazel test` cut down to the kinds and fields the
    tool reads. Paths of the builder are replaced by `/builder/...`."""

    def data(self, name):
        with open(os.path.join(HERE, "testdata", name), encoding="utf-8") as f:
            return f.read()

    def read_copy(self, text):
        """Reads the events from a file whose path is the one their options name."""
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
            f.write(text.replace("/builder/tmp/events.json", f.name))
        self.addCleanup(os.remove, f.name)
        return proof_report.read_events(f.name)

    def test_a_real_stream_that_lost_an_announced_event_is_not_whole(self):
        lines = self.data("bazel-9.3.1-events.jsonl").splitlines(keepends=True)
        attempts = [i for i, line in enumerate(lines) if line.startswith('{"id":{"testResult"')]
        self.assertEqual(len(attempts), 1)
        read = self.read_copy("".join(lines[: attempts[0]] + lines[attempts[0] + 1 :]))
        self.assertEqual(read["unposted"], 1)
        report = {"targets": [], "plan": {}, "build": {}}
        proof_report.apply_events(report, read, lambda text: text)
        self.assertEqual(report["build"]["stream_complete"], False)
        # Options that name another event file than the one read are another build's.
        self.assertIsNone(proof_report.read_events(os.path.join(HERE, "testdata", "bazel-9.3.1-events.jsonl"))["options"])

    def test_the_real_query_output_gives_a_plan(self):
        rules, problems = proof_report.read_plan(self.data("bazel-9.3.1-query.jsonl"))
        self.assertEqual(problems, [])
        self.assertEqual(len(rules), 16)
        self.assertEqual({r["rule"] for r in rules.values()}, {"_library", "_binary", "_dev", "_crate_test", "filegroup"})
        self.assertFalse({r["rule"] for r in rules.values()} - set(proof_report.KNOWN_RULES))
        targets = {t["label"].rsplit(":", 1)[1]: t for t in proof_report.plan_targets(rules, set(rules), ["//rust/crates/exo_hash/..."])}
        self.assertEqual(sorted(targets), ["exo_hash", "exo_hash_files", "exo_hash_test", "exo_hash_test_harness", "exo_hash_test_harness_files",
                                           "exo_hash_test_io_harness", "exo_hash_test_io_harness_files"])
        whole = {"proved": True, "unproved_modules": [], "unproved_test_modules": [], "proves_on_build": True, "axioms": [], "processor": "", "sliced": False,
                 "needs_type_depth": -1}
        self.assertEqual(whole, proof_report.WHOLE)
        self.assertEqual((targets["exo_hash"]["role"], targets["exo_hash"]["proving"]), ("crate", whole))
        self.assertEqual((targets["exo_hash_test_harness"]["role"], targets["exo_hash_test_harness"]["proving"]), ("harness", whole))
        self.assertEqual(targets["exo_hash_test"]["harnesses"], ["//rust/crates/exo_hash:exo_hash_test_harness", "//rust/crates/exo_hash:exo_hash_test_io_harness"])
        self.assertEqual((targets["exo_hash_test"]["role"], targets["exo_hash_test"]["harness_proving"]), ("test", True))

    def test_the_real_events_give_every_target_its_outcome(self):
        rules, _ = proof_report.read_plan(self.data("bazel-9.3.1-query.jsonl"))
        targets = proof_report.plan_targets(rules, set(rules), ["//rust/crates/exo_hash/..."])
        read = self.read_copy(self.data("bazel-9.3.1-events.jsonl"))
        self.assertEqual((read["version"], read["exit"], read["exit_name"], read["last"], read["torn"], read["unposted"]), ("9.3.1", 0, "SUCCESS", True, 0, 0))
        self.assertEqual(sorted(read["expanded"]), sorted(t["label"] for t in targets))
        self.assertFalse([o for o in read["options"] if proof_report.unknown_option(o) and not o.startswith("--build_event_json_file=")])
        report = {"targets": targets, "plan": {}, "build": {}}
        proof_report.apply_events(report, read, lambda text: text)
        self.assertEqual({t["build"] for t in report["targets"]}, {"built"})
        self.assertEqual([t["test"] for t in report["targets"] if t["role"] == "test"], ["passed"])
        self.assertEqual((report["build"]["stream_complete"], report["build"]["events_exit"], report["plan"]["not_expanded"]), (True, 0, []))
        self.assertNotIn("planned", "".join(str(t) for t in report["targets"]))


class ThisRepository(unittest.TestCase):
    def test_the_documented_format_names_every_field_the_tool_writes(self):
        with open(os.path.join(HERE, "REPORT.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn(proof_report.SCHEMA, text)
        for word in (*proof_report.FIELDS, *proof_report.TARGET_FIELDS, *proof_report.RESULTS, *proof_report.EVIDENCE):
            self.assertIn(f"`{word}`", text, word)

    def test_the_recorded_runs_still_load_and_say_what_the_document_says(self):
        runs = os.path.join(HERE, "runs")
        expected = {"complete.json": ("finished", "passed with exceptions"), "interrupted.json": ("interrupted", "incomplete")}
        self.assertEqual(sorted(n for n in os.listdir(runs) if n.endswith(".json")), sorted(expected))
        for name, (state, result) in expected.items():
            with self.subTest(name=name):
                report = proof_report.load(os.path.join(runs, name))
                self.assertEqual((report["state"], report["verdict"]["result"]), (state, result))
                with open(os.path.join(runs, name[: -len("json")] + "txt"), encoding="utf-8") as f:
                    self.assertEqual(f.read(), proof_report.render(report))
                with open(os.path.join(runs, name), encoding="utf-8") as f:
                    text = f.read()
                self.assertNotIn("/home/", text)
                self.assertNotIn("/Users/", text)

    def test_the_document_gives_the_figures_of_the_recorded_runs(self):
        with open(os.path.join(HERE, "REPORT.md"), encoding="utf-8") as f:
            text = f.read()
        loaded = {name: proof_report.load(os.path.join(HERE, "runs", name + ".json")) for name in ("complete", "interrupted")}

        def count(report, key, word, tests=False):
            return sum(t.get(key) == word for t in report["targets"] if t["requested"] and (t["role"] == "test" or not tests))

        whole, cut = loaded["complete"], loaded["interrupted"]
        total = len(whole["targets"])
        self.assertEqual(len(cut["targets"]), total)
        for expected in (
            f"| Targets built | {count(whole, 'build', 'built')} of {total} | {count(cut, 'build', 'built')} of {total}; {count(cut, 'build', 'not run')} `not run` |",
            f"| Tests | {count(whole, 'test', 'passed', True)} `passed` | {count(cut, 'test', 'passed', True)} `passed`, {count(cut, 'test', 'not run', True)} `not run` |",
            f"| Bazel's exit code | {whole['build']['exit']} | {cut['build']['exit']} |",
            f"| Verdict | `{whole['verdict']['result']}` | `{cut['verdict']['result']}` |",
            f"Exograph `{whole['source']['exograph']['revision']}`",
            f"Rattle `{whole['source']['rattle']['revision']}`",
            f"compiler `{whole['source']['rattle']['compiler_sha256']}`",
            f"Bazel {whole['tools']['bazel']}",
            f"report {cut['id']} (interrupted, incomplete)",
        ):
            self.assertIn(expected, text)
        for report in loaded.values():
            self.assertEqual(report["source"], {**report["source"], "exograph": whole["source"]["exograph"], "rattle": whole["source"]["rattle"]})
        # The citations that the document shows are what `cite` gives of the recorded run:
        # a crate that it proved and one that it did not get to.
        by_label = {t["label"]: t for t in cut["targets"]}
        shown = re.search(r"\$ python3 toolchain/proof_report\.py cite toolchain/runs/interrupted\.json (.+)\n((?:.+\n)+?)```", text)
        labels, lines = shown.group(1).split(), shown.group(2).splitlines()
        self.assertEqual(lines, [
            f"report {cut['id']} (interrupted, incomplete)",
            f"exograph {cut['source']['exograph']['revision']}, rattle {cut['source']['rattle']['revision']}",
            *(f"{label}: {proof_report.evidence(cut, by_label[label])}" for label in labels),
        ])
        self.assertEqual([(by_label[label]["role"], proof_report.evidence(cut, by_label[label])) for label in labels], [("crate", "proved"), ("crate", "not run")])
        self.assertEqual(proof_report.render_citations(proof_report.cite(cut, labels)).splitlines(), lines)


if __name__ == "__main__":
    unittest.main()
