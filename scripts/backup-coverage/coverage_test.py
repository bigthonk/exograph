"""End-to-end checks for backup receipt-window coverage using synthetic fixtures."""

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


def make_receipt(ack, append_result, evidence=None, **extra):
    item = {
        "acknowledged_at": ack,
        "vault": append_result["vault"],
        "note": append_result["note"],
        "write_id": append_result["write_id"],
        "author": append_result["author"],
        "written": append_result["written"],
        "checksum": append_result["checksum"],
    }
    if evidence is not None:
        item["evidence"] = evidence
    item.update(extra)
    return item


class Coverage(unittest.TestCase):
    @classmethod
    def seed(cls, binary, work):
        cls.binary = binary
        cls.original = work / "original"
        upstream = work / "upstream"
        private, shared, anchor, _ = fixture.seed(binary, cls.original, upstream)
        fixture.sync(binary, cls.original)
        links = fixture.call(binary, cls.original, "links", fixture.EVIDENCE)
        shutil.rmtree(upstream)
        cls.private_receipt = make_receipt(
            "2026-12-20T11:00:00Z", private, evidence=[], before_checksum=None,
        )
        cls.shared_evidence = [e["to"] for e in links["edges"]]
        cls.shared_receipt = make_receipt(
            "2026-12-20T11:30:00Z", shared, evidence=cls.shared_evidence, before_checksum=None,
        )
        cls.anchor = anchor

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.backup = self.work / "backup"
        self.destination = self.work / "existing"
        self.destination.mkdir()
        (self.destination / "keep").write_text("untouched")
        fixture.backup(self.original, self.backup)
        self.inventory_data = {
            "cutoff": "2026-12-20T12:00:00Z",
            "receipts": [deepcopy(self.private_receipt), deepcopy(self.shared_receipt)],
        }
        self.inventory = self.work / "inventory.json"

    @contextmanager
    def start(self, actor="person:alice", delegators=(), binary=None, backup=None,
              script=HERE / "coverage.py", write_inventory=True, extra_args=()):
        if write_inventory:
            self.inventory.write_text(json.dumps(self.inventory_data))
        roots = [self.original, self.backup, self.destination]
        before = [snapshot(r) for r in roots]
        inv_before = snapshot(self.inventory) if self.inventory.exists() else None
        env = dict(os.environ, TMPDIR=str(self.destination), EXOGRAPH_TOKEN="synthetic",
                   GIT_DIR=str(self.original), SSH_AUTH_SOCK="unused")
        cmd = [sys.executable, "-I", script, backup or self.backup,
               "--inventory", self.inventory, "--binary", binary or self.binary,
               "--as", actor]
        for ident in delegators:
            cmd.extend(["--for", ident])
        cmd.extend(extra_args)
        with subprocess.Popen(
            cmd, env=env, cwd=self.destination,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        ) as proc:
            try:
                yield proc
            finally:
                if proc.poll() is None:
                    proc.kill()
        self.assertEqual(before, [snapshot(r) for r in roots])
        if inv_before is not None:
            self.assertEqual(inv_before, snapshot(self.inventory))

    def check(self, status=1, **options):
        with self.start(**options) as proc:
            out, err = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, status, (out, err))
        combined = out + err
        for secret in (b"trial.md", b"timing.md", b"saffron", b"minutes", b"browned",
                       b"person/alice", b"synthetic", b"sha256:"):
            self.assertNotIn(secret, combined)
        for receipt in self.inventory_data.get("receipts", []):
            if isinstance(receipt, dict) and isinstance(receipt.get("write_id"), str):
                self.assertNotIn(receipt["write_id"].encode(), combined)
                self.assertNotIn(receipt["author"]["id"].encode(), combined)
                for entry in receipt["written"]:
                    self.assertNotIn(entry["line_id"].encode(), combined)
        if status == 2:
            self.assertFalse(out)
            return None
        self.assertFalse(err)
        return json.loads(out)

    def test_complete_multi_vault_backup_and_restored_root_with_index(self):
        # Raw stopped backup (no index) passes.
        self.assertFalse((self.backup / "index").exists())
        report = self.check(0)
        self.assertEqual(report["rebuild"], "retained")
        self.assertEqual(report["counts"], {
            "total": 2, "in_window": 2, "after_cutoff": 0, "covered": 2,
            "absent": 0, "partial": 0, "rewritten": 0, "unverifiable": 0, "unrecovered": 0,
        })
        self.assertIsNone(report["oldest_unrecovered"])
        self.assertEqual([r["status"] for r in report["receipts"]], ["covered", "covered"])
        self.assertEqual(report["receipts"][1]["checks"]["evidence"], [
            {"kind": k, "link": "retained", "target": "retained"}
            for k in ("note", "note", "code")
        ])

        # Isolated restored root that already has an index/ also passes and stays untouched.
        restored = self.work / "restored"
        shutil.copytree(self.backup, restored)
        fixture.sync(self.binary, restored)
        self.assertTrue((restored / "index").exists())
        before_restored = snapshot(restored)
        report2 = self.check(0, backup=restored)
        self.assertEqual(before_restored, snapshot(restored))
        self.assertEqual(report2, report)

    def test_valid_archive_missing_newest_write_new_note_and_appended_line(self):
        # Take a valid backup now, then acknowledge two more writes BEFORE cutoff on a live copy.
        live = self.work / "live"
        shutil.copytree(self.backup, live)
        fixture.sync(self.binary, live)

        # Appended write to existing org/timing.md (line 11).
        appended = fixture.call(self.binary, live, "note_append", dict(
            fixture.SHARED,
            expected_checksum=self.shared_receipt["checksum"],
            observations=[{
                "category": "decision",
                "text": "Keep the second timer check at fifteen minutes.",
                "provenance": "stated",
                "unsourced": "Fixture update",
            }]))
        # Brand new note org/newest.md.
        newest = fixture.call(self.binary, live, "note_append", {
            "vault": "org", "note": "newest.md", "title": "Newest",
            "observations": [{
                "category": "decision",
                "text": "Archive validation must cover recent writes.",
                "provenance": "stated",
                "unsourced": "Fixture decision",
            }],
        })

        # Put receipts out of chronological order to confirm oldest_unrecovered picks earliest UTC.
        self.inventory_data = {
            "cutoff": "2026-12-20T12:00:00Z",
            "receipts": [
                deepcopy(self.private_receipt),                                      # 11:00 covered
                make_receipt("2026-12-20T11:55:00Z", newest, evidence=[]),           # 11:55 absent
                deepcopy(self.shared_receipt),                                       # 11:30 covered
                make_receipt("2026-12-20T13:45:00+02:00", appended, evidence=[]),    # 11:45Z absent
            ],
        }
        report = self.check(1)
        self.assertEqual(report["rebuild"], "retained")
        self.assertEqual(report["counts"], {
            "total": 4, "in_window": 4, "after_cutoff": 0, "covered": 2,
            "absent": 2, "partial": 0, "rewritten": 0, "unverifiable": 0, "unrecovered": 2,
        })
        self.assertEqual([r["status"] for r in report["receipts"]],
                         ["covered", "absent", "covered", "absent"])
        self.assertEqual(report["receipts"][1]["checks"]["note"], "missing")
        self.assertEqual(report["receipts"][3]["checks"]["note"], "present")
        self.assertEqual(report["receipts"][3]["checks"]["lines"], "missing")
        self.assertEqual(report["oldest_unrecovered"], {
            "index": 3,
            "acknowledged_at": "2026-12-20T13:45:00+02:00",
            "status": "absent",
        })
        self.inventory_data["receipts"][1]["acknowledged_at"] = "2026-12-20T11:45:00Z"
        self.assertEqual(self.check()["oldest_unrecovered"]["index"], 1)

    def test_identical_duplicate_line_missing_second_write_is_absent(self):
        # Two separate writes append identical observation lines (same line_id) to one note.
        # A backup taken after the first write must mark the second absent, never relocated to the first.
        live = self.work / "live_dup"
        shutil.copytree(self.original, live)
        fixture.sync(self.binary, live)
        obs = [{"category": "decision", "text": "Repeated policy check.",
                "provenance": "stated", "unsourced": "Fixture"}]
        w1 = fixture.call(self.binary, live, "note_append", {
            "vault": "org", "note": "dup.md", "title": "Dup", "observations": obs,
        })
        snap = self.work / "snap_dup"
        fixture.backup(live, snap)
        w2 = fixture.call(self.binary, live, "note_append", {
            "vault": "org", "note": "dup.md", "expected_checksum": w1["checksum"],
            "observations": obs,
        })
        self.assertEqual(w1["written"][0]["line_id"], w2["written"][0]["line_id"])
        self.inventory_data = {
            "cutoff": "2026-12-20T12:00:00Z",
            "receipts": [
                make_receipt("2026-12-20T11:10:00Z", w1, evidence=[]),
                make_receipt("2026-12-20T11:20:00Z", w2, evidence=[]),
            ],
        }
        report = self.check(1, backup=snap)
        self.assertEqual([r["status"] for r in report["receipts"]], ["covered", "absent"])
        self.assertEqual(report["oldest_unrecovered"], {
            "index": 1, "acknowledged_at": "2026-12-20T11:20:00Z", "status": "absent",
        })

        # Remove W1's write log so line 10 has write_id=None. W2 must still be absent,
        # both with before_checksum=W1.checksum (exact pre-write state) and without it.
        fixture.log_file(snap, "org", w1["write_id"]).unlink()
        self.inventory_data["receipts"] = [
            make_receipt("2026-12-20T11:10:00Z", w1, evidence=[]),
            make_receipt("2026-12-20T11:20:00Z", w2, evidence=[],
                         before_checksum=w1["checksum"]),
        ]
        report_pre = self.check(1, backup=snap)
        self.assertEqual([r["status"] for r in report_pre["receipts"]], ["partial", "absent"])
        self.assertEqual(report_pre["counts"]["absent"], 1)

        # Even if W2 is checked alone with before_checksum=W1.checksum, it is absent.
        self.inventory_data["receipts"] = [self.inventory_data["receipts"][1]]
        report_alone = self.check(1, backup=snap)
        self.assertEqual(report_alone["receipts"][0]["status"], "absent")

        # Without before_checksum, W1's exact claim still prevents W2 from stealing line 10.
        self.inventory_data["receipts"] = [
            make_receipt("2026-12-20T11:10:00Z", w1, evidence=[]),
            make_receipt("2026-12-20T11:20:00Z", w2, evidence=[]),
        ]
        report_no_before = self.check(1, backup=snap)
        self.assertEqual([r["status"] for r in report_no_before["receipts"]],
                         ["partial", "absent"])

        # W2 alone cannot claim W1's unowned line at another position.
        both = self.inventory_data["receipts"]
        self.inventory_data["receipts"] = [both[1]]
        with self.subTest(case="no pre-write checksum or earlier receipt"):
            lone = self.check(backup=snap)
            self.assertEqual(lone["counts"]["unverifiable"], 1)
            self.assertIsNone(lone["oldest_unrecovered"])
        # Separate copies can acknowledge the same bytes and position under
        # different write IDs. The shared checksum cannot break that tie.
        self.inventory_data["receipts"] = [both[0], dict(both[0], write_id=both[1]["write_id"])]
        self.assertEqual(self.check(backup=snap)["counts"]["unverifiable"], 2)
        self.inventory_data["receipts"] = both

        # W1 shifted onto W2's exact position or beyond both positions.
        note = snap / "vaults/org/dup.md"
        for shift in (1, 2):
            note.write_text("\n" + note.read_text())
            for reverse in (False, True):
                with self.subTest(shift=shift, reverse=reverse):
                    ambiguous = self.check(1, backup=snap)
                    self.assertEqual(ambiguous["counts"]["unverifiable"], 2)
                    self.assertIsNone(ambiguous["oldest_unrecovered"])
                    for item in ambiguous["receipts"]:
                        self.assertEqual(item["checks"]["lines"], "unverifiable")
                both.reverse()

    def test_deleting_one_observation_shifts_survivors(self):
        fixture.sync(self.binary, self.backup)
        write = fixture.call(self.binary, self.backup, "note_append", {
            "vault": "org", "note": "shift.md", "title": "Shift",
            "observations": [
                {"category": "decision", "text": text, "provenance": "stated",
                 "unsourced": "Fixture"} for text in ("First", "Second", "Third")
            ],
        })
        self.inventory_data["receipts"] = [
            make_receipt("2026-12-20T11:20:00Z", write, evidence=[], before_checksum=None)
        ]
        note = self.backup / "vaults/org/shift.md"
        lines = note.read_text().splitlines(keepends=True)
        for entry in write["written"]:
            with self.subTest(line=entry["line"]):
                remaining = lines.copy()
                remaining.pop(entry["line"] - 1)
                note.write_text("".join(remaining))
                report = self.check()
                self.assertEqual(report["receipts"][0]["checks"]["lines"], "partial")
                self.assertEqual(report["oldest_unrecovered"]["status"], "partial")

    def test_git_names_in_ordinary_refs(self):
        mirror = self.backup / "mirrors" / (fixture.REPO + ".git")
        for name in ("alternates", "commondir", "objects/info/alternates",
                     "nested/objects/info/http-alternates"):
            fixture.git(mirror, "branch", name, "HEAD")
        self.check(0)

    def test_clean_backup_with_later_writes_and_exact_cutoff_boundary(self):
        live = self.work / "live"
        shutil.copytree(self.backup, live)
        fixture.sync(self.binary, live)
        later_org = fixture.call(self.binary, live, "note_append", {
            "vault": "org", "note": "after.md", "title": "After",
            "observations": [{
                "category": "decision", "text": "Written after cutoff.",
                "provenance": "stated", "unsourced": "Post-backup",
            }],
        })
        later_priv = fixture.call(self.binary, live, "note_append", {
            "vault": "person/alice", "note": "later.md", "title": "Later",
            "observations": [{
                "category": "fact", "text": "Personal note after cutoff.",
                "provenance": "stated", "unsourced": "Post-backup",
            }],
        })
        # Exact boundary acknowledged_at == cutoff (in different timezone) is in-window.
        boundary = deepcopy(self.shared_receipt)
        boundary["acknowledged_at"] = "2026-12-20T14:00:00.000+02:00"
        self.inventory_data = {
            "cutoff": "2026-12-20T12:00:00Z",
            "receipts": [
                deepcopy(self.private_receipt),
                boundary,
                make_receipt("2026-12-20T12:00:00.000000001Z", later_org, evidence=[]),
                make_receipt("2026-12-20T12:15:00Z", later_priv, evidence=[]),
            ],
        }
        report = self.check(0)
        self.assertEqual(report["counts"], {
            "total": 4, "in_window": 2, "after_cutoff": 2, "covered": 2,
            "absent": 0, "partial": 0, "rewritten": 0, "unverifiable": 0, "unrecovered": 0,
        })
        self.assertIsNone(report["oldest_unrecovered"])
        self.assertEqual([r["status"] for r in report["receipts"]],
                         ["covered", "covered", "after_cutoff", "after_cutoff"])
        self.assertIsNone(report["receipts"][2]["checks"])
        self.assertIsNone(report["receipts"][3]["checks"])

        # Inventory with ONLY after-cutoff receipts does not vacuously exit 0.
        self.inventory_data["receipts"] = self.inventory_data["receipts"][2:]
        empty_window = self.check(1)
        self.assertEqual(empty_window["counts"]["in_window"], 0)
        self.assertEqual(empty_window["counts"]["after_cutoff"], 2)
        self.assertIsNone(empty_window["oldest_unrecovered"])

    def test_copied_text_without_attribution(self):
        # Case 1: Note copied intact without write log -> partial (line & author survive, write_id & links lost).
        fixture.log_file(self.backup, "org", self.shared_receipt["write_id"]).unlink()
        report = self.check(1)
        self.assertEqual(report["counts"]["covered"], 1)
        self.assertEqual(report["counts"]["partial"], 1)
        self.assertEqual(report["counts"]["unrecovered"], 1)
        shared = report["receipts"][1]
        self.assertEqual(shared["status"], "partial")
        self.assertEqual(shared["checks"]["lines"], "retained")
        self.assertEqual(shared["checks"]["author"], "retained")
        self.assertEqual(shared["checks"]["write_id"], "missing")
        self.assertEqual([e["link"] for e in shared["checks"]["evidence"]],
                         ["missing", "missing", "missing"])
        self.assertEqual(report["oldest_unrecovered"], {
            "index": 1, "acknowledged_at": "2026-12-20T11:30:00Z", "status": "partial",
        })

        # Case 2: Note copied intact without author records -> partial (author & write_id missing).
        shutil.rmtree(self.backup / "vaults/org/.exograph/authors")
        report2 = self.check(1)
        shared2 = report2["receipts"][1]
        self.assertEqual(shared2["status"], "partial")
        self.assertEqual(shared2["checks"]["lines"], "retained")
        self.assertEqual(shared2["checks"]["author"], "missing")
        self.assertEqual(shared2["checks"]["write_id"], "missing")

        # Case 3: Raw prose copied without (by:...) stamp -> line bytes changed -> rewritten.
        timing = self.backup / "vaults/org/timing.md"
        stripped = []
        for line in timing.read_text().splitlines():
            if line.startswith("- [decision]"):
                stripped.append(line.split(" (by:")[0])
            else:
                stripped.append(line)
        timing.write_text("\n".join(stripped) + "\n")
        report3 = self.check(1)
        self.assertEqual(report3["receipts"][1]["status"], "rewritten")
        self.assertEqual(report3["receipts"][1]["checks"]["lines"], "rewritten")
        self.assertEqual(report3["counts"]["rewritten"], 1)

    def test_rewritten_content_vs_pre_write_note_with_relations(self):
        # In-place rewrite of decision text -> rewritten.
        timing = self.backup / "vaults/org/timing.md"
        timing.write_text(timing.read_text().replace("earlier timer", "later timer"))
        report = self.check(1)
        self.assertEqual(report["receipts"][1]["status"], "rewritten")
        self.assertEqual(report["counts"]["rewritten"], 1)
        self.assertEqual(report["oldest_unrecovered"]["status"], "rewritten")

        # Relation-shaped text inside Observations is still a replacement.
        lines = timing.read_text().splitlines(keepends=True)
        lines[self.shared_receipt["written"][0]["line"] - 1] = "- depends_on [[other.md]]\n"
        timing.write_text("".join(lines))
        self.inventory_data["receipts"][1].pop("before_checksum")
        with self.subTest(case="relation outside Relations"):
            self.assertEqual(self.check()["receipts"][1]["status"], "rewritten")
        self.inventory_data["receipts"][1]["before_checksum"] = None

        # Shortened newly created note (before_checksum is None) -> rewritten.
        timing.write_text("# Timing\n")
        report_short = self.check(1)
        self.assertEqual(report_short["receipts"][1]["status"], "rewritten")
        self.inventory_data["receipts"][1].pop("before_checksum")
        self.assertEqual(self.check()["receipts"][1]["status"], "absent")

        # Pre-write backup of a note that already had ## Relations before Write 2 -> absent, not rewritten.
        live = self.work / "live_rel"
        shutil.copytree(self.original, live)
        fixture.sync(self.binary, live)
        w1 = fixture.call(self.binary, live, "note_append", {
            "vault": "org", "note": "relnote.md", "title": "RelNote",
            "observations": [{
                "category": "decision", "text": "First observation.",
                "provenance": "stated", "unsourced": "Fixture",
            }],
            "relations": [{"type": "depends_on", "target": "timing.md"}],
        })
        snap_before_w2 = self.work / "snap_before_w2"
        fixture.backup(live, snap_before_w2)
        w2 = fixture.call(self.binary, live, "note_append", {
            "vault": "org", "note": "relnote.md",
            "expected_checksum": w1["checksum"],
            "observations": [{
                "category": "decision", "text": "Second observation before relations.",
                "provenance": "stated", "unsourced": "Fixture",
            }],
        })
        # Omit before_checksum too to verify structural ## Relations boundary detection.
        self.inventory_data = {
            "cutoff": "2026-12-20T12:00:00Z",
            "receipts": [
                make_receipt("2026-12-20T11:10:00Z", w1, evidence=[],
                             written=[w1["written"][0]]),
                make_receipt("2026-12-20T11:20:00Z", w2, evidence=[]),
            ],
        }
        report_rel = self.check(1, backup=snap_before_w2)
        self.assertEqual([r["status"] for r in report_rel["receipts"]], ["covered", "absent"])
        self.assertEqual(report_rel["counts"]["absent"], 1)
        self.assertEqual(report_rel["counts"]["rewritten"], 0)

    def test_cross_vault_support_and_access_boundaries(self):
        # Drop Alice's private read log: shared write_id survives, cross-vault link vanishes -> partial.
        fixture.log_file(self.backup, "person/alice", self.shared_receipt["write_id"]).unlink()
        report_alice = self.check(1, actor="person:alice")
        self.assertEqual(report_alice["receipts"][0]["status"], "covered")
        self.assertEqual(report_alice["receipts"][1]["status"], "partial")
        self.assertEqual(report_alice["receipts"][1]["checks"]["write_id"], "retained")
        self.assertEqual([e["link"] for e in report_alice["receipts"][1]["checks"]["evidence"]],
                         ["retained", "missing", "retained"])

        # Same backup checked as Bob (cannot read person/alice):
        # Neither Alice's private receipt nor her private evidence link may be reported missing/absent.
        report_bob = self.check(1, actor="person:bob")
        self.assertEqual([r["status"] for r in report_bob["receipts"]],
                         ["unverifiable", "unverifiable"])
        self.assertEqual(report_bob["counts"]["unverifiable"], 2)
        self.assertEqual(report_bob["counts"]["unrecovered"], 0)
        self.assertIsNone(report_bob["oldest_unrecovered"])
        self.assertEqual(report_bob["receipts"][1]["checks"]["evidence"][1],
                         {"kind": "note", "link": "unverifiable", "target": "unverifiable"})

        # Bob's own authorized inventory (org receipt with only Bob-visible evidence) passes cleanly!
        bob_shared = deepcopy(self.shared_receipt)
        bob_shared["evidence"] = [e for e in self.shared_evidence if e.get("vault") != "person/alice"]
        self.inventory_data["receipts"] = [bob_shared]
        report_bob_ok = self.check(0, actor="person:bob")
        self.assertEqual(report_bob_ok["counts"]["covered"], 1)

        # Delegated local agent chain (--as agent:scout --for person:alice) works on intact backup.
        shutil.rmtree(self.backup)
        fixture.backup(self.original, self.backup)
        self.inventory_data["receipts"] = [deepcopy(self.private_receipt), deepcopy(self.shared_receipt)]
        report_chain = self.check(0, actor="agent:scout", delegators=("person:alice",))
        self.assertEqual(report_chain["counts"]["covered"], 2)

    def delete_pinned_blob(self):
        mirror = self.backup / "mirrors" / (fixture.REPO + ".git")
        commit = self.shared_evidence[2]["commit"]
        blob = fixture.git(mirror, "rev-parse", commit + ":timer.py")
        objects = mirror / "objects"
        packs = objects / "pack"
        packs.rename(self.work / "packs")
        for pack in (self.work / "packs").glob("*.pack"):
            subprocess.run(["git", "-C", mirror, "unpack-objects", "-q"],
                           input=pack.read_bytes(), check=True)
        (objects / blob[:2] / blob[2:]).unlink()

    def test_unconfirmed_append_with_damaged_evidence(self):
        live = self.work / "live"
        shutil.copytree(self.backup, live)
        fixture.sync(self.binary, live)
        server = fixture.mcp.Server(self.binary, live, ["--as", "person:alice"])
        try:
            server.handshake()
            for target in (fixture.SOURCE, {"anchor": self.anchor}):
                ok, _, _ = server.call("read", target)
                self.assertTrue(ok)
            ok, appended, _ = server.call("note_append", dict(
                fixture.SHARED, expected_checksum=self.shared_receipt["checksum"],
                observations=[{"category": "decision", "text": f"Check the timer {self.anchor}",
                               "provenance": "inferred"}]))
            self.assertTrue(ok)
        finally:
            server.close()
            server.proc.stdout.close()

        org = self.backup / "vaults/org"
        with (org / "unrelated.md").open("wb") as handle:
            handle.truncate(8 * 1024 * 1024 + 1)
        for kind, target, failure in (("note", self.shared_evidence[0], "changed"),
                                      ("code", self.shared_evidence[2], "missing")):
            with self.subTest(kind=kind):
                if kind == "note":
                    (org / "sources/recipe.md").write_text("# Recipe\nChanged.\n")
                else:
                    self.delete_pinned_blob()
                self.inventory_data["receipts"] = [
                    make_receipt("2026-12-20T11:45:00Z", appended, evidence=[target])
                ]
                report = self.check(1)
                self.assertEqual(report["rebuild"], "unverifiable")
                receipt, = report["receipts"]
                self.assertEqual(receipt["checks"]["lines"], "unverifiable")
                self.assertEqual(receipt["checks"]["evidence"], [
                    {"kind": kind, "link": "unverifiable", "target": failure}
                ])
                self.assertEqual(receipt["status"], "unverifiable")
                self.assertEqual(report["counts"]["unverifiable"], 1)
                self.assertEqual(report["counts"]["partial"], 0)
                self.assertEqual(report["counts"]["unrecovered"], 0)
                self.assertIsNone(report["oldest_unrecovered"])

    def test_distinguish_missing_data_from_negative_result(self):
        # Oversized source file makes vault rebuild incomplete: missing write log AND
        # missing appended line on an existing note must both report unverifiable, not absent/partial.
        live = self.work / "live_inc"
        shutil.copytree(self.backup, live)
        fixture.sync(self.binary, live)
        appended = fixture.call(self.binary, live, "note_append", dict(
            fixture.SHARED,
            expected_checksum=self.shared_receipt["checksum"],
            observations=[{
                "category": "decision", "text": "Extra line not in backup.",
                "provenance": "stated", "unsourced": "Fixture",
            }]))
        with (self.backup / "vaults/org/sources/recipe.md").open("ab") as handle:
            handle.truncate(8 * 1024 * 1024 + 1)
        fixture.log_file(self.backup, "org", self.shared_receipt["write_id"]).unlink()
        self.inventory_data["receipts"].append(
            make_receipt("2026-12-20T11:45:00Z", appended, evidence=[])
        )
        report = self.check(1)
        self.assertEqual(report["rebuild"], "unverifiable")
        self.assertEqual([r["status"] for r in report["receipts"]],
                         ["covered", "unverifiable", "unverifiable"])
        self.assertEqual(report["receipts"][1]["checks"]["write_id"], "unverifiable")
        self.assertEqual(report["receipts"][2]["checks"]["lines"], "unverifiable")
        self.assertEqual(report["counts"]["absent"], 0)
        self.assertEqual(report["counts"]["unrecovered"], 0)
        self.assertEqual(report["counts"]["unverifiable"], 2)
        self.assertIsNone(report["oldest_unrecovered"])
        self.inventory_data["receipts"].pop()

        # A skipped source does not hide directly observed damage to a readable note.
        timing = self.backup / "vaults/org/timing.md"
        timing.write_text(timing.read_text().replace("earlier timer", "later timer"))
        changed = self.check()
        self.assertEqual(changed["rebuild"], "unverifiable")
        self.assertEqual(changed["receipts"][1]["status"], "rewritten")
        self.assertEqual(changed["receipts"][1]["checks"]["evidence"][0]["target"], "unverifiable")

        # Absent mirror makes code target unverifiable (not missing/partial).
        shutil.rmtree(self.backup)
        fixture.backup(self.original, self.backup)
        shutil.rmtree(self.backup / "mirrors")
        report_nomirror = self.check(1)
        self.assertEqual(report_nomirror["rebuild"], "unverifiable")
        self.assertEqual(report_nomirror["receipts"][1]["status"], "unverifiable")
        self.assertEqual(report_nomirror["receipts"][1]["checks"]["evidence"][2]["target"],
                         "unverifiable")
        self.assertEqual(report_nomirror["counts"]["unrecovered"], 0)

        # Intact mirror missing just the pinned old blob -> link retained, target missing -> partial.
        shutil.rmtree(self.backup)
        fixture.backup(self.original, self.backup)
        self.delete_pinned_blob()
        report_blob = self.check(1)
        self.assertEqual(report_blob["rebuild"], "retained")
        self.assertEqual(report_blob["receipts"][1]["status"], "partial")
        self.assertEqual(report_blob["receipts"][1]["checks"]["evidence"][2],
                         {"kind": "code", "link": "retained", "target": "missing"})

        # Missing vaults/ entirely -> rebuild retained, all in-window receipts absent.
        shutil.rmtree(self.backup)
        fixture.backup(self.original, self.backup)
        shutil.rmtree(self.backup / "vaults")
        report_novaults = self.check(1)
        self.assertEqual(report_novaults["rebuild"], "retained")
        self.assertEqual(report_novaults["counts"]["absent"], 2)
        self.assertEqual(report_novaults["oldest_unrecovered"]["index"], 0)

    def test_multiline_relocated_changed_evidence_and_long_note_pagination(self):
        # Build a long note (>250 lines to cross READ_CHUNK), a multi-line write,
        # paged evidence (>20 edges), a duplicate symbol pin and a commit diff.
        upstream = self.work / "upstream"
        upstream.mkdir()
        fixture.git(upstream, "init", "-q")
        (upstream / "timer.py").write_text(
            "def minutes():\n    return 12\n" * 2 + "# pad\n" * 500
        )
        commit = fixture.commit(upstream)
        shutil.rmtree(self.backup / "mirrors")
        fixture.sync(self.binary, self.backup, offline=False)
        shutil.rmtree(upstream)

        long_note = self.backup / "vaults/org/long.md"
        long_note.write_text("# Long\n\n" + "Context paragraph.\n" * 240 + "\n## Observations\n")
        fixture.sync(self.binary, self.backup)
        long_checksum = fixture.call(
            self.binary, self.backup, "read", {"vault": "org", "note": "long.md", "max_lines": 1},
        )["loc"]["checksum"]

        server = fixture.mcp.Server(self.binary, self.backup, ["--as", "person:alice"])
        try:
            server.handshake()
            for args in ({"anchor": f"code://{fixture.REPO}/timer.py#minutes@{commit}"},
                         {"repo": fixture.REPO, "path": "timer.py", "max_lines": 2000},
                         {"repo": fixture.REPO, "commit": commit}, fixture.SOURCE):
                ok, _, _ = server.call("read", args)
                self.assertTrue(ok)
            for first in range(2, 22):
                ok, _, _ = server.call("read", {"repo": fixture.REPO, "path": "timer.py",
                                                "lines": [first, first + 1]})
                self.assertTrue(ok)
            ok, appended, _ = server.call("note_append", {
                "vault": "org", "note": "long.md",
                "expected_checksum": long_checksum,
                "observations": [
                    {"category": "decision", "text": "First long-note rule.",
                     "provenance": "stated", "unsourced": "Fixture"},
                    {"category": "decision", "text": "Second long-note rule.",
                     "provenance": "stated", "unsourced": "Fixture"},
                ],
            })
            self.assertTrue(ok)
        finally:
            server.close()
            server.proc.stdout.close()

        args = {"vault": "org", "note": "long.md", "line_id": appended["written"][0]["line_id"],
                "kind": ["evidence"], "direction": "out", "limit": 200}
        links = fixture.call(self.binary, self.backup, "links", args)
        self.assertFalse(links["more"])
        ev = [e["to"] for e in links["edges"]]
        self.assertGreater(len(ev), 20)
        self.assertIn({"repo": fixture.REPO, "path": "timer.py", "commit": commit}, ev)
        self.inventory_data = {
            "cutoff": "2026-12-20T12:00:00Z",
            "receipts": [make_receipt("2026-12-20T11:40:00Z", appended, evidence=ev)],
        }
        report = self.check(0)
        self.assertEqual(report["counts"]["covered"], 1)
        self.assertCountEqual([e["kind"] for e in report["receipts"][0]["checks"]["evidence"]],
                              ["code"] * 22 + ["commit", "note"])

        # Shift line numbers by prepending a blank line -> relocated -> partial.
        long_note.write_text("\n" + long_note.read_text())
        report_reloc = self.check(1)
        self.assertEqual(report_reloc["receipts"][0]["status"], "partial")
        self.assertEqual(report_reloc["receipts"][0]["checks"]["lines"], "relocated")

        # Truncate second written line off the end -> partial.
        lines = long_note.read_text().splitlines()
        lines.pop(0)  # undo shift
        lines.pop()   # drop second observation line
        long_note.write_text("\n".join(lines) + "\n")
        report_half = self.check(1)
        self.assertEqual(report_half["receipts"][0]["status"], "partial")
        self.assertEqual(report_half["receipts"][0]["checks"]["lines"], "partial")

        # Restore and edit evidence source note checksum -> partial (target changed).
        shutil.rmtree(self.backup)
        fixture.backup(self.original, self.backup)
        (self.backup / "vaults/org/sources/recipe.md").write_text("# Recipe\nChanged.\n")
        self.inventory_data["receipts"] = [deepcopy(self.shared_receipt)]
        report_changed = self.check(1)
        self.assertEqual(report_changed["receipts"][0]["status"], "partial")
        self.assertEqual(report_changed["receipts"][0]["checks"]["evidence"][0],
                         {"kind": "note", "link": "retained", "target": "changed"})

    def test_validation_unsafe_paths_and_special_files(self):
        # Symlink & .. paths, binary/inventory inside backup.
        alias = self.work / "alias"
        alias.symlink_to(self.backup)
        self.check(2, backup=alias)
        self.check(2, backup=self.backup / "../backup")
        inside_bin = self.backup / "exograph"
        shutil.copy(self.binary, inside_bin)
        self.check(2, binary=inside_bin)
        inside_bin.unlink()
        self.inventory = self.backup / "inventory.json"
        self.check(2)
        self.inventory = self.work / "inventory.json"

        # Repeated option, unknown identity, invalid delegation chain.
        self.check(2, extra_args=("--as", "person:bob"))
        self.check(2, actor="person:nobody")
        self.check(2, actor="agent:scout", delegators=("person:bob",))

        # Calendar boundary timestamps with timezone offsets must not overflow or leak tracebacks.
        self.inventory_data["cutoff"] = "0001-01-01T00:00:00+01:00"
        low_boundary = self.check(1)
        self.assertEqual(low_boundary["counts"]["after_cutoff"], 2)
        self.assertEqual(low_boundary["counts"]["in_window"], 0)
        self.inventory_data["cutoff"] = "9999-12-31T23:59:59-01:00"
        high_boundary = self.check(0)
        self.assertEqual(high_boundary["counts"]["covered"], 2)
        self.inventory_data["cutoff"] = "２０２６-12-20T12:00:00Z"
        self.check(2)
        self.inventory_data["cutoff"] = "2026-12-20T12:00:00Z"

        # Malformed inventories: empty receipts, non-vacuous duplicate keys, naive timestamp,
        # bad calendar, duplicate (vault, write_id), implicit author, bad line_id,
        # omitted evidence, and before_checksum == checksum.
        valid_receipt_json = json.dumps(self.private_receipt)
        bad_raws = [
            json.dumps({"cutoff": "2026-12-20T12:00:00Z", "receipts": []}),
            (f'{{"cutoff":"2026-12-20T12:00:00Z","cutoff":"2026-12-20T12:00:00Z",'
             f'"receipts":[{valid_receipt_json}]}}'),
            json.dumps({"cutoff": "2026-12-20T12:00:00", "receipts": [self.private_receipt]}),
            json.dumps({"cutoff": "2026-02-30T12:00:00Z", "receipts": [self.private_receipt]}),
            json.dumps({"cutoff": "2026-12-20T12:00:00Z",
                        "receipts": [self.private_receipt, self.private_receipt]}),
        ]
        for raw in bad_raws:
            self.inventory.write_text(raw)
            self.check(2, write_inventory=False)

        for mutate in (
            lambda r: r["author"].__setitem__("origin", "implicit"),
            lambda r: r["written"][0].__setitem__("line_id", "not-hex-1234"),
            lambda r: r["written"][0].__setitem__("line_id", "ABCDEF012345"),
            lambda r: r.pop("evidence"),
            lambda r: r.__setitem__("before_checksum", r["checksum"]),
        ):
            bad_receipt = deepcopy(self.private_receipt)
            mutate(bad_receipt)
            self.inventory_data["receipts"] = [bad_receipt]
            self.check(2)
        self.inventory_data["receipts"] = [deepcopy(self.private_receipt)]

        # Special files & git redirects inside backup.
        org = self.backup / "vaults/org"
        outside = self.destination / "keep"
        for name, make in [
            ("escaped", lambda p: p.symlink_to(outside)),
            ("hardlink", lambda p: p.hardlink_to(outside)),
            (".git/objects/info/alternates", lambda p: p.write_text(str(outside))),
            (".git/commondir", lambda p: p.write_text(str(outside))),
            ("pipe", os.mkfifo),
        ]:
            with self.subTest(name):
                path = org / name
                path.parent.mkdir(exist_ok=True)
                make(path)
                try:
                    self.check(2)
                finally:
                    path.unlink()

        # Bad config must not echo contents.
        (self.backup / "exograph.toml").write_text('schema = "synthetic"')
        self.check(2)

    def test_interruption_isolation_and_closed_stderr(self):
        for name in ("credentials", "index", "lock", ".lock"):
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

        # Closed stderr must not leak diagnostics onto stdout.
        closed = subprocess.run(
            [sys.executable, "-c",
             "import os, subprocess, sys; os.close(2); "
             "sys.exit(subprocess.call(sys.argv[1:], close_fds=False))",
             sys.executable, "-I", str(HERE / "coverage.py"), "--bogus"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15,
        )
        self.assertEqual(closed.returncode, 2)
        self.assertEqual(closed.stdout, b"")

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
runpy.run_path({str(HERE / 'coverage.py')!r}, run_name="__main__")
""")
        self.check(0, script=probe)
        self.assertFalse(Path(marker.read_text()).exists())

    def test_readme_jq_extraction_workflows(self):
        # Extract the exact jq scripts documented in README.md and exercise them end-to-end.
        readme = (HERE / "README.md").read_text()
        blocks = []
        in_sh = False
        buf = []
        for line in readme.splitlines():
            if line == "```sh":
                in_sh = True
                buf = []
            elif line == "```" and in_sh:
                in_sh = False
                text = "\n".join(buf)
                if "jq " in text:
                    blocks.append(text)
            elif in_sh:
                buf.append(line)
        self.assertEqual(len(blocks), 3)
        ev_script, plain_script, assemble_script = blocks

        # 1. Multi-observation write with cross-vault evidence.
        live = self.work / "live_jq"
        shutil.copytree(self.original, live)
        fixture.sync(self.binary, live)
        server = fixture.mcp.Server(self.binary, live, ["--as", "agent:scout", "--for", "person:alice"])
        try:
            server.handshake()
            for args in (fixture.PRIVATE, fixture.SOURCE, {"anchor": self.anchor}):
                ok, _, _ = server.call("read", args)
                self.assertTrue(ok)
            request = {
                "vault": "org", "note": "multi.md", "title": "Multi", "verbosity": "detailed",
                "observations": [
                    {"category": "decision", "text": f"First cross-vault decision {self.anchor}",
                     "provenance": "inferred"},
                    {"category": "decision", "text": f"Second cross-vault decision {self.anchor}",
                     "provenance": "inferred"},
                ],
            }
            ok, multi, _ = server.call("note_append", request)
            self.assertTrue(ok)
        finally:
            server.close()
            server.proc.stdout.close()
        fixture.sync(self.binary, live)
        note_doc = fixture.call(self.binary, live, "read", {
            "vault": "org", "note": "multi.md", "verbosity": "detailed",
        })
        all_links = fixture.call(self.binary, live, "links", {
            "vault": "org", "note": "multi.md", "kind": ["evidence"], "direction": "out",
        })
        second_only_links = fixture.call(self.binary, live, "links", {
            "vault": "org", "note": "multi.md",
            "line_id": multi["written"][1]["line_id"],
            "kind": ["evidence"], "direction": "out",
        })

        jq_dir = self.work / "jq_run"
        jq_dir.mkdir()
        shutil.copyfile(HERE / "receipt.jq", jq_dir / "receipt.jq")
        (jq_dir / "request.json").write_text(json.dumps(request))
        (jq_dir / "append.json").write_text(json.dumps(multi))
        (jq_dir / "note.json").write_text(json.dumps(note_doc))

        # Links queried for only the second observation must fail jq -e (never produce evidence: []).
        (jq_dir / "links.json").write_text(json.dumps(second_only_links))
        bad_run = subprocess.run(["sh", "-e", "-c", ev_script], cwd=jq_dir, capture_output=True)
        self.assertNotEqual(bad_run.returncode, 0)

        # Whole-note links succeed, capture all 3 evidence items, pass intact backup,
        # and detect dropped private read log.
        (jq_dir / "links.json").write_text(json.dumps(all_links))
        subprocess.run(["sh", "-e", "-c", ev_script], cwd=jq_dir, check=True)
        multi_receipt = json.loads((jq_dir / "receipt-0.json").read_text())
        self.assertEqual(len(multi_receipt["written"]), 2)
        self.assertEqual(len(multi_receipt["evidence"]), 3)
        with self.subTest(case="created"):
            self.assertIsNone(multi_receipt["before_checksum"])
        # Even a complete read cannot turn a served write into a plain one.
        plain = subprocess.run(["sh", "-e", "-c", plain_script], cwd=jq_dir, capture_output=True)
        self.assertNotEqual(plain.returncode, 0)

        first = multi["written"][0]["line"]
        limited = fixture.call(self.binary, live, "read", {
            "vault": "org", "note": "multi.md", "verbosity": "detailed", "lines": [first, first],
        })
        self.assertFalse(limited["truncated"])
        unattributed = deepcopy(note_doc)
        del unattributed["lines"][1]["write_id"]
        for doc in (limited, unattributed):
            (jq_dir / "note.json").write_text(json.dumps(doc))
            for script in (ev_script, plain_script):
                with self.subTest(limited=doc is limited, plain=script == plain_script):
                    invalid = subprocess.run(["sh", "-e", "-c", script], cwd=jq_dir, capture_output=True)
                    self.assertNotEqual(invalid.returncode, 0)
        (jq_dir / "note.json").write_text(json.dumps(note_doc))

        damaged = self.work / "damaged"
        fixture.backup(live, damaged)
        fixture.log_file(damaged, "person/alice", multi["write_id"]).unlink()
        fixture.sync(self.binary, damaged)
        incomplete = fixture.call(self.binary, damaged, "links", {
            "vault": "org", "note": "multi.md", "kind": ["evidence"], "direction": "out",
        })
        self.assertEqual(len(incomplete["edges"]), 4)
        (jq_dir / "links.json").write_text(json.dumps(incomplete))
        bad_run = subprocess.run(["sh", "-e", "-c", ev_script], cwd=jq_dir, capture_output=True)
        self.assertNotEqual(bad_run.returncode, 0)
        path = damaged / "vaults/org/multi.md"
        path.write_text("".join(path.read_text().splitlines(keepends=True)[:first]))
        self.inventory_data["receipts"] = [multi_receipt]
        self.assertEqual(self.check(backup=damaged)["receipts"][0]["checks"]["lines"], "partial")
        path.write_text("# Multi\n")
        with self.subTest(case="created then truncated"):
            self.assertEqual(self.check(backup=damaged)["receipts"][0]["status"], "rewritten")

        # 2. Mixed observation + relation write through the documented evidence-free snippet.
        existing = fixture.call(self.binary, live, "note_append", {
            "vault": "org", "note": "mixed.md", "title": "Mixed",
            "observations": [{"category": "fact", "text": "Existing note.",
                              "provenance": "stated", "unsourced": "Fixture"}],
        })
        mixed_request = {
            "vault": "org", "note": "mixed.md", "expected_checksum": existing["checksum"],
            "verbosity": "detailed",
            "observations": [
                {"category": "decision", "text": text, "provenance": "stated", "unsourced": "Fixture"}
                for text in ("Observation paired with relation.", "Another standalone decision.")
            ],
            "relations": [{"type": "depends_on", "target": "timing.md"}],
        }
        mixed = fixture.call(self.binary, live, "note_append", mixed_request)
        (jq_dir / "request.json").write_text(json.dumps(mixed_request))
        fixture.sync(self.binary, live)
        mixed_doc = fixture.call(self.binary, live, "read", {
            "vault": "org", "note": "mixed.md", "verbosity": "detailed",
        })
        (jq_dir / "append.json").write_text(json.dumps(mixed))
        limited_plain = deepcopy(mixed_doc)
        limited_plain["lines"].pop()
        (jq_dir / "note.json").write_text(json.dumps(limited_plain))
        plain = subprocess.run(["sh", "-e", "-c", plain_script], cwd=jq_dir, capture_output=True)
        self.assertNotEqual(plain.returncode, 0)
        (jq_dir / "note.json").write_text(json.dumps(mixed_doc))
        subprocess.run(["sh", "-e", "-c", plain_script], cwd=jq_dir, check=True)
        mixed_receipt = json.loads((jq_dir / "receipt-1.json").read_text())
        self.assertEqual(len(mixed["written"]), 3)
        self.assertEqual(mixed_receipt["written"], mixed["written"][:2])
        self.assertEqual(mixed_receipt["evidence"], [])
        with self.subTest(case="appended"):
            self.assertEqual(mixed_receipt["before_checksum"], existing["checksum"])

        # Relation-only write must fail jq -e.
        rel_request = {
            "vault": "org", "note": "mixed.md", "expected_checksum": mixed["checksum"],
            "verbosity": "detailed",
            "relations": [{"type": "depends_on", "target": "multi.md"}],
        }
        rel_only = fixture.call(self.binary, live, "note_append", rel_request)
        (jq_dir / "request.json").write_text(json.dumps(rel_request))
        fixture.sync(self.binary, live)
        rel_doc = fixture.call(self.binary, live, "read", {
            "vault": "org", "note": "mixed.md", "verbosity": "detailed",
        })
        (jq_dir / "append.json").write_text(json.dumps(rel_only))
        (jq_dir / "note.json").write_text(json.dumps(rel_doc))
        rel_run = subprocess.run(["sh", "-e", "-c", plain_script], cwd=jq_dir, capture_output=True)
        self.assertNotEqual(rel_run.returncode, 0)

        # Run comparator on a backup of live using both extracted receipts.
        snap = self.work / "snap_jq"
        fixture.backup(live, snap)
        # The failed extractions above left empty files. Never drop them silently.
        (jq_dir / "receipt-0.json").write_text(json.dumps(multi_receipt))
        invalid = subprocess.run(["sh", "-e", "-c", assemble_script], cwd=jq_dir, capture_output=True)
        self.assertNotEqual(invalid.returncode, 0)
        (jq_dir / "receipt-1.json").write_text(json.dumps(mixed_receipt))
        subprocess.run(["sh", "-e", "-c", assemble_script], cwd=jq_dir, check=True)
        self.inventory_data = json.loads((jq_dir / "inventory.json").read_text())
        self.assertEqual(self.inventory_data["receipts"], [multi_receipt, mixed_receipt])
        self.check(0, backup=snap)

        # Dropping Alice's private read log from snap must make multi_receipt partial (not covered).
        fixture.log_file(snap, "person/alice", multi_receipt["write_id"]).unlink()
        report_lost = self.check(1, backup=snap)
        self.assertEqual([r["status"] for r in report_lost["receipts"]], ["partial", "covered"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    args, remaining = parser.parse_known_args()
    with tempfile.TemporaryDirectory() as home:
        os.environ.clear()
        os.environ.update(HOME=home, XDG_CONFIG_HOME=home, PATH=os.defpath, GIT_CONFIG_NOSYSTEM="1")
        Coverage.seed(args.binary.resolve(strict=True), Path(home))
        unittest.main(argv=[sys.argv[0], *remaining])
