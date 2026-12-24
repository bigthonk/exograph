//! The version is written once, under `[workspace.package]` in `rust/Cargo.toml`. Cargo
//! hands it to the program; Bazel cannot read that file, and a native crate's
//! `BUILD.bazel` may load nothing but rules, so the two builds each keep a copy. This
//! compares the copies with it. Cargo only: it reads files outside `src/`.

use std::path::Path;

/// The text between `before` and `after`, in the one place where the file has `before`.
fn between(file: &str, before: &str, after: &str) -> String {
    let path = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../..")
        .join(file);
    let text = std::fs::read_to_string(&path).unwrap_or_else(|e| panic!("{}: {e}", path.display()));
    let parts: Vec<&str> = text.split(before).collect();
    assert_eq!(parts.len(), 2, "{file} should have `{before}` once");
    parts[1]
        .split_once(after)
        .unwrap_or_else(|| panic!("{file}: no `{after}`"))
        .0
        .to_string()
}

#[test]
fn every_copy_of_the_version_is_the_workspaces() {
    let version = env!("CARGO_PKG_VERSION");
    assert_eq!(exo_cli::VERSION, version);
    for (file, before, after) in [
        (
            "rust/Cargo.toml",
            "[workspace.package]\nversion = \"",
            "\"\n",
        ),
        (
            "rust/crates/exo_cli/BUILD.bazel",
            "\n    crate_env = {\"CARGO_PKG_VERSION\": \"",
            "\"},\n",
        ),
        (
            "rt/crates/exo_cli/src/status_plan.rt",
            "\npub const VERSION: &str = \"",
            "\";\n",
        ),
    ] {
        assert_eq!(
            between(file, before, after),
            version,
            "{file} should have the version of rust/Cargo.toml"
        );
    }
}
