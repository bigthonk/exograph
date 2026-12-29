#!/usr/bin/env python3
"""Holds the drill's own checks against damage. No binary, no network, a second or two.

    python3 eval/launch_upgrade/run_test.py

With the archives, `--release`, `--name` and `--original` as for run.py also plant faults in a
real upgrade: each phase must then fail, and for the reason given.
"""
import argparse
import collections
import copy
import json
import pathlib
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
import unittest.mock
from concurrent.futures import ProcessPoolExecutor

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import clients  # noqa: E402
import home as made  # noqa: E402
import run  # noqa: E402

NOTE = "---\ntitle: Ferry\n---\n# Ferry\n\n## Observations\n\n- [fact] one\n- [fact] two\n\n## Relations\n\n- needs [[Plan]]\n"
PATH = "person/alice/ferry.md"
WRITTEN = {"vault": "person/alice", "note": "ferry.md", "text": ["- [fact] three"]}


class Notes(unittest.TestCase):
    """changed_notes: lost, doubled, moved and invented lines."""

    def found(self, text, receipts=()):
        return clients.changed_notes({PATH: NOTE}, {PATH: text}, receipts)

    def test_nothing(self):
        self.assertEqual(self.found(NOTE), [])
        self.assertEqual(self.found(NOTE.replace("two\n", "two\n- [fact] three\n"), [WRITTEN]), [])

    def test_a_new_note(self):
        new = {PATH: NOTE, "org/new.md": "# New\n\n- [fact] three\n"}
        self.assertEqual(clients.changed_notes({PATH: NOTE}, new, [dict(WRITTEN, vault="org", note="new.md")]), [])
        self.assertIn("a note nobody wrote", clients.changed_notes({PATH: NOTE}, new)[0])

    def test_damage(self):
        for text, receipts, words in [
                (NOTE.replace("- [fact] two\n", ""), [], ["line lost: - [fact] two"]),
                (NOTE.replace("two\n", "two\n- [fact] two\n"), [], ["line doubled: - [fact] two"]),
                (NOTE.replace("two\n", "two\n- [fact] three\n"), [], ["line nobody wrote: - [fact] three"]),
                (NOTE, [WRITTEN], ["line lost: - [fact] three"]),
                (NOTE.replace("two\n", "two\n- [fact] three\n- [fact] three\n"), [WRITTEN], ["line doubled: - [fact] three"]),
                (NOTE.replace("two\n", "two\n- [fact] three\n"), [WRITTEN, WRITTEN], ["line lost: - [fact] three"]),
                (NOTE.replace("- [fact] one\n- [fact] two", "- [fact] two\n- [fact] one"), [], ["lines out of order"]),
                (NOTE.replace("title: Ferry\n", ""), [], ["text around the lines changed"]),
                (NOTE.replace("# Ferry\n", "# Ferry\n\nMore.\n"), [], ["text around the lines changed"]),
                (NOTE.replace("one", "one!"), [], ["line lost: - [fact] one", "line nobody wrote: - [fact] one!"])]:
            with self.subTest(words):
                self.assertEqual([x.partition(": ")[2] or x for x in self.found(text, receipts)], words)
        self.assertEqual(clients.changed_notes({PATH: NOTE}, {}), [PATH + ": note lost"])


