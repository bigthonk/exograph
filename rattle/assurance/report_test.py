"""Can I tell what has actually been proved about my memories?"""

import subprocess
import sys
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
        self.assertIn("every eligible hit? | **Open.**", text)
        self.assertIn("seven edges", text)
        for number in range(429, 434):
            self.assertIn(f"/issues/{number})", text)
        for crate in ("exo_notes_gate", "exo_notes", "exo_graph"):
            self.assertIn(f"//rattle/crates/{crate}:{crate}_rt_test", text)
        self.assertIn(f"/blob/{report.REVISION}/rattle/rt/crates/exo_graph/src/codec.rt#L514", text)
        readme = Path(report.__file__).with_name("README.md").read_text(encoding="utf-8")
        for revision in (report.REVISION, report.COMPILER):
            self.assertIn(revision, readme)

    def test_mutation_links_to_plain_text_across_line_breaks(self):
        path = "rt/crates/exo_graph/NOTES.md"
        with patch.object(report, "original", return_value="for exactly\n  7 edges"):
            url = report.link("mutation", path, "exactly 7 edges")
            self.assertTrue(url.endswith("NOTES.md?plain=1#L1)"))

    def test_line_numbers_follow_the_recorded_blob(self):
        path = "rt/crates/exo_graph/src/codec.rt"
        anchor = "pub(crate) fn round_trip(graph:"
        # Even with a local copy present, the line comes from Git at the pin.
        shifted = subprocess.CompletedProcess([], 0, "\n\n" + report.original(path))
        with patch.object(subprocess, "run", return_value=shifted) as git:
            report.original.cache_clear()
            self.addCleanup(report.original.cache_clear)
            self.assertTrue(report.link("trip", path, anchor).endswith("#L516)"))
            self.assertIn(f"{report.REVISION}:rattle/{path}", git.call_args.args[0])

    def test_both_versions_must_have_the_reference(self):
        path = "rt/crates/exo_graph/src/codec.rt"
        with patch.object(report, "original", return_value="fn moved()"):
            with self.assertRaisesRegex(ValueError, "checkout"):
                report.link("trip", path, "fn moved()")
            with self.assertRaisesRegex(ValueError, report.REVISION):
                report.link("trip", path, "pub(crate) fn round_trip(graph:")

    def test_test_only_dependency_does_not_count(self):
        fake = 'rattle_binary(name="exograph_rt", test_deps=["//rt/crates/exo_tools:exo_tools_rt"])'
        for side in ("checkout", report.REVISION):
            versions = report.versions("rt/crates/exograph/BUILD.bazel")
            versions[side] = fake
            with patch.object(report, "versions", return_value=versions):
                with self.assertRaisesRegex(ValueError, f"{side}: check native dependencies"):
                    report.dependencies("exograph", "rattle_binary", ["exo_tools"])

    def test_disabled_example(self):
        path = "rust/crates/exo_graph/src/tests.rs"
        name = "a_graph_survives_encoding_and_decoding"
        for side in ("checkout", report.REVISION):
            for attr in ("#[ignore]\n", "#[cfg(any())]\n// explained"):
                versions = report.versions(path)
                versions[side] = f"{attr}\n#[test]\nfn {name}()"
                with patch.object(report, "versions", return_value=versions):
                    with self.assertRaisesRegex(ValueError, f"{side}: check test attributes"):
                        report.example("example", path, name)

    def test_broken_evidence(self):
        with self.assertRaises(ValueError):
            report.link("missing", "../Cargo.toml", "exograph")
        with self.assertRaises(FileNotFoundError):
            report.link("missing", "rt/crates/exo_graph/src/gone.rt", "fn gone")
        with self.assertRaises(ValueError):
            report.link("old name", "rt/crates/exo_graph/src/codec.rt", "fn absent(")
        with self.assertRaises(ValueError):
            report.link("ambiguous", "rt/crates/exo_graph/src/codec.rt", "#[total]")
        with self.assertRaisesRegex(ValueError, "attributes"):
            report.example("helper", "rt/crates/exo_notes_gate/src/tests.rt", "twin_file")

    def test_missing_or_unproved_targets(self):
        with patch.object(report.check, "targets", return_value=("//wrong", [])):
            with self.assertRaises(ValueError):
                report.guarantees()
        with patch.object(report.check, "check_crate", return_value=["unproved"]):
            with self.assertRaisesRegex(ValueError, "unproved"):
                report.guarantees()

    def test_binary_uses_bytes_without_running_it(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(report, "RATTLE", Path(tmp) / "rattle"):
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
            path = report.RATTLE.parent / "target/debug" / report.EXE
            path.parent.mkdir(parents=True)
            path.write_bytes(b"synthetic")
            result = report.identify(path)
            self.assertIn("portable Rust", result)
            self.assertIn("unknown", result)
            self.assertIn("is the file at", result)
            copy = Path(tmp) / "copy"
            copy.write_bytes(path.read_bytes())
            self.assertIn("Same bytes", report.identify(copy))
            with patch.object(Path, "samefile", side_effect=PermissionError):
                self.assertIn("unknown", report.identify(copy))

    def test_proof_scope_for_each_recorded_build(self):
        for fingerprint, label in report.BINARIES.items():
            with patch.object(report, "digest", return_value=fingerprint):
                result = report.identify(Path("renamed"))
            if "//rt/crates/exograph:" in label:
                self.assertIn("only their contracts", result)
            else:
                self.assertIn("None of the native proofs below apply", result)

    def test_cli_from_another_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "sample"
            file.write_bytes(b"synthetic")
            result = subprocess.run([sys.executable, report.__file__, "--binary", file],
                                    cwd=tmp, text=True, capture_output=True, check=True)
            self.assertTrue(result.stdout.startswith("# Memory guarantees"))
            self.assertIn(report.digest(file), result.stdout)
            self.assertIn(report.REVISION, result.stdout)

    def test_invalid_binary_prints_no_table(self):
        result = subprocess.run([sys.executable, report.__file__, "--binary", str(report.RATTLE)],
                                text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("expected a regular binary file", result.stderr)
        self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
