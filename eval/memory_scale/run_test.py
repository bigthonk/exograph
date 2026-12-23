"""Checks for the memory scale evaluation, including a real two-reader smoke run."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import run

BINARY = run.BINARY


class Scale(unittest.TestCase):
    def test_mix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run.seed(root, 20, 80)
            vault = root / "vaults" / run.VAULT
            self.assertEqual(len(list(vault.rglob("*.md"))), 20)
            self.assertEqual(len(list((vault / "sources").glob("*.md"))), 16)
            self.assertIn("parcel000003", (vault / run.note(3)).read_text())

    def test_nearest_rank(self):
        self.assertEqual(run.percentile(list(range(20, 0, -1)), 95), 19)
        self.assertEqual(run.percentile([20, 10], 50), 10)
        self.assertEqual(run.percentile([1], 95), 1)

    def test_summary_preserves_the_slowest_reader_and_largest_peak(self):
        samples = [dict(ms=ms, rss=rss, read_calls=calls, index_bytes=size)
                   for ms, rss, calls, size in [(1, 9, 11, 20), (2, 7, 12, 22)]]
        self.assertEqual(run.summary(samples), dict(
            n=2, p50_ms=1, p95_ms=2, peak_rss_kib=9, index_bytes=22,
            read_calls=dict(min=11, p50=11, max=12)))

    def test_stale_search_fails(self):
        loc = dict(vault=run.VAULT, note=run.note(0), checksum="old")
        hit = dict(loc=loc, text=["receipt000000"], scope="notes")
        with self.assertRaisesRegex(ValueError, "checksum"):
            run.check_hit(dict(hits=[hit], more=False), run.note(0), "receipt000000",
                          b"new", "Dispatch 0", "m2")

    def test_hit_needs_exact_evidence_and_a_complete_match(self):
        data = b"receipt000000 issued\n"
        loc = dict(vault=run.VAULT, note=run.note(0), checksum=run.checksum(data),
                   lines=[1, 1], line_id="e308cc51ae42")
        source = dict(target="Dispatch 0", at="m2", resolved=True)
        hit = dict(loc=loc, text=data.decode().splitlines(), scope="notes",
                   line=dict(loc=loc, sources=[source], category="fact", provenance="stated",
                             date="2026-12-01", author=dict(actor="person:alice")))
        body = dict(hits=[hit], more=False)
        args = run.note(0), "receipt000000", data, "Dispatch 0", "m2"
        run.check_hit(body, *args)
        for incomplete in (dict(match="partial"), dict(cut=True), dict(hits=[dict(hit, cut=True)]),
                           dict(unindexed={"notes": True}), dict(skipped=[{"scope": "notes"}])):
            with self.assertRaisesRegex(ValueError, "complete hit"):
                run.check_hit(dict(body, **incomplete), *args)
        hit["line"]["loc"] = dict(loc, checksum="old")
        with self.assertRaisesRegex(ValueError, "conflicting locations"):
            run.check_hit(body, *args)
        hit["line"]["loc"] = loc
        for wrong in (dict(source, at="m1"), dict(source, target="Dispatch 1")):
            hit["line"]["sources"] = [wrong]
            with self.assertRaisesRegex(ValueError, "evidence"):
                run.check_hit(body, *args)

    def test_original_observation_cannot_inherit_the_new_write(self):
        data = b"parcel000000 arrived\n"
        loc = dict(vault=run.VAULT, note=run.note(0), checksum=run.checksum(data),
                   lines=[1, 1], line_id="f82c04fb00e7")
        line = dict(loc=loc, category="fact", provenance="stated", author=dict(actor="person:alice"),
                    date="2026-12-01", written="2026-12-01",
                    sources=[dict(target="Dispatch 0", at="m1", resolved=True)])
        hit = dict(loc=loc, text=data.decode().splitlines(), scope="notes", line=line)
        body = dict(hits=[hit], more=False)
        args = run.note(0), "parcel000000", data, "Dispatch 0", "m1"
        run.check_hit(body, *args)
        original_id = loc.pop("line_id")
        with self.assertRaisesRegex(ValueError, "line ID"):
            run.check_hit(body, *args)
        loc["line_id"] = "e308cc51ae42"  # The receipt's ID.
        with self.assertRaisesRegex(ValueError, "line ID"):
            run.check_hit(body, *args)
        loc["line_id"] = original_id
        for field, value in (("provenance", "inferred"), ("category", "decision"),
                             ("date", "2026-12-02"), ("write_id", "123456789abc.1")):
            hit["line"] = dict(line, **{field: value})
            with self.assertRaisesRegex(ValueError, "metadata|attribution"):
                run.check_hit(body, *args)

    def test_writer_cannot_confirm_its_own_wrong_line(self):
        line = ("- [fact] receipt000000 issued #stated (by:alice@12345678 2026-12-01) "
                "src:[[Dispatch 0]] @m2 (2026-12-01)")
        before = b"Original\n"

        def check(text, number, actor="person:alice"):
            after = before + text.encode() + b"\n"
            body = dict(vault=run.VAULT, note=run.note(0), text=[text],
                        author=dict(actor=actor, id="12345678"),
                        checksum=run.checksum(after), written=[dict(line=number)])
            run.check_append(body, run.note(0), before, after, "receipt000000", "Dispatch 0",
                             {"2026-12-01", "2026-12-02"})

        check(line, 2)
        check(line.replace("2026-12-01", "2026-12-02", 1), 2)
        with self.assertRaisesRegex(ValueError, "wrong append author"):
            check(line, 2, "person:bob")
        for wrong, number in [(line, 1), (line.replace("issued", "cancelled"), 2),
                              (line.replace("12345678", "deadbeef"), 2),
                              (line.replace("2026-12-01", "1970-01-01", 1), 2),
                              (line.replace("Dispatch 0", "Dispatch 1"), 2),
                              (line.replace("m2", "m1"), 2)]:
            with self.assertRaisesRegex(ValueError, "wrong append"):
                check(wrong, number)

    def test_fallback_after_damaged_initial_index_or_rebuild_fails(self):
        sync = run.sync

        def damage(binary, root, count, lines):
            sample = sync(binary, root, count, lines)
            if lines == damage_at:
                (root / "index/rattle-v1/vault/index").write_bytes(b"truncated")
            return sample

        for damage_at in (16, 17):  # Initial sync, then the first rebuild.
            with self.subTest(lines=damage_at), patch.object(run, "sync", damage):
                with self.assertRaisesRegex(ValueError, "stored index"):
                    run.measure(BINARY.resolve(), 20, 20, 1)

    def test_collateral_edit_fails(self):
        call = run.call

        def edit(binary, root, client, tool, args):
            result = call(binary, root, client, tool, args)
            if tool == "note_append":
                other = root / "vaults" / run.VAULT / run.note(15)
                other.write_text(other.read_text().replace("arrived", "cancelled"))
            return result

        with patch.object(run, "call", edit), self.assertRaisesRegex(ValueError, "another note"):
            run.measure(BINARY.resolve(), 20, 20, 1)

    def test_smoke(self):
        result = subprocess.check_output([sys.executable, str(Path(run.__file__)),
                                          "--binary", str(BINARY), "--revision", "smoke"])
        case, = json.loads(result)["cases"]
        self.assertEqual(case["notes"], 20)
        for mode in ("persistent", "fresh"):
            for phase in ("first", "repeat", "changed", "repeat_changed", "append", "rebuild"):
                row = case[mode][phase]
                self.assertEqual(row["n"], 1 if phase in ("append", "rebuild") else 2)
                self.assertGreater(row["peak_rss_kib"], 0)
                self.assertGreater(row["index_bytes"], 0)
                self.assertGreaterEqual(row["p95_ms"], row["p50_ms"])
        self.assertIn("read_calls", case["persistent"]["changed"])


if __name__ == "__main__":
    if len(sys.argv) > 1:
        BINARY = Path(sys.argv.pop(1))
    unittest.main()