class Home(unittest.TestCase):
    """A home of plain files, with the stubs, and no exograph."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="launch-upgrade-test-")
        self.addCleanup(tmp.cleanup)
        base = pathlib.Path(tmp.name).resolve()
        release = made.install.Release(base / "release", "v9.9.9", "9.9.9")
        release.files.mkdir(parents=True)
        (release.files / "install.sh").write_text("echo local copy\n")
        self.release = release
        self.home = made.Home(base / "m", {"latest": release})
        made.write_clients(self.home)

    def run_(self, *args):
        return subprocess.run(args, env=self.home.env, cwd=self.home.home, capture_output=True, text=True)

    def register(self, command="/x/exograph"):
        for args in (["claude", "mcp", "add", "--scope", "user", "exograph", "--", command, "serve"],
                     ["codex", "mcp", "add", "exograph", "--", command, "serve"]):
            self.assertEqual(self.run_(*args).returncode, 0)
        paths = clients.files(self.home.home)
        for client in ("claude-desktop", "cursor"):
            doc = json.loads(paths[client].read_text())
            doc["mcpServers"]["exograph"] = {"command": command, "args": ["serve"]}
            paths[client].write_text(json.dumps(doc))

    def test_stubs(self):
        """The manners of the real programs that `init` depends on."""
        self.assertEqual(self.run_("codex", "mcp", "get", "exograph", "--json").returncode, 1)
        self.register("/a/exograph")
        made.customise(self.home)
        got = json.loads(self.run_("codex", "mcp", "get", "exograph", "--json").stdout)
        self.assertEqual((got["transport"]["command"], got["transport"]["env"], got["startup_timeout_sec"]),
                         ("/a/exograph", {"TZ": "UTC"}, 40))
        self.assertEqual(clients.launch(self.home.home, "codex"), (["/a/exograph", "serve"], {"TZ": "UTC"}))
        again = self.run_("claude", "mcp", "add", "--scope", "user", "exograph", "--", "/b/exograph")
        self.assertEqual(again.returncode, 1)
        self.assertIn("already exists", again.stderr)
        self.assertEqual(clients.launch(self.home.home, "claude-code")[0][0], "/a/exograph")
        before = clients.registrations(self.home.home)
        self.run_("codex", "mcp", "add", "exograph", "--", "/b/exograph", "serve")
        self.assertEqual(clients.changed_clients(before, clients.registrations(self.home.home)),
                         ["codex: registration overwritten"])
        self.assertNotIn("TZ", clients.files(self.home.home)["codex"].read_text())

    def test_die_at_only_signals_the_init_that_started_the_stub(self):
        stub = clients.stub
        for leader, parent in ((42, 43), (1, 1), (42, 42)):
            with self.subTest(leader=leader, parent=parent):
                (self.home.base / "die-at").write_text("codex mcp get")
                with unittest.mock.patch.object(stub, "HOME", self.home.home), \
                        unittest.mock.patch.object(sys, "argv", ["codex", "mcp", "get", "exograph"]), \
                        unittest.mock.patch.object(stub.os, "getpgrp", return_value=leader), \
                        unittest.mock.patch.object(stub.os, "getppid", return_value=parent), \
                        unittest.mock.patch.object(stub.os, "kill") as kill, self.assertRaises(SystemExit):
                    stub.main()
                if leader == 42 and parent == 42:
                    kill.assert_called_once_with(42, signal.SIGKILL)
                else:
                    kill.assert_not_called()

    def test_installer_signals_itself_at_the_move(self):
        (self.release.files / "install.sh").write_text("""
