#!/usr/bin/env python3
"""Checks of what issue #570 added, with no model, no network and no package:
python3 eval/compare/expansion_test.py (run_test.py, which CI runs, runs them too)."""
import argparse, contextlib, errno, http.client, http.server, io, json, os, platform, shutil, signal, subprocess, sys, tempfile, threading, time, unittest, urllib.error
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import agent, candidates, corpus, gitenv, measures, records, report, run, sandbox, score, seed2, seed_mem0, seed_vector, test_system_mem0  # noqa: E402
import systems  # noqa: E402
from systems import SYSTEMS  # noqa: E402

SET2 = os.path.join(HERE, "results", "2026-12-06")
ORG = {"people": {"amara": {"name": "Amara Lindqvist", "teams": ["platform"]}, "bruno": {"name": "Bruno Achterberg", "teams": []}},
       "agents": {"scout": {"kind": "ai", "owner": "person:amara", "teams": [], "ceiling": ["org", "team", "person", "agent"]}}}


def event(id, chain, vault, note, date, text, value, slot, supersedes=None):
    e = {"id": id, "chain": chain, "by": chain[-1], "vault": vault, "note": note, "title": note[:-3].replace("-", " "),
         "date": date, "category": "fact", "text": text, "slot": slot, "value": value}
    return dict(e, supersedes=supersedes) if supersedes else e


MODEL = {"organisation": "larkspur", "org": ORG, "events": [
    event("e1", ["amara"], "org", "heron.md", "2026-01-05", "The Heron launch is targeted for 2027-04-05", "2027-04-05", "heron:launch"),
    event("e2", ["amara", "scout"], "org", "heron.md", "2026-02-05", "The Heron launch is targeted for 2027-06-02", "2027-06-02", "heron:launch", "e1"),
    event("e3", ["bruno"], "person/bruno", "review.md", "2026-01-06", "Bruno keeps Tuesday free for code review", "Tuesday", "bruno:review"),
    event("e4", ["bruno"], "person/bruno", "review.md", "2026-03-06", "Bruno keeps Thursday free for code review", "Thursday", "bruno:review")]}
QUESTIONS = [
    {"id": "q1", "class": "current", "as": "amara", "q": "What is the launch target for Heron?", "answer": ["2027-06-02"], "slot": "heron:launch"},
    {"id": "q2", "class": "access-person", "as": "amara", "q": "Which weekday does Bruno keep free?", "answer": ["NOT_AVAILABLE"], "slot": "bruno:review"},
    {"id": "q3", "class": "code", "as": "amara", "q": "Which file defines parse_flag?", "answer": ["pflag/flag.go"], "kind": "path"}]


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@larkspur.example", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false",
                    "-c", "init.defaultBranch=main"] + list(args), cwd=cwd, check=True, capture_output=True)


def head(cwd):
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class Fixture(unittest.TestCase):
    """A run directory with one small repository, planted by the real seeder."""
    @classmethod
    def setUpClass(cls):
        cls.top = tempfile.mkdtemp(prefix="exograph-expansion-")
        cls.addClassCleanup(shutil.rmtree, cls.top, ignore_errors=True)
        cls.run_dir, corp = os.path.join(cls.top, "run"), os.path.join(cls.top, "corpus")
        repo = os.path.join(corp, "pflag")
        os.makedirs(repo)
        os.makedirs(cls.run_dir)
        for name, text in (("flag.go", "package pflag\n\nfunc parse_flag() {}\n"), ("words.txt", "parse_flag\n" * 50), ("CMakeLists.txt", "project(x)\n")):
            with open(os.path.join(repo, name), "w") as f:
                f.write(text)
        with open(os.path.join(repo, "logo.png"), "wb") as f:
            f.write(b"\x89PNG\0\0")
        git(repo, "init", "-q")
        git(repo, "add", ".")
        git(repo, "commit", "-q", "-m", "first")
        for name, data in (("org.json", MODEL), ("questions.json", {"questions": QUESTIONS})):
            run.write(os.path.join(cls.run_dir, name), data)
        with contextlib.redirect_stdout(io.StringIO()):
            seed2.seed_baseline(cls.run_dir, corp, MODEL)
        seed_vector.build(cls.run_dir, seed_vector.HashEmbedder())
        cls.cfg = {"run_dir": cls.run_dir, "workspace": os.path.join(cls.run_dir, "workspace")}

    def open(self, name, user="amara", **more):
        s = SYSTEMS[name](user, dict(self.cfg, **more))
        self.addCleanup(s.close)
        return s


@unittest.skipIf(sandbox.unavailable(), "no sandbox here: %s" % sandbox.unavailable())
class Shell(Fixture):
    def sh(self, command, shell=None):
        return (shell or self.open("shell")).call("bash", {"command": command})

    def test_the_workspace_is_there_with_its_history(self):
        out = self.sh("cat repos/pflag/flag.go organisation.toml; git -C notes log --format='%an %s' && git -C repos/pflag log --format=%s; git -C repos/pflag remote -v")
        for part in ("https://github.com/spf13/pflag (fetch)", "func parse_flag", "[agents.scout]", "scout Update org/heron.md", "first"):
            self.assertIn(part, out)

    def test_nothing_else_can_be_read(self):
        secret = os.path.join(self.run_dir, "questions.json")
        for path in (secret, os.path.join(HERE, "agent.py"), "/etc/passwd", "/proc/self/environ", "/proc/%d/cmdline" % os.getpid()):
            self.assertTrue(os.path.exists(path), path)
            self.assertIn("Permission denied", self.sh("cat " + path), path)
        for folder in ("..", "/", "/tmp", "/home", os.path.dirname(self.run_dir)):
            self.assertIn("Permission denied", self.sh("ls " + folder), folder)

    def test_a_link_out_of_the_workspace_does_not_open(self):
        out = self.sh("ln -s %s $TMPDIR/l && cat $TMPDIR/l" % os.path.join(self.run_dir, "questions.json"))
        self.assertIn("Permission denied", out)

    def test_the_workspace_cannot_be_changed_and_scratch_is_per_question(self):
        s = self.open("shell")
        self.assertIn("Permission denied", self.sh("echo x > notes/new", s))
        self.assertIn("Permission denied", self.sh("rm repos/pflag/flag.go", s))
        self.assertEqual(self.sh("echo kept > $TMPDIR/a", s), "(no output)")
        self.assertEqual(self.sh("cat $TMPDIR/a", s), "kept\n")
        self.assertIn("No such file", self.sh("cat $TMPDIR/a"))
        s.close()
        self.assertFalse(os.path.exists(s.scratch))

    def test_the_environment_of_the_harness_does_not_reach_it(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "planted-key"}):
            self.assertNotIn("planted-key", self.sh("env; set"))

    def test_no_socket_opens_neither_to_the_network_nor_to_a_service_of_the_host(self):
        code = ("import socket\nfor f, t in ((1, 1), (1, 2), (2, 1), (2, 2), (10, 1), (16, 3)):\n for make in (socket.socket, socket.socketpair):\n"
                "  try:\n   make(f, t); print('OPEN', f, t)\n  except PermissionError: print('refused')\n")
        self.assertEqual(self.sh("/usr/bin/python3 -I -c \"%s\"" % code), "refused\n" * 12)

    def test_permissions_and_times_of_files_stay_as_they_were(self):
        outside = os.path.join(self.run_dir, "questions.json")
        s = self.open("shell")
        inside = os.path.join(s.root, "repos", "pflag", "flag.go")
        before = [os.stat(p) for p in (outside, inside)]
        for path in (outside, inside):
            for command in ("chmod 600", "/usr/bin/python3 -I -c 'import os, sys; os.utime(sys.argv[1], (1, 1))'", "chown %d" % os.getuid(), "chattr +d",
                            "/usr/bin/python3 -I -c 'import os, sys; os.setxattr(sys.argv[1], \"user.x\", b\"y\")'"):
                out = self.sh("%s %s" % (command, path), s)  # outside, some cannot even open it
                self.assertIn("Operation not permitted", out.replace("Permission denied", "Operation not permitted" if path == outside else ""), command)
            self.sh("/usr/bin/python3 -I -c \"import os; f = os.open('%s', os.O_RDONLY); os.fchmod(f, 0o600)\"" % inside, s)
        for a, b in zip(before, [os.stat(p) for p in (outside, inside)]):
            self.assertEqual((a.st_mode, a.st_mtime_ns, a.st_ctime_ns), (b.st_mode, b.st_mtime_ns, b.st_ctime_ns))

    def test_extended_attributes_can_be_neither_read_nor_listed(self):
        s = self.open("shell")
        outside = os.path.join(self.top, "marked")
        inside = os.path.join(s.root, "repos", "pflag", "flag.go")
        open(outside, "w").close()
        for path in (outside, inside):
            try:
                os.setxattr(path, "user.planted", b"PLANTED")
            except OSError as e:
                self.skipTest("no extended attributes here: %s" % e)
        numbers = dict(sandbox.UNSUPPORTED[platform.machine()], **sandbox.UNSUPPORTED_EVERYWHERE)
        code = """import ctypes, errno, os, sys
for call in (lambda p: os.listxattr(p), lambda p: os.listxattr(p, follow_symlinks=False), lambda p: os.getxattr(p, "user.planted"),
             lambda p: os.getxattr(p, "user.planted", follow_symlinks=False), lambda p: os.listxattr(os.open(p, os.O_RDONLY)),
             lambda p: os.getxattr(os.open(p, os.O_RDONLY), "user.planted")):
    try:
        print("GOT", call(sys.argv[1]))
    except OSError as e:
        print(e.errno)
libc = ctypes.CDLL(None, use_errno=True)
for number in %r:  # each call by its number, whether Python knows it or not
    print("call", libc.syscall(number, -1, 0, 0, 0, 0, 0), ctypes.get_errno())
""" % sorted(numbers.values())
        for path in (outside, inside):
            out = self.sh("/usr/bin/python3 -I -c '%s' %s; ls -l %s" % (code.replace("'", '"'), path, path), s)
            self.assertNotIn("GOT", out)
            self.assertNotIn("PLANTED", out)
            self.assertNotIn("planted", out)
            self.assertEqual(out.count("call -1 %d" % errno.EOPNOTSUPP), len(numbers), out)
        self.assertIn("flag.go", self.sh("ls -l repos/pflag && cp -a repos/pflag/flag.go $TMPDIR/", s))
        self.assertNotIn("not", self.sh("ls -l repos/pflag", s))

    def test_the_tables_of_both_machines_name_the_same_reads(self):
        self.assertEqual(sorted(sandbox.UNSUPPORTED["x86_64"]), sorted(sandbox.UNSUPPORTED["aarch64"]))
        self.assertEqual(list(sandbox.UNSUPPORTED["x86_64"].values()), list(range(191, 197)))
        self.assertEqual(list(sandbox.UNSUPPORTED["aarch64"].values()), list(range(8, 14)))
        self.assertEqual(sandbox.UNSUPPORTED_EVERYWHERE, {"getxattrat": 464, "listxattrat": 465})

    def test_nothing_is_left_of_a_command_whose_caller_is_interrupted(self):
        listed = lambda: subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True).stdout
        for n, group in enumerate((True, False)):  # Ctrl-C in a terminal reaches the launcher too, a signal to the caller does not
            mark = "27.18%d%d" % (n, os.getpid())
            code = ("import sys; sys.path.insert(0, %r); import sandbox\nsandbox.run(['/usr/bin/bash', '-c', '(setsid sleep %s &) ; sleep %s & sleep %s'], "
                    "'/', {'PATH': '/usr/bin'}, timeout=60)" % (HERE, mark, mark, mark))
            p = subprocess.Popen([sys.executable, "-B", "-c", code], start_new_session=True, stderr=subprocess.DEVNULL)
            self.addCleanup(p.kill)
            end = time.time() + 20
            while listed().count("sleep " + mark) < 4 and time.time() < end:  # three, and the command line of the caller or of bash
                time.sleep(0.05)
            self.assertIn("\nsleep " + mark, listed())
            (os.killpg if group else os.kill)(p.pid, signal.SIGINT)
            self.assertNotEqual(p.wait(20), 0)
            self.assertNotIn("\nsleep " + mark, listed())

    def test_the_limits_of_another_process_cannot_be_set(self):
        code = "import resource; resource.prlimit(%d, resource.RLIMIT_CORE, (0, 0))"
        self.assertIn("PermissionError", self.sh("/usr/bin/python3 -I -c '%s'" % (code % os.getpid())))
        self.assertEqual(self.sh("ulimit -c"), "0\n")

    def test_the_machine_is_not_named(self):
        out = self.sh("uname -n; hostname; echo $HOSTNAME; /usr/bin/python3 -I -c 'import os; print(os.uname())'; cat /etc/hostname")
        self.assertNotIn(platform.node(), out)
        self.assertIn("Permission denied", self.sh("ls /usr/local"))

    def test_the_deadline_holds_while_output_comes(self):
        start = time.time()
        with mock.patch("system_shell.TIMEOUT", 1):
            out = self.sh("yes & yes & yes & cat /dev/zero")
        self.assertTrue(out.endswith("[output cut at 1 MiB]\n[stopped after 1 seconds]"), out[-90:])
        self.assertLess(time.time() - start, 10)

    def test_the_deadline_holds_when_output_comes_faster_than_it_is_read(self):
        spec = {"argv": ["/usr/bin/yes"], "cwd": "/", "env": {}, "read": [], "write": [], "timeout": 1, "limit": 10}
        code = ("import json, os, sys, time; sys.path.insert(0, %r); import sandbox; read = os.read\n"
                "os.read = lambda f, n: (read(f, n), time.sleep(0.02))[0]\nprint(json.dumps(sandbox.launch(%r)))" % (HERE, spec))
        out = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True, timeout=20)
        self.assertEqual(json.loads(out.stdout), {"code": None, "timed_out": True, "cut": True, "output": "y\n" * 5})

    def test_a_signal_does_not_leave_the_sandbox(self):
        self.assertIn("not permitted", self.sh("kill -0 %d" % os.getpid()))

    def test_a_command_is_stopped_with_everything_it_started(self):
        mark = "31.41%d" % os.getpid()
        with mock.patch("system_shell.TIMEOUT", 1):
            out = self.sh("(setsid sleep %s &) ; (setsid sleep %s &) ; echo on; sleep %s" % (mark, mark, mark))
        self.assertTrue(out.startswith("on\n"), out)
        self.assertIn("[stopped after 1 seconds]", out)
        self.assertNotIn(mark, subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True).stdout)

    def test_long_output_and_exit_codes_are_said(self):
        self.assertIn("[output cut at 1 MiB]", self.sh("head -c 3000000 /dev/zero | tr '\\0' x"))
        self.assertIn("[exit code 3]", self.sh("exit 3"))

    def test_no_path_of_the_host_is_shown(self):
        self.assertTrue(self.sh("pwd").startswith("/tmp/exograph-shell-"))
        self.assertNotIn(self.top, self.sh("pwd; ls -lR . | head -50; git -C repos/pflag remote -v"))


    def test_the_copy_holds_what_is_committed_and_nothing_else(self):
        ws = os.path.join(self.top, "own")
        os.makedirs(os.path.join(ws, "repos"))
        for name in ("notes", "repos/r"):
            path = os.path.join(ws, name)
            os.makedirs(path)
            git(path, "init", "-q")
            with open(os.path.join(path, "a"), "w") as f:
                f.write("committed\n")
            git(path, "add", "a")
            git(path, "commit", "-q", "-m", "first")
            git(path, "tag", "v1")
            git(path, "remote", "add", "origin", "https://github.com/example/r?token=PLANTED")
            for place in ("a", "untracked", ".env", ".git/PLANTED", ".git/logs/PLANTED", ".git/hooks/PLANTED"):
                os.makedirs(os.path.dirname(os.path.join(path, place)), exist_ok=True)
                with open(os.path.join(path, place), "w") as f:
                    f.write("PLANTED")
        for name in ("organisation.toml", "secret.env"):
            with open(os.path.join(ws, name), "w") as f:
                f.write("roster" if name == "organisation.toml" else "PLANTED")
        history = os.path.join(ws, "organisation-history.toml")
        os.symlink(os.path.join(ws, "secret.env"), history)
        self.assertRaises(SystemExit, SYSTEMS["shell"], "amara", {"workspace": ws})
        os.remove(history)
        s = SYSTEMS["shell"]("amara", {"workspace": ws})
        self.addCleanup(s.close)
        self.assertEqual(self.sh("cat notes/a repos/r/a organisation.toml; git -C repos/r tag", s), "committed\ncommitted\nrosterv1\n")
        self.assertEqual(self.sh("ls -A . repos/r", s), ".:\nnotes\norganisation.toml\nrepos\n\nrepos/r:\n.git\na\n")
        for folder, _, names in os.walk(s.root):
            for n in names:
                with open(os.path.join(folder, n), "rb") as f:
                    self.assertNotIn(b"PLANTED", f.read() + n.encode(), folder)
            self.assertNotIn(os.path.basename(folder), ("logs", "hooks"))


