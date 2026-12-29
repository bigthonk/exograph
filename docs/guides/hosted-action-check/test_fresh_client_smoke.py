"""Checks the fresh-client smoke, and the guide and usage notes it belongs to.

    EXOGRAPH=<exograph> python3 -m unittest discover -s docs/guides/hosted-action-check -v

The runs need the binary, Git and a few seconds each. Nothing calls a model or leaves loopback.
"""
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import fresh_client_smoke as smoke
from fresh_client_smoke import Failure, FreshClient, Stdio, blocks, complete, preflight, unify

HERE = Path(__file__).resolve().parent
REPO = smoke.REPO
GUIDE = smoke.GUIDE.read_text(encoding="utf-8")
NOTES = (HERE / "README.md").read_text(encoding="utf-8")
BINARY = Path(os.environ.get("EXOGRAPH") or REPO / "rattle/rust/target/debug/exograph").resolve()
FOLDERS = ("examples/action-check", "examples/hosted-smoke")
STOP = {"status": "unavailable", "changes": [], "reason": "cannot_verify"}
# Written out here, not taken from the smoke: what it must do, name and refuse.
STEPS = ("service", "empty", "discover", "capture", "proceed", "review", "unavailable", "absent", "guide",
         "cleanup")
BLOCKS = ["call", "config", "found", "handoff", "line", "proceed", "read", "review", "search", "source",
          "source-loc", "status", "tools", "unavailable"]
URL = "https://memory.example.org/mcp"
CHECKOUT = "/path/to/exograph-checkout"
CUT = ("partial", "unindexed", "cut", "more", "truncated", "next", "cursor")


def fences(text, language):
    """The bodies of the fenced blocks of one language."""
    return re.findall(r"^```%s\n(.*?)\n```$" % language, text, re.M | re.S)


def changed(text, old, new, count=1):
    """`text` with `old` replaced, which must be there `count` times: a plant that misses fails."""
    assert text.count(old) == count, (old, text.count(old))
    return text.replace(old, new)


def in_block(name, old, new):
    """A change inside one named block of the guide and nowhere else."""
    def change(text):
        start = text.index("<!-- block: %s -->" % name)
        end = text.index("\n```\n", start)
        return text[:start] + changed(text[start:end], old, new) + text[end:]
    return change