kill() { echo "signal $1 to $2"; exit 1; }
echo "installer $$"
mv -f new old
""")
        installer, sent = run.interrupt_installer(self.home).splitlines()
        self.assertEqual(sent, "signal -9 to " + installer.split()[1])

    def test_registrations(self):
        """changed_clients: each client's entry overwritten, lost or added, and its other settings."""
        empty = clients.registrations(self.home.home)
        self.assertEqual([r["server"] for r in empty.values()], [None] * 4)
        self.register()
        full = clients.registrations(self.home.home)
        self.assertEqual(clients.changed_clients(empty, full, may_add=clients.NAMES), [])
        self.assertEqual(clients.changed_clients(empty, full), [c + ": registered, which it was not" for c in clients.NAMES])
        self.assertEqual(clients.changed_clients(full, empty), [c + ": registration lost" for c in clients.NAMES])
        for client in clients.NAMES:
            other = copy.deepcopy(full)
            other[client]["server"] = "another"
            self.assertEqual(clients.changed_clients(full, other, may_add=clients.NAMES), [client + ": registration overwritten"])
            other = copy.deepcopy(full)
            other[client]["rest"] = "another"
            self.assertEqual(clients.changed_clients(full, other), [client + ": other settings changed"])

    def test_other_settings_in_the_files(self):
        self.register()
        full = clients.registrations(self.home.home)
        for client, path in clients.files(self.home.home).items():
            text = path.read_text()
            path.write_text(text.replace("tides", "waves"))
            self.assertEqual(clients.changed_clients(full, clients.registrations(self.home.home)),
                             [client + ": other settings changed"])
            path.unlink()
            self.assertEqual(clients.changed_clients(full, clients.registrations(self.home.home)),
                             [client + ": registration lost", client + ": other settings changed"])
            path.write_text(text)

    def test_a_key_written_twice_is_seen(self):
        cursor = clients.files(self.home.home)["cursor"]
        cursor.write_text('{"mcpServers": {"exograph": {"command": "a"}, "exograph": {"command": "b"}}}')
        self.assertIsNone(clients.registrations(self.home.home)["cursor"]["server"])

    def test_nothing_real_is_in_reach(self):
        """No real client, exograph or network, and a home that is not this user's."""
        self.assertTrue(str(self.home.home).startswith(str(pathlib.Path(tempfile.gettempdir()).resolve())))
        for name in ("claude", "codex"):
            self.assertEqual(shutil.which(name, path=self.home.env["PATH"]), str(self.home.stubs / name))
        self.assertIsNone(shutil.which("exograph", path=self.home.env["PATH"]))
        self.assertLessEqual(set(self.home.env), {"HOME", "PATH", "USER", "TMPDIR", "GIT_CONFIG_NOSYSTEM"})
        refused = self.run_("curl", "-fsSL", "https://example.test/")
        self.assertEqual(refused.returncode, 97, refused.stderr)
        served = self.run_("curl", "-fsSL", "https://github.com/bigthonk/exograph/releases/latest/download/install.sh")
        self.assertEqual(served.stdout, "echo local copy\n")

    def test_a_real_client_beside_the_tools(self):
        """`claude` in the folder that has `git` and `curl` is hidden, and they are not."""
        folder = self.home.base / "usr-bin"
        folder.mkdir()
        for name in ("sh", "git", "curl", "cp", "env"):
            (folder / name).symlink_to(shutil.which(name))
        for name in made.REAL:
            (folder / name).write_text("#!/bin/sh\necho real\n")
            (folder / name).chmod(0o755)
        with unittest.mock.patch.dict("os.environ", PATH=str(folder)):
            path = made.Home(self.home.base / "other", {"latest": self.release}).env["PATH"]
        self.assertTrue(all(shutil.which(name, path=path) for name in ("sh", "git", "cp")))
        self.assertIsNone(shutil.which("exograph", path=path))
        for name in ("claude", "codex"):
            self.assertNotIn("echo real", pathlib.Path(shutil.which(name, path=path)).read_text())

    def test_tree(self):
        """A changed byte, mode, link and name are each a difference."""
        top = self.home.home / "t"
        top.mkdir()
        (top / "a").write_text("a")
        (top / "a").chmod(0o644)
        (top / "l").symlink_to("a")
        before = made.tree(top)
        for act, undo, names in [
                (lambda: (top / "a").write_text("b"), lambda: (top / "a").write_text("a"), ["a"]),
                (lambda: (top / "a").chmod(0o600), lambda: (top / "a").chmod(0o644), ["a"]),
                (lambda: (top / "b").mkdir(), lambda: (top / "b").rmdir(), ["b"]),
                (lambda: ((top / "l").unlink(), (top / "l").write_text("a")),
                 lambda: ((top / "l").unlink(), (top / "l").symlink_to("a")), ["l"])]:
            act()
            self.assertEqual(made.differences(before, made.tree(top)), names)
            undo()
            self.assertEqual(made.differences(before, made.tree(top)), [])


class Answers(unittest.TestCase):
    def test_only_what_may_differ_is_left_out(self):
        a = {"hits": [{"score": 1, "loc": {"lines": [1, 1]}}], "server": {"role": "reader", "chain": ["x"]}}
        b = {"hits": [{"score": 2, "loc": {"lines": [1, 1]}}], "server": {"role": "indexer", "chain": ["x"]}}
        self.assertEqual(run.same("equal", {"q": a}, {"q": b}), 1)
        for change in (lambda x: x["server"].update(chain=["y"]), lambda x: x["hits"].append({}),
                       lambda x: x["hits"][0]["loc"].update(lines=[2, 2]), lambda x: x.update(cut=True)):
            c = copy.deepcopy(b)
            change(c)
            with self.assertRaises(AssertionError):
                run.same("other", {"q": c}, {"q": a})
        with self.assertRaises(AssertionError):
            run.same("nothing", {}, {})


