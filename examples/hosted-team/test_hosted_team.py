#!/usr/bin/env python3
"""Checks the example: that it passes, that it fails when something is wrong, that a root which
exists is never changed, and that what README.md says of the server is so.

    python3 examples/hosted-team/test_hosted_team.py      # needs the release build in rattle/rust

EXOGRAPH_BINARY names another binary.
"""
import contextlib
import http.client
import io
import json
import os
import shlex
import stat
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest import mock

import bootstrap
import run as example
from run import DANA, FOR_DANA, LINES, OMAR, ONE, TEAM, TWO, Hosted, Session

BINARY = os.path.abspath(os.environ.get("EXOGRAPH_BINARY", bootstrap.BINARY))
SCRIPT = os.path.join(bootstrap.HERE, "bootstrap.py")
with open(os.path.join(bootstrap.HERE, "README.md"), encoding="utf-8") as f:
    README = f.read()
with open(bootstrap.SAMPLE, "rb") as f:
    SAMPLE = f.read()


class Folder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = os.path.realpath(tmp.name)
        self.root = os.path.join(self.folder, "shared")

    def file(self, name, text):
        path = os.path.join(self.folder, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path


class Bootstrap(Folder):
    def start(self, *args, root=None):
        """Runs the script: whether it went well, and all it said."""
        done = subprocess.run([sys.executable, SCRIPT, "--binary", BINARY, "--root", root or self.root, *args],
                              capture_output=True, text=True, timeout=120)
        self.assertNotIn("Traceback", done.stderr)
        return done.returncode == 0, done.stdout + done.stderr

    def everything(self):
        """The folder with every file's bytes, mode and time of change, links as links."""
        found = {}
        for folder, folders, names in os.walk(self.folder):
            for path in [folder] + [os.path.join(folder, name) for name in folders + names]:
                st = os.lstat(path)
                data = os.readlink(path) if os.path.islink(path) else b""
                if stat.S_ISREG(st.st_mode):
                    with open(path, "rb") as f:
                        data = f.read()
                found[path] = st.st_mode, st.st_mtime_ns, st.st_ino, data
        return found

    def refused(self, why, *args, root=None):
        before = self.everything()
        ok, said = self.start(*args, root=root)
        self.assertFalse(ok, said)
        self.assertIn(why, said)
        self.assertEqual(self.everything(), before)

    def test_a_new_root_is_private_and_a_second_run_changes_nothing(self):
        ok, said = self.start()
        self.assertTrue(ok, said)
        self.assertTrue(said.startswith("made "), said)
        self.assertIn("\n```text\n%s```\n" % said.replace(self.root, "shared"), README)
        self.assertEqual(os.listdir(self.root), ["exograph.toml"])
        path = os.path.join(self.root, "exograph.toml")
        self.assertEqual([os.stat(p).st_mode & 0o777 for p in (self.root, path)], [0o700, 0o600])
        with open(path, "rb") as f:
            self.assertEqual(f.read(), SAMPLE)
        before = self.everything()
        ok, again = self.start()
        self.assertTrue(ok, again)
        self.assertEqual(again, said.replace("made ", "kept ", 1))
        self.assertEqual(self.everything(), before)

    def test_an_empty_private_folder_is_used(self):
        os.mkdir(self.root, 0o700)
        ok, said = self.start()
        self.assertTrue(ok and said.startswith("made "), said)

    def test_a_config_of_ones_own_and_an_edited_root(self):
        mine = self.file("mine.toml", 'schema = 2\norganisation = "acme"\n[people.kim]\n'
                                      '[agents.kims]\nowner = "person:kim"\n[agents.orphan]\nowner = "person:gone"\n')
        ok, said = self.start("--config", mine)
        self.assertTrue(ok and said.startswith("made "), said)
        self.assertRegex(said, r"(?m)^  person:kim > agent:kims +agent/kims, \+org, \+person/kim$")
        self.assertRegex(said, r"(?m)^  agent:orphan +refused: .*suspended")
        self.assertNotIn("person:kim > agent:orphan", said)
        before = self.everything()
        ok, said = self.start()                 # the sample is not what this root was made from
        self.assertTrue(ok and said.startswith("kept "), said)
        self.assertIn("which differs from", said)
        self.assertEqual(self.everything(), before)

    def test_folders_that_are_not_a_root(self):
        os.mkdir(self.root, 0o755)
        os.chmod(self.root, 0o755)
        self.refused("open to other accounts (mode 755)")
        os.chmod(self.root, 0o700)
        with open(os.path.join(self.root, "thesis.txt"), "w") as f:
            f.write("mine")
        self.refused("has files but no exograph.toml")
        self.refused("is not a folder", root=os.path.join(self.root, "thesis.txt"))

    def test_a_link_is_refused(self):
        os.mkdir(os.path.join(self.folder, "elsewhere"), 0o700)
        os.symlink("elsewhere", self.root)
        self.refused("is not a folder")
        self.refused("is not a folder", root=self.root + "/")

    def test_schema_1_is_refused(self):
        old = self.file("old.toml", 'schema = 1\nprincipal = "kim"\n')
        self.refused("schema = 1 was withdrawn", "--config", old)
        os.mkdir(self.root, 0o700)
        os.rename(old, os.path.join(self.root, "exograph.toml"))
        self.refused("schema = 1 was withdrawn")

    def test_a_program_that_is_not_exograph(self):
        self.refused("did not answer as exograph does", "--binary", "/bin/true")
        self.refused("/bin/false ended with status 1", "--binary", "/bin/false")

    def test_a_config_the_binary_refuses(self):
        bad = self.file("bad.toml", 'schema = 2\norganisation = "acme"\n[agents.stray]\n')
        self.refused("owner", "--config", bad)
        self.assertFalse(os.path.exists(self.root))

    def test_a_root_that_exists_and_cannot_be_used(self):
        self.assertTrue(self.start()[0])
        os.chmod(self.root, 0o750)
        self.refused("open to other accounts (mode 750)")
        os.chmod(self.root, 0o700)
        path = os.path.join(self.root, "exograph.toml")
        with open(path, "a") as f:
            f.write("[people.dana]\n")          # a second table of one name
        self.refused("config")
        os.rename(path, os.path.join(self.folder, "aside"))
        os.symlink("../aside", path)
        self.refused("is not a regular file")

    def test_a_credential_that_cannot_be_read(self):
        self.assertTrue(self.start()[0])
        token = example.issue(BINARY, self.root, ONE)
        ok, said = self.start()
        self.assertTrue(ok, said)
        self.assertNotIn("exg_", said)
        name, = os.listdir(os.path.join(self.root, "credentials"))
        self.assertIn(name.removesuffix(".json"), token)
        with open(os.path.join(self.root, "credentials", name), "w") as f:
            f.write("{")
        self.refused("a file under credentials/ cannot be read")

    def test_a_config_that_appears_meanwhile_is_not_replaced(self):
        os.mkdir(self.root, 0o700)
        with open(os.path.join(self.root, "exograph.toml"), "w") as f:
            f.write("theirs")
        with self.assertRaises(FileExistsError):
            bootstrap.make(BINARY, self.root, SAMPLE)
        with open(os.path.join(self.root, "exograph.toml")) as f:
            self.assertEqual(f.read(), "theirs")

    def test_a_config_that_cannot_be_written_whole_is_taken_away(self):
        with mock.patch.object(os, "fsync", side_effect=OSError(28, "No space left on device")):
            with self.assertRaises(OSError):
                bootstrap.make(BINARY, self.root, SAMPLE)
        self.assertEqual(os.listdir(self.root), [])

    def test_a_repository_is_named_with_who_reads_it(self):
        ok, said = self.start("--config", self.file("code.toml", SAMPLE.decode() + '\n[[repo]]\nurl = "https://example.test/a/b.git"\n'))
        self.assertTrue(ok, said)
        self.assertIn("repositories:\n  example.test/a/b, which every caller above reads in full\n", said)


class Broken(Folder):
    """One thing is wrong at a time, and the run must name it."""

    def play(self):
        return "\n".join(example.run(BINARY, self.root, lambda _: None))

    def with_sample(self, old, new):
        self.assertIn(old, SAMPLE.decode())
        path = self.file("changed.toml", SAMPLE.decode().replace(old, new))
        with mock.patch.object(bootstrap, "SAMPLE", path):
            return self.play()

    def test_an_agent_without_a_ceiling_sees_the_private_note(self):
        found = self.with_sample('ceiling = ["org", "team"]\n', "")
        self.assertRegex(found, r"(?m)^person:dana > agent:reviewer was given what it must not see: .*dana's own")
        self.assertIn("person:dana > agent:reviewer: the vaults it may read: got", found)

    def test_an_agent_that_is_not_in_the_team(self):
        with mock.patch.object(example, "WAIT", 1):     # the line never comes
            found = self.with_sample('[agents.builder-one]\nowner = "team:engineering"\nteams = ["engineering"]\n',
                                     '[agents.builder-one]\nowner = "team:engineering"\n')
        self.assertIn("the design: not written: ", found)

    def test_a_colleague_who_is_let_into_the_team(self):
        with mock.patch.object(example, "COLLEAGUE", '\n[people.omar]\nteams = ["engineering"]\n'):
            found = self.play()
        self.assertRegex(found, "(?m)^person:omar was given what it must not see: .*the design")
        self.assertIn("person:omar: a write to team/engineering: got 'written', expected 'refused'", found)

    def test_a_sample_with_a_repository(self):
        with mock.patch.object(bootstrap, "ask", self.asked):
            found = self.play()
        self.assertIn("the repositories: got [{'id': 'one'}], expected []", found)

    @staticmethod
    def asked(binary, *args, real=bootstrap.ask):
        """`repo list` with a repository, so that no test asks the network for one."""
        body, said = real(binary, *args)
        return ({"repos": [{"id": "one"}]}, said) if args[:2] == ("repo", "list") else (body, said)

    def test_two_agents_with_one_credential(self):
        real = example.issue
        with mock.patch.object(example, "issue", lambda b, r, chain: real(b, r, ONE if chain == TWO else chain)):
            found = self.play()
        self.assertIn("agent:builder-two: who it is: got ['agent:builder-one']", found)
        self.assertRegex(found, "(?m)^the change: its author: got .*'agent:builder-one'")

    def test_a_bootstrap_that_writes_to_a_config_that_is_there(self):
        real = bootstrap.bootstrap

        def rewrite(binary, root, config):
            made = real(binary, root, config)
            if not made:
                with open(os.path.join(root, "exograph.toml"), "a") as f:
                    f.write("# checked\n")
            return made
        with mock.patch.object(bootstrap, "bootstrap", rewrite):
            found = self.play()
        for what in ("the second bootstrap", "a bootstrap beside the server", "a bootstrap of the used root"):
            self.assertIn("what %s changed: got ['exograph.toml'], expected []" % what, found)

    def test_a_bootstrap_that_touches_a_used_root(self):
        real = bootstrap.bootstrap
        for part in ("credentials", "vaults/person/dana/notes"):
            with self.subTest(part), tempfile.TemporaryDirectory() as folder:
                self.root = os.path.join(folder, "shared")

                def drop(binary, root, config):
                    made = real(binary, root, config)
                    if os.path.isdir(os.path.join(root, part)):
                        with open(os.path.join(root, part, "new"), "w"):
                            pass
                    return made
                with mock.patch.object(bootstrap, "bootstrap", drop):
                    self.assertIn("what a bootstrap beside the server changed: got ['%s/new']" % part, self.play())

    def test_a_token_left_in_the_root(self):
        real = example.issue

        def issue(binary, root, chain):
            token = real(binary, root, chain)
            with open(os.path.join(root, "tokens.txt"), "a") as f:
                f.write(token)
            return token
        with mock.patch.object(example, "issue", issue):
            self.assertIn("files that hold a token: got ['tokens.txt'], expected []", self.play())

    def answering(self, change):
        """What the run finds when `change` may alter an answer: the session, tool, arguments,
        whether the call went well, and the body."""
        real = Session.ask

        def ask(session, tool, **args):
            ok, body = real(session, tool, **args)
            return change(session, tool, args, ok, body)
        with mock.patch.object(Session, "ask", ask):
            return self.play()

    def test_a_private_line_in_a_detailed_search(self):
        def change(session, tool, args, ok, body):
            if tool == "search" and ok and args["verbosity"] == "detailed":
                body = dict(body, extra=LINES["omar's own"][4])
            return ok, body
        found = self.answering(change)
        for chain in (DANA, ONE, TWO, FOR_DANA):
            self.assertRegex(found, "(?m)^%s was given what it must not see: omar's own$" % chain)

    def test_a_private_place_in_a_concise_search(self):
        def change(session, tool, args, ok, body):
            if tool == "search" and ok and args["verbosity"] == "concise":
                body = dict(body, hits=body["hits"] + [{"loc": {"vault": "person/omar", "note": "notes/budget.md"}}])
            return ok, body
        self.assertRegex(self.answering(change),
                         "(?m)^agent:builder-one was given what it must not see: notes/budget.md, person/omar$")

    def test_a_line_that_the_concise_search_leaves_out(self):
        change_text = LINES["the change"][4]
        ids = set()

        def change(session, tool, args, ok, body):
            if tool == "search" and ok and args["verbosity"] == "detailed":
                ids.update(hit["loc"].get("line_id") for hit in body["hits"] if change_text in json.dumps(hit))
            if tool == "search" and ok and args["verbosity"] == "concise":
                body = dict(body, hits=[hit for hit in body["hits"] if hit["loc"].get("line_id") not in ids])
            return ok, body
        found = self.answering(change)
        self.assertRegex(found, "(?m)^agent:reviewer: what it is given: ")
        self.assertNotIn("must not see", found)

    def test_a_note_that_is_not_found_by_its_path_alone(self):
        def change(session, tool, args, ok, body):
            if tool == "read" and ok and args.get("vault") is None:
                ok, body = session.call("read", {"note": args["note"], "vault": "team/nobody"})[:2]
            return ok, body
        self.assertRegex(self.answering(change), "(?m)^agent:reviewer: what it is given: ")

    def test_a_refusal_that_admits_the_note(self):
        def change(session, tool, args, ok, body):
            if not ok and args.get("vault") == "person/dana":
                body = {"error": dict(body["error"], message="person/dana is private")}
            return ok, body
        found = self.answering(change)
        self.assertIn("notes/doubts.md in person/dana, told apart from a note that does not exist", found)
        self.assertIn("agent:builder-one: a write to person/dana, told apart from a vault that does not exist", found)


class Works(Folder):
    def test_the_output_in_the_readme(self):
        said = []
        self.assertEqual(example.run(BINARY, self.root, said.append), [])
        text = "\n".join(said)
        self.assertNotIn("exg_", text)
        self.assertIn("\n```text\n%s\n\nPASS\n```\n" % "\n".join(line.rstrip() for line in text.splitlines()), README)

    def test_the_command(self):
        for binary, code, last in ((BINARY, 0, "PASS"), ("/bin/false", 1, None)):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), mock.patch("sys.argv", ["run.py", "--binary", binary]):
                self.assertEqual(example.main(), code)
            if last:
                self.assertEqual(out.getvalue().splitlines()[-1], last)
            else:
                self.assertIn("\nFAIL\nit stopped: ", out.getvalue())

    def test_the_credentials_in_the_readme(self):
        bootstrap.bootstrap(BINARY, self.root, SAMPLE)
        lines = [line for line in README.splitlines() if line.startswith("exograph credential issue --root shared ")]
        for line in lines:
            subprocess.run([BINARY, *shlex.split(line)[1:]], cwd=self.folder, check=True, capture_output=True)
        issued = bootstrap.ask(BINARY, "credential", "list", "--root", self.root)[0]
        self.assertEqual(sorted(" > ".join(one["chain"]) for one in issued),
                         sorted(chain for chain in example.SCOPES if chain != OMAR))

    def test_a_root_that_is_kept(self):
        with contextlib.redirect_stdout(io.StringIO()), mock.patch("sys.argv", ["run.py", "--binary", BINARY, "--keep", self.root]):
            self.assertEqual(example.main(), 0)
        ok, said = Bootstrap.start(self)        # the operator's command, on a root that was used
        self.assertTrue(ok and said.startswith("kept "), said)
        self.assertRegex(said, r"(?m)^  person:omar +\+org, \+person/omar$")

    def test_the_sample(self):
        config = tomllib.loads(SAMPLE.decode())
        self.assertEqual(config["schema"], 2)
        self.assertNotIn("repo", config)
        self.assertEqual({a["owner"] for a in config["agents"].values()}, {"team:engineering"})
        # The optional table, with its comment marks taken off, is one the binary accepts.
        text = SAMPLE.decode().replace("# [[repo]]\n# url", "[[repo]]\nurl")
        bootstrap.make(BINARY, self.root, text.encode())
        self.assertEqual([r["url"] for r in tomllib.loads(text)["repo"]],
                         [r["url"] for r in bootstrap.ask(BINARY, "repo", "list", "--root", self.root)[0]["repos"]])

    def served(self):
        """A server on a root made from the sample, with the colleague who is not in the team."""
        bootstrap.bootstrap(BINARY, self.root, SAMPLE)
        with open(os.path.join(self.root, "exograph.toml"), "a") as f:
            f.write(example.COLLEAGUE)
        server = Hosted(BINARY, self.root)
        self.addCleanup(server.stop)
        return server

    def session(self, server, chain):
        return Session(server.address, example.issue(BINARY, self.root, chain))

    def test_everybody_reads_indexed_code_and_everybody_writes_to_org(self):
        code = os.path.join(self.folder, "code")
        env = dict({k: v for k, v in os.environ.items() if not k.startswith("GIT_")}, GIT_CONFIG_GLOBAL=os.devnull)

        def git(*args):
            subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
                            "-C", self.folder, *args], check=True, capture_output=True, env=env)
        git("init", "-q", code)
        with open(os.path.join(code, "pump.py"), "w") as f:
            f.write("def fill_the_tank():\n    return 40\n")
        git("-C", code, "add", "-A")
        git("-C", code, "commit", "-qm", "Fill the tank")
        bootstrap.bootstrap(BINARY, self.root, SAMPLE)
        subprocess.run([BINARY, "repo", "add", "--root", self.root, "file://" + code, "--id", "example.test/acme/pump"],
                       check=True, capture_output=True)
        subprocess.run([BINARY, "sync", "--root", self.root], check=True, capture_output=True)
        omar = self.session(self.served(), OMAR)
        ok, body = omar.ask("read", repo="example.test/acme/pump", path="pump.py")
        self.assertTrue(ok and "fill_the_tank" in body["text"], body)
        ok, body = example.write(omar, "org", "notices/lunch.md", "Lunch is at noon", None)
        self.assertEqual((ok, body.get("vault")), (True, "org"), body)

    def test_a_token_can_be_exchanged_for_one_that_names_another_agent_last(self):
        server = self.served()
        connection = http.client.HTTPConnection(server.address, timeout=60)
        self.addCleanup(connection.close)
        connection.request("POST", "/credential/exchange", json.dumps({"agent": "reviewer"}),
                           {"Authorization": "Bearer " + example.issue(BINARY, self.root, ONE), "Content-Type": "application/json"})
        answer = connection.getresponse()
        body = json.loads(answer.read())
        self.assertEqual((answer.status, body["chain"]), (200, [ONE, "agent:reviewer"]))
        session = Session(server.address, body["token"])
        ok, body = example.write(session, TEAM, "decisions/queue.md", "Reviewed", None)
        self.assertTrue(ok, body)
        ok, body = session.ask("read", vault=TEAM, note="decisions/queue.md", verbosity="detailed")
        self.assertIn("(by:reviewer@", body["text"])
        self.assertEqual(body["lines"][0]["author"]["chain"], [ONE, "agent:reviewer"])


if __name__ == "__main__":
    unittest.main()
