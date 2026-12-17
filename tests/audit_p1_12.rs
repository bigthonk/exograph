//! Audit tier P1, check 1.12: lint and CI configuration, on commit b0ae803.
//!
//! These tests read the repository's own configuration files (`Cargo.toml`, the
//! workflows under `.github/workflows/`, the Rust sources) and check the controls the
//! audit specification asks for. They start no server and build nothing.
//!
//! An ignored test with a reason that begins "audit P1 finding" asserts the correct
//! configuration and FAILS on b0ae803: it is the reproducer of that finding. The tests
//! that are not ignored pass: they are the evidence for the parts of the check that hold.
//!
//! Run the passing evidence:   cargo test --locked --test audit_p1_12
//! Run the finding reproducers: cargo test --locked --test audit_p1_12 -- --ignored

use std::fs;
use std::path::{Path, PathBuf};

fn repo() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

fn read(rel: &str) -> String {
    let path = repo().join(rel);
    fs::read_to_string(&path).unwrap_or_else(|e| panic!("read {}: {e}", path.display()))
}

/// Every `.rs` file under `dir`, recursively, as paths relative to the repository root.
fn rust_files(dir: &str) -> Vec<String> {
    fn walk(root: &Path, dir: &Path, out: &mut Vec<String>) {
        let Ok(entries) = fs::read_dir(dir) else {
            return;
        };
        for entry in entries.flatten() {
            let path = entry.path();
            if path.is_dir() {
                walk(root, &path, out);
            } else if path.extension().is_some_and(|e| e == "rs") {
                let rel = path.strip_prefix(root).unwrap_or(&path);
                out.push(rel.to_string_lossy().replace('\\', "/"));
            }
        }
    }
    let root = repo();
    let mut out = Vec::new();
    walk(&root, &root.join(dir), &mut out);
    out.sort();
    out
}

/// Lines of `text` that are TOML key lines inside the table named `table`.
fn table_lines<'a>(text: &'a str, table: &str) -> Vec<&'a str> {
    let header = format!("[{table}]");
    let mut inside = false;
    let mut out = Vec::new();
    for line in text.lines() {
        let t = line.trim();
        if t.starts_with('[') {
            inside = t == header;
            continue;
        }
        if inside && !t.is_empty() && !t.starts_with('#') {
            out.push(t);
        }
    }
    out
}

/// The command of each workflow `run:` line, with the workflow file's name.
fn workflow_run_lines() -> Vec<(String, String)> {
    let mut out = Vec::new();
    let dir = repo().join(".github/workflows");
    let mut files: Vec<PathBuf> = fs::read_dir(&dir)
        .expect("read .github/workflows")
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.extension().is_some_and(|e| e == "yml" || e == "yaml"))
        .collect();
    files.sort();
    for file in files {
        let name = file.file_name().map(|n| n.to_string_lossy().into_owned());
        let name = name.unwrap_or_default();
        let text = fs::read_to_string(&file).expect("read workflow");
        for line in text.lines() {
            let t = line.trim();
            if t.starts_with('#') {
                continue;
            }
            let cmd = t.strip_prefix("run:").map(str::trim).unwrap_or(t);
            out.push((name.clone(), cmd.to_string()));
        }
    }
    out
}

/// The `RUST_RELEASE: "x.y.z"` values of the workflows.
fn ci_pins() -> Vec<String> {
    workflow_run_lines()
        .into_iter()
        .filter_map(|(_, l)| {
            let v = l.strip_prefix("RUST_RELEASE:")?.trim();
            Some(v.trim_matches('"').to_string())
        })
        .collect()
}

/// The lint attribute `#[allow(` built at run time, so this file holds no literal one.
fn allow_outer() -> String {
    ["#", "[allow("].concat()
}

fn allow_inner() -> String {
    ["#!", "[allow("].concat()
}

// ---- Findings: these fail on b0ae803 -------------------------------------------------

#[test]
fn p1_12_1_cargo_toml_turns_on_allow_attributes_without_reason() {
    let cargo = read("Cargo.toml");
    let mut lines = table_lines(&cargo, "lints.clippy");
    lines.extend(table_lines(&cargo, "workspace.lints.clippy"));
    let on = lines.iter().any(|l| {
        let l = l.replace(' ', "");
        l.starts_with("allow_attributes_without_reason=")
            && (l.contains("\"warn\"") || l.contains("\"deny\"") || l.contains("\"forbid\""))
    });
    assert!(
        on,
        "Cargo.toml has no [lints.clippy] or [workspace.lints.clippy] setting \
         allow_attributes_without_reason to warn, deny or forbid; its clippy lint lines: {lines:?}"
    );
}

#[test]
fn p1_12_1_every_allow_attribute_says_why() {
    let (outer, inner) = (allow_outer(), allow_inner());
    let mut without_reason = Vec::new();
    for rel in rust_files("src").into_iter().chain(rust_files("tests")) {
        for (i, line) in read(&rel).lines().enumerate() {
            let t = line.trim_start();
            if (t.starts_with(&outer) || t.starts_with(&inner)) && !t.contains("reason") {
                without_reason.push(format!("{rel}:{}: {t}", i + 1));
            }
        }
    }
    assert!(
        without_reason.is_empty(),
        "{} allow attributes without a reason:\n{}",
        without_reason.len(),
        without_reason.join("\n")
    );
}