# A first index in small: the files that Drill.stage looks at, one after the other.
INDEX = """#!/bin/sh
new="$HOME/exograph/index/rattle-v1"; repo="$new/repos/%s"
mkdir -p "$repo/facts"; touch "$new/sync.lock"
for n in 1 2 3 4 5 6 7 8 9; do touch "$repo/facts/$n"; %%s; done
mkdir -p "$repo/refs/r"; %%s; touch "$repo/state"; %%s; mkdir -p "$new/vault"; %%s; touch "$new/vault/index" "$new/vault/stamp"
case "$1" in serve) exec sleep 9 ;; tidy) rm "$new/sync.lock"; exec sleep 9 ;; esac
""" % run.CODE


class Stopping(unittest.TestCase):
    """stop_at, on a program that is a shell script."""
    setUp = Home.setUp
    KILL = staticmethod(run.os.kill)

    def stop(self, goal, facts=":", refs=":", state=":", vault=":", command="sync"):
        drill = self.drill = object.__new__(run.Drill)
        drill.home, drill.root, drill.log = self.home, self.home.root, []
        shutil.rmtree(self.home.root, ignore_errors=True)
        self.home.bin.parent.mkdir(parents=True, exist_ok=True)
        self.home.bin.write_text(INDEX % (facts, refs, state, vault))
        self.home.bin.chmod(0o755)
        with unittest.mock.patch.object(clients, "launch", lambda *_: ([str(self.home.bin), command], {})):
            process = drill.start_indexing(server=command != "sync")
        self.pid = str(process.pid)
        try:
            stopped = drill.stop_at(goal, process)
            self.assertIsNotNone(process.returncode, "still there")
            return stopped, drill.stage()
        finally:
            if process.returncode is None:
                self.KILL(process.pid, signal.SIGKILL)
                process.wait()
            process.stdin.close()

    def test_each_point(self):
        """Killed there, by a program that goes no further by itself."""
        wait = "exec sleep 9"
        for goal, held, found in [
                (("facts", 3), dict(facts='[ "$n" != 3 ] || ' + wait), (3, [])),
                (("facts", 9), dict(facts='[ "$n" != 9 ] || ' + wait), (9, [])),
                (("refs", 0), dict(refs=wait), (9, [])), (("state", 0), dict(state=wait), (9, ["state"])),
                (("vault", 0), dict(vault=wait), (9, ["state"])), (("lock", 0), dict(facts=wait), (1, []))]:
            with self.subTest(goal):
                stopped, (facts, parts) = self.stop(goal, **held)
                self.assertTrue(stopped)
                self.assertEqual(parts, found[1])
                self.assertTrue(facts <= 1 if goal[0] == "lock" else facts == found[0], facts)

    def test_a_turn_that_goes_past(self):
        """The whole index in one turn is another try, not a fault: `sync` has ended then, and a
        server is still there, also one that takes its lock file away."""
        sleep, new = run.time.sleep, self.home.root / "index/rattle-v1"

        def until(there):
            def turn(seconds):
                for _ in range(1000):
                    if there():
                        return
                    sleep(0.01)
                self.fail("the script did not get there")
            return turn
        ended = until(lambda: subprocess.run(["ps", "-o", "stat=", "-p", self.pid], capture_output=True,
                                             text=True).stdout.strip().startswith("Z"))
        whole = until((new / "vault/stamp").exists)
        tidy = until(lambda: whole(0) or not (new / "sync.lock").exists())
        for command, turn in ("sync", ended), ("serve", whole), ("tidy", tidy):
            with unittest.mock.patch.object(run.time, "sleep", turn):
                for goal in [("facts", 3), ("facts", 9), ("refs", 0), ("state", 0), ("vault", 0), ("lock", 0)]:
                    with self.subTest(command, goal=goal):
                        stopped, (_, parts) = self.stop(goal, command=command)
                        self.assertEqual((stopped, "stamp" in parts), (False, True))
        with unittest.mock.patch.object(run.time, "sleep", ended):
            with self.assertRaisesRegex(AssertionError, "ended by itself with 0 at 9 files, state, notes, stamp, on"):
                self.stop(("vault", 0), command="ends")         # a server that ends
            with self.assertRaisesRegex(AssertionError, "ended by itself with 4 at 9 files, state, stamp, on"):
                self.stop(("vault", 0), vault='touch "$new/vault/stamp"; exit 4')       # a `sync` that fails

    def deaf(self, signal_, lost):
        """The process does not hear those of this signal whose numbers are in `lost`, from 0."""
        kill, self.sent = run.os.kill, 0

        def some(pid, what):
            if what == signal_:
                self.sent += 1
                if self.sent - 1 in lost:
                    return None
            return kill(pid, what)
        return unittest.mock.patch.object(run.os, "kill", some)

    def test_a_signal_that_is_lost(self):
        """It is sent again, and nothing is waited for without end."""
        slow = '[ "$n" != 1 ] || sleep 0.1'
        for what, lost, logged in (signal.SIGKILL, [0], 0), (signal.SIGSTOP, [0], 1), (signal.SIGCONT, [1], 1):
            with self.subTest(what), self.deaf(what, lost):
                self.assertTrue(self.stop(("vault", 0), facts=slow, vault="exec sleep 9")[0])
                self.assertGreater(self.sent, 1)
                self.assertGreaterEqual(len(self.drill.log), logged)
        for what, words in (signal.SIGKILL, "cannot be killed"), (signal.SIGSTOP, "does not stand still, at "):
            with self.subTest(words), self.deaf(what, range(1000)):
                with unittest.mock.patch.object(run, "DEADLINE", 1), unittest.mock.patch.object(made, "DEADLINE", 1):
                    with self.assertRaisesRegex(AssertionError, words):
                        self.stop(("vault", 0), vault="exec sleep 9")

    def test_a_fault_is_no_other_try(self):
        """The program that fails, ends early or stands still."""
        for damage, words in [
                (dict(refs="exit 3"), "ended by itself with 3 at 9 files, on the way to ('vault', 0)"),
                (dict(state="exit 0"), "ended by itself with 0 at 9 files, state, on"),
                (dict(state="kill -9 $$"), "ended by itself with -9 at 9 files, state, on"),
                (dict(state="exec sleep 9"), "still, after 2 seconds, at 9 files, state, on")]:
            with self.subTest(words), unittest.mock.patch.object(run, "DEADLINE", 2):
                with self.assertRaises(AssertionError) as caught:
                    self.stop(("vault", 0), **damage)
                self.assertIn(words, str(caught.exception))


