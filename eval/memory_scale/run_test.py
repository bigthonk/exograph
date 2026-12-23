"""Checks for the memory scale evaluation, including a real two-reader smoke run."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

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
            run.check_hit(dict(hits=[hit], more=False), run.note(0), "receipt000000", "new")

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
