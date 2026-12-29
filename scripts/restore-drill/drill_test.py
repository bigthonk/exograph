"""End-to-end checks using the public eval/restore fixture and a portable binary."""

import argparse
from contextlib import contextmanager
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "eval/restore"))
import run as fixture  # noqa: E402


def snapshot(root):
    def record(path):
        info = path.lstat()
        data = (os.readlink(path) if path.is_symlink() else
                path.read_bytes() if path.is_file() else None)
        return info.st_mode, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, data

    return {p.relative_to(root): record(p) for p in [root, *root.rglob("*")]}


class Drill(unittest.TestCase):
    @classmethod
    def seed(cls, binary, work):
        cls.binary = binary
        cls.original = work / "original"
        upstream = work / "upstream"
        _, shared, anchor, head = fixture.seed(binary, cls.original, upstream)
        fixture.endorse(binary, cls.original, shared)
        fixture.sync(binary, cls.original)
        current = anchor.split("@")[0] + "@" + head
        answers = fixture.observe(binary, cls.original, anchor, current)
        shutil.rmtree(upstream)
        line, = answers["shared"]["lines"]
        fixture.expect(line["write_id"], shared["write_id"], "baseline write")
        cls.baseline = {key: line[key] for key in ("loc", "author", "write_id")}
        cls.baseline["evidence"] = [e["to"] for e in answers["evidence"]["edges"]]

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.backup = self.work / "backup"
        self.destination = self.work / "existing"
        self.destination.mkdir()
        (self.destination / "keep").write_text("untouched")
        fixture.backup(self.original, self.backup)
        self.plan = deepcopy(self.baseline)
        self.expect = self.work / "expected.json"

    @contextmanager
    def start(self, person="alice", binary=None, backup=None, script=HERE / "drill.py"):
        self.expect.write_text(json.dumps(self.plan))
        roots = [self.original, self.backup, self.destination]
        before = [snapshot(r) for r in roots]
        env = dict(os.environ, TMPDIR=str(self.destination), EXOGRAPH_TOKEN="synthetic",
                   GIT_DIR=str(self.original), SSH_AUTH_SOCK="unused")
        with subprocess.Popen(
            [sys.executable, "-I", script, backup or self.backup,
             "--expect", self.expect, "--binary", binary or self.binary, "--as", "person:" + person],
            env=env, cwd=self.destination, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                yield proc
            finally:
                if proc.poll() is None:
                    proc.kill()
        self.assertEqual(before, [snapshot(r) for r in roots])

    def check(self, status=1, **options):
        with self.start(**options) as proc:
            out, err = proc.communicate(timeout=30)
        self.assertEqual(proc.returncode, status, (out, err))
        self.assertNotIn(b"trial.md", out + err)
        self.assertNotIn(b"saffron", out + err)
        self.assertNotIn(b"minutes", out + err)
        self.assertNotIn(b"synthetic", out + err)
        self.assertNotIn(self.plan["write_id"].encode(), out + err)
        if status == 2:
            self.assertFalse(out)
            return
        self.assertFalse(err)
        return json.loads(out)

    def test_complete_without_index(self):
        self.assertFalse((self.backup / "index").exists())
        self.assertEqual(self.check(0), {
            "rebuild": "retained", "note": "retained", "author": "retained",
            "write_id": "retained", "evidence": [
                {"kind": kind, "link": "retained", "target": "retained"}
                for kind in ("note", "note", "code")]})

    def test_symbol_long_commit_and_long_source(self):
        upstream = self.work / "upstream"
        upstream.mkdir()
        fixture.git(upstream, "init", "-q")
        # The anchor resolves an exact symbol even when a name lookup is ambiguous.
        (upstream / "timer.py").write_text("def minutes():\n    return 12\n" * 2 + "# comment\n" * 600)
        (self.backup / "vaults/org/sources/recipe.md").write_text("Recipe step\n" * 2500)
        commit = fixture.commit(upstream)
        shutil.rmtree(self.backup / "mirrors")
        fixture.sync(self.binary, self.backup, offline=False)
        shutil.rmtree(upstream)
        note = {"vault": "org", "note": "symbol.md"}
        server = fixture.mcp.Server(self.binary, self.backup, ["--as", "person:alice"])
        try:
            server.handshake()
            for args in ({"anchor": f"code://{fixture.REPO}/timer.py#minutes@{commit}"},
                         {"repo": fixture.REPO, "commit": commit}, fixture.SOURCE):
                ok, body, _ = server.call("read", args)
                self.assertTrue(ok)
                self.assertEqual(body["truncated"], "anchor" not in args)
            # More than one default links page, including partial code spans.
            for first in range(2, 22):
                ok, _, _ = server.call("read", {"repo": fixture.REPO, "path": "timer.py",
                                                "lines": [first, first + 1]})
                self.assertTrue(ok)
            ok, _, _ = server.call("note_append", dict(note, title="Timer", observations=[{
                "category": "fact", "text": "The timer returns twelve.",
                "provenance": "stated", "unsourced": "Fixture",
            }]))
            self.assertTrue(ok)
        finally:
            server.close()
            server.proc.stdout.close()
        detail = fixture.call(self.binary, self.backup, "read", dict(note, verbosity="detailed"))
        line, = detail["lines"]
        self.plan = {key: line[key] for key in ("loc", "author", "write_id")}
        args = dict(note, kind=["evidence"], direction="out")
        self.assertTrue(fixture.call(self.binary, self.backup, "links", args)["more"])
        links = fixture.call(self.binary, self.backup, "links", dict(args, limit=200))
        self.assertFalse(links["more"])
        self.plan["evidence"] = [e["to"] for e in links["edges"]]
        self.assertIn("minutes", [target.get("symbol") for target in self.plan["evidence"]])
        report = self.check(0)
        self.assertCountEqual([item["kind"] for item in report["evidence"]],
                              ["code"] * 21 + ["commit", "note"])

    def test_lost_write_log(self):
        fixture.log_file(self.backup, "org", self.plan["write_id"]).unlink()
        report = self.check()
        self.assertEqual(report["author"], "retained")
        self.assertEqual(report["write_id"], "missing")
        for item in report["evidence"]:
            self.assertEqual((item["link"], item["target"]), ("missing", "retained"))

    def test_lost_author_record(self):
        shutil.rmtree(self.backup / "vaults/org/.exograph/authors")
        report = self.check()
        self.assertEqual(report["note"], "retained")
        self.assertEqual(report["author"], "missing")

    def test_lost_private_log(self):
        fixture.log_file(self.backup, "person/alice", self.plan["write_id"]).unlink()
        report = self.check()
        self.assertEqual([e["link"] for e in report["evidence"]],
                         ["retained", "missing", "retained"])
        self.assertEqual(report["write_id"], "retained")

    def test_missing_vault(self):
        shutil.rmtree(self.backup / "vaults/person/alice")
        report = self.check()
        self.assertEqual(report["evidence"][1],
                         {"kind": "note", "link": "missing", "target": "missing"})

    def test_skipped_source_is_not_missing(self):
        with (self.backup / "vaults/org/sources/recipe.md").open("ab") as source:
            source.truncate(8 * 1024 * 1024 + 1)
        report = self.check()
        self.assertEqual(report["rebuild"], "unverifiable")
        self.assertEqual(report["evidence"][0]["target"], "unverifiable")
        fixture.log_file(self.backup, "org", self.plan["write_id"]).unlink()
        partial = self.check()
        self.assertEqual(partial["write_id"], "unverifiable")
        self.assertTrue(all(e["link"] == "unverifiable" for e in partial["evidence"]))

    def test_hidden_is_not_missing(self):
        before = self.check(person="bob")
        self.assertEqual(before["evidence"][1],
                         {"kind": "note", "link": "unverifiable", "target": "unverifiable"})
        self.plan["evidence"].pop(1)
        self.assertEqual(len(self.check(0, person="bob")["evidence"]), 2)

    def test_missing_decision(self):
        (self.backup / "vaults/org/timing.md").unlink()
        report = self.check()
        self.assertEqual(report["note"], "missing")
        self.assertEqual(report["author"], "unverifiable")
        self.assertEqual(report["write_id"], "unverifiable")
        self.assertTrue(all(e["link"] == "unverifiable" for e in report["evidence"]))

    def test_shortened_decision(self):
        for content in ("# Timing\n", ""):
            with self.subTest(content=content):
                (self.backup / "vaults/org/timing.md").write_text(content)
                report = self.check()
                self.assertEqual(report["note"], "changed")
                self.assertEqual(report["write_id"], "unverifiable")
                self.assertEqual(report["author"], "unverifiable")

    def test_absent_mirror(self):
        shutil.rmtree(self.backup / "mirrors")
        report = self.check()
        self.assertEqual(report["rebuild"], "unverifiable")
        self.assertEqual(report["write_id"], "retained")
        self.assertEqual(report["evidence"][2]["target"], "unverifiable")

    def test_missing_old_blob(self):
        mirror = self.backup / "mirrors" / (fixture.REPO + ".git")
        commit = self.plan["evidence"][2]["commit"]
        blob = fixture.git(mirror, "rev-parse", commit + ":timer.py")
        objects = mirror / "objects"
        packs = objects / "pack"
        packs.rename(self.work / "packs")
        for pack in (self.work / "packs").glob("*.pack"):
            subprocess.run(["git", "-C", mirror, "unpack-objects", "-q"],
                           input=pack.read_bytes(), check=True)
        (objects / blob[:2] / blob[2:]).unlink()
        report = self.check()
        self.assertEqual(report["rebuild"], "retained")
        self.assertEqual(report["note"], "retained")
        code = report["evidence"][2]
        self.assertEqual(code["link"], "retained")
        self.assertEqual(code["target"], "missing")

    def test_mismatches(self):
        self.plan["author"]["chain"].reverse()
        self.plan["write_id"] += "0"
        (self.backup / "vaults/org/sources/recipe.md").write_text("changed")
        report = self.check()
        self.assertEqual(report["author"], "missing")
        self.assertEqual(report["write_id"], "missing")
        self.assertEqual(report["evidence"][0]["target"], "changed")

    def test_source_edited_before_baseline(self):
        # Change the synthetic original before saving both the links and the backup.
        self.original = self.work / "edited"
        fixture.backup(Drill.original, self.original)
        (self.original / "vaults/org/sources/recipe.md").write_text("New recipe\n")
        fixture.sync(self.binary, self.original)
        links = fixture.call(self.binary, self.original, "links", fixture.EVIDENCE)
        self.plan["evidence"] = [edge["to"] for edge in links["edges"]]
        shutil.rmtree(self.backup)
        fixture.backup(self.original, self.backup)
        self.assertEqual(self.check()["evidence"][0],
                         {"kind": "note", "link": "retained", "target": "changed"})

    def test_unsafe_paths(self):
        alias = self.work / "alias"
        alias.symlink_to(self.backup)
        self.check(2, backup=alias)
        self.check(2, backup=self.backup / "../backup")
        inside = self.backup / "exograph"
        shutil.copy(self.binary, inside)
        self.check(2, binary=inside)
        self.expect = self.backup / "expected.json"
        self.check(2)
        self.expect = self.work / "expected.json"
        self.plan["evidence"][0]["note"] = "../trial.md"
        self.check(2)

    def test_bad_config_does_not_echo_errors(self):
        (self.backup / "exograph.toml").write_text('schema = "synthetic"')
        self.check(2)

    def test_empty_evidence_does_not_pass(self):
        self.plan["evidence"] = []
        self.check(2)

    def test_links_and_special_files(self):
        org = self.backup / "vaults/org"
        outside = self.destination / "keep"
        for name, make in [
                ("escaped", lambda p: p.symlink_to(outside)),
                ("hardlink", lambda p: p.hardlink_to(outside)),
                (".git/objects/info/alternates", lambda p: p.write_text(str(outside))),
                (".git/commondir", lambda p: p.write_text(str(outside))),
                ("pipe", os.mkfifo)]:
            with self.subTest(name):
                path = org / name
                path.parent.mkdir(exist_ok=True)
                make(path)
                try:
                    self.check(2)
                finally:
                    path.unlink()

    def test_git_names_in_ordinary_refs(self):
        mirror = self.backup / "mirrors" / (fixture.REPO + ".git")
        for name in ("alternates", "commondir"):
            fixture.git(mirror, "branch", name, "HEAD")
        self.check(0)

    def test_interruption_and_isolation(self):
        for name in ("credentials", "index", "lock"):
            (self.backup / name).symlink_to(self.destination)
        marker = self.work / "ready"
        wrapper = self.work / "probe"
        wrapper.write_text(f"""#!/usr/bin/python3
import os, sys, time
from pathlib import Path
assert sys.argv[1:3] == ["sync", "--root"] and sys.argv[4:] == ["--no-fetch"]
root = Path(sys.argv[3])
assert set(p.name for p in root.iterdir()) == {{"exograph.toml", "vaults", "mirrors"}}
assert Path.cwd() == Path.home() == root.parent
assert not set(os.environ) & {{"EXOGRAPH_TOKEN", "SSH_AUTH_SOCK", "GIT_DIR"}}
print("synthetic", file=sys.stderr, flush=True)
marker = Path({str(marker)!r})
pending = marker.with_suffix(".tmp")
pending.write_text(str(root.parent))
pending.rename(marker)
time.sleep(90)
""")
        wrapper.chmod(0o700)
        # Like a Cargo build, the trusted executable has a second name.
        (self.work / "second-name").hardlink_to(wrapper)
        for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            with self.subTest(sig=sig):
                marker.unlink(missing_ok=True)
                with self.start(binary=wrapper) as proc:
                    for _ in range(1500):
                        if marker.exists() or proc.poll() is not None:
                            break
                        time.sleep(0.02)
                    self.assertTrue(marker.exists())
                    proc.send_signal(sig)
                    out, err = proc.communicate(timeout=30)
                self.assertEqual(proc.returncode, 130)
                self.assertNotIn(b"synthetic", out + err)
                self.assertFalse(Path(marker.read_text()).exists())

    def test_interrupt_during_cleanup(self):
        probe = self.work / "cleanup.py"
        marker = self.work / "cleanup"
        probe.write_text(f"""
import os, runpy, signal, sys
from pathlib import Path
def on_remove(event, args):
    if event == "shutil.rmtree":
        Path({str(marker)!r}).write_text(str(args[0]))
        os.kill(os.getpid(), signal.SIGTERM)
sys.addaudithook(on_remove)
runpy.run_path({str(HERE / 'drill.py')!r}, run_name="__main__")
""")
        self.check(0, script=probe)
        self.assertFalse(Path(marker.read_text()).exists())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    args, remaining = parser.parse_known_args()
    with tempfile.TemporaryDirectory() as home:
        os.environ.clear()
        os.environ.update(HOME=home, XDG_CONFIG_HOME=home, PATH=os.defpath, GIT_CONFIG_NOSYSTEM="1")
        Drill.seed(args.binary.resolve(strict=True), Path(home))
        unittest.main(argv=[sys.argv[0], *remaining])