class CutOff(unittest.TestCase):
    """stopped_writes, with made-up ends in place of a program."""

    def writes(self, late):
        """What it reports when the first `late` tries of each write find the index whole."""
        drill, asked = object.__new__(run.Drill), collections.Counter()
        drill.report = {}

        def one(n):
            asked[n] += 1
            return (True, "too late") if asked[n] <= late else (False, "landed")
        drill.stopped_write = one
        drill.stopped_writes()
        return drill.report

    def test_a_write_that_came_too_late_is_made_again(self):
        """And does not count as one that was cut off."""
        for late in (0, 1, run.TRIES + 2):
            self.assertEqual(self.writes(late), {"killed writes": {"landed": run.WRITES},
                                                 "tries it took to cut them off there": [late + 1] * run.WRITES})

    def test_it_ends(self):
        with unittest.mock.patch.object(run, "DEADLINE", 0):
            self.assertEqual(self.writes(run.TRIES - 1)["killed writes"], {"landed": run.WRITES})
            with self.assertRaisesRegex(AssertionError, "no try cut write 0 off before the index was whole: %d tries" % run.TRIES):
                self.writes(run.TRIES)


class Recipe(unittest.TestCase):
    text = run.RECIPE.read_text(encoding="utf-8")

    def test_every_block_is_a_step(self):
        run.blocks(self.text)
        self.assertEqual(self.text.count("```"), 2 * 6, "a block that the drill does not run")
        for damage in (("## 4. ", "## "), ("```sh settings", "```sh")):
            with self.assertRaises(AssertionError):
                run.blocks(self.text.replace(*damage))

    def test_shell(self):
        said = run.blocks(self.text)
        for step in (1, 2, 3, 4, 5):
            subprocess.run(["sh", "-n"], input=said["settings"] + said[step], text=True, check=True)


