#!/usr/bin/env python3
"""Cases of recover.py that need git and no Exograph: what a backup takes and leaves, what
is refused, what verification names, and that a recovery is shown only when measured.

A stand-in for the binary answers `sync` and `call` from the files, so that the measured
path can be made to fail in each of its ways. run.py does the same with a real binary.
"""

import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import recover  # noqa: E402

SESSION = "a" * 12
FAKE = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
args, mode = sys.argv[1:], os.environ.get("FAKE", "")
if args == ["--version"]:
    print("exograph 0.0.0-stand-in")
    sys.exit(0)
root = Path(args[args.index("--root") + 1])
if args[0] == "sync":
    (root / "index").mkdir(exist_ok=True)
    if mode == "scribble":
        (root / "vaults/org/plan.md").write_text("rewritten\n")
    if mode == "stray":
        (root / "credentials").mkdir()
    repo = dict(repo="example.test/a", missing_refs=["HEAD"] if mode == "no-ref" else [],
                cloned=False, fetched=mode == "fetch", error=None, refs=[
                    dict(ref="HEAD" if mode == "ref-name" else "refs/heads/main",
                         new_head="0" * 40 if mode == "head" else os.environ["FAKE_HEAD"])])
    if mode == "no-refs":
        repo["refs"] = []
    if mode == "tag":
        # As the real sync does: the commit that an annotated tag stands for.
        repo["refs"].append(dict(ref="refs/tags/v1", new_head=os.environ["FAKE_HEAD"]))
    if mode == "shape":
        print(json.dumps(dict(ok=True, repos=None, vault=dict(skipped=dict(unreadable=0)))))
        sys.exit(0)
    print(json.dumps(dict(ok=mode != "sync", repos=[] if mode == "no-repo" else [repo],
                          vault=dict(skipped=dict(unreadable=0, oversize=0)))))
    sys.exit(0)
identity, tool, asked = args[args.index("--as") + 1], args[-2], json.loads(args[-1])


def refuse(code):
    print(json.dumps(dict(error=dict(code=code, message="refused"))))
    sys.exit(1)


if tool == "status":
    # What a later day or another build may change, and what the files decide.
    answer = dict(
        server=dict(vaults=["org"] + ["person/" + identity[7:]] * (mode != "reach"),
                    version="2" if mode == "later" else "1"),
        totals=dict(max_lag_seconds=75 if mode == "later" else 0),
        vault=dict(notes=2 if mode == "other" else 1))
elif identity == "person:sam" and asked["vault"] != "org" and mode != "leak":
    refuse("refused" if mode == "refusal" else "not_found")
elif mode == "unindexed" and asked["vault"] == "org":
    refuse("not_found")
elif mode == "internal" and tool == "read":
    refuse("internal")
elif mode == "list" and tool == "links":
    print("[]")
    sys.exit(0)
elif tool == "links":
    answer = dict(edges=[dict(kind="evidence")], more=False)
else:
    text = (root / "vaults" / asked["vault"] / asked["note"]).read_bytes().decode(
        "utf-8", "replace")
    answer = dict(text=text + ("!" if mode == "text" else ""), truncated=mode == "truncated",
                  lines=["a line"] if mode == "lines" else
                  [dict(write_id="w", author=dict(origin="record"))])