class Runs(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.work)
        self.temporary = os.path.join(self.work, "tmp")    # where the smoke makes its root
        os.mkdir(self.temporary)

    def command(self, *args):
        """A run of the smoke. Every one is started here, so that every one has the watchdog."""
        command = subprocess.Popen(
            [sys.executable, HERE / "fresh_client_smoke.py", "--binary", BINARY, *args],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env=dict(os.environ, HOME=self.temporary, TMPDIR=self.temporary))
        self.addCleanup(self.end, command)
        # No run may outlive this, whatever it waits for: a test then fails instead of hanging.
        watchdog = threading.Timer(240, command.kill)
        watchdog.daemon = True
        watchdog.start()
        self.addCleanup(watchdog.cancel)
        return command

    def end(self, command):
        """A run that a failed test left behind is told to stop, so that it removes its root."""
        if command.poll() is None:
            command.terminate()
            try:
                command.communicate(timeout=60)
            except subprocess.TimeoutExpired:
                command.kill()
                command.communicate()
        for stream in (command.stdout, command.stderr):
            stream.close()

    def nothing_left(self):
        self.assertEqual(os.listdir(self.temporary), [])
        # Other people's commands are in this listing: it must not get into a failure message.
        running = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True, check=True).stdout
        self.assertEqual(sum(self.temporary in line for line in running.splitlines()), 0,
                         "a process still names the temporary folder")

    def smoke(self, *args):
        """Runs the smoke. Returns its verdict."""
        command = self.command(*args)
        out, err = command.communicate(timeout=180)
        self.output = out + err
        self.assertNotIn("Traceback", err)
        self.assertNotRegex(self.output, r"exg_[0-9a-f]")
        verdict = json.loads(out)
        self.assertEqual(command.returncode, verdict["exit_code"], self.output)
        self.assertEqual(verdict["schema"], "exograph-fresh-client-smoke/1")
        self.nothing_left()
        return verdict

    def shows(self, verdict, name):
        return next(step for step in verdict["steps"] if step["step"] == name)["shows"]

    def assertFailed(self, verdict, name, reason):
        """`name` is the step that failed, and why. Every step before it passed and none came after."""
        self.assertEqual((verdict["verdict"], verdict["exit_code"]), ("fail", 1), self.output)
        *before, last = verdict["steps"]
        self.assertEqual([(step["step"], step["result"]) for step in before],
                         [(step, "pass") for step in STEPS[:STEPS.index(name)]], self.output)
        self.assertEqual((last["step"], last["result"], last["failure"]["reason"]), (name, "fail", reason),
                         self.output)

    def guide(self, change):
        path = os.path.join(self.work, "guide.md")
        with open(path, "w", encoding="utf-8", newline="") as file:      # line ends as they are given
            file.write(change(GUIDE))
        return path

    def checkout(self, *folders):
        root = os.path.join(self.work, "checkout")
        for folder in folders:
            shutil.copytree(REPO / folder, os.path.join(root, folder),
                            ignore=shutil.ignore_patterns("__pycache__"))
        return root

    def test_every_step_passes_and_nothing_is_left(self):
        verdict = self.smoke()
        self.assertEqual((verdict["verdict"], verdict["exit_code"]), ("pass", 0), self.output)
        self.assertEqual([(step["step"], step["result"]) for step in verdict["steps"]],
                         [(name, "pass") for name in STEPS])
        self.assertEqual(self.shows(verdict, "empty"), {"mcpServers": {}, "offered": {}})
        discover = self.shows(verdict, "discover")
        self.assertEqual(discover["provides"], {"status": "exograph", "search": "exograph", "read": "exograph",
                                                "action_check": "action-check"})
        self.assertEqual(discover["offered"]["action-check"], ["action_check"])
        self.assertNotIn("action_check", discover["offered"]["exograph"])

        handoff = self.shows(verdict, "capture")["handoff"]
        self.assertRegex(handoff["server"], r"^http://127\.0\.0\.1:[0-9]+/mcp$")
        self.assertEqual(set(handoff), {"server", "organisation", "scope", "evidence"})
        line, source = handoff["evidence"]
        self.assertEqual(self.shows(verdict, "proceed"), {
            "status": "proceed", "changes": [], "action": handoff["scope"], "revisions": [line, source]})
        review = self.shows(verdict, "review")
        self.assertEqual((review["status"], review["revisions"]), ("review", [line, source]))
        change, = review["changes"]
        self.assertEqual((change["ref"], change["reasons"]), (line, ["superseded", "expired"]))
        replacement, = change["superseded_by"]
        self.assertEqual(replacement["note"], "changes.md")
        self.assertNotEqual(replacement["checksum"], line["checksum"])
        self.assertEqual(self.shows(verdict, "unavailable"), {
            "absent_reference": STOP, "reference_out_of_reach": STOP, "no_token": STOP,
            "listed_without_token": True})

        absent = self.shows(verdict, "absent")
        self.assertEqual((absent["asking_the_service"], absent["search"]), ("tool_invalid_argument", "works"))
        for key, reason, down in (("no_entry", "not_configured", []), ("no_checkout", "not_running", ["action-check"])):
            stop = absent[key]
            self.assertEqual((stop["status"], stop["reason"], stop["down"]), ("stopped", reason, down))
            self.assertEqual(list(stop["offered"]), ["exograph"])
            self.assertIn("did not run", stop["say"])
            self.assertIn("do not act", stop["say"])
        self.assertEqual(self.shows(verdict, "guide")["blocks"], BLOCKS)
        self.assertEqual(sorted(blocks(GUIDE)), BLOCKS)
        # Counted by the line and without the smoke: no line with a fence but the exact ones.
        lines = GUIDE.split("\n")
        opened = {line: lines.count(line) for line in ("```json", "```sh", "```toml", "```markdown")}
        self.assertEqual(opened, {"```json": len(BLOCKS), "```sh": 1, "```toml": 1, "```markdown": 1})
        self.assertEqual(lines.count("```"), sum(opened.values()))
        self.assertEqual(sum("```" in line or "~~~" in line for line in lines), 2 * sum(opened.values()))
        # Outside its blocks the guide has no tab, no four spaces in a row and no "<" but in a block mark.
        outside = re.sub(r"^```(json|sh|toml|markdown)\n.*?\n```$", "", GUIDE, flags=re.M | re.S)
        self.assertEqual(re.findall(r"\t| {4}", outside), [])
        self.assertTrue(GUIDE.startswith("# "))
        self.assertEqual(outside.count("<"), len(re.findall(r"^<!-- block: [a-z-]+ -->$", outside, re.M)))
        self.assertEqual(outside.count("<"), len(BLOCKS))
        # As the guide says of its names in angle brackets: only in blocks, and this one first.
        self.assertEqual(re.search(r"<[a-z-]+>", GUIDE).group(), "<decision-line>")

    def test_a_guide_with_other_line_ends_is_replayed_the_same(self):
        path = self.guide(lambda text: text.replace("\n", "\r\n"))
        with open(path, "rb") as written:
            self.assertEqual(written.read().count(b"\r\n"), GUIDE.count("\n"))
        verdict = self.smoke("--guide", path)
        self.assertEqual((verdict["verdict"], len(verdict["steps"])), ("pass", len(STEPS)), self.output)
        self.assertEqual(self.shows(verdict, "guide")["blocks"], BLOCKS)

    def test_the_companion_runs_from_two_folders_of_a_checkout(self):
        verdict = self.smoke("--checkout", self.checkout(*FOLDERS))
        self.assertEqual(verdict["verdict"], "pass", self.output)
        shutil.rmtree(os.path.join(self.work, "checkout"))
        # With one of the two it does not start, and the walk says so instead of going on.
        verdict = self.smoke("--checkout", self.checkout(FOLDERS[0]))
        self.assertFailed(verdict, "discover", "server_down")

    def test_a_guide_that_differs_from_the_run_fails_at_its_step(self):
        plants = {
            "tools": ("discover", in_block("tools", '"action-check": ["action_check"]', '"action-check": []')),
            "tool at the service": ("discover", in_block("tools", '"note_append", "status"]',
                                                         '"note_append", "status", "action_check"]')),
            "status": ("capture", in_block("status", '"person:bob"', '"person:alice"')),
            "found": ("capture", in_block("found", '"more": false', '"more": true')),
            "read": ("capture", in_block("read", '"detailed"', '"concise"')),
            "line": ("capture", in_block("line", '"provenance": "stated"', '"provenance": "inferred"')),
            "line text": ("capture", in_block("line", "is Thursday", "is Friday")),
            "source": ("capture", in_block("source", "Juniper sync 2026-12-01", "Juniper thread 2026-12-03")),
            "source-loc": ("capture", in_block("source-loc", '"truncated": false', '"truncated": true')),
            "handoff": ("capture", in_block("handoff", '"organisation": "juniper-works"',
                                            '"organisation": "juniper"')),
            "call": ("proceed", in_block("call", '"action": "schedule Juniper launch"',
                                         '"action": "schedule Spruce launch"')),
            "proceed": ("proceed", in_block("proceed", '"status": "proceed"', '"status": "review"')),
            "review reasons": ("review", in_block("review", '["superseded", "expired"]', '["superseded"]')),
            "review place": ("review", in_block("review", '"note": "changes.md"',
                                                '"note": "decisions/juniper-launch.md"')),
            "one name, two values": ("review", in_block("review", "<changes-note>", "<launch-note>")),
            "unavailable": ("unavailable", in_block("unavailable", '"changes": []', '"changes": [{}]')),
        }
        for name, (step, plant) in plants.items():
            with self.subTest(plant=name):
                self.assertFailed(self.smoke("--guide", self.guide(plant)), step, "guide_differs")

    def test_a_member_shown_twice_in_a_block_is_refused_before_anything_starts(self):
        # The page would show two actions and the replay would send the second one only.
        twice = in_block("call", '  "action": "schedule Juniper launch",\n',
                         '  "action": "schedule Spruce launch",\n  "action": "schedule Juniper launch",\n')
        # Deeper, in the saved handoff, and with the same value both times.
        deeper = in_block("handoff", '  "organisation": "juniper-works",\n',
                          '  "organisation": "juniper-works",\n  "organisation": "juniper-works",\n')
        for plant in (twice, deeper):
            with self.subTest():
                command = self.command("--guide", self.guide(plant), "--binary", os.path.join(self.work, "absent"))
                out, err = command.communicate(timeout=60)
                self.output = out + err
                self.assertFailed(json.loads(out), "service", "guide_block_not_json")
                self.nothing_left()

    def test_a_guide_must_be_replayed_whole_with_one_name_for_each_value(self):
        extra = '\n<!-- block: extra -->\n```json\n{"status": "proceed"}\n```\n'
        verdict = self.smoke("--guide", self.guide(lambda text: text + extra))
        self.assertFailed(verdict, "guide", "guide_block_unused")
        # A second name for the pinned note's checksum, where the guide shows it last.
        verdict = self.smoke("--guide", self.guide(
            lambda text: "<pinned-note>".join(text.rsplit("<launch-note>", 1))))
        self.assertFailed(verdict, "guide", "guide_names_alike")

    def test_a_configuration_that_differs_fails(self):
        scope = in_block("config", '"--scope", "schedule Juniper launch"', '"--scope", "schedule Spruce launch"')
        self.assertFailed(self.smoke("--guide", self.guide(scope)), "capture", "guide_differs")
        # Without `env` the companion is listed and has no token, so the first check cannot finish.
        no_token = in_block("config", '],\n      "env": {"EXOGRAPH_TOKEN": "${EXOGRAPH_TOKEN}"}', "]")
        self.assertFailed(self.smoke("--guide", self.guide(no_token)), "proceed", "guide_differs")
        other_chain = in_block("config", "person:bob > agent:codex", "person:alice > agent:codex")
        self.assertFailed(self.smoke("--guide", self.guide(other_chain)), "service", "no_credential")
        for old, new in (('"type": "http"', '"type": "stdio"'), ('"type": "http"', '"type": "sse"'),
                         ('"type": "http",\n', ""), ('"command": "python3",', '"command": "python3", "type": "http",'),
                         ('"command": "python3",', '"command": "python3", "url": "https://memory.example.org/mcp",')):
            with self.subTest(old=old, new=new):
                verdict = self.smoke("--guide", self.guide(in_block("config", old, new)))
                self.assertFailed(verdict, "service", "guide_config")

    def test_no_other_address_and_no_token_may_be_in_the_configuration(self):
        token = "exg_" + "0" * 12 + "_" + "0" * 64
        for plant in (in_block("config", '"--server", "https://memory.example.org/mcp"',
                               '"--server", "https://memory.example.com/mcp"'),
                      in_block("config", '"url": "https://memory.example.org/mcp"',
                               '"url": "https://memory.example.com/mcp"'),
                      in_block("config", '"--vault", "team/juniper"', '"--vault", "https://memory.example.org/mcp"'),
                      in_block("config", "Bearer ${EXOGRAPH_TOKEN}", "Bearer " + token)):
            with self.subTest():
                # A binary that is not there: the refusal comes before anything is started or issued.
                command = self.command("--guide", self.guide(plant), "--binary", os.path.join(self.work, "absent"))
                out, err = command.communicate(timeout=60)
                self.output = out + err
                self.assertNotIn(token, self.output)
                self.assertFailed(json.loads(out), "service", "guide_config")
                self.nothing_left()

    def test_without_a_binary_nothing_starts(self):
        command = self.command("--binary", os.path.join(self.work, "absent"))
        out, err = command.communicate(timeout=60)
        self.output = out + err
        self.assertNotIn("Traceback", err)
        self.assertFailed(json.loads(out), "service", "no_binary")
        self.assertEqual(command.returncode, 1)
        self.nothing_left()

    def slow(self, when, do):
        """A binary that does `do` in the shell when its command is `when`, and is the real one otherwise."""
        path = os.path.join(self.work, "slow-exograph")
        with open(path, "w") as script:
            script.write('#!/bin/sh\n[ "$1" = %s ] || exec "%s" "$@"\n%s\n' % (when, BINARY, do % {"binary": BINARY}))
        os.chmod(path, 0o700)
        return path

    def until(self, command, words):
        """Reads the run's lines up to the one with `words`."""
        lines = []
        while words not in "".join(lines):
            line = command.stderr.readline()
            self.assertTrue(line, lines)
            lines.append(line)

    def stopped(self, command, code):
        out, err = command.communicate(timeout=120)
        self.output = out + err
        self.assertNotIn("Traceback", err)
        verdict = json.loads(out)
        self.assertEqual((command.returncode, verdict["exit_code"]), (code, code), self.output)
        self.nothing_left()
        return verdict

    def test_a_stop_is_acted_on_after_the_step_and_the_root_is_removed(self):
        for number in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(signal=number):
                # The index takes two seconds, so the signal comes while the service is being started.
                marker = os.path.join(self.work, "indexing")
                binary = self.slow("sync", ': > "%s"; sleep 2; exec "%%(binary)s" "$@"' % marker)
                command = self.command("--binary", binary)
                while not os.path.exists(marker):
                    self.assertIsNone(command.poll())
                    time.sleep(0.05)
                os.unlink(marker)
                self.assertEqual(len(os.listdir(self.temporary)), 1)
                command.send_signal(number)
                command.send_signal(number)
                verdict = self.stopped(command, 128 + number)
                # The step in progress was finished, with the service up, and no other was begun.
                self.assertEqual((verdict["verdict"], [(step["step"], step["result"]) for step in verdict["steps"]]),
                                 ("stopped", [("service", "pass")]))

    def test_a_stop_during_the_removal_does_not_cut_it_short(self):
        # A service that takes two seconds to stop, so that the signal comes while the smoke waits for it.
        binary = self.slow("serve", """"%(binary)s" "$@" &
trap 'sleep 2; kill $!; wait $!; exit 0' TERM
wait $!""")
        command = self.command("--binary", binary)
        self.until(command, "pass  guide")      # every step but the cleanup is done
        time.sleep(0.5)
        self.assertEqual(len(os.listdir(self.temporary)), 1)
        command.send_signal(signal.SIGTERM)
        time.sleep(0.2)
        command.send_signal(signal.SIGINT)
        verdict = self.stopped(command, 0)      # the walk was through: its verdict stands
        self.assertEqual((verdict["verdict"], len(verdict["steps"])), ("pass", len(STEPS)))

        # The same after a step that failed, when the removal is not a step of the walk.
        extra = '\n<!-- block: extra -->\n```json\n{"status": "proceed"}\n```\n'
        command = self.command("--binary", binary, "--guide", self.guide(lambda text: text + extra))
        self.until(command, "FAIL  guide")
        time.sleep(0.5)
        self.assertEqual(len(os.listdir(self.temporary)), 1)
        command.send_signal(signal.SIGTERM)
        verdict = self.stopped(command, 128 + signal.SIGTERM)
        self.assertEqual(verdict["verdict"], "stopped")
        self.assertEqual((verdict["steps"][-1]["step"], verdict["steps"][-1]["result"]), ("guide", "fail"))

    def test_a_companion_that_never_answers_ends_the_walk_in_time(self):
        root = self.checkout(*FOLDERS)
        with open(os.path.join(root, FOLDERS[0], "server.py"), "w") as silent:
            silent.write("import sys\nsys.stdout.write('{')\nsys.stdout.flush()\nsys.stdin.read()\n")
        started = time.monotonic()
        verdict = self.smoke("--checkout", root)
        self.assertFailed(verdict, "discover", "server_down")
        self.assertLess(time.monotonic() - started, 120)

    def test_a_service_that_dies_under_the_walk_fails_a_step_and_nothing_is_left(self):
        pid = os.path.join(self.work, "service.pid")
        binary = self.slow("serve", 'echo $$ > "%s"; exec "%%(binary)s" "$@"' % pid)
        # A companion that says when it starts and then takes three seconds: the service is
        # killed while the walk waits for it. The tools of the service are listed by then.
        root = self.checkout(*FOLDERS)
        folder = os.path.join(root, FOLDERS[0])
        started = os.path.join(self.work, "companion-started")
        os.rename(os.path.join(folder, "server.py"), os.path.join(folder, "real_server.py"))
        with open(os.path.join(folder, "server.py"), "w") as late:
            late.write("import os, runpy, time\nopen(%r, 'w').close()\ntime.sleep(3)\n"
                       "runpy.run_path(os.path.join(os.path.dirname(__file__), 'real_server.py'), run_name='__main__')\n"
                       % started)
        command = self.command("--binary", binary, "--checkout", root)
        while not os.path.exists(started):
            self.assertIsNone(command.poll())
            time.sleep(0.05)
        with open(pid) as written:
            service = int(written.read())
        running = subprocess.run(["ps", "-o", "args=", "-p", str(service)], capture_output=True, text=True)
        self.assertEqual(sum(" serve " in line and self.temporary in line for line in running.stdout.splitlines()), 1)
        os.kill(service, signal.SIGKILL)
        out, err = command.communicate(timeout=120)
        self.output = out + err
        self.assertNotIn("Traceback", err)
        verdict = json.loads(out)
        self.assertEqual((command.returncode, verdict["verdict"]), (1, "fail"), self.output)
        # The late companion started and lists its tool without the service. The capture step then
        # fails at its first call to the service.
        self.assertEqual([(step["step"], step["result"]) for step in verdict["steps"]],
                         [("service", "pass"), ("empty", "pass"), ("discover", "pass"), ("capture", "fail")],
                         self.output)
        self.assertEqual(verdict["steps"][-1]["failure"]["kind"], "transport", self.output)
        self.nothing_left()


