//! Audit P0, check 0.10: first-party `unsafe`. Written against commit 82c8c3f.
//!
//! The check asks two things: that no first-party code uses `unsafe`, and that the
//! compiler is told to refuse it (`unsafe_code = "forbid"`). These tests read the tracked
//! sources and the package's list of crate targets; nothing here starts the server.
//!
//! - A plain `#[test]` is evidence for a pass and passes on commit 82c8c3f.
//! - `#[ignore = "audit P0 finding <id>: ..."]` asserts the CORRECT behaviour and fails on
//!   commit 82c8c3f. The ignore text names the finding.
//!
//! The compiler's own answer (an unsafe block added to each kind of target in a scratch
//! copy of the tree) is in `docs/audits/reproducers/2026-12-p0/10-1.sh`.
//!
//! Run the ordinary tests, then the ignored ones:
//!
//! ```text
//! cargo test --locked --test audit_p0_10
//! cargo test --locked --test audit_p0_10 -- --ignored
//! ```

#![forbid(unsafe_code)]

use std::collections::BTreeSet;
use std::path::{Path, PathBuf};
use std::process::Command;

use serde_json::Value;

fn repo() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
}

/// The files git tracks under the repository, relative to its root.
fn tracked() -> BTreeSet<String> {
    let out = Command::new("git")
        .arg("-C")
        .arg(repo())
        .args(["ls-files", "-z"])
        .output()
        .expect("git ls-files runs");
    assert!(out.status.success(), "git ls-files failed");
    String::from_utf8(out.stdout)
        .expect("tracked paths are UTF-8")
        .split('\0')
        .filter(|p| !p.is_empty())
        .map(str::to_owned)
        .collect()
}

fn tracked_rust() -> Vec<String> {
    tracked()
        .into_iter()
        .filter(|p| p.ends_with(".rs"))
        .collect()
}

fn read(rel: &str) -> String {
    std::fs::read_to_string(repo().join(rel)).unwrap_or_else(|e| panic!("read {rel}: {e}"))
}

fn is_ident(ch: char) -> bool {
    ch.is_alphanumeric() || ch == '_'
}

/// Every identifier or keyword of Rust source text that stands in code, with its line
/// number: comments, string literals (plain, byte, C and raw) and character literals are
/// skipped. A small lexer, enough for the keyword question this check asks; the test
/// `lexer_separates_code_from_text` shows the cases it must get right.
fn code_idents(src: &str) -> Vec<(usize, String)> {
    let c: Vec<char> = src.chars().collect();
    let n = c.len();
    let mut out = Vec::new();
    let mut i = 0;
    let mut line = 1;
    while i < n {
        let ch = c[i];
        if ch == '\n' {
            line += 1;
            i += 1;
        } else if ch == '/' && i + 1 < n && c[i + 1] == '/' {
            while i < n && c[i] != '\n' {
                i += 1;
            }
        } else if ch == '/' && i + 1 < n && c[i + 1] == '*' {
            let mut depth = 1;
            i += 2;
            while i < n && depth > 0 {
                if c[i] == '\n' {
                    line += 1;
                }
                if c[i] == '/' && i + 1 < n && c[i + 1] == '*' {
                    depth += 1;
                    i += 2;
                } else if c[i] == '*' && i + 1 < n && c[i + 1] == '/' {
                    depth -= 1;
                    i += 2;
                } else {
                    i += 1;
                }
            }
        } else if let Some(end) = raw_string_end(&c, i) {
            line += c[i..end].iter().filter(|&&x| x == '\n').count();
            i = end;
        } else if ch == '"' {
            i += 1;
            while i < n && c[i] != '"' {
                if c[i] == '\\' {
                    i += 1;
                }
                if i < n && c[i] == '\n' {
                    line += 1;
                }
                i += 1;
            }
            i += 1;
        } else if ch == '\'' {
            if i + 1 < n && c[i + 1] == '\\' {
                // An escaped character literal: skip the escape, then up to the quote.
                let mut j = i + 3;
                while j < n && c[j] != '\'' {
                    j += 1;
                }
                i = j + 1;
            } else if i + 2 < n && c[i + 2] == '\'' {
                i += 3;
            } else {
                // A lifetime or a label.
                i += 1;
            }
        } else if is_ident(ch) {
            let start = i;
            while i < n && is_ident(c[i]) {
                i += 1;
            }
            out.push((line, c[start..i].iter().collect()));
        } else {
            i += 1;
        }
    }
    out
}