print(json.dumps(answer))
'''


def git(folder, *args):
    return subprocess.check_output(
        ["git", "-C", folder, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.test",
         "-c", "init.defaultBranch=main", *args], text=True, stderr=subprocess.DEVNULL).strip()


def author_id(name):
    """The id of a person with no reported client (contract 7.5)."""
    block = (f"exograph-author/2\nkind=human\nchain=person:{name}\nowners=\n"
             "identity_trust=local\nmodel=\nmodel_trust=\nharness=\nharness_trust=\n")
    return hashlib.sha256(block.encode()).hexdigest()[:8]


ALEX = author_id("alex")
LINE = f"- [fact] The oven runs hot. #stated (by:alex@{ALEX} 2026-12-02) (2026-12-02)"
LOG = f"vaults/org/.exograph/writes/2026-12/{SESSION}.jsonl"
RECORD = f"vaults/org/.exograph/authors/{ALEX}.md"


def snapshot(top):
    found = {}
    for folder, names, files in os.walk(top):
        for name in names + files:
            path = Path(folder, name)
            seen = path.lstat()
            found[path.relative_to(top).as_posix()] = (
                seen.st_mode, seen.st_mtime_ns,
                path.read_bytes() if stat.S_ISREG(seen.st_mode) else None)
    return found


class RecoverTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name).resolve()
        self.root, self.backup = self.work / "root", self.work / "backup"
        self.seed()

    def put(self, name, text, root=None):
        path = (root or self.root) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def seed(self):
        """A root with one shared vault and one private one, a mirror, and what a backup
        must leave behind. The source is committed. The note, its author record and its
        log are in no commit, as local Exograph leaves them."""
        self.put("exograph.toml", 'schema = 2\norganisation = "kitchen"\n[people.alex]\n'
                                  '[people.sam]\n[[repo]]\nurl = "git@example.test:a.git"\n')
        org = self.root / "vaults/org"
        self.put("vaults/org/sources/recipe.md", "# Recipe\n")
        git(org, "init", "-q")
        git(org, "add", "-A")
        git(org, "commit", "-qm", "Fixture")
        note = self.put("vaults/org/plan.md", f"# Plan\n\n{LINE}\n")
        self.put(RECORD, f"---\ntype: author\nid: {ALEX}\nkind: human\nactor: person:alex\n"
                         "chain: person:alex\nidentity_trust: local\ncreated: 2026-12-02\n---\n")
        entry = dict(
            v=1, id=f"{SESSION}.1", order=1, time="2026-12-02T10:00:00Z", session=SESSION,
            author=ALEX, vault="org", note="plan.md", before=None,
            after="sha256:" + hashlib.sha256(note.read_bytes()).hexdigest(), lines=[LINE],
            served=dict(code=[], commits=[], notes=[], tools={}))
        self.put(LOG, json.dumps(entry, separators=(",", ":")) + "\n")
        self.put("vaults/person/alex/diary.md", "# Diary\n")
        upstream = self.work / "upstream"
        upstream.mkdir()
        git(upstream, "init", "-q")
        (upstream / "a.py").write_text("x = 1\n")
        git(upstream, "add", "-A")
        git(upstream, "commit", "-qm", "Fixture")
        self.head = git(upstream, "rev-parse", "HEAD")
        mirror = self.root / "mirrors/example.test/a.git"
        mirror.parent.mkdir(parents=True)
        git(self.work, "clone", "-q", "--bare", "--no-local", upstream, mirror)
        self.put("credentials/c0ffee00.json", '{"token_sha256":"synthetic"}\n')
        self.put("index/catalog-v1.sqlite", "derived\n")
        self.put(".lock", "")
        self.put("scratch.txt", "mine\n")

    def binary(self, mode=""):
        path = self.work / "exograph"
        if not path.exists():
            path.write_text(FAKE)
            path.chmod(0o755)
        patch = mock.patch.dict(os.environ, FAKE=mode, FAKE_HEAD=self.head)
        patch.start()
        self.addCleanup(patch.stop)
        return path

    def made(self):
        return recover.backup(self.root, self.backup)["manifest"]

    def refused(self, action, *args, **options):
        with self.assertRaises(recover.Refused) as caught:
            action(*args, **options)
        return str(caught.exception)

    def cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = recover.main([str(arg) for arg in args])
        return code, out.getvalue()

    # -- backup ---------------------------------------------------------------------

    def test_a_backup_takes_the_truth_and_names_what_it_leaves(self):
        before = snapshot(self.root)
        recover.checklist(self.root)
        manifest = self.made()
        recover.status(self.backup, root=self.root)
        self.assertEqual(snapshot(self.root), before, "the root was changed")
        self.assertEqual(sorted(os.listdir(self.backup)), ["manifest.json", "root"])
        self.assertEqual(sorted(os.listdir(self.backup / "root")),
                         ["exograph.toml", "mirrors", "vaults"])
        self.assertEqual(sorted(manifest["excluded"]),
                         [".lock", "credentials", "index", "scratch.txt"])
        self.assertEqual(manifest["excluded"]["credentials"]["entries"], 1)
        self.assertNotIn("c0ffee00", (self.backup / "manifest.json").read_text())
        self.assertEqual(stat.S_IMODE(self.backup.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((self.backup / "manifest.json").stat().st_mode), 0o600)
        for path in (LOG, RECORD, "vaults/org/plan.md", "vaults/org/.git/HEAD",
                     "mirrors/example.test/a.git/HEAD", "vaults/person/alex/diary.md"):
            self.assertEqual(manifest["files"][path]["sha256"],
                             hashlib.sha256((self.root / path).read_bytes()).hexdigest())
        self.assertEqual(manifest["provenance"]["verdict"], "NO LOSS FOUND")

    def test_a_backup_explains_what_git_does_not_hold(self):
        self.put("vaults/org/sources/recipe.md", "# Recipe\n\nChanged.\n")
        self.put("vaults/org/.gitignore", "*.tmp\n")
        self.put("vaults/org/draft.tmp", "ignored\n")
        manifest = self.made()
        org = manifest["git"]["vaults/org/.git"]
        self.assertEqual(org["uncommitted"], dict(notes=1, sources=1, author_records=1,
                                                  write_logs=1, other=1, ignored=1, deleted=0))
        self.assertEqual((org["head"], org["whole"]),
                         (git(self.root / "vaults/org", "rev-parse", "HEAD"), True))
        self.assertEqual(manifest["git"]["mirrors/example.test/a.git"]["head"], self.head)
        # A vault that the owner never made a repository has no history, and is still copied.
        self.assertNotIn("vaults/person/alex/.git", manifest["git"])
        self.assertEqual(recover.checklist(self.root)["without_git"], ["person/alex"])
        self.assertIn("vaults/org/draft.tmp", manifest["files"])

    def test_a_question_git_cannot_answer_is_not_damage(self):
        asked = recover.git

        def no_status(gitdir, *args, **options):
            if args[0] == "status":
                return subprocess.CompletedProcess(args, 128, "", f"fatal: bad index in {gitdir}")
            return asked(gitdir, *args, **options)

        with mock.patch.object(recover, "git", no_status):
            code, said = self.cli("backup", self.root, self.backup)
        self.assertEqual(code, 0)
        self.assertIn("could not be asked of git (fatal: bad index in /vaults/org/.git)", said)
        state = recover.load(self.backup)[0]["git"]["vaults/org/.git"]
        self.assertEqual((state["whole"], state["uncommitted"]), (True, None))
        # The later steps do not ask that question, and find what the manifest has.
        self.assertTrue(recover.verify(self.backup)["ok"])
        self.assertTrue(recover.restore(self.backup, self.work / "dest")["ok"])

    def test_a_backup_is_refused_where_it_could_mislead_or_leak(self):
        self.assertIn("exists", self.refused(recover.backup, self.root, self.work))
        self.assertIn("apart", self.refused(recover.backup, self.root, self.root / "vaults/b"))
        # Inside another root the copy's notes would become that root's.
        other = self.work / "other"
        self.put("exograph.toml", "schema = 2\n", other)
        self.put("vaults/org/theirs.md", "# Theirs\n", other)
        before = snapshot(other)
        self.assertIn(f"inside the root {other}",
                      self.refused(recover.backup, self.root, other / "vaults/org/copy"))
        self.assertEqual(snapshot(other), before)
        config = self.root / "exograph.toml"
        text = config.read_text()
        for change, why in (
                (text.replace("schema = 2", "schema = 1"), "schema 2"),
                (text.replace("git@example.test:a.git", "https://x:hunter2@example.test/a"),
                 "exograph.toml line 6: a password"),
                (text.replace("git@example.test:a.git", "ssh://git:hunter2@example.test/a"),
                 "a password"),
                (text.replace("git@example.test:a.git", "https://token@example.test/a"),
                 "--user-names-ok")):
            config.write_text(change)
            said = self.refused(recover.backup, self.root, self.backup)
            self.assertIn(why, said)
            self.assertNotIn("hunter2", said)
        self.assertTrue(recover.backup(self.root, self.work / "named", user_names_ok=True)["ok"])
        config.write_text(text.replace("git@example.test:a.git", "ssh://git@example.test/a"))
        self.assertTrue(recover.backup(self.root, self.work / "ssh")["ok"])
        config.write_text(text)
        git_config = self.root / "mirrors/example.test/a.git/config"
        kept = git_config.read_text()
        git_config.write_text(kept + '[http "https://example.test/"]\n'
                                     "\textraheader = AUTHORIZATION: basic aHVudGVyMg==\n")
        said = self.refused(recover.backup, self.root, self.backup)
        self.assertIn("a.git/config line", said)
        self.assertNotIn("aHVudGVyMg", said)
        git_config.write_text(kept + "[sendemail]\n\tsmtpPass = hunter2\n")
        said = self.refused(recover.backup, self.root, self.backup)
        self.assertIn("a.git/config line", said)
        self.assertIn("named as a password", said)
        self.assertNotIn("hunter2", said)
        git_config.write_text(kept)
        hook = self.put("vaults/org/.git/hooks/post-commit",
                        "#!/bin/sh\ngit push https://x:hunter2@example.test/a\n")
        said = self.refused(recover.backup, self.root, self.backup)
        self.assertIn("vaults/org/.git/hooks/post-commit line 2: a password", said)
        self.assertNotIn("hunter2", said)
        hook.unlink()
        # A program that asks for a password is not one.
        git_config.write_text(kept + "[core]\n\taskPass = /usr/bin/ssh-askpass\n")
        self.assertTrue(recover.backup(self.root, self.work / "askpass")["ok"])
        git_config.write_text(kept)
        alternates = self.put("vaults/org/.git/objects/info/alternates", "/elsewhere/objects\n")
        self.assertIn("borrows git objects", self.refused(recover.backup, self.root, self.backup))
        alternates.unlink()
        # Git would read through a link in its own folder, and the copy would not hold it.
        objects = self.root / "vaults/org/.git/objects"
        shutil.move(objects, self.work / "objects")
        os.symlink(self.work / "objects", objects)
        self.assertIn("vaults/org/.git/objects: is a link inside a git directory",
                      self.refused(recover.backup, self.root, self.backup))
        objects.unlink()
        shutil.move(self.work / "objects", objects)
        gitfile = self.put("vaults/person/alex/.git", "gitdir: /elsewhere/.git\n")
        self.assertIn("somewhere else", self.refused(recover.backup, self.root, self.backup))
        gitfile.unlink()
        credentials = self.put("vaults/org/.git-credentials", "https://x:hunter2@example.test\n")
        self.assertIn("git passwords", self.refused(recover.backup, self.root, self.backup))
        credentials.unlink()
        # Git records where it fetched from beside its objects, too.
        log = self.put("vaults/org/.git/logs/refs/remotes/origin/main",
                       "0 1 F <f@example.test> 0 +0000\tpull https://x:hunter2@example.test/a\n")
        said = self.refused(recover.backup, self.root, self.backup)
        self.assertIn("vaults/org/.git/logs/refs/remotes/origin/main line 1: a password", said)
        self.assertNotIn("hunter2", said)
        log.unlink()
        # A repository with a linked working tree elsewhere holds its own history.
        self.put("vaults/org/.git/worktrees/other/commondir", "../..\n")
        self.put("vaults/org/.git/worktrees/other/HEAD", "ref: refs/heads/other\n")
        self.put("vaults/org/a\\b.md", "# A name with a backslash\n")
        self.assertTrue(recover.backup(self.root, self.work / "worktree")["ok"])
        self.assertTrue(recover.verify(self.work / "worktree")["ok"])
        self.assertFalse(self.backup.exists())
        config.unlink()
        self.assertIn("not a root", self.refused(recover.backup, self.root, self.backup))

    def test_no_manifest_when_the_root_changes_under_the_copy(self):
        states = recover.git_states

        def write_meanwhile(*args, **options):
            with open(self.root / "vaults/org/plan.md", "a") as note:
                note.write("- [fact] Written during the copy. #stated\n")
            return states(*args, **options)

        with mock.patch.object(recover, "git_states", write_meanwhile):
            with self.assertRaises(recover.Failed) as caught:
                recover.backup(self.root, self.backup)
        self.assertIn("changed: vaults/org/plan.md", str(caught.exception))
        self.assertFalse((self.backup / "manifest.json").exists())
        self.assertIn("not a backup", self.refused(recover.verify, self.backup))
        self.assertIn("not a backup", self.refused(recover.restore, self.backup, self.work / "d"))
        self.assertFalse((self.work / "d").exists())

    def test_a_disk_that_keeps_no_permissions_still_takes_a_backup(self):
        os.chmod(self.root / "vaults/org/plan.md", 0o640)
        chmod = os.chmod

        def refuse(path, mode, **options):
            if Path(path).is_relative_to(self.backup):
                raise PermissionError(1, "Operation not permitted", str(path))
            chmod(path, mode, **options)

        with mock.patch("os.chmod", refuse):
            manifest = recover.backup(self.root, self.backup)["manifest"]
        self.assertEqual(manifest["files"]["vaults/org/plan.md"]["mode"], "0640")
        self.assertEqual(stat.S_IMODE((self.backup / "root/vaults/org/plan.md").stat().st_mode),
                         0o600)
        checked = recover.verify(self.backup)
        self.assertEqual((checked["ok"], checked["modes"] > 0), (True, True))
        self.assertTrue(recover.restore(self.backup, self.work / "dest")["ok"])
        self.assertEqual(stat.S_IMODE((self.work / "dest/vaults/org/plan.md").stat().st_mode),
                         0o640)

        # A disk that shows every file as a program: the committed source is no change.
        def all_programs(path, mode, **options):
            under = Path(path).is_relative_to(self.work / "fat")
            chmod(path, 0o755 if under and not Path(path).is_dir() else mode, **options)

        with mock.patch("os.chmod", all_programs):
            manifest = recover.backup(self.root, self.work / "fat")["manifest"]
        self.assertEqual(stat.S_IMODE(
            (self.work / "fat/root/vaults/org/sources/recipe.md").stat().st_mode), 0o755)
        loose = manifest["git"]["vaults/org/.git"]["uncommitted"]
        self.assertEqual((loose["sources"], loose["notes"]), (0, 1))

    def test_links_are_kept_as_links_and_pipes_are_named(self):
        outside = self.put("outside.md", "# Outside\n", self.work)
        os.symlink(outside, self.root / "vaults/org/linked.md")
        os.mkfifo(self.root / "vaults/org/pipe")
        manifest = self.made()
        self.assertEqual(manifest["links"], {"vaults/org/linked.md": str(outside)})
        self.assertIn("1 link in the vaults", manifest["cautions"][0]["why"])
        self.assertEqual(manifest["skipped"], ["vaults/org/pipe"])
        self.assertTrue((self.backup / "root/vaults/org/linked.md").is_symlink())
        self.assertFalse(os.path.lexists(self.backup / "root/vaults/org/pipe"))
        self.assertTrue(recover.verify(self.backup)["ok"])
        self.assertTrue(recover.restore(self.backup, self.work / "dest")["ok"])
        self.assertEqual(os.readlink(self.work / "dest/vaults/org/linked.md"), str(outside))
        os.unlink(self.backup / "root/vaults/org/linked.md")
        self.assertEqual([(item["path"], item["what"]) for item in
                          recover.verify(self.backup)["files"]],
                         [("vaults/org/linked.md", "missing")])

    def test_a_vault_with_no_commit_comes_back(self):
        # Local mode makes a vault with `git init` and commits nothing (contract 7.7).
        alex = self.root / "vaults/person/alex"
        git(alex, "init", "-q")
        code, said = self.cli("backup", self.root, self.backup)
        self.assertEqual(code, 0)
        self.assertIn("with no commit yet", said)
        state = recover.load(self.backup)[0]["git"]["vaults/person/alex/.git"]
        self.assertEqual((state["head"], state["branch"], state["refs"], state["whole"]),
                         (None, "refs/heads/main", {}, True))
        self.assertEqual(state["uncommitted"]["notes"], 1)
        self.assertTrue(recover.verify(self.backup)["ok"])
        report = recover.restore(self.backup, self.work / "dest", self.binary())
        self.assertTrue(report["ok"], report)
        self.assertEqual(git(self.work / "dest/vaults/person/alex", "status", "--porcelain"),
                         "?? diary.md")
        self.assertEqual((self.work / "dest/vaults/person/alex/diary.md").read_text(),
                         "# Diary\n")

    def test_a_vault_that_is_a_link_is_not_taken_for_a_vault(self):
        elsewhere = self.work / "elsewhere"
        shutil.move(self.root / "vaults/person/alex", elsewhere)
        os.symlink(elsewhere, self.root / "vaults/person/alex")
        manifest = self.made()
        self.assertEqual(manifest["links"], {"vaults/person/alex": str(elsewhere)})
        self.assertNotIn("vaults/person/alex/diary.md", manifest["files"])
        self.assertIn("is a link where a vault would be", " ".join(
            item["why"] for item in manifest["cautions"]
            if item["repository"] == "vaults/person/alex"))
        # The person who restores is told too, not only the one who made the backup.
        for said in (self.cli("verify", self.backup)[1],
                     self.cli("restore", self.backup, self.work / "dest")[1]):
            self.assertIn("CAUTION vaults/person/alex: is a link where a vault would be", said)

    def test_a_link_that_exograph_reads_through_stops_the_backup(self):
        elsewhere = self.work / "elsewhere"
        for name in ("vaults/person", "mirrors/example.test", "mirrors", "vaults"):
            shutil.move(self.root / name, elsewhere)
            os.symlink(elsewhere, self.root / name)
            said = self.refused(recover.backup, self.root, self.backup)
            self.assertIn(f"{name}: is a link to another folder", said)
            os.unlink(self.root / name)
            shutil.move(elsewhere, self.root / name)
        self.assertFalse(self.backup.exists())
        self.assertTrue(recover.backup(self.root, self.backup)["ok"])

    # -- verify ---------------------------------------------------------------------

    def test_verification_names_each_difference(self):
        self.made()
        ident = recover.verify(self.backup)["id"]
        self.assertTrue(recover.verify(self.backup, ident[:12])["ok"])
        self.assertFalse(recover.verify(self.backup, "0" * 12)["ok"])
        self.assertFalse(recover.verify(self.backup, ident[:4])["ok"])
        top = self.backup / "root"
        # Other permissions on the medium are not a difference: a restore sets the manifest's.
        os.chmod(top / LOG, stat.S_IMODE((top / LOG).stat().st_mode) ^ 0o040)
        checked = recover.verify(self.backup)
        self.assertEqual((checked["ok"], checked["modes"], checked["files"]), (True, 1, []))

        (top / LOG).unlink()
        note = top / "vaults/org/plan.md"
        note.write_bytes(note.read_bytes().replace(b"hot", b"HOT"))
        self.put("vaults/org/added.md", "# Added\n", top)
        self.put("index/catalog-v1.sqlite", "derived\n", top)
        checked = recover.verify(self.backup)
        self.assertFalse(checked["ok"])
        self.assertEqual(
            {(item["path"], item["what"], item["kind"]) for item in checked["files"]},
            {(LOG, "missing", "write_logs"), ("vaults/org/plan.md", "changed", "notes"),
             ("vaults/org/added.md", "extra", "notes"), ("index", "extra", "other"),
             ("index/catalog-v1.sqlite", "extra", "other")})
        code, said = self.cli("verify", self.backup)
        self.assertEqual(code, 1)
        self.assertIn("NOT VERIFIED", said)
        self.assertIn(f"MISSING write log: {LOG}", said)
        dest = self.work / "dest"
        report = recover.restore(self.backup, dest)
        self.assertEqual((report["ok"], report["written"], dest.exists()), (False, False, False))

    def test_git_damage_is_found_where_no_file_is_missing(self):
        manifest = self.made()
        self.assertTrue(recover.verify(self.backup)["ok"])
        # A manifest that describes a broken history, as after a backup of a damaged root.
        path = self.backup / "manifest.json"
        manifest["git"]["vaults/org/.git"]["head"] = "0" * 40
        path.write_text(json.dumps(manifest))
        checked = recover.verify(self.backup)
        self.assertEqual((checked["ok"], [item["repository"] for item in checked["git"]]),
                         (False, ["vaults/org/.git"]))

    def test_a_damaged_history_in_the_root_is_carried_and_said(self):
        objects = self.root / "mirrors/example.test/a.git/objects"
        for pack in objects.rglob("*.pack"):
            os.chmod(pack, 0o600)
            pack.write_bytes(pack.read_bytes()[:-30])
        manifest = self.made()
        self.assertFalse(manifest["git"]["mirrors/example.test/a.git"]["whole"])
        checked = recover.verify(self.backup)
        self.assertEqual((checked["ok"], len(checked["carried"])), (True, 1))
        self.assertIn("AS IT WAS", self.cli("verify", self.backup)[1])

    def test_an_old_commit_of_a_form_git_dislikes_is_no_damage(self):
        mirror = self.root / "mirrors/example.test/a.git"
        tree = git(mirror, "rev-parse", "HEAD^{tree}")
        who = "A <a@example.test> 1 +051800"  # no such time zone
        old = subprocess.run(
            ["git", "-C", mirror, "hash-object", "-t", "commit", "-w", "--stdin", "--literally"],
            input=f"tree {tree}\nauthor {who}\ncommitter {who}\n\nOld\n", text=True,
            capture_output=True, check=True).stdout.strip()
        git(mirror, "update-ref", "refs/heads/old", old)
        self.assertNotEqual(subprocess.run(["git", "-C", mirror, "fsck"],
                                           capture_output=True).returncode, 0)
        # A tree whose modes are written in an old way is a warning, and no damage either.
        blob = git(mirror, "rev-parse", "HEAD:a.py")
        padded = subprocess.run(
            ["git", "-C", mirror, "hash-object", "-t", "tree", "-w", "--stdin", "--literally"],
            input=b"0100644 a.py\0" + bytes.fromhex(blob), capture_output=True,
            check=True).stdout.decode().strip()
        git(mirror, "update-ref", "refs/heads/padded",
            git(mirror, "commit-tree", padded, "-m", "Padded"))
        said = subprocess.run(["git", "-C", mirror, "fsck"], capture_output=True, text=True)
        self.assertIn("zeroPaddedFilemode", said.stderr + said.stdout)
        state = self.made()["git"]["mirrors/example.test/a.git"]
        self.assertEqual((state["whole"], state["refs"]["refs/heads/old"]), (True, old))
        self.assertTrue(recover.verify(self.backup)["ok"])
        # An object that no longer reads is damage, whatever else git says.
        blob = git(self.root / "vaults/org", "rev-parse", "HEAD:sources/recipe.md")
        loose = self.root / "vaults/org/.git/objects" / blob[:2] / blob[2:]
        os.chmod(loose, 0o600)
        loose.write_bytes(b"garbage")
        state = recover.backup(self.root, self.work / "second")["manifest"]["git"]
        self.assertEqual((state["vaults/org/.git"]["whole"],
                          state["mirrors/example.test/a.git"]["whole"]), (False, True))
        self.assertNotIn(str(self.work), state["vaults/org/.git"]["error"])

    def test_a_manifest_cannot_point_outside_the_destination(self):
        manifest = self.made()
        path = self.backup / "manifest.json"
        entry = manifest["files"]["exograph.toml"]

        def broken(change):
            other = json.loads(json.dumps(manifest))
            change(other)
            path.write_text(json.dumps(other))
            dest = self.work / "dest"
            self.assertIn("not a manifest", self.refused(recover.restore, self.backup, dest))
            self.assertFalse(dest.exists())

        broken(lambda m: m["files"].update({"../escaped": entry}))
        broken(lambda m: m["links"].update({"vaults/org/.git/hooks/x": "/elsewhere"}))
        broken(lambda m: m["files"].update({"vaults/../../escaped": entry}))
        broken(lambda m: m["files"].update({"/tmp/escaped": entry}))
        broken(lambda m: m["files"].update({"credentials/x.json": entry}))
        broken(lambda m: m["files"].update({"vaults/nowhere/x.md": entry}))
        broken(lambda m: (m["links"].update({"vaults/way": "/tmp"}),
                          m["files"].update({"vaults/way/x.md": entry})))
        broken(lambda m: m["links"].update({"vaults/org": "/tmp"}))
        broken(lambda m: m["links"].update({"mirrors/example.test/b.git": "/tmp"}))
        broken(lambda m: (m["dirs"].pop("vaults/person"),
                          m["links"].update({"vaults/person": "/tmp"})))
        broken(lambda m: m["git"].update({"vaults/elsewhere/.git": m["git"]["vaults/org/.git"]}))
        broken(lambda m: m["files"]["exograph.toml"].update(mode="4755"))
        broken(lambda m: m["files"].pop("exograph.toml"))
        broken(lambda m: m.update(format="exograph-backup-manifest/9"))
        broken(lambda m: m["provenance"].update(verdict="FINE"))
        path.write_text("{")
        self.assertIn("not a manifest", self.refused(recover.verify, self.backup))

    # -- restore --------------------------------------------------------------------

    def test_a_restore_rebuilds_the_root_and_nothing_else(self):
        os.chmod(self.root / LOG, 0o600)
        os.chmod(self.root / "vaults/org/sources", 0o500)
        self.addCleanup(os.chmod, self.root / "vaults/org/sources", 0o700)
        manifest = self.made()
        # The medium lost the permissions. The manifest has them.
        for folder, _, files in os.walk(self.backup / "root"):
            os.chmod(folder, 0o777)
            for name in files:
                os.chmod(Path(folder, name), 0o666)
        for dest in (self.work / "new", self.work / "empty"):
            if dest.name == "empty":
                dest.mkdir()
            report = recover.restore(self.backup, dest)
            self.addCleanup(os.chmod, dest / "vaults/org/sources", 0o700)
            self.assertEqual((report["ok"], report["measured"]), (True, None))
            self.assertEqual(sorted(os.listdir(dest)), ["exograph.toml", "mirrors", "vaults"])
            self.assertEqual(recover.differences(dest, manifest), [])
            self.assertEqual(stat.S_IMODE((dest / LOG).stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE((dest / "vaults/org/sources").stat().st_mode), 0o500)
            self.assertEqual((dest / LOG).stat().st_mtime_ns, (self.root / LOG).stat().st_mtime_ns)
            self.assertEqual(git(dest / "vaults/org", "status", "--porcelain"),
                             git(self.root / "vaults/org", "status", "--porcelain"))
            self.assertEqual(git(dest / "vaults/org", "log", "--format=%H"),
                             git(self.root / "vaults/org", "log", "--format=%H"))
        self.assertEqual(stat.S_IMODE((self.work / "new").stat().st_mode), 0o700)
        self.assertFalse((self.backup / "recoveries.jsonl").exists())

    def test_a_destination_that_holds_anything_is_refused_and_left_alone(self):
        self.made()
        occupied = self.work / "occupied"
        self.put("keep.txt", "mine\n", occupied)
        link = self.work / "link"
        os.symlink(occupied, link)
        kept = snapshot(self.work)
        for dest, why in ((occupied, "is not empty"), (occupied / "keep.txt", "not a folder"),
                          (link, "is a link"), (self.root, "is not empty"),
                          (self.root / "vaults/org/new", "is inside the root"),
                          (self.root / "new", "is inside the root"),
                          (self.backup / "root/vaults/new", "apart"),
                          (self.backup, "is not empty")):
            self.assertIn(why, self.refused(recover.restore, self.backup, dest))
        self.assertEqual(snapshot(self.work), kept, "a refused restore wrote something")
        code, said = self.cli("restore", self.backup, occupied)
        self.assertEqual((code, said.startswith("REFUSED")), (2, True))

    def test_a_restore_that_does_not_match_is_not_left_as_a_root(self):
        self.made()
        copy_file = recover.copy_file

        def short(source, target):
            copy_file(source, target)
            if target.endswith("plan.md"):
                with open(target, "a") as note:
                    note.write("torn\n")

        dest = self.work / "dest"
        with mock.patch.object(recover, "copy_file", short):
            report = recover.restore(self.backup, dest, self.binary())
        self.assertEqual((report["ok"], report["written"], report["measured"]), (False, True, None))
        self.assertEqual([(item["path"], item["what"]) for item in report["restored"]["files"]],
                         [("vaults/org/plan.md", "changed")])
        self.assertFalse((dest / "exograph.toml").exists())
        self.assertFalse((self.backup / "recoveries.jsonl").exists())

        def full(source, target):
            if target.endswith("plan.md"):
                raise OSError(28, "No space left on device")
            copy_file(source, target)

        other = self.work / "other"
        with mock.patch.object(recover, "copy_file", full):
            with self.assertRaises(recover.Failed) as caught:
                recover.restore(self.backup, other)
        self.assertIn("is incomplete and is not a root", str(caught.exception))
        self.assertFalse((other / "exograph.toml").exists())

        # A config that someone else put there meanwhile is not taken away.
        raced = self.work / "raced"

        def late(source, target):
            if target.endswith("exograph.toml"):
                Path(target).write_text("theirs\n")
            copy_file(source, target)

        with mock.patch.object(recover, "copy_file", late):
            with self.assertRaises(recover.Failed):
                recover.restore(self.backup, raced)
        self.assertEqual((raced / "exograph.toml").read_text(), "theirs\n")

        # Files that cannot be read back are no root either.
        third = self.work / "third"
        compare = recover.compare_copy

        def unreadable(top, manifest, modes):
            if top == third:
                raise PermissionError(13, "Permission denied")
            return compare(top, manifest, modes)

        with mock.patch.object(recover, "compare_copy", unreadable):
            with self.assertRaises(recover.Failed) as caught:
                recover.restore(self.backup, third)
        self.assertIn("could not be read back", str(caught.exception))
        self.assertEqual(sorted(path.name for path in third.iterdir()), ["mirrors", "vaults"])

        # Nor is a folder whose reading back was interrupted.
        fourth = self.work / "fourth"

        def interrupted(top, manifest, modes):
            if top == fourth:
                raise KeyboardInterrupt
            return compare(top, manifest, modes)

        with mock.patch.object(recover, "compare_copy", interrupted):
            with self.assertRaises(KeyboardInterrupt):
                recover.restore(self.backup, fourth)
        self.assertEqual(sorted(path.name for path in fourth.iterdir()), ["mirrors", "vaults"])

    # -- a recovery is shown only when it was measured --------------------------------

    def test_only_a_measured_recovery_is_shown(self):
        self.made()
        self.assertIsNone(recover.status(self.backup)["last_verified_recovery"])
        recover.verify(self.backup)
        recover.restore(self.backup, self.work / "unmeasured")
        shown = recover.status(self.backup)
        self.assertEqual((shown["ok"], shown["last_verified_recovery"], shown["recoveries"]),
                         (False, None, 0))
        code, said = self.cli("status", self.backup)
        self.assertEqual(code, 1)
        self.assertIn("Last verified recovery: none", said)
        self.assertIn("RESTORED, NOT MEASURED",
                      self.cli("restore", self.backup, self.work / "again")[1])

        first = recover.rehearse(self.backup, self.binary())
        self.assertTrue(first["ok"], first.get("problems"))
        self.assertFalse(Path(first["destination"]).exists())
        self.assertEqual(first["measured"], dict(
            exograph="exograph 0.0.0-stand-in", repos=1, heads=1, unreadable=0, identities=2,
            notes=2, notes_in_all=2, calls=10, reads=3, compared=3, not_served=1, lines=3,
            write_ids=3,
            recorded_authors=3, evidence_links=3))
        shown = recover.status(self.backup)
        self.assertEqual((shown["ok"], shown["last_verified_recovery"], shown["recoveries"]),
                         (True, first["receipt"], 1))
        self.assertEqual(first["receipt"]["kind"], "rehearsal")
        code, said = self.cli("status", self.backup)
        self.assertEqual(code, 0)
        self.assertIn(f"Last verified recovery: {first['receipt']['measured']} (rehearsal)", said)

        second = recover.restore(self.backup, self.work / "kept", self.binary())
        receipt = second["receipt"]
        self.assertEqual((second["ok"], receipt["kind"], receipt["compared_with"],
                          receipt["answers_compared"]),
                         (True, "restore", first["receipt"]["measured"], 10))
        self.assertEqual(recover.status(self.backup)["recoveries"], 2)

    def test_a_tracked_tag_is_compared_by_its_commit(self):
        mirror = self.root / "mirrors/example.test/a.git"
        git(mirror, "tag", "-a", "v1", "-m", "One", self.head)
        refs = self.made()["git"]["mirrors/example.test/a.git"]["refs"]
        self.assertNotEqual(refs["refs/tags/v1"], self.head)
        report = recover.rehearse(self.backup, self.binary("tag"))
        self.assertEqual((report["ok"], report["measured"]["heads"]), (True, 2), report)

    def test_a_rehearsal_counts_when_the_backup_can_no_longer_be_written(self):
        self.made()
        first = recover.rehearse(self.backup, self.binary())["receipt"]
        elsewhere = self.work / "receipts.jsonl"
        os.chmod(self.backup, 0o500)
        self.addCleanup(os.chmod, self.backup, 0o700)
        # Another Exograph than at the rehearsal: the answers are compared all the same.
        report = recover.restore(self.backup, self.work / "other", self.binary("other"),
                                 receipts=elsewhere)
        self.assertFalse(report["ok"])
        self.assertIn("differ from the first measured recovery", report["problems"][0])
        self.assertFalse(elsewhere.exists())
        report = recover.restore(self.backup, self.work / "dest", self.binary(),
                                 receipts=elsewhere)
        self.assertEqual((report["ok"], report["receipt"]["compared_with"]),
                         (True, first["measured"]))
        shown = recover.status(self.backup, receipts=elsewhere)
        self.assertEqual((shown["recoveries"], shown["last_verified_recovery"]["kind"]),
                         (2, "restore"))
        self.assertEqual(recover.status(self.backup)["recoveries"], 1)
        # A copy of the backup's own receipts is not a second recovery.
        shutil.copy(self.backup / "recoveries.jsonl", self.work / "copied.jsonl")
        self.assertEqual(recover.status(self.backup,
                                        receipts=self.work / "copied.jsonl")["recoveries"], 1)
        # Receipts are not written into a root either.
        self.assertIn("inside the root", self.refused(
            recover.rehearse, self.backup, self.binary(),
            receipts=self.root / "recoveries.jsonl"))
        self.assertFalse((self.root / "recoveries.jsonl").exists())

    def test_a_root_with_nobody_to_ask_is_not_measured(self):
        config = self.root / "exograph.toml"
        config.write_text(config.read_text().replace("[people.alex]\n[people.sam]\n", ""))
        self.made()
        report = recover.rehearse(self.backup, self.binary())
        self.assertEqual((report["ok"], report["restored"]["ok"]), (False, True))
        self.assertIn("names no person", " ".join(report["problems"]))
        self.assertIsNone(recover.status(self.backup)["last_verified_recovery"])

    def test_the_newest_notes_are_asked_about_first(self):
        manifest = self.made()
        self.assertEqual(recover.newest_notes(self.root, manifest),
                         [("org", "plan.md"), ("person/alex", "diary.md")])
        report = recover.rehearse(self.backup, self.binary(), max_notes=1)
        self.assertEqual((report["measured"]["notes"], report["measured"]["notes_in_all"],
                          report["measured"]["calls"]), (1, 2, 6))

    def test_a_recovery_that_answers_wrongly_leaves_no_receipt(self):
        self.made()
        for mode, why in (("sync", "did not succeed"), ("no-ref", "not in the mirror"),
                          ("fetch", "reached for the network"),
                          ("head", "refs/heads/main is not indexed at the commit"),
                          ("ref-name", "HEAD is not indexed at the commit"),
                          ("no-repo", "0 repositories where the config has 1"),
                          ("no-refs", "example.test/a: the sync indexed no ref of it"),
                          ("reach", "person:sam does not read person/sam"),
                          ("refusal", "person:sam was not answered not_found for person/alex"),
                          ("list", "links as person:alex gave no answer"),
                          ("text", "other text"), ("scribble", "changed files"),
                          ("stray", "made credentials"),
                          ("internal", "person:alex got the error internal for org/plan.md"),
                          ("leak", "person:sam was not answered not_found for person/alex"),
                          ("unindexed", "1 note not served to a person who reads the vault"),
                          ("truncated", "no note was read whole")):
            report = recover.rehearse(self.backup, self.binary(mode))
            self.assertFalse(report["ok"], mode)
            self.assertIn(why, " ".join(report["problems"]), mode)
            self.assertNotIn("receipt", report)
        self.assertFalse((self.backup / "recoveries.jsonl").exists())
        self.assertTrue(recover.rehearse(self.backup, self.binary())["ok"])
        report = recover.rehearse(self.backup, self.binary("other"))
        self.assertFalse(report["ok"])
        self.assertIn("2 answers differ from the first measured recovery", report["problems"][0])
        self.assertEqual(recover.status(self.backup)["recoveries"], 1)
        # What a later day or another build puts into `status` is no difference.
        later = recover.rehearse(self.backup, self.binary("later"))
        self.assertEqual((later["ok"], later["receipt"]["answers_compared"]), (True, 10))
        self.assertIn("--notes must be at least 1",
                      self.refused(recover.rehearse, self.backup, self.binary(), max_notes=0))
        code, said = self.cli("rehearse", self.backup, "--binary", self.binary("other"))
        self.assertEqual(code, 1)
        self.assertIn("RECOVERY NOT VERIFIED", said)
        shape = recover.rehearse(self.backup, self.binary("shape"))
        self.assertIn("it is not the report of a sync", shape["problems"][0])
        lines = recover.rehearse(self.backup, self.binary("lines"))
        self.assertIn("answered in another shape", lines["problems"][0])
        self.assertEqual(recover.status(self.backup)["recoveries"], 2)

    def test_what_a_measured_recovery_needs_is_asked_before_anything_is_written(self):
        self.made()
        dest = self.work / "dest"
        other = self.put("notes.txt", "mine\n", self.work)
        for options, why in (
                (dict(binary=self.work / "no-such-binary"), "--version` did not answer"),
                (dict(binary="no-such-exograph-on-the-path"), "--version` did not answer"),
                (dict(receipts=self.work / "no/such"), "A receipt could not be written"),
                (dict(receipts=dest / "recoveries.jsonl"), "must be apart"),
                (dict(receipts=self.backup / "manifest.json"), "is in the backup"),
                (dict(receipts=self.work / "upstream"), "is a folder"),
                (dict(receipts=other), "holds something else than receipts"),
                (dict(max_notes=0), "--notes must be at least 1")):
            options = dict(dict(binary=self.binary()), **options)
            self.assertIn(why, self.refused(recover.restore, self.backup, dest, **options))
            self.assertFalse(dest.exists(), why)
        self.assertEqual(other.read_text(), "mine\n")
        self.assertTrue(recover.verify(self.backup)["ok"])
        self.assertIn("is not a backup", self.refused(
            recover.restore, self.work / "no-such-backup", dest, self.binary()))
        if os.geteuid():  # the superuser may write where the mode says nobody may
            os.chmod(self.backup, 0o500)
            self.addCleanup(os.chmod, self.backup, 0o700)
            said = self.refused(recover.restore, self.backup, dest, self.binary())
            self.assertIn("Name a file for it with --receipts", said)
            self.assertFalse(dest.exists())
        # A program is found on the path by its name, as a shell would.
        with mock.patch.dict(os.environ, PATH=f"{self.work}{os.pathsep}{os.environ['PATH']}"):
            report = recover.restore(self.backup, dest, self.binary().name,
                                     receipts=self.work / "receipts.jsonl")
        self.assertTrue(report["ok"], report)

    def test_the_program_is_the_one_that_was_named(self):
        self.made()
        here = self.work / "here"
        here.mkdir()
        shutil.copy(self.binary(), here / "exograph")
        # Another program of that name on the path: it answers every status otherwise.
        decoy = self.work / "decoy"
        decoy.mkdir()
        (decoy / "exograph").write_text("#!/bin/sh\nFAKE=other exec " + str(self.binary())
                                        + ' "$@"\n')
        (decoy / "exograph").chmod(0o755)
        first = recover.rehearse(self.backup, self.binary())
        self.assertTrue(first["ok"])
        back = os.getcwd()
        self.addCleanup(os.chdir, back)
        os.chdir(here)
        with mock.patch.dict(os.environ, PATH=f"{decoy}{os.pathsep}{os.environ['PATH']}"):
            code, said = self.cli("rehearse", self.backup, "--binary", "./exograph")
            self.assertEqual(code, 0, said)
            self.assertIn("RECOVERY VERIFIED", said)
            code, said = self.cli("rehearse", self.backup, "--binary", "exograph")
            self.assertEqual(code, 1, said)
            self.assertIn("differ from the first measured recovery", said)
        # A variable that was never set names no program, and is not "no measurement".
        dest = self.work / "dest"
        for command in (("rehearse", self.backup), ("restore", self.backup, dest)):
            code, said = self.cli(*command, "--binary", "")
            self.assertEqual((code, "--binary names no program" in said), (2, True), said)
        self.assertFalse(dest.exists())
        self.assertEqual(recover.status(self.backup)["recoveries"], 2)
        # Nor is an empty id the id.
        code, said = self.cli("verify", self.backup, "--id", "")
        self.assertEqual((code, "NOT VERIFIED  This manifest is not" in said), (1, True), said)

    def test_a_receipt_starts_on_a_line_of_its_own(self):
        self.made()
        elsewhere = self.work / "receipts.jsonl"
        self.assertTrue(recover.rehearse(self.backup, self.binary(), receipts=elsewhere)["ok"])
        # The file lost its last line end on the way, as a copy through a shell can.
        elsewhere.write_bytes(elsewhere.read_bytes().rstrip(b"\n"))
        self.assertTrue(recover.rehearse(self.backup, self.binary(), receipts=elsewhere)["ok"])
        shown = recover.status(self.backup, receipts=elsewhere)
        self.assertEqual((shown["recoveries"], shown["other_receipts"]), (2, 0))
        # A copy of the backup's own receipts that lost its line end is still a copy.
        self.assertTrue(recover.rehearse(self.backup, self.binary())["ok"])
        own = (self.backup / "recoveries.jsonl").read_bytes()
        (self.work / "copied.jsonl").write_bytes(own.rstrip(b"\n"))
        self.assertEqual(recover.status(self.backup,
                                        receipts=self.work / "copied.jsonl")["recoveries"], 1)

    def test_a_note_that_is_not_utf8_is_compared_as_it_is_served(self):
        (self.root / "vaults/org/odd.md").write_bytes(b"# Odd \xff\xfe bytes\n")
        # A file whose name is not UTF-8 is no note to Exograph: it is not asked about.
        try:
            (Path(os.fsdecode(os.fsencode(self.root / "vaults/org") + b"/caf\xe9.md"))
             ).write_text("# Odd name\n")
        except OSError:
            self.skipTest("this file system takes no name that is not UTF-8")
        manifest = self.made()
        self.assertEqual(len([path for path in manifest["files"] if path.endswith(".md")
                              and recover.kind_of(path) == "notes"]), 4)
        self.assertEqual(len(recover.newest_notes(self.root, manifest)), 3)
        report = recover.rehearse(self.backup, self.binary())
        self.assertEqual((report["ok"], report["measured"]["compared"]), (True, 5), report)
        restored = self.work / "dest"
        self.assertTrue(recover.restore(self.backup, restored)["ok"])
        self.assertIn(b"caf\xe9.md", os.listdir(os.fsencode(restored / "vaults/org")))

    def test_a_receipt_counts_for_its_own_manifest_only(self):
        self.made()
        self.assertTrue(recover.rehearse(self.backup, self.binary())["ok"])
        receipts = (self.backup / "recoveries.jsonl").read_text()
        # A later backup, of the root as it has moved on, is another manifest.
        self.put("vaults/org/later.md", "# Later\n")
        other = self.work / "other"
        recover.backup(self.root, other)
        (other / "recoveries.jsonl").write_text(receipts + "not json\n" + json.dumps(
            dict(format=recover.RECEIPT, manifest=recover.verify(other)["id"])) + "\n")
        shown = recover.status(other)
        self.assertEqual((shown["ok"], shown["last_verified_recovery"], shown["other_receipts"]),
                         (False, None, 3))
        apart = self.work / "receipts.jsonl"
        self.assertTrue(recover.rehearse(other, self.binary(), receipts=apart)["ok"])
        self.assertEqual(recover.status(other, receipts=apart)["recoveries"], 1)
        self.assertEqual(recover.status(other)["recoveries"], 0)

    def test_status_does_not_vouch_for_a_backup_that_changed(self):
        self.made()
        self.assertTrue(recover.rehearse(self.backup, self.binary())["ok"])
        (self.backup / "root" / LOG).unlink()
        shown = recover.status(self.backup)
        self.assertEqual((shown["ok"], shown["damage"]),
                         (False, [dict(path=LOG, what="missing", kind="write_logs")]))
        self.assertIsNotNone(shown["last_verified_recovery"])
        code, said = self.cli("status", self.backup)
        self.assertEqual(code, 1)
        self.assertIn("THE BACKUP HAS CHANGED", said)

    def test_status_says_what_the_root_has_that_the_backup_lacks(self):
        self.made()
        self.assertEqual(recover.status(self.backup, root=self.root)["since"], dict(
            new={}, grown={}, changed={}, missing={}, lost_records=[]))
        with open(self.root / LOG, "a") as log:
            log.write("{}\n")
        self.put("vaults/org/new.md", "# New\n")
        self.put("vaults/org/plan.md", "# Plan\n\nRewritten.\n")
        (self.root / RECORD).unlink()
        self.assertEqual(recover.status(self.backup, root=self.root)["since"], dict(
            new=dict(notes=1), grown=dict(write_logs=1), changed=dict(notes=1),
            missing=dict(author_records=1), lost_records=[RECORD]))
        (self.root / LOG).write_text("{}\n")
        self.assertEqual(recover.status(self.backup, root=self.root)["since"]["changed"],
                         dict(notes=1, write_logs=1))
        code, said = self.cli("status", self.backup, "--root", self.root)
        self.assertIn(f"LOST IN THE ROOT {RECORD}", said)
        self.assertIn("not a root", self.cli("status", self.backup, "--root", self.work)[1])

    def test_a_loss_in_the_root_is_carried_and_said(self):
        (self.root / RECORD).unlink()
        manifest = self.made()
        self.assertEqual(manifest["provenance"]["verdict"], "INCOMPLETE")
        self.assertEqual([item["kind"] for item in manifest["provenance"]["missing"]],
                         ["author_record"])
        checked = recover.verify(self.backup)
        self.assertEqual((checked["ok"], len(checked["carried"])), (True, 1))
        code, said = self.cli("backup", self.root, self.work / "said")
        self.assertEqual(code, 0)
        self.assertIn("CREATED, NOT VERIFIED", said)
        self.assertIn("MISSING author record", said)
        self.assertIn("AS IT WAS", said)
        self.assertIn("[!] Provenance: INCOMPLETE", self.cli("checklist", self.root)[1])


if __name__ == "__main__":
    unittest.main()
