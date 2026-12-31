#!/usr/bin/env python3
"""Tests of check.py on crates made up in a temporary folder: python3 rattle/check_test.py"""

import os
import shlex
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check  # noqa: E402

GOOD_BUILD = """load("@rattle//bazel:rules.bzl", "rattle_library", "rattle_test")

rattle_library(
    name = "demo_rt",
    deps = ["@rattle//library/std", "//rattle/crates/exo_hash:exo_hash_rt"],
    test_deps = ["//crates/demo"],
    visibility = ["//visibility:public"],
)

rattle_test(
    name = "demo_rt_test",
    size = "small",
    crate = ":demo_rt",
)
"""

GOOD_NOTES = "# demo_rt\n\n## What is proved\n\nAll of it.\n\n## Open goals\n\nNone.\n"


class Crates(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = self.dir.name

    def tearDown(self):
        self.dir.cleanup()

    def write(self, rel, text):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def crate(self, name="demo", build=GOOD_BUILD, notes=GOOD_NOTES):
        self.write(f"{name}/BUILD.bazel", build)
        if notes is not None:
            self.write(f"{name}/NOTES.md", notes)
        self.write(f"{name}/src/lib.rt", "pub fn one() -> u32 { 1 }\n")
        self.write(f"{name}/specs/Lib.antt", "-- specs\n")
        self.write(f"{name}/proofs/Lib.antt", "-- one\n-- two\n")

    def test_a_good_crate_passes(self):
        self.crate()
        self.assertEqual(check.crate_dirs(self.root), ["demo"])
        self.assertEqual(check.check_crate("demo", self.root), [])
        self.assertEqual(check.targets("demo", self.root), ("//rattle/crates/demo:demo_rt", ["//rattle/crates/demo:demo_rt_test"]))

    def test_turning_proving_off_is_refused(self):
        for setting in ("proved = False", "proved = PROVE", "proved = None", 'unproved = ["tests"]', 'unproved_tests = ["tests"]'):
            with self.subTest(setting=setting):
                self.crate(build=GOOD_BUILD.replace('size = "small",', f'size = "small",\n    {setting},'))
                problems = check.check_crate("demo", self.root)
                self.assertEqual(len(problems), 1, problems)
                self.assertIn("demo_rt_test", problems[0])

    def test_a_library_that_sets_proved_false_is_refused(self):
        self.crate(build=GOOD_BUILD.replace('name = "demo_rt",', 'name = "demo_rt",\n    proved = False,'))
        self.assertIn("sets proved = False", " ".join(check.check_crate("demo", self.root)))

    def test_proved_true_is_fine(self):
        self.crate(build=GOOD_BUILD.replace('name = "demo_rt",', 'name = "demo_rt",\n    proved = True,'))
        self.assertEqual(check.check_crate("demo", self.root), [])

    def test_a_library_on_a_dialect_crate_is_refused(self):
        self.crate(build=GOOD_BUILD.replace('"//rattle/crates/exo_hash:exo_hash_rt"', '"//crates/exo_hash"'))
        problems = check.check_crate("demo", self.root)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("depends on '//crates/exo_hash'", problems[0])

    def test_only_literal_native_deps_are_accepted(self):
        good = '["@rattle//library/std", "//rattle/crates/exo_hash:exo_hash_rt"]'
        for deps in ('["@//crates/exo_hash"]', '[":twin"]', '["//rattle/crates/demo/compat:twin"]', "DEPS", '["@rattle//library/std"] + DEPS', '"//rattle/crates/a"'):
            with self.subTest(deps=deps):
                self.crate(build=GOOD_BUILD.replace(good, deps))
                problems = check.check_crate("demo", self.root)
                self.assertEqual(len(problems), 1, problems)

    def test_an_alias_may_only_name_its_own_crate(self):
        alias = '\nalias(\n    name = "short",\n    actual = %s,\n)\n'
        for actual, ok in (('":demo_rt"', True), ('"//rattle/crates/demo:demo_rt"', True), ('"//rattle/crates/exo_hash:exo_hash_rt"', False), ('":other"', False),
                           ('"//crates/demo"', False), ("TWIN", False)):
            with self.subTest(actual=actual):
                self.crate(build=GOOD_BUILD + alias % actual)
                self.assertEqual(check.check_crate("demo", self.root) == [], ok)

    def test_a_build_file_is_plain_rule_calls(self):
        test = GOOD_BUILD[GOOD_BUILD.index("rattle_test(") :]
        for build, said in (
            (GOOD_BUILD.split("\n", 1)[1], "calls rattle_library, which is not loaded"),
            (GOOD_BUILD.replace('"rattle_library", ', ""), "calls rattle_library, which is not loaded"),
            (GOOD_BUILD.replace("@rattle//bazel:rules.bzl", ":defs.bzl"), "loads from ':defs.bzl'"),
            (GOOD_BUILD.replace('"rattle_library", "rattle_test"', '"rattle_test", rattle_library = "rattle_test"'), "renames what it loads"),
            (GOOD_BUILD.replace(test, "[" + test.rstrip() + " for unused in []]\n"), "is no plain rule call"),
            (GOOD_BUILD.replace(test, "_T = [" + test.rstrip() + " for unused in []]\n"), "uses a rule other than in a plain call"),
            (GOOD_BUILD + 'extra_tests(name = "smoke")\n', "calls extra_tests, which is neither loaded"),
            (GOOD_BUILD + 'native(name = "smoke")\n', "calls native, which is neither loaded"),
            (GOOD_BUILD + "rattle_test = print\n", "uses a rule other than in a plain call"),
            (GOOD_BUILD.replace('"demo_rt_test"', "NAME"), "has no literal name"),
            (GOOD_BUILD.replace('size = "small"', "**MORE"), "passes ** arguments"),
        ):
            with self.subTest(said=said):
                self.crate(build=build)
                self.assertIn(said, " ".join(check.check_crate("demo", self.root)))

    def test_constants_are_fine(self):
        self.crate(build=GOOD_BUILD + '_A = ["x"]\n_B = " ".join([a for a in _A])\ngenrule(\n    name = "g",\n    cmd = _B,\n)\n')
        self.assertEqual(check.check_crate("demo", self.root), [])

    def test_a_package_inside_a_crate_is_refused(self):
        self.crate()
        self.write("demo/compat/BUILD.bazel", "")
        problems = check.check_crate("demo", self.root)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("compat is a package of its own", problems[0])

    def test_no_crates_folder_is_no_crates(self):
        nowhere = os.path.join(self.root, "nowhere")
        self.assertEqual((check.crate_dirs(nowhere), check.stray_dirs(nowhere)), ([], []))

    def test_a_folder_without_a_build_file_is_found(self):
        self.crate()
        self.assertEqual(check.stray_dirs(self.root), [])
        self.write("lost/src/lib.rt", "")
        self.write("README.md", "")
        self.assertEqual((check.crate_dirs(self.root), check.stray_dirs(self.root)), (["demo"], ["lost"]))

    def test_notes_must_name_open_goals(self):
        for heading, ok in (("## Open goals", True), ("## Open", True), ("## Open goals and why", True),
                            ("## Not proved (open goals and limits)", True), ("## Not proved", True),
                            ("## Open goals: what is not proved, and why", True),
                            ("## Proved", False), ("### Open goals", False), ("Open goals", False),
                            ("## How to open a file", False), ("## Open a file", False), ("##\n\nopen", False),
                            ("```\n## Open goals\n```", False), ("~~~markdown\n## Open goals\n~~~", False),
                            ("  ```\n## Open goals\n  ```", False), ("<!--\n## Open goals\n-->", False), ("```\nx\n```\n## Open goals", True)):
            with self.subTest(heading=heading):
                self.crate(notes=f"# demo_rt\n\n## Proved\n\nAll.\n\n{heading}\n\nNone.\n")
                problems = check.check_crate("demo", self.root)
                self.assertEqual(problems == [], ok, problems)

    def test_missing_notes_tests_and_root(self):
        self.crate(build=GOOD_BUILD.split("rattle_test(")[0], notes=None)
        os.remove(os.path.join(self.root, "demo/src/lib.rt"))
        problems = " ".join(check.check_crate("demo", self.root))
        self.assertIn("no rattle_test", problems)
        self.assertIn("NOTES.md is missing", problems)
        self.assertIn("root src/lib.rt is missing", problems)

    def test_a_root_of_its_own_is_found(self):
        self.crate(build=GOOD_BUILD.replace('name = "demo_rt",', 'name = "demo_rt",\n    root = "src/main.rt",'))
        self.assertIn("root src/main.rt is missing", " ".join(check.check_crate("demo", self.root)))
        self.write("demo/src/main.rt", "fn main() {}\n")
        self.assertEqual(check.check_crate("demo", self.root), [])

    def test_two_libraries_are_refused(self):
        self.crate(build=GOOD_BUILD + GOOD_BUILD.split("rattle_test(")[0].split("\n", 2)[2])
        self.assertIn("2 rattle_library or rattle_binary rules", " ".join(check.check_crate("demo", self.root)))

    def test_a_binary_crate_has_its_root_in_main(self):
        build = GOOD_BUILD.replace("rattle_library", "rattle_binary")
        self.crate(build=build)
        self.assertIn("root src/main.rt is missing", " ".join(check.check_crate("demo", self.root)))
        self.write("demo/src/main.rt", "fn main() {}\n")
        self.assertEqual(check.check_crate("demo", self.root), [])
        self.assertEqual(check.targets("demo", self.root), ("//rattle/crates/demo:demo_rt", ["//rattle/crates/demo:demo_rt_test"]))
        self.assertEqual(check.rt_deps("demo", self.root), ["exo_hash"])
        self.crate(build=build.replace("rattle_binary(", "rattle_binary(\n    proved = False,"))
        self.assertIn("sets proved = False", " ".join(check.check_crate("demo", self.root)))

    def test_proofs_and_lemmas_hold_only_antt(self):
        self.crate()
        self.write("demo/proofs/.gitkeep", "")
        self.write("demo/proofs/Deep/More.antt", "")
        self.write("demo/lemmas/Fine.antt", "")
        self.write("demo/lemmas/notes.md", "")
        problems = check.check_crate("demo", self.root)
        self.assertEqual(len(problems), 2, problems)
        self.assertIn("proofs/.gitkeep in proofs/", problems[0])
        self.assertIn("lemmas/notes.md in lemmas/", problems[1])

    def test_rs_files_are_found(self):
        self.crate()
        self.assertEqual(check.rs_files(self.root), [])
        self.write("demo/src/fixture.rs", "fn main() {}\n")
        self.write("demo/src/fixture.rs.txt", "fn main() {}\n")
        self.assertEqual(check.rs_files(self.root), [os.path.join(self.root, "demo/src/fixture.rs")])

    def test_sizes_split_plain_dialect_and_tests(self):
        self.crate()
        self.write("demo/src/old.rt", "#![dialect(Rust)]\nfn a() {}\nfn b() {}\n")
        self.write("demo/src/tests.rt", "#[test]\nfn t() {}\n")
        self.write("demo/src/tests/more.rt", "x\n")
        self.write("demo/src/run_tests.rt", "x\n")
        self.write("demo/src/differential.rt", "#![dialect(Rust)]\nx\n")
        self.write("demo/src/fixtures.rt", "x\n")
        self.write("demo/src/vectors.rt", "#![dialect(Rust)]\nx\n")
        self.write("demo/src/notes.txt", "not counted\n")
        self.assertEqual(check.sizes("demo", self.root), (1, 3, 9, 1, 2))

    def test_a_root_in_the_dialect_is_refused(self):
        self.crate()
        self.write("demo/src/lib.rt", "//! A copy.\n#![dialect(Rust)]\npub fn one() {}\n")
        problems = check.check_crate("demo", self.root)
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("root src/lib.rt is in the Rust dialect", problems[0])

    def test_a_test_module_inside_a_file_is_tests(self):
        self.crate()
        body = "mod tests {\n    fn t() {\n    }\n}\n"
        self.write("demo/src/lib.rt", "fn a() {}\n#[cfg(test)]\n#[allow(dead_code)]\n" + body + "fn b() {\n}\nmod real {\n}\n")
        self.assertEqual(check.sizes("demo", self.root)[:3], (5, 0, 6))
        self.write("demo/src/lib.rt", "#![dialect(Rust)]\n#[cfg(test)] mod t { fn x() {} } // smoke\nfn b() {\n}\n")
        self.assertEqual(check.sizes("demo", self.root)[:3], (0, 3, 1))

    def test_a_comment_that_names_the_dialect_is_plain(self):
        self.crate()
        self.write("demo/src/named.rt", "//! The tests are `#![dialect(Rust)]`.\n")
        self.write("demo/src/lib.rt", "/*\n#![dialect(Rust)]\n*/\n")
        self.assertEqual(check.check_crate("demo", self.root), [])
        self.write("demo/src/late.rt", "#![targets(\"x86_64-linux\")]\n#![dialect(Rust)]\n")
        self.assertEqual(check.sizes("demo", self.root)[:2], (4, 2))

    def test_modules_declared_under_cfg_test_are_tests(self):
        self.crate()
        self.write("demo/src/lib.rt", "pub mod parse;\nmod corpus;\n#[cfg(test)]\nmod cases;\n")
        self.write("demo/src/parse.rt", "#[cfg(test)]\n#[allow(dead_code)]\n\npub(crate) mod checks;\n")
        self.write("demo/src/parse/checks.rt", "x\n")
        self.write("demo/src/parse/checks/more.rt", "x\n")
        self.write("demo/src/cases.rt", "x\nx\n")
        self.write("demo/src/corpus.rt", "x\n")
        self.assertEqual(check.cfg_test_modules(os.path.join(self.root, "demo/src")),
                         {"cases.rt", "cases/", "parse/checks.rt", "parse/checks/"})
        self.assertEqual(check.sizes("demo", self.root)[:3], (4 + 4 + 1, 0, 4))

    def test_a_cfg_test_module_is_found_past_a_comment_or_on_one_line(self):
        self.crate()
        self.write("demo/src/lib.rt", "#[cfg(test)] // why\n// more\nmod a;\n#[cfg(test)] mod b;\n#[cfg(test)]\nfn f() {}\nmod c;\n"
                   "#[cfg(test)]\n#[allow(dead_code)] // shared\nmod d;\n")
        self.assertEqual(check.cfg_test_modules(os.path.join(self.root, "demo/src")), {"a.rt", "a/", "b.rt", "b/", "d.rt", "d/"})

    def test_table_and_missing(self):
        self.crate("exo_a")
        self.crate("exo_b", build=GOOD_BUILD.replace(', "//rattle/crates/exo_hash:exo_hash_rt"', ""))
        self.assertEqual((check.rt_deps("exo_a", self.root), check.rt_deps("exo_b", self.root)), (["exo_hash"], []))
        text = check.table(self.root)
        self.assertIn("| `exo_a` | 1 | 0 | 0 | 1 | 2 | `exo_hash` |", text)
        self.assertIn("| `exo_b` | 1 | 0 | 0 | 1 | 2 | none |", text)
        self.assertIn("| **total** | **2** | **0** | **0** | **2** | **4** | |", text)
        rust = os.path.join(self.root, "rust")
        for name in ("exo_a", "exo_c"):
            self.write(f"rust/{name}/BUILD.bazel", "")
        self.assertEqual(check.missing(self.root, rust), ["exo_c"])

    def test_deps_are_sorted_and_named_once(self):
        deps = '"//rattle/crates/exo_json:exo_json_rt", "//rattle/crates/exo_diff", "//rattle/crates/exo_json"'
        self.crate(build=GOOD_BUILD.replace('"//rattle/crates/exo_hash:exo_hash_rt"', deps))
        self.assertEqual(check.rt_deps("demo", self.root), ["exo_diff", "exo_json"])

    def test_bazel_runs_build_then_test(self):
        self.crate()
        log = os.path.join(self.root, "log")
        fake = os.path.join(self.root, "fake-bazel")
        self.write("fake-bazel", f'#!/bin/sh\necho "$@" >> {shlex.quote(log)}\n[ "$1" != "$FAIL" ]\n')
        os.chmod(fake, 0o755)
        fake = shlex.quote(fake)
        os.environ["FAIL"] = "none"
        self.assertEqual(check.run_bazel(fake, ["demo"], self.root), 0)
        with open(log, encoding="utf-8") as f:
            self.assertEqual(f.read().splitlines(), ["build //rattle/crates/demo:demo_rt", "test //rattle/crates/demo:demo_rt_test"])
        os.environ["FAIL"] = "build"
        self.assertNotEqual(check.run_bazel(fake, ["demo"], self.root), 0)
        os.environ["FAIL"] = "none"
        os.remove(log)
        self.assertEqual(check.run_bazel(fake, ["demo"], self.root, flags="--disk_cache=/x -k"), 0)
        with open(log, encoding="utf-8") as f:
            self.assertEqual(f.read().splitlines()[0], "build --disk_cache=/x -k //rattle/crates/demo:demo_rt")
        del os.environ["FAIL"]


class ThisRepository(unittest.TestCase):
    def test_every_native_crate_passes(self):
        self.assertNotEqual(check.crate_dirs(), [])
        self.assertEqual(check.stray_dirs(), [])
        problems = [p for folder in check.crate_dirs() for p in check.check_crate(folder)]
        self.assertEqual(problems, [])
        self.assertEqual(check.rs_files(os.path.join(check.RATTLE, "rattle")), [])


if __name__ == "__main__":
    unittest.main()