/// When a raw string (`r"…"`, `r#"…"#`, `br…`, `cr…`) starts at `i`, the index just
/// past its end.
fn raw_string_end(c: &[char], i: usize) -> Option<usize> {
    let n = c.len();
    if i > 0 && is_ident(c[i - 1]) {
        return None;
    }
    let mut j = match c.get(i)? {
        'r' => i + 1,
        'b' | 'c' if c.get(i + 1) == Some(&'r') => i + 2,
        _ => return None,
    };
    let mut hashes = 0;
    while j < n && c[j] == '#' {
        hashes += 1;
        j += 1;
    }
    if c.get(j) != Some(&'"') {
        return None;
    }
    j += 1;
    while j < n {
        if c[j] == '"' && (0..hashes).all(|k| c.get(j + 1 + k) == Some(&'#')) {
            return Some(j + 1 + hashes);
        }
        j += 1;
    }
    Some(n)
}

/// `file:line:word` for every code token of the tracked Rust files that is in `words`.
fn code_hits(words: &[&str]) -> Vec<String> {
    let mut hits = Vec::new();
    for rel in tracked_rust() {
        for (line, word) in code_idents(&read(&rel)) {
            if words.contains(&word.as_str()) {
                hits.push(format!("{rel}:{line}:{word}"));
            }
        }
    }
    hits
}

/// True when the crate root at `rel` opens with `#![forbid(unsafe_code)]`: the line is
/// there and only inner doc comments and blank lines come before it.
fn root_forbids_unsafe(rel: &str) -> bool {
    for l in read(rel).lines().map(str::trim) {
        if l == "#![forbid(unsafe_code)]" {
            return true;
        }
        if !(l.is_empty() || l.starts_with("//!")) {
            return false;
        }
    }
    false
}

#[test]
fn lexer_separates_code_from_text() {
    let src = concat!(
        "// unsafe in a line comment\n",
        "/* unsafe /* nested unsafe */ still a comment */\n",
        "/// unsafe in a doc comment\n",
        "const A: &str = \"unsafe \\\" still a string\";\n",
        "const B: &str = r#\"unsafe \"in\" a raw string\"#;\n",
        "const C: &[u8] = br\"unsafe\";\n",
        "const D: char = '\\'';\n",
        "fn f<'a>(x: &'a u8) -> u8 { unsafe { *(x as *const u8) } }\n",
        "#![forbid(unsafe_code)]\n",
    );
    let hits: Vec<_> = code_idents(src)
        .into_iter()
        .filter(|(_, w)| w == "unsafe")
        .collect();
    assert_eq!(hits, vec![(8, "unsafe".to_owned())]);
}

/// The library and the binary are the two crates that carry the attribute, each at the
/// top of its crate root, where it covers the whole crate.
#[test]
fn library_and_binary_roots_forbid_unsafe_code() {
    for root in ["src/lib.rs", "src/main.rs"] {
        assert!(
            root_forbids_unsafe(root),
            "{root} does not open with forbid"
        );
    }
}

/// No tracked Rust file (src/, tests/, fixtures) has the keyword `unsafe` in code: every
/// occurrence of the word is in a comment or a string. Covers unsafe blocks, functions,
/// impls (including `unsafe impl Send/Sync`), traits, `unsafe extern` and `#[unsafe(..)]`.
#[test]
fn no_unsafe_keyword_in_any_tracked_rust_file() {
    let files = tracked_rust();
    assert!(
        files.len() > 100,
        "expected the whole tree, got {}",
        files.len()
    );
    assert!(
        !files.iter().any(|f| f == "build.rs"),
        "a build script exists"
    );
    let mut word_lines = 0;
    for rel in &files {
        word_lines += read(rel)
            .lines()
            .filter(|l| {
                l.split(|ch: char| !is_ident(ch))
                    .any(|token| token == "unsafe")
            })
            .count();
    }
    eprintln!(
        "{} tracked .rs files; {word_lines} lines carry the word `unsafe` as text",
        files.len()
    );
    assert_eq!(code_hits(&["unsafe"]), Vec::<String>::new());
}

/// None of the names the check singles out appears as code: environment changes
/// (`set_var`, `remove_var`, unsafe since edition 2024 and a source of flaky tests,
/// which share one process), `set_current_dir`, `transmute`, `from_utf8_unchecked`,
/// memory maps.
#[test]
fn no_risky_names_in_any_tracked_rust_file() {
    let names = [
        "set_var",
        "remove_var",
        "set_current_dir",
        "transmute",
        "transmute_copy",
        "from_utf8_unchecked",
        "from_raw_parts",
        "mmap",
        "Mmap",
        "MmapOptions",
        "UnsafeCell",
        "static_mut_refs",
    ];
    assert_eq!(code_hits(&names), Vec::<String>::new());
}

