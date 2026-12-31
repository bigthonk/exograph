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
                  note_checksum=None, evidence=None, superseded_by=None):
        raw = f"- [{category}] {body}"
        norm = raw.lstrip().removeprefix("- ").rstrip()
        lid = bc.digest(norm)[:12]
        return bc.Observation(
            role=role,
            vault="org",
            note=note,
            note_checksum=note_checksum or ("sha256:" + bc.digest(raw + "\n")),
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
            evidence=list(evidence or []),
            superseded_by=list(superseded_by or []),
        )

    def _edge(self, relation, src_obs, dst_obs, *, from_vault=None, from_checksum=None,
              to_checksum=None, to_line_id=None):
        return bc.RelationEdge(
            relation=relation,
            from_vault=from_vault or src_obs.vault,
            from_note=src_obs.note,
            from_checksum=from_checksum or src_obs.note_checksum,
            from_line=src_obs.line,
            from_line_id=src_obs.line_id,
            to_vault=dst_obs.vault,
            to_note=dst_obs.note,
            to_checksum=to_checksum or dst_obs.note_checksum,
            to_line=dst_obs.line,
            to_line_id=to_line_id or dst_obs.line_id,
        )

    def test_inconsistent_and_cross_vault_relations_withheld(self):
        # 1. Incoming relation points to review.md whose read returned None -> incomplete_rebuild.
        base_obs = self._make_obs("base", "timing.md", 1, "Timer 12m", "aaaaaaaaaaaa.1", category="decision")
        left_obs = self._make_obs("left", "timing.md", 1, "Timer 12m", "aaaaaaaaaaaa.1", category="decision")
        right_obs = self._make_obs("right", "timing.md", 1, "Timer 12m", "aaaaaaaaaaaa.1", category="decision")
        missing_edge = bc.RelationEdge(
            relation="endorses", from_vault="org", from_note="review.md",
            from_checksum="sha256:" + "1" * 64, from_line=1,
            from_line_id="1234567890ab", to_vault="org", to_note="timing.md",
            to_checksum=left_obs.note_checksum, to_line=1, to_line_id=left_obs.line_id,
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
        rev_obs = self._make_obs("left", "review.md", 1, "Unrelated fact", "bbbbbbbbbbbb.1",
                                 pointers=[{"type": "endorses", "target": "Timing", "line_id": left_obs.line_id, "resolved": True}])
        cross_edge = self._edge("endorses", rev_obs, left_obs, from_vault="person/alice")
        left_copy_cross = bc.StagedCopy(
            "left", Path("/l"), ["org", "person/alice"], left_copy.target_note, [cross_edge],
            {"review.md": bc.NoteSnapshot("left", "org", "review.md", rev_obs.note_checksum, rev_obs.raw_line + "\n", [rev_obs])},
        )
        with self.assertRaises(bc.WithheldError) as ctx2:
            bc.analyze(base_copy, left_copy_cross, right_copy, "person:alice", "org", "timing.md")
        self.assertEqual(ctx2.exception.reasons, ["incomplete_rebuild"])

        # 3. Stale destination line_id mismatch -> incomplete_rebuild.
        stale_edge = self._edge("endorses", rev_obs, left_obs, to_line_id="000000000000")
        left_copy_stale = bc.StagedCopy(
            "left", Path("/l"), ["org"], left_copy.target_note, [stale_edge],
            {"review.md": bc.NoteSnapshot("left", "org", "review.md", rev_obs.note_checksum, rev_obs.raw_line + "\n", [rev_obs])},
        )
        with self.assertRaises(bc.WithheldError) as ctx3:
            bc.analyze(base_copy, left_copy_stale, right_copy, "person:bob", "org", "timing.md")
        self.assertEqual(ctx3.exception.reasons, ["incomplete_rebuild"])

        # 4. Stale source checksum on incoming relation edge -> incomplete_rebuild.
        stale_chk_edge = self._edge("endorses", rev_obs, left_obs, from_checksum="sha256:" + "0" * 64)
        left_copy_chk = bc.StagedCopy(
            "left", Path("/l"), ["org"], left_copy.target_note, [stale_chk_edge],
            {"review.md": bc.NoteSnapshot("left", "org", "review.md", rev_obs.note_checksum, rev_obs.raw_line + "\n", [rev_obs])},
        )
        with self.assertRaises(bc.WithheldError) as ctx4:
            bc.analyze(base_copy, left_copy_chk, right_copy, "person:bob", "org", "timing.md")
        self.assertEqual(ctx4.exception.reasons, ["incomplete_rebuild"])

        # 5. Contradictory relation edge when source observation reports resolved: False -> incomplete_rebuild.
        rev_unres = deepcopy(rev_obs)
        rev_unres.pointers = [{"type": "endorses", "target": "Timing", "line_id": left_obs.line_id, "resolved": False}]
        contradict_edge = self._edge("endorses", rev_unres, left_obs)
        left_copy_unres = bc.StagedCopy(
            "left", Path("/l"), ["org"], left_copy.target_note, [contradict_edge],
            {"review.md": bc.NoteSnapshot("left", "org", "review.md", rev_unres.note_checksum, rev_unres.raw_line + "\n", [rev_unres])},
        )
        with self.assertRaises(bc.WithheldError) as ctx5:
            bc.analyze(base_copy, left_copy_unres, right_copy, "person:bob", "org", "timing.md")
        self.assertEqual(ctx5.exception.reasons, ["incomplete_rebuild"])

    def test_asymmetric_post_base_endorsement_resolution_and_unresolved_anchor_status(self):
        unresolved_anchor = [{"anchor": "code://r/f.py#L1@deadbeef", "line": 1, "drift": "unresolved", "basis": "lines"}]
        base_o = self._make_obs("base", "timing.md", 1, "Timer 12m", "aaaaaaaaaaaa.1",
                                category="decision", anchors=unresolved_anchor)
        left_o = self._make_obs("left", "timing.md", 1, "Timer 12m", "aaaaaaaaaaaa.1",
                                category="decision", anchors=unresolved_anchor)
        right_o = self._make_obs("right", "timing.md", 1, "Timer 12m", "aaaaaaaaaaaa.1",
                                 category="decision", anchors=unresolved_anchor)
        corr_l = self._make_obs("left", "timing.md", 2, f"Timer 15m [[Timing#^{base_o.line_id}]]",
                                "cccccccccccc.1", category="supersedes",
                                pointers=[{"type": "supersedes", "target": "Timing", "line_id": base_o.line_id, "resolved": True}])
        rev_l = self._make_obs("left", "review.md", 1, f"Approved [[Timing#^{base_o.line_id}]]",
                               "dddddddddddd.1", category="endorsed",
                               pointers=[{"type": "endorses", "target": "Timing", "line_id": base_o.line_id, "resolved": True}])
        rev_r = self._make_obs("right", "review.md", 1, f"Approved [[Timing#^{base_o.line_id}]]",
                               "dddddddddddd.1", category="endorsed",
                               pointers=[{"type": "endorses", "target": "Timing", "line_id": base_o.line_id, "resolved": False}])

        base_txt = base_o.raw_line + "\n"
        left_txt = base_o.raw_line + "\n" + corr_l.raw_line + "\n"
        left_chk = "sha256:" + bc.digest(left_txt)
        left_o.note_checksum = left_chk
        corr_l.note_checksum = left_chk
        left_o.superseded_by = [{"vault": "org", "note": "timing.md", "checksum": left_chk,
                                 "lines": [2, 2], "line_id": corr_l.line_id}]
        base_copy = bc.StagedCopy("base", Path("/b"), ["org"],
                                  bc.NoteSnapshot("base", "org", "timing.md", base_o.note_checksum, base_txt, [base_o]),
                                  [], {"review.md": None})
        left_copy = bc.StagedCopy(
            "left", Path("/l"), ["org"],
            bc.NoteSnapshot("left", "org", "timing.md", left_chk, left_txt, [left_o, corr_l]),
            [
                self._edge("supersedes", corr_l, left_o),
                self._edge("endorses", rev_l, left_o),
            ],
            {"review.md": bc.NoteSnapshot("left", "org", "review.md", rev_l.note_checksum, rev_l.raw_line + "\n", [rev_l])},
            [self._edge("supersedes", corr_l, left_o)],
        )
        right_copy = bc.StagedCopy(
            "right", Path("/r"), ["org"],
            bc.NoteSnapshot("right", "org", "timing.md", right_o.note_checksum, base_txt, [right_o]),
            [],
            {"review.md": bc.NoteSnapshot("right", "org", "review.md", rev_r.note_checksum, rev_r.raw_line + "\n", [rev_r])},
        )

        # Run normal and reversed (fixing roles for the reversed call).
        lr = bc.analyze(base_copy, left_copy, right_copy, "person:bob", "org", "timing.md")
        # Shared base observation carries documented anchor_status: unresolved AND flags superseded_by difference!
        self.assertEqual(lr["shared_occurrences"][0]["anchor_status"], "unresolved")
        self.assertTrue(lr["shared_occurrences"][0]["branch_metadata_differs"])
        self.assertNotIn("superseded_by", lr["shared_occurrences"][0])
        # Asymmetric post-base endorsement is NOT treated as shared; surfaced as conflicting_attribution
        # with BOTH left (resolved) and right (unresolved) occurrence entries and pinned target!
        self.assertEqual(len(lr["shared_occurrences"]), 1)
        self.assertEqual(len(lr["conflicts"]), 1)
        self.assertEqual(lr["conflicts"][0]["conflict_kind"], "conflicting_attribution")
        self.assertEqual(len(lr["conflicts"][0]["entries"]), 2)
        right_entries = [e for e in lr["conflicts"][0]["entries"] if e["branch"] == "right"]
        self.assertEqual(len(right_entries), 1)
        self.assertEqual(len(right_entries[0]["occurrence"]["unresolved_pointers"]), 1)
        self.assertEqual(len(lr["conflicts"][0]["proposed_review"]["endorsement_targets"]), 1)
        self.assertEqual(
            lr["conflicts"][0]["proposed_review"]["endorsement_targets"][0]["endorsed_revision_write_id"],
            "aaaaaaaaaaaa.1",
        )
        self.assertEqual(lr["one_sided_changes"][0]["existing_predecessor_endorsements"], [])

        rl_l, rl_r = self._reverse_copies(left_copy, right_copy)
        rl = bc.analyze(base_copy, rl_l, rl_r, "person:bob", "org", "timing.md")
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
            pointers=[{"type": "endorses", "target": "Timing", "line_id": base_o.line_id, "resolved": True}],
        )
        base_txt = base_o.raw_line + "\n"
        base_copy = bc.StagedCopy(
            "base", Path("/b"), ["org"],
            bc.NoteSnapshot("base", "org", "timing.md", base_o.note_checksum, base_txt, [base_o]),
            [], {"review.md": None},
        )
        left_copy = bc.StagedCopy(
            "left", Path("/l"), ["org"],
            bc.NoteSnapshot("left", "org", "timing.md", left_o.note_checksum, base_txt, [left_o]),
            [self._edge("endorses", reused_end, left_o)],
            {"review.md": bc.NoteSnapshot("left", "org", "review.md", reused_end.note_checksum,
                                          reused_end.raw_line + "\n", [reused_end])},
        )
        right_copy = bc.StagedCopy(
            "right", Path("/r"), ["org"],
            bc.NoteSnapshot("right", "org", "timing.md", right_o.note_checksum, base_txt, [right_o]),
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

        rl_l, rl_r = self._reverse_copies(left_copy, right_copy)
        rl = bc.analyze(base_copy, rl_l, rl_r, "person:bob", "org", "timing.md")
        self.assertEqual(flip_branches(lr), rl)

        # Matching cross-note post-base write_id reuse across BOTH branches with the SAME author
        # must ALSO be flagged as conflicting_attribution (never shared_occurrences / no_divergence)!
        f_l = self._make_obs("left", "timing.md", 2, "Extra timing fact", "ffffffffffff.1")
        f_r = deepcopy(f_l); f_r.role = "right"
        e_l = self._make_obs("left", "review.md", 1, f"Approved [[Timing#^{base_o.line_id}]]",
                             "ffffffffffff.1", category="endorsed",
                             pointers=[{"type": "endorses", "target": "Timing", "line_id": base_o.line_id, "resolved": True}])
        e_r = deepcopy(e_l); e_r.role = "right"
        both_txt = base_o.raw_line + "\n" + f_l.raw_line + "\n"
        both_chk = "sha256:" + bc.digest(both_txt)
        l_o2 = deepcopy(left_o); l_o2.note_checksum = both_chk
        r_o2 = deepcopy(right_o); r_o2.note_checksum = both_chk
        f_l.note_checksum = both_chk
        f_r.note_checksum = both_chk
        lc_dup = bc.StagedCopy(
            "left", Path("/l"), ["org"],
            bc.NoteSnapshot("left", "org", "timing.md", both_chk, both_txt, [l_o2, f_l]),
            [self._edge("endorses", e_l, l_o2)],
            {"review.md": bc.NoteSnapshot("left", "org", "review.md", e_l.note_checksum, e_l.raw_line + "\n", [e_l])},
        )
        rc_dup = bc.StagedCopy(
            "right", Path("/r"), ["org"],
            bc.NoteSnapshot("right", "org", "timing.md", both_chk, both_txt, [r_o2, f_r]),
            [self._edge("endorses", e_r, r_o2)],
            {"review.md": bc.NoteSnapshot("right", "org", "review.md", e_r.note_checksum, e_r.raw_line + "\n", [e_r])},
        )
        dup_rep = bc.analyze(base_copy, lc_dup, rc_dup, "person:bob", "org", "timing.md")
        self.assertEqual(dup_rep["status"], "review_required")
        self.assertEqual(len(dup_rep["shared_occurrences"]), 1)
        self.assertEqual(dup_rep["conflicts"][0]["conflict_kind"], "conflicting_attribution")

    def test_private_scratch_cleanup_isolated(self):
        with tempfile.TemporaryDirectory() as parent:
            base_dir = Path(parent)
            old_sigint = signal.getsignal(signal.SIGINT)
            signal.signal(signal.SIGINT, bc.handle_interrupt)
            try:
                # Normal exit cleans up and restores real production handler.
                with bc.private_scratch(base_dir) as work:
                    self.assertTrue(work.is_dir())
                self.assertEqual(list(base_dir.iterdir()), [])
                self.assertIs(signal.getsignal(signal.SIGINT), bc.handle_interrupt)
                # WithheldError cleans up and restores handler.
                with self.assertRaises(bc.WithheldError):
                    with bc.private_scratch(base_dir) as work:
                        self.assertTrue(work.is_dir())
                        raise bc.WithheldError("unverified_ancestor")
                self.assertEqual(list(base_dir.iterdir()), [])
                self.assertIs(signal.getsignal(signal.SIGINT), bc.handle_interrupt)
                # Invoking the real handle_interrupt() (which sets SIG_IGN before raising
                # KeyboardInterrupt) still restores handle_interrupt after cleanup!
                with self.assertRaises(KeyboardInterrupt):
                    with bc.private_scratch(base_dir) as work:
                        self.assertTrue(work.is_dir())
                        bc.handle_interrupt(signal.SIGINT, None)
                self.assertEqual(list(base_dir.iterdir()), [])
                self.assertIs(signal.getsignal(signal.SIGINT), bc.handle_interrupt)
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

        # S6: Identical-body shared writes reordered under distinct write_ids (identical file bytes!)
        # must ALSO report review_required and be symmetric under reversal!
        b1_l = self._make_obs("left", "timing.md", 2, "Beta", "bbbbbbbbbbbb.1")
        b2_l = self._make_obs("left", "timing.md", 3, "Beta", "cccccccccccc.1")
        b2_r = self._make_obs("right", "timing.md", 2, "Beta", "cccccccccccc.1")
        b1_r = self._make_obs("right", "timing.md", 3, "Beta", "bbbbbbbbbbbb.1")
        same_txt = "\n".join([a_b.raw_line, b1_l.raw_line, b2_l.raw_line]) + "\n"
        same_chk = "sha256:" + bc.digest(same_txt)
        a_l2 = deepcopy(a_b); a_l2.role = "left"; a_l2.note_checksum = same_chk
        a_r2 = deepcopy(a_b); a_r2.role = "right"; a_r2.note_checksum = same_chk
        for o in (b1_l, b2_l, b2_r, b1_r):
            o.note_checksum = same_chk
        lc_same = bc.StagedCopy("left", Path("/l"), ["org"],
                                bc.NoteSnapshot("left", "org", "timing.md", same_chk, same_txt, [a_l2, b1_l, b2_l]),
                                [], {})
        rc_same = bc.StagedCopy("right", Path("/r"), ["org"],
                                bc.NoteSnapshot("right", "org", "timing.md", same_chk, same_txt, [a_r2, b2_r, b1_r]),
                                [], {})
        slr = bc.analyze(base_c, lc_same, rc_same, "person:bob", "org", "timing.md")
        self.assertEqual(slr["status"], "review_required")
        self.assertEqual(len(slr["non_observation_changes"]), 2)
        srl_l, srl_r = self._reverse_copies(lc_same, rc_same)
        srl = bc.analyze(base_c, srl_l, srl_r, "person:bob", "org", "timing.md")
        self.assertEqual(flip_branches(slr), srl)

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
        for o in (a_b, e_b, a_l, e_l, a_r, e_r):
            o.note_checksum = chk
        edge = self._edge("endorses", e_b, a_b)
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
        targets_asym = lr["conflicts"][0]["proposed_review"]["endorsement_targets"]
        self.assertEqual(len(targets_asym), 2)
        self.assertTrue(any(t.get("historical_base_resolution") and t.get("origin") == "common_snapshot" for t in targets_asym))
        self.assertTrue(any(t.get("branch") == "left" for t in targets_asym))
        rl_l, rl_r = self._reverse_copies(left_c, right_c)
        rl = bc.analyze(base_c, rl_l, rl_r, "person:bob", "org", "timing.md")
        self.assertEqual(flip_branches(lr), rl)

        # Also test B2: base cross-note endorsement in review.md becomes unresolved on BOTH branches ->
        # must NOT disappear or report no_divergence!
        x_b = self._make_obs("base", "timing.md", 1, "Timer 12m", "aaaaaaaaaaaa.1", category="decision")
        x_l = deepcopy(x_b); x_l.role = "left"
        x_r = deepcopy(x_b); x_r.role = "right"
        re_b = self._make_obs("base", "review.md", 1, f"Approved [[Timing#^{x_b.line_id}]]",
                              "bbbbbbbbbbbb.1", category="endorsed",
                              pointers=[{"type": "endorses", "target": "Timing", "line_id": x_b.line_id, "resolved": True}])
        re_l = deepcopy(re_b); re_l.role = "left"
        re_l.pointers = [{"type": "endorses", "target": "Timing", "line_id": x_b.line_id, "resolved": False}]
        re_r = deepcopy(re_l); re_r.role = "right"
        b_cross = bc.StagedCopy(
            "base", Path("/b"), ["org"],
            bc.NoteSnapshot("base", "org", "timing.md", x_b.note_checksum, x_b.raw_line + "\n", [x_b]),
            [self._edge("endorses", re_b, x_b)],
            {"review.md": bc.NoteSnapshot("base", "org", "review.md", re_b.note_checksum, re_b.raw_line + "\n", [re_b])},
        )
        l_cross = bc.StagedCopy(
            "left", Path("/l"), ["org"],
            bc.NoteSnapshot("left", "org", "timing.md", x_l.note_checksum, x_l.raw_line + "\n", [x_l]),
            [],
            {"review.md": bc.NoteSnapshot("left", "org", "review.md", re_l.note_checksum, re_l.raw_line + "\n", [re_l])},
        )
        r_cross = bc.StagedCopy(
            "right", Path("/r"), ["org"],
            bc.NoteSnapshot("right", "org", "timing.md", x_r.note_checksum, x_r.raw_line + "\n", [x_r]),
            [],
            {"review.md": bc.NoteSnapshot("right", "org", "review.md", re_r.note_checksum, re_r.raw_line + "\n", [re_r])},
        )
        lost_both = bc.analyze(b_cross, l_cross, r_cross, "person:bob", "org", "timing.md")
        self.assertEqual(lost_both["status"], "review_required")
        self.assertEqual(lost_both["conflicts"][0]["conflict_kind"], "conflicting_attribution")
        # S1: Historical base endorsement pin and predecessor must be preserved!
        self.assertEqual(lost_both["conflicts"][0]["predecessor"]["write_id"], "aaaaaaaaaaaa.1")
        hist_targets = lost_both["conflicts"][0]["proposed_review"]["endorsement_targets"]
        self.assertEqual(len(hist_targets), 1)
        self.assertEqual(hist_targets[0]["origin"], "common_snapshot")
        self.assertTrue(hist_targets[0]["historical_base_resolution"])
        self.assertEqual(hist_targets[0]["endorsed_revision_write_id"], "aaaaaaaaaaaa.1")
        # S2: Indistinguishable conflict entries collapse to branch="both" and satisfy reversal symmetry!
        self.assertEqual(len(lost_both["conflicts"][0]["entries"]), 1)
        self.assertEqual(lost_both["conflicts"][0]["entries"][0]["branch"], "both")
        lb_l, lb_r = self._reverse_copies(l_cross, r_cross)
        lost_both_rev = bc.analyze(b_cross, lb_l, lb_r, "person:bob", "org", "timing.md")
        self.assertEqual(flip_branches(lost_both), lost_both_rev)

    def test_outgoing_destination_tampering_and_cross_note_write_id_reuse(self):
        # B1: Comparing --note review.md when right alters visible evidence on the base endorsed
        # observation in timing.md -> must withhold with unverified_ancestor (never no_divergence)!
        ev_orig = [{"vault": "org", "note": "sources/recipe.md", "checksum": "sha256:" + "1" * 64}]
        ev_tampered = [{"vault": "org", "note": "sources/recipe.md", "checksum": "sha256:" + "9" * 64}]
        t_b = self._make_obs("base", "timing.md", 1, "Timer 12m", "aaaaaaaaaaaa.1", category="decision", evidence=ev_orig)
        t_l = deepcopy(t_b); t_l.role = "left"
        t_r = deepcopy(t_b); t_r.role = "right"; t_r.evidence = ev_tampered
        r_b = self._make_obs("base", "review.md", 1, f"Approved [[Timing#^{t_b.line_id}]]",
                             "bbbbbbbbbbbb.1", category="endorsed",
                             pointers=[{"type": "endorses", "target": "Timing", "line_id": t_b.line_id, "resolved": True}])
        r_l = deepcopy(r_b); r_l.role = "left"
        r_r = deepcopy(r_b); r_r.role = "right"
        base_c = bc.StagedCopy(
            "base", Path("/b"), ["org"],
            bc.NoteSnapshot("base", "org", "review.md", r_b.note_checksum, r_b.raw_line + "\n", [r_b]),
            [], {}, [self._edge("endorses", r_b, t_b)],
            {"timing.md": bc.NoteSnapshot("base", "org", "timing.md", t_b.note_checksum, t_b.raw_line + "\n", [t_b])},
        )
        left_c = bc.StagedCopy(
            "left", Path("/l"), ["org"],
            bc.NoteSnapshot("left", "org", "review.md", r_l.note_checksum, r_l.raw_line + "\n", [r_l]),
            [], {}, [self._edge("endorses", r_l, t_l)],
            {"timing.md": bc.NoteSnapshot("left", "org", "timing.md", t_l.note_checksum, t_l.raw_line + "\n", [t_l])},
        )
        right_c = bc.StagedCopy(
            "right", Path("/r"), ["org"],
            bc.NoteSnapshot("right", "org", "review.md", r_r.note_checksum, r_r.raw_line + "\n", [r_r]),
            [], {}, [self._edge("endorses", r_r, t_r)],
            {"timing.md": bc.NoteSnapshot("right", "org", "timing.md", t_r.note_checksum, t_r.raw_line + "\n", [t_r])},
        )
        with self.assertRaises(bc.WithheldError) as ctx:
            bc.analyze(base_c, left_c, right_c, "person:bob", "org", "review.md")
        self.assertEqual(ctx.exception.reasons, ["unverified_ancestor"])

        # B2: Comparing --note review.md when both branches add observation A in timing.md and
        # endorsement E in review.md under the SAME post-base write_id ffffffffffff.1 ->
        # must flag conflicting_attribution (never no_divergence)!
        chk_b = self._make_obs("base", "review.md", 1, "Checklist open", "111111111111.1")
        chk_l = deepcopy(chk_b); chk_l.role = "left"
        chk_r = deepcopy(chk_b); chk_r.role = "right"
        ta_l = self._make_obs("left", "timing.md", 1, "Timer 15m", "ffffffffffff.1", category="decision")
        ta_r = deepcopy(ta_l); ta_r.role = "right"
        ea_l = self._make_obs("left", "review.md", 2, f"Approved [[Timing#^{ta_l.line_id}]]",
                              "ffffffffffff.1", category="endorsed",
                              pointers=[{"type": "endorses", "target": "Timing", "line_id": ta_l.line_id, "resolved": True}])
        ea_r = deepcopy(ea_l); ea_r.role = "right"
        rev_txt = chk_b.raw_line + "\n" + ea_l.raw_line + "\n"
        rev_chk = "sha256:" + bc.digest(rev_txt)
        for o in (chk_l, ea_l, chk_r, ea_r):
            o.note_checksum = rev_chk
        b2_base = bc.StagedCopy(
            "base", Path("/b"), ["org"],
            bc.NoteSnapshot("base", "org", "review.md", chk_b.note_checksum, chk_b.raw_line + "\n", [chk_b]),
            [], {}, [], {"timing.md": None},
        )
        b2_left = bc.StagedCopy(
            "left", Path("/l"), ["org"],
            bc.NoteSnapshot("left", "org", "review.md", rev_chk, rev_txt, [chk_l, ea_l]),
            [], {}, [self._edge("endorses", ea_l, ta_l)],
            {"timing.md": bc.NoteSnapshot("left", "org", "timing.md", ta_l.note_checksum, ta_l.raw_line + "\n", [ta_l])},
        )
        b2_right = bc.StagedCopy(
            "right", Path("/r"), ["org"],
            bc.NoteSnapshot("right", "org", "review.md", rev_chk, rev_txt, [chk_r, ea_r]),
            [], {}, [self._edge("endorses", ea_r, ta_r)],
            {"timing.md": bc.NoteSnapshot("right", "org", "timing.md", ta_r.note_checksum, ta_r.raw_line + "\n", [ta_r])},
        )
        b2_rep = bc.analyze(b2_base, b2_left, b2_right, "person:bob", "org", "review.md")
        self.assertEqual(b2_rep["status"], "review_required")
        self.assertEqual(b2_rep["conflicts"][0]["conflict_kind"], "conflicting_attribution")

        # B1/B2 post-base variant: outgoing target A has a corrupted multi-author write_id on both
        # branches (distinct from E's write_id) -> must still flag conflicting_attribution, never no_divergence!
        ta2_l = self._make_obs("left", "timing.md", 1, "Timer 15m", "dddddddddddd.1", category="decision")
        tb2_l = self._make_obs("left", "timing.md", 2, "Extra", "dddddddddddd.1",
                               author=self._make_author("person:bob", "22222222"))
        tb2_l.batch_index = 1
        ta2_r = deepcopy(ta2_l); ta2_r.role = "right"
        tb2_r = deepcopy(tb2_l); tb2_r.role = "right"
        t2_txt = ta2_l.raw_line + "\n" + tb2_l.raw_line + "\n"
        t2_chk = "sha256:" + bc.digest(t2_txt)
        for o in (ta2_l, tb2_l, ta2_r, tb2_r):
            o.note_checksum = t2_chk
        ea2_l = self._make_obs("left", "review.md", 2, f"Approved [[Timing#^{ta2_l.line_id}]]",
                               "eeeeeeeeeeee.1", category="endorsed",
                               pointers=[{"type": "endorses", "target": "Timing", "line_id": ta2_l.line_id, "resolved": True}])
        ea2_r = deepcopy(ea2_l); ea2_r.role = "right"
        rev2_txt = chk_b.raw_line + "\n" + ea2_l.raw_line + "\n"
        rev2_chk = "sha256:" + bc.digest(rev2_txt)
        chk2_l = deepcopy(chk_b); chk2_l.role = "left"; chk2_l.note_checksum = rev2_chk
        chk2_r = deepcopy(chk_b); chk2_r.role = "right"; chk2_r.note_checksum = rev2_chk
        ea2_l.note_checksum = rev2_chk
        ea2_r.note_checksum = rev2_chk
        b2m_left = bc.StagedCopy(
            "left", Path("/l"), ["org"],
            bc.NoteSnapshot("left", "org", "review.md", rev2_chk, rev2_txt, [chk2_l, ea2_l]),
            [], {}, [self._edge("endorses", ea2_l, ta2_l)],
            {"timing.md": bc.NoteSnapshot("left", "org", "timing.md", t2_chk, t2_txt, [ta2_l, tb2_l])},
        )
        b2m_right = bc.StagedCopy(
            "right", Path("/r"), ["org"],
            bc.NoteSnapshot("right", "org", "review.md", rev2_chk, rev2_txt, [chk2_r, ea2_r]),
            [], {}, [self._edge("endorses", ea2_r, ta2_r)],
            {"timing.md": bc.NoteSnapshot("right", "org", "timing.md", t2_chk, t2_txt, [ta2_r, tb2_r])},
        )
        b2m_lr = bc.analyze(b2_base, b2m_left, b2m_right, "person:bob", "org", "review.md")
        self.assertEqual(b2m_lr["status"], "review_required")
        self.assertEqual(b2m_lr["conflicts"][0]["conflict_kind"], "conflicting_attribution")
        b2m_rl_l, b2m_rl_r = self._reverse_copies(b2m_left, b2m_right)
        b2m_rl = bc.analyze(b2_base, b2m_rl_l, b2m_rl_r, "person:bob", "org", "review.md")
        self.assertEqual(flip_branches(b2m_lr), b2m_rl)

    def test_shared_outgoing_endorsement_missing_target_write_id_withheld(self):
        # B3: Comparing --note review.md when both branches share a post-base endorsement of
        # timing.md#^A whose write_id is missing on both branches -> withhold incomplete_lineage!
        rev_b = self._make_obs("base", "review.md", 1, "Checklist open", "aaaaaaaaaaaa.1")
        rev_l = deepcopy(rev_b); rev_l.role = "left"
        rev_r = deepcopy(rev_b); rev_r.role = "right"
        t_l = self._make_obs("left", "timing.md", 1, "Timer 12m", None, category="decision")
        t_r = deepcopy(t_l); t_r.role = "right"
        e_l = self._make_obs("left", "review.md", 2, f"Approved [[Timing#^{t_l.line_id}]]",
                             "bbbbbbbbbbbb.1", category="endorsed",
                             pointers=[{"type": "endorses", "target": "Timing", "line_id": t_l.line_id, "resolved": True}])
        e_r = deepcopy(e_l); e_r.role = "right"
        lr_txt = rev_b.raw_line + "\n" + e_l.raw_line + "\n"
        lr_chk = "sha256:" + bc.digest(lr_txt)
        for o in (rev_l, e_l, rev_r, e_r):
            o.note_checksum = lr_chk
        base_c = bc.StagedCopy("base", Path("/b"), ["org"],
                               bc.NoteSnapshot("base", "org", "review.md", rev_b.note_checksum, rev_b.raw_line + "\n", [rev_b]),
                               [], {}, [], {"timing.md": None})
        left_c = bc.StagedCopy("left", Path("/l"), ["org"],
                               bc.NoteSnapshot("left", "org", "review.md", lr_chk, lr_txt, [rev_l, e_l]),
                               [], {}, [self._edge("endorses", e_l, t_l)],
                               {"timing.md": bc.NoteSnapshot("left", "org", "timing.md", t_l.note_checksum, t_l.raw_line + "\n", [t_l])})
        right_c = bc.StagedCopy("right", Path("/r"), ["org"],
                                bc.NoteSnapshot("right", "org", "review.md", lr_chk, lr_txt, [rev_r, e_r]),
                                [], {}, [self._edge("endorses", e_r, t_r)],
                                {"timing.md": bc.NoteSnapshot("right", "org", "timing.md", t_r.note_checksum, t_r.raw_line + "\n", [t_r])})
        with self.assertRaises(bc.WithheldError) as ctx:
            bc.analyze(base_c, left_c, right_c, "person:bob", "org", "review.md")
        self.assertEqual(ctx.exception.reasons, ["incomplete_lineage"])

    def test_multi_author_single_write_id_and_endorsement_sort_symmetry(self):
        alice = self._make_author("person:alice", "11111111")
        bob = self._make_author("person:bob", "22222222")
        a_b = self._make_obs("base", "timing.md", 1, "Timer 12m", "aaaaaaaaaaaa.1", category="decision", author=alice)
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
        lr_chk = "sha256:" + bc.digest(lr_txt)
        for o in (a_l, b_l, c_l, a_r, b_r, c_r):
            o.note_checksum = lr_chk
        base_c = bc.StagedCopy("base", Path("/b"), ["org"],
                               bc.NoteSnapshot("base", "org", "timing.md", a_b.note_checksum, b_txt, [a_b]),
                               [], {})
        left_c = bc.StagedCopy("left", Path("/l"), ["org"],
                               bc.NoteSnapshot("left", "org", "timing.md", lr_chk, lr_txt, [a_l, b_l, c_l]),
                               [], {})
        right_c = bc.StagedCopy("right", Path("/r"), ["org"],
                                bc.NoteSnapshot("right", "org", "timing.md", lr_chk, lr_txt, [a_r, b_r, c_r]),
                                [], {})
        rep = bc.analyze(base_c, left_c, right_c, "person:bob", "org", "timing.md")
        self.assertEqual(rep["status"], "review_required")
        self.assertEqual(len(rep["shared_occurrences"]), 1)
        self.assertEqual(rep["conflicts"][0]["conflict_kind"], "conflicting_attribution")

        # Case 2: Same endorsement write_id/body/target, Alice on left and Bob on right -> symmetric sort!
        a_l2 = deepcopy(a_b); a_l2.role = "left"
        a_r2 = deepcopy(a_b); a_r2.role = "right"
        e_l = self._make_obs("left", "review.md", 1, f"Approved [[Timing#^{a_b.line_id}]]",
                             "eeeeeeeeeeee.1", category="endorsed", author=alice,
                             pointers=[{"type": "endorses", "target": "Timing", "line_id": a_b.line_id, "resolved": True}])
        e_r = self._make_obs("right", "review.md", 1, f"Approved [[Timing#^{a_b.line_id}]]",
                             "eeeeeeeeeeee.1", category="endorsed", author=bob,
                             pointers=[{"type": "endorses", "target": "Timing", "line_id": a_b.line_id, "resolved": True}])
        lc2 = bc.StagedCopy("left", Path("/l"), ["org"],
                            bc.NoteSnapshot("left", "org", "timing.md", a_l2.note_checksum, b_txt, [a_l2]),
                            [self._edge("endorses", e_l, a_l2)],
                            {"review.md": bc.NoteSnapshot("left", "org", "review.md", e_l.note_checksum, e_l.raw_line + "\n", [e_l])})
        rc2 = bc.StagedCopy("right", Path("/r"), ["org"],
                            bc.NoteSnapshot("right", "org", "timing.md", a_r2.note_checksum, b_txt, [a_r2]),
                            [self._edge("endorses", e_r, a_r2)],
                            {"review.md": bc.NoteSnapshot("right", "org", "review.md", e_r.note_checksum, e_r.raw_line + "\n", [e_r])})
        lr2 = bc.analyze(base_c, lc2, rc2, "person:bob", "org", "timing.md")
        rl2_l, rl2_r = self._reverse_copies(lc2, rc2)
        rl2 = bc.analyze(base_c, rl2_l, rl2_r, "person:bob", "org", "timing.md")
        self.assertEqual(flip_branches(lr2), rl2)

        # Case 3 (S2): Same endorsement write_id/author/body/target, differing ONLY in evidence -> symmetric!
        ev_a = [{"vault": "org", "note": "sources/a.md", "checksum": "sha256:" + "1" * 64}]
        ev_b = [{"vault": "org", "note": "sources/b.md", "checksum": "sha256:" + "2" * 64}]
        e_ev_l = self._make_obs("left", "review.md", 1, f"Approved [[Timing#^{a_b.line_id}]]",
                                "eeeeeeeeeeee.2", category="endorsed", author=bob, evidence=ev_a,
                                pointers=[{"type": "endorses", "target": "Timing", "line_id": a_b.line_id, "resolved": True}])
        e_ev_r = self._make_obs("right", "review.md", 1, f"Approved [[Timing#^{a_b.line_id}]]",
                                "eeeeeeeeeeee.2", category="endorsed", author=bob, evidence=ev_b,
                                pointers=[{"type": "endorses", "target": "Timing", "line_id": a_b.line_id, "resolved": True}])
        lc3 = bc.StagedCopy("left", Path("/l"), ["org"],
                            bc.NoteSnapshot("left", "org", "timing.md", a_l2.note_checksum, b_txt, [a_l2]),
                            [self._edge("endorses", e_ev_l, a_l2)],
                            {"review.md": bc.NoteSnapshot("left", "org", "review.md", e_ev_l.note_checksum, e_ev_l.raw_line + "\n", [e_ev_l])})
        rc3 = bc.StagedCopy("right", Path("/r"), ["org"],
                            bc.NoteSnapshot("right", "org", "timing.md", a_r2.note_checksum, b_txt, [a_r2]),
                            [self._edge("endorses", e_ev_r, a_r2)],
                            {"review.md": bc.NoteSnapshot("right", "org", "review.md", e_ev_r.note_checksum, e_ev_r.raw_line + "\n", [e_ev_r])})
        lr3 = bc.analyze(base_c, lc3, rc3, "person:bob", "org", "timing.md")
        rl3_l, rl3_r = self._reverse_copies(lc3, rc3)
        rl3 = bc.analyze(base_c, rl3_l, rl3_r, "person:bob", "org", "timing.md")
        self.assertEqual(lr3["conflicts"][0]["conflict_kind"], "conflicting_attribution")
        self.assertEqual(flip_branches(lr3), rl3)

        # Case 3b (S2): Same endorsement write_id/author/body/target/evidence, differing ONLY in `written` -> symmetric!
        e_wr_l = deepcopy(e_ev_l); e_wr_l.evidence = ev_a; e_wr_l.written = "2026-12-28"
        e_wr_r = deepcopy(e_ev_r); e_wr_r.evidence = ev_a; e_wr_r.written = "2026-12-29"
        lc3b = bc.StagedCopy("left", Path("/l"), ["org"],
                             bc.NoteSnapshot("left", "org", "timing.md", a_l2.note_checksum, b_txt, [a_l2]),
                             [self._edge("endorses", e_wr_l, a_l2)],
                             {"review.md": bc.NoteSnapshot("left", "org", "review.md", e_wr_l.note_checksum, e_wr_l.raw_line + "\n", [e_wr_l])})
        rc3b = bc.StagedCopy("right", Path("/r"), ["org"],
                             bc.NoteSnapshot("right", "org", "timing.md", a_r2.note_checksum, b_txt, [a_r2]),
                             [self._edge("endorses", e_wr_r, a_r2)],
                             {"review.md": bc.NoteSnapshot("right", "org", "review.md", e_wr_r.note_checksum, e_wr_r.raw_line + "\n", [e_wr_r])})
        lr3b = bc.analyze(base_c, lc3b, rc3b, "person:bob", "org", "timing.md")
        rl3b_l, rl3b_r = self._reverse_copies(lc3b, rc3b)
        rl3b = bc.analyze(base_c, rl3b_l, rl3b_r, "person:bob", "org", "timing.md")
        self.assertEqual(lr3b["conflicts"][0]["conflict_kind"], "conflicting_attribution")
        self.assertEqual(flip_branches(lr3b), rl3b)

        # Case 4 (S6): Incompatible author on identical text against shared base observation ->
        # must be conflicting_attribution, NOT an ordinary one-sided addition!
        dup_bob = self._make_obs("left", "timing.md", 2, "Timer 12m", "dddddddddddd.1",
                                 category="decision", author=bob)
        l4_txt = a_b.raw_line + "\n" + dup_bob.raw_line + "\n"
        l4_chk = "sha256:" + bc.digest(l4_txt)
        a_l4 = deepcopy(a_b); a_l4.role = "left"; a_l4.note_checksum = l4_chk
        dup_bob.note_checksum = l4_chk
        lc4 = bc.StagedCopy("left", Path("/l"), ["org"],
                            bc.NoteSnapshot("left", "org", "timing.md", l4_chk, l4_txt, [a_l4, dup_bob]),
                            [], {})
        rc4 = bc.StagedCopy("right", Path("/r"), ["org"],
                            bc.NoteSnapshot("right", "org", "timing.md", a_r2.note_checksum, b_txt, [a_r2]),
                            [], {})
        lr4 = bc.analyze(base_c, lc4, rc4, "person:bob", "org", "timing.md")
        self.assertEqual(lr4["one_sided_changes"], [])
        self.assertEqual(len(lr4["conflicts"]), 1)
        self.assertEqual(lr4["conflicts"][0]["conflict_kind"], "conflicting_attribution")
        rl4_l, rl4_r = self._reverse_copies(lc4, rc4)
        rl4 = bc.analyze(base_c, rl4_l, rl4_r, "person:bob", "org", "timing.md")
        self.assertEqual(flip_branches(lr4), rl4)

        # Case 5 (B4): Both branches cloned from an intermediate copy containing Bob's identical body
        # under a distinct shared post-base write_id -> MUST be conflicting_attribution, NOT no_divergence!
        dup_bob_r = deepcopy(dup_bob); dup_bob_r.role = "right"
        a_r5 = deepcopy(a_l4); a_r5.role = "right"
        rc5 = bc.StagedCopy("right", Path("/r"), ["org"],
                            bc.NoteSnapshot("right", "org", "timing.md", l4_chk, l4_txt, [a_r5, dup_bob_r]),
                            [], {})
        lr5 = bc.analyze(base_c, lc4, rc5, "person:bob", "org", "timing.md")
        self.assertEqual(lr5["status"], "review_required")
        self.assertEqual(len(lr5["conflicts"]), 1)
        self.assertEqual(lr5["conflicts"][0]["conflict_kind"], "conflicting_attribution")
        rl5_l, rl5_r = self._reverse_copies(lc4, rc5)
        rl5 = bc.analyze(base_c, rl5_l, rl5_r, "person:bob", "org", "timing.md")
        self.assertEqual(flip_branches(lr5), rl5)

        # Case 6: Two branch-local competing corrections with IDENTICAL body by DIFFERENT authors
        # must remain `competing_corrections` with common predecessor intact (not split!).
        c_alice = self._make_obs(
            "left", "timing.md", 2, f"Timer 15m [[Timing#^{a_b.line_id}]]", "eeeeeeeeeeee.1",
            category="supersedes", author=alice,
            pointers=[{"type": "supersedes", "target": "Timing", "line_id": a_b.line_id, "resolved": True}],
        )
        c_bob = self._make_obs(
            "right", "timing.md", 2, f"Timer 15m [[Timing#^{a_b.line_id}]]", "ffffffffffff.1",
            category="supersedes", author=bob,
            pointers=[{"type": "supersedes", "target": "Timing", "line_id": a_b.line_id, "resolved": True}],
        )
        l6_txt = a_b.raw_line + "\n" + c_alice.raw_line + "\n"
        l6_chk = "sha256:" + bc.digest(l6_txt)
        a_l6 = deepcopy(a_b); a_l6.role = "left"; a_l6.note_checksum = l6_chk; c_alice.note_checksum = l6_chk
        a_r6 = deepcopy(a_b); a_r6.role = "right"; a_r6.note_checksum = l6_chk; c_bob.note_checksum = l6_chk
        lc6 = bc.StagedCopy("left", Path("/l"), ["org"],
                            bc.NoteSnapshot("left", "org", "timing.md", l6_chk, l6_txt, [a_l6, c_alice]),
                            [self._edge("supersedes", c_alice, a_l6)], {},
                            [self._edge("supersedes", c_alice, a_l6)], {})
        rc6 = bc.StagedCopy("right", Path("/r"), ["org"],
                            bc.NoteSnapshot("right", "org", "timing.md", l6_chk, l6_txt, [a_r6, c_bob]),
                            [self._edge("supersedes", c_bob, a_r6)], {},
                            [self._edge("supersedes", c_bob, a_r6)], {})
        lr6 = bc.analyze(base_c, lc6, rc6, "person:bob", "org", "timing.md")
        self.assertEqual(len(lr6["conflicts"]), 1)
        self.assertEqual(lr6["conflicts"][0]["conflict_kind"], "competing_corrections")
        self.assertEqual(lr6["conflicts"][0]["predecessor"]["write_id"], "aaaaaaaaaaaa.1")
        self.assertTrue(lr6["conflicts"][0]["duplicate_body_across_writes"])
        rl6_l, rl6_r = self._reverse_copies(lc6, rc6)
        rl6 = bc.analyze(base_c, rl6_l, rl6_r, "person:bob", "org", "timing.md")
        self.assertEqual(flip_branches(lr6), rl6)

        # Case 7: Multiplicity > 2 in collapse_indistinguishable_branch_pairs remains symmetric.
        items_fwd = [{"branch": "left", "v": 1}, {"branch": "left", "v": 1}, {"branch": "right", "v": 1}]
        items_rev = [{"branch": "right", "v": 1}, {"branch": "right", "v": 1}, {"branch": "left", "v": 1}]
        c_fwd = bc.collapse_indistinguishable_branch_pairs(items_fwd, lambda x: x["v"])
        c_rev = bc.collapse_indistinguishable_branch_pairs(items_rev, lambda x: x["v"])
        self.assertEqual(flip_branches(c_fwd), c_rev)
        self.assertEqual([x["branch"] for x in c_fwd], ["both", "left"])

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
                "from": {"vault": "org", "note": "review.md", "checksum": "sha256:" + "1" * 64,
                         "lines": [1, 1], "line_id": "111111111111"},
                "to": {"vault": "org", "note": "other.md", "checksum": "sha256:" + "2" * 64,
                       "lines": [1, 1], "line_id": "222222222222"},
            }]
            with self.assertRaises(bc.WithheldError) as r_ctx:
                runner.parse_review_relations(wrong_dest, "org", "timing.md", ["org"], direction="in")
            self.assertEqual(r_ctx.exception.reasons, ["incomplete_rebuild"])

            # 3 (S5). Control with VALID evidence succeeds; stale checksum on evidence fails with incomplete_rebuild.
            raw = "- [fact] Hello\n"
            body = "[fact] Hello"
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
            ev_target = {"vault": "org", "note": "sources/recipe.md", "checksum": "sha256:" + "1" * 64}
            valid_ev = {
                "edges": [{
                    "kind": "evidence",
                    "from": {"vault": "org", "note": "timing.md", "checksum": chk,
                             "lines": [1, 1], "line_id": lid},
                    "to": ev_target,
                }],
                "more": False,
                "vaults": ["org", "person/bob"],
            }
            runner.call = lambda root, tool, args: (0, fake_read if tool == "read" else valid_ev)
            snap_ok = runner.read_whole_note(Path(tmp), "left", "org", "timing.md", ["org", "person/bob"])
            self.assertIsNotNone(snap_ok)
            self.assertEqual(snap_ok.observations[0].evidence, [ev_target])

            stale_ev = {
                "edges": [{
                    "kind": "evidence",
                    "from": {"vault": "org", "note": "timing.md", "checksum": "sha256:" + "0" * 64,
                             "lines": [1, 1], "line_id": lid},
                    "to": ev_target,
                }],
                "more": False,
                "vaults": ["org", "person/bob"],
            }
            runner.call = lambda root, tool, args: (0, fake_read if tool == "read" else stale_ev)
            with self.assertRaises(bc.WithheldError) as ev_ctx:
                runner.read_whole_note(Path(tmp), "left", "org", "timing.md", ["org", "person/bob"])
            self.assertEqual(ev_ctx.exception.reasons, ["incomplete_rebuild"])

            # 4 (S5). Out-of-reach evidence destination (person/alice for Bob) -> access_denied!
            out_of_reach_ev = {
                "edges": [{
                    "kind": "evidence",
                    "from": {"vault": "org", "note": "timing.md", "checksum": chk,
                             "lines": [1, 1], "line_id": lid},
                    "to": {"vault": "person/alice", "note": "trial.md", "checksum": "sha256:" + "1" * 64},
                }],
                "more": False,
                "vaults": ["org", "person/bob"],
            }
            runner.call = lambda root, tool, args: (0, fake_read if tool == "read" else out_of_reach_ev)
            with self.assertRaises(bc.WithheldError) as oor_ctx:
                runner.read_whole_note(Path(tmp), "left", "org", "timing.md", ["org", "person/bob"])
            self.assertEqual(oor_ctx.exception.reasons, ["access_denied"])

            # 5 (S5). Empty evidence destination {} -> incomplete_rebuild!
            empty_dst_ev = {
                "edges": [{
                    "kind": "evidence",
                    "from": {"vault": "org", "note": "timing.md", "checksum": chk,
                             "lines": [1, 1], "line_id": lid},
                    "to": {},
                }],
                "more": False,
                "vaults": ["org", "person/bob"],
            }
            runner.call = lambda root, tool, args: (0, fake_read if tool == "read" else empty_dst_ev)
            with self.assertRaises(bc.WithheldError) as emp_ctx:
                runner.read_whole_note(Path(tmp), "left", "org", "timing.md", ["org", "person/bob"])
            self.assertEqual(emp_ctx.exception.reasons, ["incomplete_rebuild"])

            # 6 (S5). links page with out-of-reach vaults scope -> access_denied; missing target vault -> incomplete_rebuild!
            bad_page_scope = dict(valid_ev, vaults=["org", "person/alice"])
            runner.call = lambda root, tool, args: (0, fake_read if tool == "read" else bad_page_scope)
            with self.assertRaises(bc.WithheldError) as bps_ctx:
                runner.read_whole_note(Path(tmp), "left", "org", "timing.md", ["org", "person/bob"])
            self.assertEqual(bps_ctx.exception.reasons, ["access_denied"])

            missing_target_scope = dict(valid_ev, vaults=["person/bob"])
            runner.call = lambda root, tool, args: (0, fake_read if tool == "read" else missing_target_scope)
            with self.assertRaises(bc.WithheldError) as mts_ctx:
                runner.read_whole_note(Path(tmp), "left", "org", "timing.md", ["org", "person/bob"])
            self.assertEqual(mts_ctx.exception.reasons, ["incomplete_rebuild"])

            # Valid SHA-256 commit OID and repo-only code evidence destination are accepted.
            bc.validate_evidence_target({"repo": "app", "commit": "a" * 64}, ["org"])
            bc.validate_evidence_target({"repo": "app"}, ["org"])

            # 7 (S4). Detailed read omitting 'lines' field must fail with incomplete_rebuild.
            no_lines_read = {k: v for k, v in fake_read.items() if k != "lines"}
            runner.call = lambda root, tool, args: (0, no_lines_read if tool == "read" else {"edges": [], "more": False, "vaults": ["org"]})
            with self.assertRaises(bc.WithheldError) as nl_ctx:
                runner.read_whole_note(Path(tmp), "left", "org", "timing.md", ["org"])
            self.assertEqual(nl_ctx.exception.reasons, ["incomplete_rebuild"])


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
        self.assertTrue(change["target_predecessors"][0]["in_common_snapshot"])
        self.assertEqual(len(change["endorsement_targets"]), 1)
        et = change["endorsement_targets"][0]
        self.assertEqual(et["endorsement_write_id"], approval["write_id"])
        self.assertEqual(et["endorsed_revision_note"], "timing.md")
        self.assertEqual(et["endorsed_revision_line_id"], shared["written"][0]["line_id"])
        self.assertEqual(et["endorsed_revision_write_id"], shared["write_id"])
        self.assertTrue(et["applies_only_to_endorsed_revision"])
        self.assertEqual(flip_branches(lr), rl)

        # S1: Opposing outgoing contradiction on right targeting the same common external predecessor
        # timing.md#^A produces an endorsement_vs_contradiction conflict!
        self.append_obs(
            right, fixture.REVIEW,
            [{"category": "contradiction",
              "text": f"Timer failed [[Timing#^{shared['written'][0]['line_id']}]]",
              "provenance": "stated", "unsourced": "Kitchen check"}],
            person="bob", expected_checksum=base_rev["checksum"],
        )
        conf_lr = self.run_compare(base=base, left=left, right=right, person="bob",
                                   vault="org", note="review.md", expected_status=1)
        conf_rl = self.run_compare(base=base, left=right, right=left, person="bob",
                                   vault="org", note="review.md", expected_status=1)
        self.assertEqual(len(conf_lr["conflicts"]), 1)
        self.assertEqual(conf_lr["conflicts"][0]["conflict_kind"], "endorsement_vs_contradiction")
        self.assertTrue(conf_lr["conflicts"][0]["predecessor"]["in_common_snapshot"])
        self.assertEqual(flip_branches(conf_lr), conf_rl)

    def test_related_note_unreferenced_observation_never_reports_no_divergence(self):
        # B1: Base has timing.md + endorsement in review.md. Left appends a logged fact to
        # review.md without prose or blank lines. Right is unchanged. Must NOT return no_divergence!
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
            base_end = fixture.endorse(self.binary, original, shared)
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
        self.append_obs(
            left, fixture.REVIEW,
            [{"category": "fact", "text": "Approval withdrawn pending recount.",
              "provenance": "stated", "unsourced": "Kitchen log"}],
            person="bob", expected_checksum=base_end["checksum"],
        )

        lr = self.run_compare(base=base, left=left, right=right, person="bob", expected_status=1)
        rl = self.run_compare(base=base, left=right, right=left, person="bob", expected_status=1)
        self.assertEqual(lr["status"], "review_required")
        self.assertEqual(len(lr["one_sided_changes"]), 1)
        self.assertEqual(lr["one_sided_changes"][0]["occurrence"]["note"], "review.md")
        self.assertEqual(flip_branches(lr), rl)

        # B3 (variant 1): Both branches independently append identical fact to review.md under
        # distinct write_ids (identical file bytes!) -> must flag independent_duplicate_write!
        self.append_obs(
            right, fixture.REVIEW,
            [{"category": "fact", "text": "Approval withdrawn pending recount.",
              "provenance": "stated", "unsourced": "Kitchen log"}],
            person="bob", expected_checksum=base_end["checksum"],
        )
        b3_lr = self.run_compare(base=base, left=left, right=right, person="bob", expected_status=1)
        b3_rl = self.run_compare(base=base, left=right, right=left, person="bob", expected_status=1)
        self.assertEqual(b3_lr["status"], "review_required")
        self.assertEqual(len(b3_lr["conflicts"]), 1)
        self.assertEqual(b3_lr["conflicts"][0]["conflict_kind"], "independent_duplicate_write")
        self.assertEqual(flip_branches(b3_lr), b3_rl)

        # B3 (variant 2): Missing write log on post-base fact in review.md -> withheld incomplete_lineage!
        missing_log_branch = home / "missing_log_branch"
        self.clone_branch(left, missing_log_branch, head)
        # Find the post-base write_id in review.md (second line) and delete its write log.
        b3_wid = [e["occurrence"]["write_id"] for e in b3_lr["conflicts"][0]["entries"] if e["branch"] == "left"][0]
        fixture.log_file(missing_log_branch, "org", b3_wid).unlink()
        inc_rep = self.run_compare(base=base, left=left, right=missing_log_branch, person="bob", expected_status=2)
        self.assertEqual(inc_rep["withheld_reasons"], ["incomplete_lineage"])

    def test_one_sided_new_related_note_freeform_prose_not_dropped(self):
        # S3: Left creates review.md with an endorsement AND appends freeform withdrawal prose.
        # Right has no review.md. Both the endorsement and withdrawal prose MUST appear in the report!
        home = self.make_env_root()
        base, _, shared, _, _, head = self.seed_base(home)
        left = home / "left"
        right = home / "right"
        self.clone_branch(base, left, head)
        self.clone_branch(base, right, head)

        old_env = os.environ.copy()
        try:
            os.environ.update(HOME=str(home), XDG_CONFIG_HOME=str(home), GIT_CONFIG_NOSYSTEM="1")
            fixture.endorse(self.binary, left, shared)
            fixture.sync(self.binary, left)
        finally:
            os.environ.clear()
            os.environ.update(old_env)
        with (left / "vaults/org/review.md").open("a", encoding="utf-8") as handle:
            handle.write("\nApproval withdrawn. Do not use this recommendation.\n")

        lr = self.run_compare(base=base, left=left, right=right, person="bob", expected_status=1)
        rl = self.run_compare(base=base, left=right, right=left, person="bob", expected_status=1)
        self.assertEqual(len(lr["one_sided_changes"]), 1)
        self.assertEqual(len(lr["non_observation_changes"]), 1)
        self.assertIn("Approval withdrawn. Do not use this recommendation.\n",
                      lr["non_observation_changes"][0]["texts"])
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

    def grow_common(self, home: Path, seed: Path, head: str) -> Path:
        """A copy of the seed that takes further writes before it serves as the common snapshot."""
        common = home / "common"
        self.clone_branch(seed, common, head)
        return common

    def compare_both_orders(self, *, base: Path, left: Path, right: Path, note: str,
                            expected_status: int, person: str = "bob") -> dict:
        """Run the command with the branches as given and swapped, and hold the two reports equal."""
        lr = self.run_compare(base=base, left=left, right=right, person=person,
                              note=note, expected_status=expected_status)
        rl = self.run_compare(base=base, left=right, right=left, person=person,
                              note=note, expected_status=expected_status)
        self.assertEqual(flip_branches(lr), rl)
        return lr

    def test_outgoing_target_line_without_write_log_withheld_reversed(self):
        # The subject review.md endorses a line of timing.md in the common snapshot. One branch
        # adds a line to timing.md that no relation touches, and its write log is lost.
        home = self.make_env_root()
        seed, _, shared, _, _, head = self.seed_base(home)
        base = self.grow_common(home, seed, head)
        self.append_obs(
            base, fixture.REVIEW,
            [{"category": "endorsed", "text": f"Approved [[Timing#^{shared['written'][0]['line_id']}]]",
              "provenance": "stated", "unsourced": "Kitchen review"}],
            person="bob", title="Review",
        )
        left = home / "left"
        right = home / "right"
        self.clone_branch(base, left, head)
        self.clone_branch(base, right, head)
        added = self.append_obs(
            right, fixture.SHARED,
            [{"category": "fact", "text": "The fan oven runs ten degrees hot.",
              "provenance": "stated", "unsourced": "Kitchen log"}],
            person="bob", expected_checksum=shared["checksum"],
        )
        fixture.log_file(right, "org", added["write_id"]).unlink()

        lr = self.compare_both_orders(base=base, left=left, right=right, note="review.md", expected_status=2)
        self.assertEqual(lr["status"], "withheld")
        self.assertTrue(lr["conclusions_withheld"])
        self.assertEqual(lr["withheld_reasons"], ["incomplete_lineage"])
        self.assertEqual(lr["incomplete_lineage"], [{
            "branch": "right",
            "vault": "org",
            "note": "timing.md",
            "line": added["written"][0]["line"],
            "line_id": added["written"][0]["line_id"],
            "missing": ["write_id"],
        }])

    def test_competing_corrections_survive_attribution_conflict_of_their_batch_reversed(self):
        # One write holds fact A and an endorsement of `Timing`. A second note named Timing.md
        # takes that title on one branch, so the endorsement resolves on the other branch only and
        # the write is an attribution conflict. Both branches correct A, each in its own way.
        home = self.make_env_root()
        seed, _, shared, _, _, head = self.seed_base(home)
        base = self.grow_common(home, seed, head)
        batch = self.append_obs(
            base, fixture.SHARED,
            [{"category": "fact", "text": "Rest the dough ten minutes.",
              "provenance": "stated", "unsourced": "Kitchen log"},
             {"category": "endorsed", "text": f"Approved [[Timing#^{shared['written'][0]['line_id']}]]",
              "provenance": "stated", "unsourced": "Kitchen check"}],
            person="bob", expected_checksum=shared["checksum"],
        )
        fact_id = batch["written"][0]["line_id"]
        left = home / "left"
        right = home / "right"
        self.clone_branch(base, left, head)
        self.clone_branch(base, right, head)
        (left / "vaults/org/Timing.md").write_text("# Shadow\n\nA page that takes the title.\n")
        fixture.sync(self.binary, left)
        l_corr = self.append_obs(
            left, fixture.SHARED,
            [{"category": "supersedes", "text": f"Rest the dough twelve minutes [[timing#^{fact_id}]]",
              "provenance": "stated", "unsourced": "Left trial"}],
            person="alice", expected_checksum=batch["checksum"],
        )
        r_corr = self.append_obs(
            right, fixture.SHARED,
            [{"category": "supersedes", "text": f"Rest the dough fifteen minutes [[timing#^{fact_id}]]",
              "provenance": "stated", "unsourced": "Right trial"}],
            person="bob", expected_checksum=batch["checksum"],
        )

        # With the write in the common snapshot, and with the same write made after an older one.
        for label, common, in_common in (("common", base, True), ("post-base", seed, False)):
            with self.subTest(batch=label):
                lr = self.compare_both_orders(base=common, left=left, right=right,
                                              note="timing.md", expected_status=1)
                self.assertEqual(sorted(c["conflict_kind"] for c in lr["conflicts"]),
                                 ["competing_corrections", "conflicting_attribution"])
                competing, attribution = lr["conflicts"]
                self.assertEqual(competing["predecessor"]["note"], "timing.md")
                self.assertEqual(competing["predecessor"]["line_id"], fact_id)
                self.assertEqual(competing["predecessor"]["write_id"], batch["write_id"])
                self.assertIs(competing["predecessor"]["in_common_snapshot"], in_common)
                self.assertEqual(
                    sorted((e["branch"], e["relation"], e["occurrence"]["write_id"]) for e in competing["entries"]),
                    sorted([("left", "supersedes", l_corr["write_id"]), ("right", "supersedes", r_corr["write_id"])]),
                )
                self.assertEqual({e["occurrence"]["write_id"] for e in attribution["entries"]},
                                 {batch["write_id"]})
                self.assertEqual(lr["one_sided_changes"], [])
                for change in lr["proposed_reviews"]:
                    self.assertEqual(change["review_kind"], "conflict")

    def test_one_sided_endorsement_of_mixed_author_batch_is_attribution_conflict_reversed(self):
        # On one branch a single write log claims two lines of timing.md with different recorded
        # authors. The same branch endorses one of them from review.md.
        home = self.make_env_root()
        seed, _, shared, _, _, head = self.seed_base(home)
        base = self.grow_common(home, seed, head)
        checklist = self.append_obs(
            base, fixture.REVIEW,
            [{"category": "fact", "text": "Review checklist opened.",
              "provenance": "stated", "unsourced": "Kitchen log"}],
            person="bob", title="Review",
        )
        left = home / "left"
        right = home / "right"
        self.clone_branch(base, left, head)
        self.clone_branch(base, right, head)
        first = self.append_obs(
            left, fixture.SHARED,
            [{"category": "fact", "text": "Proof the dough overnight.",
              "provenance": "stated", "unsourced": "Kitchen log"}],
            person="bob", expected_checksum=shared["checksum"],
        )
        second = self.append_obs(
            left, fixture.SHARED,
            [{"category": "fact", "text": "Chill the tray first.",
              "provenance": "stated", "unsourced": "Kitchen log"}],
            person="alice", expected_checksum=first["checksum"],
        )
        first_log = fixture.log_file(left, "org", first["write_id"])
        second_log = fixture.log_file(left, "org", second["write_id"])
        entry = json.loads(first_log.read_bytes())
        other = json.loads(second_log.read_bytes())
        entry["lines"] = entry["lines"] + other["lines"]
        entry["after"] = other["after"]
        first_log.write_text(json.dumps(entry) + "\n")
        second_log.unlink()
        fixture.sync(self.binary, left)
        approval = self.append_obs(
            left, fixture.REVIEW,
            [{"category": "endorsed", "text": f"Approved [[Timing#^{first['written'][0]['line_id']}]]",
              "provenance": "stated", "unsourced": "Kitchen review"}],
            person="bob", expected_checksum=checklist["checksum"],
        )

        for note in ("review.md", "timing.md"):
            with self.subTest(note=note):
                lr = self.compare_both_orders(base=base, left=left, right=right, note=note, expected_status=1)
                self.assertEqual(lr["one_sided_changes"], [])
                self.assertEqual({c["conflict_kind"] for c in lr["conflicts"]}, {"conflicting_attribution"})
                citing = [c for c in lr["conflicts"]
                          if any(e["occurrence"]["write_id"] == approval["write_id"] for e in c["entries"])]
                self.assertEqual(len(citing), 1)
                self.assertEqual([(e["branch"], e["relation"]) for e in citing[0]["entries"]],
                                 [("left", "endorses")])
                pins = citing[0]["proposed_review"]["endorsement_targets"]
                self.assertEqual(
                    [(p["branch"], p["endorsement_write_id"], p["endorsed_revision_note"],
                      p["endorsed_revision_line_id"], p["endorsed_revision_write_id"]) for p in pins],
                    [("left", approval["write_id"], "timing.md",
                      first["written"][0]["line_id"], first["write_id"])],
                )
                for review in lr["proposed_reviews"]:
                    self.assertEqual((review["review_kind"], review["conflict_kind"]),
                                     ("conflict", "conflicting_attribution"))

    def test_competing_corrections_inside_related_note_from_either_subject_reversed(self):
        # review.md endorses timing.md and also holds a fact of its own. Both branches correct
        # that fact, each in its own way. The conflict is the same whichever note is compared.
        home = self.make_env_root()
        seed, _, shared, _, _, head = self.seed_base(home)
        base = self.grow_common(home, seed, head)
        approval = self.append_obs(
            base, fixture.REVIEW,
            [{"category": "endorsed", "text": f"Approved [[Timing#^{shared['written'][0]['line_id']}]]",
              "provenance": "stated", "unsourced": "Kitchen review"}],
            person="bob", title="Review",
        )
        fact = self.append_obs(
            base, fixture.REVIEW,
            [{"category": "fact", "text": "The taste panel met on Monday.",
              "provenance": "stated", "unsourced": "Kitchen log"}],
            person="bob", expected_checksum=approval["checksum"],
        )
        fact_id = fact["written"][0]["line_id"]
        left = home / "left"
        right = home / "right"
        self.clone_branch(base, left, head)
        self.clone_branch(base, right, head)
        l_corr = self.append_obs(
            left, fixture.REVIEW,
            [{"category": "supersedes", "text": f"The taste panel met on Tuesday [[Review#^{fact_id}]]",
              "provenance": "stated", "unsourced": "Left diary"}],
            person="bob", expected_checksum=fact["checksum"],
        )
        r_corr = self.append_obs(
            right, fixture.REVIEW,
            [{"category": "supersedes", "text": f"The taste panel met on Wednesday [[Review#^{fact_id}]]",
              "provenance": "stated", "unsourced": "Right diary"}],
            person="alice", expected_checksum=fact["checksum"],
        )

        conflicts = {}
        for note in ("timing.md", "review.md"):
            with self.subTest(note=note):
                lr = self.compare_both_orders(base=base, left=left, right=right, note=note, expected_status=1)
                self.assertEqual([c["conflict_kind"] for c in lr["conflicts"]], ["competing_corrections"])
                conflict = lr["conflicts"][0]
                self.assertEqual(conflict["predecessor"]["note"], "review.md")
                self.assertEqual(conflict["predecessor"]["line_id"], fact_id)
                self.assertEqual(conflict["predecessor"]["write_id"], fact["write_id"])
                self.assertTrue(conflict["predecessor"]["in_common_snapshot"])
                self.assertEqual(
                    sorted((e["branch"], e["relation"], e["occurrence"]["write_id"]) for e in conflict["entries"]),
                    sorted([("left", "supersedes", l_corr["write_id"]), ("right", "supersedes", r_corr["write_id"])]),
                )
                self.assertEqual(lr["one_sided_changes"], [])
                conflicts[note] = lr["conflicts"]
        self.assertEqual(conflicts["timing.md"], conflicts["review.md"])

    def test_endorsement_of_two_lines_keeps_both_pins_opposite_a_correction_reversed(self):
        # One line of review.md endorses lines A and B of timing.md. The other branch corrects A.
        home = self.make_env_root()
        seed, _, shared, _, _, head = self.seed_base(home)
        first_id = shared["written"][0]["line_id"]
        base = self.grow_common(home, seed, head)
        second = self.append_obs(
            base, fixture.SHARED,
            [{"category": "fact", "text": "Preheat for ten minutes.",
              "provenance": "stated", "unsourced": "Kitchen log"}],
            person="bob", expected_checksum=shared["checksum"],
        )
        second_id = second["written"][0]["line_id"]
        left = home / "left"
        right = home / "right"
        self.clone_branch(base, left, head)
        self.clone_branch(base, right, head)
        approval = self.append_obs(
            left, fixture.REVIEW,
            [{"category": "endorsed",
              "text": f"Approved both [[Timing#^{first_id}]] [[Timing#^{second_id}]]",
              "provenance": "stated", "unsourced": "Kitchen review"}],
            person="bob", title="Review",
        )
        correction = self.append_obs(
            right, fixture.SHARED,
            [{"category": "supersedes", "text": f"Use fourteen minutes [[Timing#^{first_id}]]",
              "provenance": "stated", "unsourced": "Right trial"}],
            person="alice", expected_checksum=second["checksum"],
        )

        lr = self.compare_both_orders(base=base, left=left, right=right, note="timing.md", expected_status=1)
        self.assertEqual([c["conflict_kind"] for c in lr["conflicts"]], ["correction_vs_endorsement"])
        conflict = lr["conflicts"][0]
        self.assertEqual(conflict["predecessor"]["line_id"], first_id)
        self.assertEqual(
            sorted((e["relation"], e["occurrence"]["write_id"]) for e in conflict["entries"]),
            sorted([("endorses", approval["write_id"]), ("supersedes", correction["write_id"])]),
        )
        pins = conflict["proposed_review"]["endorsement_targets"]
        self.assertEqual(
            sorted((p["branch"], p["endorsement_line_id"], p["endorsement_write_id"],
                    p["endorsed_revision_note"], p["endorsed_revision_line_id"],
                    p["endorsed_revision_write_id"]) for p in pins),
            sorted([
                ("left", approval["written"][0]["line_id"], approval["write_id"],
                 "timing.md", first_id, shared["write_id"]),
                ("left", approval["written"][0]["line_id"], approval["write_id"],
                 "timing.md", second_id, second["write_id"]),
            ]),
        )
        for pin in pins:
            self.assertTrue(pin["applies_only_to_endorsed_revision"])
        self.assertEqual(lr["one_sided_changes"], [])
        self.assertEqual(lr["proposed_reviews"][0]["endorsement_targets"], pins)

    def test_correction_of_two_lines_keeps_held_endorsement_of_the_other_line_reversed(self):
        # Line B of timing.md is endorsed in the common snapshot. One branch replaces lines A and
        # B with one correction; the other branch endorses A. The conflict is on A, and still
        # says which held endorsement of B must not move to the correction.
        home = self.make_env_root()
        seed, _, shared, _, _, head = self.seed_base(home)
        first_id = shared["written"][0]["line_id"]
        base = self.grow_common(home, seed, head)
        second = self.append_obs(
            base, fixture.SHARED,
            [{"category": "fact", "text": "Preheat for ten minutes.",
              "provenance": "stated", "unsourced": "Kitchen log"}],
            person="bob", expected_checksum=shared["checksum"],
        )
        second_id = second["written"][0]["line_id"]
        held = self.append_obs(
            base, fixture.REVIEW,
            [{"category": "endorsed", "text": f"Approved preheating [[Timing#^{second_id}]]",
              "provenance": "stated", "unsourced": "Kitchen review"}],
            person="bob", title="Review",
        )
        left = home / "left"
        right = home / "right"
        lone = home / "lone"
        for copy in (left, right, lone):
            self.clone_branch(base, copy, head)
        correction = self.append_obs(
            left, fixture.SHARED,
            [{"category": "supersedes",
              "text": f"Bake fourteen minutes from cold [[Timing#^{first_id}]] [[Timing#^{second_id}]]",
              "provenance": "stated", "unsourced": "Left trial"}],
            person="alice", expected_checksum=second["checksum"],
        )
        approval = self.append_obs(
            right, fixture.SHARED,
            [{"category": "endorsed", "text": f"Approved inline [[Timing#^{first_id}]]",
              "provenance": "stated", "unsourced": "Kitchen check"}],
            person="bob", expected_checksum=second["checksum"],
        )

        def pin_of(record):
            return (record.get("branch", record.get("origin")), record["endorsement_write_id"],
                    record["endorsed_revision_line_id"], record["endorsed_revision_write_id"])

        # Nothing opposite: the one-sided correction names the held endorsement of B.
        alone = self.compare_both_orders(base=base, left=left, right=lone, note="timing.md", expected_status=1)
        self.assertEqual(alone["conflicts"], [])
        self.assertEqual([c["change_kind"] for c in alone["one_sided_changes"]], ["correction"])
        held_pin = ("common_snapshot", held["write_id"], second_id, second["write_id"])
        self.assertEqual([pin_of(p) for p in alone["one_sided_changes"][0]["existing_predecessor_endorsements"]],
                         [held_pin])

        lr = self.compare_both_orders(base=base, left=left, right=right, note="timing.md", expected_status=1)
        self.assertEqual([c["conflict_kind"] for c in lr["conflicts"]], ["correction_vs_endorsement"])
        conflict = lr["conflicts"][0]
        self.assertEqual(conflict["predecessor"]["line_id"], first_id)
        self.assertEqual(
            sorted((e["branch"], e["relation"], e["occurrence"]["write_id"]) for e in conflict["entries"]),
            sorted([("left", "supersedes", correction["write_id"]), ("right", "endorses", approval["write_id"])]),
        )
        self.assertEqual(
            sorted(pin_of(p) for p in conflict["proposed_review"]["endorsement_targets"]),
            sorted([held_pin, ("right", approval["write_id"], first_id, shared["write_id"])]),
        )
        self.assertEqual(conflict["existing_predecessor_endorsements"], [])
        self.assertEqual(lr["one_sided_changes"], [])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=None, help="Path to the Exograph binary")
    args, remaining = parser.parse_known_args()
    BINARY = args.binary
    unittest.main(argv=[sys.argv[0], *remaining])