class Guide(unittest.TestCase):
    def test_the_two_configurations_name_the_same_servers(self):
        try:
            import tomllib
        except ImportError:     # Python 3.9 and 3.10
            self.skipTest("tomllib comes with Python 3.11")
        text, = fences(GUIDE, "toml")
        codex = tomllib.loads(text)["mcp_servers"]
        other = blocks(GUIDE)["config"]["mcpServers"]
        self.assertEqual(set(codex), set(other))
        self.assertEqual(codex["exograph"], {"url": other["exograph"]["url"],
                                             "bearer_token_env_var": "EXOGRAPH_TOKEN"})
        self.assertEqual(other["exograph"]["headers"], {"Authorization": "Bearer ${EXOGRAPH_TOKEN}"})
        companion = other["action-check"]
        self.assertEqual(codex["action-check"], {"command": companion["command"], "args": companion["args"],
                                                 "env_vars": list(companion["env"])})
        self.assertEqual(companion["env"], {"EXOGRAPH_TOKEN": "${EXOGRAPH_TOKEN}"})

    def test_the_call_holds_the_saved_handoff_unchanged(self):
        shown = blocks(GUIDE)
        self.assertEqual(shown["call"], {"action": shown["handoff"]["scope"], "handoff": shown["handoff"]})
        self.assertEqual(shown["proceed"]["revisions"], shown["handoff"]["evidence"])
        self.assertEqual(shown["review"]["revisions"], shown["handoff"]["evidence"])
        self.assertEqual(shown["review"]["changes"][0]["ref"], shown["handoff"]["evidence"][0])

    def test_the_first_commands_work_on_this_checkout(self):
        clone, help_ = fences(GUIDE, "sh")[0].split("\n")
        self.assertEqual(clone, "git clone https://github.com/bigthonk/exograph.git " + CHECKOUT)
        script = blocks(GUIDE)["config"]["mcpServers"]["action-check"]["args"][0]
        self.assertEqual(script, CHECKOUT + "/examples/action-check/server.py")
        self.assertEqual(help_, "python3 %s --help" % script)
        self.assertEqual((smoke.URL, smoke.CHECKOUT), (URL, CHECKOUT))
        shown = subprocess.run([sys.executable, script.replace(CHECKOUT, str(REPO)), "--help"],
                               capture_output=True, text=True, timeout=30)
        self.assertEqual((shown.returncode, shown.stderr), (0, ""))
        flags = blocks(GUIDE)["config"]["mcpServers"]["action-check"]["args"][1::2]
        self.assertEqual(flags, ["--server", "--expect", "--vault", "--scope"])
        for flag in flags:
            self.assertIn("\n  %s " % flag, shown.stdout)

    def test_no_page_holds_a_private_value(self):
        for text in (GUIDE, NOTES, (HERE / "fresh_client_smoke.py").read_text(), Path(__file__).read_text()):
            self.assertNotRegex(text, r"exg_[0-9a-f]{4}")
            self.assertNotRegex(text, r"/(home|Users)/")
        for text in (GUIDE, NOTES):
            self.assertLessEqual(set(re.findall(r"https?://[^\s\"'`)>]+", text)),
                                 {URL, "https://github.com/bigthonk/exograph.git"})

    def test_the_instruction_text_names_no_server_person_or_secret(self):
        text, = fences(GUIDE, "markdown")
        for word in ("memory.example", "juniper", "alice", "bob", "codex", "exg_", "http", "EXOGRAPH_TOKEN"):
            self.assertNotIn(word, text.lower() if word.islower() else text)
        for word in ("`action_check`", "`proceed`", "`review`", "`unavailable`", "stop"):
            self.assertIn(word, text)

    def test_every_link_leads_to_a_file_and_a_heading_that_are_there(self):
        for page in (smoke.GUIDE, HERE / "README.md"):
            links = page_links(page.read_text(encoding="utf-8"))
            self.assertTrue(links, page)
            for target in links:
                with self.subTest(page=page.name, link=target):
                    path, _, heading = target.partition("#")
                    file = (page.parent / path).resolve() if path else page
                    self.assertTrue(file.is_file(), target)
                    if heading:
                        self.assertIn(heading, headings(file.read_text(encoding="utf-8")), target)

    def test_the_link_reader_reads_what_the_pages_use(self):
        text = ("[`code`](#a) and [words `code`](b.md#c), ![picture](d.png), [web](https://memory.example.org/mcp),"
                " `[in a span](e.md)`, [two\nlines](f.md)\n```sh\n[in a fence](g.md)\n```\n")
        self.assertEqual(page_links(text), ["#a", "b.md#c", "f.md"])
        self.assertEqual(headings("# A `b` [c](d.md)\n```\n# not one\n```\n### 7.4 E, f: g-h\n"),
                         {"a-b-c", "74-e-f-g-h"})
        guide = page_links(GUIDE)
        self.assertIn("#when-to-stop", guide)
        self.assertEqual(len(guide), GUIDE.count("](") - GUIDE.count("](https://"))

    def test_the_usage_notes_name_the_script_and_its_options(self):
        commands = [line for body in fences(NOTES, "sh") for line in body.split("\n")]
        self.assertTrue(any("fresh_client_smoke.py" in line for line in commands))
        shown = subprocess.run([sys.executable, HERE / "fresh_client_smoke.py", "--help"],
                               capture_output=True, text=True, timeout=30).stdout
        for line in commands:
            for path in re.findall(r"docs/guides/[\w./-]+", line):
                self.assertTrue((REPO / path).exists(), path)
            for option in re.findall(r"(?<![\w-])--[a-z-]+", line):
                if "fresh_client_smoke.py" in line:
                    self.assertIn("\n  %s " % option, shown, line)
        self.assertEqual(smoke.STEPS, STEPS)
        self.assertEqual(re.findall(r"^\| `([a-z]+)` \|", NOTES, re.M), list(STEPS))


