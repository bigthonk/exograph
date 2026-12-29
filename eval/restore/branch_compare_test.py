#!/usr/bin/env python3
"""Colocated tests for eval/restore/branch_compare.py using synthetic fixtures."""

import argparse
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import branch_compare as bc  # noqa: E402
import run as fixture  # noqa: E402

BINARY: Path | None = None


def snapshot_tree(root: Path) -> dict[str, tuple]:
    """Capture modes, inodes, sizes, mtimes, ctimes, and SHA-256 digests of every entry."""
    state: dict[str, tuple] = {}
    for current, dirs, files in os.walk(root):
        dirs.sort()
        files.sort()
        cur = Path(current)
        for name in dirs + files:
            path = cur / name
            rel = str(path.relative_to(root))
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode):
                digest = ("symlink", os.readlink(path))
            elif stat.S_ISDIR(info.st_mode):
                digest = ("dir",)
            else:
                digest = ("file", sha256(path.read_bytes()).hexdigest())
            state[rel] = (
                stat.S_IMODE(info.st_mode),
                info.st_ino,
                info.st_nlink,
                info.st_size,
                info.st_mtime_ns,
                info.st_ctime_ns,
                digest,
            )
    return state


def flip_branches(obj):
    """Recursively swap 'left' and 'right' branch labels to verify reversal invariance."""
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k == "left":
                out["right"] = flip_branches(v)
            elif k == "right":
                out["left"] = flip_branches(v)
            elif k == "left_checksum":
                out["right_checksum"] = flip_branches(v)
            elif k == "right_checksum":
                out["left_checksum"] = flip_branches(v)
            elif k == "branch" and v in ("left", "right"):
                out[k] = "right" if v == "left" else "left"
            else:
                out[k] = flip_branches(v)
        return out
    if isinstance(obj, list):
        return [flip_branches(item) for item in obj]
    return obj


class PureHelpers(unittest.TestCase):
    def test_predecessor_conflict_classification_is_symmetric(self):
        rel_sets = [
            set(),
            {"endorses"},
            {"supersedes"},
            {"contradicts"},
            {"endorses", "supersedes"},
            {"endorses", "contradicts"},
            {"supersedes", "contradicts"},
            {"endorses", "supersedes", "contradicts"},
        ]
        for left in rel_sets:
            for right in rel_sets:
                self.assertEqual(
                    bc.classify_predecessor_conflict(left, right),
                    bc.classify_predecessor_conflict(right, left),
                    (left, right),
                )
        self.assertEqual(
            bc.classify_predecessor_conflict({"supersedes"}, {"endorses"}),
            "correction_vs_endorsement",
        )
        self.assertEqual(
            bc.classify_predecessor_conflict({"supersedes"}, {"supersedes"}),
            "competing_corrections",
        )
        self.assertIsNone(bc.classify_predecessor_conflict({"endorses"}, {"endorses"}))

    def test_text_prefix_boundary(self):
        self.assertTrue(bc.is_text_prefix("a\nb\n", "a\nb\nc\n"))
        self.assertTrue(bc.is_text_prefix("a\nb", "a\nb\nc\n"))
        self.assertTrue(bc.is_text_prefix("a\nb", "a\nb"))
        self.assertFalse(bc.is_text_prefix("a\nb", "a\nbc\n"))
        self.assertFalse(bc.is_text_prefix("a\nb\n", "a\nc\n"))