/// The one `extern "C"` block in the tree, in src/syntax/fixtures/sample.rs, is test data
/// for the Rust grammar: it is read as a string with `include_str!` and is not a module.
/// (Compiled, it would not build: edition 2024 requires `unsafe extern`.)
#[test]
fn the_extern_block_is_in_a_fixture_read_as_text() {
    let fixture = "src/syntax/fixtures/sample.rs";
    assert!(read(fixture).contains("extern \"C\" {"));
    assert!(read("src/syntax/extract_tests.rs").contains("include_str!(\"fixtures/sample.rs\")"));
    for rel in tracked_rust() {
        let idents: Vec<String> = code_idents(&read(&rel))
            .into_iter()
            .map(|(_, w)| w)
            .collect();
        for pair in idents.windows(2) {
            let declares = pair[0] == "mod" && (pair[1] == "fixtures" || pair[1] == "sample");
            assert!(!declares, "{rel} declares a module over the fixture");
        }
        assert!(
            !read(&rel)
                .lines()
                .any(|l| l.trim_start().starts_with("#[path")),
            "{rel} has a #[path] attribute"
        );
    }
}

/// Every crate target of the package that git tracks, as cargo lists it:
/// (kinds, name, path relative to the repository).
fn targets() -> Vec<(String, String, String)> {
    let out = Command::new(env!("CARGO"))
        .current_dir(repo())
        .args([
            "metadata",
            "--no-deps",
            "--offline",
            "--format-version",
            "1",
        ])
        .output()
        .expect("cargo metadata runs");
    assert!(out.status.success(), "cargo metadata failed");
    let meta: Value = serde_json::from_slice(&out.stdout).expect("cargo metadata is JSON");
    let root = repo();
    let tracked = tracked();
    let mut all = Vec::new();
    for package in meta["packages"].as_array().expect("packages") {
        for t in package["targets"].as_array().expect("targets") {
            let kinds: Vec<&str> = t["kind"]
                .as_array()
                .expect("kind")
                .iter()
                .filter_map(Value::as_str)
                .collect();
            let path = Path::new(t["src_path"].as_str().expect("src_path"));
            let rel = path
                .strip_prefix(&root)
                .expect("a target inside the repository")
                .to_string_lossy()
                .replace('\\', "/");
            if tracked.contains(&rel) {
                let name = t["name"].as_str().expect("name").to_owned();
                all.push((kinds.join(","), name, rel));
            }
        }
    }
    all
}

/// The package's [lints] table forbids unsafe code for every target.
fn manifest_forbids_unsafe() -> bool {
    let manifest = read("Cargo.toml");
    let mut in_rust_lints = false;
    for l in manifest.lines().map(str::trim) {
        if l.starts_with('[') {
            in_rust_lints = l == "[lints.rust]" || l == "[workspace.lints.rust]";
        } else if in_rust_lints && l.replace(' ', "").starts_with("unsafe_code=\"forbid\"") {
            return true;
        }
    }
    false
}

/// Every crate target forbids unsafe code: the library, the binary, each integration
/// test, and the library's compiled doc examples (each a crate of its own, which neither
/// the library's attribute nor a [lints] table reaches; `10-1.sh` shows both). On
/// commit 82c8c3f only the library and the binary do: 26 integration-test crates and the
/// doctests accept an unsafe block, including `std::env::set_var` in a test.
#[test]
fn every_crate_target_forbids_unsafe_code() {
    let all = targets();
    assert!(
        all.len() >= 28,
        "expected 28 tracked targets, got {}",
        all.len()
    );
    let by_manifest = manifest_forbids_unsafe();
    let mut uncovered: Vec<String> = all
        .iter()
        .filter(|(_, _, rel)| !(by_manifest || root_forbids_unsafe(rel)))
        .map(|(kinds, name, rel)| format!("{kinds} {name} ({rel})"))
        .collect();
    let doctests_covered = read("src/lib.rs")
        .lines()
        .any(|l| l.trim() == "#![doc(test(attr(forbid(unsafe_code))))]");
    if !doctests_covered {
        uncovered.push("doctests of the library (src/**, compiled doc examples)".to_owned());
    }
    assert!(
        uncovered.is_empty(),
        "{} of {} units ({} crate targets and the doctests) do not forbid unsafe code:\n{}",
        uncovered.len(),
        all.len() + 1,
        all.len(),
        uncovered.join("\n")
    );
}
