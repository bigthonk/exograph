"""Compare two local searches on the public eval/current pager question."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

import explain
from test_explain import BINARY, HERE


class Snapshots(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.env = dict(HOME=str(self.home), PATH=os.environ["PATH"],
                        GIT_CONFIG_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1")
        self.root = self.home / "memory"
        self.baseline = self.home / "before.json"
        self.fixture = HERE.parents[1] / "eval/current/root"
        shutil.copytree(self.fixture, self.root)
        self.org = self.root / "vaults/org"
        self.sync()

    def sync(self):
        result = subprocess.check_output(
            [BINARY, "sync", "--root", self.root, "--no-fetch"], env=self.env)
        self.assertTrue(json.loads(result)["ok"])

    def run_cli(self, action, *options, query="pager", note="operations.md", line=11,
                vault="org", caller=("--as", "agent:reader", "--for", "person:alex"),
                status=0, path=None):
        proc = subprocess.run(
            [sys.executable, HERE / "explain.py", "--binary", BINARY, "--root", self.root,
             *caller, "--vault", vault, "--note", note, "--line", str(line), action,
             path or self.baseline, *options, query],
            cwd=self.home, env=self.env, capture_output=True, text=True)
        self.assertEqual(proc.returncode, status, proc.stderr + proc.stdout)
        self.assertEqual(proc.stderr, "")
        if status:
            self.assertIn("unavailable", proc.stdout)
            return proc.stdout
        return json.loads(proc.stdout)

    def test_intervening_correction_in_another_note(self):
        day = ("--as-of", "2026-02-01")
        revisions = self.org / "revisions.md"
        revisions.unlink()
        self.sync()
        self.assertEqual(self.run_cli("--snapshot", *day)["rank"], 1)
        undated = self.home / "undated.json"
        self.run_cli("--snapshot", path=undated)
        shutil.copyfile(self.fixture / "vaults/org/revisions.md", revisions)
        self.sync()
        result = self.run_cli("--compare", *day)
        self.assertEqual(result["assessment"], "replacement")
        self.assertFalse(result["before"]["has_replacement"])
        self.assertTrue(result["now"]["has_replacement"])
        self.assertEqual(result["now"]["result"], "miss")
        self.assertEqual(result["changes"], ["replacement", "validity"])
        still_visible = self.run_cli("--compare", path=undated)
        self.assertEqual(still_visible["now"]["result"], "hit")
        self.assertEqual(still_visible["assessment"], "ambiguous")
        shutil.rmtree(self.root / "index")
        self.sync()
        self.assertEqual(self.run_cli("--compare", *day), result)

    def test_day_scope_and_multiple_changes(self):
        self.run_cli("--snapshot", "--as-of", "2026-01-31")
        day = self.run_cli("--compare", "--as-of", "2026-02-01")
        self.assertEqual(day["assessment"], "day_excluded")
        self.assertEqual(day["changes"], ["as_of"])
        earlier = self.run_cli("--compare", "--as-of", "2025-12-31")
        self.assertEqual(earlier["assessment"], "day_excluded")
        for flag, value in [("--path", "revisions.md"), ("--search-vault", "person/alex")]:
            scope = self.run_cli("--compare", flag, value, "--as-of", "2026-01-31")
            self.assertEqual(scope["assessment"], "scope_excluded")
            both = self.run_cli("--compare", flag, value, "--as-of", "2026-02-01")
            self.assertEqual(both["assessment"], "ambiguous")
        self.assertEqual(self.run_cli("--compare", "--mode", "literal",
                                      "--limit", "1")["assessment"], "ambiguous")

    def test_displacement_and_page_bound_in_either_direction(self):
        self.run_cli("--snapshot", "--limit", "1")
        for i in range(2):
            (self.org / f"extra{i}.md").write_text(f"# Pager {i}\n")
        self.sync()
        moved = self.run_cli("--compare", "--limit", "1")
        self.assertEqual(moved["assessment"], "rank_changed")
        self.assertEqual(moved["before"]["rank"], 1)
        self.assertEqual(moved["now"]["rank"], 3)
        self.assertEqual(moved["now"]["page"], 3)
        for i in range(2, 10):
            (self.org / f"extra{i}.md").write_text(f"# Pager {i}\n")
        self.sync()
        limited = self.run_cli("--compare", "--limit", "1")
        self.assertEqual(limited["assessment"], "incomplete")
        self.assertEqual(limited["now"]["page"], 10)
        self.assertEqual(limited["now"]["result"], "unknown")
        self.assertIsNone(limited["now"]["rank"])
        second = self.home / "limited.json"
        self.run_cli("--snapshot", "--limit", "1", path=second)
        self.assertEqual(self.run_cli("--compare", path=second)["assessment"], "incomplete")
        source = self.org / "operations.md"
        source.write_text(source.read_text().replace("Monday", "Thursday"))
        self.sync()
        changed = self.run_cli("--compare", "--limit", "1")
        self.assertEqual(changed["assessment"], "incomplete")
        self.assertEqual(changed["changes"], ["revision"])
        self.assertEqual(changed["now"]["result"], "unknown")

    def test_changed_mode_is_visible_on_a_complete_miss(self):
        query = "pager engineer"
        self.assertEqual(self.run_cli("--snapshot", query=query)["result"], "hit")
        report = self.run_cli("--compare", "--mode", "literal", query=query)
        self.assertEqual(report["changes"], ["mode"])
        self.assertEqual(report["now"]["result"], "miss")
        self.assertEqual(report["assessment"], "mode_changed")

    def test_changed_source_does_not_count_as_original_hit(self):
        self.run_cli("--snapshot")
        source = self.org / "operations.md"
        original = source.read_text()
        source.write_text(original.replace("Monday", "Thursday"))
        self.sync()
        result = self.run_cli("--compare")
        self.assertEqual(result["assessment"], "revision_changed")
        self.assertEqual(result["changes"], ["revision"])
        self.assertEqual(result["now"]["result"], "different_revision")
        self.assertIsNone(result["now"]["rank"])
        self.assertEqual(self.run_cli("--compare", "--path", "revisions.md")["assessment"],
                         "ambiguous")
        source.write_text(original.replace("duty engineer", "shift lead"))
        self.sync()
        # Editing the line itself also breaks the link from revisions.md.
        self.assertEqual(self.run_cli("--compare")["assessment"], "ambiguous")
        source.write_text(original.replace("pager alerts", "notifications"))
        self.sync()
        missed = self.run_cli("--compare")
        self.assertIn("revision", missed["changes"])
        self.assertEqual(missed["now"]["result"], "miss")
        self.assertIsNone(missed["now"]["rank"])

    def test_miss_baseline_cannot_establish_disappearance(self):
        day = ("--as-of", "2026-02-01")
        self.run_cli("--snapshot", *day)
        earlier = self.run_cli("--compare", "--as-of", "2026-01-31")
        self.assertEqual(earlier["assessment"], "no_baseline_hit")
        self.assertEqual(earlier["now"]["result"], "hit")
        source = self.org / "operations.md"
        source.write_text(source.read_text().replace("Monday", "Thursday"))
        self.sync()
        report = self.run_cli("--compare", *day)
        self.assertEqual(report["changes"], ["revision"])
        self.assertEqual(report["assessment"], "no_baseline_hit")
        self.assertEqual(report["now"]["result"], "miss")

    def test_no_hit_and_changed_page_size(self):
        self.run_cli("--snapshot", "--as-of", "2026-02-01")
        self.assertEqual(self.run_cli("--compare", "--as-of", "2026-02-01")["assessment"],
                         "no_baseline_hit")
        second = self.home / "second.json"
        self.run_cli("--snapshot", path=second)
        self.assertEqual(self.run_cli("--compare", path=second)["assessment"], "same_rank")
        self.assertEqual(self.run_cli("--compare", "--limit", "1", path=second)["assessment"],
                         "page_size_changed")

    def test_changed_reach_with_same_filters(self):
        self.run_cli("--snapshot")
        config = self.root / "exograph.toml"
        config.write_text(config.read_text().replace("teams = []", 'teams = ["support"]', 1))
        extra = self.root / "vaults/team/support"
        extra.mkdir(parents=True)
        (extra / "other.md").write_text("# Pager schedules\n")
        self.sync()
        report = self.run_cli("--compare")
        self.assertEqual(report["now"]["rank"], 2)
        self.assertEqual(report["changes"], ["searched_vaults"])
        self.assertEqual(report["assessment"], "ambiguous")
        self.assertNotIn("support", json.dumps(report))

    def test_incomplete_page_and_changed_read_leave_no_snapshot(self):
        ref = dict(vault="org", note="operations.md", lines=[11, 11])
        search = dict(query="pager", mode="words", limit=1, scope=["notes"])
        args = SimpleNamespace(query="pager", root=self.root, checksum=None,
                               snapshot=self.baseline, compare=None)
        loc = dict(ref, checksum="sha256:" + "a" * 64)
        read = dict(loc=loc, vaults=["org"], text="pager", truncated=False)
        page = dict(vaults=["org"], hits=[], more=False)
        for replies in [
            [read, dict(page, partial=[{"vault": "org", "note": "other.md"}])],
            [read, dict(page, more=True)],
            [read, dict(page, unindexed={"notes": True})],
            [read, page, dict(read, text="changed")],
        ]:
            server = Mock()
            server.call.side_effect = [(True, reply, 0) for reply in replies]
            with self.assertRaises(explain.Unavailable):
                explain.snapshot_report(server, search, ref, args, [])
            self.assertFalse(self.baseline.exists())

    def test_private_file_context_and_no_overwrite(self):
        saved = self.run_cli("--snapshot", "--path", "operations.md")
        self.assertEqual(self.baseline.stat().st_mode & 0o777, 0o600)
        original = self.baseline.read_text()
        for secret in ("pager", "engineer", "operations.md", "alex", "reader", str(self.home)):
            self.assertNotIn(secret, original + json.dumps(saved))
        self.assertEqual(self.run_cli("--compare", "--path", "operations.md")["assessment"],
                         "same_rank")
        self.assertEqual(self.run_cli("--compare")["changes"], ["path"])
        self.assertEqual(set(self.home.iterdir()), {self.root, self.baseline})
        error = self.run_cli("--snapshot", status=1)
        self.assertEqual(self.baseline.read_text(), original)
        self.assertEqual(self.run_cli("--snapshot", status=1, path=self.org / "copy.md"), error)
        self.assertFalse((self.org / "copy.md").exists())
        self.assertEqual(self.run_cli("--compare", "--checksum", "sha256:" + "0" * 64,
                                      status=1), error)
        for kwargs in (dict(query="rota"), dict(line=10), dict(caller=("--as", "agent:reader")),
                       dict(note="revisions.md"), dict(vault="person/alex")):
            self.assertEqual(self.run_cli("--compare", status=1, **kwargs), error)
        other = self.home / "other"
        shutil.copytree(self.fixture, other)
        self.root = other
        self.sync()
        self.assertEqual(self.run_cli("--compare", status=1), error)
        self.root = self.home / "memory"
        for invalid in ("{", "{}", "x" * 5000, original.replace('"hit"', '"miss"')):
            self.baseline.write_text(invalid)
            self.assertEqual(self.run_cli("--compare", status=1), error)

    def test_lost_access_is_opaque(self):
        config = self.root / "exograph.toml"
        original = config.read_text()
        config.write_text(original.replace("teams = []", 'teams = ["support"]', 1))
        private = self.root / "vaults/team/support"
        private.mkdir(parents=True, exist_ok=True)
        source = private / "operations.md"
        shutil.copyfile(self.org / "operations.md", source)
        self.sync()
        self.run_cli("--snapshot", vault="team/support")
        config.write_text(original)
        self.sync()
        hidden = self.run_cli("--compare", vault="team/support", status=1)
        self.assertTrue(source.exists())
        source.unlink()
        config.write_text(original.replace("teams = []", 'teams = ["support"]', 1))
        self.sync()
        missing = self.run_cli("--compare", vault="team/support", status=1)
        self.assertEqual(missing, hidden)
        self.assertNotIn("pager", missing)
        self.assertNotIn("support", missing)
        self.assertNotIn("deleted", missing)
        self.assertEqual(missing, self.run_cli("--snapshot", vault="person/sam",
                                               path=self.home / "hidden", status=1))
        self.assertFalse((self.home / "hidden").exists())


if __name__ == "__main__":
    unittest.main()