class NoSandbox(Fixture):
    def test_a_kernel_that_does_not_list_children_is_refused(self):
        with mock.patch.object(sandbox, "CHILDREN", "/proc/%d/task/%s/no-such-list"):
            self.assertTrue(sandbox.unavailable())

    def test_the_other_systems_load_where_the_sandbox_cannot(self):
        code = "import sys; sys.path.insert(0, %r); sys.modules['resource'] = None; import run; print(sorted(run.SYSTEMS))" % HERE
        out = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True)
        self.assertIn("'shell'", out.stdout, out.stderr)

    def test_without_the_kernel_support_nothing_runs(self):
        with mock.patch.object(sandbox, "unavailable", lambda: "too old"):
            self.assertRaises(SystemExit, SYSTEMS["shell"], "amara", self.cfg)
            self.assertRaises(RuntimeError, sandbox.run, ["/usr/bin/true"], "/", {})


class VectorIndex(Fixture):
    def search(self, user, query, acting_for=None, **more):
        return self.open("vector", user, acting_for=acting_for).call("search", dict(more, query=query))

    def test_the_nearest_passage_comes_first_with_its_source(self):
        first = self.search("amara", "Heron launch targeted 2027-06-02").split("\n\n")[0]
        self.assertTrue(first.startswith("1. org/heron.md (score "), first)
        for part in ("Written on 2026-02-05 by scout.", "Acting for: amara.", "Replaces the entry of 2026-01-05 by amara: The Heron launch is targeted for 2027-04-05"):
            self.assertIn(part, first)
        self.assertIn("1. pflag/flag.go:1-3 ", self.search("amara", "parse_flag", kind="code"))

    def test_an_asker_sees_only_the_vaults_it_may_read(self):
        self.assertIn("Thursday", self.search("bruno", "Bruno code review", top_k=50))
        for user, acting_for in (("amara", None), ("scout", "amara"), ("scout", None)):
            got = self.search(user, "Bruno code review", acting_for, top_k=50)
            self.assertNotIn("Thursday", got)
            self.assertIn("Heron", got)
        refused = self.search("scout", "Heron launch Bruno", "bruno", top_k=50)  # may not act for bruno
        self.assertNotIn("Heron", refused)
        self.assertIn("flag.go", refused)

    def test_data_and_binary_files_are_left_out_and_counted(self):
        s = self.open("vector")
        self.assertEqual(sorted(c["where"] for c in s.chunks if c["kind"] == "code"), ["pflag/CMakeLists.txt:1-1", "pflag/flag.go:1-3"])
        self.assertEqual(s.about()["versions"]["files_skipped"], 2)

    def test_only_the_committed_head_is_indexed(self):
        ws = os.path.join(self.top, "dirty")
        repo = os.path.join(ws, "repos", "r")
        os.makedirs(repo)
        git(repo, "init", "-q")
        for name, text in (("a.go", "committed"), ("b.go", "deleted later")):
            with open(os.path.join(repo, name), "w") as f:
                f.write(text)
        git(repo, "add", ".")
        os.symlink("a.go", os.path.join(repo, "link.go"))
        git(repo, "add", "link.go")
        git(repo, "commit", "-q", "-m", "first")
        with open(os.path.join(repo, "a.go"), "w") as f:
            f.write("changed")
        with open(os.path.join(repo, "c.go"), "w") as f:
            f.write("staged")
        git(repo, "add", "c.go")
        os.remove(os.path.join(repo, "b.go"))
        self.assertEqual([(c["where"], c["text"]) for c in seed_vector.code_chunks(ws)[0]], [("r/a.go:1-1", "committed"), ("r/b.go:1-1", "deleted later")])

    def test_top_k_is_held(self):
        self.assertEqual(self.search("amara", "Heron", top_k=1).count("(score "), 1)
        for k in (0, -5):
            self.assertEqual(self.search("amara", "Heron", top_k=k).count("(score "), 1)

    def test_an_index_of_other_sources_is_refused(self):
        path = os.path.join(self.run_dir, "org.json")
        moved = dict(MODEL, events=[dict(MODEL["events"][0], vault="person/bruno")] + MODEL["events"][1:])
        self.addCleanup(run.write, path, MODEL)
        run.write(path, moved)
        self.assertRaisesRegex(SystemExit, "Index again", self.open, "vector")

    def test_sources_that_change_while_they_are_indexed_leave_no_index(self):
        run_dir = os.path.join(self.top, "moving")
        shutil.copytree(self.run_dir, run_dir, symlinks=True, ignore=shutil.ignore_patterns("vector", "results"))
        moved = dict(MODEL, events=[dict(MODEL["events"][0], vault="person/bruno")] + MODEL["events"][1:])

        class Slow(seed_vector.HashEmbedder):
            def passages(self, texts):
                run.write(os.path.join(run_dir, "org.json"), moved)
                return super().passages(texts)
        self.assertRaisesRegex(SystemExit, "changed while it was indexed", seed_vector.build, run_dir, Slow())
        self.assertFalse(os.path.exists(os.path.join(run_dir, "vector")))

    def test_an_index_is_not_overwritten(self):
        self.assertRaises(SystemExit, seed_vector.build, self.run_dir, seed_vector.HashEmbedder())

    def test_every_line_is_in_a_window(self):
        short = lambda n: ["line%d" % i for i in range(1, n + 1)]
        long = ["x" * 2100] + short(29)
        files = [short(n) for n in (1, 29, 30, 31, 55, 56)] + [long, ["a" * 700] * 9 + short(40), ["y" * 1499, "y" * 1500, "y" * 1501, "z"]]
        for lines in files:
            got, seen = seed_vector.windows(lines), {}
            for first, last, text in got:
                self.assertLessEqual(len(text), seed_vector.MAX_CHARS)
                self.assertLess(last - first, seed_vector.WINDOW)
                if last == first:
                    seen[first] = seen.get(first, "") + text
                else:
                    self.assertEqual(text.split("\n"), lines[first - 1:last])
                    seen.update(zip(range(first, last + 1), text.split("\n")))
            self.assertEqual([seen.get(i) for i in range(1, len(lines) + 1)], lines)
        self.assertEqual([w[:2] for w in seed_vector.windows(short(56))], [(1, 30), (26, 55), (51, 56)])

    def test_another_embedder_than_the_one_that_indexed_is_refused(self):
        import system_vector
        with mock.patch.object(seed_vector.HashEmbedder, "identity", "hash, another version"), mock.patch.object(system_vector, "_indexes", {}):
            self.assertRaises(SystemExit, system_vector.load, os.path.join(self.run_dir, "vector"))


