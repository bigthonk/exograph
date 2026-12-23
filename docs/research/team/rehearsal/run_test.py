"""Check the rehearsal's own tools, and that the rehearsal fails when a step goes wrong.

    python3 docs/research/team/rehearsal/run_test.py

The first class needs only git. The second runs the whole rehearsal several times, each
with one step done wrongly, and needs an Exograph binary: the one named by
EXOGRAPH_BINARY, else rattle/rust/target/debug/exograph of this checkout. Without one
those tests are skipped, and say so.
"""

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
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

    def test_a_count_is_judged_by_the_writes_made_before_it(self):
        def made(day, vault="team/harbour"):
            return {"for": "person:tomas", "vault": vault, "day": day}

        # Tomas wrote before midnight, the count was taken, and he wrote again after it.
        before = [made("monday")]
        self.assertEqual(list(run.write_days(before, "person:tomas")), [1])
        self.assertEqual(list(run.write_days(before + [made("tuesday")], "person:tomas")), [2])
        # A write across midnight may be on either day; one in a removed vault is on none.
        self.assertEqual(list(run.write_days(before + [made(None)], "person:tomas")), [1, 2])
        self.assertEqual(list(run.write_days(before + [made("tuesday", "person/tomas")],
                                             "person:tomas", removed=("person/tomas",))), [1])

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

    def test_a_tree_names_every_file_but_what_is_skipped(self):
        skip = ("credentials", "index", ".lock")
        log = os.path.join("vaults", "org", ".exograph", "writes", "x.jsonl")
        note, head = (os.path.join("vaults", "org", name)
                      for name in ("note.md", os.path.join(".git", "HEAD")))
        self.assertEqual(sorted(run.tree(self.root, skip)), ["exograph.toml", log, head, note])
        self.assertEqual(sorted(run.tree(self.root, skip, git=False)),
                         ["exograph.toml", log, note])
        def other_mode(path):
            os.chmod(path, stat.S_IMODE(os.stat(path).st_mode) ^ 0o100)

        for path, change in ((note, lambda path: put(path, "another note\n")),
                             (note, other_mode),
                             (head, lambda path: put(path, "another ref\n")),
                             (head, os.remove)):
            before = run.tree(self.root, skip)
            change(os.path.join(self.root, path))
            self.assertNotEqual(run.tree(self.root, skip), before, path)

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
        self.assertEqual(run.commits(vault), [("exograph: writes", []), (
            "exograph: writes", ["aaaaaaaaaaaa.1", "aaaaaaaaaaaa.2"])])

    def test_a_hosted_commit_counts_its_writes_in_its_subject(self):
        vault = os.path.join(self.work, "vault")
        subprocess.run(["git", "init", "--quiet", vault], check=True)

        def commit(number, message):
            put(os.path.join(vault, f"{number}.md"), "x\n")
            subprocess.run(["git", "-C", vault, "add", "-A"], check=True)
            subprocess.run(["git", "-C", vault, "-c", "user.name=t", "-c", "user.email=t@t",
                            "commit", "--quiet", "-m", message], check=True)

        commit(1, "exograph: 1 write\n\nExograph-Write: aaaaaaaaaaaa.1")
        commit(2, "exograph: 2 writes\n\nExograph-Write: aaaaaaaaaaaa.2\n"
                  "Exograph-Write: bbbbbbbbbbbb.1")
        run.hosted_commits(vault, "a vault")
        commit(3, "exograph: 2 writes\n\nExograph-Write: aaaaaaaaaaaa.3")
        with self.assertRaisesRegex(run.Failed, "the subject of a commit of a vault: expected "
                                                "'exograph: 1 write', got 'exograph: 2 writes'"):
            run.hosted_commits(vault, "a vault")

    def test_a_server_that_never_names_its_address_is_not_waited_for(self):
        # One closes its standard error and stays; one keeps it open and says nothing;
        # one dies and leaves a child of its own holding the pipe open.
        child = ("import subprocess, sys; "
                 "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)'])")
        for code, patience in (("import os, time; os.close(2); time.sleep(600)", 60),
                               ("import time; time.sleep(600)", 1), (child, 1)):
            started = time.monotonic()
            with mock.patch.object(subprocess, "Popen", wraps=subprocess.Popen) as started_as:
                with self.assertRaisesRegex(run.Failed, "the server named no address"):
                    run.Server(None, [sys.executable, "-c", code], patience)
            self.assertLess(time.monotonic() - started, 15)
            self.assertEqual(started_as.call_count, 1)

    def test_expect_and_eventually(self):
        run.expect(1, 1, "one")
        with self.assertRaisesRegex(run.Failed, "the answer: expected 1, got 2"):
            run.expect(2, 1, "the answer")
        seen = iter([None, [], "now"])
        self.assertEqual(run.eventually(lambda: next(seen), "third time"), "now")
        with self.assertRaisesRegex(run.Failed, "never: not within 0 s"):
            run.eventually(lambda: None, "never", seconds=0)

        def slow():
            time.sleep(0.3)
            return "found, and too late"

        with self.assertRaisesRegex(run.Failed, "late: not within 0.1 s"):
            run.eventually(slow, "late", seconds=0.1)

    def test_holds_can_be_kept_to_the_files_of_one_name(self):
        put(os.path.join(self.root, "index", "events-v1.sqlite"), "a search for herons\n")
        self.assertEqual(run.holds(os.path.join(self.root, "index"), ["herons", "derived"],
                                   named="events-v1"), {"herons"})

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
                         ["readiness"] * 3 + ["membership"] * 6 + ["handoff"] * 3
                         + ["departure"] * 4 + ["recovery"] * 6 + ["measures"] * 3)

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

    def damaged_restore(self, damage):
        restore = run.restore

        def lossy(backup, destination):
            restore(backup, destination)
            damage(os.path.join(destination, "vaults", "team", "harbour"))

        with mock.patch.object(run, "restore", lossy):
            with self.assertRaisesRegex(run.Failed, "the files of the restored root"):
                self.rehearse()

    def test_a_restore_that_loses_the_vaults_history_and_keeps_its_notes(self):
        self.damaged_restore(lambda vault: run.git(vault, "update-ref", "-d", "HEAD"))

    def test_a_restore_that_changes_a_files_mode(self):
        def other_mode(vault):
            note = os.path.join(vault, *run.RELEASE.split("/"))
            os.chmod(note, stat.S_IMODE(os.stat(note).st_mode) ^ 0o040)

        self.damaged_restore(other_mode)

    def test_a_credential_list_that_shows_a_token(self):
        ran, issue, issued = run.Host.run, run.Host.issue, []

        def noted(host, *chain, check=True):
            credential = issue(host, *chain, check=check)
            issued.extend([credential["token"]] if credential else [])
            return credential

        def leaky(host, *args, check=True):
            done = ran(host, *args, check=check)
            if args[:2] == ("credential", "list") and issued:
                listed = run.json.loads(done.stdout)
                listed[0]["secret"] = issued[0]
                done.stdout = run.json.dumps(listed)
            return done

        with mock.patch.object(run.Host, "run", leaky), \
                mock.patch.object(run.Host, "issue", noted):
            with self.assertRaisesRegex(run.Failed, "and any token in it"):
                self.rehearse()

    def test_a_removal_that_is_written_down_only_after_it_is_done(self):
        # The host dies between taking the vault out and writing it down: the record
        # never gets the line, and the older backup comes back whole.
        move = shutil.move

        def interrupted(source, destination):
            moved = move(source, destination)
            record = os.path.join(os.path.dirname(destination), "removals.txt")
            if os.path.isfile(record):
                os.remove(record)
            return moved

        with mock.patch.object(run.shutil, "move", interrupted):
            with self.assertRaisesRegex(run.Failed, "once the removal is done again"):
                self.rehearse()

    def test_a_report_that_cannot_be_written_is_a_failure_and_not_a_pass(self):
        with tempfile.TemporaryDirectory() as work, mock.patch("sys.stderr") as stderr, \
                mock.patch("sys.stdout") as stdout:
            self.assertEqual(run.main(["--binary", BINARY, "--report",
                                       os.path.join(work, "no", "such", "folder.json")]), 1)
        said = "".join(call.args[0] for call in stderr.write.call_args_list)
        self.assertIn("FAIL  report: FileNotFoundError", said)
        self.assertNotIn("PASS", "".join(call.args[0] for call in stdout.write.call_args_list))

    def test_a_failure_that_is_no_check_is_reported_as_a_failure_too(self):
        def hangs(self, tool, args):
            raise TimeoutError("timed out")

        with tempfile.TemporaryDirectory() as work, mock.patch("sys.stderr") as stderr, \
                mock.patch.object(run.Client, "call", hangs):
            self.assertEqual(run.main(["--binary", BINARY, "--keep",
                                       os.path.join(work, "run")]), 1)
        said = "".join(call.args[0] for call in stderr.write.call_args_list)
        self.assertIn("FAIL  readiness: TimeoutError: timed out", said)

    def test_a_count_that_sees_a_day_too_many(self):
        use = run.measure.use

        def generous(*args, **kwargs):
            result = use(*args, **kwargs)
            for row in result["rows"]:
                row["write_days"] += 1
            return result

        with mock.patch.object(run.measure, "use", generous):
            with self.assertRaisesRegex(run.Failed, "the days with a write for person:mina"):
                self.rehearse()

    def test_a_restore_of_an_older_backup_that_is_not_reconciled(self):
        with mock.patch.object(run.Rehearsal, "reconcile", lambda self, host: None):
            with self.assertRaisesRegex(run.Failed, "once the removal is done again"):
                self.rehearse()

    def test_a_server_that_commits_too_late(self):
        with mock.patch.object(run, "COMMIT_WITHIN", 0), \
                mock.patch.object(run, "committed_writes", lambda vault: []):
            with self.assertRaisesRegex(run.Failed, "a commit of the team's first write: not "
                                                    "within 0 s"):
                self.rehearse()

    def test_a_count_that_takes_private_writes_for_shared_ones(self):
        with mock.patch.object(run.measure, "is_shared", lambda vault: True):
            with self.assertRaisesRegex(run.Failed, "the counts of use before the stop"):
                self.rehearse()


if __name__ == "__main__":
    unittest.main()