class BranchComparison(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raw = BINARY or (Path(os.environ["EXOGRAPH"]) if os.environ.get("EXOGRAPH") else None)
        if raw is None:
            raise unittest.SkipTest("pass --binary or set EXOGRAPH to run end-to-end tests")
        cls.binary = raw.resolve(strict=True)

    def make_env_root(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        return home

    def seed_base(self, home: Path):
        """Create a clean stopped common snapshot with Alice's private note and Scout's decision."""
        original = home / "original"
        upstream = home / "upstream"
        old_env = os.environ.copy()
        try:
            for k in list(os.environ):
                if k.startswith("GIT_"):
                    del os.environ[k]
            os.environ.update(HOME=str(home), XDG_CONFIG_HOME=str(home), GIT_CONFIG_NOSYSTEM="1")
            private, shared, anchor, head = fixture.seed(self.binary, original, upstream)
            current = anchor.split("@")[0] + "@" + head
            base = home / "base"
            fixture.backup(original, base)
            return base, private, shared, anchor, current, head
        finally:
            os.environ.clear()
            os.environ.update(old_env)

    def clone_branch(self, source: Path, dest: Path, head: str):
        old_env = os.environ.copy()
        try:
            for k in list(os.environ):
                if k.startswith("GIT_"):
                    del os.environ[k]
            os.environ.update(HOME=str(dest.parent), XDG_CONFIG_HOME=str(dest.parent),
                              GIT_CONFIG_NOSYSTEM="1")
            fixture.backup(source, dest)
            fixture.rebuild(self.binary, dest, head)
        finally:
            os.environ.clear()
            os.environ.update(old_env)

    def append_obs(self, root: Path, note_target: dict, observations: list[dict], *,
                   person: str = "alice", expected_checksum: str | None = None,
                   title: str | None = None):
        args = dict(note_target, verbosity="detailed", observations=observations)
        if expected_checksum is not None:
            args["expected_checksum"] = expected_checksum
        if title is not None:
            args["title"] = title
        receipt = fixture.call(self.binary, root, "note_append", args, person)
        fixture.sync(self.binary, root)
        return receipt

    def run_compare(
        self,
        *,
        base: Path | None,
        left: Path,
        right: Path,
        person: str = "alice",
        vault: str = "org",
        note: str = "timing.md",
        expected_status: int = 1,
        check_unchanged: bool = True,
    ) -> dict:
        snapshots = {}
        if check_unchanged:
            for label, path in (("base", base), ("left", left), ("right", right)):
                if path is not None and path.exists() and path.is_dir():
                    snapshots[label] = snapshot_tree(path)

        before_tmp = set(Path("/tmp").glob("exograph-branch-compare-*"))
        identity = person if ":" in person else f"person:{person}"
        cmd = [
            sys.executable, "-IB", str(HERE / "branch_compare.py"),
            "--binary", str(self.binary),
            "--as", identity,
            "--left", str(left),
            "--right", str(right),
            "--vault", vault,
            "--note", note,
        ]
        if base is not None:
            cmd.extend(["--base", str(base)])
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        after_tmp = set(Path("/tmp").glob("exograph-branch-compare-*"))
        self.assertEqual(after_tmp - before_tmp, set(), "temporary scratch directory leaked")

        if check_unchanged:
            for label, before_state in snapshots.items():
                path = {"base": base, "left": left, "right": right}[label]
                assert path is not None
                self.assertEqual(snapshot_tree(path), before_state, f"{label} copy was modified")

        self.assertEqual(proc.returncode, expected_status, f"stdout={proc.stdout}\nstderr={proc.stderr}")
        self.assertEqual(proc.stderr, "", proc.stderr)
        return json.loads(proc.stdout)

    def test_independent_additions_and_competing_same_line_corrections_reversed(self):
        home = self.make_env_root()
        base, private, shared, anchor, current, head = self.seed_base(home)
        base_line_id = shared["written"][0]["line_id"]

        left = home / "left"
        right = home / "right"
        self.clone_branch(base, left, head)
        self.clone_branch(base, right, head)

        # Independent additions on each branch.
        l_add = self.append_obs(
            left, fixture.SHARED,
            [{"category": "fact", "text": "Left oven ran warm.", "provenance": "stated",
              "unsourced": "Left kitchen log"}],
            person="alice", expected_checksum=shared["checksum"],
        )
        r_add = self.append_obs(
            right, fixture.SHARED,
            [{"category": "fact", "text": "Right batch used dark pan.", "provenance": "stated",
              "unsourced": "Right kitchen log"}],
            person="bob", expected_checksum=shared["checksum"],
        )

        # Competing same-line corrections targeting the same common predecessor line.
        l_corr = self.append_obs(
            left, fixture.SHARED,
            [{"category": "supersedes",
              "text": f"Use 14 minutes {current} [[Timing#^{base_line_id}]]",
              "provenance": "inferred", "unsourced": "Left trial"}],
            person="alice", expected_checksum=l_add["checksum"],
        )
        r_corr = self.append_obs(
            right, fixture.SHARED,
            [{"category": "supersedes",
              "text": f"Use 16 minutes {current} [[Timing#^{base_line_id}]]",
              "provenance": "inferred", "unsourced": "Right trial"}],
            person="bob", expected_checksum=r_add["checksum"],
        )

        # Capture exact file checksums before comparison.
        left_note_sha = sha256((left / "vaults/org/timing.md").read_bytes()).hexdigest()
        right_note_sha = sha256((right / "vaults/org/timing.md").read_bytes()).hexdigest()
        base_note_sha = sha256((base / "vaults/org/timing.md").read_bytes()).hexdigest()

        report_lr = self.run_compare(base=base, left=left, right=right, person="alice", expected_status=1)
        report_rl = self.run_compare(base=base, left=right, right=left, person="alice", expected_status=1)

        # Source checksums strictly preserved.
        self.assertEqual(sha256((left / "vaults/org/timing.md").read_bytes()).hexdigest(), left_note_sha)
        self.assertEqual(sha256((right / "vaults/org/timing.md").read_bytes()).hexdigest(), right_note_sha)
        self.assertEqual(sha256((base / "vaults/org/timing.md").read_bytes()).hexdigest(), base_note_sha)

        # Verify shared occurrences, one-sided additions, and competing corrections conflict.
        self.assertEqual(report_lr["status"], "review_required")
        self.assertFalse(report_lr["conclusions_withheld"])
        self.assertTrue(report_lr["ancestor"]["verified"])

        self.assertEqual(len(report_lr["shared_occurrences"]), 1)
        self.assertEqual(report_lr["shared_occurrences"][0]["origin"], "common_snapshot")
        self.assertEqual(report_lr["shared_occurrences"][0]["write_id"], shared["write_id"])
        self.assertEqual(report_lr["shared_occurrences"][0]["evidence_count"], 3)

        self.assertEqual(len(report_lr["one_sided_changes"]), 2)
        self.assertEqual({c["change_kind"] for c in report_lr["one_sided_changes"]}, {"addition"})
        self.assertEqual(
            {c["occurrence"]["write_id"] for c in report_lr["one_sided_changes"]},
            {l_add["write_id"], r_add["write_id"]},
        )

        self.assertEqual(len(report_lr["conflicts"]), 1)
        conflict = report_lr["conflicts"][0]
        self.assertEqual(conflict["conflict_kind"], "competing_corrections")
        self.assertEqual(conflict["predecessor"]["line_id"], base_line_id)
        self.assertEqual(conflict["predecessor"]["write_id"], shared["write_id"])
        self.assertTrue(conflict["predecessor"]["in_common_snapshot"])
        self.assertEqual(len(conflict["predecessor"]["evidence"]), 3)
        self.assertTrue(conflict["proposed_review"]["never_retarget_endorsement"])
        self.assertEqual(
            {e["occurrence"]["write_id"] for e in conflict["entries"]},
            {l_corr["write_id"], r_corr["write_id"]},
        )
        for entry in conflict["entries"]:
            self.assertEqual(entry["relation"], "supersedes")
            self.assertEqual(entry["occurrence"]["author"]["origin"], "record")
            self.assertEqual(entry["occurrence"]["provenance"], "inferred")
            self.assertIn("evidence", entry["occurrence"])

        # Exact symmetry under input reversal!
        self.assertEqual(flip_branches(report_lr), report_rl)

    def test_correction_vs_endorsement_cross_note_and_same_note(self):
        # Subtest 1: cross-note endorsement (org/review.md endorses org/timing.md#^L0)
        # while the other branch supersedes L0 in org/timing.md.
        home = self.make_env_root()
        base, private, shared, anchor, current, head = self.seed_base(home)
        base_line_id = shared["written"][0]["line_id"]

        left = home / "left"
        right = home / "right"
        self.clone_branch(base, left, head)
        self.clone_branch(base, right, head)

        old_env = os.environ.copy()
        try:
            os.environ.update(HOME=str(home), XDG_CONFIG_HOME=str(home), GIT_CONFIG_NOSYSTEM="1")
            corr = fixture.scout_write(self.binary, left, current, shared)
            fixture.sync(self.binary, left)
            approval = fixture.endorse(self.binary, right, shared)
            fixture.sync(self.binary, right)
        finally:
            os.environ.clear()
            os.environ.update(old_env)

        report_lr = self.run_compare(base=base, left=left, right=right, person="alice", expected_status=1)
        report_rl = self.run_compare(base=base, left=right, right=left, person="alice", expected_status=1)

        self.assertEqual(report_lr["ancestor"]["related_notes"], ["review.md"])
        self.assertEqual(len(report_lr["conflicts"]), 1)
        conflict = report_lr["conflicts"][0]
        self.assertEqual(conflict["conflict_kind"], "correction_vs_endorsement")
        self.assertEqual(conflict["predecessor"]["line_id"], base_line_id)
        self.assertTrue(conflict["proposed_review"]["never_retarget_endorsement"])
        self.assertEqual(len(conflict["proposed_review"]["endorsement_targets"]), 1)
        end_target = conflict["proposed_review"]["endorsement_targets"][0]
        self.assertEqual(end_target["endorsement_note"], "review.md")
        self.assertEqual(end_target["endorsement_write_id"], approval["write_id"])
        self.assertEqual(end_target["endorsed_revision_line_id"], base_line_id)
        self.assertEqual(end_target["endorsed_revision_write_id"], shared["write_id"])
        self.assertTrue(end_target["applies_only_to_endorsed_revision"])

        # Scout's correction in left carries Alice's 3 served evidence targets.
        corr_entry = [e for e in conflict["entries"] if e["relation"] == "supersedes"][0]
        self.assertEqual(corr_entry["occurrence"]["write_id"], corr["write_id"])
        self.assertEqual(corr_entry["occurrence"]["evidence_count"], 3)

        self.assertEqual(flip_branches(report_lr), report_rl)

        # Subtest 2: same-note endorsement inside org/timing.md.
        right_same = home / "right_same"
        self.clone_branch(base, right_same, head)
        same_end = self.append_obs(
            right_same, fixture.SHARED,
            [{"category": "endorsed", "text": f"Approved inline [[Timing#^{base_line_id}]]",
              "provenance": "stated", "unsourced": "Kitchen check"}],
            person="bob", expected_checksum=shared["checksum"],
        )
        same_lr = self.run_compare(base=base, left=left, right=right_same, person="bob", expected_status=1)
        same_rl = self.run_compare(base=base, left=right_same, right=left, person="bob", expected_status=1)
        self.assertEqual(len(same_lr["conflicts"]), 1)
        self.assertEqual(same_lr["conflicts"][0]["conflict_kind"], "correction_vs_endorsement")
        self.assertEqual(
            same_lr["conflicts"][0]["proposed_review"]["endorsement_targets"][0]["endorsement_write_id"],
            same_end["write_id"],
        )
        self.assertEqual(flip_branches(same_lr), same_rl)

    def test_base_endorsement_with_one_sided_correction_never_retargets(self):
        home = self.make_env_root()
        original = home / "original"
        upstream = home / "upstream"
        old_env = os.environ.copy()
        try:
            for k in list(os.environ):
                if k.startswith("GIT_"):
                    del os.environ[k]
            os.environ.update(HOME=str(home), XDG_CONFIG_HOME=str(home), GIT_CONFIG_NOSYSTEM="1")
            _, shared, anchor, head = fixture.seed(self.binary, original, upstream)
            current = anchor.split("@")[0] + "@" + head
            base_approval = fixture.endorse(self.binary, original, shared)
            fixture.sync(self.binary, original)
            base = home / "base"
            fixture.backup(original, base)
        finally:
            os.environ.clear()
            os.environ.update(old_env)

        left = home / "left"
        right = home / "right"
        self.clone_branch(base, left, head)
        self.clone_branch(base, right, head)

        old_env = os.environ.copy()
        try:
            os.environ.update(HOME=str(home), XDG_CONFIG_HOME=str(home), GIT_CONFIG_NOSYSTEM="1")
            fixture.scout_write(self.binary, left, current, shared)
            fixture.sync(self.binary, left)
        finally:
            os.environ.clear()
            os.environ.update(old_env)

        report = self.run_compare(base=base, left=left, right=right, person="alice", expected_status=1)
        self.assertEqual(report["conflicts"], [])
        self.assertEqual(len(report["shared_occurrences"]), 2)  # L0 in timing.md + E0 in review.md
        self.assertEqual(len(report["one_sided_changes"]), 1)
        change = report["one_sided_changes"][0]
        self.assertEqual(change["change_kind"], "correction")
        self.assertFalse(change["review"]["apply_existing_endorsements_to_new_revision"])
        self.assertTrue(change["review"]["never_retarget_endorsement"])
        self.assertEqual(len(change["existing_predecessor_endorsements"]), 1)
        self.assertEqual(
            change["existing_predecessor_endorsements"][0]["endorsement_write_id"],
            base_approval["write_id"],
        )

    def test_duplicate_looking_independent_writes_and_reversal(self):
        home = self.make_env_root()
        base, _, shared, _, _, head = self.seed_base(home)
        left = home / "left"
        right = home / "right"
        self.clone_branch(base, left, head)
        self.clone_branch(base, right, head)

        fact = {"category": "fact", "text": "Check the timer twice.",
                "provenance": "stated", "unsourced": "Fixture"}
        l_dup = self.append_obs(left, fixture.SHARED, [fact], person="bob", expected_checksum=shared["checksum"])
        r_dup = self.append_obs(right, fixture.SHARED, [fact], person="bob", expected_checksum=shared["checksum"])
        self.assertNotEqual(l_dup["write_id"], r_dup["write_id"])

        report_lr = self.run_compare(base=base, left=left, right=right, person="bob", expected_status=1)
        report_rl = self.run_compare(base=base, left=right, right=left, person="bob", expected_status=1)

        self.assertEqual(len(report_lr["shared_occurrences"]), 1)
        self.assertEqual(report_lr["one_sided_changes"], [])
        self.assertEqual(len(report_lr["conflicts"]), 1)
        self.assertEqual(report_lr["conflicts"][0]["conflict_kind"], "independent_duplicate_write")
        self.assertTrue(report_lr["conflicts"][0]["duplicate_body_across_writes"])
        self.assertEqual(flip_branches(report_lr), report_rl)

    def test_no_divergence_and_post_base_shared_write(self):
        home = self.make_env_root()
        base, _, shared, _, _, head = self.seed_base(home)
        left = home / "left"
        right = home / "right"
        self.clone_branch(base, left, head)
        self.clone_branch(base, right, head)

        # Identical unmodified copies of base -> exit 0, no_divergence.
        clean = self.run_compare(base=base, left=left, right=right, person="bob", expected_status=0)
        self.assertEqual(clean["status"], "no_divergence")
        self.assertFalse(clean["conclusions_withheld"])
        self.assertEqual(clean["conflicts"], [])
        self.assertEqual(clean["one_sided_changes"], [])
        self.assertEqual(len(clean["shared_occurrences"]), 1)

        # Record a post-base write, then branch from that intermediate point -> still no_divergence.
        fact = {"category": "fact", "text": "Shared post-base check.",
                "provenance": "stated", "unsourced": "Fixture"}
        post = self.append_obs(left, fixture.SHARED, [fact], person="bob", expected_checksum=shared["checksum"])
        right2 = home / "right2"
        self.clone_branch(left, right2, head)

        shared_post = self.run_compare(base=base, left=left, right=right2, person="bob", expected_status=0)
        self.assertEqual(shared_post["status"], "no_divergence")
        self.assertEqual(
            [o["origin"] for o in shared_post["shared_occurrences"]],
            ["common_snapshot", "post_base_shared_write"],
        )
        self.assertEqual(shared_post["shared_occurrences"][1]["write_id"], post["write_id"])

    def test_contradiction_conflicts_symmetric(self):
        home = self.make_env_root()
        base, _, shared, _, current, head = self.seed_base(home)
        base_line_id = shared["written"][0]["line_id"]

        # Branch A: contradiction, Branch B: endorsement, Branch C: correction, Branch D: contradiction
        b_contra1 = home / "contra1"
        b_contra2 = home / "contra2"
        b_endorse = home / "endorse"
        b_corr = home / "corr"
        for branch in (b_contra1, b_contra2, b_endorse, b_corr):
            self.clone_branch(base, branch, head)

        self.append_obs(
            b_contra1, fixture.SHARED,
            [{"category": "contradiction", "text": f"Timer failed at 12m [[Timing#^{base_line_id}]]",
              "provenance": "stated", "unsourced": "Oven log 1"}],
            person="bob", expected_checksum=shared["checksum"],
        )
        self.append_obs(
            b_contra2, fixture.SHARED,
            [{"category": "contradiction", "text": f"Crust burned at 12m [[Timing#^{base_line_id}]]",
              "provenance": "stated", "unsourced": "Oven log 2"}],
            person="alice", expected_checksum=shared["checksum"],
        )
        self.append_obs(
            b_endorse, fixture.SHARED,
            [{"category": "endorsed", "text": f"Confirmed 12m [[Timing#^{base_line_id}]]",
              "provenance": "stated", "unsourced": "Kitchen check"}],
            person="bob", expected_checksum=shared["checksum"],
        )
        self.append_obs(
            b_corr, fixture.SHARED,
            [{"category": "supersedes", "text": f"Use 15m {current} [[Timing#^{base_line_id}]]",
              "provenance": "inferred", "unsourced": "Trial"}],
            person="alice", expected_checksum=shared["checksum"],
        )

        pairs = [
            (b_corr, b_contra1, "correction_vs_contradiction"),
            (b_endorse, b_contra1, "endorsement_vs_contradiction"),
            (b_contra1, b_contra2, "competing_contradictions"),
        ]
        for left_b, right_b, expected_kind in pairs:
            with self.subTest(expected_kind=expected_kind):
                lr = self.run_compare(base=base, left=left_b, right=right_b, person="bob", expected_status=1)
                rl = self.run_compare(base=base, left=right_b, right=left_b, person="bob", expected_status=1)
                self.assertEqual(len(lr["conflicts"]), 1)
                self.assertEqual(lr["conflicts"][0]["conflict_kind"], expected_kind)
                self.assertEqual(flip_branches(lr), rl)

    def test_access_boundaries_bob_vs_alice_and_private_probe(self):
        home = self.make_env_root()
        base, private, shared, _, current, head = self.seed_base(home)
        left = home / "left"
        right = home / "right"
        self.clone_branch(base, left, head)
        self.clone_branch(base, right, head)

        old_env = os.environ.copy()
        try:
            os.environ.update(HOME=str(home), XDG_CONFIG_HOME=str(home), GIT_CONFIG_NOSYSTEM="1")
            fixture.scout_write(self.binary, left, current, shared)
            fixture.sync(self.binary, left)
            fixture.endorse(self.binary, right, shared)
            fixture.sync(self.binary, right)
        finally:
            os.environ.clear()
            os.environ.update(old_env)

        # Place an unsafe broken symlink inside Alice's private vault in left:
        # Bob's comparison of org/timing.md must NEVER open vaults/person/alice, so it still succeeds.
        broken_link = left / "vaults/person/alice/broken_symlink"
        broken_link.symlink_to("/nonexistent/target")

        bob_report = self.run_compare(base=base, left=left, right=right, person="bob", expected_status=1)
        bob_text = json.dumps(bob_report)
        for secret in ("person/alice", "trial.md", "saffron", private["checksum"]):
            self.assertNotIn(secret, bob_text)
        # Bob sees only the two public evidence targets (recipe + code pin), not Alice's private trial.
        self.assertEqual(bob_report["shared_occurrences"][0]["evidence_count"], 2)
        corr_entry = [e for e in bob_report["conflicts"][0]["entries"] if e["relation"] == "supersedes"][0]
        self.assertEqual(corr_entry["occurrence"]["evidence_count"], 2)

        # Remove the broken symlink so Alice can stage her own vault cleanly.
        broken_link.unlink()
        alice_report = self.run_compare(base=base, left=left, right=right, person="alice", expected_status=1)
        self.assertEqual(alice_report["shared_occurrences"][0]["evidence_count"], 3)
        alice_corr = [e for e in alice_report["conflicts"][0]["entries"] if e["relation"] == "supersedes"][0]
        self.assertEqual(alice_corr["occurrence"]["evidence_count"], 3)
        self.assertTrue(any(ev.get("vault") == "person/alice" for ev in alice_corr["occurrence"]["evidence"]))

        # Bob querying Alice's private vault: existing vs non-existing notes produce identical access_denied!
        denied_exists = self.run_compare(
            base=base, left=left, right=right, person="bob",
            vault="person/alice", note="trial.md", expected_status=2,
        )
        denied_missing = self.run_compare(
            base=base, left=left, right=right, person="bob",
            vault="person/alice", note="does-not-exist.md", expected_status=2,
        )
        self.assertEqual(denied_exists["status"], "withheld")
        self.assertEqual(denied_exists["withheld_reasons"], ["access_denied"])
        self.assertEqual(denied_missing["withheld_reasons"], ["access_denied"])
        self.assertEqual(denied_exists["withheld_detail"], denied_missing["withheld_detail"])

        # Unknown identity -> access_denied.
        unknown = self.run_compare(base=base, left=left, right=right, person="carol", expected_status=2)
        self.assertEqual(unknown["withheld_reasons"], ["access_denied"])

        # Credentials directory (including broken symlinks or secret markers) is never touched or leaked.
        for copy_dir in (base, left, right):
            cred_dir = copy_dir / "credentials"
            cred_dir.mkdir(exist_ok=True)
            (cred_dir / "synthetic-token").write_text("SECRET_CREDENTIAL_MARKER\n")
            (cred_dir / "dangling").symlink_to("/nonexistent/cred")
        cred_report = self.run_compare(base=base, left=left, right=right, person="bob", expected_status=1)
        self.assertNotIn("SECRET_CREDENTIAL_MARKER", json.dumps(cred_report))

    def test_withhold_without_verified_ancestor(self):
        home = self.make_env_root()
        base, _, shared, _, current, head = self.seed_base(home)
        left = home / "left"
        right = home / "right"
        self.clone_branch(base, left, head)
        self.clone_branch(base, right, head)

        # 1. Missing --base argument -> withheld (missing_ancestor).
        no_base = self.run_compare(base=None, left=left, right=right, person="alice", expected_status=2)
        self.assertEqual(no_base["status"], "withheld")
        self.assertTrue(no_base["conclusions_withheld"])
        self.assertEqual(no_base["withheld_reasons"], ["missing_ancestor"])

        # 2. Unrelated --base from a separate seed (different write_id) -> unverified_ancestor.
        other_home = self.make_env_root()
        unrelated_base, _, _, _, _, _ = self.seed_base(other_home)
        unrel = self.run_compare(base=unrelated_base, left=left, right=right, person="alice", expected_status=2)
        self.assertEqual(unrel["withheld_reasons"], ["unverified_ancestor"])

        # 3. Newer snapshot passed as --base (swapped base and left) -> unverified_ancestor.
        self.append_obs(
            left, fixture.SHARED,
            [{"category": "fact", "text": "Newer line in left.", "provenance": "stated",
              "unsourced": "Fixture"}],
            person="bob", expected_checksum=shared["checksum"],
        )
        swapped = self.run_compare(base=left, left=base, right=right, person="alice", expected_status=2)
        self.assertEqual(swapped["withheld_reasons"], ["unverified_ancestor"])

        # 4. Tampered base line edited in right -> unverified_ancestor.
        tampered = home / "tampered"
        self.clone_branch(base, tampered, head)
        note_path = tampered / "vaults/org/timing.md"
        note_path.write_text(note_path.read_text().replace("earlier timer", "edited timer"))
        edit_res = self.run_compare(base=base, left=left, right=tampered, person="alice", expected_status=2)
        self.assertEqual(edit_res["withheld_reasons"], ["unverified_ancestor"])

        # 5. Tampered private read log on base observation -> Alice catches ancestor evidence mismatch!
        bad_read_log = home / "bad_read_log"
        self.clone_branch(base, bad_read_log, head)
        read_log_path = fixture.log_file(bad_read_log, "person/alice", shared["write_id"])
        read_entry = json.loads(read_log_path.read_bytes())
        read_entry["notes"][0]["checksum"] = "sha256:" + "0" * 64
        read_log_path.write_text(json.dumps(read_entry) + "\n")
        ev_mismatch = self.run_compare(base=base, left=left, right=bad_read_log, person="alice", expected_status=2)
        self.assertEqual(ev_mismatch["withheld_reasons"], ["unverified_ancestor"])

        # 6. Missing target note in base (accessible vault, clean rebuild) -> missing_target_note.
        missing_note_base = home / "missing_note_base"
        self.clone_branch(base, missing_note_base, head)
        (missing_note_base / "vaults/org/timing.md").unlink()
        miss = self.run_compare(base=missing_note_base, left=left, right=right, person="bob", expected_status=2)
        self.assertEqual(miss["withheld_reasons"], ["missing_target_note"])

    def test_distinguish_missing_data_from_negative_result(self):
        home = self.make_env_root()
        base, _, shared, _, _, head = self.seed_base(home)
        left = home / "left"
        right = home / "right"
        self.clone_branch(base, left, head)
        self.clone_branch(base, right, head)

        # 1. Lost write log on a post-base write -> incomplete_lineage (NOT no_divergence).
        r_fact = self.append_obs(
            right, fixture.SHARED,
            [{"category": "fact", "text": "Post-base note whose log disappears.",
              "provenance": "stated", "unsourced": "Fixture"}],
            person="bob", expected_checksum=shared["checksum"],
        )
        fixture.log_file(right, "org", r_fact["write_id"]).unlink()
        inc = self.run_compare(base=base, left=left, right=right, person="bob", expected_status=2)
        self.assertEqual(inc["status"], "withheld")
        self.assertEqual(inc["withheld_reasons"], ["incomplete_lineage"])
        self.assertEqual(len(inc["incomplete_lineage"]), 1)
        self.assertEqual(inc["incomplete_lineage"][0]["branch"], "right")
        self.assertIn("write_id", inc["incomplete_lineage"][0]["missing"])

        # 2. Damaged mirror in a copy -> incomplete_rebuild (NOT no_divergence or missing_target_note).
        bad_mirror = home / "bad_mirror"
        self.clone_branch(base, bad_mirror, head)
        shutil.rmtree(bad_mirror / "mirrors")
        rebuilt = self.run_compare(base=base, left=left, right=bad_mirror, person="bob", expected_status=2)
        self.assertEqual(rebuilt["withheld_reasons"], ["incomplete_rebuild"])

        # 3. Non-observation prose appended to left -> review_required (NOT no_divergence).
        prose_left = home / "prose_left"
        clean_right = home / "clean_right"
        self.clone_branch(base, prose_left, head)
        self.clone_branch(base, clean_right, head)
        with (prose_left / "vaults/org/timing.md").open("a", encoding="utf-8") as handle:
            handle.write("\nFreeform follow-up paragraph.\n")
        prose_lr = self.run_compare(base=base, left=prose_left, right=clean_right, person="bob", expected_status=1)
        prose_rl = self.run_compare(base=base, left=clean_right, right=prose_left, person="bob", expected_status=1)
        self.assertEqual(prose_lr["status"], "review_required")
        self.assertEqual(len(prose_lr["non_observation_changes"]), 1)
        self.assertEqual(flip_branches(prose_lr), prose_rl)

        # 4. Hand-written observation without write log or recorded author -> incomplete_lineage.
        manual_right = home / "manual_right"
        self.clone_branch(base, manual_right, head)
        with (manual_right / "vaults/org/timing.md").open("a", encoding="utf-8") as handle:
            handle.write("- [fact] Unlogged manual observation #stated (unsourced - hand edit) (2026-12-29)\n")
        manual_res = self.run_compare(base=base, left=left, right=manual_right, person="bob", expected_status=2)
        self.assertEqual(manual_res["withheld_reasons"], ["incomplete_lineage"])
        self.assertEqual(len(manual_res["incomplete_lineage"]), 1)
        self.assertEqual(set(manual_res["incomplete_lineage"][0]["missing"]), {"write_id", "recorded_author"})

        # 5. Unresolved pointer in a one-sided correction surfaces unresolved_pointers cleanly.
        unres_left = home / "unres_left"
        clean_r = home / "clean_r"
        self.clone_branch(base, unres_left, head)
        self.clone_branch(base, clean_r, head)
        self.append_obs(
            unres_left, fixture.SHARED,
            [{"category": "supersedes", "text": "Typo target [[Timing#^deadbeef0000]]",
              "provenance": "stated", "unsourced": "Fixture"}],
            person="bob", expected_checksum=shared["checksum"],
        )
        unres_rep = self.run_compare(base=base, left=unres_left, right=clean_r, person="bob", expected_status=1)
        self.assertEqual(len(unres_rep["one_sided_changes"]), 1)
        occ = unres_rep["one_sided_changes"][0]["occurrence"]
        self.assertEqual(len(occ["unresolved_pointers"]), 1)
        self.assertFalse(occ["unresolved_pointers"][0]["resolved"])
        self.assertIn("did not resolve", unres_rep["one_sided_changes"][0]["review"]["guidance"])

    def test_conflicting_attribution_same_write_id_different_payload(self):
        home = self.make_env_root()
        base, _, shared, _, _, head = self.seed_base(home)
        left = home / "left"
        right = home / "right"
        self.clone_branch(base, left, head)
        self.clone_branch(base, right, head)

        l_rec = self.append_obs(
            left, fixture.SHARED,
            [{"category": "fact", "text": "Payload alpha.", "provenance": "stated",
              "unsourced": "Fixture"}],
            person="bob", expected_checksum=shared["checksum"],
        )
        r_rec = self.append_obs(
            right, fixture.SHARED,
            [{"category": "fact", "text": "Payload beta.", "provenance": "stated",
              "unsourced": "Fixture"}],
            person="bob", expected_checksum=shared["checksum"],
        )
        # Simulate write_id reuse with a different payload by moving right's write log onto left's write_id.
        r_log = fixture.log_file(right, "org", r_rec["write_id"])
        entry = json.loads(r_log.read_bytes())
        l_session = l_rec["write_id"].split(".")[0]
        entry["id"] = l_rec["write_id"]
        entry["session"] = l_session
        new_log = r_log.parent / f"{l_session}.jsonl"
        new_log.write_text(json.dumps(entry) + "\n")
        if new_log != r_log:
            r_log.unlink()

        lr = self.run_compare(base=base, left=left, right=right, person="bob", expected_status=1)
        rl = self.run_compare(base=base, left=right, right=left, person="bob", expected_status=1)
        self.assertEqual(len(lr["conflicts"]), 1)
        self.assertEqual(lr["conflicts"][0]["conflict_kind"], "conflicting_attribution")
        self.assertEqual(flip_branches(lr), rl)

    def test_unsafe_inputs_rejected(self):
        home = self.make_env_root()
        base, _, _, _, _, head = self.seed_base(home)
        left = home / "left"
        right = home / "right"
        self.clone_branch(base, left, head)
        self.clone_branch(base, right, head)

        # Same directory for left and right.
        same = self.run_compare(base=base, left=left, right=left, person="bob", expected_status=2)
        self.assertEqual(same["withheld_reasons"], ["invalid_input"])

        # Symlinked branch root.
        sym = home / "sym_right"
        sym.symlink_to(right)
        sym_res = self.run_compare(base=base, left=left, right=sym, person="bob",
                                   expected_status=2, check_unchanged=False)
        self.assertEqual(sym_res["withheld_reasons"], ["invalid_input"])

        # Hardlinked file inside branch root.
        hard_right = home / "hard_right"
        self.clone_branch(base, hard_right, head)
        alias = home / "hard_alias.md"
        alias.hardlink_to(hard_right / "vaults/org/timing.md")
        hard_res = self.run_compare(base=base, left=left, right=hard_right, person="bob", expected_status=2)
        self.assertEqual(hard_res["withheld_reasons"], ["invalid_input"])

        # Nested branch directory inside base.
        nested_base = home / "nested_base"
        self.clone_branch(base, nested_base, head)
        nested_left = nested_base / "child_left"
        self.clone_branch(base, nested_left, head)
        nest_res = self.run_compare(base=nested_base, left=nested_left, right=right,
                                    person="bob", expected_status=2)
        self.assertEqual(nest_res["withheld_reasons"], ["invalid_input"])

        # Malformed --as identity rejected as invalid_input.
        bad_id = self.run_compare(base=base, left=left, right=right, person="agent:scout", expected_status=2)
        self.assertEqual(bad_id["withheld_reasons"], ["invalid_input"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=None, help="Path to the Exograph binary")
    args, remaining = parser.parse_known_args()
    BINARY = args.binary
    unittest.main(argv=[sys.argv[0], *remaining])