def page_links(text):
    """The targets of a page's own links: code blocks and code spans left out, web links too."""
    text = re.sub(r"^```.*?^```$", "", text, flags=re.M | re.S)
    text = re.sub(r"`[^`\n]*`", "code", text)       # a label may be a code span and nothing else
    targets = re.findall(r"(?<!!)\[[^\]\[]+\]\(([^()\s]+)\)", text)
    return [target for target in targets if not re.match(r"[a-z]+:", target)]


def headings(text):
    """GitHub's anchors for a page's headings."""
    text = re.sub(r"^```.*?^```$", "", text, flags=re.M | re.S)
    found = set()
    for title in re.findall(r"^#{1,6} +(.+?) *$", text, re.M):
        title = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", title).replace("`", "")
        found.add(re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-"))
    return found


NAMED = '<!-- block: a -->\n```json\n{}\n```\n'
OPEN = "```sh\ntrue\n```\n"
# Ways to show a block of code that the guide may not use, since the reader of its blocks would miss them.
OTHER_CODE = ('  ```json\n  {"status": "proceed"}\n  ```\n',
              '```json \n{"status": "proceed"}\n```\n',
              '~~~json\n{"status": "proceed"}\n~~~\n',
              '````json\n{"status": "proceed"}\n````\n',
              '```JSON\n{"status": "proceed"}\n```\n',
              '``` json\n{"status": "proceed"}\n```\n',
              '```jsonc\n{"status": "proceed"}\n```\n',
              '```\n{"status": "proceed"}\n```\n',
              '> ```json\n> {"status": "proceed"}\n> ```\n',
              '1. step\n\n   ```json\n   {"status": "proceed"}\n   ```\n',
              '\t```json\n{"status": "proceed"}\n```\n',
              '\x0c```json\n{"status": "proceed"}\n```\n',
              '```json\n{"status": "proceed"}\n',
              '<!-- block: b -->\n```json\n{"status": "proceed"}\n',
              '- ```json\n  {"status": "proceed"}\n',
              '- ```json\n  {"status": "proceed"}\n  ```\n',
              '1. ~~~\n   {"status": "proceed"}\n',
              'Then `a` and ```{"status": "proceed"}``` in a line\n',
              'Then:\n\n    {"status": "proceed"}\n',
              'Then:\n\n\t{"status": "proceed"}\n',
              '- step\n\n      {"status": "proceed"}\n',
              '-     {"status": "proceed"}\n',
              '>     {"status": "proceed"}\n',
              '-\t    {"status":"proceed"}\n',
              '-\t\t{"status": "proceed"}\n',
              '1.\t    {"status": "proceed"}\n',
              '1)     {"status": "proceed"}\n',
              '- - \t{"status": "proceed"}\n',
              '>\t\t{"status": "proceed"}\n',
              '> 1. step\n>\n>        {"status": "proceed"}\n',
              ' \t{"status": "proceed"}\n',
              '<pre>{"status": "proceed"}</pre>\n',
              '<PRE lang="json">\n{"status": "proceed"}\n</PRE>\n',
              'Then <code>{"status": "proceed"}</code>\n',
              '<samp>{"status": "proceed"}</samp>\n',
              '<div>\n<xmp>{"status": "proceed"}</xmp>\n</div>\n',
              '`` ` `` <code>{"status": "proceed"}</code> `` ` ``\n',
              '<!--\n```sh\n-->\n<p>{"status": "proceed"}</p>\n```\n',
              '<!-- a comment -->\n',
              '<?x\n```sh\n?>\n```\n',
              '</p>\n')
