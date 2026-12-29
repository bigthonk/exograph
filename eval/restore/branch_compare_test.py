#!/usr/bin/env python3
"""Colocated tests for eval/restore/branch_compare.py using synthetic fixtures."""

import argparse
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import signal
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

    def _make_author(self, actor="person:bob", rec_id="11111111"):
        return {
            "id": rec_id,
            "actor": actor,
            "kind": "human",
            "chain": [actor],
            "owners": {},
            "identity_trust": "local",
            "origin": "record",
        }

    def _make_obs(self, role, note, line, body, write_id, *, category="fact",
                  provenance="stated", author=None, anchors=None, pointers=None,
                  note_checksum=None):
        raw = f"- [{category}] {body}"
        norm = raw.lstrip().removeprefix("- ").rstrip()
        lid = bc.digest(norm)[:12]
        return bc.Observation(
            role=role,
            vault="org",
            note=note,
            note_checksum=note_checksum or ("sha256:" + bc.digest(raw)),
            line=line,
            line_id=lid,
            raw_line=raw,
            body=norm,
            category=category,
            provenance=provenance,
            write_id=write_id,
            author=author or self._make_author(),
            author_raw=author or self._make_author(),
            anchors=list(anchors or []),
            pointers=list(pointers or []),
        )

    def test_inconsistent_and_cross_vault_relations_withheld(self):
        # 1. Incoming relation points to review.md whose read returned None -> incomplete_rebuild.
        base_obs = self._make_obs("base", "timing.md", 1, "Timer 12m", "aaaaaaaaaaaa.1", category="decision")
        left_obs = self._make_obs("left", "timing.md", 1, "Timer 12m", "aaaaaaaaaaaa.1", category="decision")
        right_obs = self._make_obs("right", "timing.md", 1, "Timer 12m", "aaaaaaaaaaaa.1", category="decision")
        missing_edge = bc.RelationEdge(
            relation="endorses", from_vault="org", from_note="review.md", from_line=1,
            from_line_id="1234567890ab", to_vault="org", to_note="timing.md",
            to_line=1, to_line_id=left_obs.line_id,
        )
        base_copy = bc.StagedCopy("base", Path("/b"), ["org"],
                                  bc.NoteSnapshot("base", "org", "timing.md", base_obs.note_checksum, base_obs.raw_line + "\n", [base_obs]),
                                  [], {"review.md": None})
        left_copy = bc.StagedCopy("left", Path("/l"), ["org"],
                                  bc.NoteSnapshot("left", "org", "timing.md", left_obs.note_checksum, left_obs.raw_line + "\n", [left_obs]),
                                  [missing_edge], {"review.md": None})
        right_copy = bc.StagedCopy("right", Path("/r"), ["org"],
                                   bc.NoteSnapshot("right", "org", "timing.md", right_obs.note_checksum, right_obs.raw_line + "\n", [right_obs]),
                                   [], {"review.md": None})
        with self.assertRaises(bc.WithheldError) as ctx:
            bc.analyze(base_copy, left_copy, right_copy, "person:bob", "org", "timing.md")
        self.assertEqual(ctx.exception.reasons, ["incomplete_rebuild"])

        # 2. Cross-vault relation edge (person/alice/review.md) -> incomplete_rebuild.
        rev_obs = self._make_obs("left", "review.md", 1, "Unrelated fact", "bbbbbbbbbbbb.1")
        cross_edge = bc.RelationEdge(
            relation="endorses", from_vault="person/alice", from_note="review.md", from_line=1,
            from_line_id=rev_obs.line_id, to_vault="org", to_note="timing.md",
            to_line=1, to_line_id=left_obs.line_id,
        )
        left_copy_cross = bc.StagedCopy(
            "left", Path("/l"), ["org", "person/alice"], left_copy.target_note, [cross_edge],
            {"review.md": bc.NoteSnapshot("left", "org", "review.md", rev_obs.note_checksum, rev_obs.raw_line + "\n", [rev_obs])},
        )
        with self.assertRaises(bc.WithheldError) as ctx2:
            bc.analyze(base_copy, left_copy_cross, right_copy, "person:alice", "org", "timing.md")
        self.assertEqual(ctx2.exception.reasons, ["incomplete_rebuild"])

        # 3. Stale destination line_id mismatch on same-vault relation edge -> incomplete_rebuild.
        stale_edge = bc.RelationEdge(
            relation="endorses", from_vault="org", from_note="review.md", from_line=1,
            from_line_id=rev_obs.line_id, to_vault="org", to_note="timing.md",
            to_line=1, to_line_id="000000000000",
        )
        left_copy_stale = bc.StagedCopy(
            "left", Path("/l"), ["org"], left_copy.target_note, [stale_edge],
            {"review.md": bc.NoteSnapshot("left", "org", "review.md", rev_obs.note_checksum, rev_obs.raw_line + "\n", [rev_obs])},
        )
        with self.assertRaises(bc.WithheldError) as ctx3:
            bc.analyze(base_copy, left_copy_stale, right_copy, "person:bob", "org", "timing.md")
        self.assertEqual(ctx3.exception.reasons, ["incomplete_rebuild"])

    def test_asymmetric_post_base_endorsement_resolution_and_unresolved_anchor_status(self):
        unresolved_anchor = [{"anchor": "code://r/f.py#L1@deadbeef", "line": 1, "drift": "unresolved", "basis": "lines"}]
        base_o = self._make_obs("base", "timing.md", 1, "Timer 12m", "aaaaaaaaaaaa.1",
                                category="decision", anchors=unresolved_anchor)
        left_o = self._make_obs("left", "timing.md", 1, "Timer 12m", "aaaaaaaaaaaa.1",
                                category="decision", anchors=unresolved_anchor)
        right_o = self._make_obs("right", "timing.md", 1, "Timer 12m", "aaaaaaaaaaaa.1",
                                 category="decision", anchors=unresolved_anchor)
        corr_l = self._make_obs("left", "timing.md", 2, f"Timer 15m [[Timing#^{base_o.line_id}]]",
                                "cccccccccccc.1", category="supersedes")
        rev_l = self._make_obs("left", "review.md", 1, f"Approved [[Timing#^{base_o.line_id}]]",
                               "dddddddddddd.1", category="endorsed",
                               pointers=[{"type": "endorses", "target": "Timing", "line_id": base_o.line_id, "resolved": True}])
        rev_r = self._make_obs("right", "review.md", 1, f"Approved [[Timing#^{base_o.line_id}]]",
                               "dddddddddddd.1", category="endorsed",
                               pointers=[{"type": "endorses", "target": "Timing", "line_id": base_o.line_id, "resolved": False}])

        base_txt = base_o.raw_line + "\n"
        left_txt = base_o.raw_line + "\n" + corr_l.raw_line + "\n"
        base_copy = bc.StagedCopy("base", Path("/b"), ["org"],
                                  bc.NoteSnapshot("base", "org", "timing.md", "sha256:" + bc.digest(base_txt), base_txt, [base_o]),
                                  [], {"review.md": None})
        left_copy = bc.StagedCopy(
            "left", Path("/l"), ["org"],
            bc.NoteSnapshot("left", "org", "timing.md", "sha256:" + bc.digest(left_txt), left_txt, [left_o, corr_l]),
            [
                bc.RelationEdge("supersedes", "org", "timing.md", 2, corr_l.line_id, "org", "timing.md", 1, left_o.line_id),
                bc.RelationEdge("endorses", "org", "review.md", 1, rev_l.line_id, "org", "timing.md", 1, left_o.line_id),
            ],
            {"review.md": bc.NoteSnapshot("left", "org", "review.md", rev_l.note_checksum, rev_l.raw_line + "\n", [rev_l])},
        )
        right_copy = bc.StagedCopy(
            "right", Path("/r"), ["org"],
            bc.NoteSnapshot("right", "org", "timing.md", "sha256:" + bc.digest(base_txt), base_txt, [right_o]),
            [],
            {"review.md": bc.NoteSnapshot("right", "org", "review.md", rev_r.note_checksum, rev_r.raw_line + "\n", [rev_r])},
        )

        # Run normal and reversed (fixing roles for the reversed call).
        lr = bc.analyze(base_copy, left_copy, right_copy, "person:bob", "org", "timing.md")
        # Shared base observation carries documented anchor_status: unresolved!
        self.assertEqual(lr["shared_occurrences"][0]["anchor_status"], "unresolved")
        # Asymmetric post-base endorsement is NOT treated as shared; surfaced as conflicting_attribution with pinned target.
        self.assertEqual(len(lr["shared_occurrences"]), 1)
        self.assertEqual(len(lr["conflicts"]), 1)
        self.assertEqual(lr["conflicts"][0]["conflict_kind"], "conflicting_attribution")
        self.assertEqual(len(lr["conflicts"][0]["proposed_review"]["endorsement_targets"]), 1)
        self.assertEqual(
            lr["conflicts"][0]["proposed_review"]["endorsement_targets"][0]["endorsed_revision_write_id"],
            "aaaaaaaaaaaa.1",
        )
        self.assertEqual(lr["one_sided_changes"][0]["existing_predecessor_endorsements"], [])

        # Reverse left and right roles and verify full symmetry.
        left_as_right = deepcopy(left_copy)
        right_as_left = deepcopy(right_copy)
        for copy_obj, new_role in ((left_as_right, "right"), (right_as_left, "left")):
            copy_obj.role = new_role
            copy_obj.target_note.role = new_role
            for o in copy_obj.target_note.observations:
                o.role = new_role
            for s in copy_obj.related_notes.values():
                if s is not None:
                    s.role = new_role
                    for o in s.observations:
                        o.role = new_role
        rl = bc.analyze(base_copy, right_as_left, left_as_right, "person:bob", "org", "timing.md")
        self.assertEqual(flip_branches(lr), rl)

    def test_nested_bind_mount_and_staged_file_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "root"
            sub = root / "vaults/org/imported"
            sub.mkdir(parents=True)
            (sub / "secret.md").write_text("secret\n")
            mountinfo = Path(tmp) / "mountinfo"
            escaped = str(sub).replace(" ", "\\040")
            mountinfo.write_text(f"42 28 259:1 / {escaped} rw - ext4 /dev/root rw\n")
            mounts = bc.load_mount_points(mountinfo)
            self.assertIn(sub, mounts)

            dst = Path(tmp) / "staged"
            with self.assertRaises(bc.WithheldError) as ctx:
                bc.stage_tree(root / "vaults/org", dst, root.stat().st_dev, root, mounts)
            self.assertEqual(ctx.exception.reasons, ["invalid_input"])

            # Without nested mount, staged files are created read-only (mode 0400).
            dst_ok = Path(tmp) / "staged_ok"
            bc.stage_tree(root / "vaults/org", dst_ok, root.stat().st_dev, root, set())
            staged_file = dst_ok / "imported/secret.md"
            self.assertEqual(stat.S_IMODE(staged_file.stat().st_mode), 0o400)

    def test_cross_note_base_write_id_reuse_and_endorsement_pinning(self):
        # Verify defense in depth when a base write_id from timing.md is also reported
        # on an endorsement in review.md on one branch: must produce conflicting_attribution
        # with exact endorsement_targets pinning, never an ordinary one-sided change.
        base_o = self._make_obs("base", "timing.md", 1, "Timer 12m", "aaaaaaaaaaaa.1", category="decision")
        left_o = self._make_obs("left", "timing.md", 1, "Timer 12m", "aaaaaaaaaaaa.1", category="decision")
        right_o = self._make_obs("right", "timing.md", 1, "Timer 12m", "aaaaaaaaaaaa.1", category="decision")
        reused_end = self._make_obs(
            "left", "review.md", 1, f"Approved [[Timing#^{base_o.line_id}]]",
            "aaaaaaaaaaaa.1", category="endorsed",
        )
        base_txt = base_o.raw_line + "\n"
        base_copy = bc.StagedCopy(
            "base", Path("/b"), ["org"],
            bc.NoteSnapshot("base", "org", "timing.md", "sha256:" + bc.digest(base_txt), base_txt, [base_o]),
            [], {"review.md": None},
        )
        left_copy = bc.StagedCopy(
            "left", Path("/l"), ["org"],
            bc.NoteSnapshot("left", "org", "timing.md", "sha256:" + bc.digest(base_txt), base_txt, [left_o]),
            [bc.RelationEdge("endorses", "org", "review.md", 1, reused_end.line_id,
                             "org", "timing.md", 1, left_o.line_id)],
            {"review.md": bc.NoteSnapshot("left", "org", "review.md", reused_end.note_checksum,
                                          reused_end.raw_line + "\n", [reused_end])},
        )
        right_copy = bc.StagedCopy(
            "right", Path("/r"), ["org"],
            bc.NoteSnapshot("right", "org", "timing.md", "sha256:" + bc.digest(base_txt), base_txt, [right_o]),
            [], {"review.md": None},
        )

        lr = bc.analyze(base_copy, left_copy, right_copy, "person:bob", "org", "timing.md")
        self.assertEqual(lr["one_sided_changes"], [])
        self.assertEqual(len(lr["conflicts"]), 1)
        conflict = lr["conflicts"][0]
        self.assertEqual(conflict["conflict_kind"], "conflicting_attribution")
        targets = conflict["proposed_review"]["endorsement_targets"]
        self.assertEqual(len(targets), 1)
        self.assertEqual(targets[0]["endorsement_note"], "review.md")
        self.assertEqual(targets[0]["endorsed_revision_line_id"], base_o.line_id)
        self.assertEqual(targets[0]["endorsed_revision_write_id"], "aaaaaaaaaaaa.1")
        self.assertTrue(targets[0]["applies_only_to_endorsed_revision"])

        # Reversing left and right produces the exact flipped report.
        left_as_right = deepcopy(left_copy)
        right_as_left = deepcopy(right_copy)
        for copy_obj, new_role in ((left_as_right, "right"), (right_as_left, "left")):
            copy_obj.role = new_role
            copy_obj.target_note.role = new_role
            for o in copy_obj.target_note.observations:
                o.role = new_role
            for s in copy_obj.related_notes.values():
                if s is not None:
                    s.role = new_role
                    for o in s.observations:
                        o.role = new_role
        rl = bc.analyze(base_copy, right_as_left, left_as_right, "person:bob", "org", "timing.md")
        self.assertEqual(flip_branches(lr), rl)

    def test_private_scratch_cleanup_isolated(self):
        with tempfile.TemporaryDirectory() as parent:
            base_dir = Path(parent)
            sentinel = lambda signum, frame: None  # noqa: E731
            old_sigint = signal.getsignal(signal.SIGINT)
            signal.signal(signal.SIGINT, sentinel)
            try:
                # Normal exit cleans up and restores signal handler.
                with bc.private_scratch(base_dir) as work:
                    self.assertTrue(work.is_dir())
                self.assertEqual(list(base_dir.iterdir()), [])
                self.assertIs(signal.getsignal(signal.SIGINT), sentinel)
                # WithheldError cleans up and restores signal handler.
                with self.assertRaises(bc.WithheldError):
                    with bc.private_scratch(base_dir) as work:
                        self.assertTrue(work.is_dir())
                        raise bc.WithheldError("unverified_ancestor")
                self.assertEqual(list(base_dir.iterdir()), [])
                self.assertIs(signal.getsignal(signal.SIGINT), sentinel)
                # KeyboardInterrupt cleans up and restores signal handler.
                with self.assertRaises(KeyboardInterrupt):
                    with bc.private_scratch(base_dir) as work:
                        self.assertTrue(work.is_dir())
                        raise KeyboardInterrupt
                self.assertEqual(list(base_dir.iterdir()), [])
                self.assertIs(signal.getsignal(signal.SIGINT), sentinel)
            finally:
                signal.signal(signal.SIGINT, old_sigint)

    def _reverse_copies(self, left_copy, right_copy):
        left_as_right = deepcopy(left_copy)
        right_as_left = deepcopy(right_copy)
        for copy_obj, new_role in ((left_as_right, "right"), (right_as_left, "left")):
            copy_obj.role = new_role
            if copy_obj.target_note is not None:
                copy_obj.target_note.role = new_role
                for o in copy_obj.target_note.observations:
                    o.role = new_role
            for mapping in (copy_obj.related_notes, copy_obj.outgoing_target_notes):
                for s in mapping.values():
                    if s is not None:
                        s.role = new_role
                        for o in s.observations:
                            o.role = new_role
        return right_as_left, left_as_right

    def test_reordered_shared_writes_never_report_no_divergence(self):
        # Base: A. Left: A, B, C. Right: A, C, B. Must NOT report no_divergence!
        a_b = self._make_obs("base", "timing.md", 1, "Alpha", "aaaaaaaaaaaa.1", category="decision")
        a_l = self._make_obs("left", "timing.md", 1, "Alpha", "aaaaaaaaaaaa.1", category="decision")
        b_l = self._make_obs("left", "timing.md", 2, "Beta", "bbbbbbbbbbbb.1")
        c_l = self._make_obs("left", "timing.md", 3, "Gamma", "cccccccccccc.1")
        a_r = self._make_obs("right", "timing.md", 1, "Alpha", "aaaaaaaaaaaa.1", category="decision")
        c_r = self._make_obs("right", "timing.md", 2, "Gamma", "cccccccccccc.1")
        b_r = self._make_obs("right", "timing.md", 3, "Beta", "bbbbbbbbbbbb.1")

        b_txt = a_b.raw_line + "\n"
        l_txt = "\n".join([a_l.raw_line, b_l.raw_line, c_l.raw_line]) + "\n"
        r_txt = "\n".join([a_r.raw_line, c_r.raw_line, b_r.raw_line]) + "\n"
        base_c = bc.StagedCopy("base", Path("/b"), ["org"],
                               bc.NoteSnapshot("base", "org", "timing.md", "sha256:" + bc.digest(b_txt), b_txt, [a_b]),
                               [], {})
        left_c = bc.StagedCopy("left", Path("/l"), ["org"],
                               bc.NoteSnapshot("left", "org", "timing.md", "sha256:" + bc.digest(l_txt), l_txt, [a_l, b_l, c_l]),
                               [], {})
        right_c = bc.StagedCopy("right", Path("/r"), ["org"],
                                bc.NoteSnapshot("right", "org", "timing.md", "sha256:" + bc.digest(r_txt), r_txt, [a_r, c_r, b_r]),
                                [], {})

        lr = bc.analyze(base_c, left_c, right_c, "person:bob", "org", "timing.md")
        self.assertEqual(lr["status"], "review_required")
        self.assertEqual(len(lr["non_observation_changes"]), 2)
        rl_l, rl_r = self._reverse_copies(left_c, right_c)
        rl = bc.analyze(base_c, rl_l, rl_r, "person:bob", "org", "timing.md")
        self.assertEqual(flip_branches(lr), rl)

    def test_base_endorsement_asymmetric_resolution_triggers_review(self):
        # Base & Left resolve inline endorsement E -> A; Right has E unresolved.
        a_b = self._make_obs("base", "timing.md", 1, "Timer 12m", "aaaaaaaaaaaa.1", category="decision")
        e_b = self._make_obs("base", "timing.md", 2, f"Approved [[Timing#^{a_b.line_id}]]",
                             "bbbbbbbbbbbb.1", category="endorsed",
                             pointers=[{"type": "endorses", "target": "Timing", "line_id": a_b.line_id, "resolved": True}])
        a_l = deepcopy(a_b); a_l.role = "left"
        e_l = deepcopy(e_b); e_l.role = "left"
        a_r = deepcopy(a_b); a_r.role = "right"
        e_r = deepcopy(e_b); e_r.role = "right"
        e_r.pointers = [{"type": "endorses", "target": "Timing", "line_id": a_b.line_id, "resolved": False}]

        txt = a_b.raw_line + "\n" + e_b.raw_line + "\n"
        chk = "sha256:" + bc.digest(txt)
        edge = bc.RelationEdge("endorses", "org", "timing.md", 2, e_b.line_id,
                               "org", "timing.md", 1, a_b.line_id)
        base_c = bc.StagedCopy("base", Path("/b"), ["org"],
                               bc.NoteSnapshot("base", "org", "timing.md", chk, txt, [a_b, e_b]),
                               [edge], {}, [edge], {})
        left_c = bc.StagedCopy("left", Path("/l"), ["org"],
                               bc.NoteSnapshot("left", "org", "timing.md", chk, txt, [a_l, e_l]),
                               [edge], {}, [edge], {})
        right_c = bc.StagedCopy("right", Path("/r"), ["org"],
                                bc.NoteSnapshot("right", "org", "timing.md", chk, txt, [a_r, e_r]),
                                [], {}, [], {})

        lr = bc.analyze(base_c, left_c, right_c, "person:bob", "org", "timing.md")
        self.assertEqual(lr["status"], "review_required")
        self.assertEqual(len(lr["conflicts"]), 1)
        self.assertEqual(lr["conflicts"][0]["conflict_kind"], "conflicting_attribution")
        self.assertEqual(len(lr["conflicts"][0]["proposed_review"]["endorsement_targets"]), 1)
        rl_l, rl_r = self._reverse_copies(left_c, right_c)
        rl = bc.analyze(base_c, rl_l, rl_r, "person:bob", "org", "timing.md")
        self.assertEqual(flip_branches(lr), rl)

    def test_multi_author_single_write_id_and_endorsement_sort_symmetry(self):
        alice = self._make_author("person:alice", "11111111")
        bob = self._make_author("person:bob", "22222222")
        a_b = self._make_obs("base", "timing.md", 1, "Timer 12m", "aaaaaaaaaaaa.1", category="decision")
        a_l = deepcopy(a_b); a_l.role = "left"
        a_r = deepcopy(a_b); a_r.role = "right"

        # Case 1: Both branches share write_id bbbbbbbbbbbb.1 with Alice on line 2 and Bob on line 3.
        b_l = self._make_obs("left", "timing.md", 2, "Obs B", "bbbbbbbbbbbb.1", author=alice)
        c_l = self._make_obs("left", "timing.md", 3, "Obs C", "bbbbbbbbbbbb.1", author=bob)
        c_l.batch_index = 1
        b_r = deepcopy(b_l); b_r.role = "right"
        c_r = deepcopy(c_l); c_r.role = "right"
        b_txt = a_b.raw_line + "\n"
        lr_txt = "\n".join([a_b.raw_line, b_l.raw_line, c_l.raw_line]) + "\n"
        base_c = bc.StagedCopy("base", Path("/b"), ["org"],
                               bc.NoteSnapshot("base", "org", "timing.md", "sha256:" + bc.digest(b_txt), b_txt, [a_b]),
                               [], {})
        left_c = bc.StagedCopy("left", Path("/l"), ["org"],
                               bc.NoteSnapshot("left", "org", "timing.md", "sha256:" + bc.digest(lr_txt), lr_txt, [a_l, b_l, c_l]),
                               [], {})
        right_c = bc.StagedCopy("right", Path("/r"), ["org"],
                                bc.NoteSnapshot("right", "org", "timing.md", "sha256:" + bc.digest(lr_txt), lr_txt, [a_r, b_r, c_r]),
                                [], {})
        rep = bc.analyze(base_c, left_c, right_c, "person:bob", "org", "timing.md")
        self.assertEqual(rep["status"], "review_required")
        self.assertEqual(len(rep["shared_occurrences"]), 1)
        self.assertEqual(rep["conflicts"][0]["conflict_kind"], "conflicting_attribution")

        # Case 2: Same endorsement write_id/body/target, Alice on left and Bob on right -> symmetric sort!
        e_l = self._make_obs("left", "review.md", 1, f"Approved [[Timing#^{a_b.line_id}]]",
                             "eeeeeeeeeeee.1", category="endorsed", author=alice)
        e_r = self._make_obs("right", "review.md", 1, f"Approved [[Timing#^{a_b.line_id}]]",
                             "eeeeeeeeeeee.1", category="endorsed", author=bob)
        e_edge = bc.RelationEdge("endorses", "org", "review.md", 1, e_l.line_id,
                                 "org", "timing.md", 1, a_b.line_id)
        lc2 = bc.StagedCopy("left", Path("/l"), ["org"],
                            bc.NoteSnapshot("left", "org", "timing.md", "sha256:" + bc.digest(b_txt), b_txt, [a_l]),
                            [e_edge], {"review.md": bc.NoteSnapshot("left", "org", "review.md", e_l.note_checksum, e_l.raw_line + "\n", [e_l])})
        rc2 = bc.StagedCopy("right", Path("/r"), ["org"],
                            bc.NoteSnapshot("right", "org", "timing.md", "sha256:" + bc.digest(b_txt), b_txt, [a_r]),
                            [e_edge], {"review.md": bc.NoteSnapshot("right", "org", "review.md", e_r.note_checksum, e_r.raw_line + "\n", [e_r])})
        lr2 = bc.analyze(base_c, lc2, rc2, "person:bob", "org", "timing.md")
        rl2_l, rl2_r = self._reverse_copies(lc2, rc2)
        rl2 = bc.analyze(base_c, rl2_l, rl2_r, "person:bob", "org", "timing.md")
        self.assertEqual(flip_branches(lr2), rl2)

    def test_shared_raw_text_whitespace_and_unresolved_pointers_symmetric(self):
        unresolved_ptr = [{"type": "supersedes", "target": "Timing", "line_id": "deadbeef0000", "resolved": False}]
        a_b = self._make_obs("base", "timing.md", 1, "Timer 12m", "aaaaaaaaaaaa.1", category="decision", pointers=unresolved_ptr)
        a_l = deepcopy(a_b); a_l.role = "left"
        a_r = deepcopy(a_b); a_r.role = "right"
        p_l = self._make_obs("left", "timing.md", 2, "Timer", "bbbbbbbbbbbb.1")
        p_r = deepcopy(p_l); p_r.role = "right"
        p_r.raw_line = p_l.raw_line + "  "  # trailing spaces, same normalized body!

        b_txt = a_b.raw_line + "\n"
        l_txt = a_l.raw_line + "\n" + p_l.raw_line + "\n"
        r_txt = a_r.raw_line + "\n" + p_r.raw_line + "\n"
        base_c = bc.StagedCopy("base", Path("/b"), ["org"],
                               bc.NoteSnapshot("base", "org", "timing.md", "sha256:" + bc.digest(b_txt), b_txt, [a_b]),
                               [], {})
        left_c = bc.StagedCopy("left", Path("/l"), ["org"],
                               bc.NoteSnapshot("left", "org", "timing.md", "sha256:" + bc.digest(l_txt), l_txt, [a_l, p_l]),
                               [], {})
        right_c = bc.StagedCopy("right", Path("/r"), ["org"],
                                bc.NoteSnapshot("right", "org", "timing.md", "sha256:" + bc.digest(r_txt), r_txt, [a_r, p_r]),
                                [], {})

        lr = bc.analyze(base_c, left_c, right_c, "person:bob", "org", "timing.md")
        self.assertEqual(lr["status"], "review_required")
        # Shared base occurrence preserves documented unresolved_pointers field.
        self.assertEqual(lr["shared_occurrences"][0]["unresolved_pointers"], unresolved_ptr)
        # Shared post-base occurrence with differing raw whitespace omits ambiguous top-level text!
        post_shared = lr["shared_occurrences"][1]
        self.assertTrue(post_shared["branch_metadata_differs"])
        self.assertNotIn("text", post_shared)
        self.assertEqual(post_shared["locations"]["left"]["text"], p_l.raw_line)
        self.assertEqual(post_shared["locations"]["right"]["text"], p_r.raw_line)
        rl_l, rl_r = self._reverse_copies(left_c, right_c)
        rl = bc.analyze(base_c, rl_l, rl_r, "person:bob", "org", "timing.md")
        self.assertEqual(flip_branches(lr), rl)

    def test_incoming_wrong_destination_malformed_evidence_and_unreadable_mountinfo(self):
        # 1. Mount inspection fails closed when mountinfo is missing/unreadable or empty.
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(bc.WithheldError) as m_ctx:
                bc.load_mount_points(Path(tmp) / "missing_mountinfo")
            self.assertEqual(m_ctx.exception.reasons, ["invalid_input"])
            empty_mi = Path(tmp) / "empty_mountinfo"
            empty_mi.write_text("")
            with self.assertRaises(bc.WithheldError) as e_ctx:
                bc.load_mount_points(empty_mi)
            self.assertEqual(e_ctx.exception.reasons, ["invalid_input"])

            # 2. parse_review_relations rejects wrong destination note instead of dropping it.
            runner = bc.ExographRunner(Path("/bin/true"), Path(tmp), "person:bob", set())
            wrong_dest = [{
                "kind": "relation",
                "name": "endorses",
                "from": {"vault": "org", "note": "review.md", "lines": [1, 1], "line_id": "111111111111"},
                "to": {"vault": "org", "note": "other.md", "lines": [1, 1], "line_id": "222222222222"},
            }]
            with self.assertRaises(bc.WithheldError) as r_ctx:
                runner.parse_review_relations(wrong_dest, "org", "timing.md", ["org"], direction="in")
            self.assertEqual(r_ctx.exception.reasons, ["incomplete_rebuild"])

            # 3. read_whole_note rejects malformed evidence edge (stale checksum) instead of ignoring it.
            raw = "- [fact] Hello\n"
            body = "Hello"
            chk = "sha256:" + bc.digest(raw)
            lid = bc.digest(body)[:12]
            fake_read = {
                "loc": {"vault": "org", "note": "timing.md", "checksum": chk},
                "vaults": ["org"],
                "text": raw,
                "truncated": False,
                "lines": [{
                    "loc": {"vault": "org", "note": "timing.md", "checksum": chk, "lines": [1, 1], "line_id": lid},
                    "category": "fact",
                    "provenance": "stated",
                    "write_id": "aaaaaaaaaaaa.1",
                    "author": self._make_author(),
                    "sources": [], "pointers": [], "anchors": [],
                }],
            }
            stale_ev = {
                "edges": [{
                    "kind": "evidence",
                    "from": {"vault": "org", "note": "timing.md", "checksum": "sha256:" + "0" * 64,
                             "lines": [1, 1], "line_id": lid},
                    "to": {"vault": "org", "note": "sources/recipe.md", "checksum": "sha256:" + "1" * 64},
                }],
                "more": False,
            }
            runner.call = lambda root, tool, args: (0, fake_read if tool == "read" else stale_ev)
            with self.assertRaises(bc.WithheldError) as ev_ctx:
                runner.read_whole_note(Path(tmp), "left", "org", "timing.md")
            self.assertEqual(ev_ctx.exception.reasons, ["incomplete_rebuild"])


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

        # Duplicate independent endorsements on both branches must pin exact target line_id AND write_id.
        end_left = home / "end_left"
        end_right = home / "end_right"
        self.clone_branch(base, end_left, head)
        self.clone_branch(base, end_right, head)
        old_env = os.environ.copy()
        try:
            os.environ.update(HOME=str(home), XDG_CONFIG_HOME=str(home), GIT_CONFIG_NOSYSTEM="1")
            e_l = fixture.endorse(self.binary, end_left, shared)
            fixture.sync(self.binary, end_left)
            e_r = fixture.endorse(self.binary, end_right, shared)
            fixture.sync(self.binary, end_right)
        finally:
            os.environ.clear()
            os.environ.update(old_env)
        self.assertNotEqual(e_l["write_id"], e_r["write_id"])

        end_lr = self.run_compare(base=base, left=end_left, right=end_right, person="bob", expected_status=1)
        end_rl = self.run_compare(base=base, left=end_right, right=end_left, person="bob", expected_status=1)
        self.assertEqual(len(end_lr["conflicts"]), 1)
        conflict = end_lr["conflicts"][0]
        self.assertEqual(conflict["conflict_kind"], "independent_duplicate_write")
        self.assertEqual(conflict["predecessor"]["write_id"], shared["write_id"])
        targets = conflict["proposed_review"]["endorsement_targets"]
        self.assertEqual(len(targets), 2)
        for target in targets:
            self.assertEqual(target["endorsed_revision_line_id"], shared["written"][0]["line_id"])
            self.assertEqual(target["endorsed_revision_write_id"], shared["write_id"])
            self.assertTrue(target["applies_only_to_endorsed_revision"])
        self.assertEqual(flip_branches(end_lr), end_rl)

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

        # 4. Tampered base line edited in right -> unverified_ancestor (and incomplete_lineage since write_id drops).
        tampered = home / "tampered"
        self.clone_branch(base, tampered, head)
        note_path = tampered / "vaults/org/timing.md"
        note_path.write_text(note_path.read_text().replace("earlier timer", "edited timer"))
        edit_res = self.run_compare(base=base, left=left, right=tampered, person="alice", expected_status=2)
        self.assertIn("unverified_ancestor", edit_res["withheld_reasons"])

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

        # Also test reused post-base write_id across two different endorsement payloads in review.md:
        # endorsement_targets must still pin the exact target line_id AND write_id!
        e_left = home / "end_conf_left"
        e_right = home / "end_conf_right"
        self.clone_branch(base, e_left, head)
        self.clone_branch(base, e_right, head)
        base_lid = shared["written"][0]["line_id"]
        el_rec = self.append_obs(
            e_left, fixture.REVIEW,
            [{"category": "endorsed", "text": f"Approved alpha [[Timing#^{base_lid}]]",
              "provenance": "stated", "unsourced": "Kitchen check A"}],
            person="bob", title="Review",
        )
        er_rec = self.append_obs(
            e_right, fixture.REVIEW,
            [{"category": "endorsed", "text": f"Approved beta [[Timing#^{base_lid}]]",
              "provenance": "stated", "unsourced": "Kitchen check B"}],
            person="bob", title="Review",
        )
        er_log = fixture.log_file(e_right, "org", er_rec["write_id"])
        er_entry = json.loads(er_log.read_bytes())
        el_session = el_rec["write_id"].split(".")[0]
        er_entry["id"] = el_rec["write_id"]
        er_entry["session"] = el_session
        new_er_log = er_log.parent / f"{el_session}.jsonl"
        new_er_log.write_text(json.dumps(er_entry) + "\n")
        if new_er_log != er_log:
            er_log.unlink()

        elr = self.run_compare(base=base, left=e_left, right=e_right, person="bob", expected_status=1)
        erl = self.run_compare(base=base, left=e_right, right=e_left, person="bob", expected_status=1)
        self.assertEqual(len(elr["conflicts"]), 1)
        self.assertEqual(elr["conflicts"][0]["conflict_kind"], "conflicting_attribution")
        etargets = elr["conflicts"][0]["proposed_review"]["endorsement_targets"]
        self.assertEqual(len(etargets), 2)
        for et in etargets:
            self.assertEqual(et["endorsed_revision_line_id"], base_lid)
            self.assertEqual(et["endorsed_revision_write_id"], shared["write_id"])
            self.assertTrue(et["applies_only_to_endorsed_revision"])
        self.assertEqual(flip_branches(elr), erl)

    def test_whitespace_residual_differences_never_report_no_divergence(self):
        home = self.make_env_root()
        base, _, _, _, _, head = self.seed_base(home)
        left = home / "left"
        right = home / "right"
        self.clone_branch(base, left, head)
        self.clone_branch(base, right, head)

        with (left / "vaults/org/timing.md").open("a", encoding="utf-8") as handle:
            handle.write("\nFollow-up.\n")
        with (right / "vaults/org/timing.md").open("a", encoding="utf-8") as handle:
            handle.write("\n\nFollow-up.\n")

        lr = self.run_compare(base=base, left=left, right=right, person="bob", expected_status=1)
        rl = self.run_compare(base=base, left=right, right=left, person="bob", expected_status=1)
        self.assertEqual(lr["status"], "review_required")
        self.assertEqual(len(lr["non_observation_changes"]), 2)
        self.assertEqual(flip_branches(lr), rl)

    def test_newly_created_related_review_note_prose_difference_never_no_divergence(self):
        home = self.make_env_root()
        base, _, shared, _, _, head = self.seed_base(home)
        inter = home / "inter"
        self.clone_branch(base, inter, head)
        old_env = os.environ.copy()
        try:
            os.environ.update(HOME=str(home), XDG_CONFIG_HOME=str(home), GIT_CONFIG_NOSYSTEM="1")
            fixture.endorse(self.binary, inter, shared)
            fixture.sync(self.binary, inter)
        finally:
            os.environ.clear()
            os.environ.update(old_env)

        left = home / "left"
        right = home / "right"
        self.clone_branch(inter, left, head)
        self.clone_branch(inter, right, head)
        with (right / "vaults/org/review.md").open("a", encoding="utf-8") as handle:
            handle.write("\nApproval withdrawn.\n")

        lr = self.run_compare(base=base, left=left, right=right, person="bob", expected_status=1)
        rl = self.run_compare(base=base, left=right, right=left, person="bob", expected_status=1)
        self.assertEqual(lr["status"], "review_required")
        self.assertEqual(len(lr["non_observation_changes"]), 2)
        self.assertEqual({item["note"] for item in lr["non_observation_changes"]}, {"review.md"})
        right_change = [item for item in lr["non_observation_changes"] if item["branch"] == "right"][0]
        self.assertIn("Approval withdrawn.\n", right_change["texts"])
        self.assertEqual(flip_branches(lr), rl)

    def test_review_note_as_subject_resolves_outgoing_endorsement_pin(self):
        home = self.make_env_root()
        original = home / "original"
        upstream = home / "upstream"
        old_env = os.environ.copy()
        try:
            for k in list(os.environ):
                if k.startswith("GIT_"):
                    del os.environ[k]
            os.environ.update(HOME=str(home), XDG_CONFIG_HOME=str(home), GIT_CONFIG_NOSYSTEM="1")
            _, shared, _, head = fixture.seed(self.binary, original, upstream)
            # Seed review.md in base with an initial non-endorsement observation.
            base_rev = fixture.call(
                self.binary, original, "note_append",
                dict(fixture.REVIEW, title="Review", verbosity="detailed", observations=[{
                    "category": "fact", "text": "Review checklist opened.",
                    "provenance": "stated", "unsourced": "Kitchen log",
                }]),
                "bob",
            )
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
            approval = fixture.endorse(self.binary, left, shared, base_rev)
            fixture.sync(self.binary, left)
        finally:
            os.environ.clear()
            os.environ.update(old_env)

        lr = self.run_compare(base=base, left=left, right=right, person="bob",
                              vault="org", note="review.md", expected_status=1)
        rl = self.run_compare(base=base, left=right, right=left, person="bob",
                              vault="org", note="review.md", expected_status=1)
        self.assertEqual(len(lr["one_sided_changes"]), 1)
        change = lr["one_sided_changes"][0]
        self.assertEqual(change["change_kind"], "endorsement")
        self.assertEqual(len(change["target_predecessors"]), 1)
        self.assertEqual(change["target_predecessors"][0]["note"], "timing.md")
        self.assertEqual(change["target_predecessors"][0]["write_id"], shared["write_id"])
        self.assertEqual(len(change["endorsement_targets"]), 1)
        et = change["endorsement_targets"][0]
        self.assertEqual(et["endorsement_write_id"], approval["write_id"])
        self.assertEqual(et["endorsed_revision_note"], "timing.md")
        self.assertEqual(et["endorsed_revision_line_id"], shared["written"][0]["line_id"])
        self.assertEqual(et["endorsed_revision_write_id"], shared["write_id"])
        self.assertTrue(et["applies_only_to_endorsed_revision"])
        self.assertEqual(flip_branches(lr), rl)

    def test_shared_occurrence_different_mirror_heads_symmetric(self):
        home = self.make_env_root()
        base, _, _, _, _, head = self.seed_base(home)
        left = home / "left"
        right = home / "right"
        self.clone_branch(base, left, head)
        self.clone_branch(base, right, head)

        # Advance upstream and fetch into right's mirror only so both branches have valid,
        # distinct mirror HEADs and different anchor metadata on the same shared observation.
        upstream = home / "upstream"
        (upstream / "timer.py").write_text("minutes = 18\n")
        old_env = os.environ.copy()
        try:
            for k in list(os.environ):
                if k.startswith("GIT_"):
                    del os.environ[k]
            os.environ.update(HOME=str(home), XDG_CONFIG_HOME=str(home), GIT_CONFIG_NOSYSTEM="1")
            new_head = fixture.commit(upstream)
            self.assertNotEqual(new_head, head)
            self.assertEqual(fixture.sync(self.binary, right, offline=False), new_head)
        finally:
            os.environ.clear()
            os.environ.update(old_env)

        lr = self.run_compare(base=base, left=left, right=right, person="bob", expected_status=0)
        rl = self.run_compare(base=base, left=right, right=left, person="bob", expected_status=0)
        shared_occ = lr["shared_occurrences"][0]
        self.assertTrue(shared_occ["branch_metadata_differs"])
        self.assertNotIn("anchors", shared_occ)
        self.assertEqual(shared_occ["locations"]["left"]["anchors"][0]["head"], head)
        self.assertEqual(shared_occ["locations"]["right"]["anchors"][0]["head"], new_head)
        self.assertEqual(flip_branches(lr), rl)

    def test_simultaneous_branch_failures_withheld_reasons_order_independent(self):
        home = self.make_env_root()
        base, _, shared, _, _, head = self.seed_base(home)
        left = home / "left"
        right = home / "right"
        self.clone_branch(base, left, head)
        self.clone_branch(base, right, head)

        # Left loses the original observation's write log (incomplete_lineage);
        # Right edits the original note prefix (unverified_ancestor).
        fixture.log_file(left, "org", shared["write_id"]).unlink()
        right_note = right / "vaults/org/timing.md"
        right_note.write_text(right_note.read_text().replace("earlier timer", "altered timer"))

        lr = self.run_compare(base=base, left=left, right=right, person="bob", expected_status=2)
        rl = self.run_compare(base=base, left=right, right=left, person="bob", expected_status=2)
        self.assertEqual(lr["withheld_reasons"], ["incomplete_lineage", "unverified_ancestor"])
        self.assertEqual(rl["withheld_reasons"], ["incomplete_lineage", "unverified_ancestor"])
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
