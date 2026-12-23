"""Check the rehearsal's own tools, and that the rehearsal fails when a step goes wrong.

    python3 docs/research/team/rehearsal/run_test.py

The first class needs only git. The second runs the whole rehearsal several times, each
with one step done wrongly, and needs an Exograph binary: the one named by
EXOGRAPH_BINARY, else rattle/rust/target/debug/exograph of this checkout. Without one
those tests are skipped, and say so.
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import run

REPOSITORY = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                          "..", "..", "..", ".."))
BINARY = os.environ.get("EXOGRAPH_BINARY") or os.path.join(
    REPOSITORY, "rattle", "rust", "target", "debug", "exograph")


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as file:
        file.write(text)


class Tools(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.work = holder.name
        self.root = os.path.join(self.work, "root")
        put(os.path.join(self.root, "exograph.toml"), "schema = 2\n")
        put(os.path.join(self.root, "vaults", "org", "note.md"), "a note\n")
        put(os.path.join(self.root, "vaults", "org", ".exograph", "writes", "x.jsonl"), "{}\n")
        put(os.path.join(self.root, "vaults", "org", ".git", "HEAD"), "ref\n")
        put(os.path.join(self.root, "credentials", "abc.json"), '{"token_sha256": "feed"}\n')
        put(os.path.join(self.root, "index", "catalog.sqlite"), "derived\n")
        put(os.path.join(self.root, ".lock"), "")

    def test_a_config_names_people_agents_and_the_commit_interval(self):
        text = run.config({"mina": ["harbour"], "ivo": []},
                          {"harbour-bot": ("team:harbour", ["harbour"])}, 7)
        self.assertIn('[people.mina]\nteams = ["harbour"]\n', text)
        self.assertIn("[people.ivo]\nteams = []\n", text)
        self.assertIn('[agents.harbour-bot]\nowner = "team:harbour"\nteams = ["harbour"]\n', text)
        self.assertTrue(text.startswith("schema       = 2\n"))
        self.assertTrue(text.endswith("[hosted]\ncommit_seconds = 7\n"))

    def test_a_backup_is_the_config_and_the_vaults_whole(self):
        backup = os.path.join(self.work, "backup")
        run.back_up(self.root, backup)
        self.assertEqual(sorted(os.listdir(backup)), ["exograph.toml", "vaults"])
        for kept in ("note.md", os.path.join(".exograph", "writes", "x.jsonl"),
                     os.path.join(".git", "HEAD")):
            self.assertTrue(os.path.isfile(os.path.join(backup, "vaults", "org", kept)), kept)
        with self.assertRaises(FileExistsError):
            run.back_up(self.root, backup)

    def test_a_restore_leaves_an_existing_destination_alone(self):
        backup, taken = os.path.join(self.work, "backup"), os.path.join(self.work, "taken")
        run.back_up(self.root, backup)
        put(os.path.join(taken, "theirs.txt"), "someone's files\n")
        with self.assertRaises(FileExistsError):
            run.restore(backup, taken)
        self.assertEqual(os.listdir(taken), ["theirs.txt"])
        fresh = os.path.join(self.work, "fresh")
        run.restore(backup, fresh)
        self.assertEqual(run.tree(fresh), run.tree(self.root, skip=("credentials", "index",
                                                                    ".lock")))

    def test_a_tree_names_every_file_but_git_and_what_is_skipped(self):
        self.assertEqual(sorted(run.tree(self.root, skip=("credentials", "index", ".lock"))),
                         ["exograph.toml",
                          os.path.join("vaults", "org", ".exograph", "writes", "x.jsonl"),
                          os.path.join("vaults", "org", "note.md")])
        changed = run.tree(self.root)
        put(os.path.join(self.root, "vaults", "org", "note.md"), "another note\n")
        self.assertNotEqual(run.tree(self.root), changed)

    def test_holds_finds_a_secret_anywhere_git_included(self):
        self.assertEqual(run.holds(self.root, ["feed", "absent"]), {"feed"})
        put(os.path.join(self.root, "vaults", "org", ".git", "objects", "x"), "exg_secret")
        self.assertEqual(run.holds(self.root, ["exg_secret"]), {"exg_secret"})

    def test_committed_writes_are_the_trailers_of_a_vaults_commits(self):
        vault = os.path.join(self.work, "vault")
        os.mkdir(vault)
        self.assertEqual(run.committed_writes(vault), [])
        subprocess.run(["git", "init", "--quiet", vault], check=True)
        self.assertEqual(run.committed_writes(vault), [])
        for number, body in enumerate(("Exograph-Write: aaaaaaaaaaaa.1\n"
                                       "Exograph-Write: aaaaaaaaaaaa.2", "no trailer here"), 1):
            put(os.path.join(vault, f"{number}.md"), "x\n")
            subprocess.run(["git", "-C", vault, "add", "-A"], check=True)
            subprocess.run(["git", "-C", vault, "-c", "user.name=t", "-c", "user.email=t@t",
                            "commit", "--quiet", "-m", f"exograph: writes\n\n{body}"], check=True)
        self.assertEqual(sorted(run.committed_writes(vault)),
                         ["aaaaaaaaaaaa.1", "aaaaaaaaaaaa.2"])

    def test_expect_and_eventually(self):
        run.expect(1, 1, "one")
        with self.assertRaisesRegex(run.Failed, "the answer: expected 1, got 2"):
            run.expect(2, 1, "the answer")
        seen = iter([None, [], "now"])
        self.assertEqual(run.eventually(lambda: next(seen), "third time"), "now")
        with self.assertRaisesRegex(run.Failed, "never: not within 0 s"):
            run.eventually(lambda: None, "never", seconds=0)

    def test_a_missing_binary_and_a_used_folder_are_refused(self):
        with mock.patch("sys.stderr"):
            self.assertEqual(run.main(["--binary", os.path.join(self.work, "none")]), 2)
            if os.path.isfile(BINARY):
                self.assertEqual(run.main(["--binary", BINARY, "--keep", self.root]), 2)


@unittest.skipUnless(os.path.isfile(BINARY), f"no Exograph binary at {BINARY}")
class Controls(unittest.TestCase):
    """The whole rehearsal, and then the same with one step done wrongly each time."""

    def rehearse(self):
        with tempfile.TemporaryDirectory() as work:
            rehearsal = run.Rehearsal(BINARY, work)
            try:
                return rehearsal.run()
            finally:
                rehearsal.close()
                self.assertEqual([server.proc.poll() is None for server in rehearsal.servers],
                                 [False] * len(rehearsal.servers))

    def test_the_rehearsal_passes_as_written(self):
        log = self.rehearse()
        self.assertEqual([stage for stage, _ in log],
                         ["readiness"] * 3 + ["membership"] * 4 + ["handoff"] * 3
                         + ["departure"] * 4 + ["recovery"] * 5 + ["measures"] * 3)

    def test_a_backup_that_takes_the_credentials_along(self):
        def careless(root, backup):
            shutil.copytree(root, backup, symlinks=True, ignore=shutil.ignore_patterns("index"))

        with mock.patch.object(run, "back_up", careless):
            with self.assertRaisesRegex(run.Failed, "what the backup holds"):
                self.rehearse()

    def test_a_backup_made_of_clones(self):
        def clones(root, backup):
            os.mkdir(backup)
            shutil.copy2(os.path.join(root, "exograph.toml"), backup)
            for parent, folders, _ in os.walk(os.path.join(root, "vaults")):
                if ".git" in folders:
                    folders.clear()
                    target = os.path.join(backup, os.path.relpath(parent, root))
                    subprocess.run(["git", "clone", "--quiet", parent, target], check=True)

        with mock.patch.object(run, "back_up", clones):
            with self.assertRaisesRegex(run.Failed, "the files of the restored root"):
                self.rehearse()

    def test_a_departure_that_leaves_the_person_in_the_config(self):
        configure = run.Host.configure

        def forgetful(host, people, agents, commit_seconds=1):
            configure(host, dict(people, mina=["harbour"]), agents, commit_seconds)

        with mock.patch.object(run.Host, "configure", forgetful):
            with self.assertRaisesRegex(run.Failed, "a session Mina had open: expected 401"):
                self.rehearse()

    def test_a_restore_that_drops_the_write_log(self):
        restore = run.restore

        def lossy(backup, destination):
            restore(backup, destination)
            shutil.rmtree(os.path.join(destination, "vaults", "team", "harbour", ".exograph",
                                       "writes"))

        with mock.patch.object(run, "restore", lossy):
            with self.assertRaisesRegex(run.Failed, "the files of the restored root"):
                self.rehearse()

    def test_a_count_that_takes_private_writes_for_shared_ones(self):
        with mock.patch.object(run.measure, "is_shared", lambda vault: True):
            with self.assertRaisesRegex(run.Failed, "the counts of use before the stop"):
                self.rehearse()


if __name__ == "__main__":
    unittest.main()