# ---- whole candidates with a fault ----

HEAD = """#!/bin/sh
real=%s
ferry="$HOME/exograph/vaults/person/alice/projects/ferry.md"
new="$HOME/exograph/index/rattle-v1"
lock="$HOME/exograph/mirrors/example.test/harbour/timetable.git/packed-refs.lock"
"""
# {what the candidate does wrong: (its code, the phases that run, words of the failure)}
FAULTS = {
    "loses a line when it first indexes":
        ('[ "$1" != sync ] || { grep -v "ferry sails at nine" "$ferry" > "$ferry.x"; mv "$ferry.x" "$ferry"; }',
         [], "changed, and should not have: ['exograph/vaults/person/alice/projects/ferry.md'"),
    "doubles a line when a client starts it":
        ('[ "$1" != serve ] || grep -m1 "^- .fact" "$ferry" >> "$ferry"', [], "other answers"),
    "touches a note's mode when a client starts it":
        ('[ "$1" != serve ] || chmod u+x "$ferry"', [], "changed, and should not have: ['exograph/vaults/person/alice/projects/ferry.md'"),
    "registers with Codex over what is there":
        ('[ "$1" != init ] || codex mcp add exograph -- "$0" serve > /dev/null', [], "changed, and should not have: ['.codex/config.toml'"),
    "takes the old index away":
        ('[ "$1" != sync ] || rm -rf "$HOME/exograph/index/shards"', [], "changed, and should not have: ['exograph/index/shards"),
    "does not get over an index that was stopped":
        ('case "$1" in serve | sync) if [ -d "$new" ] && [ ! -e "$new/vault/stamp" ]; then exit 1; fi ;; esac',
         ["stopped_index"], "the server closed its output"),
    "stops at the lock that a killed sync left":
        ('if [ "$1" = sync ] && [ -e "$lock" ]; then echo "$lock: File exists" >&2; exit 1; fi',
         ["stopped_refs"], "timetable.git/packed-refs.lock: File exists"),
    "acts as another agent":
        ('if [ "$1" = serve ]; then exec "$real" serve --root "$3" --as agent:cursor --for person:alice; fi',
         [], 'answer.author.actor is "agent:cursor"'),
    "has no web UI":
        ('if [ "$1" = ui ]; then exit 1; fi', ["pages"], "exograph ui gave no link"),
}


def faulty(base, good, code):
    """The candidate's release with this program in place of its own."""
    stem = good.archive[:-len(".tar.gz")]
    with tarfile.open(good.files / good.archive) as t:
        t.extractall(base)
    real, program = base / "real", base / stem / "exograph"
    program.rename(real)
    program.write_text(HEAD % real + code + '\nexec "$real" "$@"\n')
    program.chmod(0o755)
    bad = made.install.Release(base / "release", good.name, good.version)
    bad.files.mkdir(parents=True)
    with tarfile.open(bad.files / bad.archive, "w:gz") as t:
        t.add(base / stem, stem)
    shutil.copy(good.files / "install.sh", bad.files)
    (bad.files / "SHA256SUMS").write_text("%s  %s\n" % (made.digest(bad.files / bad.archive), bad.archive))
    return bad


def planted(args, base, code, phases):
    old, good = run.releases(base, args)
    bad = faulty(base / "bad", good, code)
    return run.group(base / "0", old, bad, None, phases)


def lose(drill, *_):
    ferry = drill.root / "vaults" / made.VAULT / made.FERRY
    ferry.write_text("".join(x for x in ferry.read_text().splitlines(True) if "Told while" not in x))


def alter(drill, _, answered):
    ferry, until = drill.root / "vaults" / made.VAULT / made.FERRY, time.monotonic() + made.DEADLINE
    while not answered and "[note] Told while" not in ferry.read_text():
        made.require(time.monotonic() < until, "the unanswered line never came")
    if not answered:
        ferry.write_text(ferry.read_text().replace("[note] Told while", "[fact] Told while"))


def stray(drill, _, answered):
    """The unanswered line is gone, and the one written again goes to another note."""
    if not answered:
        alter(drill, _, answered)
        lose(drill)
        drill.strays = True