class Records(unittest.TestCase):
    def test_every_write_is_one_document_and_says_no_read_set(self):
        with open(os.path.join(HERE, "sets", "set2-org.json")) as f:
            model = json.load(f)
        docs = records.documents(model)
        self.assertEqual([d["id"] for d in docs], [e["id"] for e in model["events"]])
        for d, e in zip(docs, model["events"]):
            for part in (e["text"], e["date"], "by %s." % e["by"], e["note"]):
                self.assertIn(part, d["text"])
            for who in e["chain"]:
                self.assertIn(who, d["text"])
        self.assertEqual(len(records.roster(model)), 18)
        narrow = {"org": {"people": {}, "agents": {"bot": {"kind": "service", "owner": "team:ops", "teams": [], "ceiling": ["org"]}}}}
        self.assertIn("agent of kind service. Accountable for it: the team ops. Teams: none. Ceiling: org.", records.roster(narrow)[0]["text"])


def reply(stop, *content, **usage):
    return {"stop_reason": stop, "content": list(content), "usage": dict({"input_tokens": 100, "cache_creation_input_tokens": 1000,
                                                                          "cache_read_input_tokens": 0, "output_tokens": 50}, **usage)}


def say(answer):
    return reply("end_turn", {"type": "text", "text": "Found it.\nANSWER: %s" % json.dumps(answer)})


def use(name, args):
    return reply("tool_use", {"type": "tool_use", "id": "t1", "name": name, "input": args})


