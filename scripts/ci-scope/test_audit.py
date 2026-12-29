"""Exercise the audit against local Git trees, without a build or workflow."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

import scope
from test_scope import range_step, workflow_jobs


AUDIT = Path(__file__).with_name("audit.py").resolve()


class Audit(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.repo = Path(home.name) / "repo"
        self.repo.mkdir()
        self.env = dict(PATH=os.environ["PATH"], HOME=home.name, GIT_CONFIG_NOSYSTEM="1")
        self.git("init", "-q")
        self.write("Cargo.toml", '[package]\nname = "sample"\nversion = "0.1.0"\n')
        self.write("src/lib.rs", 'pub const COPY: &str = include_str!("../input.txt");')
        self.write("input.txt", "example")
        self.write("README.md", "example")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, env=self.env)

    def write(self, path, content):
        file = self.repo / path
        file.parent.mkdir(exist_ok=True, parents=True)
        file.write_text(content, encoding="utf-8")

    def commit(self):
        self.git("add", "-A")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.test",
                 "commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD").decode().strip()

    def audit(self, code, *args):
        result = subprocess.run([sys.executable, str(AUDIT), *args], cwd=self.repo,
                                env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        if code == 2:
            self.assertIn("incomplete", result.stderr)
        return result.stdout + result.stderr

    def select(self, base, expected, shallow=False):
        # Replay the actual range step from this trusted checkout. Only Git
        # objects in the temporary repository supply the candidate inputs.
        root = AUDIT.parents[2]
        workflow = (root / ".github/workflows/ci.yml").read_text()
        step = range_step(workflow_jobs(workflow)["scope"])
        self.assertIn("working-directory: inspected", step)
        script = textwrap.dedent(step.split("run: |\n", 1)[1])
        home = self.repo.parent
        if not (home / "trusted").exists():
            (home / "trusted").symlink_to(root)
        head = self.commit()
        merge = self.git("-c", "user.name=Test", "-c", "user.email=test@example.test",
                         "commit-tree", head + "^{tree}", "-p", base, "-p", head,
                         "-m", "test merge").decode().strip()
        if shallow:
            (self.repo / ".git/shallow").write_text(merge + "\n")
        output = home / "output"
        output.write_text("")
        result = subprocess.run(
            ["bash", "-e", "-c", script], cwd=self.repo, capture_output=True, text=True,
            env=dict(self.env, PYTHONPATH=str(self.repo),
                     GITHUB_EVENT_NAME="pull_request", GITHUB_REF="refs/pull/1/merge",
                     BASE=base, GITHUB_SHA=merge, GITHUB_OUTPUT=str(output)))
        report = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, report)
        self.assertEqual(output.read_text(), f"route={expected}\n", report)
        return report

    def test_guard_copy_and_new_embed(self):
        base = self.commit()
        self.write("README.md", "safe copy")
        self.assertIn("0 route gaps", self.select(base, "editorial"))
        base = self.git("rev-parse", "HEAD").decode().strip()
        self.write("src/lib.rs", 'include_str!("../README.md");')
        report = self.select(base, "full")
        self.assertIn("'README.md' selects editorial, consumer rust ('src/lib.rs')", report)
        self.assertIn("::warning::Build-input audit failed", report)
        base = self.git("rev-parse", "HEAD").decode().strip()
        self.write("README.md", "now embedded")
        self.assertIn("requires full", self.select(base, "full"))

    def test_guard_rename_and_missing_input(self):
        base = self.commit()
        (self.repo / "site").mkdir()
        self.git("mv", "input.txt", "site/copy.txt")
        self.write("src/lib.rs", 'include_bytes!("../site/copy.txt");')
        self.assertIn("'site/copy.txt' selects editorial, consumer rust", self.select(base, "full"))
        base = self.git("rev-parse", "HEAD").decode().strip()
        self.git("rm", "site/copy.txt")
        self.assertIn("Incomplete build-input audit", self.select(base, "full"))

    def test_guard_uses_trusted_scripts_and_handles_shallow_history(self):
        base = self.commit()
        for name in ("audit.py", "scope.py"):
            self.write("scripts/ci-scope/" + name, 'raise SystemExit("candidate executed")')
        self.write("sitecustomize.py", 'raise SystemExit("candidate imported")')
        self.assertIn("0 route gaps", self.select(base, "full"))
        base = self.git("rev-parse", "HEAD").decode().strip()
        self.write("README.md", "safe copy")
        self.assertIn("0 route gaps", self.select(base, "full", shallow=True))

    def test_copy_edit_then_new_dependency(self):
        self.commit()
        self.write("README.md", "copy edit")
        safe = self.commit()
        self.assertEqual(scope.route(["README.md"]), "editorial")
        self.audit(0)
        self.write("src/lib.rs", 'pub const COPY: &str = include_str!("../README.md");')
        self.commit()
        self.audit(0, safe)
        report = self.audit(1)
        for word in ("README.md", "src/lib.rs", "editorial", "rust", "requires full"):
            self.assertIn(word, report)

    def test_rename_into_reduced_route_then_delete(self):
        self.commit()
        (self.repo / "site").mkdir()
        self.git("mv", "input.txt", "site/copy.txt")
        self.write("src/lib.rs", 'pub const COPY: &[u8] = include_bytes!(r#"../site/copy.txt"#);')
        self.commit()
        self.assertIn("site/copy.txt", self.audit(1))
        self.git("rm", "-q", "site/copy.txt")
        self.commit()
        self.assertIn("site/copy.txt", self.audit(2))

    def test_rewrite_and_content_targets(self):
        package = "rattle/rust/crates/exograph"
        self.write(f"{package}/Cargo.toml", '[package]\nname = "exograph"\n')
        self.write(f"{package}/tests/site.rs", 'include_str!("../../../../../README.md");')
        self.write("tests/site.rs", 'include_str!("../README.md");')
        self.write("ui/public/table.rs", "const VALUE: usize = 1;")
        self.write(f"{package}/src/lib.rs", '''
            // include_bytes!("../../../../../README.md")
            const SAMPLE: &str = r#"include_str!("fake")"#;
            include!(concat!(
                env!("CARGO_MANIFEST_DIR"), "/../../../../ui/public/table.rs"
            ));
        ''')
        self.commit()
        report = self.audit(1)
        self.assertIn("ui/public/table.rs", report)
        self.assertIn("rewrite", report)
        self.assertNotIn("README.md", report)

    def test_build_script_dependencies_and_globs(self):
        self.write("build.rs", '''
            fn main() {
                println!("cargo::rerun-if-changed=README.md");
                println!("cargo:rerun-if-changed=ui/src");
                let _ = std::fs::read_to_string("docs/GUIDE.md");
                let _ = glob::glob("docs/stories/**/*.md");
                let _ = glob("site/*.html");
            }
        ''')
        for path in ("ui/src/lib/x.ts", "docs/GUIDE.md", "docs/stories/a.md",
                     "docs/stories/b/c.md", "site/a.html", "site/.b.html", "site/pages/b.html"):
            self.write(path, "example")
        self.commit()
        report = self.audit(1)
        for name in ("build.rs", "README.md", "ui/src/lib/x.ts", "docs/GUIDE.md",
                     "docs/stories/a.md", "docs/stories/b/c.md", "site/a.html", "site/.b.html"):
            self.assertIn(name, report)
        self.assertNotIn("site/pages/b.html", report)

    def test_free_functions_and_reads_from_open_files(self):
        self.write("build.rs", '''
            use std::{fs::File, io::Read};
            fn main() {
                File::open("input.txt").unwrap().read_to_string(&mut String::new()).unwrap();
                let _ = File::open("input.txt").unwrap().read(&mut [0; 4]);
                let _ = Read::read(&mut File::open("input.txt").unwrap(), &mut [0; 4]);
            }
        ''')
        self.commit()
        self.audit(0)
        self.write("site/a", "example")
        self.write("build.rs", '''
            fn main() {
                let _ = std::fs::File::open("README.md");
                let _ = std::fs::read_dir("site");
                let _ = std::fs::read("CONTRIBUTING.md");
            }
        ''')
        self.write("CONTRIBUTING.md", "example")
        self.commit()
        report = self.audit(1)
        for name in ("README.md", "site/a", "CONTRIBUTING.md"):
            self.assertIn(name, report)
        self.write("Cargo.toml", '[package]\nname = "sample"\nbuild = false')
        self.commit()
        self.audit(0)

    def test_multiline_rerun_directives(self):
        self.write("build.rs", '''fn main() {
            println!(r"cargo:rerun-if-env-changed=FOO
cargo:rerun-if-changed=input.txt
cargo::rerun-if-changed=README.md");
        }''')
        self.commit()
        self.assertIn("README.md", self.audit(1))
        self.write("build.rs", 'fn main() { println!("{}cargo:rerun-if-changed=README.md", ""); }')
        self.commit()
        self.audit(2)

    def test_generated_manifest_is_only_expected_in_the_asset_modules(self):
        package = "rattle/rust/crates/exo_cli"
        self.write(f"{package}/Cargo.toml", '[package]\nname = "exo_cli"')
        for source, prefix in (("src/mcp/api/assets.rs", ""),
                               (f"{package}/src/api/assets.rs", "../../../../")):
            self.write(source, 'include!(concat!(env!("CARGO_MANIFEST_DIR"), '
                       f'"/{prefix}ui/dist/embed.rs"));')
        self.commit()
        self.audit(0)
        self.write("src/lib.rs", 'include!("../ui/dist/embed.rs");')
        self.commit()
        self.assertIn("ui/dist/embed.rs", self.audit(2))

    def test_module_beside_explicit_target(self):
        self.write("Cargo.toml", '[package]\nname = "sample"\n'
                   '[[bin]]\nname = "other"\npath = "cargo/main.rs"')
        self.write("cargo/main.rs", "mod helper;\nfn main() {}")
        self.write("cargo/helper.rs", 'const COPY: &str = include_str!("../README.md");')
        self.commit()
        self.assertIn("cargo/helper.rs", self.audit(1))

    def test_nested_includes_outside_source_roots(self):
        self.write("src/lib.rs", '''
            include!("../share/blob.rs");
            const DATA: &str = include_str!("../share/data.rs");
        ''')
        self.write("share/data.rs", 'include!("missing.rs");')
        self.write("share/blob.rs", 'include!("inner/code.rs");')
        self.write("share/inner/code.rs", '''
            const A: &str = include_str!(/* copy */ "../../README.md");
            const B: &[u8] = include_bytes!(concat!(
                env!("CARGO_MANIFEST_DIR"), "/site/text",
            ));
        ''')
        self.write("site/text", "example")
        self.commit()
        report = self.audit(1)
        for name in ("README.md", "site/text", "share/inner/code.rs"):
            self.assertIn(name, report)

    def test_build_helper_modules_and_included_code(self):
        self.write("build.rs", 'mod helper;\nfn main() { helper::watch(); }')
        self.write("helper.rs", '''
            mod inner;
            pub fn watch() {
                inner::watch();
                let _ = std::fs::read_to_string("README.md");
            }
        ''')
        self.write("helper/inner/mod.rs", 'include!("../../shared.rs");')
        self.write("shared.rs", r'''pub fn watch() {
            println!("cargo:rerun-if-env-changed=FOO\ncargo:rerun-if-changed=docs/GUIDE.md");
            let _ = std::path::Path::new("site").read_dir();
        }''')
        self.write("docs/GUIDE.md", "example")
        self.write("site/page", "example")
        self.commit()
        report = self.audit(1)
        for name in ("README.md", "helper.rs", "shared.rs", "docs/GUIDE.md", "site/page"):
            self.assertIn(name, report)
        self.git("rm", "-q", "helper/inner/mod.rs")
        self.commit()
        self.assertIn("inner", self.audit(2))

    def test_build_context_follows_path_attribute_and_is_separate_from_library(self):
        self.write("build.rs", '#[path = "src/common.rs"] mod helper;\nfn main() {}')
        self.write("src/common.rs", 'fn run() { let _ = std::fs::read("README.md"); }')
        self.commit()
        self.assertIn("README.md", self.audit(1))
        self.write("build.rs", 'fn main() {}')
        self.commit()
        self.audit(0)

    def test_library_path_module_and_its_children(self):
        self.write("src/lib.rs", '#[path = "../share/blob.rs"] mod blob;')
        self.write("share/blob.rs", '''
            mod inner;
            const COPY: &str = include_str!("../README.md" /* copy */);
        ''')
        self.write("share/inner.rs", 'const MORE: &[u8] = include_bytes!("../site/input");')
        self.write("site/input", "example")
        self.commit()
        report = self.audit(1)
        for name in ("README.md", "share/blob.rs", "share/inner.rs", "site/input"):
            self.assertIn(name, report)
        self.git("rm", "-q", "share/inner.rs")
        self.commit()
        self.assertIn("inner", self.audit(2))

    def test_library_module_on_reduced_route(self):
        self.write("src/lib.rs", "mod parent;")
        self.write("src/parent.rs", '#[path = "../site/example.rs"] pub mod example;')
        self.write("site/example.rs", "")
        self.commit()
        report = self.audit(1)
        self.assertIn("site/example.rs", report)
        self.assertIn("src/parent.rs", report)

    def test_included_fragment_resolves_modules_next_to_fragment(self):
        self.write("build.rs", 'include!("tools/paste.rs"); fn main() { helper::watch(); }')
        self.write("tools/paste.rs", "mod helper;")
        self.write("helper.rs", 'pub fn watch() { println!("cargo:rerun-if-changed=README.md"); }')
        self.write("tools/helper.rs", "pub fn watch() {}")
        self.commit()
        self.audit(0)
        self.write("tools/helper.rs", 'pub fn watch() { let _ = std::fs::read("README.md"); }')
        self.commit()
        self.assertIn("tools/helper.rs", self.audit(1))

    def test_inline_module_changes_helper_directory(self):
        self.write("build.rs", "mod outer { mod inner; }\nmod sibling;\nfn main() {}")
        self.write("inner.rs", "")
        self.write("sibling.rs", "")
        self.write("outer/inner.rs", 'fn watch() { let _ = std::fs::read("README.md"); }')
        self.commit()
        self.assertIn("outer/inner.rs", self.audit(1))

    def test_directory_variable_needs_manual_inspection(self):
        self.write("build.rs", '''fn main() {
            let p = std::path::Path::new("site");
            let _ = p.read_dir();
        }''')
        self.commit()
        self.assertIn("computed path", self.audit(2))

    def test_custom_script_uses_package_not_script_directory(self):
        package = "docs/audits/harness/2026-12-p1-props"
        self.write(f"{package}/Cargo.toml", '[package]\nname = "props"\nbuild = "tools/gen.rs"')
        self.write(f"{package}/src/lib.rs", "")
        self.write(f"{package}/tools/gen.rs", '''
            fn main() {
                println!("cargo:rerun-if-changed=../../../../README.md");
            }
        ''')
        self.commit()
        report = self.audit(1)
        self.assertIn("consumer props", report)
        self.assertIn("tools/gen.rs", report)
        self.assertIn("README.md", report)
        self.write(f"{package}/tools/gen.rs", "mod helper;\nfn main() { helper::run(); }")
        self.write(f"{package}/tools/helper.rs", '''
            pub fn run() {
                println!("cargo:rerun-if-changed=../../../../README.md");
            }
        ''')
        self.commit()
        report = self.audit(1)
        self.assertIn("consumer props", report)
        self.assertIn("tools/helper.rs", report)

    def test_partial_results_keep_known_gaps(self):
        self.write("build.rs", '''
            fn main() {
                let _ = glob("site/*.html");
                println!("cargo:rerun-if-changed={}", path);
                println!("cargo:rerun-if-changed=README.md");
            }
        ''')
        self.commit()
        self.write("site/untracked.html", "local copy")
        report = self.audit(2)
        self.assertIn("no tracked input", report)
        self.assertIn("computed rerun-if-changed", report)
        self.assertIn("README.md", report)
        self.assertNotIn("untracked", report)

    def test_explicit_cargo_target_can_itself_take_a_reduced_route(self):
        self.write("Cargo.toml", '[package]\nname = "sample"\n'
                   '[[bin]]\nname = "other"\npath = "site/example.rs"')
        self.write("site/example.rs", "fn main() {}")
        self.commit()
        self.assertIn("site/example.rs", self.audit(1))

    def test_names_stay_on_one_line_and_file_contents_stay_private(self):
        self.write("site/a b\nc", "private marker")
        self.write("src/lib.rs", 'const COPY: &str = include_str!(r"../site/a b\nc");')
        self.commit()
        report = self.audit(1)
        self.assertIn(r"site/a b\nc", report)
        self.assertNotIn("private marker", report)

    def test_missing_manifest_and_missing_script(self):
        self.write("rattle/rust/platform/src/lib.rs", "")
        self.commit()
        self.assertIn("missing package manifest", self.audit(2))
        self.write("rattle/rust/platform/Cargo.toml", '[package]\nname = "p"\nbuild = true')
        self.commit()
        self.assertIn("missing Cargo sources", self.audit(2))

    def test_unavailable_data_is_not_clean(self):
        self.commit()
        self.audit(2, "missing-ref")
        for src in ('include!(env!("UNKNOWN"));', 'include_str!("../../outside");'):
            self.write("src/lib.rs", src)
            self.commit()
            self.audit(2)
        self.write("src/lib.rs", 'include_str!("../README.md");')
        self.git("rm", "-q", "README.md")
        (self.repo / "README.md").symlink_to("../outside")
        self.commit()
        self.audit(2)


if __name__ == "__main__":
    unittest.main()
