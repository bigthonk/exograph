"""Can I tell what has actually been proved about my memories?"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import report


class AssuranceTest(unittest.TestCase):
    def test_evidence_is_scoped_and_traceable(self):
        text = report.guarantees()
        self.assertIn(report.REVISION, text)
        self.assertIn("Native proof", text)
        self.assertIn("Cargo test", text)
        self.assertIn("empty list", text)
        self.assertIn("Open", text)
        self.assertIn("seven edges", text)
        for number in range(429, 434):
            self.assertIn(f"/issues/{number})", text)
        for crate in ("exo_notes_gate", "exo_notes", "exo_graph"):
            self.assertIn(f"//rt/crates/{crate}:{crate}_rt_test", text)
        self.assertIn(f"/blob/{report.REVISION}/rattle/rt/crates/exo_graph/src/codec.rt#L514", text)

    def test_broken_evidence(self):
        with self.assertRaises(ValueError):
            report.link("missing", "../Cargo.toml", "exograph")
        with self.assertRaises(FileNotFoundError):
            report.link("missing", "rt/crates/exo_graph/src/gone.rt", "fn gone")
        with self.assertRaises(ValueError):
            report.link("old name", "rt/crates/exo_graph/src/codec.rt", "fn absent(")
        with self.assertRaises(ValueError):
            report.link("ambiguous", "rt/crates/exo_graph/src/codec.rt", "#[total]")
        with self.assertRaisesRegex(ValueError, "twin_file"):
            report.example("helper", "rt/crates/exo_notes_gate/src/tests.rt", "twin_file")

    def test_missing_or_unproved_targets(self):
        with patch.object(report.check, "targets", return_value=("//wrong", [])):
            with self.assertRaises(ValueError):
                report.guarantees()
        with patch.object(report.check, "check_crate", return_value=["unproved"]):
            with self.assertRaisesRegex(ValueError, "unproved"):
                report.guarantees()

    def test_binary_uses_bytes_without_running_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "exograph_rt"
            path.write_bytes(b"synthetic")
            self.assertIn("unknown", report.identify(path))
            with patch.dict(report.BINARIES, {report.digest(path): "test build"}):
                copy = path.rename(path.with_name("other"))
                self.assertIn("test build", report.identify(copy))
                copy.write_bytes(b"changed")
                self.assertIn("unknown", report.identify(copy))
        self.assertIn("unknown", report.identify(None))

    def test_cargo_directory_is_only_a_hint(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(report, "RATTLE", Path(tmp) / "rattle"):
            path = report.RATTLE / "rust/target/debug/exograph"
            path.parent.mkdir(parents=True)
            path.write_bytes(b"synthetic")
            result = report.identify(path)
            self.assertIn("portable Rust", result)
            self.assertIn("unknown", result)


if __name__ == "__main__":
    unittest.main()