def end(how):
    def ended(_, session, *__):
        session.proc.send_signal(how)
        session.proc.wait(made.DEADLINE)
    return ended


# {what goes wrong in the first try of a cut-off write, which comes too late: (it, words of the failure)}
LATE = {
    "nothing else": (lambda *_: None, None),
    "loses the answered line": (lose, "a write that was answered is lost"),
    "an unanswered line is of another kind": (alter, "a write that was cut off is not what was asked for: - [fact] Told"),
    "a line written again goes to another note": (stray, "a write to %s went to %s" % (made.FERRY, made.PLAN)),
    "the server ends": (end(signal.SIGTERM), "the server ended by itself with 0"),
    "the server ends at the kill": (
        lambda _, session, *__: setattr(session, "kill", lambda: end(signal.SIGTERM)(None, session)),
        "the server ended by itself with 0"),
    "the server is killed": (end(signal.SIGKILL), "the server ended by itself with -9"),
}


def too_late(args, base, name):
    """The candidate itself, when the first try of each cut-off write comes after the index is
    whole, as it does when the write takes long."""
    late = set()

    def one(drill, n, write=run.Drill.stopped_write):
        stamp, until = drill.root / "index/rattle-v1/vault/stamp", time.monotonic() + made.DEADLINE

        def slow(ask, answered):
            def then(session, tool, *rest, **arguments):
                answer = ask(session, tool, *rest, **arguments)
                if tool == "note_append" and n not in late:
                    late.add(n)
                    while not stamp.exists() and time.monotonic() < until:
                        time.sleep(0.001)
                    made.require(stamp.exists(), "the first index was never whole")
                    LATE[name][0](drill, session, answered)
                return answer
            return then

        def astray(session, tool, ask=made.Session.ask, **arguments):
            if tool == "note_append" and getattr(drill, "strays", False):
                _, plan = ask(session, "read", vault=made.VAULT, note=made.PLAN)
                arguments.update(note=made.PLAN, expected_checksum=plan["loc"]["checksum"])
            return ask(session, tool, **arguments)
        with unittest.mock.patch.multiple(made.Session, get=slow(made.Session.get, True), ask=astray,
                                               send=slow(made.Session.send, False)):
            return write(drill, n)
    with unittest.mock.patch.object(run.Drill, "stopped_write", one):
        old, new = run.releases(base, args)
        return run.group(base / "0", old, new, None, ["stopped_writes"])


def plant(args):
    """Each fault must fail the drill for its own reason, and the same wrapper without one pass."""
    wrong = 0
    with tempfile.TemporaryDirectory(prefix="launch-upgrade-") as tmp, ProcessPoolExecutor(5) as pool:
        base = pathlib.Path(tmp).resolve()
        cases = {"(no fault)": (":", ["every_client", "pages"], None), **FAULTS}
        running = {name: pool.submit(planted, args, base / str(n), code, phases)
                   for n, (name, (code, phases, _)) in enumerate(cases.items())}
        late = {name: pool.submit(too_late, args, base / ("late %d" % n), name) for n, name in enumerate(LATE)}
        for name, (_, _, words) in cases.items():
            got = running[name].result()
            fine = not isinstance(got, str) if words is None else isinstance(got, str) and words in got.splitlines()[-1] + got
            print("%-8s %s" % (("passed" if words is None else "caught") if fine else "MISSED", name))
            if not fine:
                wrong += 1
                print(got)
        for name, (_, words) in LATE.items():
            got = late[name].result()
            fine = (not isinstance(got, str) and min(got["tries it took to cut them off there"]) > 1) if words is None else (
                isinstance(got, str) and words in got)
            print("%-8s a first try too late for each write, and %s" % (("passed" if words is None else "caught") if fine else "MISSED", name))
            if not fine:
                wrong += 1
                print(got)
    return wrong


if __name__ == "__main__":
    done = unittest.main(argv=sys.argv[:1], exit=False).result
    if len(sys.argv) > 1:
        ap = argparse.ArgumentParser()
        for name in ("--release", "--original"):
            ap.add_argument(name, type=pathlib.Path, required=True)
        ap.add_argument("--name", required=True)
        sys.exit(not done.wasSuccessful() or plant(ap.parse_args()) > 0)
    sys.exit(not done.wasSuccessful())