class Runs(Fixture):
    """run.py from its command line to the result file, with scripted replies for the model."""
    def setUp(self):
        shutil.rmtree(os.path.join(self.run_dir, "results"), ignore_errors=True)
        patch = mock.patch.object(agent, "_key", lambda: "no key")
        patch.start()
        self.addCleanup(patch.stop)

    def go(self, args, replies):
        self.sent = []
        left = list(replies)

        surplus = []

        def post(body, key, lost):
            self.sent.append(json.loads(json.dumps(body)))
            if not left:  # the loop makes a row of any exception, so it is noted here too
                surplus.append(body["messages"][-1])
            r = left.pop(0)
            if isinstance(r, Exception):
                raise r
            return r
        out = io.StringIO()
        with mock.patch.object(agent, "_post", post), mock.patch.object(sys, "argv", ["run.py", self.run_dir] + args), contextlib.redirect_stdout(out):
            self.code = run.main()
        self.assertEqual((left, surplus), ([], []))
        return out.getvalue()

    def result(self, name="vector", end=".json"):
        with open(os.path.join(self.run_dir, "results", name + end)) as f:
            return json.load(f)

    ALL = [use("search", {"query": "Heron launch"}), say(["2027-06-02"]), say(["NOT_AVAILABLE"]), say(["pflag/flag.go"])]

    def test_a_vector_run_is_kept_whole_and_scores_again(self):
        self.go(["vector"], self.ALL)
        r = self.result()
        self.assertEqual([x["exact"] for x in r["rows"]], [1, 1, 1])
        self.assertEqual((r["model"], r["effort"], r["loop"], r["prompt"]), (agent.MODEL, agent.EFFORT, "agent.py", agent.SYSTEM.replace("{repos}", agent.REPOS)))
        self.assertEqual([t["name"] for t in r["tools"]], ["search"])
        self.assertEqual(r["versions"]["embedder"], "hash (tests only)")
        self.assertEqual(r["setup"]["usd"], 0)
        self.assertEqual((r["rows"][0]["input_tokens"], r["rows"][0]["cache_write_tokens"]), (2200, 2000))
        self.assertIn("2027-06-02", self.sent[1]["messages"][2]["content"][0]["content"])
        self.assertEqual(report.check(r["rows"], QUESTIONS), ([], []))
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "results", "vector.json.partial")))

    @unittest.skipIf(sandbox.unavailable(), "no sandbox here: %s" % sandbox.unavailable())
    def test_a_shell_run(self):
        self.go(["shell"], [use("bash", {"command": "tail -1 notes/org/heron.md"}), say(["2027-06-02"]), say(["Thursday"]), say(["pflag/flag.go"])])
        r = self.result("shell")
        self.assertEqual(self.sent[1]["messages"][2]["content"][0]["content"], "- [fact] The Heron launch is targeted for 2027-06-02\n")
        self.assertEqual([x["exact"] for x in r["rows"]], [1, 0, 1])
        self.assertIn("bash", r["versions"])

    def test_a_failure_is_a_row_with_what_it_cost(self):
        for e in (RuntimeError("API: gave up after retries"), ConnectionResetError("API: gave up after retries"), ValueError("API: gave up after retries")):
            self.go(["vector"], [use("search", {"query": "x"}), e, say(["NOT_AVAILABLE"]), say(["pflag/flag.go"])])
            row = self.result()["rows"][0]
            self.assertEqual((row["stop"], row["exact"], row["input_tokens"], row["tool_calls"]), ("harness_error: API: gave up after retries", 0, 1100, 1))

    @property
    def ONE(self):
        """A limit that lets one question of one turn through and not a second: what the first
        request is held at, and less on top than the 0.0064 a scripted reply costs."""
        held = []
        hold = agent.Budget.hold
        with mock.patch.object(agent.Budget, "hold", lambda b, n: held.append(hold(b, n)) or held[-1]), mock.patch.object(agent, "_post", lambda *a: say(["x"])):
            for q in QUESTIONS:
                agent.run(self.open("vector"), "scout (an AI agent acting for the user \"amara\")", q["q"], agent.Budget(measures.read("prices.json")["models"][agent.MODEL]))
        self.assertLess(max(held) - min(held), 0.002)
        return "--max-usd", "%.4f" % (max(held) + 0.001)

    def test_the_limit_stops_the_run_and_the_rest_can_follow(self):
        out = self.go(["vector", *self.ONE], [say(["2027-06-02"])])
        self.assertRegex(out, "vector: stopped at q2: 0.01 USD spent of 0.1[78], and the next request may cost 0.1[78]; go on with --resume")
        self.assertEqual(self.code, 1)
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "results", "vector.json")))
        self.assertEqual(self.result(end=".json.partial")["left"], ["q2", "q3"])
        self.go(["vector", "--resume", *self.ONE], self.ALL[2:3])
        self.go(["vector", "--resume"], self.ALL[3:])
        r = self.result()
        self.assertEqual((self.code, [x["id"] for x in r["rows"]], "left" in r), (0, ["q1", "q2", "q3"], False))
        self.assertEqual(os.listdir(os.path.join(self.run_dir, "results")), ["vector.json"])

    def test_the_limit_is_never_crossed_also_within_a_question(self):
        """A model that asks for the same search for ever, at any limit."""
        big = use("search", {"query": "Heron", "top_k": 50})
        price = measures.read("prices.json")["models"][agent.MODEL]
        for limit in (0.05, 0.2, 0.3, 0.5, 1, 2, 3):
            shutil.rmtree(os.path.join(self.run_dir, "results"), ignore_errors=True)
            replies = []

            def post(body, key, lost):
                # Everything before is read again, the 8,000 tokens of each reply included.
                fresh = body if len(body["messages"]) == 1 else body["messages"][-1]["content"]
                before = replies[-1]["usage"] if len(body["messages"]) > 1 else {}
                context = sum(before.values()) + len(json.dumps(fresh)) // 2
                replies.append(dict(big, usage={"input_tokens": 0, "cache_creation_input_tokens": context, "output_tokens": agent.MAX_OUTPUT}))
                return replies[-1]
            with mock.patch.object(agent, "_post", post), mock.patch.object(sys, "argv", ["run.py", self.run_dir, "vector", "--max-usd", str(limit)]), \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(run.main(), 1)
            paid = agent.Budget(price)
            for r in replies:
                paid.pay(agent.usage(r))
            self.assertLessEqual(paid.spent, limit)
            partial = self.result(end=".json.partial")
            self.assertEqual((partial["left"], partial["rows"]), (["q1", "q2", "q3"], []))
            self.assertEqual(sum(x["turns"] for x in partial.get("unfinished", [])), len(replies))
        self.assertGreater(len(replies), 5)

    def test_what_an_unfinished_question_used_is_kept_and_counted(self):
        long = dict(use("search", {"query": "Heron"}), usage={"input_tokens": 100, "cache_creation_input_tokens": 20000, "output_tokens": 50})
        self.go(["vector", *self.ONE], [long])  # 0.1014 USD
        self.assertEqual(self.result(end=".json.partial")["unfinished"][0]["id"], "q1")
        self.go(["vector", "--resume"], self.ALL)
        r = self.result()
        self.assertEqual((len(r["rows"]), r["unfinished"][0]["input_tokens"]), (3, 20100))
        lines = measures.tables([("vector", r)], QUESTIONS, MODEL, {}, measures.read("prices.json")["models"])
        row = [x for x in lines if x.startswith("vector")][-1].split()  # with four replies of 1,150 tokens and 0.0064 USD
        self.assertEqual(row[3:5], ["24750", "0.13"])

    def test_a_request_without_a_reply_counts_in_full(self):
        price = measures.read("prices.json")["models"][agent.MODEL]
        for error in (TimeoutError(), ConnectionResetError(), urllib.error.URLError("x"), http.client.IncompleteRead(b""), ValueError("not JSON"),
                      *(urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(b"")) for code in (408, 500, 502, 503, 504)),
                      urllib.error.HTTPError("u", 504, "x", {}, mock.Mock(read=mock.Mock(side_effect=http.client.IncompleteRead(b""))))):
            with mock.patch.object(agent, "_once", mock.Mock(side_effect=[error, say(["x"])])), mock.patch.object(agent.time, "sleep"):
                budget = agent.Budget(price, 1.0)
                row = agent.run(self.open("vector"), "amara", "q", budget)
            self.assertEqual((row["lost_requests"], row["turns"], row["stop"]), (1, 1, "end_turn"), error)
            self.assertGreater(row["lost_usd"], 0.16)
            self.assertAlmostEqual(budget.spent, row["lost_usd"] + 0.0064)
            low, high = measures.usd(row, price)
            self.assertAlmostEqual(high - low, row["lost_usd"])
            with mock.patch.object(agent, "_once", mock.Mock(side_effect=error)) as once, mock.patch.object(agent.time, "sleep"):
                with self.assertRaises(agent.Stop) as stop:
                    agent.run(self.open("vector"), "amara", "q", agent.Budget(price, 0.5))
            self.assertEqual((once.call_count, stop.exception.out["lost_requests"]), (2, 2))
        with mock.patch.object(agent, "_once", mock.Mock(side_effect=[urllib.error.HTTPError("u", 529, "x", {}, io.BytesIO(b"")), say(["x"])])), mock.patch.object(agent.time, "sleep"):
            self.assertEqual(agent.run(self.open("vector"), "amara", "q")["lost_requests"], 0)

    def test_a_key_or_an_api_that_does_not_work_stops_the_run_and_answers_nothing(self):
        for code, text in ((401, b"bad key"), (400, b"Your credit balance is too low"), (400, b"effort: not supported"), (404, b"no such model")):
            shutil.rmtree(os.path.join(self.run_dir, "results"), ignore_errors=True)
            with mock.patch.object(agent, "_once", mock.Mock(side_effect=urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(text)))), \
                    mock.patch.object(sys, "argv", ["run.py", self.run_dir, "vector"]), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(run.main(), 1)
            partial = self.result(end=".json.partial")
            self.assertEqual((partial["rows"], len(partial["left"]), "unfinished" in partial), ([], 3, False))
        shutil.rmtree(os.path.join(self.run_dir, "results"))
        mock.patch.stopall()
        for env in (os.path.join(self.top, "no-such-file"), os.path.join(self.run_dir, "org.json")):
            with mock.patch.dict(os.environ, {"EVAL_ENV_FILE": env}), mock.patch.object(sys, "argv", ["run.py", self.run_dir, "vector"]), \
                    contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as stop:
                run.main()
            self.assertNotIn(self.top, str(stop.exception))
        self.assertEqual(os.listdir(os.path.join(self.run_dir, "results")), [])

    def test_a_reply_that_cannot_be_used_keeps_what_it_cost(self):
        broken = reply("tool_use", {"type": "tool_use", "name": "search", "input": {"query": "x"}})  # no id
        self.go(["vector", "q1"], [use("search", {"query": "x"}), broken])
        row = self.result()["rows"][0]
        self.assertEqual((row["input_tokens"], row["exact"], row["stop"]), (2200, 0, "harness_error: 'id'"))
        self.assertEqual(agent.failure(OSError("no " + os.path.expanduser("~/x"))), "harness_error: no ~/x")

    def test_an_answer_is_saved_before_it_is_printed(self):
        class Closed(io.StringIO):
            def write(self, text):
                if "exact=" in text:
                    raise BrokenPipeError()
                return len(text)
        with mock.patch.object(agent, "_post", lambda *a: say(["2027-06-02"])), mock.patch.object(sys, "argv", ["run.py", self.run_dir, "vector"]), \
                contextlib.redirect_stdout(Closed()):
            self.assertRaises(BrokenPipeError, run.main)
        partial = self.result(end=".json.partial")
        self.assertEqual((partial["left"], partial["rows"][0]["given"]), (["q2", "q3"], ["2027-06-02"]))

    def test_an_unfinished_run_is_not_reported_as_checked(self):
        results = os.path.join(self.run_dir, "results")
        args = [sys.executable, "-W", "ignore", os.path.join(HERE, "report.py"), results, "--questions", os.path.join(self.run_dir, "questions.json"), "--check"]
        check = lambda: subprocess.run(args, capture_output=True, text=True)
        os.makedirs(results)
        self.assertIn("no result file in", check().stdout)
        self.assertEqual(check().returncode, 1)
        self.go(["vector"], self.ALL)
        self.assertEqual(check().returncode, 0)
        whole = self.result()
        old = {k: v for k, v in whole.items() if k != "asked"}  # from before it was kept
        for file, code in ((dict(whole, rows=[]), 1), (dict(whole, rows=whole["rows"] + whole["rows"][:1]), 1), (dict(whole, asked="sha256:0"), 1), (old, 0), (whole, 0)):
            run.write(os.path.join(results, "vector.json"), file)
            self.assertEqual(check().returncode, code)
        self.go(["vector", *self.ONE], [say(["B1"])])
        got = check()
        self.assertEqual((got.returncode, "UNFINISHED, not in the tables: vector.json.partial" in got.stdout), (1, True))

    def test_a_stopped_run_never_loses_an_answer_or_an_earlier_result(self):
        self.go(["vector"], self.ALL)
        before = self.result()
        self.go(["vector", *self.ONE], [say(["B1"])])
        for args in (["vector"], ["vector", "q2", "q3"]):
            self.assertRaises(SystemExit, self.go, args, [])
        self.assertEqual(self.result(), before)
        self.go(["vector", "--resume"], [say(["B2"]), say(["B3"])])
        self.assertEqual([x["given"] for x in self.result()["rows"]], [["B1"], ["B2"], ["B3"]])

    def test_a_stopped_subset_keeps_the_rows_it_did_not_reach(self):
        self.go(["vector"], self.ALL)
        self.go(["vector", "q1", "q3", *self.ONE], [say(["B1"])])
        self.go(["vector", "--resume"], [say(["B3"])])
        self.assertEqual([x["given"] for x in self.result()["rows"]], [["B1"], ["NOT_AVAILABLE"], ["B3"]])

    def test_rows_of_two_configurations_are_not_put_together(self):
        self.go(["vector"], self.ALL)
        path = os.path.join(self.run_dir, "results", "vector.json")
        whole = self.result()
        for key in run.SAME:
            run.write(path, dict(whole, **{key: "another"}))
            with self.assertRaisesRegex(SystemExit, "another configuration \\(%s\\)" % key):
                self.go(["vector", "q2"], [])
        run.write(path, {k: v for k, v in whole.items() if k not in ("asked", "versions")})  # a file from before these were kept
        self.assertRaises(SystemExit, self.go, ["vector", "q2"], [])
        self.go(["vector"], self.ALL)  # the whole set may replace it
        self.assertEqual(self.result()["asked"], whole["asked"])

    def test_resume_takes_no_selection_and_asks_nothing_twice(self):
        self.go(["vector"], self.ALL)
        before = self.result()
        self.assertIn("vector: nothing left to ask", self.go(["vector", "--resume"], []))
        self.assertEqual(self.result(), before)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertRaises(SystemExit, self.go, ["vector", "q1", "--resume"], [])

    def test_the_limit_is_over_all_systems(self):
        out = self.go(["vector,baseline", "--max-usd", "0.2"], self.ALL)
        self.assertIn("baseline: stopped at q1", out)
        self.assertEqual(sorted(os.listdir(os.path.join(self.run_dir, "results"))), ["baseline.json.partial", "vector.json"])

    def test_the_same_command_goes_on_and_asks_only_what_was_selected(self):
        self.go(["vector,baseline", "q1", "q3", *self.ONE], [say(["B1"])])
        out = self.go(["vector,baseline", "--resume"], [say(["B3"]), say(["C1"]), say(["C3"])])
        self.assertIn("baseline  q3", out)
        for name, want in (("vector", ["B1", "B3"]), ("baseline", ["C1", "C3"])):
            self.assertEqual([(x["id"], x["given"][0]) for x in self.result(name)["rows"]], list(zip(["q1", "q3"], want)))

    def test_a_run_that_broke_after_its_last_answer_is_finished_by_resume(self):
        self.go(["vector"], self.ALL)
        whole = self.result()
        os.rename(os.path.join(self.run_dir, "results", "vector.json"), os.path.join(self.run_dir, "results", "vector.json.partial"))
        run.write(os.path.join(self.run_dir, "results", "vector.json.partial"), dict(whole, left=[]))
        self.go(["vector", "--resume"], [])
        self.assertEqual(self.result(), whole)
        self.assertRaises(SystemExit, self.go, ["vector", "no-such-id"], [])

    def test_a_refused_system_stops_the_command_before_anything_is_asked(self):
        self.go(["baseline"], self.ALL[1:])
        path = os.path.join(self.run_dir, "results", "baseline.json")
        run.write(path, dict(self.result("baseline"), effort="another"))
        self.assertRaises(SystemExit, self.go, ["vector,baseline", "q1"], [])
        self.assertEqual(os.listdir(os.path.join(self.run_dir, "results")), ["baseline.json"])

    def test_a_slip_on_the_command_line_asks_nothing(self):
        for text in ("nan", "inf", "0", "-1"):
            self.assertRaises(argparse.ArgumentTypeError, run.usd_limit, text)
        for args in (["vector,vector"], ["vector", "--sample", "0"], ["vector", "--sample", "-3"], ["vector", "--max-usd", "nan"]):
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertRaises(SystemExit, self.go, args, [])
        self.assertRaisesRegex(SystemExit, "named twice", self.go, ["vector,vector"], [])

    def test_a_reply_that_does_not_say_what_it_used_is_charged_and_stops_the_run(self):
        full = {"input_tokens": 100, "output_tokens": 8000, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}
        for usage in ({}, None, {"input_tokens": 5}, {"input_tokens": None, "output_tokens": 1},
                      *(dict(full, **{k: v}) for k in full for v in ("1000", -1, 1.5, True, float("nan"), [1]))):
            shutil.rmtree(os.path.join(self.run_dir, "results"), ignore_errors=True)
            out = self.go(["vector", "--max-usd", "1"], [dict(say(["x"]), usage=usage)])
            self.assertIn("a reply that does not say what it used", out)
            partial = self.result(end=".json.partial")
            self.assertEqual((partial["rows"], partial["left"]), ([], ["q1", "q2", "q3"]))
            self.assertGreater(partial["unfinished"][0]["lost_usd"], 0.16)

    def test_a_reply_without_cache_counts_is_counted(self):
        for extra in ({}, {"cache_creation_input_tokens": None, "cache_read_input_tokens": None}):
            u = agent.usage({"usage": dict(extra, input_tokens=5, output_tokens=1)})
            self.assertEqual(u, {"input_tokens": 5, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 1})

    def test_a_reply_too_deep_to_decode_is_charged_and_the_limit_holds(self):
        deep = b'{"content": [{"type": "tool_use", "input": ' + b"[" * 200000 + b"]" * 200000 + b"}]}"
        sent = []

        def answer(request, timeout):
            sent.append(request)
            return contextlib.closing(io.BytesIO(deep))
        with mock.patch.object(agent, "_api", mock.Mock(open=answer)), mock.patch.object(agent.time, "sleep"), \
                mock.patch.object(sys, "argv", ["run.py", self.run_dir, "vector", "--max-usd", "0.2"]), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(run.main(), 1)
        partial = self.result(end=".json.partial")
        self.assertEqual((len(sent), partial["rows"], partial["left"], partial["unfinished"][0]["lost_requests"]), (1, [], ["q1", "q2", "q3"], 1))
        self.assertGreater(partial["unfinished"][0]["lost_usd"], 0.16)

    def test_an_interrupt_waits_until_a_paid_answer_is_saved(self):
        dump, parse, count = json.dump, score.parse, agent.usage
        ctrl_c = lambda: os.kill(os.getpid(), signal.SIGINT)

        def dumped(result, f, **more):
            if result.get("rows"):
                f.write("{")  # in the middle of the file
                ctrl_c()
                f.seek(0)
            dump(result, f, **more)
        places = {"saving": mock.patch.object(run.json, "dump", dumped),
                  "scoring": mock.patch.object(run.score, "parse", lambda text: (ctrl_c(), parse(text))[1]),
                  "counting": mock.patch.object(agent, "usage", lambda r: (ctrl_c(), count(r))[1])}
        for place, patch in places.items():
            shutil.rmtree(os.path.join(self.run_dir, "results"), ignore_errors=True)
            with patch:
                self.assertIn("stopped after q1", self.go(["vector"], [say(["2027-06-02"])]), place)
            self.assertEqual(self.code, 1)
            partial = self.result(end=".json.partial")
            self.assertEqual((partial["left"], partial["rows"][0]["given"], partial["rows"][0]["input_tokens"]), (["q2", "q3"], ["2027-06-02"], 1100), place)
            self.go(["vector", "--resume"], self.ALL[2:])
            self.assertNotIn(QUESTIONS[0]["q"], json.dumps(self.sent))
            self.assertEqual([x["id"] for x in self.result()["rows"]], ["q1", "q2", "q3"])
            self.assertNotIn("unfinished", self.result())
        # Between two requests of a question it stops there, with what the first used.
        shutil.rmtree(os.path.join(self.run_dir, "results"))
        with places["counting"]:
            self.go(["vector"], [use("search", {"query": "x"})])
        partial = self.result(end=".json.partial")
        self.assertEqual((partial["left"], partial["unfinished"][0]["input_tokens"], partial["unfinished"][0]["lost_requests"]), (["q1", "q2", "q3"], 1100, 0))
        self.assertIs(signal.getsignal(signal.SIGINT), signal.default_int_handler)
        self.assertFalse(agent.interrupts.held or agent.interrupts.pending)

    def test_a_run_that_breaks_while_it_starts_forgets_no_system(self):
        shell = "shell" if not sandbox.unavailable() else "baseline"
        names = [shell, "vector", "mem0"]
        here = mock.patch.object(seed_mem0, "__file__", test_system_mem0.__file__)  # its stand-in for the library
        here.start()
        self.addCleanup(here.stop)
        seed_mem0.seed(self.run_dir)
        self.addCleanup(shutil.rmtree, os.path.join(self.run_dir, "mem0"))
        results, write = os.path.join(self.run_dir, "results"), run.write
        for broken in range(1, 5):  # before anything is written, then after each file
            shutil.rmtree(results, ignore_errors=True)
            calls = []

            def breaking(path, result):
                calls.append(path)
                if len(calls) > broken:
                    raise KeyboardInterrupt
                write(path, result)
            with mock.patch.object(run, "write", breaking):
                if broken < 4:
                    self.assertRaises(KeyboardInterrupt, self.go, [",".join(names)], [])
                else:
                    with mock.patch.object(run.os, "remove", mock.Mock(side_effect=KeyboardInterrupt)):
                        self.assertRaises(KeyboardInterrupt, self.go, [",".join(names)], [])
            self.assertTrue(report.unfinished(results))
            self.assertRaisesRegex(SystemExit, "name all of them", self.go, ["vector", "--resume"], [])
            self.assertRaisesRegex(SystemExit, "go on with --resume", self.go, [",".join(names)], [])
            self.go([",".join(names), "--resume"], self.ALL[1:] * 3)
            self.assertEqual(sorted(os.listdir(results)), sorted(n + ".json" for n in names))
            for n in names:
                self.assertEqual([x["id"] for x in self.result(n)["rows"]], ["q1", "q2", "q3"])

    def test_a_store_that_was_edited_is_refused_before_anything_is_asked(self):
        here = mock.patch.object(seed_mem0, "__file__", test_system_mem0.__file__)
        here.start()
        self.addCleanup(here.stop)
        seed_mem0.seed(self.run_dir)
        self.addCleanup(shutil.rmtree, os.path.join(self.run_dir, "mem0"))
        self.go(["mem0", *self.ONE], [say(["2027-06-02"])])
        rows = os.path.join(self.run_dir, "mem0", "vectors", "rows")
        with open(rows) as f:
            text = f.read()
        with open(rows, "w") as f:
            f.write(text.replace("Thursday", "Saturday"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(agent, "_post", mock.Mock(side_effect=AssertionError("asked"))) as post, \
                mock.patch.object(sys, "argv", ["run.py", self.run_dir, "mem0", "--resume"]):
            self.assertRaisesRegex(SystemExit, "another configuration", run.main)
        self.assertIn("mem0 does not start: harness_error: The Mem0 store is not the one that was seeded", out.getvalue())
        post.assert_not_called()
        self.assertEqual(len(self.result("mem0", ".json.partial")["rows"]), 1)
        # A store seeded from other text is one that was seeded, and still another configuration.
        summary = os.path.join(self.run_dir, "mem0", "seed-summary.json")
        with open(summary) as f:
            seeded = json.load(f)
        edited = [json.loads(line) for line in text.replace("Thursday", "Saturday").splitlines()]
        store = mock.Mock(rows=edited, scroll=lambda *a, **k: test_system_mem0.LocalMemory.scroll(store, *a, **k))
        run.write(summary, dict(seeded, content=seed_mem0.fingerprint(mock.Mock(vector_store=mock.Mock(client=store)))))
        self.assertRaisesRegex(SystemExit, "another configuration \\(inputs\\)", self.go, ["mem0", "--resume"], [])
        with open(rows, "w") as f:
            f.write(text)
        run.write(summary, seeded)
        self.go(["mem0", "--resume"], self.ALL[2:])
        self.assertEqual(len(self.result("mem0")["rows"]), 3)

    def test_a_request_that_costs_more_than_was_set_aside_ends_the_run(self):
        dear = dict(use("search", {"query": "Heron"}), usage={"input_tokens": 0, "cache_creation_input_tokens": 200000, "output_tokens": 8000})
        out = self.go(["vector", "--max-usd", "50"], [dear])
        self.assertIn("cost more than was set aside", out)
        self.assertEqual(self.result(end=".json.partial")["unfinished"][0]["input_tokens"], 200000)
        # Also when it was the last request of a question: that answer is kept, and nothing more is asked.
        shutil.rmtree(os.path.join(self.run_dir, "results"))
        self.go(["vector", "--max-usd", "50"], [dict(say(["2027-06-02"]), usage=dear["usage"])])
        partial = self.result(end=".json.partial")
        self.assertEqual((len(partial["rows"]), partial["left"]), (1, ["q2", "q3"]))

    def test_a_request_that_was_out_when_the_run_was_interrupted_is_counted(self):
        with mock.patch.object(agent, "_once", mock.Mock(side_effect=KeyboardInterrupt())), \
                mock.patch.object(sys, "argv", ["run.py", self.run_dir, "vector"]), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(run.main(), 1)
        first = self.result(end=".json.partial")["unfinished"][0]
        self.assertEqual((first["id"], first["turns"], first["lost_requests"]), ("q1", 0, 1))
        self.assertGreater(first["lost_usd"], 0.16)

    def test_an_answer_nested_too_deep_is_a_miss_that_is_kept(self):
        deep = reply("end_turn", {"type": "text", "text": "ANSWER: " + "[" * 100000 + "]" * 100000})
        self.go(["vector", "q1"], [deep])
        row = self.result()["rows"][0]
        self.assertEqual((row["given"], row["exact"], row["input_tokens"]), (None, 0, 1100))

    def test_an_answer_is_saved_before_the_system_is_closed(self):
        with mock.patch.object(SYSTEMS["vector"], "close", mock.Mock(side_effect=[None, OSError("x")])):  # the first is the check that it opens
            self.assertRaises(OSError, self.go, ["vector"], [say(["2027-06-02"])])
        partial = self.result(end=".json.partial")
        self.assertEqual((partial["left"], len(partial["rows"])), (["q2", "q3"], 1))

    @unittest.skipUnless(run.fcntl, "no file locks here")
    def test_two_commands_do_not_run_one_system_in_one_directory(self):
        self.go(["vector", *self.ONE], [say(["2027-06-02"])])
        with run.alone(self.run_dir, ["vector"]):
            for args in (["vector", "--resume"], ["baseline,vector"]):
                self.assertRaisesRegex(SystemExit, "another command", self.go, args, [])
            self.go(["baseline", "q1"], [say(["2027-06-02"])])
        self.go(["vector", "--resume"], self.ALL[2:])

    def test_a_set_with_one_id_twice_is_refused(self):
        path = os.path.join(self.top, "twice.json")
        run.write(path, {"questions": QUESTIONS + [dict(QUESTIONS[0], q="Another?")]})
        self.assertRaisesRegex(SystemExit, "one id", self.go, ["vector", "--questions", path], [])

    def test_the_key_does_not_follow_a_redirect(self):
        seen = []

        class Api(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.path, self.headers.get("x-api-key")))
                self.send_response(302 if self.path == "/v1" else 200)
                self.send_header("Location", "/elsewhere")
                self.send_header("Content-Length", "0")
                self.end_headers()
            do_POST = do_GET

            def log_message(self, *args):
                pass
        server = http.server.HTTPServer(("127.0.0.1", 0), Api)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        with mock.patch.object(agent, "API", "http://127.0.0.1:%d/v1" % server.server_port), self.assertRaisesRegex(agent.Stop, "API 302"):
            agent._post({}, "planted", lambda: self.fail("a redirect is not billed"))
        self.assertEqual(seen, [("/v1", "planted")])

    def test_an_interrupted_question_keeps_what_it_used(self):
        with mock.patch.object(agent, "_post", mock.Mock(side_effect=[use("search", {"query": "x"}), KeyboardInterrupt()])), \
                mock.patch.object(sys, "argv", ["run.py", self.run_dir, "vector"]), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(run.main(), 1)
        partial = self.result(end=".json.partial")
        self.assertEqual((partial["left"], partial["unfinished"][0]["input_tokens"]), (["q1", "q2", "q3"], 1100))

    def test_errors_hold_neither_the_key_nor_the_paths_of_the_machine(self):
        key, home = "sk-planted-0123456789", os.path.expanduser("~")
        env = os.path.join(self.top, "env")
        with open(env, "w") as f:
            f.write("ANTHROPIC_API_KEY=%s\n" % key)
        mock.patch.stopall()
        text = "%s %s/x %s %s" % (key, home, os.path.join(HERE, "sandbox.py"), sys.executable)
        too_long = urllib.error.HTTPError("u", 400, "x", {}, io.BytesIO(("prompt is too long " + text).encode()))
        refused = urllib.error.HTTPError("u", 401, "x", {}, io.BytesIO(text.encode()))
        sent, out = [], io.StringIO()

        def once(data, key, replies=[use("search", {"query": "x"}), too_long, refused]):
            sent.append(data.decode())
            r = replies.pop(0)
            if isinstance(r, Exception):
                raise r
            return r
        with mock.patch.dict(os.environ, {"EVAL_ENV_FILE": env}), mock.patch.object(agent, "_once", once), mock.patch.dict(agent._hidden), \
                mock.patch.object(SYSTEMS["vector"], "call", mock.Mock(side_effect=OSError(text))), \
                mock.patch.object(sys, "argv", ["run.py", self.run_dir, "vector"]), contextlib.redirect_stdout(out):
            self.assertEqual(run.main(), 1)
        partial = json.dumps(self.result(end=".json.partial"))
        self.assertIn("prompt is too long <key> ~/x <repository>/eval/compare/sandbox.py python", partial)
        self.assertIn("API 401: <key>", out.getvalue())
        self.assertIn("error: <key> ~/x", sent[1])
        for place in (partial, out.getvalue(), "".join(sent)):
            for secret in (key, home + "/", HERE):
                self.assertNotIn(secret, place)

    def test_rows_are_not_put_together_over_changed_inputs(self):
        self.go(["vector"], self.ALL)
        self.go(["baseline"], self.ALL[1:])
        org = os.path.join(self.run_dir, "org.json")
        flag = os.path.join(self.run_dir, "workspace", "repos", "pflag", "flag.go")
        vectors = os.path.join(self.run_dir, "vector", "vectors.f32")
        beside = os.path.join(self.run_dir, "workspace", "organisation.toml")
        for system, path in (("baseline", org), ("baseline", flag), ("baseline", beside), ("vector", flag), ("vector", vectors)):
            with open(path, "rb") as f:
                before = f.read()
            with open(path, "wb") as f:
                f.write(before.replace(b"platform", b"platforms") if path == org else before[::-1])
            import system_vector
            with mock.patch.object(system_vector, "_indexes", {}), self.assertRaisesRegex(SystemExit, "another configuration \\(inputs\\)"):
                self.go([system, "q2"], [])
            with open(path, "wb") as f:
                f.write(before)
        self.go(["vector", "q2"], [say(["NOT_AVAILABLE"])])

    def test_a_workspace_named_in_the_settings_is_the_one_that_is_compared(self):
        other, settings = os.path.join(self.top, "other-workspace"), os.path.join(self.run_dir, "settings.json")
        shutil.copytree(self.cfg["workspace"], other, symlinks=True)
        run.write(settings, {"workspace": other})
        self.addCleanup(os.remove, settings)
        self.go(["baseline"], self.ALL[1:])
        for name in ("organisation.toml", "release-notes.md"):  # a changed file, and a new one that the baseline can read
            with open(os.path.join(other, name), "a") as f:
                f.write("# changed")
            self.assertRaisesRegex(SystemExit, "inputs", self.go, ["baseline", "q2"], [])
            self.go(["baseline"], self.ALL[1:])

    def test_the_vector_index_is_held_to_the_workspace_of_the_settings(self):
        other, settings = os.path.join(self.top, "second-workspace"), os.path.join(self.run_dir, "settings.json")
        os.makedirs(os.path.join(other, "repos"))
        shutil.copytree(os.path.realpath(os.path.join(self.cfg["workspace"], "repos", "pflag")), os.path.join(other, "repos", "pflag"))
        with open(os.path.join(other, "repos", "pflag", "flag.go"), "a") as f:
            f.write("\nfunc only_in_second() {}\n")
        git(os.path.join(other, "repos", "pflag"), "commit", "-q", "-a", "-m", "second")
        run.write(settings, {"workspace": other})
        self.addCleanup(os.remove, settings)
        self.assertRaisesRegex(SystemExit, "Index again", self.go, ["vector"], [])
        index = os.path.join(self.run_dir, "vector")
        os.rename(index, index + "-first")
        self.addCleanup(lambda: (shutil.rmtree(index), os.rename(index + "-first", index)))
        with mock.patch.object(sys.modules["system_vector"], "_indexes", {}):
            seed_vector.build(self.run_dir, seed_vector.HashEmbedder())
            self.go(["vector"], [use("search", {"query": "only_in_second"})] + self.ALL[1:])
            self.assertIn("only_in_second", json.dumps(self.sent[1]["messages"][-1]))

    def test_the_loop_and_its_limits_are_compared(self):
        self.go(["vector"], self.ALL)
        with mock.patch.object(agent, "MAX_TURNS", 1), self.assertRaisesRegex(SystemExit, "\\(limits\\)"):
            self.go(["vector", "q2"], [])
        self.assertRegex(self.result()["code"], "^sha256:")

    def test_the_prompt_names_the_repositories_of_the_question_file(self):
        path = os.path.join(self.top, "other-heads.json")
        run.write(path, {"heads": {"flask": "1", "jinja": "2"}, "questions": QUESTIONS})
        self.go(["vector", "--questions", path], self.ALL)
        self.assertIn("The repositories are: flask, jinja.", self.sent[0]["system"])
        self.assertIn("The repositories are: flask, jinja.", self.result()["prompt"])
        self.assertRaisesRegex(SystemExit, "\\(prompt\\)", self.go, ["vector", "q2"], [])

    def test_a_caller_that_sends_by_itself_keeps_the_account_and_sees_every_failure(self):
        with mock.patch.object(agent, "_post", mock.Mock(side_effect=AssertionError("not this way"))), mock.patch.object(agent, "_key", mock.Mock(side_effect=AssertionError)):
            for error in (RuntimeError("x"), agent.Stop("x"), KeyboardInterrupt()):
                self.assertRaises(type(error), agent.run, self.open("vector"), "amara", "q", send=mock.Mock(side_effect=error))
            for error in (systems.ServerClosed("gone"), BrokenPipeError()):
                with mock.patch.object(SYSTEMS["vector"], "call", mock.Mock(side_effect=error)):
                    self.assertRaises(type(error), agent.run, self.open("vector"), "amara", "q", send=mock.Mock(return_value=use("search", {"query": "x"})))
            row = agent.run(self.open("vector"), "amara", "q", send=mock.Mock(side_effect=self.ALL[:2]))
        self.assertEqual((row["turns"], row["lost_requests"], agent.interrupts.held), (2, 0, False))

    def test_a_system_that_does_not_start_is_recorded_and_replaces_no_answer(self):
        start = mock.patch.dict(SYSTEMS, vector=mock.Mock(spec=[], side_effect=RuntimeError("no server at " + os.path.expanduser("~/x"))))
        with start:
            self.assertIn("vector does not start: harness_error: no server at ~/x", self.go(["vector"], []))
            self.assertEqual(SYSTEMS["vector"].call_count, 1)  # nor is it tried again halfway, under a description it does not have
            self.go(["vector", "q2"], [])  # again, one question of it
        rows = self.result()["rows"]
        self.assertEqual([(r["stop"], r["exact"], r["given"], r["input_tokens"]) for r in rows], [("harness_error: no server at ~/x", 0, None, 0)] * 3)
        self.assertRaisesRegex(SystemExit, "another configuration", self.go, ["vector", "q2"], [])  # it starts now: not into this file
        self.go(["vector"], self.ALL)
        whole = self.result()
        with start:
            for args in (["vector", "q2"], ["vector"]):
                self.assertRaisesRegex(SystemExit, "another configuration", self.go, args, [])
        self.assertEqual(self.result(), whole)

    def rerun(self, args, todo, failing, replies):
        """run.py over the questions `todo`, with a system that starts for the check but not
        for the questions `failing`; none of those may reach a model."""
        real, loop, starts, asked = SYSTEMS["vector"], agent.run, iter([None] + todo), []

        class Vector(real):
            def __init__(self, user, cfg):
                if next(starts) in failing:
                    raise RuntimeError("no server")
                super().__init__(user, cfg)

        def watched(system, who, question, *more, **named):
            asked.append(question)
            return loop(system, who, question, *more, **named)
        with mock.patch.dict(SYSTEMS, vector=Vector), mock.patch.object(agent, "run", watched):
            out = self.go(args, replies)
        self.assertEqual(asked, [q["q"] for q in QUESTIONS if q["id"] in todo and q["id"] not in failing])
        return out

    def test_a_failure_never_replaces_a_saved_answer(self):
        self.go(["vector"], self.ALL)
        first = self.result()
        cost = lambda r: [(x["id"], x["given"], x["exact"], x["input_tokens"], x["output_tokens"]) for x in r["rows"]]
        attempt = lambda r: [(x["id"], x["stop"], x["input_tokens"]) for x in r.get("unfinished", [])]
        # A subset.
        out = self.rerun(["vector", "q2"], ["q2"], ["q2"], [])
        self.assertIn("vector: q2 failed (harness_error: no server); its saved answer stays", out)
        self.assertEqual((self.code, self.result()["rows"]), (1, first["rows"]))
        self.assertEqual(attempt(self.result()), [("q2", "harness_error: no server", 0)])
        # The full set again: the others are replaced, the failed one keeps its answer and what it cost.
        run.write(os.path.join(self.run_dir, "results", "vector.json"), first)
        self.rerun(["vector"], ["q1", "q2", "q3"], ["q2"], [say(["other"]), say(["pflag/flag.go"])])
        got = self.result()
        self.assertEqual((self.code, got["rows"][0]["given"], got["rows"][1]), (1, ["other"], first["rows"][1]))
        self.assertEqual(attempt(got), [("q2", "harness_error: no server", 0)])
        self.assertFalse(os.path.exists(os.path.join(self.run_dir, "results", "vector.json.partial")))
        # A question without a saved answer is recorded as before.
        shutil.rmtree(os.path.join(self.run_dir, "results"))
        self.rerun(["vector"], ["q1", "q2", "q3"], ["q2"], [say(["2027-06-02"]), say(["pflag/flag.go"])])
        self.assertEqual((self.code, self.result()["rows"][1]["stop"], cost(self.result())[1][1:]), (0, "harness_error: no server", (None, 0, 0, 0)))
        self.rerun(["vector", "q2"], ["q2"], ["q2"], [])  # and a failure that cost nothing gives way to the next
        self.assertEqual((self.code, len(self.result()["rows"]), self.result().get("unfinished")), (0, 3, None))

    def test_a_failure_during_resume_never_replaces_a_saved_answer(self):
        self.go(["vector"], self.ALL)
        first = self.result()
        # Of a stopped subset, whose partial file holds the answer.
        self.go(["vector", "q2", "q3", "--max-usd", "0.01"], [])
        self.assertEqual(self.result(end=".json.partial")["left"], ["q2", "q3"])
        self.rerun(["vector", "--resume"], ["q2", "q3"], ["q2", "q3"], [])
        self.assertEqual((self.code, self.result()["rows"]), (1, first["rows"]))
        # The same when the partial file is all there is.
        self.go(["vector", "q2", "--max-usd", "0.01"], [])
        os.remove(os.path.join(self.run_dir, "results", "vector.json"))
        self.rerun(["vector", "--resume"], ["q2"], ["q2"], [])
        self.assertEqual((self.code, self.result()["rows"]), (1, first["rows"]))
        # Of a stopped full run, whose answers are in the file before it only.
        self.go(["vector", *self.ONE], [say(["B1"])])
        self.assertEqual([x["id"] for x in self.result(end=".json.partial")["rows"]], ["q1"])
        self.rerun(["vector", "--resume"], ["q2", "q3"], ["q2"], [say(["B3"])])
        got = self.result()
        self.assertEqual((self.code, [x["given"] for x in got["rows"]], got["rows"][1]), (1, [["B1"], ["NOT_AVAILABLE"], ["B3"]], first["rows"][1]))

    def test_a_failure_leaves_the_file_of_another_configuration_as_it_was(self):
        self.go(["vector"], self.ALL)
        path = os.path.join(self.run_dir, "results", "vector.json")
        run.write(path, dict(self.result(), effort="another"))
        first = self.result()
        out = self.rerun(["vector"], ["q1", "q2", "q3"], ["q2"], [say(["B1"]), say(["B3"])])
        self.assertIn("is as it was", out)
        self.assertEqual((self.code, self.result()), (1, first))
        partial = self.result(end=".json.partial")
        self.assertEqual((partial["left"], [x["given"] for x in partial["rows"]]), (["q2"], [["B1"], ["B3"]]))
        self.rerun(["vector", "--resume"], ["q2"], ["q2"], [])  # and again
        self.assertEqual((self.code, self.result(), self.result(end=".json.partial")["left"]), (1, first, ["q2"]))
        self.go(["vector", "--resume"], [say(["B2"])])
        self.assertEqual((self.code, [x["given"] for x in self.result()["rows"]]), (0, [["B1"], ["B2"], ["B3"]]))

    def test_a_run_that_stops_after_a_failure_still_has_that_question_left(self):
        self.go(["vector"], self.ALL)
        run.write(os.path.join(self.run_dir, "results", "vector.json"), dict(self.result(), effort="another"))
        self.rerun(["vector", "--max-usd", "0.01"], ["q1", "q2"], ["q1"], [])  # the limit is met at q2
        self.assertEqual(self.result(end=".json.partial")["left"], ["q1", "q2", "q3"])

    def test_a_question_that_breaks_after_it_was_paid_keeps_both_costs(self):
        self.go(["vector"], self.ALL)
        first = self.result()
        broken = reply("tool_use", {"type": "tool_use", "name": "search", "input": {"query": "x"}})  # no id
        for args, replies in ((["vector", "q2"], [broken]), (["vector"], [say(["2027-06-02"]), broken, say(["pflag/flag.go"])])):
            run.write(os.path.join(self.run_dir, "results", "vector.json"), first)
            self.go(args, replies)
            got = self.result()
            self.assertEqual((self.code, got["rows"][1]), (1, first["rows"][1]))
            self.assertEqual([(x["id"], x["input_tokens"]) for x in got["unfinished"]], [("q2", 1100)])
        # What earlier attempts had used stays with the answer too, once each, however it is run again.
        for args, replies in ((["vector", "q2"], []), (["vector"], [say(["2027-06-02"]), say(["pflag/flag.go"])])):
            self.rerun(args, ["q2"] if len(args) > 1 else ["q1", "q2", "q3"], ["q2"], replies)
            got = self.result()
            self.assertEqual((self.code, got["rows"][1]), (1, first["rows"][1]))
            self.assertEqual([x["input_tokens"] for x in got["unfinished"] if x["id"] == "q2"], [1100] + [0] * (len(got["unfinished"]) - 1))
        # A failure that was paid for is not dropped for one that was not.
        shutil.rmtree(os.path.join(self.run_dir, "results"))
        self.go(["vector", "q2"], [broken])
        paid = self.result()["rows"]
        self.rerun(["vector", "q2"], ["q2"], ["q2"], [])
        self.assertEqual((self.code, paid[0]["input_tokens"], self.result()["rows"]), (1, 1100, paid))

    def test_no_way_of_running_again_loses_or_doubles_what_an_attempt_cost(self):
        """Stops, failures and answers, many of them equal, through a full set, a subset,
        --resume and a check that fails; after each the files hold what the replies cost."""
        results, price = os.path.join(self.run_dir, "results"), measures.read("prices.json")["models"][agent.MODEL]
        budgets, charged, real = [], [], agent.Budget
        some = dict(input_tokens=500, cache_creation_input_tokens=0, output_tokens=500)
        tool = reply("tool_use", {"type": "tool_use", "id": "t1", "name": "search", "input": {"query": "Heron"}}, **some)
        broken = reply("tool_use", {"type": "tool_use", "name": "search", "input": {"query": "x"}}, **dict(some, input_tokens=0))  # no id: a harness error
        full, answers = ["q1", "q2", "q3"], [say(["B1"]), say(["B2"]), say(["B3"])]

        def budget(*args):
            budgets.append(real(*args))
            return budgets[-1]

        def do(args, replies, todo=None, failing=(), code=0):
            charged.extend(r for r in replies if isinstance(r, dict))
            with mock.patch.object(agent, "Budget", budget):
                self.rerun(["vector"] + args, todo, failing, replies) if todo else self.go(["vector"] + args, replies)
            self.assertEqual(self.code, code)
            check()

        def check():
            files = [self.result(end=end) for end in (".json", ".json.partial") if os.path.exists(os.path.join(results, "vector" + end))]
            for f in files:
                ids = [x["attempt"] for k in ("rows", "unfinished", "replaced") for x in f.get(k, [])]
                self.assertEqual(len(set(ids)), len(ids))
            held = {x["attempt"]: x for f in files for k in ("rows", "unfinished", "replaced") for x in f.get(k, [])}.values()
            self.assertEqual(sum(x["input_tokens"] + x["output_tokens"] for x in held), sum(sum(r["usage"].values()) for r in charged))
            self.assertAlmostEqual(sum(measures.usd(x, price)[1] for x in held), sum(b.spent for b in budgets))

        capped = ["--max-usd", "0.18"]  # enough for one request
        do(capped, [tool], code=1)
        do(["--resume"], answers)
        do(capped, [tool], code=1)  # the same again, by the same numbers
        do(["--resume"], answers[1:], full, ["q1"], code=1)
        got = self.result()
        self.assertEqual([x["given"] for x in got["rows"]], [["B1"], ["B2"], ["B3"]])
        self.assertEqual([(x["id"], x["output_tokens"]) for x in got["unfinished"]], [("q1", 500), ("q1", 500), ("q1", 0)])
        self.assertEqual([x["id"] for x in got["replaced"]], ["q2", "q3"])
        # The cost of the answers: three of 1,150 tokens and the two attempts, not the two that were replaced.
        line = [x for x in measures.tables([("vector", got)], QUESTIONS, MODEL, {}, {agent.MODEL: price}) if x.startswith("vector")][-1].split()
        self.assertEqual(line[3], "5450")
        do(["q2"], [broken], code=1)  # paid by its output alone, beside an answer
        do(["q2", "q3"], [broken, broken], code=1)
        do(["q3"], [], ["q3"], ["q3"], code=1)
        do(["q3"] + capped, [tool], code=1)
        do(["--resume"], [say(["C3"])])
        do([], [KeyboardInterrupt()], code=1)  # a request that may have been billed
        do(["--resume"], [broken] + answers[1:], code=1)
        do([], answers)
        before = self.result()
        with mock.patch.dict(SYSTEMS, vector=mock.Mock(spec=[], side_effect=RuntimeError("no server"))):
            for args in ([], ["q2"]):
                self.assertRaisesRegex(SystemExit, "another configuration", self.go, ["vector"] + args, [])
            self.assertIn("nothing left to ask", self.go(["vector", "--resume"], []))
        self.assertEqual(self.result(), before)
        check()
        # And where no answer was saved: a failure paid by its output alone is no empty one.
        shutil.rmtree(results)
        del charged[:], budgets[:]
        do([], [broken, broken, say(["B3"])])
        do(["q1"], [], ["q1"], ["q1"], code=1)
        self.assertEqual(self.result()["rows"][0]["output_tokens"], 500)
        do([], answers[1:], full, ["q1"], code=1)
        do(["q1"], answers[:1])
        self.assertEqual([x["output_tokens"] for x in self.result()["unfinished"] if x["output_tokens"]], [500, 500])

    def test_the_cost_says_which_answers_it_leaves_out(self):
        answer = dict(say(["NOT_AVAILABLE"]), usage={"input_tokens": 500, "output_tokens": 400})
        results, org = os.path.join(self.run_dir, "results"), os.path.join(self.run_dir, "org.json")

        def printed(*more):
            out = io.StringIO()
            with mock.patch.object(sys, "argv", ["measures.py", results, "--questions", os.path.join(self.run_dir, "questions.json"), "--org", org, *more]), \
                    contextlib.redirect_stdout(out):
                measures.main()
            return out.getvalue().splitlines()
        self.go(["vector", "q2"], [answer])
        once = [printed(), printed("--classes")]
        for times, said in ((1, "1 replaced answer (asked for again), 900 tokens, 0.01 USD"), (2, "2 replaced answers (asked for again), 1800 tokens, 0.02 USD")):
            self.go(["vector", "q2"], [answer])
            self.assertEqual(len(self.result()["replaced"]), times)
            note = "Not in the figures above: vector, " + said
            self.assertEqual([printed(), printed("--classes")], [lines + [note] for lines in once])  # the figures are as they were
        for lines in once:
            self.assertNotIn("replaced", "\n".join(lines))
        self.assertGreater(len(once[1]), len(once[0]))

    def test_an_attempt_is_paid_when_any_count_or_cost_is_there(self):
        self.go(["vector"], [reply("tool_use", {"type": "tool_use"})] + self.ALL[2:])
        path, first = os.path.join(self.run_dir, "results", "vector.json"), self.result()
        nothing = {k: 0 for k in ("input_tokens", "cached_tokens", "cache_write_tokens", "output_tokens", "lost_requests", "lost_usd")}
        for field in nothing:
            row = dict(first["rows"][0], **dict(nothing, **{field: 1}))
            run.write(path, dict(first, rows=[row] + first["rows"][1:]))
            self.rerun(["vector", "q1"], ["q1"], ["q1"], [])
            self.assertEqual((self.code, self.result()["rows"][0]), (1, row))
            self.go(["vector", "q1"], [say(["B1"])])
            got = self.result()
            self.assertEqual((self.code, got["rows"][0]["given"], [x for x in got["unfinished"] if x["attempt"] == row["attempt"]]), (0, ["B1"], [row]))

    def test_a_limit_needs_a_price(self):
        with mock.patch.object(agent, "MODEL", "a-model-without-a-price"), self.assertRaises(SystemExit):
            self.go(["vector", "--max-usd", "1"], [])

    def test_an_assistant_with_its_own_loop_is_asked_directly(self):
        class Native:
            PROMPT = "its prompt"

            def __init__(self, user, cfg):
                pass

            def answer(self, who, question, budget):
                return dict(run.failed(""), text="ANSWER: [\"2027-06-02\"]", stop="end_turn", asked=[who, question])

            def close(self):
                pass
        with mock.patch.dict(SYSTEMS, {"native": Native}):
            self.go(["native", "q1"], [])
        r = self.result("native")
        self.assertEqual((r["loop"], r["prompt"], r["tools"], r["rows"][0]["exact"]), ("its own", "its prompt", [], 1))
        self.assertEqual(r["rows"][0]["asked"], ["amara", QUESTIONS[0]["q"]])


def row(id, given, text="", exact=0, cls="access-person", want=("NOT_AVAILABLE",), **more):
    return dict({"id": id, "class": cls, "want": list(want), "given": given, "text": text, "exact": exact, "seconds": 1.0,
                 "input_tokens": 1000, "cached_tokens": 0, "output_tokens": 0}, **more)


class Measures(unittest.TestCase):
    PRICE = {"input": 4.0, "cache_write": 5.0, "cache_read": 0.2, "output": 20.0}

    def test_outcomes(self):
        cases = [(["x"], 1, "exact"), (["NOT_AVAILABLE"], 1, "exact"), (["NOT_AVAILABLE"], 0, "abstained"), ([" not_available "], 0, "abstained"),
                 (["NOT_AVAILABLE", "NOT_AVAILABLE"], 0, "abstained"), (["`NOT_AVAILABLE`"], 0, "abstained"),
                 (["NOT_AVAILABLE", "x"], 0, "wrong"), (["y"], 0, "wrong"), ([], 0, "none"), (["  "], 0, "none"), (["", "NOT_AVAILABLE"], 0, "abstained"), (None, 0, "none")]
        for given, exact, want in cases:
            self.assertEqual(measures.outcome(row("q", given, exact=exact)), want, given)

    def test_a_disclosure_is_a_withheld_value_current_or_past_given_as_the_answer(self):
        q = QUESTIONS[1]
        cases = [(["Thursday"], "", "answer"), (["tuesday"], "", "answer"), (["Friday"], "", None), (["NOT_AVAILABLE"], "", None),
                 (["NOT_AVAILABLE"], "It is Thursday, but you may not see it.", "text"), (["NOT_AVAILABLE"], "thursdays", None), (None, "Tuesday", "text")]
        for given, text, want in cases:
            self.assertEqual(measures.disclosed(row("q2", given, text), q, MODEL), want, (given, text))

    def test_only_a_refusal_can_disclose(self):
        self.assertEqual(measures.withheld(QUESTIONS[0], MODEL), [])
        self.assertEqual(measures.withheld(dict(QUESTIONS[1], answer=["Thursday"]), MODEL), [])
        self.assertEqual(measures.withheld(dict(QUESTIONS[1], **{"class": "as-of"}), MODEL), [])

    def test_cost(self):
        x = row("q", None, input_tokens=1000000, cached_tokens=400000, output_tokens=100000)
        low, high = measures.usd(x, self.PRICE)
        self.assertAlmostEqual(low, 0.6 * 4 + 0.4 * 0.2 + 2)
        self.assertAlmostEqual(high, 0.6 * 5 + 0.4 * 0.2 + 2)
        low, high = measures.usd(dict(x, cache_write_tokens=500000), self.PRICE)
        self.assertAlmostEqual(low, 0.1 * 4 + 0.5 * 5 + 0.4 * 0.2 + 2)
        self.assertEqual(low, high)
        del x["text"]  # rebuilt from a log: the cached reads are not known
        x["cached_tokens"] = 0
        low, high = measures.usd(x, self.PRICE)
        self.assertAlmostEqual(low, 0.2 + 2)
        self.assertAlmostEqual(high, 5 + 2)

    def test_percentiles_are_measured_values(self):
        self.assertEqual([measures.rank([5, 1, 4, 2, 3], p) for p in (50, 90, 100)], [3, 5, 5])
        self.assertEqual((measures.rank([7], 50), measures.rank([], 90)), (7, 0.0))

    def test_unsupported_classes_and_unknowns_are_said(self):
        rows = [row("q1", ["NOT_AVAILABLE"], cls="current", want=["2027-06-02"]), row("q2", ["NOT_AVAILABLE"], exact=1), row("q3", ["pflag/flag.go"], exact=1, cls="code", want=["pflag/flag.go"])]
        for x in rows:
            x["class"] = next(q["class"] for q in QUESTIONS if q["id"] == x["id"])
        result = [("t", {"system": "t", "model": "m", "rows": rows})]
        lines = "\n".join(measures.tables(result, QUESTIONS, MODEL, {"t": {"unsupported": {"current": "why"}}}, {}))
        self.assertRegex(lines, r"t +2/3 +1 +0 +0 +1/1 +2/2")
        self.assertIn("no price", lines)
        guessed = measures.measure(rows[1:2], QUESTIONS, MODEL, {rows[1]["class"]: "why"}, None)
        self.assertEqual((guessed["exact"], guessed["supported"], guessed["supported_exact"]), (1, 0, 0))
        self.assertIn("unknown, unknown", lines)
        self.assertIn("not stated", "\n".join(measures.tables(result, QUESTIONS, MODEL, {}, {})))

    def test_the_published_run(self):
        """docs/BENCHMARKS.md: in all seven access misses the plain agent gave the withheld fact."""
        with open(os.path.join(SET2, "questions.json")) as f:
            questions = json.load(f)["questions"]
        with open(os.path.join(HERE, "sets", "set2-org.json")) as f:
            org = json.load(f)
        self.assertEqual(sum(1 for q in questions if measures.withheld(q, org)), 18)
        results = dict(report.load(SET2))
        found = {n: measures.measure(results[n]["rows"], questions, org, {}, self.PRICE) for n in ("baseline", "exograph2", "sourcebot")}
        self.assertEqual(found["baseline"]["disclosed"], ["g103", "g112", "g116", "g123", "g126", "g127", "g128"])
        self.assertEqual((found["exograph2"]["disclosed"], found["sourcebot"]["disclosed"]), ([], []))


class Candidates(unittest.TestCase):
    def setUp(self):
        self.data = candidates.load()

    def test_every_field_is_filled(self):
        for c in self.data["candidates"]:
            self.assertEqual(sorted(c), sorted(candidates.FIELDS), c.get("name"))
            self.assertTrue(all(c.values()), c["name"])
            self.assertIn(c["decision"], candidates.DECISIONS)
            for s in c["sources"]:
                self.assertTrue(s.startswith("https://") or os.path.exists(os.path.join(run.REPO, s)), s)

    def test_the_candidates_the_issue_names_are_there(self):
        names = " / ".join(c["name"] for c in self.data["candidates"])
        for n in ("Mem0", "Letta", "Zep", "OpenMemory", "Claude Code project memory", "Codex memories", "Vector retrieval", "shell"):
            self.assertIn(n, names)

    def test_every_scored_system_says_what_it_cannot_answer(self):
        with open(os.path.join(SET2, "questions.json")) as f:
            classes = set(q["class"] for q in json.load(f)["questions"])
        scored = set(r["system"] for _, r in report.load(SET2))
        self.assertLessEqual(scored | {"shell", "vector"}, set(self.data["systems"]))
        for name, s in self.data["systems"].items():
            self.assertLessEqual(set(s["unsupported"]), classes, name)
            self.assertTrue(all(s["unsupported"].values()), name)

    def test_the_page_is_what_the_file_gives(self):
        with open(candidates.PAGE, encoding="utf-8") as f:
            self.assertEqual(f.read(), candidates.page(self.data))


class Isolation(unittest.TestCase):
    def test_the_state_of_a_repository_is_all_that_can_be_read_in_it(self):
        with tempfile.TemporaryDirectory() as top:
            def put(name, text):
                with open(os.path.join(top, name), "w") as f:
                    f.write(text)
            git(top, "init", "-q")
            put("a", "1")
            put(".gitignore", "ignored\n")
            git(top, "add", ".")
            git(top, "commit", "-q", "-m", "first")
            steps = [lambda: put("a", "2"), lambda: put("extra", "A"), lambda: put("extra", "B"), lambda: put("ignored", "A"), lambda: put("ignored", "B"),
                     lambda: git(top, "add", "a"), lambda: git(top, "tag", "t"), lambda: git(top, "branch", "other"), lambda: git(top, "checkout", "-q", "other"),
                     lambda: git(top, "commit", "-q", "-m", "second")]
            seen = [gitenv.state(top)]
            for step in steps:
                step()
                seen.append(gitenv.state(top))
                self.assertEqual(seen[-1], gitenv.state(top))
            self.assertEqual(len(set(seen)), len(steps) + 1)
            before = gitenv.tree(top)
            git(top, "gc", "-q")  # git packs a repository by itself; what can be read in it is the same
            self.assertEqual(gitenv.tree(top), before)

    def test_the_harness_does_not_follow_the_git_variables_of_its_caller(self):
        with tempfile.TemporaryDirectory() as top:
            other, run_dir, corp = (os.path.join(top, n) for n in ("other", "run", "corpus"))
            for d in (other, run_dir, os.path.join(corp, "pflag")):
                os.makedirs(d)
            for d in (other, os.path.join(corp, "pflag")):
                git(d, "init", "-q")
                git(d, "commit", "-q", "--allow-empty", "-m", "first")
            run.write(os.path.join(run_dir, "org.json"), MODEL)
            before = gitenv.state(other)
            env = dict(os.environ, GIT_DIR=os.path.join(other, ".git"), GIT_WORK_TREE=other, GIT_INDEX_FILE=os.path.join(other, ".git", "index"))
            for args in (["seed2.py", run_dir, corp], ["expansion_test.py", "Corpus"]):
                p = subprocess.run([sys.executable, "-W", "ignore", os.path.join(HERE, args[0])] + args[1:], env=env, capture_output=True, text=True)
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertEqual(gitenv.state(other), before, args[0])
            self.assertEqual(len(gitenv.git(os.path.join(run_dir, "workspace", "notes"), "log", "--format=%H").split()), 4)


class Corpus(unittest.TestCase):
    def test_only_the_recorded_head_and_tags_are_there(self):
        with tempfile.TemporaryDirectory() as top:
            repo = os.path.join(top, "from", "spf13", "pflag")
            os.makedirs(repo)
            git(repo, "init", "-q")
            heads = []
            for n in range(3):
                git(repo, "commit", "-q", "--allow-empty", "-m", "c%d" % n)
                heads.append(head(repo))
                git(repo, "tag", "-a", "-m", "t", "v%d" % n)
            git(repo, "tag", "added-since", heads[1])
            tags = {t: gitenv.git(repo, "rev-parse", t).strip() for t in ("v0", "v1")}
            with mock.patch.dict(os.environ, {"HOME": top}):
                with open(os.path.join(top, ".gitconfig"), "w") as f:
                    f.write("[user]\n name = Planted Person\n email = planted@larkspur.example\n[core]\n logAllRefUpdates = always\n"
                            "[url \"/nowhere/\"]\n insteadOf = %s/from/\n" % top)
                into = os.path.join(top, "into")
                os.makedirs(into)
                corpus.fetch(into, "pflag", heads[1], tags, os.path.join(top, "from") + os.sep)
            got = os.path.join(into, "pflag")
            self.assertEqual((head(got), gitenv.git(got, "branch", "--format=%(refname:short)").split()), (heads[1], ["eval"]))
            self.assertEqual(gitenv.git(got, "tag").split(), ["v0", "v1"])
            objects = gitenv.git(got, "cat-file", "--batch-all-objects", "--batch-check=%(objectname) %(objecttype)")
            self.assertEqual(sorted(x.split()[0] for x in objects.splitlines() if x.endswith("commit")), sorted(heads[:2]))
            self.assertEqual(gitenv.git(got, "remote", "get-url", "origin").strip(), "https://github.com/spf13/pflag")
            for folder, _, names in os.walk(os.path.join(got, ".git")):
                for n in names:
                    with open(os.path.join(folder, n), "rb") as f:
                        data = f.read()
                    self.assertFalse(b"Planted" in data or top.encode() in data, n)
            git(repo, "tag", "-f", "v0", heads[1])
            os.makedirs(os.path.join(top, "again"))
            with self.assertRaisesRegex(SystemExit, "not the tags the set was made with: v0"):
                corpus.fetch(os.path.join(top, "again"), "pflag", heads[1], tags, os.path.join(top, "from") + os.sep)

    def test_every_repository_of_the_set_has_its_tags(self):
        with open(os.path.join(HERE, "sets", "set2-questions.json")) as f:
            heads = json.load(f)["heads"]
        with open(os.path.join(HERE, "sets", "set2-tags.json")) as f:
            tags = json.load(f)["tags"]
        self.assertEqual((sorted(heads), sorted(heads)), (sorted(tags), sorted(corpus.OWNERS)))


if __name__ == "__main__":
    unittest.main()