#[test]
fn p1_12_2_a_toolchain_file_pins_the_release_ci_uses() {
    let pins = ci_pins();
    let ci = pins.first().cloned().expect("CI pins a release");
    let root = repo();
    let file = ["rust-toolchain.toml", "rust-toolchain"]
        .iter()
        .map(|n| root.join(n))
        .find(|p| p.is_file());
    let Some(file) = file else {
        panic!(
            "no rust-toolchain.toml or rust-toolchain at the repository root: local cargo \
             runs whatever toolchain rustup has as its default, while CI installs {ci}"
        );
    };
    let text = fs::read_to_string(&file).expect("read toolchain file");
    let exact = text.lines().any(|l| {
        let l = l.replace(' ', "");
        l == format!("channel=\"{ci}\"") || l == ci
    });
    assert!(
        exact,
        "{} does not pin the exact release {ci}:\n{text}",
        file.display()
    );
}

// ---- Evidence: the parts of the check that hold ----------------------------------------

/// No crate root opens with a blanket inner allow. Crate roots: src/lib.rs, src/main.rs,
/// each file directly under tests/ (each is its own crate), and build.rs if present.
#[test]
fn no_crate_root_carries_a_blanket_allow() {
    let inner = allow_inner();
    let mut roots = vec!["src/lib.rs".to_string(), "src/main.rs".to_string()];
    roots.extend(
        rust_files("tests")
            .into_iter()
            .filter(|r| r.matches('/').count() == 1),
    );
    if repo().join("build.rs").is_file() {
        roots.push("build.rs".to_string());
    }
    let mut hits = Vec::new();
    for rel in &roots {
        for (i, line) in read(rel).lines().enumerate() {
            if line.trim_start().starts_with(&inner) {
                hits.push(format!("{rel}:{}: {}", i + 1, line.trim()));
            }
        }
    }
    assert!(roots.len() > 3, "found the crate roots: {roots:?}");
    assert!(hits.is_empty(), "crate-level allows: {hits:?}");
}

/// CI's clippy step denies every warning, covers every target and uses the lock file.
#[test]
fn ci_clippy_denies_warnings_on_all_targets_with_the_lock_file() {
    let clippy: Vec<(String, String)> = workflow_run_lines()
        .into_iter()
        .filter(|(_, l)| l.starts_with("cargo clippy"))
        .collect();
    assert!(!clippy.is_empty(), "no workflow runs cargo clippy");
    for (file, l) in &clippy {
        assert!(l.contains("-D warnings"), "{file}: {l}");
        assert!(l.contains("--all-targets"), "{file}: {l}");
        assert!(l.contains("--locked"), "{file}: {l}");
    }
}

/// Every cargo command in a workflow that resolves dependencies uses the lock file.
#[test]
fn every_ci_cargo_command_that_resolves_dependencies_is_locked() {
    let cmds: Vec<(String, String)> = workflow_run_lines()
        .into_iter()
        .filter(|(_, l)| {
            ["build", "test", "clippy", "run", "check", "nextest", "doc"]
                .iter()
                .any(|s| l.starts_with(&format!("cargo {s}")))
        })
        .collect();
    assert!(cmds.len() >= 4, "found the cargo commands: {cmds:?}");
    let unlocked: Vec<_> = cmds
        .iter()
        .filter(|(_, l)| !l.contains("--locked"))
        .collect();
    assert!(unlocked.is_empty(), "cargo without --locked: {unlocked:?}");
}

/// The workflows pin one exact release (x.y.z), and Cargo.toml's rust-version is that
/// release's minor line. This is the CI half of the toolchain pin; P1-12-2 is the local half.
#[test]
fn ci_pins_one_exact_release_that_matches_rust_version() {
    let pins = ci_pins();
    assert!(!pins.is_empty(), "no RUST_RELEASE pin in the workflows");
    let first = &pins[0];
    assert!(pins.iter().all(|p| p == first), "different pins: {pins:?}");
    let parts: Vec<&str> = first.split('.').collect();
    assert_eq!(parts.len(), 3, "not an exact release: {first}");
    assert!(
        parts.iter().all(|p| p.parse::<u32>().is_ok()),
        "not numeric: {first}"
    );
    let cargo = read("Cargo.toml");
    let rv = table_lines(&cargo, "package")
        .into_iter()
        .find_map(|l| {
            let l = l.replace(' ', "");
            l.strip_prefix("rust-version=")
                .map(|v| v.trim_matches('"').to_string())
        })
        .expect("rust-version in [package]");
    assert_eq!(format!("{}.{}", parts[0], parts[1]), rv);
}

/// The workspace has one member, the package itself, so the package's own [lints]
/// table reaches every target and [workspace.lints] would add nothing today.
#[test]
fn the_workspace_is_one_package_with_its_own_lints_table() {
    let cargo = read("Cargo.toml");
    let members = table_lines(&cargo, "workspace")
        .into_iter()
        .find(|l| l.starts_with("members"))
        .map(|l| l.replace(' ', ""));
    assert_eq!(members.as_deref(), Some("members=[\".\"]"));
    assert!(
        cargo.lines().any(|l| l.trim().starts_with("[lints.")),
        "no [lints.*] table"
    );
    assert!(
        table_lines(&cargo, "lints.rust")
            .iter()
            .any(|l| l.replace(' ', "") == "unsafe_code=\"forbid\""),
        "unsafe_code is not forbidden in [lints.rust]"
    );
}