# Lines that end a block for Markdown and are not the one line that ends it for the reader.
OTHER_ENDS = ("````\n", "``` \n", " ```\n", "   ```\n", "```\x0c\n", "`````\n", "~~~\n", "```sh\n", "```json\n")
# A page that starts with --- may be shown with those lines as a header of settings, and what follows as Markdown.
HEADER = '---\n```sh\n---\n\n%s\n```\n```sh\n```\n'


class Parts(unittest.TestCase):
    def test_a_name_stands_for_one_value(self):
        bound = {}
        self.assertTrue(unify({"a": "sha256:<x>", "b": ["<y>", "<x>"]},
                              {"a": "sha256:0a", "b": ["2026-12-29", "0a"]}, bound))
        self.assertEqual(bound, {"<x>": "0a", "<y>": "2026-12-29"})
        self.assertFalse(unify("<x>", "0b", bound))
        self.assertTrue(unify("by <x> on <y>", "by 0a on 2026-12-29", bound))
        self.assertFalse(unify("<z><z>", "0a0b", {}))
        self.assertTrue(unify("<z>-<z>", "0a-0a", {}))
        self.assertFalse(unify("<x>", "Thursday", {}))          # ids, checksums and days only
        self.assertFalse(unify("sha256:<x>", "sha256:", {}))

    def test_shown_whole_or_in_part(self):
        live = {"a": 1, "b": {"c": [1, 2], "d": False}}
        self.assertTrue(unify(live, live, {}))
        self.assertFalse(unify({"a": 1}, live, {}))
        self.assertTrue(unify({"a": 1}, live, {}, part=True))
        self.assertTrue(unify({"b": {"c": [1, 2]}}, live, {}, part=True))
        self.assertFalse(unify({"b": {"c": [1]}}, live, {}, part=True))        # a list is shown whole
        self.assertFalse(unify({"e": 1}, live, {}, part=True))
        for shown, other in ((1, True), (0, False), (1, 1.0), ("1", 1), (None, False), ([], {}), ({}, [])):
            self.assertFalse(unify(shown, other, {}, part=True), (shown, other))

    def test_block_marks_are_read_strictly(self):
        self.assertEqual(blocks('<!-- block: a -->\n```json\n{"b": 1}\n```\n'), {"a": {"b": 1}})
        same_name_apart = '<!-- block: a -->\n```json\n{"b": {"b": 1}, "c": [{"b": 1}, {"b": 1}]}\n```\n'
        self.assertEqual(blocks(same_name_apart), {"a": {"b": {"b": 1}, "c": [{"b": 1}, {"b": 1}]}})
        others = "```sh\nls\n```\n```toml\na = 1\n```\n\n```markdown\n# a\n```\n```sh\ntrue\n```\n```sh\n1\n```\n"
        page = "# A page\n\n- a list\n  - in a list\n\n> quoted\n\n" + others
        page += '<!-- block: a -->\n```json\n{"b": 1}\n```\n' + others + "---\n\n| a | b |\n| --- | --- |\n"
        self.assertEqual(blocks(page), {"a": {"b": 1}})
        # The line ends that Markdown knows are line ends here, and the text holds what the blocks hold.
        self.assertEqual(blocks(page.replace("\n", "\r\n")), {"a": {"b": 1}})
        self.assertEqual(blocks(page.replace("\n", "\r")), {"a": {"b": 1}})
        self.assertEqual(blocks(HEADER[4:] % "true"), {})      # the same page without its first line of ---
        for end in ("\r\n", "\r"):
            self.assertEqual(blocks(GUIDE.replace("\n", end)), blocks(GUIDE))
        for text, reason in (('<!-- block: a -->\n```json\n{"b": 1}\n```\n' * 2, "guide_block_twice"),
                             ('<!-- block: a -->\n```json\n{"b": }\n```\n', "guide_block_not_json"),
                             ('<!-- block: a -->\n\n```json\n{}\n```\n', "guide_block_unread"),
                             ('<!-- block: a -->\n```toml\nb = 1\n```\n', "guide_block_unread"),
                             ('<!-- block: A -->\n```json\n{}\n```\n', "guide_block_unread"),
                             ('<!-- block: a -->\n```json\n{}\n```\n\n```json\n{"status": "proceed"}\n```\n',
                              "guide_block_unnamed"),
                             ('```json\n{}\n```\n', "guide_block_unnamed"),
                             ('```json\n```\n', "guide_block_unnamed"),
                             ('<!-- block: a -->\n```json\n```\n', "guide_block_not_json"),
                             ('<!-- block: a -->\n```json\n{"b": 1, "b": 2}\n```\n', "guide_block_not_json"),
                             ('<!-- block: a -->\n```json\n{"b": 1, "c": [{"d": {"e": 1, "f": 2, "e": 1}}]}\n```\n',
                              "guide_block_not_json"),
                             (NAMED + '```sh\n{"b": 1, "b": 2}\n```\n', "guide_block_unnamed"),
                             ('text <!-- block: a -->\n```json\n{}\n```\n', "guide_fence"),
                             (' <!-- block: a -->\n```json\n{}\n```\n', "guide_fence"),
                             (HEADER % '<pre>{"status": "proceed"}</pre>', "guide_fence"),
                             (HEADER.replace("---\n", "--- \n", 1) % '    {"status": "proceed"}', "guide_fence"),
                             ("\ufeff" + HEADER % '<pre>{"status": "proceed"}</pre>', "guide_fence"),
                             ("\ufeff" + OPEN, "guide_fence"),
                             *((NAMED + opening + body + "\n```\n", "guide_block_unnamed")
                               for opening in ("```sh\n", "```toml\n", "```markdown\n")
                               for body in ('{"status": "proceed"}', '\n{\n  "status": "proceed"\n}\n', "[]",
                                            '[{"status": "proceed"}]')),
                             *((text.replace("\n", end), "guide_block_unnamed") for end in ("\r\n", "\r")
                               for text in ('```json\n{"status": "proceed"}\n```\n',
                                            NAMED + '\n```json\n{"status": "proceed"}\n```\n')),
                             ("Then:\r    {}\r", "guide_fence"),
                             ('<!-- block: a --> \n```json\n{}\n```\n', "guide_block_unread"),
                             ('<!-- block: a -->', "guide_block_unread"),
                             *((before + code, "guide_fence") for before in ("", NAMED, OPEN) for code in OTHER_CODE),
                             *((NAMED + "```sh\ntrue\n" + end + after, "guide_fence") for end in OTHER_ENDS
                               for after in ("", "```\n", '\n```json \n{"status": "proceed"}\n```\n'))):
            with self.subTest(text=text):
                with self.assertRaises(Failure) as raised:
                    blocks(text)
                self.assertEqual((raised.exception.kind, raised.exception.reason), ("configuration", reason))

    def test_an_answer_cut_anywhere_is_not_complete(self):
        answer = {"hits": [{"loc": {"note": "a.md"}, "line": {"sources": [{"resolved": True}]}}],
                  "more": False, "truncated": False, "vaults": ["org"]}
        self.assertIs(complete(answer), answer)
        self.assertEqual(sorted(smoke.CUT), sorted(CUT))
        for key in CUT:
            for cut in (dict(answer, **{key: True}), dict(answer, hits=[dict(answer["hits"][0], **{key: True})]),
                        dict(answer, hits=[{"loc": {"note": "a.md"}, "line": {"sources": [{key: [5, 5]}]}}])):
                with self.assertRaises(Failure) as raised:
                    complete(cut)
                self.assertEqual(raised.exception.reason, "incomplete")

    def test_a_process_has_one_time_limit_for_a_whole_line(self):
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home)
        env = {"HOME": home, "PATH": os.defpath}
        # The child ends by itself after its last part, so a reader without a time limit fails here too.
        slow = ("import sys, time\nsys.stdin.readline()\nfor part in %r:\n"
                "    sys.stdout.write(part)\n    sys.stdout.flush()\n    time.sleep(%s)\n")
        reply = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"tools": []}}) + "\n"
        with patch.object(smoke, "SECONDS", 2):
            # In pieces, but whole in time: the answer counts.
            server = Stdio(sys.executable, ["-c", slow % ([reply[:5], reply[5:20], reply[20:]], 0.2)], env)
            self.addCleanup(server.close)
            # Ctrl-C goes to the terminal's session, which is not the one of this process.
            self.assertNotEqual(os.getsid(server.process.pid), os.getsid(0))
            self.assertEqual(server.tools(), [])
            # A first byte and then nothing: the wait ends, and so does one with a byte now and then.
            for parts, pause in (([reply[:1]], 8), (list(reply[:20]), 0.4)):
                server = Stdio(sys.executable, ["-c", slow % (parts, pause)], env)
                self.addCleanup(server.close)
                self.addCleanup(server.process.kill)
                started = time.monotonic()
                with self.assertRaises(Failure) as raised:
                    server.tools()
                self.assertEqual(raised.exception.reason, "not_running")
                self.assertLess(time.monotonic() - started, 4)
        for limit, reason in ((len(reply), None), (len(reply) - 1, "line_too_long"), (8, "line_too_long")):
            with patch.object(smoke, "MAX_LINE", limit):
                server = Stdio(sys.executable, ["-c", slow % ([reply], 0)], env)
                self.addCleanup(server.close)
                if reason is None:
                    self.assertEqual(server.tools(), [])
                else:
                    with self.assertRaises(Failure) as raised:
                        server.tools()
                    self.assertEqual(raised.exception.reason, reason)

    def client(self):
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home)
        return FreshClient(os.path.join(home, "client"), "exg_" + "1" * 12 + "_" + "2" * 64)

    def test_a_fresh_client_has_no_servers_and_only_python_on_its_path(self):
        client = self.client()
        self.assertEqual(json.loads(client.file.read_text()), {"mcpServers": {}})
        self.assertEqual(client.connect(), {})
        self.assertEqual(os.listdir(client.environment["PATH"]), ["python3"])
        self.assertIsNone(shutil.which("exograph", path=client.environment["PATH"]))

    def test_an_entry_that_cannot_start_is_down_and_nothing_is_tried(self):
        client = self.client()
        header = {"Authorization": "Bearer ${EXOGRAPH_TOKEN}"}
        script = [str(REPO / "examples/action-check/server.py"), "--server", smoke.URL, "--expect", "person:bob",
                  "--vault", "org", "--scope", "act"]
        client.write({
            "cleartext": {"type": "http", "url": "http://memory.example.org/mcp", "headers": header},
            "by name": {"type": "http", "url": "http://localhost:8080/mcp", "headers": header},
            "no variable": {"type": "http", "url": smoke.URL,
                            "headers": {"Authorization": "Bearer ${OTHER_TOKEN}"}},
            "no token": {"type": "http", "url": smoke.URL, "headers": {"Authorization": "Bearer token"}},
            "no command": {"command": "exograph", "args": ["serve"]},
            "no variable for the process": {"command": "python3", "args": script, "env": {"A": "${OTHER_TOKEN}"}},
            "no script": {"command": "python3", "args": [str(client.home / "absent.py")]},
            "no type": {"url": smoke.URL, "headers": header},
            "other type": {"type": "sse", "url": smoke.URL, "headers": header},
            "two kinds": {"type": "http", "url": smoke.URL, "headers": header, "command": "python3", "args": script},
            "command of type http": {"type": "http", "command": "python3", "args": script},
        })
        self.assertEqual(client.connect(), {})
        self.assertEqual(client.down, {
            "cleartext": "url", "by name": "url", "no variable": "variable_not_set", "no token": "no_bearer_token",
            "no command": "no_command", "no variable for the process": "variable_not_set",
            "no script": "not_running", "no type": "entry_type", "other type": "entry_type",
            "two kinds": "entry_type", "command of type http": "entry_type"})
        stop = preflight(client, "act", {})
        self.assertEqual((stop["status"], stop["reason"], stop["down"]),
                         ("stopped", "not_running", sorted(client.down)))

    def test_the_companion_alone_is_listed_and_stops_without_a_service(self):
        client = self.client()
        script = str(REPO / "examples/action-check/server.py")
        # A loopback port that takes a connection and says nothing: no service, and no name is resolved.
        listener = socket.create_server(("127.0.0.1", 0))
        listener.settimeout(0.1)
        asked, done = [], threading.Event()

        def hang_up():
            while not done.is_set():
                try:
                    connection, _ = listener.accept()
                except OSError:     # nobody within the time limit
                    continue
                connection.settimeout(5)
                with connection:
                    asked.append(connection.recv(65536))
        thread = threading.Thread(target=hang_up)
        thread.start()
        self.addCleanup(listener.close)
        self.addCleanup(thread.join)
        self.addCleanup(done.set)
        url = "http://127.0.0.1:%d/mcp" % listener.getsockname()[1]
        args = [script, "--server", url, "--expect", "person:bob", "--vault", "org", "--scope", "act"]
        client.write({"action-check": {"command": "python3", "args": args,
                                       "env": {"EXOGRAPH_TOKEN": "${EXOGRAPH_TOKEN}"}}})
        self.addCleanup(client.disconnect)
        self.assertEqual(client.connect(), {"action-check": ["action_check"]})
        self.assertEqual(asked, [])     # listing the tool asks nobody
        reference = {"vault": "org", "note": "plan.md", "lines": [4, 4], "line_id": "a" * 12,
                     "checksum": "sha256:" + "a" * 64}
        handoff = {"server": url, "organisation": "o", "scope": "act", "evidence": [reference]}
        self.assertEqual(preflight(client, "act", handoff), STOP)
        self.assertEqual(len(asked), 1)
        self.assertIn(b"POST /mcp ", asked[0])
        self.assertEqual(preflight(client, "act", dict(handoff, evidence=[])), STOP)
        self.assertEqual(len(asked), 1)     # a handoff without evidence is refused before any call

    def test_every_server_is_stopped_even_when_one_does_not_end_well(self):
        class Server:
            session, closed = "open", False

            def __init__(self, failure=None):
                self.failure = failure

            def close(self):
                self.closed = True
                if self.failure:
                    raise self.failure

        client = self.client()
        first = Failure("wrong_answer", "session_not_closed", "a closed session still answers")
        servers = {"a": Server(first), "b": Server(), "c": Server(Failure("transport", "x", "y"))}
        client.servers = dict(servers)
        client.offered, client.down = {"a": ["search"]}, {"d": "url"}
        with self.assertRaises(Failure) as raised:
            client.disconnect()
        self.assertIs(raised.exception, first)
        self.assertEqual([server.closed for server in servers.values()], [True, True, True])
        self.assertEqual((client.servers, client.offered, client.down), ({}, {}, {}))

    def test_only_a_verdict_of_the_companion_is_passed_on(self):
        class Fake:
            offered, down = {"exograph": ["search"], "other": ["action_check"]}, {}
            provider = FreshClient.provider

            def call(self, tool, arguments):
                self.asked = (tool, arguments)
                if isinstance(self.answer, Exception):
                    raise self.answer
                return self.answer

        fake = Fake()
        for status in ("proceed", "review", "unavailable"):
            fake.answer = {"status": status, "changes": []}
            self.assertEqual(preflight(fake, "act", {"scope": "act"}), fake.answer)
            self.assertEqual(fake.asked, ("action_check", {"action": "act", "handoff": {"scope": "act"}}))
        fake.answer = Failure("unavailable", "not_running", "the process has ended")
        stop = preflight(fake, "act", {})
        self.assertEqual((stop["status"], stop["reason"]), ("stopped", "no_answer"))
        self.assertIn("Nothing is known", stop["say"])
        for answer in ({"status": "ok"}, {"status": "stopped"}, {}):
            fake.answer = answer
            with self.assertRaises(Failure):
                preflight(fake, "act", {})
        fake.offered = {"exograph": ["search", "action_check"], "other": ["action_check"]}
        with self.assertRaises(Failure) as raised:
            preflight(fake, "act", {})
        self.assertEqual(raised.exception.reason, "tool_offered_twice")


if __name__ == "__main__":
    unittest.main()
